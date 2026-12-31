"""Website Intelligence WI-5: opt-in interactions (one click, then the expected result is checked) and store-locator
results from the page's API. QC never follows a link, submits a form or lets a script navigate the page away."""
import asyncio
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6.wi import components as WC, interact as I, status as ST  # noqa: E402

H = {"X-QC-User": "lead@wix.test"}


def test_interaction_definitions():
    ok = WC.validate_one({"key": "faq", "type": "accordion", "selectors": [".faq"],
                          "interaction": {"click": ".faq-q", "expect": {"state": "visible", "selector": ".faq-a"}}})
    assert ok["interaction"] == {"click": ".faq-q", "expect": {"state": "visible", "selector": ".faq-a"}}
    ok = WC.validate_one({"key": "variant", "type": "price", "selectors": [".pb"], "interaction": {"expect": {"state": "text_changed"}}})
    assert ok["interaction"] == {"click": None, "expect": {"state": "text_changed", "selector": None}}
    for inter, words in (({"click": ".a", "expect": {"state": "typed"}}, "state is one of"),
                         ({"click": ".a", "expect": {"state": "visible"}}, "which element should be visible"),
                         ({"click": "a[", "expect": {"state": "text_changed"}}, "click selector"),
                         ("click", "what to click")):
        with pytest.raises(WC.ComponentError) as e:
            WC.validate_one({"key": "x1", "type": "accordion", "selectors": [".f"], "interaction": inter})
        assert words in str(e.value)
    with pytest.raises(WC.ComponentError):
        WC.validate_one({"key": "loc", "type": "accordion", "selectors": [".f"], "results_field": "data.stores[]"})   # wrong type
    with pytest.raises(WC.ComponentError):
        WC.validate_one({"key": "loc", "type": "store_locator", "selectors": [".f"], "results_field": "data.stores[]"})


def test_failed():
    assert I.failed({"ran": True, "ok": False}) and not I.failed({"ran": False, "ok": None}) and not I.failed(None)
    assert not I.failed({"ran": True, "ok": True})


COMPONENTS = [
    {"key": "faq_open", "type": "accordion", "selectors": [".faq"],
     "interaction": {"click": ".faq-q", "expect": {"state": "visible", "selector": ".faq-a"}}},
    {"key": "accordion", "type": "accordion", "selectors": [".acc"],
     "interaction": {"click": ".acc-h", "expect": {"state": "expanded", "selector": ".acc-h"}}},
    {"key": "variant", "type": "price", "selectors": [".pb"], "interaction": {"click": ".swatch", "expect": {"state": "text_changed"}}},
    {"key": "buy_link", "type": "cta", "selectors": [".buy"], "interaction": {"expect": {"state": "visible", "selector": ".x"}}},
    {"key": "submit", "type": "form", "selectors": [".enq"],
     "interaction": {"click": ".enq button", "expect": {"state": "visible", "selector": ".thanks"}}},
    {"key": "runaway", "type": "cta", "selectors": [".run"], "interaction": {"expect": {"state": "hidden", "selector": ".run"}}},
    {"key": "stores", "type": "store_locator", "selectors": [".locator"], "results_field": "data.stores[].name",
     "api": {"url_pattern": "^/api/stores", "fields": ["data.stores[].name"]}},
]
JS = """<script>
document.querySelector('.faq-q') && document.querySelector('.faq-q').addEventListener('click', () => {
  document.querySelector('.faq-a').style.display = 'block'; });
document.querySelector('.swatch') && document.querySelector('.swatch').addEventListener('click', () => {
  document.querySelector('.pb').textContent = 'Rs 1,499'; });
document.querySelector('.run') && document.querySelector('.run').addEventListener('click', () => {
  window.location.href = '/elsewhere'; });
</script>"""
BODY = ("<div class='faq'><button class='faq-q'>Q?</button><div class='faq-a' style='display:none'>A.</div></div>"
        "<div class='acc'><button class='acc-h' aria-expanded='false'>Open</button></div>"
        "<div class='pb'>Rs 1,299</div><button class='swatch'>Blue</button>"
        "<a class='buy' href='/checkout'>Buy</a>"
        "<form class='enq' action='/send' method='post'><button>Send</button></form>"
        "<button class='run'>Go</button>"
        "<div class='locator'>Find a store</div><script>fetch('/api/stores?near=411001');</script>")
