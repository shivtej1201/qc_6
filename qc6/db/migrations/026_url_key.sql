-- One key for addresses that differ only by a trailing slash, the case of the scheme / host, or a #fragment, so the
-- Search Console report matches "/page" from Google with "/page/" from the crawl (Growth > All URLs, search checks).
CREATE OR REPLACE FUNCTION qc_url_key(u text) RETURNS text LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT lower(coalesce(substring(u from '^[A-Za-z][A-Za-z0-9+.-]*://[^/?#]*'), ''))
      || regexp_replace(regexp_replace(coalesce(substring(u from '^[A-Za-z][A-Za-z0-9+.-]*://[^/?#]*(.*)$'), u),
                                       '#.*$', ''), '/+(\?|$)', '\1')
$$;
CREATE INDEX IF NOT EXISTS search_rows_site_key ON search_rows (site_id, qc_url_key(page));
CREATE INDEX IF NOT EXISTS search_page_days_site_key ON search_page_days (site_id, qc_url_key(page));
CREATE INDEX IF NOT EXISTS url_inspections_site_key ON url_inspections (site_id, qc_url_key(url));
