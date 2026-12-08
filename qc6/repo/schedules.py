"""Database queries for the API: Scheduled checks.

Every function takes a pool or connection (`db`) first, so it also runs inside a transaction."""


async def list_url_lists_for_list_schedules(db, workspace_id):
    """Used by list_schedules."""
    return await db.fetch("""SELECT DISTINCT ON (l.label) l.id, l.source, l.label, l.url_count, s.primary_host
                                FROM url_lists l JOIN sites s ON s.id = l.site_id
                                WHERE l.workspace_id = $1 AND l.status = 'ready' AND l.url_count > 0 AND NOT (l.note ? 'schedule_id')
                                ORDER BY l.label, l.id DESC""", workspace_id)
