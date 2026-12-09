"""
Offline unit tests for research.py's pure functions:
attribution gate, dedup key normalization, and structuring rules.

Run:  pytest automation/tests/test_gate.py
No network, no credentials, no API keys required.
"""

import os
import sys

import pytest

# Import research.py from the automation directory.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from research import (  # noqa: E402
    apply_gate,
    build_digest,
    align_to_header,
    build_row,
    clean_planned_status,
    count_bucket,
    dedup_key,
    expand_query,
    extract_json,
    is_duplicate,
    has_number,
    normalize_company,
    process_category,
)


def make_candidate(**overrides):
    """A baseline candidate that passes the gate cleanly."""
    candidate = {
        "company": "Acme Corp",
        "date": "2026-08-05",
        "count": "~600 (5%)",
        "roles": "customer support",
        "reason": 'CEO said "AI now handles most tickets."',
        "quote": "AI now handles most tickets.",
        "source_url": "https://example.com/article",
        "matched_query": '"AI-driven layoffs"',
        "attribution_type": "exec_quote",
        "attribution_source": "CEO memo",
        "denial_found": False,
        "company_specific": True,
        "confidence": 92,
    }
    candidate.update(overrides)
    return candidate


# ============================================================
# Attribution gate (plan §4.3)
# ============================================================

class TestGate:
    def test_company_quote_passes(self):
        result = apply_gate(make_candidate())
        assert result.action == "pass"
        assert result.attribution == "CEO memo"
        assert "⚠" not in result.attribution

    def test_journalist_framing_fails(self):
        result = apply_gate(make_candidate(
            attribution_type="journalist_framing", confidence=95))
        assert result.action == "drop"

    def test_anonymous_sources_fail(self):
        result = apply_gate(make_candidate(
            attribution_type="anonymous_sources", confidence=95))
        assert result.action == "drop"

    def test_denial_hard_fails_regardless_of_confidence(self):
        result = apply_gate(make_candidate(denial_found=True, confidence=99))
        assert result.action == "drop"
        assert "denial" in result.reason

    def test_below_70_dropped(self):
        assert apply_gate(make_candidate(confidence=69)).action == "drop"
        assert apply_gate(make_candidate(confidence=0)).action == "drop"

    def test_70_to_84_flagged_with_warning_prefix(self):
        for confidence in (70, 84):
            result = apply_gate(make_candidate(confidence=confidence))
            assert result.action == "flag"
            assert result.attribution.startswith("⚠ ")

    def test_85_passes_unflagged(self):
        result = apply_gate(make_candidate(confidence=85))
        assert result.action == "pass"

    def test_sec_filing_and_journalist_with_documentation_valid(self):
        for attribution in ("sec_filing", "journalist_with_documentation"):
            result = apply_gate(make_candidate(attribution_type=attribution))
            assert result.action == "pass"

    def test_missing_or_garbage_confidence_dropped(self):
        assert apply_gate(make_candidate(confidence=None)).action == "drop"
        assert apply_gate(make_candidate(confidence="high")).action == "drop"


# ============================================================
# Dedup normalization (plan §4.4 / brief §10)
# ============================================================

class TestNormalizeCompany:
    def test_strips_suffixes_and_case(self):
        assert normalize_company("Oracle Corporation ") == "oracle"
        assert normalize_company("Meta Platforms, Inc.") == "meta"
        assert normalize_company("Vodafone Ltd") == "vodafone"

    def test_plain_names_unchanged(self):
        assert normalize_company("  IBM ") == "ibm"
        assert normalize_company("Wells Fargo") == "wells fargo"


class TestCountBucket:
    def test_hedged_number_extracts_first_integer(self):
        assert count_bucket("~600 (5%)") == "600"

    def test_two_significant_figures(self):
        assert count_bucket("4,550 roles") == "4600"  # round-half-even -> 4600
        assert count_bucket("25,000") == "25000"
        assert count_bucket("1234") == "1200"

    def test_small_numbers_unchanged(self):
        assert count_bucket("95 jobs") == "95"

    def test_prose_without_numbers_is_na(self):
        assert count_bucket("several hundred roles") == "NA"
        assert count_bucket("") == "NA"
        assert count_bucket(None) == "NA"


