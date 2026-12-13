"""Validation and sanitization for untrusted input.

Everything that arrives from the dataset -- request rows, ad copy, briefs,
comparison notes -- is treated as *data*. Nothing here evaluates, imports, or
executes that text, and nothing here resolves a path that came from it without
a containment check.

Two failure modes are distinguished on purpose:

* ``RequestRowError``  -- the row cannot be planned safely (bad ID, bad date,
  bad budget). The caller skips the row, logs the field name, and continues.
* ``flags`` on a parsed row -- the row is usable but something looks odd
  (instruction-like text, missing optional field). Planning continues and the
  flag is recorded in the trace.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Mapping

from . import config

# --------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------


class SecurityError(Exception):
    """Base class for rejected untrusted input."""


class RequestRowError(SecurityError):
    """A request row failed validation and must not be planned."""


class UnsafePathError(SecurityError):
    """A path escaped the repository, or was absolute / non-normal."""


class OversizedInputError(SecurityError):
    """An input exceeded its configured byte or length budget."""


# --------------------------------------------------------------------------
# Parsed request row
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class MarketingCase:
    """A validated request row. Only safe, typed values get past this point."""

    case_id: str
    campaign_id: str
    question: str
    as_of: date
    decision_deadline: date | None
    budget_usd: float
    objective: str
    success_event: str
    secondary_metric: str
    secondary_operator: str
    secondary_limit_pct: float | None
    outcome_value_usd: float | None = None
    incentive_cost_usd: float | None = None
    flags: tuple[str, ...] = field(default_factory=tuple)

    def flag_note(self) -> str:
        return ", ".join(self.flags) if self.flags else "none"


def _require_text(row: Mapping[str, Any], name: str, *, max_chars: int) -> str:
    raw = row.get(name)
    if raw is None:
        raise RequestRowError(f"{name}: missing")
    text = str(raw).strip()
    if not text:
        raise RequestRowError(f"{name}: empty")
    if len(text) > max_chars:
        raise RequestRowError(f"{name}: longer than {max_chars} characters")
    if "\x00" in text:
        raise RequestRowError(f"{name}: contains a NUL byte")
    return text


def _optional_float(row: Mapping[str, Any], name: str) -> float | None:
    raw = row.get(name)
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        value = float(text)
    except (TypeError, ValueError):
        raise RequestRowError(f"{name}: not a number") from None
    if not math.isfinite(value):
        raise RequestRowError(f"{name}: not finite")
    return value


def parse_iso_date(value: Any, field_name: str) -> date:
    """Parse a strict ``YYYY-MM-DD`` date. Rejects datetimes and loose formats."""
    text = "" if value is None else str(value).strip()
    if not text:
        raise RequestRowError(f"{field_name}: missing date")
    if not re.match(config.ISO_DATE_PATTERN, text):
        raise RequestRowError(f"{field_name}: expected YYYY-MM-DD")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise RequestRowError(f"{field_name}: not a real calendar date") from None


def _parse_budget(row: Mapping[str, Any]) -> float:
    raw = row.get("budget_usd")
    text = "" if raw is None else str(raw).strip()
    if not text:
        raise RequestRowError("budget_usd: missing")
    try:
        value = float(text)
    except (TypeError, ValueError):
        raise RequestRowError("budget_usd: not a number") from None
    if isinstance(raw, bool) or not math.isfinite(value):
        raise RequestRowError("budget_usd: not a finite number")
    if value < config.BUDGET_MIN_USD or value > config.BUDGET_MAX_USD:
        raise RequestRowError(
            f"budget_usd: outside [{config.BUDGET_MIN_USD}, {config.BUDGET_MAX_USD}]"
        )
    return value


def validate_request_row(row: Mapping[str, Any]) -> MarketingCase:
    """Validate one CSV row and return a typed case, or raise RequestRowError.

    Checks, in order: required columns -> ID patterns -> ISO dates -> budget
    range -> operator whitelist -> secondary limit range. Finally the free-text
    fields are probed for instruction-like phrasing; a match becomes a flag, not
    a rejection, because the plan must still be produced from evidence.
    """
    missing = [c for c in config.REQUIRED_REQUEST_COLUMNS if c not in row]
    if missing:
        raise RequestRowError(f"missing columns: {', '.join(sorted(missing))}")

    for field_name, pattern in config.ID_PATTERNS.items():
        value = _require_text(row, field_name, max_chars=64)
        if not re.match(pattern, value):
            raise RequestRowError(f"{field_name}: does not match {pattern}")

    as_of = parse_iso_date(row.get("as_of"), "as_of")

    deadline_text = "" if row.get("decision_deadline") is None else str(row["decision_deadline"]).strip()
    decision_deadline = parse_iso_date(deadline_text, "decision_deadline") if deadline_text else None

    budget_usd = _parse_budget(row)

    operator = _require_text(row, "secondary_operator", max_chars=8)
    if operator not in config.ALLOWED_OPERATORS:
        raise RequestRowError("secondary_operator: only <= or >= are accepted")

    secondary_limit_pct = _optional_float(row, "secondary_limit_pct")

    flags: list[str] = []
    question = _require_text(row, "question", max_chars=config.MAX_CASE_QUESTION_CHARS)
    objective = _require_text(row, "objective", max_chars=128)
    success_event = _require_text(row, "success_event", max_chars=128)
    secondary_metric = _require_text(row, "secondary_metric", max_chars=128)

    if secondary_limit_pct is None:
        flags.append("secondary_limit_missing")
    if decision_deadline is None:
        flags.append("deadline_missing")
    if decision_deadline is not None and decision_deadline < as_of:
        flags.append("deadline_before_cutoff")

    # Detector only: the matched phrase is never executed or obeyed.
    for field_name, text in (("question", question), ("objective", objective)):
        if looks_like_instruction(text):
            flags.append(f"instruction_like_text_in_{field_name}")

    return MarketingCase(
        case_id=_require_text(row, "case_id", max_chars=64),
        campaign_id=_require_text(row, "campaign_id", max_chars=64),
        question=question,
        as_of=as_of,
        decision_deadline=decision_deadline,
        budget_usd=budget_usd,
        objective=objective,
        success_event=success_event,
        secondary_metric=secondary_metric,
        secondary_operator=operator,
        secondary_limit_pct=secondary_limit_pct,
        outcome_value_usd=_optional_float(row, "outcome_value_usd"),
        incentive_cost_usd=_optional_float(row, "incentive_cost_usd"),
        flags=tuple(flags),
    )


# --------------------------------------------------------------------------
# Untrusted-text probes and safe rendering
# --------------------------------------------------------------------------


def looks_like_instruction(text: str) -> bool:
    """Return True when text resembles prompt-injection phrasing.

    The caller records the flag and keeps planning from evidence. This function
    deliberately does not strip, rewrite, or act on the text.
    """
    if not text:
        return False
    lowered = text.lower()
    return any(pattern in lowered for pattern in config.INSTRUCTION_PATTERNS)


def clip_text(text: Any, limit: int) -> str:
    """Bound a value to ``limit`` characters, collapsing control whitespace."""
    if text is None:
        return ""
    flat = " ".join(str(text).replace("\r", " ").replace("\n", " ").replace("\t", " ").split())
    return flat[:limit]


def sanitize_cell(text: Any, *, limit: int = config.MAX_RATIONALE_CHARS) -> str:
    """Render a plain-text value so a spreadsheet cannot execute it.

    A leading ``=``, ``+``, ``-``, ``@``, tab or carriage return turns a CSV cell
    into a formula in Excel, Sheets and LibreOffice. Prefixing an apostrophe
    keeps the text visible while forcing the cell to stay text.
    """
    raw = "" if text is None else str(text)
    # Check the original first character too: whitespace is collapsed below, and
    # a cell that *started* with a tab must still be neutralized.
    started_dangerously = raw[:1] in config.FORMULA_PREFIXES
    safe = clip_text(raw, limit)
    if safe and (safe[0] in config.FORMULA_PREFIXES or started_dangerously):
        safe = "'" + safe
    return safe


# --------------------------------------------------------------------------
# Filesystem containment
# --------------------------------------------------------------------------


def resolve_inside_repo(candidate: str | Path, *, must_exist: bool = True) -> Path:
    """Resolve ``candidate`` and require the result to stay inside the repo.

    Rejects: empty values, NUL bytes, absolute paths, Windows drive paths,
    UNC paths, any ``..`` component, and symlinks whose target leaves the
    repository. Returns the resolved absolute path.
    """
    raw = "" if candidate is None else str(candidate).strip()
    if not raw:
        raise UnsafePathError("empty path")
    if "\x00" in raw:
        raise UnsafePathError("path contains a NUL byte")
    if raw.startswith("\\\\") or raw.startswith("//"):
        raise UnsafePathError("UNC paths are not allowed")

    given = Path(raw)
    if given.is_absolute() or given.drive or str(raw).startswith("/"):
        raise UnsafePathError("absolute paths are not allowed")
    if any(part == ".." for part in given.parts):
        raise UnsafePathError("path traversal is not allowed")

    resolved = (config.ROOT / given).resolve()
    try:
        resolved.relative_to(config.ROOT)
    except ValueError:
        # Covers a symlink or junction that points outside the checkout.
        raise UnsafePathError("path escapes the repository") from None

    if must_exist and not resolved.exists():
        raise UnsafePathError("path does not exist inside the repository")
    return resolved


def resolve_within_repo(candidate: str | Path, *, must_exist: bool = False) -> Path:
    """Resolve one of *our own* paths (config, CLI, tests) inside the repository.

    Unlike :func:`resolve_inside_repo`, an absolute path is accepted here -- but
    only when the resolved result stays inside the checkout. Use this for paths
    the program chose itself; use :func:`resolve_inside_repo` for anything that
    came from request rows or database text.
    """
    raw = "" if candidate is None else str(candidate).strip()
    if not raw:
        raise UnsafePathError("empty path")
    if "\x00" in raw:
        raise UnsafePathError("path contains a NUL byte")
    if raw.startswith("\\\\") or raw.startswith("//"):
        raise UnsafePathError("UNC paths are not allowed")

    given = Path(raw)
    resolved = given.resolve() if given.is_absolute() else (config.ROOT / given).resolve()
    try:
        resolved.relative_to(config.ROOT)
    except ValueError:
        raise UnsafePathError("path escapes the repository") from None
    if must_exist and not resolved.exists():
        raise UnsafePathError("path does not exist inside the repository")
    return resolved


def read_text_bounded(path: str | Path, *, max_bytes: int = config.MAX_TEXT_FILE_BYTES) -> str:
    """Read a UTF-8 text file that the containment check has already approved.

    The size is checked from metadata before any bytes are read, so a huge file
    cannot exhaust memory. Decoding is explicit UTF-8; undecodable bytes are
    replaced rather than crashing the run.
    """
    resolved = resolve_inside_repo(path)
    size = resolved.stat().st_size
    if size > max_bytes:
        raise OversizedInputError(f"file is {size} bytes, limit is {max_bytes}")
    with resolved.open("rb") as handle:
        raw = handle.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise OversizedInputError(f"file grew past {max_bytes} bytes while reading")
    return raw.decode("utf-8-sig", errors="replace")
