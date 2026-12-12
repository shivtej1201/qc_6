"""Phase 1 spider mode in the V5 OnPageAuditEngine: internal links become audited source pages, with crawl depth,
duplicate prevention, scope / robots / external / non-page filtering, redirects that don't add depth, and
pause / resume / crash recovery without duplicate rows or refetching finished pages."""
import asyncio
import os
import sqlite3

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from spider_site import SpiderSite  # noqa: E402
from qcv5.crawler.on_page_audit_engine import OnPageAuditEngine  # noqa: E402


def make_engine(db, site, max_depth=None, max_pages=1000, scope_skip=True, job="J1"):
    eng = OnPageAuditEngine(db_path=db, job_id=job, allow_local=True, primary_domain="127.0.0.1",
                            target_rps=200, min_rps=50, max_rps=400, audit_images=False, probe_url=None)
    eng.spider = True
    eng.spider_max_depth = max_depth
    eng.spider_max_pages = max_pages
    eng.spider_hosts = {"127.0.0.1"}
    if scope_skip:
        eng.spider_filter = lambda u: "scope" if "/skip/" in u else None
    from qc6.url_lists import dedup_key
    eng.spider_key = dedup_key
    return eng


def seed(eng, site, urls=("/",), source="homepage"):
    eng.initialize_inventory([{"url": site.base + u, "normalized_url": site.base + u, "crawl_depth": 0,
                               "discovery_source": source} for u in urls])


def rows(db, job="J1"):
    c = sqlite3.connect(db)
    out = {r[0]: {"state": r[1], "depth": r[2], "source": r[3], "from": r[4], "status": r[5], "robots": r[6]}
           for r in c.execute("SELECT normalized_source_url, crawl_state, crawl_depth, discovery_source, discovered_from, "
                              "http_status, robots_status FROM on_page_source_pages WHERE job_id = ?", (job,))}
    c.close()
    return out


def crawl(site, tmp_path, **kw):
    db = str(tmp_path / "c.db")
    eng = make_engine(db, site, **kw)
    seed(eng, site)
    stats = asyncio.run(eng.run())
    eng.close()
    return db, stats, eng


def test_spider_discovers_and_audits_link_only_pages(tmp_path):
    with SpiderSite() as site:
        db, stats, eng = crawl(site, tmp_path)
        r = rows(db)
        b = site.base
        # home links to three pages; they link further; every one is a fetched + parsed page, not just a link check
        for u in ("/a", "/b", "/c", "/b/one", "/a/deep", "/a/deep/deeper", "/a/deep/deeper/deepest", "/from-redirect"):
            assert r[b + u]["state"] == "COMPLETED", u
            assert r[b + u]["source"] == "link"
        c = sqlite3.connect(db)
        parsed = {x[0] for x in c.execute("SELECT source_page_url FROM on_page_seo_pages")}
        assert {b + "/a/deep/deeper/deepest", b + "/c", b + "/b/one"} <= parsed
        assert stats["status"] == "COMPLETED"
        assert stats["counter_reconciliation"]["passed"], stats["counter_reconciliation"]
        assert stats["source_pages_total"] == len(r)


def test_crawl_depth_and_relative_urls(tmp_path):
    with SpiderSite() as site:
        db, stats, _ = crawl(site, tmp_path)
        r, b = rows(db), site.base
        assert r[b + "/"]["depth"] == 0 and r[b + "/"]["source"] == "homepage"
        assert r[b + "/a"]["depth"] == 1 and r[b + "/b"]["depth"] == 1 and r[b + "/c"]["depth"] == 1
        assert r[b + "/a/deep"]["depth"] == 2                       # "a/deep" resolved against /a
        assert r[b + "/a/deep"]["from"] == b + "/a"
        assert r[b + "/a/deep/deeper"]["depth"] == 3
        # /c is linked from home (depth 1) and from /b (depth 2): one row at the smaller depth, fetched once as a page
        # (the second request is the hop of /redirect-page, a 302 to /c)
        assert site.hits("/c") == 2 and r[b + "/redirect-page"]["status"] == 200


