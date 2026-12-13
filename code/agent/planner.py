"""Turn a settled evidence bundle into one allocation record.

The planner is deliberate about five things:

* the three objectives are implemented separately, not as one ranking with a
  different label;
* a placement is funded only when eligibility, the scope cap, the ad cap, the
  budget and the secondary-metric limit all hold at the same time;
* pending evidence is never counted as a pass -- unless the request defines a
  bounded worst case and that bound passes;
* every creative or test recommendation cites a retrieved record;
* unsupported budget stays unallocated and the rationale says what would
  change the decision.

``PLANNER_IMPLEMENTED`` is True only because every step below is implemented and
covered by ``code/tests``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Iterable

from . import config, creative, evidence as evidence_mod, metrics, security
from . import bookings

# Flip this to False only if you deliberately replace the planner with a stub.
PLANNER_IMPLEMENTED = True

OBJECTIVE_COST = "cost_per_outcome"
OBJECTIVE_NET = "net_value"
OBJECTIVE_COUNT = "max_confirmed_outcomes"
SUPPORTED_OBJECTIVES = (OBJECTIVE_COST, OBJECTIVE_NET, OBJECTIVE_COUNT)

_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_TELUGU = re.compile(r"[\u0C00-\u0C7F]")
_SPANISH = re.compile(r"[Ã¡Ã©Ã­Ã³ÃºÃ±Â¿Â¡]|\b(prueba|comparte|completa|enlace|pago|cliente)\b", re.IGNORECASE)
_CROP_PERCENT = re.compile(r"top\s+(\d{1,3})\s*%", re.IGNORECASE)
_WORD_NUMBERS = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
}


# --------------------------------------------------------------------------
# Output shapes
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Allocation:
    """One funded placement. Mirrors ``allocations_json`` in the contract."""

    ad_variant_id: str
    scope_id: str
    allocation_usd: float

    def to_json(self) -> dict[str, Any]:
        return {
            "ad_variant_id": self.ad_variant_id,
            "scope": {"scope_id": self.scope_id},
            "allocation_usd": round(float(self.allocation_usd), config.MONEY_DECIMALS),
        }


@dataclass
class Plan:
    """One complete row of ``output.csv``, before serialization."""

    allocations: list[Allocation] = field(default_factory=list)
    unallocated_budget_usd: float = 0.0
    decision_metrics: list[dict[str, Any]] = field(default_factory=list)
    creative_recommendations: list[dict[str, Any]] = field(default_factory=list)
    comparisons: list[dict[str, Any]] = field(default_factory=list)
    evidence_refs: list[dict[str, Any]] = field(default_factory=list)
    rationale: str = ""

    def allocated_total(self) -> float:
        return round(sum(a.allocation_usd for a in self.allocations), config.MONEY_DECIMALS)


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------


def _money(value: Any) -> float:
    number = metrics.safe_float(value)
    return round(number or 0.0, config.MONEY_DECIMALS)


def _clip(text: Any, limit: int = 240) -> str:
    return security.clip_text(text, limit)


def _clean_count(value: Any) -> float:
    """Render an outcome count as an int when it is whole, else two decimals."""
    number = metrics.safe_float(value) or 0.0
    return int(number) if float(number).is_integer() else round(number, config.MONEY_DECIMALS)


def _first_line(text: Any, limit: int = 120) -> str:
    raw = "" if text is None else str(text)
    for line in raw.replace("\r", "\n").split("\n"):
        cleaned = " ".join(line.split())
        if cleaned:
            return security.clip_text(cleaned, limit)
    return ""


def _word_number(value: Any) -> int | None:
    text = "" if value is None else str(value).strip().lower()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    return _WORD_NUMBERS.get(text)


def _detected_language(copy: Any, scope_language: str | None) -> str:
    text = "" if copy is None else str(copy)
    locale = (scope_language or "").lower()
    if _DEVANAGARI.search(text):
        return "Marathi" if locale.startswith("mr") else "Devanagari-script copy"
    if _TELUGU.search(text):
        return "Telugu"
    if _SPANISH.search(text):
        return "Spanish"
    if text.strip():
        if locale.startswith("es"):
            return "Spanish"
        return "English"
    return "unknown"


@dataclass(frozen=True)
class Terms:
    """Value terms the request supplies, read as data only."""

    value_by_ad: dict[str, float]
    value_per_outcome: float | None
    incentive: float | None
    effective_on: date | None
    usable: bool


def _terms(case: security.MarketingCase) -> Terms:
    text = case.question
    values: dict[str, float] = {}
    for match in config.PER_AD_VALUE.finditer(text):
        values[match.group(2)] = metrics.safe_float(match.group(1).replace(",", "")) or 0.0
    for match in config.TRAILING_AD_VALUE.finditer(text):
        values.setdefault(match.group(2), metrics.safe_float(match.group(1).replace(",", "")) or 0.0)
    effective_match = config.TERMS_EFFECTIVE_ON.search(text)
    effective_on = metrics.parse_date(effective_match.group(1)) if effective_match else None
    usable = effective_on is None or effective_on <= case.as_of
    return Terms(
        value_by_ad=values,
        value_per_outcome=case.outcome_value_usd,
        incentive=case.incentive_cost_usd,
        effective_on=effective_on,
        usable=usable,
    )


def _value_for(terms: Terms, candidate: evidence_mod.Candidate) -> float | None:
    if candidate.reservation_contribution_usd is not None:
        return candidate.reservation_contribution_usd
    if not terms.usable:
        return None
    if candidate.ad_id in terms.value_by_ad:
        return terms.value_by_ad[candidate.ad_id]
    return terms.value_per_outcome


def _net_for(
    terms: Terms, candidate: evidence_mod.Candidate
) -> tuple[float | None, int | None, float | None]:
    """Return ``(net, projected_outcomes, value_per_outcome)`` for one candidate."""
    value = _value_for(terms, candidate)
    if value is None:
        return None, None, None
    if candidate.reservation_contribution_usd is not None:
        price = candidate.cap_usd if candidate.cap_usd is not None else candidate.scope_cap_usd
        projected = metrics.projected_outcomes(price, candidate.settled_outcomes, candidate.spend_usd)
        if projected is None:
            return None, None, value
        net = metrics.net_contribution(value, terms.incentive, projected, price)
        return net, projected, value
    net = metrics.net_contribution(
        value, terms.incentive, candidate.settled_outcomes, candidate.spend_usd
    )
    return net, None, value


def _bounded_audit(
    case: security.MarketingCase, snapshot: dict[str, Any]
) -> dict[str, Any] | None:
    """Best/worst case for a pending audit the request explicitly bounds.

    Only used when the request states how many cohort members are still
    unresolved and how many events were already adjudicated. Without that
    bounded definition a pending report stays a blocker.
    """
    if snapshot.get("status") != metrics.STATUS_PENDING:
        return None
    if case.secondary_limit_pct is None:
        return None
    cohort = config.AUDIT_COHORT.search(case.question)
    misroutes = config.AUDIT_MISROUTES.search(case.question)
    if not cohort or not misroutes:
        return None
    adjudicated = _word_number(cohort.group(1))
    unresolved = _word_number(cohort.group(2))
    observed = _word_number(misroutes.group(1))
    checked = _word_number(misroutes.group(2))
    if adjudicated is None or unresolved is None or observed is None:
        return None
    if checked is not None and checked != adjudicated:
        return None
    denominator = snapshot.get("open_denominator") or float(adjudicated + unresolved)
    if denominator <= 0:
        return None

    best = round(100.0 * observed / denominator, 2)
    worst = round(100.0 * (observed + unresolved) / denominator, 2)
    limit = float(case.secondary_limit_pct)
    if case.secondary_operator == "<=":
        passes = worst <= limit
    else:
        passes = min(best, worst) >= limit
    return {
        "denominator": denominator,
        "adjudicated": adjudicated,
        "unresolved": unresolved,
        "observed": observed,
        "best_case": best,
        "worst_case": worst,
        "limit": limit,
        "operator": case.secondary_operator,
        "tolerable_additional": metrics.maximum_tolerable_extra(limit, denominator, observed),
        "passes_worst_case": passes,
    }


def _bounded_pending(
    case: security.MarketingCase, candidate: evidence_mod.Candidate
) -> dict[str, Any] | None:
    if candidate.secondary_status != metrics.STATUS_PENDING:
        return None
    return _bounded_audit(
        case,
        {
            "status": candidate.secondary_status,
            "open_denominator": candidate.secondary_open_denominator,
        },
    )


def _secondary_gate(
    case: security.MarketingCase, candidate: evidence_mod.Candidate
) -> tuple[bool, str]:
    """Return ``(ok, reason)`` for the client's secondary limit."""
    if candidate.secondary_status == metrics.STATUS_CONFIRMED:
        return candidate.secondary_meets_limit is True, "confirmed"
    if candidate.secondary_status == metrics.STATUS_PENDING:
        bounds = _bounded_pending(case, candidate)
        if bounds is not None:
            return bool(bounds["passes_worst_case"]), "bounded_pending"
        return False, "pending"
    if candidate.secondary_status == metrics.STATUS_PARTIAL:
        return False, "partial_window"
    return False, "unavailable"


