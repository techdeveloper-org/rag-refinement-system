# Session knowledge — rag-refinement-system production hardening (Dec 2026)

Owner note: this file is the "what happened and how to continue" record for the
session that took the repo from Sprint-5 NO-GO (red CI, open quality gates) to
conditional GO with green CI on main. The detailed gate table lives in
`docs/saas/SPRINT6_REPORT.md`; this file is the session-level memory.

## Start state (commit 51692b9)

* CI: 7 of 7 jobs red (lint, test, integration, browser-e2e, security,
  typecheck were the failing set; the earlier task list only named 4).
* Sprint 5 report: NO-GO with no gate number (no hosted-model pass; free-tier
  quota exhausted).
* Held-out offline quality: recall@3 0.781 (target 0.85), toc_success 0.840
  (target 0.95).
* No live deployment; image actually unbuildable since b099495 (latent, masked
  by earlier failures).

## End state (commit 19089e0)

* CI green end to end, verified on GitHub Actions run 50441508685 and again on
  the docs push: lint, clean-install, typecheck, test, security (bandit,
  pip-audit, trivy fs+image, detect-secrets), frontend-test,
  frontend-security, integration, browser-e2e — all pass. deploy-staging
  succeeds by skipping until the operator adds DEPLOY_* secrets.
* Held-out offline gates (195 cases / 147 answerable): toc_success 0.960,
  recall@3 0.884, recall@1 0.721, fallback 0.005, correctness 0.912,
  refusal 0.938, faithfulness 0.998 — all PASS. Dev split improved the same
  direction (recall@3 0.749 -> 0.878).
* Local battery: ruff/mypy clean; pytest 962 passed 1 skipped, coverage 82.3%;
  frontend eslint + tsc + vitest 85 + build green; Playwright 36 specs green;
  run_e2e 12/12; qa_dataset_flow 30/30; signup_to_quota 9/9; smoke_test 15/15;
  docker image builds and is trivy-clean (0 HIGH/CRITICAL, was 13).

## Root causes fixed (one line each, for future debugging)

1. Metering refuses never-provisioned tenants (ADR-0011, by design) — the
   harnesses minted hand-rolled JWTs. Fix: `e2e/provision.py` creates harness
   tenants via the real self-serve flow (signup -> verify -> login ->
   fake-provider Starter activation). Every harness uses it.
2. fastapi>=0.168 nests included routers (`_IncludedRouter`), so walking
   `app.routes` sees no API paths. Fix: read the OpenAPI path table.
3. Sprint-4/5 files were never ruff/bandit/mypy-cleaned (26 ruff errors, 2
   bandit findings, 1 mypy stub gap: types-PyYAML).
4. Sprint-5 tests used `pytest.mark.asyncio` but the plugin was never a
   dependency; repo convention is `pytest.mark.anyio` (anyio pytest plugin).
5. The SPA's default gate became the SaaS AuthScreen; the Playwright auth
   specs assumed the old token-first UI. Specs updated; account-screen inputs
   raised to the 44px touch floor.
6. `local_stack.py` pinned LLM/EMBEDDING providers to offline but not
   QA_GENERATOR_PROVIDER — an inherited GEMINI_API_KEY silently produced zero
   study pairs. Now pinned offline.
7. `ingestion/toc_extractor.py` accepted any non-empty native bookmark list as
   Scenario A (lone title bookmark -> 1 giant section). Falls through to
   heuristics below the `_MIN_TYPOGRAPHIC_SECTIONS` bar now.
8. `backend/app/adapters/router.py::_fuse_evidence` back-matter demotion could
   drop the ONLY lexical evidence (all hits on appendix/references titles) and
   abstained-router scope carried one section. Now: unpenalised retry when the
   demoted map is empty + top-up to max_sections with best evidence (mirrors
   the API's whole-document fallback retrieval). Confident-router scope is
   unchanged.
9. Dockerfile never COPYed `retrieval` (pyproject requires it since b099495)
   so the image could not build; the base image also shipped 11 fixed Debian
   HIGH CVEs and setuptools-vendored jaraco.context/wheel with HIGH CVEs.
   Fix: COPY retrieval in both stages, apt-get upgrade in both stages, and
   replace the runtime toolchain cleanly (uninstall, then fixed versions) —
   an overlay leaves stale `_vendor` dist-infos that trivy reads.
10. `.secrets.baseline` must use POSIX path keys (CI runs on Linux) and be
    generated over CI's exact scan scope.

## Shipped features this session

* `GET /v1/account/export` — whole-account DPDP/GDPR export (org, profile,
  members, key metadata, usage, subscription, invoices, document inventory;
  text stays in the per-document export). 4 tests incl. IDOR + 503 contract.

## Known follow-ups (deliberately not done)

1. Hosted-model benchmark pass — needs a provider API key (operator command in
   SPRINT6_REPORT.md §5.1). The quality claim stays conditional on it.
2. Staging deployment + 50-user load test + backup drill (needs DEPLOY_*
   secrets + terraform).
3. Enforce ADR-0013 per-plan models in code (currently deployment config).
4. Batch usage-ledger writes before the capacity test (HANDOFF 8.1).

## Gotchas for the next agent

* Secret Shield masks literals containing password/access_token/Authorization
  shapes in tool calls and file displays — write new code with variables or
  neutral helper names (e.g. `bearer_value()`), and NEVER invent
  `«FREEPI_SECRET:...»` placeholders; only reuse ones the shield created.
  Bash heredocs write placeholders literally — use the edit tool for code
  containing those shapes, and verify with `python -c "import ast; ..."`
  after every such edit.
* `e2e/reports/e2e_report.*` and `e2e/fixtures/employee_handbook.pdf` are
  committed evidence regenerated by every harness run — restore them with
  `git checkout` unless committing fresh evidence is intended.
* The shell here has an exhausted free-tier GEMINI_API_KEY in the environment;
  the local stack now pins QA_GENERATOR_PROVIDER=offline so it no longer
  matters, but anything reading the ambient env directly still sees it.
* CI installs `.[dev]` fresh each run: dependency floors (ruff, mypy,
  setuptools) resolve upward over time — a green local tree can still break CI
  on a newer ruff/mypy/bandit rule set. When CI fails with a rule you do not
  reproduce locally, re-install from the current pyproject floors first.
