"""The Reports screen in Chromium, on its own seeded data: a whole-site check whose report package was rebuilt (version 1
replaced by version 2), a spot check whose package failed, and a queued check. Covers the populated, empty, loading and
error states; choosing checks from the history and by link; files made on request ("Preparing…", one at a time, the
server's file name, a failure in words); the stored package link; axe and phone / tablet / desktop widths."""
import asyncio
import json
import os
import socket
import threading
import time
import urllib.request

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from fixture_site import FixtureSite  # noqa: E402
from qc6 import services  # noqa: E402
from qc6.settings import settings  # noqa: E402
from test_e2e_ui import SETTLE_JS, WEB_DIST, _axe  # noqa: E402

pytestmark = pytest.mark.skipif(not os.path.isdir(WEB_DIST), reason="web app not built (cd web && npm run build)")

FILES = ["Management report (Excel)", "Full audit workbook (Excel)", "Excel, one sheet", "Non-domain URL audit (Excel)",
         "Excel, one sheet as CSV (ZIP)", "CSV", "Crawl file (.qccrawl)"]
H = {"X-QC-Requested-With": "qc6", "Content-Type": "application/json"}


def _post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=H, method="POST")
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read())


@pytest.fixture(scope="module")
def app(migrated, tmp_path_factory):
    site = FixtureSite()
    settings.data_dir = str(tmp_path_factory.mktemp("e2e_reports"))
    import asyncpg
    import uvicorn
    from qc6 import report_package
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run

    async def pool():
        return await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)

    async def seed_full():
        p = await pool()
        await p.execute("TRUNCATE workspaces CASCADE")
        ws = await services.create_workspace(p, "Reports Co", "lead@reports.test", "Asha Rao")
        sid = await services.create_site(p, ws["workspace_id"], "Fixture", site.base, {"rate_rps": 40, "visitors": 0})
        rid = await services.start_run(p, sid, "coverage", {"urls": site.urls(3)})
        await execute_run(p, rid)
        await report_package.process_queue(p)                                   # package version 1
        s = dict(await p.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
        await report_package.enqueue(p, rid, s)                                  # rebuilt: version 2 replaces it
        await report_package.process_queue(p)
        await p.close()
        return sid, rid
    sid, full = asyncio.run(seed_full())

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    from qc6.api.app import app as api
    server = uvicorn.Server(uvicorn.Config(api, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    url = f"http://127.0.0.1:{port}"

    lst = _post(f"{url}/api/v2/lists", {"source": "single", "url": site.base + "/product/3"})   # a spot check, as people make it
    spot = _post(f"{url}/api/v2/lists/{lst['id']}/start", {})["run_id"]

    async def finish_spot():
        p = await pool()
        await execute_run(p, spot)
        await report_package.process_queue(p)
        await p.execute("UPDATE reports SET status = 'failed', error = 'Disk full' WHERE run_id = $1", spot)
        rows = await p.fetch("SELECT id, status FROM reports WHERE run_id = $1 ORDER BY id", full)
        await p.close()
        return [dict(r) for r in rows]
    versions = asyncio.run(finish_spot())
    assert [r["status"] for r in versions] == ["replaced", "ready"], versions
    lst2 = _post(f"{url}/api/v2/lists", {"source": "single", "url": site.base + "/product/4"})
    queued = _post(f"{url}/api/v2/lists/{lst2['id']}/start", {})["run_id"]          # never run: stays queued
    yield {"url": url, "site": sid, "full": full, "spot": spot, "queued": queued, "package": versions[1]["id"], "dsn": migrated}
    server.should_exit = True
    t.join(timeout=10)
    site.close()


async def _open(page, url):
    await page.goto(url)
    await page.wait_for_selector("h1:text('Reports')")
    await page.wait_for_selector(".rep-check")
    await page.evaluate(SETTLE_JS)                                          # the reveal animation has finished


def test_reports_screen_with_several_checks_and_package_versions(app):
    import asyncpg
    from playwright.async_api import async_playwright
    from qc6 import report_package
    from qc6.db.pool import _init
    u, full, spot, queued = app["url"], app["full"], app["spot"], app["queued"]

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            ctx = await b.new_context(viewport={"width": 1366, "height": 900}, accept_downloads=True)
            page = await ctx.new_page()
            page.set_default_timeout(20000)                                      # a wait that never ends fails instead
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))

            # reached from the side menu; the history is newest first and says what each check has
            await page.goto(f"{u}/#/fixes")
            await page.wait_for_selector("h1")
            await page.locator(".rail a.nav", has_text="Reports").click()
            await _open(page, page.url)
            items = [" ".join(t.split()) for t in await page.locator(".rep-check").all_inner_texts()]
            assert [i.split(" ")[1] for i in items] == [str(queued), str(spot), str(full)], items
            assert "Reports when it finishes" in items[0]
            assert "Spot check" in items[1] and "Complete report: failed" in items[1]
            assert " 1 page " in items[1] + " " and "1 pages" not in items[1]       # one page, in words
            assert "Complete report:" in items[2] and ("KB" in items[2] or "MB" in items[2])
            # the default is the newest check that can give something: the spot check
            assert await page.locator(".rep-check[aria-current='true'] b").inner_text() == f"Check {spot}"
            assert "Spot checks have no summary" in await page.inner_text(".rep-detail")
            assert "Disk full" in await page.inner_text(".report-pkg")             # the failed package, in words
            assert [t.strip() for t in await page.locator(".rep-list li b").all_inner_texts()] == FILES

            # choose the whole-site check: its own summary, the newest package version, the link in the address
            await page.locator(".rep-check", has_text=f"Check {full}").click()
            await page.wait_for_selector(f".rep-detail h2:has-text('Check {full}')")
            assert f"run={full}" in page.url
            assert await page.locator(".rep-detail h2").first.inner_text() == f"Check {full} · Page check"
            preview = page.get_by_role("link", name="Preview (opens in a new tab)")
            assert await preview.get_attribute("href") == f"/api/v2/sites/{app['site']}/report.html?run={full}"
            assert await preview.get_attribute("target") == "_blank" and "noopener" in await preview.get_attribute("rel")
            zip_link = page.get_by_role("link", name="Download complete report (ZIP)")
            assert await zip_link.get_attribute("href") == f"/api/v2/reports/{app['package']}/download"   # version 2
            r = await page.request.get(u + await zip_link.get_attribute("href"))
            assert r.status == 200 and r.headers["content-type"] == "application/zip"
            assert await _axe(page) == []

            # Report Centre (Phase 3.5): built in the background by the worker, then kept with its size and build time
            centre = page.locator(".rep-centre")
            row = centre.locator("li[data-kind='management']")
            assert "Not built yet" in await row.inner_text()
            await page.get_by_role("button", name="Build Management report (Excel) in the background").click()
            await row.locator(".status", has_text="Waiting").wait_for()

            def work():
                async def run():
                    p = await asyncpg.create_pool(app["dsn"], min_size=1, max_size=2, init=_init)
                    await report_package.process_queue(p)                        # the worker's report loop
                    await p.close()
                asyncio.run(run())
            await asyncio.to_thread(work)
            await row.locator(".status", has_text="Ready").wait_for()           # the panel looks again by itself
            assert "built in" in await row.inner_text()
            kept = page.get_by_role("link", name="Download the kept Management report (Excel)")
            r = await page.request.get(u + await kept.get_attribute("href"))
            assert r.status == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
            assert f"qc-management-report-127.0.0.1-check-{full}.xlsx" in r.headers["content-disposition"]
            assert await page.get_by_role("button", name="Rebuild Management report (Excel) in the background").count() == 1
            assert await _axe(page) == []

            # the queued check: no files yet, a way to Live run
            await page.locator(".rep-check", has_text=f"Check {queued}").click()
            await page.wait_for_selector("text=This check is still running")
            assert await page.locator(".rep-list").count() == 0
            assert await page.get_by_role("button", name="Open Live run").count() == 1

            # a link straight to a check selects it
            await _open(page, f"{u}/#/reports?run={full}")
            assert await page.locator(".rep-check[aria-current='true'] b").inner_text() == f"Check {full}"

            # made on request: "Preparing…", one at a time, then the file with the server's name
            async def slow(route):
                await asyncio.sleep(1.5)
                await route.continue_()
            await page.route("**/export.xlsx?run=*", slow)
            btn = page.get_by_role("button", name="Download Excel, one sheet", exact=True)
            async with page.expect_download() as dl:
                await btn.click()
                await page.wait_for_selector(".rep-get button:has-text('Preparing')")
                assert await btn.is_disabled()
            d = await dl.value
            assert d.suggested_filename == f"qc-report-127.0.0.1-check-{full}.xlsx"
            await page.wait_for_selector(".rep-get button:has-text('Preparing')", state="detached")
            assert not await btn.is_disabled()
            async with page.expect_download() as dl:                             # the PDF goes through the same button
                await page.get_by_role("button", name="Download PDF summary").click()
            assert (await dl.value).suggested_filename.endswith(".pdf")

            # a failure is said in words and the button works again
            await page.route("**/non-domain.xlsx", lambda r: r.fulfill(status=503, content_type="application/problem+json",
                                                                       body='{"title": "Busy", "detail": "Try again in a minute."}'))
            nd = page.get_by_role("button", name="Download Non-domain URL audit (Excel)")
            await nd.click()
            alert = page.locator(".rep-err[role='alert']")
            await alert.wait_for()
            assert "Try again in a minute." in await alert.inner_text() and not await nd.is_disabled()

            # Download report elsewhere leads here for the same check
            await page.goto(f"{u}/#/pages")
            await page.wait_for_selector("h1")
            await page.locator("summary", has_text="Download report").click()
            await page.get_by_role("link", name="All reports").click()
            await page.wait_for_selector("h1:text('Reports')")
            assert "#/reports" in page.url

            # every width: nothing off screen, axe clean
            for w, h in ((1024, 800), (768, 1024), (390, 844)):
                await page.set_viewport_size({"width": w, "height": h})
                await _open(page, f"{u}/#/reports?run={full}")
                over = await page.evaluate("document.documentElement.scrollWidth - innerWidth")
                assert over <= 0, (w, over)
                seen = await page.evaluate("""() => { const ul = document.querySelector('.rep-history ul'), li = ul.querySelector("[aria-current='true']");
                    const a = ul.getBoundingClientRect(), b = li.getBoundingClientRect(); return b.top >= a.top - 1 && b.bottom <= a.bottom + 1; }""")
                assert seen, f"the chosen check is scrolled out of sight at {w}"
                assert await _axe(page) == [], w
            assert errors == [], errors
            await b.close()

    asyncio.run(go())


def test_reports_screen_empty_loading_and_error_states(app):
    from playwright.async_api import async_playwright
    u = app["url"]

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await b.new_page(viewport={"width": 1366, "height": 900})
            page.set_default_timeout(20000)                                      # a wait that never ends fails instead
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))

            # loading: the list is slow to answer
            async def slow(route):
                await asyncio.sleep(2)
                await route.continue_()
            await page.route("**/api/v2/sites/*/reports", slow)
            await page.goto(f"{u}/#/reports")
            await page.wait_for_selector("h1:text('Reports')")
            assert await page.locator("main .skeleton[role='status']", has_text="Loading reports…").count() == 1   # UI-4: Skeleton
            await page.wait_for_selector(".rep-check")
            await page.unroute("**/api/v2/sites/*/reports")

            # empty: a site with no checks yet
            await page.route("**/api/v2/sites/*/reports", lambda r: r.fulfill(status=200, content_type="application/json",
                                                                              body='{"checks": []}'))
            await page.goto(f"{u}/#/today")
            await page.wait_for_selector("h1")
            await page.goto(f"{u}/#/reports")
            await page.wait_for_selector("main .empty-state .empty-title:text-is('No checks yet')")              # UI-4: EmptyState
            assert "Reports appear here when the first check finishes." in await page.inner_text("main .empty-state")
            assert await page.get_by_role("button", name="Start a check").count() == 1
            assert await _axe(page) == []
            await page.unroute("**/api/v2/sites/*/reports")

            # error: the list can't be read; Try again recovers
            await page.route("**/api/v2/sites/*/reports", lambda r: r.fulfill(status=503, content_type="application/problem+json",
                                                                              body='{"title": "Unavailable", "detail": "The database is busy."}'))
            await page.goto(f"{u}/#/today")
            await page.wait_for_selector("h1")
            await page.goto(f"{u}/#/reports")
            await page.wait_for_selector(".error-box[role='alert']")
            assert "The database is busy." in await page.inner_text(".error-box")
            await page.unroute("**/api/v2/sites/*/reports")
            await page.get_by_role("button", name="Try again").click()
            await page.wait_for_selector(".rep-check")
            assert errors == [], errors
            await b.close()

    asyncio.run(go())
