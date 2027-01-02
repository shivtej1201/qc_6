-- (037) Image QC, part 4: a person's review decision per image problem (qc6.image_review).
-- Additive: one new table, no existing table or column changes.
--
-- One row per site, image rule and image. The image is identified by its content where QC knows it
-- ("sha256:<hex>", from the decoded picture) and otherwise by its address ("url:<address>"), so a decision stays with
-- the picture across checks, and across addresses for the same file.
--
-- decision:
--   confirmed       a person looked and agrees it is a defect (a needs-review finding stays counted as needs review
--                   by QC; the decision is reported beside it, never merged into QC's confirmed count)
--   false_positive  a person says QC is wrong: the fix moves to won't fix, and later checks keep it there
--   intentional     the picture is meant to look this way: the same as false_positive for the fix
--   needs_review    back to undecided (a won't-fix fix reopens)
--   resolved        a person says it is fixed: the fix moves to fixed, pending check (only a check can verify it)
--
-- Rollback: DROP TABLE IF EXISTS image_reviews;
CREATE TABLE IF NOT EXISTS image_reviews (
    id          BIGSERIAL PRIMARY KEY,
    site_id     BIGINT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    rule        TEXT NOT NULL,
    image_key   TEXT NOT NULL CHECK (image_key ~ '^(sha256:[0-9a-f]{64}|url:.+)$' AND length(image_key) <= 2100),
    decision    TEXT NOT NULL CHECK (decision IN ('confirmed', 'false_positive', 'intentional', 'needs_review', 'resolved')),
    note        TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 2000),
    image_url   TEXT NOT NULL DEFAULT '',
    decided_by  BIGINT REFERENCES members(id) ON DELETE SET NULL,
    decided_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (site_id, rule, image_key)
);
CREATE INDEX IF NOT EXISTS image_reviews_site ON image_reviews (site_id, decision);
