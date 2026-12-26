-- (033) Phase 3.1 of the reporting work: each check's own wording of a problem. Additive: one nullable column.
-- Scope: docs/implementation/PHASE_3_REPORTING_AUDIT.md (finding D1, problem titles); approved by the owner.
--
-- * fix_counts.title: the fix's title as that check wrote it ("3 Product pages have no main heading"). fixes.title is
--   rewritten by every check with its own count, so a report of an earlier check used to show the newer number.
--   Written by qc6.workers.analysis.record_counts in the same statement as the count record. Records made before this
--   migration keep NULL: their wording wasn't stored, and reports fall back to fixes.title for them, as before.
--
-- Rollback: ALTER TABLE fix_counts DROP COLUMN title;
--           DELETE FROM schema_migrations WHERE version = '033_fix_counts_title.sql';

ALTER TABLE fix_counts ADD COLUMN IF NOT EXISTS title TEXT;
