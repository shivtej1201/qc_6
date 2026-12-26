"""Database queries for the API: Sites and their settings.

Every function takes a pool or connection (`db`) first, so it also runs inside a transaction."""


_SITE_ORDER = {"name": "s.name, s.id", "host": "s.primary_host, s.id", "created": "s.created_at DESC, s.id DESC",
               "last_check": "lr.id DESC NULLS LAST, s.name, s.id"}


async def list_sites_for_sites(db, workspace_id, q="", sort="name"):
    """Used by sites. One statement for the whole list (LATERAL per site; runs_site_created and fixes_site_status
    are the indexes). q: host or name contains it, ignoring case. sort: a key of _SITE_ORDER (checked by the endpoint)."""
    return await db.fetch(f"""
        SELECT s.*, (SELECT score FROM score_snapshots ss WHERE ss.site_id = s.id ORDER BY ss.id DESC LIMIT 1) AS score,
               (SELECT row_to_json(r) FROM (SELECT id, kind, status, created_at, finished_at FROM runs WHERE id = lr.id) r) AS last_run,
               (SELECT COUNT(*) FROM fixes f WHERE f.site_id = s.id AND f.status IN ('open','in_progress')) AS open_fixes
          FROM sites s
          LEFT JOIN LATERAL (SELECT id FROM runs WHERE site_id = s.id ORDER BY id DESC LIMIT 1) lr ON true
         WHERE s.workspace_id = $1
           AND ($2 = '' OR strpos(lower(s.primary_host), lower($2)) > 0 OR strpos(lower(s.name), lower($2)) > 0)
         ORDER BY {_SITE_ORDER[sort]}""", workspace_id, q)


async def list_schedules_for_sites(db, workspace_id):
    """Used by sites: the enabled schedules, for each site's next scheduled check."""
    return await db.fetch("SELECT site_id, schedule, timezone, enabled, last_fired_at, created_at, updated_at "
                          "FROM check_schedules WHERE workspace_id = $1 AND enabled", workspace_id)


async def update_sites_for_patch_site(db, site_id, st, name):
    """Used by patch_site."""
    return await db.execute("UPDATE sites SET settings = $2, name = COALESCE($3, name) WHERE id = $1", site_id, st, name)
