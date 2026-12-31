-- (035) Each check's own problem texts. Additive: one nullable column. Follows 033 (each check's own title).
--
-- * fix_counts.texts: the fix's texts (why / fix / verify / title, as qc6.domain.rules renders them) in that check.
--   fixes.texts is rewritten by every check, and a text can name an example ("1 image(s), e.g. .../img/1.png"), so a
--   report of an earlier check used to show the example a later check found. Written by
--   qc6.workers.analysis.record_counts in the same statement as the count record. Records made before this migration
--   keep NULL: their texts weren't stored, and reports fall back to fixes.texts for them, as before.
--
-- Rollback: ALTER TABLE fix_counts DROP COLUMN texts;
--           DELETE FROM schema_migrations WHERE version = '035_fix_counts_texts.sql';

ALTER TABLE fix_counts ADD COLUMN IF NOT EXISTS texts JSONB;