PAGES = {"/p/1": f"<!doctype html><html><head><title>Fixture</title></head><body><main>{BODY}</main>{JS}</body></html>"}
HITS = []


class Shop:
    def __init__(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, ctype, body):
                b = body.encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                path = self.path.split("?")[0]
                if self.headers.get("Sec-Fetch-Mode"):          # sent by the browser, not by the crawler
                    HITS.append(("GET", path))
                if path == "/robots.txt":
                    return self._send(200, "text/plain", "User-agent: *\nAllow: /\n")
                if path in PAGES:
                    return self._send(200, "text/html; charset=utf-8", PAGES[path])
                if path == "/api/stores":
                    return self._send(200, "application/json", json.dumps({"data": {"stores": [{"name": "A"}, {"name": "B"}]}}))
                self._send(404, "text/plain", "not found")

            def do_POST(self):
                HITS.append(("POST", self.path))           # nothing posts here: neither the crawler nor QC's browser
                self._send(200, "text/plain", "ok")
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()


@pytest.fixture(scope="module")
def world(migrated, tmp_path_factory):
    from qc6 import services
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("wi5"))
    shop = Shop()
    import asyncpg
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        await pool.execute("TRUNCATE workspaces CASCADE")
        ws = await services.create_workspace(pool, "WIX Co", "lead@wix.test", "Lee Lead")
        sid = await services.create_site(pool, ws["workspace_id"], "Fixture shop", shop.base, {"rate_rps": 40})
        await pool.execute("UPDATE sites SET settings = settings || $2::jsonb WHERE id = $1", sid,
                           {"components": COMPONENTS, "wi_per_template": 0, "wi_urls": [shop.base + "/p/1"]})
        rid = await services.start_run(pool, sid, "coverage", {"urls": [shop.base + "/p/1"]})
        await execute_run(pool, rid)
        status = await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid)
        await pool.close()
        return {"site": sid, "run": rid, "status": status}
    w = asyncio.run(seed())
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    with TestClient(app) as c:
        w["c"], w["base"] = c, shop.base
        yield w
    shop.srv.shutdown()


def _one(w, key):
    r = w["c"].get(f"/api/v2/sites/{w['site']}/wi/observations", params={"component": key}, headers=H).json()
    (p,) = [p for p in r["pages"] if p["url"].endswith("/p/1")]
    return p


def test_interactions(world):
    assert world["status"] == "completed"
    faq = _one(world, "faq_open")
    assert faq["status"] == ST.PRESENT and faq["evidence"]["interaction"] == {"ran": True, "ok": True, "why": "Shown after the click"}
    acc = _one(world, "accordion")
    assert acc["status"] == ST.BROKEN and acc["evidence"]["interaction"]["why"] == "Not expanded after the click"
    var = _one(world, "variant")
    assert var["evidence"]["interaction"]["ok"] is True
    assert var["evidence"]["prices"]["amounts"] == {"ssr": "1299", "hydrated": "1299"}   # views read before the click


def test_never_leaves_the_page(world):
    link = _one(world, "buy_link")["evidence"]["interaction"]
    assert link == {"ran": False, "ok": None, "why": "Not clicked: it is a link to another page"}
    sub = _one(world, "submit")["evidence"]["interaction"]
    assert sub == {"ran": False, "ok": None, "why": "Not clicked: it would submit a form"}
    run = _one(world, "runaway")
    assert run["status"] == ST.BROKEN and run["evidence"]["interaction"]["ran"] is True
    assert ("GET", "/p/1") in HITS                               # the browser's requests are what HITS records
    assert ("GET", "/checkout") not in HITS and ("GET", "/elsewhere") not in HITS
    assert not [h for h in HITS if h[0] == "POST"]


def test_store_locator_results(world):
    loc = _one(world, "stores")
    assert loc["status"] == ST.PRESENT and loc["evidence"]["results"] == 2
