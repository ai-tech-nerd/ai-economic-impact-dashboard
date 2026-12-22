# Workflow B (publish) + Workflow C (AI Advances research)

**Started:** 2026-12-08 · **Status:** Research (A + C) redesigned and dry-run live 2026-12-08. Workflow B run live once 2026-12-08 (Barclays, evt-102); daily schedule still off.

## Quick Links
- Code: `automation/publish.py`, `automation/staging_schema.py`, `automation/research.py` (advances + gate changes), `automation/sheet_prep.py`
- Workflows: `.github/workflows/publish.yml` (manual only), `.github/workflows/keepalive.yml` (monthly)
- Tests: `automation/tests/` (`test_units.py`, `test_gate.py`, `test_publish.py`, `test_schema.py`, `test_retry.py`; 138 pass)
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

## Research redesign: small search batches (2026-12-08, owner-approved)
**Problem.** Run 48131809141: a sweep returned nothing and the model reported "Server tool use limit exceeded during code execution"; three earlier sweeps had the same low-token signature. Run 48123745596: job losses stopped at max_tokens and returned 0 rows. Both looked like "nothing new" in the digest.

**Cause (likely, not confirmed).** Docs: `web_search_20260209` runs searches from a code run; calls over `max_uses` end that run with an error. The exact error string is undocumented and no failing response was captured.

**What was built.** See automation/README.md "How a research run works". Up to 3 queries per call, direct calls (`web_search_20250305`), outcome judged in code (`summarize_search_blocks`, `judge_unit`), one retry, run limits (`RunBudget`), coverage + cost in the digest.

**Live results (dry runs).**
| Run | What | Result |
|-----|------|--------|
| 48139099139 | 1 batch, losses | 5 searches, callers all `direct`, 83k input, $0.27, 59s |
| 48139537932 | 3 batches, advances_models | domain filter honoured (only lab sites returned), 6 model releases, $1.08 |
| 48139562780 | full job run | 19/19 batches, 52/52 queries, 94 searches, 0 search errors, 22 min, $5.12; planned 1/3 cut off at 10k tokens, retry at 20k succeeded |
| 48144319022 | 2 batches, losses, after fixes | Playtika found again, $0.59 |
| 48145383533 | full AI Advances run, final code | 9/9 batches, 42 searches, 0 search errors, 11 min, $2.66; 38 candidates, 31 would stage (dry runs do not check the staging sheet, so rows already staged are not skipped); 3 index-page sources dropped by the gate |

**Found in the full run and fixed.** (1) TSMC staged twice from two batches under two company spellings: `collapse_repeats` keeps one per company + date. (2) Undated queries run as written returned evergreen tracker pages and missed Playtika (found by the first probe when the model itself added "December 2026"): the prompt now adds the month searched. Evidence is 2 runs with a date (found) vs 1 without (missed): suggestive, not proven.

**Cost (estimate at list prices, from logs).** About $0.27 per job batch and $0.30 per advances batch. Weekly: jobs 19 batches ≈ $5 (measured before the dated-query prompt change, which raised one batch from 73k to 109k input tokens, so possibly higher), advances 9 batches ≈ $2.70. Tests on 2026-12-08 cost about $9.70. Dated advances queries double in a week that spans two months. Roughly the same total as before (~$8–9), with every query searched instead of 10 searches per category. Levers if cost matters: fewer queries in queries.yml, `UNIT_EXTRA_SEARCHES` 2 → 1.

**Not tested live.** Failed search, API-error retry, pause_turn resume, the time/spend/failure limits (offline tests only); live run with Sheets writes; multi-week catch-up (a 4-week advances catch-up is ~36 batches and will hit the 45-minute limit: rerun the weeks the digest names).

**Still open.** Qwen4 staged twice under "Alibaba (Qwen)" and "Alibaba (Qwen Team)": the milestone duplicate check compared company names exactly (fixed 2026-12-09, see "AI Advances duplicate check"). The job reply limit was raised to 16,000 after the full job run. Sheets append retry is not idempotent (a transport error after a successful write could duplicate rows; none seen: AI Advances has 24 rows as expected). Recall varies run to run with search results.

## AI Advances: high + medium only (2026-12-08, owner-approved)
The full dry run would have staged 31 rows in one week. Owner ruling: stage high and medium significance only. `process_advances` leaves "low" rows out of staging and lists them in the digest ("Left out, low significance").
- Finding: under the old wording the model rated 0 of those 31 rows low (15 high, 16 medium), so the filter alone would have removed nothing. The prompt now defines the three levels; "low" covers routine updates, regional rollouts, statements, speeches, calls for regulation, testimony, reports, requests, rumours and follow-up coverage.
- UNTESTED live: whether the new definitions change the ratings. Offline tests cover the filter and the prompt text only. A full advances dry run costs about $2.66 (estimate); Monday 2026-12-14 is the first real run.

## Workflow B first live run (2026-12-08, owner chose Barclays)
- New `only` input (`publish.py --only TEXT`): rows whose Company does not contain the text are skipped untouched (no stamp). Needed because `limit 1` alone would have published American Express.
- Dry run 48151411862 (`only` = Barclays): one row, evt-102; artifact reviewed.
- Live run 48151884489: bot commit 78db142; deploy dispatched from the workflow token and succeeded (48152188021); staging row stamped "Published 2026-12-08" with the archive link (read back from the sheet).
- Live site checked by curl: 99 events, evt-102 Barclays 2026-10-22, 5,000 jobs; events total 333,166; meta.json 2026-12-08; archive page and screenshot return 200; HoneyBook page links to Barclays. Rendered headline on /widget/stats: 334,366 (layoffs 333,166 + jobs never created 1,200), up 5,000 from 329,366.
- Tracker: finalize logged "Barclays already present, not appended". The skip path is verified; a real tracker append is still UNTESTED live.
- The screenshot is the top of the page only (headline, byline, a black video box); 1280x720, the same size as the existing archive screenshots. The 5,000 figure is not in the image.
- Bot commit data diff: +29 lines in job-displacement-events.json, +13 in the manifest, 1 line in meta.json; no reformatting.

## Known Constraints (Verified)
- Planned tab column order differs (Approval, Archive Link, Archive Status): all code maps by header name.
- Jobs Never Created entries have no region/country/industry fields.
- Milestone ids: ms-NNN max is ms-331; ms-bNNN ids are ignored by `next_id`.
- `validate-job-categories.mjs` runs without `npm ci`.

## UNTESTED - requires live verification
- Tracker append of a new row (the one live run hit the "already present" skip).
- Workflow B status notes on a real run: "Needs Edit", "Needs Manual Capture", "Retry next run" (harness only); planned, created, never and AI Advances rows (only a losses row has been published live).
- Keep-alive: whether an API enable resets GitHub's 60-day timer.
- Verified live 2026-12-08 by run 48151884489: the Sonnet description call, Playwright on the Actions runner, Sheets read + stamp, deploy dispatch from the workflow token.