def _creative_block(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle,
    candidate: evidence_mod.Candidate,
) -> str | None:
    """Block a placement whose inspected artwork cannot satisfy the request.

    Only applies to assets with a verified note. A printed address from another
    market is acceptable when the request approves a crop that removes it; if
    the full artwork must run, the placement cannot go live.
    """
    ad = evidence.ad_by_id(candidate.ad_id)
    if ad is None:
        return None
    note = creative.annotation_for(str(ad.get("media_path") or ""))
    if note is None or not note.address_city:
        return None
    scope = evidence.scope_by_id(candidate.scope_id)
    if not _address_conflicts(note, scope):
        return None
    if creative.crop_removes_address(note, _crop_percent(case)):
        return None
    return "creative_address_mismatch"


def _fundable(
    case: security.MarketingCase,
    candidate: evidence_mod.Candidate,
    evidence: evidence_mod.EvidenceBundle | None = None,
) -> tuple[bool, str]:
    """Every hard gate in one place: scope, ad source, cap, creative, secondary."""
    if not candidate.eligible:
        return False, "scope_ineligible"
    if candidate.ad_source != "campaign":
        return False, "peer_ad"
    if candidate.cap_usd is None or candidate.cap_usd <= 0:
        return False, "no_positive_cap"
    if evidence is not None:
        block = _creative_block(case, evidence, candidate)
        if block is not None:
            return False, block
    ok, reason = _secondary_gate(case, candidate)
    if not ok:
        return False, f"secondary_{reason}"
    return True, "ok"


def _booking(
    case: security.MarketingCase, evidence: evidence_mod.EvidenceBundle
) -> bookings.Choice | None:
    """A parsed fixed-option menu, when the request is that kind of decision."""
    try:
        return bookings.choose(case, evidence)
    except Exception:  # noqa: BLE001 - a menu that cannot be read is not a booking
        return None


def _booking_metrics(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle,
    choice: bookings.Choice,
) -> list[dict[str, Any]]:
    """Per-leg view of the booked option, with the projections the request states."""
    menu = bookings.parse(case)
    market_cap = menu.market_cap_pct if menu is not None else None
    metrics_out: list[dict[str, Any]] = []
    for leg in choice.option.legs:
        scope = bookings.scope_for_market(evidence, leg.market)
        scope_id = str(scope["scope_id"]) if scope is not None else leg.market
        secondary = metrics.secondary_block(
            name=case.secondary_metric,
            value=leg.rate(),
            unit="percent",
            status=metrics.STATUS_PROJECTED,
            operator=case.secondary_operator,
            limit=case.secondary_limit_pct,
        )
        secondary["basis"] = (
            f"projected {leg.uninstalls}/{leg.installs} from the signed booking option"
        )
        if market_cap is not None:
            secondary["market_cap_pct"] = market_cap
            secondary["market_meets_cap"] = metrics.meets_limit(
                leg.rate(), case.secondary_operator, market_cap
            )
        metrics_out.append(
            {
                "ad_variant_id": leg.ad_id,
                "scope": {"scope_id": scope_id},
                "spend_usd": round(leg.spend_usd, config.MONEY_DECIMALS),
                "qualifying_outcomes": leg.orders,
                "option": choice.option.label,
                "primary": {
                    "name": case.objective,
                    "value": leg.orders,
                    "unit": "count",
                    "status": metrics.STATUS_PROJECTED,
                },
                "secondary": secondary,
            }
        )
    return metrics_out


def _booking_refs(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle,
    choice: bookings.Choice,
) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = [
        {
            "source_id": case.case_id,
            "detail": (
                f"Fixed booking options: {choice.option.label} chosen for ${choice.option.spend_usd:.2f} "
                f"against a ${case.budget_usd:.2f} budget."
            ),
        }
    ]
    if evidence.brief is not None:
        refs.append(
            {"source_id": case.campaign_id, "detail": f"Campaign brief used: {evidence.brief.file}."}
        )
    for leg in choice.option.legs:
        scope = bookings.scope_for_market(evidence, leg.market)
        if scope is not None:
            refs.append(
                {
                    "source_id": str(scope["scope_id"]),
                    "detail": (
                        f"{leg.market} scope, cap ${metrics.money(scope.get('max_spend_usd'))}; "
                        f"option leg spends ${leg.spend_usd:.2f} on {leg.ad_id}."
                    ),
                }
            )
        candidate = (
            evidence.candidate_for(leg.ad_id, str(scope["scope_id"])) if scope is not None else None
        )
        refs.append(
            {
                "source_id": leg.ad_id,
                "detail": (
                    f"Booked for {leg.orders} projected qualifying outcomes; "
                    f"{leg.uninstalls} uninstall(s) over {leg.installs} installs."
                ),
            }
        )
        if candidate is not None and candidate.limit_id:
            refs.append(
                {
                    "source_id": candidate.limit_id,
                    "detail": (
                        f"Cap ${candidate.ad_cap_usd} for {leg.ad_id} in {candidate.scope_id}"
                        + (f": {candidate.limit_reason}" if candidate.limit_reason else ".")
                    ),
                }
            )
    return refs


def _booking_rationale(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle,
    choice: bookings.Choice,
    plan: Plan,
) -> str:
    menu = bookings.parse(case)
    option = choice.option
    legs = "; ".join(
        f"{leg.market}: ${leg.spend_usd:.2f} on {leg.ad_id} for {leg.orders} projected outcomes "
        f"({leg.uninstalls}/{leg.installs} = {leg.rate():.2f}%)"
        for leg in option.legs
    )
    pieces = [
        f"Objective {case.objective.replace('_', ' ')} with ${case.budget_usd:.2f} at the "
        f"{case.as_of.isoformat()} cutoff and a {case.secondary_metric} "
        f"{case.secondary_operator} {case.secondary_limit_pct}% limit."
    ]
    limit_clause = ""
    if case.secondary_limit_pct is not None:
        limit_clause = (
            f", combined {option.uninstalls}/{option.installs} = {option.combined_rate():.2f}% "
            f"inside the {case.secondary_operator} {case.secondary_limit_pct:g}% limit"
        )
    market_clause = ""
    if menu is not None and menu.market_cap_pct is not None:
        market_clause = f", and every funded market inside the {menu.market_cap_pct:g}% market cap"
    pieces.append(
        f"Book the {option.label} ({legs}). It plans {option.orders} qualifying outcomes for "
        f"${option.spend_usd:.2f}{limit_clause}{market_clause}."
    )
    if choice.rejected:
        rejected = "; ".join(f"{o.label}: {reason}" for o, reason in choice.rejected)
        pieces.append(f"Not booked -- {rejected}.")
    rejected_labels = {o.label for o, _ in choice.rejected}
    if menu is not None:
        cheaper = [
            o
            for o in menu.options
            if o.label != option.label and o.label not in rejected_labels
        ]
        if cheaper:
            pieces.append(
                "Passed over on volume -- "
                + "; ".join(
                    f"{o.label} books {o.orders} qualifying outcome(s) for ${o.spend_usd:.2f}"
                    for o in cheaper
                )
                + f", against {option.orders} for the chosen option."
            )
    if plan.unallocated_budget_usd > 0.004:
        pieces.append(
            f"${plan.unallocated_budget_usd:.2f} stays unallocated because the options are fixed "
            "and cannot be prorated."
        )
    pieces.append(
        "The decision would change if the option table, the caps or a settled "
        f"{case.secondary_metric} count moved this option outside the limits."
    )
    return security.clip_text(" ".join(pieces), config.MAX_RATIONALE_CHARS - 2)


