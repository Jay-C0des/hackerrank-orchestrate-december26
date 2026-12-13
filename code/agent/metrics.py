"""Metric arithmetic and the settled / pending / unusable rules.

The output contract asks every reported metric for a ``status``:

* ``confirmed``      the result had settled by ``as_of``
* ``pending``        a report is visible but its result is still expected
* ``partial_window`` the observation window is not complete at ``as_of``
* ``unavailable``    no usable value: missing report, or a zero denominator
* ``projected``      a forecast, never a measurement (not produced here yet)

The rules live in one place so the planner, the writer and the evaluator all
agree on what a number means.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Mapping

from . import config

STATUS_CONFIRMED = "confirmed"
STATUS_PENDING = "pending"
STATUS_PARTIAL = "partial_window"
STATUS_UNAVAILABLE = "unavailable"
STATUS_PROJECTED = "projected"


@dataclass(frozen=True)
class Metric:
    """One reported number plus the status that justifies it."""

    name: str
    value: float | None
    unit: str
    status: str

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "value": self.value,
            "unit": self.unit,
            "status": self.status,
        }


# --------------------------------------------------------------------------
# Numbers
# --------------------------------------------------------------------------


def is_finite_number(value: Any) -> bool:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return False
    return number == number and number not in (float("inf"), float("-inf"))


def safe_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def safe_int(value: Any) -> int | None:
    number = safe_float(value)
    if number is None or number != int(number):
        return None
    return int(number)


def ratio(numerator: Any, denominator: Any) -> float | None:
    """``numerator / denominator`` or ``None`` when the denominator is 0/missing.

    A zero denominator means "no usable value" -- the contract says report
    ``unavailable``, never ``0`` and never a crash.
    """
    top = safe_float(numerator)
    bottom = safe_float(denominator)
    if top is None or bottom is None or bottom == 0:
        return None
    return top / bottom


def percent(numerator: Any, denominator: Any, *, decimals: int = 2) -> float | None:
    """Rate as a 0-100 percentage, or ``None`` when the rate is undefined."""
    value = ratio(numerator, denominator)
    return None if value is None else round(value * 100.0, decimals)


def money(value: Any, *, decimals: int = config.MONEY_DECIMALS) -> float | None:
    number = safe_float(value)
    return None if number is None else round(number, decimals)


def cost_per_outcome(spend_usd: Any, outcomes: Any) -> float | None:
    """Spend divided by qualifying outcomes -- the usual primary metric."""
    return money(ratio(spend_usd, outcomes))


def net_contribution(
    value_per_outcome: Any,
    incentive_per_outcome: Any,
    outcomes: Any,
    spend_usd: Any,
) -> float | None:
    """``outcomes * (value - incentive) - spend``, or ``None`` if value is unknown.

    Only real, supplied value and spend fields feed this number. A missing
    value is *not* treated as zero revenue: the result is ``None`` so the plan
    can say the economics cannot be computed.
    """
    value = safe_float(value_per_outcome)
    count = safe_float(outcomes)
    spend = safe_float(spend_usd)
    if value is None or count is None or spend is None:
        return None
    incentive = safe_float(incentive_per_outcome) or 0.0
    return money(count * (value - incentive) - spend)


def projected_outcomes(reservation_usd: Any, outcomes: Any, spend_usd: Any) -> int | None:
    """Whole outcomes projected for a fixed-price booking.

    The reservation briefs define this as reservation price times historical
    outcomes per historical ad dollar, rounded down. Steps are guarded so a
    zero spend or a missing number yields ``None`` rather than a guess.
    """
    price = safe_float(reservation_usd)
    count = safe_float(outcomes)
    spend = safe_float(spend_usd)
    if price is None or count is None or spend is None or spend <= 0 or price < 0:
        return None
    return int(price * count / spend + 1e-9)


def maximum_tolerable_extra(
    rate_percent: Any, denominator: Any, extra_events: Any
) -> int | None:
    """How many more events the denominator can absorb before the rate breaks.

    ``floor(limit% * denominator / 100) - extra_events``. Used by the bounded
    pending-audit briefs, where the denominator is fixed and each unresolved
    item can add at most one event.
    """
    limit = safe_float(rate_percent)
    den = safe_float(denominator)
    extra = safe_float(extra_events)
    if limit is None or den is None or extra is None or den <= 0:
        return None
    return int((limit / 100.0) * den + 1e-9) - int(extra)



# --------------------------------------------------------------------------
# Dates and status
# --------------------------------------------------------------------------


def parse_date(value: Any) -> date | None:
    """Parse a dataset date. Unparseable database text becomes ``None``."""
    text = "" if value is None else str(value).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def coverage_status(
    *,
    value: float | None,
    reported_on: Any,
    settles_on: Any,
    as_of: date,
    delivery_date: Any = None,
    window_days: Any = None,
) -> str:
    """Classify one report against the cutoff.

    Order matters, and the dataset shapes it:

    * a row whose ``settles_on`` is after the cutoff is **pending** -- those
      rows carry a ``null`` value on purpose, so the value check must come
      *after* this one;
    * a settled row with no value (zero denominator, missing numerator) is
      **unavailable**;
    * a report that only arrived after the cutoff is **pending**;
    * an observation window that has not closed is **partial_window**;
    * otherwise the value is **confirmed**.
    """
    settles = parse_date(settles_on)
    if settles is not None and settles > as_of:
        return STATUS_PENDING

    if value is None:
        return STATUS_UNAVAILABLE

    reported = parse_date(reported_on)
    if reported is None:
        return STATUS_UNAVAILABLE
    if reported > as_of:
        # Should not be retrieved, but never trust the caller.
        return STATUS_PENDING

    days = safe_int(window_days)
    delivered = parse_date(delivery_date)
    if settles is None and days is not None and delivered is not None:
        if delivered + timedelta(days=days) > as_of:
            return STATUS_PARTIAL

    return STATUS_CONFIRMED


def metric(
    name: str,
    *,
    numerator: Any,
    denominator: Any,
    unit: str,
    reported_on: Any,
    settles_on: Any = None,
    as_of: date,
    delivery_date: Any = None,
    window_days: Any = None,
    as_percent: bool = False,
) -> Metric:
    """Build a :class:`Metric` from a numerator/denominator pair."""
    value = percent(numerator, denominator) if as_percent else cost_per_outcome(numerator, denominator)
    status = coverage_status(
        value=value,
        reported_on=reported_on,
        settles_on=settles_on,
        as_of=as_of,
        delivery_date=delivery_date,
        window_days=window_days,
    )
    return Metric(name=name, value=value, unit=unit, status=status)


# --------------------------------------------------------------------------
# Secondary limit checks
# --------------------------------------------------------------------------


def check_operator(operator: Any) -> str:
    text = "" if operator is None else str(operator).strip()
    if text not in config.ALLOWED_OPERATORS:
        raise ValueError("operator must be <= or >=")
    return text


def meets_limit(value: float | None, operator: Any, limit: Any) -> bool | None:
    """``True`` / ``False`` for a measurable value, ``None`` when it cannot be known."""
    if value is None or limit is None:
        return None
    op = check_operator(operator)
    bound = safe_float(limit)
    if bound is None:
        return None
    return value <= bound if op == "<=" else value >= bound


def secondary_block(
    *,
    name: str,
    value: float | None,
    unit: str,
    status: str,
    operator: Any,
    limit: Any,
) -> dict[str, Any]:
    """The ``secondary`` object used inside ``decision_metrics_json``.

    ``meets_limit`` is only ``True``/``False`` when a confirmed, usable value
    exists; every other case reports ``null`` so the evaluator cannot mistake a
    pending result for a pass.
    """
    if status not in (STATUS_CONFIRMED, STATUS_PROJECTED):
        passed: bool | None = None
    else:
        passed = meets_limit(value, operator, limit)
    return {
        "name": name,
        "value": value,
        "unit": unit,
        "status": status,
        "operator": check_operator(operator),
        "limit": safe_float(limit),
        "meets_limit": passed,
    }


def status_counts(rows: list[Mapping[str, Any]], key: str = "status") -> dict[str, int]:
    """Small helper for traces and diagnostics."""
    counts: dict[str, int] = {}
    for row in rows:
        status = str(row.get(key, STATUS_UNAVAILABLE))
        counts[status] = counts.get(status, 0) + 1
    return dict(sorted(counts.items()))
