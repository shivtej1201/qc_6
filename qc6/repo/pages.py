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


# ------------------------------------------------------------------ SEO-1a: per-page SEO status (qc6.seo_status)

async def get_pages_for_page_seo(db, run_id, url):
    """Used by seo_status.page_status: the page's answer in one check."""
    return await db.fetchrow("""SELECT url, http_status, final_url, crawlability, indexability_reason FROM pages
                                WHERE run_id = $1 AND url = $2""", run_id, url)


async def list_findings_for_page_seo(db, run_id, url):
    """Used by seo_status.page_status: the page's findings in one check, with their fix (rule, severity, texts)."""
    return await db.fetch("""SELECT fd.fix_id, fd.subject, fd.evidence, f.rule, f.subject AS fix_subject, f.severity,
                                    f.status, f.title, COALESCE(c.texts, f.texts) AS texts     -- that check's texts (035)
                             FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                             LEFT JOIN fix_counts c ON c.fix_id = f.id AND c.run_id = fd.run_id
                             WHERE fd.run_id = $1 AND fd.page_url = $2 ORDER BY fd.fix_id""", run_id, url)


async def list_fix_counts_capped_for_page_seo(db, run_id):
    """Used by seo_status: fixes of one check found on more pages than are listed one by one."""
    return await db.fetch("""SELECT f.rule, f.subject FROM fix_counts c JOIN fixes f ON f.id = c.fix_id
                             WHERE c.run_id = $1 AND c.examples_stored < c.pages_found""", run_id)


async def list_runs_for_page_seo(db, site_id, url):
    """Used by page_seo: the site's checks that have this page, newest first (the check picker)."""
    return await db.fetch("""SELECT r.id, r.kind, r.status, coalesce(r.finished_at, r.started_at, r.created_at) AS at,
                                    CASE jsonb_typeof(r.options->'spot') WHEN 'object' THEN true WHEN 'array' THEN true
                                         WHEN 'boolean' THEN (r.options->>'spot')::boolean
                                         WHEN 'string' THEN r.options->>'spot' <> '' ELSE false END AS spot
                             FROM runs r WHERE r.site_id = $1
                               AND r.status IN ('completed', 'cancelled', 'failed', 'paused')
                               AND EXISTS (SELECT 1 FROM pages p WHERE p.run_id = r.id AND p.url = $2)
                             ORDER BY r.id DESC LIMIT 20""", site_id, url)


# ------------------------------------------------------------------ SEO-1d: the SEO report of a check (qc6.seo_report)

async def list_pages_for_seo_report(db, run_id):
    """Used by seo_report.summary: every page of one check with its answer."""
    return await db.fetch("""SELECT url, http_status, crawlability, indexability_reason FROM pages
                             WHERE run_id = $1 ORDER BY url""", run_id)


async def list_findings_for_seo_report(db, run_id):
    """Used by seo_report.summary: every finding of one check (page, rule, severity)."""
    return await db.fetch("""SELECT fd.page_url, fd.subject, f.rule, f.subject AS fix_subject, f.severity
                             FROM findings fd JOIN fixes f ON f.id = fd.fix_id WHERE fd.run_id = $1""", run_id)


async def list_issues_for_seo_report(db, run_id, examples):
    """Used by seo_report.summary: each fix found in one check, with its pages (counted where a count was recorded) and
    a few example pages with their stored evidence detail."""
    return await db.fetch("""SELECT f.id AS fix_id, f.rule, f.subject, f.severity, COALESCE(max(c.title), f.title) AS title,
                                    COALESCE((array_agg(c.texts) FILTER (WHERE c.texts IS NOT NULL))[1], f.texts) AS texts,
                                    count(DISTINCT fd.page_url) AS pages, max(c.pages_counted) AS pages_counted,
                                    (array_agg(fd.page_url ORDER BY fd.page_url))[1:$2] AS example_pages,
                                    (array_agg(coalesce(fd.evidence->>'detail', fd.evidence->>'explanation', '')
                                               ORDER BY fd.page_url))[1:$2] AS example_details
                             FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                             LEFT JOIN fix_counts c ON c.fix_id = f.id AND c.run_id = fd.run_id
                             WHERE fd.run_id = $1 GROUP BY f.id""", run_id, examples)


async def fixes_digest_for_seo_report(db, site_id, run_id=None):
    """Used by seo_report.summary: a digest of the site's fix rows as the summary reads them. Fix rows are shared by a
    site's checks and a later check (or a remap) rewrites their rule, severity, title and texts, so a finished check's
    cached summary is keyed on this as well as on its crawl file. With run_id, also that check's own wording
    (fix_counts.title and .texts, migrations 033 and 035), which the summary prefers."""
    return await db.fetchval("""SELECT md5(coalesce((SELECT string_agg(concat_ws('|', f.id, f.rule, f.subject, f.severity, f.title,
                                                                         f.texts::text), ',' ORDER BY f.id)
                                                 FROM fixes f WHERE f.site_id = $1), '')
                                       || '#' || coalesce((SELECT string_agg(concat_ws('|', c.fix_id, c.title, c.texts::text),
                                                                             ',' ORDER BY c.fix_id)
                                                           FROM fix_counts c WHERE c.run_id = $2), ''))""",
                             site_id, run_id)


async def get_run_for_seo_report(db, run_id, workspace_id):
    """Used by the SEO report endpoints: one check of the member's workspace."""
    return await db.fetchrow("""SELECT r.id, r.site_id, r.kind, r.status, r.options, r.summary, r.created_at, r.started_at,
                                       r.finished_at FROM runs r JOIN sites s ON s.id = r.site_id
                                WHERE r.id = $1 AND s.workspace_id = $2""", run_id, workspace_id)


async def list_runs_for_seo_history(db, site_id, limit):
    """Used by seo_history: the site's finished page checks, newest first."""
    return await db.fetch("""SELECT r.id, r.site_id, r.kind, r.status, r.options, r.summary, r.created_at, r.started_at,
                                    r.finished_at FROM runs r
                             WHERE r.site_id = $1 AND r.status IN ('completed', 'failed', 'cancelled')
                               AND r.kind IN ('coverage', 'full') AND EXISTS (SELECT 1 FROM pages p WHERE p.run_id = r.id)
                             ORDER BY r.id DESC LIMIT $2""", site_id, limit)
