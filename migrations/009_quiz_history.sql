-- 009: quiz attempt history (STORY-042 follow-up).
-- Completed sessions record their score so a reader can track attempts per
-- document (history + best score). Score is written at grading time inside
-- the same completion update; unfinished sessions keep NULL score.

ALTER TABLE quiz_sessions ADD COLUMN score INTEGER;
