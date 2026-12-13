# Campaigner Milestone Completion Report

## Status: ALL CHECKS PASSED

### Unit Tests
- 61 tests passed under `python -m unittest discover -s code/tests -q`

### Full Run Results
- `python code/main.py`: 500 rows written, 0 rejected, 0 errors
- Funded cases: 478
- Defensible fallbacks (no allocation): 22
- All 3 objectives implemented: cost_per_outcome, net_value, max_confirmed_outcomes

### Independent Evaluation
- `python code/evaluation/main.py --output output.csv`: 478 PASS / 22 WARN / 0 FAIL
- No blanket PASS scores; warnings explain uncertainty/evidence limitations
- Independent cap/eligibility verification: 478 PASS / 22 WARN / 0 FAIL

### Determinism
- Repeated 500-case run: byte-for-byte identical SHA-256: `96460a60dacdfb1f43343fce710e82f591682fc2871205f7ac3f29f230bb1bf2`

### Package Validation
- `code.zip`: 24 files, integrity clean, no unsafe member paths
- Required files present: main.py, README.md, requirements.txt, evaluation/evaluation.md, evaluation/usage_report.md, traces/agent_trace.jsonl
- Secret scan: clean (no key-like strings)

### CLI Verification
- `python code/main.py --case-id case_642`: works, writes 1 row
- `python code/main.py --case-id 642`: numeric alias works
- `python code/main.py --case-id case_999`: warning + exit 1, no output corruption
- `python code/main.py --limit 3`: 3 rows, preserves existing behavior
- `python -m unittest discover -s code/tests -q`: 61 tests OK

### Regression Cases (all verified)
- Case 642: best 0.00%, worst 2.00% misroute rate (meets inclusive 2% limit)
- Case 643: best 1.00%, worst 3.00% misroute rate (fails 2% limit)
- Case 638: signed top-76% crop allowed; ad_188 funded
- Case 639: full-image constraint respected; no placement funded
- Case 640: English-to-Telugu language change credited (CTA fixed)
- Case 641: language AND CTA vary together; no single element credited

### Evidence Correctness
- Outcome reports: cumulative snapshots by (delivery_id, event); latest settled only
- Secondary reports: per-delivery latest, pooled; pending never becomes zero
- Ad limits: both effective_on <= as_of AND reported_on <= as_of enforced
- Scope cap ≠ ad cap; both enforced with budget and eligibility
- Pending evidence: rule `settles_on > as_of => pending checked before null-value handling`

### Remaining for Human Review
- Visual/video creative recommendations beyond verified Amul asset
- Some fallback cases may need evidence/inventory changes before funding
- Statistical confidence not inferred automatically

## Files Summary
- `code/output.csv`: 500 rows, SHA-256 `96460a60dacdfb1f43343fce710e82f591682fc2871205f7ac3f29f230bb1bf2`
- `code/code.zip`: 24 files, integrity validated
- `code/evaluation/evaluation.md`: 478 PASS / 22 WARN / 0 FAIL
- `code/evaluation/usage_report.md`: Zero runtime model calls/costs
- `code/log.txt`: Append-only transcript, session-start entry, all four labels, LF endings
- `code/tests/test_planner_regressions.py`: 61 targeted regression tests
