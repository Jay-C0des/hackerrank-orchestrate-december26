"""Build, validate and write one ``output.csv`` row.

The writer is the last line of defence before bytes reach disk:

* JSON cells are produced only by :func:`json.dumps` -- compact, single line,
  UTF-8 -- never by string formatting.
* Plain-text cells are neutralized against CSV formula injection.
* Every row is checked against ``dataset/output_json.md`` before it is written.
* Files are written UTF-8 with LF endings, ``QUOTE_MINIMAL``, and only inside
  the repository.
"""
from __future__ import annotations

import csv
import json
import os
import re
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from . import config, security
from .planner import Plan

# Required keys per JSON column, taken from the published field guide.
REQUIRED_KEYS: dict[str, tuple[str, ...]] = {
    "allocations_json": ("ad_variant_id", "scope", "allocation_usd"),
    "decision_metrics_json": ("ad_variant_id", "scope", "primary", "secondary"),
    "creative_recommendations_json": ("element", "proposed_change"),
    "comparisons_json": ("status", "arms", "varied", "held_fixed"),
    "evidence_refs_json": ("source_id", "detail"),
}


class OutputValidationError(ValueError):
    """A row does not satisfy the published output contract."""


# --------------------------------------------------------------------------
# JSON cells
# --------------------------------------------------------------------------


