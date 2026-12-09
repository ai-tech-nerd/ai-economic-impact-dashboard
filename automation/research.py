#!/usr/bin/env python3
"""
research.py - Workflow A: Research to Staging (plan §4).

Pipeline per category (losses, planned, created, advances):

  1. Load the query bank from automation/queries.yml.
  2. Run research via the Anthropic API (Sonnet 5 + web search;
     RESEARCH_MODEL env-overridable) as small SEARCH UNITS: a few
     queries per API call, each checked in code for failed searches,
     cut-off replies and API errors (2026-12-08 redesign).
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
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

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

# Sonnet 5 by default: research does not need the premium tier (owner
# cost rule: no premium models in pipelines). Override via RESEARCH_MODEL.
ANTHROPIC_MODEL = os.environ.get("RESEARCH_MODEL", "claude-sonnet-5")

# --- Search units (2026-12-08 redesign) ---------------------------
# One API call used to sweep a whole category (10-28 queries) with the
# dynamic-filtering search tool, which runs searches from inside a code
# run. Sweeps came back empty with "Server tool use limit exceeded during
# code execution" and the run could not tell "search failed" from
# "nothing found". Now each call is a small UNIT: a few queries, searches
# issued directly (no code run), and the outcome checked in code.
#
# The basic search tool always calls searches directly. Any other tool
# version is pinned to direct calls with allowed_callers.
WEB_SEARCH_TOOL_TYPE = os.environ.get("WEB_SEARCH_TOOL_TYPE",
                                      "web_search_20250305")
BASIC_SEARCH_TOOL_TYPE = "web_search_20250305"
# Queries per unit, and spare searches per unit for follow-ups (primary
# source, denial check). max_uses for a unit = its queries + the spare.
UNIT_QUERIES = int(os.environ.get("UNIT_QUERIES", "3"))
UNIT_EXTRA_SEARCHES = int(os.environ.get("UNIT_EXTRA_SEARCHES", "2"))
# Reply budget per unit. A cut-off reply keeps its finished rows and the
# unit is retried once at double the budget (up to the ceiling).
# 10,000 was too tight (dry run 48139562780: one batch cut off at 10,718
# with nothing finished, another ended at 9,717); a cut-off re-runs the
# batch's searches. This is a ceiling, not a spend target.
MAX_OUTPUT_TOKENS = int(os.environ.get("MAX_OUTPUT_TOKENS", "16000"))
# AI Advances lists many items per unit (a month of model releases).
ADVANCES_MAX_OUTPUT_TOKENS = int(os.environ.get(
    "ADVANCES_MAX_OUTPUT_TOKENS", "24000"))
OUTPUT_TOKENS_CEILING = 48000
# A failed unit is retried once after this pause.
RETRY_WAIT_SECONDS = int(os.environ.get("RETRY_WAIT_SECONDS", "20"))
# A long server-side turn can stop with pause_turn; resume it this often.
PAUSE_TURN_MAX_RESUMES = 3

# --- Run limits: the run stops STARTING units past any of these, then
# still stages what it found and sends the digest ---------------------
# The workflow job times out at 60 minutes; stop well before it.
RUN_DEADLINE_MINUTES = float(os.environ.get("RUN_DEADLINE_MINUTES", "45"))
# Spend cap per run, from the estimate below (owner rule: cap and log).
RUN_COST_CAP_USD = float(os.environ.get("RUN_COST_CAP_USD", "10"))
# Units failing in a row before the run gives up (outage, bad request).
MAX_CONSECUTIVE_FAILURES = 3

# List prices used for the logged cost ESTIMATE (Sonnet 5, 2026-12:
# $2 / $10 per million tokens, $10 per 1,000 searches). The Anthropic
# Console has the billed figure. Re-check on any model change.
PRICE_INPUT_PER_MTOK = float(os.environ.get("PRICE_INPUT_PER_MTOK", "2"))
PRICE_OUTPUT_PER_MTOK = float(os.environ.get("PRICE_OUTPUT_PER_MTOK", "10"))
PRICE_PER_SEARCH = float(os.environ.get("PRICE_PER_SEARCH", "0.01"))
CACHE_WRITE_MULTIPLIER = 1.25
CACHE_READ_MULTIPLIER = 0.1

RAW_RESPONSES_OUT = os.path.join(REPO_ROOT, "automation", "out",
                                 "raw-responses.json")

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
# PURE FUNCTIONS - search units (2026-12-08 redesign)
# ============================================================

@dataclass
class Unit:
    """One small API call: a few queries for one task."""
    category: str          # staging category ("losses", "advances", ...)
    task_key: str          # key in CATEGORY_TASK
    queries: list          # expanded query strings for this call
    domains: object        # list of domains the search is limited to, or None
    date_range: object     # (start ISO, end ISO) for catch-up, or None
    window_days: int
    label: str             # for logs and the digest

    @property
    def max_uses(self):
        return len(self.queries) + UNIT_EXTRA_SEARCHES


def query_groups(entries):
    """
    Split a query-bank list into [(queries, domains)] groups, file order
    kept. Plain strings in a row form one group with no domain limit. A
    mapping {domains: [...], queries: [...]} is its own group whose
    searches the tool restricts to those domains.
    """
    groups = []
    plain = []
    for entry in entries:
        if isinstance(entry, dict):
            if plain:
                groups.append((plain, None))
                plain = []
            groups.append((list(entry.get("queries") or []),
                           list(entry.get("domains") or []) or None))
        else:
            plain.append(str(entry))
    if plain:
        groups.append((plain, None))
    return groups


def week_slices(start, end, days=7):
    """Cut an inclusive date range into consecutive slices of <= `days`."""
    slices = []
    day = start
    while day <= end:
        last = min(day + datetime.timedelta(days=days - 1), end)
        slices.append((day, last))
        day = last + datetime.timedelta(days=1)
    return slices


def plan_units(category, query_bank, window_days, date_range=None,
               today=None):
    """
    Turn one category into its ordered list of Units.

    A catch-up range is cut into weeks (oldest first) so a run that hits
    the time limit has whole weeks done and names the weeks it skipped.
    Dated queries name the month(s) of the week actually searched.
    """
    today = today or datetime.date.today()
    sweeps = (ADVANCES_SWEEPS if category == "advances"
              else [(category, category)])
    if date_range:
        pieces = week_slices(datetime.date.fromisoformat(date_range[0]),
                             datetime.date.fromisoformat(date_range[1]))
    else:
        pieces = [None]
    units = []
    for piece in pieces:
        period = piece or (today - datetime.timedelta(days=window_days),
                           today)
        span = ((piece[0].isoformat(), piece[1].isoformat()) if piece
                else None)
        for task_key, query_key in sweeps:
            chunks = []
            for group_queries, domains in query_groups(query_bank[query_key]):
                expanded = expand_queries(group_queries, *period)
                for index in range(0, len(expanded), UNIT_QUERIES):
                    chunks.append((expanded[index:index + UNIT_QUERIES],
                                   domains))
            for number, (chunk, domains) in enumerate(chunks, start=1):
                label = f"{task_key} {number}/{len(chunks)}"
                if span:
                    label += f" ({span[0]} to {span[1]})"
                units.append(Unit(category, task_key, chunk, domains, span,
                                  window_days, label))
    return units


def search_tool(max_uses, domains=None):
    """Tool definition for one unit: capped, direct calls, domain limit."""
    tool = {"type": WEB_SEARCH_TOOL_TYPE, "name": "web_search",
            "max_uses": max_uses}
    if WEB_SEARCH_TOOL_TYPE != BASIC_SEARCH_TOOL_TYPE:
        # Newer versions may run searches from a code run, where going
        # over max_uses ends the whole run with an error. Direct calls
        # fail only the extra searches.
        tool["allowed_callers"] = ["direct"]
    if domains:
        tool["allowed_domains"] = list(domains)
    return tool


def result_error_code(content):
    """Error code carried by a tool-result block's content, or ''."""
    if not isinstance(content, dict):
        return ""
    if content.get("error_code"):
        return str(content["error_code"])
    if str(content.get("type", "")).endswith("_error"):
        return str(content["type"])
    return result_error_code(content.get("content"))


