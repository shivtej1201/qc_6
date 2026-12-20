"""WP-3 screens in Chromium: Sites (list, search, add, the "already set up" answer for a www twin, twins made before
WP-3 for owners), a site's page (Overview, History, Settings saved through the same PATCH, Danger zone delete), the
menu entry and breadcrumbs, New check prefilled from a site, and the delete link moved off the check card.
axe (serious/critical) in light and dark at 1280 px and 375 px; keyboard through the tabs."""
import asyncio
import os
import socket
import threading
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import services  # noqa: E402
from qc6.settings import settings  # noqa: E402
from test_e2e_ui import WEB_DIST, _axe  # noqa: E402

pytestmark = pytest.mark.skipif(not os.path.isdir(WEB_DIST), reason="web app not built (cd web && npm run build)")


@pytest.fixture(scope="module")
def sites_app(migrated, tmp_path_factory):
    settings.data_dir = str(tmp_path_factory.mktemp("e2e-sites"))
    import asyncpg
    import uvicorn
    from qc6.db.pool import _init
    info = {}

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        await pool.execute("TRUNCATE workspaces CASCADE")          # this module owns the database from here on
        ws = await services.create_workspace(pool, "Sites UI Co", "ui@sites.test", "Asha Rao")
        main = await services.create_site(pool, ws["workspace_id"], "Main shop", "https://www.shop-e2e.example",
                                          {"sitemap": "https://www.shop-e2e.example/sitemap_index.xml"})
        await pool.execute("INSERT INTO runs (site_id, kind, status, summary, created_at, started_at, finished_at) "
                           "VALUES ($1, 'coverage', 'completed', '{\"pages\": 42}', now() - interval '2 hours', "
                           "now() - interval '2 hours', now() - interval '1 hour')", main)
        await pool.execute("INSERT INTO check_schedules (workspace_id, site_id, source, sitemap_url, label, schedule) "
                           "VALUES ($1,$2,'sitemap','https://www.shop-e2e.example/sitemap_index.xml','daily','daily 06:30')",
                           ws["workspace_id"], main)
        await services.create_site(pool, ws["workspace_id"], "Blog", "https://blog-e2e.example")
        for host in ("legacy-e2e.example", "www.legacy-e2e.example"):      # a twin pair made before WP-3
            await pool.execute("INSERT INTO sites (workspace_id, name, base_url, primary_host, settings, access_token) "
                               "VALUES ($1,$2,$3,$2,'{}','t')", ws["workspace_id"], host, f"https://{host}")
        info.update(main=main)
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
    yield f"http://127.0.0.1:{port}", info
    server.should_exit = True
    t.join(timeout=10)