def _primary_for(
    case: security.MarketingCase, terms: Terms, candidate: evidence_mod.Candidate
) -> dict[str, Any]:
    """The metric the client asked to optimise, named exactly as requested."""
    if case.objective == OBJECTIVE_NET:
        net, projected, _ = _net_for(terms, candidate)
        primary = {
            "name": "net_value",
            "value": net,
            "unit": "USD",
            "status": metrics.STATUS_CONFIRMED if net is not None else metrics.STATUS_UNAVAILABLE,
        }
        if projected is not None:
            primary["projected_outcomes"] = projected
        return primary
    if case.objective == OBJECTIVE_COUNT:
        value = candidate.settled_outcomes if candidate.outcomes_reported else None
        return {
            "name": "max_confirmed_outcomes",
            "value": value,
            "unit": "count",
            "status": (
                metrics.STATUS_CONFIRMED if value is not None else metrics.STATUS_UNAVAILABLE
            ),
        }
    return {
        "name": "cost_per_outcome",
        "value": candidate.primary_value,
        "unit": "USD",
        "status": candidate.primary_status,
    }


def _objective_rank(
    case: security.MarketingCase, terms: Terms, candidate: evidence_mod.Candidate
) -> tuple[Any, ...] | None:
    """Deterministic ranking key, or ``None`` when the candidate cannot qualify."""
    if case.objective == OBJECTIVE_NET:
        net, _, _ = _net_for(terms, candidate)
        if net is None or net <= 0:
            return None
        return (-net, candidate.primary_value if candidate.primary_value is not None else float("inf"),
                candidate.ad_id, candidate.scope_id)
    if case.objective == OBJECTIVE_COUNT:
        if candidate.settled_outcomes <= 0 or not candidate.outcomes_reported:
            return None
        return (-candidate.settled_outcomes,
                candidate.primary_value if candidate.primary_value is not None else float("inf"),
                candidate.ad_id, candidate.scope_id)
    if candidate.primary_value is None or candidate.settled_outcomes <= 0:
        return None
    return (candidate.primary_value, -candidate.settled_outcomes, candidate.ad_id, candidate.scope_id)


def _allocate_reservation(
    case: security.MarketingCase, terms: Terms, candidates: list[evidence_mod.Candidate]
) -> list[Allocation]:
    """Reservation briefs are full-budget alternatives: fund at most one."""
    scored: list[tuple[float, evidence_mod.Candidate, int | None]] = []
    for candidate in candidates:
        net, projected, _ = _net_for(terms, candidate)
        if net is None:
            continue
        scored.append((net, candidate, projected))
    if not scored:
        return []
    scored.sort(key=lambda item: (-item[0], item[1].ad_id, item[1].scope_id))
    net, candidate, _ = scored[0]
    if net <= 0:
        return []
    price = candidate.cap_usd if candidate.cap_usd is not None else candidate.scope_cap_usd
    if price is None:
        return []
    if candidate.scope_cap_usd is not None:
        price = min(price, candidate.scope_cap_usd)
    amount = round(min(price, case.budget_usd), config.MONEY_DECIMALS)
    if amount < 0.01:
        return []
    return [Allocation(candidate.ad_id, candidate.scope_id, amount)]


# --------------------------------------------------------------------------
# Step 0: orchestration
# --------------------------------------------------------------------------


def plan_case(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle,
) -> Plan:
    """Turn one evidence bundle into one plan by composing the five steps."""
    if not PLANNER_IMPLEMENTED:
        return fallback_plan(case, evidence, reason="planner disabled")

    if case.objective not in SUPPORTED_OBJECTIVES:
        return fallback_plan(
            case,
            evidence,
            reason=f"unsupported objective {case.objective!r}",
        )

    allocations = select_allocations(case, evidence)
    decision_metrics = decision_metrics_for(case, evidence, allocations)
    recommendations = creative_recommendations(case, evidence, allocations)
    comparisons = comparisons_for(case, evidence)
    refs = evidence_refs_for(case, evidence, allocations)

    allocated = round(sum(a.allocation_usd for a in allocations), config.MONEY_DECIMALS)
    unallocated = round(max(0.0, case.budget_usd - allocated), config.MONEY_DECIMALS)
    plan = Plan(
        allocations=allocations,
        unallocated_budget_usd=unallocated,
        decision_metrics=decision_metrics,
        creative_recommendations=recommendations,
        comparisons=comparisons,
        evidence_refs=refs,
        rationale="",
    )
    plan.rationale = rationale_text(case, evidence, plan)
    return plan


def fallback_plan(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle | None,
    *,
    reason: str,
) -> Plan:
    """Conservative row used whenever planning fails.

    It funds nothing, leaves the entire budget unallocated, and explains why.
    That is always a valid answer to "where should the next dollar go?": until
    the evidence supports a placement, holding the budget is the safe call.
    """
    refs: list[dict[str, Any]] = [
        {
            "source_id": case.case_id,
            "detail": (
                f"Request budget ${case.budget_usd:.2f}; secondary metric "
                f"{case.secondary_metric} {case.secondary_operator} "
                f"{case.secondary_limit_pct if case.secondary_limit_pct is not None else 'unknown'}."
            ),
        }
    ]
    if evidence is not None and evidence.brief is not None:
        refs.append(
            {
                "source_id": case.campaign_id,
                "detail": f"Campaign brief retrieved from {evidence.brief.file}.",
            }
        )
    for flag in (evidence.flags if evidence is not None else []):
        if flag.startswith("untrusted_instruction_source:"):
            refs.append(
                {
                    "source_id": "security",
                    "detail": "Instruction-like dataset text was noted and ignored; planning used evidence only.",
                }
            )
            break

    return Plan(
        allocations=[],
        unallocated_budget_usd=round(float(case.budget_usd), config.MONEY_DECIMALS),
        decision_metrics=[],
        creative_recommendations=[],
        comparisons=[],
        evidence_refs=refs,
        rationale=(
            f"No placement funded ({reason}). The full ${case.budget_usd:.2f} is held back "
            "rather than spent without supporting evidence. The plan will change once "
            "settled outcome and secondary-metric evidence for an eligible placement supports a funded ad."
        ),
    )


# --------------------------------------------------------------------------
# Step 1: allocation
# --------------------------------------------------------------------------


def select_allocations(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle,
) -> list[Allocation]:
    """Choose funded (ad, scope) pairs and USD amounts.

    Gates are applied in order (scope eligibility, campaign ad, positive cap,
    secondary limit), then the objective ranks the survivors. Each funded pair
    receives the smaller of its remaining budget, its scope cap and its ad cap,
    so all three constraints hold simultaneously. Unsupported money is left
    unallocated by design.
    """
    if case.budget_usd < 0.01:
        return []

    booking = _booking(case, evidence)
    if booking is not None:
        return [
            Allocation(ad_id, scope_id, amount)
            for ad_id, scope_id, amount in bookings.allocations(booking, evidence)
        ]

    terms = _terms(case)
    eligible = [c for c in evidence.candidates if _fundable(case, c, evidence)[0]]

    reservations = [c for c in eligible if c.reservation_contribution_usd is not None]
    if reservations:
        return _allocate_reservation(case, terms, reservations)

    ranked: list[tuple[tuple[Any, ...], evidence_mod.Candidate]] = []
    for candidate in eligible:
        key = _objective_rank(case, terms, candidate)
        if key is not None:
            ranked.append((key, candidate))
    ranked.sort(key=lambda item: item[0])

    allocations: list[Allocation] = []
    budget_left = round(float(case.budget_usd), config.MONEY_DECIMALS)
    scope_left: dict[str, float] = {}
    for scope in evidence.scopes:
        scope_id = str(scope["scope_id"])
        cap = metrics.money(scope.get("max_spend_usd"))
        scope_left[scope_id] = cap if cap is not None else budget_left

    for _, candidate in ranked:
        if budget_left < 0.01:
            break
        cap = candidate.cap_usd
        if cap is None:
            continue
        amount = min(budget_left, scope_left.get(candidate.scope_id, 0.0), cap)
        amount = round(amount, config.MONEY_DECIMALS)
        if amount < 0.01:
            continue
        allocations.append(Allocation(candidate.ad_id, candidate.scope_id, amount))
        budget_left = round(budget_left - amount, config.MONEY_DECIMALS)
        scope_left[candidate.scope_id] = round(
            scope_left.get(candidate.scope_id, 0.0) - amount, config.MONEY_DECIMALS
        )
    return allocations


