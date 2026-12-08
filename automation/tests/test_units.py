"""
Offline tests for the search-unit research loop (2026-12-08 redesign):
unit planning, reading what the search tool did, cut-off replies,
retries, run limits and the digest's coverage lines.

No network, no keys. The fake client returns plain dicts shaped like
API responses.
"""

import datetime
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import research  # noqa: E402
from research import (  # noqa: E402
    RunBudget, Unit, apply_advances_gate, apply_gate, build_digest,
    build_unit_prompt, empty_coverage, estimate_cost, is_index_url,
    judge_unit, plan_units, query_groups, research_units, run_unit,
    salvage_candidates, search_tool, summarize_search_blocks,
    usage_totals, week_slices,
)

TODAY = datetime.date(2026, 12, 8)


# ------------------------------------------------------------
# Fakes
# ------------------------------------------------------------

def search_ok(query="q"):
    return [{"type": "server_tool_use", "id": "srvtoolu_1",
             "name": "web_search", "input": {"query": query}},
            {"type": "web_search_tool_result", "tool_use_id": "srvtoolu_1",
             "content": [{"type": "web_search_result", "title": "T",
                          "url": "https://example.com/a",
                          "encrypted_content": "x" * 50}]}]


def search_error(code="max_uses_exceeded"):
    return [{"type": "server_tool_use", "id": "srvtoolu_2",
             "name": "web_search", "input": {"query": "q"}},
            {"type": "web_search_tool_result", "tool_use_id": "srvtoolu_2",
             "content": {"type": "web_search_tool_result_error",
                         "error_code": code}}]


def reply(blocks, text, stop="end_turn", searches=None, input_tokens=1000,
          output_tokens=200):
    ok = sum(1 for b in blocks if b["type"] == "web_search_tool_result"
             and isinstance(b["content"], list))
    return {"content": blocks + [{"type": "text", "text": text}],
            "stop_reason": stop,
            "usage": {"input_tokens": input_tokens,
                      "output_tokens": output_tokens,
                      "server_tool_use": {
                          "web_search_requests":
                              ok if searches is None else searches}}}


ROW = ('{"company": "Acme", "date": "2026-12-01", "count": "100", '
       '"source_url": "https://example.com/a"}')
FENCED = "```json\n[" + ROW + "]\n```"


class FakeStream:
    def __init__(self, outcome):
        self.outcome = outcome

    def __enter__(self):
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.outcome


