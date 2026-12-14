# Sprint 5 — cost log (spend cap: USD 8 total, USD 3 per pass)

Every row is from a command run in this sprint. Input/output token counts are what the
provider reported; USD is that provider's list price applied to those tokens. No real-model
pass was run, so nothing here is a measurement of quality — it is preflight spend only.

| # | when (UTC) | command | provider / models | requests | in tokens | out tokens | USD | note |
|---|---|---|---|---|---|---|---|---|
| 1 | 2026-12-14T04:54:42Z | `provider_smoke.py` (`.env.sprint4.gemini`) | Gemini `gemini-3.5-flash-lite` | 1 (+1 `/models`, +1 embeddings) | 0 billed | 0 billed | 0.000000 | routing call refused: free-tier 500/day exhausted → 429 |
| 2 | 2026-12-14T04:54:42Z | `provider_smoke.py` (`.env.sprint3`) | Groq `openai/gpt-oss-20b` (route), `openai/gpt-oss-120b` (answer) | 1 routing + 1 generation | 973 | 166 | 0.000225 | key works; rate limits measured |
| 3 | 2026-12-14T05:05Z | rate-limit probe, 2 calls × `max_tokens=5` | Groq `gpt-oss-20b`, `gpt-oss-120b` | 2 | ~20 | ~10 | 0.000010 | read `x-ratelimit-*` headers only |
| 4 | 2026-12-14T04:54Z | `provider_smoke.py` first attempt (gemini) | Gemini `gemini-3.5-flash-lite` | 1 | 0 | 0 | 0.000000 | same 429 |

| | |
|---|---|
| **Sprint 5 spend so far** | **USD 0.000235** |
| **Remaining of the USD 8 cap** | **USD 7.999765** |
| Per-pass cap (USD 3) | not consumed — no pass was started |

Notes:

* The Gemini calls cost nothing: free tier, and both attempts were refused at the quota
  check before any generation happened.
* `scripts/provider_smoke.py` appends its own machine rows to
  `docs/saas/evidence/sprint3/02_real_baseline_dev/provider_smoke_cost_rows.md` (its
  `COST_LOG` constant still points at Sprint 3); the two rows from row 2 above are
  reproduced there verbatim. Rows 1, 3 and 4 are only here.
* The pass that Step 2 needs has a *quota* cost, not a money cost, on the free tier —
  which is why it is blocked. On a paid Gemini key the same pass would cost well under the
  USD 3 per-pass cap (5–8 M input tokens at flash-lite rates); that projection is **not**
  a measured number and is deliberately not reported as one.
