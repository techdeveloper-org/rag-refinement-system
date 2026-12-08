-- Downgrade for 009: drop the attempt score column.

ALTER TABLE quiz_sessions DROP COLUMN IF EXISTS score;
