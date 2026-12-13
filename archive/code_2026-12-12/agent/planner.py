"""Turns a settled evidence bundle into one allocation record.

The planner is deliberate about three things:

* only settled records feed a ratio;
* a placement is funded only when the secondary metric can be shown to pass;
* money that has no supporting placement stays unallocated and is explained.
"""
from __future__ import annotations

import datetime as dt
import json
import re

from . import metrics
MONEY = re.compile(r"\$\s?([\d,]+(?:\.\d+)?)")
PER_AD_VALUE = re.compile(r"\$\s?([\d,]+(?:\.\d+)?)\s+per\s+qualifying\s+unit\s+for\s+(ad_\d+)", re.I)


def _f(x, default=0.0):
    try:
        return float(str(x).strip())
    except (TypeError, ValueError):
        return default


def _money(x):
    if x is None:
        return None
    return int(x) if float(x).is_integer() else round(x, 2)


def _ts(ms: int) -> str:
    total = ms // 1000
    return f"{total // 60:02d}:{total % 60:02d}"


def _per_ad_values(question: str) -> dict[str, float]:
    out = {}
    for value, ad_id in PER_AD_VALUE.findall(question or ""):
        out[ad_id] = float(value.replace(",", ""))
    return out


def _objective(case: dict) -> str:
    return case.get("objective") or "cost_per_outcome"


def _secondary_limit(case: dict) -> tuple[str, float]:
    return (case["secondary_operator"] or "<=").strip(), _f(case["secondary_limit_pct"])


def _unit_values(case: dict, ev: dict) -> dict[str, float]:
    values = {c["ad_id"]: _f(case.get("outcome_value_usd"), 0.0) for c in ev["combos"]}
    values.update(_per_ad_values(case.get("question", "")))
    return values


def _net_value(combo: dict, values: dict[str, float]) -> float:
    return round(combo["outcomes"] * values.get(combo["ad_id"], 0.0) - combo["spend_usd"], 2)


def _score(combo: dict, case: dict, values: dict[str, float]) -> float:
    """Lower is better: dollars per outcome, or dollars per unit of net value."""
    if _objective(case) == "net_value":
        net = _net_value(combo, values)
        return -net / combo["spend_usd"] if combo["spend_usd"] else float("-inf")
    return combo["cost_per_outcome"] if combo["cost_per_outcome"] is not None else float("inf")


def _fundable(combo: dict, limits: tuple[str, float]) -> bool:
    op, limit = limits
    if combo["blocked"] or combo["outcomes"] <= 0 or combo["cost_per_outcome"] is None:
        return False
    if combo["cap_usd"] is not None and combo["cap_usd"] <= 0:
        return False
    return metrics.passes(value=combo["secondary_value"], operator=op, limit=limit) is True


def _allocate(case: dict, ev: dict, budget: float, limits: tuple[str, float]) -> tuple[list[dict], float]:
    values = _unit_values(case, ev)
    candidates = [c for c in ev["combos"] if _fundable(c, limits)]
    candidates.sort(key=lambda c: (_score(c, case, values), c["ad_id"], c["scope_id"]))

    # max_spend_usd on a case scope caps the whole scope, so track remaining room per scope.
    scope_room = {
        s["scope_id"]: (s["max_spend_usd"] if s.get("max_spend_usd") is not None else budget)
        for s in ev["scopes"]
    }
    remaining = budget
    allocations = []
    for combo in candidates:
        if remaining <= 0:
            break
        scope_left = scope_room.get(combo["scope_id"], 0.0)
        room = scope_left
        if combo["ad_cap_usd"] is not None:
            room = min(room, combo["ad_cap_usd"])
        amount = min(room, remaining)
        if amount <= 0:
            continue
        allocations.append(
            {
                "ad_variant_id": combo["ad_id"],
                "scope": {"scope_id": combo["scope_id"]},
                "allocation_usd": _money(amount),
            }
        )
        scope_room[combo["scope_id"]] = scope_left - amount
        remaining -= amount
    return allocations, _money(max(0.0, remaining))


