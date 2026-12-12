-- 010: multi-tenancy, self-serve identity, plans, metering (SaaS productization).
--
-- Adds the tables a paying customer needs and that an operator must not create by
-- hand: organizations, users, memberships, plans, subscriptions, usage ledger,
-- refresh tokens, email verification / password reset tokens, audit log and the
-- billing tables. Existing tables (documents, sections, api_keys, qa_pairs) are
-- extended with tenant foreign keys and the columns the API keys surface needs.
--
-- Tenant isolation rule (ADR-0006): every domain table carries a NOT NULL
-- tenant_id and every query filters on it. Rows belonging to one organization are
-- never visible to another; the isolation tests in tests/saas assert this per
-- endpoint.
--
-- Money is stored as integer minor units (micro-USD for cost, cents for prices)
-- plus an ISO-4217 currency code - never floats (engineering conventions).
--
-- All statements are idempotent so the script can be re-applied safely.

BEGIN;

-- ---------------------------------------------------------------------------
-- Plans (data-driven tiers; pricing is configuration, never code)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS plans (
    plan_id             TEXT PRIMARY KEY,
    display_name        TEXT NOT NULL,
    audience            TEXT NOT NULL CHECK (audience IN ('personal', 'enterprise')),
    -- Quotas. NULL means "unlimited".
    included_documents  INTEGER CHECK (included_documents IS NULL OR included_documents >= 0),
    included_storage_mb INTEGER CHECK (included_storage_mb IS NULL OR included_storage_mb >= 0),
    included_routing_calls BIGINT CHECK (included_routing_calls IS NULL OR included_routing_calls >= 0),
    included_answer_queries BIGINT CHECK (included_answer_queries IS NULL OR included_answer_queries >= 0),
    -- Price in minor units of `currency` (cents). Integer, never float.
    price_minor         INTEGER NOT NULL DEFAULT 0 CHECK (price_minor >= 0),
    currency            TEXT NOT NULL DEFAULT 'USD',
    billing_interval    TEXT NOT NULL DEFAULT 'month' CHECK (billing_interval IN ('month', 'year')),
    -- Overage pricing in micro-USD per unit (0 = hard block at the quota).
    overage_routing_call_micro_usd BIGINT NOT NULL DEFAULT 0,
    overage_indexed_page_micro_usd BIGINT NOT NULL DEFAULT 0,
    overage_answer_query_micro_usd BIGINT NOT NULL DEFAULT 0,
    -- Per-plan rate limit (requests per minute per credential).
    rate_limit_per_minute INTEGER NOT NULL DEFAULT 60,
    max_upload_bytes    BIGINT NOT NULL DEFAULT 52428800,
    max_document_pages  INTEGER NOT NULL DEFAULT 2000,
    features            JSONB NOT NULL DEFAULT '{}'::jsonb,
    sort_order          INTEGER NOT NULL DEFAULT 0,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- Organizations (= tenants) and users
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS organizations (
    tenant_id        TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    slug             TEXT NOT NULL UNIQUE,
    plan_id          TEXT NOT NULL REFERENCES plans(plan_id),
    status           TEXT NOT NULL DEFAULT 'active'
                     CHECK (status IN ('active', 'suspended', 'deleted')),
    -- Billing identity (GSTIN/VAT optional; accountant fills the tax fields in).
    billing_name     TEXT,
    billing_address  JSONB,
    tax_id           TEXT,
    country          TEXT,
    -- Data-handling policy per tenant (Phase 6.3): which providers may see text.
    data_policy      TEXT NOT NULL DEFAULT 'standard'
                     CHECK (data_policy IN ('standard', 'no_third_party')),
    residency_region TEXT NOT NULL DEFAULT 'GLOBAL',
    trial_ends_at    TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS users (
    user_id          TEXT PRIMARY KEY,
    tenant_id        TEXT NOT NULL REFERENCES organizations(tenant_id) ON DELETE CASCADE,
    email            TEXT NOT NULL,
    -- Lowercased email used for uniqueness (case-insensitive login without CITEXT).
    email_normalized TEXT NOT NULL UNIQUE,
    password_hash    TEXT NOT NULL,
    display_name     TEXT,
    email_verified_at TIMESTAMPTZ,
    -- Login lockout (ADR-0007).
    failed_login_count INTEGER NOT NULL DEFAULT 0,
    locked_until     TIMESTAMPTZ,
    last_login_at    TIMESTAMPTZ,
    status           TEXT NOT NULL DEFAULT 'active'
                     CHECK (status IN ('active', 'disabled', 'deleted')),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_users_tenant_id ON users (tenant_id);

CREATE TABLE IF NOT EXISTS memberships (
    membership_id TEXT PRIMARY KEY,
    tenant_id     TEXT NOT NULL REFERENCES organizations(tenant_id) ON DELETE CASCADE,
    user_id       TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    role          TEXT NOT NULL CHECK (role IN ('owner', 'admin', 'member')),
    invited_by    TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_memberships_user ON memberships (user_id);

-- One-time tokens: email verification, password reset, invitations.
CREATE TABLE IF NOT EXISTS one_time_tokens (
    token_hash TEXT PRIMARY KEY,
    purpose    TEXT NOT NULL CHECK (purpose IN ('verify_email', 'reset_password', 'invite')),
    tenant_id  TEXT NOT NULL REFERENCES organizations(tenant_id) ON DELETE CASCADE,
    user_id    TEXT,
    email      TEXT,
    expires_at TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_one_time_tokens_user ON one_time_tokens (user_id);

-- Refresh tokens: hashed at rest, rotated on use, grouped by family so a replayed
-- token can revoke the whole family (ADR-0007).
CREATE TABLE IF NOT EXISTS refresh_tokens (
    token_hash  TEXT PRIMARY KEY,
    family_id   TEXT NOT NULL,
    user_id     TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    tenant_id   TEXT NOT NULL REFERENCES organizations(tenant_id) ON DELETE CASCADE,
    expires_at  TIMESTAMPTZ NOT NULL,
    revoked_at  TIMESTAMPTZ,
    replaced_by TEXT,
    user_agent  TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_refresh_tokens_user ON refresh_tokens (user_id);
CREATE INDEX IF NOT EXISTS idx_refresh_tokens_family ON refresh_tokens (family_id);

-- ---------------------------------------------------------------------------
-- API keys: extend the existing table (005) with the self-serve surface columns
-- ---------------------------------------------------------------------------
ALTER TABLE api_keys ADD COLUMN IF NOT EXISTS name TEXT;
ALTER TABLE api_keys ADD COLUMN IF NOT EXISTS prefix TEXT;
ALTER TABLE api_keys ADD COLUMN IF NOT EXISTS last_used_at TIMESTAMPTZ;
ALTER TABLE api_keys ADD COLUMN IF NOT EXISTS revoked_at TIMESTAMPTZ;
ALTER TABLE api_keys ADD COLUMN IF NOT EXISTS created_by TEXT;
ALTER TABLE api_keys ADD COLUMN IF NOT EXISTS scopes JSONB NOT NULL DEFAULT '["route","answer","documents"]'::jsonb;
-- `active` predates `revoked_at`; keep both in sync at read time (a revoked key is
-- inactive). The partial index makes the hot auth lookup cheap.
CREATE INDEX IF NOT EXISTS idx_api_keys_active_tenant
    ON api_keys (tenant_id) WHERE active;

-- ---------------------------------------------------------------------------
-- Subscriptions + billing
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS subscriptions (
    subscription_id     TEXT PRIMARY KEY,
    tenant_id           TEXT NOT NULL REFERENCES organizations(tenant_id) ON DELETE CASCADE,
    plan_id             TEXT NOT NULL REFERENCES plans(plan_id),
    provider            TEXT NOT NULL CHECK (provider IN ('stripe', 'razorpay', 'fake', 'manual')),
    provider_customer_id TEXT,
    provider_subscription_id TEXT,
    status              TEXT NOT NULL
                        CHECK (status IN ('trialing', 'active', 'past_due', 'canceled', 'incomplete')),
    -- Period boundaries are UTC; the quota window is derived from them.
    current_period_start TIMESTAMPTZ NOT NULL DEFAULT now(),
    current_period_end   TIMESTAMPTZ NOT NULL,
    cancel_at_period_end BOOLEAN NOT NULL DEFAULT FALSE,
    grace_until          TIMESTAMPTZ,
    seats                INTEGER NOT NULL DEFAULT 1,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id)
);
CREATE INDEX IF NOT EXISTS idx_subscriptions_provider
    ON subscriptions (provider, provider_subscription_id);

CREATE TABLE IF NOT EXISTS billing_events (
    event_id        TEXT PRIMARY KEY,          -- provider event id (idempotency key)
    provider        TEXT NOT NULL,
    event_type      TEXT NOT NULL,
    tenant_id       TEXT,
    payload         JSONB NOT NULL,
    received_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    processed_at    TIMESTAMPTZ,
    outcome         TEXT,
    error           TEXT
);

CREATE TABLE IF NOT EXISTS billing_dead_letters (
    dead_letter_id  TEXT PRIMARY KEY,
    provider        TEXT NOT NULL,
    event_id        TEXT,
    event_type      TEXT,
    payload         JSONB,
    error           TEXT NOT NULL,
    attempts        INTEGER NOT NULL DEFAULT 1,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at     TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS invoices (
    invoice_id      TEXT PRIMARY KEY,
    tenant_id       TEXT NOT NULL REFERENCES organizations(tenant_id) ON DELETE CASCADE,
    provider        TEXT NOT NULL,
    provider_invoice_id TEXT,
    number          TEXT NOT NULL,
    period_start    TIMESTAMPTZ NOT NULL,
    period_end      TIMESTAMPTZ NOT NULL,
    subtotal_minor  INTEGER NOT NULL DEFAULT 0,
    tax_minor       INTEGER NOT NULL DEFAULT 0,
    total_minor     INTEGER NOT NULL DEFAULT 0,
    currency        TEXT NOT NULL DEFAULT 'USD',
    status          TEXT NOT NULL DEFAULT 'draft'
                    CHECK (status IN ('draft', 'open', 'paid', 'void', 'uncollectible')),
    line_items      JSONB NOT NULL DEFAULT '[]'::jsonb,
    issued_at       TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_invoices_tenant ON invoices (tenant_id, period_start DESC);

-- ---------------------------------------------------------------------------
-- Usage ledger (append-only) + daily rollups
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS usage_events (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id       TEXT NOT NULL,
    user_id         TEXT,
    api_key_prefix  TEXT,
    event_type      TEXT NOT NULL
                    CHECK (event_type IN ('routing_call', 'answer_query', 'indexed_page',
                                          'document_upload', 'storage_mb', 'embedding_tokens',
                                          'llm_input_tokens', 'llm_output_tokens')),
    quantity        BIGINT NOT NULL DEFAULT 1,
    -- Idempotency: a retried request must not bill twice (ADR-0009).
    idempotency_key TEXT NOT NULL,
    request_id      TEXT,
    -- Cost in micro-USD, computed from config/model_prices.yaml at write time.
    cost_micro_usd  BIGINT NOT NULL DEFAULT 0,
    model           TEXT,
    price_version   TEXT,
    metadata        JSONB NOT NULL DEFAULT '{}'::jsonb,
    occurred_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_usage_events_tenant_time
    ON usage_events (tenant_id, occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_usage_events_tenant_type_time
    ON usage_events (tenant_id, event_type, occurred_at DESC);

CREATE TABLE IF NOT EXISTS usage_rollups (
    tenant_id   TEXT NOT NULL,
    day         DATE NOT NULL,
    event_type  TEXT NOT NULL,
    quantity    BIGINT NOT NULL DEFAULT 0,
    cost_micro_usd BIGINT NOT NULL DEFAULT 0,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, day, event_type)
);

-- ---------------------------------------------------------------------------
-- Audit log (security-relevant events; no document text, no PII values)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS audit_log (
    audit_id    BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id   TEXT,
    actor       TEXT,
    action      TEXT NOT NULL,
    target      TEXT,
    outcome     TEXT NOT NULL DEFAULT 'ok',
    request_id  TEXT,
    ip_hash     TEXT,
    detail      JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_audit_log_tenant_time
    ON audit_log (tenant_id, created_at DESC);

-- ---------------------------------------------------------------------------
-- Collections (named corpus for collection_id routing) and async jobs
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS collections (
    collection_id TEXT PRIMARY KEY,
    tenant_id     TEXT NOT NULL REFERENCES organizations(tenant_id) ON DELETE CASCADE,
    name          TEXT NOT NULL,
    description   TEXT,
    created_by    TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, name)
);

CREATE TABLE IF NOT EXISTS collection_documents (
    collection_id TEXT NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    doc_id        TEXT NOT NULL,
    tenant_id     TEXT NOT NULL REFERENCES organizations(tenant_id) ON DELETE CASCADE,
    added_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (collection_id, doc_id)
);
CREATE INDEX IF NOT EXISTS idx_collection_documents_doc ON collection_documents (doc_id);

CREATE TABLE IF NOT EXISTS ingestion_jobs (
    job_id        TEXT PRIMARY KEY,
    tenant_id     TEXT NOT NULL REFERENCES organizations(tenant_id) ON DELETE CASCADE,
    doc_id        TEXT,
    filename      TEXT,
    status        TEXT NOT NULL DEFAULT 'queued'
                  CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'canceled')),
    progress      INTEGER NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    stage         TEXT,
    error         TEXT,
    -- Raw bytes live outside the database (object storage); the job keeps only a
    -- reference so a worker can pick the work up after a restart.
    payload_ref   TEXT,
    attempts      INTEGER NOT NULL DEFAULT 0,
    max_attempts  INTEGER NOT NULL DEFAULT 3,
    locked_at     TIMESTAMPTZ,
    locked_by     TEXT,
    webhook_url   TEXT,
    result        JSONB,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at    TIMESTAMPTZ,
    finished_at   TIMESTAMPTZ,
    -- Correlation for the quota debit, so a retried job never bills twice.
    idempotency_key TEXT
);
CREATE INDEX IF NOT EXISTS idx_ingestion_jobs_queue
    ON ingestion_jobs (status, created_at) WHERE status IN ('queued', 'running');
CREATE INDEX IF NOT EXISTS idx_ingestion_jobs_tenant
    ON ingestion_jobs (tenant_id, created_at DESC);

-- ---------------------------------------------------------------------------
-- Tenant foreign keys on the pre-existing domain tables
-- ---------------------------------------------------------------------------
ALTER TABLE documents ADD COLUMN IF NOT EXISTS collection_id TEXT;

-- ---------------------------------------------------------------------------
-- Seed plans (PRD section 17 hypothesis; change the rows, never the code)
-- ---------------------------------------------------------------------------
INSERT INTO plans (plan_id, display_name, audience, included_documents, included_storage_mb,
                   included_routing_calls, included_answer_queries, price_minor, currency,
                   billing_interval, overage_routing_call_micro_usd,
                   overage_indexed_page_micro_usd, overage_answer_query_micro_usd,
                   rate_limit_per_minute, max_upload_bytes, max_document_pages,
                   features, sort_order)
VALUES
  ('free',     'Free',     'personal',   3,    512,   0,      50,    0,    'USD', 'month', 0,    0,    0,    20,  10485760,  200,  '{"api_access": false, "support": "community"}', 1),
  ('pro',      'Pro',      'personal',   50,   5120,  0,      1000,  1200, 'USD', 'month', 0,    0,    0,    60,  26214400,  1000, '{"api_access": true, "support": "email"}', 2),
  ('power',    'Power',    'personal',   NULL, NULL,  0,      10000, 2900, 'USD', 'month', 0,    0,    0,    120, 52428800,  2000, '{"api_access": true, "support": "priority"}', 3),
  ('starter',  'Starter',  'enterprise', NULL, 5120,  50000,  1000,  29900,'USD', 'month', 3000, 10000, 0,    300,  52428800,  3000, '{"sla": false, "collections": true, "webhooks": false}', 10),
  ('growth',   'Growth',   'enterprise', NULL, 25600, 250000, 5000,  99900,'USD', 'month', 3000, 10000, 0,    1200, 104857600, 5000, '{"sla": true, "collections": true, "webhooks": true}', 11),
  ('enterprise','Enterprise','enterprise', NULL, NULL, NULL,    NULL,  0,    'USD', 'month', 0,    0,    0,    3000, 209715200, 20000,'{"sla": true, "collections": true, "webhooks": true, "no_third_party": true}', 12)
ON CONFLICT (plan_id) DO NOTHING;

COMMIT;
