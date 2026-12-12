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


HTML = {"Content-Type": "text/html; charset=utf-8"}


def _shortcut_site(base):
    from spider_site import page
    return {"/": (200, HTML, page("Home", [("/fast1", "fast"), ("/slow", "slow")])),
            "/fast1": (200, HTML, page("F1", [("/fast2", "f2")])),
            "/fast2": (200, HTML, page("F2", [("/deep-first", "deep")])),
            "/slow": (200, HTML, page("Slow", [("/deep-first", "deep")])),
            "/deep-first": (200, HTML, page("Deep first", [("/deep-child", "child")])),
            "/deep-child": (200, HTML, page("Deep child", []))}


def test_shorter_path_found_after_fetch_lowers_depth_without_refetch(tmp_path):
    """Design review correction 4: /deep-first is fetched at depth 3 (home -> fast1 -> fast2) before the slow page
    reveals a depth-2 path. Its stored depth drops to 2 without a second request, and /deep-child, which was beyond
    max_depth at depth 4, becomes depth 3 and is crawled by the final depth pass."""
    with SpiderSite(sitemap=False, extra=_shortcut_site, delays={"/slow": 2.0}) as site:
        db = str(tmp_path / "c.db")
        eng = make_engine(db, site, max_depth=3)
        eng.flush_interval_sec = 0.05
        seed(eng, site)
        stats = asyncio.run(eng.run())
        eng.close()
        r, b = rows(db), site.base
        assert r[b + "/deep-first"]["depth"] == 2 and r[b + "/deep-first"]["state"] == "COMPLETED"
        assert site.hits("/deep-first") == 1
        assert r[b + "/deep-child"]["depth"] == 3 and r[b + "/deep-child"]["state"] == "COMPLETED"
        # one link-status check while it was beyond max_depth, then one page fetch once the depth pass admitted it
        assert site.hits("/deep-child") <= 2
        c = sqlite3.connect(db)
        assert c.execute("SELECT COUNT(*) FROM on_page_seo_pages WHERE source_page_url = ?",
                         (b + "/deep-child",)).fetchone()[0] == 1
        c.close()
        sp = stats["spider"]
        assert sp["depth_corrections"] >= 1 and sp["admitted_by_depth_pass"] == 1
        assert stats["counter_reconciliation"]["passed"]


def _bfs(db, base, job="J1"):
    """Independent shortest-path depths over the persisted link graph from the seeds, through crawled 2xx pages."""
    c = sqlite3.connect(db)
    src = {u: (s, st) for u, s, st in c.execute(
        "SELECT normalized_source_url, discovery_source, http_status FROM on_page_source_pages WHERE job_id = ?", (job,))}
    edges = {}
    for a, z in c.execute("SELECT source_page_url, normalized_found_url FROM on_page_link_relationships "
                          "WHERE job_id = ? AND UPPER(found_url_scope) = 'INTERNAL'", (job,)):
        edges.setdefault(a, set()).add(z)
    c.close()
    depth = {u: 0 for u, (s, _) in src.items() if s != "link"}
    frontier = list(depth)
    while frontier:
        nxt = []
        for u in frontier:
            if not (src.get(u) and src[u][1] and 200 <= src[u][1] < 300):
                continue
            for v in edges.get(u, ()):
                if v in src and v not in depth:
                    depth[v] = depth[u] + 1
                    nxt.append(v)
        frontier = nxt
    return depth


def test_final_depths_match_independent_bfs(tmp_path):
    with SpiderSite(extra=lambda base: {**_shortcut_site(base), "/": (200, HTML, __import__("spider_site").page(
            "Home", [("/fast1", "fast"), ("/slow", "slow"), ("/a", "a"), ("/b", "b")]))},
            delays={"/slow": 1.0, "/b": 0.5}) as site:
        db = str(tmp_path / "c.db")
        eng = make_engine(db, site, max_depth=4)
        eng.flush_interval_sec = 0.05
        seed(eng, site)
        asyncio.run(eng.run())
        eng.close()
        expected = _bfs(db, site.base)
        got = {u: v["depth"] for u, v in rows(db).items() if u in expected}
        assert got == expected
        assert len(got) > 10


def test_accounting_blocked_failed_and_pending(tmp_path):
    """discovered = pending + blocked + fetched, with robots-blocked, 404/500 and not-yet-fetched pages present."""
    with SpiderSite() as site:
        db = str(tmp_path / "c.db")
        eng = make_engine(db, site)
        seed(eng, site)
        asyncio.run(eng.run(max_source_pages_this_run=6))
        c = sqlite3.connect(db)
        from qcv5.crawler.on_page_audit_engine import crawl_figures
        part = crawl_figures(c, "J1")
        c.close()
        assert part["pages_pending"] > 0 and part["pages_blocked"] == 1
        assert part["urls_discovered"] == part["pages_pending"] + part["pages_blocked"] + part["pages_fetched"]
        eng.close()
        eng = make_engine(db, site)
        stats = asyncio.run(eng.run())
        eng.close()
        acc = stats["accounting"]
        assert acc["pages_pending"] == 0 and acc["pages_blocked"] == 1
        assert acc["pages_http_error"] >= 2                         # /gone 404 and /oops 500
        assert acc["urls_discovered"] == acc["pages_blocked"] + acc["pages_fetched"]
        assert acc["urls_discovered"] == len(rows(db)) == stats["spider"]["inventory_rows"]
        assert acc["accounting_ok"] and acc["admitted_links_ok"]
        assert site.hits("/private/x") == 0


