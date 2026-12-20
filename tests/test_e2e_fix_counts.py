"""Phase 3.4 in the real web app (Chromium): the Problems screen and Insights label projected and measured counts in
words (never by colour alone) with the approved wording, and axe finds nothing serious or critical on them. Phase 3.4.1:
after the check that last counted the fixes is deleted, the same screens say 'Count method unavailable (check deleted)'."""
import asyncio
import os
import socket
import threading
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from test_e2e_ui import AXE, WEB_DIST, _axe  # noqa: E402,F401
from test_fix_counts import D3, _check, _world  # noqa: E402
from qc6.fix_counts import CHECK_DELETED  # noqa: E402

pytestmark = pytest.mark.skipif(not os.path.isdir(WEB_DIST), reason="web app not built (cd web && npm run build)")


@pytest.fixture(scope="module")
def app(migrated):
    import asyncpg
    import uvicorn
    from qc6.db.pool import _init

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        await pool.execute("TRUNCATE workspaces CASCADE")          # this module owns the database from here on
        w = await _world(pool, "UiCounts")
        await pool.close()
        return w
    w = asyncio.run(seed())
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    from qc6.api.app import app as asgi
    server = uvicorn.Server(uvicorn.Config(asgi, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    yield f"http://127.0.0.1:{port}", w
    server.should_exit = True
    t.join(timeout=10)


def test_problems_and_insights_show_counts_in_words(app):
    from playwright.async_api import async_playwright
    url, w = app
    proj, meas = w["f"]["SLOW_MAIN_CONTENT"], w["f"]["LAYOUT_SHIFT"]

    async def go():
        bad, errors = {}, []
        async with async_playwright() as p:
            b = await p.chromium.launch()
            for scheme in ("light", "dark"):
                page = await b.new_page(viewport={"width": 1280, "height": 900}, color_scheme=scheme)
                page.on("pageerror", lambda e: errors.append(str(e)))
                await page.goto(f"{url}/#/fixes?view=all")
                await page.wait_for_selector(f"tr[data-fix='{proj}']")
                cell = page.locator(f"tr[data-fix='{proj}'] td.num")
                assert await cell.get_attribute("data-count") == "projected"
                assert " ".join((await cell.inner_text()).split()) == "5,000 projected from 3 of 4"
                mcell = page.locator(f"tr[data-fix='{meas}'] td.num")
                assert await mcell.get_attribute("data-count") == "measured"
                assert " ".join((await mcell.inner_text()).split()) == "3 measured"
                if (x := await _axe(page)):
                    bad[f"{scheme}:list"] = x

                await page.locator(f"tr[data-fix='{proj}']").click()
                await page.wait_for_selector("#fix-title")
                txt = page.locator(".count-text")
                assert await txt.inner_text() == D3 and await txt.get_attribute("data-count") == "projected"
                await page.wait_for_selector("text=Example pages (3 listed)")
                if (x := await _axe(page)):
                    bad[f"{scheme}:detail"] = x
                await page.keyboard.press("Escape")

                await page.get_by_role("button", name="Board").click()      # the layout is chosen on the screen
                await page.wait_for_selector(".board-card")
                cards = [" ".join(t.split()) for t in await page.locator(".board-card .faint").all_inner_texts()]
                assert "5,000 · projected from 3 of 4" in cards and "3 · measured" in cards, cards
                if (x := await _axe(page)):
                    bad[f"{scheme}:board"] = x

                await page.goto(f"{url}/#/insights")
                await page.wait_for_selector("text=Health over time")
                await page.wait_for_selector("text=What the score is made of")
                await page.wait_for_selector("text=(projected from 3 of 4 checked)")     # the Product fix, in words
                await page.wait_for_selector("text=(projected from 1 of 1 checked)")     # the Store integration fix
                await page.wait_for_selector("text=(measured)")
                if (x := await _axe(page)):
                    bad[f"{scheme}:insights"] = x
                await page.close()
            await b.close()
        return bad, errors
    bad, errors = asyncio.run(go())
    assert not bad, bad
    assert not errors, errors


def test_deleted_check_is_labelled_in_words(app, migrated):
    """Runs after the test above (same site): a second check sees every fix, then is deleted, so every fix's
    last_seen_run becomes NULL. The list, detail, board and the Insights backlog name the deleted check in words."""
    import asyncpg
    from playwright.async_api import async_playwright
    from qc6 import deletion
    from qc6.db.pool import _init
    url, w = app
    proj, meas = w["f"]["SLOW_MAIN_CONTENT"], w["f"]["LAYOUT_SHIFT"]

    async def delete_second_check():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        rid2 = await _check(pool, w["sid"], w["tpl"])
        await deletion.delete_check(pool, rid2)
        pages = {r["id"]: r["pages_affected"] for r in await pool.fetch(
            "SELECT id, pages_affected FROM fixes WHERE site_id = $1 AND last_seen_run IS NULL", w["sid"])}
        await pool.close()
        return pages
    pages = asyncio.run(delete_second_check())
    assert proj in pages and meas in pages

    async def go():
        bad, errors = {}, []
        async with async_playwright() as p:
            b = await p.chromium.launch()
            for scheme in ("light", "dark"):
                page = await b.new_page(viewport={"width": 1280, "height": 900}, color_scheme=scheme)
                page.on("pageerror", lambda e: errors.append(str(e)))
                await page.goto(f"{url}/#/fixes?view=all")
                await page.wait_for_selector(f"tr[data-fix='{proj}']")
                for fid in (proj, meas):
                    cell = page.locator(f"tr[data-fix='{fid}'] td.num")
                    assert await cell.get_attribute("data-count") == CHECK_DELETED
                    assert " ".join((await cell.inner_text()).split()) == f"{pages[fid]:,} {CHECK_DELETED}"
                if (x := await _axe(page)):
                    bad[f"{scheme}:list"] = x

                await page.locator(f"tr[data-fix='{proj}']").click()
                await page.wait_for_selector("#fix-title")
                txt = page.locator(".count-text")
                assert await txt.inner_text() == f"{pages[proj]:,} pages · {CHECK_DELETED}"
                assert await txt.get_attribute("data-count") == CHECK_DELETED
                if (x := await _axe(page)):
                    bad[f"{scheme}:detail"] = x
                await page.keyboard.press("Escape")

                await page.get_by_role("button", name="Board").click()
                await page.wait_for_selector(".board-card")
                cards = [" ".join(t.split()) for t in await page.locator(".board-card .faint").all_inner_texts()]
                assert f"{pages[proj]:,} · {CHECK_DELETED}" in cards and f"{pages[meas]:,} · {CHECK_DELETED}" in cards, cards

                await page.goto(f"{url}/#/insights")
                await page.wait_for_selector("text=Health over time")
                await page.wait_for_selector(".hbar[title]")
                titles = await page.locator(".hbar").evaluate_all("els => els.map(e => e.getAttribute('title'))")
                assert any(CHECK_DELETED in (t or "") for t in titles), titles
                if (x := await _axe(page)):
                    bad[f"{scheme}:insights"] = x
                await page.close()
            await b.close()
        return bad, errors
    bad, errors = asyncio.run(go())
    assert not bad, bad
    assert not errors, errors