class TestDedup:
    def test_exact_key_match_is_duplicate(self):
        key = dedup_key("Acme Corp", "2026-08-05", "~600 (5%)")
        existing = {dedup_key("Acme, Inc.", "2026-08-20", "600 jobs")}
        assert is_duplicate(key, existing)

    def test_different_month_not_duplicate(self):
        key = dedup_key("Acme", "2026-08-05", "600")
        existing = {dedup_key("Acme", "2026-07-05", "600")}
        assert not is_duplicate(key, existing)

    def test_na_bucket_falls_back_to_company_plus_month(self):
        # Brief §10: prose counts resolve to NA; a same-company,
        # same-month row then counts as a duplicate.
        key = dedup_key("Acme", "2026-08-05", "several hundred")
        existing = {dedup_key("Acme Inc", "2026-08-12", "600")}
        assert is_duplicate(key, existing)
        # ...and symmetrically when the existing row has the NA bucket.
        key2 = dedup_key("Acme", "2026-08-05", "600")
        existing2 = {dedup_key("Acme Inc", "2026-08-12", "hundreds")}
        assert is_duplicate(key2, existing2)

    def test_different_buckets_same_month_not_duplicate(self):
        key = dedup_key("Acme", "2026-08-05", "600")
        existing = {dedup_key("Acme", "2026-08-12", "5000")}
        assert not is_duplicate(key, existing)

    def test_empty_company_never_matches(self):
        key = dedup_key("", "2026-08-05", "600")
        assert not is_duplicate(key, {dedup_key("", "2026-08-05", "600")})


# ============================================================
# Structuring (brief §6)
# ============================================================

class TestBuildRow:
    def test_hedged_number_preserved_verbatim_in_losses_row(self):
        candidate = make_candidate(count="~600 (5%)")
        gate = apply_gate(candidate)
        row = build_row(candidate, "losses", gate)
        # Losses schema: Date | Company | Number of Jobs | ... ; count is
        # column index 2 and must pass through untouched.
        assert row[2] == "~600 (5%)"
        # Article column (index 6) stays blank.
        assert row[6] == ""

    def test_losses_row_layout_and_controls(self):
        candidate = make_candidate()
        gate = apply_gate(candidate)
        row = build_row(candidate, "losses", gate)
        assert len(row) == 7 + 6 + 2  # base + control + Category/Mode
        assert row[0] == "2026-08-05"
        assert row[1] == "Acme Corp"
        assert row[7] == "92"              # Confidence
        assert row[8] == "CEO memo"        # Attribution
        assert row[9] == "AI now handles most tickets."  # Quote
        assert row[10] == row[11] == row[12] == ""  # Approval/Status/Archive

    def test_flagged_candidate_gets_warning_in_attribution_cell(self):
        candidate = make_candidate(confidence=75)
        gate = apply_gate(candidate)
        row = build_row(candidate, "losses", gate)
        assert row[8].startswith("⚠ ")

    def test_planned_status_enum_enforced(self):
        assert clean_planned_status("hiring freeze") == "Hiring Freeze"
        assert clean_planned_status("Announced (early stage)") == \
            "Announced (early stage)"
        assert clean_planned_status("who knows") == "Announced"
        candidate = make_candidate(status="In progress",
                                   jobs_already_cut="120", timeline="by Q4")
        row = build_row(candidate, "planned", apply_gate(candidate))
        assert row[4] == "In Progress"

    def test_advances_row_layout(self):
        candidate = make_candidate(type="model-release", name="Model X",
                                   description="A new model.",
                                   category="LLM", significance="Big jump.")
        row = build_row(candidate, "advances", apply_gate(candidate))
        assert row[:3] == ["2026-08-05", "Acme Corp", "model-release"]
        assert len(row) == 8 + 6  # advances has no extra columns

    def test_unknown_category_raises(self):
        with pytest.raises(ValueError):
            build_row(make_candidate(), "nonsense", apply_gate(make_candidate()))


# ============================================================
# Helpers: query expansion, JSON extraction, digest
# ============================================================