# --------------------------------------------------------------------------
# Step 2: decision metrics
# --------------------------------------------------------------------------


def _decision_metric(
    case: security.MarketingCase,
    terms: Terms,
    candidate: evidence_mod.Candidate,
) -> dict[str, Any]:
    secondary = metrics.secondary_block(
        name=case.secondary_metric,
        value=candidate.secondary_value,
        unit="percent",
        status=candidate.secondary_status,
        operator=case.secondary_operator,
        limit=case.secondary_limit_pct,
    )
    bounds = _bounded_pending(case, candidate)
    if bounds is not None:
        secondary["best_case"] = bounds["best_case"]
        secondary["worst_case"] = bounds["worst_case"]
        secondary["worst_case_meets_limit"] = bounds["passes_worst_case"]
        secondary["tolerable_additional_events"] = bounds["tolerable_additional"]
        secondary["denominator"] = bounds["denominator"]
    return {
        "ad_variant_id": candidate.ad_id,
        "scope": {"scope_id": candidate.scope_id},
        "spend_usd": round(candidate.spend_usd, config.MONEY_DECIMALS),
        "qualifying_outcomes": _clean_count(candidate.settled_outcomes),
        "primary": _primary_for(case, terms, candidate),
        "secondary": secondary,
    }


def decision_metrics_for(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle,
    allocations: list[Allocation],
) -> list[dict[str, Any]]:
    """Report the primary and secondary numbers behind the decision.

    Funded placements come first, then the rejected eligible placements that
    explain the choice (failed secondary, no positive cap), then at most two
    ineligible scopes. The list is deterministic and bounded.
    """
    terms = _terms(case)
    funded_pairs = [(a.ad_variant_id, a.scope_id) for a in allocations]
    booking = _booking(case, evidence)
    if booking is not None and allocations:
        return _booking_metrics(case, evidence, booking)
    by_pair = {(c.ad_id, c.scope_id): c for c in evidence.candidates}

    ordered: list[evidence_mod.Candidate] = []
    seen: set[tuple[str, str]] = set()
    for pair in funded_pairs:
        candidate = by_pair.get(pair)
        if candidate is not None and pair not in seen:
            ordered.append(candidate)
            seen.add(pair)

    def add(candidates: Iterable[evidence_mod.Candidate]) -> None:
        for candidate in candidates:
            key = (candidate.ad_id, candidate.scope_id)
            if key in seen:
                continue
            ordered.append(candidate)
            seen.add(key)

    eligible_rejected: list[tuple[tuple[Any, ...], evidence_mod.Candidate]] = []
    ineligible: list[evidence_mod.Candidate] = []
    for candidate in evidence.candidates:
        if (candidate.ad_id, candidate.scope_id) in seen:
            continue
        ok, _ = _fundable(case, candidate, evidence)
        if ok:
            key = _objective_rank(case, terms, candidate) or (float("inf"),)
            eligible_rejected.append((key, candidate))
        elif not candidate.eligible or candidate.flags.count("peer_ad"):
            ineligible.append(candidate)

    eligible_rejected.sort(key=lambda item: item[0])
    add(candidate for _, candidate in eligible_rejected)
    add(sorted(ineligible, key=lambda c: (c.scope_id, c.ad_id))[:2])

    limit = max(config.MAX_DECISION_METRICS, len(allocations) + 2)
    return [_decision_metric(case, terms, c) for c in ordered[:limit]]


# --------------------------------------------------------------------------
# Step 3: creative recommendations
# --------------------------------------------------------------------------


def _crop_percent(case: security.MarketingCase) -> int | None:
    match = _CROP_PERCENT.search(case.question)
    return int(match.group(1)) if match else None


def _address_conflicts(note: creative.AssetNote, scope: dict[str, Any] | None) -> bool:
    if not note.address_city or not scope:
        return False
    city = note.address_city.lower()
    region = str(scope.get("region") or "").lower()
    audience = str(scope.get("audience") or "").lower()
    return city not in region and city not in audience


def _funded_rows(
    evidence: evidence_mod.EvidenceBundle, allocations: list[Allocation]
) -> list[tuple[Allocation, evidence_mod.Candidate, dict[str, Any], dict[str, Any]]]:
    rows = []
    for allocation in allocations:
        candidate = evidence.candidate_for(allocation.ad_variant_id, allocation.scope_id)
        ad = evidence.ad_by_id(allocation.ad_variant_id)
        if candidate is None or ad is None:
            continue
        scope = evidence.scope_by_id(allocation.scope_id)
        rows.append((allocation, candidate, ad, scope or {}))
    return rows


_FocusRow = tuple[Allocation | None, evidence_mod.Candidate, dict[str, Any], dict[str, Any]]


def _focus_rows(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle,
    allocations: list[Allocation],
) -> list[_FocusRow]:
    """Rows the creative advice should cover.

    Normally the funded placements. When nothing is funded, the honest advice is
    about the creative defect that blocked the money, so the blocked pair is
    described instead of leaving the field empty.
    """
    funded = _funded_rows(evidence, allocations)
    if funded:
        return list(funded)
    rows: list[_FocusRow] = []
    for candidate in sorted(evidence.candidates, key=lambda c: (c.scope_id, c.ad_id)):
        ad = evidence.ad_by_id(candidate.ad_id)
        if ad is None:
            continue
        note = creative.annotation_for(str(ad.get("media_path") or ""))
        scope = evidence.scope_by_id(candidate.scope_id)
        if note is not None and note.address_city and _address_conflicts(note, scope):
            rows.append((None, candidate, ad, scope or {}))
        if len(rows) >= 2:
            break
    return rows


def _isolating_change(evidence: evidence_mod.EvidenceBundle, comparison_id: str) -> list[str]:
    rows = [c for c in evidence.comparisons if c.get("comparison_id") == comparison_id]
    return _comparison_changes(evidence, rows)


