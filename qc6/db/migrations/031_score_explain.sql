-- (031) Phase 3.2: why the health score is what it is. Additive: one nullable column.
--
-- * score_snapshots.explain: per area, the points each open fix cost (the costliest five by name, the rest summed),
--   from the same inputs and arithmetic as the score itself (qc6.domain.score.explain; the formula and weights are
--   unchanged). Snapshots made before this migration keep NULL: their breakdown wasn't stored and isn't recomputed.
--
-- Rollback: ALTER TABLE score_snapshots DROP COLUMN explain;
--           DELETE FROM schema_migrations WHERE version = '031_score_explain.sql';

ALTER TABLE score_snapshots ADD COLUMN IF NOT EXISTS explain JSONB;
