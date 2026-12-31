"""Database queries for the API: Log files, links, structure, backlinks and the other analysis screens.

Every function takes a pool or connection (`db`) first, so it also runs inside a transaction."""
from qc6.inventory import OPEN


async def get_log_analyses_for_log_analysis(db, aid, site_id):
    """Used by _log_analysis."""
    return await db.fetchrow("SELECT * FROM log_analyses WHERE id = $1 AND site_id = $2", aid, site_id)


async def insert_log_analyses_for_upload_logs(db, site_id, rid, file_names, summary, member_id):
    """Used by upload_logs."""
    return await db.fetchval("""INSERT INTO log_analyses (site_id, run_id, file_names, summary, created_by)
                                         VALUES ($1,$2,$3,$4,$5) RETURNING id""", site_id, rid, file_names, summary, member_id)


async def insert_log_urls_for_upload_logs(db, aid, urls, bots, hits, last_at, statuses, last_status):
    """Used by upload_logs."""
    return await db.execute("""INSERT INTO log_urls (analysis_id, url, bot, hits, last_at, statuses, last_status)
                                      SELECT $1, x.u, x.b, x.h, x.t, x.s::jsonb, x.l
                                      FROM unnest($2::text[], $3::text[], $4::int[], $5::timestamptz[], $6::text[], $7::int[])
                                           AS x(u, b, h, t, s, l)""", aid, urls, bots, hits, last_at, statuses, last_status)


async def list_log_analyses_for_list_logs(db, site_id):
    """Used by list_logs."""
    return await db.fetch("""SELECT id, run_id, file_names, summary, created_at FROM log_analyses WHERE site_id = $1
                               ORDER BY id DESC LIMIT 50""", site_id)


async def get_log_urls_for_log_summary(db, aid, rid, bots):
    """Used by log_summary."""
    return await db.fetchrow("""
            WITH lu AS (SELECT url, sum(hits) AS hits FROM log_urls WHERE analysis_id = $1 GROUP BY url),
                 g AS (SELECT DISTINCT url FROM log_urls WHERE analysis_id = $1 AND bot = ANY($3::text[])),
                 pg AS (SELECT url, coalesce(final_url, url) AS f FROM pages WHERE run_id = $2)
            SELECT (SELECT count(*) FROM lu WHERE NOT EXISTS (SELECT 1 FROM pg WHERE pg.url = lu.url OR pg.f = lu.url)) AS not_in_check,
                   (SELECT count(*) FROM pages p WHERE p.run_id = $2 AND p.http_status BETWEEN 200 AND 299
                      AND NOT EXISTS (SELECT 1 FROM g WHERE g.url = p.url OR g.url = p.final_url)) AS not_crawled,
                   (SELECT count(*) FROM pages p WHERE p.run_id = $2 AND p.http_status BETWEEN 200 AND 299) AS check_pages""", aid, rid, bots)


async def count_log_urls_for_log_summary(db, aid):
    """Used by log_summary."""
    return await db.fetchval("SELECT count(DISTINCT url) FROM log_urls WHERE analysis_id = $1 AND last_status >= 400", aid)


async def count_redirected_log_urls(db, aid):
    """Used by log_summary."""
    return await db.fetchval("SELECT count(DISTINCT url) FROM log_urls WHERE analysis_id = $1 AND last_status BETWEEN 300 AND 399", aid)


async def list_pages_for_log_rows(db, rid, aid, search_bots, limit, offset):
    """Used by _log_rows."""
    return await db.fetch("""SELECT p.url, p.http_status AS check_status, NULL::text AS bot, 0 AS hits, NULL::timestamptz AS last_at,
                                          NULL::int AS last_status
                                   FROM pages p WHERE p.run_id = $1 AND p.http_status BETWEEN 200 AND 299
                                     AND NOT EXISTS (SELECT 1 FROM log_urls l WHERE l.analysis_id = $2 AND l.bot = ANY($3::text[])
                                                     AND (l.url = p.url OR l.url = p.final_url))
                                   ORDER BY p.url LIMIT $4 OFFSET $5""", rid, aid, search_bots, limit, offset)


