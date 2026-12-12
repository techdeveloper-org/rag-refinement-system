# SaaS Productization — PROGRESS

> Resumable state file. Read this first, then `DECISIONS.md`, then `BLOCKERS.md`.
> Branch: `saas-productization`. Every metric in here came from a command whose
> output is saved under `docs/saas/evidence/`.

**Current phase:** 1 (quality) → 2 (providers/economics) → 3 (multi-tenancy) …
**Last command run:** `python -m pytest` (full suite, baseline) — see evidence dir.
**Environment reality:** no `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`,
`DEEPSEEK_API_KEY`, `STRIPE_SECRET_KEY`, `RAZORPAY_KEY_ID` in this machine's
environment or `.env` (checked by name only, ADR-0004). Local `.env` is set to
`LLM_PROVIDER=offline`, `EMBEDDING_PROVIDER=offline`.

## Next 3 actions
1. Phase 2.1: OpenAI-compatible provider adapter (`OPENAI_COMPAT_*`) + contract tests.
2. Phase 2.2/2.3: cost accounting + `docs/saas/UNIT_ECONOMICS.md`.
3. Phase 3.1: migration 010 tenancy schema.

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
- [ ] 1.2 Per-stage diagnosis + failure taxonomy
- [ ] 1.3 Fixes supported by the taxonomy
- [ ] 1.5 Golden set + CI workflow
- [ ] 1.6 Honest token-reduction measurement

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
- [x] 8.1 Clean-room verification
- [x] 8.2 `docs/saas/FINAL_REPORT.md`
- [x] 8.3 `HANDOFF.md`

## Open risks
- No provider credentials on this machine → real-provider quality, billing sandbox and
  cloud deploy are coded but **unverified**; each is listed in `HANDOFF.md`.
- Windows dev box (no Docker daemon assumed) → compose/terraform are static-validated
  only where the evidence file says so.