def json_cell(items: Sequence[Mapping[str, Any]], column: str) -> str:
    """Serialize one ``*_json`` column. Raises if the shape is wrong."""
    if column not in config.JSON_COLUMNS:
        raise OutputValidationError(f"{column}: not a JSON column")
    if not isinstance(items, (list, tuple)):
        raise OutputValidationError(f"{column}: expected a list of objects")
    if len(items) > config.MAX_LIST_ITEMS:
        raise OutputValidationError(f"{column}: more than {config.MAX_LIST_ITEMS} entries")
    for item in items:
        if not isinstance(item, Mapping):
            raise OutputValidationError(f"{column}: every entry must be an object")
    # separators keep the cell compact; ensure_ascii=False keeps copy readable.
    # json.dumps never emits a raw newline without indent=, so the cell stays
    # on one CSV line.
    text = json.dumps(list(items), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if "\n" in text or "\r" in text:
        raise OutputValidationError(f"{column}: serialized value is not single-line")
    if len(text) > config.MAX_JSON_CELL_CHARS:
        raise OutputValidationError(f"{column}: larger than {config.MAX_JSON_CELL_CHARS} characters")
    return text


def _plain(value: Any, *, limit: int) -> str:
    return security.sanitize_cell(value, limit=limit)


# --------------------------------------------------------------------------
# Row construction
# --------------------------------------------------------------------------


def build_row(case: security.MarketingCase, plan: Plan) -> dict[str, str]:
    """Render a :class:`~agent.planner.Plan` into the eight CSV columns."""
    unallocated = round(float(plan.unallocated_budget_usd), config.MONEY_DECIMALS)
    if unallocated < 0:
        unallocated = 0.0
    if unallocated > case.budget_usd + config.BUDGET_EPSILON:
        # Never claim to have held back more than the budget.
        unallocated = round(float(case.budget_usd), config.MONEY_DECIMALS)

    return {
        "case_id": _plain(case.case_id, limit=64),
        "allocations_json": json_cell([a.to_json() for a in plan.allocations], "allocations_json"),
        "unallocated_budget_usd": f"{unallocated:.2f}",
        "decision_metrics_json": json_cell(plan.decision_metrics, "decision_metrics_json"),
        "creative_recommendations_json": json_cell(
            plan.creative_recommendations, "creative_recommendations_json"
        ),
        "comparisons_json": json_cell(plan.comparisons, "comparisons_json"),
        "evidence_refs_json": json_cell(plan.evidence_refs, "evidence_refs_json"),
        "rationale": _plain(plan.rationale, limit=config.MAX_RATIONALE_CHARS),
    }


# --------------------------------------------------------------------------
# Contract validation
# --------------------------------------------------------------------------


def _require_number(value: Any, where: str, problems: list[str]) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        problems.append(f"{where}: expected a number")
        return None
    if value != value or value in (float("inf"), float("-inf")):
        problems.append(f"{where}: not finite")
        return None
    return float(value)


def _check_status(value: Any, where: str, problems: list[str]) -> None:
    if value not in config.STATUS_VALUES:
        problems.append(f"{where}: status {value!r} not in {sorted(config.STATUS_VALUES)}")


def _validate_allocations(items: list[Any], problems: list[str]) -> float:
    total = 0.0
    for index, item in enumerate(items):
        where = f"allocations_json[{index}]"
        if not isinstance(item, dict):
            problems.append(f"{where}: not an object")
            continue
        ad_id = item.get("ad_variant_id")
        if not isinstance(ad_id, str) or not re.match(r"^ad_\d+$", ad_id):
            problems.append(f"{where}: bad ad_variant_id")
        scope = item.get("scope")
        if not isinstance(scope, dict) or not isinstance(scope.get("scope_id"), str):
            problems.append(f"{where}: scope must be {{'scope_id': 'scope_N'}}")
        amount = _require_number(item.get("allocation_usd"), f"{where}.allocation_usd", problems)
        if amount is not None:
            if amount < 0:
                problems.append(f"{where}: negative allocation")
            total += amount
    return total


def _validate_decision_metrics(items: list[Any], problems: list[str]) -> None:
    for index, item in enumerate(items):
        where = f"decision_metrics_json[{index}]"
        if not isinstance(item, dict):
            problems.append(f"{where}: not an object")
            continue
        for side in ("primary", "secondary"):
            block = item.get(side)
            if not isinstance(block, dict):
                problems.append(f"{where}.{side}: missing object")
                continue
            if not isinstance(block.get("name"), str) or not block.get("name"):
                problems.append(f"{where}.{side}: missing name")
            if not isinstance(block.get("unit"), str) or not block.get("unit"):
                problems.append(f"{where}.{side}: missing unit")
            _check_status(block.get("status"), f"{where}.{side}", problems)
            value = block.get("value")
            if value is not None:
                _require_number(value, f"{where}.{side}.value", problems)
        secondary = item.get("secondary")
        if isinstance(secondary, dict):
            operator = secondary.get("operator")
            if operator not in config.ALLOWED_OPERATORS:
                problems.append(f"{where}.secondary: operator must be <= or >=")
            _require_number(secondary.get("limit"), f"{where}.secondary.limit", problems)
            passed = secondary.get("meets_limit")
            if passed is not None and not isinstance(passed, bool):
                problems.append(f"{where}.secondary: meets_limit must be true/false/null")
            if secondary.get("value") is None and passed is not None:
                problems.append(f"{where}.secondary: meets_limit must be null when value is null")
            if secondary.get("status") not in ("confirmed", "projected") and passed is not None:
                problems.append(
                    f"{where}.secondary: meets_limit must be null unless the value is confirmed"
                )


def _validate_comparisons(items: list[Any], problems: list[str]) -> None:
    for index, item in enumerate(items):
        where = f"comparisons_json[{index}]"
        if not isinstance(item, dict):
            problems.append(f"{where}: not an object")
            continue
        status = item.get("status")
        if status not in config.COMPARISON_STATUS_VALUES:
            problems.append(f"{where}: status must be analyzed or proposed")
        for key in ("arms", "varied", "held_fixed"):
            value = item.get(key)
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                problems.append(f"{where}.{key}: must be a list of strings")
        if status == "analyzed":
            if not isinstance(item.get("comparison_id"), str):
                problems.append(f"{where}: analyzed tests need a comparison_id")
            if not isinstance(item.get("finding"), str) or not item.get("finding"):
                problems.append(f"{where}: analyzed tests need a finding")
        if status == "proposed":
            if item.get("comparison_id") is not None:
                problems.append(f"{where}: proposed tests use comparison_id null")
            if not isinstance(item.get("decision_rule"), str) or not item.get("decision_rule"):
                problems.append(f"{where}: proposed tests need a decision_rule")


def _validate_creative(items: list[Any], problems: list[str]) -> None:
    for index, item in enumerate(items):
        where = f"creative_recommendations_json[{index}]"
        if not isinstance(item, dict):
            problems.append(f"{where}: not an object")
            continue
        ad_id = item.get("ad_variant_id")
        if ad_id is not None and (not isinstance(ad_id, str) or not re.match(r"^ad_\d+$", ad_id)):
            problems.append(f"{where}: ad_variant_id must be ad_N or null")
        for key in ("element", "proposed_change"):
            if not isinstance(item.get(key), str) or not item.get(key):
                problems.append(f"{where}.{key}: required text")
        reference = item.get("reference")
        if reference is not None and not isinstance(reference, str):
            problems.append(f"{where}.reference: must be text when present")


def _validate_refs(items: list[Any], problems: list[str]) -> None:
    for index, item in enumerate(items):
        where = f"evidence_refs_json[{index}]"
        if not isinstance(item, dict):
            problems.append(f"{where}: not an object")
            continue
        if not isinstance(item.get("source_id"), str) or not item.get("source_id"):
            problems.append(f"{where}: missing source_id")
        if not isinstance(item.get("detail"), str) or not item.get("detail"):
            problems.append(f"{where}: missing detail")


def validate_row(row: Mapping[str, str], *, budget_usd: float | None = None) -> list[str]:
    """Return a list of contract problems; empty means the row is valid."""
    problems: list[str] = []

    if tuple(row.keys()) != config.OUTPUT_COLUMNS:
        problems.append(f"columns: expected {list(config.OUTPUT_COLUMNS)}")

    case_id = str(row.get("case_id", ""))
    if not re.match(config.ID_PATTERNS["case_id"], case_id):
        problems.append("case_id: does not match ^case_\\d+$")

    parsed: dict[str, list[Any]] = {}
    for column in config.JSON_COLUMNS:
        raw = row.get(column, "")
        if not isinstance(raw, str):
            problems.append(f"{column}: must be a string")
            continue
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            problems.append(f"{column}: not valid JSON")
            continue
        if not isinstance(value, list):
            problems.append(f"{column}: must be a JSON array")
            continue
        if not all(isinstance(item, dict) for item in value):
            problems.append(f"{column}: every entry must be an object")
            continue
        missing = [k for k in REQUIRED_KEYS.get(column, ()) if any(k not in item for item in value)]
        if missing:
            problems.append(f"{column}: missing keys {missing}")
        parsed[column] = value

    allocated = 0.0
    if "allocations_json" in parsed:
        allocated = _validate_allocations(parsed["allocations_json"], problems)
    if "decision_metrics_json" in parsed:
        _validate_decision_metrics(parsed["decision_metrics_json"], problems)
    if "comparisons_json" in parsed:
        _validate_comparisons(parsed["comparisons_json"], problems)
    if "creative_recommendations_json" in parsed:
        _validate_creative(parsed["creative_recommendations_json"], problems)
    if "evidence_refs_json" in parsed:
        _validate_refs(parsed["evidence_refs_json"], problems)

    unallocated_raw = str(row.get("unallocated_budget_usd", ""))
    try:
        unallocated = float(unallocated_raw)
    except ValueError:
        problems.append("unallocated_budget_usd: not a number")
        unallocated = None
    if unallocated is not None and unallocated < 0:
        problems.append("unallocated_budget_usd: negative")

    if budget_usd is not None and unallocated is not None:
        if abs(allocated + unallocated - float(budget_usd)) > config.BUDGET_EPSILON:
            problems.append(
                f"budget: allocations {allocated:.2f} + unallocated {unallocated:.2f} "
                f"!= budget {float(budget_usd):.2f}"
            )

    rationale = str(row.get("rationale", ""))
    if not rationale:
        problems.append("rationale: empty")
    if len(rationale) > config.MAX_RATIONALE_CHARS:
        problems.append("rationale: too long")

    return problems


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------


def open_output(path: str | Path):
    """Resolve the output path inside the repo and open it for UTF-8/LF writing."""
    resolved = security.resolve_within_repo(path, must_exist=False)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return resolved


def write_rows(
    path: str | Path,
    rows: Iterable[Mapping[str, str]],
    *,
    strict: bool = True,
) -> int:
    """Write rows to ``path`` atomically. Returns the number of data rows."""
    target = open_output(path)
    temporary = target.with_name(target.name + ".partial")
    written = 0
    with temporary.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=list(config.OUTPUT_COLUMNS),
            quoting=csv.QUOTE_MINIMAL,
            lineterminator="\n",
            extrasaction="ignore",
        )
        writer.writeheader()
        for row in rows:
            if strict:
                problems = validate_row(row)
                if problems:
                    raise OutputValidationError("; ".join(problems))
            writer.writerow({column: row.get(column, "") for column in config.OUTPUT_COLUMNS})
            written += 1
    os.replace(temporary, target)
    return written


def read_header(path: str | Path) -> list[str]:
    resolved = security.resolve_within_repo(path, must_exist=True)
    if resolved.stat().st_size > config.MAX_CSV_BYTES:
        raise OutputValidationError("file is larger than the configured CSV limit")
    with resolved.open("r", encoding="utf-8-sig", newline="") as handle:
        return next(csv.reader(handle), [])
