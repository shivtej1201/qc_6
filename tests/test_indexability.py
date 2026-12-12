"""Unified page indexability (qc6.indexability): the precedence table, conflicting signals, unknown states, and the
end-to-end path (spider crawl of a site without a sitemap, spider on -> pages table -> inventory filters / report)."""
import asyncio
import os

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import indexability as IX  # noqa: E402

U = "https://ex.test/p"


def ev(**kw):
    base = dict(crawl_state="COMPLETED", http_status=200, url=U, final_url=U, robots_status="ALLOWED", parsed=True,
                content_type="text/html; charset=utf-8")
    base.update(kw)
    return IX.evaluate(**base)


@pytest.mark.parametrize("kw, status, reason", [
    ({}, "indexable", "INDEXABLE"),
    ({"canonical": U}, "indexable", "INDEXABLE"),
    ({"meta_robots": "noindex, follow"}, "non_indexable", "NOINDEX_META"),
    ({"meta_robots": "none"}, "non_indexable", "NOINDEX_META"),
    ({"x_robots_tag": "noindex"}, "non_indexable", "NOINDEX_HEADER"),
    ({"x_robots_tag": "googlebot: noindex"}, "non_indexable", "NOINDEX_HEADER"),
    ({"robots_status": "DISALLOWED", "http_status": None, "crawl_state": "BLOCKED", "parsed": False},
     "unknown", "ROBOTS_BLOCKED"),                                   # robots.txt stops crawling, not indexing
    ({"http_status": 404, "parsed": False}, "non_indexable", "NON_200_STATUS"),
    ({"http_status": 401, "parsed": False}, "non_indexable", "NON_200_STATUS"),
    ({"http_status": 403, "parsed": False}, "non_indexable", "NON_200_STATUS"),
    ({"http_status": 410, "parsed": False}, "non_indexable", "NON_200_STATUS"),
    ({"http_status": 500, "parsed": False}, "non_indexable", "NON_200_STATUS"),
    ({"http_status": 503, "parsed": False}, "non_indexable", "NON_200_STATUS"),
    ({"http_status": 204, "parsed": False}, "non_indexable", "NON_200_STATUS"),
    ({"http_status": 206, "parsed": False}, "non_indexable", "NON_200_STATUS"),
    ({"http_status": 429, "parsed": False}, "unknown", "CRAWL_FAILED"),           # rate limited: no answer about the page
    ({"http_status": 302, "initial_http_status": 301, "redirect_count": 20, "error_type": "Redirect Loop", "parsed": False},
     "non_indexable", "REDIRECT"),
    ({"http_status": None, "initial_http_status": 301, "redirect_count": 3, "error_type": "Redirect Loop", "parsed": False},
     "non_indexable", "REDIRECT"),
    ({"initial_http_status": 301, "redirect_count": 1, "final_url": "https://ex.test/q"}, "non_indexable", "REDIRECT"),
    ({"initial_http_status": 302, "redirect_count": 1, "http_status": 404}, "non_indexable", "REDIRECT"),
    ({"canonical": "https://ex.test/other"}, "non_indexable", "CANONICALIZED"),
    ({"canonical": "/other"}, "non_indexable", "CANONICALIZED"),
    ({"canonical": "ftp://x"}, "indexable", "CANONICAL_INVALID"),
    ({"canonical": "https://ex.test/a", "canonicals": ["https://ex.test/a", "https://ex.test/b"]}, "indexable", "CANONICAL_INVALID"),
    ({"http_status": None, "crawl_state": "FAILED", "error_type": "Timeout", "parsed": False}, "unknown", "CRAWL_FAILED"),
    ({"http_status": None, "crawl_state": "TIMED_OUT", "parsed": False}, "unknown", "CRAWL_FAILED"),
    ({"http_status": 403, "waf_status": "AKAMAI_CHALLENGE", "crawl_state": "BLOCKED", "parsed": False}, "unknown", "CRAWL_FAILED"),
    ({"http_status": 403, "waf_status": "ORIGIN_FORBIDDEN", "parsed": False}, "non_indexable", "NON_200_STATUS"),
    ({"crawl_state": "PENDING", "http_status": None, "parsed": False}, "unknown", "UNKNOWN"),
    ({"parsed": False}, "unknown", "UNKNOWN"),
    ({"content_type": "application/pdf", "parsed": False}, "indexable", "INDEXABLE"),
    ({"content_type": "application/pdf", "parsed": False, "x_robots_tag": "noindex"}, "non_indexable", "NOINDEX_HEADER"),
])
def test_precedence_table(kw, status, reason):
    r = ev(**kw)
    assert (r.status, r.reason) == (status, reason), r
    assert r.reason in IX.REASONS and r.status in IX.STATUSES and r.crawlability in IX.CRAWLABILITY


