"""Phase 2 overhead on PostgreSQL at 5K / 10K pages, separate from crawl and report time.

Per size, on a fresh site: V5 rows for N pages (8 per page: 5 page checks + 3 link / image checks with a target of
their own, 10 templates), then
  1. map       old map_issue vs Phase 2 map_issues + drop_overlaps (pure Python)
  2. baseline  apply + close_run of the OLD (generic) items: what a check cost before Phase 2
  3. remap     apply + close_run of the NEW items on top: the one-time run that renames / supersedes
  4. steady    the same NEW items again: every later check (no remap work left)
  5. lock      per-site advisory lock: two concurrent steady applies on ONE site (serialised by the lock) vs on TWO
               sites (independent); also the lock statement alone
Usage: QC6_TEST_DATABASE_URL=postgresql://... python scripts/bench_remap.py 5000 10000
"""
import asyncio
import json
import os
import sys
import time

sys.path[:0] = [".", "engine", "tests"]
os.environ.setdefault("QC6_ALLOW_PRIVATE_TARGETS", "true")

import asyncpg  # noqa: E402

from fixtures import legacy_map_issue as old_map  # noqa: E402
from fixtures.v5_emissions import rows as fixture_rows  # noqa: E402
from qc6 import services  # noqa: E402
from qc6.db.pool import _init  # noqa: E402
from qc6.workers import analysis  # noqa: E402
from qc6.workers.coverage import drop_overlaps, map_issues  # noqa: E402

BASE = "https://bench.test"
PAGE_CODES = ["TITLE_TOO_LONG", "MISSING_CANONICAL", "OPEN_GRAPH_INCOMPLETE", "H1_EMPTY", "THIN_CONTENT"]
LINK_CODES = [("ACCESS_DENIED", "LINK"), ("IMAGE_NOT_FOUND", "IMAGE"), ("INSECURE_HTTP_LINK", "LINK")]


def make_rows(n):
    base = {}
    for r in fixture_rows():
        base.setdefault((r["rule_code"], r["category"]), r)
    by_code = {k[0]: v for k, v in base.items()}
    out = []
    for i in range(n):
        page = f"{BASE}/t{i % 10}/p{i}"
        for c in PAGE_CODES:
            out.append(dict(by_code[c], page_url=page))
        for c, cat in LINK_CODES:
            r = base.get((c, cat)) or by_code[c]
            tgt = f"{BASE}/x/{c.lower()}/{i}"
            out.append(dict(r, page_url=page, subject_url=tgt, found_url=tgt, category=cat))
    return out


async def site(pool, name):
    ws = await services.create_workspace(pool, name, f"{name.lower()}@bench.test", name)
    sid = await services.create_site(pool, ws["workspace_id"], name, BASE, {})
    tids = [await pool.fetchval("INSERT INTO templates (site_id, fingerprint, name, path_pattern) VALUES ($1,$2,$3,$4) RETURNING id",
                                sid, k, f"T{k}", f"/t{k}/*") for k in range(10)]
    return sid, tids


async def cycle(pool, sid, items):
    rid = await pool.fetchval("INSERT INTO runs (site_id, kind, status, started_at, finished_at) "
                              "VALUES ($1,'coverage','completed',now(),now()) RETURNING id", sid)
    t = time.perf_counter()
    await analysis.apply(pool, rid, sid, items)
    t_apply = time.perf_counter() - t
    await analysis.close_run(pool, rid, sid, ["coverage"], complete=True)
    return t_apply, time.perf_counter() - t


def items_for(rows, tids, new):
    tpl = lambda u: tids[int(u.split("/t", 1)[1].split("/", 1)[0])]  # noqa: E731
    if not new:
        return [it for r in rows if (it := old_map.map_issue(r, tpl(r["page_url"]), "bench.test"))]
    items, _ = map_issues(rows, tpl, "bench.test")
    return drop_overlaps(items)[0]


async def one(dsn, n):
    pool = await asyncpg.create_pool(dsn, min_size=2, max_size=8, init=_init)
    try:
        rows = make_rows(n)
        t = time.perf_counter(); [old_map.map_issue(r, 1, "bench.test") for r in rows]; t_old = time.perf_counter() - t
        t = time.perf_counter(); drop_overlaps(map_issues(rows, lambda u: 1, "bench.test")[0]); t_new = time.perf_counter() - t
        sid, tids = await site(pool, f"B{n}")
        base = await cycle(pool, sid, items_for(rows, tids, False))
        new_items = items_for(rows, tids, True)
        remap = await cycle(pool, sid, new_items)
        remaps = await pool.fetchval("SELECT count(*) FROM fix_remaps WHERE site_id = $1", sid)
        steady = await cycle(pool, sid, items_for(rows, tids, True))
        # lock: same site twice at once vs two sites at once (steady state on both)
        sid2, tids2 = await site(pool, f"C{n}")
        await cycle(pool, sid2, items_for(rows, tids2, True))
        t = time.perf_counter()
        await asyncio.gather(cycle(pool, sid, items_for(rows, tids, True)), cycle(pool, sid, items_for(rows, tids, True)))
        same = time.perf_counter() - t
        t = time.perf_counter()
        await asyncio.gather(cycle(pool, sid, items_for(rows, tids, True)), cycle(pool, sid2, items_for(rows, tids2, True)))
        two = time.perf_counter() - t
        async with pool.acquire() as c:
            t = time.perf_counter()
            for _ in range(200):
                async with c.transaction():
                    await c.execute("SELECT pg_advisory_xact_lock($1, $2)", 0x5136, sid)
            lock_us = (time.perf_counter() - t) / 200 * 1e6
        fixes = await pool.fetchval("SELECT count(*) FROM fixes WHERE site_id = $1", sid)
        return {"pages": n, "v5_rows": len(rows), "map_old_s": round(t_old, 3), "map_new_s": round(t_new, 3),
                "map_extra_us_per_row": round((t_new - t_old) / len(rows) * 1e6, 2),
                "baseline_apply_s": round(base[0], 2), "baseline_cycle_s": round(base[1], 2),
                "remap_apply_s": round(remap[0], 2), "remap_cycle_s": round(remap[1], 2), "remap_ledger_rows": remaps,
                "steady_apply_s": round(steady[0], 2), "steady_cycle_s": round(steady[1], 2),
                "two_cycles_same_site_s": round(same, 2), "two_cycles_two_sites_s": round(two, 2),
                "lock_statement_us": round(lock_us, 1), "fixes_on_site": fixes}
    finally:
        await pool.close()


async def main(sizes):
    from qc6.db.migrate import migrate
    dsn = os.environ["QC6_TEST_DATABASE_URL"]
    conn = await asyncpg.connect(dsn)                    # a throwaway database: reset, then migrate
    await conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    await conn.close()
    await migrate(dsn)
    for n in sizes:
        print(json.dumps(await one(dsn, n)), flush=True)


if __name__ == "__main__":
    asyncio.run(main([int(a) for a in sys.argv[1:]] or [5000, 10000]))
