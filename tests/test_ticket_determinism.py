"""Phase 5 (F3): ticket texts, listed addresses and their details are the same on every read of the same data.

Several ticket queries picked "the first" of tied rows (fixes with the same page count, findings of one fix in one
check) without saying which, so Postgres could return either; a report built twice from unchanged data could differ
(it made tests/test_jobs.py::test_report_cache_reuses_crawl_figures_but_reads_live_data_fresh fail once in a full
run). Each pick now has a tie-breaker (the lowest id). Here the ties are made on purpose and the rows' physical
order is changed between two reads (an UPDATE writes a new row version at the end of the table); the output must not
change, and must be the lowest id's."""
import asyncio
import json
import os

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from fixture_site import FixtureSite  # noqa: E402
from qc6.workers.runner import execute_run  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}


def _pool(dsn):
    import asyncpg
    from qc6.db.pool import _init
    return asyncpg.create_pool(dsn, min_size=1, max_size=3, init=_init)


@pytest.fixture(scope="module")
def env(migrated, tmp_path_factory):
    from qc6 import services
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("ticket_determinism"))
    site = FixtureSite()

    async def seed():
        p = await _pool(migrated)
        await p.execute("TRUNCATE workspaces CASCADE")
        ws = await services.create_workspace(p, "Tie Co", "lead@ties.test", "Lee")
        sid = await services.create_site(p, ws["workspace_id"], "Fixture", site.base, {"rate_rps": 40, "visitors": 0})
        rid = await services.start_run(p, sid, "coverage", {"urls": site.urls(40)})
        await execute_run(p, rid)
        s = dict(await p.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
        await p.close()
        return s, rid
    s, rid = asyncio.run(seed())
    yield migrated, s, rid
    site.srv.shutdown()


def _move_to_end(pool, table, ids):
    """Same values, new physical place: fixes get a no-op UPDATE (a new row version later in the table, which a scan
    meets later); findings are deleted and inserted again with the same id, so their index entries move too (a no-op
    UPDATE can be a HOT update, which keeps the index order)."""
    if table == "findings":
        return pool.execute("""WITH d AS (DELETE FROM findings WHERE id = ANY($1::bigint[]) RETURNING *)
                               INSERT INTO findings SELECT * FROM d""", ids)
    return pool.execute(f"UPDATE {table} SET id = id WHERE id = ANY($1::bigint[])", ids)


def test_listed_address_detail_is_the_first_finding_on_every_read(env):
    from qc6 import internal_tickets as it
    dsn, site, rid = env

    async def go():
        pool = await _pool(dsn)
        try:
            fix = await pool.fetchrow(f"""SELECT f.id, f.subject FROM fixes f JOIN findings fd ON fd.fix_id = f.id AND fd.run_id = $2
                                          WHERE f.site_id = $1 AND f.subject ~ '{it._ADDR}'
                                          GROUP BY f.id HAVING COUNT(*) > 1 ORDER BY f.id LIMIT 1""", site["id"], rid)
            assert fix, "the fixture check has a fix found on two or more pages"
            ids = [r["id"] for r in await pool.fetch(
                "SELECT id FROM findings WHERE fix_id = $1 AND run_id = $2 ORDER BY id", fix["id"], rid)]
            await pool.execute("""UPDATE findings SET evidence = evidence || jsonb_build_object('detail', 'detail of finding ' || id)
                                  WHERE id = ANY($1::bigint[])""", ids)
            await pool.execute("UPDATE fixes SET last_seen_run = $2 WHERE id = $1", fix["id"], rid)
            reads = []
            for _ in range(3):
                out = await it.list_for_site(pool, site, "all", "", "", run_id=rid)
                reads.append(json.dumps(out["tickets"], sort_keys=True, default=str))
                full = await it.list_for_site(pool, site, "all", "", "")
                reads.append(json.dumps(full["tickets"], sort_keys=True, default=str))
                await _move_to_end(pool, "findings", ids[:1])              # the first finding now comes last in a scan
            return fix, ids, reads
        finally:
            await pool.close()
    fix, ids, reads = asyncio.run(go())
    assert reads[0::2] == [reads[0]] * 3, "the per-check ticket list changed between reads of the same data"
    assert reads[1::2] == [reads[1]] * 3, "the ticket list changed between reads of the same data"
    assert f"detail of finding {ids[0]}" in reads[0]                     # the lowest id's detail, not whichever came first
    assert f"detail of finding {ids[1]}" not in reads[0]


def test_ticket_texts_of_tied_fixes_are_the_lowest_ids_on_every_read(env):
    from qc6 import internal_tickets as it, smt_report
    dsn, site, rid = env

    async def go():
        pool = await _pool(dsn)
        try:
            mode = "issue_type"
            gk = it.group_key_sql("f", mode)
            grp = await pool.fetchrow(f"""SELECT {gk} AS gkey, ARRAY_AGG(f.id ORDER BY f.id) AS ids FROM fixes f
                                          WHERE f.site_id = $1 GROUP BY 1 HAVING COUNT(*) > 1 ORDER BY 1 LIMIT 1""", site["id"])
            assert grp, "the fixture check has a problem group with two or more fixes"
            ids = list(grp["ids"])
            # a tie: the same page count, a different text on each fix
            await pool.execute("""UPDATE fixes SET pages_affected = 7,
                                  texts = texts || jsonb_build_object('fix', 'text of fix ' || id, 'why', 'why of fix ' || id)
                                  WHERE id = ANY($1::bigint[])""", ids)
            # the check's own texts (fix_counts.texts, migration 035), which its tickets read, tie the same way
            await pool.execute("""UPDATE fix_counts SET texts = COALESCE(texts, '{}'::jsonb) || jsonb_build_object(
                                  'fix', 'text of fix ' || fix_id, 'why', 'why of fix ' || fix_id)
                                  WHERE fix_id = ANY($1::bigint[])""", ids)
            in_run = [r["id"] for r in await pool.fetch(
                "SELECT DISTINCT fix_id AS id FROM findings WHERE run_id = $1 AND fix_id = ANY($2::bigint[]) ORDER BY 1", rid, ids)]
            got = []
            for _ in range(3):
                d = await it._details(pool, site["id"], [grp["gkey"]], mode)
                r = await it._details_of_run(pool, site["id"], rid, [grp["gkey"]], mode)
                t = await smt_report._ticket_texts(pool, site["id"], [grp["gkey"]])
                got.append((d[grp["gkey"]]["texts"].get("fix"), r[grp["gkey"]]["texts"].get("fix"),
                            (t.get(grp["gkey"]) or {}).get("why")))
                await _move_to_end(pool, "fixes", ids[:1])                 # the first fix now comes last in a scan
            return ids, in_run, got
        finally:
            await pool.close()
    ids, in_run, got = asyncio.run(go())
    assert got == [got[0]] * 3, got
    assert got[0][0] == f"text of fix {ids[0]}"                          # the lowest id of the tied fixes
    if in_run:
        assert got[0][1] == f"text of fix {in_run[0]}"                   # per check: the lowest id found in that check
    why = got[0][2] or ""
    assert not why.startswith("why of fix ") or why == f"why of fix {ids[0]}"   # the rule's own "why" wins when it has one
