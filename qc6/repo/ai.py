"""Database queries for the API: AI drafts and content briefs.

Every function takes a pool or connection (`db`) first, so it also runs inside a transaction."""


async def get_fixes_for_fix_row(db, fix_id, workspace_id):
    """Used by _fix_row."""
    return await db.fetchrow("""SELECT f.*, t.name AS template_name, s.base_url, s.primary_host, s.access_token, s.settings AS site_settings,
                                      s.id AS sid FROM fixes f JOIN sites s ON s.id = f.site_id LEFT JOIN templates t ON t.id = f.template_id
                               WHERE f.id = $1 AND s.workspace_id = $2""", fix_id, workspace_id)


async def value_findings_for_ai_draft(db, fix_id):
    """Used by ai_draft."""
    return await db.fetchval("SELECT page_url FROM findings WHERE fix_id = $1 ORDER BY run_id DESC, page_url LIMIT 1", fix_id)


async def get_pages_for_ai_draft(db, sid, url):
    """Used by ai_draft."""
    return await db.fetchrow("""SELECT p.* FROM pages p JOIN runs r ON r.id = p.run_id WHERE r.site_id = $1 AND p.url = $2
                                  ORDER BY p.id DESC LIMIT 1""", sid, url)


async def insert_ai_suggestions_for_ai_draft(db, sid, fix_id, url, kind, out, ev, out_, id):
    """Used by ai_draft."""
    return await db.fetchrow("""INSERT INTO ai_suggestions (site_id, fix_id, page_url, kind, model, evidence, draft, created_by)
                                 VALUES ($1,$2,$3,$4,$5,$6,$7,$8) RETURNING *""", sid, fix_id, url, kind, out, ev, out_, id)


async def get_content_briefs_for_brief_row(db, brief_id, workspace_id):
    """Used by _brief_row."""
    return await db.fetchrow("""SELECT b.*, s.base_url, s.primary_host, s.access_token, s.settings AS site_settings FROM content_briefs b
                               JOIN sites s ON s.id = b.site_id WHERE b.id = $1 AND s.workspace_id = $2""", brief_id, workspace_id)


async def insert_content_briefs_for_make_brief(db, site_id, url, model, secs, ev, id):
    """Used by make_brief."""
    return await db.fetchrow("""INSERT INTO content_briefs (site_id, url, model, sections, evidence, created_by)
                                 VALUES ($1,$2,$3,$4,$5,$6) RETURNING *""", site_id, url, model, secs, ev, id)


async def update_content_briefs_for_edit_brief_section(db, brief_id, name, section):
    """Used by edit_brief_section."""
    return await db.fetchrow("UPDATE content_briefs SET sections = jsonb_set(sections, ARRAY[$2], $3::jsonb), updated_at = now() "
                              "WHERE id = $1 RETURNING *", brief_id, name, section)


async def delete_content_briefs_for_delete_brief(db, brief_id):
    """Used by delete_brief."""
    return await db.execute("DELETE FROM content_briefs WHERE id = $1", brief_id)


async def list_ai_suggestions_for_ai_list(db, fix_id):
    """Used by ai_list."""
    return await db.fetch("""SELECT a.*, m.name AS decided_by_name FROM ai_suggestions a LEFT JOIN members m ON m.id = a.decided_by
                               WHERE a.fix_id = $1 ORDER BY a.id DESC LIMIT 20""", fix_id)


async def get_ai_suggestions_for_ai_decide(db, sid, workspace_id):
    """Used by ai_decide."""
    return await db.fetchrow("""SELECT a.* FROM ai_suggestions a JOIN sites s ON s.id = a.site_id WHERE a.id = $1 AND s.workspace_id = $2""", sid, workspace_id)


async def update_ai_suggestions_for_ai_decide(db, sid, status, final, id):
    """Used by ai_decide."""
    return await db.fetchrow("""UPDATE ai_suggestions SET status = $2, final = $3, decided_by = $4, decided_at = now()
                                 WHERE id = $1 RETURNING *""", sid, status, final, id)


async def list_content_briefs_for_list_briefs(db, site_id, url):
    """Used by list_briefs."""
    return await db.fetch("SELECT * FROM content_briefs WHERE site_id = $1 AND ($2 = '' OR url = $2) ORDER BY id DESC LIMIT 100", site_id, url)
