# BLOCKED: no API key

`python scripts/provider_smoke.py` exits **2** (see
`evidence/sprint3/00_gate_check/smoke.txt`): `OPENAI_COMPAT_API_KEY` is unset.
Per the sprint-3 rules nothing may be measured against a model, so Steps 2, 3 (model half),
4, 5, 6, 7 and 8 are **not run**, and **no offline number is produced or reported as real**.
Only Step 1 (code fixes that need no model) was done this sprint.

Provider triple for the blocked run: router `<unset>`, generation `<unset>`, embedder `unset`.

---

# Sprint 3 — progress

**Current step:** 1 (done) → hard stop at the gate.

**Checklist**

- [x] Step 0 — gate check: BLOCKED (exit 2, no key) — `evidence/sprint3/00_gate_check/`
- [x] Step 1a — B3 fixed: `benchmark/stages.py` builds the real generator when
      `LLM_PROVIDER != offline` — tests first, then implementation
- [x] Step 1b — faithulness + citation-precision metrics with 95% CI added to the harness,
      with unit tests; report fields present and mechanically validated **offline only**
- [x] Step 1c — B2 closed: `detect-secrets audit` decision recorded, baseline refreshed,
      `security` scan green
- [ ] Steps 2–8 — BLOCKED on `OPENAI_COMPAT_API_KEY`

**Last command run**

```
$ python scripts/provider_smoke.py        # EXIT=2  (BLOCKED: no API key)
```

**Next 3 actions (when a key exists)**

1. `export OPENAI_COMPAT_BASE_URL=https://api.deepseek.com/v1` and
   `export OPENAI_COMPAT_API_KEY=...`, then `python scripts/provider_smoke.py` → must exit 0.
2. Step 2 — `python -m benchmark.runner --split dev` (real model), keep the provider triple
   at the top of the report, diff against the offline dev run in one table.
3. Step 3 — natural-language question generation (`style=natural`, model ≠ router model),
   then Steps 4–8 in order.
