"""Tests for the output contract: JSON cells, injection defence, CSV output."""
from __future__ import annotations

import csv
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent import config, output_writer, planner, security  # noqa: E402


def make_case(budget: float = 180.0):
    return security.validate_request_row(
        {
            "case_id": "case_01",
            "campaign_id": "campaign_03",
            "question": "Which ad should we fund?",
            "as_of": "2026-06-05",
            "decision_deadline": "2026-06-07",
            "budget_usd": str(budget),
            "objective": "cost_per_outcome",
            "success_event": "first_fulfilled_attributed_app_order",
            "secondary_metric": "seven_day_uninstall_rate",
            "secondary_operator": "<=",
            "secondary_limit_pct": "10.0",
        }
    )


class JsonCellTests(unittest.TestCase):
    def test_compact_and_single_line(self):
        cell = output_writer.json_cell(
            [{"ad_variant_id": "ad_12", "scope": {"scope_id": "scope_110"}, "allocation_usd": 55}],
            "allocations_json",
        )
        self.assertEqual(
            cell,
            '[{"ad_variant_id":"ad_12","scope":{"scope_id":"scope_110"},"allocation_usd":55}]',
        )
        self.assertNotIn("\n", cell)
        self.assertNotIn(": ", cell)

    def test_empty_list_stays_an_array(self):
        self.assertEqual(output_writer.json_cell([], "comparisons_json"), "[]")

    def test_rejects_non_object_entries(self):
        with self.assertRaises(output_writer.OutputValidationError):
            output_writer.json_cell(["not-an-object"], "allocations_json")

    def test_rejects_unknown_column(self):
        with self.assertRaises(output_writer.OutputValidationError):
            output_writer.json_cell([], "rationale")

    def test_unicode_is_preserved_without_escapes(self):
        cell = output_writer.json_cell([{"detail": "café – 00:03–00:04"}], "evidence_refs_json")
        self.assertIn("café", cell)
        json.loads(cell)  # still valid JSON


class BuildRowTests(unittest.TestCase):
    def test_fallback_row_is_valid_and_holds_the_budget(self):
        case = make_case()
        plan = planner.fallback_plan(case, None, reason="unit test")
        row = output_writer.build_row(case, plan)
        self.assertEqual(output_writer.validate_row(row, budget_usd=case.budget_usd), [])
        self.assertEqual(row["unallocated_budget_usd"], "180.00")
        self.assertEqual(row["allocations_json"], "[]")
        self.assertEqual(tuple(row.keys()), config.OUTPUT_COLUMNS)

    def test_rationale_cannot_start_a_formula(self):
        case = make_case()
        plan = planner.Plan(rationale="=HYPERLINK(\"http://evil\")", unallocated_budget_usd=180.0)
        row = output_writer.build_row(case, plan)
        self.assertTrue(row["rationale"].startswith("'="))

    def test_budget_mismatch_is_caught(self):
        case = make_case()
        plan = planner.Plan(
            allocations=[planner.Allocation("ad_12", "scope_110", 55.0)],
            unallocated_budget_usd=10.0,
        )
        row = output_writer.build_row(case, plan)
        problems = output_writer.validate_row(row, budget_usd=case.budget_usd)
        self.assertTrue(any("budget:" in p for p in problems), problems)

    def test_valid_allocation_row_passes(self):
        case = make_case()
        plan = planner.Plan(
            allocations=[planner.Allocation("ad_12", "scope_110", 55.0)],
            unallocated_budget_usd=125.0,
            rationale="Fund ad_12 in Boston; the rest is held back.",
        )
        row = output_writer.build_row(case, plan)
        self.assertEqual(output_writer.validate_row(row, budget_usd=case.budget_usd), [])

    def test_unallocated_cannot_exceed_budget(self):
        case = make_case(budget=100.0)
        plan = planner.Plan(unallocated_budget_usd=9_999.0)
        row = output_writer.build_row(case, plan)
        self.assertEqual(row["unallocated_budget_usd"], "100.00")

    def test_pending_secondary_cannot_claim_a_pass(self):
        case = make_case()
        plan = planner.Plan(
            unallocated_budget_usd=180.0,
            decision_metrics=[
                {
                    "ad_variant_id": "ad_12",
                    "scope": {"scope_id": "scope_110"},
                    "primary": {"name": "cost_per_outcome", "value": 9.0, "unit": "USD", "status": "confirmed"},
                    "secondary": {
                        "name": "seven_day_uninstall_rate",
                        "value": None,
                        "unit": "percent",
                        "status": "pending",
                        "operator": "<=",
                        "limit": 10.0,
                        "meets_limit": True,
                    },
                }
            ],
        )
        row = output_writer.build_row(case, plan)
        problems = output_writer.validate_row(row, budget_usd=case.budget_usd)
        self.assertTrue(any("meets_limit" in p for p in problems), problems)


class WriteTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(dir=config.ROOT, prefix="tmp_test_output_"))
        self.addCleanup(lambda: shutil.rmtree(self.temp_dir, ignore_errors=True))

    def test_header_order_line_endings_and_round_trip(self):
        case = make_case()
        row = output_writer.build_row(case, planner.fallback_plan(case, None, reason="unit test"))
        target = self.temp_dir / "output.csv"
        written = output_writer.write_rows(target, [row])
        self.assertEqual(written, 1)

        raw = target.read_bytes()
        self.assertNotIn(b"\r\n", raw)
        with target.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            self.assertEqual(reader.fieldnames, list(config.OUTPUT_COLUMNS))
            rows = list(reader)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["case_id"], "case_01")
        self.assertEqual(json.loads(rows[0]["allocations_json"]), [])

    def test_write_refuses_a_path_outside_the_repo(self):
        with self.assertRaises(security.UnsafePathError):
            output_writer.write_rows(Path("../escape.csv"), [])

    def test_write_rejects_an_invalid_row(self):
        target = self.temp_dir / "bad.csv"
        with self.assertRaises(output_writer.OutputValidationError):
            output_writer.write_rows(target, [{"case_id": "bad"}])

    def test_generated_csv_has_no_leading_formula_characters(self):
        case = make_case()
        plan = planner.Plan(rationale="+1 (555) 010-9999 is the client line", unallocated_budget_usd=180.0)
        row = output_writer.build_row(case, plan)
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=list(config.OUTPUT_COLUMNS), lineterminator="\n")
        writer.writerow(row)
        self.assertIn("'+1 (555)", buffer.getvalue())


if __name__ == "__main__":
    unittest.main()
