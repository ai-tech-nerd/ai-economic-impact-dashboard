#!/usr/bin/env python3
"""
publish.py - Workflow B: publish Approved staging rows to the dashboard.

Two phases, so nothing is half-published (plan §6):

  build     Read the staging sheet; for each row with Approval =
            "Approved" and no "Published" stamp: validate it, capture the
            source (screenshot + excerpt), write the dashboard JSON entry,
            the excerpt archive page, the manifest and neighbour nav, and
            bump meta.json. Writes NO sheet cells. Records what it did in
            automation/out/publish-plan.json.
            The workflow then validates categories, commits, pushes and
            starts the deploy.

  finalize  Runs only after the push succeeded. Appends each published
            row to the live tracker sheet (skipping rows already there)
            and stamps the staging rows (Published / Needs Edit / Needs
            Manual Capture). Re-running is safe.

Code owns every value it knows (ids, dates, counts, URLs, categories,
mode, creation type, future-estimate flag); the model (Sonnet, no web
search, capped) writes only descriptive text: company display name,
industry, region, country, description, source title/publisher. A model
description that introduces a number not present in the row or source
text is discarded in favour of the reviewed Reason/Context text.

Environment (never hardcode):
  GOOGLE_SA_KEY, SHEET_STAGING_ID, SHEET_TRACKER_ID  - Sheets access
  ANTHROPIC_API_KEY                                  - descriptive fields
  PUBLISH_MODEL (default claude-sonnet-5)

Usage:
  python3 automation/publish.py build [--dry-run] [--limit N] [--only TEXT]
  python3 automation/publish.py finalize
"""

import argparse
import datetime
import html
import json
import os
import re
import shutil
import sys
import tempfile
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from research import (  # noqa: E402
    a1_tab, extract_json, get_sheets_service, list_tabs, normalize_company,
    read_tab_rows, retry_transport,
)
from staging_schema import JOB_CATEGORIES, split_categories  # noqa: E402

# ============================================================
# CONSTANTS
# ============================================================

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERIFIED_DIR = os.path.join(REPO_ROOT, "public", "data", "verified")
ARCHIVE_DIR = os.path.join(REPO_ROOT, "public", "data", "source-archive")
MANIFEST_PATH = os.path.join(ARCHIVE_DIR, "archive-manifest.json")
META_PATH = os.path.join(VERIFIED_DIR, "meta.json")
# One line per timeline company or jurisdiction: ID, display name, other
# spellings. Read here for company IDs and by the site for names.
COMPANY_REGISTRY_PATH = os.path.join(REPO_ROOT, "src", "data",
                                     "company-registry.json")
MANUAL_CAPTURE_DIR = os.path.join(REPO_ROOT, "automation", "manual-captures")
PLAN_PATH = os.path.join(REPO_ROOT, "automation", "out", "publish-plan.json")
SITE = "https://aishift.michaelkristof.com"

PUBLISH_MODEL = os.environ.get("PUBLISH_MODEL", "claude-sonnet-5")
PUBLISH_MAX_TOKENS = int(os.environ.get("PUBLISH_MAX_TOKENS", "1500"))

# Display labels for the tracker sheet's Category column; mirrors
# JOB_TYPE_LABELS in src/utils/constants.ts.
CATEGORY_LABELS = {
    "operations": "Operations",
    "administrative": "Administrative & Back Office",
    "company-wide": "Company-wide / Mixed",
    "engineering-technology": "Engineering & Technology",
    "hr-recruiting": "HR & Recruiting",
    "sales-marketing": "Sales & Marketing",
    "customer-support": "Customer Support",
    "finance-accounting": "Finance & Accounting",
    "product-design": "Product & Design",
    "content-data": "Content & Data Work",
    "management": "Management",
    "legal": "Legal",
    "manufacturing-field": "Manufacturing & Field Work",
}

REGIONS = ["North America", "Europe", "Asia", "Asia-Pacific", "Middle East",
           "South America", "Africa", "Oceania", "Global"]

# Per staging tab: aliases, JSON file, id prefix, archive suffix/tab/type,
# the count column, and the live tracker tab aliases.
TABS = {
    "losses": {
        "aliases": ["AI Job Losses Tracker", "AI Job Losses"],
        "json": "job-displacement-events.json", "id_prefix": "evt-",
        "id_width": 3, "dir_suffix": "", "manifest_tab": "main",
        "manifest_type": "layoff", "date_col": "Date",
        "count_col": "Number of Jobs",
        "tracker": ["AI Job Losses Tracker", "AI Job Losses"],
    },
    "planned": {
        "aliases": ["Planned/Announced", "Planned_Announced"],
        "json": "planned-layoffs.json", "id_prefix": "plan-",
        "id_width": 3, "dir_suffix": "-planned", "manifest_tab": "planned",
        "manifest_type": "planned", "date_col": "Date Announced",
        "count_col": "Jobs Announced/Planned",
        "tracker": ["Planned/Announced", "Planned_Announced"],
    },
    "created": {
        "aliases": ["AI Job Creation"],
        "json": "ai-job-creation.json", "id_prefix": "create-",
        "id_width": 3, "dir_suffix": "-created", "manifest_tab": "created",
        "manifest_type": "created", "date_col": "Date",
        "count_col": "Number of Jobs", "tracker": ["AI Job Creation"],
    },
    "never": {
        "aliases": ["Jobs Never Created"],
        "json": "jobs-never-created.json", "id_prefix": "never-",
        "id_width": 3, "dir_suffix": "-never", "manifest_tab": "never",
        "manifest_type": "never-created", "date_col": "Date",
        "count_col": "Jobs Never Created", "tracker": ["Jobs Never Created"],
    },
    "advances": {
        "aliases": ["AI Advances"],
        "json": "ai-milestones.json", "id_prefix": "ms-", "id_width": 3,
        "date_col": "Date", "count_col": None,
        "tracker": [],  # the tracker sheet has no milestones tab
    },
}

# Planned staging Status -> planned-layoffs.json status.
PLANNED_STATUS_MAP = {"hiring freeze": "hiring-freeze"}

# Text that marks a bot wall / paywall instead of the article.
BLOCK_MARKERS = [
    "are you a robot", "captcha", "access denied", "verify you are human",
    "enable javascript and cookies", "subscribe to continue",
    "unusual traffic", "request blocked", "403 forbidden",
]
CONSENT_BUTTONS = [
    "Accept all", "Accept All", "Accept", "I agree", "I Agree", "Agree",
    "Allow all", "Got it", "OK", "Reject all", "Only necessary",
    "Kun nødvendige", "Alle ablehnen",
]
MIN_ARTICLE_CHARS = 600
EXCERPT_MAX_WORDS = 75


# ============================================================
# PURE HELPERS (unit-tested in tests/test_publish.py)
# ============================================================

