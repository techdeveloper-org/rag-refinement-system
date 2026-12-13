# Sprint 4 — progress (resume here after a context reset)

**Status: sprint ended NO-GO on power.** Steps 0, 1, 4a and 7 are complete and
committed; Step 2 was attempted four times and blocked by the free tier's daily request
cap (B7); Steps 3, 4b, 5-fit, 6-run and 8 were not run for the same reason. The decision
document is `docs/saas/SPRINT4_REPORT.md`.

**Branch:** `sprint4` (from `main` at `22b87bc`).

## Commits

| commit | what |
| --- | --- |
| `a69d621` | Step 1 — hierarchical routing above the prompt budget (B6) + judge sampling (ADR-0023) |
| `6ca9e70` | Step 4a — clause-level TOC split, default **off** (ADR-0024) + TOC-aware question cache key |
| `e2b2ff4` | Step 5 infrastructure (calibration + fit CLI) + Step 7 adversarial suite (real model 4/4) |
| `HEAD` | Step 2 blocker record (B7), Sprint 4 report, progress, cost log |

## Step state

| Step | State | Evidence |
| --- | --- | --- |
| 0 — setup, tests, key check | DONE, KEYED=true | `evidence/sprint4/00_setup/` |
| 1 — B6 hierarchical routing | **DONE, kept** (coverage 90/90, 83 fit-documents bit-identical) | `evidence/sprint4/01_hierarchy/REPORT.md` |
| 2 — real-model dev baseline | **BLOCKED after 4 attempts** (125 and 50 cases before the daily cap) | `evidence/sprint4/02_real_baseline_dev/REPORT.md` |
| 3 — natural-language questions | NOT RUN (needs ~300 generation calls + its own dev pass) | — |
| 4a — clause-level TOC split | **DONE, shipped off** (offline dev flat: −0.004, p=0.48) | `evidence/sprint4/04a_toc_split/REPORT.md` |
| 4b — real re-measure of 4a | NOT RUN (needs a dev pass) | — |
| 5 — confidence calibration (A1) | INFRA + 12 tests DONE, **not fitted** (needs a dev pass recording route confidence) | `router/calibration.py` |
| 6 — router prompt search | 24 candidates + harness DONE, **minibatch not run** (480 requests) | `router/prompts_candidates.py` |
| 7 — adversarial/injection, real model | **DONE, 4/4 passed** | `evidence/sprint4/07_adversarial/REPORT.md` |
| 8 — held-out once + report | NOT RUN (no quota); report written as NO-GO | `docs/saas/SPRINT4_REPORT.md` |

## Resume plan (fresh quota day, no code change)

1. `ROUTER_MODEL=gemini-3.5-flash-lite GENERATION_MODEL=gemini-3.1-flash-lite
   FAITHFULNESS_JUDGE=0 python scripts/run_with_env.py --env-file .env.sprint4.gemini --
   python -m benchmark.runner --split dev --modes evidence --per-doc 1
   --out docs/saas/evidence/sprint4/02_real_baseline_dev/dev_real`
   (271 router + 271 generation requests = one untouched bucket per role.)
2. `python scripts/fit_router_calibration.py --results <that results.json> --out
   docs/saas/evidence/sprint4/05_calibration/router_calibration.json`, then re-run dev with
   `ROUTER_CALIBRATION_FILE` set and compare the fallback rate (A1).
3. Held-out, exactly once: `python -m benchmark.runner --split heldout --modes evidence
   --per-doc 8 --out docs/saas/evidence/sprint4/08_heldout` → fill the gate table in
   `SPRINT4_REPORT.md` with real numbers; GO only when n ≥ 150 and recall@3 CI-low ≥ 0.80,
   correctness ≥ 0.80, faithfulness ≥ 0.90, refusal ≥ 0.85.

## Facts worth not rediscovering

* Free tier caps are **requests/day per model**: 500 on `*.flash-lite`, 20 on
  `gemini-3.8-flash`, 0 on 3.7/4-neon/flash-latest; a `-preview` id shares its stable id's
  bucket. Never run two real-model passes at once (they share the project quota → 429
  bursts).
* `gemini-2.5-flash-lite` is listed by `/models` but 404s on chat.
* Judge cost control: `FAITHFULNESS_JUDGE_SAMPLE` (answer-level SHA-256 sample, ADR-0023);
  the report prints `answers judged: N of M`.
* `TOC_SPLIT_COARSE_CLAUSES` defaults to **false** (ADR-0024); `ROUTER_PROMPT_TOKEN_BUDGET`
  defaults to 12,000; `ROUTER_CALIBRATION_FILE` unset = no calibration.
