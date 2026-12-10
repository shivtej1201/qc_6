"""Database queries for Growth > Overview and Growth > All queries (Search Console in detail).

"cur" is the synced period, "prev" the same number of days just before it (see qc6/search_detail.py). Brand terms
($2 text[]) mark a query as branded when it contains any of them, ignoring case."""

QUERY_SHOW = ("all", "branded", "non_branded", "new", "lost", "top3", "page1", "striking", "page2", "rising", "falling")
QUERY_SORT = {"query": "u.query", "clicks": "u.clicks", "impressions": "u.impressions", "ctr": "u.ctr",
              "position": "u.position", "change": "u.change", "pages": "r.pages", "prev_clicks": "u.prev_clicks"}

_BRANDED = ("(cardinality($2::text[]) > 0 AND EXISTS (SELECT 1 FROM unnest($2::text[]) t "
            "WHERE t <> '' AND strpos(lower({col}), lower(t)) > 0))")

# $1 site, $2 brand terms. Falls back to summing the query x page rows when no detail sync has run yet.
_QUERIES = f"""WITH hq AS (SELECT EXISTS (SELECT 1 FROM search_dims WHERE site_id = $1 AND dim = 'query') AS yes),
     c AS (SELECT key, clicks, impressions, ctr, position FROM search_dims WHERE site_id = $1 AND dim = 'query' AND period = 'cur'
           UNION ALL
           SELECT query, sum(clicks), sum(impressions), sum(clicks)::float / nullif(sum(impressions), 0),
                  sum(position * impressions) / nullif(sum(impressions), 0)
           FROM search_rows, hq WHERE site_id = $1 AND NOT hq.yes GROUP BY query),
     p AS (SELECT key, clicks, impressions, position FROM search_dims WHERE site_id = $1 AND dim = 'query' AND period = 'prev'),
     u AS (SELECT coalesce(c.key, p.key) AS query, coalesce(c.clicks, 0)::bigint AS clicks, coalesce(c.impressions, 0)::bigint AS impressions,
                  c.ctr, c.position, p.clicks AS prev_clicks, p.impressions AS prev_impressions, p.position AS prev_position,
                  CASE WHEN hq.yes THEN coalesce(c.clicks, 0) - coalesce(p.clicks, 0) END AS change,
                  c.key IS NULL AS lost, hq.yes AND p.key IS NULL AS new,
                  coalesce({_BRANDED.format(col="coalesce(c.key, p.key)")}, false) AS branded
           FROM c FULL JOIN p ON p.key = c.key CROSS JOIN hq),
     r AS (SELECT query, count(*)::int AS pages, (array_agg(page ORDER BY clicks DESC, impressions DESC, page))[1] AS top_page
           FROM search_rows WHERE site_id = $1 GROUP BY query)"""

_QSHOW = {"all": "true", "branded": "u.branded", "non_branded": "NOT u.branded", "new": "u.new", "lost": "u.lost",
          "top3": "u.position <= 3.5", "page1": "u.position <= 10.5", "striking": "u.position > 3.5 AND u.position <= 15",
          "page2": "u.position > 10.5 AND u.position <= 20.5", "rising": "u.change > 0", "falling": "u.change < 0"}
_QMATCH = "($3::text = '' OR strpos(lower(u.query), lower($3::text)) > 0)"


def _qorder(sort: str, desc: bool) -> str:
    return f"{QUERY_SORT.get(sort, 'u.clicks')} {'DESC' if desc else 'ASC'} NULLS LAST, u.impressions DESC, u.query"


async def list_search_queries(db, site_id, brand, show, q, sort, desc, limit, offset):
    """Used by search_queries and search_queries_csv: one page of Growth > All queries."""
    return await db.fetch(f"""{_QUERIES}
        SELECT u.*, coalesce(r.pages, 0) AS pages, r.top_page FROM u LEFT JOIN r ON r.query = u.query
        WHERE {_QSHOW.get(show, 'true')} AND {_QMATCH}
        ORDER BY {_qorder(sort, desc)} LIMIT $4 OFFSET $5""", site_id, brand, q, limit, offset)


async def count_search_queries(db, site_id, brand, q):
    """Used by search_queries: how many queries each 'Show' choice holds (after the text filter)."""
    parts = ", ".join(f"count(*) FILTER (WHERE {w}) AS {k}" for k, w in _QSHOW.items())
    return await db.fetchrow(f"""{_QUERIES}
        SELECT {parts}, coalesce(sum(u.clicks), 0)::bigint AS clicks, coalesce(sum(u.impressions), 0)::bigint AS impressions
        FROM u WHERE {_QMATCH}""", site_id, brand, q)


async def list_search_query_pages(db, site_id, query, limit):
    """Used by search_query_pages: the pages Google showed for one query."""
    return await db.fetch("""SELECT page, clicks, impressions, ctr, position FROM search_rows WHERE site_id = $1 AND query = $2
                             ORDER BY clicks DESC, impressions DESC, page LIMIT $3""", site_id, query, limit)


