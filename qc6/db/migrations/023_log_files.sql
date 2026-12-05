-- Log file analysis: what search engine bots actually requested, from the site's server access logs. Additive only.
CREATE TABLE IF NOT EXISTS log_analyses (
    id          BIGSERIAL PRIMARY KEY,
    site_id     BIGINT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    run_id      BIGINT REFERENCES runs(id) ON DELETE SET NULL,      -- the check the log was compared with
    file_names  TEXT[] NOT NULL DEFAULT '{}',
    summary     JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by  BIGINT REFERENCES members(id) ON DELETE SET NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS log_analyses_site ON log_analyses (site_id, id DESC);

CREATE TABLE IF NOT EXISTS log_urls (
    analysis_id BIGINT NOT NULL REFERENCES log_analyses(id) ON DELETE CASCADE,
    url         TEXT NOT NULL,
    bot         TEXT NOT NULL,
    hits        INTEGER NOT NULL,
    last_at     TIMESTAMPTZ,
    statuses    JSONB NOT NULL DEFAULT '{}'::jsonb,                 -- {"200": 12, "404": 1}
    last_status INTEGER,
    PRIMARY KEY (analysis_id, url, bot)
);