class TestHelpers:
    def test_expand_query_tokens(self):
        import datetime
        today = datetime.date(2026, 8, 11)
        assert expand_query('"AI hiring" {Y}', today) == '"AI hiring" 2026'
        assert expand_query("AI regulation {month} {Y}", today) == \
            "AI regulation August 2026"

    def test_extract_json_fenced_and_bare(self):
        assert extract_json('```json\n[{"a": 1}]\n```') == [{"a": 1}]
        assert extract_json('noise before [1, 2] noise after') == [1, 2]
        with pytest.raises(ValueError):
            extract_json("no json here")

    def test_digest_counts_and_zero_run(self):
        stats = {c: {"new": [], "skipped": 0, "gate_failed": 0,
                     "manual_capture": []}
                 for c in ("losses", "planned", "created", "advances")}
        subject, body = build_digest(stats, "2026-08-11")
        assert "0 new candidates" in subject
        assert "Ran clean, nothing new." in body

        stats["losses"]["new"].append(make_candidate())
        stats["losses"]["skipped"] = 3
        subject, body = build_digest(stats, "2026-08-11",
                                     "https://example.com/sheet")
        assert "1 new candidates" in subject
        assert "3 skipped as duplicates" in body
        assert "Acme Corp" in body
        assert "https://example.com/sheet" in body


# ============================================================
# Owner rulings 2026-12-08: no-number hold, company-specific only
# ============================================================

def empty_stats():
    return {"new": [], "skipped": 0, "gate_failed": 0, "manual_capture": []}


class TestCompanySpecific:
    def test_industry_wide_estimate_dropped(self):
        # Goldman Sachs "319,000 data center construction jobs" pattern.
        result = apply_gate(make_candidate(company_specific=False))
        assert result.action == "drop"
        assert "named company" in result.reason

    def test_missing_field_dropped(self):
        candidate = make_candidate()
        del candidate["company_specific"]
        assert apply_gate(candidate).action == "drop"

    def test_string_true_accepted(self):
        assert apply_gate(make_candidate(company_specific="true")).action \
            == "pass"

    def test_string_false_denial_not_treated_as_denial(self):
        assert apply_gate(make_candidate(denial_found="false")).action \
            == "pass"

    def test_journalist_documentation_fails_for_creation(self):
        # Semafor job-postings analysis pattern.
        candidate = make_candidate(
            attribution_type="journalist_with_documentation")
        assert apply_gate(candidate, "created").action == "drop"
        assert apply_gate(candidate, "never").action == "drop"
        assert apply_gate(candidate, "losses").action == "pass"


class TestNoNumberHold:
    def test_has_number(self):
        assert has_number("~600 (5%)")
        assert has_number("15% of workforce")
        assert not has_number("")
        assert not has_number("several hundred")
        assert not has_number(None)

    def test_blank_count_held_not_staged(self):
        stats = empty_stats()
        rows = process_category("created", [make_candidate(count="")],
                                set(), stats)
        assert rows == []
        assert len(stats["held_no_number"]) == 1
        assert stats["gate_failed"] == 0

    def test_percent_only_still_staged(self):
        stats = empty_stats()
        rows = process_category("planned",
                                [make_candidate(count="15% of staff")],
                                set(), stats)
        assert len(rows) == 1

    def test_held_rows_listed_in_digest(self):
        stats = {"created": empty_stats()}
        stats["created"]["held_no_number"] = [make_candidate(count="")]
        _, body = build_digest(stats, "2026-12-08")
        assert "1 held (no jobs number)" in body
        assert "Held, no jobs number" in body
        assert "Acme Corp" in body


class TestExtraColumns:
    def test_losses_category_and_mode(self):
        candidate = make_candidate(job_category="customer-support, nonsense",
                                   mode="Robotics")
        row = build_row(candidate, "losses", apply_gate(candidate))
        assert row[-2:] == ["customer-support", "robotics"]

    def test_mode_defaults_to_software(self):
        candidate = make_candidate(job_category="operations")
        row = build_row(candidate, "planned", apply_gate(candidate))
        assert row[-1] == "software"

    def test_creation_type_invalid_left_blank(self):
        candidate = make_candidate(creation_type="whatever")
        row = build_row(candidate, "created", apply_gate(candidate, "created"))
        assert row[-1] == ""
        candidate = make_candidate(creation_type="support")
        row = build_row(candidate, "created", apply_gate(candidate, "created"))
        assert row[-1] == "support"

    def test_never_future_estimate(self):
        candidate = make_candidate(is_projection=True)
        row = build_row(candidate, "never", apply_gate(candidate, "never"))
        assert row[-1] == "yes"

    def test_align_to_header_reorders_and_keeps_missing(self):
        candidate = make_candidate(creation_type="support")
        row = build_row(candidate, "created", apply_gate(candidate, "created"))
        header = ["Date", "Company", "Number of Jobs", "Job Roles Created",
                  "Context", "Source Link", "Confidence", "Attribution",
                  "Quote", "Approval", "Archive Status", "Archive Link"]
        aligned = align_to_header(row, "created", header)
        assert aligned[0] == "2026-08-05"
        assert aligned[2] == "~600 (5%)"
        assert aligned[-1] == "support"  # appended after the header's end
        assert align_to_header(row, "created", []) == row


