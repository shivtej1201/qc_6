"""Write operations shared by the API and tests. Every change by a person is recorded in audit_log."""
from __future__ import annotations

import secrets
from typing import Any, Dict, List, Optional
from qc6 import timezones

from qc6.domain import fixes as fx
from qc6.workers.journey import parse as parse_journey


class NotAllowed(ValueError):
    pass


class Busy(NotAllowed):
    """Another check of this site hasn't finished; carries it so the screen can offer Resume / Cancel."""
    def __init__(self, message: str, run_id: int, status: str):
        super().__init__(message)
        self.run_id, self.status = run_id, status


class Duplicate(ValueError):
    """WP-3: the workspace already has this site (same host, www. or not). Carries the existing site for the 409."""
    def __init__(self, site: Dict[str, Any]):
        self.site_id, self.host = int(site["id"]), str(site["primary_host"])
        super().__init__(f"{site['primary_host']} is already set up as a site. Open it instead of adding it again.")


class Superseded(NotAllowed):
    """A change to a fix that was replaced by more specific fixes (Phase 2 remap). A superseded fix is history only:
    its owner, ticket, comments and status stay as they were. Carries the fix and its successors for the 409."""
    def __init__(self, fix_id: int, successor_ids: List[int]):
        self.fix_id, self.successor_ids = int(fix_id), [int(s) for s in successor_ids]
        super().__init__(superseded_text(self.fix_id, self.successor_ids))


def superseded_text(fix_id: int, successor_ids: List[int]) -> str:
    head = f"Fix #{fix_id} was replaced by more specific fixes and is kept as history only."
    if not successor_ids:
        return head + " No successor was recorded, so there is no fix to make the change on."
    return head + " Make changes on fix " + " or ".join(f"#{s}" for s in successor_ids) + "."


async def superseded_successors(db, fix_id: int, superseded_by: Optional[int] = None) -> List[int]:
    """The fixes that replaced this one: superseded_by when there is exactly one, else the successors recorded by the
    fix's latest superseding remap that wasn't rolled back (qc6.remap). Empty when none was recorded. Read-only."""
    if superseded_by:
        return [int(superseded_by)]
    ids = await db.fetchval("SELECT successor_ids FROM fix_remaps WHERE fix_id = $1 AND kind = 'superseded' "
                            "AND rolled_back_at IS NULL ORDER BY id DESC LIMIT 1", fix_id)
    return [int(i) for i in (ids or [])]


async def refuse_superseded(db, fix: Any) -> None:
    """Raise Superseded if this fix row (with id, status, superseded_by) is superseded. Call it before any write."""
    if fix["status"] == "superseded":
        raise Superseded(fix["id"], await superseded_successors(db, fix["id"], fix["superseded_by"]))


async def lock_fix_unless_superseded(conn, fix_id: int) -> None:
    """Inside a transaction: lock the fix row, then refuse if it is superseded. The lock holds until the transaction
    ends, so a remap can't supersede the fix between this check and the writes that follow it."""
    f = await conn.fetchrow("SELECT id, status, superseded_by FROM fixes WHERE id = $1 FOR UPDATE", fix_id)
    if f is not None:
        await refuse_superseded(conn, f)


async def create_workspace(pool, name: str, owner_email: str, owner_name: str) -> Dict[str, int]:
    async with pool.acquire() as conn:
        async with conn.transaction():
            ws = await conn.fetchval("INSERT INTO workspaces (name) VALUES ($1) RETURNING id", name)
            mid = await conn.fetchval("INSERT INTO members (workspace_id, email, name, role) VALUES ($1,$2,$3,'owner') RETURNING id",
                                      ws, owner_email.lower(), owner_name)
    return {"workspace_id": ws, "member_id": mid}


