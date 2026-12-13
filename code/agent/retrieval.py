"""Case-scoped, cutoff-bounded retrieval.

Every query here is a module-level SQL constant with ``?`` placeholders. Each
one is filtered by ``as_of`` where the table carries a date, so the agent only
ever sees evidence that existed at the client's cutoff:

* deliveries  -> ``delivery_date <= as_of``
* outcomes / secondaries / segments -> ``reported_on <= as_of``
* spend limits -> ``effective_on <= as_of``
* A/B tests    -> ``reported_on <= as_of``

Rows are returned as plain dicts. No ORM, no dataclass validation of database
text: callers treat these strings as data and only use them for lookups or
rendering.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Sequence

from . import config, db, security

# --------------------------------------------------------------------------
# SQL constants (identifiers are literal; only values are bound)
# --------------------------------------------------------------------------
SQL_SCOPES = """
SELECT scope_id, case_id, country, region, audience, platform, channel,
       device, os, language, age_band, eligible, max_spend_usd
FROM case_scopes
WHERE case_id = ?
ORDER BY scope_id
"""

SQL_ADS_BY_CAMPAIGN = """
SELECT ad_id, campaign_id, ad_copy, cta, media_path, ad_source, brand
FROM ads
WHERE campaign_id = ?
ORDER BY ad_id
"""

SQL_DELIVERIES = """
SELECT delivery_id, scope_id, delivery_date, impressions, clicks, interactions,
       video_starts, spend_usd, ad_id
FROM delivery_report
WHERE scope_id IN ({placeholders}) AND delivery_date <= ?
ORDER BY delivery_id
"""

SQL_OUTCOMES = """
SELECT report_id, delivery_id, event, stage, count, reported_on, settles_on,
       measurement_definition
FROM outcome_reports
WHERE delivery_id IN ({placeholders}) AND reported_on <= ?
ORDER BY report_id
"""

SQL_SECONDARIES = """
SELECT report_id, delivery_id, metric, numerator, denominator, window_days,
       reported_on, settles_on
FROM secondary_reports
WHERE delivery_id IN ({placeholders}) AND reported_on <= ?
ORDER BY report_id
"""

SQL_LIMITS = """
SELECT limit_id, scope_id, ad_id, max_spend_usd, remaining_capacity, effective_on,
       reported_on, reason
FROM ad_limits
WHERE scope_id IN ({placeholders}) AND effective_on <= ? AND reported_on <= ?
ORDER BY limit_id
"""

SQL_AB_BY_DELIVERY = """
SELECT comparison_id, arm_id, delivery_id, assignment_method, changed_element,
       held_fixed, reported_on
FROM ab_tests
WHERE delivery_id IN ({placeholders}) AND reported_on <= ?
ORDER BY comparison_id, arm_id
"""

SQL_AB_BY_COMPARISON = """
SELECT comparison_id, arm_id, delivery_id, assignment_method, changed_element,
       held_fixed, reported_on
FROM ab_tests
WHERE comparison_id IN ({placeholders}) AND reported_on <= ?
ORDER BY comparison_id, arm_id
"""

SQL_SEGMENTS = """
SELECT segment_report_id, delivery_id, segment_start_ms, segment_end_ms,
       playbacks_at_start, playbacks_at_end, cta_clicks, reported_on
