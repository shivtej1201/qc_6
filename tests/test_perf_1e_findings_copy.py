"""PERF-1E: findings written with COPY + one INSERT ... SELECT give exactly the rows the row-by-row INSERT gave.

The same items (several fixes, repeated rows that collide on the unique key, odd evidence values, a fix with more rows
than MAX_PAGES_PER_FIX) go through analysis.apply() twice, on two identical sites: once row by row, once with COPY.
The findings tables must match row for row, in insertion (id) order, and so must the fix counts read back from them."""
from __future__ import annotations

import asyncio
import json
import os

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import services  # noqa: E402
from qc6.workers import analysis  # noqa: E402
from qc6.workers.analysis import Item  # noqa: E402


def _items(base):
    out = []
    for i in range(60):                                   # a page-scoped rule on 60 pages
        out.append(Item("TITLE_MISSING", f"{base}/p/{i}", "coverage", evidence={"title": None, "i": i}))
    for i in range(40):                                   # the same page twice: second row collides, first one stays
        ev = {"status": 404, "note": "ünïcödé ✓ \"quoted\" \\ back", "n": [1, 2.5, None, True]}
        out.append(Item("BROKEN_LINK", f"{base}/p/{i}", "coverage", subject=f"{base}/gone", evidence=ev))
        out.append(Item("BROKEN_LINK", f"{base}/p/{i}", "coverage", subject=f"{base}/gone", evidence={"other": i}))
    for i in range(25):                                   # more rows than the cap set below
        out.append(Item("H1_MISSING", f"{base}/h/{i}", "coverage", evidence={}))
    return out


async def _run(pool, ws, name, copy, monkeypatch):
    base = f"https://{name}.example"
    sid = await services.create_site(pool, ws, name, base)
    rid = await services.start_run(pool, sid, "coverage", {})
    monkeypatch.setattr(analysis, "FINDINGS_COPY", copy)
    monkeypatch.setattr(analysis, "MAX_PAGES_PER_FIX", 20)
    monkeypatch.setattr(analysis, "FINDINGS_BATCH", 7)  # several COPY rounds
    summary = await analysis.apply(pool, rid, sid, _items(base))
    rows = await pool.fetch("""SELECT f.rule, replace(fd.page_url, $2, 'BASE') AS page_url, replace(fd.subject, $2, 'BASE') AS subject,
                                      fd.evidence::text AS ev, fd.source
                                 FROM findings fd JOIN fixes f ON f.id = fd.fix_id WHERE fd.run_id = $1 ORDER BY fd.id""", rid, base)
    counts = await pool.fetch("""SELECT f.rule, c.* FROM fix_counts c JOIN fixes f ON f.id = c.fix_id
                                 WHERE c.run_id = $1 ORDER BY f.rule""", rid)
    strip = lambda r: {k: v for k, v in dict(r).items() if k not in ("fix_id", "run_id", "id", "created_at", "title", "fix_key", "recorded_at")}  # noqa: E731
    # the check's own texts (migration 035) name its example page: compared with the site's address left out, as the rows
    same = lambda r: {**strip(r), "texts": json.dumps(r["texts"], sort_keys=True).replace(base, "BASE")}  # noqa: E731
    return summary, [tuple(r) for r in rows], [same(r) for r in counts]


@pytest.mark.parametrize("cap_mode, stored", [("legacy", 20 + 10 + 20),   # first 20 rows: a colliding pair uses 2
                                              ("pages", 20 + 20 + 20)])   # B8: 20 distinct pages, one row each
def test_copy_path_writes_the_same_findings_in_the_same_order(pg_pool, monkeypatch, cap_mode, stored):
    monkeypatch.setattr(analysis, "FINDINGS_CAP_MODE", cap_mode)

    async def go():
        pool = await pg_pool()
        ws = (await services.create_workspace(pool, "Copy Co", "c@copy.test", "Chen"))["workspace_id"]
        old = await _run(pool, ws, "rowbyrow", False, monkeypatch)
        new = await _run(pool, ws, "copied", True, monkeypatch)
        await pool.close()
        return old, new

    (s_old, r_old, c_old), (s_new, r_new, c_new) = asyncio.run(go())
    assert s_new == s_old
    assert len(r_old) == stored and len(r_new) == len(r_old)        # 20 cap; colliding pairs keep one row
    assert r_new == r_old                                           # row for row, in insertion order
    assert c_new == c_old and c_old                                 # fix counts read back from findings agree
    assert all(c["texts"] != "null" for c in c_old)                 # each count kept its check's texts (035)
    first = [r for r in r_old if r[0].startswith("BROKEN_LINK")][0]
    assert '"status": 404' in first[3]      # legacy: the first of two colliding rows; B8: the smallest evidence (also it)


def test_copy_rolls_back_with_the_rest_of_apply(pg_pool, monkeypatch):
    """A failure after the findings are loaded leaves nothing behind: no fixes, no findings (same transaction)."""
    async def go():
        pool = await pg_pool()
        ws = (await services.create_workspace(pool, "Fail Co", "f@fail.test", "Femi"))["workspace_id"]
        base = "https://failing.example"
        sid = await services.create_site(pool, ws, "failing", base)
        rid = await services.start_run(pool, sid, "coverage", {})
        monkeypatch.setattr(analysis, "FINDINGS_COPY", True)

        async def boom(*a, **k):
            raise RuntimeError("disk full")
        monkeypatch.setattr(analysis, "record_counts", boom)
        with pytest.raises(RuntimeError):
            await analysis.apply(pool, rid, sid, _items(base))
        n_find = await pool.fetchval("SELECT count(*) FROM findings WHERE run_id = $1", rid)
        n_fix = await pool.fetchval("SELECT count(*) FROM fixes WHERE site_id = $1", sid)
        monkeypatch.undo()
        monkeypatch.setattr(analysis, "FINDINGS_COPY", True)
        again = await analysis.apply(pool, rid, sid, _items(base))       # and a retry on a fresh transaction works
        n_after = await pool.fetchval("SELECT count(*) FROM findings WHERE run_id = $1", rid)
        await pool.close()
        return n_find, n_fix, again, n_after

    n_find, n_fix, again, n_after = asyncio.run(go())
    assert (n_find, n_fix) == (0, 0)
    assert again["findings"] == 165 and n_after > 0


def test_running_apply_twice_for_one_check_adds_no_duplicates(pg_pool, monkeypatch):
    """A resumed post-crawl stage may apply the same findings again: ON CONFLICT DO NOTHING keeps one row each."""
    async def go():
        pool = await pg_pool()
        ws = (await services.create_workspace(pool, "Twice Co", "t@twice.test", "Tom"))["workspace_id"]
        base = "https://twice.example"
        sid = await services.create_site(pool, ws, "twice", base)
        rid = await services.start_run(pool, sid, "coverage", {})
        monkeypatch.setattr(analysis, "FINDINGS_COPY", True)
        await analysis.apply(pool, rid, sid, _items(base))
        n1 = await pool.fetchval("SELECT count(*) FROM findings WHERE run_id = $1", rid)
        await analysis.apply(pool, rid, sid, _items(base))
        n2 = await pool.fetchval("SELECT count(*) FROM findings WHERE run_id = $1", rid)
        await pool.close()
        return n1, n2

    n1, n2 = asyncio.run(go())
    assert n1 == n2 and n1 > 0
