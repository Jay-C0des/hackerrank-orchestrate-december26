"""Builds the settled evidence bundle for one scored request.

The bundle is the only thing the planner is allowed to reason over, which keeps
the decision reproducible and makes the trace auditable.
"""
from __future__ import annotations

from . import metrics
from .retrieval import Dataset


def _num(x):
    return x if x is not None else 0


def build(case: dict, ds: Dataset) -> dict:
    as_of = case["as_of"]
    case_id = case["case_id"]
    campaign_id = case["campaign_id"]
    success_event = case["success_event"]
    secondary_metric = case["secondary_metric"]

    brief = ds.brief(campaign_id)
    scopes = ds.case_scopes(case_id)
    scope_ids = [s["scope_id"] for s in scopes]
    deliveries = ds.deliveries(scope_ids, as_of)
    delivery_ids = [d["delivery_id"] for d in deliveries]

    outcomes = ds.outcome_reports(delivery_ids)
    secondaries = ds.secondary_reports(delivery_ids)
    limits = ds.ad_limits(scope_ids)
    comparisons = ds.ab_tests(delivery_ids)
    segments = ds.video_segments(delivery_ids)
    ads = {a["ad_id"]: a for a in ds.ads(campaign_id)}

    by_delivery: dict[str, list[dict]] = {}
    for d in deliveries:
        by_delivery.setdefault(d["delivery_id"], []).append(d)

    out_by_delivery: dict[str, list[dict]] = {}
    for r in outcomes:
        out_by_delivery.setdefault(r["delivery_id"], []).append(r)
    sec_by_delivery: dict[str, list[dict]] = {}
    for r in secondaries:
        sec_by_delivery.setdefault(r["delivery_id"], []).append(r)

    # Latest ad limit per (scope, ad) that is in force by the cutoff.
    limit_map: dict[tuple[str, str], dict] = {}
    for lim in limits:
        # A limit only binds when it was both reported and in force by the cutoff.
        if lim["effective_on"] > as_of or lim["reported_on"] > as_of:
            continue
        key = (lim["scope_id"], lim["ad_id"])
        prev = limit_map.get(key)
        if prev is None or lim["effective_on"] > prev["effective_on"]:
            limit_map[key] = lim

    combos: list[dict] = []
    for scope in scopes:
        sid = scope["scope_id"]
        scope_deliveries = [d for d in deliveries if d["scope_id"] == sid]
        ad_ids = sorted({d["ad_id"] for d in scope_deliveries})
        for ad_id in ad_ids:
            combo_deliveries = [d for d in scope_deliveries if d["ad_id"] == ad_id]
            spend = round(sum(_num(d["spend_usd"]) for d in combo_deliveries), 2)
            impressions = sum(_num(d["impressions"]) for d in combo_deliveries)
            clicks = sum(_num(d["clicks"]) for d in combo_deliveries)

            outcome_count = 0
            outcome_reports: list[dict] = []
            pending = False
            for d in combo_deliveries:
                reports = [r for r in out_by_delivery.get(d["delivery_id"], []) if r["event"] == success_event]
                latest, has_pending = metrics.latest_settled(reports, as_of)
                pending = pending or has_pending
                if latest is not None:
                    outcome_count += latest["count"]
                    outcome_reports.append(latest)

            num = den = 0
            sec_value = None
            sec_pending = False
            sec_reports: list[dict] = []
            for d in combo_deliveries:
                reports = [r for r in sec_by_delivery.get(d["delivery_id"], []) if r["metric"] == secondary_metric]
                latest, has_pending = metrics.latest_settled_secondary(reports, as_of)
                sec_pending = sec_pending or has_pending
                if latest is not None:
                    num += latest["numerator"]
                    den += latest["denominator"]
                    sec_reports.append(latest)
            if den:
                sec_value = metrics.rate_pct(num, den)

            limit = limit_map.get((sid, ad_id))
            scope_cap = scope.get("max_spend_usd")
            ad_cap = limit["max_spend_usd"] if limit else None
            caps = [c for c in (scope_cap, ad_cap) if c is not None]
            cap = min(caps) if caps else None
            blocked = (not scope.get("eligible")) or (ad_cap is not None and ad_cap <= 0)

            cpo = round(spend / outcome_count, 2) if outcome_count else None
            combos.append(
                {
                    "ad_id": ad_id,
                    "scope_id": sid,
                    "region": scope.get("region"),
                    "audience": scope.get("audience"),
                    "platform": scope.get("platform"),
                    "channel": scope.get("channel"),
                    "scope_eligible": bool(scope.get("eligible")),
                    "blocked": blocked,
                    "scope_cap_usd": scope_cap,
                    "ad_cap_usd": ad_cap,
                    "cap_usd": cap,
                    "spend_usd": spend,
                    "impressions": impressions,
                    "clicks": clicks,
                    "outcomes": outcome_count,
                    "cost_per_outcome": cpo,
                    "outcome_pending": pending,
                    "outcome_status": "confirmed" if outcome_reports and not pending else ("pending" if pending else ("confirmed" if outcome_count else "unavailable")),
                    "secondary_value": sec_value,
                    "secondary_numerator": num,
                    "secondary_denominator": den,
                    "secondary_pending": sec_pending,
                    "secondary_status": "confirmed" if sec_reports and not sec_pending else ("pending" if sec_pending else "unavailable"),
                    "limit": limit,
                    "delivery_ids": [d["delivery_id"] for d in combo_deliveries],
                    "outcome_reports": [r["report_id"] for r in outcome_reports],
                    "secondary_reports": [r["report_id"] for r in sec_reports],
                    "ad": ads.get(ad_id, {}),
                }
            )

    return {
        "case": case,
        "brief": brief,
        "scopes": scopes,
        "deliveries": deliveries,
        "outcomes": outcomes,
        "secondaries": secondaries,
        "limits": limits,
        "comparisons": comparisons,
        "segments": segments,
        "ads": ads,
        "combos": combos,
    }
