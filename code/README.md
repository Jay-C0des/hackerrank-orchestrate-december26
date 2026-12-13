# Campaign allocation agent (skeleton)

Python 3.10+, **standard library only**. No installs, no network, no API keys.

This is the secure foundation for the December 2026 Orchestrate challenge
"Are the Campaigns Working?". Retrieval, metric status rules and output
validation are real and tested; the allocation strategy in
`agent/planner.py` is a set of documented TODOs.

## One command to reproduce `output.csv`

From the repository root:

```bash
python code/main.py
```

That plans all 500 requests in `dataset/marketing_requests.csv` and writes
`output.csv` at the repository root.

Useful variants:

```bash
python code/main.py --limit 3                    # first three requests only
python code/main.py --out output.csv --no-trace   # skip the JSONL trace
python -m unittest discover code/tests            # unit tests
python code/evaluation/main.py                    # independent checker
python scripts/scan_secrets.py                    # pre-packaging secret scan
python scripts/make_code_zip.py                   # build code.zip from code/
```

Every path argument must resolve inside the repository, otherwise the run exits
with a message instead of touching the file.

## What is real and what is a TODO

| Module | State |
| --- | --- |
| `agent/config.py` | real: paths, contract, bounds |
| `agent/security.py` | real: row validation, sanitizing, path containment |
| `agent/db.py` | real: read-only, parameterized access |
| `agent/retrieval.py` | real: briefs, scopes, deliveries, reports, comparisons, segments |
| `agent/metrics.py` | real: settled / pending / partial / unavailable, limit checks |
| `agent/evidence.py` | real: per-case bundle and ad/scope candidates |
| `agent/planner.py` | **TODO**: `select_allocations`, `decision_metrics_for`, `creative_recommendations`, `comparisons_for`, `evidence_refs_for`, `rationale_text` |
| `agent/output_writer.py` | real: compact JSON, injection defence, contract validation |
| `evaluation/main.py` | real: structure, budget, status and evidence audits |

With `PLANNER_IMPLEMENTED = False`, every case emits the conservative fallback:
no funded placement, the full budget unallocated, and an explanation. The CSV
still satisfies the contract, so the pipeline can be run at any time.

## How it works

1. `main.py` reads the requests CSV and validates each row. A bad row is counted
   and skipped; it never stops the run.
2. `retrieval.py` pulls only the case's own scopes, its deliveries, and the
   reports attached to those deliveries, all filtered to
   `delivery_date` / `reported_on` / `effective_on` `<= as_of`.
3. `metrics.py` decides whether each number is confirmed, pending, partial or
   unusable, and whether it meets the client's secondary limit.
4. `evidence.py` aggregates deliveries into ad/scope candidates.
5. `planner.py` (yours) turns candidates and the budget into allocations.
6. `output_writer.py` serializes and validates the row, then writes UTF-8/LF CSV.
7. `evaluation/main.py` re-checks the produced file without importing the planner.

### The problem facts the skeleton already encodes

- Session joins: `ads.ad_id` → `delivery_report.ad_id`, `delivery_report.scope_id`
  → `case_scopes.scope_id`, `delivery_id` → outcome, secondary, A/B and segment
  reports. `case_scopes.case_id` links a scope to a request; 45 scopes have no
  `case_id` and are ignored.
- Spend caps come from `ad_limits.max_spend_usd`; scope caps from
  `case_scopes.max_spend_usd`; `case_scopes.eligible` gates a placement.
- Qualifying outcomes are `outcome_reports` rows whose `event` equals the
  request's `success_event`.
- Secondary rates are `secondary_reports.numerator / denominator * 100`.

## Output contract

`output.csv` has exactly these columns, in order:

```
case_id, allocations_json, unallocated_budget_usd, decision_metrics_json,
creative_recommendations_json, comparisons_json, evidence_refs_json, rationale
```

Each `*_json` cell is a compact single-line JSON array of objects (`[]` when
empty). `null` means "cannot report"; `0` means a measured zero. See
`dataset/output_json.md`.

## Security measures

1. **Database**: every connection uses `file:...?mode=ro` with `PRAGMA
   query_only`; values are bound with `?`; `IN (...)` lists build only
   placeholders; table/column names are constants.
2. **Untrusted input**: request rows are regex/range validated; dataset text is
   never evaluated, imported or executed; instruction-like phrasing is detected
   and recorded in the trace, never obeyed.
3. **Filesystem**: `resolve_inside_repo` rejects absolute paths, drive letters,
   UNC paths, `..`, and symlinks that leave the checkout; reads are UTF-8 with
   explicit byte limits.
4. **Output**: compact `json.dumps` cells, CSV formula prefixes neutralized,
   `QUOTE_MINIMAL`, LF endings, per-row contract validation.
5. **No network / no secrets**: standard library only, no HTTP client, no keys;
   `scripts/scan_secrets.py` fails on key-like strings.
6. **Robustness**: per-case `try/except` with a safe message and a fallback row;
   query row caps, CSV byte caps and `--limit` bound the work.
7. **Determinism**: no randomness, no wall-clock reads; every collection is
   sorted before use.
8. **Packaging**: `scripts/make_code_zip.py` packages `code/` only, rejects
   unsafe member paths and prints the archive listing.

## Traces

`python code/main.py` also writes `code/traces/agent_trace.jsonl` (git-ignored):
one JSON object per case with the retrieved counts, candidate metrics, flags and
the plan summary. Instruction-like dataset text is recorded as a flag name only,
never as instructions.

## Layout

```
code/
  main.py                 entry point
  agent/config.py         paths, contract, bounds
  agent/security.py       validation + sanitization
  agent/db.py             read-only SQLite layer
  agent/retrieval.py      case-scoped, cutoff-bounded queries
  agent/metrics.py        settled / pending / unusable logic
  agent/evidence.py       evidence bundle per case
  agent/planner.py        allocation strategy (TODOs)
  agent/output_writer.py  row build + validation + CSV write
  evaluation/main.py      independent checker
  tests/                  unittest suite
```
