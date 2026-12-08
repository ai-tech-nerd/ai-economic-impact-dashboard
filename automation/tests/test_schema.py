"""Keeps automation/staging_schema.py in sync with the deploy-time list."""

import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from staging_schema import JOB_CATEGORIES, split_categories  # noqa: E402

MJS = os.path.join(os.path.dirname(__file__), "..", "..", "scripts",
                   "job-categories.mjs")


def test_job_categories_match_deploy_validator():
    with open(MJS, encoding="utf-8") as handle:
        text = handle.read()
    block = re.search(r"JOB_CATEGORIES\s*=\s*\[(.*?)\]", text, re.DOTALL)
    slugs = re.findall(r"'([a-z-]+)'", block.group(1))
    assert slugs == JOB_CATEGORIES


def test_split_categories():
    assert split_categories("Operations; legal , ") == ["operations", "legal"]
    assert split_categories(None) == []
