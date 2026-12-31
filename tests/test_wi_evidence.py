"""Website Intelligence WI-8: the browser sample read on a phone screen as well, and screenshots kept as evidence, at
most 500 MB per check (D5). Phone results are evidence only: problems and the WI score still come from the computer
screen. A check that reaches the limit keeps no more screenshots and says so on every page it skipped."""
import asyncio
import io
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6.wi import evidence as E, status as ST  # noqa: E402

H = {"X-QC-User": "lead@wie.test"}
COMPONENTS = [
    {"key": "promo", "type": "badge", "selectors": [".promo"]},
    {"key": "chat", "type": "cta", "selectors": [".chat"], "expectation": "required"},
]
# .promo is in every view but hidden on a narrow screen; .chat is added by a script only on a wide screen
PAGE = ("<!doctype html><html><head><title>Fixture</title><meta name='viewport' content='width=device-width'><style>@media (max-width: 600px) { .promo { display: none } }"
        "</style></head><body><main><div class='promo'>Spring offer</div></main><script>"
        "if (window.innerWidth >= 800) { const d = document.createElement('div'); d.className = 'chat';"
        " d.textContent = 'Chat with us'; document.body.appendChild(d); }</script></body></html>")
PAGES = ["/p/1", "/p/2"]


class Shop:
    def __init__(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                path = self.path.split("?")[0]
                code, ctype, body = (200, "text/plain", "User-agent: *\nAllow: /\n") if path == "/robots.txt" else \
                    (200, "text/html; charset=utf-8", PAGE) if path in PAGES else (404, "text/plain", "not found")
                b = body.encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()


@pytest.fixture(scope="module")
def world(migrated, tmp_path_factory):
    from qc6 import services
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("wi8"))
    shop = Shop()
    import asyncpg
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run

    async def check(pool, sid, cap=None):
        old = E.MAX_BYTES
        if cap is not None:
            E.MAX_BYTES = cap
        try:
            rid = await services.start_run(pool, sid, "coverage", {"urls": [shop.base + u for u in PAGES]})
            await execute_run(pool, rid)
        finally:
            E.MAX_BYTES = old
        return rid, await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid)

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        await pool.execute("TRUNCATE workspaces CASCADE")
        ws = await services.create_workspace(pool, "WIE Co", "lead@wie.test", "Lee Lead")
        sid = await services.create_site(pool, ws["workspace_id"], "Fixture shop", shop.base, {"rate_rps": 40})
        await pool.execute("UPDATE sites SET settings = settings || $2::jsonb WHERE id = $1", sid,
                           {"components": COMPONENTS, "wi_per_template": 0, "wi_urls": [shop.base + u for u in PAGES],
                            "wi_phone": True, "wi_screenshots": True})
        rid, status = await check(pool, sid)
        size = sum(os.path.getsize(os.path.join(settings.objects_dir, n)) for n in E.of_runs([rid]))
        capped, capped_status = await check(pool, sid, cap=size // 2)     # room for about half of them
        await pool.close()
        return {"site": sid, "run": rid, "status": status, "capped": capped, "capped_status": capped_status,
                "size": size, "pool_dsn": migrated}
    w = asyncio.run(seed())
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    with TestClient(app) as c:
        w["c"], w["base"] = c, shop.base
        yield w
    shop.srv.shutdown()


def _pages(w, key, run):
    r = w["c"].get(f"/api/v2/sites/{w['site']}/wi/observations", params={"component": key, "run": run}, headers=H).json()
    return {p["url"].rsplit("/", 2)[-2] + "/" + p["url"].rsplit("/", 1)[-1]: p for p in r["pages"]}


def test_phone_view(world):
    assert world["status"] == "completed"
    promo, chat = _pages(world, "promo", world["run"])["p/1"], _pages(world, "chat", world["run"])["p/1"]
    # the computer screen, as before WI-8
    assert promo["status"] == ST.PRESENT and promo["views"]["visible"] is True
    assert chat["status"] == ST.PRESENT and chat["evidence"]["client_only"] is True
    # the phone: the promo is there but not shown; the chat is never added
    assert promo["phone"]["status"] == ST.PRESENT and promo["phone"]["views"]["visible"] is False
    assert promo["phone"]["evidence"]["hidden"] is True
    assert chat["phone"]["status"] == ST.NOT_PRESENT
    assert chat["phone"]["views"] == {"dom": False, "hydrated": False, "visible": False}


def test_phone_is_evidence_only(world):
    c, sid = world["c"], world["site"]
    st = c.get(f"/api/v2/sites/{sid}/wi/status", params={"run": world["run"]}, headers=H).json()
    by = {x["key"]: x for x in st["components"]}
    assert by["chat"]["counts"][ST.PRESENT] == 2 and by["chat"]["pages"] == 2       # one status per page, computer screen
    assert by["chat"]["phone"] == {ST.NOT_PRESENT: 2} and by["promo"]["phone"] == {ST.PRESENT: 2}
    fixes = c.get(f"/api/v2/sites/{sid}/fixes", params={"view": "all"}, headers=H).json()
    rules = [f["rule"] for f in fixes["fixes"]]
    assert "WI_COMPONENT_MISSING" not in rules                                         # missing only on a phone


def test_screenshots(world):
    c, rid = world["c"], world["run"]
    names = E.of_runs([rid])
    assert len(names) == 4 and {n.rsplit("-", 1)[1] for n in names} == {"1.jpg", "2.jpg"}   # 2 pages x 2 screens
    promo = _pages(world, "promo", rid)["p/1"]
    assert promo["evidence"]["screenshot"] in names and promo["phone"]["evidence"]["screenshot"] in names
    r = c.get(f"/api/v2/objects/{promo['phone']['evidence']['screenshot']}", headers=H)
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:2] == b"\xff\xd8"
    from PIL import Image
    assert 1070 <= Image.open(io.BytesIO(r.content)).size[0] <= 1090                    # a 412 px phone at 2.625x
    d = c.get(f"/api/v2/objects/{promo['evidence']['screenshot']}", headers=H)
    assert Image.open(io.BytesIO(d.content)).size[0] == 1280                            # the computer screen
    for bad in ("wi-1-2-3.jpg", "wi-1-2.jpg", "wi-../x-1.jpg", "wi-1-2-1.png"):
        assert c.get(f"/api/v2/objects/{bad}", headers=H).status_code == 404


