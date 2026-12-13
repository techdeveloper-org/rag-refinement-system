# Sprint 4 — progress (resume here after a context reset)

**Current step:** Step 1 (B6 hierarchical routing) implemented and tested; offline
before/after measurement running. Step 0 complete: **KEYED=true**.

**Branch:** `sprint4` (from `main` at `22b87bc`).

## Status

| Step | State | Evidence |
| --- | --- | --- |
| 0 — setup, tests, key check | DONE, KEYED=true | `evidence/sprint4/00_setup/` |
| 1 — B6 hierarchical routing | code + tests done, measuring | `evidence/sprint4/01_hierarchy/` |
| 2 — real-model dev baseline | running (Gemini free tier) | `evidence/sprint4/02_real_baseline_dev/` |
| 3 — natural-language questions | not started | — |
| 4a — split coarse TOC entries (A2) | not started | — |
| 4b — re-measure on dev | not started | — |
| 5 — router confidence calibration (A1) | not started | — |
| 6 — router prompt search | not started | — |
| 7 — live adversarial suite | not started | — |
| 8 — held-out once + report | not started | — |

## Environment facts (verified this sprint)

* Two working free-tier credentials, both from a gitignored env file, never printed:
  * `.env.sprint3` — Groq, `router=openai/gpt-oss-20b`, `generation=openai/gpt-oss-120b`.
    **Cannot carry the dev split** (BLOCKERS B5: 8k tokens/minute, 413 on big TOCs).
  * `.env.sprint4.gemini` — Gemini OpenAI-compatible endpoint, roles spread over three
    `*.flash-lite` models so each role has its own daily request bucket:
    `router=gemini-3.5-flash-lite`, `generation=gemini-3.1-flash-lite`,
    `judge=gemini-flash-lite-latest`. Probe: `evidence/sprint4/02_real_baseline_dev/model_probe.txt`
    (`gemini-2.5-flash-lite` is listed by `/models` but the chat endpoint returns 404 —
    do not use it.)
* Full test suite at branch point: exit 0 (`evidence/sprint4/00_setup/full_test_suite.log`).
* Judge cost control: `FAITHFULNESS_JUDGE_SAMPLE=0.3` (ADR-0023), sample is a SHA-256 of
  the case id and the report prints `answers judged: N of M`.

## Checklist

- [x] Step 0 — branch `sprint4`, full suite exit 0, `--check` exit 0, Groq+Gemini smoke
      exit 0 with model ids printed
- [x] Step 1 — `router/hierarchy.py`, budget `ROUTER_PROMPT_TOKEN_BUDGET` (default 12000),
      wire-up in `router/graph.py` + `RouterOutput.hierarchy`, 13 tests
      (`router/tests/test_hierarchy.py`), settings + `.env.example` entry, ADR-0022
- [x] Step 1 — judge answer sampling (ADR-0023) + `tests/test_judge_sampling.py`
- [ ] Step 1 — offline before/after measurement (running)
- [ ] Step 2 … Step 8

## Last command run

```
$ ROUTER_PROMPT_TOKEN_BUDGET=100000000 python -m benchmark.runner --split dev \
    --modes evidence --provider offline \
    --out docs/saas/evidence/sprint4/01_hierarchy/dev_offline_single_call   # then
$ ROUTER_PROMPT_TOKEN_BUDGET=12000 python -m benchmark.runner --split dev \
    --modes evidence --provider offline \
    --out docs/saas/evidence/sprint4/01_hierarchy/dev_offline_hierarchical
```

## Next 3 actions

1. When both offline runs finish: `python scripts/paired_compare.py` on the two
   `results.json` (all cases, and again with `--doc` for the documents that fit under
   the cap). Keep/revert per rule 2; write `evidence/sprint4/01_hierarchy/REPORT.md`.
2. Step 2 — `python scripts/run_with_env.py --env-file .env.sprint4.gemini -- python -m
   benchmark.runner --split dev --modes evidence --out
   docs/saas/evidence/sprint4/02_real_baseline_dev/dev_real` (background, log alongside).
3. Then Steps 3 → 8 in order; held-out exactly once, in Step 8.