def summarize_search_blocks(blocks, billed_searches=0):
    """
    Read a response's content blocks (as dicts) and report what the
    search tool actually did, so the code never relies on the model's
    prose to know a search failed.

    Returns {"queries": [...], "ok": n, "errors": [code, ...]}.
    Failed searches are not billed, so the billed count is a second
    signal for successful ones.
    """
    queries, ok, errors = [], 0, []
    for block in blocks:
        kind = str(block.get("type", ""))
        if kind == "server_tool_use":
            query = (block.get("input") or {}).get("query")
            if query:
                queries.append(str(query))
        elif kind.endswith("tool_result"):
            code = result_error_code(block.get("content"))
            if code:
                errors.append(code)
            elif kind == "web_search_tool_result":
                ok += 1
    return {"queries": queries, "ok": max(ok, int(billed_searches or 0)),
            "errors": errors}


def usage_totals(usage):
    """Flatten an API usage dict to the five numbers the run tracks."""
    usage = usage or {}
    server = usage.get("server_tool_use") or {}
    return {
        "input": int(usage.get("input_tokens") or 0),
        "output": int(usage.get("output_tokens") or 0),
        "cache_write": int(usage.get("cache_creation_input_tokens") or 0),
        "cache_read": int(usage.get("cache_read_input_tokens") or 0),
        "searches": int(server.get("web_search_requests") or 0),
    }


def add_usage(total, extra):
    """Add one usage_totals dict into another (in place); returns it."""
    for key, value in extra.items():
        total[key] = total.get(key, 0) + value
    return total


def estimate_cost(totals):
    """Estimated USD for a usage_totals dict at the list prices above."""
    tokens = (totals.get("input", 0)
              + totals.get("cache_write", 0) * CACHE_WRITE_MULTIPLIER
              + totals.get("cache_read", 0) * CACHE_READ_MULTIPLIER)
    return (tokens * PRICE_INPUT_PER_MTOK
            + totals.get("output", 0) * PRICE_OUTPUT_PER_MTOK) / 1_000_000 \
        + totals.get("searches", 0) * PRICE_PER_SEARCH


