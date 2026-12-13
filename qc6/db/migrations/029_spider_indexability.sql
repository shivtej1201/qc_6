-- Phase 1 (docs/implementation/PHASE_1_TECHNICAL_DESIGN.md, sections 2 and 9): crawl depth, how and from where each
-- page was found, crawlability, and the unified indexability result (qc6.indexability) per page. Additive and
-- nullable: pages of checks made before this migration keep NULL ("not recorded"), which is never shown as indexable.
-- Nothing else depends on these for correctness.
-- Rollback (tested against a populated database; the app before Phase 1 ignores the columns, so rollback is optional):
--   DROP INDEX IF EXISTS pages_run_indexability; DROP INDEX IF EXISTS pages_run_depth;
--   DROP INDEX IF EXISTS pages_run_crawlability;
--   ALTER TABLE pages DROP COLUMN IF EXISTS crawl_depth, DROP COLUMN IF EXISTS discovery_source,
--                     DROP COLUMN IF EXISTS indexability, DROP COLUMN IF EXISTS indexability_reason,
--                     DROP COLUMN IF EXISTS crawlability, DROP COLUMN IF EXISTS discovered_from;
--   DELETE FROM schema_migrations WHERE version = '029_spider_indexability.sql';
ALTER TABLE pages ADD COLUMN IF NOT EXISTS crawl_depth INT;
ALTER TABLE pages ADD COLUMN IF NOT EXISTS discovery_source TEXT;       -- homepage | sitemap | supplied | link
ALTER TABLE pages ADD COLUMN IF NOT EXISTS discovered_from TEXT;        -- parent page URL ('' for seeds)
ALTER TABLE pages ADD COLUMN IF NOT EXISTS indexability TEXT;           -- indexable | non_indexable | unknown
ALTER TABLE pages ADD COLUMN IF NOT EXISTS indexability_reason TEXT;    -- qc6.indexability.REASONS
ALTER TABLE pages ADD COLUMN IF NOT EXISTS crawlability TEXT;           -- crawled | robots_blocked | fetch_failed | pending
CREATE INDEX IF NOT EXISTS pages_run_indexability ON pages (run_id, indexability);
CREATE INDEX IF NOT EXISTS pages_run_depth ON pages (run_id, crawl_depth);
CREATE INDEX IF NOT EXISTS pages_run_crawlability ON pages (run_id, crawlability);
