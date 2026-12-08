"""Database queries for the API: E-mail settings and crawl summaries.

Every function takes a pool or connection (`db`) first, so it also runs inside a transaction."""


async def get_runs_for_send_run_summary(db, run_id, workspace_id):
    """Used by send_run_summary."""
    return await db.fetchrow("SELECT s.* FROM runs r JOIN sites s ON s.id = r.site_id WHERE r.id = $1 AND s.workspace_id = $2", run_id, workspace_id)
