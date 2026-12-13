-- (030) Phase 2: V5 checks move from the generic PAGE_CHECK / LINK_CHECK to specific rules without losing history.
-- Additive: one more fix status, one nullable column, one ledger table.
--
-- * 'superseded': a fix replaced by more specific fixes (one generic problem now reported per address, or a
--   specific fix that already existed). It keeps its findings, events and ticket fields as history, is never
--   counted as open or as fixed, and people can't move it (qc6.domain.fixes.TRANSITIONS).
-- * fixes.superseded_by: the one fix that replaced it, when there is exactly one.
-- * fix_remaps: one row per fix QC renamed or superseded, with everything needed to reverse it
--   (scripts/phase2_identity_rollback.py). The partial unique index makes a retried run a no-op.
--
-- Rollback of this migration (only after scripts/phase2_identity_rollback.py --apply has restored every remap,
-- i.e. no fix has status 'superseded'):
--   DROP TABLE fix_remaps; ALTER TABLE fixes DROP COLUMN superseded_by;
--   ALTER TABLE fixes DROP CONSTRAINT fixes_status_check;
--   ALTER TABLE fixes ADD CONSTRAINT fixes_status_check
--     CHECK (status IN ('open', 'in_progress', 'fixed_pending_check', 'verified', 'wont_fix'));
--   DELETE FROM schema_migrations WHERE version = '030_fix_remaps.sql';

ALTER TABLE fixes DROP CONSTRAINT IF EXISTS fixes_status_check;
ALTER TABLE fixes ADD CONSTRAINT fixes_status_check
    CHECK (status IN ('open', 'in_progress', 'fixed_pending_check', 'verified', 'wont_fix', 'superseded'));
ALTER TABLE fixes ADD COLUMN IF NOT EXISTS superseded_by BIGINT REFERENCES fixes(id) ON DELETE SET NULL;

CREATE TABLE IF NOT EXISTS fix_remaps (
    id             BIGSERIAL PRIMARY KEY,
    site_id        BIGINT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    run_id         BIGINT REFERENCES runs(id) ON DELETE SET NULL,
    fix_id         BIGINT NOT NULL REFERENCES fixes(id) ON DELETE CASCADE,
    kind           TEXT NOT NULL CHECK (kind IN ('renamed', 'superseded')),
    reason         TEXT NOT NULL CHECK (reason IN ('one_to_one', 'split', 'collision', 'merge')),
    v5_code        TEXT NOT NULL DEFAULT '',
    old_key        TEXT NOT NULL,
    old_rule       TEXT NOT NULL,
    old_scope      TEXT NOT NULL,
    old_subject    TEXT NOT NULL,
    old_severity   TEXT NOT NULL,
    old_dimension  TEXT NOT NULL,
    old_status     TEXT NOT NULL,
    old_title      TEXT NOT NULL,
    new_key        TEXT NOT NULL DEFAULT '',       -- renamed: the key it now has; superseded: ''
    new_rule       TEXT NOT NULL DEFAULT '',
    successor_ids  BIGINT[] NOT NULL DEFAULT '{}', -- superseded: the fixes that carry the problem now
    carried        JSONB NOT NULL DEFAULT '{}'::jsonb,  -- collision: fields copied to the surviving fix; ticket moves
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    rolled_back_at TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS fix_remaps_once ON fix_remaps (fix_id, old_key) WHERE rolled_back_at IS NULL;
CREATE INDEX IF NOT EXISTS fix_remaps_site ON fix_remaps (site_id, id);