async def count_pages_for_log_rows(db, rid, aid, search_bots):
    """Used by _log_rows."""
    return await db.fetchval("""SELECT count(*) FROM pages p WHERE p.run_id = $1 AND p.http_status BETWEEN 200 AND 299
                                         AND NOT EXISTS (SELECT 1 FROM log_urls l WHERE l.analysis_id = $2 AND l.bot = ANY($3::text[])
                                                         AND (l.url = p.url OR l.url = p.final_url))""", rid, aid, search_bots)


# Log file views: which logged addresses each view shows (l = log_urls, p = the matching page of the check).
LOG_WHERE = {"all": "TRUE", "not_in_check": "p.url IS NULL", "errors": "l.last_status >= 400",
             "redirects": "l.last_status BETWEEN 300 AND 399"}


def _log_from(view):
    return f"""FROM log_urls l LEFT JOIN LATERAL (SELECT url, http_status FROM pages WHERE run_id = $2 AND (url = l.url OR final_url = l.url)
                                              LIMIT 1) p ON TRUE
            WHERE l.analysis_id = $1 AND ($3::text IS NULL OR l.bot = $3) AND {LOG_WHERE.get(view, "TRUE")}"""


async def list_log_urls(db, aid, rid, bot, view, limit, offset):
    """Logged addresses in one view, most requested first."""
    return await db.fetch(f"""SELECT l.url, l.bot, l.hits, l.last_at, l.last_status, l.statuses, p.http_status AS check_status {_log_from(view)}
                                ORDER BY l.hits DESC, l.url LIMIT $4 OFFSET $5""", aid, rid, bot, limit, offset)


async def count_log_urls(db, aid, rid, bot, view):
    """How many logged addresses one view holds."""
    return await db.fetchval(f"SELECT count(*) {_log_from(view)}", aid, rid, bot)


async def delete_log_analyses_for_delete_log(db, aid):
    """Used by delete_log."""
    return await db.execute("DELETE FROM log_analyses WHERE id = $1", aid)


async def list_pages_for_get_backlinks(db, rid, pages):
    """Used by get_backlinks."""
    return await db.fetch("""SELECT url FROM pages WHERE run_id = $1 AND http_status BETWEEN 200 AND 299
                                                   ORDER BY (facts->>'depth')::int = 0 DESC NULLS LAST,
                                                            (facts->>'authority')::float DESC NULLS LAST, url LIMIT $2""", rid, pages)


async def update_pages_for_get_backlinks(db, rid, urls, values):
    """Used by get_backlinks."""
    return await db.execute("""UPDATE pages p SET facts = p.facts || jsonb_build_object('backlinks', x.v::jsonb)
                          FROM unnest($2::text[], $3::text[]) AS x(url, v) WHERE p.run_id = $1 AND p.url = x.url""", rid, urls, values)


async def list_pages_for_segments_summary(db, rid, site_id):
    """Used by segments_summary."""
    return await db.fetch(f"""
        WITH fc AS (SELECT fd.page_url, count(DISTINCT fd.fix_id) AS n FROM findings fd JOIN fixes x ON x.id = fd.fix_id
                    WHERE fd.run_id = $1 AND x.site_id = $2 AND x.status IN {OPEN} GROUP BY fd.page_url)
        SELECT coalesce(p.facts->>'segment', '') AS segment, count(*) AS pages,
               count(*) FILTER (WHERE p.http_status BETWEEN 200 AND 299) AS ok,
               count(*) FILTER (WHERE p.http_status BETWEEN 300 AND 399) AS redirects,
               count(*) FILTER (WHERE p.http_status >= 400 OR p.http_status IS NULL) AS errors,
               count(*) FILTER (WHERE (p.facts->>'noindex') IN ('1', 'true')) AS noindex,
               count(*) FILTER (WHERE coalesce(fc.n, 0) > 0) AS pages_with_problems, coalesce(sum(fc.n), 0) AS problems
        FROM pages p LEFT JOIN fc ON fc.page_url = p.url WHERE p.run_id = $1 GROUP BY 1""", rid, site_id)


# Site structure: pages with open problems (fc) and the counts kept per folder and per click depth (agg).
_STRUCT_FC = f"""WITH fc AS (SELECT DISTINCT fd.page_url FROM findings fd JOIN fixes x ON x.id = fd.fix_id
                         WHERE fd.run_id = $1 AND x.site_id = $2 AND x.status IN {OPEN})"""
