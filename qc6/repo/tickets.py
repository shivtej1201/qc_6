"""Database queries for the API: Internal tickets.

Every function takes a pool or connection (`db`) first, so it also runs inside a transaction."""


async def value_issue_tickets_for_issue_ticket(db, tid, site_id):
    """Used by _issue_ticket."""
    return await db.fetchval("SELECT group_key FROM issue_tickets WHERE id = $1 AND site_id = $2", tid, site_id)


async def update_sites_for_put_ticket_template(db, site_id, template):
    """Used by put_ticket_template."""
    return await db.execute("UPDATE sites SET settings = settings || jsonb_build_object('ticket_template', $2::jsonb) WHERE id = $1", site_id, template)


async def update_sites_for_put_ticket_grouping(db, site_id, mode):
    """Used by put_ticket_grouping."""
    return await db.execute("UPDATE sites SET settings = settings || jsonb_build_object('ticket_grouping', $2::text) WHERE id = $1", site_id, mode)


async def update_issue_tickets_for_mark_raised(db, tid, site_id, ref, id):
    """Used by mark_raised."""
    return await db.execute("UPDATE issue_tickets SET raised_ref = $3, raised_at = CASE WHEN $3::text IS NULL THEN NULL ELSE now() END, "
                              "raised_by = CASE WHEN $3::text IS NULL THEN NULL ELSE $4::bigint END WHERE id = $1 AND site_id = $2", tid, site_id, ref, id)


async def list_fixes_for_sync_tickets(db, site_id):
    """Used by sync_tickets."""
    return await db.fetch("SELECT id, status, ticket_key FROM fixes WHERE site_id = $1 AND ticket_key IS NOT NULL "
                            "AND ticket_key <> 'creating' AND status IN ('open','in_progress')", site_id)
