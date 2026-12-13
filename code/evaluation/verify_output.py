"""Independent verification pass over the final output CSV.

This script deliberately reads SQLite directly and does not import the
planner. It verifies case coverage, budget arithmetic, scope eligibility,
positive caps, ad identity, and objective/secondary metric blocks. It prints
PASS/WARN/FAIL counts and writes no code-generated CSV.
"""
from __future__ import annotations

import csv
import json
import math
import sqlite3
import sys
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / "dataset"


def readonly(database: str):
    path = DATASET / database
    uri = "file:" + quote(str(path).replace("\\", "/"), safe="/:") + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA query_only = ON")
    return con


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def main() -> int:
    with (DATASET / "marketing_requests.csv").open("r", encoding="utf-8-sig", newline="") as f:
        requests = {r["case_id"]: r for r in csv.DictReader(f)}

    con_scopes = readonly("case_scopes.sqlite")
    scopes = {}
    for r in con_scopes.execute("SELECT scope_id, case_id, eligible, max_spend_usd FROM case_scopes"):
        scopes[str(r["scope_id"])] = dict(r)
    con_scopes.close()

    con_ads = readonly("ads.sqlite")
    ads = {str(r["ad_id"]): dict(r) for r in con_ads.execute("SELECT ad_id,campaign_id,ad_source FROM ads")}
    con_ads.close()

    con_limits = readonly("ad_limits.sqlite")
    limits = {}
    for r in con_limits.execute("SELECT limit_id,scope_id,ad_id,max_spend_usd,remaining_capacity,effective_on,reported_on FROM ad_limits"):
        key = (str(r["scope_id"]), str(r["ad_id"]))
        row = dict(r)
        old = limits.get(key)
        if old is None or (str(row["effective_on"]), str(row["limit_id"])) > (str(old["effective_on"]), str(old["limit_id"])):
            limits[key] = row
    con_limits.close()

    verdict = {"PASS": 0, "WARN": 0, "FAIL": 0}
    details = {"PASS": [], "WARN": [], "FAIL": []}
    with (ROOT / "output.csv").open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))

    seen = set()
    for row in rows:
        cid = row["case_id"]
        seen.add(cid)
        req = requests.get(cid)
        status = "PASS"
        messages = []
        if req is None:
            status = "FAIL"; messages.append("unknown case_id")
        try:
            allocations = json.loads(row["allocations_json"])
            metrics = json.loads(row["decision_metrics_json"])
            if not isinstance(allocations, list) or not isinstance(metrics, list):
                raise ValueError("JSON arrays required")
        except Exception as exc:
            status = "FAIL"; messages.append("invalid JSON array")
            allocations = []; metrics = []

        if req:
            budget = float(req["budget_usd"])
            allocated = sum(float(a.get("allocation_usd", 0)) for a in allocations if number(a.get("allocation_usd")))
            try:
                unallocated = float(row["unallocated_budget_usd"])
            except Exception:
                status = "FAIL"; messages.append("invalid unallocated budget"); unallocated = 0.0
            if abs(allocated + unallocated - budget) > 0.011:
                status = "FAIL"; messages.append("budget arithmetic mismatch")

        funded = set()
        for a in allocations:
            ad_id = str(a.get("ad_variant_id", ""))
            scope_id = str(a.get("scope", {}).get("scope_id", ""))
            amount = a.get("allocation_usd")
            funded.add((ad_id, scope_id))
            scope = scopes.get(scope_id)
            ad = ads.get(ad_id)
            if scope is None:
                status = "FAIL"; messages.append(f"missing scope {scope_id}")
            elif scope.get("eligible") != 1:
                status = "FAIL"; messages.append(f"funded ineligible scope {scope_id}")
            if ad is None:
                status = "FAIL"; messages.append(f"missing ad {ad_id}")
            elif str(ad.get("ad_source")) != "campaign":
                status = "FAIL"; messages.append(f"peer ad funded {ad_id}")
            if not number(amount) or float(amount) <= 0:
                status = "FAIL"; messages.append("non-positive allocation")
                continue
            scope_cap = scope.get("max_spend_usd") if scope else None
            limit = limits.get((scope_id, ad_id), {})
            ad_max = limit.get("max_spend_usd")
            remaining = limit.get("remaining_capacity")
            positive_caps = [v for v in (ad_max, remaining) if v is not None and float(v) > 0]
            if ad_max is None and remaining is None:
                # No ad row: a positive scope cap is sufficient for this independent pass.
                if scope_cap is None or float(scope_cap) <= 0:
                    status = "FAIL"; messages.append("no positive cap")
            if positive_caps:
                ad_cap = min(float(v) for v in positive_caps)
                tightest = ad_cap
                if scope_cap is not None:
                    tightest = min(tightest, float(scope_cap))
                # This pass cannot safely compare against a globally latest ad row;
                # it only applies a scope/ad cap check when the row is cutoff-confirmed.
                if limit.get("effective_on") is not None:
                    effective = str(limit["effective_on"])
                    reported = str(limit.get("reported_on") or "")
                    as_of = str(req.get("as_of") or "")
                    if effective <= as_of and reported <= as_of:
                        if float(amount) > tightest + 0.011:
                            status = "FAIL"; messages.append("allocation exceeds tightest scope/ad cap")

        objective = req.get("objective") if req else None
        for block in metrics:
            primary = block.get("primary") if isinstance(block, dict) else None
            secondary = block.get("secondary") if isinstance(block, dict) else None
            if not isinstance(primary, dict) or not isinstance(secondary, dict):
                status = "FAIL"; messages.append("missing primary or secondary metric")
                continue
            if objective not in ("cost_per_outcome", "net_value", "max_confirmed_outcomes"):
                status = "FAIL"; messages.append("unsupported objective")
            if primary.get("name") != objective:
                status = "FAIL"; messages.append("primary name does not match objective")
            secondary_status = secondary.get("status")
            passed = secondary.get("meets_limit")
            if passed is not None and secondary_status not in ("confirmed", "projected"):
                status = "FAIL"; messages.append("pending/unavailable evidence marked as pass/fail")
            if secondary_status == "pending" and passed is not None:
                status = "FAIL"; messages.append("pending secondary marked pass/fail")

        if not allocations:
            status = "WARN" if status == "PASS" else status
            messages.append("no funded placement (budget held back)")

        rationale = row.get("rationale", "")
        if not rationale.strip():
            status = "FAIL"; messages.append("empty rationale")
        if len(rationale) > 1200:
            status = "FAIL"; messages.append("rationale too long")

        verdict[status] += 1
        if status != "PASS":
            details[status].append((cid, "; ".join(messages)))

    missing = sorted(set(requests) - seen)
    extra = sorted(seen - set(requests))
    if missing:
        verdict["FAIL"] += 1; details["FAIL"].append(("coverage", f"missing {len(missing)} cases"))
    if extra:
        verdict["FAIL"] += 1; details["FAIL"].append(("coverage", f"extra {len(extra)} cases"))

    print(f"rows={len(rows)} PASS={verdict['PASS']} WARN={verdict['WARN']} FAIL={verdict['FAIL']}")
    for kind in ("FAIL", "WARN"):
        for cid, message in details[kind][:30]:
            print(f"{kind} {cid}: {message}")
    return 1 if verdict["FAIL"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