def _decision_metrics(ev: dict, limits: tuple[str, float], case: dict) -> list[dict]:
    op, limit = limits
    metric_name = case["secondary_metric"]
    values = _unit_values(case, ev)
    objective = _objective(case)
    rows = []
    for combo in ev["combos"]:
        if not combo["scope_eligible"]:
            continue
        if objective == "net_value":
            name, unit, value = "net_value", "USD", _net_value(combo, values)
        elif objective == "max_confirmed_outcomes":
            name, unit, value = "confirmed_outcomes", "count", combo["outcomes"]
        else:
            name, unit, value = "cost_per_outcome", "USD", combo["cost_per_outcome"]
        rows.append(
            {
                "ad_variant_id": combo["ad_id"],
                "scope": {"scope_id": combo["scope_id"]},
                "primary": {
                    "name": name,
                    "value": value,
                    "unit": unit,
                    "status": combo["outcome_status"],
                    "spend_usd": combo["spend_usd"],
                    "outcomes": combo["outcomes"],
                },
                "secondary": {
                    "name": metric_name,
                    "value": combo["secondary_value"],
                    "unit": "percent",
                    "status": combo["secondary_status"],
                    "operator": op,
                    "limit": _money(limit),
                    "meets_limit": metrics.passes(value=combo["secondary_value"], operator=op, limit=limit),
                    **({"numerator": combo["secondary_numerator"], "denominator": combo["secondary_denominator"]}
                       if combo["secondary_denominator"] else {}),
                },
            }
        )
    return rows


_ACTION = re.compile(
    r"\b(recommend\w*|propos\w*|suggest\w*|edit\w*|draft\w*|brief|borrow|try|change|experiment\w*|sketch\w*|design|write|rework|refresh|decide)\b",
    re.I,
)
_CREATIVE = re.compile(
    r"\b(creative|video|opening|copy|headline|image|sentence|wording|message|cta|shot|cut|angle|line|framing|scene|story|visual)\b",
    re.I,
)
_TEST = re.compile(
    r"(design\s+(a|an|the)\s+(test|comparison)|recommend\s+a\s+test|test\s+slot"
    r"|(run|buy|afford|fund|price)\b[^.]{0,60}?\btest\b|(both|two|each)\s+arms?\b"
    r"|experiment\w*|two[\s-]arm|controlled test|propos\w*|would change|future test|follow[\s-]up test|a/b)",
    re.I,
)
# Words that merely look like a test request.
_TEST_NOISE = re.compile(r"test[\s-]mode|test\s+drive[s]?|assigned\s+test|test\s+link|test\s+whether|stress[\s-]test", re.I)
_TEST_COST = re.compile(r"\$\s?([\d,]+(?:\.\d+)?)\s*(?:of\s+media\s+)?per\s+arm", re.I)
_SETUP_FEE = re.compile(r"one[\s-]time\s+\$\s?([\d,]+(?:\.\d+)?)\s+setup\s+fee", re.I)
_DEADLINE = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})\b"
)
_MONTHS = {m: i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August",
     "September", "October", "November", "December"], start=1)}
_NEW_CREATIVE = re.compile(r"new creative|creative brief|brief they could use|make a new|new ad\b", re.I)


def _video_moment(ev: dict, combo: dict) -> dict | None:
    segs = [s for s in ev["segments"] if s["delivery_id"] in combo["delivery_ids"]]
    if not segs:
        return None
    best = max(segs, key=lambda s: (s["cta_clicks"] or 0, -s["segment_start_ms"]))
    return best