# ============================================================
# Workflow C: AI Advances gate + dedup
# ============================================================

from research import (  # noqa: E402
    advances_key,
    apply_advances_gate,
    is_duplicate_advance,
    process_category as _process,
)


def make_advance(**overrides):
    candidate = {"company": "OpenAI", "date": "2026-11-20",
                 "type": "model-release", "name": "GPT-6.2 Sol released",
                 "description": "OpenAI released GPT-6.2 Sol.",
                 "category": "language-model", "significance": "high",
                 "source_url": "https://openai.com/index/gpt-6-2",
                 "attribution_source": "OpenAI blog", "confidence": 90}
    candidate.update(overrides)
    return candidate


class TestAdvances:
    def test_valid_milestone_passes(self):
        assert apply_advances_gate(make_advance()).action == "pass"

    def test_bad_type_date_or_url_dropped(self):
        assert apply_advances_gate(make_advance(type="rumor")).action == "drop"
        assert apply_advances_gate(make_advance(date="2026-11")).action \
            == "drop"
        assert apply_advances_gate(make_advance(source_url="")).action \
            == "drop"
        assert apply_advances_gate(make_advance(confidence=60)).action \
            == "drop"

    def test_same_company_month_different_milestones_not_merged(self):
        existing = {advances_key("openai", "2026-11-02",
                                 "OpenAI Dots company launch")}
        key = advances_key("OpenAI", "2026-11-20", "GPT-6.2 Sol released")
        assert not is_duplicate_advance(key, existing)

    def test_reworded_same_milestone_is_duplicate(self):
        existing = {advances_key("openai", "2026-11-20", "GPT-6.2 Sol")}
        key = advances_key("OpenAI", "2026-11-21",
                           "OpenAI releases GPT-6.2 Sol to all users")
        assert is_duplicate_advance(key, existing)

    def test_no_count_needed_and_values_normalized(self):
        stats = {"new": [], "skipped": 0, "gate_failed": 0,
                 "manual_capture": []}
        rows = _process("advances",
                        [make_advance(category="Nonsense",
                                      significance="HUGE")],
                        set(), stats)
        assert len(rows) == 1
        assert rows[0][5] == ""        # Category is no longer filled
        assert rows[0][6] == "medium"  # significance falls back to medium


# ============================================================
# 2026-12-08 fixes: gate-failure reasons, append mode, output budget
# ============================================================

class TestGateFailureReasons:
    def test_dropped_candidates_keep_company_and_reason(self):
        stats = empty_stats()
        _process("losses", [make_candidate(company_specific=False)],
                 set(), stats)
        assert stats["gate_failed"] == 1
        failure = stats["gate_failures"][0]
        assert failure["company"] == "Acme Corp"
        assert "named company" in failure["reason"]

    def test_advances_drops_recorded_too(self):
        stats = empty_stats()
        _process("advances", [make_advance(type="rumor")], set(), stats)
        assert stats["gate_failures"][0]["reason"]

    def test_digest_lists_failures(self):
        stats = {"losses": empty_stats()}
        _process("losses", [make_candidate(company_specific=False)],
                 set(), stats["losses"])
        _subject, body = build_digest(stats, "2026-12-08")
        assert "Failed the gate: " in body
        assert "Acme Corp" in body


def test_append_writes_into_existing_formatted_rows():
    source = open(os.path.join(os.path.dirname(__file__), "..",
                               "research.py"), encoding="utf-8").read()
    assert 'insertDataOption="OVERWRITE"' in source
    assert 'insertDataOption="INSERT_ROWS"' not in source


def test_advances_gets_larger_output_budget():
    import research
    assert research.ADVANCES_MAX_OUTPUT_TOKENS > research.MAX_OUTPUT_TOKENS


