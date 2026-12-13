"""Build the per-case evidence bundle.

This is the boundary between "what the data says" and "what we recommend".
The bundle holds retrieved records plus derived ad/scope candidates, each with
its spend, settled qualifying outcomes, cost per outcome and secondary-metric
status. It contains no allocation decisions -- ranking, caps and budget splits
belong in ``planner.py``.

Untrusted text is carried through untouched but never inspected for meaning.
Instruction-like phrasing is *detected* and recorded as a flag.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import config, metrics, retrieval, security


@dataclass
class Candidate:
    """One ad in one scope, with the numbers a planner would rank on."""

    ad_id: str
    scope_id: str
    eligible: bool
    cap_usd: float | None
    spend_usd: float
    impressions: int
    clicks: int
    settled_outcomes: float
    pending_outcomes: float
    primary_value: float | None
    primary_status: str
    secondary_value: float | None
    secondary_status: str
    secondary_meets_limit: bool | None
    delivery_ids: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)

    def to_trace(self) -> dict[str, Any]:
        return {
            "ad_id": self.ad_id,
            "scope_id": self.scope_id,
            "eligible": self.eligible,
            "cap_usd": self.cap_usd,
            "spend_usd": self.spend_usd,
            "impressions": self.impressions,
            "clicks": self.clicks,
            "settled_outcomes": self.settled_outcomes,
            "pending_outcomes": self.pending_outcomes,
            "primary_value": self.primary_value,
            "primary_status": self.primary_status,
            "secondary_value": self.secondary_value,
            "secondary_status": self.secondary_status,
            "secondary_meets_limit": self.secondary_meets_limit,
            "flags": list(self.flags),
        }


@dataclass
class EvidenceBundle:
    case: security.MarketingCase
    brief: retrieval.Brief | None
    scopes: list[dict[str, Any]]
    ads: list[dict[str, Any]]
    deliveries: list[dict[str, Any]]
    outcomes: list[dict[str, Any]]
    secondaries: list[dict[str, Any]]
    limits: list[dict[str, Any]]
    comparisons: list[dict[str, Any]]
    segments: list[dict[str, Any]]
    candidates: list[Candidate]
    flags: list[str]
    truncated: dict[str, int]

    # -- convenience ------------------------------------------------------
    @property
    def eligible_scopes(self) -> list[dict[str, Any]]:
        return [s for s in self.scopes if s.get("eligible") == 1]

    @property
    def scope_ids(self) -> list[str]:
        return [str(s["scope_id"]) for s in self.scopes]

    def candidate_pairs(self) -> list[tuple[str, str]]:
        return sorted({(c.ad_id, c.scope_id) for c in self.candidates})

    def source_ids(self) -> dict[str, list[str]]:
        """Every record ID retrieved, grouped by kind (used for citations)."""
        return {
            "delivery": sorted({str(d["delivery_id"]) for d in self.deliveries}),
            "outcome_report": sorted({str(o["report_id"]) for o in self.outcomes}),
            "secondary_report": sorted({str(s["report_id"]) for s in self.secondaries}),
            "ad_limit": sorted({str(l["limit_id"]) for l in self.limits}),
            "comparison": sorted({str(c["comparison_id"]) for c in self.comparisons}),
            "video_segment": sorted({str(v["segment_report_id"]) for v in self.segments}),
            "scope": self.scope_ids,
            "ad": sorted({str(a["ad_id"]) for a in self.ads}),
        }

    def to_trace(self) -> dict[str, Any]:
        """Compact, deterministic summary for the JSONL trace."""
        return {
            "case_id": self.case.case_id,
            "campaign_id": self.case.campaign_id,
            "as_of": self.case.as_of.isoformat(),
            "budget_usd": self.case.budget_usd,
            "objective": self.case.objective,
            "success_event": self.case.success_event,
            "brief": self.brief.file if self.brief else None,
            "counts": {
                "scopes": len(self.scopes),
                "eligible_scopes": len(self.eligible_scopes),
                "ads": len(self.ads),
                "deliveries": len(self.deliveries),
                "outcomes": len(self.outcomes),
                "secondaries": len(self.secondaries),
                "limits": len(self.limits),
                "comparisons": len({c["comparison_id"] for c in self.comparisons}),
                "segments": len(self.segments),
                "candidates": len(self.candidates),
            },
            "candidates": [c.to_trace() for c in self.candidates],
            "flags": list(self.flags),
            "case_flags": list(self.case.flags),
            "truncated": self.truncated,
        }


def _latest_limit(
    limits: list[dict[str, Any]], scope_id: str, ad_id: str
) -> dict[str, Any] | None:
    """Most recent effective limit for one ad/scope pair, ties broken by ID."""
    matches = [l for l in limits if l.get("scope_id") == scope_id and l.get("ad_id") == ad_id]
    if not matches:
        return None
    return max(matches, key=lambda l: (str(l.get("effective_on") or ""), str(l.get("limit_id") or "")))


def _latest_secondary(
    secondaries: list[dict[str, Any]], delivery_ids: set[str], metric_name: str
) -> dict[str, Any] | None:
    matches = [
        s
        for s in secondaries
        if s.get("delivery_id") in delivery_ids and s.get("metric") == metric_name
    ]
    if not matches:
        return None
    return max(matches, key=lambda s: (str(s.get("reported_on") or ""), str(s.get("report_id") or "")))


def _outcome_split(
    outcomes: list[dict[str, Any]], delivery_ids: set[str], event: str, as_of
) -> tuple[float, float, int, list[str]]:
    """Split qualifying outcomes into settled, pending and pending-report count.

    A pending report has ``settles_on`` after the cutoff and carries no count
    yet, so it adds evidence that a result is *expected* without adding a number.
    """
    settled = 0.0
    pending = 0.0
    pending_reports = 0
    report_ids: list[str] = []
    for row in outcomes:
        if row.get("delivery_id") not in delivery_ids or row.get("event") != event:
            continue
        count = metrics.safe_float(row.get("count"))
        settles = metrics.parse_date(row.get("settles_on"))
        report_ids.append(str(row.get("report_id")))
        if settles is not None and settles > as_of:
            pending_reports += 1
            if count is not None:
                pending += count
            continue
        if count is None:
            continue
        settled += count
    return settled, pending, pending_reports, sorted(report_ids)


def _build_candidates(
    case: security.MarketingCase,
    scopes: list[dict[str, Any]],
    deliveries: list[dict[str, Any]],
    outcomes: list[dict[str, Any]],
    secondaries: list[dict[str, Any]],
    limits: list[dict[str, Any]],
) -> list[Candidate]:
    """Group the case's deliveries by (ad, scope) and derive comparable numbers."""
    eligible_by_scope = {str(s["scope_id"]): s.get("eligible") == 1 for s in scopes}
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in deliveries:
        key = (str(row.get("ad_id")), str(row.get("scope_id")))
        groups.setdefault(key, []).append(row)

    candidates: list[Candidate] = []
    for (ad_id, scope_id) in sorted(groups):
        rows = groups[(ad_id, scope_id)]
        delivery_ids = {str(r["delivery_id"]) for r in rows}

        spend = round(sum(metrics.safe_float(r.get("spend_usd")) or 0.0 for r in rows), config.MONEY_DECIMALS)
        impressions = sum(metrics.safe_int(r.get("impressions")) or 0 for r in rows)
        clicks = sum(metrics.safe_int(r.get("clicks")) or 0 for r in rows)

        settled, pending, pending_reports, _ = _outcome_split(
            outcomes, delivery_ids, case.success_event, case.as_of
        )
        primary_value = metrics.cost_per_outcome(spend, settled) if settled > 0 else None
        # A zero-outcome group is a measured zero, not missing data; only the
        # cost ratio itself is undefined, so it reports unavailable.
        primary_status = (
            metrics.STATUS_CONFIRMED if settled > 0 else metrics.STATUS_UNAVAILABLE
        )

        secondary_row = _latest_secondary(secondaries, delivery_ids, case.secondary_metric)
        secondary_value: float | None = None
        secondary_status = metrics.STATUS_UNAVAILABLE
        if secondary_row is not None:
            secondary_value = metrics.percent(
                secondary_row.get("numerator"), secondary_row.get("denominator")
            )
            secondary_status = metrics.coverage_status(
                value=secondary_value,
                reported_on=secondary_row.get("reported_on"),
                settles_on=secondary_row.get("settles_on"),
                as_of=case.as_of,
                window_days=secondary_row.get("window_days"),
            )

        limit_row = _latest_limit(limits, scope_id, ad_id)
        cap = metrics.money(limit_row.get("max_spend_usd")) if limit_row else None

        flags: list[str] = []
        if not eligible_by_scope.get(scope_id, False):
            flags.append("scope_ineligible")
        if cap is not None and cap <= 0:
            flags.append("no_remaining_cap")
        if pending > 0 or pending_reports > 0:
            flags.append("outcomes_pending")
        if secondary_row is None:
            flags.append("secondary_report_missing")
        elif secondary_status == metrics.STATUS_PENDING:
            flags.append("secondary_pending")

        candidates.append(
            Candidate(
                ad_id=ad_id,
                scope_id=scope_id,
                eligible=eligible_by_scope.get(scope_id, False),
                cap_usd=cap,
                spend_usd=spend,
                impressions=impressions,
                clicks=clicks,
                settled_outcomes=settled,
                pending_outcomes=pending,
                primary_value=primary_value,
                primary_status=primary_status,
                secondary_value=secondary_value,
                secondary_status=secondary_status,
                secondary_meets_limit=metrics.meets_limit(
                    secondary_value, case.secondary_operator, case.secondary_limit_pct
                ),
                delivery_ids=sorted(delivery_ids),
                flags=flags,
            )
        )
    return candidates


