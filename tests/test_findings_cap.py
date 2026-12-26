"""B8: which findings a capped fix stores must not depend on crawl order, and duplicates must not use up the cap.

Before B8 analysis.apply stored the first QC6_MAX_PAGES_PER_FIX rows of a fix in crawl-completion order, before
ON CONFLICT removed duplicate (page, subject) rows: two checks of the same site stored different example pages, and a
page that gave the same row three times took three slots. Every expected value below comes from the synthetic input.
"""
import asyncio
import os
import random

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import services  # noqa: E402
from qc6.workers import analysis  # noqa: E402
from qc6.workers.analysis import Item, stored_rows  # noqa: E402

BASE = "https://cap.example.com"


def _items(urls, rule="TITLE_MISSING", copies=1, subject=""):
    """`copies` identical rows per page, as a page reached by several links or parse paths gives them."""
    return [Item(rule, u, "coverage", None, subject) for u in urls for _ in range(copies)]


def _key(rows):
    return sorted((r.page_url, r.subject, repr(sorted(r.evidence.items())), r.source) for r in rows)


# ------------------------------------------------------------------ the selection itself (no database)
def test_same_rows_in_any_order_store_the_same_set(monkeypatch):
    monkeypatch.setattr(analysis, "MAX_PAGES_PER_FIX", 5)
    rows = _items([f"{BASE}/p/{i:02d}" for i in range(12)], copies=3)
    picks = []
    for seed in (1, 2, 3):
        shuffled = rows[:]
        random.Random(seed).shuffle(shuffled)
        picks.append(_key(stored_rows(shuffled)))
    assert picks[0] == picks[1] == picks[2]
    assert [p for p, *_ in picks[0]] == [f"{BASE}/p/{i:02d}" for i in range(5)]      # first 5 addresses, one row each


def test_duplicates_do_not_use_up_the_cap(monkeypatch):
    monkeypatch.setattr(analysis, "MAX_PAGES_PER_FIX", 4)
    out = stored_rows(_items([f"{BASE}/a", f"{BASE}/b", f"{BASE}/c"], copies=3))
    assert sorted(r.page_url for r in out) == [f"{BASE}/a", f"{BASE}/b", f"{BASE}/c"]  # 9 rows, 3 pages: all 3 kept


def test_a_page_keeps_every_subject_and_the_cap_counts_pages(monkeypatch):
    """A fix with subjects (broken link targets …) keeps one row per (page, subject); the cap counts distinct pages."""
    monkeypatch.setattr(analysis, "MAX_PAGES_PER_FIX", 2)
    rows = [Item("BROKEN_LINK", f"{BASE}/{p}", "coverage", None, s) for p in ("z", "a", "m") for s in ("t1", "t2", "t1")]
    out = stored_rows(rows)
    assert sorted((r.page_url, r.subject) for r in out) == [(f"{BASE}/a", "t1"), (f"{BASE}/a", "t2"),
                                                           (f"{BASE}/m", "t1"), (f"{BASE}/m", "t2")]


def test_differing_evidence_for_one_page_is_chosen_by_value_not_by_order(monkeypatch):
    monkeypatch.setattr(analysis, "MAX_PAGES_PER_FIX", 10)
    a = Item("TITLE_MISSING", f"{BASE}/x", "coverage", None, "", evidence={"n": 2})
    b = Item("TITLE_MISSING", f"{BASE}/x", "coverage", None, "", evidence={"n": 1})
    assert stored_rows([a, b])[0].evidence == stored_rows([b, a])[0].evidence == {"n": 1}


def test_below_the_cap_rows_keep_their_found_order(monkeypatch):
    monkeypatch.setattr(analysis, "MAX_PAGES_PER_FIX", 100)
    urls = [f"{BASE}/q/{i}" for i in (5, 1, 9, 3)]
    assert [r.page_url for r in stored_rows(_items(urls, copies=2))] == urls


