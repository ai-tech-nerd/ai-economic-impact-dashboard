"""Offline tests for publish.py's pure helpers (no network, no keys)."""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from publish import (  # noqa: E402
    build_entry, clean_described, description_is_grounded,
    description_problems,
    insert_manifest_entry, json_dump_like, make_excerpt, nav_html,
    next_id, normalize_date, parse_count, render_archive_page,
    replace_nav, resolve_company_slug, resolve_milestone_company,
    company_slug_map, tracker_row,
    unique_dir_name, validate_row,
)


def losses_row(**overrides):
    row = {"Date": "2026-11-09", "Company": "Vodafone Germany",
           "Number of Jobs": "about 2,000", "Job Position/Category":
           "Customer service", "Reason Given": "CEO: \"AI agents now handle "
           "most calls.\"", "Source Link": "https://example.com/a",
           "Approval": "Approved", "Archive Status": "",
           "Category": "customer-support", "Mode": "software"}
    row.update(overrides)
    return row


class TestParsing:
    def test_dates(self):
        assert normalize_date("2026-10-30") == "2026-10-30"
        assert normalize_date("46325") == "2026-10-30"
        assert normalize_date("10/8/2026") == "2026-10-08"
        assert normalize_date("Oct 2026") is None
        assert normalize_date("2026-02-30") is None

    def test_counts(self):
        assert parse_count("about 2,000") == 2000
        assert parse_count("~400 FTEs") == 400
        assert parse_count("15% of staff") is None
        assert parse_count("30-35") is None
        assert parse_count("") is None
        assert parse_count("0") is None


class TestValidate:
    def test_valid_losses_row(self):
        problems, parsed = validate_row("losses", losses_row())
        assert problems == []
        assert parsed["count"] == 2000
        assert parsed["job_types"] == ["customer-support"]

    def test_problems_listed(self):
        problems, _ = validate_row("losses", losses_row(
            **{"Number of Jobs": "~14%", "Category": "sales", "Mode": ""}))
        text = " ".join(problems)
        assert "one whole number" in text
        assert "not sales" in text
        assert "Mode" in text

    def test_creation_and_never_need_headline_columns(self):
        row = {"Date": "2026-11-01", "Company": "X", "Number of Jobs": "300",
               "Source Link": "https://x.com", "Creation Type": ""}
        assert any("Creation Type" in p for p in validate_row("created",
                                                              row)[0])
        row = {"Date": "2026-11-01", "Company": "X",
               "Jobs Never Created": "300", "Source Link": "https://x.com",
               "Future Estimate": "", "Mode": "software",
               "Estimate Basis": "CEO-stated"}
        assert any("Future Estimate" in p for p in validate_row("never",
                                                                row)[0])


class TestEntries:
    def test_losses_entry_uses_code_owned_values(self):
        row = losses_row(Mode="robotics")
        _, parsed = validate_row("losses", row)
        info = clean_described({"companyName": "Vodafone Germany",
                                "region": "Europe", "country": "de",
                                "description": "Vodafone cut 9,999 jobs."},
                               row, "", "fallback text")
        # 9,999 is not in the row or page: description falls back.
        assert info["description"] == "fallback text"
        assert info["country"] == "DE"
        entry = build_entry("losses", row, parsed, info, "evt-102",
                            "vodafone", {"url": "https://example.com/a"})
        assert entry["jobsCut"] == 2000
        assert entry["date"] == "2026-11-09"
        assert entry["displacementMode"] == "robotics"
        assert entry["reasonGiven"] == row["Reason Given"]

    def test_grounding(self):
        assert description_is_grounded("Cut 2,000 roles in 2026.",
                                       "about 2,000", "in 2026")
        assert not description_is_grounded("Cut 3,000 roles.", "2,000")

    def test_ids_and_slugs(self):
        assert next_id([{"id": "evt-101"}, {"id": "evt-099"}], "evt-") \
            == "evt-102"
        assert next_id([{"id": "ms-319"}, {"id": "ms-b001"}], "ms-") \
            == "ms-320"
        mapping = company_slug_map([{"company": "vodafone",
                                     "companyName": "Vodafone Group"}])
        assert resolve_company_slug("Vodafone", mapping) == "vodafone"
        assert resolve_company_slug("Acme Robotics Inc.", mapping) \
            == "acme-robotics-inc"
        assert unique_dir_name("2026-11-09", "Vodafone Germany (VD)", "",
                               {"2026-11-09-vodafone-germany"}) \
            == "2026-11-09-vodafone-germany-2"

    def test_milestone_company_ids(self):
        # IDs already on the timeline, as company_slug_map sees them.
        mapping = company_slug_map([{"company": slug} for slug in (
            "openai", "anthropic", "meta", "mistral", "typesafe",
            "cognition", "google", "google-deepmind", "microsoft",
            "nvidia", "alibaba", "amazon", "amd", "eu", "us", "uk",
            "canada")])
        cases = {
            # other spellings of a company already on the timeline
            "Mistral AI": "mistral",
            "TypeSafe AI": "typesafe",
            "Cognition AI": "cognition",
            "NVIDIA": "nvidia",
            "Meta Platforms, Inc.": "meta",
            "Google DeepMind": "google-deepmind",
            # bracketed asides, including nested brackets
            "Alibaba (Qwen team)": "alibaba",
            "Amazon (AWS)": "amazon",
            "Microsoft (Microsoft AI)": "microsoft",
            "European Union (AI Office)": "eu",
            "European Union (Regulation (EU) 2026/1744 / AI Act)": "eu",
            # joint rows: first-named company, or the acquirer
            "OpenAI and Anthropic": "openai",
            "Anthropic and OpenAI": "anthropic",
            "OpenAI, Microsoft, Nvidia, Notion": "openai",
            "Meta Platforms / Sierra": "meta",
            "Saudi Aramco / Humain": "saudi-aramco",
            # government bodies -> jurisdiction
            "U.S. Department of Commerce / Bureau of Industry and "
            "Security (BIS)": "us",
            "U.S. Congress (Senate Banking Committee)": "us",
            "United States Department of Justice": "us",
            "Colorado Department of Law (Attorney General)": "us",
            "New York Attorney General's Office": "us",
            "Financial Conduct Authority (UK)": "uk",
            "European Commission": "eu",
            "Government of Vietnam": "vietnam",
            "Government of Canada": "canada",
            "White House": "us",
            "UK Government": "uk",
            # bare jurisdiction names need no government word
            "United States": "us",
            "U.S.": "us",
            "United Kingdom": "uk",
            "European Union": "eu",
            "Governments of Bahrain, Canada + 10 AI companies (Anthropic)":
                "international",
            # a company whose name only starts like a government's
            "U.S. Steel": "u-s-steel",
            "US Foods": "us-foods",
            "UK Biobank": "uk-biobank",
            "Eugene Labs": "eugene-labs",
            # new single companies get a plain slug
            "F5, Inc.": "f5",
            "Z.ai": "z-ai",
            "Palo Alto Networks": "palo-alto-networks",
            "Tencent (Hunyuan)": "tencent",
        }
        for name, expected in cases.items():
            assert resolve_milestone_company(name, mapping) == expected, name
        # The shared resolver, used by the job tabs, is unchanged.
        assert resolve_company_slug("Mistral AI", mapping) == "mistral-ai"

    def test_tracker_row_uses_labels(self):
        row = losses_row(Category="customer-support, operations")
        _, parsed = validate_row("losses", row)
        out = tracker_row("losses", row, parsed)
        assert out["Category"] == "Customer Support, Operations"
        assert "Approval" not in out and "Mode" not in out