def creative_recommendations(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle,
    allocations: list[Allocation],
) -> list[dict[str, Any]]:
    """Recommend a specific creative element only when a record supports it."""
    recommendations: list[dict[str, Any]] = []
    seen: set[tuple[str | None, str]] = set()
    if _booking(case, evidence) is not None:
        # The booking requests fix the media plan; creative edits are out of scope.
        return recommendations

    def add(ad_id: str | None, element: str, change: str, reference: str) -> None:
        key = (ad_id, element)
        if key in seen or len(recommendations) >= config.MAX_CREATIVE_RECOMMENDATIONS:
            return
        seen.add(key)
        recommendations.append(
            {
                "ad_variant_id": ad_id,
                "element": element,
                "proposed_change": change,
                "reference": reference,
            }
        )

    crop = _crop_percent(case)

    for allocation, candidate, ad, scope in _focus_rows(case, evidence, allocations):
        media_path = str(ad.get("media_path") or "")
        note = creative.annotation_for(media_path)
        copy = str(ad.get("ad_copy") or "")

        # 1. An inspected asset whose printed address belongs to another market.
        if note is not None and _address_conflicts(note, scope):
            address = note.address_text or "a different store address"
            if creative.crop_removes_address(note, crop):
                add(
                    candidate.ad_id,
                    "storefront artwork: printed address block",
                    (
                        f"Run the signed placement crop that keeps only the top {crop}% of the "
                        f"image. It removes the address block naming {note.address_city}, so the "
                        "creative shows the correct Panchvati copy and no other store address; "
                        "keep the copy and CTA unchanged."
                    ),
                    f"address region: {note.address_region}: {address}",
                )
            else:
                add(
                    candidate.ad_id,
                    "storefront artwork: printed address block",
                    (
                        f"Replace the artwork before this ad runs. The inspected asset prints "
                        f"{note.address_city}, not this scope's market, and this request allows no "
                        "crop or alternate artwork. Use a storefront image with the correct "
                        "address or no printed address."
                    ),
                    f"address region: {note.address_region}: {address}",
                )
            continue

        # 2. A completed test that isolates one element.
        arm_rows = [
            row
            for row in evidence.comparisons
            if str(row.get("delivery_id")) in set(candidate.delivery_ids)
        ]
        for comparison_id in sorted({str(r.get("comparison_id")) for r in arm_rows}):
            changes = _isolating_change(evidence, comparison_id)
            if len(changes) == 1:
                element = changes[0]
                if element.startswith("ad copy language"):
                    add(
                        candidate.ad_id,
                        "ad copy language",
                        (
                            f"Keep this language version. The completed comparison {comparison_id} "
                            f"isolates the language change and this arm is the funded side."
                        ),
                        _first_line(copy),
                    )
                elif element.startswith("CTA label"):
                    add(
                        candidate.ad_id,
                        "call to action",
                        (
                            f"Keep the '{_clip(ad.get('cta'), 40)}' button. The completed comparison "
                            f"{comparison_id} isolates the CTA change."
                        ),
                        f"button label: {_clip(ad.get('cta'), 40)}",
                    )

        # 3. Video engagement: test the strongest segment as the opening.
        if creative.media_kind(media_path) == "video":
            segments = [
                s
                for s in evidence.segments
                if str(s.get("delivery_id")) in set(candidate.delivery_ids)
            ]
            if segments:
                best = max(
                    segments,
                    key=lambda s: (
                        metrics.safe_int(s.get("cta_clicks")) or 0,
                        -int(metrics.safe_int(s.get("segment_start_ms")) or 0),
                    ),
                )
                window = creative.segment_window(best)
                playbacks_end = metrics.safe_int(best.get("playbacks_at_end")) or 0
                playbacks_start = metrics.safe_int(best.get("playbacks_at_start")) or 0
                clicks = metrics.safe_int(best.get("cta_clicks")) or 0
                add(
                    candidate.ad_id,
                    "video opening",
                    (
                        f"Test the segment at {window} as the opening shot. It held "
                        f"{playbacks_end} of {playbacks_start} playbacks and drew {clicks} CTA "
                        "clicks; move it to the front and keep the rest of the edit unchanged."
                    ),
                    f"{window} (segment_report {best.get('segment_report_id')})",
                )

    return recommendations


# --------------------------------------------------------------------------
# Step 4: comparisons
# --------------------------------------------------------------------------


def _scope_for_delivery(evidence: evidence_mod.EvidenceBundle, delivery: dict[str, Any]):
    return evidence.scope_by_id(str(delivery.get("scope_id")))


def _arm_ads(
    evidence: evidence_mod.EvidenceBundle, delivery_ids: set[str]
) -> list[dict[str, Any]]:
    ad_ids = sorted(
        {
            str(d.get("ad_id"))
            for d in evidence.deliveries
            if str(d.get("delivery_id")) in delivery_ids
        }
    )
    return [ad for ad in (evidence.ad_by_id(ad_id) for ad_id in ad_ids) if ad]


def _comparison_changes(
    evidence: evidence_mod.EvidenceBundle, rows: list[dict[str, Any]]
) -> list[str]:
    """Describe what actually differs between the arms, from the served ads."""
    if len(rows) < 2:
        return []
    by_arm: dict[str, set[str]] = {}
    for row in rows:
        by_arm.setdefault(str(row.get("arm_id")), set()).add(str(row.get("delivery_id")))
    arms = sorted(by_arm)
    left = _arm_ads(evidence, by_arm[arms[0]])
    right = _arm_ads(evidence, by_arm[arms[1]])
    if not left or not right:
        return []
    a, b = left[0], right[0]
    left_scope = next(
        (
            _scope_for_delivery(evidence, d)
            for d in evidence.deliveries
            if str(d.get("delivery_id")) in by_arm[arms[0]]
        ),
        None,
    )
    right_scope = next(
        (
            _scope_for_delivery(evidence, d)
            for d in evidence.deliveries
            if str(d.get("delivery_id")) in by_arm[arms[1]]
        ),
        None,
    )
    changes: list[str] = []
    lang_a = _detected_language(a.get("ad_copy"), (left_scope or {}).get("language"))
    lang_b = _detected_language(b.get("ad_copy"), (right_scope or {}).get("language"))
    if lang_a != lang_b:
        changes.append(f"ad copy language ({lang_a} to {lang_b})")
    if str(a.get("cta") or "") != str(b.get("cta") or ""):
        changes.append(
            f"CTA label ({_clip(a.get('cta'), 30)} to {_clip(b.get('cta'), 30)})"
        )
    if str(a.get("media_path") or "") != str(b.get("media_path") or ""):
        kinds = {creative.media_kind(a.get("media_path")), creative.media_kind(b.get("media_path"))}
        changes.append(
            "media asset (video versus static image)" if len(kinds) > 1 else "media asset"
        )
    if lang_a == lang_b:
        copy_a = str(a.get("ad_copy") or "").strip()
        copy_b = str(b.get("ad_copy") or "").strip()
        if copy_a != copy_b:
            if copy_a and copy_a in copy_b:
                changes.append("opening line added to the ad copy")
            elif copy_b and copy_b in copy_a:
                changes.append("opening line added to the ad copy")
            else:
                changes.append("ad copy")
    return changes


def _arm_signature(
    evidence: evidence_mod.EvidenceBundle, delivery_ids: set[str]
) -> tuple[str, str, str] | None:
    """Catalog identity of an arm: copy, CTA and media file of its served ad."""
    ads = _arm_ads(evidence, delivery_ids)
    if not ads:
        return None
    ad = ads[0]
    return (
        str(ad.get("ad_copy") or "").strip(),
        str(ad.get("cta") or "").strip(),
        str(ad.get("media_path") or "").strip(),
    )


def _tests_identical_catalog(
    evidence: evidence_mod.EvidenceBundle, rows: list[dict[str, Any]]
) -> bool:
    """True when both arms serve the same catalog copy, CTA and media file.

    Some comparisons changed the *delivered* presentation (a video edit) without
    changing any catalog field. The catalog then cannot name the treatment, so
    no element may be credited from it.
    """
    by_arm: dict[str, set[str]] = {}
    for row in rows:
        by_arm.setdefault(str(row.get("arm_id")), set()).add(str(row.get("delivery_id")))
    arms = sorted(by_arm)
    if len(arms) < 2:
        return False
    left = _arm_signature(evidence, by_arm[arms[0]])
    right = _arm_signature(evidence, by_arm[arms[1]])
    return left is not None and left == right


def _arm_result(
    case: security.MarketingCase, evidence: evidence_mod.EvidenceBundle, delivery_ids: set[str]
) -> dict[str, Any]:
    rows = [d for d in evidence.deliveries if str(d.get("delivery_id")) in delivery_ids]
    spend = round(
        sum(metrics.safe_float(d.get("spend_usd")) or 0.0 for d in rows), config.MONEY_DECIMALS
    )
    dates = {str(d.get("delivery_id")): d.get("delivery_date") for d in evidence.deliveries}
    settled, pending, pending_reports, report_ids, reported, _ = evidence_mod.outcome_split(
        evidence.outcomes, delivery_ids, case.success_event, case.as_of
    )
    snapshot = evidence_mod.secondary_snapshot(
        evidence.secondaries, delivery_ids, case.secondary_metric, case.as_of, dates
    )
    return {
        "deliveries": sorted(delivery_ids),
        "spend_usd": spend,
        "outcomes": round(settled, config.MONEY_DECIMALS),
        "pending_outcomes": round(pending, config.MONEY_DECIMALS),
        "pending_reports": pending_reports,
        "cost_per_outcome": metrics.cost_per_outcome(spend, settled),
        "secondary": snapshot,
    }


