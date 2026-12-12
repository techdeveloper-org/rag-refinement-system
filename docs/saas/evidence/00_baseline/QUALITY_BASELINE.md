# Quality baseline — which providers produced the shipped numbers?

Phase 0.3. Question (G1): `e2e/prodtest/reports/qa_results.json` reports
recall@1 = 0.492 and answer accuracy = 0.477, while the README claims "9/9 quality
gates". Which providers produced those numbers, and are they real?

## Verdict: OFFLINE / DETERMINISTIC providers. Not Anthropic, not OpenAI.

Three independent pieces of evidence, all from the repo, not from memory:

1. **The harness says so.** `e2e/prodtest/live_scenarios.py:3` —
   *"Runs against a live local stack (SQLite + embedded Qdrant + offline providers...)"*.
   `qa_accuracy.py` is run against that same stack (`e2e/prodtest/qa_accuracy.py`
   docstring + `BASE_URL = http://127.0.0.1:8000`).
2. **The latency is physically impossible for a hosted LLM.** From
   `qa_results.json`: `route_ms_p50 = 50.8`, `answer_ms_p50 = 53.3`,
   `route_ms_p95 = 349.1`. A single Claude Haiku `messages.create` round-trip with
   a ~5 KB TOC prompt is 400–1500 ms p50 on a good day; `claude-opus-4-8` for the
   answer is slower still. 50 ms p50 is a local computation.
3. **The answer text is extractive, not generated.** The offline generator
   (`router/local_llm.py`) emits
   `Based on the routed sections, the document states: "<verbatim sentence>"`.
   `qa_results.json` `results[0].answer.answer_preview` is exactly that template.

Also confirmed: this machine has **no** `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`,
`GEMINI_API_KEY` or `DEEPSEEK_API_KEY` (checked by name only; the local `.env`
sets `LLM_PROVIDER=offline`, `EMBEDDING_PROVIDER=offline`). See ADR-0004.

## The measured numbers (recomputed from the JSON, not copied from the summary block)

n = 65 cases over 22 documents. 95 % CI = p ± 1.96·√(p(1−p)/n).

| Metric | k/n | value | 95 % CI | PRD/§6 target | Verdict |
|---|---|---|---|---|---|
| routing recall@1 | 32/65 | 0.492 | [0.371, 0.614] | ≥ 0.65 | **FAIL** |
| routing recall@3 | 35/65 | 0.538 | [0.417, 0.660] | ≥ 0.85 (CI-low ≥ 0.80) | **FAIL** |
| fallback rate | 14/65 | 0.215 | [0.115, 0.315] | ≤ 0.20 | **FAIL** (marginally) |
| answer correctness | 31/65 | 0.477 | [0.355, 0.598] | ≥ 0.80 | **FAIL** |
| answers carrying a citation | 65/65 | 1.000 | [1.000, 1.000] | — | — |
| route errors / answer errors | 0/65 | 0 | — | 0 | PASS |

An earlier run in the same directory (`qa_full.log`, 86 cases / 29 docs, 2026-12-03)
gives recall@1 0.500, recall@3 0.593, fallback 0.163, accuracy 0.419. Same
provider class, consistent with the 2026-12-08 run within the confidence intervals.

## What this means

* The README's "9/9 quality gates" claim refers to the *engineering* gates
  (contracts, security, isolation, NATS-style flows) that `live_scenarios.json`
  does exercise — all PASS in that file — **not** to the §6 retrieval-quality
  gates. The two claims were conflated. Fixed in `README.md` (Phase 1.6).
* The §6 quality gates have **never been measured with a real provider in this
  repository**, and cannot be measured on this machine (no keys). Any statement
  to the contrary would be fabrication.
* The offline number is still useful: it is a *floor* on pipeline wiring
  (TOC → route → section retrieval → citation) and it is deterministic, so it is
  the right thing to regress-test in CI with a golden set (Phase 1.5).

## What was built instead (honest substitute)

1. `benchmark/` — a real-document benchmark that records the provider triple
   (`llm_provider`, `embedding_provider`, `generation_model`) in every report and
   refuses to emit a "gate" table without it.
2. The provider abstraction of Phase 2.1 so a real run is one env var away
   (`OPENAI_COMPAT_BASE_URL=https://api.deepseek.com/v1`), documented in
   `docs/saas/RUN_BENCHMARK.md`.
3. `HANDOFF.md` item 1: "provide an Anthropic and/or DeepSeek key and run
   `make benchmark`" with the exact command and the two files that consume it.

Reproduce:

```bash
python -m benchmark.runner --split heldout --report docs/saas/evidence/benchmark/$(date +%F)
```
