"""Database queries for the API: Problems (fixes), their findings and fix tools.

Every function takes a pool or connection (`db`) first, so it also runs inside a transaction."""


# The Problems screen's views, and the order problems are listed in (most severe first).
FIX_VIEWS = {"needs": "status IN ('open','in_progress')", "verify": "status = 'fixed_pending_check'",
             "verified": "status = 'verified'", "all": "true"}
SEV_ORDER = "CASE severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END"


async def list_fixes(db, site_id, view, q, limit, offset):
    """Problems of a site in one view (FIX_VIEWS), optionally matching text in the title or template name."""
    args = [site_id]
    where = f"f.site_id = $1 AND {FIX_VIEWS[view]}"
    if q:
        args.append(f"%{q.lower()}%")
        where += f" AND (lower(f.title) LIKE ${len(args)} OR lower(coalesce(t.name,'')) LIKE ${len(args)})"
    return await db.fetch(f"""SELECT f.*, t.name AS template_name, m.name AS owner_name FROM fixes f
        LEFT JOIN templates t ON t.id = f.template_id LEFT JOIN members m ON m.id = f.owner_id
        WHERE {where} ORDER BY f.regressed DESC, {SEV_ORDER}, f.pages_affected DESC, f.id LIMIT {int(limit)} OFFSET {int(offset)}""", *args)


async def count_fixes_by_view(db, site_id):
    """How many problems each view of FIX_VIEWS holds."""
    return await db.fetchrow(f"""SELECT {', '.join(f"COUNT(*) FILTER (WHERE {v}) AS {k}" for k, v in FIX_VIEWS.items())}
                                     FROM fixes WHERE site_id = $1""", site_id)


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
    return await db.fetch("""SELECT e.kind, e.detail, e.created_at, m.name AS actor FROM fix_events e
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
