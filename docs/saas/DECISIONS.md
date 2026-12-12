# Architecture Decision Records — SaaS productization

Format:

```
ARCHITECTURE DECISION: {component}
Chosen: {choice}
Why: {2-3 concrete technical reasons}
Alternatives Considered: {Alt A - rejected because ...}
Evidence: {link}
Date / Status
```

---

## ADR-0001 — Long-job execution model (async ingestion)

ARCHITECTURE DECISION: ingestion job queue
Chosen: Postgres-backed queue (`SELECT ... FOR UPDATE SKIP LOCKED`) in a dedicated
worker process (`python -m backend.worker`).
Why: Postgres is already a hard dependency and the transactional outbox for
erasure already uses the same pattern; `SKIP LOCKED` gives at-least-once delivery
with row-level locking and no new infrastructure; a job row commits atomically
with the quota debit, so a crash cannot double-charge.
Alternatives Considered: Celery/Redis — rejected (a second stateful system to
operate, and Redis is only needed for rate limiting); SQS/Cloud Tasks — rejected
(vendor lock-in and a cloud account that does not exist yet).
Evidence: `backend/app/jobs/queue.py`, `tests/saas/test_jobs.py`
Date: 2026-02-11 / Accepted

## ADR-0002 — Rate limiting backend

ARCHITECTURE DECISION: per-tenant/per-plan rate limiting
Chosen: Redis sliding-window (sorted set of request timestamps) behind the existing
`RateLimiter` interface; automatic in-memory fallback when `REDIS_URL` is unset.
Why: the current limiter is per-process memory and silently multiplies the limit by
the replica count; a sorted-set sliding window is atomic (Lua-free, single
pipeline) and needs no extra service beyond Redis which we add for caching anyway;
the fallback keeps `pytest` and `make e2e-local` dependency-free.
Alternatives Considered: token bucket in Redis — equivalent precision, more state
to seed/refill; API-gateway limiting — rejected (not portable across the VM and
k8s deployment targets).
Evidence: `backend/app/security/rate_limit.py`, `tests/saas/test_rate_limit_redis.py`
Date: 2026-02-11 / Accepted

## ADR-0003 — Payment provider

ARCHITECTURE DECISION: billing provider
Chosen: `BillingProvider` interface with Stripe (default, global cards, Checkout +
Customer Portal + webhooks) and Razorpay (India: UPI/cards, INR) implementations,
selected by `BILLING_PROVIDER`.
Why: Stripe has the best metered-billing and webhook tooling (subscription items,
proration, event ids for idempotency) and is the fastest path to a working global
checkout; Razorpay is required for Indian UPI/card customers and INR invoicing with
GST; one interface keeps the state machine testable against a fake provider.
Alternatives Considered: Paddle / Lemon Squeezy (merchant of record, handles
global VAT) — noted as a future option, rejected now because the product is
India-first and MoR adds a second KYC and margin loss; raw Razorpay-only —
rejected (weaker metered-billing primitives).
Evidence: `backend/app/billing/*.py`, `docs/saas/evidence/04_billing/`
Date: 2026-02-11 / Accepted

## ADR-0004 — Real provider credentials are absent in this build environment

ARCHITECTURE DECISION: how to handle missing provider keys
Chosen: build every real-provider path behind an env var, verify with contract
tests against recorded responses, and label every number produced with the offline
deterministic providers as `provider=offline` in the report itself.
Why: fabricating real-provider numbers would violate the non-negotiable rules; the
quality gates are defined on real providers, so the honest move is to ship the
harness plus the "cannot verify here" statement in `HANDOFF.md`; the offline path
still exercises the full pipeline (TOC → route → retrieve → answer) and is
deterministic in CI.
Alternatives Considered: calling a free/unofficial proxy — rejected (unreliable,
possibly against terms); committing a key — forbidden.
Evidence: `docs/saas/evidence/00_baseline/QUALITY_BASELINE.md`
Date: 2026-02-11 / Accepted

## ADR-0005 — Router/generation/embedding provider abstraction

ARCHITECTURE DECISION: model provider layer
Chosen: keep the existing `router/`, `ingestion/embedder.py` and generation
adapters, add an OpenAI-compatible chat adapter
(`OPENAI_COMPAT_BASE_URL` / `OPENAI_COMPAT_API_KEY` / `*_MODEL`) that also serves
DeepSeek, vLLM, Ollama and OpenRouter; provider selection stays env-driven.
Why: OpenAI's chat-completions wire format is the de-facto interoperability
standard, so one adapter covers many vendors with no new dependency (the `openai`
SDK is already installed); it lets an enterprise tenant point at a self-hosted
endpoint (no third-party data transfer); keeps Anthropic/OpenAI behaviour
untouched, so existing tests and traces stay valid.
Alternatives Considered: a LiteLLM dependency — rejected (large dependency, its own
release cadence, and it hides the retry/timeout policy we must control); one
adapter per vendor — rejected (O(n) maintenance for the same wire format).
Evidence: `backend/app/providers/registry.py`, `docs/saas/evidence/02_providers/`
Date: 2026-02-11 / Accepted

