#!/usr/bin/env python3
"""
research.py - Workflow A: Research to Staging (plan §4).

Pipeline per category (losses, planned, created, advances):

  1. Load the query bank from automation/queries.yml.
  2. Run research via the Anthropic API (Sonnet 5 + web search;
     RESEARCH_MODEL env-overridable).
  3. Structure candidates to the staging tab schemas (brief §6 rules:
     ISO dates, hedged numbers preserved verbatim, 1-3 sentence reason
     with a direct quote, primary source URL).
  4. Apply the attribution gate (plan §4.3): company-attributed only,
     denial hard-fails, confidence < 70 dropped, 70-84 flagged.
  5. Dedup (plan §4.4) against staging rows (incl. Rejected), the live
     tracker tabs, and the local dashboard JSON.
  6. Append surviving rows to the staging tabs.
  7. Send the digest email (plan §4.5) - failure is non-fatal.

Environment variables (never hardcode secrets or sheet IDs):
  ANTHROPIC_API_KEY  - required (all modes)
  SHEET_STAGING_ID   - staging spreadsheet ID (live mode)
  SHEET_TRACKER_ID   - live tracker spreadsheet ID (live mode)
  GOOGLE_SA_KEY      - service-account key JSON string (live mode)
  DIGEST_TO          - digest recipient email (optional)
  SMTP_HOST / SMTP_PORT / SMTP_USER / SMTP_PASS - digest SMTP (optional)

Modes:
  python3 automation/research.py --dry-run [--window 30]
      Requires ONLY ANTHROPIC_API_KEY. Skips all Sheets reads/writes,
      dedups against public/data/verified/*.json only, writes candidates
      to automation/out/dry-run-candidates.json, prints the digest.

  python3 automation/research.py [--window 30]
      Full live run (Sheets + digest email).

Pure functions (gate, dedup, structuring, digest) have no network
dependencies and are unit-tested in automation/tests/test_gate.py.
"""

import argparse
import datetime
import json
import os
import re
import sys
from dataclasses import dataclass

from staging_schema import (EXTRA_COLUMNS, JOB_CATEGORIES,
                            SIGNIFICANCE_VALUES, extra_column_names,
                            split_categories)

# ============================================================
# CONSTANTS AND CONFIGURATION
# ============================================================

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
QUERIES_PATH = os.path.join(REPO_ROOT, "automation", "queries.yml")
DRY_RUN_OUT = os.path.join(REPO_ROOT, "automation", "out",
                           "dry-run-candidates.json")
VERIFIED_JSON_DIR = os.path.join(REPO_ROOT, "public", "data", "verified")

# Model per the approved plan. Web search tool type is overridable via
# env in case the account's tool availability differs (UNTESTED live).
# Sonnet 5 by default: research sweeps don't need the premium tier, and the
# cost difference is large (Sonnet $3/$15 per MTok vs Fable $10/$50). The
# 2026-08-11 dry runs on Fable burned ~$36 across two runs; Sonnet with the
# caps below bounds a full run to roughly $1-3. Override via RESEARCH_MODEL.
ANTHROPIC_MODEL = os.environ.get("RESEARCH_MODEL", "claude-sonnet-5")
WEB_SEARCH_TOOL_TYPE = os.environ.get("WEB_SEARCH_TOOL_TYPE",
                                      "web_search_20260209")
# Per-category spend caps, tunable via env without code changes. The
# defaults bound a 4-category run to <=48 web searches and <=40k output
# tokens total; every run logs actual usage per category.
WEB_SEARCH_MAX_USES = int(os.environ.get("WEB_SEARCH_MAX_USES", "10"))
MAX_OUTPUT_TOKENS = int(os.environ.get("MAX_OUTPUT_TOKENS", "10000"))
# AI Advances lists many items per sweep; at 10,000 the 2026-12-08 weekly
# dry run stopped at max_tokens mid-list and returned nothing.
ADVANCES_MAX_OUTPUT_TOKENS = int(os.environ.get(
    "ADVANCES_MAX_OUTPUT_TOKENS", "24000"))

# Staging tabs by gid (brief §5) inside SHEET_STAGING_ID. The AI Advances
# tab is created by sheet_prep.py and referenced by title.
CONTROL_COLUMNS = ["Confidence", "Attribution", "Quote",
                   "Approval", "Archive Status", "Archive Link"]

CATEGORIES = {
    "losses": {
        "gid": 1938860059,
        "tab_aliases": ["AI Job Losses Tracker", "AI Job Losses"],
        "tab_label": "AI Job Losses Tracker",
        # `Article` stays blank (legacy manual column, brief §6).
        "base_columns": ["Date", "Company", "Number of Jobs",
                         "Job Position/Category", "Reason Given",
                         "Source Link", "Article"],
        "json_files": ["job-displacement-events.json"],
    },
    "planned": {
        "gid": 451583307,
        "tab_aliases": ["Planned/Announced", "Planned_Announced"],
        "tab_label": "Planned/Announced",
        "base_columns": ["Date Announced", "Company",
                         "Jobs Announced/Planned", "Jobs Already Cut",
                         "Status", "Job Position/Category", "Timeline",
                         "Reason Given", "Source Link"],
        "json_files": ["planned-layoffs.json"],
    },
    "created": {
        "gid": 1283716345,
        "tab_aliases": ["AI Job Creation"],
        "tab_label": "AI Job Creation",
        "base_columns": ["Date", "Company", "Number of Jobs",
                         "Job Roles Created", "Context", "Source Link"],
        "json_files": ["ai-job-creation.json"],
    },
    "never": {
        "gid": None,  # created by sheet_prep.py; resolved by title
        "tab_label": "Jobs Never Created",
        "base_columns": ["Date", "Company", "Jobs Never Created",
                         "Estimate Basis", "Context", "Mode",
                         "Source Link"],
        "json_files": ["jobs-never-created.json"],
    },
    "advances": {
        "gid": None,  # created by sheet_prep.py; resolved by title
        "tab_label": "AI Advances",
        "base_columns": ["Date", "Company", "Type", "Name", "Description",
                         "Category", "Significance", "Source Link"],
        "json_files": ["ai-milestones.json"],
    },
}

# Exact Status enum for the Planned/Announced tab (brief §6).
PLANNED_STATUS_ENUM = ["Hiring Freeze", "In Progress", "Announced",
                       "Announced (early stage)"]