# ============================================================
# 2026-12-08: split advances sweeps, date-range catch-up
# ============================================================

def test_advances_category_always_blank():
    stats = empty_stats()
    rows = _process("advances", [make_advance(category="language-model")],
                    set(), stats)
    assert rows[0][5] == ""


def test_advances_runs_model_release_sweep_first():
    import research
    assert [t for t, _q in research.ADVANCES_SWEEPS] == [
        "advances_models", "advances"]
    queries = research.load_queries()
    assert queries["advances_models"]
    assert "model release" in research.CATEGORY_TASK["advances_models"] \
        .lower() or "MODEL RELEASES" in research.CATEGORY_TASK[
            "advances_models"]


def test_date_range_rule_and_filter():
    import research
    rule = research.recency_rule(7, ("2026-10-03", "2026-10-26"))
    assert "2026-10-03" in rule and "2026-10-26" in rule
    assert "7 days" in research.recency_rule(7)
    span = ("2026-10-03", "2026-10-26")
    assert research.in_date_range({"date": "2026-10-10"}, span)
    assert not research.in_date_range({"date": "2026-11-01"}, span)
    assert not research.in_date_range({"date": ""}, span)
    assert research.in_date_range({"date": "anything"}, None)


def test_expand_queries_covers_each_month_searched():
    import datetime
    import research
    out = research.expand_queries(
        ["OpenAI new model {month} {Y}", "plain term"],
        datetime.date(2026, 11, 26), datetime.date(2026, 12, 3))
    assert out == ["OpenAI new model November 2026",
                   "OpenAI new model December 2026", "plain term"]
    out = research.expand_queries(["x {month} {Y}"],
                                  datetime.date(2026, 10, 3),
                                  datetime.date(2026, 10, 26))
    assert out == ["x October 2026"]


def test_model_release_queries_are_dated():
    import research
    groups = research.query_groups(research.load_queries()["advances_models"])
    assert any(domains for _queries, domains in groups)
    for queries, _domains in groups:
        for query in queries:
            assert "{month}" in query and "{Y}" in query
            assert "site:" not in query  # the tool's domain filter does this


def test_advances_digest_named_separately():
    import research
    subject, _ = research.build_digest({"advances": empty_stats()},
                                       "2026-12-08")
    assert subject.startswith("AI Advances staging")
    subject, _ = research.build_digest({"losses": empty_stats()},
                                       "2026-12-08")
    assert subject.startswith("AI Shift staging")


# ============================================================
# Owner ruling 2026-12-08: AI Advances stages high + medium only
# ============================================================

def test_low_significance_advances_are_listed_not_staged():
    import research
    stats = empty_stats()
    rows = research.process_category(
        "advances",
        [make_advance(significance="low", name="Minor regional rollout"),
         make_advance(significance="medium", name="Notable new model",
                      company="Mistral AI"),
         make_advance(significance="", name="Unrated milestone",
                      company="xAI")],
        set(), stats)
    assert len(rows) == 2
    assert [c["name"] for c in stats["low_significance"]] == [
        "Minor regional rollout"]
    _, body = research.build_digest({"advances": stats}, "2026-12-08")
    assert "Left out, low significance" in body
    assert "Minor regional rollout" in body


def test_significance_prompt_defines_low():
    import research
    text = research.CATEGORY_EXTRA_FIELDS["advances"]
    assert '"low"' in text and "calls for regulation" in text


# ============================================================
# 2026-12-09: AI Advances repeats under different company spellings
# ============================================================
# The catch-up runs staged about 11 repeats because company names were
# compared exactly and dates by calendar month. The fixture is the 111
# rows (date, company, name) that were in staging on 2026-12-08.

import json  # noqa: E402

import research as _research  # noqa: E402

STAGED_FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures",
                              "advances_staged_2026-12-08.json")


def _adv(company, date, name):
    return advances_key(company, date, name)


