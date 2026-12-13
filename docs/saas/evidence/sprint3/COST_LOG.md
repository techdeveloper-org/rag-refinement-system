# Sprint 3 — paid-API cost log

Spend cap: USD 15.00. Keys come only from the environment (never committed).

**Actual spend so far: USD 0.00.** Every run to date was on a free tier:
Groq free (blocked by its 8k token/minute ceiling) and Google AI Studio free tier.

| step | run | provider triple (router / generation / judge) | calls | tokens (measured) | billed USD |
| --- | --- | --- | --- | --- | --- |
| 00 | provider_smoke, Groq (blocked) | <unset> | 0 | 0 | 0.00 |
| 02 | provider_smoke, Groq free | gpt-oss-20b / gpt-oss-120b / qwen3.8-27b | 2 | 1,190 in / 361 out | 0.00 (free tier) |
| 02 | dev baseline attempt, Groq free | same | aborted at HTTP 413 | ~15k before abort | 0.00 |
| 02 | dev pilot, Groq free (n=2) | same | 4 | ~2.4k in / 0.4k out | 0.00 |
| 02 | provider_smoke, Gemini free | 3.5-flash-lite (all roles) | 2 | 1,128 in / 133 out | 0.00 |
| 02 | dev pilot, Gemini free (n=20, judge ON) | 3.5-flash-lite (all roles) | 60 | log in `02_real_baseline_dev/dev_pilot_gemini.log` | 0.00 |

Notes:

* `scripts/provider_smoke.py` also appends to the Sprint-2 log; its cost column there uses
  the repository price table, which has **no Gemini entry**, so those two rows show a
  conservative USD 0.07 that was **not** billed (free tier). The table above is the
  authoritative record.
* Free-tier terms: Groq free is 8k tokens/minute per model (BLOCKERS B5); the Gemini free
  tier may use prompts to improve Google's models — acceptable for the public corpus used
  here (NIST/RFC/arXiv), **not** for customer documents.
* Once a paid key is enabled, every call is priced from `config/model_prices.yaml`
  (Groq list prices added) and appended by the same script.
