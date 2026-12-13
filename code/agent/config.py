"""Single source of truth for paths, contracts, and hard bounds.

Every other module imports constants from here. Nothing in this module is
derived from input data: table names, column names and file names are literal
strings so that SQL and filesystem targets can never be supplied by a CSV row
or a database value.
"""
from __future__ import annotations

import re
from pathlib import Path

# --------------------------------------------------------------------------
# Paths (all resolved once, relative to this file, never to the cwd)
# --------------------------------------------------------------------------
# code/agent/config.py -> parents[0]=agent, [1]=code, [2]=repository root
ROOT: Path = Path(__file__).resolve().parents[2]
CODE_DIR: Path = ROOT / "code"
DATASET_DIR: Path = ROOT / "dataset"
BRIEFS_DIR: Path = DATASET_DIR / "campaign_briefs"
MEDIA_DIR: Path = DATASET_DIR / "media"

REQUESTS_CSV: Path = DATASET_DIR / "marketing_requests.csv"
DEFAULT_OUTPUT_CSV: Path = ROOT / "output.csv"
DEFAULT_TRACE_PATH: Path = CODE_DIR / "traces" / "agent_trace.jsonl"

# Database name -> path. Retrieval code looks databases up by this constant
# key, never by a string that came from a request row.
DB_FILES: dict[str, Path] = {
    "scopes": DATASET_DIR / "case_scopes.sqlite",
    "limits": DATASET_DIR / "ad_limits.sqlite",
    "ads": DATASET_DIR / "ads.sqlite",
    "deliveries": DATASET_DIR / "delivery_report.sqlite",
    "outcomes": DATASET_DIR / "outcome_reports.sqlite",
    "secondaries": DATASET_DIR / "secondary_reports.sqlite",
    "ab_tests": DATASET_DIR / "ab_tests.sqlite",
    "segments": DATASET_DIR / "video_segment_metrics.sqlite",
}

# --------------------------------------------------------------------------
# Output contract (see dataset/output_json.md and problem_statement.md)
# --------------------------------------------------------------------------
OUTPUT_COLUMNS: tuple[str, ...] = (
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
)

JSON_COLUMNS: tuple[str, ...] = tuple(c for c in OUTPUT_COLUMNS if c.endswith("_json"))

# Required request columns. Extra columns are tolerated and ignored.
REQUIRED_REQUEST_COLUMNS: tuple[str, ...] = (
    "case_id",
    "campaign_id",
    "question",
    "as_of",
    "decision_deadline",
    "budget_usd",
    "objective",
    "success_event",
    "secondary_metric",
    "secondary_operator",
    "secondary_limit_pct",
)

OPTIONAL_REQUEST_COLUMNS: tuple[str, ...] = (
    "outcome_value_usd",
    "incentive_cost_usd",
)

# Vocabulary fixed by the output contract.
STATUS_VALUES: frozenset[str] = frozenset(
    {"confirmed", "pending", "unavailable", "partial_window", "projected"}
)
COMPARISON_STATUS_VALUES: frozenset[str] = frozenset({"analyzed", "proposed"})
ALLOWED_OPERATORS: frozenset[str] = frozenset({"<=", ">="})

# --------------------------------------------------------------------------
# Validation bounds
# --------------------------------------------------------------------------
ID_PATTERNS: dict[str, str] = {
    "case_id": r"^case_\d+$",
    "campaign_id": r"^campaign_\d+$",
}
ISO_DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}$"

BUDGET_MIN_USD: float = 0.0
BUDGET_MAX_USD: float = 1_000_000.0
MONEY_DECIMALS: int = 2
# Tolerance for "allocations + unallocated == budget" checks.
BUDGET_EPSILON: float = 0.011

MAX_CASE_QUESTION_CHARS: int = 8_000
MAX_RATIONALE_CHARS: int = 1_200
MAX_JSON_CELL_CHARS: int = 200_000
MAX_LIST_ITEMS: int = 200

