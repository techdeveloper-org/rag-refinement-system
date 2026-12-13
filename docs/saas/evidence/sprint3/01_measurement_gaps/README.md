# Step 1 — measurement gaps closed (no model required)

## What this directory is

`offline_mechanism_check/` is **not a quality measurement**. It is a
wiring/sanity check that the two new report columns (faithfulness, citation
precision) populate end-to-end, run with `LLM_PROVIDER=offline`:

```
$ LLM_PROVIDER=offline python -m benchmark.runner --split dev --limit 3 \
    --out docs/saas/evidence/sprint3/01_measurement_gaps/offline_mechanism_check
```

Provider triple recorded by that run: router `offline heuristic (no model)`,
generation `none (extractive)`, answer generator `ExtractiveGenerationLLM (offline, deterministic)`.

The 1.000 faithfulness in that report is a **property of the offline answerer**
(it emits only verbatim sentences copied from the routed page range, so its claims
are supported by construction). It says nothing about a hosted model and must
never be quoted as a real-model faithfulness number. It is also the reason the
metric is credible: an extractive answerer that failed it would prove the metric
broken.

## Step 1a — B3 closed

`benchmark/stages.py` now builds the answerer the shipped API would build:

* `LLM_PROVIDER=offline|deterministic|local` (or unset) → `ExtractiveGenerationLLM`
  with the production answerability threshold (unchanged behaviour);
* anything else → `backend.app.providers.registry.build_generation(provider)`, the
  same factory `POST /v1/answer` uses.

Hosted abstention is detected by `HOSTED_REFUSAL_MARKERS` (the extractive marker
list does not match "the context does not contain the answer"), so `refusal_rate`
is measurable against a real model. The report's provider triple now names the
generator that actually ran plus `ROUTER_MODEL` / `GENERATION_MODEL`.

Tests: `tests/test_benchmark_provider_generation.py` (10).

## Step 1b — faithfulness + citation precision

`benchmark/faithfulness.py` (deterministic string-overlap level, always on) and
`benchmark/judge.py` (one-call-per-claim model judge, only when the provider is
real and `FAITHFULNESS_JUDGE != 0`).

Definitions are fixed in the module docstring and reported with 95 % Wilson CIs:

* `faithfulness` = supported claims / claims (refusals excluded — they assert nothing);
* `citation_precision` = citations naming a routed section whose text supports the
  claim / all citations.

`faithfulness` is now in `GATES` at 0.90. A run with no claims reports
`not measured` / `N/A`, never a pass on an empty denominator.

Tests: `tests/test_benchmark_faithfulness.py` (17), `tests/test_benchmark_judge.py` (13),
`tests/test_benchmark_faithfulness_runner.py` (6).

Bugs found and fixed while implementing (each has a regression test):

1. The sentence splitter's whitespace class also matches U+00A0, so protecting
   `pp. 2-3` with a non-breaking space still split the citation. The placeholder is
   now U+0001.
2. The offline answerer's footer has no terminator between it and the citation, so
   a per-sentence filter could not remove it; boilerplate is now stripped by
   sentence span, and the cut never lands inside a citation bracket.
3. Two cited quotes where the first ends in a formula (no full stop) merged into
   one claim with two citations, which made citation precision demand that both
   sections support the merged text. Claim boundaries now include "new quote after
   a citation bracket".
