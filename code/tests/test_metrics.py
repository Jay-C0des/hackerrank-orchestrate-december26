"""Tests for metric arithmetic and the settled / pending / unusable rules."""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent import metrics  # noqa: E402

AS_OF = date(2026, 6, 5)


class ArithmeticTests(unittest.TestCase):
    def test_ratio_guards_zero_denominator(self):
        self.assertEqual(metrics.ratio(10, 2), 5)
        self.assertIsNone(metrics.ratio(10, 0))
        self.assertIsNone(metrics.ratio(None, 5))
        self.assertIsNone(metrics.ratio(5, "abc"))

    def test_percent_is_zero_to_hundred(self):
        self.assertEqual(metrics.percent(1, 25), 4.0)
        self.assertEqual(metrics.percent(3, 25), 12.0)
        self.assertIsNone(metrics.percent(1, 0))

    def test_cost_per_outcome(self):
        self.assertEqual(metrics.cost_per_outcome(108, 12), 9.0)
        self.assertIsNone(metrics.cost_per_outcome(108, 0))

    def test_safe_float_rejects_bools_and_nan(self):
        self.assertIsNone(metrics.safe_float(True))
        self.assertIsNone(metrics.safe_float("nan"))
        self.assertIsNone(metrics.safe_float("inf"))
        self.assertEqual(metrics.safe_float("2.5"), 2.5)


class StatusRuleTests(unittest.TestCase):
    def test_confirmed_when_reported_before_cutoff(self):
        status = metrics.coverage_status(
            value=9.0, reported_on="2026-06-03", settles_on=None, as_of=AS_OF
        )
        self.assertEqual(status, metrics.STATUS_CONFIRMED)

    def test_pending_when_settles_after_cutoff(self):
        status = metrics.coverage_status(
            value=9.0, reported_on="2026-06-03", settles_on="2026-06-08", as_of=AS_OF
        )
        self.assertEqual(status, metrics.STATUS_PENDING)

    def test_pending_when_row_has_no_value_yet(self):
        # This is how the dataset encodes an expected result: visible report,
        # null numerator, settles_on after the cutoff.
        status = metrics.coverage_status(
            value=None, reported_on="2026-06-05", settles_on="2026-06-08", as_of=AS_OF
        )
        self.assertEqual(status, metrics.STATUS_PENDING)

    def test_settled_row_without_value_is_unavailable(self):
        status = metrics.coverage_status(
            value=None, reported_on="2026-06-05", settles_on="2026-06-05", as_of=AS_OF
        )
        self.assertEqual(status, metrics.STATUS_UNAVAILABLE)

    def test_unavailable_when_no_value(self):
        status = metrics.coverage_status(
            value=None, reported_on="2026-06-03", settles_on=None, as_of=AS_OF
        )
        self.assertEqual(status, metrics.STATUS_UNAVAILABLE)

    def test_unavailable_when_report_date_unparseable(self):
        status = metrics.coverage_status(
            value=4.0, reported_on="not-a-date", settles_on=None, as_of=AS_OF
        )
        self.assertEqual(status, metrics.STATUS_UNAVAILABLE)

    def test_pending_when_report_arrives_after_cutoff(self):
        status = metrics.coverage_status(
            value=4.0, reported_on="2026-06-09", settles_on=None, as_of=AS_OF
        )
        self.assertEqual(status, metrics.STATUS_PENDING)

    def test_partial_window_when_window_has_not_closed(self):
        status = metrics.coverage_status(
            value=4.0,
            reported_on="2026-06-03",
            settles_on=None,
            as_of=AS_OF,
            delivery_date="2026-06-02",
            window_days=7,
        )
        self.assertEqual(status, metrics.STATUS_PARTIAL)

    def test_confirmed_when_window_closed(self):
        status = metrics.coverage_status(
            value=4.0,
            reported_on="2026-06-03",
            settles_on=None,
            as_of=AS_OF,
            delivery_date="2026-05-20",
            window_days=7,
        )
        self.assertEqual(status, metrics.STATUS_CONFIRMED)


class LimitTests(unittest.TestCase):
    def test_meets_limit_both_operators(self):
        self.assertTrue(metrics.meets_limit(4.0, "<=", 10.0))
        self.assertFalse(metrics.meets_limit(12.0, "<=", 10.0))
        self.assertTrue(metrics.meets_limit(85.0, ">=", 80.0))
        self.assertFalse(metrics.meets_limit(70.0, ">=", 80.0))

    def test_meets_limit_unknown_cases(self):
        self.assertIsNone(metrics.meets_limit(None, "<=", 10.0))
        self.assertIsNone(metrics.meets_limit(4.0, "<=", None))

    def test_bad_operator_is_refused(self):
        with self.assertRaises(ValueError):
            metrics.meets_limit(4.0, "==", 10.0)
        with self.assertRaises(ValueError):
            metrics.secondary_block(
                name="rate", value=4.0, unit="percent", status="confirmed", operator="==", limit=10
            )

    def test_secondary_block_hides_pass_on_unsettled_value(self):
        pending = metrics.secondary_block(
            name="seven_day_uninstall_rate",
            value=12.0,
            unit="percent",
            status=metrics.STATUS_PENDING,
            operator="<=",
            limit=10.0,
        )
        self.assertIsNone(pending["meets_limit"])
        self.assertEqual(pending["operator"], "<=")

    def test_secondary_block_reports_failure_on_confirmed_value(self):
        block = metrics.secondary_block(
            name="seven_day_uninstall_rate",
            value=12.0,
            unit="percent",
            status=metrics.STATUS_CONFIRMED,
            operator="<=",
            limit=10.0,
        )
        self.assertFalse(block["meets_limit"])

    def test_secondary_block_reports_pass_on_confirmed_value(self):
        block = metrics.secondary_block(
            name="seven_day_uninstall_rate",
            value=4.0,
            unit="percent",
            status=metrics.STATUS_CONFIRMED,
            operator="<=",
            limit=10.0,
        )
        self.assertTrue(block["meets_limit"])


if __name__ == "__main__":
    unittest.main()
