"""Database queries for the API: Templates, pages and visits.

Every function takes a pool or connection (`db`) first, so it also runs inside a transaction."""


async def list_templates_for_templates_(db, site_id):
    """Used by templates_."""
    return await db.fetch("""SELECT t.id, t.name, t.path_pattern, t.page_count,
        (SELECT COUNT(*) FROM visits v WHERE v.template_id = t.id) AS visits,
        (SELECT COUNT(*) FROM fixes f WHERE f.template_id = t.id AND f.status IN ('open','in_progress')) AS open_fixes
        FROM templates t WHERE t.site_id = $1 AND t.id IN (SELECT DISTINCT template_id FROM pages p JOIN runs r ON r.id = p.run_id
        WHERE r.site_id = $1 AND r.id = (SELECT MAX(id) FROM runs WHERE site_id = $1 AND status = 'completed' AND kind IN ('coverage','full') AND NOT (options ? 'spot')))
        ORDER BY t.page_count DESC""", site_id)


async def get_pages_for_page(db, site_id, url):
    """Used by page."""
    return await db.fetchrow("""SELECT p.*, t.name AS template_name FROM pages p JOIN runs r ON r.id = p.run_id
        LEFT JOIN templates t ON t.id = p.template_id WHERE r.site_id = $1 AND p.url = $2 ORDER BY p.id DESC LIMIT 1""", site_id, url)


async def get_visits_for_page(db, site_id, url):
    """Used by page."""
    return await db.fetchrow("""SELECT v.* FROM visits v JOIN runs r ON r.id = v.run_id WHERE r.site_id = $1 AND v.page_url = $2
        ORDER BY v.id DESC LIMIT 1""", site_id, url)


async def list_findings_for_page(db, site_id, url):
    """Used by page."""
    return await db.fetch("""SELECT f.id, f.title, f.severity, f.status, count(DISTINCT fd.run_id) AS checks,
                                       min(coalesce(r.finished_at, r.started_at)) AS first_seen, max(coalesce(r.finished_at, r.started_at)) AS last_seen
        FROM findings fd JOIN fixes f ON f.id = fd.fix_id JOIN runs r ON r.id = fd.run_id AND r.status = 'completed'
        WHERE f.site_id = $1 AND fd.page_url = $2 AND f.status NOT IN ('verified','superseded')
        GROUP BY f.id ORDER BY CASE f.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END""", site_id, url)


async def value_runs_for_pages(db, site_id):
    """Used by pages."""
    return await db.fetchval("SELECT MAX(id) FROM runs WHERE site_id = $1 AND status = 'completed' AND kind IN ('coverage','full') AND NOT (options ? 'spot')", site_id)


async def list_pages_for_pages(db, rid, q, limit):
    """Used by pages."""
    return await db.fetch("""SELECT p.url, p.http_status, p.title, t.name AS template_name FROM pages p LEFT JOIN templates t
        ON t.id = p.template_id WHERE p.run_id = $1 AND ($2 = '' OR p.url ILIKE '%' || $2 || '%' OR p.title ILIKE '%' || $2 || '%')
        ORDER BY p.url LIMIT $3""", rid, q, limit)


async def get_runs_for_run_ops_ticket(db, run_id, workspace_id):
    """Used by run_ops_ticket."""
    return await db.fetchrow("SELECT r.id, r.status, r.started_at, r.finished_at, r.site_id FROM runs r JOIN sites s ON s.id = r.site_id "
                              "WHERE r.id = $1 AND s.workspace_id = $2", run_id, workspace_id)


async def get_sites_for_run_ops_ticket(db, site_id):
    """Used by run_ops_ticket."""
    return await db.fetchrow("SELECT primary_host, settings FROM sites WHERE id = $1", site_id)


async def value_url_lists_for_run_ops_ticket(db, run_id):
    """Used by run_ops_ticket."""
    return await db.fetchval("SELECT label FROM url_lists WHERE run_id = $1 ORDER BY id DESC LIMIT 1", run_id)


async def value_runs_for_run_anchors(db, run_id, workspace_id):
    """Used by run_anchors."""
    return await db.fetchval("SELECT 1 FROM runs r JOIN sites s ON s.id = r.site_id WHERE r.id = $1 AND s.workspace_id = $2", run_id, workspace_id)


async def value_runs_for_extract_results(db, run, site_id):
    """Used by extract_results."""
    return await db.fetchval("SELECT 1 FROM runs WHERE id = $1 AND site_id = $2", run, site_id)


async def value_visits_for_custom_js_rows(db, id):
    """Used by _custom_js_rows."""
    return await db.fetchval("""SELECT max(x) FROM (
                                          SELECT max(v.run_id) AS x FROM visits v JOIN runs r ON r.id = v.run_id
                                          WHERE r.site_id = $1 AND v.render_diff ? 'custom_js'
                                          UNION ALL
                                          SELECT max(p.run_id) FROM pages p JOIN runs r ON r.id = p.run_id
                                          WHERE r.site_id = $1 AND p.facts ? 'custom_js') t""", id)


async def list_visits_for_custom_js_rows(db, rid):
    """Used by _custom_js_rows."""
    return await db.fetch("""SELECT page_url, device, render_diff->'custom_js' AS js FROM visits
           WHERE run_id = $1 AND render_diff ? 'custom_js'
           UNION ALL
           SELECT url, 'every page', facts->'custom_js' FROM pages WHERE run_id = $1 AND facts ? 'custom_js'
           ORDER BY 1, 2""", rid)


async def value_runs_for_save_crawl_file(db, run_id, site_id):
    """Used by save_crawl_file."""
    return await db.fetchval("SELECT status FROM runs WHERE id = $1 AND site_id = $2", run_id, site_id)