def _creative(ev: dict, allocations: list[dict], case: dict) -> list[dict]:
    question = case.get("question") or ""
    wants_new = bool(_NEW_CREATIVE.search(question))
    # Only answer a creative question that the request actually asks.
    if not ((_CREATIVE.search(question) and _ACTION.search(question)) or wants_new):
        return []

    out = []
    funded = {(a["ad_variant_id"], a["scope"]["scope_id"]) for a in allocations}
    ordered = sorted(
        ev["combos"],
        key=lambda c: (0 if (c["ad_id"], c["scope_id"]) in funded else 1,
                       c["cost_per_outcome"] if c["cost_per_outcome"] is not None else float("inf")),
    )
    for combo in ordered:
        ad = combo.get("ad") or {}
        media = (ad.get("media_path") or "").lower()
        if media.endswith((".mp4", ".mov", ".webm")):
            seg = _video_moment(ev, combo)
            if seg:
                window = f"{_ts(seg['segment_start_ms'])}–{_ts(seg['segment_end_ms'])}"
                out.append(
                    {
                        "ad_variant_id": combo["ad_id"],
                        "element": "video opening",
                        "proposed_change": (
                            f"Move the on-screen call to action from {window} to the first two seconds so the "
                            f"next step appears before viewers drop off."
                        ),
                        "reference": window,
                        "reason": (
                            f"This window carried {seg['cta_clicks']} CTA clicks after "
                            f"{seg['playbacks_at_end']} of {seg['playbacks_at_start']} playbacks reached it."
                        ),
                        "source_id": seg["segment_report_id"],
                    }
                )
                break
            out.append(
                {
                    "ad_variant_id": combo["ad_id"],
                    "element": "video opening",
                    "proposed_change": "Open on the product demonstration and keep the existing end card.",
                    "reference": "opening scene",
                    "reason": "No settled segment report exists for this delivery, so the edit stays at the level the evidence supports.",
                }
            )
            break
        out.append(
            {
                "ad_variant_id": combo["ad_id"],
                "element": "headline",
                "proposed_change": (
                    f"Edit the opening sentence to lead with the qualifying outcome: "
                    f"“{_clip(ad.get('ad_copy') or ev['brief'].get('qualifying_outcome') or '', 90)}”"
                ),
                "reference": _clip(ad.get("ad_copy") or (ev["brief"].get("file") or "campaign brief"), 120),
                "reason": "The funded variant already clears the secondary limit at its settled cost per outcome.",
            }
        )
        break

    if wants_new:
        base = next((c for c in ev["combos"] if c["outcomes"] > 0), None)
        out.append(
            {
                "ad_variant_id": None,
                "element": "new creative brief",
                "proposed_change": (
                    "Build a new ad that opens on the product moment shown in the best-performing existing "
                    "variant, keeps the campaign's qualifying-outcome promise, and closes on the same CTA."
                ),
                "reference": (_clip(base["ad"].get("ad_copy", ""), 120) if base else "campaign brief"),
                "reason": "The request asks for a new creative; the brief is limited to elements the settled evidence supports.",
            }
        )
    return out


def _test_costs(case: dict) -> tuple[float, float] | None:
    """Per-arm media cost and any one-time setup fee named in the request."""
    q = case.get("question") or ""
    per = _TEST_COST.search(q)
    setup = _SETUP_FEE.search(q)
    prices = [float(v.replace(",", "")) for v in MONEY.findall(q)]
    if per:
        per_arm = float(per.group(1).replace(",", ""))
    elif prices:
        per_arm = max(prices)
    else:
        return None
    return per_arm, (float(setup.group(1).replace(",", "")) if setup else 0.0)


def _fits_deadline(case: dict) -> bool | None:
    """True when delivery plus a 14-day reporting window lands before the stated date."""
    m = _DEADLINE.search(case.get("question") or "")
    if not m:
        return None
    month, day = _MONTHS[m.group(1).title()], int(m.group(2))
    try:
        as_of = dt.date.fromisoformat(case["as_of"])
        deadline = dt.date(as_of.year, month, day)
    except ValueError:
        return None
    if deadline < as_of:
        deadline = dt.date(as_of.year + 1, month, day)
    return (as_of + dt.timedelta(days=14)) <= deadline