def test_sites_screens(sites_app):
    url, info = sites_app
    from playwright.async_api import async_playwright

    async def go():
        errors, bad = [], {}
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await b.new_page(viewport={"width": 1280, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            expected = ("status of 400", "status of 404", "status of 409")    # the refusals this test asks for
            page.on("console", lambda m: m.type == "error" and not any(x in m.text for x in expected) and errors.append(m.text))

            # the menu entry, in Overview (UI-1, D-UI-5: after Command Center)
            await page.goto(f"{url}/#/sites")
            await page.get_by_role("heading", level=1, name="Sites", exact=True).wait_for()
            overview = page.locator("nav[aria-label='Sections'] .nav-group").first
            assert [t.strip() for t in await overview.locator("a.nav").all_inner_texts()] == ["Command Center", "Sites"]
            entry = overview.locator("a.nav[href='#/sites']")
            assert await entry.get_attribute("aria-current") == "page"
            table = page.locator("table:has(th:has-text('Next scheduled check'))")
            await table.locator("tbody tr").nth(3).wait_for()
            text = await table.inner_text()
            assert "www.shop-e2e.example" in text and "Main shop" in text and "blog-e2e.example" in text
            assert "Completed" in text and "No check yet" in text
            await page.get_by_text("set up twice").wait_for()                   # owner sees the twin pair, never merged
            assert "legacy-e2e.example and www.legacy-e2e.example" in await page.locator(".notice.partial").inner_text()

            # search
            await page.get_by_label("Find a site").fill("blog")
            for _ in range(50):
                if await table.locator("tbody tr").count() == 1:
                    break
                await page.wait_for_timeout(100)
            assert await table.locator("tbody tr").count() == 1 and "blog-e2e.example" in await table.inner_text()
            await page.get_by_label("Find a site").fill("")
            await table.locator("tbody tr").nth(3).wait_for()

            # add: a www twin is answered with the site that exists, and a link to it
            await page.get_by_label("Address").fill("shop-e2e.example")
            await page.get_by_role("button", name="Add site").click()
            await page.get_by_text("www.shop-e2e.example is already set up.").wait_for()
            assert await page.get_by_role("link", name="Open www.shop-e2e.example").get_attribute("href") == f"#/site?id={info['main']}"
            await page.get_by_label("Address").fill("ftp://bad.example")
            await page.get_by_role("button", name="Add site").click()
            err = page.locator(".field-error")
            await err.wait_for()
            assert await page.get_by_label("Address").get_attribute("aria-invalid") == "true"
            # a new site opens its page
            await page.get_by_label("Address").fill("https://new-e2e.example/")
            await page.get_by_label("Name (optional)").fill("New one")
            await page.get_by_role("button", name="Add site").click()
            await page.get_by_role("heading", name="new-e2e.example", exact=True).wait_for()
            assert "#/site?id=" in page.url
            for scheme in ("light", "dark"):
                await page.emulate_media(color_scheme=scheme)
                await page.goto(f"{url}/#/sites")
                await page.locator("table:has(th:has-text('Next scheduled check')) tbody tr").nth(4).wait_for()
                bad[f"sites-{scheme}"] = await _axe(page)

            # a site's page: Overview, then keyboard to History, Settings, Danger zone
            await page.goto(f"{url}/#/site?id={info['main']}")
            await page.get_by_role("heading", name="www.shop-e2e.example", exact=True).wait_for()
            crumbs = await page.locator("nav.crumbs").inner_text()
            assert "Sites" in crumbs and "www.shop-e2e.example" in crumbs
            await page.locator(".site-kpis .stat-value").nth(3).wait_for()
            assert "sitemap_index.xml" in await page.locator(".site-facts").inner_text()
            # UI-1: the top bar's site switcher (it replaced the rail's "Showing …" line) names the opened site
            assert await page.get_by_label("Site", exact=True).input_value() == str(info["main"])
            await page.get_by_role("tab", name="Overview").focus()
            await page.keyboard.press("ArrowRight")
            await page.get_by_role("tab", name="History", selected=True).wait_for()
            hist = page.locator("table:has(caption:has-text('Checks of www.shop-e2e.example'))")
            await hist.locator("tbody tr").first.wait_for()
            assert "42" in await hist.inner_text() and "Completed" in await hist.inner_text()
            await page.keyboard.press("ArrowRight")
            await page.get_by_role("tab", name="Settings", selected=True).wait_for()
            await page.get_by_label("Brand terms").fill("shop, shop e2e")
            await page.get_by_role("button", name="Save 1 change").click()
            await page.get_by_text("Site settings saved.").wait_for()
            for scheme in ("light", "dark"):
                await page.emulate_media(color_scheme=scheme)
                for tab in ("overview", "history", "settings", "danger"):
                    await page.goto(f"{url}/#/site?id={info['main']}&tab={tab}")
                    await page.get_by_role("tab", selected=True).wait_for()
                    await page.wait_for_timeout(300)
                    bad[f"site-{tab}-{scheme}"] = await _axe(page)

            # Start a check: New check with the site's sitemap filled in
            await page.goto(f"{url}/#/site?id={info['main']}")
            await page.get_by_role("button", name="Start a check").click()
            await page.get_by_label("Sitemap address").wait_for()
            assert await page.get_by_label("Sitemap address").input_value() == "https://www.shop-e2e.example/sitemap_index.xml"

            # Danger zone: type the address, the site goes, back to Sites
            blog = await page.evaluate("fetch('/api/v2/sites?q=blog-e2e').then(r => r.json()).then(d => d.sites[0].id)")
            await page.goto(f"{url}/#/site?id={blog}&tab=danger")
            await page.get_by_role("button", name="Delete blog-e2e.example…").click()
            dialog = page.get_by_role("alertdialog")
            await dialog.locator("input").fill("blog-e2e.example")
            await dialog.get_by_role("button", name="Delete the site").click()
            await page.get_by_role("heading", level=1, name="Sites", exact=True).wait_for()
            await page.get_by_text("blog-e2e.example deleted").wait_for()
            assert "blog-e2e.example" not in await page.locator("table:has(th:has-text('Next scheduled check'))").inner_text()
            # a deleted or unknown site: a clear message, not an error
            await page.goto(f"{url}/#/site?id={blog}")
            await page.get_by_text("This site isn't here any more").wait_for()

            # phone width
            phone = await b.new_page(viewport={"width": 375, "height": 812})
            phone.on("pageerror", lambda e: errors.append(str(e)))
            for path in ("sites", f"site?id={info['main']}", f"site?id={info['main']}&tab=history"):
                await phone.goto(f"{url}/#/{path}")
                await phone.wait_for_selector("h1")
                await phone.wait_for_timeout(500)
                wide = await phone.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1")
                assert not wide, f"{path} scrolls sideways at 375 px"
                bad[f"phone-{path}"] = await _axe(phone)
            await b.close()
        return errors, bad
    errors, bad = asyncio.run(go())
    errors = [e for e in errors if not ("fonts.googleapis.com" in e and "connect-src" in e)]   # as test_e2e_ui: the CSP keeps web fonts out
    assert errors == []
    assert {k: v for k, v in bad.items() if v} == {}