## AI Advances is not caught up for November and December (owner, 2026-12-08)
- Staging (24 rows): model releases stop at 2026-10-20. November and December have 11 rows, none a model release, all from the old single sweep (at most 10 searches). The new batch code has only dry-run 2026-12-01 to 12-08.
- Dashboard: ai-milestones.json ends 2026-10-02 (421 entries); no staged AI Advances row is Approved or published yet.
- Catch-up needed: 2026-10-27 to 2026-12-07, live. Planned offline with `plan_units`: 62 batches in 6 weekly slices, too many for one run (45 minutes, $10). Split into three runs: 10-27 to 11-09 (26 batches), 11-10 to 11-23 (18), 11-24 to 12-07 (18). Monday's scheduled run covers 12-08 onward.
- Cost: about $18 in total at about $0.30 per batch (estimate from run 48145383533; each digest has the run's own figure).
- Slice 1 run live 2026-12-08 (owner-approved), run 48181062192, 2026-10-27 to 2026-11-09: 26 of 26 batches ok on the first attempt, 75 of 75 queries, 123 searches, 0 search errors, 26.5 minutes, $7.29 estimated ($0.28 per batch). 67 candidates: 30 staged, 10 duplicates skipped, 24 failed the gate (23 confidence under 70, 1 index page), 3 left out as low significance. Staging read back: 54 rows (24 + 30), no repeated block.
- First live run of the new research code, and first live evidence for the low-significance filter: the model rated 3 of 67 low (GPT-6 Rosalind research preview, xAI Data Bot, Muse on smartwatches). Whether those calls are right is the owner's judgement.
- A Sheets transport error (BrokenPipeError) was retried once during this run; the log does not say on which call. The sheet has each new row once.
- For owner review in the new rows: Gemini 4 Carbon staged twice ("Google DeepMind" and "Google": the exact-name duplicate gap again); Cohere staged twice for one event (equity stake, Series E close); about 12 rows cite roundup or tracker pages (most flagged ⚠; FuriosaAI and Upwind are not flagged, Anthropic's Japan filing cites Wikipedia); the OpenAI funding-cut quote reads "$1.25 trillion from $1.4 billion", as written at the source.
- Slices 2 and 3 run live 2026-12-09 UTC (owner-approved). Run 48195571211 (11-10 to 11-23): 18 of 18 batches ok first attempt, 83 searches, 0 search errors, 18 minutes, $5.07; 63 candidates: 29 staged, 11 duplicates, 10 gate fails, 13 low (by subtraction). Run 48195601306 (11-24 to 12-07): 18 of 18 batches, 83 searches, 0 search errors, 19 minutes, $5.13; 45 candidates: 28 staged, 2 duplicates, 8 gate fails, 7 low (by subtraction). The second run waited in the shared queue as designed.
- Catch-up total: 62 batches, 289 searches, 0 search errors, $17.49 estimated (planned: about $18). Staging read back: 111 rows = 24 + 30 + 29 + 28. AI Advances is now researched through 2026-12-07; Monday's run covers 12-08 onward.
- Repeats the duplicate check missed (it compares company names exactly), about 11 of the 87 new rows:
  - Same event twice in one run under two company spellings: Gemini 4 Carbon announced (10-28), Gemini 4 Carbon available (11-10), Qwen4-Max (11-16), BIS remote-access chip rule (11-16), Qwen4-35B-A3B (12-04).
  - Same event, two angles: Cohere (10-29).
  - Repeats of rows the owner already Approved: Anthropic cryptography disclosure (12-01 vs 11-30), EU AI Act marking duty (12-02), Cognition $3B round (12-03 vs 12-05), Anthropic/OpenAI joint statement (12-05), DeepSeek $15B round (staged 11-20, Approved row says 10-22: dates conflict, check the source).
  - Follow-ups of earlier rows, owner's call: Genie 4 rollout (11-18), Muse Glimmer 30B (11-18 vs Approved 10-19), AMD completes World Labs (11-16), Anthropic IPO pricing (11-18), Tencent Hy4 Flash launch and open weights (11-16, 11-18).
- Fixed in code 2026-12-09 (owner-approved), see "AI Advances duplicate check" below. The repeats already in staging stay there for the owner to reject; the sheet was not touched.
- Owner has already marked the first 24 rows: 23 Approved, 1 Rejected. None published. Some Approved rows cite index pages (anthropic.com/news/announcements, x.com/OpenAINewsroom, ai.meta.com/research/, mistral.ai/news/), so Workflow B would archive the index page, not the announcement. Workflow B has not published an AI Advances row live yet.

## AI Advances duplicate check: company spellings and near dates (2026-12-09, owner-approved)
- Was: same company (exact text after normalizing), same calendar month, names sharing at least half of the shorter name's words. Replayed over the 111 staged rows it flagged 0.
- Now (`find_duplicate_advance` in research.py): the company matches when one name's words are all in the other, with or without the bracketed part ("Google" / "Google DeepMind", "Alibaba (Qwen)" / "Alibaba (Qwen Team)", "European Union (AI Office)" / "European Union (... AI Act)"); the dates match when they share a month or are within 3 days (`ADVANCES_NEAR_DAYS`); the name rule is unchanged. Applies to staging rows, published milestones and rows within one run. A blank or odd date in the sheet cannot crash the run (it only ever matches by month).
- Each skipped repeat is now printed in the log and listed in the digest as "Skipped as a repeat: ... (matches: ...)", so a wrong match can be seen. Before, the digest gave only a count.
- Offline replay of the 111 staged rows (fixture `automation/tests/fixtures/advances_staged_2026-12-08.json`) flags 10: the 9 listed repeats (Gemini 4 Carbon x2, Qwen4-Max, BIS rule, Qwen4-35B-A3B, Anthropic cryptography, EU AI Act, Cognition, joint statement) plus Tencent Hy4 Flash open weights (11-18, two days after the launch row; listed above as the owner's call, now skipped automatically and shown in the digest).
- Not caught, by design: Cohere's two rows (same company and day, different wording: no shared words) and DeepSeek's $15B round (dates 29 days apart). Follow-ups weeks apart (Genie 4, Muse Glimmer, AMD/World Labs) still stage.
- Window choice: 7 days also merged two distinct pairs in the same rows (Anthropic S-1 filing vs Japan filing; OpenAI funding-target cut vs $11B tranche), so 3. The window was tuned on the same 111 rows it is tested on.
- Check against the 421 published milestones (owner-approved as distinct): the new rule pairs no more of them than the old rule did (0 added).
- Found while checking (fixed later the same day, see "AI Advances name rule" below): the name rule itself pairs 25 published milestones that are different events from one company in one month, e.g. "Claude Sonnet 4.6 Released" vs "Claude Opus 4.6 Released", "GPT-5.2-Codex Released" vs "GPT-5.2 Released", "OpenAI Releases GPT-6.1 Sol" vs "OpenAI Releases GPT-6 Sol and GPT-6 Luna". So a second model in a family released the same month can be skipped as a repeat. The catch-up runs skipped 23 candidates as duplicates (10 + 11 + 2); the logs did not name them, so how many were wrong skips is unknown. From now on the digest names each one.
- The looser company match widens that weakness: "Google" and "Google DeepMind" now count as one company, so a new Gemini 4 model in December could have been skipped as a repeat of the staged "Gemini 4 Live" row (no longer true: superseded by the model rule in "AI Advances name rule" below). A skipped row is not staged; the digest line is the only trace.
- 148 offline tests pass (10 new; 6 of the 10 fail on the old code). No workflow runs the tests. UNTESTED live: first real use is Monday 2026-12-14.

## AI Advances name rule: sibling models are separate milestones (2026-12-09, owner-approved)
- Problem: the name rule (share half of the shorter name's words) paired 25 published milestones that are different events, mostly two models of one family in one month.
- Now (`names_repeat` in research.py):
  - The names must share a word besides the company's own name ("Mistral Timestral" / "Mistral Voxtral" no longer match on "Mistral").
  - When either side is a model release (Type column, `type` / `types` in ai-milestones.json), the two names must be the same once the company and filler words (released, launched, announced, general availability, all users, model...) are removed. "Claude Sonnet 4.6" / "Claude Opus 4.6", "GPT-5.2" / "GPT-5.2-Codex", "GPT-6 Sol and Luna" / "GPT-6.1 Sol" are now separate.
  - Every other type keeps the half-the-words rule, so reworded news of one event (funding rounds, rules, statements) is still caught.
- Two rules were tried on the real rows. Both left 2 wrong pairs among the 421 published and caught 9 of the staged repeats. The one not chosen applied the exact-name rule to any two names carrying a number; it would also separate funding news that writes an amount two ways ("$115 billion" / "$115B").
- Result on the 421 published milestones: wrong pairs 25 -> 2. The 2 left are not model releases: "Stitch UI Design Tool Introduced" / "Flow AI Filmmaking Tool Introduced", and "US Lifts Export Controls on Fable 5 and Mythos 5" / "US Directive Suspends Fable 5 and Mythos 5 Access".
- Result on the 111 staged rows: 9 flagged (was 10). Tencent Hy4 Flash open weights now stages as its own row again.
- Cost of the stricter rule: a repeat of one model release stages twice when the two names differ by a real word ("Claude Fable 5.2 and Mythos 5.2" vs "Claude Fable 5.2"; "Voxtral 3 audio family" vs "Voxtral 3"). The owner rejects one. A row staged twice is visible; a row skipped is not, so the rule errs toward staging.
- A model release the research run gives another type (for example company-launch) falls under the looser rule.
- Cost not measured: the 23 candidates the old rule skipped in the catch-up runs were not saved (no run artifacts, names not in the logs), so how many repeats the stricter rule would now stage is unknown.
- `advances_keys_from_local_json()` run for real: 421 keys, each with a type (114 model releases).
- 155 offline tests pass (7 new). UNTESTED live until Monday 2026-12-14.

## AI Advances staging first pass (2026-12-09, owner asked: "Yes, do it")

The owner said 87 rows were too many to approve by hand, so the first pass was done for him. Full per-row record: `tests/advances-first-pass-2026-12-09.md` (decisions as data: `.json` beside it; raw checker output: `tests/advances-verify-rows-*.json`).

- Result on the 87 new rows (sheet rows 26-112): 46 Approved, 12 Rejected (11 repeats or already published, 1 with an unsupported date), 29 left blank for the owner (unnamed-source reports, weak sources, unverified dates, descriptions with a contradicted detail).
- 21 of the 45 Approved rows had a roundup, tracker or blocked link replaced with the organisation's own page, a filing, a government page or a major outlet; 4 had the date corrected to the primary page (rows 38, 45, 86, 112).
- Owner's 23 earlier Approved rows: link and attribution replaced on 12; nothing else touched. Rows 2, 6, 12 and 13 now link to a page that contradicts the row (IPO price, Palo Alto date and terms, Baseten and Cognition dates) and would publish wrong; fixes listed in the record, NOT applied.
- "Approved" here means event, date and source confirmed. Description details were not all checked; rows with a contradicted detail were held.
- Method: six Sonnet subagents (one trial batch first), then every replacement link re-fetched directly and compared with raw page text. Subagent fetches return summaries, so every link on an Approved row was re-fetched and read as raw text (quote and date) by the main session.
- NOT done: no Workflow B run. Milestone publishing has still never run live.

**Company IDs: fixed 2026-12-09, see the next section.**

**Duplicate check gap:** row 41 (AMD to acquire World Labs, staged as 2026-10-27) is already published as ms-312 (2026-09-28). A candidate with a date wrong by a month passes the same-month-or-3-days rule.

## AI Advances company IDs (2026-12-09, owner-approved: "Yes, fix IDs")
- Problem: publish built the timeline's company ID by slugging the staged Company cell, so 68 Approved rows would have created `mistral-ai` beside `mistral`, `european-union` beside `eu`, `typesafe-ai` beside `typesafe`, separate IDs for US agencies and states, and one joined ID per multi-company row. The timeline also showed the raw ID for any company without a display name (live for `nvidia`, `microsoft`, `alibaba`, `amd` and 16 others).
- Fix in `automation/publish.py`: `resolve_milestone_company`, used only for AI Advances rows. Order: `MILESTONE_COMPANY_ALIASES` (full text, then the text before the first bracket), jurisdiction rules, then the shared `resolve_company_slug` on the text before the first bracket. `resolve_company_slug` itself is unchanged, so the job tabs behave as before. Staged Company cells are not edited.
- Filing rules: other spellings go to the existing ID; joint rows go to the first-named company or the acquirer (owner confirmed 2026-12-09: "keep first named"; the entry then shows under that company only) (OpenAI and Anthropic -> `openai`, Meta Platforms / Sierra -> `meta`, Saudi Aramco / Humain -> `saudi-aramco`); government bodies go to their jurisdiction the way ms-144, ms-285 and ms-295 were filed (US agencies, Congress, Colorado, New York -> `us`; FCA -> `uk`; EU AI Office -> `eu`); "Government of X" -> X (`vietnam`); a bare "United States", "United Kingdom" or "European Union" -> `us`, `uk`, `eu`; the multi-government Paris declaration -> `international` (a new ID, invented here).
- The US and UK rules need a government word (department, congress, bureau...) unless the name is the bare country, so "U.S. Steel" and "UK Biobank" stay companies.
- The build log now prints each AI Advances row's company ID, marks IDs not yet on the timeline as NEW, and lists them at the end of the run.
- `src/pages/AITimelinePage.tsx`: display names for the 20 live IDs that had none and for the 24 new company IDs the staged rows produce; `un`, `vietnam` and `international` added to the jurisdiction list.
- Tested: 156 automation tests pass (new `test_milestone_company_ids`, 40 names); the resolver run over the Company text of all 111 staged rows gives 44 IDs, every one a single intended company or jurisdiction (`tests/advances-company-ids-2026-12-09.txt`); a script confirmed every live ID (69) and every staged ID has a display name; `tsc -b` clean; local preview of /ai-advances shows no raw ID in the 69 filter entries or the 421 cards.
- Pushed 2026-12-09 (9f6a6df); deploy run 48437892023 succeeded; the live /ai-advances page shows no raw ID in its 69 filter entries or 421 cards (checked in the browser).
- UNTESTED: against the live sheet. The Workflow B dry run is the first real check.
- Limit: a new company published later still shows its raw ID until a display name is added; the publish log lists it.
- Superseded the same day by the company reference file (next section): the alias table and the page tables described above are gone.
- Found (fixed by the reference file, next section): the AI Companies page (`src/pages/CompanyPage.tsx`) had its own name table (`COMPANY_DISPLAY`) and its own jurisdiction list, which `scripts/og/site-data.mjs` reads for the static company pages and share images. Every milestone company gets a page there. A company with no entry and no job data shows its raw ID in the app (seen in the local preview of /companies 2026-12-09: 12 of 153 entries, among them alibaba, nvidia, spacex, stripe, helsing) and a prettified ID on the static page ("Z AI", "Datologyai"). The 68 Approved rows add 14 such companies. `vietnam` and `international` are not in that page's jurisdiction list (only held rows 50 and 77 produce them).
- Not changed, proposed: (1) the timeline card's "Source" link reads `source`, publish writes `sources`, so new entries would show no source link (402 of the 421 live entries have only `sources` and show none today; 19 have `source`); (2) research's repeat check compares the staged company text with the published ID, so "U.S. Department of Commerce" does not match a published `us` entry; staged rows staying in the sheet cover this for now.

## Company reference file (2026-12-09, owner-approved: "Yes, build it")
- Problem: company names and IDs lived in three tables (alias table in `publish.py`, `COMPANY_LABELS` in the timeline page, `COMPANY_DISPLAY` in the AI Companies page, which the share-image script scraped). 12 companies showed a raw ID on AI Companies, and the 68 Approved rows would have added 14 more.
- Built: `src/data/company-registry.json`, 97 lines (82 companies, 15 jurisdictions), one JSON object per line: `id`, `name`, `kind`, `aliases`, and `added` on lines publish wrote. Seeded from the timeline tables; the tables agreed on every name (checked by script before the merge).
- Publish (`resolve_milestone_company(name, mapping, lookup)`): the file first (listed spellings, then IDs, then names; full text, then text before the first bracket), then the jurisdiction rules in code, "Government of X", joint names, then the job data's IDs or a slug. A joint name ("A and B", "A / B", "A, B", "A + B") goes to its first company only when that company is in the file; otherwise the row is stamped Needs Edit and nothing is added (same for a name with no Latin letters, which would give an empty ID); adding the text to a company's `aliases` clears the hold on the next run. Any other unlisted company gets a line appended and is listed at the end of the log and in the plan (`new_companies`).
- Owner approved auto-add. The Needs Edit hold for unlisted joint names is an exception added while building, so a joint name can never become a company of its own. Owner to confirm.
- Site: `src/utils/companyRegistry.ts` gives both pages names and the jurisdiction list; `COMPANY_DISPLAY` keeps descriptions only; `scripts/og/site-data.mjs` reads the file.
- Deploy check: `scripts/validate-company-registry.mjs` in `deploy.yml` and `publish.yml`. `publish.yml` now stages the file with `public/data`.
- `japan-gov` stays a company (it has a live AI Companies page). `us-government` stays as an old jurisdiction ID; "US Government" and "United States" resolve to `us`.
- Tested: 159 automation tests (reference-file integrity, load-and-save byte-identical, auto-add line, joint names, and `test_build_advances_company_ids_offline`, which runs `build()` on copies of the data files with eight made-up rows: six publish under the right IDs, `acme-robotics` and `peru` are each added once, "Zeta Labs and OpenAI" is stamped Needs Edit and adds nothing); the 111 staged rows resolve to exactly the same IDs as the committed mapping (`tests/advances-company-ids-2026-12-09.txt`, byte-identical); the check passes on the real file and fails on a broken copy (bad kind, duplicate ID, missing `nvidia`); `tsc -b`, eslint, full build, prerender (153 company pages, same IDs as before) and share images run locally with no data file touched; preview: /companies has the same 153 companies with 12 names fixed, /ai-advances has no raw ID, company detail pages show name and description.
- UNTESTED: against the live sheet. All 68 Approved rows resolve to listed IDs, so the Workflow B dry run will not exercise auto-add or the hold; those are covered only by the offline test.
- `research.py` untouched.

## Workflow B dry run on AI Advances (2026-12-09, owner: "Yes, dry run")
- Run 48443887815 on main (`9f6a6df`, before the company reference file), `dry_run=true`, no `limit` or `only`. Success; commit and finalize steps skipped. Nothing written to the repo or the sheets.
- Result: 70 would publish, 2 held. 68 AI Advances rows (ms-332 to ms-399, dates 2026-10-06 to 2026-12-08), Vodafone Germany (evt-103, 2,300 jobs), Kroger planned (plan-021, 3,000 jobs).
- Held: American Express (AI Job Losses row 2): Mode blank. SAP SE (Planned_Announced row 3): jobs is not one whole number, Category and Mode missing.
- Checked against a scratch copy with the run's diff applied: 421 -> 489 milestones, the 421 existing entries byte-identical, IDs unique, every type and significance value already in use, every row's company ID equal to the committed mapping (`tests/advances-company-ids-2026-12-09.txt`) and present in the company reference file.
- 14 company IDs are new to the timeline: palo-alto-networks, baseten, liquid-ai, upwind, cohere, guidewire, saudi-aramco, marvell-technology, five9, zipline, isomorphic-labs, elastic, z-ai, f5. The timeline already has their names. The AI Companies page on main does not, so a live run before the reference file is pushed would show 14 raw IDs there.
- New entries are appended in sheet order, so `ai-milestones.json` is no longer date-sorted (it was). Checked every reader in `src/` and `scripts/`: the timeline and the share images sort by date themselves. One reader does not: `scripts/prerender-seo.mjs:335` lists a company's last 15 milestones in file order (`slice(-15).reverse()`), so the static company pages for openai, anthropic, meta, microsoft and nvidia would list a few new entries slightly out of date order. No entry is dropped (every new date is later than every old one). `CompanyPage.tsx` sorts by date before reading "First Milestone". Not fixed; needs approval (either sort new entries into place at publish, or sort in the two readers).
- The milestone `category` field is read nowhere in `src/` or `scripts/` (grep 2026-12-09), so the site does not show it.
- All 68 publish with `category: ""` (code-owned, owner decision 2026-12-08), including rows 2-13 where the owner had typed one. 404 of the 421 existing entries carry a category.
- The 7 funding rounds publish as type `partnership` (the staged Type).
- Rows 2, 6, 12 and 13 would publish as staged, uncorrected (row 2 "priced between $70.00 and $78.00"; row 6 dated 2026-11-19; rows 12 and 13 dated 2026-12-05).
- New entries have `sources` only, so timeline cards show no Source link (open decision).
- Model use: two description calls for the two job rows (about 5,100 input and 700 output tokens in total). AI Advances rows make no model call.
- First real run of the per-row `company id` log lines: worked. The reference-file code (auto-add, hold) was not in this run.
- Evidence: `tests/dry-run-2026-12-09-plan.json`, `tests/dry-run-2026-12-09-advances-rows.json`, `tests/dry-run-2026-12-09-changes.txt`.

## Company reference file pushed; repeat dry run (2026-12-09, owner: "Yes, push it")
- Commit `ad612bd` pushed to main. Deploy run 48469963338 succeeded; its log shows "Company reference file OK (97 entries)", 153 company pages, 296 share images.
- Live site checked in the browser: /companies has 153 companies, the 12 raw IDs now show names (Nvidia, Alibaba, SpaceX, Stripe, Japan Government...), none left raw; /ai-advances has 69 filter entries and 421 cards, no raw ID; /companies/nvidia heading is "Nvidia"; no console errors.
- Repeat dry run 48470254594 on `ad612bd`: success, same result (70 would publish, 2 held), new "Validate company reference file" step passed. Its `ai-milestones.json`, `archive-manifest.json` and `meta.json` changes are identical to the first run's. The only differences are model-written wording on the two job rows (Vodafone Germany and Kroger descriptions, Kroger publisher text), which varies run to run. The reference file was not changed by the run (no company was new to it), so auto-add and the hold are still covered only by the offline test.
- Next: limited live run. Candidate `only` = "Mistral" (rows 23, 24, 25; existing ID; matches no job row and none of rows 2, 6, 12, 13).

## First live AI Advances run: Mistral only (2026-12-09, owner: "Yes, run Mistral")
- Run 48471889597 on `ad612bd`, `dry_run=false`, `only=Mistral`. Success. 3 published, 0 held: rows 23, 24, 25 as ms-332 (Mistral Large 4, public preview), ms-333 (Timestral), ms-334 (Voxtral 3 audio model family), all under `mistral`. No job row matched.
- Bot commit `3bf9fbe`: `ai-milestones.json` (+54 lines, 421 -> 424) and `meta.json` (2026-12-08 -> 2026-12-09). The reference file was not touched (no new company).
- Sheet read back: the three rows show "Published 2026-12-09" and "ai-milestones.json ms-332/333/334". Row 22 (xAI) and row 26 (Google DeepMind) untouched.
- BUG FOUND, deploy built the old commit. The workflow pushed at 04:26:38Z and dispatched `deploy.yml --ref main` at 04:26:40Z; GitHub still resolved `main` to `ad612bd`, so deploy 48471986145 succeeded but rebuilt the previous commit and the site stayed at 421. The Barclays run on 2026-12-08 did not hit this, so it is a timing race, not a constant.
- Recovered by dispatching `deploy.yml` again by hand (run 48472299335, built `3bf9fbe`, success). Live check after it: site data has 424 milestones and meta 2026-12-09; /ai-advances shows 424 cards with the three entries labelled "Mistral AI", newest date Oct 20, 2026, filter "Mistral AI (8)", no raw ID; /companies/mistral lists all three; no console errors.
- Not fixed (needs approval). Proposed: in `publish.yml`, after the push, wait until the GitHub API reports `main` at the pushed commit (poll up to about a minute) before dispatching the deploy. Until then: after every live run, compare the deploy run's commit with the publish commit and dispatch the deploy again if it is behind.
- As expected and still open: the three cards show no Source link.

## End-to-end review before the 65-row run (2026-12-09, after owner: "We need to stop running into bugs")
Read-only. Nothing changed, nothing run live. Scope: `publish.yml`, `deploy.yml`, `publish.py` build and finalize, every reader of `ai-milestones.json` in `src/` and `scripts/`, and the 65 remaining Approved rows.

Rehearsal: scratch clone of `3bf9fbe` with all 65 rows plus Vodafone Germany and Kroger added. Both checks pass, build, prerender and share images succeed: 489 milestones, 169 company pages (16 new), 312 share images. New company pages carry proper names (Palo Alto Networks, F5, Z.ai, Baseten, Saudi Aramco). Not covered: the pages rendered in a browser with 489 entries (the live page renders 424 with the same code).

Problems, all of them:
1. Deploy builds the wrong commit (found in the live run). The dispatch names the branch, not the commit.
2. Deploy fails about 1 run in 5 (open since 2026-12-08): the publish step asks for the artifact before it is listed. The live run went ahead on top of this known issue.
3. "Already published" check matches on date + source link only (`already_in_json`). Two different milestones from one announcement on one day would be treated as one: the second is skipped and stamped Published. Live data already has two such pairs (Veo / Imagen 3, 2024-05-14; Apple Intelligence / Apple-OpenAI, 2024-06-10). None among the 65.
4. Static company pages list the last 15 milestones in file order (`prerender-seo.mjs:335`); every other reader sorts by date. Rehearsal shows Nvidia listed Nov 30, Dec 1, Dec 1, Nov 17.
5. Already there, not new: the timeline card links only the old `source` field; 405 of 424 entries have `sources` and show no link.

Checked and fine: a re-run after a failed finalize publishes nothing twice; stamps go to the planned row number, so rows sharing a company and date (6 pairs among the 65) are stamped correctly unless the sheet is re-sorted during the two-minute run; all types and significance values already in use; no empty fields, no future dates, all links https; no repeat of a live entry except the two below; concurrency groups stop two publishes or two deploys overlapping; keepalive workflow covers the 60-day cron rule.

Content, owner's call (recommendations): row 19 "GPT-6 Sol and GPT-6 Luna (October 2026 update)" is a system-card update to the live Sep 22 entry (reject); rows 27 and 56 are Gemini 4 Carbon announced (Oct 28, limited) and generally available (Nov 10) (keep 27, reject 56); rows 2, 6, 12, 13 need the corrections already listed. A full run with no `only` also publishes Vodafone Germany (+2,300 on the headline) and Kroger planned, and stamps American Express and SAP SE "Needs Edit".

One change proposed (not applied): (a) publish passes the pushed commit to the deploy and `deploy.yml` checks out that commit (actions/checkout `ref` accepts a SHA, per its README); (b) split `deploy.yml` into build and deploy jobs, GitHub's standard layout, UNTESTED until a few manual deploys run; (c) add the name to the already-published check for AI Advances, with a test on the Veo / Imagen 3 pair; (d) sort by date at `prerender-seo.mjs:335`; (e) if the owner wants Source links, the card reads `sources[0]`. Then: rehearsal again, a few manual deploys, one dry run, one live run.

## The one change, applied (2026-12-09, owner: "Yes, apply it")
- (a) `publish.yml` dispatches `deploy.yml` with `-f ref=<pushed commit>`; `deploy.yml` checks out `inputs.ref || github.sha`.
- (b) `deploy.yml` split into `build` and `deploy` jobs.
- (c) `already_in_json` also compares the name when the row has one (AI Advances). Test uses the live Veo / Imagen 3 pair.
- (d) `scripts/prerender-seo.mjs` sorts a company's milestones by date before taking the last 15.
- (e) Timeline card links `source` or, without it, the first of `sources`.
- Verified before the push: 160 tests, `tsc`, eslint; rehearsal clone with 489 milestones rebuilt, all 71 company pages with milestones list newest first (Nvidia now Dec 1, Dec 1, Nov 30, Nov 17); preview: 424 of 424 cards have a Source link with an http(s) address, no console errors.
- Deploy and dry-run results after the push: see the next section.

## After the push: deploys and dry run (2026-12-09)
- Commit `74310f6`. Four deploys in a row succeeded with the two-job layout (build=success, deploy=success each): the push deploy 48476626859 and three manual dispatches 48476898105, 48477160389, 48477425561. Four clean runs do not prove the 1-in-5 artifact failure is gone; keep counting.
- Exact commit: manual dispatch 48476898105 was given `ref=74310f6...`; its log shows `git fetch ... origin 74310f650d5c...` and `git checkout --force 74310f650d5c...`. The path from `publish.yml` itself (`-f ref="$(git rev-parse HEAD)"`) first runs in the next live publish: UNTESTED until then.
- Dry run 48477677939 on `74310f6`: success. 67 would publish (65 AI Advances, Vodafone Germany, Kroger), 2 held (American Express, SAP SE), 0 wrongly treated as already published. The three stamped Mistral rows were skipped.
- Live after the deploys: /ai-advances shows 424 cards, all 424 with a Source link, no console errors. The date-sort fix has no visible effect yet (live data is still in date order).
- Blocking the 65-row run now: rows 2, 6, 12, 13 corrections and the owner's call on rows 19 and 56.

## Six staging row edits (2026-12-09, owner: "Yes, apply them")
Each company page was re-read from raw page text the same evening (curl for anthropic.com, baseten.co, cognition.com; the browser for sec.gov) before the cell was written. All cells read back from the sheet afterwards.

| Row | Cell | Was | Now | Page says |
|---|---|---|---|---|
| 2 Anthropic IPO | Description | "...closed its proposed initial public offering of Class A common stock, including full exercise of the underwriters' option and a concurrent private placement, after pricing the offering between $70.00 and $78.00 per share." | "Anthropic, PBC closed its initial public offering of Class A common stock at a public offering price of $83.00 per share, including full exercise of the underwriters' option and a concurrent private placement." | "at a public offering price of $83.00 per share"; published Nov 20, 2026 (date unchanged) |
| 6 Palo Alto Networks | Date | 2026-11-19 | 2026-11-18 | "SANTA CLARA, Calif. — Nov. 18, 2026" |
| 6 Palo Alto Networks | Description | "...would acquire AI startup Applied Compute, which develops post-training and inference technology for open-weight models, in a deal valued at $4.5 billion including roughly $500 million in cash and prepaid compute commitments." | "Palo Alto Networks announced a definitive agreement to acquire Applied Compute, a platform for post-training and inference of open-weight AI models, in an all-stock transaction valued at $4.5 billion." | "The all-stock transaction is valued at $4.5 billion, subject to adjustments." |
| 12 Baseten | Date | 2026-12-05 | 2026-12-03 | "Published December 3, 2026" |
| 12 Baseten | Description | "...at a $30 billion valuation, per Crunchbase." | same without ", per Crunchbase" | "our $3B Series G, bringing Baseten to a $30B valuation" |
| 13 Cognition | Date | 2026-12-05 | 2026-12-03 | "2026.12.03" |
| 13 Cognition | Description | "...at a $78 billion valuation, per Crunchbase." | same without ", per Crunchbase" | "raised over $3 billion at a $78 billion valuation" |
| 19 GPT-6 Sol and Luna (October 2026 update) | Approval | Approved | Rejected | an update to live entry ms-306 (Sep 22) |
| 56 Gemini 4 Carbon general availability | Approval | Approved | Rejected | row 27 (announced Oct 28) covers the model |

- Not changed: row 6's Name still reads "acquires ... for $4.5B" (the release says agreement to acquire).
- AI Advances tab now: 66 Approved (3 Published, 63 to publish), 15 Rejected, 30 blank.
- Dry run 48478453307 after the edits: success. 65 would publish (63 AI Advances, Vodafone Germany, Kroger), 2 held (American Express, SAP SE). Its diff carries the four corrected descriptions and dates.
- Nothing now blocks the full live run except the owner's go. First real test there: the publish run handing its commit to the deploy.

## Full live run (2026-12-09, owner: "Yes, publish")
- Publish run 48478761055 on `6dd9e90`: success. 64 published (63 AI Advances `ms-335`..`ms-397`, Kroger `plan-021`), 3 held. Bot commit `5320609`, 7 files. Plan saved: `tests/live-run-2026-12-09-full-plan.json`.
- **Commit hand-off works (first real test):** deploy 48478951577 was dispatched by the publish run, ran `git checkout --force 5320609f00e8...`, build=success, deploy=success. Live data changed on that deploy; no manual re-run.
- Deploys with the two-job layout: 7 of 7 green since `74310f6`.
- Live checks: 487 milestones (424 + 63), IDs unique, newest 2026-12-08; all 487 timeline cards have a Source link; 83 company filters, none raw, 14 new names correct; /companies 168 cards, none raw; rows 2, 6, 12, 13 live with the corrected text and dates; rows 19 and 56 absent; Kroger 3,000 in planned (19 entries, 155,885), its archive page 200; Nvidia static page newest first (Dec 1, Dec 1, Nov 30, Nov 17); no console errors. `meta.json` already 2026-12-09, unchanged.
- Sheet: all 66 Approved AI Advances rows stamped Published with their `ms-` ID; Kroger stamped Published with its archive link; American Express and SAP SE stamped Needs Edit. Tracker: the run log says Kroger was already in Planned/Announced (same company and date) and was not appended; the tracker sheet itself was not read.
- **Held, not forecast: Vodafone Germany** (AI Job Losses row 4): "Needs Manual Capture (HTTP 403)". The source link (an Invezz roundup) refuses automated fetches; curl gets 403 too. Headline total did NOT gain 2,300 (layoff file unchanged at 99 events; the number on the dashboard page was not read). All four dry runs fetched and captured this page (each logged `evt-103`); the live run got 403 on the same link, so the block is intermittent and no dry run could have shown it. This is the designed hold, not a fault, but the forecast given to the owner (65 published, +2,300 headline, 16 new company pages) was wrong: 64 published, headline unchanged, 15 new company pages (153 to 168).
- Vodafone: the staged link is a third-party roundup, not the company's statement, so a manual screenshot would archive a secondary source. Better: replace the link with Vodafone's own announcement. Lead only (search summary, UNVERIFIED): titled "Einfachere Strukturen, mehr KI & stärkere Wettbewerbsfähigkeit"; its page was not found in one newsroom search (2026-12-09). Reports say about 2,300 jobs "cut or relocated" over two years, so the count may not be all cuts: owner's call. A plain re-run may also pass, since the block is intermittent.
- Kroger's archived screenshot was opened: it shows the KOMO article headline and byline, no consent wall.
- Still open: 30 blank AI Advances rows; American Express Mode; SAP SE jobs number, Category, Mode; Workflow B daily schedule; auto-approve rule.

## Vodafone Germany: the company's own page (2026-12-09, owner: "Yes, find it")
- Found: https://unternehmen.vodafone.de/newsroom/beschleunigter-umbau-durch-einfachere-strukturen-mehr-ki-staerkere-wettbewerbsfaehigkeit (HTTP 200 via curl; `datePublished` 2026-11-09; headline "Vodafone beschleunigt Umbau: Einfachere Strukturen, mehr KI & stärkere Wettbewerbsfähigkeit").
- Raw page text (read directly, not from a summary):
  - "Der Personalbestand wird in den kommenden zwei Geschäftsjahren um rund 2.300 Stellen reduziert." The page never says relocated; "cut or relocated" is press wording.
  - "Mit den strukturellen Veränderungen und dem erhöhten Einsatz von KI gehen auch Einsparungen bei Sach-, Betriebs- und Personalkosten einher."
  - "Der Einsatz von KI wird im gesamten Unternehmen ausgeweitet." AI examples: network faults, ad campaigns, support for customer-service staff. The page does not say which roles are cut; the staged row says "customer service roles" and Category customer-support.
  - Other stated causes: price competition, shrinking TV market, general cost pressure.
- Capture rehearsal (publish.py's `capture_source`, playwright 1.65.3 in the scratch folder):
  - As the code is: capture reports ok, but the screenshot is covered by Vodafone's cookie dialog (`tests/vodafone-capture-as-is-2026-12-09.jpg`). The row would publish with a useless screenshot. `CONSENT_BUTTONS` has no German label.
  - With "Alle ablehnen" added to `CONSENT_BUTTONS` (in memory only, repo unchanged): clean screenshot of the article (`tests/vodafone-capture-with-decline-label-2026-12-09.jpg`); 27 paragraphs; excerpt is the article's opening paragraph, in German.
- **Planned, not realized:** the page says headcount "wird ... reduziert" over the next two fiscal years, with talks with employee representatives starting early next year. PRD 3.x: planned cuts never count in the headline. The row is staged on AI Job Losses, where it would add 2,300 to the headline; Kroger ("over the next few years") was filed under Planned_Announced. Only 2 of 99 live layoff events use future wording. Recommendation to the owner: file it under Planned_Announced. Owner's call; row not moved.
- A dry run cannot show the screenshot: the artifact holds the plan and the JSON/HTML diff, no PNG. First proof is the committed screenshot after the live run. Fallback if the runner is blocked: `tests/vodafone-capture-clean-1280x720-2026-12-09.png` via the manual-capture route.
- `only` matches text inside the Company cell, so `only=Vodafone` limits a run to this row.
- The one label only helps German sites offering "Alle ablehnen"; capture can still report success with a consent dialog over the screenshot on other non-English sources.
- Proposed, NOT applied: add "Alle ablehnen" to `CONSENT_BUTTONS`; file the row with Vodafone's page as its source (link, position, reason, attribution, German quote, Category company-wide); one-row dry run; one-row live run on the owner's go.

## Vodafone filed as planned; decline label added (2026-12-09, owner: "Yes, as planned")
- Code: "Alle ablehnen" added to `CONSENT_BUTTONS` (`3ecb6ce`). 160 tests pass. Local capture with the repo code: ok, 27 paragraphs, 631,619-byte PNG (the covered one was 327,839). Deploy of `3ecb6ce` green.
- Sheet: new Planned_Announced row 4 (2026-11-09, 2300, Announced, "Company-wide; roles not specified by the company", "over the next two fiscal years", Vodafone's page as the link, confidence 95, German quote, Category company-wide, Mode software, Approved). AI Job Losses row 4 set to Rejected with the note "Moved to Planned_Announced row 4 on 2026-12-09"; its old cells were left as they were.
- Dry run 48481840097 (`only=Vodafone`, `3ecb6ce`): success, 1 would publish, 0 held: `plan-022`, company `vodafone-germany`, 2,300, company-wide, Telecommunications, DE, timeline "over the next two fiscal years", source "Vodafone Deutschland Newsroom". Layoff file untouched, so no headline change. The runner fetched the page and its screenshot is 625,982 bytes, the size of the clean capture, not the covered one (the image itself is not in the artifact).
- Live run 48482355531 (`only=Vodafone`, owner: "Yes, publish"): success, 1 published (`plan-022`), commit `9677903`; deploy 48482532441 green and the live data changed. Live: 20 planned cuts, 158,185 total; layoff file unchanged at 99 events (no headline change); company page and archive page return 200. Committed screenshot opened: clean article page, no cookie dialog. Run log: tracker row appended, staging row stamped (neither sheet re-read).

## One Google company (2026-12-10, owner: "Yes, merge all")
- Owner found DeepMind / Google DeepMind / Google as separate companies. Cause: the reference file (2026-12-09) kept every existing ID as its own company; it fixed names, not merges. research.py's duplicate check already treated "Google" and "Google DeepMind" as one, so the two disagreed. All IDs checked: Google was the only group; GitHub and DARPA left separate.
- Also found: Genie 4 published twice (`ms-354` announced, `ms-378` available), the same pattern as row 56. `ms-378` removed; staging row 69 Rejected.
- Checks: 160 tests (one expectation updated), both data checks, tsc, eslint, build, prerender (170 sitemap URLs), og (309 images). Data rewritten byte-identically apart from the changed lines (roundtrip tested first). Preview: /companies/google shows 74 milestones and 12,400 layoffs incl. Google Cloud, new blurb; /ai-advances filter has one "Google (74)", 486 cards; no console errors.
- Limits: old company URLs gone; future layoff rows still get a name-based ID.

## Publish run and two duplicate planned cuts (2026-12-21, owner: "Yes, remove both")

- Run 50907795469 published 35 rows, held 4 (American Express, Vanta, SAP SE, TSMC). Deploy built the publish commit; live data checked.
- ServiceNow and Waste Management were staged and approved under both Planned_Announced and Jobs Never Created. Hiring that did not happen belongs in Jobs Never Created only, so plan-023 and plan-024 were removed (data, archive pages, tracker rows via `automation/payloads/tracker-2026-12-21-remove-duplicate-planned.json`, staging rows set to Rejected).
- Research and publish do not compare rows across categories, so this can happen again (no fix proposed yet).
- Source check (owner: "Yes, correct both"): ServiceNow is 6,000 (the CEO's 9,500 includes 3,500 acquired employees, per CTech and ITPro; the interview itself was not watched). Waste Management's 1,200 is in the July 29 call transcript; speaker unconfirmed (WSJ says COO Tara Hemmer, the transcript labels CFO David Reed), so it is attributed to the company. The company said "automation", not AI; kept under the robotics ruling.
- Lesson: a CEO's "headcount avoided" figure can include acquired staff. Check what the number is made of before publishing. The archive folder dates for these two differ from the entry dates on purpose.

## Repeat check in publish; Meta 15,800 removed (2026-12-21, owner: "Yes, both")
- Problem: one story could be approved in two job categories; `already_in_json` only looks inside one category.
- Fix: `find_repeat` in `publish.py` (rule and owner steps in automation/README.md). `pending_repeat_rows` runs before the loop because planned rows publish before Jobs Never Created rows, so the wrong copy would otherwise win.
- Stamps overwrite Archive Status, so "Not a repeat" is put back in front of any later hold note.
- Rule tried on existing data: caught ServiceNow, Waste Management, Meta 15,800 and ASML 1,700; one false alarm (Meta 1,500 against plan-007).
- UNTESTED: a real sheet row being held (offline tests only).
- Removed evt-065. The `2026-03-13-meta` archive page was going to be deleted with it, but it is the Planned page for plan-007's Reuters source, so only its listing changed.
- Open: plan-007 is dated 2026-01-13 but its source is from 2026-03-13; the `2026-01-13-meta-planned` page is about Reality Labs (1,100), while its listing says 15,800. ASML is in Layoffs (evt-055) and Planned (plan-012).

## Deploy to GitHub Pages failing (2026-12-08, open)
- Three failures in a row after 22:00 UTC (run 48173625836 and its re-run, then 48183440426), on top of two earlier today. githubstatus.com showed Actions, Pages and API operational at the time.
- Each time `actions/deploy-pages@v4` looked for the `github-pages` artifact about 6 seconds after the upload step finished and found 0; the re-run then found 2. So the upload works and the publish step asks before the artifact is listed.
- Re-running a failed attempt cannot work (it uploads a second artifact with the same name). A fresh dispatch can.
- Not fixed. Candidate fix, needs owner approval: split deploy.yml into a build job and a deploy job (GitHub's standard layout). UNTESTED.
- The next push deployed fine (run 48185940438, fbf1cf5), so the failure is intermittent: 3 of the last 14 deploy runs failed (counted 2026-12-08 23:30 UTC), plus one failed re-run. When it fails the live site stays on the last good deploy. Workflow B's publish depends on this deploy.

## Meta planned date and archive cleanup (2026-12-22, owner: "Yes, fix them")
- `plan-007` moved from 2026-01-13 to 2026-03-13 (its Reuters report's date); tracker payload `tracker-2026-12-22-meta-planned-date.json`.
- Archive listing `2026-01-13-meta-planned` rewritten from its own page (1,100 Reality Labs jobs). Four other Meta pages had the 15,800 text in their description tag; each now has its own number.
- Found, not changed: `2026-01-13-meta-planned` description tag says 1500 while its page says 1,100, and it looks like the same story as `evt-053` (1,500); `evt-053` cites an article about cuts that started March 25; `2026-04-04-meta` shows a Guardian 2023 link as its source; tracker Planned/Announced has Vodafone Germany twice; ASML 1,700 is in Layoffs and Planned.
- Lesson: an archive folder name does not say which entry it serves. Open the page before changing or removing it.

## Next Steps
0. AI Advances staging: first pass done 2026-12-09 (45 Approved, 12 Rejected, 30 for the owner). Company IDs fixed and pushed the same day (9f6a6df). Next: owner rules on the 30 and on the corrections to rows 2, 6, 12, 13; company reference file built (not pushed); Workflow B dry run done twice 2026-12-09 (70 would publish, 2 held); reference file pushed and live (`ad612bd`); limited live run done 2026-12-09 (3 Mistral rows live); deploy and publish fixes pushed (`74310f6`), four clean deploys, dry run clean; full live run done 2026-12-09 (487 milestones live, Kroger live, deploy built the publish commit); open: Vodafone Germany needs a manual capture or a better link, 30 blank rows, American Express, SAP SE (confirm the live data changes, and that the deploy built the publish commit) on AI Advances (read the company-ID lines in its log); a live run limited to a few rows; check the live site; then the rest. Owner to decide on the missing Source link first.
1. Monday 2026-12-14: first scheduled runs on the new code (Research 11:00 UTC, AI Advances 12:00 UTC). Read both digests: coverage line, any INCOMPLETE marker, cost line.
2. Owner decides whether to turn on Workflow B's daily schedule (uncomment `schedule` in publish.yml). Once on, every Approved row is processed with no further check (published, or stamped Needs Edit / Needs Manual Capture). Approved and unpublished now: Vodafone Germany (passes the row checks in code: "about 2,300" reads as 2,300; would publish if the Invezz page captures) and American Express (Mode is blank, so it would be stamped Needs Edit). Neither outcome has been run.
3. After Monday's AI Advances digest: check how many rows were rated low and whether the left-out list looks right; read the "Skipped as a repeat" lines and note any that were a different event.
3a. Done 2026-12-09 (section "AI Advances name rule"). Watch Monday's digest for model releases staged twice and for any "Skipped as a repeat" line that is a different event.
4. Optional: make the Sheets append retry read back before re-sending; trim queries.yml if weekly cost (~$8–9) should come down.

## Lessons Learned
- A deploy dispatched right after a push can build the previous commit (2026-12-09). A green deploy is not proof the data is live: check the deploy run's commit, or the live data count.
- A run must tell "search failed" from "nothing found" in code; the model's wording is not a signal.
- Probe with one batch (`max_units` 1, dry run) before any change to the search tool or batch size; quote cost from the run log.
- A harness with the model removed exposed silent fallbacks: required facts must hold the row, not default.
- Render placeholders for anything a later pass replaces by regex.
- Staged AI Advances rows are leads: about a third carried a description detail the source did not contain or contradicted, and most roundup links had a primary page behind them. Publishing copies the Description as written, so check it against the primary page before approving.
- Checker subagents return fetch summaries; re-fetch the raw page before writing a link or date to the sheet.

## Test Files
`tests/advances-first-pass-2026-12-09.md` + `.json` (per-row record of the staging first pass), `tests/advances-company-ids-2026-12-09.txt` (company ID per staged row after the ID fix) and `tests/advances-verify-rows-*.json` (raw checker results, six files). Harness for earlier work lived in the session scratchpad. `automation/out/` is now git-ignored (dry-run output only). Unit tests in `automation/tests/`; real-response fixture `automation/tests/fixtures/probe-losses-unit.json`.
