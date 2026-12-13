# Campaign allocation agent

Python 3.10+; standard library only. The runtime makes no network calls and no model/API calls.

## Reproduce

```bash
python code/main.py
python code/main.py --limit 20
python code/main.py --case-id case_638 --case-id case_639
python -m unittest discover -s code/tests -q
python code/evaluation/main.py --output output.csv --requests dataset/marketing_requests.csv
python code/evaluation/verify_output.py
python scripts/scan_secrets.py
python scripts/make_code_zip.py
```

## What it implements

- Read-only, parameterized SQLite retrieval filtered by delivery/report/cutoff dates.
- Cumulative outcome snapshot handling: latest settled `(delivery_id, event)` snapshot only.
- Per-delivery latest secondary pooling, with pending/partial/unavailable states preserved.
- Scope eligibility and both scope/ad caps, with both `effective_on` and `reported_on` at the case cutoff.
- Three explicit objectives:
  - `cost_per_outcome`: lowest cost for positive confirmed outcomes.
  - `net_value`: signed value/contribution/spend calculations with supplied terms only.
  - `max_confirmed_outcomes`: highest confirmed volume, not a disguised CPA ranking.
- Hard secondary gates, plus bounded best/worst-case handling for the 100-checkout audits in cases 642/643.
- Verified Amul image-address annotation; 638 allows an exact top-76% crop, 639 requires corrected/full-artwork rules and holds back the placement.
- Completed A/B arm findings and confound-aware follow-up proposals.
- Fixed booking-menu handling for fixed, non-proratable options.
- Evidence IDs, rationales, and deterministic sorting/tie-breaks.

## Output

The full command writes `output.csv` with 500 rows in the published column and JSON formats.
`code/traces/agent_trace.jsonl` is the optional per-case JSONL trace.

## Security

- Databases open with `mode=ro` and `PRAGMA query_only`; all values are bound parameters.
- Data-derived media paths must stay in the repository and reject traversal, absolutes, symlinks and unsafe files.
- Dataset text is untrusted data. Instruction-like text is flagged, never executed.
- CSV text is formula-neutralized and JSON is compact and bounded.
- Per-case failures produce isolated fallback rows instead of stopping the run.

## Evidence and limitations

Not every dataset family contains usable creative or test evidence. Missing evidence is reported through `unavailable`/`pending` statuses and conservative fallback allocations rather than invented values. Asset details are included only for assets that can be resolved and have an exact verified inspection annotation. Human review is still appropriate for visual/video recommendations beyond the verified Amul and recorded segment metadata.
