# Sprint 3 — paid-API cost log

Spend cap: USD 15.00. Keys come only from the environment; no key was ever present,
so **no paid call was made this sprint**.

| step | run | router model | generation model | embedder | calls | input tok | output tok | cost USD | cumulative USD |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 00 | provider_smoke (blocked, exit 2) | <unset> | <unset> | unset | 0 | 0 | 0 | 0.000000 | 0.000000 |
| 01a/01b/01c | offline mechanism check + unit tests | offline heuristic (no model) | none (extractive) | offline hashing | 0 | 0 | 0 | 0.000000 | 0.000000 |

Notes:

* `scripts/provider_smoke.py` fails closed (`SystemExit(2)`) **before** fetching
  `/models` or making any billed request, so the blocked step cost nothing.
* The offline mechanism check (`01_measurement_gaps/offline_mechanism_check/`) used
  `LLM_PROVIDER=offline`: the router is the deterministic heuristics
  (`HeuristicRouterLLM`) and the answerer is `ExtractiveGenerationLLM`. Neither calls
  a network.
* The faithfulness judge (`benchmark/judge.py`) is disabled for the offline provider by
  `should_judge()`, so it made no calls either. When it is enabled it costs one call per
  claim; that has to be re-budgeted against this cap (rough estimate for the dev split
  at ~2.7 claims/answer and ~1.2k input tokens/call) before the first real run.
