-- (036) Visual image QC, part 2: the site's placeholder image registry (qc6.image_placeholders).
-- Additive: one new table, no existing table or column changes.
--
-- One row per known image of a site that is (or was suggested to be) a default / fallback / "no image" picture. A row
-- matches an image of a check by its exact bytes (sha256) or near-identical pixels (dhash within threshold bits; only
-- for pictures with enough detail), or, for a row with neither, by its exact address (image_url).
--
-- status:
--   confirmed        a person said this is a placeholder: matching images are reported as IMG_DEFAULT_PLACEHOLDER
--   suggested        QC saw the same picture repeated as the main image of many different pages. Never confirmed
--                    automatically: it only raises IMG_REPEATED_PLACEHOLDER (needs manual review) until a person decides
--   not_placeholder  a person said this picture is intended (a brand image, a shared banner): never reported as a
--                    placeholder again
-- enabled = false keeps the row but matches nothing.
--
-- Rollback: DROP TABLE IF EXISTS image_placeholders;
--           DELETE FROM schema_migrations WHERE version = '036_image_placeholders.sql';

CREATE TABLE IF NOT EXISTS image_placeholders (
    id             BIGSERIAL PRIMARY KEY,
    site_id        BIGINT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    label          TEXT NOT NULL DEFAULT '',
    category       TEXT NOT NULL DEFAULT 'placeholder'
                   CHECK (category IN ('placeholder', 'no_image', 'coming_soon', 'fallback', 'other')),
    status         TEXT NOT NULL DEFAULT 'confirmed' CHECK (status IN ('confirmed', 'suggested', 'not_placeholder')),
    source         TEXT NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'suggested')),
    enabled        BOOLEAN NOT NULL DEFAULT true,
    image_url      TEXT,
    sha256         TEXT CHECK (sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'),
    dhash          TEXT CHECK (dhash IS NULL OR dhash ~ '^[0-9a-f]{16}$'),
    threshold      INT NOT NULL DEFAULT 4 CHECK (threshold BETWEEN 0 AND 10),   -- dhash bits that may differ
    width          INT,
    height         INT,
    pages_seen     INT NOT NULL DEFAULT 0,       -- suggestions: pages of the last check that used the picture
    picture_key    TEXT,                         -- suggestions: 'dhash:<hex>' (detailed) or 'sha256:<hex>' (low-detail)
    example_url    TEXT,                         -- suggestions: one address showing the picture (shown, never matched)
    first_seen_run BIGINT REFERENCES runs(id) ON DELETE SET NULL,
    last_seen_run  BIGINT REFERENCES runs(id) ON DELETE SET NULL,
    created_by     BIGINT REFERENCES members(id) ON DELETE SET NULL,
    updated_by     BIGINT REFERENCES members(id) ON DELETE SET NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (sha256 IS NOT NULL OR dhash IS NOT NULL OR image_url IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS image_placeholders_site ON image_placeholders (site_id, status);
-- one suggestion per picture and site
CREATE UNIQUE INDEX IF NOT EXISTS image_placeholders_site_picture ON image_placeholders (site_id, picture_key)
    WHERE picture_key IS NOT NULL;