def test_redirect_does_not_add_depth(tmp_path):
    with SpiderSite() as site:
        db, _, _ = crawl(site, tmp_path)
        r, b = rows(db), site.base
        assert r[b + "/moved"]["depth"] == 1 and r[b + "/moved"]["status"] == 200   # followed to /b2
        assert r[b + "/from-redirect"]["depth"] == 2                                  # /moved (1) -> hop -> link (2)


def test_duplicates_external_fragments_schemes_and_files_are_not_crawled(tmp_path):
    with SpiderSite() as site:
        db, stats, _ = crawl(site, tmp_path)
        r, b = rows(db), site.base
        assert site.hits("/a") == 1                       # /a, /a#top and /a?utm_source=x are one page
        assert not any("#" in u or "utm_source" in u for u in r)
        # every link on a crawled page still gets its link status check (link validation stays separate from
        # page crawling), but none of these becomes a page of the inventory
        assert not any(u.startswith(("mailto:", "tel:", "javascript:")) for u in r)
        assert not any("elsewhere.example" in u for u in r)
        assert b + "/file.pdf" not in r                   # a file, not a page
        assert b + "/hidden" not in r                     # rel=nofollow: link checked, not crawled
        sp = stats["spider"]
        assert sp["rejected"]["external"] >= 1 and sp["rejected"]["not_a_page"] >= 1
        assert len(r) == len(set(r))


def test_scope_and_robots_excluded_urls_are_never_requested(tmp_path):
    with SpiderSite() as site:
        db, stats, _ = crawl(site, tmp_path)
        r, b = rows(db), site.base
        assert site.hits("/skip/x") == 0 and b + "/skip/x" not in r     # outside the crawl scope: no request at all
        assert site.hits("/private/x") == 0                # disallowed by robots.txt: recorded, not requested
        assert r[b + "/private/x"]["state"] == "BLOCKED" and r[b + "/private/x"]["robots"] == "DISALLOWED"
        assert stats["spider"]["rejected"]["scope"] >= 1 and stats["spider"]["robots_blocked"] == 1   # admitted, not requested


def test_pages_beyond_max_depth_are_not_fetched(tmp_path):
    with SpiderSite() as site:
        db, stats, _ = crawl(site, tmp_path, max_depth=2)
        r, b = rows(db), site.base
        assert r[b + "/a/deep"]["state"] == "COMPLETED"
        # /a/deep/deeper (depth 3) is a link ON a crawled depth-2 page: it gets that page's link status check, once,
        # but is never fetched as a page (not in the inventory, not parsed, its own links never seen)
        assert b + "/a/deep/deeper" not in r and site.hits("/a/deep/deeper") <= 1
        assert site.hits("/a/deep/deeper/deepest") == 0
        c = sqlite3.connect(db)
        assert not c.execute("SELECT 1 FROM on_page_seo_pages WHERE source_page_url LIKE '%/deeper%'").fetchall()
        assert max(x["depth"] for x in r.values()) == 2
        assert stats["spider"]["pages_not_followed"]["page_at_max_depth"] >= 1


def test_depth_zero_crawls_only_the_seed(tmp_path):
    with SpiderSite() as site:
        db, _, _ = crawl(site, tmp_path, max_depth=0)
        assert list(rows(db)) == [site.base + "/"]


def test_page_limit_counts_seeds_and_discovered(tmp_path):
    with SpiderSite() as site:
        db, stats, _ = crawl(site, tmp_path, max_pages=4)
        assert len(rows(db)) == 4
        assert stats["spider"]["rejected"]["limit"] >= 1


def test_sitemap_and_spider_find_the_same_url_once(tmp_path):
    with SpiderSite() as site:
        db = str(tmp_path / "c.db")
        eng = make_engine(db, site)
        seed(eng, site, ["/"], "homepage")
        eng.initialize_inventory([])                      # idempotent
        eng.close()
        c = sqlite3.connect(db)
        c.execute("INSERT INTO on_page_source_pages (job_id, source_page_url, source_page_id, normalized_source_url, "
                  "crawl_depth, discovery_source) VALUES ('J1', ?, 'SRC_000002', ?, 0, 'sitemap')", (site.base + "/b",) * 2)
        c.commit(); c.close()
        eng = make_engine(db, site)
        stats = asyncio.run(eng.run())
        eng.close()
        r = rows(db)
        assert r[site.base + "/b"]["source"] == "sitemap" and r[site.base + "/b"]["depth"] == 0
        assert site.hits("/b") == 1
        assert stats["counter_reconciliation"]["passed"]


