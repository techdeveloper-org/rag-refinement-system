# Final report — "well-tested project" → "sellable SaaS"

Branch `saas-productization`, base commit `fa4acdf`. Written after the last commit on
that branch; every claim links to a file in this repository or says plainly that it was
not produced.

**Verdict in one paragraph.** The product is now a multi-tenant, metered, billed SaaS with
a self-serve funnel, and that funnel is proven end to end by an automated acceptance run
(signup → key → upload → route → limit → 429 with upgrade link → usage reconciliation). It
is **not yet sellable with confidence**, because three things are outside what this
machine can produce: a real-provider benchmark (no API keys), a staging deployment (no
cloud account), and live payment-provider sandbox runs (no Stripe/Razorpay keys). Each is
listed in `HANDOFF.md` with the exact command the human must run. Nothing was fabricated to
paper over them, and the repository says so in the README, the site and the sales kit.

## Definition of Done, item by item

| # | Requirement | Status | Evidence |
|---|---|---|---|
| 1 | Quality gates pass on a real-provider benchmark | **NOT MET** — retrieval gates partially met on offline providers; provider run impossible here | `docs/saas/evidence/01_quality/report.md`, §"Gates" below |
| 2 | Self-serve signup → key → upload → route → limits → upgrade | **MET** (billing provider faked; no card is actually charged) | `e2e/saas/signup_to_quota.py` → `docs/saas/evidence/03_tenancy/signup_to_quota.txt` |
| 3 | One-command local + documented staging deploy with passing smoke test | **MET for local**, **staging documented but never executed** | `make up` + `e2e/saas/smoke_test.py` (15/15); `docker-compose.saas.yml`; `.github/workflows/deploy-staging.yml`; `deploy/terraform/` |
| 4 | Green CI: tests, lint, types, security, coverage ≥ 80 % | **MET locally, in a clean clone** (the hosted CI run cannot be observed from here) | 792 passed / 1 skipped; ruff, mypy, bandit clean; coverage **80.38 %** on the CI scope; `evidence/08_verification/CLEAN_ROOM.md`; `.github/workflows/ci.yml` |
| 5 | `HANDOFF.md` lists human-only work | **MET** | `HANDOFF.md` |

## What was built, phase by phase

### Phase 0 — truth first
The shipped headline numbers (0.492 recall@1, 0.477 accuracy) turned out to come from
deterministic offline providers, not from a model. Proven and documented in
`docs/saas/evidence/00_baseline/QUALITY_BASELINE.md`; the README no longer claims a
token-reduction range it cannot support (it now states the measured median of 83.8 %).
`GAP_ANALYSIS.md` confirms or refutes all ten gaps with file:line evidence.

### Phase 1 — a real benchmark
`benchmark/` builds a corpus of 48 public documents with licences and SHA-256 pins
(38 usable; 10 dead URLs recorded, not dropped), a frozen by-document held-out split,
deterministic page-anchored question synthesis, per-stage diagnostics, Wilson intervals,
paired McNemar and bootstrap comparisons.

The finding that mattered: **evidence fusion lifts recall@3 from 0.198 to 0.678**
(paired, zero regressions, p < 0.0001) and cut the fallback rate from 0.724 to 0.138. This
is the shipped `/v1/route` path, not a prototype. Two product changes came out of it: a
configurable confidence mode in the router and a minimum-query-coverage abstention gate in
the extractive answerer.

### Phase 2 — providers and money
A provider abstraction with usage accounting (`providers/openai_compat.py`,
`providers/registry.py`) and integer micro-USD pricing (`config/model_prices.yaml`,
`pricing.py`). `UNIT_ECONOMICS.md` computes cost per action from **measured** prompt sizes
and finds that the previous default model made the $12 Pro plan lose money at its own
included volume (−503 % margin). Fixed by ADR-0013 (per-tier generation model).

### Phase 3 — tenancy, identity, metering
Migration `010` adds 16 SaaS tables; `accounts/` implements Argon2id passwords, 15-minute
HS256 access tokens, refresh-token rotation with family revocation, lockout, and a
tenant-scoped store. `metering/` is a ledger-first quota service (idempotent
`INSERT … ON CONFLICT DO NOTHING`) with a middleware that returns a structured 429
carrying plan, limit, usage, reset time and upgrade URL — and that **fails open** so a
metering bug can never take the product down.

Tenant isolation is enforced in the data layer and tested per endpoint
(`tests/saas/test_jobs_collections.py`): another tenant's document, collection, job or key
is a 404, never a 403 that reveals existence.

### Phase 4 — billing
Stripe and Razorpay adapters with constant-time HMAC verification, a 5-minute replay
window, idempotent webhook state machine, grace period, downgrade, invoices with tax, a
dead-letter queue and reconciliation. Everything is tested against a fake provider;
**no live sandbox transaction was executed.**