## ADR-0006 — Tenancy model

ARCHITECTURE DECISION: multi-tenancy isolation
Chosen: shared schema with a mandatory `tenant_id` column on every domain table,
enforced by repository-layer filters plus a `tenant_id` scoping test per endpoint.
Why: the codebase already threads `tenant_id` through stores and the document
store; row-level security in Postgres would need a per-request `SET LOCAL` on every
pooled connection and break the SQLite dev path; the SaaS plans are small enough
that physical isolation buys nothing today.
Alternatives Considered: schema-per-tenant — rejected (migration fan-out, connection
pool pressure); database-per-tenant — rejected (ops cost for the $12 plan).
Evidence: `migrations/010_tenancy.sql`, `tests/saas/test_tenant_isolation.py`
Date: 2026-02-11 / Accepted

## ADR-0007 — Password hashing and session tokens

ARCHITECTURE DECISION: identity
Chosen: Argon2id (`argon2-cffi`) for passwords; short-lived HS256 JWT access token
(15 min) + opaque rotating refresh token stored hashed with a family id for reuse
detection; per-account lockout after 5 failed logins in 15 minutes.
Why: Argon2id is the OWASP first choice and limits GPU cracking; rotating refresh
tokens with family revocation make token theft detectable rather than silently
persistent; JWT access tokens keep `/v1/route` stateless (no DB round-trip per
call) which the latency gate needs.
Alternatives Considered: bcrypt — fine but weaker against GPU with 72-byte limit;
server-side sessions for access tokens — rejected (adds a DB/Redis read to every
routed call).
Evidence: `backend/app/security/identity.py`, `tests/saas/test_auth.py`
Date: 2026-02-11 / Accepted

## ADR-0008 — Google OAuth left out of scope

ARCHITECTURE DECISION: social login
Chosen: email+password only for v1; OAuth2 (Google) interface sketched, not built.
Why: an OAuth client needs a verified domain, a consent screen review and a
redirect URI per environment — all human/corporate steps we cannot complete here,
and it is >1 day of work including account-linking edge cases.
Alternatives Considered: magic-link email only — rejected (deliverability depends on
SPF/DKIM setup that is a HANDOFF item, and it is harder to test offline).
Evidence: `docs/saas/HANDOFF.md` item 9
Date: 2026-02-11 / Accepted

## ADR-0009 — Quota + usage ledger semantics

ARCHITECTURE DECISION: metering
Chosen: append-only `usage_events` (one row per billable action, unique on
`(tenant_id, idempotency_key)`) written in the same transaction as the action;
`usage_rollups` are derived daily; overage is allowed where the plan sets a price,
otherwise the request is refused with `429 QUOTA_EXCEEDED`.
Why: a unique idempotency key makes retries free of double counting (an HTTP retry
with the same `Idempotency-Key` or request id cannot bill twice); deriving rollups
instead of incrementing counters means the ledger is the single source of truth and
is always reconcilable; charging inside the same transaction prevents the classic
"action succeeded, meter lost" gap.
Alternatives Considered: Redis counters — rejected (lossy on restart, hard to
reconcile, no audit trail); event-sourcing from logs — rejected (logs are sampled
and not transactional).
Evidence: `migrations/010_tenancy.sql`, `backend/app/metering/ledger.py`
Date: 2026-02-11 / Accepted

## ADR-0010 — Benchmark corpus and split discipline

ARCHITECTURE DECISION: evaluation data
Chosen: a manifest-driven corpus (`e2e/corpus/manifest.json`) of public-domain /
open-licence documents with URL, licence, SHA-256, page count, domain, language and
difficulty tags; a frozen held-out split assigned **by document** (hash of the
document id) before any tuning.
Why: tuning on the evaluation set is the single easiest way to lie to yourself;
splitting by document (never by question) prevents a document's phrasing from
leaking between splits; SHA-256 pinning makes a number reproducible months later
even if the upstream file changes; recording the licence keeps redistribution legal.
Alternatives Considered: reuse `e2e/prodtest/corpus` — rejected (no licences, no
hashes, arXiv-only, and already used for tuning); LLM-generated synthetic documents
— rejected (not the "real documents from the public web" the mission requires).
Evidence: `e2e/corpus/manifest.json`, `benchmark/split.py`
Date: 2026-02-11 / Accepted

## ADR-0011 — Deployment target

ARCHITECTURE DECISION: staging target
Chosen: one managed VM (Hetzner/DO class) running Docker Compose with a managed
Postgres, self-hosted Qdrant with snapshots, Redis, Caddy for TLS, Cloudflare DNS;
k8s manifests kept for later. Terraform for the VM + DNS + firewall + backups.
Why: a solo operator can debug Compose; the cost is one VM instead of a control
plane; the existing `deploy/docker-compose.prod.yml` already encodes the topology,
so this is a small delta; India-region availability exists on the recommended
providers.
Alternatives Considered: managed Kubernetes — rejected (control-plane cost and
operational surface for a first launch); ECS/Fargate — rejected (vendor-specific
IaC we cannot test here).
Evidence: `deploy/terraform/`, `docs/saas/evidence/07_deploy/`
Date: 2026-02-11 / Accepted

