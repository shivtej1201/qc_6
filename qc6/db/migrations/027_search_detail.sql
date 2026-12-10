-- Search Console in detail (Growth > Overview and All queries): site totals by day, totals by device, country,
-- search type, query and page for the synced period and the period before it, and the sitemaps Google knows.
CREATE TABLE IF NOT EXISTS search_site_days (
    site_id      BIGINT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    day          DATE NOT NULL,
    clicks       BIGINT NOT NULL DEFAULT 0,
    impressions  BIGINT NOT NULL DEFAULT 0,
    ctr          DOUBLE PRECISION,
    position     DOUBLE PRECISION,
    PRIMARY KEY (site_id, day)
);

CREATE TABLE IF NOT EXISTS search_dims (
    site_id      BIGINT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    period       TEXT NOT NULL,       -- cur | prev
    dim          TEXT NOT NULL,       -- query | page | device | country | type
    key          TEXT NOT NULL,
    clicks       BIGINT NOT NULL DEFAULT 0,
    impressions  BIGINT NOT NULL DEFAULT 0,
    ctr          DOUBLE PRECISION,
    position     DOUBLE PRECISION
);
CREATE INDEX IF NOT EXISTS search_dims_site ON search_dims (site_id, dim, period, key);
CREATE INDEX IF NOT EXISTS search_dims_site_key ON search_dims (site_id, dim, qc_url_key(key)) WHERE dim = 'page';

CREATE TABLE IF NOT EXISTS search_sitemaps (
    site_id          BIGINT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    path             TEXT NOT NULL,
    type             TEXT,
    is_index         BOOLEAN,
    is_pending       BOOLEAN,
    last_submitted   TIMESTAMPTZ,
    last_downloaded  TIMESTAMPTZ,
    warnings         BIGINT,
    errors           BIGINT,
    submitted        BIGINT,
    indexed          BIGINT,
    PRIMARY KEY (site_id, path)
);

ALTER TABLE search_syncs ADD COLUMN IF NOT EXISTS prev_start DATE;
ALTER TABLE search_syncs ADD COLUMN IF NOT EXISTS prev_end DATE;
ALTER TABLE search_syncs ADD COLUMN IF NOT EXISTS detail_error TEXT;
