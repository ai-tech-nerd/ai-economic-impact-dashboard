# AI Shift Dashboard — Automation

Automates the research → staging pipeline (Workflow A of the
automation plan). Human approval in the staging sheet remains the hard
gate before anything is published — the scripts here never touch the
live dashboard data.

**Never hardcode sheet IDs or credentials anywhere.** The staging and
tracker spreadsheet IDs are referenced exclusively through the
`SHEET_STAGING_ID` / `SHEET_TRACKER_ID` env vars / GitHub Secrets.


## Contents

| File | Purpose |
|---|---|
| `queries.yml` | Query bank (edit freely; `{Y}` = current year, `{month}` = current month name) |
| `sheet_prep.py` | One-shot staging sheet prep: control columns, dropdowns, AI Advances tab (idempotent) |
| `research.py` | Workflow A: research → gate → dedup → staging append → digest email; Workflow C: AI Advances sweep (`--categories advances`) |
| `publish.py` | Workflow B: `build` (approved rows → JSON, archive page, manifest, meta) then `finalize` (tracker append, staging stamps) |
| `staging_schema.py` | Headline columns per tab (Category, Mode, Creation Type, Future Estimate) shared by research, sheet prep and publish |
| `manual-captures/` | Owner uploads `<dir_name>.png` here when a source blocks capture |
| `../.github/workflows/publish.yml` | Workflow B runner (manual; daily cron commented out; first live run 2026-12-08) |
| `../.github/workflows/keepalive.yml` | Monthly re-enable of scheduled workflows (UNTESTED against the 60-day rule) |
| `requirements.txt` | Pinned Python deps |
| `tests/test_gate.py` | Offline unit tests for the gate, dedup, and structuring logic |
| `../.github/workflows/research.yml` | GitHub Actions runner (manual dispatch; cron commented out until step 3) |

---

## One-time setup (~15 minutes)

### 1. Google Cloud service account (~7 min)

1. Go to https://console.cloud.google.com/ → create (or pick) a project,
   e.g. `ai-shift-automation`.
2. **APIs & Services → Library** → search **Google Sheets API** → Enable.
3. **IAM & Admin → Service Accounts → Create Service Account**.
   Name: `ai-shift-bot`. No project roles needed (sheet access comes
   from sharing, not IAM). Create.
4. Open the new service account → **Keys → Add Key → Create new key →
   JSON** → download. This JSON file is the value of `GOOGLE_SA_KEY`
   (the whole file contents, as one string). Treat it like a password;
   don't commit it anywhere.
5. Copy the service account's email address
   (`ai-shift-bot@<project>.iam.gserviceaccount.com`).

### 2. Share both spreadsheets with the service account (~2 min)

Share each of these with the service-account email as **Editor**
(Share → paste the email → Editor → uncheck "Notify"):

- **AI Economic Dashboard Staging** (its spreadsheet ID → `SHEET_STAGING_ID`)
- **AI Attributed Job Losses** live tracker (its ID → `SHEET_TRACKER_ID`)

The spreadsheet ID is the long token in the sheet URL between `/d/`
and `/edit`.

### 3. GitHub Secrets (~4 min)

Repo → **Settings → Secrets and variables → Actions → New repository
secret**. Create these exact names:

| Secret | Value |
|---|---|
| `ANTHROPIC_API_KEY` | Anthropic API key (research + gate + structuring) |
| `GOOGLE_SA_KEY` | Full JSON contents of the service-account key file |
| `SHEET_STAGING_ID` | Staging spreadsheet ID |
| `SHEET_TRACKER_ID` | Live tracker spreadsheet ID |
| `DIGEST_TO` | Email address that receives the digest |
| `SMTP_HOST` | e.g. `smtp.gmail.com` |
| `SMTP_PORT` | e.g. `587` |
| `SMTP_USER` | SMTP login (for Gmail: the full address) |
| `SMTP_PASS` | SMTP password (for Gmail: an **App Password**, not the account password — Google Account → Security → 2-Step Verification → App passwords) |
| `ARCHIVE_ORG_S3_KEYS` | archive.org S3 keys as `ACCESSKEY:SECRET` — create a free account at https://archive.org, then get keys at https://archive.org/account/s3.php. **Not used by Workflow A; needed at build-order step 4 (Workflow B / Save Page Now).** |

Email failure is non-fatal by design — a broken SMTP config logs a
warning and the run still completes.

### 4. Prep the staging sheet (one scripted run)

Adds Confidence / Attribution / Quote / Approval / Status / Archive
Link columns to the three staging tabs, the Approval dropdown
(blank / Approved / Rejected / Needs Edit), and creates the
**AI Advances** tab with its Type dropdown (6 values). Idempotent.

