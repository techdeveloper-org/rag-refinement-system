-- 007: MCQ support for the generated study dataset (STORY-039 follow-up).
-- Pairs gain a format discriminator plus MCQ payload columns so the same
-- dataset feeds both RAG grounding and a quiz product without regeneration.

ALTER TABLE qa_pairs ADD COLUMN question_type TEXT NOT NULL DEFAULT 'short_answer';
ALTER TABLE qa_pairs ADD COLUMN options JSONB;
ALTER TABLE qa_pairs ADD COLUMN answer_index INTEGER;
