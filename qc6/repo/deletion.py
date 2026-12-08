"""Database queries for the API: Deleting checks, sites and journeys.

Every function takes a pool or connection (`db`) first, so it also runs inside a transaction."""


async def value_runs_for_delete_run(db, run_id, workspace_id):
    """Used by delete_run."""
    return await db.fetchval("SELECT EXISTS (SELECT 1 FROM runs r JOIN sites s ON s.id = r.site_id WHERE r.id = $1 AND s.workspace_id = $2)", run_id, workspace_id)


async def value_journeys_for_delete_journey(db, journey_id, workspace_id):
    """Used by delete_journey."""
    return await db.fetchval("SELECT EXISTS (SELECT 1 FROM journeys j JOIN sites s ON s.id = j.site_id WHERE j.id = $1 AND s.workspace_id = $2)", journey_id, workspace_id)


async def value_runs_for_stream(db, run, workspace_id):
    """Used by stream."""
    return await db.fetchval("SELECT 1 FROM runs r JOIN sites s ON s.id = r.site_id WHERE r.id = $1 AND s.workspace_id = $2", run, workspace_id)