# ------------------------------------------------------------------ overview
async def search_period_totals(db, site_id, start, end):
    """Used by search_overview: clicks, impressions, CTR and position for a range of days (site totals)."""
    return await db.fetchrow("""SELECT coalesce(sum(clicks), 0)::bigint AS clicks, coalesce(sum(impressions), 0)::bigint AS impressions,
                                       sum(clicks)::float / nullif(sum(impressions), 0) AS ctr,
                                       sum(position * impressions) / nullif(sum(impressions), 0) AS position, count(*)::int AS days
                                FROM search_site_days WHERE site_id = $1 AND day BETWEEN $2::date AND $3::date""", site_id, start, end)


async def list_search_site_days(db, site_id, start, end):
    """Used by search_overview: the site's totals day by day."""
    return await db.fetch("""SELECT day, clicks, impressions, ctr, position FROM search_site_days
                             WHERE site_id = $1 AND day BETWEEN $2::date AND $3::date ORDER BY day""", site_id, start, end)


async def list_search_dim(db, site_id, dim, limit):
    """Used by search_overview: totals per device, country or search type, this period next to the previous one."""
    return await db.fetch("""SELECT coalesce(c.key, p.key) AS key, coalesce(c.clicks, 0) AS clicks, coalesce(c.impressions, 0) AS impressions,
                                    c.ctr, c.position, p.clicks AS prev_clicks, p.impressions AS prev_impressions, p.position AS prev_position
                             FROM (SELECT * FROM search_dims WHERE site_id = $1 AND dim = $2 AND period = 'cur') c
                             FULL JOIN (SELECT * FROM search_dims WHERE site_id = $1 AND dim = $2 AND period = 'prev') p ON p.key = c.key
                             ORDER BY coalesce(c.clicks, 0) DESC, coalesce(c.impressions, 0) DESC, 1 LIMIT $3""", site_id, dim, limit)


async def search_brand_split(db, site_id, brand):
    """Used by search_overview: branded and other queries, this period and the previous one."""
    return await db.fetch(f"""SELECT period, coalesce({_BRANDED.format(col="key")}, false) AS branded,
                                     sum(clicks)::bigint AS clicks, sum(impressions)::bigint AS impressions, count(*)::int AS queries
                              FROM search_dims WHERE site_id = $1 AND dim = 'query' GROUP BY 1, 2""", site_id, brand)


async def list_search_movers(db, site_id, dim, rising, limit):
    """Used by search_overview: the queries or pages that gained (or lost) the most clicks against the previous period.
    Pages that differ only by a trailing slash, host case or #part count as one."""
    side = """SELECT CASE WHEN $2 = 'page' THEN qc_url_key(key) ELSE key END AS k, min(key) AS key, sum(clicks)::bigint AS clicks,
                     sum(position * impressions) / nullif(sum(impressions), 0) AS position
              FROM search_dims WHERE site_id = $1 AND dim = $2 AND period = '{p}' GROUP BY 1"""
    return await db.fetch(f"""SELECT coalesce(c.key, p.key) AS key, coalesce(c.clicks, 0) AS clicks, coalesce(p.clicks, 0) AS prev_clicks,
                                     coalesce(c.clicks, 0) - coalesce(p.clicks, 0) AS change, c.position, p.position AS prev_position
                              FROM ({side.format(p='cur')}) c FULL JOIN ({side.format(p='prev')}) p ON p.k = c.k
                              WHERE coalesce(c.clicks, 0) - coalesce(p.clicks, 0) {'>' if rising else '<'} 0
                              ORDER BY change {'DESC' if rising else 'ASC'}, 1 LIMIT $3""", site_id, dim, limit)


async def search_query_churn(db, site_id):
    """Used by search_overview: queries new this period and queries that got no impressions this period."""
    return await db.fetchrow("""SELECT count(*) FILTER (WHERE c.key IS NOT NULL AND p.key IS NULL) AS new,
                                       count(*) FILTER (WHERE c.key IS NULL) AS lost,
                                       count(*) FILTER (WHERE c.key IS NOT NULL) AS queries
                                FROM (SELECT key FROM search_dims WHERE site_id = $1 AND dim = 'query' AND period = 'cur') c
                                FULL JOIN (SELECT key FROM search_dims WHERE site_id = $1 AND dim = 'query' AND period = 'prev') p
                                ON p.key = c.key""", site_id)


async def search_position_bands(db, site_id):
    """Used by search_overview: how many queries rank in each band of average position, this period and the previous one."""
    return await db.fetch("""SELECT period, CASE WHEN position <= 3.5 THEN '1-3' WHEN position <= 10.5 THEN '4-10'
                                                 WHEN position <= 20.5 THEN '11-20' WHEN position <= 50.5 THEN '21-50' ELSE '51+' END AS band,
                                    count(*)::int AS queries, sum(clicks)::bigint AS clicks
                             FROM search_dims WHERE site_id = $1 AND dim = 'query' GROUP BY 1, 2""", site_id)


async def list_search_sitemaps(db, site_id):
    """Used by search_overview: the sitemaps submitted in Search Console."""
    return await db.fetch("""SELECT path, type, is_index, is_pending, last_submitted, last_downloaded, warnings, errors, submitted, indexed
                             FROM search_sitemaps WHERE site_id = $1 ORDER BY errors DESC NULLS LAST, warnings DESC NULLS LAST, path""",
                          site_id)