def _arm_text(
    label: str, result: dict[str, Any], focus: str, bounds: dict[str, Any] | None = None
) -> str:
    parts = [f"{label} ({', '.join(result['deliveries'])})"]
    parts.append(f"${result['spend_usd']:.2f} spend")
    parts.append(f"{result['outcomes']:g} confirmed outcomes")
    cpa = result["cost_per_outcome"]
    parts.append(f"${cpa:.2f} per outcome" if cpa is not None else "cost per outcome unavailable")
    snapshot = result["secondary"]
    if snapshot["status"] == metrics.STATUS_CONFIRMED:
        parts.append(
            f"{focus} {snapshot['numerator']:g}/{snapshot['denominator']:g} = "
            f"{snapshot['value']:.2f}%"
        )
    elif snapshot["status"] == metrics.STATUS_PENDING:
        if bounds is not None:
            parts.append(
                f"{focus} pending over a fixed {bounds['denominator']:g} cohort: best case "
                f"{bounds['best_case']:.2f}%, worst case {bounds['worst_case']:.2f}% "
                f"(tolerating {bounds['tolerable_additional']} more event(s))"
            )
        else:
            parts.append(f"{focus} pending")
    else:
        parts.append(f"{focus} unavailable")
    if result["pending_reports"]:
        parts.append(f"{result['pending_reports']} outcome report(s) still pending")
    return ", ".join(parts) + "."


def _test_terms(
    case: security.MarketingCase, evidence: evidence_mod.EvidenceBundle
) -> dict[str, Any]:
    """Cost and deadline for a proposed test, when the evidence states them.

    The testing allowance comes from the campaign brief; the deadline from the
    request row. Both are optional and omitted rather than guessed.
    """
    terms: dict[str, Any] = {}
    if evidence.brief is not None:
        match = config.TEST_ALLOWANCE.search(evidence.brief.text)
        if match is not None:
            allowance = metrics.safe_float(match.group(1).replace(",", ""))
            if allowance is not None:
                terms["test_budget_usd"] = allowance
    if case.decision_deadline is not None:
        terms["decision_deadline"] = case.decision_deadline.isoformat()
    return terms


def comparisons_for(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle,
) -> list[dict[str, Any]]:
    """Cite completed tests and propose a follow-up only when it is warranted."""
    output: list[dict[str, Any]] = []
    comparison_ids = sorted({str(c.get("comparison_id")) for c in evidence.comparisons})
    confounded: list[tuple[list[str], list[dict[str, Any]]]] = []

    for comparison_id in comparison_ids:
        if len(output) >= config.MAX_COMPARISONS:
            break
        rows = [c for c in evidence.comparisons if str(c.get("comparison_id")) == comparison_id]
        if len(rows) < 2:
            continue
        by_arm: dict[str, set[str]] = {}
        for row in rows:
            by_arm.setdefault(str(row.get("arm_id")), set()).add(str(row.get("delivery_id")))
        arms = sorted(by_arm)
        if len(arms) < 2:
            continue
        results = {arm: _arm_result(case, evidence, by_arm[arm]) for arm in arms}
        changes = _comparison_changes(evidence, rows)
        same_catalog = _tests_identical_catalog(evidence, rows)
        text = " ".join(str(r.get("held_fixed") or "") for r in rows).lower()
        if changes:
            varied = changes
        elif same_catalog:
            varied = ["delivered presentation (catalog copy, CTA and media file are identical)"]
        else:
            varied = ["the change recorded in the comparison notes"]

        held: list[str] = []
        if "audience" in text:
            held.append("audience")
        if "platform and placement" in text or "placement" in text:
            held.append("placement")
        if "delivery dates" in text:
            held.append("delivery dates")
        if "media asset" in text and not any("media" in c for c in varied):
            held.append("media asset")
        if "offer" in text:
            held.append("offer")
        if "destination" in text:
            held.append("destination")
        if "cta label" in text and not any(c.startswith("CTA") for c in varied):
            held.append("CTA label")
        if "spend" in text:
            held.append("spend per arm")

        if len(changes) == 1:
            credit = f"The design isolates {changes[0]} because the other listed conditions were held fixed."
        elif len(changes) > 1:
            credit = (
                "The arms differ in more than one element, so no single element can be credited; "
                "the result compares the full ads."
            )
        elif same_catalog:
            credit = (
                "Both arms serve the same catalog copy, CTA and media file, so the catalog cannot "
                "name the presentation element that changed; the delivered playback is the only "
                "record, and no single element is credited from the catalog."
            )
        else:
            credit = (
                "The records do not identify an isolating change, so the result is treated as a "
                "comparison of the full ads."
            )

        finding = " ".join(
            [
                _arm_text(
                    arms[0],
                    results[arms[0]],
                    case.secondary_metric,
                    _bounded_audit(case, results[arms[0]]["secondary"]),
                ),
                _arm_text(
                    arms[1],
                    results[arms[1]],
                    case.secondary_metric,
                    _bounded_audit(case, results[arms[1]]["secondary"]),
                ),
                credit,
            ]
        )
        finding += (
            f" Client limit: {case.secondary_metric} {case.secondary_operator} "
            f"{case.secondary_limit_pct if case.secondary_limit_pct is not None else 'unset'}%."
        )
        output.append(
            {
                "status": "analyzed",
                "comparison_id": comparison_id,
                "arms": arms,
                "varied": varied,
                "held_fixed": held,
                "finding": finding,
            }
        )
        if len(changes) > 1:
            confounded.append((changes, rows))

    # Follow-up tests that answer a question the evidence leaves open.
    for changes, rows in confounded:
        if len(output) >= config.MAX_COMPARISONS:
            break
        language = next((c for c in changes if c.startswith("ad copy language")), None)
        if language is None:
            continue
        output.append(
            {
                "status": "proposed",
                "comparison_id": None,
                "arms": ["current creative", "language-only variant"],
                "varied": [language],
                "held_fixed": [
                    "audience",
                    "placement",
                    "media asset",
                    "offer",
                    "destination",
                    "CTA label",
                    "spend per arm",
                ],
                "decision_rule": (
                    f"Switch only if the language-only variant lowers cost per "
                    f"{case.success_event.replace('_', ' ')} and {case.secondary_metric} stays "
                    f"{case.secondary_operator} {case.secondary_limit_pct}% once both arms settle."
                ),
                **_test_terms(case, evidence),
            }
        )

    # Asset-specific follow-up: when the inspected artwork cannot run as-is and
    # the request allows no crop, the next step is a corrected creative.
    crop = _crop_percent(case)
    if crop is None:
        for ad in evidence.ads:
            note = creative.annotation_for(str(ad.get("media_path") or ""))
            if note is None or not note.address_city:
                continue
            if not any(
                _address_conflicts(note, evidence.scope_by_id(str(s["scope_id"])))
                for s in evidence.scopes
                if s.get("eligible") == 1
            ):
                continue
            if len(output) >= config.MAX_COMPARISONS:
                break
            output.append(
                {
                    "status": "proposed",
                    "comparison_id": None,
                    "arms": ["current full artwork", "corrected-location artwork"],
                    "varied": ["storefront artwork and printed address"],
                    "held_fixed": [
                        "audience",
                        "placement",
                        "copy",
                        "CTA label",
                        "offer",
                        "spend per arm",
                    ],
                    "decision_rule": (
                        "Run the corrected artwork only if it lowers cost per confirmed outcome "
                        f"and {case.secondary_metric} stays {case.secondary_operator} "
                        f"{case.secondary_limit_pct}% once both arms settle."
                    ),
                    **_test_terms(case, evidence),
                }
            )
            break

    # The request may ask for a test proposal that the completed evidence does
    # not already supply. Propose exactly one, grounded in served creative.
    if config.ASKS_FOR_TEST.search(case.question) and len(output) < config.MAX_COMPARISONS:
        if not any(entry.get("status") == "proposed" for entry in output):
            draft = config.DRAFT_QUESTION.search(case.question)
            if draft is not None:
                quoted = _first_line(draft.group(1), 180)
                output.append(
                    {
                        "status": "proposed",
                        "comparison_id": None,
                        "arms": ["current approved creative", "draft variant from the request"],
                        "varied": [f"the element the draft question names: {quoted}"],
                        "held_fixed": [
                            "audience",
                            "placement",
                            "media asset",
                            "offer",
                            "destination",
                            "CTA label",
                            "spend per arm",
                        ],
                        "decision_rule": (
                            "The draft test is awaiting approval, so it does not change today's "
                            f"spend; adopt the variant only if it lowers cost per "
                            f"{case.success_event.replace('_', ' ')} and {case.secondary_metric} "
                            f"stays {case.secondary_operator} {case.secondary_limit_pct}% once "
                            "both arms settle."
                        ),
                        "note": "Draft question quoted from the request; no result exists by the cutoff.",
                        **_test_terms(case, evidence),
                    }
                )
            else:
                ad = None
                for candidate in sorted(evidence.candidates, key=lambda c: (c.scope_id, c.ad_id)):
                    if candidate.ad_source == "campaign" and candidate.delivery_ids:
                        ad = evidence.ad_by_id(candidate.ad_id)
                        if ad is not None:
                            break
                tested: list[str] = []
                for comparison_id in comparison_ids:
                    rows_for = [
                        c for c in evidence.comparisons if str(c.get("comparison_id")) == comparison_id
                    ]
                    tested.extend(_comparison_changes(evidence, rows_for))
                cta_value = str((ad or {}).get("cta") or "").strip()
                copy_value = _first_line((ad or {}).get("ad_copy"), 90)
                if ad is not None and (any(t.startswith("CTA") for t in tested) or not cta_value):
                    element, current = "opening line", copy_value
                else:
                    element, current = "CTA label", _clip(cta_value, 40)
                if ad is not None and current:
                    held = [
                        "audience",
                        "placement",
                        "media asset",
                        "offer",
                        "destination",
                        "spend per arm",
                    ]
                    tested_clean = [t for t in dict.fromkeys(tested) if t]
                    held.extend(tested_clean)
                    output.append(
                        {
                            "status": "proposed",
                            "comparison_id": None,
                            "arms": ["current approved creative", f"single {element} variant"],
                            "varied": [f"{element} only (control keeps '{current}')"],
                            "held_fixed": held,
                            "decision_rule": (
                                f"Adopt the variant only if it lowers cost per "
                                f"{case.success_event.replace('_', ' ')} and "
                                f"{case.secondary_metric} stays {case.secondary_operator} "
                                f"{case.secondary_limit_pct}% once both arms settle; otherwise keep "
                                f"the current {element}."
                            ),
                            "note": (
                                f"Seeded from {ad.get('ad_id')}; the completed comparison already "
                                "used the other isolated element, so this test varies one element only."
                            ),
                            **_test_terms(case, evidence),
                        }
                    )

    return output


