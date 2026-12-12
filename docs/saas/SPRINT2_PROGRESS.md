# Sprint 2 — Progress Log

Branch: `saas-productization`
Owner does not answer questions; ambiguity is resolved in `docs/saas/DECISIONS.md`.

## Current state

- Current step: **STEP 1 in progress**
- Last command: `python -c "import email_validator"` (installed locally, undeclared in pyproject)
- Cost so far: **USD 0.00** of the USD 15 cap (no paid API key present in the environment)

## Checklist

- [ ] STEP 1 — pydantic[email] declared + clean-import test + CI clean-venv gate
- [ ] STEP 2 — unsafe CORS default (verify existing production guard, add/confirm tests, evidence)
- [ ] STEP 3 — real model provider smoke test  **BLOCKED: no OPENAI_COMPAT_API_KEY in the environment**
- [ ] STEP 4 — real-model dev baseline (offline same-split baseline will be saved as the substitute)
- [ ] STEP 5 — grow/clean the benchmark corpus to >= 25 heldout docs / >= 150 heldout cases
- [ ] STEP 6 — failure taxonomy on the real (or offline) provider
- [ ] STEP 7 — fix the top failure categories, one at a time, paired McNemar
- [ ] STEP 8 — router prompt optimisation on dev
- [ ] STEP 9 — single held-out confirmation + adversarial suite
- [ ] STEP 10 — GO / NO-GO report

## Next 3 actions

1. Add `pydantic[email]` to `pyproject.toml`, `tests/test_clean_import.py`, and the CI clean-install job.
2. Verify in a brand-new venv that `import backend.app.main` prints `OK`; save the output.
3. Scan for other undeclared runtime imports and record the result.

## Open problems

- No `OPENAI_COMPAT_API_KEY` anywhere (shell env, `.env`, Agent Drive is empty). Every paid-model step is
  therefore BLOCKED; see `docs/saas/BLOCKERS.md` when written in STEP 3.
