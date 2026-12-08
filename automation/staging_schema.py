"""
staging_schema.py - Staging-sheet columns that drive the dashboard headline.

Shared by research.py (fills them), sheet_prep.py (creates the columns and
dropdowns) and publish.py (reads them). They sit AFTER the control
columns on each tab so existing column positions never move.

Owner decision 2026-12-08: values that change what the headline counts
(job category, robotics vs software, creation type, future estimate) must
be visible and editable in staging, never inferred at publish time.
"""

# Canonical job categories. Source of truth: scripts/job-categories.mjs
# (deploy fails on anything else); tests/test_schema.py keeps the two in sync.
JOB_CATEGORIES = [
    "operations",
    "administrative",
    "company-wide",
    "engineering-technology",
    "hr-recruiting",
    "sales-marketing",
    "customer-support",
    "finance-accounting",
    "product-design",
    "content-data",
    "management",
    "legal",
    "manufacturing-field",
]

MODE_VALUES = ["software", "robotics"]
CREATION_TYPE_VALUES = ["ai-adoption-roles", "support"]
YES_NO_VALUES = ["yes", "no"]
SIGNIFICANCE_VALUES = ["high", "medium", "low"]

# Extra columns per research category, in sheet order, with dropdown
# values. "strict": False lets Category hold several comma-separated
# values (an event can span categories; 35 existing events do).
EXTRA_COLUMNS = {
    "losses": [
        {"name": "Category", "values": JOB_CATEGORIES, "strict": False},
        {"name": "Mode", "values": MODE_VALUES, "strict": True},
    ],
    "planned": [
        {"name": "Category", "values": JOB_CATEGORIES, "strict": False},
        {"name": "Mode", "values": MODE_VALUES, "strict": True},
    ],
    "created": [
        {"name": "Creation Type", "values": CREATION_TYPE_VALUES,
         "strict": True},
    ],
    "never": [
        {"name": "Future Estimate", "values": YES_NO_VALUES, "strict": True},
    ],
    "advances": [],
}


def extra_column_names(category):
    """Header names of the extra columns for a research category."""
    return [column["name"] for column in EXTRA_COLUMNS.get(category, [])]


def split_categories(text):
    """Split a comma/semicolon-separated Category cell into clean slugs."""
    parts = [p.strip().lower() for p in str(text or "").replace(";", ",")
             .split(",")]
    return [p for p in parts if p]
