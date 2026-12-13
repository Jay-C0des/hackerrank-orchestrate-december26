"""Allocation strategy -- STUBS ONLY.

Everything a plan needs has already been retrieved and measured in
``evidence.py``. This module is where *judgement* lives, and it is deliberately
unfinished: each step below is a typed function with a docstring describing the
inputs, the output shape and the rule you are expected to implement.

While ``PLANNER_IMPLEMENTED`` is ``False``, :func:`plan_case` returns the
conservative fallback plan: no funded placements, the whole budget left
unallocated, and an explanation. That keeps the pipeline runnable and the output
contract valid while you build the strategy.

Read ``dataset/output_json.md`` before filling anything in: every ``*_json``
column is an array of objects, ``null`` means "cannot report", and ``0`` means a
measured zero.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import config, evidence as evidence_mod, security

# Flip this to True only once every stub below has a real implementation.
PLANNER_IMPLEMENTED = False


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
# Step 0: orchestration
# --------------------------------------------------------------------------


def plan_case(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle,
) -> Plan:
    """Turn one evidence bundle into one plan.

    Steps to wire up, in order:

    1. :func:`select_allocations` -- which (ad, scope) pairs to fund and how
       much, respecting eligibility, spend caps and the budget.
    2. :func:`decision_metrics_for` -- the primary/secondary numbers that
       justify each funded placement, with honest statuses.
    3. :func:`creative_recommendations` -- what to keep, edit or make.
    4. :func:`comparisons_for` -- completed tests to cite, or a proposed A/B
       design with arms, varied/held-fixed lists and a decision rule.
    5. :func:`evidence_refs_for` -- one ``{"source_id", "detail"}`` per source
       actually relied on.
    6. :func:`rationale_text` -- a short explanation tying the plan to the
       goal, the budget and the secondary limit.

    TODO(you): delete the early return below and uncomment the composition
    once the stubs raise nothing. Set ``PLANNER_IMPLEMENTED = True`` at the same
    time so the guard in :func:`main.run` agrees.
    """
    if not PLANNER_IMPLEMENTED:
        return fallback_plan(
            case,
            evidence,
            reason="planner not implemented yet (skeleton session)",
        )

    # TODO(you): implement the six steps, then return a real Plan.
    raise NotImplementedError("set PLANNER_IMPLEMENTED only after filling the stubs")


def fallback_plan(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle | None,
    *,
    reason: str,
) -> Plan:
    """Conservative row used while stubbed, and whenever a case fails.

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

    Inputs available on the bundle:

    * ``evidence.candidates`` -- one row per ad/scope with ``eligible``,
      ``spend_usd``, ``settled_outcomes``, ``primary_value`` (cost per outcome),
      ``secondary_value``, ``secondary_status``, ``secondary_meets_limit`` and
      ``cap_usd`` (from ``ad_limits``).
    * ``evidence.eligible_scopes`` -- scopes with ``eligible == 1`` and their
      ``max_spend_usd`` caps.
    * ``case.budget_usd`` -- the client's budget; ``case.objective`` is one of
      ``cost_per_outcome``, ``net_value`` or ``max_confirmed_outcomes``.

    Rules the plan must respect (from the problem statement):

    * Never fund an ineligible scope or an ad/scope pair whose recorded cap is 0.
    * Never exceed ``cap_usd`` on a pair; never exceed the client budget.
    * Exclude pairs whose secondary metric misses the client limit
      (``secondary_meets_limit is False``), and do not treat ``pending`` as a
      pass -- say why in the rationale.
    * Leave unsupported budget unallocated and explain what would change it.

    Returns: a list of :class:`Allocation`, one per funded placement.

    TODO(you): implement. Suggested order: filter, rank by the objective, then
    fill greedily up to each cap and stop at the budget.
    """
    raise NotImplementedError("TODO(you): implement allocation selection")


# --------------------------------------------------------------------------
# Step 2: decision metrics
# --------------------------------------------------------------------------


def decision_metrics_for(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle,
    allocations: list[Allocation],
) -> list[dict[str, Any]]:
    """Build the ``decision_metrics_json`` array for the funded placements.

    Shape (see ``dataset/output_json.md``)::

        {"ad_variant_id": "ad_12", "scope": {"scope_id": "scope_110"},
         "primary":   {"name": "cost_per_outcome", "value": 9.0, "unit": "USD", "status": "confirmed"},
         "secondary": {"name": "...", "value": 4.0, "unit": "percent", "status": "confirmed",
                       "operator": "<=", "limit": 10.0, "meets_limit": True}}

    Use :mod:`agent.metrics` helpers so statuses stay consistent:

    * ``metrics.cost_per_outcome(spend, outcomes)`` for the primary value.
    * ``metrics.coverage_status(...)`` for settled vs pending vs partial.
    * ``metrics.secondary_block(...)`` for the secondary object; it reports
      ``meets_limit = null`` unless the value is confirmed.

    TODO(you): implement.
    """
    raise NotImplementedError("TODO(you): implement decision metrics")


# --------------------------------------------------------------------------
# Step 3: creative recommendations
# --------------------------------------------------------------------------


def creative_recommendations(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle,
    allocations: list[Allocation],
) -> list[dict[str, Any]]:
    """Say what to keep, edit or make, with the element and its evidence.

    Shape: ``{"ad_variant_id", "element", "proposed_change", "reference"}``
    where ``reference`` carries a timestamp (``00:03-00:04``), an image detail
    or an exact line of copy, and the matching ``source_id`` is cited in
    ``evidence_refs_json``.

    Useful inputs: ``evidence.ads`` (``ad_copy``, ``cta``, ``media_path``,
    ``ad_source`` = campaign or peer), ``evidence.segments`` (start/end ms,
    playbacks, CTA clicks) and ``evidence.comparisons`` (what was tested).
    Use ``retrieval.resolve_media_path`` before reading any media file.

    TODO(you): implement. Keep every claim traceable to a record.
    """
    raise NotImplementedError("TODO(you): implement creative recommendations")


# --------------------------------------------------------------------------
# Step 4: comparisons
# --------------------------------------------------------------------------


def comparisons_for(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle,
) -> list[dict[str, Any]]:
    """Cite completed tests, or propose a new A/B design.

    Completed test (``status = "analyzed"``): use the recorded
    ``comparison_id`` and ``arm_id`` values from ``evidence.comparisons``,
    list what ``varied`` and what was ``held_fixed``, and put the two-arm
    result in ``finding``. Only give an element credit when the comparison
    isolates it.

    Proposed test (``status = "proposed"``, ``comparison_id = null``): short
    arm names, what changes, what stays fixed, and a ``decision_rule`` naming
    the result that would change the plan. When the request gives test prices,
    add ``estimated_cost_usd`` for both arms plus fees, ``available_for_test_usd``
    (rollout budget subtracted) and ``fits_budget``; add ``fits_deadline`` only
    when the request gives a date for the result.

    TODO(you): implement.
    """
    raise NotImplementedError("TODO(you): implement comparisons")


# --------------------------------------------------------------------------
# Step 5: evidence references
# --------------------------------------------------------------------------


def evidence_refs_for(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle,
    allocations: list[Allocation],
) -> list[dict[str, Any]]:
    """One ``{"source_id", "detail"}`` per record actually relied on.

    Use the real IDs from ``evidence.source_ids()`` -- delivery, outcome-report,
    secondary-report, ad-limit, comparison, video-segment, scope and ad IDs --
    and keep ``detail`` to the single claim each source supports. Do not cite a
    record that was not retrieved by the cutoff.

    TODO(you): implement.
    """
    raise NotImplementedError("TODO(you): implement evidence references")


# --------------------------------------------------------------------------
# Step 6: rationale
# --------------------------------------------------------------------------


def rationale_text(
    case: security.MarketingCase,
    evidence: evidence_mod.EvidenceBundle,
    plan: Plan,
) -> str:
    """One short paragraph: goal, budget, secondary limit, and what would change it.

    Plain text only. ``output_writer`` neutralizes formula prefixes and clips
    the length, but keep it readable and specific. Mention pending evidence
    instead of presenting it as settled.

    TODO(you): implement.
    """
    raise NotImplementedError("TODO(you): implement the rationale")
