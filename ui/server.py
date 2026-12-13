"""Local AdWise UI server. Benchmark files are read-only; imports stay in browser storage."""
from __future__ import annotations

import csv
import io
import json
import math
import re
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
UI = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "code"))
from agent import config, db, retrieval  # noqa: E402

BRIEFS = retrieval.BriefIndex()
MAX_BODY = 5 * 1024 * 1024
MAX_ROWS = 20_000
FIELD_ALIASES = {
    "client": ("client", "client_name", "advertiser", "account_name"),
    "campaign": ("campaign", "campaign_name", "campaign_id", "campaign title"),
    "advertisement": ("ad", "ad_name", "advertisement", "creative", "ad_id"),
    "spend": ("spend", "cost", "amount_spent", "ad spend"),
    "impressions": ("impressions", "views"),
    "clicks": ("clicks", "link_clicks"),
    "outcomes": ("conversions", "outcomes", "purchases", "orders"),
    "platform": ("platform", "channel", "network"),
    "placement": ("placement", "publisher_placement", "ad_placement"),
    "audience": ("audience", "audience_segment", "segment"),
    "market": ("market", "country", "region"),
    "experiment": ("experiment", "experiment_id", "test", "test_id"),
    "variant": ("variant", "arm", "treatment", "control"),
    "primary_metric": ("primary_metric", "primary", "cpa", "roas", "ctr"),
    "secondary_metric": ("secondary_metric", "guardrail", "return_rate", "uninstall_rate"),
    "primary_value": ("primary_value", "primary_result", "metric_value"),
    "secondary_value": ("secondary_value", "guardrail_value"),
    "secondary_limit": ("secondary_limit", "guardrail_limit", "limit"),
}


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file() or path.stat().st_size > 100 * 1024 * 1024:
        raise ValueError("Benchmark file is missing or exceeds the read limit")
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def _json_cell(value: str) -> list:
    try:
        parsed = json.loads(value or "[]")
        return parsed if isinstance(parsed, list) else []
    except (ValueError, TypeError):
        return []


def _number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def _campaign_name(campaign_id: str) -> tuple[str, str]:
    brief = BRIEFS.get(campaign_id)
    if brief is None:
        return "Campaign", "Client"
    text = brief.text[:20_000]
    heading = re.search(r"^#\s+(.+)$", text, re.M)
    title = heading.group(1).strip() if heading else Path(brief.file).stem.replace("_", " ").title()
    client = title.partition(" · ")[0].strip() or title
    return title, client


def _catalogs() -> tuple[dict, dict]:
    with db.DatabaseSet() as databases:
        ad_rows = databases.get("ads").query(
            "SELECT ad_id, campaign_id, ad_copy, cta, brand FROM ads ORDER BY ad_id"
        )
        ad_catalog = {
            str(row["ad_id"]): {
                "campaign_id": row["campaign_id"],
                "name": (row.get("ad_copy") or row.get("cta") or "Advertisement")[:180],
                "brand": row.get("brand") or "",
                "cta": row.get("cta") or "",
            }
            for row in ad_rows
        }
        scope_rows = databases.get("scopes").query(
            "SELECT scope_id, country, region, audience, platform, channel, device, os, language, age_band, eligible, max_spend_usd FROM case_scopes ORDER BY scope_id"
        )
        scope_catalog = {
            str(row["scope_id"]): {key: row.get(key) for key in (
                "country", "region", "audience", "platform", "channel", "device",
                "os", "language", "age_band", "eligible", "max_spend_usd",
            )}
            for row in scope_rows
        }
    return ad_catalog, scope_catalog


def benchmark_payload() -> dict:
    requests = _read_csv(config.REQUESTS_CSV)
    plans = {row["case_id"]: row for row in _read_csv(config.ROOT / "output.csv")}
    ad_catalog, scope_catalog = _catalogs()
    campaigns: dict[str, dict] = {}
    cases = []
    for request in requests:
        cid = request.get("campaign_id", "")
        title, client = _campaign_name(cid)
        plan = plans.get(request.get("case_id", ""), {})
        allocations = _json_cell(plan.get("allocations_json", "[]"))
        decisions = _json_cell(plan.get("decision_metrics_json", "[]"))
        comparisons = _json_cell(plan.get("comparisons_json", "[]"))
        references = _json_cell(plan.get("evidence_refs_json", "[]"))
        case = {
            "case_id": request.get("case_id"), "campaign_id": cid, "client": client,
            "campaign": title, "as_of": request.get("as_of"), "deadline": request.get("decision_deadline"),
            "budget": _number(request.get("budget_usd")), "objective": request.get("objective"),
            "success_event": request.get("success_event"), "secondary_metric": request.get("secondary_metric"),
            "secondary_operator": request.get("secondary_operator"), "secondary_limit": _number(request.get("secondary_limit_pct")),
            "question": request.get("question", ""), "allocations": allocations,
            "unallocated": _number(plan.get("unallocated_budget_usd")),
            "decision_metrics": decisions,
            "creative": _json_cell(plan.get("creative_recommendations_json", "[]")),
            "comparisons": comparisons, "evidence": references, "rationale": plan.get("rationale", ""),
        }
        cases.append(case)
        record = campaigns.setdefault(cid, {
            "id": cid, "name": title, "client": client, "cases": [], "budget": 0.0,
            "allocated": 0.0, "unallocated": 0.0, "recommendations": 0, "issues": 0, "experiments": 0,
        })
        record["cases"].append(case)
        record["budget"] += case["budget"] or 0
        record["allocated"] += sum(_number(a.get("allocation_usd")) or 0 for a in allocations)
        record["unallocated"] += case["unallocated"] or 0
        record["recommendations"] += bool(allocations)
        record["experiments"] += len(comparisons)
        record["issues"] += sum(
            1 for d in decisions
            if isinstance(d.get("secondary"), dict) and d["secondary"].get("meets_limit") is False
        )
    items = sorted(campaigns.values(), key=lambda x: (x["client"].casefold(), x["name"].casefold()))
    for item in items:
        for key in ("budget", "allocated", "unallocated"):
            item[key] = round(item[key], 2)
        item["recommendations"] = int(item["recommendations"])
        item["cases"].sort(key=lambda x: x["case_id"])
    clients = sorted({x["client"] for x in items}, key=str.casefold)
    return {
        "mode": "benchmark",
        "notice": "Benchmark Mode — This workspace uses synthetic challenge data, not live advertising data.",
        "campaigns": items, "clients": clients, "ad_catalog": ad_catalog, "scope_catalog": scope_catalog,
        "case_count": len(cases), "recommendation_count": sum(bool(c["allocations"]) for c in cases),
        "budget": round(sum(c["budget"] or 0 for c in cases), 2),
        "unallocated": round(sum(c["unallocated"] or 0 for c in cases), 2),
        "guardrail_issues": sum(c["issues"] for c in items),
        "experiments": sum(c["experiments"] for c in items),
    }


