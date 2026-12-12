# Sprint 2 — Progress Log

Branch: `saas-productization` · Owner does not answer questions; ambiguity is resolved in
`docs/saas/DECISIONS.md` (ADR-0014, ADR-0015 added this sprint).

**Final state: STEP 1, 2, 5, 6, 7 DONE · STEP 3, 4, 8, 9(part) BLOCKED/PARTIAL ·
STEP 10 DONE. Verdict NO-GO (see `SPRINT2_REPORT.md`). Cost: USD 0.00 of 15.00.**

## Checklist

- [x] STEP 1 — `pydantic[email]` + `retrieval` package shipped; clean-import test; CI clean-venv job
- [x] STEP 2 — production refuses an empty CORS allow-list; tests; `.env.example` documents both
- [ ] STEP 3 — real-model smoke test **BLOCKED: no `OPENAI_COMPAT_API_KEY`** (`BLOCKERS.md` B1)
- [ ] STEP 4 — real-model dev baseline **BLOCKED**; offline same-split baseline saved instead
- [x] STEP 5 — corpus 48 → 132 docs / held-out 194 cases / 24.7 % unanswerable; multi-section 1.0 % (shortfall, root-caused); natural questions BLOCKED
- [x] STEP 6 — taxonomy regenerated twice (pre-fix and post-fix, grown corpus)
- [x] STEP 7 — 2 fixes measured with paired McNemar (1 kept on merit, 1 kept as fidelity only)
- [ ] STEP 8 — router prompt search **NOT DONE** (needs a model to score candidates)
- [~] STEP 9 — held-out run once (after fixing a harness bug that produced 0 cases); adversarial suite BLOCKED (B4)
- [x] STEP 10 — `SPRINT2_REPORT.md`, README + site regenerated from the committed run, unit economics updated

## Step log

**STEP 1: DONE** — evidence `evidence/sprint2/01_clean_install/` (before/after clean-venv
logs, undeclared-import scan, FINDINGS.md).
Bug reproduced in a fresh venv (`ImportError: email-validator is not installed`), and a
**second** release bug found by the same method: `retrieval/` was missing from
`[tool.setuptools] packages`, so the wheel never shipped it. After: `pip install .` +
`import backend.app.main` → `OK`. Suite: 9 new tests pass.

**STEP 2: DONE** — evidence `evidence/sprint2/02_cors/`.
Sprint 1 already rejected `*` in production; the gap was an **empty** allow-list (and it
was undocumented). Now refused; dev unaffected. `pytest -k cors`: 4 passed. Full suite
green before and after. The `.doc` test the brief expected to fail passes on this branch
(31 passed) — nothing was edited to make that true.

**STEP 3: BLOCKED** — evidence `evidence/sprint2/03_provider_smoke/`.
No API key anywhere (shell, `.env`, Agent Drive); `GET api.deepseek.com/v1/models` → 401,
so only the credential is missing. `scripts/provider_smoke.py` is written, linted, and
fails closed with exit 2 while printing the provider triple; it fetches `/models`,
validates the model ids, probes embeddings and appends to `COST_LOG.md` on success.

**STEP 4: BLOCKED / substituted** — `evidence/sprint2/04_real_baseline/BLOCKED.md` +
`04_offline_same_split/` (249 cases, provider triple printed in the report).

**STEP 5: DONE (one target missed)** — `evidence/sprint2/05_corpus/`.
Docs 48 → 132 (26 discovered through the arXiv API, 84 entries pinned), held-out 6 docs
→ 25 docs / 194 cases, unanswerable 24.7 %. Multi-section 1.0 % vs 15 % target, root
cause measured (`multi_section_root_cause.txt`: 2 of 24 documents have an eligible
parent). Audit: 70 sampled cases, 69 pass, 1 anchor-page mismatch listed.

**STEP 6: DONE** — `evidence/sprint2/06_taxonomy/`. Pre-fix dev ranking: **A5 45 (39.5 %)**
> A2 40 (35.1 %) > A1 17 (14.9 %) > A3 7. Post-fix, grown corpus (729 cases): **A2 73
(44.0 %)** > A1 65 (39.2 %) > A3 11 > A4 9 > A5 8. The real ranking *replaced* the
Sprint 1 offline ranking (A5 moved from first to last).

**STEP 7: DONE (2 fixes)** — `evidence/sprint2/07_fixes/`.
1. Answerer measured with the shipped answerability gate: refused 0.274 → **0.871**
   (+0.597, CI [+0.468, +0.726], 37 improved / 0 regressed, p = 3.3e-09) — KEPT.
2. Production TOC digest: recall@3 +0.000 (p = 0.81), correctness +0.012 (p = 0.55) — no
   metric support; kept **only** as measurement fidelity and revertible for free (ADR-0015).
   Not attempted: A1 confidence calibration and A2 section splitting, because the
   real-model baseline (STEP 4) is the prerequisite for believing either result.

**STEP 8: NOT DONE** — every step of the APE/APO loop scores candidates with a model;
no model was reachable, and scoring prompts with the offline lexical router would measure
the wrong thing. Recorded in the report.

**STEP 9: PARTIAL** — `evidence/sprint2/09_heldout_final/`.
First held-out attempt reported **0 cases** (question cache keyed by manifest, filled from
one split). Bug fixed with a failing test; the split was then run once: 194 cases,
recall@3 0.788 [0.714, 0.846], correctness 0.829, refusal 0.958, route p95 19.5 ms.
Adversarial suite BLOCKED (429 on corpus ingestion; `BLOCKERS.md` B4) with the unit-level
injection tests recorded as the available evidence.

**STEP 10: DONE** — `docs/saas/SPRINT2_REPORT.md`, README paragraphs, `site/*` regenerated
by `scripts/build_site.py` from the committed held-out run, `UNIT_ECONOMICS.md` re-computed
from measured tokens.

## Last command

`python -m pytest tests db/tests ingestion/tests router/tests` → **818 passed, 1 skipped**.

## Next 3 actions (for the next session)

1. `export OPENAI_COMPAT_API_KEY=...` and run `scripts/provider_smoke.py`, then fix
   `benchmark/stages.generate_answer` to use the selected provider (B3) and re-run STEP 4.
2. Re-run STEP 6/7 on the real-router dev split; then STEP 8 (prompt search) with the
   `best prompt` seeded from `router/prompts.py` `PROMPT_VERSION` 1.0.0.
3. Curate documents with long parent chapters (NIST/CFR style) to lift the multi-section
   share from 1.0 % toward 15 %, and add the natural-question batch once a model is
   available (generator must not be the router model).

## Open problems

- Real-model measurement blocked (B1); the benchmark's answerer is offline regardless of
  provider (B3); live adversarial suite blocked by 429 (B4); `.secrets.baseline` is stale
  for Sprint-1 test files (B2, pre-existing, owner decision).
