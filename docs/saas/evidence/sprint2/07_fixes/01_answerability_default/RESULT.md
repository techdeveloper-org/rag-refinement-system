# Fix 01 — the benchmark must answer with production settings (KEEP)

## Goal

The taxonomy on the first real dev split run put **A5 (unanswerable answered, 45
cases)** first. Diagnosis before touching the answerer: the harness built its
extractive answerer with

```python
ExtractiveGenerationLLM(min_query_coverage=float(
    os.environ.get("EXTRACTIVE_MIN_QUERY_COVERAGE", "0") or 0))
```

so with the variable unset the shipped answerability gate (default
`Settings.extractive_min_query_coverage = 0.45`) was **off**: a benchmark-only
configuration production never runs. This is the same class of bug as Sprint 1's F1
(the harness measured the raw router instead of `POST /v1/route`).

## Change (one thing)

`benchmark/stages.py` gained `answerer_min_query_coverage()`, which returns the
environment override when set and `Settings.extractive_min_query_coverage`
otherwise. `generate_answer()` now uses it. No production code changed; the
product's behaviour was already correct.

Tests first (`tests/test_benchmark_answerer_config.py`, 3 tests, red before the
change): the harness value equals the shipped setting; an explicit override still
wins; and the literal `"0"` default cannot come back.

## Verification

`python -m benchmark.runner --split dev --provider offline --out .../after`

| Metric | before (gate off) | after (gate on) | Δ | Δ 95 % CI | regressions | improvements | McNemar p |
|---|---|---|---|---|---|---|---|
| unanswerable **refused** | 0.274 (17/62) | 0.871 (54/62) | **+0.597** | [+0.468, +0.726] | **0** | **37** | **3.25e-09** |
| answerable **correct** | 0.727 (136/187) | 0.717 (134/187) | −0.011 | [−0.027, +0.000] | 2 | 0 | 0.479 (n.s.) |

Gate: `refusal_rate 0.274 → 0.871` (target ≥ 0.85 now **PASS**).
Collateral damage is 2 answerable cases turned into refusals and is not
statistically significant (p = 0.48), which satisfies the "zero or near-zero
regressions" rule; recall@3 is bit-identical (0 regressions).

Taxonomy after (`taxonomy_after/FAILURE_TAXONOMY.md`): A5 **45 → 8**, so the
ranking becomes A2 (40) > A1 (17) > A5 (8) > A3 (7) > A4 (6). The next fix targets
A2.

Files: `compare_unanswerable.md`, `compare_answerable.md`,
`taxonomy_after/`, `after/report.md`.