def salvage_candidates(text):
    """
    Read the candidate array from model output. Returns (candidates,
    complete). When the reply was cut off mid-array, every candidate
    object that was written in full is kept and complete is False.
    ([], False) means no JSON array was found at all.
    """
    try:
        data = extract_json(text)
        if isinstance(data, dict):
            data = [data]
        if isinstance(data, list) and all(isinstance(c, dict) for c in data):
            return data, True
    except (ValueError, json.JSONDecodeError):
        pass
    # Cut off, or prose before the array: start at the array that opens
    # the last ```json block, else the first "[ {" in the text.
    fence = text.rfind("```json")
    region = text[fence + 7:] if fence != -1 else text
    match = re.search(r"\[\s*(?=\{|\])", region)
    if not match:
        return [], False
    decoder = json.JSONDecoder()
    items = []
    position = match.end()
    while True:
        while position < len(region) and region[position] in " \t\r\n,":
            position += 1
        if position >= len(region):
            return items, False
        if region[position] == "]":
            return items, True
        if region[position] != "{":
            return items, False
        try:
            item, position = decoder.raw_decode(region, position)
        except json.JSONDecodeError:
            return items, False
        items.append(item)


def judge_unit(stop_reason, searches_ok, text):
    """
    Decide what one API reply amounts to. Returns
    (status, reason, candidates, retry):
      "ok"        - searches ran and the reply is a complete array
      "truncated" - reply cut off; finished candidates kept; retry larger
      "failed"    - nothing usable; retry unless the model refused
    """
    if stop_reason == "refusal":
        return "failed", "model refused the request", [], False
    if searches_ok == 0:
        return "failed", "no search completed", [], True
    candidates, complete = salvage_candidates(text)
    if stop_reason == "max_tokens" or (candidates and not complete):
        return ("truncated",
                f"reply cut off, {len(candidates)} finished row(s) kept",
                candidates, True)
    if not complete:
        return "failed", "reply had no readable JSON", [], True
    return "ok", "", candidates, False


def error_status(error):
    """HTTP status carried by an API exception, or None (connection)."""
    status = getattr(error, "status_code", None)
    return status if isinstance(status, int) else None


def is_fatal_error(error):
    """Bad or unauthorized key: every unit would fail the same way."""
    return error_status(error) in (401, 403)


def is_retryable_error(error):
    """Connection trouble, rate limit or server overload: worth one retry."""
    status = error_status(error)
    return status is None or status in (408, 409, 429) or status >= 500


def merge_candidates(first, second):
    """Join two candidate lists, dropping repeats of the same event."""
    seen = set()
    merged = []
    for candidate in list(first) + list(second):
        key = (str(candidate.get("company", "")).strip().lower(),
               str(candidate.get("date", "")),
               str(candidate.get("name") or candidate.get("count")
                   or "").strip().lower())
        if key not in seen:
            seen.add(key)
            merged.append(candidate)
    return merged


def company_tokens(name):
    """Word tokens of a normalized company name."""
    return re.sub(r"[^a-z0-9 ]", " ", normalize_company(name)).split()


def same_company(first, second):
    """
    True when one name's words are all in the other: "TSMC" and "Taiwan
    Semiconductor Manufacturing Company (TSMC)", "Meta" and "Meta
    Platforms".
    """
    one, two = set(company_tokens(first)), set(company_tokens(second))
    return bool(one and two) and (one <= two or two <= one)


def collapse_repeats(candidates, category):
    """
    Several small searches often report the same event. Keep one
    candidate per company + date: the one that passes the gate, then the
    one with the higher confidence. Job categories only (milestones have
    their own name-based duplicate check).
    """
    def rank(candidate):
        try:
            confidence = int(candidate.get("confidence", 0))
        except (TypeError, ValueError):
            confidence = 0
        return (apply_gate(candidate, category).action != "drop",
                confidence)

    kept = []
    for candidate in candidates:
        for index, other in enumerate(kept):
            if (str(candidate.get("date", "")) == str(other.get("date", ""))
                    and same_company(candidate.get("company"),
                                     other.get("company"))):
                if rank(candidate) > rank(other):
                    kept[index] = candidate
                break
        else:
            kept.append(candidate)
    return kept


def searched_months(unit, today):
    """Month names a unit covers, e.g. "November 2026 or December 2026"."""
    if unit.date_range:
        start = datetime.date.fromisoformat(unit.date_range[0])
        end = datetime.date.fromisoformat(unit.date_range[1])
    else:
        start = today - datetime.timedelta(days=unit.window_days)
        end = today
    names = expand_queries(["{month} {Y}"], start, end)
    return " or ".join(names)


