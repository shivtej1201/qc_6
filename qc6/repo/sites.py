"""Database queries for the API: Sites and their settings.

Every function takes a pool or connection (`db`) first, so it also runs inside a transaction."""


async def list_sites_for_sites(db, workspace_id):
    """Used by sites."""
    return await db.fetch("""
        SELECT s.*, (SELECT score FROM score_snapshots ss WHERE ss.site_id = s.id ORDER BY ss.id DESC LIMIT 1) AS score,
               (SELECT row_to_json(r) FROM (SELECT id, kind, status, created_at, finished_at FROM runs WHERE site_id = s.id
                 ORDER BY id DESC LIMIT 1) r) AS last_run,
               (SELECT COUNT(*) FROM fixes f WHERE f.site_id = s.id AND f.status IN ('open','in_progress')) AS open_fixes
          FROM sites s WHERE s.workspace_id = $1 ORDER BY s.name""", workspace_id)


async def update_sites_for_patch_site(db, site_id, st, name):
    """Used by patch_site."""
    return await db.execute("UPDATE sites SET settings = $2, name = COALESCE($3, name) WHERE id = $1", site_id, st, name)