_STRUCT_AGG = """count(*) AS pages, count(*) FILTER (WHERE p.http_status BETWEEN 200 AND 299) AS ok,
             count(*) FILTER (WHERE p.http_status BETWEEN 300 AND 399) AS redirects,
             count(*) FILTER (WHERE p.http_status >= 400 OR p.http_status IS NULL) AS errors,
             count(fc.page_url) AS with_problems"""


async def list_folder_counts_for_site_structure(db, rid, site_id):
    """Used by site_structure."""
    fc, agg = _STRUCT_FC, _STRUCT_AGG
    return await db.fetch(f"""{fc}
        SELECT split_part(split_part(p.path, '?', 1), '/', 2) AS a, split_part(split_part(p.path, '?', 1), '/', 3) AS b,
               split_part(split_part(p.path, '?', 1), '/', 4) AS c,
               coalesce(array_length(string_to_array(trim(both '/' from split_part(p.path, '?', 1)), '/'), 1), 0) AS nseg,
               right(split_part(p.path, '?', 1), 1) = '/' AS slash, {agg}
        FROM pages p LEFT JOIN fc ON fc.page_url = p.url WHERE p.run_id = $1 GROUP BY 1, 2, 3, 4, 5""", rid, site_id)


async def list_depth_counts_for_site_structure(db, rid, site_id):
    """Used by site_structure."""
    fc, agg = _STRUCT_FC, _STRUCT_AGG
    return await db.fetch(f"""{fc}
        SELECT (p.facts->>'depth')::int AS depth, {agg}
        FROM pages p LEFT JOIN fc ON fc.page_url = p.url WHERE p.run_id = $1 GROUP BY 1 ORDER BY 1 NULLS LAST""", rid, site_id)


async def value_runs_for_site_structure(db, rid):
    """Used by site_structure."""
    return await db.fetchval("SELECT summary FROM runs WHERE id = $1", rid)


async def list_pages_for_crawl_graph(db, rid, site_id):
    """Used by crawl_graph."""
    return await db.fetch(f"""
        WITH fc AS (SELECT fd.page_url, count(DISTINCT fd.fix_id) AS n FROM findings fd JOIN fixes x ON x.id = fd.fix_id
                    WHERE fd.run_id = $1 AND x.site_id = $2 AND x.status IN {OPEN} GROUP BY fd.page_url)
        SELECT p.url, p.path, p.final_url, p.http_status, t.name AS template, (p.facts->>'depth')::int AS depth,
               (p.facts->>'authority')::float AS authority, (p.facts->>'inlinks')::int AS inlinks, coalesce(fc.n, 0) AS problems,
               p.facts->>'topic' AS topic
        FROM pages p LEFT JOIN templates t ON t.id = p.template_id LEFT JOIN fc ON fc.page_url = p.url
        WHERE p.run_id = $1""", rid, site_id)


async def list_top_pages_for_crawl_graph(db, rid, site_id, limit):
    """Used by crawl_graph: the `limit` pages it shows, in the order list_pages_for_crawl_graph's rows used to be sorted
    in Python - home page first (depth 0), then authority, internal links in (missing counts as 0), depth (missing
    last), and the address in code-point order (COLLATE "C": UTF-8 byte order is code-point order). Open problems are
    counted for those pages only."""
    return await db.fetch(f"""
        WITH top AS (
            SELECT p.url, p.path, p.final_url, p.http_status, p.template_id, (p.facts->>'depth')::int AS depth,
                   (p.facts->>'authority')::float AS authority, (p.facts->>'inlinks')::int AS inlinks, p.facts->>'topic' AS topic
              FROM pages p WHERE p.run_id = $1
             ORDER BY ((p.facts->>'depth')::int IS DISTINCT FROM 0), coalesce((p.facts->>'authority')::float, 0) DESC,
                      coalesce((p.facts->>'inlinks')::int, 0) DESC, coalesce((p.facts->>'depth')::int, 99), p.url COLLATE "C"
             LIMIT $3)
        SELECT top.url, top.path, top.final_url, top.http_status, t.name AS template, top.depth, top.authority, top.inlinks,
               (SELECT count(DISTINCT fd.fix_id) FROM findings fd JOIN fixes x ON x.id = fd.fix_id
                 WHERE fd.run_id = $1 AND fd.page_url = top.url AND x.site_id = $2 AND x.status IN {OPEN}) AS problems,
               top.topic
          FROM top LEFT JOIN templates t ON t.id = top.template_id
         ORDER BY (top.depth IS DISTINCT FROM 0), coalesce(top.authority, 0) DESC, coalesce(top.inlinks, 0) DESC,
                  coalesce(top.depth, 99), top.url COLLATE "C"
        """, rid, site_id, limit)