class RunBudget:
    """
    Run-wide limits. Once any is hit the run stops STARTING units; work
    already done is still staged and the digest still goes out.
    """

    def __init__(self, deadline_minutes=None, cost_cap=None, max_units=0,
                 clock=time.monotonic):
        self.deadline_seconds = 60 * (RUN_DEADLINE_MINUTES
                                      if deadline_minutes is None
                                      else deadline_minutes)
        self.cost_cap = RUN_COST_CAP_USD if cost_cap is None else cost_cap
        self.max_units = max_units
        self.clock = clock
        self.started = clock()
        self.totals = usage_totals({})
        self.units_run = 0
        self.failures_in_a_row = 0

    @property
    def cost(self):
        return estimate_cost(self.totals)

    def blocked(self):
        """Reason no further unit may start, or '' to carry on."""
        if self.failures_in_a_row >= MAX_CONSECUTIVE_FAILURES:
            return (f"run stopped after {MAX_CONSECUTIVE_FAILURES} failed "
                    "units in a row")
        if self.max_units and self.units_run >= self.max_units:
            return "unit limit for this run"
        if self.clock() - self.started >= self.deadline_seconds:
            return "time limit"
        if self.cost >= self.cost_cap:
            return f"spend cap (${self.cost_cap:.2f})"
        return ""

    def record(self, status, totals):
        self.units_run += 1
        add_usage(self.totals, totals)
        self.failures_in_a_row = (self.failures_in_a_row + 1
                                  if status == "failed" else 0)


def empty_coverage():
    """Per-category record of what was searched, for the digest."""
    return {"units": 0, "units_ok": 0, "queries": 0, "queries_covered": 0,
            "searches": 0, "search_errors": [], "failed": [],
            "truncated": [], "not_run": []}


def record_coverage(coverage, unit, result):
    """Fold one unit's result into its category's coverage record."""
    coverage["units"] += 1
    coverage["queries"] += len(unit.queries)
    if result is None:
        return
    coverage["searches"] += result["searches_ok"]
    coverage["search_errors"] += result["errors"]
    if result["status"] == "failed":
        coverage["failed"].append({"label": unit.label,
                                   "queries": unit.queries,
                                   "reason": result["reason"]})
        return
    coverage["units_ok"] += 1
    coverage["queries_covered"] += min(result["searches_ok"],
                                       len(unit.queries))
    if result["status"] == "truncated":
        coverage["truncated"].append({"label": unit.label,
                                      "reason": result["reason"]})


def is_index_url(url):
    """
    True when a source URL is a homepage, a news/blog index or a social
    profile rather than the page of one announcement (2026-12-08: rows
    staged with https://mistral.ai/news/ and https://x.com/OpenAINewsroom
    cannot be captured or verified).
    """
    try:
        parts = urlsplit(str(url or "").strip())
    except ValueError:
        return False
    if not parts.netloc:
        return False
    host = parts.netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    segments = [segment.split(".")[0]
                for segment in parts.path.lower().split("/") if segment]
    if host in ("x.com", "twitter.com"):
        return "status" not in segments
    if parts.query:
        return False  # e.g. /?p=123 is an article on some sites
    return all(segment in INDEX_PATH_WORDS for segment in segments)


INDEX_PATH_WORDS = {
    "news", "blog", "blogs", "research", "press", "press-releases",
    "newsroom", "announcements", "updates", "stories", "media", "index",
    "home", "latest", "en", "en-us",
}
INDEX_URL_REASON = ("source is a homepage, index page or social profile, "
                    "not the announcement itself")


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

    if is_index_url(candidate.get("source_url")):
        return GateResult("drop", "", INDEX_URL_REASON)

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
    if is_index_url(candidate.get("source_url")):
        return GateResult("drop", "", INDEX_URL_REASON)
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


# A repeat of one milestone is often dated a day or two apart by
# different sources, so dates this close count as the same time even
# across a month boundary. Tuned on the 111 staged rows of 2026-12-08:
# 3 days catches the real repeats; 7 also merged two distinct events.
ADVANCES_NEAR_DAYS = 3


# Words in a model's name that say it shipped, not which model it is.
MODEL_NAME_FILLER = {
    "release", "released", "releases", "launch", "launched", "launches",
    "announce", "announced", "announces", "introduce", "introduced",
    "introduces", "unveil", "unveiled", "unveils", "debut", "debuts",
    "general", "availability", "available", "ga", "all", "user", "users",
    "model", "models", "now",
}
MODEL_RELEASE = "model-release"


def advances_key(company, date_text, name, kind=""):
    """
    (normalized company, date, name tokens, name as written, milestone
    type) for milestone dedup. The name as written is only for naming a
    match in the digest; it is never compared.
    """
    company_norm = normalize_company(str(company or "").replace("-", " "))
    return (company_norm, str(date_text or "").strip()[:10],
            frozenset(name_tokens(name)), str(name or "").strip(),
            str(kind or "").strip().lower())


def singular(token):
    """"weights" -> "weight"; version tokens and short words unchanged."""
    if (len(token) > 3 and token.endswith("s") and not token.endswith("ss")
            and not any(char.isdigit() for char in token)):
        return token[:-1]
    return token


def model_name_core(tokens, company_words):
    """What is left of a model name without the company and filler words."""
    return {singular(token) for token in tokens
            if token not in company_words
            and token not in MODEL_NAME_FILLER
            and singular(token) not in MODEL_NAME_FILLER}


