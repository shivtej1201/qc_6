"""Design review 9.2: spider mode is never switched on automatically. With spider off and no sitemap the check fails
with NO_SEEDS before any page request; with spider on and no sitemap it starts from the home page."""
import asyncio
import os

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

from spider_site import SpiderSite  # noqa: E402

PROBES = ("/robots.txt", "/sitemap.xml")


def _run(pg_pool, site, settings_, tmp_path, monkeypatch, name):
    from qc6 import services
    from qc6.settings import settings
    from qc6.workers.runner import CLAIM_SQL, execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))

    async def go():
        pool = await pg_pool()
        ws = await services.create_workspace(pool, f"{name} Co", f"{name}@spider.test", "Sam")
        await pool.execute("DELETE FROM sites WHERE primary_host = '127.0.0.1'")
        sid = await services.create_site(pool, ws["workspace_id"], name, site.base, {"rate_rps": 50, **settings_})
        await pool.execute("UPDATE runs SET status = 'cancelled' WHERE status IN ('queued', 'running', 'pausing')")
        rid = await services.start_run(pool, sid, "coverage", {"images": False})
        assert await pool.fetchval(CLAIM_SQL, f"w-{name}") == rid
        await execute_run(pool, rid)
        run = await pool.fetchrow("SELECT status, error, summary FROM runs WHERE id = $1", rid)
        evs = {r["kind"]: dict(r["data"] or {}) for r in await pool.fetch(
            "SELECT kind, data FROM run_events WHERE run_id = $1", rid)}
        pages = {r["url"]: dict(r) for r in await pool.fetch(
            "SELECT url, crawl_depth, discovery_source FROM pages WHERE run_id = $1", rid)}
        await pool.close()
        return run, evs, pages
    return asyncio.run(go())


def test_spider_off_without_sitemap_fails_with_no_seeds(pg_pool, tmp_path, monkeypatch):
    with SpiderSite(sitemap=False) as site:
        run, evs, pages = _run(pg_pool, site, {}, tmp_path, monkeypatch, "noseeds")
        assert run["status"] == "failed"
        assert run["error"].startswith("NO_SEEDS: No pages found in the sitemap.")
        assert run["summary"]["error_code"] == "NO_SEEDS" and "spider" not in run["summary"]
        assert "no_seeds" in evs and "spider_fallback" not in evs
        assert any(u.endswith("/sitemap.xml") for u in evs["no_seeds"]["sitemaps"])
        assert pages == {}
        assert [p for p in site.requests if p.split("?")[0] not in PROBES] == []      # no page was requested


def test_spider_on_without_sitemap_starts_from_home(pg_pool, tmp_path, monkeypatch):
    with SpiderSite(sitemap=False) as site:
        run, evs, pages = _run(pg_pool, site, {"spider": True, "max_depth": 1}, tmp_path, monkeypatch, "home")
        b = site.base
        assert run["status"] == "completed", run["error"]
        assert "no_seeds" not in evs
        assert pages[b + "/"]["discovery_source"] == "homepage" and pages[b + "/"]["crawl_depth"] == 0
        assert pages[b + "/a"]["discovery_source"] == "link" and pages[b + "/a"]["crawl_depth"] == 1
        assert max(p["crawl_depth"] for p in pages.values()) == 1
        assert run["summary"]["spider"]["enabled"] is True
