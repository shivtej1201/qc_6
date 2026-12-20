-- (032) Phase 3.4: count evidence per fix per check. Additive: one new table. No existing column changes, no data
-- deleted, no retention or cleanup behaviour. Scope: docs/implementation/PHASE_3_4_FIX_COUNTS_SCOPE.md (section 3).
--
-- One row per fix per check, written by qc6.workers.analysis.apply() (and qc6.crawl_file) in the same transaction as
-- the fix upsert:
--   pages_checked   distinct pages the rule was evaluated on in that check; NULL where no page set applies (journeys)
--   pages_found     distinct pages the problem was actually observed on (link targets: the true count, not the sample)
--   pages_counted   the number the score uses: exactly fixes.pages_affected as computed by that apply() call
--   count_method    'projected' when a sampled template finding was extended to every page of its template
--   projection_*    the template it was projected to, copied at that check (a later rename / resize changes nothing)
--   examples_stored rows kept in findings for this fix in that check (capped; never a count)
-- Checks that started before this migration was applied have no rows; reports label them "Count method not recorded"
-- (qc6.fix_counts). Cascades mirror findings: a row goes only when its check or fix is deleted by existing paths.
--
-- Rollback: DROP TABLE IF EXISTS fix_counts;
--           DELETE FROM schema_migrations WHERE version = '032_fix_counts.sql';

CREATE TABLE IF NOT EXISTS fix_counts (
    run_id                     BIGINT NOT NULL REFERENCES runs(id)  ON DELETE CASCADE,
    fix_id                     BIGINT NOT NULL REFERENCES fixes(id) ON DELETE CASCADE,
    fix_key                    TEXT   NOT NULL,
    pages_checked              INT    CHECK (pages_checked >= 0),
    pages_found                INT    NOT NULL CHECK (pages_found >= 0),
    pages_counted              INT    NOT NULL CHECK (pages_counted >= pages_found),
    count_method               TEXT   NOT NULL CHECK (count_method IN ('measured', 'projected')),
    projection_template_id     BIGINT,
    projection_template_name   TEXT,
    projection_template_pages  INT,
    examples_stored            INT    NOT NULL CHECK (examples_stored >= 0),
    recorded_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, fix_id),
    CHECK ((count_method = 'projected') = (projection_template_pages IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS fix_counts_fix ON fix_counts (fix_id, run_id);
