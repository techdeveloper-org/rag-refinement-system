-- 006 down: drop the generated Q&A dataset table (vectors remain until
-- re-ingest; they carry kind="qa_pair" payloads and are inert without rows).

DROP TABLE IF EXISTS qa_pairs;
