"""Offline tests for publish.py's pure helpers (no network, no keys)."""

import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import publish  # noqa: E402
from research import normalize_company  # noqa: E402
from publish import (  # noqa: E402
    build_entry, clean_described, description_is_grounded,
    description_problems,
    insert_manifest_entry, json_dump_like, make_excerpt, nav_html,
    next_id, normalize_date, parse_count, render_archive_page,
    replace_nav, resolve_company_slug, resolve_milestone_company,
    company_slug_map, company_registry_lookup, dump_company_registry,
    load_company_registry, new_registry_entry, tracker_row,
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
        # IDs, names and spellings come from the real reference file;
        # `mapping` stands in for company IDs found in the job data.
        mapping = company_slug_map([{"company": "salesforce",
                                     "companyName": "Salesforce"}])
        lookup = company_registry_lookup(load_company_registry())
        cases = {
            # other spellings of a company already on the timeline
            "Mistral AI": "mistral",
            "TypeSafe AI": "typesafe",
            "Cognition AI": "cognition",
            "NVIDIA": "nvidia",
            "Meta Platforms, Inc.": "meta",
            "Google DeepMind": "google",
            "DeepMind": "google",
            "Google Cloud": "google",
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
            assert resolve_milestone_company(name, mapping, lookup) \
                == expected, name
        # A company known only from the job data keeps that ID.
        assert resolve_milestone_company("Salesforce, Inc.", mapping,
                                         lookup) == "salesforce"
        assert resolve_milestone_company("US Government", mapping,
                                         lookup) == "us"
        # A joint name is filed under its first company only when that
        # company is in the file; otherwise the row waits (None).
        assert resolve_milestone_company("Anthropic + Acme Robotics",
                                         mapping, lookup) == "anthropic"
        for joint in ("Acme Robotics and OpenAI", "Acme / Beta Labs",
                      "Ernst and Young"):
            assert resolve_milestone_company(joint, mapping, lookup) \
                is None, joint
        # A name that gives no ID waits too (never an empty ID).
        for no_id in ("", "智谱", "!!!"):
            assert resolve_milestone_company(no_id, mapping, lookup) \
                is None, no_id
        # The shared resolver, used by the job tabs, is unchanged.
        assert resolve_company_slug("Mistral AI", mapping) == "mistral-ai"

    def test_already_in_json_compares_name_for_advances(self):
        # Two live milestones share one announcement and one day.
        with open(os.path.join(publish.VERIFIED_DIR, "ai-milestones.json"),
                  encoding="utf-8") as handle:
            live = json.load(handle)
        veo = next(e for e in live if e.get("name")
                   == "Veo Announced (Text-to-Video)")
        url = veo["sources"][0]["url"]
        parsed = {"date": veo["date"], "url": url}
        already = publish.already_in_json
        assert already(live, parsed, {"Name": "Veo Announced (Text-to-Video)"})
        assert already(live, parsed, {"Name": " imagen 3 unveiled "})
        # A third milestone from the same page is new, not a repeat.
        assert not already(live, parsed, {"Name": "Gemini 1.5 Flash"})
        # Job rows have no Name: date + link is still enough.
        assert already(live, parsed, {})
        assert not already(live, {"date": "2031-01-01", "url": url}, {})

    def test_company_registry_file(self):
        entries = load_company_registry()
        ids = [entry["id"] for entry in entries]
        assert len(ids) == len(set(ids))
        for entry in entries:
            assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", entry["id"]), entry
            assert entry["name"].strip(), entry
            assert entry["kind"] in ("company", "jurisdiction"), entry
            assert isinstance(entry["aliases"], list), entry
        # Loading and saving must not rewrite the file.
        with open(publish.COMPANY_REGISTRY_PATH, encoding="utf-8") as handle:
            assert dump_company_registry(entries) == handle.read()
        # A spelling may not also be another entry's ID, spelling or
        # name, and two entries may not share a display name, except
        # the old `us-government` ID, which `us` deliberately covers
        # ("US Government" and "United States" both resolve to `us`).
        shared_names = {("us", "us-government")}
        owner = {}
        for entry in entries:
            keys = {normalize_company(entry["id"].replace("-", " "))}
            keys |= {normalize_company(a) for a in entry["aliases"]}
            for key in keys:
                first = owner.setdefault(key, entry["id"])
                assert first == entry["id"] or (first, entry["id"]) \
                    in shared_names, (key, first, entry["id"])
        names = {}
        for entry in entries:
            key = normalize_company(entry["name"])
            first = names.setdefault(key, entry["id"])
            taken = owner.get(key, entry["id"])
            assert taken == entry["id"] or (taken, entry["id"]) \
                in shared_names, (key, taken, entry["id"])
            assert first == entry["id"] or (first, entry["id"]) \
                in shared_names, (key, first, entry["id"])
        # Every company ID on the timeline has a line.
        with open(os.path.join(publish.VERIFIED_DIR, "ai-milestones.json"),
                  encoding="utf-8") as handle:
            live = {entry["company"] for entry in json.load(handle)}
        assert not live - set(ids), sorted(live - set(ids))

    def test_new_registry_entry(self):
        assert new_registry_entry("acme-robotics", "Acme Robotics, Inc. "
                                  "(robot arm)", "2026-12-10") == {
            "id": "acme-robotics", "name": "Acme Robotics",
            "kind": "company", "aliases": [], "added": "publish 2026-12-10"}
        assert new_registry_entry("peru", "Government of Peru",
                                  "2026-12-10") == {
            "id": "peru", "name": "Peru", "kind": "jurisdiction",
            "aliases": [], "added": "publish 2026-12-10"}
        line = dump_company_registry([new_registry_entry(
            "zed", "Zed", "2026-12-10")])
        assert line == ('[\n  {"id": "zed", "name": "Zed", "kind": "company",'
                        ' "aliases": [], "added": "publish 2026-12-10"}\n]\n')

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


def offline_build_env(monkeypatch, tmp_path):
    """Point build() at copies of the data files, with no network or keys."""
    import shutil

    verified = tmp_path / "verified"
    shutil.copytree(publish.VERIFIED_DIR, verified)
    archive = tmp_path / "source-archive"
    archive.mkdir()
    shutil.copy(publish.MANIFEST_PATH, archive / "archive-manifest.json")
    registry_path = tmp_path / "company-registry.json"
    shutil.copy(publish.COMPANY_REGISTRY_PATH, registry_path)
    monkeypatch.setattr(publish, "VERIFIED_DIR", str(verified))
    monkeypatch.setattr(publish, "META_PATH", str(verified / "meta.json"))
    monkeypatch.setattr(publish, "ARCHIVE_DIR", str(archive))
    monkeypatch.setattr(publish, "MANIFEST_PATH",
                        str(archive / "archive-manifest.json"))
    monkeypatch.setattr(publish, "COMPANY_REGISTRY_PATH", str(registry_path))
    monkeypatch.setattr(publish, "PLAN_PATH", str(tmp_path / "plan.json"))
    monkeypatch.setenv("SHEET_STAGING_ID", "offline-test")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(publish, "get_sheets_service", lambda: None)
    return verified


def test_build_advances_company_ids_offline(monkeypatch, tmp_path, capsys):
    """
    The build loop on AI Advances rows, with copies of the data files
    and a made-up staging tab: known spellings land on existing IDs, a
    new company gets one line in the reference file, and an unlisted
    joint name is held and adds nothing.
    """
    verified = offline_build_env(monkeypatch, tmp_path)
    registry_path = tmp_path / "company-registry.json"

    header = ["Date", "Company", "Type", "Name", "Description", "Category",
              "Significance", "Source Link", "Confidence", "Attribution",
              "Quote", "Approval", "Archive Status", "Archive Link"]

    def staged(day, company, approval="Approved"):
        return [f"2031-01-{day:02d}", company, "partnership",
                f"Test milestone {day}", "Test description.", "", "medium",
                f"https://example.com/test-{day}", "90", "Test", "",
                approval, "", ""]

    rows = [header,
            staged(1, "Mistral AI"),
            staged(2, "OpenAI and Anthropic"),
            staged(3, "Acme Robotics, Inc. (robot arm)"),
            staged(4, "Acme Robotics"),
            staged(5, "Zeta Labs and OpenAI"),
            staged(6, "Government of Peru"),
            staged(7, "U.S. Department of Commerce (BIS)"),
            staged(8, "Never Approved Co", approval="")]
    monkeypatch.setattr(publish, "read_staging", lambda service, sheet_id: {
        "advances": ("AI Advances", header, rows)})

    publish.build(dry_run=True)

    with open(verified / "ai-milestones.json", encoding="utf-8") as handle:
        published = {entry["name"]: entry["company"]
                     for entry in json.load(handle)
                     if entry.get("name", "").startswith("Test milestone")}
    assert published == {
        "Test milestone 1": "mistral", "Test milestone 2": "openai",
        "Test milestone 3": "acme-robotics",
        "Test milestone 4": "acme-robotics",
        "Test milestone 6": "peru", "Test milestone 7": "us"}

    before = load_company_registry(os.path.join(
        os.path.dirname(__file__), "..", "..", "src", "data",
        "company-registry.json"))
    after = load_company_registry(str(registry_path))
    assert after[:len(before)] == before
    added = after[len(before):]
    assert [(e["id"], e["name"], e["kind"]) for e in added] == [
        ("acme-robotics", "Acme Robotics", "company"),
        ("peru", "Peru", "jurisdiction")]
    assert all(e["added"].startswith("publish ") for e in added)
    with open(registry_path, encoding="utf-8") as handle:
        assert handle.read() == dump_company_registry(after)

    with open(tmp_path / "plan.json", encoding="utf-8") as handle:
        plan = json.load(handle)
    assert [e["id"] for e in plan["new_companies"]] == ["acme-robotics",
                                                        "peru"]
    held = [s for s in plan["stamps"] if s["company"] == "Zeta Labs and "
            "OpenAI"]
    assert len(held) == 1 and held[0]["status"].startswith("Needs Edit")
    log = capsys.readouterr().out
    assert "company id: mistral" in log
    assert "NEW company added to the reference file: acme-robotics" in log
    assert log.count("NEW company added") == 2


# ------------------------------------------------------------
# Repeat check across Layoffs, Planned and Jobs Never Created
# ------------------------------------------------------------
PLANNED_HEADER = ["Date Announced", "Company", "Jobs Announced/Planned",
                  "Jobs Already Cut", "Reason Given", "Source Link",
                  "Approval", "Archive Link", "Archive Status", "Category",
                  "Mode"]
NEVER_HEADER = ["Date", "Company", "Jobs Never Created", "Estimate Basis",
                "Context", "Mode", "Source Link", "Approval",
                "Archive Status", "Archive Link", "Future Estimate"]


def planned_cells(date, company, count, status=""):
    return [date, company, count, "", "Reason.",
            f"https://example.com/planned/{company}", "Approved", "", status,
            "company-wide", "software"]


def never_cells(date, company, count, status=""):
    return [date, company, count, "CEO-stated", "Context.", "software",
            f"https://example.com/never/{company}", "Approved", status, "",
            "no"]


def run_repeat_build(monkeypatch, tmp_path, planned=(), never=(),
                     drop_never=(), only=None):
    """Build on staged rows; returns ({(tab kind, company): stamp}, ids)."""
    verified = offline_build_env(monkeypatch, tmp_path)
    if drop_never:
        path = verified / "jobs-never-created.json"
        entries = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps(
            [e for e in entries if e["id"] not in drop_never], indent=2),
            encoding="utf-8")

    def fake_capture(url, png_path):
        with open(png_path, "wb") as handle:
            handle.write(b"png")
        return {"ok": True, "title": "T", "published": "",
                "paragraphs": [], "text": ""}
    monkeypatch.setattr(publish, "capture_source", fake_capture)
    monkeypatch.setattr(publish, "read_staging", lambda service, sheet_id: {
        "planned": ("Planned", PLANNED_HEADER, [PLANNED_HEADER, *planned]),
        "never": ("Never", NEVER_HEADER, [NEVER_HEADER, *never])})
    publish.build(dry_run=True, only=only)
    plan = json.loads((tmp_path / "plan.json").read_text(encoding="utf-8"))
    return ({(s["kind"], s["company"]): s["status"] for s in plan["stamps"]},
            [(p["kind"], p["company"]) for p in plan["published"]])


def test_repeat_staged_twice_holds_both(monkeypatch, tmp_path):
    # The two real cases of 2026-12-21, as they were staged.
    stamps, published = run_repeat_build(
        monkeypatch, tmp_path, drop_never=("never-004", "never-005"),
        planned=[planned_cells("2026-12-15", "ServiceNow", "about 9,500 "
                               "(headcount growth avoided)"),
                 planned_cells("2026-12-15", "Waste Management",
                               "1,200 (hard-to-fill roles)")],
        never=[never_cells("2026-12-15", "ServiceNow", "9,500"),
               never_cells("2026-12-16", "Waste Management", "1,200")])
    assert published == []
    assert len(stamps) == 4
    assert all(s.startswith("Possible repeat of staging row ")
               for s in stamps.values())
    assert "in Jobs Never Created" in stamps[("planned", "ServiceNow")]
    assert "in Planned" in stamps[("never", "Waste Management")]


def test_repeat_of_published_entry_is_held(monkeypatch, tmp_path):
    # 139 days from never-004, but the same number.
    stamps, _ = run_repeat_build(monkeypatch, tmp_path, planned=[
        planned_cells("2026-12-15", "Waste Management", "1,200")])
    note = stamps[("planned", "Waste Management")]
    assert note.startswith("Possible repeat of never-004 in Jobs Never")
    assert "Not a repeat" in note and len(note) <= 300
    # The note itself must not count as the owner's go-ahead.
    assert not publish.is_cleared_repeat(note)


def test_repeat_only_still_sees_other_rows(monkeypatch, tmp_path):
    stamps, published = run_repeat_build(
        monkeypatch, tmp_path, only="acme",
        planned=[planned_cells("2031-01-02", "Acme", "500")],
        never=[never_cells("2031-01-09", "Acme", "700"),
               never_cells("2031-01-09", "Other Co", "700")])
    assert published == []
    assert set(stamps) == {("planned", "Acme"), ("never", "Acme")}


def test_not_a_repeat_publishes_and_survives_another_hold(monkeypatch,
                                                          tmp_path):
    stamps, published = run_repeat_build(
        monkeypatch, tmp_path,
        planned=[planned_cells("2031-01-02", "Acme", "500", "not a repeat")],
        never=[never_cells("2031-01-09", "Acme", "700", "Not a repeat")])
    assert ("never", "Acme") in published
    # No model key offline, so the planned row is held for that reason;
    # the owner's words stay in front for the next run.
    note = stamps[("planned", "Acme")]
    assert note.startswith("Not a repeat; Retry next run")
    assert publish.is_cleared_repeat(note)


def test_unrelated_rows_are_not_held_as_repeats(monkeypatch, tmp_path):
    stamps, published = run_repeat_build(
        monkeypatch, tmp_path,
        planned=[planned_cells("2031-01-02", "Acme", "500")],
        never=[never_cells("2031-03-09", "Acme", "700"),
               never_cells("2031-01-03", "Other Co", "500")])
    assert len(published) == 2
    assert stamps[("planned", "Acme")].startswith("Retry next run")


def test_find_repeat_ignores_zero_and_same_category():
    entry = {"id": "plan-900", "company": "acme", "date": "2030-06-01",
             "jobsCut": 0}
    files = {"losses": ("", []), "planned": ("", [entry]), "never": ("", [])}
    parsed = {"date": "2031-01-02", "count": None}
    assert publish.find_repeat("losses", "acme", parsed, files, []) is None
    near = {"date": "2030-06-10", "count": 5}
    assert publish.find_repeat("losses", "acme", near, files,
                               [])["ref"] == "plan-900"
    assert publish.find_repeat("planned", "acme", near, files, []) is None
    assert publish.find_repeat("created", "acme", near, files, []) is None