@pytest.mark.parametrize("kw, crawl", [
    ({}, "crawled"),
    ({"http_status": 404}, "crawled"),
    ({"http_status": 503}, "crawled"),
    ({"initial_http_status": 301, "redirect_count": 1}, "crawled"),
    ({"robots_status": "DISALLOWED", "crawl_state": "BLOCKED", "http_status": None}, "robots_blocked"),
    ({"http_status": None, "crawl_state": "FAILED", "error_type": "Timeout"}, "fetch_failed"),
    ({"http_status": 429}, "fetch_failed"),
    ({"http_status": 403, "waf_status": "AKAMAI_CHALLENGE", "crawl_state": "BLOCKED"}, "fetch_failed"),
    ({"crawl_state": "PENDING", "http_status": None}, "pending"),
])
def test_crawlability_is_separate(kw, crawl):
    assert ev(**kw).crawlability == crawl


def test_robots_blocked_is_unknown_not_non_indexable():
    r = ev(robots_status="DISALLOWED", crawl_state="BLOCKED", http_status=None, parsed=False, robots_rule="Disallow: /p")
    assert (r.status, r.reason, r.indexable, r.crawlability) == ("unknown", "ROBOTS_BLOCKED", None, "robots_blocked")
    d = r.as_dict()
    assert d["crawlability"] == "robots_blocked" and d["crawlability_label"] == "Blocked by robots.txt"
    assert d["details"]["robots_rule"] == "Disallow: /p"


def test_5xx_marks_transient_and_redirect_details():
    assert ev(http_status=503).details["transient"] is True
    assert ev(http_status=501).details["transient"] is False
    assert "transient" not in ev(http_status=404).details
    r = ev(http_status=None, initial_http_status=301, redirect_count=3, error_type="Redirect Loop",
           redirect_chain=[{"url": U, "status": 301}, {"url": U + "2", "status": 301}])
    assert r.details["loop"] is True and r.details["hops"] == 3 and len(r.details["chain"]) == 2


@pytest.mark.parametrize("kw, reason", [
    ({"robots_status": "DISALLOWED", "crawl_state": "BLOCKED", "http_status": None, "meta_robots": "noindex"}, "ROBOTS_BLOCKED"),
    ({"http_status": None, "crawl_state": "FAILED", "meta_robots": "noindex"}, "CRAWL_FAILED"),     # no answer beats stale signals
    ({"initial_http_status": 301, "redirect_count": 1, "meta_robots": "noindex"}, "REDIRECT"),
    ({"http_status": 404, "meta_robots": "noindex"}, "NON_200_STATUS"),
    ({"x_robots_tag": "noindex", "meta_robots": "noindex"}, "NOINDEX_HEADER"),
    ({"meta_robots": "noindex", "canonical": "https://ex.test/other"}, "NOINDEX_META"),
    ({"meta_robots": "index", "x_robots_tag": "noindex"}, "NOINDEX_HEADER"),
    ({"canonical": "ftp://x", "meta_robots": "noindex"}, "NOINDEX_META"),
])
def test_conflicting_signals_are_deterministic(kw, reason):
    assert ev(**kw).reason == reason


def test_unknown_is_never_reported_as_indexable_or_non_indexable():
    for kw in ({"http_status": None, "crawl_state": "FAILED"}, {"crawl_state": "PENDING", "http_status": None}, {"parsed": False},
               {"robots_status": "DISALLOWED", "crawl_state": "BLOCKED", "http_status": None}, {"http_status": 429}):
        r = ev(**kw)
        assert r.status == "unknown" and r.indexable is None
        assert r.as_dict()["indexable"] is None


def test_details_carry_the_evidence():
    r = ev(x_robots_tag="noindex", meta_robots="noindex")
    assert r.details["x_robots_tag"] == "noindex" and r.details["also_meta_noindex"] is True
    r = ev(canonical="https://ex.test/other")
    assert r.details["canonical"] == "https://ex.test/other"
    r = ev(robots_status="DISALLOWED", crawl_state="BLOCKED", http_status=None, robots_rule="Disallow: /p")
    assert r.details["robots_rule"] == "Disallow: /p"


