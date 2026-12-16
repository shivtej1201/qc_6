"""Phase 3.3: superseded fixes are history only. The service, automation, command line and MCP paths refuse every
change to them before anything is written, name the successor fixes, and leave every other fix as it was.
(API endpoints: test_superseded_api.py.)"""
import asyncio

import pytest

from qc6 import services
from superseded_seed import seed, state


def _go(pg_pool, fn):
    async def main():
        pool = await pg_pool()
        try:
            return await fn(pool)
        finally:
            await pool.close()
    return asyncio.run(main())


def _changes(w):
    """Every kind of change, alone and together."""
    return [{"status": "open"}, {"status": "verified"}, {"owner_id": w["dev"]}, {"unassign": True},
            {"comment": "a new note"}, {"ticket_url": "https://jira.test/browse/QC-9"},
            {"status": "in_progress", "owner_id": w["dev"], "comment": "together", "ticket_url": "https://jira.test/x"}]


# ------------------------------------------------------------------ T1, T7, T10: service layer
def test_update_fix_refuses_every_change_to_a_superseded_fix(pg_pool):
    async def body(pool):
        w = await seed(pool, "Svc")
        sup = [w["s1"], w["s2"], w["s3"]]
        before = await state(pool, sup)
        for fid in sup:
            for ch in _changes(w):
                with pytest.raises(services.Superseded) as e:
                    await services.update_fix(pool, fid, w["owner"], **ch)
                assert e.value.fix_id == fid and e.value.successor_ids == w["succ"][fid]
                assert isinstance(e.value, services.NotAllowed)               # callers that catch NotAllowed still refuse
        assert await state(pool, sup) == before                               # nothing written, nothing cleared
        s1 = (await state(pool, [w["s1"]]))["fixes"][0]
        assert (s1["owner_id"], s1["ticket_url"], s1["ticket_key"], s1["superseded_by"]) == \
               (w["dev"], "https://jira.test/browse/QC-1", "QC-1", w["k1"])
    _go(pg_pool, body)


def test_successors_and_message(pg_pool):
    async def body(pool):
        w = await seed(pool, "Succ")
        for fid in (w["s1"], w["s2"], w["s3"]):
            row = await pool.fetchrow("SELECT id, superseded_by FROM fixes WHERE id = $1", fid)
            assert await services.superseded_successors(pool, fid, row["superseded_by"]) == w["succ"][fid]
        assert services.superseded_text(5, [7]) == ("Fix #5 was replaced by more specific fixes and is kept as history "
                                                    "only. Make changes on fix #7.")
        assert services.superseded_text(5, [7, 8]).endswith("Make changes on fix #7 or #8.")
        assert "No successor was recorded" in services.superseded_text(5, [])
        assert str(services.Superseded(5, [])) == services.superseded_text(5, [])
    _go(pg_pool, body)


def test_lock_fix_unless_superseded(pg_pool):
    async def body(pool):
        w = await seed(pool, "Lock")
        async with pool.acquire() as conn:
            async with conn.transaction():
                await services.lock_fix_unless_superseded(conn, w["controls"]["open"])     # no error
                with pytest.raises(services.Superseded) as e:
                    await services.lock_fix_unless_superseded(conn, w["s2"])
                assert e.value.successor_ids == [w["k1"], w["k2"]]
    _go(pg_pool, body)


# ------------------------------------------------------------------ T8: every other fix behaves as before
def test_other_fixes_are_unaffected(pg_pool):
    async def body(pool):
        w = await seed(pool, "Ctl")
        c = w["controls"]
        moves = {"open": "in_progress", "in_progress": "fixed_pending_check", "fixed_pending_check": "open",
                 "verified": "open", "wont_fix": "open"}
        for st, fid in c.items():
            f = await services.update_fix(pool, fid, w["owner"], owner_id=w["dev"], comment="note",
                                          ticket_url=f"https://jira.test/browse/C-{fid}")
            assert (f["owner_id"], f["ticket_url"], f["status"]) == (w["dev"], f"https://jira.test/browse/C-{fid}", st)
            f = await services.update_fix(pool, fid, w["owner"], status=moves[st])
            assert f["status"] == moves[st]
            f = await services.update_fix(pool, fid, w["owner"], unassign=True)
            assert f["owner_id"] is None
        with pytest.raises(services.NotAllowed) as e:                          # the old rule still holds
            await services.update_fix(pool, c["open"], w["owner"], status="verified")
        assert not isinstance(e.value, services.Superseded)
    _go(pg_pool, body)


