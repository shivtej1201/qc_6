-- Phase 1 (docs/implementation/PHASE_1_TECHNICAL_DESIGN.md): crawl depth, how each page was found, and the unified
-- indexability result (qc6.indexability) per page. Additive and nullable: pages of checks made before this migration
-- keep NULL ("not recorded"), which is never shown as indexable. Nothing else depends on these for correctness.
-- Rollback (tested against a populated database; the app before Phase 1 ignores the columns, so rollback is optional):
--   DROP INDEX IF EXISTS pages_run_indexability; DROP INDEX IF EXISTS pages_run_depth;
--   ALTER TABLE pages DROP COLUMN IF EXISTS crawl_depth, DROP COLUMN IF EXISTS discovery_source,
--                     DROP COLUMN IF EXISTS indexability, DROP COLUMN IF EXISTS indexability_reason;
--   DELETE FROM schema_migrations WHERE version = '029_spider_indexability.sql';
ALTER TABLE pages ADD COLUMN IF NOT EXISTS crawl_depth INT;
ALTER TABLE pages ADD COLUMN IF NOT EXISTS discovery_source TEXT;       -- homepage | sitemap | supplied | link
ALTER TABLE pages ADD COLUMN IF NOT EXISTS indexability TEXT;           -- indexable | non_indexable | unknown
ALTER TABLE pages ADD COLUMN IF NOT EXISTS indexability_reason TEXT;    -- qc6.indexability.REASONS
CREATE INDEX IF NOT EXISTS pages_run_indexability ON pages (run_id, indexability);
CREATE INDEX IF NOT EXISTS pages_run_depth ON pages (run_id, crawl_depth);