# Attribution classes that satisfy the gate (plan §4.3). A journalist
# holding documented proof (leaked memo the outlet quotes) also passes.
VALID_ATTRIBUTION_TYPES = {
    "company_statement", "exec_quote", "internal_memo", "press_release",
    "earnings_call", "sec_filing", "journalist_with_documentation",
}
INVALID_ATTRIBUTION_TYPES = {
    "journalist_framing", "anonymous_sources", "third_party_inference",
}

# Job creation and Jobs Never Created must come from the company itself:
# a journalist's analysis of job postings or headcount (even with
# documents) does not qualify (owner ruling 2026-12-08, Semafor rows).
COMPANY_ONLY_CATEGORIES = {"created", "never"}

# Categories whose rows need a jobs number to be reviewable. A row with
# no digit in "count" is held out of staging and listed in the digest
# (owner ruling 2026-12-08; Micron precedent 2026-09-16). Percent-only
# counts ("15% of staff") contain a digit and still stage.
COUNT_REQUIRED_CATEGORIES = {"losses", "planned", "created", "never"}

# Confidence thresholds (plan §4.3).
CONFIDENCE_DROP_BELOW = 70
CONFIDENCE_FLAG_BELOW = 85

# Company-name suffixes stripped during dedup normalization (brief §10).
COMPANY_SUFFIXES = ["inc", "corp", "corporation", "ltd", "llc", "platforms"]


# ============================================================
# PURE FUNCTIONS - query expansion
# ============================================================

def expand_query(query, today=None):
    """Replace the {Y} and {month} tokens with the current year/month."""
    today = today or datetime.date.today()
    return (query.replace("{Y}", str(today.year))
                 .replace("{month}", today.strftime("%B")))


def expand_queries(queries, start, end):
    """
    Expand {Y}/{month} for the period searched. A query with a date token
    is repeated for each month the period touches, so a weekly run on
    Dec 3 also searches November. Undated queries return the newest news
    first, which a strict date range then discards (2026-12-08 Oct 3-26
    model-release sweep returned nothing).
    """
    months = []
    day = start.replace(day=1)
    while day <= end:
        months.append(day)
        day = (day.replace(year=day.year + 1, month=1) if day.month == 12
               else day.replace(month=day.month + 1))
    expanded = []
    for query in queries:
        if "{Y}" in query or "{month}" in query:
            for month in months:
                item = expand_query(query, month)
                if item not in expanded:
                    expanded.append(item)
        else:
            expanded.append(query)
    return expanded


def load_queries(path=QUERIES_PATH):
    """Load and validate the query bank; returns {category: [queries]}."""
    import yaml
    with open(path, "r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    missing = [c for c in CATEGORIES if c not in data]
    if missing:
        raise ValueError(f"queries.yml is missing categories: {missing}")
    return data


# ============================================================
# PURE FUNCTIONS - attribution gate (plan §4.3)
# ============================================================

@dataclass
class GateResult:
    """Outcome of the attribution gate for one candidate."""
    action: str            # "pass" | "flag" | "drop"
    attribution: str       # value for the Attribution column ("" on drop)
    reason: str            # human-readable explanation (for the digest)


def is_truthy(value):
    """Model booleans can arrive as bools or strings; only explicit true."""
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "yes", "1")


def has_number(count_text):
    """True when the count contains at least one digit (incl. percents)."""
    return bool(re.search(r"\d", str(count_text or "")))


def apply_gate(candidate, category=None):
    """
    Classify a structured candidate against the attribution gate.

    Expects these model-supplied fields on the candidate dict:
      attribution_type   - one of the classes above
      attribution_source - short label, e.g. "CEO memo", "10-K"
      denial_found       - bool: the company explicitly denied AI drove it
      company_specific   - bool: one named company's own action, stated
                           by that company (False for industry-wide or
                           multi-company estimates, analyst reports)
      confidence         - int 0-100
    """
    denial = is_truthy(candidate.get("denial_found"))
    if denial:
        return GateResult("drop", "", "company denial on record (hard fail)")

    # Owner ruling 2026-12-08 (Goldman Sachs row): only a named company's
    # own action counts; industry-wide/third-party estimates never stage.
    # Missing field = not confirmed = drop.
    if not is_truthy(candidate.get("company_specific")):
        return GateResult(
            "drop", "",
            "not one named company's own stated action (industry-wide or "
            "third-party estimate)")

    attribution_type = str(candidate.get("attribution_type", "")).strip()
    label = str(candidate.get("attribution_source", "")).strip() \
        or attribution_type or "unattributed"

    if attribution_type not in VALID_ATTRIBUTION_TYPES:
        return GateResult(
            "drop", "",
            f"attribution class '{attribution_type or 'missing'}' does not "
            "satisfy the gate (journalist framing / anonymous sources / "
            "third-party inference are invalid alone)")

    if (category in COMPANY_ONLY_CATEGORIES
            and attribution_type == "journalist_with_documentation"):
        return GateResult(
            "drop", "",
            "job creation / never-created figures must come from the "
            "company itself, not a journalist's analysis")

    try:
        confidence = int(candidate.get("confidence", 0))
    except (TypeError, ValueError):
        confidence = 0

    if confidence < CONFIDENCE_DROP_BELOW:
        return GateResult("drop", "",
                          f"confidence {confidence} < {CONFIDENCE_DROP_BELOW}")
    if confidence < CONFIDENCE_FLAG_BELOW:
        # 70-84: staged but flagged so the reviewer looks closer.
        return GateResult("flag", f"⚠ {label}",
                          f"confidence {confidence} in flag band")
    return GateResult("pass", label, f"confidence {confidence}")


# ============================================================
# PURE FUNCTIONS - dedup (plan §4.4 / brief §10)
# ============================================================

def normalize_company(name):
    """Lowercase, trim, strip punctuation and common corporate suffixes."""
    text = re.sub(r"[.,]", " ", str(name or "").lower()).strip()
    tokens = text.split()
    while tokens and tokens[-1] in COMPANY_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


def count_bucket(count_text):
    """
    First integer in the text, rounded to 2 significant figures;
    "NA" when no integer is present (brief §10).
    """
    match = re.search(r"\d[\d,]*", str(count_text or ""))
    if not match:
        return "NA"
    number = int(match.group(0).replace(",", ""))
    if number < 100:
        return str(number)
    digits = len(str(number))
    return str(round(number, -(digits - 2)))