def names_repeat(tokens, other_tokens, company_words, is_model):
    """
    True when two milestone names describe the same milestone.

    The names must share a word besides the company's own name. A model
    release must then name exactly the same model once the company and
    filler words are removed, so "Claude Sonnet 4.6" and "Claude Opus
    4.6", or "GPT-5.2" and "GPT-5.2-Codex", stay two milestones. Any
    other milestone repeats when the names share at least half of the
    shorter name's words (catches "GPT-6 Sol" vs "OpenAI releases GPT-6
    Sol" when no type is known, and reworded news of one event).
    """
    overlap = tokens & other_tokens
    if not overlap - company_words:
        return False
    if is_model:
        one = model_name_core(tokens, company_words)
        return bool(one) and one == model_name_core(other_tokens,
                                                    company_words)
    return len(overlap) >= max(1, min(len(tokens), len(other_tokens)) / 2)


def company_core(name):
    """Name without its bracketed aside: "alibaba (qwen team)" -> "alibaba"."""
    head = str(name or "").split("(")[0].strip()
    return head or str(name or "")


def same_milestone_company(first, second):
    """
    True when two spellings name the same organisation: one name's words
    are all in the other ("Google" / "Google DeepMind", "Cognition" /
    "Cognition AI"), with or without a bracketed aside ("European Union
    (AI Office)" / "European Union (AI Act)").
    """
    return (same_company(first, second)
            or same_company(company_core(first), company_core(second)))


def parse_iso_date(text):
    """A date from YYYY-MM-DD text; None when it is not a real date."""
    try:
        return datetime.date.fromisoformat(str(text or "").strip()[:10])
    except ValueError:
        return None


def milestone_dates_near(first, second):
    """Same calendar month, or within ADVANCES_NEAR_DAYS of each other."""
    month = event_month(first)
    if month and month == event_month(second):
        return True
    one, two = parse_iso_date(first), parse_iso_date(second)
    if one is None or two is None:
        return False
    return abs((one - two).days) <= ADVANCES_NEAR_DAYS


def find_duplicate_advance(key, existing_keys):
    """
    The existing key this one repeats, or None. A repeat is the same
    company (see same_milestone_company), dates near each other, and
    names that describe the same milestone (see names_repeat). When
    either side is a model release the stricter model rule applies.
    """
    company, date_text, tokens = key[:3]
    if not company or not tokens:
        return None
    for other in existing_keys:
        other_company, other_date, other_tokens = other[:3]
        if not other_tokens:
            continue
        if not milestone_dates_near(date_text, other_date):
            continue
        if not same_milestone_company(company, other_company):
            continue
        company_words = (set(company_tokens(company_core(company)))
                         | set(company_tokens(company_core(other_company))))
        is_model = MODEL_RELEASE in (key[4:5] + other[4:5])
        if names_repeat(tokens, other_tokens, company_words, is_model):
            return other
    return None


def is_duplicate_advance(key, existing_keys):
    """True when `key` repeats a milestone already in `existing_keys`."""
    return find_duplicate_advance(key, existing_keys) is not None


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
    t_i = header.index("type") if "type" in header else None
    keys = set()
    for row in rows[1:]:
        cell = lambda i: row[i] if i is not None and i < len(row) else ""
        if cell(c_i):
            keys.add(advances_key(cell(c_i), cell(d_i), cell(n_i),
                                  cell(t_i)))
    return keys


def advances_keys_from_local_json():
    """Milestone dedup keys from ai-milestones.json."""
    path = os.path.join(VERIFIED_JSON_DIR, "ai-milestones.json")
    if not os.path.exists(path):
        return set()
    with open(path, encoding="utf-8") as handle:
        entries = json.load(handle)
    return {advances_key(e.get("company"), e.get("date"),
                         e.get("name") or e.get("title"),
                         milestone_kind(e))
            for e in entries if isinstance(e, dict)}


def milestone_kind(entry):
    """An entry's type; a model release if any of its types is one."""
    kinds = [entry.get("type")] + list(entry.get("types") or [])
    return MODEL_RELEASE if MODEL_RELEASE in kinds else entry.get("type")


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

def coverage_lines(coverage):
    """Digest lines saying what was searched and what was not."""
    lines = [f"  Searched: {coverage['queries_covered']} of "
             f"{coverage['queries']} queries "
             f"({coverage['units_ok']} of {coverage['units']} search "
             f"batches, {coverage['searches']} searches)"]
    for item in coverage["failed"]:
        lines.append(
            f"  ! SEARCH FAILED (this is not 'nothing found'): "
            f"{item['label']} · {item['reason']} · queries: "
            + " | ".join(item["queries"]))
    for item in coverage["truncated"]:
        lines.append(f"  ! Reply cut off: {item['label']} · "
                     f"{item['reason']}")
    by_reason = {}
    for item in coverage["not_run"]:
        by_reason.setdefault(item["reason"], []).append(item)
    for reason, items in by_reason.items():
        count = sum(len(item["queries"]) for item in items)
        lines.append(f"  ! NOT RUN ({reason}): {count} queries in "
                     f"{len(items)} batches, from {items[0]['label']} "
                     f"to {items[-1]['label']}")
    extra = sorted(set(coverage["search_errors"]))
    if extra and not coverage["failed"]:
        lines.append("  Some searches failed and were skipped: "
                     + ", ".join(extra))
    return lines


def is_incomplete(coverage):
    """True when part of a category's search did not happen."""
    return bool(coverage and (coverage["failed"] or coverage["not_run"]))


