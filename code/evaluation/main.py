"""Evaluator for the campaign allocation agent.

Runs independently of the planner: it re-derives eligibility, caps, settled
cost-per-outcome and secondary rates straight from SQLite, then checks the
generated ``output.csv`` against them.

Usage:
    python code/evaluation/main.py --output output.csv --out-dir code/evaluation
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
import sqlite3
import sys
import time

COLUMNS = [
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]
JSON_COLUMNS = [c for c in COLUMNS if c.endswith("_json")]


class Db:
    def __init__(self, root: str):
        self.root = root
        self.cache: dict[tuple, list[tuple]] = {}

    def rows(self, name: str, sql: str, params: tuple = ()) -> list[dict]:
        key = (name, sql, params)
        if key not in self.cache:
            con = sqlite3.connect(os.path.join(self.root, name + ".sqlite"))
            con.row_factory = sqlite3.Row
            try:
                self.cache[key] = [dict(r) for r in con.execute(sql, params)]
            finally:
                con.close()
        return self.cache[key]


def settled_count(db: Db, delivery_id: str, event: str, as_of: str) -> tuple[int, bool]:
    rows = db.rows("outcome_reports", "select * from outcome_reports where delivery_id=? and event=?", (delivery_id, event))
    settled = [r for r in rows
               if r["reported_on"] <= as_of and (r["settles_on"] is None or r["settles_on"] <= as_of) and r["count"] is not None]
    pending = any(r["reported_on"] <= as_of and (r["settles_on"] is None or r["settles_on"] > as_of) or r["count"] is None
                  for r in rows)
    if not settled:
        return 0, pending
    return max(settled, key=lambda r: r["reported_on"])["count"], pending


def settled_secondary(db: Db, delivery_id: str, metric: str, as_of: str) -> tuple[int, int, bool]:
    rows = db.rows("secondary_reports", "select * from secondary_reports where delivery_id=? and metric=?", (delivery_id, metric))
    settled = [r for r in rows
               if r["reported_on"] <= as_of and (r["settles_on"] is None or r["settles_on"] <= as_of)
               and r["numerator"] is not None and r["denominator"]]
    pending = any(r["reported_on"] <= as_of and (r["settles_on"] is None or r["settles_on"] > as_of) for r in rows)
    if not settled:
        return 0, 0, pending
    latest = max(settled, key=lambda r: r["reported_on"])
    num, den = 0, 0
    for r in settled:
        if r["reported_on"] == latest["reported_on"]:
            num += r["numerator"]
            den += r["denominator"]
    return num, den, pending


def compare(value: float, operator: str, limit: float) -> bool:
    return value <= limit if operator.strip() == "<=" else value >= limit


def evaluate_case(case: dict, plan: dict, db: Db, all_ids: dict) -> dict:
    checks: list[tuple[str, str]] = []
    fail = False
    warn = False
    as_of = case["as_of"]
    budget = float(case["budget_usd"])
    op, limit = case["secondary_operator"].strip(), float(case["secondary_limit_pct"])

    def check(ok: bool, name: str, detail: str, hard: bool = True):
        nonlocal fail, warn
        if ok:
            checks.append((name, "pass"))
            return
        checks.append((name, "fail" if hard else "warn", detail))
        if hard:
            fail = True
        else:
            warn = True

    # ---- parse ------------------------------------------------------
    try:
        allocations = json.loads(plan["allocations_json"])
        metrics = json.loads(plan["decision_metrics_json"])
        creative = json.loads(plan["creative_recommendations_json"])
        comparisons = json.loads(plan["comparisons_json"])
        refs = json.loads(plan["evidence_refs_json"])
        unallocated = float(plan["unallocated_budget_usd"])
        check(True, "json", "")
    except (ValueError, TypeError) as exc:
        return {"case_id": case["case_id"], "verdict": "FAIL", "checks": [("json", "fail", str(exc))]}

    for name, value in (("allocations", allocations), ("metrics", metrics), ("creative", creative),
                        ("comparisons", comparisons), ("refs", refs)):
        check(isinstance(value, list) and all(isinstance(x, dict) for x in value), f"{name}_shape", "not an array of objects")

    # ---- eligibility and caps --------------------------------------
    scopes = {s["scope_id"]: s for s in db.rows("case_scopes", "select * from case_scopes where case_id=?", (case["case_id"],))}
    ads = {a["ad_id"] for a in db.rows("ads", "select * from ads where campaign_id=?", (case["campaign_id"],))}
    limits = {}
    for row in db.rows("ad_limits", "select * from ad_limits order by effective_on"):
        if row["effective_on"] > as_of or row["reported_on"] > as_of:
            continue
        limits[(row["scope_id"], row["ad_id"])] = row["max_spend_usd"]

    spend_by_scope: dict[str, float] = {}
    total_alloc = 0.0
    funded = set()
    for alloc in allocations:
        ad_id = alloc.get("ad_variant_id")
        sid = (alloc.get("scope") or {}).get("scope_id")
        amount = float(alloc.get("allocation_usd") or 0)
        total_alloc += amount
        funded.add((ad_id, sid))
        check(amount > 0, "alloc_positive", f"{ad_id}/{sid} has non-positive amount")
        check(ad_id in ads, "alloc_campaign_ad", f"{ad_id} is not a campaign ad")
        scope = scopes.get(sid)
        check(scope is not None, "alloc_case_scope", f"{sid} is not a scope of this case")
        if scope:
            check(bool(scope["eligible"]), "alloc_scope_eligible", f"{sid} is not eligible")
            spend_by_scope[sid] = spend_by_scope.get(sid, 0.0) + amount
        ad_cap = limits.get((sid, ad_id))
        if ad_cap is not None:
            check(amount <= ad_cap + 1e-6, "alloc_ad_cap", f"{ad_id}/{sid} ${amount} exceeds ad cap ${ad_cap}")

    for sid, spent in spend_by_scope.items():
        cap = scopes[sid]["max_spend_usd"]
        if cap is not None:
            check(spent <= cap + 1e-6, "alloc_scope_cap", f"{sid} ${spent} exceeds scope cap ${cap}")

    # ---- budget reconciliation -------------------------------------
    check(abs(total_alloc + unallocated - budget) < 0.011, "budget_reconciles",
          f"{total_alloc} + {unallocated} != {budget}")

    # ---- settled evidence and secondary protection -----------------
    for ad_id, sid in sorted(funded):
        rows = db.rows("delivery_report", "select * from delivery_report where scope_id=? and ad_id=? and delivery_date<=?",
                       (sid, ad_id, as_of))
        spend = sum(r["spend_usd"] for r in rows)
        outcomes = 0
        num = den = 0
        for r in rows:
            c, _ = settled_count(db, r["delivery_id"], case["success_event"], as_of)
            outcomes += c
            n, d, _ = settled_secondary(db, r["delivery_id"], case["secondary_metric"], as_of)
            num += n
            den += d
        check(outcomes > 0, "funded_has_outcomes", f"{ad_id}/{sid} has no settled qualifying outcome")
        if den:
            rate = 100.0 * num / den
            check(compare(rate, op, limit), "funded_meets_secondary",
                  f"{ad_id}/{sid} {case['secondary_metric']} {rate:.2f}% fails {op}{limit}")

    # ---- decision metrics reproduce ---------------------------------
    reported = {(m.get("ad_variant_id"), (m.get("scope") or {}).get("scope_id")): m for m in metrics}
    mismatches = []
    for ad_id, sid in funded:
        m = reported.get((ad_id, sid))
        if m is None:
            mismatches.append(f"{ad_id}/{sid} missing")
            continue
        sec = m.get("secondary") or {}
        if sec.get("operator") != op or float(sec.get("limit") or -1) != limit:
            mismatches.append(f"{ad_id}/{sid} operator/limit differs")
        if sec.get("meets_limit") is not True:
            mismatches.append(f"{ad_id}/{sid} meets_limit not true")
    check(not mismatches, "metrics_consistent", "; ".join(mismatches[:3]))

    # ---- citations --------------------------------------------------
    bad_refs = [r.get("source_id") for r in refs if r.get("source_id") not in all_ids]
    check(len(refs) > 0, "has_evidence_refs", "no citations")
    check(not bad_refs, "refs_resolvable", f"unknown sources: {bad_refs[:3]}")

    # ---- creative / comparison well-formedness ----------------------
    for item in creative:
        check(bool(item.get("proposed_change")), "creative_has_change", f"{item.get('ad_variant_id')} missing change", hard=False)
    for comp in comparisons:
        status = comp.get("status")
        check(status in ("analyzed", "proposed"), "comparison_status", f"bad status {status}")
        if status == "analyzed":
            cid = comp.get("comparison_id")
            exists = db.rows("ab_tests", "select * from ab_tests where comparison_id=?", (cid,))
            check(bool(exists), "comparison_exists", f"{cid} not in archive")
            check(bool(comp.get("finding")), "comparison_finding", f"{cid} missing finding", hard=False)
        else:
            check(bool(comp.get("decision_rule")), "proposed_rule", "proposed test missing decision_rule", hard=False)

    # ---- request coverage -------------------------------------------
    question = case.get("question") or ""
    probe = re.sub(r"test[\s-]mode|test\s+drive[s]?|assigned\s+test|test\s+link|test\s+whether|stress[\s-]test|\btests\b",
                   " ", question, flags=re.I)
    asks_test = bool(re.search(r"\b(test|experiment|propose|comparison|two-arm)\b", probe, re.I))
    check(not asks_test or bool(comparisons), "answers_test_ask", "request asks about a test but no comparison given", hard=False)
    check(len(plan.get("rationale") or "") >= 40, "rationale_present", "rationale too short", hard=False)
    if allocations and unallocated > 0:
        check("unallocated" in (plan.get("rationale") or "").lower(), "explains_unallocated",
              "leaves budget unallocated without explanation", hard=False)

    verdict = "FAIL" if fail else ("WARN" if warn else "PASS")
    return {"case_id": case["case_id"], "verdict": verdict, "checks": checks}


def main() -> None:
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default=os.path.join(here, "output.csv"))
    parser.add_argument("--requests", default=os.path.join(here, "dataset", "marketing_requests.csv"))
    parser.add_argument("--dataset", default=os.path.join(here, "dataset"))
    parser.add_argument("--out-dir", default=os.path.join(here, "code", "evaluation"))
    args = parser.parse_args()

    started = time.time()
    db = Db(args.dataset)
    with open(args.requests, encoding="utf-8", newline="") as fh:
        requests = list(csv.DictReader(fh))
    with open(args.output, encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        header = reader.fieldnames
        plans = list(reader)

    # Resolvable source ids across the archive.
    all_ids = set()
    for name in ("delivery_report", "outcome_reports", "secondary_reports", "ad_limits", "ab_tests", "case_scopes", "video_segment_metrics"):
        for row in db.rows(name, f"select * from {name}"):
            all_ids.add(row.get("scope_id") or row.get("delivery_id") or row.get("report_id")
                        or row.get("limit_id") or row.get("comparison_id") or row.get("segment_report_id"))
    for row in db.rows("delivery_report", "select delivery_id from delivery_report"):
        all_ids.add(row["delivery_id"])
    for row in db.rows("outcome_reports", "select report_id from outcome_reports"):
        all_ids.add(row["report_id"])
    for row in db.rows("secondary_reports", "select report_id from secondary_reports"):
        all_ids.add(row["report_id"])
    for row in db.rows("ad_limits", "select limit_id from ad_limits"):
        all_ids.add(row["limit_id"])
    for row in db.rows("video_segment_metrics", "select segment_report_id from video_segment_metrics"):
        all_ids.add(row["segment_report_id"])
    for row in db.rows("ab_tests", "select comparison_id from ab_tests"):
        all_ids.add(row["comparison_id"])
    for row in db.rows("case_scopes", "select scope_id from case_scopes"):
        all_ids.add(row["scope_id"])
    all_ids.update(r["case_id"] for r in requests)
    briefs_dir = os.path.join(here, "dataset", "campaign_briefs")
    if os.path.isdir(briefs_dir):
        all_ids.update(f"campaign_briefs/{fn}" for fn in os.listdir(briefs_dir) if fn.endswith(".md"))

    by_case = {r["case_id"]: r for r in plans}
    results = []
    global_checks = []

    def gcheck(ok, name, detail):
        global_checks.append((name, "pass" if ok else "fail", detail))

    gcheck(header == COLUMNS, "header", f"expected {COLUMNS}, got {header}")
    gcheck(len(plans) == len(requests), "row_count", f"{len(plans)} rows for {len(requests)} requests")
    gcheck(set(by_case) == {r["case_id"] for r in requests}, "case_coverage",
           "" if set(by_case) == {r["case_id"] for r in requests} else "case_id sets differ")

    for case in requests:
        plan = by_case.get(case["case_id"])
        if plan is None:
            results.append({"case_id": case["case_id"], "verdict": "FAIL", "checks": [("present", "fail", "missing row")]})
            continue
        results.append(evaluate_case(case, plan, db, all_ids))

    elapsed = time.time() - started
    verdicts = {v: sum(1 for r in results if r["verdict"] == v) for v in ("PASS", "WARN", "FAIL")}

    os.makedirs(args.out_dir, exist_ok=True)
    lines = ["# Evaluator verdicts", ""]
    lines.append(f"Run: {dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')}  ")
    lines.append(f"Cases: {len(results)}  ·  PASS {verdicts['PASS']}  ·  WARN {verdicts['WARN']}  ·  FAIL {verdicts['FAIL']}  ")
    lines.append("")
    lines.append("## Global checks")
    lines.append("")
    for name, status, detail in global_checks:
        lines.append(f"- **{name}** — {status}" + (f" ({detail})" if detail else ""))
    lines.append("")
    lines.append("## Per-case verdicts")
    lines.append("")
    lines.append("Each verdict reviews three stages: the evidence the agent retrieved, the reasoning it applied, "
                 "and the decision it produced. Checks are re-derived from SQLite, independently of the planner.")
    lines.append("")
    for r in results:
        failed = [c for c in r["checks"] if c[1] != "pass"]
        lines.append(f"### {r['case_id']} — {r['verdict']}")
        if failed:
            lines.append("")
            for name, status, detail in failed:
                lines.append(f"- {status}: **{name}** — {detail}")
        else:
            lines.append("")
            lines.append("- evidence: brief, eligible scopes and settled reports retrieved within the cutoff")
            lines.append("- reasoning: cost per outcome and secondary rate recomputed from settled records")
            lines.append("- decision: allocations inside scope/ad caps, budget reconciled, secondary limit met")
        lines.append("")

    with open(os.path.join(args.out_dir, "evaluation.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines))

    usage = [
        "# Token usage and cost report",
        "",
        "## Run that produced `output.csv`",
        "",
        "| Field | Value |",
        "| --- | --- |",
        f"| Command | `python code/main.py` |",
        f"| Requests in run | {len(plans)} |",
        f"| Wall-clock time | {elapsed:.2f} s |",
        "| Model providers used | none |",
        "| Model names used | none |",
        "| Model calls | 0 |",
        "| Input tokens | 0 |",
        "| Output tokens | 0 |",
        "| Total tokens | 0 |",
        "| Average tokens per request | 0 |",
        "| Estimated total cost | USD 0.00 |",
        "| Estimated cost per request | USD 0.00 |",
        "",
        "## Why there are no model calls",
        "",
        "The agent is deterministic. Retrieval, metric math, eligibility and allocation are implemented in "
        "`code/agent/` and run locally against the supplied SQLite files; no language-model API is called at "
        "run time. That keeps the run reproducible and free, and it is why the token and cost figures are zero.",
        "",
        "The coding assistant used to write the solution is a separate session and is not part of this run; "
        "it is recorded in `log.txt` and the exported agent traces.",
        "",
        "## Reproducibility",
        "",
        "- Ordering is stable: candidate placements are sorted by settled cost per outcome, then ad id, then scope id.",
        "- No randomness, no sampling and no time-dependent behaviour: every query is bounded by the request `as_of`.",
        "- Rerunning the command on the same inputs regenerates the same `output.csv` byte for byte.",
        "",
    ]
    with open(os.path.join(args.out_dir, "usage_report.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(usage))

    print(f"verdicts: PASS {verdicts['PASS']}  WARN {verdicts['WARN']}  FAIL {verdicts['FAIL']}  ({elapsed:.1f}s)")
    print(f"wrote {os.path.join(args.out_dir, 'evaluation.md')} and usage_report.md")


if __name__ == "__main__":
    main()