def inspect_import(filename: str, content: str, mapping: dict | None = None) -> dict:
    if len(content.encode("utf-8")) > MAX_BODY:
        raise ValueError("CSV file is larger than the 5 MB limit")
    try:
        reader = csv.DictReader(io.StringIO(content, newline=""), strict=True)
        headers = reader.fieldnames or []
        if not headers or len(headers) > 200:
            raise ValueError("Could not detect a valid header row, or there are too many columns")
        if len(set(headers)) != len(headers) or any(not h or len(h) > 200 for h in headers):
            raise ValueError("Headers must be non-empty, unique, and no longer than 200 characters")
        rows = []
        for row in reader:
            if len(rows) >= MAX_ROWS:
                raise ValueError("CSV contains more than 20,000 rows")
            if None in row:
                raise ValueError("A CSV row has more values than the header.")
            rows.append({k: (v or "")[:4000] for k, v in row.items() if k is not None})
    except csv.Error as exc:
        raise ValueError("The CSV file is malformed.") from exc
    normalized_headers = {h.casefold().strip(): h for h in headers}
    suggested = {
        field: next((normalized_headers[a] for a in aliases if a in normalized_headers), "")
        for field, aliases in FIELD_ALIASES.items()
    }
    result = {
        "filename": Path(filename).name[:180], "headers": headers, "row_count": len(rows),
        "suggested_mapping": suggested,
        "warnings": ["The file has headers but no data rows."] if not rows else [],
        "errors": [], "rows": rows,
    }
    if mapping is not None:
        if not isinstance(mapping, dict):
            raise ValueError("Column mapping must be an object.")
        selected = {k: v for k, v in mapping.items() if k in FIELD_ALIASES and isinstance(v, str) and v in headers}
        warnings = []
        if "campaign" not in selected:
            warnings.append("Map a campaign column to group campaign performance.")
        numeric_fields = [f for f in ("spend", "impressions", "clicks", "outcomes") if f in selected]
        if not numeric_fields:
            warnings.append("No spend, impressions, clicks, or outcomes field is mapped; performance summaries will be limited.")
        normalized = []
        invalid = 0
        for row in rows:
            item = {field: row.get(column, "") for field, column in selected.items()}
            for field in ("spend", "impressions", "clicks", "outcomes", "primary_value", "secondary_value", "secondary_limit"):
                if field in item and item[field].strip():
                    value = _number(item[field].replace(",", "").replace("$", "").replace("%", ""))
                    if value is None:
                        invalid += 1
                        item[field] = None
                    else:
                        item[field] = value
                elif field in item:
                    item[field] = None
            normalized.append(item)
        if invalid:
            warnings.append(f"{invalid} mapped numeric cell(s) were not numbers and are shown as unavailable.")
        result.update({"mapping": selected, "warnings": warnings, "normalized": normalized})
    return result


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(UI), **kwargs)

    def log_message(self, fmt, *args):
        print("AdWise UI request", self.address_string(), self.command, self.path.split("?", 1)[0])

    def _send_json(self, value, status=200):
        body = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/benchmark":
            try:
                self._send_json(benchmark_payload())
            except Exception as exc:
                self._send_json({"error": f"Benchmark data could not be loaded ({type(exc).__name__})."}, 500)
            return
        if path.startswith("/api/"):
            self._send_json({"error": "Unknown API endpoint"}, 404)
            return
        if path == "/":
            self.path = "/index.html"
        super().do_GET()

    def do_POST(self):
        if urlparse(self.path).path != "/api/import/preview":
            self._send_json({"error": "Unknown API endpoint"}, 404)
            return
        try:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise ValueError("Content-Length is invalid")
            if length <= 0 or length > MAX_BODY + 100_000:
                raise ValueError("Request body is empty or exceeds the 5 MB limit")
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict) or not isinstance(payload.get("csv"), str):
                raise ValueError("Send a CSV file and its column mapping")
            result = inspect_import(str(payload.get("filename", "import.csv")), payload["csv"], payload.get("mapping"))
            self._send_json(result)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, 400)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Run the local AdWise interface")
    parser.add_argument("--host", default="127.0.0.1", help="bind interface (defaults to localhost only)")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"AdWise is running at http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
