# SaaS Productization — PROGRESS

> Resumable state file. Read this first, then `DECISIONS.md`, then `BLOCKERS.md`.
> Branch: `saas-productization`. Every metric in here came from a command whose
> output is saved under `docs/saas/evidence/`.

**Current phase:** Sprint 6 complete — **conditional GO** (see
`docs/saas/SPRINT6_REPORT.md`). CI green on every job; offline held-out quality
gates closed (recall@3 0.884, toc_success 0.960); `GET /v1/account/export`
shipped. The two remaining NO-GO conditions are external and single-command:
a hosted-model benchmark pass and the staging deployment (`HANDOFF.md` items
1–2).
**Last command run:** full battery on this tree — ruff/mypy clean, full suite
(962 passed, 1 skipped, coverage 82.3 %), frontend eslint + tsc + vitest 85 +
build green, Playwright 36 specs green, `run_e2e` 12/12 and `qa_dataset_flow`
30/30 against fresh stacks, `signup_to_quota` 9/9, `smoke_test` 15/15.
**Environment reality:** no `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`,
`DEEPSEEK_API_KEY`, `STRIPE_SECRET_KEY`, `RAZORPAY_KEY_ID` in this machine's
environment or `.env` (checked by name only, ADR-0004). Local `.env` is set to
`LLM_PROVIDER=offline`, `EMBEDDING_PROVIDER=offline`.

## Next 3 actions
1. **Human:** run the real-provider benchmark (§5.1 of `SPRINT6_REPORT.md`) — the
   quality claim stays conditional until it runs. Save under
   `evidence/sprint6/03_quality_real/`.
2. **Human:** add the `DEPLOY_*` environment secrets and apply `deploy/terraform`
   (§5.2), then the 50-user load test and the Postgres backup drill.
3. **Then (agent):** enforce ADR-0013 per-plan models in code and batch
   usage-ledger writes before the capacity test (§4 of `SPRINT6_REPORT.md`).

## Checklist

### Phase 0 — Baseline & truth
- [x] 0.1 Branch, ruff, mypy, pytest+coverage saved to `evidence/00_baseline/`
- [x] 0.2 Stack/e2e reports read; recorded what the existing e2e runs prove
- [x] 0.3 G1 resolved: 0.492 / 0.477 came from the **offline** providers
      (`evidence/00_baseline/QUALITY_BASELINE.md`)
- [x] 0.4 `docs/saas/GAP_ANALYSIS.md` (G1–G10, file+line evidence)

### Phase 1 — Quality
- [x] 1.1 Benchmark system: `benchmark/` + `e2e/corpus/manifest.json` (fetch,
      SHA-256 pinning, licence per file, frozen by-document split)
- [x] 1.2 Per-stage diagnosis + failure taxonomy (`evidence/01_quality/FAILURE_TAXONOMY.md`)
- [ ] 1.3 Fixes supported by the taxonomy (recall@3 0.678 vs 0.80 gate — **OPEN**)
- [x] 1.5 Golden-set tests (`tests/saas/test_benchmark.py`) + `.github/workflows/benchmark.yml`
- [x] 1.6 Honest token-reduction measurement (median 83.8 %, n = 156)

### Phase 2 — Providers & economics
- [x] 2.1 Provider interface + OpenAI-compatible adapter (DeepSeek-compatible)
- [x] 2.2 Cost accounting (`config/model_prices.yaml`, per-request cost)
- [x] 2.3 `docs/saas/UNIT_ECONOMICS.md`

### Phase 3 — Tenancy, identity, plans, metering
- [x] 3.1 Migration 010+ data model
- [x] 3.2 Identity (Argon2id, verification, refresh rotation, lockout)
- [x] 3.3 Self-serve endpoints
- [x] 3.4 Quota enforcement middleware + usage ledger (idempotent)
- [x] 3.5 Redis-backed rate limiting (memory fallback in dev)
- [x] 3.6 Admin CLI
- [x] 3.7 Tests incl. cross-tenant, quota boundary, concurrency