class FakeClient:
    """client.messages.stream(...) yields the queued outcomes in order."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []
        self.messages = self

    def stream(self, **kwargs):
        self.calls.append(kwargs)
        return FakeStream(self.outcomes.pop(0))


class ApiError(Exception):
    def __init__(self, status_code):
        super().__init__(f"status {status_code}")
        self.status_code = status_code


def make_unit(category="losses", queries=("a", "b", "c"), domains=None):
    return Unit(category, category, list(queries), domains, None, 7,
                f"{category} 1/1")


def no_sleep(_seconds):
    return None


# ------------------------------------------------------------
# Planning
# ------------------------------------------------------------

class TestPlanning:
    def test_groups_keep_order_and_domains(self):
        groups = query_groups(["a", "b", {"domains": ["x.ai"],
                                          "queries": ["c"]}, "d"])
        assert groups == [(["a", "b"], None), (["c"], ["x.ai"]),
                          (["d"], None)]

    def test_every_query_lands_in_a_small_unit(self):
        bank = research.load_queries()
        units = plan_units("losses", bank, 7, today=TODAY)
        planned = [q for unit in units for q in unit.queries]
        assert len(planned) == len(research.expand_queries(
            bank["losses"], TODAY - datetime.timedelta(days=7), TODAY))
        assert all(1 <= len(u.queries) <= research.UNIT_QUERIES
                   for u in units)
        assert all(u.max_uses == len(u.queries)
                   + research.UNIT_EXTRA_SEARCHES for u in units)

    def test_advances_runs_model_releases_first_with_lab_domains(self):
        units = plan_units("advances", research.load_queries(), 7,
                           today=TODAY)
        assert units[0].task_key == "advances_models"
        assert units[0].domains and "openai.com" in units[0].domains
        assert units[-1].task_key == "advances"
        assert all(u.category == "advances" for u in units)

    def test_catch_up_is_cut_into_weeks_oldest_first(self):
        assert week_slices(datetime.date(2026, 10, 3),
                           datetime.date(2026, 10, 26)) == [
            (datetime.date(2026, 10, 3), datetime.date(2026, 10, 9)),
            (datetime.date(2026, 10, 10), datetime.date(2026, 10, 16)),
            (datetime.date(2026, 10, 17), datetime.date(2026, 10, 23)),
            (datetime.date(2026, 10, 24), datetime.date(2026, 10, 26))]
        units = plan_units("planned", research.load_queries(), 7,
                           ("2026-10-03", "2026-10-26"), today=TODAY)
        spans = [u.date_range for u in units]
        assert spans[0] == ("2026-10-03", "2026-10-09")
        assert spans[-1] == ("2026-10-24", "2026-10-26")
        assert spans == sorted(spans)
        assert "2026-10-03 to 2026-10-09" in units[0].label

    def test_week_in_two_months_searches_both(self):
        units = plan_units("advances", research.load_queries(), 7,
                           ("2026-10-29", "2026-11-03"), today=TODAY)
        text = " ".join(q for u in units for q in u.queries)
        assert "October 2026" in text and "November 2026" in text

    def test_tool_is_direct_capped_and_domain_limited(self):
        tool = search_tool(5, ["openai.com"])
        assert tool["max_uses"] == 5
        assert tool["allowed_domains"] == ["openai.com"]
        assert "allowed_domains" not in search_tool(5)
        # The basic tool only makes direct calls; any other version must
        # be pinned to them.
        if tool["type"] != research.BASIC_SEARCH_TOOL_TYPE:
            assert tool["allowed_callers"] == ["direct"]

    def test_prompt_states_budget_queries_and_domains(self):
        unit = make_unit(domains=["openai.com"])
        prompt = build_unit_prompt(unit, TODAY)
        assert "at most 5 searches" in prompt
        assert "- a\n- b\n- c" in prompt
        assert "openai.com" in prompt
        assert "Never a homepage" in prompt


# ------------------------------------------------------------
# Reading a reply
# ------------------------------------------------------------

class TestReadingReplies:
    def test_counts_good_and_failed_searches(self):
        found = summarize_search_blocks(
            search_ok("layoffs AI") + search_error("max_uses_exceeded"))
        assert found["ok"] == 1
        assert found["errors"] == ["max_uses_exceeded"]
        assert found["queries"] == ["layoffs AI", "q"]

    def test_nested_tool_error_is_seen(self):
        blocks = [{"type": "code_execution_tool_result",
                   "content": {"type": "code_execution_result",
                               "content": {"type": "x_error",
                                           "error_code": "unavailable"}}}]
        assert summarize_search_blocks(blocks)["errors"] == ["unavailable"]

    def test_billed_searches_count_when_blocks_are_hidden(self):
        assert summarize_search_blocks([], billed_searches=3)["ok"] == 3

    def test_salvage_complete_empty_and_cut_off(self):
        assert salvage_candidates(FENCED) == (
            [{"company": "Acme", "date": "2026-12-01", "count": "100",
              "source_url": "https://example.com/a"}], True)
        assert salvage_candidates("```json\n[]\n```") == ([], True)
        cut = "Found two.\n```json\n[" + ROW + ',\n {"company": "Half'
        rows, complete = salvage_candidates(cut)
        assert len(rows) == 1 and not complete
        assert salvage_candidates("I could not search.") == ([], False)

    def test_prose_brackets_before_the_array_are_ignored(self):
        text = "Sources [1] and [2] agree.\n" + FENCED
        rows, complete = salvage_candidates(text)
        assert complete and rows[0]["company"] == "Acme"

    def test_judgement(self):
        assert judge_unit("end_turn", 2, FENCED)[0] == "ok"
        assert judge_unit("end_turn", 2, "```json\n[]\n```")[:2] == ("ok", "")
        status, reason, rows, retry = judge_unit("end_turn", 0, FENCED)
        assert (status, rows, retry) == ("failed", [], True)
        assert "no search completed" in reason
        status, _, rows, retry = judge_unit(
            "max_tokens", 2, "```json\n[" + ROW + ", {")
        assert (status, len(rows), retry) == ("truncated", 1, True)
        assert judge_unit("refusal", 2, "")[::3] == ("failed", False)
        assert judge_unit("end_turn", 2, "no json here")[0] == "failed"

    def test_cost_estimate(self):
        totals = usage_totals({"input_tokens": 1_000_000,
                               "output_tokens": 100_000,
                               "server_tool_use":
                                   {"web_search_requests": 10}})
        assert estimate_cost(totals) == pytest.approx(
            research.PRICE_INPUT_PER_MTOK
            + 0.1 * research.PRICE_OUTPUT_PER_MTOK
            + 10 * research.PRICE_PER_SEARCH)


# ------------------------------------------------------------
# One unit, with retries
# ------------------------------------------------------------

class TestRunUnit:
    def test_clean_unit(self):
        client = FakeClient([reply(search_ok() * 3, FENCED)])
        result = run_unit(client, make_unit(), TODAY, sleep=no_sleep)
        assert result["status"] == "ok"
        assert len(result["candidates"]) == 1
        assert result["searches_ok"] == 3
        assert client.calls[0]["tools"][0]["max_uses"] == 5

    def test_failed_search_is_retried_then_succeeds(self):
        client = FakeClient([
            reply(search_error("too_many_requests"), "```json\n[]\n```"),
            reply(search_ok(), FENCED)])
        result = run_unit(client, make_unit(), TODAY, sleep=no_sleep)
        assert result["status"] == "ok"
        assert len(client.calls) == 2
        assert result["errors"] == ["too_many_requests"]

    def test_failed_twice_is_failed_not_empty(self):
        """The case that used to look like 'nothing found'."""
        empty = reply(search_error("max_uses_exceeded"), "```json\n[]\n```")
        client = FakeClient([empty, empty])
        result = run_unit(client, make_unit(), TODAY, sleep=no_sleep)
        assert result["status"] == "failed"
        assert "no search completed" in result["reason"]
        assert "max_uses_exceeded" in result["reason"]
        assert result["candidates"] == []

    def test_some_failed_searches_still_ok(self):
        client = FakeClient([reply(search_ok() + search_error(), FENCED)])
        result = run_unit(client, make_unit(), TODAY, sleep=no_sleep)
        assert result["status"] == "ok"
        assert result["errors"] == ["max_uses_exceeded"]

    def test_cut_off_reply_keeps_rows_and_retries_larger(self):
        second = ('```json\n[{"company": "Beta", "date": "2026-12-02", '
                  '"count": "5"}, ' + ROW + "]\n```")
        client = FakeClient([
            reply(search_ok(), "```json\n[" + ROW + ', {"comp',
                  stop="max_tokens"),
            reply(search_ok(), second)])
        result = run_unit(client, make_unit(), TODAY, sleep=no_sleep)
        assert result["status"] == "ok"
        assert [c["company"] for c in result["candidates"]] == ["Acme",
                                                                "Beta"]
        assert client.calls[1]["max_tokens"] == 2 * client.calls[0][
            "max_tokens"]

    def test_cut_off_twice_keeps_what_finished(self):
        cut = reply(search_ok(), "```json\n[" + ROW + ', {"comp',
                    stop="max_tokens")
        result = run_unit(FakeClient([cut, cut]), make_unit(), TODAY,
                          sleep=no_sleep)
        assert result["status"] == "truncated"
        assert len(result["candidates"]) == 1

    def test_overload_is_retried_and_isolated(self):
        client = FakeClient([ApiError(529), reply(search_ok(), FENCED)])
        assert run_unit(client, make_unit(), TODAY,
                        sleep=no_sleep)["status"] == "ok"
        result = run_unit(FakeClient([ApiError(529), ApiError(529)]),
                          make_unit(), TODAY, sleep=no_sleep)
        assert result["status"] == "failed"
        assert "API error" in result["reason"]

    def test_bad_request_is_not_retried(self):
        client = FakeClient([ApiError(400)])
        result = run_unit(client, make_unit(), TODAY, sleep=no_sleep)
        assert result["status"] == "failed" and len(client.calls) == 1

    def test_rejected_key_stops_the_run(self):
        with pytest.raises(ApiError):
            run_unit(FakeClient([ApiError(401)]), make_unit(), TODAY,
                     sleep=no_sleep)

    def test_paused_turn_is_resumed_without_a_new_user_message(self):
        paused = reply(search_ok(), "", stop="pause_turn")
        client = FakeClient([paused, reply(search_ok(), FENCED)])
        result = run_unit(client, make_unit(), TODAY, sleep=no_sleep)
        assert result["status"] == "ok" and result["searches_ok"] == 2
        roles = [m["role"] for m in client.calls[1]["messages"]]
        assert roles == ["user", "assistant"]

    def test_refusal_is_not_retried(self):
        client = FakeClient([reply([], "", stop="refusal")])
        result = run_unit(client, make_unit(), TODAY, sleep=no_sleep)
        assert result["status"] == "failed" and len(client.calls) == 1


# ------------------------------------------------------------
# Run limits and coverage
# ------------------------------------------------------------

class TestRunLimits:
    def units(self, count):
        return [Unit("losses", "losses", ["a", "b"], None, None, 7,
                     f"losses {i}/{count}") for i in range(1, count + 1)]

    def test_time_limit_stops_new_units_but_keeps_results(self):
        ticks = iter([0, 0, 10_000, 10_000, 10_000])
        budget = RunBudget(deadline_minutes=45, cost_cap=100,
                           clock=lambda: next(ticks))
        coverage = empty_coverage()
        client = FakeClient([reply(search_ok() * 2, FENCED)])
        rows = research_units(client, self.units(3), budget, coverage,
                              today=TODAY)
        assert len(rows) == 1 and len(client.calls) == 1
        assert [n["reason"] for n in coverage["not_run"]] == ["time limit"] * 2
        assert coverage["units"] == 3 and coverage["queries"] == 6
        assert coverage["queries_covered"] == 2

    def test_spend_cap(self):
        budget = RunBudget(cost_cap=0.001)
        coverage = empty_coverage()
        client = FakeClient([reply(search_ok() * 2, FENCED,
                                   input_tokens=100_000)])
        research_units(client, self.units(2), budget, coverage, today=TODAY)
        assert len(client.calls) == 1
        assert "spend cap" in coverage["not_run"][0]["reason"]

    def test_three_failures_in_a_row_stop_the_run(self, monkeypatch):
        monkeypatch.setattr(research, "RETRY_WAIT_SECONDS", 0)
        monkeypatch.setattr("time.sleep", no_sleep)
        budget = RunBudget(cost_cap=100)
        coverage = empty_coverage()
        client = FakeClient([ApiError(400)] * 3)
        research_units(client, self.units(5), budget, coverage, today=TODAY)
        assert len(coverage["failed"]) == 3
        assert len(coverage["not_run"]) == 2
        assert "failed units in a row" in coverage["not_run"][0]["reason"]

    def test_max_units_probe(self):
        budget = RunBudget(max_units=1, cost_cap=100)
        coverage = empty_coverage()
        client = FakeClient([reply(search_ok() * 2, FENCED)])
        research_units(client, self.units(4), budget, coverage, today=TODAY)
        assert len(client.calls) == 1 and len(coverage["not_run"]) == 3


class TestDigestCoverage:
    def stats(self, coverage):
        return {"new": [], "skipped": 0, "gate_failed": 0,
                "manual_capture": [], "coverage": coverage}

    def test_failed_search_is_never_reported_as_a_quiet_week(self):
        coverage = empty_coverage()
        coverage.update(units=2, units_ok=1, queries=6, queries_covered=3,
                        searches=3)
        coverage["failed"].append({"label": "losses 2/2",
                                   "queries": ["x", "y"],
                                   "reason": "no search completed"})
        subject, body = build_digest({"losses": self.stats(coverage)},
                                     "2026-12-08")
        assert "INCOMPLETE" in subject
        assert "Ran clean" not in body
        assert "Searched: 3 of 6 queries (1 of 2 search batches" in body
        assert "SEARCH FAILED" in body and "x | y" in body

    def test_clean_run_and_cost_line(self):
        coverage = empty_coverage()
        coverage.update(units=1, units_ok=1, queries=3, queries_covered=3,
                        searches=4)
        totals = usage_totals({"input_tokens": 50_000,
                               "output_tokens": 2_000,
                               "server_tool_use":
                                   {"web_search_requests": 4}})
        subject, body = build_digest({"losses": self.stats(coverage)},
                                     "2026-12-08", run_totals=totals)
        assert "INCOMPLETE" not in subject
        assert "Ran clean, nothing new." in body
        assert "Run cost (estimate" in body and "4 searches" in body

    def test_not_run_units_are_grouped(self):
        coverage = empty_coverage()
        coverage.update(units=3, units_ok=1, queries=9, queries_covered=3)
        for label in ("advances 2/3 (2026-10-10 to 2026-10-16)",
                      "advances 3/3 (2026-10-17 to 2026-10-23)"):
            coverage["not_run"].append({"label": label,
                                        "queries": ["a", "b", "c"],
                                        "reason": "time limit"})
        _, body = build_digest({"advances": self.stats(coverage)},
                               "2026-12-08")
        assert "NOT RUN (time limit): 6 queries in 2 batches" in body
        assert "2026-10-17 to 2026-10-23" in body


# ------------------------------------------------------------
# Index-page sources
# ------------------------------------------------------------

class TestIndexUrls:
    @pytest.mark.parametrize("url", [
        "https://mistral.ai/news/",
        "https://ai.meta.com/research/",
        "https://www.anthropic.com/news/announcements",
        "https://x.com/OpenAINewsroom",
        "https://openai.com",
        "https://example.com/en/blog/",
    ])
    def test_index_pages(self, url):
        assert is_index_url(url)

    @pytest.mark.parametrize("url", [
        "https://mistral.ai/news/mistral-large-4/",
        "https://www.anthropic.com/claude-haiku-5-5",
        "https://x.com/OpenAINewsroom/status/1234567890",
        "https://openai.com/index/joint-statement-recent-advances/",
        "https://example.com/?p=123",
        "https://www.sec.gov/Archives/edgar/data/1/0001.htm",
        "", None, "not a url",
    ])
    def test_article_pages(self, url):
        assert not is_index_url(url)

    def test_gates_drop_index_sources(self):
        job = {"company": "Acme", "date": "2026-12-01", "count": "100",
               "company_specific": True, "denial_found": False,
               "attribution_type": "press_release", "confidence": 95,
               "source_url": "https://acme.com/news/"}
        assert apply_gate(job, "losses").action == "drop"
        assert "index page" in apply_gate(job, "losses").reason
        job["source_url"] = "https://acme.com/news/layoffs-2026"
        assert apply_gate(job, "losses").action == "pass"
        advance = {"type": "model-release", "date": "2026-10-15",
                   "source_url": "https://mistral.ai/news/",
                   "confidence": 95}
        assert apply_advances_gate(advance).action == "drop"
        advance["source_url"] = "https://mistral.ai/news/timestral"
        assert apply_advances_gate(advance).action == "pass"


# ------------------------------------------------------------
# Real response shape (probe run 48139099139, 2026-12-08)
# ------------------------------------------------------------

def load_probe():
    import json
    path = os.path.join(os.path.dirname(__file__), "fixtures",
                        "probe-losses-unit.json")
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def test_real_probe_response_reads_as_five_good_searches():
    probe = load_probe()
    totals = usage_totals(probe["usage"])
    found = summarize_search_blocks(probe["content"], totals["searches"])
    assert found == {"queries": found["queries"], "ok": 5, "errors": []}
    assert len(found["queries"]) == 5
    assert totals["input"] == 83049 and totals["searches"] == 5
    # Every search was a direct call, not one made from a code run.
    callers = {block["caller"]["type"] for block in probe["content"]
               if block["type"] == "server_tool_use"}
    assert callers == {"direct"}


def test_real_probe_response_runs_through_a_unit():
    probe = load_probe()
    result = run_unit(FakeClient([probe]), make_unit(), TODAY,
                      sleep=no_sleep)
    assert result["status"] == "ok" and result["searches_ok"] == 5
    assert result["totals"]["output"] == 5683


# ------------------------------------------------------------
# Repeats across batches (full dry run 48139562780 staged TSMC twice)
# ------------------------------------------------------------

def job(company, date="2026-12-04", confidence=90, kind="press_release"):
    return {"company": company, "date": date, "count": "40,000",
            "company_specific": True, "denial_found": False,
            "attribution_type": kind, "confidence": confidence,
            "source_url": "https://example.com/news/item"}


class TestRepeats:
    def test_same_event_from_two_batches_is_kept_once(self):
        kept = research.collapse_repeats(
            [job("TSMC", confidence=70),
             job("Taiwan Semiconductor Manufacturing Company (TSMC)",
                 confidence=88)], "created")
        assert len(kept) == 1 and kept[0]["confidence"] == 88

    def test_gate_passing_copy_beats_a_higher_confidence_drop(self):
        kept = research.collapse_repeats(
            [job("Allstate", confidence=95, kind="third_party_inference"),
             job("Allstate", confidence=80)], "losses")
        assert kept[0]["attribution_type"] == "press_release"

    def test_different_dates_or_companies_are_kept_apart(self):
        kept = research.collapse_repeats(
            [job("Spinny", "2026-12-02"), job("Spinny", "2026-12-03"),
             job("Allstate"), job("Procter & Gamble")], "losses")
        assert len(kept) == 4
        assert research.same_company("Meta", "Meta Platforms, Inc.")
        assert not research.same_company("", "Meta")

    def test_prompt_names_the_month_searched(self):
        assert "December 2026" in build_unit_prompt(make_unit(), TODAY)
        unit = Unit("losses", "losses", ["a"], None,
                    ("2026-10-29", "2026-11-03"), 7, "x")
        assert "October 2026 or November 2026" in build_unit_prompt(unit,
                                                                    TODAY)
