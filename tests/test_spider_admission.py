"""Phase 1 design review 9.3 / 9.5: atomic URL admission. Concurrent parse workers never exceed max_pages and never
insert two rows for one page; the SQLite unique index on dedup_key backs the in-memory admission; the spider's own
memory per URL stays bounded."""
import asyncio
import os
import random
import sqlite3

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from spider_site import SpiderSite, page  # noqa: E402
from qcv5.crawler.on_page_audit_engine import OnPageAuditEngine  # noqa: E402
from test_spider import make_engine, seed  # noqa: E402

HTML = {"Content-Type": "text/html; charset=utf-8"}


def hub_site(seed_no: int):
    """60 hub pages, each linking to 150 leaf pages drawn from a shared pool of 2,000 (heavy overlap)."""
    rnd = random.Random(seed_no)

    def extra(base):
        pages = {"/": (200, HTML, page("Home", [(f"/h/{i}", f"hub {i}") for i in range(60)]))}
        for i in range(60):
            leaves = rnd.sample(range(2000), 150)
            pages[f"/h/{i}"] = (200, HTML, page(f"Hub {i}", [(f"/p/{n}", f"leaf {n}") for n in leaves]))
        for n in range(2000):
            pages[f"/p/{n}"] = (200, HTML, page(f"Leaf {n}", []))
        return pages
    return extra


@pytest.mark.parametrize("run", range(5))
def test_concurrent_discovery_never_exceeds_max_pages(tmp_path, run):
    rnd = random.Random(1000 + run)
    with SpiderSite(extra=hub_site(run), delays={"/h/*": lambda: rnd.uniform(0, 0.03),
                                                 "/p/*": lambda: rnd.uniform(0, 0.03)}) as site:
        db = str(tmp_path / "c.db")
        eng = make_engine(db, site, max_pages=137)
        eng.source_concurrency = 8
        assert eng.parse_workers > 1                      # parse workers really run concurrently
        seed(eng, site)
        stats = asyncio.run(eng.run())
        eng.close()
        c = sqlite3.connect(db)
        n, keys, urls = c.execute("SELECT COUNT(*), COUNT(DISTINCT dedup_key), COUNT(DISTINCT normalized_source_url) "
                                  "FROM on_page_source_pages WHERE job_id = 'J1'").fetchone()
        c.close()
        sp = stats["spider"]
        assert n == 137 and keys == 137 and urls == 137
        assert sp["inventory_rows"] == 137 and sp["admission_conflicts"] == 0
        assert sp["rejected"]["limit"] > 0                # the limit was really contended
        assert stats["source_pages_total"] == 137 and stats["counter_reconciliation"]["passed"]
        assert stats["accounting"]["accounting_ok"] and stats["accounting"]["admitted_links_ok"]
        for p in {r for r in site.requests if r.startswith(("/p/", "/h/"))}:
            assert site.hits(p) == 1, p                   # a page fetch OR a link check, never both, never twice


def test_unique_index_rejects_duplicate_dedup_key(tmp_path):
    """If the in-memory admission were ever wrong, the database still keeps one row per key; the slot is released,
    the conflict is counted and the second URL is never fed."""
    with SpiderSite() as site:
        db = str(tmp_path / "c.db")
        eng = make_engine(db, site)
        seed(eng, site)
        eng.conn = eng.conn or eng._connect_db()
        eng._spider_load()
        a = eng._admit("k-same", site.base + "/x1", 1, site.base + "/")
        eng._spider_keys.pop("k-same")                    # simulate broken bookkeeping: admit the key twice
        b = eng._admit("k-same", site.base + "/x2", 1, site.base + "/")
        assert a and b and eng._spider_rows == 3
        feed = [{"source_page_url": r["normalized_source_url"], "normalized_source_url": r["normalized_source_url"],
                 "source_page_id": r["source_page_id"], "crawl_depth": 1} for r in (a, b)]
        eng._spider_uncommitted = 2
        with eng.conn:
            eng._write_spider_parts([{"_spider": [a, b], "_spider_feed": feed}])
        eng._spider_after_flush()
        n = eng.conn.execute("SELECT COUNT(*) FROM on_page_source_pages WHERE dedup_key = 'k-same'").fetchone()[0]
        assert n == 1
        assert eng._spider_rows == 2 and eng._spider_stats["admission_conflicts"] == 1
        assert [it["normalized_source_url"] for _, _, it in eng._spider_heap] == [site.base + "/x1"]
        assert eng._spider_uncommitted == 0
        eng.close()


def test_variants_share_one_slot(tmp_path):
    def extra(base):
        return {"/": (200, HTML, page("Home", [("/v", "v"), ("/v?utm_source=x", "t"), ("/v#top", "f"),
                                              ("/q?b=2&a=1", "q1"), ("/q?a=1&b=2", "q2"), (f"{base}/v", "abs")]))}
    with SpiderSite(extra=extra) as site:
        db = str(tmp_path / "c.db")
        eng = make_engine(db, site)
        seed(eng, site)
        stats = asyncio.run(eng.run())
        eng.close()
        c = sqlite3.connect(db)
        urls = [r[0][len(site.base):] for r in c.execute(
            "SELECT normalized_source_url FROM on_page_source_pages WHERE discovery_source = 'link'")]
        c.close()
        assert sorted(u.split("?")[0] for u in urls) == ["/q", "/v"]
        # the parser already collapses same-page variants; whatever reaches admission as a repeat is a duplicate
        assert stats["spider"]["admitted"] == 2 and stats["spider"]["rejected"]["duplicate"] >= 1


def test_memory_per_url_bounded(tmp_path):
    """Guard against per-URL object bloat in the spider's structures (actual numbers: benchmarks)."""
    with SpiderSite() as site:
        db = str(tmp_path / "c.db")
        eng = make_engine(db, site, max_pages=100_000)
        seed(eng, site)
        eng.conn = eng.conn or eng._connect_db()
        eng._spider_load()
        for i in range(20_000):
            u = f"{site.base}/catalogue/category-{i % 400}/product-name-number-{i}?colour=blue"
            assert eng._admit(eng._spider_key_of(u), u, 1 + i % 5, site.base + "/") is not None
        per_url = eng.spider_memory_bytes() / len(eng._spider_keys)
        assert per_url < 1024, per_url
        eng.close()
