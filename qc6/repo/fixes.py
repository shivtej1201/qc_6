"""Database queries for the API: Problems (fixes), their findings and fix tools.

Every function takes a pool or connection (`db`) first, so it also runs inside a transaction."""


# The Problems screen's views, and the order problems are listed in (most severe first).
FIX_VIEWS = {"needs": "status IN ('open','in_progress')", "verify": "status = 'fixed_pending_check'",
             "verified": "status = 'verified'", "all": "true"}
SEV_ORDER = "CASE severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END"


def _only_clause(only, args):
    """SEO element filter (qc6.seo_status.rules_of_category): only problems of these rules, or V5 problems imported in
    their generic PAGE_CHECK / LINK_CHECK form whose code maps to one of them. None: no filter."""
    if only is None:
        return ""
    rules, subjects = only
    args.extend([list(rules), list(subjects)])
    return (f" AND (f.rule = ANY(${len(args) - 1}::text[])"
            f" OR (f.rule IN ('PAGE_CHECK', 'LINK_CHECK') AND f.subject = ANY(${len(args)}::text[])))")


async def list_fixes(db, site_id, view, q, limit, offset, only=None, ids=None):
    """Problems of a site in one view (FIX_VIEWS), optionally matching text in the title or template name, optionally
    of one SEO element (only) and only these problems (ids: the SEO status filter)."""
    args = [site_id]
    where = f"f.site_id = $1 AND {FIX_VIEWS[view]}"
    if q:
        args.append(f"%{q.lower()}%")
        where += f" AND (lower(f.title) LIKE ${len(args)} OR lower(coalesce(t.name,'')) LIKE ${len(args)})"
    where += _only_clause(only, args)
    if ids is not None:
        args.append(list(ids))
        where += f" AND f.id = ANY(${len(args)}::bigint[])"
    page = f" LIMIT {int(limit)} OFFSET {int(offset)}"
    return await db.fetch(f"""SELECT f.*, t.name AS template_name, m.name AS owner_name FROM fixes f
        LEFT JOIN templates t ON t.id = f.template_id LEFT JOIN members m ON m.id = f.owner_id
        WHERE {where} ORDER BY f.regressed DESC, {SEV_ORDER}, f.pages_affected DESC, f.id{page}""", *args)


async def count_fixes_by_view(db, site_id, only=None):
    """How many problems each view of FIX_VIEWS holds (of one SEO element, when only is given)."""
    args = [site_id]
    extra = _only_clause(only, args)
    return await db.fetchrow(f"""SELECT {', '.join(f"COUNT(*) FILTER (WHERE {v}) AS {k}" for k, v in FIX_VIEWS.items())}
                                     FROM fixes f WHERE f.site_id = $1{extra}""", *args)


async def list_fixes_for_seo_status_counts(db, site_id, only=None):
    """Used by the Problems SEO status filter: id, rule, subject, severity and status of every problem of the site (of
    one SEO element, when only is given), to count each view after the status is derived."""
    args = [site_id]
    extra = _only_clause(only, args)
    return await db.fetch(f"SELECT f.id, f.rule, f.subject, f.severity, f.status FROM fixes f WHERE f.site_id = $1{extra}",
                          *args)


def fix_in_view(view, status):
    """Python twin of FIX_VIEWS (for counts after the SEO status filter)."""
    return {"needs": status in ("open", "in_progress"), "verify": status == "fixed_pending_check",
            "verified": status == "verified", "all": True}[view]


async def get_fixes_for_get_fix(db, fix_id, workspace_id):
    """Used by get_fix."""
    return await db.fetchrow("""SELECT f.*, t.name AS template_name, m.name AS owner_name FROM fixes f JOIN sites s ON s.id = f.site_id
        LEFT JOIN templates t ON t.id = f.template_id LEFT JOIN members m ON m.id = f.owner_id
        WHERE f.id = $1 AND s.workspace_id = $2""", fix_id, workspace_id)


async def list_findings_for_get_fix(db, fix_id, last_seen_run):
    """Used by get_fix."""
    return await db.fetch("SELECT DISTINCT page_url FROM findings WHERE fix_id = $1 AND run_id = $2 ORDER BY page_url LIMIT 50", fix_id, last_seen_run)


async def list_fix_screenshots(db, fix_id):
    """Used by get_fix."""
    return await db.fetch("""SELECT DISTINCT ON (fd.page_url) fd.page_url, fd.evidence->>'screenshot' AS screenshot
        FROM findings fd WHERE fd.fix_id = $1 AND fd.evidence ? 'screenshot' ORDER BY fd.page_url LIMIT 3""", fix_id)


async def list_fix_measurements(db, fix_id, run_id):
    """Used by get_fix: one example per (evidence type, metric) from the fix's findings in its latest check
    (qc6.evidence); empty when its findings carry no measurements."""
    return await db.fetch("""SELECT DISTINCT ON (m->>'type', m->>'metric') fd.page_url, m AS measurement
        FROM findings fd CROSS JOIN LATERAL jsonb_array_elements(
             CASE WHEN jsonb_typeof(fd.evidence->'measurements') = 'array' THEN fd.evidence->'measurements' ELSE '[]'::jsonb END) m
        WHERE fd.fix_id = $1 AND fd.run_id = $2 ORDER BY m->>'type', m->>'metric', fd.page_url LIMIT 12""", fix_id, run_id)


async def list_visits_for_get_fix(db, template_id):
    """Used by get_fix."""
    return await db.fetch("""SELECT page_url, screenshot FROM visits WHERE template_id = $1 AND status = 'ok'
                                    AND screenshot IS NOT NULL ORDER BY id DESC LIMIT 3""", template_id)