def event_month(date_text):
    """Extract YYYY-MM from an ISO-ish date string; "" if unparseable."""
    match = re.search(r"(\d{4})-(\d{2})", str(date_text or ""))
    return f"{match.group(1)}-{match.group(2)}" if match else ""


def dedup_key(company, date_text, count_text):
    """Dedup key tuple: (normalized company, event month, count bucket)."""
    return (normalize_company(company), event_month(date_text),
            count_bucket(count_text))


def is_duplicate(key, existing_keys):
    """
    True when `key` matches any existing key.

    Exact-key match; plus the brief §10 "NA" fallback: number fields are
    often prose, so when either side's bucket is NA, a match on
    company + month alone counts as a duplicate.
    """
    company, month, bucket = key
    if not company:
        return False
    for existing_company, existing_month, existing_bucket in existing_keys:
        if company != existing_company or month != existing_month:
            continue
        if bucket == existing_bucket:
            return True
        if bucket == "NA" or existing_bucket == "NA":
            return True
    return False


# ============================================================
# PURE FUNCTIONS - AI Advances (Workflow C)
# ============================================================
# Milestones are not job events: the layoff attribution gate and the
# company + month + count dedup key do not fit them (the count key would
# merge every milestone a company ships in a month into one).

ADVANCES_TYPES = ["breakthrough", "company-launch", "model-release",
                  "regulation", "partnership", "acquisition"]

# Topical categories already used in ai-milestones.json; the model picks
# from these so filters stay consistent.
ADVANCES_CATEGORIES = [
    "research", "product", "language-model", "regulation", "platform",
    "funding", "government", "developer-tools", "image", "video",
    "company", "safety", "cloud", "audio", "enterprise", "media",
    "acquisition", "compute", "hardware", "robotics", "legal",
]


def apply_advances_gate(candidate):
    """
    Gate for milestone candidates: a valid type, an ISO date, a source
    URL, and confidence >= 70 that the milestone happened as described
    (official announcement or credible primary reporting). 70-84 flagged.
    """
    if str(candidate.get("type", "")).strip() not in ADVANCES_TYPES:
        return GateResult("drop", "", "milestone type not one of the six")
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(candidate.get("date", ""))):
        return GateResult("drop", "", "no exact ISO date")
    if not str(candidate.get("source_url", "")).startswith("http"):
        return GateResult("drop", "", "no source URL")
    try:
        confidence = int(candidate.get("confidence", 0))
    except (TypeError, ValueError):
        confidence = 0
    label = str(candidate.get("attribution_source", "")).strip() or "source"
    if confidence < CONFIDENCE_DROP_BELOW:
        return GateResult("drop", "",
                          f"confidence {confidence} < {CONFIDENCE_DROP_BELOW}")
    if confidence < CONFIDENCE_FLAG_BELOW:
        return GateResult("flag", f"⚠ {label}",
                          f"confidence {confidence} in flag band")
    return GateResult("pass", label, f"confidence {confidence}")


def name_tokens(text):
    """Lowercase word tokens of a milestone name, minus filler words."""
    stop = {"the", "a", "an", "of", "and", "for", "to", "in", "on", "with",
            "its", "new", "launches", "releases", "announces", "ai"}
    return {t for t in re.findall(r"[a-z0-9.]+", str(text or "").lower())
            if t not in stop}


def advances_key(company, date_text, name):
    """(normalized company, YYYY-MM, name tokens) for milestone dedup."""
    company_norm = normalize_company(str(company or "").replace("-", " "))
    return (company_norm, event_month(date_text),
            frozenset(name_tokens(name)))


def is_duplicate_advance(key, existing_keys):
    """
    Same company and month, and names overlap by at least half of the
    smaller name's tokens (catches "GPT-6 Sol" vs "OpenAI releases
    GPT-6 Sol"). Different milestones from one company in a month stay
    distinct.
    """
    company, month, tokens = key
    if not company or not tokens:
        return False
    for other_company, other_month, other_tokens in existing_keys:
        if other_company != company or other_month != month:
            continue
        if not other_tokens:
            continue
        overlap = len(tokens & other_tokens)
        if overlap >= max(1, min(len(tokens), len(other_tokens)) / 2):
            return True
    return False


def advances_keys_from_rows(rows):
    """Milestone dedup keys from staging AI Advances rows (by header)."""
    if not rows:
        return set()
    header = [h.strip().lower() for h in rows[0]]
    try:
        d_i, c_i, n_i = (header.index("date"), header.index("company"),
                         header.index("name"))
    except ValueError:
        return set()
    keys = set()
    for row in rows[1:]:
        cell = lambda i: row[i] if i < len(row) else ""
        if cell(c_i):
            keys.add(advances_key(cell(c_i), cell(d_i), cell(n_i)))
    return keys


def advances_keys_from_local_json():
    """Milestone dedup keys from ai-milestones.json."""
    path = os.path.join(VERIFIED_JSON_DIR, "ai-milestones.json")
    if not os.path.exists(path):
        return set()
    with open(path, encoding="utf-8") as handle:
        entries = json.load(handle)
    return {advances_key(e.get("company"), e.get("date"),
                         e.get("name") or e.get("title"))
            for e in entries if isinstance(e, dict)}


# ============================================================
# PURE FUNCTIONS - structuring (brief §6)
# ============================================================

def clean_planned_status(value):
    """Coerce the model's status onto the exact enum (brief §6)."""
    text = str(value or "").strip()
    for allowed in PLANNED_STATUS_ENUM:
        if text.lower() == allowed.lower():
            return allowed
    return "Announced"  # safe default; the reviewer can edit before approval


def build_row(candidate, category, gate_result):
    """
    Map a structured candidate onto its staging tab's row layout:
    base columns (schema order) + control columns.

    Hedged numbers are preserved verbatim: the `count` field passes
    through untouched (never parsed and re-serialized).
    """
    get = lambda field: str(candidate.get(field, "") or "").strip()
    count_verbatim = str(candidate.get("count", "") or "").strip()

    if category == "losses":
        base = [get("date"), get("company"), count_verbatim, get("roles"),
                get("reason"), get("source_url"), ""]  # Article stays blank
    elif category == "planned":
        base = [get("date"), get("company"), count_verbatim,
                get("jobs_already_cut"), clean_planned_status(get("status")),
                get("roles"), get("timeline"), get("reason"),
                get("source_url")]
    elif category == "created":
        base = [get("date"), get("company"), count_verbatim, get("roles"),
                get("reason"), get("source_url")]
    elif category == "never":
        base = [get("date"), get("company"), count_verbatim,
                get("estimate_basis"), get("reason"), get("mode"),
                get("source_url")]
    elif category == "advances":
        base = [get("date"), get("company"), get("type"), get("name"),
                get("description"),
                "",  # Category: hidden tag, not reviewed (2026-12-08)
                pick(candidate.get("significance"), SIGNIFICANCE_VALUES,
                     "medium"),
                get("source_url")]
    else:
        raise ValueError(f"unknown category: {category}")

    controls = [str(candidate.get("confidence", "")), gate_result.attribution,
                get("quote"), "", "", ""]  # Approval/Status/Archive Link blank
    return base + controls + build_extras(candidate, category)


