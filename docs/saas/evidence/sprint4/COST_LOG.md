# Sprint 4 — paid-API cost log

Spend cap: **USD 10.00**. Keys come only from environment variables via
`scripts/run_with_env.py`; never printed, never committed.

Every number in the "billed" column is from a free tier unless a receipt says
otherwise. Free-tier usage is still logged (requests + tokens) because the per-day
request ceiling is what limits the sprint, not the money.

| step | run | provider triple (router / generation / judge) | requests | tokens | billed USD |
| --- | --- | --- | --- | --- | --- |
| 00 | provider_smoke, Groq free | gpt-oss-20b / gpt-oss-120b / — | 2 | 1,190 in / 334 out | 0.00 (free tier) |
| 00 | provider_smoke, Gemini free | 3.5-flash-lite (all roles) | 2 | 1,128 in / 133 out | 0.00 (free tier) |
| 02 | model probe, Gemini free | 3.5 / 3.1 / flash-lite-latest | 6 (+1 404) | 3,012 in / 199 out | 0.00 (free tier) |
| 02 | model probe, bucket checks | 3.6 / 3.7 / 4-neon / flash-latest | 7 (5 failed: HTTP 500, quota) | ~700 in / ~20 out | 0.00 (free tier) |
| 02 | dev baseline attempt 1 (`--per-doc 8`) | 3.5-flash-lite / 3.1-flash-lite / 3.1-flash-lite | ~250 (125 cases) | ~1.0M in / ~0.3M out | 0.00 — died at the 500/day cap |
| 02 | dev baseline attempts 2-3 | as above / 3.8-flash | ~25 | ~0.1M | 0.00 — `-preview` shares its bucket; 3.8-flash caps at 20/day |
| 02 | dev baseline attempt 4 (`--per-doc 1`) | 3.5-flash-lite / flash-lite-latest | ~110 (50 cases) | ~0.5M in / ~0.1M out | 0.00 — router bucket exhausted |
| 07 | adversarial suite, real model | 3.1-flash-lite-preview (both roles) | 8 | ~4,100 in / ~500 out | 0.00 (free tier) |

Rules applied in this sprint:

* The price table (`config/model_prices.yaml`) has **no Gemini entry**, so the harness
  prints a conservative list-price estimate. That estimate is *not* a bill: the account
  is on the free tier and nothing is charged. Any list-price estimate is labelled as such
  in the report and never added to the spend total.
* Held-out is run **once** (Step 8), so a retry there is a new measurement, not a repeat.