# --------------------------------------------------------------------------
# Step 5: evidence references
# --------------------------------------------------------------------------


def _outcome_detail(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle,
    candidate: evidence_mod.Candidate,
    report_id: str,
) -> str:
    event = case.success_event.replace("_", " ")
    row = next((o for o in evidence.outcomes if str(o.get("report_id")) == report_id), None)
    if row is not None:
        delivery = str(row.get("delivery_id"))
        count = metrics.safe_float(row.get("count"))
        if count is None:
            return (
                f"Report for {delivery} has no count yet"
                + (f"; settles on {row.get('settles_on')}" if row.get("settles_on") else "")
                + "."
            )
        return (
            f"{count:g} confirmed {event} outcome(s) for {delivery}, "
            f"reported {row.get('reported_on')}."
        )
    if candidate.outcomes_reported:
        return (
            f"{candidate.settled_outcomes:g} confirmed {event} outcome(s) across "
            f"{len(candidate.delivery_ids)} delivery(ies), latest report {candidate.latest_outcome_on}."
        )
    return f"No settled {event} report was available by {case.as_of.isoformat()}."


def _secondary_detail(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle,
    candidate: evidence_mod.Candidate,
    report_id: str,
) -> str:
    row = next((s for s in evidence.secondaries if str(s.get("report_id")) == report_id), None)
    if row is not None:
        delivery = str(row.get("delivery_id"))
        numerator = metrics.safe_float(row.get("numerator"))
        denominator = metrics.safe_float(row.get("denominator"))
        if numerator is None:
            return (
                f"{case.secondary_metric} audit for {delivery} is pending"
                + (f" with denominator {denominator:g}" if denominator is not None else "")
                + (f"; settles on {row.get('settles_on')}" if row.get("settles_on") else "")
                + "."
            )
        value = metrics.percent(numerator, denominator)
        return (
            f"{numerator:g}/{denominator:g} = {value:.2f}% for {case.secondary_metric} in "
            f"{delivery}, reported {row.get('reported_on')}."
        )
    if candidate.secondary_status == metrics.STATUS_CONFIRMED:
        return (
            f"{candidate.secondary_numerator:g}/{candidate.secondary_denominator:g} = "
            f"{candidate.secondary_value:.2f}% for {case.secondary_metric}."
        )
    return f"{case.secondary_metric} was not usable at the cutoff."


def evidence_refs_for(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle,
    allocations: list[Allocation],
) -> list[dict[str, Any]]:
    """One ``{source_id, detail}`` per record actually relied on."""
    refs: list[dict[str, Any]] = []
    seen: set[str] = set()
    booking = _booking(case, evidence)
    if booking is not None and allocations:
        return _booking_refs(case, evidence, booking)

    def add(source_id: Any, detail: str) -> None:
        key = str(source_id or "")
        if not key or key in seen:
            return
        seen.add(key)
        refs.append({"source_id": key, "detail": _clip(detail, 320)})

    add(
        case.case_id,
        f"Budget ${case.budget_usd:.2f}; objective {case.objective}; "
        f"{case.secondary_metric} {case.secondary_operator} {case.secondary_limit_pct}% at cutoff "
        f"{case.as_of.isoformat()}.",
    )
    if evidence.brief is not None:
        add(case.campaign_id, f"Campaign brief used: {evidence.brief.file}.")

    funded = {a.scope_id for a in allocations}
    for scope_id in sorted(funded):
        scope = evidence.scope_by_id(scope_id)
        if scope:
            add(
                scope_id,
                f"Scope {scope.get('region')} / {scope.get('platform')} {scope.get('channel')} "
                f"eligible={scope.get('eligible')} cap ${metrics.money(scope.get('max_spend_usd'))}.",
            )

    rows = _funded_rows(evidence, allocations)
    for allocation, candidate, ad, scope in rows:
        ad_detail = f"Creative copy: {_first_line(ad.get('ad_copy'))}"
        note = creative.annotation_for(str(ad.get("media_path") or ""))
        if note is not None:
            ad_detail = (
                f"Inspected asset {note.media_path} (sha256 verified): {note.summary} "
                f"Copy: {_first_line(ad.get('ad_copy'), 80)}"
            )
        add(candidate.ad_id, ad_detail)
        for report_id in candidate.outcome_report_ids:
            add(report_id, _outcome_detail(case, evidence, candidate, report_id))
        for report_id in candidate.secondary_report_ids:
            add(report_id, _secondary_detail(case, evidence, candidate, report_id))
        if candidate.limit_id:
            add(
                candidate.limit_id,
                f"Cap ${candidate.ad_cap_usd} for {candidate.ad_id} in {candidate.scope_id}"
                + (f": {candidate.limit_reason}" if candidate.limit_reason else "."),
            )

    # Rejected candidates that explain the decision (bounded).
    rejected = 0
    for candidate in sorted(
        evidence.candidates, key=lambda c: (c.scope_id, c.ad_id)
    ):
        if (candidate.ad_id, candidate.scope_id) in {
            (a.ad_variant_id, a.scope_id) for a in allocations
        }:
            continue
        ok, reason = _fundable(case, candidate, evidence)
        if ok or rejected >= 3:
            continue
        if reason.startswith("secondary") or reason == "no_positive_cap":
            for report_id in candidate.secondary_report_ids[:1]:
                add(
                    report_id,
                    f"Rejected {candidate.ad_id}/{candidate.scope_id}: {reason}. "
                    + _secondary_detail(case, evidence, candidate, report_id),
                )
            rejected += 1

    for comparison_id in sorted({str(c.get("comparison_id")) for c in evidence.comparisons}):
        rows_for = [c for c in evidence.comparisons if str(c.get("comparison_id")) == comparison_id]
        changes = _comparison_changes(evidence, rows_for)
        add(
            comparison_id,
            "Completed comparison, varied: " + ("; ".join(changes) if changes else "full ads") + ".",
        )

    for allocation, candidate, ad, scope in rows:
        for segment in sorted(
            (
                s
                for s in evidence.segments
                if str(s.get("delivery_id")) in set(candidate.delivery_ids)
            ),
            key=lambda s: str(s.get("segment_report_id")),
        ):
            add(
                str(segment.get("segment_report_id")),
                f"Video segment {creative.segment_window(segment)}: "
                f"{metrics.safe_int(segment.get('playbacks_at_end')) or 0}/"
                f"{metrics.safe_int(segment.get('playbacks_at_start')) or 0} playbacks, "
                f"{metrics.safe_int(segment.get('cta_clicks')) or 0} CTA clicks.",
            )

    return refs