def _edge_site(base):
    from spider_site import page
    return {"/": (200, HTML, page("Home", [("/loop-a", "loop"), ("/busy", "busy"), ("/chain1", "chain"),
                                          ("https://elsewhere.example/x", "ext"), ("/ok", "ok")])),
            "/loop-a": (301, {"Location": "/loop-b"}, ""), "/loop-b": (301, {"Location": "/loop-a"}, ""),
            "/busy": (429, {"Content-Type": "text/html", "Retry-After": "0"}, "<h1>slow down</h1>"),
            "/chain1": (301, {"Location": "/chain2"}, ""), "/chain2": (302, {"Location": "/ok"}, ""),
            "/ok": (200, HTML, page("OK", []))}


def test_redirect_loop_chain_and_429_in_a_real_crawl(tmp_path):
    """A redirect loop is a confirmed answer (crawled / REDIRECT with loop), a chain keeps its hops, a 429 is a failed
    fetch (unknown), an external link is never crawled; the accounting adds up."""
    from qc6 import indexability as IX
    from qcv5.crawler.on_page_audit_engine import crawl_figures
    with SpiderSite(sitemap=False, extra=_edge_site) as site:
        db, stats, _ = crawl(site, tmp_path)
        b = site.base
        c = sqlite3.connect(db)
        c.row_factory = sqlite3.Row
        got = {r["normalized_source_url"][len(b):]: r for r in c.execute(
            "SELECT normalized_source_url, source_page_url AS url, final_url, crawl_state, http_status, initial_http_status,"
            " redirect_count, redirect_chain, robots_status, error_type, waf_status, content_type"
            " FROM on_page_source_pages WHERE job_id = 'J1'")}
        fig = crawl_figures(c, "J1")
        c.close()
        loop = IX.from_row(dict(got["/loop-a"]))
        assert (loop.status, loop.reason, loop.crawlability) == ("non_indexable", "REDIRECT", "crawled"), loop
        assert loop.details.get("loop") is True
        busy = IX.from_row(dict(got["/busy"]))
        assert (busy.status, busy.reason, busy.crawlability) == ("unknown", "CRAWL_FAILED", "fetch_failed"), busy
        chain = IX.from_row(dict(got["/chain1"]))
        assert chain.reason == "REDIRECT" and chain.details["hops"] == 2 and len(chain.details["chain"]) >= 2
        assert not any("elsewhere" in u for u in got)
        assert fig["pages_failed"] >= 1 and fig["accounting_ok"]
        assert fig["urls_discovered"] == len(got) == fig["pages_pending"] + fig["pages_blocked"] + fig["pages_fetched"]
        assert stats["counter_reconciliation"]["passed"]


def test_legacy_file_without_dedup_keys_and_duplicate_rows_resumes_safely(tmp_path):
    """Older working files have no dedup_key (and may hold two variants of one page). The back-fill keys the first row
    of each key, leaves the later duplicate unkeyed instead of failing on the unique index, and the crawl completes
    with no new duplicate."""
    with SpiderSite() as site:
        db = str(tmp_path / "c.db")
        eng = make_engine(db, site)
        seed(eng, site, urls=("/", "/c", "/c?utm_source=old"), source="sitemap")
        eng.close()
        c = sqlite3.connect(db)
        c.execute("UPDATE on_page_source_pages SET dedup_key = ''")          # what an older file looks like
        c.commit()
        c.close()
        eng = make_engine(db, site)
        stats = asyncio.run(eng.run())
        eng.close()
        c = sqlite3.connect(db)
        keyed = c.execute("SELECT COUNT(*), COUNT(DISTINCT dedup_key) FROM on_page_source_pages "
                          "WHERE dedup_key <> ''").fetchone()
        blank = c.execute("SELECT normalized_source_url FROM on_page_source_pages WHERE dedup_key = ''").fetchall()
        n = c.execute("SELECT COUNT(*) FROM on_page_source_pages").fetchone()[0]
        c.close()
        assert keyed[0] == keyed[1]                                          # no key twice
        assert len(blank) <= 1                                              # at most the legacy duplicate stays unkeyed
        assert stats["status"] == "COMPLETED" and stats["counter_reconciliation"]["passed"]
        assert n == stats["spider"]["inventory_rows"]
        assert site.hits("/c") <= 2                                         # the two legacy rows, never a third fetch