def test_evidence_limit(world):
    rid = world["capped"]
    assert world["capped_status"] == "completed"
    kept = E.of_runs([rid])
    from qc6.settings import settings
    used = sum(os.path.getsize(os.path.join(settings.objects_dir, n)) for n in kept)
    assert 0 < len(kept) < 4 and used <= world["size"] // 2                          # never past the limit
    skipped = []
    for key in ("promo", "chat"):
        for p in _pages(world, key, rid).values():
            for ev in (p["evidence"], p["phone"]["evidence"]):
                assert ("screenshot" in ev) != ("screenshot_skipped" in ev)            # each says which, never both
                if "screenshot_skipped" in ev:
                    skipped.append(ev["screenshot_skipped"])
    assert skipped and all(s.startswith("Evidence limit for this check reached") for s in skipped)
    run = world["c"].get(f"/api/v2/runs/{rid}", headers=H).json()
    blob = str(run)
    assert "wi_screenshots_skipped" in blob


def test_workbook_columns(world, tmp_path):
    import asyncpg
    from openpyxl import load_workbook
    from qc6.db.pool import _init
    from qc6.wi import workbook as WB

    async def go():
        pool = await asyncpg.create_pool(world["pool_dsn"], min_size=1, max_size=2, init=_init)
        try:
            site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", world["site"]))
            await WB.write(pool, site, world["run"], str(tmp_path / "c.xlsx"))
        finally:
            await pool.close()
    asyncio.run(go())
    ws = load_workbook(tmp_path / "c.xlsx", read_only=True)["Pages"]
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    head = rows[0]
    assert head[-4:] == ["Status on a phone", "Visible on a phone", "Screenshot", "Phone screenshot"]
    body = {(r[0].rsplit("/", 1)[-1], r[1]): dict(zip(head, r)) for r in rows[1:] if r[0]}
    assert len(body) == 4                                                              # one row per page and component
    assert body[("1", "chat")]["Status"] == ST.LABEL[ST.PRESENT]
    assert body[("1", "chat")]["Status on a phone"] == ST.LABEL[ST.NOT_PRESENT]
    assert body[("1", "promo")]["Visible on a phone"] == "No" and body[("1", "promo")]["Visible"] == "Yes"
    assert body[("1", "promo")]["Phone screenshot"].endswith("-2.jpg")


def test_settings(world):
    c, sid = world["c"], world["site"]
    r = c.patch(f"/api/v2/sites/{sid}", json={"wi_phone": False, "wi_screenshots": False}, headers=H)
    assert r.status_code == 200 and r.json()["settings"]["wi_phone"] is False
    assert c.patch(f"/api/v2/sites/{sid}", json={"wi_phone": "sometimes"}, headers=H).status_code == 422
    c.patch(f"/api/v2/sites/{sid}", json={"wi_phone": True, "wi_screenshots": True}, headers=H)


def test_deleting_the_check_removes_its_screenshots(world):
    c, rid = world["c"], world["capped"]
    assert E.of_runs([rid])
    r = c.delete(f"/api/v2/runs/{rid}", headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["screenshots_removed"] >= 1 and E.of_runs([rid]) == []
    assert len(E.of_runs([world["run"]])) == 4                                         # the other check keeps its own


def test_budget_never_exceeds_the_cap(tmp_path, monkeypatch):
    from qc6.settings import settings
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))

    class Page:
        async def screenshot(self, **kw):
            return b"\xff\xd8" + b"x" * 98

    async def go():
        b = E.Budget(7, cap=250)
        out = [await b.take(Page(), i, "desktop") for i in range(4)]
        again = await b.take(Page(), 0, "desktop")          # the same page again (after a pause): replaces its file
        return b, out, again
    b, out, again = asyncio.run(go())
    assert [("screenshot" in o) for o in out] == [True, True, False, False]
    assert b.used == 200 and b.kept == 3 and b.skipped == 2 and out[2]["screenshot_skipped"].startswith("Evidence limit")
    assert again == {"screenshot": "wi-7-0-1.jpg"} and b.used == 200
    assert E.Budget(7, cap=250).used == 200                 # counted again from the files after a restart
