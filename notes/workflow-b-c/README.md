# Workflow B (publish) + Workflow C (AI Advances research)

**Started:** 2026-12-08 · **Status:** Built and tested offline. Not yet run live.

## Quick Links
- Code: `automation/publish.py`, `automation/staging_schema.py`, `automation/research.py` (advances + gate changes), `automation/sheet_prep.py`
- Workflows: `.github/workflows/publish.yml` (manual only), `.github/workflows/keepalive.yml` (monthly)
- Tests: `automation/tests/test_publish.py`, `test_schema.py`, `test_gate.py` (71 pass)
- CHANGELOG: 2026-12-08 "Workflow B + C"
- Earlier build notes: `notes/automation-build/README.md`

## Problem Statement
Workflow A staged rows, but nothing published approved rows, and the AI Advances tab was never filled. Owner (2026-12-08): "We need to build Workflow B + C so this is a completed workflow."

## Owner rulings (2026-12-08)
- Rows with no jobs number never reach staging (held, listed in digest). Percent-only rows still stage.
- Only company-specific rows stage. Industry-wide or third-party estimates (Goldman Sachs) and journalists' job-postings analyses never stage; created/never also reject journalist-with-documentation.
- Headline-driving values are visible staging columns, never inferred at publish: Category + Mode (losses, planned), Creation Type (created), Future Estimate (never).
- No archive.org step. Failed captures: owner uploads `automation/manual-captures/<dir_name>.png`.
- Monthly keep-alive workflow (UNTESTED); fallback is a push every ~50 days.

## How Workflow B works
`publish.py build` reads Approved rows whose Archive Status is not "Published", then per row:
1. Validate (code-owned: date, one whole number, URL, Category/Mode etc.). Fail = "Needs Edit: ...".
2. Capture source with Playwright into a temp dir (consent click, block detection, min 600 chars). Fail and no manual PNG = "Needs Manual Capture (...)".
3. Sonnet writes descriptive fields only. Missing region/country/industry (losses, planned, created) = "Retry next run" (no fallback guesses). A description with numbers not in row/source is replaced by the sheet text.
4. Write JSON entry (next id), archive page, manifest (newest first), neighbour nav, meta.json.
Already-in-JSON rows (same date + URL) are stamped only. `finalize` appends tracker rows (skips existing Company + date) and stamps staging.

## Approaches Attempted
- Integration harness on a scratch clone with a fake staging sheet (2026-12-08). First run found: (1) no model = wrong fallbacks ("Technology", "Global", blank country) published silently; (2) new pages rendered with empty nav so neighbour links were never written into them; (3) AmEx excerpt repeated (source repeats standfirst). All three fixed; re-run clean: AmEx evt-102, Barclays evt-103, Kroger plan-021, test milestone ms-332; Vodafone + SAP held with correct notes; no stray archive dirs on holds. `validate-job-categories.mjs` passes on the output.

## AI Advances catch-up (2026-12-08)
- 70-day run (one mixed sweep): 12 staged, all dated Oct 26 to Dec 8, no model releases. Dates showed as serials (INSERT_ROWS); fixed with OVERWRITE + Sheet Prep rerun.
- Weekly dry run: advances hit max_tokens at 10,000 and returned nothing; budget raised to 24,000.
- Oct 3-26 run with a separate model-release sweep: model sweep returned [] in 162s; other sweep staged 5, 13 dropped (all confidence < 70, aggregator sources). Release trackers list 7-27 October releases, so the sweep failed. Likely cause: undated queries return the newest (December) news, which the date range discards. Fix: dated queries aimed at lab sites + logging of empty sweeps. Result of rerun: see CHANGELOG / next entry.
- Owner asked to split job and advances research into separate workflows (done: advances.yml).

## Known Constraints (Verified)
- Planned tab column order differs (Approval, Archive Link, Archive Status): all code maps by header name.
- Jobs Never Created entries have no region/country/industry fields.
- Milestone ids: ms-NNN max is ms-331; ms-bNNN ids are ignored by `next_id`.
- `validate-job-categories.mjs` runs without `npm ci`.

## UNTESTED - requires live verification
- Real Sonnet description call (stubbed in harness), Playwright on the Actions runner, Sheets reads/writes, tracker append.
- `gh workflow run deploy.yml` from the workflow token (warns, does not block finalize, if it fails).
- Keep-alive: whether an API enable resets GitHub's 60-day timer.

## Next Steps
1. Push; run Staging Sheet Prep dry, then live (adds the new columns + date format).
2. Dispatch Research to Staging dry run before the Monday 2026-12-14 cron.
3. Owner fills Category + Mode on ONE approved row (unfilled rows stay "Needs Edit").
4. Dispatch Staging to Dashboard dry run, review artifact; then live with limit 1; verify deploy, tracker row, stamp.
5. Uncomment the daily schedule in publish.yml.

## Lessons Learned
- A harness with the model removed exposed silent fallbacks: required facts must hold the row, not default.
- Render placeholders for anything a later pass replaces by regex.

## Test Files
None in tests/ (harness lived in the session scratchpad). Unit tests in `automation/tests/`.