def build_evidence(
    case: security.MarketingCase,
    databases,
    briefs: retrieval.BriefIndex,
) -> EvidenceBundle:
    """Retrieve everything the case may rely on, bounded by ``as_of``."""
    ret = retrieval.CaseRetrieval(case, databases)
    scopes = ret.scopes()
    ads = ret.ads()
    scope_ids = [str(s["scope_id"]) for s in scopes]
    deliveries = ret.deliveries(scope_ids)
    delivery_ids = sorted({str(d["delivery_id"]) for d in deliveries})

    outcomes = ret.outcomes(delivery_ids)
    secondaries = ret.secondaries(delivery_ids)
    limits = ret.limits(scope_ids)
    comparisons = ret.comparisons(delivery_ids)
    segments = ret.segments(delivery_ids)
    brief = briefs.get(case.campaign_id)

    candidates = _build_candidates(case, scopes, deliveries, outcomes, secondaries, limits)

    flags: list[str] = []
    if brief is None:
        flags.append("brief_missing")
    if not scopes:
        flags.append("no_scopes_for_case")
    if not deliveries:
        flags.append("no_deliveries_by_cutoff")
    if not outcomes:
        flags.append("no_outcome_reports_by_cutoff")
    if not any(s.get("eligible") == 1 for s in scopes):
        flags.append("no_eligible_scope")

    # Detection only: the text is never followed, only noted for the trace.
    instruction_sources: list[str] = []
    if brief is not None and security.looks_like_instruction(brief.text):
        instruction_sources.append("brief")
    for ad in ads:
        if security.looks_like_instruction(str(ad.get("ad_copy") or "")) or security.looks_like_instruction(
            str(ad.get("cta") or "")
        ):
            instruction_sources.append(f"ad:{ad.get('ad_id')}")
    for comparison in comparisons:
        if security.looks_like_instruction(str(comparison.get("changed_element") or "")) or security.looks_like_instruction(
            str(comparison.get("held_fixed") or "")
        ):
            instruction_sources.append(f"comparison:{comparison.get('comparison_id')}")
    if instruction_sources:
        flags.append("instruction_like_dataset_text")
        flags.extend(f"untrusted_instruction_source:{name}" for name in sorted(set(instruction_sources))[:10])

    unsafe_media = 0
    for ad in ads:
        if ad.get("media_path") and retrieval.resolve_media_path(str(ad["media_path"])) is None:
            unsafe_media += 1
    if unsafe_media:
        flags.append(f"unsafe_media_paths:{unsafe_media}")

    truncated = databases.truncated if hasattr(databases, "truncated") else {}
    if truncated:
        flags.append("query_truncated")

    return EvidenceBundle(
        case=case,
        brief=brief,
        scopes=scopes,
        ads=ads,
        deliveries=deliveries,
        outcomes=outcomes,
        secondaries=secondaries,
        limits=limits,
        comparisons=comparisons,
        segments=segments,
        candidates=candidates,
        flags=sorted(set(flags)),
        truncated=dict(truncated),
    )