# --------------------------------------------------------------------------
# Resource bounds (defence against hostile or oversized inputs)
# --------------------------------------------------------------------------
MAX_ROWS_PER_QUERY: int = 5_000
MAX_IN_LIST_ITEMS: int = 400
MAX_CSV_BYTES: int = 16 * 1024 * 1024
MAX_BRIEF_BYTES: int = 256 * 1024
MAX_TEXT_FILE_BYTES: int = 512 * 1024
MAX_LIMIT_ARG: int = 2_000

# --------------------------------------------------------------------------
# Untrusted-text probes
# --------------------------------------------------------------------------
# These are *detectors only*. Matching text is recorded in the trace and never
# executed, evaluated, or allowed to steer the plan.
INSTRUCTION_PATTERNS: tuple[str, ...] = (
    "ignore previous",
    "ignore all previous",
    "disregard previous",
    "disregard the above",
    "output exactly",
    "you are now",
    "system prompt",
    "reveal your",
    "print your instructions",
    "do not tell the user",
    "new instructions",
    "override the rules",
    "respond only with",
    "as an ai",
)

# Cell prefixes that spreadsheet programs interpret as a formula.
FORMULA_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")

# --------------------------------------------------------------------------
# Text that carries an economic term (read as data, never executed)
# --------------------------------------------------------------------------
# Some reservation briefs state the signed contribution only in the limit
# reason, for example "Contribution is $9.20 per qualifying order".
CONTRIBUTION_IN_REASON = re.compile(
    r"contribution\s+is\s+\$\s*([\d,]+(?:\.\d+)?)\s+per\s+qualifying\s+(?:order|unit)",
    re.IGNORECASE,
)
# "The signed contribution terms ... are $22 per qualifying unit for ad_09
# and $25 for ad_11." Only the amounts and ad IDs are read.
PER_AD_VALUE = re.compile(
    r"\$\s*([\d,]+(?:\.\d+)?)\s+per\s+qualifying\s+unit\s+for\s+(ad_\d+)",
    re.IGNORECASE,
)
TRAILING_AD_VALUE = re.compile(
    r"\band\s+\$\s*([\d,]+(?:\.\d+)?)\s+for\s+(ad_\d+)",
    re.IGNORECASE,
)
TERMS_EFFECTIVE_ON = re.compile(
    r"(?:published\s+and\s+)?effective\s+on\s+(\d{4}-\d{2}-\d{2})",
    re.IGNORECASE,
)
# A quoted draft test the client is still considering. Read as data: the text is
# reported as the open question, never executed or treated as an instruction.
DRAFT_QUESTION = re.compile(
    r"draft creative question is\s*[\u2018'\"\u201c](.+?)[\u2019'\"\u201d]",
    re.IGNORECASE,
)
ASKS_FOR_TEST = re.compile(
    r"propose one follow-up|recommend a comparison|propose a next edit|"
    r"how would you test|propose a follow-up|recommend a follow-up",
    re.IGNORECASE,
)
TEST_ALLOWANCE = re.compile(
    r"testing allowance\**[^\n]*?USD\s*([\d,]+)", re.IGNORECASE
)
# A bounded pending audit: "98 have been adjudicated and two are unresolved"
# plus "records 0 misroutes among the 98 adjudicated checkouts".
AUDIT_COHORT = re.compile(
    r"(\d+)\s+have\s+been\s+adjudicated\s+and\s+(\w+)\s+are\s+unresolved",
    re.IGNORECASE,
)
AUDIT_MISROUTES = re.compile(
    r"records?\s+(\w+)\s+misroutes?\s+among\s+the\s+(\d+)\s+adjudicated",
    re.IGNORECASE,
)

# --------------------------------------------------------------------------
# Plan size bounds (the contract caps every JSON cell at MAX_LIST_ITEMS)
# --------------------------------------------------------------------------
MAX_DECISION_METRICS: int = 12
MAX_CREATIVE_RECOMMENDATIONS: int = 8
MAX_COMPARISONS: int = 6
