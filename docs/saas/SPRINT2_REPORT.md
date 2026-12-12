# Sprint 2 — GO / NO-GO report

**Verdict: NO-GO for Sprint 3 (billing sandbox + staging).**

Date: 2026-02-12 · Branch `saas-productization` · Evidence: `docs/saas/evidence/sprint2/`

Read this with `docs/saas/BLOCKERS.md` open: **no real model was reachable this sprint**
(no `OPENAI_COMPAT_API_KEY` in the shell, `.env`, or Agent Drive — see B1), so every
number below is from the shipped **offline, deterministic providers**. That is a floor on
wiring, not a quality measurement of the hosted product, and it is also why the decision
rule in the mission cannot be satisfied yet.

## Provider triple (applies to every number in this table)

```json
{
  "llm_provider": "offline",
  "embedding_provider": "offline",
  "answer_generator": "ExtractiveGenerationLLM (offline, deterministic)",
  "router_prompt_version": "1.0.0"
}
```

## Gate table — held-out split, n = 194 cases over 25 documents, measured once

Source: `evidence/sprint2/09_heldout_final/report.md` (do not re-run to improve: see
STEP 9 note below).

| Gate | Target | Measured (95 % CI) | CI lower bound | Verdict |
|---|---|---|---|---|
| TOC success | >= 0.95 | 0.840 (21/25) [0.653, 0.936] | 0.653 | **FAIL** |
| recall@3 | >= 0.85 (CI-low >= 0.80) | 0.788 (115/146) [0.714, 0.846] | **0.714** | **FAIL** |
| recall@1 | >= 0.65 | 0.685 (100/146) [0.606, 0.755] | 0.606 | PASS |
| fallback rate | <= 0.20 | 0.129 (25/194) [0.089, 0.183] | 0.183 (upper) | PASS |
| answer correctness | >= 0.80 | 0.829 (121/146) [0.759, 0.881] | 0.759 | PASS |
| faithfulness | >= 0.90 | **not measured** — the harness has no faithfulness metric | — | **N/A** |
| unanswerable refused | >= 0.85 | 0.958 (46/48) [0.860, 0.989] | 0.860 | PASS |
| route p95 | <= 800 ms | 19.5 ms (offline router, 9.2 ms p50) | — | PASS (offline only) |

Two of the eight gates cannot be claimed: `faithfulness` is not implemented in the harness,
and `route p95` was measured on a deterministic local router whose latency says nothing
about a hosted model's round trip.

## Natural vs keyword questions

| Style | Cases | recall@3 | answer correctness |
|---|---|---|---|
| keyword | 194 (held-out) | 0.788 (115/146) [0.714, 0.846] | 0.829 (121/146) [0.759, 0.881] |
| natural | 0 | — | — |

`style=natural` questions require a model to write them (mission STEP 5) and no model was
reachable, so the benchmark remains keyword-only. Per-style reporting is wired
(`scripts/corpus_stats.py` emits `style` per split), so the natural batch needs only the
key. **Consequence:** the measured numbers are an upper bound on real user phrasing, since
keyword queries share vocabulary with the sections by construction.

## Cost (measured tokens x list prices, no real spend)

From `evidence/sprint2/10_report/measured_token_costs.md`:

| Model | per route call | per answer (median scope 3 703 tok) | per answer (mean scope 14 457 tok) | 100 answers over median documents |
|---|---|---|---|---|
| `claude-3-haiku-20240307` (ADR-0013 default) | $0.000588 | $0.001088 | $0.003777 | $0.4033 |
| `deepseek-chat` | $0.000620 | $0.001143 | $0.004046 | $0.4308 |
| `claude-sonnet-4-5` | $0.007059 | $0.013059 | $0.045321 | $4.8396 |

Measured inputs: router prompt median 2 053 tokens; routed scope median 3 703 vs whole
document 13 129 (70.3 % reduction); answer 400 chars. Actual spend this sprint: **USD
0.00** of the USD 15 cap (`evidence/sprint2/COST_LOG.md`).

## Decision rule applied

> GO to Sprint 3 only if recall@3 CI-low >= 0.80 AND answer correctness >= 0.80 on
> held-out with n >= 150, measured with the real model.

* n = 194 >= 150 ✔
* answer correctness 0.829 >= 0.80, but with the **offline extractive** answerer — not the
  real one ✘
* recall@3 CI-low **0.714 < 0.80** ✘ (point estimate 0.788 also below the 0.85 target)
* real-model requirement ✘ (B1)

**NO-GO.** Billing and staging work would be built on a product whose routing quality is
unproven on real documents at the target level and unmeasured on any real model.

## The next three fixes, in the order the evidence supports