class TestDescriptionHold:
    def test_empty_model_output_is_held(self):
        assert description_problems({}) == ["region", "country", "industry"]

    def test_complete_model_output_passes(self):
        assert description_problems({"region": "Europe", "country": "DE",
                                     "industry": "Telecommunications"}) == []

    def test_bad_region_is_held(self):
        assert "region" in description_problems(
            {"region": "Earth", "country": "DE", "industry": "Telecom"})


class TestArchive:
    def test_manifest_insert_and_nav(self):
        manifest = [{"dir_name": "c", "date": "2026-10-08", "company": "C"},
                    {"dir_name": "a", "date": "2026-09-01", "company": "A"}]
        index = insert_manifest_entry(
            manifest, {"dir_name": "b", "date": "2026-10-01",
                       "company": "B"})
        assert index == 1
        nav = nav_html(manifest, 1, lambda e: e["company"])
        assert 'href="../a/" class="prev">&larr; A' in nav
        assert 'href="../c/" class="next">C &rarr;' in nav
        page = '<p>x</p><nav class="event-nav">\n old \n</nav>'
        assert replace_nav(page, nav).startswith("<p>x</p><nav")
        assert "old" not in replace_nav(page, nav)

    def test_excerpt_limits(self):
        long_para = " ".join(["word"] * 50) + ". " + " ".join(
            ["more"] * 40) + "."
        excerpt = make_excerpt(["short", long_para])
        assert len(excerpt.split()) <= 75
        assert excerpt.endswith(".")
        assert make_excerpt([]) == ""

    def test_excerpt_skips_repeated_paragraphs(self):
        para = "American Express will cut 3,500 roles as it expands AI use."
        assert make_excerpt([para, para, para]) == para
        variant = ("American Express will cut 3,500 roles as it expands "
                   "AI use across more teams.")
        assert make_excerpt([para, variant]) == para

    def test_new_page_nav_placeholder_is_replaceable(self):
        page = render_archive_page({
            "company": "B", "date": "2026-10-01", "jobs": "1", "category":
            "x", "type": "layoff", "details": "d", "source_url":
            "https://example.com/x", "headline": "H", "published":
            "2026-10-01", "excerpt": "", "screenshot_file": "s.png",
            "archived_on": "December 8, 2026",
            "nav": '<nav class="event-nav">\n    </nav>',
            "meta_description": "m"})
        manifest = [{"dir_name": "c", "date": "2026-10-08", "company": "C"},
                    {"dir_name": "b", "date": "2026-10-01", "company": "B"}]
        updated = replace_nav(page, nav_html(manifest, 1,
                                             lambda e: e["company"]))
        assert 'href="../c/" class="next">C &rarr;' in updated

    def test_render_escapes(self):
        page = render_archive_page({
            "company": "A&B <Co>", "date": "2026-11-09", "jobs": "2,000",
            "category": "Support", "type": "layoff", "details": "d",
            "source_url": "https://www.example.com/x", "headline": "H",
            "published": "2026-11-09", "excerpt": "", "screenshot_file":
            "s.png", "archived_on": "December 8, 2026",
            "nav": '<nav class="event-nav"></nav>',
            "meta_description": "m"})
        assert "A&amp;B &lt;Co&gt;" in page
        assert "Nov 9, 2026" in page
        assert "blocks automated access" in page
        assert "&#8599; example.com" in page

    def test_json_dump_like_round_trips_repo_files(self):
        root = os.path.join(os.path.dirname(__file__), "..", "..", "public",
                            "data")
        for rel in ("verified/job-displacement-events.json",
                    "verified/ai-milestones.json",
                    "verified/ai-job-creation.json",
                    "source-archive/archive-manifest.json"):
            with open(os.path.join(root, rel), encoding="utf-8") as handle:
                text = handle.read()
            assert json_dump_like(text, json.loads(text)) == text