# ------------------------------------------------------------------ end to end through the worker and PostgreSQL
def test_site_without_sitemap_spider_on_crawls_from_home_with_depth_and_indexability(pg_pool, tmp_path, monkeypatch):
    from spider_site import SpiderSite
    from qc6 import services
    from qc6.settings import settings
    from qc6.workers.runner import CLAIM_SQL, execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))

    with SpiderSite(sitemap=False) as site:
        async def go():
            pool = await pg_pool()
            ws = await services.create_workspace(pool, "Spider Co", "s@spider.test", "Sam")
            sid = await services.create_site(pool, ws["workspace_id"], "Spider", site.base,
                                             {"rate_rps": 50, "scope": {"exclude": ["/skip/*"]}, "spider": True})
            await pool.execute("UPDATE runs SET status = 'cancelled' WHERE status IN ('queued', 'running', 'pausing')")
            rid = await services.start_run(pool, sid, "coverage", {"images": False})
            assert await pool.fetchval(CLAIM_SQL, "w-spider") == rid
            await execute_run(pool, rid)
            run = await pool.fetchrow("SELECT status, error, summary, progress FROM runs WHERE id = $1", rid)
            rows = {r["url"]: dict(r) for r in await pool.fetch(
                "SELECT url, crawl_depth, discovery_source, discovered_from, indexability, indexability_reason, crawlability, "
                "facts FROM pages WHERE run_id = $1", rid)}
            ev_ = [r["kind"] for r in await pool.fetch("SELECT kind FROM run_events WHERE run_id = $1", rid)]
            from qc6.inventory import list_pages
            non = await list_pages(pool, sid, rid, {"indexability": "non_indexable"}, limit=500)
            deep = await list_pages(pool, sid, rid, {"crawl_depth": "2"}, limit=500)
            linked = await list_pages(pool, sid, rid, {"source": "link"}, limit=500)
            old_filter = await list_pages(pool, sid, rid, {"indexable": "no"}, limit=500)
            blocked = await list_pages(pool, sid, rid, {"crawlability": "robots_blocked"}, limit=500)
            from qc6 import indexability as IXm
            summ = await IXm.summary(pool, rid)
            await pool.close()
            return run, rows, ev_, non, deep, linked, old_filter, summ, blocked
        run, rows, ev_, non, deep, linked, old_filter, summ, blocked = asyncio.run(go())

    b = site.base
    assert run["status"] == "completed", run["error"]
    assert "spider_fallback" not in ev_ and "no_seeds" not in ev_  # spider on (configured): home page is seed 0
    assert rows[b + "/"]["discovery_source"] == "homepage" and rows[b + "/"]["crawl_depth"] == 0
    assert rows[b + "/a"]["crawl_depth"] == 1 and rows[b + "/a"]["discovery_source"] == "link"
    assert rows[b + "/a/deep/deeper/deepest"]["crawl_depth"] == 4
    assert b + "/skip/x" not in rows                               # outside the crawl scope
    want = {"/": ("indexable", "INDEXABLE"), "/noindex-meta": ("non_indexable", "NOINDEX_META"),
            "/noindex-header": ("non_indexable", "NOINDEX_HEADER"), "/canonical-other": ("non_indexable", "CANONICALIZED"),
            "/canonical-bad": ("indexable", "CANONICAL_INVALID"), "/canonical-self": ("indexable", "INDEXABLE"),
            "/gone": ("non_indexable", "NON_200_STATUS"), "/oops": ("non_indexable", "NON_200_STATUS"),
            "/redirect-page": ("non_indexable", "REDIRECT"), "/moved": ("non_indexable", "REDIRECT"),
            "/private/x": ("unknown", "ROBOTS_BLOCKED")}
    for path, (st, reason) in want.items():
        assert (rows[b + path]["indexability"], rows[b + path]["indexability_reason"]) == (st, reason), path
    assert rows[b + "/canonical-other"]["facts"]["indexability"]["canonical"] == b + "/c"
    assert rows[b + "/private/x"]["crawlability"] == "robots_blocked" and site.hits("/private/x") == 0
    assert rows[b + "/gone"]["crawlability"] == "crawled" and rows[b + "/"]["crawlability"] == "crawled"
    assert {p["url"] for p in blocked["pages"]} == {b + "/private/x"}
    assert rows[b + "/a/deep"]["discovered_from"] == b + "/a" and rows[b + "/"]["discovered_from"] == ""
    mv = rows[b + "/moved"]["facts"]                                # requested URL, first answer, chain, final URL kept
    assert mv["requested_status"] == 301 and mv["redirect_hops"] == 1 and mv["redirect_chain"]
    assert {p["url"] for p in non["pages"]} == {b + p for p, (st, _) in want.items() if st == "non_indexable"}
    assert {p["url"] for p in old_filter["pages"]} == {p["url"] for p in non["pages"]}     # old filter, same field
    assert all(p["crawl_depth"] == 2 for p in deep["pages"]) and deep["total"] >= 2
    assert all(p["discovery_source"] == "link" for p in linked["pages"]) and linked["total"] == len(rows) - 1
    assert summ["by_status"]["non_indexable"] == len([1 for st, _ in want.values() if st == "non_indexable"])
    assert summ["by_crawlability"]["robots_blocked"] == 1
    sp = run["summary"]["spider"]
    assert sp["enabled"] and "fallback" not in sp and sp["rejected"]["scope"] >= 1
    pr = run["progress"]
    assert pr["urls_discovered"] == len(rows) and pr["pages_blocked"] == 1 and pr["pages_http_error"] >= 2
    assert pr["urls_discovered"] == pr["pages_pending"] + pr["pages_blocked"] + pr["pages_fetched"]
    # meta description and H1 now reach the pages table (they were always empty before Phase 1)
    assert rows[b + "/a"]["facts"]["h1_text"] == "A"


