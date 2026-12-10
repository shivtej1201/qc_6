"""Database queries for the API: Members, sign-in lookups and workspaces.

Every function takes a pool or connection (`db`) first, so it also runs inside a transaction."""


async def get_member_by_email(db, email):
    """Used by current_member."""
    return await db.fetchrow("SELECT * FROM members WHERE lower(email) = lower($1) ORDER BY id LIMIT 1", email)


async def get_first_owner(db):
    """Used by current_member."""
    return await db.fetchrow("SELECT * FROM members WHERE role = 'owner' ORDER BY id LIMIT 1")


async def any_members(db):
    """Used by current_member."""
    return await db.fetchval("SELECT EXISTS (SELECT 1 FROM members)")


async def get_sites_for_site_for(db, site_id, workspace_id):
    """Used by site_for."""
    return await db.fetchrow("SELECT * FROM sites WHERE id = $1 AND workspace_id = $2", site_id, workspace_id)


async def get_workspaces_for_me_(db, workspace_id):
    """Used by me_."""
    return await db.fetchrow("SELECT id, name FROM workspaces WHERE id = $1", workspace_id)


async def list_members_for_members(db, workspace_id):
    """Used by members."""
    return await db.fetch("SELECT id, name, email, role FROM members WHERE workspace_id = $1 ORDER BY name", workspace_id)


async def value_members_for_auth_password(db, id):
    """Used by auth_password."""
    return await db.fetchval("SELECT password_hash FROM members WHERE id = $1", id)


async def get_members_for_auth_account(db, id):
    """Used by auth_account."""
    return await db.fetchrow("SELECT totp_secret IS NOT NULL AS two_factor, recovery_codes FROM members WHERE id = $1", id)


async def get_first_workspace_id(db):
    """Used by server settings: the server's first workspace, whose owners administer the server."""
    return await db.fetchval("SELECT min(id) FROM workspaces")
