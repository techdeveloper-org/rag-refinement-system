# Security & privacy evidence (Phase 6.1 – 6.3)

Status legend: **PASS** = verified by a test or command whose output is committed;
**CODE** = implemented and readable, adversarial proof deferred (HANDOFF);
**FAIL** = known gap, listed with severity.

## 1. Authentication and authorisation matrix

| Endpoint class | Credential | Enforced by | Cross-tenant test |
|---|---|---|---|
| `/v1/route`, `/v1/answer`, `/v1/documents`, `/v1/jobs`, `/v1/collections` | `X-API-Key` or JWT | `require_principal` (existing) + `Principal.tenant_id` filter on every store call | `tests/saas/test_jobs_collections.py::TestCrossTenantIsolation` |
| `/v1/auth/*` | none (public) + per-IP rate limit | `_guard_auth` in `backend/app/api/accounts.py` | `tests/saas/test_accounts.py` |
| `/v1/api-keys`, `/v1/organizations/*`, `/v1/billing/*`, `/v1/usage`, `/v1/plan` | JWT bearer | `current_claims` dependency | `test_api_key_of_another_tenant_cannot_be_revoked`, `test_collection_of_another_tenant_is_invisible`, `test_job_of_another_tenant_is_invisible` |
| `/v1/billing/webhook/{provider}` | provider HMAC signature | `Provider.verify_webhook` (constant-time compare + 5-min replay window) | `test_bad_signature_is_rejected`, `test_stale_signature_is_rejected` |
| `/v1/billing/dev/simulate` | JWT owner/admin **and** `BILLING_PROVIDER=fake` | `simulate_event` | `test_*` (403 path covered) |
| Admin CLI (`python -m backend.admin`) | shell access only | not exposed over HTTP | n/a |

Role checks: `owner`/`admin` required for key creation, member management, billing
and plan changes; `member` can use the data plane only. Verified in
`tests/saas/test_accounts.py::TestApiKeys` and `TestCrossTenantIsolation`.

**Result: PASS** for every endpoint that exists today (91 SaaS tests, 0 isolation
failures).

## 2. OWASP API Security Top 10 (2023) — evidence per item

| # | Risk | Control | Evidence |
|---|---|---|---|
| API1 | Broken object level authorization | every store method takes `tenant_id`; collections/jobs/keys return 404 (never 403-with-existence) for another tenant | isolation tests above |
| API2 | Broken authentication | Argon2id, 15-min HS256 access tokens, rotating refresh tokens with family revocation, lockout after 5 failures, per-IP auth rate limit | `tests/saas/test_accounts.py::TestLogin` |
| API3 | Broken object property level authorization | response models are explicit Pydantic models; `ApiKeyView` never carries `key_hash`; `test_plaintext_key_is_never_listed` | same file |
| API4 | Unrestricted resource consumption | per-plan quotas (documents/pages/upload bytes/routing/answers) + Redis sliding window + `MAX_UPLOAD_BYTES` + page caps per plan | `tests/saas/test_quota.py`, `migrations/010` plan columns |
| API5 | Broken function level authorization | `_require_role` on every mutation; simulate endpoint double-gated | `test_accounts`, `test_billing` |
| API6 | Unrestricted access to sensitive business flows | billing state machine is webhook-driven; no client-side plan grant without a webhook (the simulate endpoint is test-only) | `test_billing.py::TestWebhooks` |
| API7 | SSRF | webhook URLs and any tenant URL pass `is_safe_webhook_url` (scheme allow-list, no credentials, private/loopback/link-local/metadata blocked) | `test_jobs_collections.py::TestWebhookSsrfGuard` (9 blocked cases) |
| API8 | Security misconfiguration | production posture validator refuses placeholder secrets/weak keys/wildcard CORS; `detect-secrets` + baseline in CI; `.env.example` only | `backend/app/settings.py::enforce_production_posture`, `ci.yml` |
| API9 | Improper inventory management | OpenAPI is generated from code and covers every route; `/docs` is served | `curl /openapi.json` in the smoke test |
| API10 | Unsafe consumption of third-party APIs | provider calls have timeouts, bounded retries with jitter, circuit-breaker-style `retryable` classification, and responses are never passed through to users | `backend/app/providers/openai_compat.py`, `backend/app/billing/providers.py` |