```bash
pip install -r automation/requirements.txt
export GOOGLE_SA_KEY="$(cat /path/to/service-account-key.json)"
export SHEET_STAGING_ID="<staging spreadsheet id>"

python3 automation/sheet_prep.py --dry-run   # preview (no creds needed)
python3 automation/sheet_prep.py             # apply
```

Then verify in the sheet: dropdowns work on the Approval column of all
four tabs and the Type column of AI Advances.

---

## Running the research workflow

### Locally — dry run (recommended first; needs ONLY `ANTHROPIC_API_KEY`)

```bash
pip install -r automation/requirements.txt
export ANTHROPIC_API_KEY="sk-ant-..."

python3 automation/research.py --dry-run              # 7-day window
python3 automation/research.py --dry-run --window 30  # catch-up window
```

Dry run behavior: no Sheets reads or writes; dedups against
`public/data/verified/*.json` only; writes structured candidates to
`automation/out/dry-run-candidates.json`; prints the would-be digest to
stdout. Use it to audit gate decisions and tune `queries.yml`.

### Locally — live run

```bash
export ANTHROPIC_API_KEY="sk-ant-..."
export GOOGLE_SA_KEY="$(cat /path/to/key.json)"
export SHEET_STAGING_ID="<staging id>"
export SHEET_TRACKER_ID="<tracker id>"
# optional digest:
export DIGEST_TO=... SMTP_HOST=... SMTP_PORT=587 SMTP_USER=... SMTP_PASS=...

python3 automation/research.py            # 7-day window
python3 automation/research.py --window 30
```

### Via GitHub Actions (workflow_dispatch)

Repo → **Actions → "Research to Staging" → Run workflow**. Inputs:
`window` (7 default / 30 catch-up), `dry_run` (checkbox), `date_from` /
`date_to` (catch-up range), `categories`, and `max_units` (run at most N
search batches; `1` is a cheap probe). Dry-run output is uploaded as a
workflow artifact (`dry-run-candidates`: the candidates plus
`raw-responses.json`, each raw model reply with long strings shortened).
"AI Advances to Staging" takes the same inputs.

The every-2-days cron (06:00 America/Chicago = `0 11 */2 * *` UTC) is
present in `research.yml` but **commented out**. Enable it only at
build-order step 3, after 2–3 manual runs pass the acceptance checks:
correctly mapped rows, hedged numbers intact, quotes genuine, dupes
skipped, digest accurate, and an immediate re-run stages zero.

### How a research run works (search batches, 2026-12-08)

Each category's queries are run in small batches: up to 3 queries per
API call (`UNIT_QUERIES`), with 2 spare searches for follow-ups
(`UNIT_EXTRA_SEARCHES`). Searches are direct calls with the basic search
tool (`web_search_20250305`), so going over the cap fails only the
extra search. The code, not the model's wording, decides what happened:

| Outcome | What the run does | Digest says |
|---------|-------------------|-------------|
| Searches ran, reply complete | keeps the rows | "Searched: X of Y queries" |
| No search completed, or API error (429/5xx/connection) | waits 20s, retries once | "SEARCH FAILED (this is not 'nothing found')" with the queries |
| Reply cut off | keeps finished rows, retries once at double the reply budget | "Reply cut off" if still cut |
| Turn paused by the server | resumes it (up to 3 times) | nothing |
| Bad request (400), refusal | no retry | "SEARCH FAILED" |
| Rejected API key (401/403) | stops the run | workflow fails |

Run limits (the run stops *starting* batches, then still stages what it
found and emails the digest, with the subject marked INCOMPLETE):
45 minutes (`RUN_DEADLINE_MINUTES`), $10 estimated spend
(`RUN_COST_CAP_USD`), or 3 failed batches in a row. The digest ends with
the run's token totals and estimated cost at list prices
(`PRICE_*` env vars; the Anthropic Console has the billed figure).

A catch-up range (`--from/--to`) is cut into weeks, oldest first; weeks
that did not fit are named in the digest so the rest can be rerun.

