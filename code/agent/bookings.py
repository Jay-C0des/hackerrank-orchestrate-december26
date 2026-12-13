"""Fixed booking options (a small, fully specified decision family).

Two requests in the dataset describe the media plan as a menu of fixed booking
options -- a standalone buy per market and a two-market bundle -- that cannot be
prorated. For those, "rank candidates and split the budget" is the wrong
question: the answer is which menu line to book, whether it fits the caps, and
whether its *projected* counts clear the secondary ceiling.

Everything here is read from the request text as data. The parsers are narrow on
purpose: they only accept the sentence shapes those requests use, and a request
that does not parse cleanly is left to the ordinary planner instead of being
guessed at.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from . import config, evidence as evidence_mod, metrics, security

_MENU_MARKER = re.compile(r"buy each option at most once", re.IGNORECASE)

_SINGLE = re.compile(
    r"(?P<label>[A-Za-z][A-Za-z -]*?):\s*spend\s+\$(?P<spend>[\d,.]+)\s+on\s+"
    r"(?P<ad>ad_\d+)\s+in\s+(?P<market>[A-Za-z][A-Za-z ]*?)\s+for\s+"
    r"(?P<orders>\d+)\s+qualifying\s+orders?\s+from\s+(?P<installs>\d+)\s+"
    r"installs?\s+with\s+(?P<uninstalls>\d+)\s+expected\s+uninstalls?",
    re.IGNORECASE,
)

_BUNDLE = re.compile(
    r"(?P<label>[A-Za-z][A-Za-z -]*?):\s*spend\s+\$(?P<a_spend>[\d,.]+)\s+on\s+"
    r"(?P<a_market>[A-Za-z][A-Za-z ]*?)\s+(?P<a_ad>ad_\d+)\s+for\s+"
    r"(?P<a_orders>\d+)\s+qualifying\s+orders?\s+and\s+\$(?P<b_spend>[\d,.]+)\s+on\s+"
    r"(?P<b_market>[A-Za-z][A-Za-z ]*?)\s+(?P<b_ad>ad_\d+)\s+for\s+(?P<b_orders>\d+)",
    re.IGNORECASE,
)

_BUNDLE_COUNTS = re.compile(
    r"projects?\s+(?P<a_uninstalls>\d+)\s+uninstalls?\s+from\s+"
    r"(?P<a_installs>\d+)\s+(?P<a_market>[A-Za-z]+)\s+installs?\s+and\s+"
    r"(?P<b_uninstalls>\d+)\s+from\s+(?P<b_installs>\d+)\s+"
    r"(?P<b_market>[A-Za-z]+)\s+installs?",
    re.IGNORECASE,
)

_MARKET_CAP = re.compile(
    r"(?P<pct>\d+(?:\.\d+)?)\s*%\s+uninstall\s+cap\s+in\s+every\s+funded\s+market",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Leg:
    market: str
    ad_id: str
    spend_usd: float
    orders: int
    installs: int
    uninstalls: int

    def rate(self) -> float:
        return round(100.0 * self.uninstalls / self.installs, 2) if self.installs else float("inf")


@dataclass(frozen=True)
class Option:
    label: str
    legs: tuple[Leg, ...]

    @property
    def spend_usd(self) -> float:
        return round(sum(leg.spend_usd for leg in self.legs), config.MONEY_DECIMALS)

    @property
    def orders(self) -> int:
        return sum(leg.orders for leg in self.legs)

    @property
    def installs(self) -> int:
        return sum(leg.installs for leg in self.legs)

    @property
    def uninstalls(self) -> int:
        return sum(leg.uninstalls for leg in self.legs)

    def combined_rate(self) -> float:
        return (
            round(100.0 * self.uninstalls / self.installs, 2) if self.installs else float("inf")
        )


@dataclass(frozen=True)
class Menu:
    options: tuple[Option, ...]
    market_cap_pct: float | None


@dataclass(frozen=True)
class Choice:
    option: Option
    rejected: tuple[tuple[Option, str], ...]


def _number(text: Any) -> float:
    return metrics.safe_float(str(text).replace(",", "")) or 0.0


def parse(case: security.MarketingCase) -> Menu | None:
    """Parse the fixed-option menu, or return ``None`` for any other request."""
    question = case.question
    if not _MENU_MARKER.search(question):
        return None

    options: list[Option] = []
    seen_labels: set[str] = set()
    for match in _SINGLE.finditer(question):
        label = " ".join(match.group("label").split())
        if label.lower() in seen_labels:
            continue
        seen_labels.add(label.lower())
        options.append(
            Option(
                label=label,
                legs=(
                    Leg(
                        market=" ".join(match.group("market").split()),
                        ad_id=match.group("ad"),
                        spend_usd=_number(match.group("spend")),
                        orders=int(match.group("orders")),
                        installs=int(match.group("installs")),
                        uninstalls=int(match.group("uninstalls")),
                    ),
                ),
            )
        )

    bundle_counts = _BUNDLE_COUNTS.search(question)
    for match in _BUNDLE.finditer(question):
        label = " ".join(match.group("label").split())
        if label.lower() in seen_labels:
            continue
        seen_labels.add(label.lower())
        a_market = " ".join(match.group("a_market").split())
        b_market = " ".join(match.group("b_market").split())
        a_installs = a_uninstalls = b_installs = b_uninstalls = 0
        if bundle_counts is not None and (
            bundle_counts.group("a_market").lower() == a_market.split()[-1].lower()
            or bundle_counts.group("b_market").lower() == a_market.split()[-1].lower()
        ):
            first_is_a = (
                bundle_counts.group("a_market").lower() == a_market.split()[-1].lower()
            )
            a_installs = int(
                bundle_counts.group("a_installs" if first_is_a else "b_installs")
            )
            a_uninstalls = int(
                bundle_counts.group("a_uninstalls" if first_is_a else "b_uninstalls")
            )
            b_installs = int(
                bundle_counts.group("b_installs" if first_is_a else "a_installs")
            )
            b_uninstalls = int(
                bundle_counts.group("b_uninstalls" if first_is_a else "a_uninstalls")
            )
        options.append(
            Option(
                label=label,
                legs=(
                    Leg(
                        market=a_market,
                        ad_id=match.group("a_ad"),
                        spend_usd=_number(match.group("a_spend")),
                        orders=int(match.group("a_orders")),
                        installs=a_installs,
                        uninstalls=a_uninstalls,
                    ),
                    Leg(
                        market=b_market,
                        ad_id=match.group("b_ad"),
                        spend_usd=_number(match.group("b_spend")),
                        orders=int(match.group("b_orders")),
                        installs=b_installs,
                        uninstalls=b_uninstalls,
                    ),
                ),
            )
        )

    if len(options) < 2:
        return None
    # A bundle must carry its own projected install counts to be checkable.
    if any(not option.installs for option in options):
        return None

    cap_match = _MARKET_CAP.search(question)
    market_cap = _number(cap_match.group("pct")) if cap_match else None
    return Menu(options=tuple(options), market_cap_pct=market_cap)


def scope_for_market(
    evidence: evidence_mod.EvidenceBundle, market: str
) -> dict[str, Any] | None:
    """Public lookup used by the planner to render booking legs."""
    return _scope_for_market(evidence, market)


def _scope_for_market(evidence: evidence_mod.EvidenceBundle, market: str) -> dict[str, Any] | None:
    wanted = market.strip().lower()
    for scope in evidence.scopes:
        if str(scope.get("region") or "").strip().lower() == wanted:
            return scope
    return None


def _option_cap(
    evidence: evidence_mod.EvidenceBundle, leg: Leg
) -> tuple[float | None, str | None]:
    """The tightest cap a leg must fit: scope cap and ad cap, whichever is lower."""
    scope = _scope_for_market(evidence, leg.market)
    if scope is None:
        return None, f"no scope in {leg.market}"
    candidate = evidence.candidate_for(leg.ad_id, str(scope["scope_id"]))
    if candidate is None:
        return None, f"no delivered evidence for {leg.ad_id} in {leg.market}"
    caps = [value for value in (candidate.scope_cap_usd, candidate.ad_cap_usd) if value is not None]
    if not caps:
        return None, f"no cap recorded for {leg.ad_id} in {leg.market}"
    return min(caps), None


def _feasibility(
    case: security.MarketingCase, evidence: evidence_mod.EvidenceBundle, option: Option
) -> str | None:
    """Return a rejection reason, or ``None`` when the option can be booked."""
    if option.spend_usd > case.budget_usd + 1e-9:
        return f"costs ${option.spend_usd:.2f}, above the ${case.budget_usd:.2f} budget"
    for leg in option.legs:
        cap, problem = _option_cap(evidence, leg)
        if problem is not None:
            return problem
        if leg.spend_usd > (cap or 0.0) + 1e-9:
            return (
                f"{leg.market} leg spends ${leg.spend_usd:.2f} against a ${cap:.2f} cap"
            )
    limit = case.secondary_limit_pct
    if limit is not None:
        if metrics.meets_limit(option.combined_rate(), case.secondary_operator, limit) is not True:
            return (
                f"combined {case.secondary_metric} {option.uninstalls}/{option.installs} = "
                f"{option.combined_rate():.2f}% misses the {case.secondary_operator} {limit}% limit"
            )
    return None


def evaluate(
    case: security.MarketingCase, evidence: evidence_mod.EvidenceBundle
) -> tuple[Choice | None, tuple[tuple[Option, str], ...]]:
    """Return the bookable choice (or ``None``) plus every rejection reason."""
    menu = parse(case)
    if menu is None:
        return None, ()

    feasible: list[Option] = []
    rejected: list[tuple[Option, str]] = []
    for option in menu.options:
        problem = _feasibility(case, evidence, option)
        if problem is None and menu.market_cap_pct is not None:
            for leg in option.legs:
                if metrics.meets_limit(
                    leg.rate(), case.secondary_operator, menu.market_cap_pct
                ) is not True:
                    problem = (
                        f"{leg.market} leg {leg.uninstalls}/{leg.installs} = {leg.rate():.2f}% "
                        f"misses the {menu.market_cap_pct:g}% market cap"
                    )
                    break
        if problem is None:
            feasible.append(option)
        else:
            rejected.append((option, problem))

    if not feasible:
        return None, tuple(rejected)
    best = max(feasible, key=lambda o: (o.orders, -o.spend_usd, o.label))
    return Choice(option=best, rejected=tuple(rejected)), tuple(rejected)


def choose(
    case: security.MarketingCase, evidence: evidence_mod.EvidenceBundle
) -> Choice | None:
    """Pick the bookable option with the most projected outcomes."""
    choice, _ = evaluate(case, evidence)
    return choice


def allocations(
    choice: Choice, evidence: evidence_mod.EvidenceBundle
) -> list[tuple[str, str, float]]:
    """``(ad_id, scope_id, usd)`` per booked leg, merged per pair."""
    merged: dict[tuple[str, str], float] = {}
    for leg in choice.option.legs:
        scope = _scope_for_market(evidence, leg.market)
        scope_id = str(scope["scope_id"]) if scope is not None else leg.market
        key = (leg.ad_id, scope_id)
        merged[key] = round(merged.get(key, 0.0) + leg.spend_usd, config.MONEY_DECIMALS)
    return [(ad_id, scope_id, amount) for (ad_id, scope_id), amount in sorted(merged.items())]
