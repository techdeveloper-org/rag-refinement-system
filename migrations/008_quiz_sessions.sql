-- 008: durable quiz sessions (STORY-042, quiz product).
-- A quiz start samples mcq pairs and records their ids server-side so the
-- correct answers never travel to the client before submission; grading is
-- server-side against the session's recorded question list.
-- Sessions are tenant-scoped (IDOR key) and purged with the document on
-- erasure (derived content, same transaction as the qa_pairs purge).

CREATE TABLE IF NOT EXISTS quiz_sessions (
    session_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    question_ids JSONB NOT NULL,
    total INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_quiz_sessions_tenant_id ON quiz_sessions (tenant_id);
CREATE INDEX IF NOT EXISTS idx_quiz_sessions_doc_id ON quiz_sessions (doc_id);
