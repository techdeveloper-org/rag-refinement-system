# BLOCKED: no API key

`python scripts/provider_smoke.py` exits **2** (`evidence/sprint3/00_gate_check/smoke.txt`):
`OPENAI_COMPAT_API_KEY` is unset in the shell, there is no `*_API_KEY` entry in the
checked-in `.env`, and the environment has no `GEMINI_API_KEY` / `ANTHROPIC_API_KEY` /
`DEEPSEEK_API_KEY` either (names checked against `backend/app/settings.py`).

Per the sprint-3 rules, Steps 2, 3 (model half), 4, 5, 6, 7 and 8 were **not run**, and
**no offline number was produced or reported as a real one**. Only Step 1 (code fixes
that need no model) was done. Provider triple for the blocked run: router `<unset>`,
generation `<unset>`, embedder `unset`.

---

# Sprint 3 — progress

**Current step:** Step 1 complete → stopped at the gate (Step 0 rule).

**Checklist**

- [x] Step 0 — gate check: BLOCKED (exit 2, no key) — `evidence/sprint3/00_gate_check/`
- [x] Step 1a — B3 fixed: `benchmark/stages.py::build_answer_generator` builds the real
      generator via `backend.app.providers.registry.build_generation` for any non-offline
      `LLM_PROVIDER`; hosted refusals detected; provider triple reports the generator,
      router model and generation model. Tests written first (10).
- [x] Step 1b — faithfulness + citation precision with 95 % CIs
      (`benchmark/faithfulness.py`, judge in `benchmark/judge.py`, `faithfulness` in
      `GATES` at 0.90, `not measured` on an empty denominator). 36 tests.
- [x] Step 1c — B2 closed: 19 findings audited as test fixtures, baseline 38 → 57,
      CI-equivalent secrets check green, bandit green. ADR-0018.
- [~] Step 2 — attempts so far, none of them the baseline:
      * real **pilot** on Groq (n=2 cases) — harness proven end to end, not a baseline
        (`evidence/sprint3/02_real_baseline_dev/dev_pilot_real/`)
      * full dev run on Groq free tier — **blocked**, HTTP 413 at an 8,000 token/minute
        request ceiling (BLOCKERS B5)
      * real **pilot on Gemini** (n=20, evidence mode, judge ON) — harness proven with a
        hosted model end to end: recall@3 0.850, recall@1 0.700, correctness 0.550,
        faithfulness 0.569 judged. n=20 gives CI ±0.2 and the model was a free-tier
        `gemini-3.5-flash-lite`, so this is a wiring pilot, not the baseline
        (`evidence/sprint3/02_real_baseline_dev/dev_pilot_gemini/`)
      * offline dev re-run after the metric fixes (n=729) for comparison:
        recall@3 0.750, recall@1 0.623, correctness 0.786, refusal 0.955,
        faithfulness 0.999 (2742/2744)
- [x] Enablers built while blocked: pacing/backoff, per-role endpoints
      (router/generation/judge on different free tiers), `--modes evidence`
- [ ] Steps 3–8 — need a paid/keyed endpoint (BLOCKERS B5)

**Evidence**

| Path | What it is |
|---|---|
| `evidence/sprint3/00_gate_check/smoke.txt` | the blocked gate check (exit 2) |
| `evidence/sprint3/00_gate_check/full_test_suite.log` | whole `tests/` suite, exit 0 |
| `evidence/sprint3/01_measurement_gaps/` | Step 1a/1b record + an **offline** mechanism check (not a quality measurement) |
| `evidence/sprint3/01c_secrets_audit/` | Step 1c audit table, pre/post CI scans, bandit |
| `evidence/sprint3/COST_LOG.md` | spend log (USD 0.00 spent; no paid call was possible) |
| `.env.sprint3` + `scripts/run_with_env.py` | local key file (gitignored) and the loader that puts it into the environment; 7 tests in `tests/test_run_with_env.py` |

**Last command run**

```
$ python -m pytest tests/ -q        # exit 0
$ python scripts/provider_smoke.py  # EXIT=2  (BLOCKED: no API key)
```

Commit: `6bdb92a fix(bench): real generator when a provider is set, and measure faithfulness (Sprint 3 Step 1)`.

**Decisions recorded** (`docs/saas/DECISIONS.md`): ADR-0016 (benchmark answers with the
provider's real generator), ADR-0017 (faithfulness is a gate; the judge runs only on a
real provider), ADR-0018 (the 19 `tests/saas` findings are false positives, acknowledged
in the baseline).

**Next 3 actions (both free keys are now wired and proven)**

0. Free tiers work for pilots (`python scripts/run_with_env.py --env-file
   .env.sprint3.gemini -- ...`), but a full dev split is 729 requests / 11.6M tokens and
   needs a paid endpoint (BLOCKERS B5): Groq Dev Tier ~USD 1, DeepSeek ~USD 0.8.
1. Paste the key into `.env.sprint3` (local, gitignored by `.env.*`) on the
   `OPENAI_COMPAT_API_KEY=` line, then
   `python scripts/run_with_env.py --check` → exit 0, and
   `python scripts/run_with_env.py -- python scripts/provider_smoke.py` → must exit 0 and
   print the model ids it will use. The loader exists because the adapters read
   `os.environ`, which pydantic's `.env` does not populate
   (`evidence/sprint3/00_gate_check/env_loader_wiring_proof.txt`).
2. Step 2 — `python -m benchmark.runner --split dev` with the real provider; check the
   provider triple at the top of `report.md` names the real router/generator, and diff it
   against the offline dev run in one table. Re-budget the judge against the USD 15 cap
   first (one call per claim, ~1.2k input tokens each).
3. Step 3 — natural-language questions (`style=natural`, a model/prompt different from
   the router's), then Steps 4–8 in order, held-out exactly once.
