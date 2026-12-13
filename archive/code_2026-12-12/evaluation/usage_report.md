# Token usage and cost report

## Run that produced `output.csv`

| Field | Value |
| --- | --- |
| Command | `python code/main.py` |
| Requests in run | 500 |
| Wall-clock time | 1.50 s |
| Model providers used | none |
| Model names used | none |
| Model calls | 0 |
| Input tokens | 0 |
| Output tokens | 0 |
| Total tokens | 0 |
| Average tokens per request | 0 |
| Estimated total cost | USD 0.00 |
| Estimated cost per request | USD 0.00 |

## Why there are no model calls

The agent is deterministic. Retrieval, metric math, eligibility and allocation are implemented in `code/agent/` and run locally against the supplied SQLite files; no language-model API is called at run time. That keeps the run reproducible and free, and it is why the token and cost figures are zero.

The coding assistant used to write the solution is a separate session and is not part of this run; it is recorded in `log.txt` and the exported agent traces.

## Reproducibility

- Ordering is stable: candidate placements are sorted by settled cost per outcome, then ad id, then scope id.
- No randomness, no sampling and no time-dependent behaviour: every query is bounded by the request `as_of`.
- Rerunning the command on the same inputs regenerates the same `output.csv` byte for byte.