def pick(value, allowed, default=""):
    """Return `value` if it is one of `allowed` (case-insensitive)."""
    text = str(value or "").strip().lower()
    return text if text in allowed else default


def build_extras(candidate, category):
    """
    Values for the headline-driving extra columns (staging_schema.py).
    Invalid model values become blank so the reviewer must fill them;
    publish.py refuses rows with blanks here.
    """
    if category in ("losses", "planned"):
        slugs = [s for s in split_categories(candidate.get("job_category"))
                 if s in JOB_CATEGORIES]
        return [", ".join(slugs),
                pick(candidate.get("mode"), ("software", "robotics"),
                     "software")]
    if category == "created":
        return [pick(candidate.get("creation_type"),
                     ("ai-adoption-roles", "support"))]
    if category == "never":
        value = candidate.get("is_projection")
        if isinstance(value, bool):
            return ["yes" if value else "no"]
        return [pick(value, ("yes", "no"))]
    return []


def expected_columns(category):
    """Full staging column order research.py writes for a category."""
    return (CATEGORIES[category]["base_columns"] + CONTROL_COLUMNS
            + extra_column_names(category))


def align_to_header(row, category, header):
    """
    Re-order a build_row() list to match the tab's actual header, so a
    tab whose columns differ from the expected order still gets each
    value in the right column. Unknown header cells get "".
    """
    if not header:
        return row
    by_name = dict(zip(expected_columns(category), row))
    aligned = [by_name.get(name.strip(), "") for name in header]
    # Keep values for expected columns the sheet doesn't have yet at the
    # end rather than dropping them silently.
    missing = [name for name in expected_columns(category)
               if name not in [h.strip() for h in header]]
    return aligned + [by_name[name] for name in missing]


