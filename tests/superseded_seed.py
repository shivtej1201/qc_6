"""Shared seed for the Phase 3.3 superseded-fix tests (test_superseded_hygiene.py, test_superseded_api.py).

One site with:
* S1: superseded, one successor (superseded_by), already carrying an owner, a ticket link and key, and a comment;
* S2: superseded by a split (superseded_by NULL), successors [K1, K2] in its active remap row, plus a newer remap row
  that was rolled back (successor [K3]) and must be ignored;
* S3: superseded with no recorded successor;
* controls in every other status, one with a linked ticket (for ticket sync);
* AI drafts on S1 (two) and on the open control.
"""
from __future__ import annotations

from typing import Any, Dict, List

from qc6 import services

CONTROL_STATES = ("open", "in_progress", "fixed_pending_check", "verified", "wont_fix")


async def _fix(pool, sid: int, key: str, status: str, **kw: Any) -> int:
    cols = {"site_id": sid, "fix_key": key, "rule": "BROKEN_LINK", "severity": "high", "dimension": "links",
            "scope": "page", "title": f"Broken link {key}", "source": "coverage", "status": status,
            "example_url": f"https://shop.example/{key}", **kw}
    names = ", ".join(cols)
    marks = ", ".join(f"${i}" for i in range(1, len(cols) + 1))
    return await pool.fetchval(f"INSERT INTO fixes ({names}) VALUES ({marks}) RETURNING id", *cols.values())


async def _remap(pool, sid: int, fid: int, successors: List[int], rolled_back: bool = False) -> None:
    await pool.execute(
        "INSERT INTO fix_remaps (site_id, fix_id, kind, reason, old_key, old_rule, old_scope, old_subject, "
        "old_severity, old_dimension, old_status, old_title, successor_ids, rolled_back_at) "
        "VALUES ($1,$2,'superseded','split','k','PAGE_CHECK','page','','medium','content','open','t',$3,"
        + ("now()" if rolled_back else "NULL") + ")", sid, fid, successors)


async def _draft(pool, sid: int, fid: int) -> int:
    return await pool.fetchval("INSERT INTO ai_suggestions (site_id, fix_id, kind, model, draft) "
                               "VALUES ($1,$2,'fix_steps','stub',$3) RETURNING id", sid, fid,
                               {"steps": ["Fix the link", "Check it"], "reason": "r"})


async def seed(pool, name: str) -> Dict[str, Any]:
    email = f"{name.lower()}@superseded.test"
    ws = await services.create_workspace(pool, name, email, name)
    dev_id = await services.add_member(pool, ws["workspace_id"], f"dev.{name.lower()}@superseded.test", "Dev", "editor")
    sid = await services.create_site(pool, ws["workspace_id"], name, "https://shop.example", {})
    k1 = await _fix(pool, sid, "k1", "open")
    k2 = await _fix(pool, sid, "k2", "open")
    k3 = await _fix(pool, sid, "k3", "open")
    s1 = await _fix(pool, sid, "s1", "superseded", superseded_by=k1, owner_id=dev_id,
                    ticket_url="https://jira.test/browse/QC-1", ticket_key="QC-1")
    await pool.execute("INSERT INTO fix_events (fix_id, kind, actor_id, detail) VALUES ($1,'comment',$2,$3)",
                       s1, ws["member_id"], {"text": "an old note"})
    await _remap(pool, sid, s1, [k1])
    s2 = await _fix(pool, sid, "s2", "superseded")
    await _remap(pool, sid, s2, [k1, k2])
    await _remap(pool, sid, s2, [k3], rolled_back=True)          # newer, rolled back: ignored
    s3 = await _fix(pool, sid, "s3", "superseded")
    controls = {st: await _fix(pool, sid, f"c_{st}", st) for st in CONTROL_STATES}
    ticketed = await _fix(pool, sid, "c_ticketed", "in_progress", ticket_url="https://jira.test/browse/QC-2",
                          ticket_key="QC-2")
    return {"ws": ws["workspace_id"], "owner": ws["member_id"], "email": email, "dev": dev_id, "site": sid,
            "k1": k1, "k2": k2, "k3": k3, "s1": s1, "s2": s2, "s3": s3, "controls": controls, "ticketed": ticketed,
            "succ": {s1: [k1], s2: [k1, k2], s3: []},
            "draft_s1": await _draft(pool, sid, s1), "draft_s1b": await _draft(pool, sid, s1),
            "draft_open": await _draft(pool, sid, controls["open"])}


async def state(pool, fix_ids: List[int]) -> Dict[str, Any]:
    """Everything a refused request must leave untouched."""
    fixes = [dict(r) for r in await pool.fetch("SELECT * FROM fixes WHERE id = ANY($1::bigint[]) ORDER BY id", fix_ids)]
    events = [dict(r) for r in await pool.fetch("SELECT * FROM fix_events WHERE fix_id = ANY($1::bigint[]) ORDER BY id",
                                                fix_ids)]
    audit = await pool.fetchval("SELECT count(*) FROM audit_log")
    ai = [dict(r) for r in await pool.fetch("SELECT * FROM ai_suggestions WHERE fix_id = ANY($1::bigint[]) ORDER BY id",
                                            fix_ids)]
    remaps = [dict(r) for r in await pool.fetch("SELECT * FROM fix_remaps WHERE fix_id = ANY($1::bigint[]) ORDER BY id",
                                                fix_ids)]
    runs = await pool.fetchval("SELECT count(*) FROM runs")
    return {"fixes": fixes, "events": events, "audit": audit, "ai": ai, "remaps": remaps, "runs": runs}