## ADR-0012 — Provider data-handling posture

ARCHITECTURE DECISION: which providers may see tenant document text
Chosen: per-tenant `organizations.data_policy` with two values, `standard` and
`no_third_party`; the `enterprise` plan defaults to `no_third_party`, which must be
served by a self-hosted OpenAI-compatible endpoint (`OPENAI_COMPAT_BASE_URL`
pointing at vLLM/Ollama) or `LLM_PROVIDER=offline`. DeepSeek's hosted API is
supported but documented as **China-hosted**: it is opt-in, never the default, and
listed in the sub-processor table.
Why: an EU/India enterprise buyer cannot sign a DPA that silently ships their
contracts to an undisclosed jurisdiction; making the policy a per-tenant column
means the choice is auditable rather than a deployment-wide accident; the
abstraction already exists (ADR-0005), so enforcement is a lookup, not a rewrite.
Alternatives Considered: one global provider — rejected (kills the enterprise sale);
per-request provider override by the caller — rejected (a customer could route their
own text to a provider their DPA excludes).
Evidence: `backend/app/providers/registry.py`, `docs/saas/evidence/06_security/SUB_PROCESSORS.md`
Date: 2026-02-11 / Accepted

## ADR-0013 — Default generation model per tier

ARCHITECTURE DECISION: which model answers questions on each plan
Chosen: `claude-3-haiku` for the personal tiers and the free plan,
`claude-sonnet-4-5` for Enterprise Starter/Growth, `claude-opus-4-8` only for
Enterprise custom contracts. Routing is `claude-3-haiku` everywhere.
Why: `docs/saas/UNIT_ECONOMICS.md` shows the previous default (`claude-opus-4-8`)
makes the $12 Pro plan lose $60/month at its own included volume (−503 % margin),
while Haiku at the same volume yields +96 %; the visible quality difference is
bounded for *extractive, cited* answers because the generator is constrained to the
retrieved passages; routing quality is unaffected (it is a separate call).
Alternatives Considered: keep Opus and cut the personal limits to ~30 answers —
rejected (unusable product); pin one model for everyone — rejected (either
unprofitable or needlessly lossy for enterprise).
Evidence: `docs/saas/UNIT_ECONOMICS.md` (measured prompt sizes × `config/model_prices.yaml`)
Date: 2026-02-11 / Accepted

## ADR-0014 — APP_ENV=production rejects an empty CORS allow-list

ARCHITECTURE DECISION: is an empty `CORS_ALLOWED_ORIGINS` a safe default?
Chosen: no. `APP_ENV=production` now refuses to start when the list is empty or
contains only blank strings, in addition to the existing rejection of `*`.
Why: the guard already treated `*` as unsafe, but an empty list is the same class
of accident from the other side - a production manifest that forgot the variable
starts a same-origin-only API that no browser client can call, and the failure is
discovered by users rather than at boot. Requiring an explicit list makes the
deployment state its origins. Development and tests keep the wildcard and the
empty list, so nothing in the offline suite or local stack changes.
Alternatives Considered: warn instead of refusing - rejected (a warning in a
container log is exactly what nobody reads); default to `*` when empty - rejected
(re-opens the wildcard hole the guard exists to close).
Evidence: `backend/app/settings.py::enforce_production_posture`,
`tests/test_production_posture.py`, `docs/saas/evidence/sprint2/02_cors/`
Date: 2026-02-12 / Accepted

## ADR-0015 — The benchmark's TOC digest is production's digest, even when the metric does not move

ARCHITECTURE DECISION: should a harness change with no measurable quality effect be kept?
Chosen: yes, when the change removes a *measurement* error rather than claiming a quality
gain. `benchmark/stages._section_dicts` now uses
`ingestion.pipeline._build_section_rows`'s summary (extractive snippet + tf-idf keyword
tail) instead of its own leading-text summary.
Why: a benchmark that scores a representation the product never builds produces numbers
that describe no shipped system. Measured on the dev split (n=249, paired): recall@3
+0.000, recall@1 -0.004, correctness +0.012 (p=0.55), fallback unchanged - no gate moves,
so nothing is being "passed" by keeping it. `tests/test_benchmark_digest_fidelity.py`
pins the two digests together so they cannot drift again.
Alternatives Considered: revert for rule literalism - acceptable and free (`git revert`),
but leaves a knowingly wrong measurement in CI; change the product digest instead -
rejected (production's digest is the documented ADR-6 routing signal and works).
Evidence: `docs/saas/evidence/sprint2/07_fixes/02_router_digest_fidelity/`
Date: 2026-02-12 / Accepted