def test_spider_off_keeps_sitemap_only_behaviour(tmp_path):
    with SpiderSite() as site:
        db = str(tmp_path / "c.db")
        eng = make_engine(db, site)
        eng.spider = False
        seed(eng, site, ["/", "/b"], "sitemap")
        asyncio.run(eng.run())
        eng.close()
        assert set(rows(db)) == {site.base + "/", site.base + "/b"}
        assert site.hits("/a/deep") == 0


def test_pause_and_resume_during_discovery_keeps_depth_and_fetches_nothing_twice(tmp_path):
    with SpiderSite() as site:
        db = str(tmp_path / "c.db")
        eng = make_engine(db, site)
        seed(eng, site)
        asyncio.run(eng.run(max_source_pages_this_run=3))  # stops after 3 pages, like a pause at a checkpoint
        eng.close()
        r1 = rows(db)
        done1 = {u for u, x in r1.items() if x["state"] == "COMPLETED"}
        assert len(done1) == 3 and any(x["state"] == "PENDING" for x in r1.values())
        before = list(site.requests)
        eng = make_engine(db, site)
        stats = asyncio.run(eng.run())
        eng.close()
        r2 = rows(db)
        assert stats["status"] == "COMPLETED" and stats["counter_reconciliation"]["passed"]
        for u in done1:                                   # finished pages are not fetched again
            path = u[len(site.base):] or "/"
            assert site.hits(path) == before.count(path) or path == "/robots.txt"
        for u, x in r1.items():                           # depth survives the pause
            assert r2[u]["depth"] == x["depth"]
        assert r2[site.base + "/a/deep/deeper/deepest"]["depth"] == 4


def test_crash_before_flush_recovers_without_duplicates(tmp_path, monkeypatch):
    """The writer dies after a few pages: their discovered children were never written separately from them, so a
    restart fetches only unfinished pages and the inventory has no duplicates."""
    with SpiderSite() as site:
        db = str(tmp_path / "c.db")
        eng = make_engine(db, site)
        seed(eng, site)
        eng.flush_interval_sec = 0.01                     # commit page by page until the "crash"
        orig = OnPageAuditEngine._flush_pipeline_sync

        def dying(self, src_updates, *a, **k):
            if any(int((self._spider_unfetched.get(su["source_page_url"]) or {}).get("crawl_depth") or 0) >= 2
                   or su["source_page_url"].count("/") >= 4 for su in src_updates):
                raise sqlite3.OperationalError("simulated crash")       # the process dies before this commit
            return orig(self, src_updates, *a, **k)
        monkeypatch.setattr(OnPageAuditEngine, "_flush_pipeline_sync", dying)
        try:
            asyncio.run(eng.run())
        except BaseException:                             # noqa: BLE001  the run is aborted, like a killed worker
            pass
        try:
            eng.close()
        except Exception:
            pass
        monkeypatch.setattr(OnPageAuditEngine, "_flush_pipeline_sync", orig)
        r1 = rows(db)
        done1 = {u for u, x in r1.items() if x["state"] != "PENDING"}
        assert any(x["state"] == "PENDING" for x in r1.values())          # the crash left unfinished work
        eng = make_engine(db, site)
        before = {u: site.hits(u[len(site.base):] or "/") for u in done1}
        stats = asyncio.run(eng.run())
        eng.close()
        r2 = rows(db)
        assert stats["status"] == "COMPLETED" and stats["counter_reconciliation"]["passed"]
        c = sqlite3.connect(db)
        n, d = c.execute("SELECT COUNT(*), COUNT(DISTINCT normalized_source_url) FROM on_page_source_pages").fetchone()
        assert n == d
        for u, h in before.items():                      # finished pages are not fetched again (redirect targets
            path = u[len(site.base):] or "/"              # /c and /b2 are also requested as hops of other pages)
            if path not in ("/c", "/b2"):
                assert site.hits(path) == h, path
        assert r2[site.base + "/a/deep/deeper/deepest"]["state"] == "COMPLETED"