async def add_member(pool, workspace_id: int, email: str, name: str, role: str = "editor") -> int:
    return await pool.fetchval("INSERT INTO members (workspace_id, email, name, role) VALUES ($1,$2,$3,$4) "
                               "ON CONFLICT (workspace_id, email) DO UPDATE SET name = EXCLUDED.name RETURNING id",
                               workspace_id, email.lower(), name, role)


async def create_site(pool, workspace_id: int, name: str, base_url: str, settings: Optional[Dict[str, Any]] = None,
                      actor_id: Optional[int] = None) -> int:
    """A new site. WP-3: the same-site rule (qc6.site_identity) applies on every path, so `example.com` beside
    `www.example.com` raises Duplicate naming the site that exists, instead of making a second one."""
    from qc6 import site_identity as ident
    try:
        base, host = ident.normalise_address(base_url)
    except ident.AddressError as e:
        raise NotAllowed(str(e))
    defaults = {"preset": "target", "rate_rps": 12, "visitors": 6, "mobile_share": 0.6, "consent": "accept", "locale": "en-IN",
                "timezone": timezones.install_default()}
    async with pool.acquire() as conn:
        async with conn.transaction():
            await ident.lock(conn, workspace_id)
            twin = await ident.find_site(conn, workspace_id, host)
            if twin:
                raise Duplicate(twin)
            sid = await conn.fetchval("INSERT INTO sites (workspace_id, name, base_url, primary_host, settings, access_token) "
                                      "VALUES ($1,$2,$3,$4,$5,$6) RETURNING id", workspace_id, name, base, host,
                                      {**defaults, **(settings or {})}, secrets.token_urlsafe(24))
    await log(pool, workspace_id, actor_id, "site.create", f"site:{sid}", {"base_url": base})
    return sid


async def save_journey(pool, site_id: int, source_yaml: str) -> int:
    spec = parse_journey(source_yaml)
    return await pool.fetchval("INSERT INTO journeys (site_id, name, spec, source_yaml) VALUES ($1,$2,$3,$4) "
                               "ON CONFLICT (site_id, name) DO UPDATE SET spec = EXCLUDED.spec, source_yaml = EXCLUDED.source_yaml "
                               "RETURNING id", site_id, spec["name"], spec, source_yaml)


RUN_START_LOCK = 0x51C6                 # first key of the per-site advisory lock taken while a check is started


async def start_run(pool, site_id: int, kind: str, options: Optional[Dict[str, Any]] = None,
                    actor_id: Optional[int] = None) -> int:
    if kind not in ("coverage", "visit", "journey", "full"):
        raise NotAllowed("kind must be coverage, visit, journey or full")
    from qc6.workers.runner import recover_stale
    await recover_stale(pool)                 # a check whose worker went away must not block this one
    # the look for a check under way and the insert are one step per site (an advisory lock held to the end of the
    # transaction): two requests at the same moment can't both start a check of the same site
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock($1, $2)", RUN_START_LOCK, int(site_id) & 0x7FFFFFFF)
        busy = await conn.fetchrow("SELECT id, status FROM runs WHERE site_id = $1 AND status IN ('queued','running','pausing','paused','cancelling')",
                                   site_id)
        if busy:
            what = {"paused": "is paused", "queued": "is waiting to start", "pausing": "is pausing", "running": "is running",
                    "cancelling": "is stopping"}[busy["status"]]
            raise Busy(f"Check {busy['id']} of this site {what}. Only one check per site runs at a time, to stay within the "
                       "site's speed limit. Let it finish, or cancel it to start this one.", busy["id"], busy["status"])
        rid = await conn.fetchval("INSERT INTO runs (site_id, kind, options, created_by) VALUES ($1,$2,$3,$4) RETURNING id",
                                  site_id, kind, options or {}, actor_id)
    from qc6 import events
    await events.record(pool, rid, "created", "Scheduled" if (options or {}).get("scheduled") else "Created", kind=kind)
    ws = await pool.fetchval("SELECT workspace_id FROM sites WHERE id = $1", site_id)
    await log(pool, ws, actor_id, "run.start", f"run:{rid}", {"kind": kind})
    return rid


