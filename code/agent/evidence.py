"""Build the per-case evidence bundle.

This is the boundary between "what the data says" and "what we recommend".
The bundle holds retrieved records plus derived ad/scope candidates, each with
its spend, settled qualifying outcomes, cost per outcome and secondary-metric
status. It contains no allocation decisions -- ranking, caps and budget splits
belong in ``planner.py``.

Two dataset semantics are load-bearing here and are handled explicitly:

* ``outcome_reports`` rows are *snapshots*, not increments. A later report for
  the same (delivery, event) replaces the earlier count; summing them would
  double count. A report whose ``settles_on`` is after the cutoff is pending and
  contributes no confirmed number.
* ``secondary_reports`` rows are per-delivery snapshots. A pending snapshot is
  never treated as a pass, and it supersedes an older settled value for the same
  delivery because it is the more recent report.

Untrusted text is carried through untouched but never inspected for meaning.
Instruction-like phrasing is *detected* and recorded as a flag.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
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
    # -- scope / cap provenance ------------------------------------------
    scope_cap_usd: float | None = None
    ad_cap_usd: float | None = None
    limit_id: str | None = None
    limit_reason: str | None = None
    # -- secondary detail (needed for best/worst-case reasoning) ---------
    secondary_numerator: float | None = None
    secondary_denominator: float | None = None
    secondary_open_denominator: float | None = None
    secondary_report_ids: list[str] = field(default_factory=list)
    secondary_pending_reports: int = 0
    secondary_reported_on: str | None = None
    secondary_window_days: int | None = None
    # -- outcome provenance ----------------------------------------------
    outcome_report_ids: list[str] = field(default_factory=list)
    outcomes_reported: bool = False
    latest_outcome_on: str | None = None
    # -- creative / economics --------------------------------------------
    ad_source: str = "campaign"
    reservation_contribution_usd: float | None = None

    def to_trace(self) -> dict[str, Any]:
        return {
            "ad_id": self.ad_id,
            "scope_id": self.scope_id,
            "eligible": self.eligible,
            "cap_usd": self.cap_usd,
            "scope_cap_usd": self.scope_cap_usd,
            "ad_cap_usd": self.ad_cap_usd,
            "limit_id": self.limit_id,
            "spend_usd": self.spend_usd,
            "impressions": self.impressions,
            "clicks": self.clicks,
            "settled_outcomes": self.settled_outcomes,
            "pending_outcomes": self.pending_outcomes,
            "outcomes_reported": self.outcomes_reported,
            "primary_value": self.primary_value,
            "primary_status": self.primary_status,
            "secondary_value": self.secondary_value,
            "secondary_status": self.secondary_status,
            "secondary_meets_limit": self.secondary_meets_limit,
            "secondary_numerator": self.secondary_numerator,
            "secondary_denominator": self.secondary_denominator,
            "secondary_open_denominator": self.secondary_open_denominator,
            "reservation_contribution_usd": self.reservation_contribution_usd,
            "ad_source": self.ad_source,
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

    def scope_by_id(self, scope_id: str) -> dict[str, Any] | None:
        return next((s for s in self.scopes if str(s.get("scope_id")) == scope_id), None)

    def ad_by_id(self, ad_id: str) -> dict[str, Any] | None:
        return next((a for a in self.ads if str(a.get("ad_id")) == ad_id), None)

    def delivery_by_id(self, delivery_id: str) -> dict[str, Any] | None:
        return next((d for d in self.deliveries if str(d.get("delivery_id")) == delivery_id), None)

    def candidate_for(self, ad_id: str, scope_id: str) -> Candidate | None:
        return next(
            (c for c in self.candidates if c.ad_id == ad_id and c.scope_id == scope_id), None
        )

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

    def known_source_ids(self) -> set[str]:
        known: set[str] = {self.case.case_id, self.case.campaign_id}
        for ids in self.source_ids().values():
            known.update(ids)
        return known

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


def _outcome_split(
    outcomes: list[dict[str, Any]], delivery_ids: set[str], event: str, as_of: date
) -> tuple[float, float, int, list[str], bool, str | None]:
    """Resolve the qualifying-outcome snapshot for each delivery.

    ``outcome_reports`` is a snapshot table: the latest settled report for a
    (delivery, event) pair is the cumulative count at the cutoff, and earlier
    reports for the same pair are superseded. Counts are therefore never summed
    across reports of the same pair -- only across distinct deliveries.

    Returns ``(settled, pending_count, pending_reports, cited_report_ids,
    any_settled_report, latest_reported_on)``. ``pending_count`` is the count a
    pending report claims when it carries one (usually it carries ``None``); it
    is never added to ``settled``.
    """
    settled = 0.0
    pending = 0.0
    pending_reports = 0
    cited: list[str] = []
    any_settled = False
    latest_on: str | None = None

    by_delivery: dict[str, list[dict[str, Any]]] = {}
    for row in outcomes:
        delivery_id = str(row.get("delivery_id"))
        if delivery_id not in delivery_ids or row.get("event") != event:
            continue
        reported = metrics.parse_date(row.get("reported_on"))
        if reported is not None and reported > as_of:
            continue
        by_delivery.setdefault(delivery_id, []).append(row)

    for delivery_id in sorted(by_delivery):
        rows = sorted(
            by_delivery[delivery_id],
            key=lambda r: (str(r.get("reported_on") or ""), str(r.get("report_id") or "")),
        )
        latest_settled: dict[str, Any] | None = None
        for row in rows:
            settles = metrics.parse_date(row.get("settles_on"))
            count = metrics.safe_float(row.get("count"))
            if settles is not None and settles > as_of:
                pending_reports += 1
                cited.append(str(row.get("report_id")))
                if count is not None:
                    pending += count
                continue
            if count is None:
                # A settled report with no number cannot supersede a real one.
                cited.append(str(row.get("report_id")))
                continue
            latest_settled = row
        if latest_settled is not None:
            settled += metrics.safe_float(latest_settled.get("count")) or 0.0
            any_settled = True
            cited.append(str(latest_settled.get("report_id")))
            reported_on = str(latest_settled.get("reported_on") or "")
            if reported_on and (latest_on is None or reported_on > latest_on):
                latest_on = reported_on

    # Keep citation order stable and duplicate-free.
    seen: set[str] = set()
    ordered: list[str] = []
    for report_id in cited:
        if report_id and report_id not in seen:
            seen.add(report_id)
            ordered.append(report_id)
    return settled, pending, pending_reports, ordered, any_settled, latest_on


def _secondary_snapshot(
    secondaries: list[dict[str, Any]],
    delivery_ids: set[str],
    metric_name: str,
    as_of: date,
    delivery_dates: dict[str, Any],
) -> dict[str, Any]:
    """Pool the latest per-delivery secondary snapshot for one ad/scope pair.

    Returns a dict with the pooled numerator/denominator, the status, the cited
    report IDs, and the denominator of any pending audit (used for the
    best/worst-case reasoning the brief may define).
    """
    rows = [
        s
        for s in secondaries
        if str(s.get("delivery_id")) in delivery_ids
        and s.get("metric") == metric_name
        and (
            metrics.parse_date(s.get("reported_on")) is not None
            and metrics.parse_date(s.get("reported_on")) <= as_of
        )
    ]
    result: dict[str, Any] = {
        "numerator": None,
        "denominator": None,
        "value": None,
        "status": metrics.STATUS_UNAVAILABLE,
        "report_ids": [],
        "pending_reports": 0,
        "open_denominator": None,
        "reported_on": None,
        "window_days": None,
    }
    if not rows:
        return result

    by_delivery: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_delivery.setdefault(str(row.get("delivery_id")), []).append(row)

    numerator = 0.0
    denominator = 0.0
    have_value = False
    statuses: list[str] = []
    cited: list[str] = []
    latest_on: str | None = None
    open_denominator: float | None = None

    for delivery_id in sorted(by_delivery):
        latest = max(
            by_delivery[delivery_id],
            key=lambda r: (str(r.get("reported_on") or ""), str(r.get("report_id") or "")),
        )
        cited.append(str(latest.get("report_id")))
        status = metrics.coverage_status(
            value=metrics.percent(latest.get("numerator"), latest.get("denominator")),
            reported_on=latest.get("reported_on"),
            settles_on=latest.get("settles_on"),
            as_of=as_of,
            delivery_date=delivery_dates.get(delivery_id),
            window_days=latest.get("window_days"),
        )
        statuses.append(status)
        reported_on = str(latest.get("reported_on") or "")
        if reported_on and (latest_on is None or reported_on > latest_on):
            latest_on = reported_on
        if status == metrics.STATUS_PENDING:
            result["pending_reports"] += 1
            open_denominator = metrics.safe_float(latest.get("denominator"))
            continue
        if status == metrics.STATUS_UNAVAILABLE:
            continue
        num = metrics.safe_float(latest.get("numerator"))
        den = metrics.safe_float(latest.get("denominator"))
        if num is None or den is None or den == 0:
            continue
        numerator += num
        denominator += den
        have_value = True

    if metrics.STATUS_PENDING in statuses:
        status = metrics.STATUS_PENDING
    elif metrics.STATUS_PARTIAL in statuses:
        status = metrics.STATUS_PARTIAL
    elif have_value:
        status = metrics.STATUS_CONFIRMED
    else:
        status = metrics.STATUS_UNAVAILABLE

    result["status"] = status
    result["report_ids"] = cited
    result["pending_reports"] = sum(1 for s in statuses if s == metrics.STATUS_PENDING)
    result["open_denominator"] = open_denominator
    result["reported_on"] = latest_on
    result["window_days"] = metrics.safe_int(rows[0].get("window_days"))
    if have_value and status == metrics.STATUS_CONFIRMED:
        result["numerator"] = round(numerator, config.MONEY_DECIMALS)
        result["denominator"] = round(denominator, config.MONEY_DECIMALS)
        result["value"] = metrics.percent(numerator, denominator)
    elif have_value:
        # A partial or pending pool is real arithmetic over settled deliveries,
        # but it must not report a confirmed value.
        result["numerator"] = round(numerator, config.MONEY_DECIMALS)
        result["denominator"] = round(denominator, config.MONEY_DECIMALS)
    return result


def _reservation_contribution(limit_reason: str | None) -> float | None:
    """Read the signed contribution figures that only appear in a limit reason."""
    text = str(limit_reason or "")
    match = config.CONTRIBUTION_IN_REASON.search(text)
    if not match:
        return None
    return metrics.safe_float(match.group(1).replace(",", ""))


def _build_candidates(
    case: security.MarketingCase,
    scopes: list[dict[str, Any]],
    ads: list[dict[str, Any]],
    deliveries: list[dict[str, Any]],
    outcomes: list[dict[str, Any]],
    secondaries: list[dict[str, Any]],
    limits: list[dict[str, Any]],
) -> list[Candidate]:
    """Group the case's deliveries by (ad, scope) and derive comparable numbers."""
    scope_by_id = {str(s["scope_id"]): s for s in scopes}
    ads_by_id = {str(a["ad_id"]): a for a in ads}
    delivery_dates = {str(d["delivery_id"]): d.get("delivery_date") for d in deliveries}

    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in deliveries:
        key = (str(row.get("ad_id")), str(row.get("scope_id")))
        groups.setdefault(key, []).append(row)

    candidates: list[Candidate] = []
    for (ad_id, scope_id) in sorted(groups):
        rows = groups[(ad_id, scope_id)]
        delivery_ids = {str(r["delivery_id"]) for r in rows}
        scope = scope_by_id.get(scope_id, {})
        ad = ads_by_id.get(ad_id, {})
        eligible = scope.get("eligible") == 1
        scope_cap = metrics.money(scope.get("max_spend_usd"))

        spend = round(
            sum(metrics.safe_float(r.get("spend_usd")) or 0.0 for r in rows),
            config.MONEY_DECIMALS,
        )
        impressions = sum(metrics.safe_int(r.get("impressions")) or 0 for r in rows)
        clicks = sum(metrics.safe_int(r.get("clicks")) or 0 for r in rows)

        (
            settled,
            pending,
            pending_reports,
            outcome_ids,
            outcomes_reported,
            latest_outcome_on,
        ) = _outcome_split(outcomes, delivery_ids, case.success_event, case.as_of)

        primary_value = metrics.cost_per_outcome(spend, settled) if settled > 0 else None
        # A zero-outcome group is a measured zero, not missing data; only the
        # cost ratio itself is undefined, so it reports unavailable.
        primary_status = (
            metrics.STATUS_CONFIRMED if settled > 0 else metrics.STATUS_UNAVAILABLE
        )

        snapshot = _secondary_snapshot(
            secondaries, delivery_ids, case.secondary_metric, case.as_of, delivery_dates
        )
        limit_row = _latest_limit(limits, scope_id, ad_id)
        ad_cap = metrics.money(limit_row.get("max_spend_usd")) if limit_row else None
        cap = ad_cap if ad_cap is not None else scope_cap
        reservation = _reservation_contribution(limit_row.get("reason")) if limit_row else None

        flags: list[str] = []
        if not eligible:
            flags.append("scope_ineligible")
        if ad and ad.get("ad_source") != "campaign":
            flags.append("peer_ad")
        if ad and str(ad.get("campaign_id")) != case.campaign_id:
            flags.append("other_campaign_ad")
        if cap is not None and cap <= 0:
            flags.append("no_remaining_cap")
        if pending > 0 or pending_reports > 0:
            flags.append("outcomes_pending")
        if not outcomes_reported:
            flags.append("outcomes_unreported")
        if snapshot["status"] == metrics.STATUS_PENDING:
            flags.append("secondary_pending")
        elif snapshot["status"] == metrics.STATUS_PARTIAL:
            flags.append("secondary_partial_window")
        elif snapshot["status"] == metrics.STATUS_UNAVAILABLE:
            flags.append("secondary_report_missing")
        if reservation is not None:
            flags.append("reservation_terms")

        candidates.append(
            Candidate(
                ad_id=ad_id,
                scope_id=scope_id,
                eligible=eligible,
                cap_usd=cap,
                spend_usd=spend,
                impressions=impressions,
                clicks=clicks,
                settled_outcomes=settled,
                pending_outcomes=pending,
                primary_value=primary_value,
                primary_status=primary_status,
                secondary_value=snapshot["value"],
                secondary_status=snapshot["status"],
                secondary_meets_limit=(
                    metrics.meets_limit(
                        snapshot["value"], case.secondary_operator, case.secondary_limit_pct
                    )
                    if snapshot["status"] == metrics.STATUS_CONFIRMED
                    else None
                ),
                delivery_ids=sorted(delivery_ids),
                flags=flags,
                scope_cap_usd=scope_cap,
                ad_cap_usd=ad_cap,
                limit_id=str(limit_row.get("limit_id")) if limit_row else None,
                limit_reason=(
                    security.clip_text(limit_row.get("reason"), 400) if limit_row else None
                ),
                secondary_numerator=snapshot["numerator"],
                secondary_denominator=snapshot["denominator"],
                secondary_open_denominator=snapshot["open_denominator"],
                secondary_report_ids=snapshot["report_ids"],
                secondary_pending_reports=snapshot["pending_reports"],
                secondary_reported_on=snapshot["reported_on"],
                secondary_window_days=snapshot["window_days"],
                outcome_report_ids=outcome_ids,
                outcomes_reported=outcomes_reported,
                latest_outcome_on=latest_outcome_on,
                ad_source=str(ad.get("ad_source") or "campaign"),
                reservation_contribution_usd=reservation,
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

    candidates = _build_candidates(
        case, scopes, ads, deliveries, outcomes, secondaries, limits
    )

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


# --------------------------------------------------------------------------
# Public helpers for the planner and the evaluator
# --------------------------------------------------------------------------
# The planner reasons over individual comparison arms, so it needs the same
# snapshot rules that build the candidates. These thin wrappers keep the rules
# in one module instead of duplicating them.


def outcome_split(
    outcomes: list[dict[str, Any]], delivery_ids: set[str], event: str, as_of: date
) -> tuple[float, float, int, list[str], bool, str | None]:
    return _outcome_split(outcomes, delivery_ids, event, as_of)


def secondary_snapshot(
    secondaries: list[dict[str, Any]],
    delivery_ids: set[str],
    metric_name: str,
    as_of: date,
    delivery_dates: dict[str, Any],
) -> dict[str, Any]:
    return _secondary_snapshot(secondaries, delivery_ids, metric_name, as_of, delivery_dates)


def reservation_contribution(limit_reason: str | None) -> float | None:
    return _reservation_contribution(limit_reason)