| # | Fix | Expected effect | Basis |
|---|---|---|---|
| 1 | **Run the real-model baseline** (`export OPENAI_COMPAT_API_KEY=...`, then `python scripts/provider_smoke.py` and `python -m benchmark.runner --split dev`). Also fix B3: `benchmark/stages.generate_answer` always uses the offline answerer, so even a "real" run measures a real router with a fake answerer. | Converts every number in this report from a wiring floor into a product measurement. Until then no gate verdict is final. | B1, B3 |
| 2 | **A2 wrong section — 73 dev cases (44 % of failures).** Section granularity: split coarse chapter-level TOCs at numbered clause headings, then re-measure. Note the digest-vocabulary hypothesis was *tested and ruled out* this sprint (`07_fixes/02_router_digest_fidelity`: recall@3 +0.000, p = 0.81). | Recall@3 is the failing gate (0.788 vs 0.85, CI-low 0.714 vs 0.80). A2 is 44 % of failures, so it is the only lever large enough to close a 6-point gap. | `06_taxonomy/FAILURE_TAXONOMY.md` |
| 3 | **A1 needless fallback — 65 dev cases (39 %).** Calibrate the router confidence (Platt/isotonic on dev only) so fallback fires when routing is wrong, not when vocabulary is unusual. | 121/729 dev cases fall back; those become full-document retrievals, which is where the token saving is lost. Expected to raise recall without touching correctness. | `06_taxonomy/FAILURE_TAXONOMY.md` |

Corpus work also has one known hole: multi-section questions are 1.0 % of the held-out
split against a 15 % target (`05_corpus/GROWTH.md`, `multi_section_root_cause.txt`).
Meeting it needs documents with long parent chapters, not a looser definition.

## What the owner may claim publicly today (plain words)

* "The API installs from a clean wheel and starts without undeclared dependencies, and it
  refuses to boot in production with an unsafe CORS configuration." — true and now
  tested (`01_clean_install`, `02_cors`).
* "On 25 unseen documents and 194 questions, the router puts the right section in its
  top three 79 % of the time (±6 pts) and correctly refuses 96 % of unanswerable
  questions." — true **for the offline providers**, and must be said with that caveat.
* "A cold install, route and answer path costs under half a cent per 100 documents at the
  list price of our default model." — true as a token-and-price calculation, not a billed
  measurement.
* **Not claimable:** any quality figure attributed to a hosted model (Claude, DeepSeek),
  any faithfulness number, any natural-language-question performance, any latency figure
  for a hosted router. The headline in `README.md` and the site must keep the
  "offline providers" caveat attached wherever these numbers appear.

## What could not be run, and why

| Item | Status | Pointer |
|---|---|---|
| Real-model smoke test, dev baseline, held-out confirmation | BLOCKED — no API key | `BLOCKERS.md` B1 |
| Natural-language question set | BLOCKED — needs a model to write questions | `BLOCKERS.md` B1 |
| Router prompt search (STEP 8, 20+ candidates) | NOT DONE — every candidate must be scored by a model; scoring offline prompts with the offline router would measure the wrong thing | this report |
| Live adversarial/injection suite | BLOCKED — 429 on corpus ingestion, expired harness token | `BLOCKERS.md` B4 |
| Faithfulness gate | NOT IMPLEMENTED — no metric in the harness | gate table above |
| Real-router latency (p95 <= 800 ms) | NOT MEASURED — offline router only | gate table above |
| STEP 4 "real baseline" folder | Contains a BLOCKED record plus the offline same-split run it was compared against | `04_real_baseline/`, `04_offline_same_split/` |

## What this sprint did improve (measured, with tests)

| Change | Effect (dev split, paired McNemar) | Kept? |
|---|---|---|
| Benchmark answers with the shipped answerability gate (was silently disabled) | unanswerable refused 0.274 -> 0.871, +0.597 [+0.468, +0.726], 37 improved / 0 regressed, p = 3.3e-09 | yes |
| Benchmark scores the production TOC digest | recall@3 +0.000, correctness +0.012 (p = 0.55) | yes, as measurement fidelity only (ADR-0015) |
| Corpus: 48 -> 132 documents, held-out 6 -> 194 cases | enables the gate to be measured at all | yes |
| Question-cache keyed by document set | fixes a held-out run that reported 0 cases as a measurement | yes |
| Multi-section generation (span rule, clause-number hierarchy) | 0 -> 2 held-out cases; target still missed, root cause documented | yes |

## STEP 9 note (held-out was touched twice, both recorded)

The first held-out run produced **0 cases** because of the cache-key bug above: the harness
silently reported a gate table for zero measurements. It was deleted, the bug fixed with a
failing test, and the split run once more. No tuning was done on held-out failures; the
first run contained no cases at all.
