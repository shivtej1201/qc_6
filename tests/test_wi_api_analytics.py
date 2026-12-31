"""Website Intelligence WI-3: the page's own API calls that a component depends on, and its dataLayer, observed on
the browser sample (observe only). Allowlisted fields only, redacted; header names only; dataLayer names only."""
import asyncio
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6.wi import capture as C  # noqa: E402

H = {"X-QC-User": "lead@wia.test"}
COMPONENTS = [
    {"key": "price_block", "type": "price", "selectors": [".price-box"], "expectation": "required",
     "expected_on": {"url_patterns": ["^/p/"]},
     "api": {"url_pattern": "^/api/price/", "fields": ["data.price", "data.currency", "data.plans[].months"]}},
]


def page(n: int, api_path: str) -> str:
    return f"""<!doctype html><html><head><title>Fixture {n}</title>
<script>window.dataLayer = window.dataLayer || [];
dataLayer.push({{event: 'view_item', item_id: 'FX-{n:04d}', user_email: 'shopper{n}@example.test'}});</script></head>
<body><main><h1>Kettle {n}</h1><div class="price-box" id="pb">…</div></main>
<script>fetch('{api_path}?session=abc123&n={n}', {{credentials: 'include'}}).then(r => r.text()).then(t => {{
  document.getElementById('pb').textContent = t.slice(0, 40); dataLayer.push({{event: 'price_shown'}}); }})
  .catch(() => {{}});</script></body></html>"""


API = {
    "/api/price/1": (200, "application/json", json.dumps({"data": {"price": 1001, "currency": "INR",
                                                                   "plans": [{"months": 3}, {"months": 6}],
                                                                   "customer": {"email": "a@b.test"}, "token": "tok-1"}})),
    "/api/price/2": (500, "application/json", json.dumps({"error": "down"})),
    "/api/price/3": (200, "application/json", json.dumps({"data": {}})),
    "/api/price/4": (200, "text/html", "<html>maintenance</html>"),
}
PAGES = {f"/p/{n}": page(n, f"/api/price/{n}") for n in (1, 2, 3, 4)}
PAGES["/p/5"] = page(5, "/api/elsewhere/5")                  # an API no definition watches


class Shop:
    def __init__(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                path = self.path.split("?")[0]
                extra = {}
                if path == "/robots.txt":
                    code, ctype, body = 200, "text/plain", "User-agent: *\nAllow: /\n"
                elif path in PAGES:
                    code, ctype, body = 200, "text/html; charset=utf-8", PAGES[path]
                elif path in API:
                    code, ctype, body = API[path]
                    extra = {"Set-Cookie": "sid=secret-cookie-value", "X-Request-Id": "req-777"}
                elif path.startswith("/api/elsewhere/"):
                    code, ctype, body = 200, "application/json", '{"ok": true}'
                else:
                    code, ctype, body = 404, "text/plain", "not found"
                b = body.encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(b)))
                for k, v in extra.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(b)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()


# ------------------------------------------------------------------ units
def test_endpoint_drops_the_query():
    assert C.endpoint("https://s.test/api/x?token=abc&n=1#f") == "https://s.test/api/x"


def test_match_and_outcomes():
    from qc6.wi.components import validate
    w = C.watched(validate(COMPONENTS))
    assert C.match(w, "https://s.test/api/price/9?x=1") == ("price_block", ["data.price", "data.currency", "data.plans[].months"])
    assert C.match(w, "https://s.test/api/other") is None
    f = ["data.price"]
    assert C.outcome(None, None, None, "", f)[0] == "failed"
    assert C.outcome(503, 10, b"{}", "application/json", f)[0] == "http_error"
    assert C.outcome(200, 10, b"", "application/json", f)[0] == "empty"
    assert C.outcome(200, 10, b"<html>", "text/html", f)[0] == "not_json"
    assert C.outcome(200, 10, b"x" * (C.MAX_BODY + 1), "application/json", f)[0] == "too_large"
    assert C.outcome(200, 10, b'{"data": {}}', "application/json", f) == ("empty", {}, ["data.price"])
    assert C.outcome(200, 10, b'{"data": {"price": 5}}', "application/json", f) == ("ok", {"data.price": 5}, [])
    assert C.outcome(200, C.SLOW_MS + 1, b'{"data": {"price": 5}}', "application/json", f)[0] == "slow"