### Phase 5 — product surface
Collections and `collection_id` routing, async ingestion jobs with `SKIP LOCKED` claiming
and webhook callbacks (SSRF-guarded), Python and TypeScript SDKs, and the frontend account
screens (`frontend/src/saas/`): email signup/login, usage bars, API-key management with
one-time plaintext reveal, plan cards and billing portal, plus the quota upgrade banner
driven by the API's 429 body. 7 new frontend tests; `tsc` and `eslint` clean.

### Phase 6 — security, privacy, reliability
`docs/saas/evidence/06_security/SECURITY.md` holds the authorisation matrix per endpoint,
the OWASP API Top 10 with a control and a test per row, the prompt-injection posture
(including what is *not* proven), the secrets policy and the privacy/erasure matrix.
`SUB_PROCESSORS.md` is the contractual sub-processor list. Reliability evidence: load test
at 5 and 20 users, backup/restore drill with zero measured loss, and a chaos table that
states which behaviours are test-verified versus unproven. Metrics, alert rules and a
Grafana dashboard are committed; the SaaS counters were added to the exposition and wired
into the middleware, quota, billing and job code.

### Phase 7 — deploy and go-to-market
`docker-compose.saas.yml` (Postgres, Redis, Qdrant, API, worker, web, one-shot migrate),
`make up`, an operations runbook with rollback/restore/rotation procedures, Terraform and
cloud-init for a staging VM, a staging workflow with smoke test and rollback, a generated
static site (`site/`, built from the plan catalogue and the committed benchmark run so the
numbers cannot drift), four counsel-ready legal drafts with review checklists, and a sales
kit whose every claim points at a file.

## Release gates

| Gate | Target | Measured | Verdict |
|---|---|---|---|
| recall@1 (answerable) | ≥ 0.65 | 0.529 | **FAIL** |
| recall@3 (answerable) | ≥ 0.80 | 0.678 | **FAIL** |
| fallback rate | ≤ 0.20 | 0.138 | PASS |
| answer correctness | ≥ 0.90 | 0.678 (offline extractive) | **FAIL / unmeasured on a real model** |
| refusal on unanswerable | ≥ 0.80 | 0.783 | **FAIL (marginal)** |
| token reduction (median) | > 0.40 | 0.838 | PASS |
| routing p95 | < 400 ms | 144.6 ms | PASS |
| Held-out split | — | 6 questions, recall@3 0.75 | too small to conclude |

Three of the eight gates fail with **offline** providers. The honest reading: the routing
and token economics are proven; retrieval quality and answer quality are not good enough to
sell on quality alone yet, and the answer-quality gate cannot be evaluated at all without a
hosted model. Causes and the ranked fix list are in
`docs/saas/evidence/01_quality/FAILURE_TAXONOMY.md` and `NEXT_STEPS.md`. The two biggest:
the router's TOC summaries are too lossy for numeric/dense sections, and lexical evidence
alone cannot distinguish sibling sections whose vocabulary overlaps.

## Risks, ranked

| # | Risk | Severity | Mitigation now | Needed |
|---|---|---|---|---|
| 1 | Answer quality with a hosted model is unmeasured | High | Published as unmeasured everywhere | Run `make benchmark-all` with a key |
| 2 | recall@3 0.678 vs 0.80 gate | High | Reported honestly; failure taxonomy written | Implement the top 3 fixes, re-measure |
| 3 | Billing never exercised against a live provider | High | Fake provider with signature tests, idempotency, DLQ | Sandbox run + a refund cycle |
| 4 | Staging never deployed; SLO/capacity unverified | Medium | Terraform + workflow + runbook committed | One deploy, then load test at 50 users |
| 5 | Usage ledger serialises writes on SQLite (p95 6.5 s at 5 users) | Medium | Postgres in every real deployment | Batch ledger inserts; measure again |
| 6 | Prompt-injection resistance unproven on a hosted model | Medium | Fenced prompts, allow-listed ids, tests | Adversarial run with a real model |
| 7 | Personal plan limits assume a cheap model | Medium | ADR-0013 pins Haiku for personal tiers | Enforce per-plan model in code, not config |
| 8 | No account-level data export / retention columns | Medium | Documented gap | Two small endpoints + a migration |
| 9 | Legal drafts unreviewed | Medium | Marked DRAFT on every page | Counsel review |
| 10 | Single-VM deployment is a single point of failure | Low | Backups + runbook + 30-min RTO target | Managed Postgres, two API replicas |

## What a reviewer should check first

1. `make acceptance` — does the funnel actually pass on their machine?
2. `make benchmark-quick` — do the retrieval numbers reproduce?
3. `docker compose -f docker-compose.yml -f docker-compose.saas.yml config` — does the
   topology parse without secrets?
4. Read `HANDOFF.md` — is the list of human-only work complete and honest?

## Effort

Phases 0–7 as above, with 189 new backend tests and 22 new frontend tests
(792 passed / 1 skipped, 85 frontend), 14 ADRs, and evidence committed for every claim that
has evidence.

Verified from a fresh clone (`docs/saas/evidence/08_verification/CLEAN_ROOM.md`): lint,
types, the whole test suite with the coverage gate, the local stack, the self-serve
acceptance flow, the 17-check smoke test, the site generator, and the frontend build.