def _comparisons(ev: dict, case: dict, allocations: list[dict], creative: list[dict]) -> list[dict]:
    as_of = case["as_of"]
    out = []
    grouped: dict[str, list[dict]] = {}
    for row in ev["comparisons"]:
        if row["reported_on"] > as_of:
            continue
        grouped.setdefault(row["comparison_id"], []).append(row)

    delivery_combo = {}
    for combo in ev["combos"]:
        for did in combo["delivery_ids"]:
            delivery_combo[did] = combo

    for cid, rows in sorted(grouped.items()):
        arms, findings = [], []
        varied = sorted({r["changed_element"] for r in rows})
        held = sorted({r["held_fixed"] for r in rows})
        for row in sorted(rows, key=lambda r: r["arm_id"]):
            arms.append(row["arm_id"])
            combo = delivery_combo.get(row["delivery_id"])
            if not combo:
                continue
            findings.append(
                f"{row['arm_id']} ({combo['ad_id']}/{combo['scope_id']}): "
                f"{combo['outcomes']} outcomes at ${combo['cost_per_outcome']} per outcome, "
                f"{case['secondary_metric']} "
                f"{combo['secondary_value'] if combo['secondary_value'] is not None else 'pending'}%"
            )
        if not findings:
            continue
        out.append(
            {
                "status": "analyzed",
                "comparison_id": cid,
                "arms": arms,
                "varied": [_clip(v, 160) for v in varied][:3],
                "held_fixed": [_clip(h, 160) for h in held][:3],
                "finding": "; ".join(findings) + ".",
            }
        )

    # Propose a test only when the request asks for one, or a creative change is recommended.
    question = case.get("question") or ""
    probe = _TEST_NOISE.sub(" ", question)
    changed = [c for c in creative if not str(c.get("proposed_change", "")).startswith("Keep")]
    wants_test = (
        bool(_TEST.search(probe))
        or bool(changed)
        or (bool(out) and re.search(r"\btest\b", probe, re.I) is not None)
    )
    if wants_test:
        pool = [c for c in ev["combos"] if c["outcomes"] > 0 and not c["blocked"]]
        best = min(
            pool,
            key=lambda c: c["cost_per_outcome"] if c["cost_per_outcome"] is not None else float("inf"),
            default=None,
        )
        if best is not None:
            entry = {
                "status": "proposed",
                "comparison_id": None,
                "arms": ["current opening", "same ad with the action shown first"],
                "varied": ["opening scene"],
                "held_fixed": [
                    f"{best['region'] or best['scope_id']} audience",
                    "copy",
                    "call to action",
                    "offer",
                    "placement",
                ],
                "decision_rule": (
                    f"Switch if the edit lowers cost per outcome and {case['secondary_metric']} stays "
                    f"{case['secondary_operator']} {_money(_secondary_limit(case)[1])}% once both arms settle."
                ),
            }
            costs = _test_costs(case)
            if costs:
                per_arm, setup = costs
                est = per_arm * 2 + setup
                available = _f(case["budget_usd"]) - sum(a["allocation_usd"] for a in allocations)
                entry["estimated_cost_usd"] = _money(est)
                if setup:
                    entry["one_time_fee_usd"] = _money(setup)
                entry["available_for_test_usd"] = _money(available)
                entry["fits_budget"] = available >= est
                fits = _fits_deadline(case)
                if fits is not None:
                    entry["fits_deadline"] = fits
            out.append(entry)
    return out


