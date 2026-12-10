-- Google's URL Inspection result per page (Growth > All URLs, "Ask Google"): is it indexed, and which canonical
-- Google chose. One row per site and address, replaced by each new inspection.
CREATE TABLE IF NOT EXISTS url_inspections (
    site_id           BIGINT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    url               TEXT NOT NULL,
    inspected_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    verdict           TEXT,          -- PASS | PARTIAL | FAIL | NEUTRAL
    coverage_state    TEXT,          -- e.g. "Submitted and indexed", "Crawled - currently not indexed"
    indexing_state    TEXT,
    robots_txt_state  TEXT,
    page_fetch_state  TEXT,
    google_canonical  TEXT,
    user_canonical    TEXT,
    last_crawl_time   TIMESTAMPTZ,
    crawled_as        TEXT,
    error             TEXT,
    PRIMARY KEY (site_id, url)
);
CREATE INDEX IF NOT EXISTS url_inspections_site_time ON url_inspections (site_id, inspected_at);
