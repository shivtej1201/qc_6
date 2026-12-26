"""Design review 9.10: resume from the real persisted SQLite inventory. A worker process killed with SIGKILL in the
middle of a spider crawl, then a new engine instance on the same file: no duplicate rows, no page that was finished
before the kill is fetched again, the page limit holds across the restart, and depths equal the shortest path."""
import asyncio
import os
import sqlite3
import subprocess
import sys
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from spider_site import SpiderSite, page  # noqa: E402
from test_spider import _bfs, make_engine, rows, seed  # noqa: E402

HTML = {"Content-Type": "text/html; charset=utf-8"}
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CHILD = r"""
import asyncio, sys
sys.path[:0] = [{root!r}, {root!r} + "/engine", {root!r} + "/tests"]
from test_spider import make_engine, seed
class S: base = sys.argv[2]
eng = make_engine(sys.argv[1], S, max_pages=int(sys.argv[3]))
eng.flush_interval_sec = 0.05
if sys.argv[4] == "seed":
    seed(eng, S)
asyncio.run(eng.run())
"""


def tree(base):
    """Home -> 8 sections -> 12 items each -> 2 details each (with cross links between sections)."""
    pages = {"/": (200, HTML, page("Home", [(f"/s{i}", f"s{i}") for i in range(8)]))}
    for i in range(8):
        pages[f"/s{i}"] = (200, HTML, page(f"S{i}", [(f"/s{i}/i{j}", "item") for j in range(12)] + [(f"/s{(i + 1) % 8}", "next")]))
        for j in range(12):
            pages[f"/s{i}/i{j}"] = (200, HTML, page(f"I{i}.{j}", [(f"/s{i}/i{j}/d{k}", "d") for k in range(2)]
                                                    + [(f"/s{(i + 3) % 8}/i{j}", "x")]))
            for k in range(2):
                pages[f"/s{i}/i{j}/d{k}"] = (200, HTML, page("D", []))
    return pages


def _completed(db):
    try:
        c = sqlite3.connect(db, timeout=1)
        n = c.execute("SELECT COUNT(*) FROM on_page_source_pages WHERE crawl_state = 'COMPLETED'").fetchone()[0]
        c.close()
        return n
    except sqlite3.Error:
        return 0


def _child(db, site, max_pages, mode):
    return subprocess.Popen([sys.executable, "-c", CHILD.format(root=ROOT), db, site.base, str(max_pages), mode],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@pytest.mark.parametrize("max_pages", [10_000, 150])
def test_sigkill_mid_crawl_then_resume_from_sqlite(tmp_path, max_pages):
    with SpiderSite(sitemap=False, extra=tree, delays={"/s*": 0.02}) as site:
        db = str(tmp_path / "c.db")
        p = _child(db, site, max_pages, "seed")
        t0 = time.time()
        while _completed(db) < 40 and time.time() - t0 < 60 and p.poll() is None:
            time.sleep(0.05)
        assert p.poll() is None, "the crawl finished before it could be killed"
        p.kill()                # no cleanup, no final flush: a crashed worker (SIGKILL on POSIX, TerminateProcess on Windows)
        p.wait()
        r1 = rows(db)
        done1 = {u for u, x in r1.items() if x["state"] == "COMPLETED"}
        assert len(done1) >= 40 and any(x["state"] == "PENDING" for x in r1.values())
        hits1 = {u: site.hits(u[len(site.base):] or "/") for u in done1}

        eng = make_engine(db, site, max_pages=max_pages)  # a new instance reading the persisted inventory only
        stats = asyncio.run(eng.run())
        eng.close()
        r2 = rows(db)
        c = sqlite3.connect(db)
        n, keys, urls = c.execute("SELECT COUNT(*), COUNT(DISTINCT dedup_key), COUNT(DISTINCT normalized_source_url) "
                                  "FROM on_page_source_pages").fetchone()
        c.close()
        assert n == keys == urls == len(r2)               # no duplicate rows
        assert stats["status"] == "COMPLETED" and stats["counter_reconciliation"]["passed"]
        assert all(x["state"] != "PENDING" for x in r2.values())
        for u in done1:                                   # finished before the kill: not fetched again
            assert site.hits(u[len(site.base):] or "/") == hits1[u], u
        if max_pages < 10_000:
            assert n == max_pages                         # the limit holds across the restart
        else:
            assert n == 1 + 8 + 96 + 192                  # every page of the site, once
            assert {u: v["depth"] for u, v in r2.items()} == _bfs(db, site.base)
        acc = stats["accounting"]
        assert acc["urls_discovered"] == n and acc["accounting_ok"] and acc["admitted_links_ok"]


def test_pause_and_resume_keeps_the_page_limit(tmp_path):
    """Admission after a resume counts the persisted rows (not a counter that restarted at zero)."""
    with SpiderSite(sitemap=False, extra=tree) as site:
        db = str(tmp_path / "c.db")
        eng = make_engine(db, site, max_pages=60)
        seed(eng, site)
        asyncio.run(eng.run(max_source_pages_this_run=12))
        eng.close()
        assert len(rows(db)) <= 60
        for _ in range(3):                                # several pauses
            eng = make_engine(db, site, max_pages=60)
            asyncio.run(eng.run(max_source_pages_this_run=15))
            eng.close()
        eng = make_engine(db, site, max_pages=60)
        stats = asyncio.run(eng.run())
        eng.close()
        r = rows(db)
        assert len(r) == 60 and stats["spider"]["inventory_rows"] == 60
        assert all(x["state"] == "COMPLETED" for x in r.values())
        assert all(site.hits(u[len(site.base):] or "/") == 1 for u in r)
