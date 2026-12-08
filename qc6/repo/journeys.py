"""Database queries for the API: Journeys.

Every function takes a pool or connection (`db`) first, so it also runs inside a transaction."""


async def list_journeys_for_journeys(db, site_id):
    """Used by journeys."""
    return await db.fetch("""SELECT j.id, j.name, j.spec->>'device' AS device, j.enabled, j.source_yaml,
        COALESCE((SELECT json_agg(x ORDER BY x.id) FROM (SELECT id, status, failed_step, duration_ms, started_at FROM journey_runs
                  WHERE journey_id = j.id ORDER BY id DESC LIMIT 14) x), '[]') AS recent
        FROM journeys j WHERE j.site_id = $1 ORDER BY j.name""", site_id)


async def get_journey_runs_for_journey_run(db, jr_id, workspace_id):
    """Used by journey_run."""
    return await db.fetchrow("""SELECT jr.*, j.name FROM journey_runs jr JOIN journeys j ON j.id = jr.journey_id
        JOIN sites s ON s.id = j.site_id WHERE jr.id = $1 AND s.workspace_id = $2""", jr_id, workspace_id)


async def list_step_results_for_journey_run(db, jr_id):
    """Used by journey_run."""
    return await db.fetch("SELECT idx, action, label, status, detail, screenshot, duration_ms FROM step_results "
                             "WHERE journey_run_id = $1 ORDER BY idx", jr_id)