### Phase 4 — Billing
- [x] 4.1 `BillingProvider` + Stripe + Razorpay + fake provider
- [x] 4.2 Plan change / checkout / webhook state machine, grace period
- [x] 4.3 Webhook signature + replay + idempotency + DLQ + reconciliation
- [x] 4.4 Fake-provider end-to-end test (sandbox E2E → HANDOFF)
- [x] 4.5 Billing details + invoice PDF

### Phase 5 — Product capabilities
- [x] 5.1 Async ingestion (Postgres `SKIP LOCKED` queue, jobs, webhook)
- [x] 5.2 Collections (`collection_id` routing)
- [x] 5.3 Hardening (limits, MIME sniff, timeouts, circuit breaker)
- [x] 5.4 Python/JS SDKs
- [x] 5.5 Frontend SaaS screens (signup/login/keys/usage/billing)

### Phase 6 — Security, privacy, reliability
- [x] 6.1 AuthZ matrix, OWASP API checklist, SSRF guards, container scan config
- [x] 6.2 Injection/exfil suite extensions
- [x] 6.3 Privacy: retention, erasure cascade, export, audit log, sub-processors
- [x] 6.4 Load test, SLOs, backup/restore drill script, chaos checks
- [x] 6.5 Observability: JSON logs, metrics, alerts, Grafana dashboard

### Phase 7 — Deploy & GTM
- [x] 7.1 `make up` / `make smoke`
- [x] 7.2 Terraform + CI/CD + rollback runbook
- [x] 7.3 Site content + benchmark page generated from evidence
- [x] 7.4 Legal drafts (marked DRAFT)
- [x] 7.5 Sales kit

### Phase 8
- [x] 8.1 Clean-room verification (`evidence/08_verification/CLEAN_ROOM.md`: fresh clone,
      792 passed, coverage 80.38 %, acceptance PASS, smoke 17/17, frontend build)
- [x] 8.2 `docs/saas/FINAL_REPORT.md`
- [x] 8.3 `HANDOFF.md`

## Open risks
- No provider credentials on this machine → real-provider quality, billing sandbox and
  cloud deploy are coded but **unverified**; each is listed in `HANDOFF.md`.
- Windows dev box (no Docker daemon assumed) → compose/terraform are static-validated
  only where the evidence file says so.

## Last session (agent) — what changed and what was verified

Added and **verified on this machine**:
- `backend/admin/__main__.py` operator CLI (tenants/usage/suspend/set-plan/keys/
  dead-letters/reconcile/seed-plans/rollups); smoke-run against the local DB.
- SaaS metrics: labelled counters/gauges in `productization/metrics.py`, wired into the
  metering middleware, quota ledger, billing webhook path and job queue; exposed on
  `/metrics`. `deploy/observability/alerts.yml` + `grafana-dashboard.json` (YAML/JSON
  validated).
- Frontend account surface (`frontend/src/saas/`): auth screen, account/usage/keys/plan
  screen, quota upgrade banner, typed client; 7 new tests, tsc + eslint clean, build ok.
- `docs/saas/RUNBOOK.md`, `docs/saas/UNIT_ECONOMICS.md`, `docs/saas/SALES_KIT.md`,
  `docs/saas/FINAL_REPORT.md`, `HANDOFF.md`,
  `evidence/06_security/SECURITY.md` + `SUB_PROCESSORS.md`,
  `evidence/06_reliability/RELIABILITY.md`.
- `docs/legal/` drafts (Terms, Privacy, Refund, DPA) with counsel checklists, rendered to
  `site/` by `scripts/build_site.py` and stamped DRAFT.
- `site/` generator reads real data: plan catalogue for pricing, the committed benchmark
  report for the A/B table (it parses `report.md`, so it cannot drift).

Not verified (no keys/cloud/Docker here): provider benchmark, staging deploy, payment
sandbox, container scans, 50-user capacity. All in `HANDOFF.md`.
