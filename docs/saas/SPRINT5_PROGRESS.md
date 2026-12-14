# Sprint 5

## BLOCKED: no key with enough quota

Step 0 stopped the sprint. The env files carry free-tier keys (measured, not assumed):
Gemini `500 requests/day/model` — and the `gemini-3.5-flash-lite` bucket was already
exhausted on 2026-12-14 — while a dev pass needs **794 router + 729 generation** requests;
Groq has `1,000 requests/day` but `8,000 tokens/minute`, and the pass needs 2.15 M + 5.05 M
input tokens (≥ 15 h of pacing per pass). A paid/high-quota key was expected in the env
file this time; it is not there. No pass was started (rule 7), so **no Sprint-5 metric
exists** and **no gate is decided**. Details: `evidence/sprint5/00_preflight/REPORT.md`,
`BLOCKERS.md` B8.

**Branch:** `main` (Sprint 4 ended at `9887f13`; this sprint's commit is `9178360`).

The decision document for this sprint is `docs/saas/SPRINT5_REPORT.md` (no gate number
exists, because no pass ran).

## Step state

| Step | State | Evidence |
| --- | --- | --- |
| 0 — gate and preflight | **DONE → BLOCKED** (tier + pass size measured; full suite; smoke test) | `evidence/sprint5/00_preflight/` |
| 1 — resumable pass + route_confidence | **DONE** (journal, `--resume`, `--max-requests`; 12 new tests) | `evidence/sprint5/01_resume/` |
| 2 — complete real dev pass | **NOT RUN** — cannot finish on this quota | — |
| 3 — where quality is lost | NOT RUN (needs Step 2 outcomes) | — |
| 4 — confidence calibration | NOT RUN (needs Step 2 route_confidence, which the journal now keeps) | — |
| 5 — clause-level TOC split, re-measured | NOT RUN (needs a dev pass) | — |
| 6 — generation/citation prompt work | NOT RUN (needs a dev pass per change) | — |
| 7 — router prompt search + natural questions | NOT RUN (480+ requests) | — |
| 8 — held-out once + report | NOT RUN | — |

## What Step 1 delivered (the only code change)

* `benchmark/journal.py` — each finished case is appended to `<out>/cases.jsonl` and
  fsynced before the next request; `load_journal` skips a torn tail; `resume_partitions`
  splits finished from pending. `route_confidence` is recorded per case (it already was
  in `results.json`, now it also survives a kill).
* `benchmark/runner.py` — `--resume`, `--max-requests N` with a pre-start refusal, a fresh
  pass archives the old journal instead of mixing two code versions, and
  `estimate_requests()`.
* `benchmark/stages.py` — `CaseOutcome.from_dict` so a resumed case carries exactly the
  metric inputs the original measured.
* `scripts/pass_budget.py` — the preflight table as one command (no model call).
* Verified with the real CLI on offline cases: `--max-requests 1` refused to start,
  a resumed run restored 1 of 2 cases and kept `route_confidence` 0.9923 / 0.7214
  (`evidence/sprint5/01_resume/`).

## Last commands

```
python -m pytest -q -p no:cacheprovider                       # EXIT=0, 0 failures -> evidence/sprint5/00_preflight/pytest_final.log
python scripts/run_with_env.py --env-file .env.sprint4.gemini -- python scripts/provider_smoke.py   # EXIT=1, 429 free tier
python scripts/run_with_env.py --env-file .env.sprint3        -- python scripts/provider_smoke.py   # EXIT=0, Groq works
python scripts/pass_budget.py --split dev --cases ... --sizes ... --daily-cap 500   # EXIT=3 CANNOT FINISH
python -m benchmark.runner --split dev --limit 1 --per-doc 4 --provider offline --out ... --resume
```

## Next three actions (the moment a paid key exists)

1. Copy `.env.example` to `.env.sprint5` (gitignored), paste the paid key and model ids
   copied from the `/models` list the smoke test prints; set `FAITHFULNESS_JUDGE_SAMPLE=0.3`,
   one model per role (`ROUTER_MODEL`, `GENERATION_MODEL`, `FAITHFULNESS_JUDGE_MODEL`).
2. `python scripts/run_with_env.py --env-file .env.sprint5 --check` then
   `python scripts/run_with_env.py --env-file .env.sprint5 -- python scripts/provider_smoke.py`
   — must exit 0 and report a non-free tier (no `…free_tier_requests` in the 429 body).
3. `python scripts/run_with_env.py --env-file .env.sprint5 -- python -m benchmark.runner
   --split dev --modes evidence --max-requests 2000 --out
   docs/saas/evidence/sprint5/02_real_baseline_dev/dev_real` → then Step 3 (failure
   taxonomy) from `failures.csv`; if the pass is cut off, re-run the same command with
   `--resume` and nothing is lost.

## Facts worth not rediscovering

* The `.gemini` env files (`.env.sprint3.gemini`, `.env.sprint4.gemini`) hold the **same
  key hash** as Sprint 4 — nothing was rotated or upgraded between sprints.
* Gemini free tier answers `/models` and embeddings happily while generation is capped:
  a working key is not proof of usable quota. Check the 429 body's `quotaMetric`.
* Groq returns `x-ratelimit-limit-requests` / `-tokens` headers; read them instead of
  guessing the free-tier limits (1,000/day, 8,000/min measured here).
* `scripts/provider_smoke.py` still writes its machine cost rows into the **sprint-3**
  evidence folder (`COST_LOG` constant). Its Sprint-5 rows were copied into
  `evidence/sprint5/COST_LOG.md` and the sprint-3 files were restored, so sprint-3
  evidence stays immutable.
* `tests/saas/test_accounts.py::TestApiKeys::test_plaintext_key_is_never_listed` is a
  pre-existing flake (it asserts a 1-character key tail is absent from unrelated JSON);
  it passes 5/5 in isolation. Not edited (rule: never edit a test to pass).
