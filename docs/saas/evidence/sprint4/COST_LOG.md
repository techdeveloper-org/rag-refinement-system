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

Rules applied in this sprint:

* The price table (`config/model_prices.yaml`) has **no Gemini entry**, so the harness
  prints a conservative list-price estimate. That estimate is *not* a bill: the account
  is on the free tier and nothing is charged. Any list-price estimate is labelled as such
  in the report and never added to the spend total.
* Held-out is run **once** (Step 8), so a retry there is a new measurement, not a repeat.
