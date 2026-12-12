-- Rollback for 010. Drops everything 010 created, in reverse dependency order.
-- The plan seed rows go with the table. Columns added to pre-existing tables
-- (api_keys, documents) are dropped explicitly so the rollback is complete.

BEGIN;

DROP TABLE IF EXISTS ingestion_jobs;
DROP TABLE IF EXISTS collection_documents;
DROP TABLE IF EXISTS collections;
DROP TABLE IF EXISTS audit_log;
DROP TABLE IF EXISTS usage_rollups;
DROP TABLE IF EXISTS usage_events;
DROP TABLE IF EXISTS invoices;
DROP TABLE IF EXISTS billing_dead_letters;
DROP TABLE IF EXISTS billing_events;
DROP TABLE IF EXISTS subscriptions;
DROP TABLE IF EXISTS refresh_tokens;
DROP TABLE IF EXISTS one_time_tokens;
DROP TABLE IF EXISTS memberships;
DROP TABLE IF EXISTS users;
DROP TABLE IF EXISTS organizations;
DROP TABLE IF EXISTS plans;

ALTER TABLE documents DROP COLUMN IF EXISTS collection_id;

DROP INDEX IF EXISTS idx_api_keys_active_tenant;
ALTER TABLE api_keys DROP COLUMN IF EXISTS scopes;
ALTER TABLE api_keys DROP COLUMN IF EXISTS created_by;
ALTER TABLE api_keys DROP COLUMN IF EXISTS revoked_at;
ALTER TABLE api_keys DROP COLUMN IF EXISTS last_used_at;
ALTER TABLE api_keys DROP COLUMN IF EXISTS prefix;
ALTER TABLE api_keys DROP COLUMN IF EXISTS name;

COMMIT;