def test_legacy_mode_is_the_old_slice(monkeypatch):
    monkeypatch.setattr(analysis, "MAX_PAGES_PER_FIX", 4)
    monkeypatch.setattr(analysis, "FINDINGS_CAP_MODE", "legacy")
    rows = _items([f"{BASE}/c", f"{BASE}/a", f"{BASE}/b"], copies=3)
    assert stored_rows(rows) == rows[:4]


# ------------------------------------------------------------------ through analysis.apply, PostgreSQL
@pytest.fixture
def db(pg_pool):
    def run(fn):
        async def main():
            pool = await pg_pool()
            try:
                return await fn(pool)
            finally:
                await pool.close()
        return asyncio.run(main())
    return run


async def _site_run(pool, name):
    ws = await services.create_workspace(pool, name, f"{name.lower()}@cap.test", name)
    sid = await services.create_site(pool, ws["workspace_id"], name, BASE, {})
    rid = await pool.fetchval("INSERT INTO runs (site_id, kind, status, started_at, finished_at, options) "
                              "VALUES ($1,'coverage','completed',now(),now(),'{}') RETURNING id", sid)
    return sid, rid


async def _stored(pool, rid, rule):
    fid = await pool.fetchval("SELECT f.id FROM fixes f JOIN runs r ON r.site_id = f.site_id WHERE r.id = $1 AND f.rule = $2",
                              rid, rule)
    pages = [r["page_url"] for r in await pool.fetch(
        "SELECT page_url FROM findings WHERE run_id = $1 AND fix_id = $2 ORDER BY page_url, subject", rid, fid)]
    c = await pool.fetchrow("SELECT pages_found, pages_counted, examples_stored FROM fix_counts WHERE run_id = $1 AND fix_id = $2",
                            rid, fid)
    pa = await pool.fetchval("SELECT pages_affected FROM fixes WHERE id = $1", fid)
    return pages, dict(c), pa


def test_three_crawl_orders_store_the_same_findings_at_the_real_cap(db):
    """Above the production cap (20,000): 21,500 pages, each giving its row 3 times (64,500 rows, as ENV_URL_DEV did),
    fed in three different orders. Before B8 the first 20,000 rows were 6,667-ish pages and differed per order."""
    assert analysis.MAX_PAGES_PER_FIX == 20000
    urls = [f"{BASE}/page/{i:05d}" for i in range(21500)]
    rows = _items(urls, rule="SCHEMA_MISSING", copies=3)
    orders = [rows, rows[::-1], random.Random(7).sample(rows, len(rows))]

    async def body(pool):
        out = []
        for n, items in enumerate(orders):
            sid, rid = await _site_run(pool, f"Cap{n}")
            await analysis.apply(pool, rid, sid, items, checked=21500)
            out.append(await _stored(pool, rid, "SCHEMA_MISSING"))
        return out
    res = db(body)
    expect = sorted(urls)[:20000]
    for pages, counts, pages_affected in res:
        assert pages == expect                                   # the same 20,000 distinct pages, whatever the order
        assert counts == {"pages_found": 21500, "pages_counted": 21500, "examples_stored": 20000}
        assert pages_affected == 21500                           # the score input is the true count, as before


def test_legacy_mode_through_apply_keeps_the_old_behaviour(db, monkeypatch):
    """Rollback switch: QC6_FINDINGS_CAP_MODE=legacy stores the first rows in found order, duplicates included."""
    monkeypatch.setattr(analysis, "MAX_PAGES_PER_FIX", 6)
    monkeypatch.setattr(analysis, "FINDINGS_CAP_MODE", "legacy")
    urls = [f"{BASE}/l/{c}" for c in "fedcba"]

    async def body(pool):
        sid, rid = await _site_run(pool, "Legacy")
        await analysis.apply(pool, rid, sid, _items(urls, copies=3), checked=6)
        return await _stored(pool, rid, "TITLE_MISSING")
    pages, counts, _ = db(body)
    assert pages == sorted(urls[:2])                             # 6 rows = 2 pages × 3 copies, in found order
    assert counts["examples_stored"] == 2 and counts["pages_found"] == 6