async def update_fix(pool, fix_id: int, actor_id: Optional[int], status: Optional[str] = None,
                     owner_id: Optional[int] = None, unassign: bool = False, comment: Optional[str] = None,
                     ticket_url: Optional[str] = None) -> Dict[str, Any]:
    async with pool.acquire() as conn:
        return await update_fix_in(conn, fix_id, actor_id, status, owner_id, unassign, comment, ticket_url)


async def update_fix_in(conn, fix_id: int, actor_id: Optional[int], status: Optional[str] = None,
                        owner_id: Optional[int] = None, unassign: bool = False, comment: Optional[str] = None,
                        ticket_url: Optional[str] = None) -> Dict[str, Any]:
    """update_fix on a connection the caller holds (its own transaction, or a savepoint inside the caller's).
    A superseded fix is refused as a whole before anything is written (Phase 3.3)."""
    async with conn.transaction():
        f = await conn.fetchrow("SELECT f.*, s.workspace_id FROM fixes f JOIN sites s ON s.id = f.site_id "
                                "WHERE f.id = $1 FOR UPDATE", fix_id)
        if f is None:
            raise KeyError(fix_id)
        await refuse_superseded(conn, f)
        if status and status != f["status"]:
            if not fx.can_move(f["status"], status):
                raise NotAllowed("Only a completed check can mark a fix verified." if status == "verified" else
                                 f"A fix can't move from {f['status'].replace('_', ' ')} to {status.replace('_', ' ')}.")
            await conn.execute("UPDATE fixes SET status = $2, regressed = false, updated_at = now() WHERE id = $1", fix_id, status)
            await conn.execute("INSERT INTO fix_events (fix_id, kind, actor_id, detail) VALUES ($1,'status',$2,$3)",
                               fix_id, actor_id, {"from": f["status"], "to": status})
        if owner_id is not None or unassign:
            if owner_id is not None:
                ok = await conn.fetchval("SELECT 1 FROM members WHERE id = $1 AND workspace_id = $2", owner_id, f["workspace_id"])
                if not ok:
                    raise NotAllowed("That person isn't a member of this workspace.")
            await conn.execute("UPDATE fixes SET owner_id = $2, updated_at = now() WHERE id = $1", fix_id, owner_id)
            await conn.execute("INSERT INTO fix_events (fix_id, kind, actor_id, detail) VALUES ($1,'assigned',$2,$3)",
                               fix_id, actor_id, {"owner_id": owner_id})
        if comment:
            await conn.execute("INSERT INTO fix_events (fix_id, kind, actor_id, detail) VALUES ($1,'comment',$2,$3)",
                               fix_id, actor_id, {"text": comment[:4000]})
        if ticket_url:
            await conn.execute("UPDATE fixes SET ticket_url = $2 WHERE id = $1", fix_id, ticket_url[:500])
            await conn.execute("INSERT INTO fix_events (fix_id, kind, actor_id, detail) VALUES ($1,'ticket',$2,$3)",
                               fix_id, actor_id, {"url": ticket_url[:500]})
        await conn.execute("INSERT INTO audit_log (workspace_id, actor_id, action, target, detail) VALUES ($1,$2,'fix.update',$3,$4)",
                           f["workspace_id"], actor_id, f"fix:{fix_id}",
                           {k: v for k, v in {"status": status, "owner_id": owner_id, "comment": bool(comment)}.items() if v})
        return dict(await conn.fetchrow("SELECT * FROM fixes WHERE id = $1", fix_id))


async def log(pool, workspace_id, actor_id, action: str, target: str, detail: Dict[str, Any]) -> None:
    await pool.execute("INSERT INTO audit_log (workspace_id, actor_id, action, target, detail) VALUES ($1,$2,$3,$4,$5)",
                       workspace_id, actor_id, action, target, detail)
