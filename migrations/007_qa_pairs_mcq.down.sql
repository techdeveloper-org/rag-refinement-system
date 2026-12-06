-- 007 down: drop the MCQ columns (short_answer pairs are unaffected).

ALTER TABLE qa_pairs DROP COLUMN question_type;
ALTER TABLE qa_pairs DROP COLUMN options;
ALTER TABLE qa_pairs DROP COLUMN answer_index;
