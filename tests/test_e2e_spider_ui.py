"""Phase 1 screens in Chromium: spider settings (toggle, max depth, max pages), the Live crawl figures (discovered,
fetched, audited, blocked by robots.txt, HTTP errors), and the Pages explorer columns and filters (crawl depth, found
via, indexability, crawlability) after a real spider check of the local test site."""
import asyncio
import os
import socket
import threading
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from spider_site import SpiderSite  # noqa: E402
from qc6 import services  # noqa: E402
from qc6.settings import settings  # noqa: E402

WEB_DIST = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "dist")
pytestmark = pytest.mark.skipif(not os.path.isdir(WEB_DIST), reason="web app not built (cd web && npm run build)")


@pytest.fixture(scope="module")
def spider_app(migrated, tmp_path_factory):
    site = SpiderSite(sitemap=False).__enter__()
    settings.data_dir = str(tmp_path_factory.mktemp("e2e-spider"))
    import asyncpg
    import uvicorn
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run
    info = {}

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        await pool.execute("TRUNCATE workspaces CASCADE")          # this module owns the database from here on
        ws = await services.create_workspace(pool, "Spider UI Co", "ui@spider.test", "Asha Rao")
        sid = await services.create_site(pool, ws["workspace_id"], "Spider UI", site.base,
                                         {"rate_rps": 50, "spider": True, "max_depth": 6, "max_pages": 400})
        rid = await services.start_run(pool, sid, "coverage", {"images": False})
        await execute_run(pool, rid)
        info.update(run=rid, site=sid, status=await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid))
        await pool.close()
    asyncio.run(seed())
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    from qc6.api.app import app
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    yield f"http://127.0.0.1:{port}", info, site
    server.should_exit = True
    t.join(timeout=10)
    site.__exit__(None, None, None)


EXPLORER = "table:has(th:has-text('Crawlability'))"              # the All pages table, not one left by another view


async def _rows(page):
    await page.wait_for_timeout(600)                                 # filter change -> refetch -> render
    return [(await r.inner_text()).lower() for r in await page.locator(f"{EXPLORER} tbody tr").all()]   # CSS may upper-case


def test_spider_screens(spider_app):
    url, info, site = spider_app
    assert info["status"] == "completed"
    from playwright.async_api import async_playwright

    async def go():
        errors = []
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await b.new_page(viewport={"width": 1400, "height": 1000})
            page.on("pageerror", lambda e: errors.append(str(e)))

            # Settings: the spider controls show the site's stored values
            await page.goto(f"{url}/#/settings")
            await page.wait_for_selector("text=Follow internal links (spider mode)")
            toggle = page.get_by_label("Follow internal links (spider mode)")
            assert await toggle.is_checked()
            assert await page.get_by_label("Deepest crawl depth").input_value() == "6"
            assert await page.get_by_label("Most pages in one check").input_value() == "400"
            assert await page.locator("text=always crawled from its home page").count() == 0

            # Live (finished run): crawl figures, including blocked by robots.txt and HTTP errors
            await page.goto(f"{url}/#/live?run={info['run']}")
            await page.wait_for_selector("[aria-label='Crawl progress']")
            kpis = await page.locator("[aria-label='Crawl progress'] .kpi").all_inner_texts()
            text = " | ".join(k.replace("\n", " ") for k in kpis).lower()      # labels are upper-cased by CSS
            for label in ("URLs discovered", "Pages fetched", "Pages audited", "Pending", "Blocked by robots.txt",
                          "Fetch failed", "HTTP errors", "Deepest depth"):
                assert label.lower() in text, text
            blocked = next(k for k in kpis if "blocked by robots.txt" in k.lower())
            assert blocked.split()[-1] == "1", blocked

            # Pages: columns, then the crawlability and indexability filters
            await page.goto(f"{url}/#/pages")
            await page.wait_for_selector(f"{EXPLORER} tbody tr", state="visible")
            await page.wait_for_timeout(700)                         # let the reveal animation finish
            head = (await page.locator(f"{EXPLORER} thead").text_content() or "").lower()
            for col in ("indexability", "crawlability", "crawl depth", "found via"):
                assert col in head, head
            if await page.locator("button.filters-toggle").is_visible():
                await page.locator("button.filters-toggle").click()
            await page.locator("label:has-text('Crawlability') select").select_option("robots_blocked")
            rows = await _rows(page)
            assert len(rows) == 1 and "/private/x" in rows[0] and "blocked by robots.txt" in rows[0], rows
            assert "unknown" in rows[0]                                  # robots-blocked: indexability unknown
            await page.locator("label:has-text('Crawlability') select").select_option("")
            await page.locator("label:has-text('Indexability') select").select_option("non_indexable")
            rows = await _rows(page)
            assert rows and not any("/private/x" in r for r in rows) and all("non-indexable" in r for r in rows)
            await page.locator("label:has-text('Indexability') select").select_option("")
            await page.locator("label:has-text('Found via') select").select_option("homepage")
            rows = await _rows(page)
            assert len(rows) == 1 and "home page" in rows[0], rows
            await page.screenshot(path=os.path.join(settings.data_dir, "pages.png"))
            await b.close()
        assert not errors, errors
    asyncio.run(go())