In `queries.yml` a plain string searches the whole web; a mapping with
`domains:` and `queries:` limits those searches to the listed sites
(used for the labs' own pages in `advances_models`).

Sources that are a homepage, a news/blog index or a social profile fail
the gate in every category (`is_index_url`).

Research to Staging and AI Advances to Staging share the concurrency
group `research-pipeline`, so one waits for the other.

### Unit tests (offline)

```bash
pip install pytest pyyaml
pytest automation/tests -q
```

---

## Verification status

**Verified (executed locally on 2026-08-11):**

- `python3 -m py_compile` clean on `sheet_prep.py` and `research.py`.
- `queries.yml` parses (PyYAML) and contains all four categories.
- `.github/workflows/research.yml` parses as valid YAML.
- `automation/tests/test_gate.py` — full pytest suite passes offline
  (gate classification incl. denial hard-fail and the 70–84 ⚠ band,
  dedup normalization incl. the brief-§10 "NA" fallback, hedged-number
  verbatim preservation, Status enum coercion, digest text).
- `research.py --help` and `sheet_prep.py --dry-run` run without
  credentials.

**Verified live (dry runs, 2026-12-08, model `claude-sonnet-5` + search
tool `web_search_20250305`):** the batch research path, the lab-domain
filter, recovery from a cut-off reply, artifact upload, and the shared
run queue. Run ids and numbers: `notes/workflow-b-c/README.md`.
Earlier live runs (2026-09-19 onward) verified Sheets reads/writes and
the SMTP digest.

**UNTESTED live (offline tests only):** a failed search, the API-error
retry, paused-turn resume, and the time / spend / failure run limits.

Audit the first 2–3 dispatch runs against the acceptance criteria in
`docs/ai-shift-automation-brief.md` §18 before enabling the schedule.

---

## What the owner must do before the first live run

1. Create the Google Cloud service account + JSON key (step 1 above).
2. Share both sheets with the service-account email as Editor (step 2).
3. Create the GitHub Secrets (step 3) — at minimum `ANTHROPIC_API_KEY`,
   `GOOGLE_SA_KEY`, `SHEET_STAGING_ID`, `SHEET_TRACKER_ID`; SMTP ones
   for the digest; `ARCHIVE_ORG_S3_KEYS` can wait until Workflow B.
4. Run `sheet_prep.py` (dry-run, then live) and confirm the dropdowns.
5. Trigger the "Research to Staging" workflow manually with
   `dry_run = true`, inspect the artifact, then run live and audit the
   staged rows.

---

## Workflow B: Staging to Dashboard (publish.py)

Publishes rows marked **Approved** whose Archive Status is not "Published".
Status notes it writes back to Archive Status:

| Note | Meaning / owner action |
|---|---|
| `Published YYYY-MM-DD` | Live; Archive Link filled |
| `Needs Edit: ...` | Fix the listed cells (e.g. Category, Mode, one whole number); retried next run |
| `Needs Manual Capture (...)` | Source blocked capture: upload `automation/manual-captures/<dir>.png`; retried next run |
| `Retry next run: ...` | Description model step failed; retried automatically |
| `Possible repeat of ...` | The same company is already in another of Layoffs, Planned or Jobs Never Created, within 30 days or with the same number within a year. Set Approval to Rejected, or type `Not a repeat` at the start of Archive Status to publish it |

Run order: Actions → **Staging to Dashboard** → dry run (default) → download
`publish-output` artifact → re-run with dry run off. Requires the same
secrets as Workflow A. Deploy is dispatched automatically after the commit.

Repeat check: two staged copies of one story are both held, so the owner picks
which to keep. If both are separate stories, type `Not a repeat` on both rows.
AI Job Creation is not checked (a company can cut and create at once). It
misses a company staged under a different name ("WM" for Waste Management).

Inputs: `dry_run`, `limit` (publish at most N rows) and `only` (publish only
rows whose Company contains this text, e.g. `Barclays`; other rows are left
untouched). Use `only` to publish one chosen row: `limit 1` takes the first
Approved row in sheet order.

AI Advances rows get their timeline company ID from
`resolve_milestone_company`, which reads the company reference file
`src/data/company-registry.json` (ID, display name, other spellings, company
or jurisdiction; the site reads the same file for names). "Mistral AI"
lands on `mistral`, a US agency on `us` (jurisdiction rules in `publish.py`),
a joint row on its first-named company. A company not in the file gets a
line added in the same commit (marked `"added": "publish <date>"`) and is
listed at the end of the build log: check its name, or move it to another
company's `aliases` if it is a spelling of one. A joint name whose first
company is not in the file, or a name with no Latin letters, is stamped
`Needs Edit` instead; adding it to a company's `aliases` clears the hold on
the next run.

AI Advances rows the research run rates low significance never reach
staging; the digest lists them under "Left out, low significance".
A row that repeats one already staged or published (one company name's
words all appear in the other, e.g. "Google" and "Google DeepMind"; same
month or within 3 days; similar name, and for a model release the same
model name) is not staged either; the digest lists it under "Skipped as a repeat" with the
row it matched.
Things a dry run cannot show (2026-12-09):
- Whether the source page will capture on the live run. Four dry runs captured an Invezz page that returned 403 on the live run. The artifact has no screenshot, so open the committed one after a live run.
- A consent dialog with a label not in `CONSENT_BUTTONS` covers the screenshot while capture still reports ok. "Alle ablehnen" (German) was added for Vodafone's newsroom.

After the commit, the deploy is dispatched with the exact pushed commit
(`ref` input), not the branch name, which could still point at the previous
commit. Job rows (layoffs, planned, created, never) still get a company ID
from the company name, so "Google Cloud" would get its own page; only AI
Advances rows use the company reference file.

Full design and verification status: `notes/workflow-b-c/README.md`.