# ------------------------------------------------------------------ T3: the ticket claim refuses superseded fixes
def test_ticket_claim_refuses_superseded(pg_pool):
    async def body(pool):
        from qc6.repo import fixes as repo
        w = await seed(pool, "Claim")
        for fid in (w["s2"], w["s3"]):                                         # no ticket fields: only status stops it
            assert await repo.update_fixes_for_create_ticket(pool, fid) is None
            assert await pool.fetchval("SELECT ticket_key FROM fixes WHERE id = $1", fid) is None
        assert await repo.update_fixes_for_create_ticket(pool, w["controls"]["open"]) == w["controls"]["open"]
    _go(pg_pool, body)


# ------------------------------------------------------------------ T9: ticket sync never selects superseded fixes
def test_ticket_sync_selection_unchanged(pg_pool):
    async def body(pool):
        from qc6.repo import tickets as repo
        w = await seed(pool, "Sync")
        ids = [r["id"] for r in await repo.list_fixes_for_sync_tickets(pool, w["site"])]
        assert ids == [w["ticketed"]]                                          # S1 has key QC-1 but is superseded
    _go(pg_pool, body)


# ------------------------------------------------------------------ T5: automation layer (command line and MCP use it)
def test_automation_refuses_with_the_same_information(pg_pool):
    async def body(pool):
        from qc6 import automation as A
        w = await seed(pool, "Auto")
        me = await A.member(pool, w["email"])
        dev_email = "dev.auto@superseded.test"
        sup = [w["s1"], w["s2"], w["s3"]]
        before = await state(pool, sup)
        for fid in sup:
            for ch in ({"status": "open"}, {"owner": dev_email}, {"owner": "nobody"}, {"comment": "x"},
                       {"ticket_url": "https://jira.test/browse/QC-9"}):
                with pytest.raises(A.AutomationError) as e:
                    await A.update_problem(pool, me, fid, **ch)
                assert e.value.detail == {"code": "FIX_SUPERSEDED", "fix_id": fid, "successor_ids": w["succ"][fid]}
                assert str(e.value) == services.superseded_text(fid, w["succ"][fid])
        assert await state(pool, sup) == before
        got = await A.update_problem(pool, me, w["controls"]["open"], status="in_progress", owner=dev_email, comment="ok")
        assert got["status"] == "in_progress" and got["owner"] == dev_email
    _go(pg_pool, body)


# ------------------------------------------------------------------ T6: MCP server and command line
def test_mcp_update_problem_refuses(pg_pool):
    async def body(pool):
        from qc6 import automation as A
        from qc6.mcp_server import Server
        w = await seed(pool, "Mcp")
        srv = Server(pool, await A.member(pool, w["email"]))
        before = await state(pool, [w["s2"]])
        r = await srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "update_problem", "arguments": {"problem": w["s2"], "comment": "hello"}}})
        assert r["result"]["isError"] is True
        assert r["result"]["content"][0]["text"] == services.superseded_text(w["s2"], [w["k1"], w["k2"]])
        assert await state(pool, [w["s2"]]) == before
        ok = await srv.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "update_problem", "arguments": {"problem": w["controls"]["open"], "comment": "hello"}}})
        assert ok["result"]["isError"] is False
    _go(pg_pool, body)


def test_cli_problem_refuses(pg_pool, capsys):
    w = _go(pg_pool, lambda pool: seed(pool, "Cli"))
    before = _go(pg_pool, lambda pool: state(pool, [w["s3"]]))
    from qc6 import cli as C
    code = asyncio.run(C.main(["--as", w["email"], "problem", str(w["s3"]), "--owner", "nobody"]))
    err = capsys.readouterr().err
    assert code == 2 and services.superseded_text(w["s3"], []) in err
    assert _go(pg_pool, lambda pool: state(pool, [w["s3"]])) == before
