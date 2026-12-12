# Campaign allocation agent

Decides where a client's remaining campaign budget should go: which ad variant,
which eligible placement, and how much — while protecting the client's secondary
metric. It also answers creative and test questions when the request asks for
them.

## Layout

```text
code/
├── main.py                 # entry point: reads requests, writes output.csv + traces
├── agent/
│   ├── retrieval.py        # dataset access (briefs, scopes, deliveries, reports)
│   ├── metrics.py          # settle-aware metric math
│   ├── evidence.py         # builds the settled evidence bundle per case
│   └── planner.py          # allocation, creative, comparison, citations, rationale
├── evaluation/
│   ├── main.py             # independent evaluator -> evaluation.md + usage_report.md
│   ├── evaluation.md       # generated: one verdict per scored case
│   └── usage_report.md     # generated: model calls, tokens, cost
├── traces/
│   └── agent_trace.jsonl   # generated: one trace per scored case
└── requirements.txt
```

## Setup

Python 3.10 or newer. The solution uses only the standard library — no packages
to install, no API keys, no network access at run time.

```bash
python --version
```

## Reproduce `output.csv`

From the repository root:

```bash
python code/main.py
```

Writes `output.csv` (500 rows, one per scored `case_id`) and
`code/traces/agent_trace.jsonl`. Options:

```bash
python code/main.py --requests dataset/sample_marketing_requests.csv \
                    --out /tmp/sample_output.csv --trace /tmp/sample_trace.jsonl
```

Run the evaluator:

```bash
python code/evaluation/main.py
```

Writes `code/evaluation/evaluation.md` and `code/evaluation/usage_report.md`.

## How a decision is made

1. **Retrieve.** Load the campaign brief, the case scopes, every delivery in
   those scopes up to `as_of`, the outcome reports, secondary reports, ad limits,
   completed comparisons and video segment metrics.
2. **Settle.** A record counts only when it was reported *and* its measurement
   window closed by `as_of`. Pending records are reported as pending, never
   folded into a ratio.
3. **Score.** Cost per qualifying outcome is recomputed from settled spend and
   settled outcomes. `net_value` requests use `outcomes × unit value − spend`
   against observed spend, with per-ad values read from the request when given.
4. **Filter.** Drop scopes that are ineligible, placements blocked by a signed
   ad limit of `$0`, and placements whose settled secondary rate misses the
   client's operator/limit. Limits use the latest record that was both reported
   and in force at the cutoff — a limit that only takes effect after `as_of` is
   a decoy and is ignored.
5. **Allocate.** Fill by best settled efficiency, respecting three caps at once:
   the request budget, `case_scopes.max_spend_usd` (a **per-scope** cap), and any
   ad-specific `ad_limits.max_spend_usd`. Money that no cap can absorb stays in
   `unallocated_budget_usd`.
6. **Explain.** Emit decision metrics, citations and a rationale that names the
   winning placement, the cheapest rejected one and why it was rejected.

## How comparisons are used

Completed A/B records in `ab_tests.sqlite` are joined to the case's deliveries.
When a comparison is present and reported by `as_of`, the plan reports both arms
with their settled outcomes, cost per outcome and secondary rate, and states
what the test supports. A single element is credited only when the arm metadata
says that element was the only change.

A proposed test is added only when the request asks for one (test design, a test
slot, an experiment, a follow-up) or when a creative change is recommended.
Proposals state the arms, what varies, what is held fixed, and the decision rule.
When the request names test prices, the plan adds `estimated_cost_usd`,
`available_for_test_usd` and `fits_budget`; when it names a result date it adds
`fits_deadline` (delivery plus a 14-day reporting window).

## How the evaluator reviews decisions

`code/evaluation/main.py` re-derives evidence from SQLite on its own — it does
not import the planner — and checks each row against it:

- **Evidence** — row present, JSON cells are arrays of objects, every citation
  resolves to a real record.
- **Reasoning** — funded placements have settled outcomes; the reported secondary
  operator/limit match the request; `meets_limit` is not set true on a failing rate.
- **Decision** — scope and ad caps respected, budget reconciles to
  `allocations + unallocated`, secondary limit met by every funded placement,
  test questions answered, unallocated money explained.

Verdicts are `PASS`, `WARN` (advisory) or `FAIL` (hard check), one per scored
case, with the failing check and its numbers.

## Results

- 37/37 sample requests reproduce the worked plans exactly (allocations,
  unallocated balance and decision metrics).
- Full run: 500/500 cases, budget reconciles on every row, evaluator reports
  500 PASS, 0 WARN, 0 FAIL.

## Determinism and cost

The run is deterministic: candidates are ordered by settled cost per outcome,
then ad id, then scope id; no sampling, no randomness and no wall-clock
dependence. Rerunning regenerates a byte-identical `output.csv`. No model API is
called, so the run consumes zero tokens and costs nothing — see
`evaluation/usage_report.md`.
