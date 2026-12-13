"""Independent checker for ``output.csv``.

This module deliberately imports nothing from ``agent``. It re-implements the
contract checks from ``dataset/output_json.md`` and the problem statement so a
bug in the writer cannot hide itself, and it audits the evidence references
against the databases:

* structure  -- header, case coverage, JSON arrays of objects, required keys
* arithmetic -- allocations + unallocated == the request budget
* statuses   -- only the published vocabulary, and no ``meets_limit`` pass on
                a value that is not confirmed
* evidence   -- every cited record exists and was available by ``as_of``

Usage::

    python code/evaluation/main.py
    python code/evaluation/main.py --output output.csv --limit 3
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / "dataset"
DEFAULT_OUTPUT = ROOT / "output.csv"
DEFAULT_REQUESTS = DATASET / "marketing_requests.csv"

COLUMNS = [
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]
JSON_COLUMNS = [c for c in COLUMNS if c.endswith("_json")]
STATUSES = {"confirmed", "pending", "unavailable", "partial_window", "projected"}
EPSILON = 0.011
_CEVAL_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
KNOWN_ID = re.compile(
    r"^(case|scope|ad|delivery|campaign)_\d+$"
    r"|^(outcome-report|secondary-report|ad-limit|ab-test|video-segment)_\d+$"
    r"|^security$"
)


@dataclass
class Verdict:
    case_id: str
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        if self.problems:
            return "FAIL"
        if self.warnings:
            return "WARN"
        return "PASS"


# --------------------------------------------------------------------------
# Read-only data access (independent of agent/db.py on purpose)
# --------------------------------------------------------------------------


def _query(database: str, sql: str) -> list[tuple]:
    path = DATASET / database
    if not path.exists():
        return []
    uri = "file:" + quote(str(path).replace("\\", "/"), safe="/:") + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        connection.execute("PRAGMA query_only = ON")
        return list(connection.execute(sql))
    finally:
        connection.close()


def evidence_availability() -> dict[str, str | None]:
    """Map every citable record ID to the date it became available."""
    available: dict[str, str | None] = {}

    def add(database: str, id_column: str, date_column: str) -> None:
        # IDs already carry their prefix (delivery_01, outcome-report_07, ...).
        table = database[:-len(".sqlite")]
        for record_id, reported in _query(database, f"SELECT {id_column}, {date_column} FROM {table}"):
            available[str(record_id)] = reported

    add("delivery_report.sqlite", "delivery_id", "delivery_date")
    add("outcome_reports.sqlite", "report_id", "reported_on")
    add("secondary_reports.sqlite", "report_id", "reported_on")
    add("ad_limits.sqlite", "limit_id", "effective_on")
    add("ab_tests.sqlite", "comparison_id", "reported_on")
    add("video_segment_metrics.sqlite", "segment_report_id", "reported_on")
    for (scope_id,) in _query("case_scopes.sqlite", "SELECT scope_id FROM case_scopes"):
        available[str(scope_id)] = None
    for (ad_id,) in _query("ads.sqlite", "SELECT ad_id FROM ads"):
        available[str(ad_id)] = None
    return available


# --------------------------------------------------------------------------
# Row checks
# --------------------------------------------------------------------------


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value


def check_row(
    row: dict[str, str],
    budget: float | None,
    as_of: str | None,
    available: dict[str, str | None],
    verdict: Verdict,
) -> None:
    parsed: dict[str, list[dict[str, Any]]] = {}
    for column in JSON_COLUMNS:
        raw = row.get(column, "")
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            verdict.problems.append(f"{column}: not valid JSON")
            continue
        if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
            verdict.problems.append(f"{column}: must be an array of objects")
            continue
        if "\n" in raw or "\r" in raw:
            verdict.problems.append(f"{column}: not single-line")
        parsed[column] = value

    allocated = 0.0
    for index, item in enumerate(parsed.get("allocations_json", [])):
        where = f"allocations[{index}]"
        if not isinstance(item.get("ad_variant_id"), str) or not re.match(r"^ad_\d+$", str(item.get("ad_variant_id"))):
            verdict.problems.append(f"{where}: bad ad_variant_id")
        scope = item.get("scope")
        if not isinstance(scope, dict) or not isinstance(scope.get("scope_id"), str):
            verdict.problems.append(f"{where}: bad scope")
        amount = item.get("allocation_usd")
        if not _is_number(amount):
            verdict.problems.append(f"{where}: allocation_usd must be a number")
        elif amount < 0:
            verdict.problems.append(f"{where}: negative allocation")
        else:
            allocated += float(amount)

    unallocated_raw = row.get("unallocated_budget_usd", "")
    try:
        unallocated = float(unallocated_raw)
    except ValueError:
        verdict.problems.append("unallocated_budget_usd: not a number")
        unallocated = None
    if unallocated is not None and unallocated < 0:
        verdict.problems.append("unallocated_budget_usd: negative")
    if budget is not None and unallocated is not None:
        if abs(allocated + unallocated - budget) > EPSILON:
            verdict.problems.append(
                f"budget: {allocated:.2f} allocated + {unallocated:.2f} unallocated != {budget:.2f}"
            )
    if not parsed.get("allocations_json"):
        verdict.warnings.append("no funded placement (budget held back)")

    for index, item in enumerate(parsed.get("decision_metrics_json", [])):
        where = f"metrics[{index}]"
        for side in ("primary", "secondary"):
            block = item.get(side)
            if not isinstance(block, dict):
                verdict.problems.append(f"{where}.{side}: missing")
                continue
            if block.get("status") not in STATUSES:
                verdict.problems.append(f"{where}.{side}: bad status {block.get('status')!r}")
            if block.get("value") is not None and not _is_number(block.get("value")):
                verdict.problems.append(f"{where}.{side}: value must be a number or null")
        secondary = item.get("secondary")
        if isinstance(secondary, dict):
            if secondary.get("operator") not in ("<=", ">="):
                verdict.problems.append(f"{where}.secondary: operator must be <= or >=")
            if not _is_number(secondary.get("limit")):
                verdict.problems.append(f"{where}.secondary: limit must be a number")
            passed = secondary.get("meets_limit")
            if passed is not None and not isinstance(passed, bool):
                verdict.problems.append(f"{where}.secondary: meets_limit must be true/false/null")
            if passed is not None and secondary.get("status") not in ("confirmed", "projected"):
                verdict.problems.append(
                    f"{where}.secondary: meets_limit claimed on a {secondary.get('status')!r} value"
                )

    for index, item in enumerate(parsed.get("comparisons_json", [])):
        where = f"comparisons[{index}]"
        status = item.get("status")
        if status not in ("analyzed", "proposed"):
            verdict.problems.append(f"{where}: status must be analyzed or proposed")
        for key in ("arms", "varied", "held_fixed"):
            value = item.get(key)
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                verdict.problems.append(f"{where}.{key}: must be a list of strings")
        if status == "analyzed" and not isinstance(item.get("comparison_id"), str):
            verdict.problems.append(f"{where}: analyzed needs comparison_id")
        if status == "proposed":
            if item.get("comparison_id") is not None:
                verdict.problems.append(f"{where}: proposed uses comparison_id null")
            if not item.get("decision_rule"):
                verdict.problems.append(f"{where}: proposed needs decision_rule")

    for index, item in enumerate(parsed.get("creative_recommendations_json", [])):
        where = f"creative[{index}]"
        ad_id = item.get("ad_variant_id")
        if ad_id is not None and not re.match(r"^ad_\d+$", str(ad_id)):
            verdict.problems.append(f"{where}: ad_variant_id must be ad_N or null")
        if not item.get("element") or not item.get("proposed_change"):
            verdict.problems.append(f"{where}: element and proposed_change required")

    refs = parsed.get("evidence_refs_json", [])
    if not refs:
        verdict.warnings.append("no evidence references")
    for index, item in enumerate(refs):
        where = f"refs[{index}]"
        source_id = str(item.get("source_id", ""))
        if not source_id:
            verdict.problems.append(f"{where}: missing source_id")
            continue
        if not item.get("detail"):
            verdict.problems.append(f"{where}: missing detail")
        if not KNOWN_ID.match(source_id):
            verdict.warnings.append(f"{where}: unknown source_id {source_id!r}")
            continue
        if source_id.startswith("case_") or source_id.startswith("campaign_"):
            continue
        if source_id.startswith("ad_"):
            if source_id not in available:
                verdict.warnings.append(f"{where}: ad not in catalog")
            continue
        if source_id not in available:
            verdict.problems.append(f"{where}: cited record {source_id} does not exist")
            continue
        available_on = available[source_id]
        if as_of and available_on and str(available_on) > as_of:
            verdict.problems.append(
                f"{where}: {source_id} became available {available_on}, after as_of {as_of}"
            )

    rationale = row.get("rationale", "")
    if not rationale.strip():
        verdict.problems.append("rationale: empty")
    if len(rationale) > 1200:
        verdict.problems.append("rationale: longer than 1200 characters")


# --------------------------------------------------------------------------
# Driver
# --------------------------------------------------------------------------


def load_requests(path: Path, limit: int | None) -> dict[str, dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if limit is not None:
        rows = rows[:limit]
    return {row.get("case_id", ""): row for row in rows}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Independent checker for output.csv")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--requests", default=str(DEFAULT_REQUESTS))
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--quiet", action="store_true", help="only print the summary")
    parser.add_argument(
        "--case-id",
        action="append",
        default=None,
        help="evaluate only this case id (repeatable); matches case_XX format or numeric alias",
    ),
    args = parser.parse_args(argv)

    output_path = Path(args.output).resolve()
    if not output_path.exists():
        print(f"output not found: {output_path}", file=sys.stderr)
        return 2

    requests = load_requests(Path(args.requests).resolve(), args.limit)

    # Filter by --case-id if provided (same semantics as main.py CLI)
    if args.case_id:
        # Build set of wanted case_ids (exact + numeric alias targets)
        wanted_ids: set[str] = set()
        numeric_to_full: dict[str, str] = {}
        for cid in args.case_id:
            wanted_ids.add(cid)  # exact form, e.g. case_642
            m = re.search(r"(\d+)$", cid)
            if m:
                num = m.group(1)
                candidate = f"case_{num}"
                numeric_to_full[cid] = candidate
                wanted_ids.add(candidate)  # alias form, e.g. 642 -> case_642
        # Filter the requests dict: keep only entries whose case_id is in wanted_ids
        requests = {k: v for k, v in requests.items() if k in wanted_ids}
        # Filter the output CSV rows to only the requested cases
        # (read the CSV again and keep only matching rows)
        
        requests_path = Path(args.requests).resolve()
        with requests_path.open("r", encoding="utf-8-sig", newline="") as handle:
            all_rows = list(csv.DictReader(handle))
        rows = [r for r in all_rows if (r.get("case_id") or "").strip() in wanted_ids]
    available = evidence_availability()

    with output_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        header = reader.fieldnames or []
        rows = list(reader)

    # Filter by --case-id if provided (same semantics as main.py CLI)
    if args.case_id:
        # Build set of wanted case_ids (exact + numeric alias targets)
        wanted_ids: set[str] = set()
        numeric_to_full: dict[str, str] = {}
        for cid in args.case_id:
            wanted_ids.add(cid)  # exact form, e.g. case_642
            m = re.search(r"(\d+)$", cid)
            if m:
                num = m.group(1)
                candidate = f"case_{num}"
                numeric_to_full[cid] = candidate
                wanted_ids.add(candidate)  # alias form, e.g. 642 -> case_642
        # Filter rows to only the requested cases
        rows = [r for r in rows if (r.get("case_id") or "").strip() in wanted_ids]

    fatal: list[str] = []
    if [h.strip() for h in header] != COLUMNS:
        fatal.append(f"header mismatch: {header}")
    raw_bytes = output_path.read_bytes()
    if b"\r\n" in raw_bytes:
        fatal.append("file contains CRLF; contract asks for LF")

    seen: list[str] = []
    verdicts: list[Verdict] = []
    for row in rows:
        case_id = (row.get("case_id") or "").strip()
        verdict = Verdict(case_id)
        seen.append(case_id)
        if not _CEVAL_ID.match(case_id):
            verdict.problems.append("case_id: does not match ^case_\\d+$")
        request = requests.get(case_id)
        if request is None:
            verdict.warnings.append("case_id not in the checked request slice")
            budget = None
            as_of = None
        else:
            try:
                budget = float(request.get("budget_usd", ""))
            except ValueError:
                budget = None
            as_of = (request.get("as_of") or "").strip() or None
        check_row(row, budget, as_of, available, verdict)
        verdicts.append(verdict)

    missing = sorted(set(requests) - set(seen))
    extra = sorted(set(seen) - set(requests))
    if missing:
        fatal.append(f"missing case_ids: {missing[:5]}{' ...' if len(missing) > 5 else ''}")
    if extra:
        fatal.append(f"unexpected case_ids: {extra[:5]}{' ...' if len(extra) > 5 else ''}")
    duplicates = sorted({c for c in seen if seen.count(c) > 1})
    if duplicates:
        fatal.append(f"duplicate case_ids: {duplicates[:5]}")

    counts = {"PASS": 0, "WARN": 0, "FAIL": 0}
    for verdict in verdicts:
        counts[verdict.status] = counts.get(verdict.status, 0) + 1
        if not args.quiet:
            detail = "; ".join(verdict.problems or verdict.warnings) or "ok"
            print(f"{verdict.status:4} {verdict.case_id or '(missing id)'}  {detail}")

    print()
    print(
        f"checked {len(verdicts)} rows | PASS {counts['PASS']} WARN {counts['WARN']} "
        f"FAIL {counts['FAIL']} | fatal {len(fatal)}"
    )
    for problem in fatal:
        print(f"FATAL {problem}")
    return 1 if (fatal or counts["FAIL"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