def build_digest(per_category_stats, run_date, staging_link=None,
                 run_totals=None):
    """
    Build (subject, body) for the digest email.

    per_category_stats: {category: {"new": [candidate...], "skipped": n,
                                    "gate_failed": n, "manual_capture": [..],
                                    "coverage": empty_coverage() shape}}
    run_totals: usage_totals for the whole run (adds the cost line).
    """
    total_new = sum(len(s["new"]) for s in per_category_stats.values())
    incomplete = [c for c, s in per_category_stats.items()
                  if is_incomplete(s.get("coverage"))]
    # AI Advances runs as its own workflow: name it in the subject.
    name = ("AI Advances staging" if list(per_category_stats) == ["advances"]
            else "AI Shift staging")
    subject = f"{name} — {total_new} new candidates ({run_date})"
    if incomplete:
        subject += " — INCOMPLETE, some searches failed or did not run"

    lines = []
    if total_new == 0:
        # Never report a failed search as a quiet week.
        lines.append("Nothing new, but part of the search failed or did "
                     "not run (see below)." if incomplete
                     else "Ran clean, nothing new.")
    for category, stats in per_category_stats.items():
        label = CATEGORIES[category]["tab_label"]
        lines.append(f"\n{label}: {len(stats['new'])} new, "
                     f"{stats['skipped']} skipped as duplicates, "
                     f"{stats['gate_failed']} failed the gate, "
                     f"{len(stats.get('held_no_number', []))} held "
                     "(no jobs number)")
        if stats.get("coverage"):
            lines += coverage_lines(stats["coverage"])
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
        for candidate in stats.get("low_significance", []):
            lines.append(
                "  ~ Left out, low significance: "
                f"{candidate.get('date', '?')} · "
                f"{candidate.get('company', '?')} · "
                f"{candidate.get('name', '')} · "
                f"{candidate.get('source_url', '')}")
        for item in stats.get("skipped_repeats", []):
            candidate = item["candidate"]
            lines.append(
                "  = Skipped as a repeat: "
                f"{candidate.get('date', '?')} · "
                f"{candidate.get('company', '?')} · "
                f"{candidate.get('name', '')} · "
                f"{candidate.get('source_url', '')} "
                f"(matches: {item['matched']})")
        for item in stats.get("gate_failures", []):
            lines.append(
                f"  x Failed the gate: {item['date']} · {item['company']} "
                f"· {item['reason']} · {item['source_url']}")
        for item in stats.get("manual_capture", []):
            lines.append(f"  ! Needs Manual Capture: {item}")
    if run_totals is not None:
        lines.append(
            f"\nRun cost (estimate at list prices): "
            f"${estimate_cost(run_totals):.2f} · "
            f"{run_totals['input']:,} input / {run_totals['output']:,} "
            f"output tokens · {run_totals['searches']} searches · "
            f"cap ${RUN_COST_CAP_USD:.2f}")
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
  "source_url": primary source URL: the page of the specific article,
      filing or announcement. Never a homepage, a news or blog index
      page, or a social-media profile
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
  "denial_found": true/false - true if you found the company explicitly
      denying that AI drove the decision (use a spare search to check for
      "<company> denies AI layoffs" when the budget allows)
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
  "significance": exactly one of:
      "high"   - a major lab's flagship model release, a landmark law or
                 ruling taking effect, a deal or funding round of $1
                 billion or more, a major acquisition
      "medium" - a notable new model, product, law, deal or partnership
                 that a reader following AI would expect on a timeline
      "low"    - everything else: routine or incremental updates, a
                 regional rollout of an existing product, statements,
                 speeches, calls for regulation, testimony, reports,
                 requests, rumours, follow-up coverage of an earlier event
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


def build_unit_prompt(unit, today):
    """The full prompt for one unit (pure: no network)."""
    query_block = "\n".join(f"- {q}" for q in unit.queries)
    extra = CATEGORY_EXTRA_FIELDS.get(unit.category, "")
    domain_note = ""
    if unit.domains:
        domain_note = ("\nSearches in this request only return pages from: "
                       + ", ".join(unit.domains) + ".")
    return f"""You are a precise research assistant feeding a human-reviewed
tracker of AI's economic impact. Today is {today.isoformat()}.

Task: using web search, find
{CATEGORY_TASK[unit.task_key]}.

{recency_rule(unit.window_days, unit.date_range)}

Search queries for this request (run each one once; record which query
surfaced each candidate). Search results favour evergreen tracker and
explainer pages: when a query names no date, add the month and year
being searched ({searched_months(unit, today)}) to it.
{query_block}

Search budget: at most {unit.max_uses} searches in this request. Run the
{len(unit.queries)} queries above first, then spend what is left on
follow-ups for promising finds (the primary source, or a company
denial). Never issue more than {unit.max_uses} searches: extra searches
fail.{domain_note}

Rules:
- Only factual, source-attributed findings. Never speculate or fabricate
  numbers. Preserve hedged phrasing verbatim.
- One candidate object per distinct event. Merge repeat coverage of the
  same event into one candidate with the best primary source.
- Only report what the search results in this request support. If the
  searches return nothing that qualifies, output an empty array.
{CANDIDATE_FIELDS_COMMON}{extra}
Output: a single JSON array of candidate objects (an empty array [] if
nothing qualifies), inside a ```json fenced block, and nothing else after
the block."""


