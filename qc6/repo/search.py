"""Database queries for the API: the Search Console report for every URL (Growth > All URLs).

One row per URL, from three sources:
- pages crawled by the latest check (status, title, noindex),
- Search Console page totals by day (`search_page_days`, page level, so queries Google hides are still counted),
- Search Console query x page rows (`search_rows`: number of queries and the top query per page).
A page is in the report when it was crawled, had Search Console data, or both.

Every function takes a pool or connection (`db`) first, so it also runs inside a transaction."""

URL_SHOW = ("all", "search", "no_search", "not_crawled", "not_ok", "not_indexed", "other_canonical")
URL_SORT = {"url": "u.url", "clicks": "u.clicks", "impressions": "u.impressions", "ctr": "u.ctr",
            "position": "u.position", "queries": "u.queries", "status": "u.http_status", "index": "u.verdict"}

# $1 site, $2 check (may be NULL), $3 first day, $4 last day (both NULL before the first sync)
_URLS = """WITH d AS (SELECT page, sum(clicks)::bigint AS clicks, sum(impressions)::bigint AS impressions,
                             sum(position * impressions) / nullif(sum(impressions), 0) AS position
                      FROM search_page_days WHERE site_id = $1 AND day BETWEEN $3::date AND $4::date GROUP BY page),
     q AS (SELECT page, sum(clicks)::bigint AS clicks, sum(impressions)::bigint AS impressions,
                  sum(position * impressions) / nullif(sum(impressions), 0) AS position, count(*)::int AS queries,
                  (array_agg(query ORDER BY clicks DESC, impressions DESC, query))[1] AS top_query
           FROM search_rows WHERE site_id = $1 GROUP BY page),
     g AS (SELECT coalesce(d.page, q.page) AS page, coalesce(d.clicks, q.clicks) AS clicks,
                  coalesce(d.impressions, q.impressions) AS impressions, coalesce(d.position, q.position) AS position,
                  coalesce(q.queries, 0) AS queries, q.top_query
           FROM d FULL JOIN q ON q.page = d.page),
     c AS (SELECT url, http_status, title, coalesce(facts->>'noindex', '0') IN ('1', 'true') AS noindex
           FROM pages WHERE run_id = $2::bigint),
     u AS (SELECT coalesce(c.url, g.page) AS url, c.url IS NOT NULL AS crawled, c.http_status, c.title, c.noindex,
                  coalesce(g.clicks, 0) AS clicks, coalesce(g.impressions, 0) AS impressions,
                  CASE WHEN g.impressions > 0 THEN g.clicks::float / g.impressions END AS ctr,
                  g.position, coalesce(g.queries, 0) AS queries, g.top_query,
                  i.verdict, i.coverage_state, i.google_canonical, i.user_canonical, i.inspected_at, i.error AS inspect_error
           FROM c FULL JOIN g ON g.page = c.url
           LEFT JOIN url_inspections i ON i.site_id = $1 AND i.url = coalesce(c.url, g.page))"""

_MATCH = "($5::text = '' OR strpos(lower(u.url), lower($5::text)) > 0 OR strpos(lower(coalesce(u.title, '')), lower($5::text)) > 0)"

_SHOW = {"all": "true", "search": "u.impressions > 0", "no_search": "u.crawled AND u.impressions = 0",
         "not_crawled": "NOT u.crawled", "not_ok": "u.crawled AND u.http_status IS DISTINCT FROM 200 AND u.impressions > 0",
         "not_indexed": "u.verdict IN ('FAIL', 'NEUTRAL')",
         "other_canonical": "u.google_canonical IS NOT NULL AND u.google_canonical <> coalesce(u.user_canonical, u.url) AND u.google_canonical <> u.url"}


def _order(sort: str, desc: bool) -> str:
    col = URL_SORT.get(sort, "u.clicks")
    return f"{col} {'DESC' if desc else 'ASC'} NULLS LAST, u.impressions DESC, u.url"


async def list_search_urls(db, site_id, run_id, start, end, show, q, sort, desc, limit, offset):
    """Used by search_urls and search_urls_csv: one page of the report."""
    return await db.fetch(f"""{_URLS}
        SELECT u.* FROM u WHERE {_SHOW.get(show, 'true')} AND {_MATCH}
        ORDER BY {_order(sort, desc)} LIMIT $6 OFFSET $7""", site_id, run_id, start, end, q, limit, offset)


async def count_search_urls(db, site_id, run_id, start, end, q):
    """Used by search_urls: how many URLs each 'Show' choice holds (after the text filter), and the totals."""
    return await db.fetchrow(f"""{_URLS}
        SELECT count(*) AS all, count(*) FILTER (WHERE {_SHOW['search']}) AS search,
               count(*) FILTER (WHERE {_SHOW['no_search']}) AS no_search,
               count(*) FILTER (WHERE {_SHOW['not_crawled']}) AS not_crawled,
               count(*) FILTER (WHERE {_SHOW['not_ok']}) AS not_ok,
               count(*) FILTER (WHERE {_SHOW['not_indexed']}) AS not_indexed,
               count(*) FILTER (WHERE {_SHOW['other_canonical']}) AS other_canonical,
               count(*) FILTER (WHERE u.inspected_at IS NOT NULL) AS inspected,
               coalesce(sum(u.clicks), 0)::bigint AS clicks, coalesce(sum(u.impressions), 0)::bigint AS impressions
        FROM u WHERE {_MATCH}""", site_id, run_id, start, end, q)


async def list_search_url_queries(db, site_id, url, limit):
    """Used by search_url_queries: the queries one page was shown for."""
    return await db.fetch("""SELECT query, clicks, impressions, ctr, position FROM search_rows
                             WHERE site_id = $1 AND page = $2 ORDER BY clicks DESC, impressions DESC, query LIMIT $3""",
                          site_id, url, limit)


async def count_search_url_queries(db, site_id, url):
    """Used by search_url_queries."""
    return await db.fetchval("SELECT count(*) FROM search_rows WHERE site_id = $1 AND page = $2", site_id, url)


async def list_search_url_days(db, site_id, url, start, end):
    """Used by search_url_queries: the page's clicks and impressions day by day over the synced range."""
    return await db.fetch("""SELECT day, clicks, impressions, position FROM search_page_days
                             WHERE site_id = $1 AND page = $2 AND day BETWEEN $3::date AND $4::date ORDER BY day""",
                          site_id, url, start, end)


async def get_search_url_inspection(db, site_id, url):
    """Used by search_url_queries: Google's last URL Inspection of the page."""
    return await db.fetchrow("SELECT * FROM url_inspections WHERE site_id = $1 AND url = $2", site_id, url)