async def count_pages_for_crawl_graph(db, rid):
    """Used by crawl_graph."""
    return await db.fetchval("SELECT count(*) FROM pages WHERE run_id = $1", rid)


async def redirects_for_crawl_graph(db, rid):
    """Used by crawl_graph: pages that landed somewhere else. A page whose final address is itself adds nothing to
    linkgraph.load_edges' redirect lookup (that address was already looked up), so only real redirects are read."""
    rows = await db.fetch("SELECT url, final_url FROM pages WHERE run_id = $1 AND final_url IS NOT NULL AND final_url <> '' "
                          "AND final_url <> url", rid)
    return {r["url"]: r["final_url"] for r in rows}


async def list_pages_for_generate_sitemap(db, rid):
    """Used by generate_sitemap."""
    return await db.fetch("""SELECT url, http_status, final_url, coalesce(facts->>'noindex', '0') IN ('1', 'true') AS noindex,
                                      facts->>'canonical_url' AS canonical_url FROM pages WHERE run_id = $1""", rid)


async def value_runs_for_generate_sitemap(db, rid):
    """Used by generate_sitemap."""
    return await db.fetchval("SELECT coalesce(finished_at, started_at) FROM runs WHERE id = $1", rid)


def run_read_parquet_for_generate_sitemap(db, *, path):
    """Used by generate_sitemap."""
    return db.execute(f"""SELECT source_page_url, list(DISTINCT url) FROM read_parquet('{path.replace("'", "''")}')
                                           WHERE http_status = 200 AND url IS NOT NULL GROUP BY 1""")


async def get_pages_for_inspect_page(db, site_id, url, run_id):
    """Used by inspect_page."""
    return await db.fetchrow("""SELECT p.run_id, p.http_status, p.final_url FROM pages p JOIN runs r ON r.id = p.run_id
                                 WHERE r.site_id = $1 AND p.url = $2 AND ($3::bigint IS NULL OR p.run_id = $3)
                                 ORDER BY p.run_id DESC LIMIT 1""", site_id, url, run_id)


async def value_runs_for_run_html(db, run_id, workspace_id):
    """Used by run_html."""
    return await db.fetchval("SELECT 1 FROM runs r JOIN sites s ON s.id = r.site_id WHERE r.id = $1 AND s.workspace_id = $2", run_id, workspace_id)


async def get_runs_for_run_site(db, run_id, workspace_id):
    """Used by _run_site."""
    return await db.fetchrow("SELECT s.* FROM runs r JOIN sites s ON s.id = r.site_id WHERE r.id = $1 AND s.workspace_id = $2", run_id, workspace_id)


async def value_runs_for_build_run_report(db, run_id):
    """Used by build_run_report."""
    return await db.fetchval("SELECT status FROM runs WHERE id = $1", run_id)


async def get_reports_for_download_report(db, report_id, workspace_id):
    """Used by download_report."""
    return await db.fetchrow("SELECT rp.* FROM reports rp JOIN sites s ON s.id = rp.site_id WHERE rp.id = $1 AND s.workspace_id = $2", report_id, workspace_id)


async def update_reports_for_download_report(db, report_id):
    """Used by download_report."""
    return await db.execute("UPDATE reports SET downloads = downloads + 1, last_download_at = now() WHERE id = $1", report_id)


async def get_runs_for_run_queue(db, run_id):
    """Used by run_queue."""
    return await db.fetchrow("SELECT status, started_at, finished_at FROM runs WHERE id = $1", run_id)


async def value_url_lists_for_run_queue(db, run_id):
    """Used by run_queue."""
    return await db.fetchval("SELECT id FROM url_lists WHERE run_id = $1 ORDER BY id DESC LIMIT 1", run_id)