# --------------------------------------------------------------------------
# Step 6: rationale
# --------------------------------------------------------------------------


def _candidate_label(candidate: evidence_mod.Candidate) -> str:
    return f"{candidate.ad_id} in {candidate.scope_id}"


def rationale_text(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle,
    plan: Plan,
) -> str:
    """One short paragraph: goal, budget, limit, uncertainty, and what changes it."""
    terms = _terms(case)
    pieces: list[str] = []
    booking = _booking(case, evidence)
    if booking is not None and plan.allocations:
        return _booking_rationale(case, evidence, booking, plan)
    if booking is None:
        menu = bookings.parse(case)
        if menu is not None and not plan.allocations:
            _, rejected = bookings.evaluate(case, evidence)
            detail = "; ".join(f"{o.label}: {reason}" for o, reason in rejected)
            return security.clip_text(
                "Objective "
                + case.objective.replace("_", " ")
                + f" with ${case.budget_usd:.2f} at the {case.as_of.isoformat()} cutoff. "
                + f"No booking option can be taken -- {detail}. The full "
                + f"${case.budget_usd:.2f} stays unallocated because the menu is fixed and "
                + "cannot be prorated; a revised option table or a different cap would change this.",
                config.MAX_RATIONALE_CHARS - 2,
            )
    limit = (
        f"{case.secondary_metric} {case.secondary_operator} {case.secondary_limit_pct}%"
        if case.secondary_limit_pct is not None
        else f"{case.secondary_metric} limit not stated"
    )
    pieces.append(
        f"Objective {case.objective.replace('_', ' ')} with ${case.budget_usd:.2f} at the "
        f"{case.as_of.isoformat()} cutoff and a {limit} limit."
    )

    if not plan.allocations:
        reasons: list[str] = []
        creative_blocked = False
        for candidate in sorted(evidence.candidates, key=lambda c: (c.scope_id, c.ad_id)):
            ok, reason = _fundable(case, candidate, evidence)
            if ok:
                continue
            if reason == "scope_ineligible":
                reasons.append(f"{candidate.scope_id} is not eligible")
            elif reason == "no_positive_cap":
                reasons.append(
                    f"{_candidate_label(candidate)} has no positive spend cap"
                    + (f" ({candidate.limit_reason})" if candidate.limit_reason else "")
                )
            elif reason.startswith("secondary"):
                reasons.append(f"{_candidate_label(candidate)} cannot show the secondary limit is met")
            elif reason == "creative_address_mismatch":
                creative_blocked = True
                reasons.append(
                    f"{candidate.scope_id} uses artwork with another market's printed address"
                )
            elif reason == "peer_ad":
                reasons.append("peer ads are benchmarks, not client placements")
            if len(reasons) >= 3:
                break
        if not evidence.candidates:
            reasons.append("no ad/scope delivery evidence survived the cutoff")
        detail = "; ".join(dict.fromkeys(reasons)) if reasons else "no placement cleared every gate"
        pieces.append(
            f"No ad was funded: {detail}. The full ${case.budget_usd:.2f} stays unallocated "
            "rather than being spent without evidence that the primary and secondary targets hold."
        )
        if creative_blocked:
            pieces.append(
                "The creative, not the media math, is the blocker here: a corrected artwork or an "
                "approved crop ending above the printed address block would make the eligible "
                "placement runnable."
            )
    else:
        funded_rows = _funded_rows(evidence, plan.allocations)
        for allocation, candidate, ad, scope in funded_rows[:2]:
            if case.objective == OBJECTIVE_NET:
                net, projected, _ = _net_for(terms, candidate)
                basis = (
                    f"projected net ${net:.2f}"
                    + (f" on {projected} projected outcomes" if projected is not None else "")
                    if net is not None
                    else "net value unavailable"
                )
            elif case.objective == OBJECTIVE_COUNT:
                basis = f"{candidate.settled_outcomes:g} confirmed outcomes"
            else:
                basis = (
                    f"${candidate.primary_value:.2f} per confirmed outcome"
                    if candidate.primary_value is not None
                    else "cost per outcome unavailable"
                )
            bounds = _bounded_pending(case, candidate)
            if candidate.secondary_status == metrics.STATUS_CONFIRMED:
                secondary = (
                    f"{candidate.secondary_numerator:g}/{candidate.secondary_denominator:g} = "
                    f"{candidate.secondary_value:.2f}%, inside the {case.secondary_operator} "
                    f"{case.secondary_limit_pct}% limit"
                )
            elif bounds is not None:
                secondary = (
                    f"{case.secondary_metric} audit pending, worst case "
                    f"{bounds['worst_case']:.2f}% inside the {bounds['operator']} "
                    f"{bounds['limit']:.2f}% limit"
                )
            else:
                secondary = f"{case.secondary_metric} status {candidate.secondary_status}"
            note = creative.annotation_for(str(ad.get("media_path") or ""))
            crop = _crop_percent(case)
            creative_clause = ""
            if note is not None and _address_conflicts(note, scope):
                if creative.crop_removes_address(note, crop):
                    creative_clause = (
                        f"; it may go live only with the approved top-{crop}% crop, which removes "
                        f"the printed {note.address_city} address"
                    )
                else:
                    creative_clause = (
                        f"; its artwork still prints {note.address_city}, so corrected artwork is "
                        "needed before launch"
                    )
            pieces.append(
                f"Fund {candidate.ad_id} in {candidate.scope_id} with ${allocation.allocation_usd:.2f} "
                f"({basis}; {secondary}{creative_clause})"
            )
        if len(funded_rows) > 2:
            pieces.append(f"{len(funded_rows) - 2} further placement(s) are funded within their caps")
        if plan.unallocated_budget_usd > 0.004:
            pieces.append(
                f"${plan.unallocated_budget_usd:.2f} stays unallocated because the remaining "
                "eligible placements are already at their caps or fail the limit"
            )

    # Pending / bounded uncertainty.
    funded_pairs = {(a.ad_variant_id, a.scope_id) for a in plan.allocations}
    pending = sorted(
        (c for c in evidence.candidates if c.secondary_status == metrics.STATUS_PENDING),
        key=lambda c: (c.scope_id, c.ad_id),
    )
    if pending:
        lead = pending[0]
        bounds = _bounded_pending(case, lead)
        if bounds is not None:
            funded_now = (lead.ad_id, lead.scope_id) in funded_pairs
            if bounds["passes_worst_case"]:
                change = (
                    f"A settled audit adding more than {bounds['tolerable_additional']} misroute(s) "
                    f"would break the limit and withdraw the placement."
                )
            else:
                change = (
                    f"A settled audit adding no more than {bounds['tolerable_additional']} misroute(s) "
                    f"would bring it inside the limit and make it eligible."
                )
            pieces.append(
                f"{lead.ad_id} in {lead.scope_id} has a pending {case.secondary_metric} audit over a "
                f"fixed denominator of {bounds['denominator']:g} ({bounds['observed']} observed in "
                f"{bounds['adjudicated']} adjudicated checks, {bounds['unresolved']} unresolved): "
                f"best case {bounds['best_case']:.2f}%, worst case {bounds['worst_case']:.2f}% "
                f"against the {bounds['operator']} {bounds['limit']:.2f}% limit. It is "
                f"{'funded' if funded_now else 'held back'} because the worst case "
                f"{'is inside' if bounds['passes_worst_case'] else 'breaks'} the limit, tolerating "
                f"{bounds['tolerable_additional']} further event(s); pending work is not counted as a "
                f"pass. {change}"
            )
        else:
            pieces.append(
                f"{lead.ad_id} in {lead.scope_id} has a pending secondary report with no bounded "
                "definition in the request, so it cannot be treated as a pass; it would need to "
                "settle at or inside the limit to change this plan."
            )
    if evidence.flags:
        pieces.append("Evidence flags: " + ", ".join(evidence.flags[:4]) + ".")

    text = " ".join(pieces)
    return security.clip_text(text, config.MAX_RATIONALE_CHARS - 2)