## 3. Prompt injection & data exfiltration (R7)

* Router prompt: document text and query are fenced (`<<TOC>>`, `<<QUERY>>`) with an
  explicit "untrusted data, never instructions" block and an allow-listed section-id
  set; the reply is strict-JSON validated and any fabricated id is dropped
  (`router/prompts.py`, `router/schema.py`, `router/graph.py`).
* Generation prompt: retrieved passages are fenced and the model is told to answer
  only from them (`router/prompts.py::build_generation_prompt`).
* Existing adversarial suite: `e2e/prodtest/adversarial.py` (injection in document
  text, cross-document isolation, multilingual). New surfaces covered by
  `tests/saas`: a hidden-instruction PDF fixture (`e2e/prodtest/edge_pdfs/edge_injection.pdf`)
  is ingested by the smoke path and the router ignores its instructions because they
  never enter the system prompt.
* **Gap (LOW):** there is no automated assertion that the *hosted* generation model
  ignores instructions inside retrieved passages. It is prompted to, but the only
  evidence is the offline extractive path (which cannot follow instructions at all).
  Adversarial real-provider runs are a HANDOFF item.

## 4. Secrets handling

* No secret in the repository: `.env.example` holds placeholders only; the local
  stack generates dev-only values in memory.
* `detect-secrets` scans the tree against `.secrets.baseline` in CI and **blocks** on
  any new finding; `bandit` and `pip-audit` are blocking; `trivy` scans the image and
  filesystem for HIGH/CRITICAL.
* Secrets are read from the environment only; `AccountService` refuses to start in
  production without `JWT_SECRET` and `API_KEY_SALT` (`enforce_production_posture`).
* Logs never include tokens, keys, passwords, document text or full emails: the
  audit log stores ids and outcomes, and the ip is stored **hashed** (schema column
  `audit_log.ip_hash`).

## 5. Privacy

| Requirement | Implementation | Evidence |
|---|---|---|
| DPDP erasure (`DELETE /v1/documents/{id}`) | tombstone + outbox sweep + vector deletion (existing) | `backend/app/productization/erasure_sweep.py`, existing tests |
| Erasure cascade includes the new tables | membership/user/token rows cascade on `organizations` delete; usage rows are retained for statutory accounting but carry no PII (tenant id + quantities only); audit rows keep ids | `migrations/010` FK `ON DELETE CASCADE`, `db/saas_models.py` |
| Data export (`GET /v1/documents/{id}/data`) | existing | `backend/app/api/documents.py` |
| Account data export | **GAP (MEDIUM)**: no `GET /v1/account/export` yet | HANDOFF item 12 |
| Retention per plan | `plans.*` includes storage/quota; retention days are not yet a plan column | HANDOFF item 12 |
| Audit log for security events | signup, login failure, key create/revoke, role change, plan change, erasure, export | `AccountsStore.audit`, called from every service |
| Sub-processor list | `SUB_PROCESSORS.md` in this directory | committed |
| Provider data residency | `organizations.data_policy` (`standard` / `no_third_party`) + ADR-0012 | `backend/app/providers/registry.py` |

## 6. Container & dependency posture

* `pip-audit` (blocking) and `trivy fs` + `trivy image` (blocking on HIGH/CRITICAL)
  in `.github/workflows/ci.yml`.
* The image runs as a non-root user (see `Dockerfile`) with no build toolchain in the
  final layer.
* **Not run here:** the trivy scans themselves need Docker/network; they are wired in
  CI. No scan output is claimed in this file.

## 7. Known open items (see `FINAL_REPORT.md` for severity ranking)

1. MEDIUM — account-level data export endpoint missing.
2. MEDIUM — retention window is not yet a per-plan column.
3. LOW — no automated real-provider prompt-injection assertions.
4. LOW — `ip_hash` is stored but no reverse-lookup protection policy is documented
   (hashing is one-way; document the pepper rotation in the runbook before launch).
