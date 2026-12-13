"""Entry point: read requests, plan each case, write ``output.csv``.

Usage::

    python code/main.py --limit 3
    python code/main.py --requests dataset/marketing_requests.csv --out output.csv

Failure policy: one bad request never stops the run. A row that fails validation
is counted and skipped; a case that fails while planning gets a conservative
fallback row (nothing funded, budget held back, explanation). Nothing from the
dataset is printed as an error message -- only field names and exception types.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Allow `python code/main.py` as well as `python -m code.main`.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent import config, evidence, output_writer, planner, retrieval, security  # noqa: E402
from agent.db import DatabaseSet  # noqa: E402


@dataclass
class RunSummary:
    requested: int = 0
    written: int = 0
    rejected: list[tuple[int, str]] = field(default_factory=list)
    fallbacks: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "requests_read": self.requested,
            "rows_written": self.written,
            "rows_rejected": len(self.rejected),
            "fallback_rows": self.fallbacks,
            "case_errors": len(self.errors),
            "rejected": [{"line": line, "reason": reason} for line, reason in self.rejected],
            "errors": [{"case_id": case_id, "type": kind} for case_id, kind in self.errors],
        }


def _cli_path(value: str | None, default: Path) -> Path:
    """Resolve a CLI path, allowing absolute paths only inside the repository."""
    if value is None:
        return default
    resolved = Path(value).expanduser().resolve()
    try:
        resolved.relative_to(config.ROOT)
    except ValueError:
        raise SystemExit(f"refusing to touch a path outside the repository: {resolved}") from None
    return resolved


def _safe_error(exc: BaseException) -> str:
    """Describe an exception for logs without dumping dataset content."""
    return type(exc).__name__


def _read_requests(path: Path, limit: int | None) -> list[dict[str, str]]:
    size = path.stat().st_size
    if size > config.MAX_CSV_BYTES:
        raise SystemExit(f"requests file is {size} bytes, limit is {config.MAX_CSV_BYTES}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        rows: list[dict[str, str]] = []
        for row in reader:
            rows.append({k: ("" if v is None else v) for k, v in row.items() if k is not None})
            if limit is not None and len(rows) >= limit:
                break
    return rows


_CASE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _filter_by_case(rows: list[dict[str, str]], case_ids: list[str] | None) -> list[dict[str, str]]:
    """Keep only the requested case IDs, preserving file order.

    Case IDs are matched as exact strings against the ``case_id`` column; they
    are never interpolated into SQL, so this is a filter, not a query.
    """
    if not case_ids:
        return rows
    wanted = set(case_ids)
    return [row for row in rows if str(row.get("case_id", "")).strip() in wanted]


def run(
    requests_path: Path,
    output_path: Path,
    trace_path: Path | None,
    *,
    limit: int | None = None,
    case_ids: list[str] | None = None,
) -> RunSummary:
    summary = RunSummary()
    requests = _filter_by_case(_read_requests(requests_path, limit), case_ids)
    summary.requested = len(requests)
    if case_ids and not requests:
        print("warning: no request row matched --case-id", file=sys.stderr)

    briefs = retrieval.BriefIndex()
    for problem in briefs.problems:
        print(f"brief warning: {problem}", file=sys.stderr)

    trace_handle = None
    if trace_path is not None:
        trace_path.parent.mkdir(parents=True, exist_ok=True)
        trace_handle = trace_path.open("w", encoding="utf-8", newline="\n")

    rows: list[dict[str, str]] = []
    try:
        with DatabaseSet() as databases:
            for line_number, raw in enumerate(requests, start=2):
                try:
                    case = security.validate_request_row(raw)
                except security.RequestRowError as exc:
                    # Field-level reason only; no row content is logged.
                    summary.rejected.append((line_number, str(exc)))
                    continue

                bundle = None
                try:
                    bundle = evidence.build_evidence(case, databases, briefs)
                    plan = planner.plan_case(case, bundle)
                    row = output_writer.build_row(case, plan)
                    problems = output_writer.validate_row(row, budget_usd=case.budget_usd)
                    if problems:
                        raise output_writer.OutputValidationError("; ".join(problems))
                    if not planner.PLANNER_IMPLEMENTED:
                        summary.fallbacks += 1
                except Exception as exc:  # noqa: BLE001 - per-case isolation is the point
                    summary.errors.append((case.case_id, _safe_error(exc)))
                    plan = planner.fallback_plan(
                        case, bundle, reason=f"planning error ({_safe_error(exc)})"
                    )
                    row = output_writer.build_row(case, plan)
                    summary.fallbacks += 1

                rows.append(row)
                summary.written += 1

                if trace_handle is not None:
                    trace_handle.write(
                        json.dumps(
                            {
                                "case_id": case.case_id,
                                "campaign_id": case.campaign_id,
                                "question_flags": list(case.flags),
                                "evidence": bundle.to_trace() if bundle else None,
                                "plan": {
                                    "allocations": len(plan.allocations),
                                    "unallocated_budget_usd": plan.unallocated_budget_usd,
                                    "decision_metrics": len(plan.decision_metrics),
                                    "comparisons": len(plan.comparisons),
                                    "planner_implemented": planner.PLANNER_IMPLEMENTED,
                                },
                            },
                            ensure_ascii=False,
                            separators=(",", ":"),
                        )
                        + "\n"
                    )
    finally:
        if trace_handle is not None:
            trace_handle.close()

    output_writer.write_rows(output_path, rows, strict=True)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate campaign allocation plans")
    parser.add_argument("--requests", default=None, help="requests CSV inside the repository")
    parser.add_argument("--out", default=None, help="output CSV inside the repository")
    parser.add_argument("--trace", default=None, help="JSONL trace path inside the repository")
    parser.add_argument(
        "--no-trace",
        action="store_true",
        help="do not write the per-case JSONL trace",
    )
    parser.add_argument("--limit", type=int, default=None, help="plan only the first N requests")
    parser.add_argument(
        "--case-id",
        action="append",
        metavar="ID",
        help="plan only this case id (repeatable); matches the case_id column exactly",
    )
    args = parser.parse_args(argv)

    if args.limit is not None:
        if args.limit < 1:
            parser.error("--limit must be at least 1")
        if args.limit > config.MAX_LIMIT_ARG:
            parser.error(f"--limit is capped at {config.MAX_LIMIT_ARG}")

    case_ids: list[str] | None = args.case_id
    if case_ids:
        for case_id in case_ids:
            if not _CASE_ID.match(case_id):
                parser.error(f"invalid --case-id value: {case_id!r}")

    requests_path = _cli_path(args.requests, config.REQUESTS_CSV)
    output_path = _cli_path(args.out, config.DEFAULT_OUTPUT_CSV)
    trace_path = None if args.no_trace else _cli_path(args.trace, config.DEFAULT_TRACE_PATH)

    summary = run(requests_path, output_path, trace_path, limit=args.limit, case_ids=case_ids)

    print(
        f"requests={summary.requested} written={summary.written} "
        f"rejected={len(summary.rejected)} fallback_rows={summary.fallbacks} "
        f"errors={len(summary.errors)}"
    )
    if summary.rejected:
        for line, reason in summary.rejected[:5]:
            print(f"  rejected line {line}: {reason}", file=sys.stderr)
    print(f"output: {output_path}")
    if trace_path is not None:
        print(f"trace:  {trace_path}")
    return 0 if summary.written else 1


if __name__ == "__main__":
    raise SystemExit(main())
