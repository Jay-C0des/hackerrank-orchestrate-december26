"""Targeted regressions for pending audits and creative constraints."""
from __future__ import annotations

import csv
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "code"))

from agent import creative, evidence, planner, retrieval, security
from agent.db import DatabaseSet


def _request(case_id: str) -> dict[str, str]:
    path = ROOT / "dataset" / "marketing_requests.csv"
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if row.get("case_id") == case_id:
                return row
    raise AssertionError(f"missing fixture {case_id}")


class PendingAuditTests(unittest.TestCase):
    def test_642_worst_case_inclusive_two_percent(self):
        case = security.validate_request_row(_request("case_642"))
        candidate = evidence.Candidate(
            ad_id="ad_191", scope_id="scope_1462", eligible=True, cap_usd=140,
            spend_usd=112.70, impressions=0, clicks=0, settled_outcomes=28,
            pending_outcomes=0, primary_value=4.03, primary_status="confirmed",
            secondary_value=None, secondary_status="pending", secondary_meets_limit=None,
            secondary_open_denominator=100,
        )
        bounds = planner._bounded_pending(case, candidate)
        self.assertIsNotNone(bounds)
        self.assertEqual(bounds["best_case"], 0.0)
        self.assertEqual(bounds["worst_case"], 2.0)
        self.assertTrue(bounds["passes_worst_case"])

    def test_643_worst_case_three_percent_fails_inclusive_two_percent(self):
        case = security.validate_request_row(_request("case_643"))
        candidate = evidence.Candidate(
            ad_id="ad_191", scope_id="scope_1464", eligible=True, cap_usd=140,
            spend_usd=112.70, impressions=0, clicks=0, settled_outcomes=28,
            pending_outcomes=0, primary_value=4.03, primary_status="confirmed",
            secondary_value=None, secondary_status="pending", secondary_meets_limit=None,
            secondary_open_denominator=100,
        )
        bounds = planner._bounded_pending(case, candidate)
        self.assertIsNotNone(bounds)
        self.assertEqual(bounds["best_case"], 1.0)
        self.assertEqual(bounds["worst_case"], 3.0)
        self.assertFalse(bounds["passes_worst_case"])


class AmulAndFlipkartRegressions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.databases = DatabaseSet()
        cls.briefs = retrieval.BriefIndex()

    @classmethod
    def tearDownClass(cls):
        cls.databases.close()

    def _plan(self, case_id: str):
        case = security.validate_request_row(_request(case_id))
        bundle = evidence.build_evidence(case, self.databases, self.briefs)
        return case, bundle, planner.plan_case(case, bundle)

    def test_638_signed_top76_crop_is_allowed_and_ad_188_funded(self):
        case, bundle, plan = self._plan("case_638")
        self.assertTrue(any(a.ad_variant_id == "ad_188" for a in plan.allocations))
        creative_items = plan.creative_recommendations
        self.assertTrue(any("top 76%" in r["proposed_change"] for r in creative_items))

    def test_639_full_image_is_not_fundable_or_cropped(self):
        case, bundle, plan = self._plan("case_639")
        self.assertFalse(plan.allocations)
        text = " ".join(r["proposed_change"] for r in plan.creative_recommendations)
        self.assertIn("no crop", text.lower())
        self.assertIn("alternate artwork", text.lower())

    def test_640_telugu_language_can_be_attributed_with_fixed_cta(self):
        case, bundle, plan = self._plan("case_640")
        finding = " ".join(c.get("finding", "") for c in plan.comparisons)
        self.assertIn("English to Telugu", finding)
        held = " ".join(
            item
            for comparison in plan.comparisons
            for item in comparison.get("held_fixed", [])
        )
        self.assertIn("CTA label", held)

    def test_641_language_and_cta_confound_no_credit(self):
        case, bundle, plan = self._plan("case_641")
        finding = " ".join(c.get("finding", "") for c in plan.comparisons)
        self.assertIn("more than one element", finding)


class OutcomeAndMediaTests(unittest.TestCase):
    def test_latest_cumulative_snapshot_never_sums_delivery_revisions(self):
        rows = [
            {"delivery_id": "d", "event": "e", "count": 140, "reported_on": "2026-01-01", "settles_on": None, "report_id": "r1"},
            {"delivery_id": "d", "event": "e", "count": 70, "reported_on": "2026-01-02", "settles_on": None, "report_id": "r2"},
        ]
        settled, pending, pending_n, ids, reported, latest = evidence._outcome_split(rows, {"d"}, "e", date(2026, 1, 3))
        self.assertEqual(settled, 70)
        self.assertEqual(ids, ["r2"])

    def test_post_cutoff_outcome_is_not_confirmed(self):
        rows = [{"delivery_id": "d", "event": "e", "count": 9, "reported_on": "2026-01-04", "settles_on": None, "report_id": "r2"}]
        settled, pending, pending_n, ids, reported, latest = evidence._outcome_split(rows, {"d"}, "e", date(2026, 1, 3))
        self.assertEqual(settled, 0)
        self.assertEqual(pending_n, 0)  # The report is outside retrieval and is not counted here.

    def test_pending_row_is_not_zero_and_is_not_settled(self):
        rows = [{"delivery_id": "d", "event": "e", "count": None, "reported_on": "2026-01-02", "settles_on": "2026-01-04", "report_id": "rp"}]
        settled, pending, pending_n, ids, reported, latest = evidence._outcome_split(rows, {"d"}, "e", date(2026, 1, 3))
        self.assertEqual(settled, 0)
        self.assertEqual(pending_n, 1)


if __name__ == "__main__":
    unittest.main()