def unit_max_tokens(unit):
    """Reply budget for a unit's first attempt."""
    return (ADVANCES_MAX_OUTPUT_TOKENS if unit.category == "advances"
            else MAX_OUTPUT_TOKENS)


def response_dict(response):
    """An SDK response (or a test fake) as a plain dict."""
    if isinstance(response, dict):
        return response
    if hasattr(response, "to_dict"):
        return response.to_dict()
    return response.model_dump()


def call_model(client, unit, prompt, max_tokens):
    """
    One model turn for a unit, resumed if the server pauses it.
    Returns (content blocks as dicts, usage_totals, stop_reason).

    Streaming is required in practice: a non-streaming request with
    server-side searches routinely exceeds the SDK's HTTP timeout and is
    then retried silently (2026-08-11 dry run burned 45 minutes that way).
    """
    messages = [{"role": "user", "content": prompt}]
    assistant_content = []
    blocks = []
    totals = usage_totals({})
    stop_reason = None
    for _resume in range(PAUSE_TURN_MAX_RESUMES + 1):
        with client.messages.stream(
            model=ANTHROPIC_MODEL,
            max_tokens=max_tokens,
            tools=[search_tool(unit.max_uses, unit.domains)],
            messages=messages,
        ) as stream:
            response = stream.get_final_message()
        data = response_dict(response)
        blocks += data.get("content") or []
        add_usage(totals, usage_totals(data.get("usage")))
        stop_reason = data.get("stop_reason")
        if stop_reason != "pause_turn":
            break
        # Resume a paused turn by sending the assistant content back
        # unchanged, with no extra user message.
        assistant_content += list(getattr(response, "content", None)
                                  or data.get("content") or [])
        messages = [{"role": "user", "content": prompt},
                    {"role": "assistant", "content": assistant_content}]
    return blocks, totals, stop_reason


def trim_for_dump(value, limit=400):
    """Copy a response structure with long strings shortened (dry runs)."""
    if isinstance(value, str):
        return value if len(value) <= limit else (
            value[:limit] + f"...[{len(value) - limit} more chars]")
    if isinstance(value, list):
        return [trim_for_dump(item, limit) for item in value]
    if isinstance(value, dict):
        return {key: trim_for_dump(item, limit)
                for key, item in value.items()}
    return value


def run_unit(client, unit, today=None, sleep=time.sleep, raw_log=None):
    """
    Run one unit to a settled result, with at most one retry:

      {"status": "ok" | "truncated" | "failed", "reason": str,
       "candidates": [...], "searches_ok": n, "errors": [codes],
       "totals": usage_totals}

    Nothing here raises for an ordinary failure (failed search, API
    overload, cut-off reply): the unit is marked and the run goes on.
    Only a rejected API key raises, since every unit would fail.
    """
    today = today or datetime.date.today()
    prompt = build_unit_prompt(unit, today)
    max_tokens = unit_max_tokens(unit)
    totals = usage_totals({})
    kept = []            # finished rows from a cut-off first attempt
    searches_ok, errors = 0, []
    status, reason = "failed", "not run"
    for attempt in (1, 2):
        started = time.monotonic()
        try:
            blocks, used, stop_reason = call_model(client, unit, prompt,
                                                   max_tokens)
        except Exception as error:  # noqa: BLE001 - isolate every unit
            if is_fatal_error(error):
                raise
            status = "failed"
            reason = (f"API error: {type(error).__name__}: "
                      f"{' '.join(str(error).split())[:200]}")
            retry = is_retryable_error(error)
            print(f"  [{unit.label}] attempt {attempt}: {reason}",
                  flush=True)
        else:
            add_usage(totals, used)
            found = summarize_search_blocks(blocks, used["searches"])
            searches_ok = max(searches_ok, found["ok"])
            errors += found["errors"]
            text = "".join(str(block.get("text", "")) for block in blocks
                           if block.get("type") == "text")
            status, reason, candidates, retry = judge_unit(
                stop_reason, found["ok"], text)
            if status == "failed" and found["errors"]:
                reason += " (" + ", ".join(sorted(set(found["errors"]))) + ")"
            kept = merge_candidates(kept, candidates)
            if raw_log is not None:
                raw_log.append({"unit": unit.label, "attempt": attempt,
                                "stop_reason": stop_reason, "usage": used,
                                "status": status, "reason": reason,
                                "content": trim_for_dump(blocks)})
            print(f"  [{unit.label}] attempt {attempt}: {status} in "
                  f"{time.monotonic() - started:.0f}s "
                  f"(stop={stop_reason}, searches ok={found['ok']}, "
                  f"search errors={found['errors'] or 'none'}, "
                  f"input={used['input']}, output={used['output']}, "
                  f"cache read={used['cache_read']}, "
                  f"cache write={used['cache_write']}, "
                  f"rows={len(candidates)})", flush=True)
            if status != "ok" and text:
                # Keep the model's own words so a bad unit can be
                # diagnosed from the run log.
                print(f"  [{unit.label}] model said: "
                      f"{' '.join(text.split())[:600]}", flush=True)
        if status == "ok" or not retry or attempt == 2:
            break
        if status == "truncated":
            max_tokens = min(max_tokens * 2, OUTPUT_TOKENS_CEILING)
        else:
            sleep(RETRY_WAIT_SECONDS)
    # A retry that failed outright must not lose rows the first attempt
    # finished before it was cut off.
    if status == "failed" and kept:
        status = "truncated"
        reason = f"reply cut off, {len(kept)} finished row(s) kept"
    return {"status": status, "reason": reason, "candidates": kept,
            "searches_ok": searches_ok, "errors": errors, "totals": totals}


