"""Database queries for the API: The Today dashboard.

Every function takes a pool or connection (`db`) first, so it also runs inside a transaction."""


async def get_runs_for_today(db, site_id):
    """Used by today."""
    return await db.fetchrow("SELECT * FROM runs WHERE site_id = $1 ORDER BY id DESC LIMIT 1", site_id)


async def get_last_completed_run(db, site_id):
    """Used by today."""
    return await db.fetchrow("SELECT * FROM runs WHERE site_id = $1 AND status = 'completed' AND NOT (options ? 'spot') ORDER BY id DESC LIMIT 1", site_id)


async def list_fixes_for_today(db, site_id):
    """Used by today."""
    return await db.fetch("SELECT * FROM fixes WHERE site_id = $1 AND regressed AND status = 'open' ORDER BY pages_affected DESC LIMIT 3", site_id)


async def list_journeys_for_today(db, site_id):
    """Used by today."""
    return await db.fetch("""SELECT j.name, jr.failure_text, jr.id FROM journeys j JOIN LATERAL (
                                   SELECT * FROM journey_runs WHERE journey_id = j.id ORDER BY id DESC LIMIT 1) jr ON true
                                 WHERE j.site_id = $1 AND jr.status != 'passed'""", site_id)


async def get_host_budget_for_today(db, primary_host):
    """Used by today."""
    return await db.fetchrow("SELECT paused_until, pause_reason FROM host_budget WHERE host = $1 AND paused_until > now()", primary_host)


async def list_unassigned_open_fixes(db, site_id):
    """Used by today."""
    return await db.fetch("""SELECT * FROM fixes WHERE site_id = $1 AND status = 'open' AND owner_id IS NULL AND NOT regressed
                                 AND rule != 'JOURNEY_FAILED'
                                 AND severity IN ('critical','high') ORDER BY CASE severity WHEN 'critical' THEN 0 ELSE 1 END,
                                 pages_affected DESC LIMIT 3""", site_id)


async def list_score_snapshots_for_today(db, site_id):
    """Used by today."""
    return await db.fetch("SELECT score, created_at FROM score_snapshots WHERE site_id = $1 ORDER BY id DESC LIMIT 30", site_id)


async def get_fixes_for_today(db, site_id):
    """Used by today."""
    return await db.fetchrow("""SELECT COUNT(*) FILTER (WHERE status IN ('open','in_progress')) AS open,
                                           COUNT(*) FILTER (WHERE status = 'fixed_pending_check') AS waiting,
                                           COUNT(*) FILTER (WHERE status = 'verified') AS verified FROM fixes WHERE site_id = $1""", site_id)


async def count_open_fixes_by_severity(db, site_id):
    """Used by today."""
    return await db.fetch("SELECT severity, count(*) AS n FROM fixes WHERE site_id = $1 AND status IN ('open','in_progress') GROUP BY severity", site_id)


async def get_journeys_for_today(db, site_id):
    """Used by today."""
    return await db.fetchrow("""SELECT count(*) AS total, count(*) FILTER (WHERE jr.status = 'passed') AS passed FROM journeys j
                                JOIN LATERAL (SELECT status FROM journey_runs WHERE journey_id = j.id ORDER BY id DESC LIMIT 1) jr ON true
                                WHERE j.site_id = $1 AND j.enabled""", site_id)


async def list_runs_for_today(db, site_id):
    """Used by today."""
    return await db.fetch("""SELECT id, finished_at FROM runs WHERE site_id = $1 AND status = 'completed' AND NOT (options ? 'spot') ORDER BY id DESC LIMIT 8""", site_id)


async def list_fix_events_for_today(db, site_id, run_ids):
    """Used by today."""
    return await db.fetch("""SELECT e.run_id, e.kind, count(DISTINCT e.fix_id) AS n FROM fix_events e JOIN fixes f ON f.id = e.fix_id
           WHERE f.site_id = $1 AND e.run_id = ANY($2::bigint[]) AND e.kind IN ('found','verified','regressed') GROUP BY 1, 2""", site_id, run_ids)


async def value_runs_for_presets(db, site_id):
    """Used by presets."""
    return await db.fetchval("""SELECT (summary->>'pages')::int FROM runs WHERE site_id = $1 AND status = 'completed' AND NOT (options ? 'spot')
                                   AND summary ? 'pages' ORDER BY id DESC LIMIT 1""", site_id)
