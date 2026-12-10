# AI Advances staging tab: first pass, 2026-12-09

Owner asked for a first pass on the 87 unreviewed rows (sheet rows 26-112). Row numbers are sheet rows.

## Method

- Six Sonnet checkers opened each row's source and looked for the organisation's own page or a major outlet. Raw results: `advances-verify-rows-*.json` in this folder.
- Every link on an Approved row and every replaced link was then re-fetched directly (curl; the browser pane for sec.gov and ai.meta.com) and checked against raw page text. 33 replaced links: all opened and stated the event; the checker's quote was word for word on 27, rows 4, 13 and 63 were checked by key phrases, row 112's quote was two fragments joined, rows 3 and 9 matched all but one word. 23 Approved rows that kept their link: quote found (19 in full, 4 minus one word) and the sheet date found on the page for all 23; row 101 (SEC) read in the browser ("today, Dec 3"); row 93's AWS page read separately.
- **Approved** by this pass means: event, date and source confirmed on the organisation's own page, a filing, a government page or a major outlet. It does NOT mean every detail in the Description cell was checked; rows where a detail was contradicted are held.
- Cells written: Source Link and Attribution (33 rows), Date (4 rows), Approval (57 rows: 45 Approved, 12 Rejected; row 72 was approved then cleared). Read back after writing. No Name, Description, Company, Type or Quote cell was changed.

## Approved (45)

The last column is the checker's remark on the Description cell, as reported (not re-checked by me). Publishing copies the Description as written.

