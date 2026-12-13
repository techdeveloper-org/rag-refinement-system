# Gemini pilot — what this folder is (and is not)

**Not the Step-2 baseline.** n=20 cases (5 documents × 4 answerable + refusal cases,
`--modes evidence`), model `gemini-3.5-flash-lite` on the Google AI Studio **free tier**,
used to prove the harness works against a hosted model with the faithfulness judge on.

Command:

```
python scripts/run_with_env.py --env-file .env.sprint3.gemini -- \
  python -m benchmark.runner --split dev --limit 5 --per-doc 6 --modes evidence \
  --out docs/saas/evidence/sprint3/02_real_baseline_dev/dev_pilot_gemini
```

## Two runs, same configuration

The first attempt (before the shared rate budget existed) was rate limited but not
actually killed, so it finished at 06:24:31 while a second run was already in flight.
Both used the same triple; they differ only where the judge call was lost to a 429 (a
lost judge call falls back to the deterministic string check):

| run | finished (UTC) | wall | faithfulness |
|---|---|---|---|
| A | 06:24:31 | 398.7 s | 0.569 (33/58) |
| B (files on disk) | 06:32:14 | 564.3 s | 0.590 (36/61) |

Neither number is a gate: n=20 gives a 95 % CI of about ±0.2, and `flash-lite` is the
weakest model on the free tier (the 3.x `flash` models are reasoning models that spend
the output budget on thinking tokens — measured: empty content at `max_tokens=8`, 30-85 s
per call).

## What the pilot did prove

* the shipped adapters talk to a hosted endpoint (router returns valid JSON in the
  allowed-id schema; the generator returns cited prose);
* the faithfulness judge runs one call per claim and its verdicts reach the report;
* citations in `[...]` (and the full-width `【...】`) are parsed; citations naming a
  section the router never sent are counted separately;
* the provider triple, including the pooled per-role description, is printed.

## What it did not prove

Anything about the gates. `answer_correctness` failures here are mostly the rubric
(auto-generated keyword questions vs a paraphrasing model), not wrong answers — e.g.
"Hardware and Schedule" is named correctly while the keyword "machine" is absent.
