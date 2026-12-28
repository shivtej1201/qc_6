"""E2E D-07: on a phone the Live screen of a spot check (or of a check imported from V5) kept its explanatory notice on
one line, so the whole page scrolled sideways by about 190px at 390px wide. Real app (uvicorn + Chromium)."""
import asyncio
import os
import socket
import threading
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from test_e2e_ui import WEB_DIST  # noqa: E402
from qc6 import services  # noqa: E402

pytestmark = pytest.mark.skipif(not os.path.isdir(WEB_DIST), reason="web app not built (cd web && npm run build)")


@pytest.fixture(scope="module")
def live_spot(migrated):
    import asyncpg
    import uvicorn
    from qc6.db.pool import _init

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        await pool.execute("TRUNCATE workspaces CASCADE")          # this module owns the database from here on
        ws = await services.create_workspace(pool, "Live Co", "lead@live.test", "Lead")
        sid = await services.create_site(pool, ws["workspace_id"], "Live site", "http://127.0.0.1:9", {"rate_rps": 2})
        rid = await services.start_run(pool, sid, "coverage", {
            "urls": [f"http://127.0.0.1:9/p{i}" for i in range(3)],
            "spot": {"count": 3, "label": "3 pages", "source": "paste", "file": "pages-to-check-again.csv"}})
        await pool.close()
        return rid
    rid = asyncio.run(seed())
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
    yield f"http://127.0.0.1:{port}", rid
    server.should_exit = True
    t.join(timeout=10)


def test_spot_check_notice_wraps_on_a_phone(live_spot):
    from playwright.async_api import async_playwright
    url, rid = live_spot

    async def go():
        out = {}
        async with async_playwright() as p:
            b = await p.chromium.launch()
            for w in (390, 360):
                page = await b.new_page(viewport={"width": w, "height": 844})
                await page.goto(f"{url}/#/live?run={rid}")
                notice = page.locator("p.pill.new", has_text="Spot check")
                await notice.wait_for()
                out[w] = await page.evaluate("""() => ({
                    page: document.documentElement.scrollWidth - document.documentElement.clientWidth,
                    notice: Math.round(document.querySelector('p.pill.new').getBoundingClientRect().right) })""")
                await page.close()
            await b.close()
        return out

    out = asyncio.run(go())
    for w, m in out.items():
        assert m["page"] <= 0, f"{w}px: the page scrolls sideways by {m['page']}px"
        assert m["notice"] <= w, f"{w}px: the notice ends at {m['notice']}px"
