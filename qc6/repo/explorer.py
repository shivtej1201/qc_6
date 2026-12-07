"""Database queries for the API: The data explorer.

Every function takes a pool or connection (`db`) first, so it also runs inside a transaction."""


async def value_runs_for_explore_run(db, run_id, workspace_id):
    """Used by _explore_run."""
    return await db.fetchval("SELECT 1 FROM runs r JOIN sites s ON s.id = r.site_id WHERE r.id = $1 AND s.workspace_id = $2", run_id, workspace_id)