def test_datalayer_names_only():
    out = C.clean_datalayer({"present": True, "length": 3, "events": ["view_item", "a@b.test", 7, "x" * 200],
                             "keys": ["event", "user_email", "eyJhbGciOi.eyJzdWIiOiIx.c2lnbmF0dXJl"]})
    assert out == {"present": True, "length": 3, "events": ["view_item"], "keys": ["event", "user_email"]}
    assert C.clean_datalayer(None) == {"present": False, "length": 0, "events": [], "keys": []}


# ------------------------------------------------------------------ a real check
@pytest.fixture(scope="module")
def world(migrated, tmp_path_factory):
    from qc6 import services
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("wi3"))
    shop = Shop()
    import asyncpg
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        await pool.execute("TRUNCATE workspaces CASCADE")
        ws = await services.create_workspace(pool, "WIA Co", "lead@wia.test", "Lee Lead")
        sid = await services.create_site(pool, ws["workspace_id"], "Fixture shop", shop.base, {"rate_rps": 40})
        await pool.execute("UPDATE sites SET settings = settings || $2::jsonb WHERE id = $1", sid,
                           {"components": COMPONENTS, "wi_per_template": 0,
                            "wi_urls": [shop.base + u for u in PAGES]})
        rid = await services.start_run(pool, sid, "coverage", {"urls": [shop.base + u for u in PAGES]})
        await execute_run(pool, rid)
        run = await pool.fetchrow("SELECT status, summary FROM runs WHERE id = $1", rid)
        calls = [dict(r) for r in await pool.fetch("SELECT * FROM wi_api_calls WHERE run_id = $1", rid)]
        await pool.close()
        return {"site": sid, "run": rid, "status": run["status"], "summary": run["summary"], "calls": calls}
    w = asyncio.run(seed())
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    with TestClient(app) as c:
        w["c"], w["base"] = c, shop.base
        yield w
    shop.srv.shutdown()


def test_calls_are_observed_with_outcomes(world):
    assert world["status"] == "completed", world["summary"]
    assert world["summary"]["wi_browsed"] == 5 and world["summary"]["wi_api_calls"] == 4
    by = {c["page_url"].replace(world["base"], ""): c for c in world["calls"]}
    assert set(by) == {"/p/1", "/p/2", "/p/3", "/p/4"}                     # /p/5's API isn't watched
    ok = by["/p/1"]
    assert ok["outcome"] == "ok" and ok["status"] == 200 and ok["method"] == "GET" and ok["ms"] is not None
    assert ok["endpoint"] == world["base"] + "/api/price/1"                  # no query string: session=… is not kept
    assert ok["fields"] == {"data.price": 1001, "data.currency": "INR", "data.plans[].months": [3, 6]}
    assert by["/p/2"]["outcome"] == "http_error" and by["/p/2"]["status"] == 500
    assert by["/p/3"]["outcome"] == "empty" and by["/p/3"]["fields"]["_missing"] == ["data.price", "data.currency", "data.plans[].months"]
    assert by["/p/4"]["outcome"] == "not_json"


def test_nothing_sensitive_is_stored(world):
    blob = json.dumps(world["calls"], default=str)
    for secret in ("secret-cookie-value", "tok-1", "a@b.test", "abc123", "req-777", "session="):
        assert secret not in blob, secret
    ok = next(c for c in world["calls"] if c["outcome"] == "ok")
    assert "x-request-id" in ok["header_names"] and "content-type" in ok["header_names"]      # names only


def test_api_endpoint(world):
    r = world["c"].get(f"/api/v2/sites/{world['site']}/wi/api", headers=H).json()
    eps = {e["endpoint"].replace(world["base"], ""): e for e in r["endpoints"]}
    assert eps["/api/price/1"]["outcomes"]["ok"] == 1 and eps["/api/price/1"]["fields_seen"]["data.price"] == 1
    assert eps["/api/price/1"]["example"]["fields"]["data.currency"] == "INR"
    assert eps["/api/price/2"]["statuses"] == {"500": 1} and eps["/api/price/3"]["fields_missing"]["data.price"] == 1


def test_analytics_endpoint(world):
    a = world["c"].get(f"/api/v2/sites/{world['site']}/wi/analytics", headers=H).json()
    assert a["pages"] == 5 and a["with_datalayer"] == 5 and a["events"]["view_item"] == 5
    assert "user_email" in a["keys"] and "shopper1@example.test" not in json.dumps(a)   # names, never values