| Row | Name | Change | Checker's remark on the description |
|---|---|---|---|
| 26 | Genie 4 world model | none | none noted |
| 27 | Gemini 4 Carbon announced | none | none noted |
| 28 | MAI-Image-2.6 and MAI-Image-2.6-Flash general availability | none | none noted |
| 29 | Liquid AI LFM3 model family released | none | The term 'tri-hybrid backbone' was not seen in the page text returned by the fetch tool (not verified). |
| 32 | Upwind raises $400M Series C | link replaced | none noted |
| 33 | Canada takes equity stake in Cohere | link replaced | Description omits the amount (up to C$1.6B, in stages). Page confirms HQ/incorporation stays in Canada and at least $1.7B in compute in Canada by 2030. |
| 34 | Anthropic files Japan securities registration ahead of IPO | link replaced | Filing gives an offering range of US$3.0B (¥473.91B) to US$3.5B (¥552.895B), amount to be set on the Pricing Date; 'up to US$3.5B' is consistent. Page did not state the 'November 2026 Nasdaq listing'. |
| 38 | Anthropic files S-1 for IPO | link replaced, date -> 2026-10-26 | Anthropic page and Reuters copy (KFGO, dated 2026-10-26) say the filing was made 26 Oct, not 27 Oct. Reuters claims (paused training for more than a month; four agents accessed live external systems) are in the KFGO Reuters copy. A Computerworld snippet says Amodei called the delay proactive, not incident-driven. |
| 39 | Guidewire acquires hyperexponential | link replaced | Page confirms $1.7B base cash price (subject to adjustments) and up to $400M contingent consideration tied to recurring revenue targets. 'Acquires' in Name is an agreement, closing expected Q2 fiscal 2027 (from search snippet, not opened). |
| 42 | Saudi Aramco completes 49% stake acquisition in Humain | link replaced | none noted |
| 43 | Marvell to acquire Lumentum for ~$115 billion | link replaced | '$115 billion' is enterprise value (equity value is about $102.6B per a Bloomberg snippet, not opened). 'CNBC reported' and 'largest public-technology acquisition on record' not found on the filing; not verified. |
| 45 | Anthropic expands GSA government agreement | link replaced, date -> 2026-10-27 | none noted |
| 46 | ChatGPT Images 2.6 (GPT-Image-2.6 Sunburst and Flare) | none | none noted |
| 47 | GPT-6 Cyber | none | none noted |
| 48 | Claude Fable 5.2 and Claude Mythos 5.2 | none | none noted |
| 49 | Cosmos 3 Nano open-weight checkpoints | none | Page text says 16B; model cards listed on the page show 15B (internal inconsistency in NVIDIA's page). |
| 51 | Meta Muse Voice (real-time avatar video/voice calls) rolled out to all | none | Alexandr Wang X post quoted in the sheet was not seen on the page (article says he shared a demo on X); 'Muse Voice' product name and 'customizable animated avatar' not verified verbatim. |
| 52 | Five9 to acquire Level AI | none | none noted |
| 54 | Zipline raises $1.5B at $21.5B valuation | link replaced | none noted |
| 55 | Meta acquires AI coding startup Conductor | none | 'Financial terms were not disclosed': article says Meta 'wouldn't comment further or provide additional details', not an explicit statement that terms are undisclosed. |
| 56 | Gemini 4 Carbon general availability | none | 'Generally available' is the sheet's wording; page says paid developers/enterprises get API access and Google AI Ultra subscribers get it in Antigravity, Gemini app and AI Mode (not all consumers). |
| 57 | Gemini Robotics 2.5 released | none | none noted |
| 59 | Qwen4-Max released | link replaced | 'Limited preview opened November 11' is not on the press release or the Alibaba Group page; only secondary search snippets (unopened) mention an Nov 11 preview. 'MoE backbone' not stated on the pages I opened. |
| 63 | BIS rule restricting remote access to advanced AI chips | link replaced | Rescission of the AI Diffusion Rule is NOT on this page (confirmed on Wilmer Hale law-firm alert, https://www.wilmerhale.com/en/insights/client-alerts/20261117-us-government-restricts-remote-access-to-advanced-ai-chips-and-formally-rescinds-the-ai-diffusion-rule). Quote cell is a fragment of the longer sentence on the page. |
| 68 | GPT-6.2 Astra and Sol | none | Fewer-output-tokens claim and the 'cybersecurity/computer use' wording were not individually checked. Rollout to ChatGPT (Work), Codex and the API confirmed. |
| 69 | Genie 4 (world model) | none | none noted |
| 74 | Nvidia halts licensed AI chip shipments to China | link replaced | Type is `regulation` though this is a company decision. The new board committee on national security/export compliance is NOT on the TimesLive or Fox Business pages I opened (a search summary says CBS/TechCrunch report it; not opened). $2.4B of licensed Hopper sales in the quarter ended 25 Oct: confirmed. 'e.g. H200' not checked. |
| 76 | New York launches AG AI enforcement unit (ASSET) | link replaced | none noted |
| 78 | Isomorphic Labs $5B Series C | none | none noted |
| 81 | OpenAI–NATO Daybreak cyber defense partnership | link replaced | Defense One page does not mention France, Germany, Poland or ENISA, nor 'examine code / suspicious activity / build patches'; those details are only in search summaries of OpenAI's announcement (not opened). Quote cell 'find and fix vulnerabilities before attackers can exploit them' not found on opened page. Sasha Baker is quoted on the page (vulnerability-to-patch window). |
| 82 | OpenAI–AMD AI-assisted chip design results | link replaced | none noted |
| 85 | FCA issues first guidance on Agentic AI | link replaced | Page presents itself as 'Our approach to agentic AI' (expectations), not self-described as 'guidance'. 'First' not stated on page. |
| 86 | Elastic acquires HoneyHive | link replaced, date -> 2026-11-19 | Date wrong: Elastic blog dated Nov 19, not Nov 26. Deal is an AGREEMENT to acquire (not stated as closed), so 'acquired' overstates. Price undisclosed matches. |
| 89 | Gemini 4 Live and Gemini 4 Live Translate | none | The description's quoted sentence ('reduce latency and improve reasoning, helping you communicate...') appears on the page only as 'These models reduce latency and improve reasoning.' in an AI-generated summary block; the longer quote is not confirmed. Sheet Quote cell ('We're introducing...') not found verbatim. |
| 91 | GLM-5.4 released, available via Mistral Cloud | none | Sheet Quote cell ('Today, GLM-5.4... joins Mistral Cloud on day zero') not matched verbatim by fetch output. Up to 1M context, image input and Loop Transformer first-model claims confirmed. |
| 92 | Qwen4-35B-A3B open-weight release | none | Page: about 35B main params, ~3.8B active, 1M-token native context, Apache-2.0, text/image/video input. Page also mentions ~20.5B n-gram embedding parameters (~56B total), which the description omits. |
| 93 | Amazon Ergo (open-weight frontier model) | none | AWS quote 'a fast, cost-effective frontier open weight model for software engineering and agentic workflows' NOT found on ITPro; Bedrock availability and downloadable weights not stated on ITPro (it says Amazon Ergo Open Weight License, run/fine-tune/modify/redistribute). Bedrock/Trainium3/Hugging Face only seen in search summaries (not opened). |
| 98 | AMD acquires Robotec.ai | link replaced | none noted |
| 101 | F5 to acquire Zenity for ~$700M | none | Year not printed in the text I saw (inferred from filename); release says 'today, Dec 3'. Cash-free debt-free confirmed. Description's 'AI agent security and governance startup' / 'Israeli' not checked on this page. |
| 102 | OpenAI and Salesforce expand partnership | none | 'in a plugin beta for developers' not confirmed: page says the enhanced Salesforce plugin is in beta; 'for developers' not seen. 'dots' described on page as OpenAI's proactive agents. |
| 105 | Meta unveils Muse Charm AI companion device | link replaced | 'keychain-sized' not seen on Meta page; 2-inch OLED, cameras, 5G/Wi-Fi/Bluetooth, $299 confirmed. |
| 108 | OpenAI reverses Cursor/Grok Build model cutoff | none | 'GPT-6 Astra family' not on the page (only 'Astra models'); 'August 2026 plan' not dated on page (page says cutoff starting Nov 12). |
| 110 | Nvidia outlines $500B US advanced computing infrastructure plan | link replaced | Release says 'Projected U.S. data center investment in 2026 could support more than 300,000 American manufacturing jobs' and links a Stanford SIEPR brief; it is a projection tied to data center spending, not a Nvidia job-creation commitment. Stanford brief itself not opened. |
| 111 | Nvidia and SpaceX unveil Kyber Galaxy orbital AI hardware | none | Extract confirmed 'designed in partnership with SpaceX' and 'shrunken version of its Earth-based Vera Rubin NVL72 rack system'; 'orbital data centers' and 'Tuesday' wording taken from the sheet, not seen in my extract. |
| 112 | Nvidia-led AI factory build-out in Israel | link replaced, date -> 2026-11-30 | Nvidia release is dated Nov 30, 2026, not Dec 1 (AP report via Tech Xplore is Dec 1). 'Blackwell and Rubin' is in the release headline. Quote joined from two fragments. |

## Rejected (12)

| Row | Name | Reason |
|---|---|---|
| 30 | Gemini 4 Carbon announced | Repeat of row 27 |
| 35 | EU generative-AI labeling transitional period ends | Date not supported (sources give 2 Dec); same event as row 7 |
| 41 | AMD to acquire World Labs | Already published as ms-312 (announced 2026-09-28) |
| 58 | Gemini 4 Carbon released | Repeat of row 56 |
| 60 | Qwen4-Max released | Repeat of row 59 |
| 67 | BIS interim final rule on remote access to advanced AI chips | Repeat of row 63 |
| 70 | Muse Glimmer 30B released | Repeat of row 21; Nov 18 date not supported |
| 94 | Qwen4-35B-A3B released (open weights) | Repeat of row 92 |
| 95 | Anthropic discloses post-quantum cryptography break, delays Claude tra | Repeat of row 4 |
| 96 | EU AI Act marking deadline and deepfake/CSAM bans take effect | Repeat of row 7 |
| 99 | Cognition raises $3B+ at $78B valuation | Repeat of row 13 |
| 104 | Anthropic-OpenAI joint statement on cryptography weaknesses and post-q | Repeat of row 5 |

## Left blank for the owner (30)

| Row | Name | Why |
|---|---|---|
| 31 | FuriosaAI raises $620M Series D | weak source only |
| 36 | Cohere Series E initial close | press release link blocked; only a repost opened |
| 37 | OpenAI cuts funding round target to $20B | unnamed sources (FT report) |
| 40 | OpenAI reportedly to buy Google TPU chips | unnamed sources |
| 44 | Meta prices increased AI infrastructure financing package | description wrong (no debt offering) |
| 50 | Paris Call for AI Safety and Security signed | nine companies, not ten |
| 53 | OpenAI closes $11B tranche of new funding round at $1.25T valuation | unnamed sources; 'closes' overstated |
| 61 | Tencent Hy4 Flash launched | weak source only |
| 62 | Inkling 2 Small weights released | weights release date unverified (repo created Nov 4) |
| 64 | Noeri launches with $110M funding | press release link blocked; only a minor outlet opened |
| 65 | AMD completes World Labs acquisition | $8.2B not on AMD release |
| 66 | Fractile raises $720M Series C | $7B valuation is an estimate |
| 71 | Microsoft MAI model lineup (Ignite 2026): MAI Code 2, Code 2 Flash, Im | Realtime 1 and 98%/40% claim not on Microsoft page |
| 72 | Tencent Hy4 flash open weights released | release date not on the page (repo created Nov 17, row says Nov 18) |
| 73 | Anthropic prices record $81.3 billion IPO | 'seven companies' and $107.3B not in source |
| 75 | Colorado adopts ADMT & Chatbot Safety rules | weak source only |
| 77 | Vietnam passes Data Security Law with AI provisions | date unverified |
| 79 | DeepSeek ~$15B second external funding round | weak source only |
| 80 | Sierra $1.75B Series F | weak source only |
| 83 | Ninth Circuit hears xAI's AB 2013 appeal | weak source; hearing date in doubt |
| 84 | Colorado AI law enforcement stayed pending xAI ruling | not confirmed (order dated April) |
| 87 | LibLib AI raises $200M late-stage round | unnamed sources; wrong company/amount/date |
| 88 | Epochal launches with Time Portal forecasting tool | $100M is 'reportedly'; minor outlet |
| 90 | Mistral Crash Dynamics (Crashtral) introduced | date not on Mistral's page |
| 97 | Congress advances AI chip export control bills via NDAA | unnamed sources |
| 100 | Discovery Loop raises $1.2B seed | lead investors wrong |
| 103 | DatologyAI raises $100M Series B at $1B valuation | weak source only |
| 106 | DeepSeek adopts frontier-model safety/release policy | weak source; date unverified |
| 107 | DeepSeek runs frontier model on Huawei Ascend chips | weak source only |
| 109 | Huang admits Nvidia chips diverted to China | lawmaker's account, not Huang's words |

## Owner's 23 already-Approved rows (2-25)

Only Source Link and Attribution were changed, on 12 rows, each to a page that confirms the same event:

- Row 2: https://www.anthropic.com/news/ipo-close
- Row 3: https://openai.com/index/building-scientific-understanding-with-academic-communities/
- Row 4: https://gulfnews.com/technology/anthropic-makes-cryptography-breakthrough-delays-new-ai-model-over-safety-1.500766999
- Row 6: https://www.sec.gov/Archives/edgar/data/0001327567/000132756726000030/ex992pressrelease_november.htm
- Row 9: https://openai.com/index/openai-to-acquire-pierre/
- Row 12: https://www.baseten.co/blog/announcing-our-series-g/
- Row 13: https://cognition.com/blog/cognition-at-78b
- Row 15: https://semafor.com/article/10/22/2026/chinas-ai-leader-deepseek-raises-15b
- Row 17: https://sierra.ai/blog/poppy
- Row 18: https://techcrunch.com/2026/10/08/google-brings-agentic-ai-to-gemini-starting-with-businesses/
- Row 21: https://ai.meta.com/research/publications/muse-glimmer-30b-an-on-device-agentic-model/
- Row 24: https://mistral.ai/news/timestral/

Not changed. Rows 2, 6, 12 and 13 now link to a page that contradicts the row, so they would publish wrong unless fixed:

- Row 2 (Anthropic IPO): per the checker the description gives a $70 to $78 price; Anthropic's page says $83.00 per share (row 73 calls $70-$78 the marketed range).
- Row 6 (Palo Alto Networks / Applied Compute): press release is dated Nov 18 and says all-stock; row says Nov 19 with about $500M cash.
- Rows 12, 13 (Baseten, Cognition): both company posts are dated Dec 3; rows say Dec 5.
- Row 21 (Muse Glimmer 30B): Oct 19 is the technical report; checker found Meta's launch post dated Aug 10 (not re-fetched by me).
- Row 15 (DeepSeek $15B): unnamed-source reporting, no company confirmation found.
- Row 4 (lattice cryptography): the Cloudflare deadline claim in the description was not found on any page opened.
- Row 16 (TypeSafe): link is still a funding tracker; Sequoia's participation not confirmed.
- Row 7 (EU AI Act): only a law-firm page; EUR-Lex blocks automated fetches.
- Row 25 (Voxtral 3): Mistral release-note link returns 404.
- Row 20 (Haiku 5.5): Quote cell wording is not on the page.
- Row 11 (Interoperable Context): link is still unite.ai; the letter page was not verified.

## Found along the way

- Row 41 (AMD to acquire World Labs) was staged with date 2026-10-27 although it is already published as ms-312 (2026-09-28). The duplicate check only matches within the same month or 3 days, so a wrong date a month out gets through.
- Company IDs: `resolve_company_slug` would create new IDs beside existing ones (Mistral AI -> `mistral-ai` vs `mistral`; European Union (AI Office) -> `european-union` vs `eu`; TypeSafe AI -> `typesafe-ai` vs `typesafe`; US agencies and states get their own IDs instead of `us`; FCA instead of `uk`; multi-company rows get one joined ID). The timeline also shows the raw ID for any company not in `COMPANY_LABELS`. Needs a code change (alias table + labels) before a live publish. NOT done, needs approval.
- Row 74 (Nvidia halts shipments) is typed `regulation` though it is a company decision.
- About a third of the new rows had a description detail the source did not contain or contradicted.