FROM video_segment_metrics
WHERE delivery_id IN ({placeholders}) AND reported_on <= ?
ORDER BY segment_report_id
"""

CAMPAIGN_ID_IN_BRIEF = re.compile(r"campaign_\d+")


# --------------------------------------------------------------------------
# Briefs (markdown files, read defensively)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Brief:
    campaign_id: str
    file: str  # repository-relative path, e.g. dataset/campaign_briefs/starbucks.md
    text: str


class BriefIndex:
    """All campaign briefs, loaded once from the constant briefs directory.

    The directory and its ``*.md`` pattern are constants. File names never come
    from request data; a brief is matched to a campaign by the campaign ID it
    states in its own text. Each file is size-checked before reading.
    """

    def __init__(self, briefs_dir: Path = config.BRIEFS_DIR) -> None:
        self.by_campaign: dict[str, Brief] = {}
        self.problems: list[str] = []
        try:
            relative_dir = briefs_dir.relative_to(config.ROOT).as_posix()
        except ValueError:
            self.problems.append("briefs directory is outside the repository")
            return
        try:
            names = sorted(p.name for p in briefs_dir.glob("*.md") if p.is_file())
        except OSError:
            self.problems.append("briefs directory could not be listed")
            return
        for name in names:
            relative = f"{relative_dir}/{name}"
            try:
                text = security.read_text_bounded(relative, max_bytes=config.MAX_BRIEF_BYTES)
            except security.SecurityError as exc:
                self.problems.append(f"{name}: {type(exc).__name__}")
                continue
            match = CAMPAIGN_ID_IN_BRIEF.search(text)
            if not match:
                self.problems.append(f"{name}: no campaign ID")
                continue
            campaign_id = match.group(0)
            # First file wins, so the mapping is stable regardless of order.
            self.by_campaign.setdefault(campaign_id, Brief(campaign_id, relative, text))

    def get(self, campaign_id: str) -> Brief | None:
        return self.by_campaign.get(campaign_id)


# --------------------------------------------------------------------------
# Case-scoped queries
# --------------------------------------------------------------------------


def _ids(rows: Iterable[dict[str, Any]], key: str) -> list[str]:
    """Collect unique IDs, sorted, so query order and output stay stable."""
    return sorted({row[key] for row in rows if row.get(key)})


def _batched_in(
    database: db.ReadOnlyDatabase, sql: str, values: Sequence[str], *cutoffs: str
):
    """Run ``sql`` once per batch of at most MAX_IN_LIST_ITEMS values.

    ``cutoffs`` are bound after the IN-list values, so a statement that filters
    on more than one date column (for example ``effective_on`` and
    ``reported_on``) passes the same cutoff twice.
    """
    rows: list[dict[str, Any]] = []
    for batch in db.chunked(values):
        statement = sql.format(placeholders=db.in_clause(len(batch)))
        rows.extend(database.query(statement, (*batch, *cutoffs)))
    return rows


class CaseRetrieval:
    """Retrieval for one case. Nothing outside the case's scopes is returned."""

    def __init__(self, case: security.MarketingCase, databases: db.DatabaseSet) -> None:
        self.case = case
        self.databases = databases
        self.cutoff = case.as_of.isoformat()

    # -- scopes and catalog ------------------------------------------------
    def scopes(self) -> list[dict[str, Any]]:
        return self.databases.get("scopes").query(SQL_SCOPES, (self.case.case_id,))

    def ads(self) -> list[dict[str, Any]]:
        return self.databases.get("ads").query(SQL_ADS_BY_CAMPAIGN, (self.case.campaign_id,))

    # -- performance -------------------------------------------------------
    def deliveries(self, scope_ids: Sequence[str]) -> list[dict[str, Any]]:
        if not scope_ids:
            return []
        return _batched_in(self.databases.get("deliveries"), SQL_DELIVERIES, scope_ids, self.cutoff)

    def outcomes(self, delivery_ids: Sequence[str]) -> list[dict[str, Any]]:
        if not delivery_ids:
            return []
        return _batched_in(self.databases.get("outcomes"), SQL_OUTCOMES, delivery_ids, self.cutoff)

    def secondaries(self, delivery_ids: Sequence[str]) -> list[dict[str, Any]]:
        if not delivery_ids:
            return []
        return _batched_in(self.databases.get("secondaries"), SQL_SECONDARIES, delivery_ids, self.cutoff)

    def limits(self, scope_ids: Sequence[str]) -> list[dict[str, Any]]:
        if not scope_ids:
            return []
        return _batched_in(
            self.databases.get("limits"),
            SQL_LIMITS,
            scope_ids,
            self.cutoff,
            self.cutoff,
        )

    # -- comparisons and creative detail -----------------------------------
    def comparisons(self, delivery_ids: Sequence[str]) -> list[dict[str, Any]]:
        """Completed tests that touch this case's deliveries, all arms included.

        The second pass matters: one arm of a test can sit in a delivery this
        case never sees, and a comparison is only readable when both arms are
        present. It is still bounded by ``reported_on <= as_of``.
        """
        if not delivery_ids:
            return []
        seed = _batched_in(self.databases.get("ab_tests"), SQL_AB_BY_DELIVERY, delivery_ids, self.cutoff)
        comparison_ids = _ids(seed, "comparison_id")
        if not comparison_ids:
            return []
        rows = _batched_in(self.databases.get("ab_tests"), SQL_AB_BY_COMPARISON, comparison_ids, self.cutoff)
        return rows or seed

    def segments(self, delivery_ids: Sequence[str]) -> list[dict[str, Any]]:
        if not delivery_ids:
            return []
        return _batched_in(self.databases.get("segments"), SQL_SEGMENTS, delivery_ids, self.cutoff)


# --------------------------------------------------------------------------
# Creative paths
# --------------------------------------------------------------------------


def resolve_media_path(media_path: str) -> Path | None:
    """Resolve an ``ads.media_path`` value against ``dataset/`` safely.

    Database text is untrusted, so the value goes through the same containment
    check as any other path: no absolutes, no ``..``, no escape via symlink.
    Returns ``None`` instead of raising so one bad row cannot stop a run.
    """
    raw = (media_path or "").strip()
    if not raw:
        return None
    candidate = Path("dataset") / raw.lstrip("/\\")
    try:
        resolved = security.resolve_inside_repo(candidate, must_exist=False)
    except security.SecurityError:
        return None
    try:
        resolved.relative_to(config.MEDIA_DIR)
    except ValueError:
        return None
    return resolved


def describe_cutoff(value: date) -> str:
    return value.isoformat()