def _clip(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _evidence(ev: dict, allocations: list[dict], comparisons: list[dict], creative: list[dict]) -> list[dict]:
    case = ev["case"]
    refs = []
    funded = {(a["ad_variant_id"], a["scope"]["scope_id"]) for a in allocations}
    refs.append(
        {
            "source_id": case["case_id"],
            "detail": f"Budget ${_money(_f(case['budget_usd']))} at the {case['as_of']} cutoff; "
            f"secondary limit {case['secondary_operator']} {_money(_secondary_limit(case)[1])}%.",
        }
    )
    if ev["brief"].get("file"):
        refs.append(
            {
                "source_id": f"campaign_briefs/{ev['brief']['file']}",
                "detail": "Campaign goal, qualifying outcome and budget terms.",
            }
        )
    for combo in ev["combos"]:
        if combo["scope_id"] not in {a["scope"]["scope_id"] for a in allocations}:
            continue
        if combo["outcome_reports"]:
            refs.append(
                {
                    "source_id": combo["outcome_reports"][-1],
                    "detail": f"{combo['ad_id']} in {combo['scope_id']} produced {combo['outcomes']} qualifying outcomes.",
                }
            )
        if combo["secondary_reports"]:
            refs.append(
                {
                    "source_id": combo["secondary_reports"][-1],
                    "detail": f"{combo['secondary_numerator']} from {combo['secondary_denominator']} measured "
                    f"({combo['secondary_value']}%) for {combo['ad_id']} in {combo['scope_id']}.",
                }
            )
        if combo["limit"]:
            refs.append(
                {
                    "source_id": combo["limit"]["limit_id"],
                    "detail": f"{combo['ad_id']} may spend up to ${_money(combo['limit']['max_spend_usd'] or 0)} in {combo['scope_id']}.",
                }
            )
        refs.append(
            {
                "source_id": combo["scope_id"],
                "detail": (
                    f"Scope cap ${_money(combo['cap_usd'])} for {combo['region'] or 'the market'}."
                    if combo["cap_usd"] is not None
                    else f"No scope cap recorded for {combo['region'] or 'the market'} by {ev['case']['as_of']}."
                ),
            }
        )
        if combo["delivery_ids"]:
            refs.append(
                {
                    "source_id": combo["delivery_ids"][0],
                    "detail": f"{combo['ad_id']} spent ${_money(combo['spend_usd'])} for "
                    f"{combo['impressions']} impressions and {combo['clicks']} clicks.",
                }
            )
    for comp in comparisons:
        if comp.get("status") == "analyzed":
            refs.append({"source_id": comp["comparison_id"], "detail": "Completed comparison used in the plan."})
    for item in creative:
        if item.get("source_id"):
            refs.append({"source_id": item["source_id"], "detail": item["reference"]})

    seen, unique = set(), []
    for ref in refs:
        key = (ref["source_id"], ref["detail"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(ref)
    return unique


def _rationale(case: dict, ev: dict, allocations: list[dict], unallocated: float) -> str:
    op, limit = _secondary_limit(case)
    funded = {(a["ad_variant_id"], a["scope"]["scope_id"]) for a in allocations}
    leading = [c for c in ev["combos"] if (c["ad_id"], c["scope_id"]) in funded]
    rejected = [c for c in ev["combos"] if not c["blocked"] and (c["ad_id"], c["scope_id"]) not in funded]

    parts = []
    if leading:
        best = min(leading, key=lambda c: c["cost_per_outcome"] or float("inf"))
        parts.append(
            f"Fund {len(allocations)} placement(s) led by {best['ad_id']} in {best['region'] or best['scope_id']} "
            f"at ${best['cost_per_outcome']} per outcome, inside the ${_money(_f(case['budget_usd']))} budget."
        )
    else:
        parts.append("No placement has settled evidence that both produces the qualifying outcome and clears the secondary limit.")
    failing = [c for c in rejected if c["secondary_value"] is not None
               and metrics.passes(value=c["secondary_value"], operator=op, limit=limit) is False]
    if failing:
        worst = failing[0]
        parts.append(
            f"{worst['ad_id']} in {worst['region'] or worst['scope_id']} is cheaper but its "
            f"{case['secondary_metric']} of {worst['secondary_value']}% misses the {op}{_money(limit)}% limit."
        )
    pending = [c for c in rejected if c["secondary_value"] is None]
    if pending:
        parts.append(
            f"{len(pending)} option(s) stay unfunded because the {case['secondary_metric']} had not settled by {case['as_of']}."
        )
    if unallocated:
        parts.append(f"${_money(unallocated)} is left unallocated because the remaining caps cannot absorb it.")
    return " ".join(parts)


def make_plan(case: dict, ev: dict) -> dict:
    budget = _f(case["budget_usd"])
    limits = _secondary_limit(case)
    allocations, unallocated = _allocate(case, ev, budget, limits)
    creative = _creative(ev, allocations, case)
    comparisons = _comparisons(ev, case, allocations, creative)
    return {
        "case_id": case["case_id"],
        "allocations_json": json.dumps(allocations, separators=(",", ":"), ensure_ascii=False),
        "unallocated_budget_usd": unallocated,
        "decision_metrics_json": json.dumps(_decision_metrics(ev, limits, case), separators=(",", ":"), ensure_ascii=False),
        "creative_recommendations_json": json.dumps(creative, separators=(",", ":"), ensure_ascii=False),
        "comparisons_json": json.dumps(comparisons, separators=(",", ":"), ensure_ascii=False),
        "evidence_refs_json": json.dumps(_evidence(ev, allocations, comparisons, creative), separators=(",", ":"), ensure_ascii=False),
        "rationale": _rationale(case, ev, allocations, unallocated),
    }