class TestAdvanceRepeats:
    def test_company_spellings_match(self):
        same = _research.same_milestone_company
        assert same("Google", "Google DeepMind")
        assert same("Cognition AI", "Cognition")
        assert same("Alibaba (Qwen team)", "Alibaba (Qwen)")
        assert same("Tencent (Hunyuan)", "Tencent")
        assert same("OpenAI and Anthropic", "Anthropic and OpenAI")
        assert same("European Union (AI Office)",
                    "European Union (Regulation (EU) 2026/1744 / AI Act)")
        assert same("google deepmind", "google")  # ai-milestones.json slugs
        assert not same("Mistral AI", "Cognition AI")
        assert not same("U.S. Department of Commerce",
                        "U.S. Congress (Senate Banking Committee)")
        assert not same("", "Google")

    def test_real_repeats_are_caught(self):
        pairs = [
            (("Google DeepMind", "2026-10-28", "Gemini 4 Carbon announced"),
             ("Google", "2026-10-28", "Gemini 4 Carbon announced")),
            (("Alibaba (Qwen team)", "2026-11-16", "Qwen4-Max released"),
             ("Alibaba (Qwen)", "2026-11-16", "Qwen4-Max released")),
            (("U.S. Department of Commerce / Bureau of Industry and "
              "Security (BIS)", "2026-11-16",
              "BIS rule restricting remote access to advanced AI chips"),
             ("U.S. Department of Commerce (Bureau of Industry and "
              "Security)", "2026-11-16",
              "BIS interim final rule on remote access to advanced AI "
              "chips")),
            (("Cognition", "2026-12-05",
              "Cognition raises over $3B at $78B valuation"),
             ("Cognition AI", "2026-12-03",
              "Cognition raises $3B+ at $78B valuation")),
            (("OpenAI and Anthropic", "2026-12-05",
              "OpenAI and Anthropic joint statement on cryptography "
              "vulnerabilities"),
             ("Anthropic and OpenAI", "2026-12-05",
              "Anthropic-OpenAI joint statement on cryptography weaknesses "
              "and post-quantum migration")),
        ]
        for first, second in pairs:
            assert is_duplicate_advance(_adv(*second), {_adv(*first)}), second
            assert is_duplicate_advance(_adv(*first), {_adv(*second)}), first

    def test_repeat_across_a_month_boundary_is_caught(self):
        existing = {_adv("Anthropic", "2026-11-30",
                         "Anthropic discloses AI-found weakness in lattice "
                         "cryptography")}
        key = _adv("Anthropic", "2026-12-01",
                   "Anthropic discloses post-quantum cryptography break, "
                   "delays Claude training")
        assert is_duplicate_advance(key, existing)

    def test_distinct_events_a_week_apart_across_months_stay_apart(self):
        # A 7-day window merged both of these pairs; they are different
        # events.
        assert not is_duplicate_advance(
            _adv("Anthropic", "2026-11-02", "Anthropic files Japan "
                 "securities registration ahead of IPO"),
            {_adv("Anthropic", "2026-10-27", "Anthropic files S-1 for IPO")})
        assert not is_duplicate_advance(
            _adv("OpenAI", "2026-11-06", "OpenAI closes $11B tranche of new "
                 "funding round at $1.25T valuation"),
            {_adv("OpenAI", "2026-10-30",
                  "OpenAI cuts funding round target to $20B")})

    def test_announcement_and_later_release_stay_apart(self):
        assert not is_duplicate_advance(
            _adv("Google DeepMind", "2026-11-10",
                 "Gemini 4 Carbon general availability"),
            {_adv("Google", "2026-10-28", "Gemini 4 Carbon announced")})

    def test_different_companies_never_match(self):
        assert not is_duplicate_advance(
            _adv("Baseten", "2026-12-05", "Baseten raises $3B Series G"),
            {_adv("Cognition", "2026-12-05",
                  "Cognition raises over $3B at $78B valuation")})

    def test_bad_dates_do_not_crash(self):
        # Staging cells are edited by hand: a blank or odd date must not
        # stop the run, and can never match across months.
        existing = {_adv("OpenAI", "", "GPT-6.2 Sol"),
                    _adv("OpenAI", "Nov 20, 2026", "GPT-6.2 Sol"),
                    _adv("OpenAI", "2026-13-45", "GPT-6.2 Sol")}
        key = _adv("OpenAI", "2026-11-20", "GPT-6.2 Sol released")
        assert not is_duplicate_advance(key, existing)
        assert not is_duplicate_advance(_adv("OpenAI", "", "GPT-6.2 Sol"),
                                        {key})

    def test_replay_of_staged_rows_flags_only_the_known_repeats(self):
        with open(STAGED_FIXTURE, encoding="utf-8") as handle:
            staged = json.load(handle)
        assert len(staged) == 111
        keys, flagged = set(), []
        for date, company, name, kind in staged:
            key = advances_key(company, date, name, kind)
            if is_duplicate_advance(key, keys):
                flagged.append((date, company, name))
            else:
                keys.add(key)
        # Tencent's open-weights release two days after the launch row
        # is a second milestone under the model rule, so it is not here.
        assert [(d, c) for d, c, _n in flagged] == [
            ("2026-10-28", "Google"),
            ("2026-11-10", "Google"),
            ("2026-11-16", "Alibaba (Qwen)"),
            ("2026-11-16",
             "U.S. Department of Commerce (Bureau of Industry and "
             "Security)"),
            ("2026-12-04", "Alibaba (Qwen Team)"),
            ("2026-12-01", "Anthropic"),
            ("2026-12-02",
             "European Union (Regulation (EU) 2026/1744 / AI Act)"),
            ("2026-12-03", "Cognition AI"),
            ("2026-12-05", "Anthropic and OpenAI"),
        ]

    def test_published_milestones_gain_no_new_matches(self):
        # Published milestones are owner-approved as distinct, so the
        # looser company and date rule must not pair any more of them
        # than the old exact-company, same-month rule did. Pinned to the
        # entries that existed when this was checked (through 2026-10-02),
        # so later publishes cannot fail it.
        path = os.path.join(_research.VERIFIED_JSON_DIR, "ai-milestones.json")
        with open(path, encoding="utf-8") as handle:
            entries = [e for e in json.load(handle)
                       if str(e.get("date", "")) <= "2026-10-02"]
        assert len(entries) >= 421
        keys = [advances_key(e.get("company"), e.get("date"),
                             e.get("name") or e.get("title"))
                for e in entries]

        def old_rule(one, two):
            return (one[0] == two[0] and one[1][:7] == two[1][:7])

        extra = []
        for index, key in enumerate(keys):
            for other in keys[:index]:
                if (is_duplicate_advance(key, {other})
                        and not old_rule(key, other)):
                    extra.append((key[1], key[0], key[3], other[1], other[3]))
        assert extra == []

    def test_skipped_repeat_is_named_in_the_digest(self):
        stats = empty_stats()
        rows = _process(
            "advances",
            [make_advance(company="Google DeepMind", date="2026-10-28",
                          name="Gemini 4 Carbon announced"),
             make_advance(company="Google", date="2026-10-28",
                          name="Gemini 4 Carbon announced",
                          source_url="https://blog.google/gemini-4-carbon")],
            set(), stats)
        assert len(rows) == 1
        assert stats["skipped"] == 1
        _subject, body = build_digest({"advances": stats}, "2026-12-09")
        assert "Skipped as a repeat: 2026-10-28 · Google · " in body
        assert "matches: 2026-10-28 · google deepmind · " in body
        assert "https://blog.google/gemini-4-carbon" in body


