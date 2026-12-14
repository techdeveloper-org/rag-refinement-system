# Step 0 — gate and preflight: **BLOCKED, no key with enough quota**

**Verdict: `BLOCKED: no key with enough quota`.** The code is not the problem: the full
suite, the runner and the smoke test all run. The credential in the env files is a
free-tier key whose daily request cap (500/model) is below the pass size (794 router
requests + 729 generation requests), and the paid-tier metric never appears in any
response. No real-model pass was started, because one could not finish (rule 7).

Environment checked (names from `backend/app/settings.py`):

| env file | base URL | tier (measured) | usable for a dev pass |
| --- | --- | --- | --- |
| `.env.sprint4.gemini` | `generativelanguage.googleapis.com/v1beta/openai` | free, 500 req/day/model | **no** — 794 > 500 |
| `.env.sprint3.gemini` | same, same key hash | free, 500 req/day/model | no |
| `.env.sprint3` | `api.groq.com/openai/v1` | free, 1000 req/day + 8k tokens/min | **no** — needs ≥ 15 h of pacing per pass |
| shell environment | — | unset | — |

Both keys authenticate: Gemini lists 66 models and answers embeddings; Groq completes a
routing and a generation call. The blocker is quota, and it is the same one that killed
Sprint 4 (BLOCKERS B5, B7) — the owner's expectation that a paid/high-quota key would be
in the env file this time is not what the files contain.

## Evidence in this folder

| file | what it is |
| --- | --- |
| `pytest_final.log` | full suite on the final tree (`EXIT=` line at the end) |
| `pytest_rerun.log` | full suite before Step 1/Step 0 code changes; 1 pre-existing flake |
| `provider_smoke_gemini.log` | smoke test → HTTP 429, `…free_tier_requests … limit: 500` |
| `provider_smoke_groq.log` | smoke test → exit 0 (key works; rate limits below) |
| `endpoint_limits.txt` | measured quotas per endpoint and the derived pacing time |
| `router_prompt_sizes.txt` | per-document router prompt tokens (90 dev documents, hierarchy) |
| `pass_budget.txt` | **preflight table**: requests, tokens, per-role verdict vs the cap |

## Preflight table (from `pass_budget.txt`, no model call)

```
  documents / cases           729 cases (551 answerable, 178 unanswerable)
  hierarchy stages used by     65 case(s)
  router requests (minimum)    794
  generation requests          729
  judge requests (sampled)     334 (219 answers x 1.53 claims)
  router input tokens          2,147,179
  generation input tokens      5,053,054 (avg scope 6,931 tokens/case)

  role          requests   vs the endpoint's limit
  router             794   CANNOT FINISH (794 > 500/day)
  generation         729   CANNOT FINISH (729 > 500/day)
  judge              334   fits (500/day, one model)

  verdict: CANNOT FINISH
```

On Groq the request counts fit (1000/day/model, one model per role) but the token ceiling
does not: 2.15 M router + 5.05 M generation input tokens at 8,000 tokens/minute is
**≥ 15 hours** per pass.

## Test suite

* Full suite, pre-change tree (`pytest_rerun.log`): ran to 100 %, **1 failure**,
  `tests/saas/test_accounts.py::TestApiKeys::test_plaintext_key_is_never_listed`. The test
  asserts that the random tail of a freshly created API key is absent from the listing
  JSON; the tail happened to be the single character `w`, which occurs in the listing
  anyway (`"answer"`). It is a **pre-existing flaky assertion, not a code defect**: the
  same test passes 5/5 in isolation (run in this session), and it does not touch anything
  Sprint 5 changed. It was **not edited** — editing a test to pass is forbidden here.
* Full suite, final tree with the Sprint-5 changes (`pytest_final.log`): ran to 100 %,
  **0 failures**, `EXIT=0` (the `EXIT=` line is the last line of the log). The flaky
  account test passed on this run, which is consistent with it being probabilistic.
* Sprint 5's own new tests: `tests/test_benchmark_resume.py` (6) and
  `tests/test_pass_budget.py` (6) — 12 passed.

## Why no pass was attempted

Rule 7: never start a pass that cannot finish. With 794 router requests needed and 500
available per model per day, a dev pass stops around case 400 — which is exactly how four
Sprint-4 attempts burned their quota and produced nothing. The two things that would have
made a pass survivable were missing and are now in place (Step 1, this branch):

1. a per-case journal so an interruption keeps finished work, and `--resume`;
2. a hard `--max-requests` guard, so a pass that cannot finish refuses to start.

The remaining requirement is a key whose daily quota is above ~800 requests/day/model and
whose token ceiling allows ~2 k tokens/minute of router traffic — i.e. a paid Gemini key,
or ~$1–2 of Groq paid credit.