async def list_list_urls_for_run_queue(db, lid, urls):
    """Used by run_queue."""
    return await db.fetch("SELECT url, sources FROM list_urls WHERE list_id = $1 AND url = ANY($2::text[])", lid, urls)


async def list_pages_for_non_domain_report(db, run_id):
    """Used by non_domain_report."""
    return await db.fetch("SELECT p.url, t.name FROM pages p JOIN templates t ON t.id = p.template_id WHERE p.run_id = $1", run_id)


async def get_runs_for_run_package(db, run_id, workspace_id):
    """Used by run_package."""
    return await db.fetchrow("SELECT r.id, r.summary, s.primary_host FROM runs r JOIN sites s ON s.id = r.site_id "
                            "WHERE r.id = $1 AND s.workspace_id = $2", run_id, workspace_id)


async def value_reports_for_run_package(db, run_id):
    """Used by run_package."""
    return await db.fetchval("SELECT id FROM reports WHERE run_id = $1 AND kind = 'package' AND status = 'ready' "
                                  "ORDER BY id DESC LIMIT 1", run_id)


async def count_runs_for_compare_pair(db, site_id, run_ids):
    """Used by _compare_pair."""
    return await db.fetchval("SELECT count(*) FROM runs WHERE site_id = $1 AND id = ANY($2::bigint[]) AND status = 'completed'", site_id, run_ids)


async def list_opportunity_reviews_for_opportunities(db, site_id):
    """Used by opportunities."""
    return await db.fetch("""SELECT DISTINCT ON (o.url) o.url, o.status, o.note, o.created_at, m.name AS by FROM opportunity_reviews o
           LEFT JOIN members m ON m.id = o.member_id WHERE o.site_id = $1 ORDER BY o.url, o.id DESC""", site_id)


async def insert_opportunity_reviews_for_review_opportunity(db, site_id, url, status, note, score, id):
    """Used by review_opportunity."""
    return await db.fetchval("INSERT INTO opportunity_reviews (site_id, url, status, note, score, member_id) "
                              "VALUES ($1,$2,$3,$4,$5,$6) RETURNING id", site_id, url, status, note, score, id)


async def list_reports_for_run_reports(db, run_id):
    """Used by run_reports."""
    return await db.fetch("SELECT * FROM reports WHERE run_id = $1 AND status != 'deleted' ORDER BY id DESC", run_id)


async def value_reports_for_run_report_zip(db, run_id):
    """Used by run_report_zip."""
    return await db.fetchval("SELECT id FROM reports WHERE run_id = $1 AND kind = 'package' AND status = 'ready' "
                                            "ORDER BY id DESC LIMIT 1", run_id)


async def list_runs_for_site_reports(db, site_id):
    """Used by site_reports: the site's checks (newest first) with what their reports need."""
    return await db.fetch("""SELECT r.id, r.kind, r.status, r.created_at, r.started_at, r.finished_at,
                                    (r.summary->>'pages')::int AS pages, (r.summary->>'score')::float AS score,
                                    r.options->'spot'->>'label' AS spot, r.options ? 'spot' AS is_spot,
                                    EXISTS (SELECT 1 FROM pages p WHERE p.run_id = r.id) AS has_pages,
                                    EXISTS (SELECT 1 FROM wi_observations o WHERE o.run_id = r.id) AS has_components
                             FROM runs r WHERE r.site_id = $1 ORDER BY r.id DESC LIMIT 50""", site_id)


async def list_reports_for_site_reports(db, site_id, run_ids):
    """Used by site_reports: the stored report packages of those checks (newest first), without deleted ones."""
    return await db.fetch("""SELECT id, run_id, file_name, status, size_bytes, files, error, downloads, created_at, finished_at
                             FROM reports WHERE site_id = $1 AND run_id = ANY($2::bigint[]) AND kind = 'package'
                               AND status NOT IN ('deleted', 'replaced') ORDER BY id DESC""", site_id, run_ids)


async def list_opportunity_reviews_for_opportunity_history(db, site_id, url):
    """Used by opportunity_history."""
    return await db.fetch("""SELECT o.status, o.note, o.score, o.created_at, m.name AS by FROM opportunity_reviews o
           LEFT JOIN members m ON m.id = o.member_id WHERE o.site_id = $1 AND o.url = $2 ORDER BY o.id DESC LIMIT 100""", site_id, url)