def test_spider_settings_resolution():
    """Run option > site setting > off; the default keeps sitemap-only behaviour; a spot check never spiders."""
    from qc6.presets import SPIDER_DEFAULT_DEPTH, spider_options
    assert spider_options({}, {})["enabled"] is False
    assert spider_options({}, {})["max_depth"] == SPIDER_DEFAULT_DEPTH
    assert spider_options({"spider": True, "max_depth": 3}, {}) | {"max_pages": 0} == \
        {"enabled": True, "max_depth": 3, "max_pages": 0}
    assert spider_options({"spider": True}, {"spider": False})["enabled"] is False
    assert spider_options({}, {"spider": True, "max_depth": 0})["max_depth"] == 0
    assert spider_options({}, {"_spider_fallback": True})["enabled"] is False   # never switched on automatically
    assert spider_options({"spider": True}, {"spot": {"label": "x"}})["enabled"] is False


def test_spider_config_api(migrated, tmp_path, monkeypatch):
    """Read / update the site's spider settings and start a spider check through the API, with validation."""
    import asyncpg
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    from qc6.settings import settings
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    H = {"X-QC-Requested-With": "qc6"}

    async def wipe():
        c = await asyncpg.connect(migrated)
        await c.execute("UPDATE runs SET status = 'cancelled' WHERE status IN ('queued', 'running', 'pausing')")
        await c.close()
    asyncio.run(wipe())
    with TestClient(app) as c:
        r = c.post("/api/v2/sites", json={"name": "Spider API", "base_url": "https://spider-api.example/"}, headers=H)
        if r.status_code == 409:
            sid = next(s["id"] for s in c.get("/api/v2/sites").json()["sites"] if s["primary_host"] == "spider-api.example")   # same host: same site
        else:
            assert r.status_code == 201, r.text
            sid = r.json()["id"]
        assert (c.get(f"/api/v2/sites/{sid}").json()["settings"].get("spider") or False) is False   # default: sitemap only
        for bad in ({"max_depth": -1}, {"max_depth": 101}, {"max_depth": "deep"}, {"spider": "maybe"}):
            assert c.patch(f"/api/v2/sites/{sid}", json=bad, headers=H).status_code in (400, 422), bad
        r = c.patch(f"/api/v2/sites/{sid}", json={"spider": True, "max_depth": 4, "max_pages": 500}, headers=H)
        assert r.status_code == 200, r.text
        st = c.get(f"/api/v2/sites/{sid}").json()["settings"]
        assert st["spider"] is True and st["max_depth"] == 4 and st["max_pages"] == 500
        for bad in ({"spider": "yes"}, {"max_depth": 101}, {"max_depth": True}, {"max_depth": 2.5}):
            r = c.post(f"/api/v2/sites/{sid}/runs", json={"kind": "coverage", "options": bad}, headers=H)
            assert r.status_code == 400, (bad, r.text)
        r = c.post(f"/api/v2/sites/{sid}/runs", json={"kind": "coverage", "options": {"spider": True, "max_depth": 2}}, headers=H)
        assert r.status_code == 201, r.text
        run = c.get(f"/api/v2/runs/{r.json()['run_id']}").json()["run"]
        assert run["options"]["spider"] is True and run["options"]["max_depth"] == 2
        assert c.patch(f"/api/v2/sites/{sid}", json={"spider": False}, headers=H).status_code == 200
        assert c.get(f"/api/v2/sites/{sid}").json()["settings"]["spider"] is False
    asyncio.run(wipe())