def research_units(client, units, budget, coverage, raw_log=None,
                   today=None):
    """
    Run a category's units in order, one at a time, within the run
    budget. Returns the raw candidates; fills `coverage` for the digest.
    """
    candidates = []
    for unit in units:
        blocked = budget.blocked()
        if blocked:
            record_coverage(coverage, unit, None)
            coverage["not_run"].append({"label": unit.label,
                                        "queries": unit.queries,
                                        "reason": blocked})
            continue
        result = run_unit(client, unit, today=today, raw_log=raw_log)
        budget.record(result["status"], result["totals"])
        record_coverage(coverage, unit, result)
        candidates += result["candidates"]
    skipped = len(coverage["not_run"])
    if skipped:
        print(f"  {skipped} unit(s) not run: "
              f"{coverage['not_run'][0]['reason']}", flush=True)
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
        # Owner ruling 2026-12-08: only high and medium significance
        # stage (a week's dry run produced 31 rows). Low ones are listed
        # in the digest, not staged. A missing rating still stages.
        if str(candidate.get("significance", "")).strip().lower() == "low":
            stats.setdefault("low_significance", []).append(candidate)
            continue
        key = advances_key(candidate.get("company"), candidate.get("date"),
                           candidate.get("name"), candidate.get("type"))
        match = find_duplicate_advance(key, existing_keys)
        if match is not None:
            # Name the row it repeats so a wrong match can be spotted.
            stats["skipped"] += 1
            stats.setdefault("skipped_repeats", []).append(
                {"candidate": candidate,
                 "matched": f"{match[1]} · {match[0]} · {match[3]}"})
            print(f"    repeat skipped: {candidate.get('date', '?')} · "
                  f"{candidate.get('company', '?')} · "
                  f"{candidate.get('name', '')}", flush=True)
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
    parser.add_argument("--max-units", type=int, default=0,
                        help="Run at most N search batches in total "
                             "(0 = no limit). Use 1 for a cheap probe.")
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
    budget = RunBudget(max_units=args.max_units)
    # Dry runs keep each raw reply (long strings shortened) so the
    # response shape and token use can be inspected from the artifact.
    raw_log = [] if args.dry_run else None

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
                 "manual_capture": [], "coverage": empty_coverage()}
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

        units = plan_units(category, queries, args.window, date_range)
        print(f"  {len(units)} search batch(es) of up to {UNIT_QUERIES} "
              "queries")
        candidates = research_units(client, units, budget,
                                    stats["coverage"], raw_log=raw_log)
        print(f"  model returned {len(candidates)} raw candidate(s); "
              f"run so far: ${budget.cost:.2f} estimated")
        outside = [c for c in candidates if not in_date_range(c, date_range)]
        if outside:
            print(f"  dropped {len(outside)} outside the date range")
            candidates = [c for c in candidates
                          if in_date_range(c, date_range)]
        if not is_advances:
            before = len(candidates)
            candidates = collapse_repeats(candidates, category)
            if len(candidates) < before:
                print(f"  merged {before - len(candidates)} repeat(s) of "
                      "the same company and date")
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
                "low_significance": stats.get("low_significance", []),
                "skipped_repeats": stats.get("skipped_repeats", []),
                "coverage": stats["coverage"],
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
    subject, body = build_digest(per_category_stats, run_date, staging_link,
                                 run_totals=budget.totals)
    print(f"Run totals: {budget.totals} · estimated "
          f"${budget.cost:.2f} · {budget.units_run} batch(es) run")

    if args.dry_run:
        os.makedirs(os.path.dirname(DRY_RUN_OUT), exist_ok=True)
        all_dry_run_candidates["run"] = {
            "totals": budget.totals,
            "estimated_cost_usd": round(budget.cost, 4),
            "units_run": budget.units_run}
        with open(DRY_RUN_OUT, "w", encoding="utf-8") as handle:
            json.dump(all_dry_run_candidates, handle, indent=2,
                      ensure_ascii=False)
        with open(RAW_RESPONSES_OUT, "w", encoding="utf-8") as handle:
            json.dump(raw_log, handle, indent=2, ensure_ascii=False)
        print(f"\nDry run: candidates written to {DRY_RUN_OUT}")
        print(f"Raw replies written to {RAW_RESPONSES_OUT}")
        print("\n--- Would-be digest ---")
        print(f"Subject: {subject}\n\n{body}")
    else:
        send_digest(subject, body)
        print(f"\n{subject}")


if __name__ == "__main__":
    main()