async def list_fix_events_for_get_fix(db, fix_id):
    """Used by get_fix."""
    return await db.fetch("""SELECT e.kind, e.detail, e.created_at, e.run_id, m.name AS actor FROM fix_events e
        LEFT JOIN members m ON m.id = e.actor_id WHERE e.fix_id = $1 ORDER BY e.id DESC LIMIT 50""", fix_id)


async def value_fixes_for_patch_fix(db, fix_id, workspace_id):
    """Used by patch_fix."""
    return await db.fetchval("SELECT 1 FROM fixes f JOIN sites s ON s.id = f.site_id WHERE f.id = $1 AND s.workspace_id = $2", fix_id, workspace_id)


async def get_fixes_for_create_ticket(db, fix_id, workspace_id):
    """Used by create_ticket."""
    return await db.fetchrow("SELECT f.* FROM fixes f JOIN sites s ON s.id = f.site_id WHERE f.id = $1 AND s.workspace_id = $2", fix_id, workspace_id)


async def update_fixes_for_create_ticket(db, fix_id):
    """Used by create_ticket."""
    return await db.fetchval("UPDATE fixes SET ticket_key = 'creating' WHERE id = $1 AND ticket_key IS NULL "
                                  "AND ticket_url IS NULL AND status <> 'superseded' RETURNING id", fix_id)


async def get_sites_for_create_ticket(db, site_id):
    """Used by create_ticket."""
    return await db.fetchrow("SELECT * FROM sites WHERE id = $1", site_id)


async def list_findings_for_create_ticket(db, fix_id, last_seen_run):
    """Used by create_ticket."""
    return await db.fetch("SELECT DISTINCT page_url FROM findings WHERE fix_id = $1 AND run_id = $2 LIMIT 10", fix_id, last_seen_run)


async def clear_pending_ticket_key(db, fix_id):
    """Used by create_ticket."""
    return await db.execute("UPDATE fixes SET ticket_key = NULL WHERE id = $1 AND ticket_key = 'creating'", fix_id)


async def set_ticket_key(db, fix_id, key):
    """Used by create_ticket."""
    return await db.execute("UPDATE fixes SET ticket_key = $2 WHERE id = $1", fix_id, key)


async def value_runs_for_report(db, site_id):
    """Used by report."""
    return await db.fetchval("SELECT EXISTS (SELECT 1 FROM runs WHERE site_id = $1 AND status = 'completed')", site_id)


async def value_runs_for_facts_query(db, run_id, workspace_id):
    """Used by facts_query."""
    return await db.fetchval("SELECT 1 FROM runs r JOIN sites s ON s.id = r.site_id WHERE r.id = $1 AND s.workspace_id = $2", run_id, workspace_id)


# ------------------------------------------------------------------ SEO-1a: a problem's SEO status (qc6.seo_status)

async def get_latest_check_for_seo_status(db, site_id):
    """Used by seo_status.fix_states: the site's latest finished whole-site check that crawled pages (a spot check of
    a few pages doesn't speak for the site's problems)."""
    return await db.fetchval("""SELECT r.id FROM runs r WHERE r.site_id = $1 AND r.status = 'completed'
                                  AND r.kind IN ('coverage', 'full') AND EXISTS (SELECT 1 FROM pages p WHERE p.run_id = r.id)
                                  AND CASE jsonb_typeof(r.options->'spot') WHEN 'object' THEN false WHEN 'array' THEN false
                                           WHEN 'boolean' THEN NOT (r.options->>'spot')::boolean
                                           WHEN 'string' THEN r.options->>'spot' = '' ELSE true END
                                ORDER BY r.id DESC LIMIT 1""", site_id)


async def list_fixes_found_in_check(db, run_id, fix_ids):
    """Used by seo_status.fix_states: which of these fixes the check found."""
    return await db.fetch("""SELECT DISTINCT fix_id FROM findings WHERE run_id = $1 AND fix_id = ANY($2::bigint[])""",
                          run_id, fix_ids)


async def list_fix_last_pages(db, run_id, fix_ids):
    """Used by seo_status.fix_states: for each fix, the pages it was last found on (in its latest check up to this one)
    and whether that check listed every page (fix_counts)."""
    return await db.fetch("""WITH last AS (SELECT fix_id, max(run_id) AS r FROM findings
                                           WHERE fix_id = ANY($2::bigint[]) AND run_id <= $1 GROUP BY fix_id)
                             SELECT l.fix_id, l.r AS run_id, array_agg(DISTINCT fd.page_url) AS pages,
                                    coalesce(bool_or(c.examples_stored < c.pages_found), false) AS capped
                             FROM last l JOIN findings fd ON fd.fix_id = l.fix_id AND fd.run_id = l.r
                             LEFT JOIN fix_counts c ON c.fix_id = l.fix_id AND c.run_id = l.r
                             GROUP BY l.fix_id, l.r""", run_id, fix_ids)


async def list_check_pages_for_seo_status(db, run_id, urls):
    """Used by seo_status.fix_states: these pages' answers in one check (pages it didn't have are absent)."""
    return await db.fetch("""SELECT url, http_status, crawlability, indexability_reason FROM pages
                             WHERE run_id = $1 AND url = ANY($2::text[])""", run_id, urls)


async def list_pages_with_rules_in_check(db, run_id, rules, codes=()):
    """Used by seo_status.fix_states: pages of one check with a finding of these rules, or of these V5 codes in their
    generic PAGE_CHECK / LINK_CHECK form (e.g. links it couldn't verify)."""
    return await db.fetch("""SELECT DISTINCT fd.page_url FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                             WHERE fd.run_id = $1 AND (f.rule = ANY($2::text[])
                                   OR (f.rule IN ('PAGE_CHECK', 'LINK_CHECK') AND f.subject = ANY($3::text[])))""",
                          run_id, list(rules), list(codes))