def today_central():
    """Today's date in the owner's time zone (America/Chicago)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(ZoneInfo("America/Chicago")).date()
    except Exception:  # zoneinfo data missing: UTC-6 is close enough
        return (datetime.datetime.utcnow() - datetime.timedelta(hours=6)).date()


def normalize_date(text):
    """
    ISO date from a sheet cell: 'YYYY-MM-DD', or a Sheets serial number
    (a cell without a date format shows e.g. 46325 = 2026-10-30).
    Returns None when unparseable.
    """
    value = str(text or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            datetime.date.fromisoformat(value)
            return value
        except ValueError:
            return None
    if re.fullmatch(r"\d{5}", value):
        base = datetime.date(1899, 12, 30)
        return (base + datetime.timedelta(days=int(value))).isoformat()
    # US-style display format (tracker cells): M/D/YYYY.
    match = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", value)
    if match:
        try:
            return datetime.date(int(match.group(3)), int(match.group(1)),
                                 int(match.group(2))).isoformat()
        except ValueError:
            return None
    return None


def parse_count(text):
    """
    Integer jobs count from a staging cell, or None.

    Accepts exactly one number with optional hedge words ("about 400
    FTEs", "~1,200", "up to 300"). Rejects percents and ranges/multiple
    numbers: those need a reviewed single figure (never estimated here;
    DECISION-018 estimates are the owner's call).
    """
    value = str(text or "").strip()
    if not value or "%" in value:
        return None
    numbers = re.findall(r"\d[\d,]*(?:\.\d+)?", value)
    if len(numbers) != 1:
        return None
    try:
        number = float(numbers[0].replace(",", ""))
    except ValueError:
        return None
    if number != int(number) or number <= 0:
        return None
    return int(number)


def slugify(text):
    """Lowercase, ASCII letters/digits joined by single hyphens."""
    value = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower())
    return value.strip("-")


def next_id(entries, prefix, width=3):
    """Next sequential id for `prefix` (ignores ids like ms-b001)."""
    pattern = re.compile(rf"^{re.escape(prefix)}(\d+)$")
    numbers = [int(m.group(1)) for e in entries
               if (m := pattern.match(str(e.get("id", ""))))]
    return f"{prefix}{(max(numbers) + 1 if numbers else 1):0{width}d}"


def json_dump_like(original_text, data):
    """
    Serialize `data` the way the original file was written: indent=2,
    ensure_ascii only if the file had no raw non-ASCII characters, and
    the same trailing-newline convention (CLAUDE.md lesson 2026-10-02).
    """
    ensure_ascii = all(ord(ch) < 128 for ch in original_text)
    text = json.dumps(data, indent=2, ensure_ascii=ensure_ascii)
    if original_text.endswith("\n"):
        text += "\n"
    return text


def row_dict(header, row):
    """{header: cell} for one sheet row (missing cells = "")."""
    return {name.strip(): (row[i].strip() if i < len(row) else "")
            for i, name in enumerate(header)}


def is_published(status):
    return str(status or "").strip().lower().startswith("published")


def numbers_in(text):
    """Set of digit strings (commas removed) appearing in text."""
    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*", str(text))}


def description_is_grounded(description, *sources):
    """
    True when every number in the model's description also appears in
    the reviewed row or source text (guards against invented figures).
    """
    allowed = set()
    for source in sources:
        allowed |= numbers_in(source)
    return numbers_in(description) <= allowed


def validate_row(kind, row):
    """
    Check an Approved staging row has everything publish needs.
    Returns (problems, parsed) where parsed holds the code-owned values.
    """
    config = TABS[kind]
    problems = []
    parsed = {}

    parsed["date"] = normalize_date(row.get(config["date_col"]))
    if not parsed["date"]:
        problems.append(f"{config['date_col']} is not a date")
    if not row.get("Company"):
        problems.append("Company is blank")
    url = row.get("Source Link", "")
    if not url.startswith("http"):
        problems.append("Source Link is not a URL")
    parsed["url"] = url

    if config["count_col"]:
        parsed["count"] = parse_count(row.get(config["count_col"]))
        if parsed["count"] is None:
            problems.append(f"{config['count_col']} must be one whole number "
                            "(no %, ranges or several numbers)")

    if kind in ("losses", "planned"):
        slugs = split_categories(row.get("Category"))
        bad = [s for s in slugs if s not in JOB_CATEGORIES]
        if not slugs or bad:
            problems.append("Category must be one or more of the 13 "
                            "categories" + (f" (not {', '.join(bad)})"
                                            if bad else ""))
        parsed["job_types"] = slugs
        mode = row.get("Mode", "").lower()
        if mode not in ("software", "robotics"):
            problems.append("Mode must be software or robotics")
        parsed["mode"] = mode
    if kind == "planned":
        already = row.get("Jobs Already Cut", "")
        parsed["already_cut"] = parse_count(already) if already.strip() \
            not in ("", "0") else 0
        if parsed["already_cut"] is None:
            problems.append("Jobs Already Cut must be blank or one number")
    if kind == "created":
        creation_type = row.get("Creation Type", "").lower()
        if creation_type not in ("ai-adoption-roles", "support"):
            problems.append("Creation Type must be ai-adoption-roles or "
                            "support")
        parsed["creation_type"] = creation_type
    if kind == "never":
        future = row.get("Future Estimate", "").lower()
        if future not in ("yes", "no"):
            problems.append("Future Estimate must be yes or no")
        parsed["is_projection"] = future == "yes"
        mode = row.get("Mode", "").lower()
        if mode not in ("software", "robotics"):
            problems.append("Mode must be software or robotics")
        parsed["mode"] = mode
        if not row.get("Estimate Basis"):
            problems.append("Estimate Basis is blank")
    if kind == "advances":
        if row.get("Type", "") not in ("breakthrough", "company-launch",
                                       "model-release", "regulation",
                                       "partnership", "acquisition"):
            problems.append("Type must be one of the six milestone types")
        if row.get("Significance", "").lower() not in ("high", "medium",
                                                         "low"):
            problems.append("Significance must be high, medium or low")
        if not row.get("Name"):
            problems.append("Name is blank")
    return problems, parsed


def company_slug_map(*entry_lists):
    """normalized display name / slug -> existing company slug."""
    mapping = {}
    for entries in entry_lists:
        for entry in entries:
            slug = entry.get("company")
            if not slug:
                continue
            mapping.setdefault(normalize_company(slug.replace("-", " ")), slug)
            if entry.get("companyName"):
                mapping.setdefault(normalize_company(entry["companyName"]),
                                   slug)
    return mapping


def resolve_company_slug(name, mapping):
    """Reuse an existing slug for a known company, else slugify."""
    key = normalize_company(name)
    if key in mapping:
        return mapping[key]
    # "Vodafone Germany (Vodafone Deutschland)" -> try the part before "(".
    short = normalize_company(re.sub(r"\(.*?\)", "", name))
    return mapping.get(short) or slugify(re.sub(r"\(.*?\)", "", name) or name)


# ------------------------------------------------------------
# AI Advances: company IDs (company reference file)
# ------------------------------------------------------------
# The timeline groups and filters milestones by `company`, so a staged
# Company cell has to land on the ID the timeline already uses. The
# staged text is never edited for this (it also feeds research's repeat
# check). IDs, display names and other spellings live in
# src/data/company-registry.json, which the site reads too.
#
# Filing rules (owner-confirmed 2026-12-09):
#   - a name, ID or listed spelling in the file -> that ID
#   - government bodies -> their jurisdiction ("us", "eu", "uk"), the
#     way earlier entries were filed (ms-144, ms-285, ms-295)
#   - joint rows -> the first-named company, when it is in the file
#   - anything else is a new company and gets a line in the file

REGISTRY_KINDS = ("company", "jurisdiction")
REGISTRY_KEYS = ("id", "name", "kind", "aliases", "added")


def dump_company_registry(entries):
    """
    The reference file's text: a JSON array with one entry per line, so
    it reads as a list and a new company is a one-line diff.
    """
    lines = []
    for entry in entries:
        ordered = {key: entry[key] for key in REGISTRY_KEYS if key in entry}
        ordered.update({k: v for k, v in entry.items() if k not in ordered})
        lines.append("  " + json.dumps(ordered, ensure_ascii=False))
    return "[\n" + ",\n".join(lines) + "\n]\n"


def load_company_registry(path=None):
    """Entries of the company reference file (list of dicts)."""
    with open(path or COMPANY_REGISTRY_PATH, encoding="utf-8") as handle:
        return json.load(handle)


def company_registry_lookup(entries):
    """
    normalized text -> ID, for every listed spelling, ID and display
    name. Spellings win over IDs ("US Government" is listed under `us`,
    not the old `us-government` ID) and IDs over names; within one kind
    the first entry wins ("United States" is `us`, which is listed
    before `us-government`).
    """
    lookup = {}
    for entry in entries:
        for alias in entry.get("aliases", []):
            lookup.setdefault(normalize_company(alias), entry["id"])
    for entry in entries:
        lookup.setdefault(normalize_company(entry["id"].replace("-", " ")),
                          entry["id"])
    for entry in entries:
        lookup.setdefault(normalize_company(entry["name"]), entry["id"])
    return lookup


# Jurisdiction rules for government names the file cannot list in
# advance. A name matches when it is one of `starts` exactly ("United
# States"), or starts with one and, where `needs` is set, also contains
# one of those words ("U.S. Department of Commerce" is the US
# government; "U.S. Steel" is not).
MILESTONE_GOVERNMENT_WORDS = {
    "department", "congress", "senate", "house", "bureau", "commission",
    "agency", "office", "administration", "government", "court",
}
MILESTONE_JURISDICTION_RULES = [
    {"slug": "us", "starts": ("u s", "us", "united states"),
     "needs": MILESTONE_GOVERNMENT_WORDS},
    {"slug": "uk", "starts": ("u k", "uk", "united kingdom"),
     "needs": MILESTONE_GOVERNMENT_WORDS},
    {"slug": "eu", "starts": ("european union", "european commission",
                              "eu"), "needs": None},
    # Declarations signed by several governments have no single owner.
    {"slug": "international", "starts": ("governments of",),
     "needs": None},
]

# What separates the companies of a joint row ("OpenAI and Anthropic",
# "Meta Platforms / Sierra", "OpenAI, Microsoft, Nvidia, Notion").
JOINT_NAME_SPLIT = re.compile(r"\s+and\s+|\s*/\s*|\s*,\s*|\s*\+\s*", re.I)
# A corporate suffix after a comma is not a second company ("F5, Inc.").
TRAILING_SUFFIX = re.compile(
    r",?\s+(inc|corp|corporation|ltd|llc|plc)\.?$", re.I)
GOVERNMENT_OF = re.compile(r"^governments? of (the )?", re.I)


def milestone_company_core(name):
    """Company text before its first bracket: "Alibaba (Qwen)" -> "Alibaba"."""
    text = str(name or "")
    return text.split("(")[0].strip() or text.strip()


def milestone_company_display(name):
    """Core name without a trailing corporate suffix: "F5, Inc." -> "F5"."""
    return TRAILING_SUFFIX.sub("", milestone_company_core(name)).strip()


def resolve_milestone_company(name, mapping, lookup):
    """
    Company ID for an AI Advances row, or None when the row must wait.

    Order: the reference file (full text, then the text before the
    first bracket); the jurisdiction rules; "Government of X" as X; for
    a joint name, its first-named company when that is in the file
    (None otherwise: a joint name is never added as a company); then
    the shared resolver on the text before the first bracket (an ID
    from the job data when the name is known there, else a slug of the
    name). `lookup` comes from company_registry_lookup. Job tabs do not
    use this.
    """
    core = milestone_company_core(name)
    for candidate in (name, core):
        slug = lookup.get(normalize_company(candidate))
        if slug:
            return slug
    key = normalize_company(core)
    words = set(key.split())
    for rule in MILESTONE_JURISDICTION_RULES:
        if key in rule["starts"]:
            return rule["slug"]
        starts = any(key.startswith(start + " ") for start in rule["starts"])
        if starts and (rule["needs"] is None or words & rule["needs"]):
            return rule["slug"]
    # "Government of Vietnam" -> "vietnam" (or the country's existing ID).
    country = normalize_company(GOVERNMENT_OF.sub("", core))
    if country and country != key:
        return lookup.get(country) or slugify(country) or None
    display = milestone_company_display(name)
    parts = [part for part in JOINT_NAME_SPLIT.split(display) if part]
    if len(parts) > 1:
        return lookup.get(normalize_company(parts[0]))
    # A name with no Latin letters or digits has no slug: the row waits.
    return resolve_company_slug(display, mapping) or None


def new_registry_entry(slug, name, today):
    """The line publish adds for a company the reference file lacks."""
    core = milestone_company_core(name)
    if GOVERNMENT_OF.match(core):
        return {"id": slug, "name": GOVERNMENT_OF.sub("", core).strip(),
                "kind": "jurisdiction", "aliases": [],
                "added": f"publish {today}"}
    return {"id": slug, "name": milestone_company_display(name),
            "kind": "company", "aliases": [], "added": f"publish {today}"}


def unique_dir_name(date, company, suffix, existing):
    """YYYY-MM-DD-company[-suffix], de-duplicated against existing dirs."""
    base = f"{date}-{slugify(re.sub(r'[(].*?[)]', '', company))}{suffix}"
    name, counter = base, 2
    while name in existing:
        name = f"{base}-{counter}"
        counter += 1
    return name


def insert_manifest_entry(manifest, entry):
    """
    Insert into the newest-first manifest; a new entry goes before
    existing entries with the same date. Returns its index.
    """
    index = 0
    while index < len(manifest) and manifest[index]["date"] > entry["date"]:
        index += 1
    manifest.insert(index, entry)
    return index


def nav_html(manifest, index, names):
    """
    The <nav class="event-nav"> block for manifest[index]: prev = the
    next-older entry (index + 1), next = the next-newer one (index - 1),
    matching the existing pages.
    """
    links = []
    if index + 1 < len(manifest):
        older = manifest[index + 1]
        links.append(f'<a href="../{older["dir_name"]}/" class="prev">'
                     f'&larr; {html.escape(names(older))}</a>')
    if index - 1 >= 0:
        newer = manifest[index - 1]
        links.append(f'<a href="../{newer["dir_name"]}/" class="next">'
                     f'{html.escape(names(newer))} &rarr;</a>')
    return ('<nav class="event-nav">\n      ' + "".join(links)
            + "\n    </nav>")


NAV_RE = re.compile(r'<nav class="event-nav">.*?</nav>', re.DOTALL)


def replace_nav(page_html, new_nav):
    """Swap the nav block in an archive page (unchanged if none found)."""
    return NAV_RE.sub(lambda _m: new_nav, page_html, count=1)


def make_excerpt(paragraphs, max_words=EXCERPT_MAX_WORDS):
    """
    Verbatim opening excerpt of at most `max_words` words: whole
    paragraphs, then the last one cut at a sentence end that fits.
    Returns "" when nothing usable.
    """
    words_used = 0
    parts = []
    seen = set()
    for paragraph in paragraphs:
        text = " ".join(str(paragraph).split())
        # Pages often repeat the standfirst as the first paragraph, with
        # small wording changes: treat the same opening words as a repeat.
        opening = " ".join(text.lower().split()[:10])
        if len(text) < 40 or opening in seen:
            continue
        seen.add(opening)
        words = text.split()
        if words_used + len(words) <= max_words:
            parts.append(text)
            words_used += len(words)
            continue
        room = max_words - words_used
        sentences = re.split(r"(?<=[.!?])\s+", text)
        kept = []
        for sentence in sentences:
            count = len(sentence.split())
            if count > room:
                break
            kept.append(sentence)
            room -= count
        if kept:
            parts.append(" ".join(kept))
        break
    return " ".join(parts)


def display_date(iso_date):
    """'2026-10-08' -> 'Oct 8, 2026'."""
    day = datetime.date.fromisoformat(iso_date)
    return f"{day.strftime('%b')} {day.day}, {day.year}"


def long_date(day):
    """date -> 'December 8, 2026'."""
    return f"{day.strftime('%B')} {day.day}, {day.year}"


def render_archive_page(page):
    """
    Excerpt-only archive page matching the existing layout
    (2026-10-08-honeybook). `page` keys: company, date, jobs, category,
    type, details, source_url, headline, published, excerpt,
    screenshot_file, archived_on, nav, meta_description.
    """
    e = html.escape
    domain = urlparse(page["source_url"]).netloc.replace("www.", "")
    if page["excerpt"]:
        body = (f'        <p>“{e(page["excerpt"])}”</p>\n'
                '        <p><em>Excerpt shown for provenance. Read the full '
                'article at the source link above.</em></p>')
    else:
        body = ('        <p><em>The source blocks automated access, so no '
                'excerpt is shown. See the screenshot and the source link '
                'above.</em></p>')
    headline = (f'      <h2 class="article-headline">{e(page["headline"])}'
                '</h2>\n' if page["headline"] else "")
    published = (f'    <div class="article-published">Published: '
                 f'{e(page["published"])}</div>\n' if page["published"]
                 else "")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{e(page["company"])} -- AI Job Loss Source Archive</title>
<meta name="description" content="{e(page["meta_description"])}">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">
<link rel="stylesheet" href="../style.css">
</head>
<body>

<header class="site-header">
  <div class="container">
    <div class="site-title">
      <span class="icon">&#9646;</span>
      <a href="/">AI Job Loss -- Source Archive</a>
    </div>
    <div class="header-meta">Event detail</div>
  </div>
</header>

<main class="event-page">
  <div class="container">
    <a href="/" class="back-link">&larr; Back to dashboard</a>

    <h1 class="event-heading">{e(page["company"])}</h1>

    <div class="meta-grid">
      <div class="meta-item">
        <span class="meta-label">Date</span>
        <span class="meta-value">{e(display_date(page["date"]))}</span>
      </div>
      <div class="meta-item">
        <span class="meta-label">Jobs Affected</span>
        <span class="meta-value">{e(page["jobs"])}</span>
      </div>
      <div class="meta-item">
        <span class="meta-label">Category</span>
        <span class="meta-value">{e(page["category"])}</span>
      </div>
      <div class="meta-item">
        <span class="meta-label">Type</span>
        <span class="meta-value">{e(page["type"])}</span>
      </div>
    </div>

    <div class="section">
      <h2 class="section-title">Details</h2>
      <div class="reason-text">{e(page["details"])}</div>
    </div>

    <div class="source-row">
      <span class="source-label">Source</span>
      <a href="{e(page["source_url"])}" target="_blank" rel="noopener noreferrer" class="source-link-inline">&#8599; {e(domain)}</a>
    </div>

    <div class="article-section">
{headline}{published}      <div class="article-body">
{body}
      </div>
    </div>

    <div class="screenshot-accordion" id="screenshotAccordion">
      <button class="screenshot-toggle" onclick="this.parentElement.classList.toggle('is-open');this.nextElementSibling.classList.toggle('open');" aria-expanded="false">
        <span>Source Page Screenshot</span>
        <span class="chevron">&#9660;</span>
      </button>
      <div class="screenshot-panel" id="screenshotPanel">
        <img src="{e(page["screenshot_file"])}" alt="Screenshot of source for {e(page["company"])}" loading="lazy">
        <div class="screenshot-caption">Captured from: {e(page["source_url"])}</div>
      </div>
    </div>

    <div class="archived-stamp">Archived on {e(page["archived_on"])}</div>

    {page["nav"]}
  </div>
</main>

<footer class="site-footer">
  <div class="container">
    <p>AI Job Loss Source Archive</p>
  </div>
</footer>

</body>
</html>
"""


# ============================================================
# SOURCE CAPTURE (Playwright; network)
# ============================================================

def capture_source(url, png_path):
    """
    Screenshot the source (1280x720 viewport, like existing pages) and
    pull title, published date and paragraph text. Returns a dict with
    ok=False and a reason when the page is blocked or too thin.
    """
    from playwright.sync_api import sync_playwright

    result = {"ok": False, "reason": "", "title": "", "published": "",
              "paragraphs": [], "text": ""}
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(
                viewport={"width": 1280, "height": 720},
                user_agent=("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/131.0 Safari/537.36"))
            response = page.goto(url, wait_until="domcontentloaded",
                                 timeout=45000)
            page.wait_for_timeout(2500)
            for label in CONSENT_BUTTONS:
                button = page.get_by_role("button", name=label, exact=True)
                try:
                    if button.count() and button.first.is_visible():
                        button.first.click(timeout=2000)
                        page.wait_for_timeout(1000)
                        break
                except Exception:
                    continue
            status = response.status if response else 0
            data = page.evaluate("""() => {
              const meta = (sel) => {
                const el = document.querySelector(sel);
                return el ? (el.getAttribute('content') || '') : '';
              };
              const root = document.querySelector('article')
                || document.querySelector('main') || document.body;
              const paras = Array.from(root.querySelectorAll('p'))
                .map(p => p.innerText.trim()).filter(t => t.length > 0);
              const h1 = document.querySelector('h1');
              return {
                title: meta('meta[property="og:title"]')
                  || (h1 ? h1.innerText.trim() : '') || document.title,
                published: meta('meta[property="article:published_time"]')
                  || meta('meta[name="date"]')
                  || meta('meta[itemprop="datePublished"]'),
                paragraphs: paras,
                text: document.body ? document.body.innerText : ''
              };
            }""")
            lowered = (data.get("text") or "").lower()
            article_chars = sum(len(t) for t in data.get("paragraphs", []))
            if status >= 400:
                result["reason"] = f"HTTP {status}"
            elif any(marker in lowered[:3000] for marker in BLOCK_MARKERS) \
                    and article_chars < MIN_ARTICLE_CHARS * 2:
                result["reason"] = "bot wall or paywall"
            elif article_chars < MIN_ARTICLE_CHARS:
                result["reason"] = (f"only {article_chars} characters of "
                                    "article text")
            else:
                page.screenshot(path=png_path)
                result["ok"] = True
            result.update({
                "title": (data.get("title") or "").strip(),
                "published": (data.get("published") or "")[:10],
                "paragraphs": data.get("paragraphs", []),
                "text": (data.get("text") or "")[:20000],
            })
            browser.close()
    except Exception as error:  # navigation/timeouts: treat as blocked
        result["reason"] = f"{type(error).__name__}: {str(error)[:120]}"
    return result


# ============================================================
# DESCRIPTIVE FIELDS (Anthropic; network)
# ============================================================

def describe_row(client, kind, row, page_text):
    """
    Ask the model for descriptive fields only. Returns a dict; on any
    failure returns {} and callers fall back to reviewed sheet text.
    """
    row_text = json.dumps({k: v for k, v in row.items()
                           if k not in ("Approval", "Archive Status",
                                        "Archive Link")}, ensure_ascii=False)
    prompt = f"""You write short, factual fields for a public dashboard
entry. The reviewed staging row is the source of truth; the source page
text is context. Never add numbers, dates or claims that are not in the
row or the page. No em dashes.

Row ({kind}): {row_text}

Source page text (may be partial):
{page_text[:6000]}

Return ONLY a JSON object:
{{
  "companyName": "official company display name",
  "industry": "short industry label, e.g. Technology, Financial Services",
  "region": "one of: {', '.join(REGIONS)}",
  "country": "ISO 3166-1 alpha-2 code of the company's affected country (UK for the United Kingdom)",
  "description": "2-3 factual sentences describing the event",
  "meta_description": "one sentence under 155 characters",
  "source_title": "the article or document headline",
  "source_publisher": "publisher name",
  "job_types": ["for job creation only: 1-3 short role labels"]
}}"""
    try:
        response = client.messages.create(
            model=PUBLISH_MODEL, max_tokens=PUBLISH_MAX_TOKENS,
            messages=[{"role": "user", "content": prompt}])
        usage = getattr(response, "usage", None)
        if usage is not None:
            print(f"    model usage: input={usage.input_tokens} "
                  f"output={usage.output_tokens}")
        if response.stop_reason == "refusal":
            return {}
        text = "".join(b.text for b in response.content
                       if getattr(b, "type", "") == "text")
        data = extract_json(text)
        return data if isinstance(data, dict) else {}
    except Exception as error:
        print(f"    WARNING: description model failed: "
              f"{type(error).__name__}: {error}")
        return {}


# ============================================================
# ENTRY BUILDERS (pure given inputs)
# ============================================================

def description_problems(described):
    """
    Fields the model must supply for a job row. Code has no safe default
    for these (a wrong region or industry would publish silently), so a
    row missing any of them is held for the next run.
    """
    problems = []
    if described.get("region") not in REGIONS:
        problems.append("region")
    if not re.fullmatch(r"[A-Za-z]{2}", str(described.get("country", ""))):
        problems.append("country")
    if not str(described.get("industry", "")).strip():
        problems.append("industry")
    return problems


def clean_described(described, row, page_text, fallback_description):
    """Validate model fields; fall back to safe values."""
    region = described.get("region") if described.get("region") in REGIONS \
        else "Global"
    country = str(described.get("country", "")).upper()
    if not re.fullmatch(r"[A-Z]{2}", country):
        country = ""
    description = str(described.get("description", "")).strip()
    row_text = " ".join(row.values())
    if not description or not description_is_grounded(
            description, row_text, page_text):
        description = fallback_description
    meta_description = str(described.get("meta_description", "")).strip() \
        or description[:150]
    return {
        "companyName": str(described.get("companyName", "")).strip()
        or row.get("Company", ""),
        "industry": str(described.get("industry", "")).strip() or "Technology",
        "region": region,
        "country": country,
        "description": description.replace("—", ", "),
        "meta_description": meta_description[:155],
        "source_title": str(described.get("source_title", "")).strip(),
        "source_publisher": str(described.get("source_publisher", "")).strip(),
        "job_types": [str(t) for t in described.get("job_types", [])
                      if str(t).strip()][:3],
    }


def build_entry(kind, row, parsed, info, entry_id, company_slug, source):
    """Dashboard JSON entry for one approved row (field order as files)."""
    if kind in ("losses", "planned"):
        entry = {
            "id": entry_id, "company": company_slug,
            "companyName": info["companyName"], "date": parsed["date"],
            "jobsCut": parsed["count"], "jobTypes": parsed["job_types"],
            "jobTypesDetail": [row.get("Job Position/Category")]
            if row.get("Job Position/Category") else [],
            "industry": info["industry"], "region": info["region"],
            "country": info["country"], "aiReplacement": True,
            "reasonGiven": row.get("Reason Given", ""),
            "description": info["description"], "sources": [source],
            "verificationStatus": "verified",
        }
        if parsed["mode"] == "robotics":
            entry["displacementMode"] = "robotics"
        if kind == "planned":
            status = PLANNED_STATUS_MAP.get(row.get("Status", "").lower(),
                                            "announced")
            entry["status"] = status
            if parsed.get("already_cut"):
                entry["jobsAlreadyCut"] = parsed["already_cut"]
            if row.get("Timeline"):
                entry["timeline"] = row["Timeline"]
        return entry
    if kind == "created":
        return {
            "id": entry_id, "company": company_slug,
            "companyName": info["companyName"], "date": parsed["date"],
            "jobsCut": 0, "jobTypes": info["job_types"] or ["AI roles"],
            "industry": info["industry"], "region": info["region"],
            "country": info["country"], "aiReplacement": False,
            "description": info["description"],
            "reasonGiven": row.get("Context", ""), "sources": [source],
            "verificationStatus": "verified", "status": "creation",
            "creationCategory": parsed["creation_type"],
            "jobRolesCreated": row.get("Job Roles Created", ""),
            "jobsCreated": parsed["count"],
            "context": row.get("Context", ""),
        }
    if kind == "never":
        entry = {
            "id": entry_id, "company": company_slug,
            "companyName": info["companyName"], "date": parsed["date"],
            "context": row.get("Context", ""),
            "jobsNeverCreated": parsed["count"],
            "estimateBasis": row.get("Estimate Basis", ""),
            "displacementMode": parsed["mode"], "status": "verified",
            "quote": row.get("Quote", ""),
            "description": info["description"], "sources": [source],
        }
        if parsed["is_projection"]:
            entry["isProjection"] = True
        return entry
    if kind == "advances":
        return {
            "id": entry_id, "company": company_slug, "date": parsed["date"],
            "type": row["Type"], "name": row["Name"],
            "description": row.get("Description", ""),
            # Hidden topic tag, never shown on the site; no longer
            # reviewed in staging (owner decision 2026-12-08).
            "category": "",
            "significance": row["Significance"].lower(),
            "sources": [source],
        }
    raise ValueError(kind)


def tracker_row(kind, row, parsed):
    """Row dict for the live tracker tab (keys = tracker headers)."""
    skip = {"Confidence", "Attribution", "Quote", "Approval",
            "Archive Status", "Archive Link", "Mode", "Creation Type",
            "Future Estimate", "Article"}
    out = {k: v for k, v in row.items() if k not in skip}
    out[TABS[kind]["date_col"]] = parsed["date"]
    if kind in ("losses", "planned"):
        out["Category"] = ", ".join(CATEGORY_LABELS[s]
                                    for s in parsed["job_types"])
    if kind == "never":
        out["Mode"] = parsed["mode"]
    return out


# ============================================================
# SHEETS (network)
# ============================================================

def read_staging(service, staging_id):
    """{kind: (title, header, rows)} for every staging tab found."""
    tabs = list_tabs(service, staging_id)
    lowered = {t.lower(): t for t in tabs.values()}
    found = {}
    for kind, config in TABS.items():
        title = next((lowered[a.lower()] for a in config["aliases"]
                      if a.lower() in lowered), None)
        if not title:
            print(f"WARNING: staging tab for '{kind}' not found")
            continue
        rows = read_tab_rows(service, staging_id, title)
        if rows:
            found[kind] = (title, rows[0], rows)
    return found


def column_letter(index):
    """0-based column index -> A1 letters."""
    letters = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def write_cells(service, spreadsheet_id, updates):
    """Batch-write [(a1_range, value)] as RAW values."""
    if not updates:
        return
    body = {"valueInputOption": "RAW",
            "data": [{"range": rng, "values": [[value]]}
                     for rng, value in updates]}

    def call(svc):
        return svc.spreadsheets().values().batchUpdate(
            spreadsheetId=spreadsheet_id, body=body).execute()
    retry_transport(service, call)


# ============================================================
# BUILD PHASE
# ============================================================

def load_json(path):
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    return text, json.loads(text)


def save_json_like(path, original_text, data):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(json_dump_like(original_text, data))


def already_in_json(entries, parsed, row):
    """
    True when an entry with the same date and source URL exists. AI
    Advances rows (the only ones with a Name) must also match on name:
    one announcement can carry several milestones on the same day.
    """
    name = (row.get("Name") or "").strip().lower()
    for entry in entries:
        if entry.get("date") != parsed["date"]:
            continue
        urls = {s.get("url") for s in entry.get("sources", [])}
        if parsed["url"] not in urls:
            continue
        entry_name = (entry.get("name") or entry.get("title") or "")
        if name and entry_name.strip().lower() != name:
            continue
        return True
    return False


# ------------------------------------------------------------
# Repeat check: one story must not sit in two job categories
# ------------------------------------------------------------
# AI Job Creation is left out on purpose (a company can cut and create
# jobs at once), and AI Advances has its own repeat check in research.
REPEAT_COUNT_FIELDS = {"losses": "jobsCut", "planned": "jobsCut",
                       "never": "jobsNeverCreated"}
REPEAT_LABELS = {"losses": "Layoffs", "planned": "Planned",
                 "never": "Jobs Never Created"}
REPEAT_NEAR_DAYS = 30
REPEAT_SAME_COUNT_DAYS = 365
# Typed by the owner at the start of Archive Status to clear a hold.
NOT_A_REPEAT = "Not a repeat"


def is_cleared_repeat(status):
    return str(status or "").strip().lower().startswith(NOT_A_REPEAT.lower())


def pending_repeat_rows(staging, slug_map):
    """
    Approved rows still waiting to publish, whatever `only` or `limit`
    says, so two staged copies of one story hold each other.
    """
    pending = []
    for kind, (_, header, rows) in staging.items():
        if kind not in REPEAT_COUNT_FIELDS:
            continue
        config = TABS[kind]
        for number, raw in enumerate(rows[1:], start=2):
            row = row_dict(header, raw)
            date = normalize_date(row.get(config["date_col"]))
            if (row.get("Approval", "").lower() != "approved"
                    or is_published(row.get("Archive Status"))
                    or not date or not row.get("Company")):
                continue
            pending.append({
                "kind": kind, "ref": f"staging row {number}", "date": date,
                "company": resolve_company_slug(row["Company"], slug_map),
                "count": parse_count(row.get(config["count_col"]))})
    return pending


def find_repeat(kind, company_slug, parsed, files, pending):
    """
    The entry in ANOTHER job category that this row may repeat, or None:
    same company, and either dated within REPEAT_NEAR_DAYS or carrying
    the same number within REPEAT_SAME_COUNT_DAYS. Same number wins.
    """
    if kind not in REPEAT_COUNT_FIELDS:
        return None
    candidates = [
        {"kind": other, "ref": entry["id"], "date": entry["date"],
         "company": entry.get("company"), "count": entry.get(field)}
        for other, field in REPEAT_COUNT_FIELDS.items()
        for entry in files[other][1]] + pending
    day = datetime.date.fromisoformat(parsed["date"])
    near = None
    for item in candidates:
        if item["kind"] == kind or item["company"] != company_slug:
            continue
        gap = abs((datetime.date.fromisoformat(item["date"]) - day).days)
        if (parsed["count"] and item["count"] == parsed["count"]
                and gap <= REPEAT_SAME_COUNT_DAYS):
            return item
        if near is None and gap <= REPEAT_NEAR_DAYS:
            near = item
    return near


def repeat_note(item):
    """Archive Status text for a held row (starts with "Possible")."""
    count = f", {item['count']:,} jobs" if item["count"] else ""
    return (f"Possible repeat of {item['ref']} in "
            f"{REPEAT_LABELS[item['kind']]} ({item['date']}{count}). Set "
            f"Approval to Rejected, or type \"{NOT_A_REPEAT}\" here to "
            "publish it")


def build(dry_run=False, limit=None, only=None):
    """
    Phase 1: write files for every publishable Approved row.

    `only` limits the run to rows whose Company contains that text
    (case-insensitive); every other row is left completely untouched,
    with no stamp. Used for the one-row live test.
    """
    staging_id = os.environ.get("SHEET_STAGING_ID")
    if not staging_id:
        sys.exit("ERROR: SHEET_STAGING_ID is not set.")
    service = get_sheets_service()
    staging = read_staging(service, staging_id)

    client = None
    if os.environ.get("ANTHROPIC_API_KEY"):
        import anthropic
        client = anthropic.Anthropic()
    else:
        print("WARNING: ANTHROPIC_API_KEY not set; job rows will be held "
              "(Retry next run).")

    files = {}
    for kind, config in TABS.items():
        path = os.path.join(VERIFIED_DIR, config["json"])
        files[kind] = load_json(path)
    manifest_text, manifest = load_json(MANIFEST_PATH)
    slug_map = company_slug_map(*[data for _, data in files.values()])
    existing_dirs = {e["dir_name"] for e in manifest} | set(
        os.listdir(ARCHIVE_DIR))
    names_by_dir = {e["dir_name"]: e["company"] for e in manifest}
    today = today_central()

    plan = {"run_date": today.isoformat(), "dry_run": dry_run,
            "published": [], "stamps": [], "new_companies": []}
    changed_dirs = []
    published_count = 0
    # Company reference file: IDs, names and spellings for the timeline.
    registry = load_company_registry()
    registry_ids = {entry["id"] for entry in registry}
    registry_lookup = company_registry_lookup(registry)
    registry_added = []
    pending = pending_repeat_rows(staging, slug_map)
    cleared = set()  # (kind, row) the owner marked "Not a repeat"

    for kind, (title, header, rows) in staging.items():
        config = TABS[kind]
        for sheet_row_number, raw in enumerate(rows[1:], start=2):
            row = row_dict(header, raw)
            if row.get("Approval", "").lower() != "approved":
                continue
            if is_published(row.get("Archive Status")):
                continue
            if only and only.lower() not in row.get("Company", "").lower():
                continue
            if limit is not None and published_count >= limit:
                break
            ident = {"kind": kind, "tab": title, "row": sheet_row_number,
                     "company": row.get("Company", ""),
                     "date": row.get(config["date_col"], "")}
            print(f"[{kind}] row {sheet_row_number}: {ident['company']} "
                  f"{ident['date']}")
            if is_cleared_repeat(row.get("Archive Status")):
                cleared.add((kind, sheet_row_number))

            problems, parsed = validate_row(kind, row)
            if problems:
                note = "Needs Edit: " + "; ".join(problems)
                print(f"  -> {note}")
                plan["stamps"].append({**ident, "status": note, "link": ""})
                continue

            original_text, entries = files[kind]
            if already_in_json(entries, parsed, row):
                # Published in an earlier run whose finalize did not
                # finish: stamp it now, publish nothing twice.
                print("  -> already in the dashboard data; stamping only")
                plan["published"].append({**ident, "already": True,
                                          "tracker": tracker_row(
                                              kind, row, parsed),
                                          "link": row.get("Archive Link", "")})
                continue

            if (kind, sheet_row_number) not in cleared:
                repeat = find_repeat(
                    kind, resolve_company_slug(row["Company"], slug_map),
                    parsed, files, pending)
                if repeat:
                    note = repeat_note(repeat)
                    print(f"  -> {note}")
                    plan["stamps"].append({**ident, "status": note,
                                           "link": ""})
                    continue

            # --- capture (job rows only) -----------------------------
            capture = {"ok": True, "title": "", "published": "",
                       "paragraphs": [], "text": ""}
            dir_name = None
            if kind != "advances":
                dir_name = unique_dir_name(parsed["date"], row["Company"],
                                           config["dir_suffix"],
                                           existing_dirs)
                png_name = f"{dir_name}-screenshot.png"
                # Capture into a temp dir; it moves into the archive only
                # once the row is fully publishable, so a held row leaves
                # nothing behind in the repo.
                temp_dir = tempfile.mkdtemp(prefix="publish-")
                png_path = os.path.join(temp_dir, png_name)
                capture = capture_source(parsed["url"], png_path)
                manual = os.path.join(MANUAL_CAPTURE_DIR, f"{dir_name}.png")
                if not capture["ok"]:
                    if os.path.exists(manual):
                        shutil.copyfile(manual, png_path)
                        print("  -> using manual capture")
                        capture["ok"] = True
                        capture["paragraphs"] = []  # no excerpt from a PNG
                    else:
                        note = (f"Needs Manual Capture ({capture['reason']}): "
                                f"upload automation/manual-captures/"
                                f"{dir_name}.png")
                        print(f"  -> {note}")
                        plan["stamps"].append({**ident, "status": note,
                                               "link": ""})
                        continue

            # --- descriptive fields ------------------------------------
            fallback = (row.get("Reason Given") or row.get("Context")
                        or row.get("Description") or "")
            described = {}
            if kind != "advances":
                if client is not None:
                    described = describe_row(client, kind, row,
                                             capture["text"])
                # Jobs Never Created entries carry no region/country/
                # industry, so only the other job kinds need them.
                missing = (description_problems(described)
                           if kind in ("losses", "planned", "created")
                           else [])
                if missing:
                    note = ("Retry next run: description step failed ("
                            + ", ".join(missing) + " missing)")
                    print(f"  -> {note}")
                    plan["stamps"].append({**ident, "status": note,
                                           "link": ""})
                    continue
            info = clean_described(described, row, capture["text"], fallback)
            source = {
                "url": parsed["url"],
                "title": info["source_title"] or capture["title"]
                or row.get("Name") or row["Company"],
                "publisher": info["source_publisher"]
                or urlparse(parsed["url"]).netloc.replace("www.", ""),
                "date": normalize_date(capture["published"])
                or parsed["date"],
            }
            if kind == "advances":
                company_slug = resolve_milestone_company(
                    row["Company"], slug_map, registry_lookup)
                if not company_slug:
                    # A joint name whose first company is not in the
                    # file (never added as a company of its own), or a
                    # name that gives no ID (no Latin letters or digits).
                    note = ("Needs Edit: Company has no company ID: it "
                            "names several companies and the first is not "
                            "in the company reference file, or it has no "
                            "Latin letters (add it as a spelling in "
                            "src/data/company-registry.json)")
                    print(f"  -> {note}")
                    plan["stamps"].append({**ident, "status": note,
                                           "link": ""})
                    continue
                print(f"  -> company id: {company_slug}")
                if company_slug not in registry_ids:
                    added = new_registry_entry(company_slug, row["Company"],
                                               today.isoformat())
                    registry.append(added)
                    registry_ids.add(company_slug)
                    registry_lookup = company_registry_lookup(registry)
                    registry_added.append(added)
                    print(f"  -> NEW company added to the reference file: "
                          f"{added['id']} = {added['name']} ({added['kind']})")
            else:
                company_slug = resolve_company_slug(row["Company"],
                                                    slug_map)
            entry_id = next_id(entries, config["id_prefix"],
                               config["id_width"])
            entry = build_entry(kind, row, parsed, info, entry_id,
                                company_slug, source)
            entries.append(entry)
            slug_map.setdefault(normalize_company(row["Company"]),
                                company_slug)

            link = ""
            if dir_name:
                target_dir = os.path.join(ARCHIVE_DIR, dir_name)
                os.makedirs(target_dir, exist_ok=True)
                shutil.move(png_path, os.path.join(target_dir, png_name))
                existing_dirs.add(dir_name)
                names_by_dir[dir_name] = info["companyName"]
                manifest_entry = {
                    "dir_name": dir_name, "date": parsed["date"],
                    "company": info["companyName"],
                    "jobs": row.get(config["count_col"], ""),
                    "category": (row.get("Job Position/Category")
                                 or row.get("Job Roles Created")
                                 or row.get("Context", ""))[:160],
                    "tab": config["manifest_tab"],
                    "type": config["manifest_type"],
                    "reason": fallback[:240],
                    "source_url": parsed["url"],
                    "screenshot_file": f"{dir_name}-screenshot.png",
                    "article_file": "",
                }
                insert_manifest_entry(manifest, manifest_entry)
                page = {
                    "company": info["companyName"], "date": parsed["date"],
                    "jobs": manifest_entry["jobs"],
                    "category": manifest_entry["category"] or "-",
                    "type": config["manifest_type"], "details": fallback,
                    "source_url": parsed["url"],
                    "headline": capture["title"] or source["title"],
                    "published": source["date"],
                    "excerpt": make_excerpt(capture["paragraphs"]),
                    "screenshot_file": f"{dir_name}-screenshot.png",
                    "archived_on": long_date(today),
                    # Empty nav block; filled with neighbour links below.
                    "nav": '<nav class="event-nav">\n    </nav>',
                    "meta_description": info["meta_description"],
                }
                with open(os.path.join(ARCHIVE_DIR, dir_name, "index.html"),
                          "w", encoding="utf-8") as handle:
                    handle.write(render_archive_page(page))
                changed_dirs.append(dir_name)
                link = f"{SITE}/data/source-archive/{dir_name}/"
            else:
                link = f"ai-milestones.json {entry_id}"

            plan["published"].append({**ident, "already": False,
                                      "entry_id": entry_id, "link": link,
                                      "tracker": tracker_row(kind, row,
                                                             parsed)})
            published_count += 1
            print(f"  -> {entry_id} {link}")

    new_items = [p for p in plan["published"] if not p["already"]]
    if new_items:
        for kind, (original_text, entries) in files.items():
            path = os.path.join(VERIFIED_DIR, TABS[kind]["json"])
            with open(path, encoding="utf-8") as handle:
                on_disk = handle.read()
            if json_dump_like(on_disk, entries) != on_disk:
                save_json_like(path, on_disk, entries)
        if registry_added:
            with open(COMPANY_REGISTRY_PATH, "w", encoding="utf-8") as handle:
                handle.write(dump_company_registry(registry))
        if changed_dirs:
            # Rebuild nav for each new page and its two neighbours.
            index_of = {e["dir_name"]: i for i, e in enumerate(manifest)}
            touched = set()
            for dir_name in changed_dirs:
                i = index_of[dir_name]
                touched.update(j for j in (i - 1, i, i + 1)
                               if 0 <= j < len(manifest))
            for j in sorted(touched):
                page_path = os.path.join(ARCHIVE_DIR, manifest[j]["dir_name"],
                                         "index.html")
                if not os.path.exists(page_path):
                    continue
                with open(page_path, encoding="utf-8") as handle:
                    page_html = handle.read()
                new_nav = nav_html(manifest, j,
                                   lambda e: names_by_dir.get(
                                       e["dir_name"], e["company"]))
                with open(page_path, "w", encoding="utf-8") as handle:
                    handle.write(replace_nav(page_html, new_nav))
            save_json_like(MANIFEST_PATH, manifest_text, manifest)
        meta_text, meta = load_json(META_PATH)
        meta["dataLastUpdated"] = today.isoformat()
        save_json_like(META_PATH, meta_text, meta)

    # Stamps overwrite Archive Status, so a row held for another reason
    # keeps the owner's "Not a repeat" in front of the new note.
    for stamp in plan["stamps"]:
        if (stamp["kind"], stamp["row"]) in cleared:
            stamp["status"] = f"{NOT_A_REPEAT}; {stamp['status']}"

    plan["new_companies"] = registry_added
    os.makedirs(os.path.dirname(PLAN_PATH), exist_ok=True)
    with open(PLAN_PATH, "w", encoding="utf-8") as handle:
        json.dump(plan, handle, indent=2, ensure_ascii=False)
    print(f"\nBuild done: {len(new_items)} published, "
          f"{len(plan['published']) - len(new_items)} already published, "
          f"{len(plan['stamps'])} held. Plan: {PLAN_PATH}")
    if registry_added:
        print("New companies added to src/data/company-registry.json "
              "(check the name; if one is another spelling of a listed "
              "company, move it to that company's aliases):")
        for added in registry_added:
            print(f"  {added['id']} = {added['name']} ({added['kind']})")

# ============================================================
# FINALIZE PHASE
# ============================================================

def find_sheet_row(rows, header, ident, date_col):
    """
    Confirm the planned row number still holds the same company/date;
    otherwise search for a unique match. Returns 1-based row or None.
    """
    columns = {h.strip(): i for i, h in enumerate(header)}

    def cells(row):
        get = lambda name: (row[columns[name]].strip()
                            if name in columns and columns[name] < len(row)
                            else "")
        return get("Company"), get(date_col)

    number = ident["row"]
    if number - 1 < len(rows) and cells(rows[number - 1]) == (
            ident["company"], ident["date"]):
        return number
    hits = [n for n, row in enumerate(rows[1:], start=2)
            if cells(row) == (ident["company"], ident["date"])]
    return hits[0] if len(hits) == 1 else None


def finalize():
    """Phase 2: tracker appends + staging stamps from the build plan."""
    with open(PLAN_PATH, encoding="utf-8") as handle:
        plan = json.load(handle)
    if plan.get("dry_run"):
        sys.exit("Refusing to finalize a dry-run plan.")
    staging_id = os.environ["SHEET_STAGING_ID"]
    tracker_id = os.environ.get("SHEET_TRACKER_ID")
    service = get_sheets_service()

    # --- tracker appends (skip rows already present) ------------------
    if tracker_id:
        tracker_tabs = list_tabs(service, tracker_id)
        lowered = {t.lower(): t for t in tracker_tabs.values()}
        for item in plan["published"]:
            aliases = TABS[item["kind"]]["tracker"]
            title = next((lowered[a.lower()] for a in aliases
                          if a.lower() in lowered), None)
            if not title:
                continue
            rows = read_tab_rows(service, tracker_id, title)
            header = rows[0] if rows else []
            date_col = TABS[item["kind"]]["date_col"]
            record = item["tracker"]
            present = any(
                row_dict(header, r).get("Company", "").lower()
                == record.get("Company", "").lower()
                and normalize_date(row_dict(header, r).get(date_col))
                == record.get(date_col)
                for r in rows[1:])
            if present:
                print(f"Tracker '{title}': {record.get('Company')} already "
                      "present, not appended")
                continue
            values = [str(record.get(h.strip(), "")) for h in header]

            def call(svc, values=values, title=title):
                return svc.spreadsheets().values().append(
                    spreadsheetId=tracker_id, range=f"{a1_tab(title)}!A1",
                    valueInputOption="USER_ENTERED",
                    insertDataOption="INSERT_ROWS",
                    body={"values": [values]}).execute()
            retry_transport(service, call)
            print(f"Tracker '{title}': appended {record.get('Company')}")
    else:
        print("WARNING: SHEET_TRACKER_ID not set; tracker not updated.")

    # --- staging stamps ------------------------------------------------
    stamp_items = ([{**p, "status": f"Published {plan['run_date']}"}
                    for p in plan["published"]] + plan["stamps"])
    by_tab = {}
    for item in stamp_items:
        by_tab.setdefault(item["tab"], []).append(item)
    for title, items in by_tab.items():
        rows = read_tab_rows(service, staging_id, title)
        header = rows[0]
        columns = {h.strip(): i for i, h in enumerate(header)}
        updates = []
        for item in items:
            number = find_sheet_row(rows, header, item,
                                    TABS[item["kind"]]["date_col"])
            if number is None:
                print(f"WARNING: could not find staging row for "
                      f"{item['company']} {item['date']} in '{title}'")
                continue
            status_col = column_letter(columns["Archive Status"])
            updates.append((f"{a1_tab(title)}!{status_col}{number}",
                            item["status"][:300]))
            if item.get("link") and "Archive Link" in columns:
                link_col = column_letter(columns["Archive Link"])
                updates.append((f"{a1_tab(title)}!{link_col}{number}",
                                item["link"]))
        write_cells(service, staging_id, updates)
        print(f"Staging '{title}': stamped {len(items)} row(s)")


# ============================================================
# ENTRY POINT
# ============================================================

def main():
    parser = argparse.ArgumentParser(description="Workflow B: publish.")
    parser.add_argument("phase", choices=["build", "finalize"])
    parser.add_argument("--dry-run", action="store_true",
                        help="build only: write files locally for review; "
                             "the workflow will not commit or stamp")
    parser.add_argument("--limit", type=int, default=None,
                        help="build at most N new rows (test runs)")
    parser.add_argument("--only", default=None,
                        help="build only rows whose Company contains this "
                             "text; other rows are not touched or stamped")
    args = parser.parse_args()
    if args.phase == "build":
        build(dry_run=args.dry_run, limit=args.limit, only=args.only)
    else:
        finalize()


if __name__ == "__main__":
    main()