# ============================================================
# 2026-12-09: two models of one family in a month are two milestones
# ============================================================
# The name rule paired 25 published milestones that are different
# events, e.g. Claude Sonnet 4.6 and Claude Opus 4.6. A later model of a
# family could be skipped as a repeat of an earlier one.

def _model(company, date, name):
    return advances_key(company, date, name, "model-release")


class TestModelFamilies:
    def test_sibling_models_stay_apart(self):
        pairs = [
            ("anthropic", "Claude Opus 4.6 Released", "2026-02-05",
             "Claude Sonnet 4.6 Released", "2026-02-17"),
            ("openai", "GPT-5.2 Released", "2025-12-11",
             "GPT-5.2-Codex Released", "2025-12-18"),
            ("openai", "OpenAI Releases GPT-6 Sol and GPT-6 Luna",
             "2026-09-22", "OpenAI Releases GPT-6.1 Sol", "2026-09-29"),
            ("google", "Google Releases Gemini 3.8 Flash and Flash Cyber",
             "2026-09-02", "Google Announces Gemini 4 Argon", "2026-09-30"),
            ("Mistral AI", "Mistral Timestral", "2026-10-15",
             "Mistral Voxtral", "2026-10-20"),
            ("Meta", "Muse Glimmer", "2026-10-19", "Muse Charm",
             "2026-10-21"),
        ]
        for company, first, first_date, second, second_date in pairs:
            assert not is_duplicate_advance(
                _model(company, second_date, second),
                {_model(company, first_date, first)}), second
            assert not is_duplicate_advance(
                _model(company, first_date, first),
                {_model(company, second_date, second)}), first

    def test_same_model_reworded_is_still_a_repeat(self):
        assert is_duplicate_advance(
            _model("OpenAI", "2026-11-21",
                   "OpenAI releases GPT-6.2 Sol to all users"),
            {_model("openai", "2026-11-20", "GPT-6.2 Sol")})
        assert is_duplicate_advance(
            _model("Google", "2026-11-10", "Gemini 4 Carbon released"),
            {_model("Google DeepMind", "2026-11-10",
                    "Gemini 4 Carbon general availability")})
        assert is_duplicate_advance(
            _model("Alibaba (Qwen Team)", "2026-12-04",
                   "Qwen4-35B-A3B released (open weights)"),
            {_model("Alibaba (Qwen)", "2026-12-04",
                    "Qwen4-35B-A3B open-weight release")})
        assert is_duplicate_advance(
            _model("Mistral AI", "2026-10-15", "Mistral releases Timestral"),
            {_model("Mistral AI", "2026-10-15", "Timestral")})

    def test_model_rule_applies_when_either_side_is_a_model(self):
        launch = _model("anthropic", "2026-06-09",
                        "Claude Fable 5 and Mythos 5 Launch")
        directive = advances_key(
            "anthropic", "2026-06-12",
            "US Directive Suspends Fable 5 and Mythos 5 Access",
            "regulation")
        assert not is_duplicate_advance(directive, {launch})
        assert not is_duplicate_advance(launch, {directive})

    def test_only_the_company_name_in_common_is_not_a_repeat(self):
        assert not is_duplicate_advance(
            advances_key("Mistral AI", "2026-10-15", "Mistral Timestral"),
            {advances_key("Mistral AI", "2026-10-20", "Mistral Voxtral")})

    def test_other_milestones_keep_the_reworded_news_rule(self):
        assert is_duplicate_advance(
            advances_key("Cognition AI", "2026-12-03",
                         "Cognition raises $3B+ at $78B valuation",
                         "partnership"),
            {advances_key("Cognition", "2026-12-05",
                          "Cognition raises over $3B at $78B valuation",
                          "partnership")})

    def test_type_is_read_from_staging_rows_and_milestone_entries(self):
        rows = [["Date", "Company", "Type", "Name"],
                ["2026-02-05", "Anthropic", "model-release",
                 "Claude Opus 4.6 Released"]]
        keys = _research.advances_keys_from_rows(rows)
        assert [key[4] for key in keys] == ["model-release"]
        assert not is_duplicate_advance(
            _model("Anthropic", "2026-02-17", "Claude Sonnet 4.6 Released"),
            keys)
        # No Type column: the row still loads, as an untyped milestone.
        untyped = _research.advances_keys_from_rows(
            [["Date", "Company", "Name"], ["2026-02-05", "Anthropic", "X"]])
        assert [key[4] for key in untyped] == [""]
        assert _research.milestone_kind(
            {"type": "company-launch",
             "types": ["company-launch", "model-release"]}) == "model-release"

    def test_published_milestones_wrong_pairs_drop_from_25_to_2(self):
        # Published milestones are owner-approved as distinct, so every
        # pair the rule makes among them is a wrong match. Pinned to the
        # entries that existed when this was checked (through
        # 2026-10-02).
        path = os.path.join(_research.VERIFIED_JSON_DIR, "ai-milestones.json")
        with open(path, encoding="utf-8") as handle:
            entries = [e for e in json.load(handle)
                       if str(e.get("date", "")) <= "2026-10-02"]
        keys = [advances_key(e.get("company"), e.get("date"),
                             e.get("name") or e.get("title"),
                             _research.milestone_kind(e))
                for e in entries]
        pairs = [(key[3], other[3])
                 for index, key in enumerate(keys)
                 for other in keys[:index]
                 if is_duplicate_advance(key, {other})]
        assert sorted(pairs) == [
            ("Stitch UI Design Tool Introduced",
             "Flow AI Filmmaking Tool Introduced"),
            ("US Lifts Export Controls on Fable 5 and Mythos 5",
             "US Directive Suspends Fable 5 and Mythos 5 Access"),
        ]
