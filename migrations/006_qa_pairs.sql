-- 006: generated self-study question/answer dataset (STORY-039).
-- Per section of every ingested document an LLM proposes grounded Q&A pairs;
-- the question embeddings live in Qdrant (payload kind="qa_pair") while the
-- pairs themselves are persisted here for display, export and re-hydration.

CREATE TABLE IF NOT EXISTS qa_pairs (
    qa_id      TEXT PRIMARY KEY,
    doc_id     TEXT NOT NULL,
    tenant_id  TEXT NOT NULL,
    section_id TEXT NOT NULL,
    page       INTEGER NOT NULL,
    question   TEXT NOT NULL,
    answer     TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_qa_pairs_doc_id ON qa_pairs (doc_id);
CREATE INDEX IF NOT EXISTS idx_qa_pairs_tenant_id ON qa_pairs (tenant_id);
