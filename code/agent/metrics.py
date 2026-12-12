"""Settle-aware metric math.

A record only becomes evidence when it was both *reported* and *settled* by the
case's ``as_of`` date. Anything still inside its measurement window is returned
as pending instead of being folded into a ratio.
"""
from __future__ import annotations

SETTLED = "settled"
PENDING = "pending"
UNUSABLE = "unusable"


def outcome_state(report: dict, as_of: str) -> str:
    if report.get("reported_on") and report["reported_on"] > as_of:
        return UNUSABLE
    if report.get("settles_on") and report["settles_on"] > as_of:
        return PENDING
    if report.get("count") is None:
        return PENDING
    return SETTLED


def secondary_state(report: dict, as_of: str) -> str:
    if report.get("reported_on") and report["reported_on"] > as_of:
        return UNUSABLE
    if report.get("settles_on") and report["settles_on"] > as_of:
        return PENDING
    if report.get("numerator") is None:
        return PENDING
    if not report.get("denominator"):
        return UNUSABLE
    return SETTLED


def latest_settled(reports: list[dict], as_of: str) -> tuple[dict | None, bool]:
    """Latest settled report plus whether a newer one is still pending."""
    settled = [r for r in reports if outcome_state(r, as_of) == SETTLED]
    pending = any(outcome_state(r, as_of) == PENDING for r in reports)
    if not settled:
        return None, pending
    return max(settled, key=lambda r: r["reported_on"]), pending


def latest_settled_secondary(reports: list[dict], as_of: str) -> tuple[dict | None, bool]:
    settled = [r for r in reports if secondary_state(r, as_of) == SETTLED]
    pending = any(secondary_state(r, as_of) == PENDING for r in reports)
    if not settled:
        return None, pending
    return max(settled, key=lambda r: r["reported_on"]), pending


def rate_pct(numerator: int, denominator: int) -> float | None:
    if not denominator:
        return None
    return round(100.0 * numerator / denominator, 2)


def passes(*, value: float | None, operator: str, limit: float) -> bool | None:
    if value is None:
        return None
    if operator.strip() == "<=":
        return value <= limit
    if operator.strip() == ">=":
        return value >= limit
    return None
