"""Campaign allocation agent.

Usage:
    python code/main.py --requests dataset/marketing_requests.csv --out output.csv

The pipeline is deterministic: the same inputs and cutoff produce the same CSV.
Each request emits a JSONL trace so the evaluator can inspect what was
retrieved, what it concluded, and what it decided.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent import evidence as evidence_mod
from agent.planner import make_plan
from agent.retrieval import Dataset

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


def _trace_row(case: dict, ev: dict, plan: dict) -> dict:
    allocations = json.loads(plan["allocations_json"])
    return {
        "case_id": case["case_id"],
        "campaign_id": case["campaign_id"],
        "as_of": case["as_of"],
        "retrieval": {
            "brief": ev["brief"].get("file"),
            "scopes": len(ev["scopes"]),
            "eligible_scopes": sum(1 for s in ev["scopes"] if s.get("eligible")),
            "deliveries": len(ev["deliveries"]),
            "outcome_reports": len(ev["outcomes"]),
            "secondary_reports": len(ev["secondaries"]),
            "ad_limits": len(ev["limits"]),
            "comparisons": len({c["comparison_id"] for c in ev["comparisons"]}),
            "video_segments": len(ev["segments"]),
        },
        "candidates": [
            {
                "ad_id": c["ad_id"],
                "scope_id": c["scope_id"],
                "spend": c["spend_usd"],
                "outcomes": c["outcomes"],
                "cost_per_outcome": c["cost_per_outcome"],
                "secondary": c["secondary_value"],
                "secondary_status": c["secondary_status"],
                "cap_usd": c["cap_usd"],
                "blocked": c["blocked"],
            }
            for c in ev["combos"]
        ],
        "decision": {
            "allocations": allocations,
            "unallocated": plan["unallocated_budget_usd"],
            "allocated_total": round(sum(a["allocation_usd"] for a in allocations), 2),
            "budget": float(case["budget_usd"]),
        },
    }


def run(requests_path: str, out_path: str, trace_path: str | None, dataset_root: str, limit: int | None = None) -> int:
    ds = Dataset(dataset_root)
    with open(requests_path, encoding="utf-8", newline="") as fh:
        requests = list(csv.DictReader(fh))
    if limit:
        requests = requests[:limit]

    trace_fh = open(trace_path, "w", encoding="utf-8", newline="\n") if trace_path else None
    written = 0
    with open(out_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS, lineterminator="\n", quoting=csv.QUOTE_MINIMAL)
        writer.writeheader()
        for case in requests:
            ev = evidence_mod.build(case, ds)
            plan = make_plan(case, ev)
            writer.writerow(plan)
            if trace_fh:
                trace_fh.write(json.dumps(_trace_row(case, ev, plan), ensure_ascii=False) + "\n")
            written += 1

    if trace_fh:
        trace_fh.close()
    print(f"wrote {written} rows to {out_path}" + (f" and traces to {trace_path}" if trace_path else ""))
    return written


def main() -> None:
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    parser = argparse.ArgumentParser(description="Generate campaign allocation plans")
    parser.add_argument("--requests", default=os.path.join(here, "dataset", "marketing_requests.csv"))
    parser.add_argument("--out", default=os.path.join(here, "output.csv"))
    parser.add_argument("--trace", default=os.path.join(here, "code", "traces", "agent_trace.jsonl"))
    parser.add_argument("--dataset", default=os.path.join(here, "dataset"))
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()
    if args.trace:
        os.makedirs(os.path.dirname(args.trace), exist_ok=True)
    run(args.requests, args.out, args.trace, args.dataset, args.limit)


if __name__ == "__main__":
    main()
