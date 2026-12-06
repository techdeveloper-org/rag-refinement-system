-- 005: hashed-at-rest enterprise API keys (prodtest finding F1).
-- Replaces the in-memory ApiKeyStore: keys become durable, multi-replica
-- visible, and provisionable out of band. Only salted HMAC-SHA-256 digests are
-- stored; plaintext keys are never persisted.

CREATE TABLE IF NOT EXISTS api_keys (
    key_hash   TEXT PRIMARY KEY,
    tenant_id  TEXT NOT NULL,
    subject    TEXT NOT NULL,
    active     BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_api_keys_tenant_id ON api_keys (tenant_id);