def extract_json(text):
    """
    Extract the first JSON object/array from model output. Handles bare
    JSON and ```json fenced blocks. Raises ValueError when none found.
    """
    fenced = re.search(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```",
                       text, re.DOTALL)
    if fenced:
        return json.loads(fenced.group(1))
    start = min([i for i in (text.find("{"), text.find("[")) if i != -1],
                default=-1)
    if start == -1:
        raise ValueError("no JSON found in model output")
    decoder = json.JSONDecoder()
    obj, _ = decoder.raw_decode(text[start:])
    return obj


# ============================================================
# PURE FUNCTIONS - digest (plan §4.5)
# ============================================================

def build_digest(per_category_stats, run_date, staging_link=None):
    """
    Build (subject, body) for the digest email.

    per_category_stats: {category: {"new": [candidate...], "skipped": n,
                                    "gate_failed": n, "manual_capture": [..]}}
    """
    total_new = sum(len(s["new"]) for s in per_category_stats.values())
    # AI Advances runs as its own workflow: name it in the subject.
    name = ("AI Advances staging" if list(per_category_stats) == ["advances"]
            else "AI Shift staging")
    subject = f"{name} — {total_new} new candidates ({run_date})"

    lines = []
    if total_new == 0:
        lines.append("Ran clean, nothing new.")
    for category, stats in per_category_stats.items():
        label = CATEGORIES[category]["tab_label"]
        lines.append(f"\n{label}: {len(stats['new'])} new, "
                     f"{stats['skipped']} skipped as duplicates, "
                     f"{stats['gate_failed']} failed the gate, "
                     f"{len(stats.get('held_no_number', []))} held "
                     "(no jobs number)")
        for candidate in stats["new"]:
            lines.append(
                "  - "
                f"{candidate.get('date', '?')} · "
                f"{candidate.get('company', '?')} · "
                f"{candidate.get('count') or candidate.get('name', 'n/a')} · "
                f"confidence {candidate.get('confidence', '?')} · "
                f"via query: {candidate.get('matched_query', '?')}")
        for candidate in stats.get("held_no_number", []):
            lines.append(
                "  ~ Held, no jobs number: "
                f"{candidate.get('date', '?')} · "
                f"{candidate.get('company', '?')} · "
                f"{candidate.get('source_url', '')}")
        for item in stats.get("gate_failures", []):
            lines.append(
                f"  x Failed the gate: {item['date']} · {item['company']} "
                f"· {item['reason']} · {item['source_url']}")
        for item in stats.get("manual_capture", []):
            lines.append(f"  ! Needs Manual Capture: {item}")
    if staging_link:
        lines.append(f"\nStaging sheet: {staging_link}")
    return subject, "\n".join(lines).strip()


# ============================================================
# ANTHROPIC RESEARCH (network)
# ============================================================

CATEGORY_TASK = {
    "losses": ("companies that EXECUTED layoffs/job cuts within the window "
               "that the company itself (or credible reporting of a company "
               "statement/filing) attributes to AI, automation, or AI-driven "
               "restructuring - INCLUDING jobs replaced by AI-powered robots "
               "or autonomous systems (robotaxis, autonomous trucks, "
               "warehouse/sorting robots, humanoids)"),
    "planned": ("announced-but-not-yet-executed workforce reductions, hiring "
                "freezes, or restructurings attributed to AI within the "
                "window, including planned replacement of workers by "
                "AI-powered robots or autonomous systems"),
    "created": ("new hiring or roles specifically driven by AI initiatives "
                "announced within the window (including AI data center and "
                "chip fab support jobs)"),
    "never": ("jobs NEVER CREATED within the window: work a company says it "
              "gave to AI or AI-powered robots INSTEAD of hiring people - "
              "e.g. a new facility automated from the start, a new site "
              "staffed at a company-stated fraction of a comparable site, "
              "roles not refilled or contracts not renewed because AI does "
              "the work. The company itself must state the number, or a "
              "ratio plus a company-stated/official baseline. Leaked "
              "documents, union, analyst and journalist estimates do not "
              "qualify. Exclude layoffs of existing staff and plain hiring "
              "freezes with no number"),
    "advances": ("notable AI milestones within the window: breakthroughs, "
                 "company launches, regulation, partnerships and funding "
                 "rounds, acquisitions (majors always in; aim for genuinely "
                 "notable items only). Model releases are covered by a "
                 "separate sweep: skip them here"),
    "advances_models": ("AI MODEL RELEASES within the window: new or "
                        "updated foundation models (language, image, "
                        "video, audio, agents) from major labs such as "
                        "OpenAI, Anthropic, Google, Meta, xAI, Mistral, "
                        "DeepSeek, Alibaba Qwen, Microsoft, Amazon, Nvidia, "
                        "plus notable open-weight releases. Every candidate "
                        "has type model-release. Use the lab's own "
                        "announcement (its blog, news page or release "
                        "notes) as source_url wherever one exists, and the "
                        "release date it states; aggregator and tracker "
                        "sites are leads only"),
}

# AI Advances runs as two sweeps, each with its own web-search budget:
# model releases are the largest milestone type (113 of 421) and a single
# mixed sweep returned none in the 2026-12-08 catch-up.
# (task key in CATEGORY_TASK, query-bank key in queries.yml)
ADVANCES_SWEEPS = [("advances_models", "advances_models"),
                   ("advances", "advances")]

CANDIDATE_FIELDS_COMMON = """
Each candidate object MUST have these fields:
  "company": official company name (or lab/government body for advances)
  "date": ISO YYYY-MM-DD date of the event/announcement
  "count": jobs number EXACTLY as the source phrases it, verbatim -
           preserve hedges like "~600 (5%)" or "about 1,200"; "" if none
  "roles": job positions/categories affected or created
  "reason": 1-3 factual sentences; include a direct quote when the source
            has one; if the company's phrase is vague (e.g. "advances in
            technology"), preserve the exact phrase here
  "quote": the single decisive verbatim quote establishing AI attribution
  "source_url": primary source URL (the original article/filing/PR)
  "matched_query": which query from the list surfaced this event
  "attribution_type": one of company_statement, exec_quote, internal_memo,
      press_release, earnings_call, sec_filing,
      journalist_with_documentation, journalist_framing, anonymous_sources,
      third_party_inference
  "attribution_source": short label of who said it (e.g. "CEO memo", "10-K",
      "spokesperson")
  "company_specific": true/false - true ONLY if this is one named
      company's own action (its layoffs, plan, hiring or automation) and
      the company itself is the source of the facts. false for
      industry-wide or multi-company estimates, analyst/bank research
      (e.g. "data center construction added 319,000 jobs"), surveys,
      and journalists' analyses of job postings
  "denial_found": true/false - run a targeted check for "<company> denies AI
      layoffs" / spokesperson denials before answering; true if the company
      explicitly denied AI drove the decision
  "confidence": integer 0-100 that AI is a genuinely company-attributed
      driver of this event
"""

JOB_CATEGORY_FIELDS = f"""
  "job_category": comma-separated categories of the jobs affected, each
                  EXACTLY one of: {", ".join(JOB_CATEGORIES)}
                  (use company-wide only when cuts span the whole company)
  "mode": exactly "robotics" if the work goes to AI-powered robots or
          autonomous systems, otherwise "software"
"""

CATEGORY_EXTRA_FIELDS = {
    "losses": """
Additionally for this category:""" + JOB_CATEGORY_FIELDS,
    "created": """
Additionally for this category:
  "creation_type": exactly "ai-adoption-roles" (roles doing or building AI
                   work) or "support" (jobs supporting the AI buildout:
                   data centers, chip fabs, construction, energy)
""",
    "planned": """
Additionally for this category:""" + JOB_CATEGORY_FIELDS + """
  "status": exactly one of "Hiring Freeze", "In Progress", "Announced",
            "Announced (early stage)"
  "jobs_already_cut": verbatim count already executed, "" if none
  "timeline": stated execution timeline, "" if none
""",
    "never": """
Additionally for this category:
  "estimate_basis": the exact math behind "count" in plain words, e.g.
                    "CEO-stated 30% of ~26,000 roles = 7,800"
  "mode": exactly "software" or "robotics"
  "is_projection": true if the number is a future estimate (work not yet
                   withheld, e.g. "over the next 5 years"), false if the
                   jobs have already gone unfilled
""",
    "advances": f"""
Additionally for this category (the jobs fields above do not apply: use
"" for count/roles/quote, company_specific true, denial_found false,
attribution_type "company_statement" for official announcements or
"journalist_framing" for unconfirmed reports, and confidence = how sure
you are the milestone happened as described on that date):
  "type": exactly one of breakthrough, company-launch, model-release,
          regulation, partnership, acquisition. Funding rounds and
          investments are "partnership" (shown as "Partnerships &
          funding"); "company-launch" is a new company or product launch
  "name": short name of the milestone (e.g. "GPT-6 Sol released")
  "description": 1-2 sentence factual description; quote official
                 figures exactly, label company claims as claims
  "significance": exactly "high" (major lab release, landmark law,
                  multi-billion deal), "medium" or "low"
  "public_release": true if a model/product is available to the public
                    now (not a preview, waitlist or paper only)
""",
}


def recency_rule(window_days, date_range=None):
    """Prompt text for the time limit: a fixed date range or N days."""
    if date_range:
        start, end = date_range
        return (f"STRICT DATE RANGE: only events that happened between "
                f"{start} and {end} inclusive. Ignore anything outside it "
                f"and undated speculation.")
    return (f"STRICT RECENCY WINDOW: only events reported within the last\n"
            f"{window_days} days. Ignore older events and undated "
            f"speculation.")


def in_date_range(candidate, date_range):
    """True when no range is set or the candidate's ISO date is inside."""
    if not date_range:
        return True
    date = str(candidate.get("date", ""))
    return date_range[0] <= date <= date_range[1]


def run_research_category(client, category, queries, window_days,
                          task_key=None, date_range=None):
    """
    One Anthropic call per category: sweep the query bank with web
    search and return a list of structured candidate dicts.

    UNTESTED against the live API - validate on the first manual
    workflow_dispatch run (build-order step 2).
    """
    today = datetime.date.today()
    # Search terms name the month(s) actually being searched.
    if date_range:
        period = (datetime.date.fromisoformat(date_range[0]),
                  datetime.date.fromisoformat(date_range[1]))
    else:
        period = (today - datetime.timedelta(days=window_days), today)
    expanded = expand_queries(queries, *period)
    query_block = "\n".join(f"- {q}" for q in expanded)
    extra = CATEGORY_EXTRA_FIELDS.get(category, "")

    prompt = f"""You are a precise research assistant feeding a human-reviewed
tracker of AI's economic impact. Today is {today.isoformat()}.

Task: using web search, sweep the query bank below and find
{CATEGORY_TASK[task_key or category]}.

{recency_rule(window_days, date_range)}

Query bank (run the sweeps that are likely to surface distinct events;
record which query surfaced each candidate):
{query_block}

Rules:
- Only factual, source-attributed findings. Never speculate or fabricate
  numbers. Preserve hedged phrasing verbatim.
- One candidate object per distinct event. Merge repeat coverage of the
  same event into one candidate with the best primary source.
- For each candidate, run a quick denial check (company spokesperson
  denying AI attribution) and set denial_found accordingly.
{CANDIDATE_FIELDS_COMMON}{extra}
Output: a single JSON array of candidate objects (an empty array [] if
nothing qualifies), inside a ```json fenced block, and nothing else after
the block."""

    # Streaming is required in practice: a non-streaming request with a
    # large max_tokens plus up to 25 web searches routinely exceeds the
    # SDK's HTTP timeout, which then retries silently - the 2026-08-11
    # dry run burned the workflow's whole 45-minute budget that way.
    start_time = datetime.datetime.now()
    print(f"  [{category}] starting research sweep...", flush=True)
    with client.messages.stream(
        model=ANTHROPIC_MODEL,
        max_tokens=(ADVANCES_MAX_OUTPUT_TOKENS if category == "advances"
                    else MAX_OUTPUT_TOKENS),
        tools=[{"type": WEB_SEARCH_TOOL_TYPE, "name": "web_search",
                "max_uses": WEB_SEARCH_MAX_USES}],
        messages=[{"role": "user", "content": prompt}],
    ) as stream:
        response = stream.get_final_message()
    elapsed = (datetime.datetime.now() - start_time).total_seconds()
    usage = getattr(response, "usage", None)
    if usage is not None:
        searches = getattr(
            getattr(usage, "server_tool_use", None), "web_search_requests", "?")
        print(f"  [{category}] sweep finished in {elapsed:.0f}s "
              f"(stop_reason={response.stop_reason}, "
              f"input_tokens={usage.input_tokens}, "
              f"output_tokens={usage.output_tokens}, "
              f"web_searches={searches})", flush=True)
    else:
        print(f"  [{category}] sweep finished in {elapsed:.0f}s "
              f"(stop_reason={response.stop_reason})", flush=True)

    # Claude Fable 5's safety classifiers can decline a request with a
    # normal HTTP 200 - check stop_reason before reading content.
    if response.stop_reason == "refusal":
        print(f"  WARNING: model refused the '{category}' sweep "
              "(stop_reason=refusal); skipping category.")
        return []

    text = "".join(block.text for block in response.content
                   if getattr(block, "type", "") == "text")
    try:
        candidates = extract_json(text)
    except (ValueError, json.JSONDecodeError) as error:
        print(f"  WARNING: could not parse model output for "
              f"'{category}': {error}; skipping category.")
        return []
    if not isinstance(candidates, list):
        candidates = [candidates]
    candidates = [c for c in candidates if isinstance(c, dict)]
    label = task_key or category
    print(f"  [{label}] returned {len(candidates)} candidate(s)", flush=True)
    if not candidates:
        # Keep the model's own explanation so an empty sweep can be
        # diagnosed from the run log.
        print(f"  [{label}] empty result; model said: "
              f"{' '.join(text.split())[:1500]}", flush=True)
    return candidates


# ============================================================
# GOOGLE SHEETS (network; lazy imports)
# ============================================================

def get_sheets_service():
    """Build an authenticated Sheets API service from GOOGLE_SA_KEY."""
    from google.oauth2 import service_account
    from googleapiclient.discovery import build

    raw_key = os.environ.get("GOOGLE_SA_KEY")
    if not raw_key:
        sys.exit("ERROR: GOOGLE_SA_KEY environment variable is not set.")
    try:
        info = json.loads(raw_key)
    except json.JSONDecodeError:
        sys.exit("ERROR: GOOGLE_SA_KEY is not valid JSON.")
    credentials = service_account.Credentials.from_service_account_info(
        info, scopes=["https://www.googleapis.com/auth/spreadsheets"])
    return build("sheets", "v4", credentials=credentials,
                 cache_discovery=False)


def a1_tab(title):
    """Quote a tab title for an A1 range."""
    return "'" + title.replace("'", "''") + "'"


def retry_transport(service, make_request, attempts=3):
    """
    Run a Sheets request with retries on transport-level errors.

    The TLS connection inside a service object goes stale during the
    long (~10 min) research sweeps, and the first Sheets call after a
    sweep can die with ssl.SSLEOFError (seen on 2 of the first 3 live
    runs; googleapiclient does not retry SSL errors). Each retry
    builds a FRESH service so it gets a new connection. Transport
    errors only - API errors (quota, permissions) still raise
    immediately.
    """
    import time

    last_error = None
    for attempt in range(attempts):
        try:
            if service is None:
                service = get_sheets_service()
            return make_request(service)
        except (OSError, ConnectionError) as error:  # incl. ssl.SSLError
            last_error = error
            service = None  # force a fresh connection next attempt
            if attempt < attempts - 1:
                wait = 2 * (attempt + 1)
                print(f"  WARNING: Sheets transport error "
                      f"({type(error).__name__}: {error}); "
                      f"retrying in {wait}s "
                      f"({attempt + 1}/{attempts - 1}).")
                time.sleep(wait)
    raise last_error


def list_tabs(service, spreadsheet_id):
    """Return {gid: title} for a spreadsheet."""
    def call(svc):
        return svc.spreadsheets().get(
            spreadsheetId=spreadsheet_id,
            fields="sheets(properties(sheetId,title))").execute()
    meta = retry_transport(service, call)
    return {s["properties"]["sheetId"]: s["properties"]["title"]
            for s in meta.get("sheets", [])}


def read_tab_rows(service, spreadsheet_id, title):
    """Read all rows of a tab as lists of strings."""
    def call(svc):
        return svc.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id,
            range=f"{a1_tab(title)}!A1:Z").execute()
    return retry_transport(service, call).get("values", [])


def keys_from_rows(rows):
    """
    Build dedup keys from sheet rows using the header to locate the
    Date/Company/count columns. Includes ALL rows (Rejected included -
    plan §3: rejected rows feed dedup so events are never re-proposed).
    """
    if not rows:
        return set()
    header = [h.strip().lower() for h in rows[0]]

    def find(*names):
        for name in names:
            for index, cell in enumerate(header):
                if name in cell:
                    return index
        return None

    date_index = find("date")
    company_index = find("company")
    count_index = find("number of jobs", "jobs announced", "jobs created")
    keys = set()
    for row in rows[1:]:
        def cell(index):
            return row[index] if index is not None and index < len(row) else ""
        if not cell(company_index):
            continue
        keys.add(dedup_key(cell(company_index), cell(date_index),
                           cell(count_index)))
    return keys


def keys_from_local_json(json_files):
    """Build dedup keys from the dashboard's verified JSON files."""
    keys = set()
    for filename in json_files:
        path = os.path.join(VERIFIED_JSON_DIR, filename)
        if not os.path.exists(path):
            continue
        with open(path, "r", encoding="utf-8") as handle:
            try:
                entries = json.load(handle)
            except json.JSONDecodeError:
                continue
        for entry in entries if isinstance(entries, list) else []:
            company = entry.get("companyName") or entry.get("company") or ""
            count = (entry.get("jobsCut") or entry.get("jobsCreated")
                     or entry.get("jobsNeverCreated") or "")
            keys.add(dedup_key(company, entry.get("date", ""), str(count)))
    return keys


def append_rows(service, spreadsheet_id, title, rows):
    """Append rows to the bottom of a tab."""
    if not rows:
        return
    def call(svc):
        return svc.spreadsheets().values().append(
            spreadsheetId=spreadsheet_id,
            range=f"{a1_tab(title)}!A1",
            valueInputOption="USER_ENTERED",
            # OVERWRITE writes into the empty rows below the table, which
            # carry sheet_prep's formats; INSERT_ROWS adds fresh unformatted
            # rows, so dates showed as serial numbers (2026-12-08).
            insertDataOption="OVERWRITE",
            body={"values": rows}).execute()
    retry_transport(service, call)


# ============================================================
# DIGEST EMAIL (network; non-fatal)
# ============================================================

def send_digest(subject, body):
    """
    Send the digest via SMTP. Any failure (missing config, network,
    auth) is logged and swallowed - email must never fail the run.
    """
    recipient = os.environ.get("DIGEST_TO")
    host = os.environ.get("SMTP_HOST")
    user = os.environ.get("SMTP_USER")
    password = os.environ.get("SMTP_PASS")
    port = int(os.environ.get("SMTP_PORT", "587"))
    if not (recipient and host and user and password):
        print("Digest email skipped: SMTP env vars not fully configured.")
        return
    try:
        import smtplib
        from email.mime.text import MIMEText

        message = MIMEText(body, "plain", "utf-8")
        message["Subject"] = subject
        message["From"] = user
        message["To"] = recipient
        with smtplib.SMTP(host, port, timeout=30) as smtp:
            smtp.starttls()
            smtp.login(user, password)
            smtp.sendmail(user, [recipient], message.as_string())
        print(f"Digest email sent to {recipient}.")
    except Exception as error:  # non-fatal by design (plan §4.5)
        print(f"WARNING: digest email failed (non-fatal): "
              f"{type(error).__name__}: {error}")


# ============================================================
# MAIN PIPELINE
# ============================================================

def process_category(category, candidates, existing_keys, stats):
    """
    Apply gate + dedup to raw candidates; returns rows ready to append.
    Mutates `existing_keys` so a run never stages the same event twice,
    and `stats` for the digest. Pure given its inputs (no network).
    """
    rows = []
    if category == "advances":
        return process_advances(candidates, existing_keys, stats)
    for candidate in candidates:
        gate = apply_gate(candidate, category)
        if gate.action == "drop":
            record_gate_failure(stats, candidate, gate)
            continue
        # A row with no jobs number can't be reviewed: hold it out of
        # staging and name it in the digest instead.
        if (category in COUNT_REQUIRED_CATEGORIES
                and not has_number(candidate.get("count"))):
            stats.setdefault("held_no_number", []).append(candidate)
            continue
        key = dedup_key(candidate.get("company"), candidate.get("date"),
                        candidate.get("count"))
        if is_duplicate(key, existing_keys):
            stats["skipped"] += 1
            continue
        existing_keys.add(key)
        rows.append(build_row(candidate, category, gate))
        stats["new"].append(candidate)
    return rows


def record_gate_failure(stats, candidate, gate):
    """Count a dropped candidate and keep who/why for the log and digest."""
    stats["gate_failed"] += 1
    item = {"date": candidate.get("date", "?"),
            "company": candidate.get("company", "?"),
            "reason": gate.reason,
            "source_url": candidate.get("source_url", "")}
    stats.setdefault("gate_failures", []).append(item)
    print(f"    gate drop: {item['date']} · {item['company']} · "
          f"{item['reason']}", flush=True)


def process_advances(candidates, existing_keys, stats):
    """Workflow C: milestone gate + milestone dedup; rows to append."""
    rows = []
    for candidate in candidates:
        gate = apply_advances_gate(candidate)
        if gate.action == "drop":
            record_gate_failure(stats, candidate, gate)
            continue
        key = advances_key(candidate.get("company"), candidate.get("date"),
                           candidate.get("name"))
        if is_duplicate_advance(key, existing_keys):
            stats["skipped"] += 1
            continue
        existing_keys.add(key)
        rows.append(build_row(candidate, "advances", gate))
        stats["new"].append(candidate)
    return rows


def main():
    parser = argparse.ArgumentParser(
        description="Workflow A: research AI workforce events into the "
                    "staging sheet.")
    parser.add_argument("--categories",
                        default="losses,planned,created,never",
                        help="Comma-separated categories to sweep this run "
                             "(default: all five; 'advances' is Workflow C, "
                             "added to the weekly run 2026-12-08)")
    parser.add_argument("--window", type=int, default=7,
                        help="Recency window in days (default 7; use 30 "
                             "for catch-up runs).")
    parser.add_argument("--from", dest="date_from", default="",
                        help="Catch-up start date YYYY-MM-DD (with --to); "
                             "overrides --window")
    parser.add_argument("--to", dest="date_to", default="",
                        help="Catch-up end date YYYY-MM-DD")
    parser.add_argument("--dry-run", action="store_true",
                        help="No Sheets access: dedup against local JSON "
                             "only, write candidates to automation/out/, "
                             "print the digest.")
    args = parser.parse_args()
    date_range = None
    if args.date_from or args.date_to:
        if not (re.match(r"^\d{4}-\d{2}-\d{2}$", args.date_from)
                and re.match(r"^\d{4}-\d{2}-\d{2}$", args.date_to)
                and args.date_from <= args.date_to):
            sys.exit("ERROR: --from and --to must both be YYYY-MM-DD, "
                     "from <= to.")
        date_range = (args.date_from, args.date_to)

    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("ERROR: ANTHROPIC_API_KEY environment variable is not set.")

    import anthropic
    client = anthropic.Anthropic()

    queries = load_queries()
    run_date = datetime.date.today().isoformat()

    # --- Collect existing keys for dedup ------------------------------
    service = None
    staging_tabs = {}
    if not args.dry_run:
        staging_id = os.environ.get("SHEET_STAGING_ID")
        tracker_id = os.environ.get("SHEET_TRACKER_ID")
        if not (staging_id and tracker_id):
            sys.exit("ERROR: SHEET_STAGING_ID and SHEET_TRACKER_ID must be "
                     "set for a live run (use --dry-run otherwise).")
        service = get_sheets_service()
        staging_tabs = list_tabs(service, staging_id)

    per_category_stats = {}
    all_dry_run_candidates = {}

    selected = [c.strip() for c in args.categories.split(",") if c.strip()]
    unknown = [c for c in selected if c not in CATEGORIES]
    if unknown:
        sys.exit(f"ERROR: unknown categories {unknown}; "
                 f"valid: {sorted(CATEGORIES)}")

    for category, config in CATEGORIES.items():
        if category not in selected:
            continue
        span = (f"{date_range[0]} to {date_range[1]}" if date_range
                else f"window {args.window} days")
        print(f"Category '{category}': researching ({span})...")
        stats = {"new": [], "skipped": 0, "gate_failed": 0,
                 "manual_capture": []}
        per_category_stats[category] = stats

        # Dedup sources: local dashboard JSON always; staging + tracker
        # tabs on live runs (plan §4.4).
        is_advances = category == "advances"
        existing_keys = (advances_keys_from_local_json() if is_advances
                         else keys_from_local_json(config["json_files"]))
        staging_header = []
        if service is not None:
            staging_id = os.environ["SHEET_STAGING_ID"]
            tracker_id = os.environ["SHEET_TRACKER_ID"]
            # Resolve by title/alias first (gids change when tabs are
            # recreated); fall back to the brief's historical gid.
            title = None
            for alias in config.get("tab_aliases", [config["tab_label"]]):
                if alias in staging_tabs.values():
                    title = alias
                    break
            if title is None and config["gid"] is not None:
                title = staging_tabs.get(config["gid"])
            if title:
                staging_rows = read_tab_rows(service, staging_id, title)
                staging_header = staging_rows[0] if staging_rows else []
                existing_keys |= (advances_keys_from_rows(staging_rows)
                                  if is_advances
                                  else keys_from_rows(staging_rows))
            else:
                print(f"  WARNING: staging tab for '{category}' not found "
                      "(run sheet_prep.py first?)")
            # Live tracker: dedup against every tab (job categories only;
            # the tracker has no milestones tab).
            tracker_titles = ([] if is_advances
                              else list_tabs(service, tracker_id).values())
            for tracker_title in tracker_titles:
                existing_keys |= keys_from_rows(
                    read_tab_rows(service, tracker_id, tracker_title))

        sweeps = (ADVANCES_SWEEPS if is_advances
                  else [(category, category)])
        candidates = []
        for task_key, query_key in sweeps:
            candidates += run_research_category(
                client, category, queries[query_key], args.window,
                task_key=task_key, date_range=date_range)
        print(f"  model returned {len(candidates)} raw candidate(s)")
        outside = [c for c in candidates if not in_date_range(c, date_range)]
        if outside:
            print(f"  dropped {len(outside)} outside the date range")
            candidates = [c for c in candidates
                          if in_date_range(c, date_range)]
        rows = process_category(category, candidates, existing_keys, stats)
        print(f"  {len(rows)} new, {stats['skipped']} duplicates, "
              f"{stats['gate_failed']} gate-failed")

        if args.dry_run:
            all_dry_run_candidates[category] = {
                "staged_rows": rows,
                "new_candidates": stats["new"],
                "skipped_duplicates": stats["skipped"],
                "gate_failed": stats["gate_failed"],
                "held_no_number": stats.get("held_no_number", []),
                "gate_failures": stats.get("gate_failures", []),
            }
        elif rows:
            append_title = None
            for alias in config.get("tab_aliases", [config["tab_label"]]):
                if alias in staging_tabs.values():
                    append_title = alias
                    break
            if append_title is None:
                append_title = staging_tabs.get(config["gid"],
                                                config["tab_label"])
            rows = [align_to_header(row, category, staging_header)
                    for row in rows]
            append_rows(service, os.environ["SHEET_STAGING_ID"],
                        append_title, rows)

    # --- Digest -------------------------------------------------------
    staging_link = None
    if os.environ.get("SHEET_STAGING_ID"):
        staging_link = ("https://docs.google.com/spreadsheets/d/"
                        + os.environ["SHEET_STAGING_ID"] + "/edit")
    subject, body = build_digest(per_category_stats, run_date, staging_link)

    if args.dry_run:
        os.makedirs(os.path.dirname(DRY_RUN_OUT), exist_ok=True)
        with open(DRY_RUN_OUT, "w", encoding="utf-8") as handle:
            json.dump(all_dry_run_candidates, handle, indent=2,
                      ensure_ascii=False)
        print(f"\nDry run: candidates written to {DRY_RUN_OUT}")
        print("\n--- Would-be digest ---")
        print(f"Subject: {subject}\n\n{body}")
    else:
        send_digest(subject, body)
        print(f"\n{subject}")


if __name__ == "__main__":
    main()
