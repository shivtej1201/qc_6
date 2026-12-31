"""Website Intelligence WI-2: components observed in the server HTML (every page) and in a browser sample (dom,
hydrated, visible), the status of each component on each page, and the status / observations API. A real check on a
local neutral fixture shop; no findings or score changes."""
import asyncio
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6.wi import observe as O, status as ST  # noqa: E402

H = {"X-QC-User": "lead@wic.test"}

COMPONENTS = [
    {"key": "price_block", "type": "price", "selectors": [".price-box"], "expectation": "required",
     "expected_on": {"url_patterns": ["^/p/"]}, "priority": "P1"},
    {"key": "debug_banner", "type": "custom", "selectors": [".debug-banner"], "expectation": "forbidden"},
    {"key": "newsletter", "type": "form", "selectors": ["form.newsletter"], "expectation": "optional"},
]


def page(n: str, body: str) -> str:
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>Fixture {n}</title></head><body>"
            f"<header><a href='/'>Home</a></header><main>{body}</main><footer>Fixture shop</footer></body></html>")


PAGES = {
    "/p/1": page("p1", "<h1>Kettle 1</h1><div class='price-box'>Rs 1,001</div>"),
    "/p/2": page("p2", "<h1>Kettle 2</h1><div class='price-box'>Rs 1,002</div><div class='debug-banner'>build 7</div>"),
    "/p/3": page("p3", "<h1>Kettle 3</h1><div class='price-box'>Rs 1,003</div>"),
    # the price is added by script after load: not in the server HTML
    "/p/4": page("p4", "<h1>Kettle 4</h1><div id='slot'></div><script>window.addEventListener('load', function(){"
                       "setTimeout(function(){var d=document.createElement('div');d.className='price-box';"
                       "d.textContent='Rs 1,004';document.getElementById('slot').appendChild(d);}, 50);});</script>"),
    # in the HTML but never shown
    "/p/5": page("p5", "<h1>Kettle 5</h1><div class='price-box' style='display:none'>Rs 1,005</div>"),
    # no price at all
    "/p/6": page("p6", "<h1>Kettle 6</h1><p>Out of range</p>"),
    "/c/1": page("c1", "<h1>Kettles</h1><a href='/p/1'>Kettle 1</a><form class='newsletter'><input name='q'></form>"),
}


class Shop:
    def __init__(self):
        pages = PAGES

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                path = self.path.split("?")[0]
                if path == "/robots.txt":
                    body, ctype, code = b"User-agent: *\nAllow: /\n", "text/plain", 200
                elif path in pages:
                    body, ctype, code = pages[path].encode(), "text/html; charset=utf-8", 200
                else:
                    body, ctype, code = b"not found", "text/plain", 404
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()


# ------------------------------------------------------------------ units
def test_ssr_observer():
    from qc6.wi.components import validate
    obs = O.SsrObserver(validate(COMPONENTS))
    got = obs.run(PAGES["/p/2"])
    assert got["price_block"] == {"found": True, "count": 1, "selector": ".price-box", "text": "Rs 1,002"}
    assert got["debug_banner"]["found"] and got["newsletter"] == {"found": False, "count": 0}
    assert obs.run(PAGES["/p/4"])["price_block"]["found"] is False
    assert obs.run("\x00PDF binary")["price_block"] == {"found": False, "count": 0}
    assert obs.run("") == {}


def test_values_kept_are_short_and_redacted():
    from qc6.wi.components import validate
    comps = validate([{"key": "contact", "selectors": [".c"]}])
    html = "<div class='c'>Write to help.desk@example.test or call 98765 43210 " + "x" * 400 + "</div>"
    assert O.SsrObserver(comps).run(html)["contact"]["text"] == "[redacted]"
    long = O.SsrObserver(comps).run("<div class='c'>" + "word " * 100 + "</div>")["contact"]["text"]
    assert long.endswith("…") and len(long) == O.TEXT_CHARS + 1


def test_browser_answer_is_trusted_only_for_its_shape():
    from qc6.wi.components import validate
    comps = validate(COMPONENTS)
    out = O.clean_browser({"price_block": {"found": 1, "count": "3", "visible": "yes", "selector": "body *", "text": "Rs 9"},
                           "extra": {"found": True}}, comps)
    assert out["price_block"] == {"found": True, "count": 3, "visible": True, "text": "Rs 9"}   # unknown selector dropped
    assert set(out) == {"price_block", "debug_banner", "newsletter"} and out["newsletter"]["found"] is False
    assert O.clean_browser("not a dict", comps)["price_block"] == {"found": False, "count": 0, "visible": False}


def test_page_status_views():
    from qc6.wi.components import validate
    price = validate(COMPONENTS)[0]
    yes, no = {"found": True, "visible": True}, {"found": False, "visible": False}
    assert O.page_status(price, "https://s.test/p/1", None, yes, yes, yes)["status"] == ST.PRESENT
    r = O.page_status(price, "https://s.test/p/4", None, no, no, yes)
    assert r["status"] == ST.PRESENT and r["client_only"]
    r = O.page_status(price, "https://s.test/p/5", None, yes, yes, {"found": True, "visible": False})
    assert r["status"] == ST.PRESENT and r["hidden"]
    assert O.page_status(price, "https://s.test/p/6", None, no, no, no)["status"] == ST.NOT_PRESENT
    assert O.page_status(price, "https://s.test/p/6", None, no)["status"] == ST.NOT_VERIFIED     # no browser view
    assert O.page_status(price, "https://s.test/c/1", None, no)["applies"] is False


def test_sample_is_reproducible():
    from qc6.workers.wi_stage import sample
    rows = [{"url": f"https://s.test/p/{i}", "template_id": 1} for i in (5, 3, 1, 4, 2)] + \
           [{"url": "https://s.test/c/1", "template_id": 2}, {"url": "https://s.test/x", "template_id": None}]
    assert sample(rows, 2, ["https://s.test/p/5", "https://s.test/not-crawled"]) == \
        ["https://s.test/p/1", "https://s.test/p/2", "https://s.test/c/1", "https://s.test/x", "https://s.test/p/5"]
    assert sample(rows, 0, []) == []


def test_enabled_skips_disabled_and_broken_definitions():
    st = {"components": COMPONENTS + [{"key": "off", "selectors": [".o"], "enabled": False},
                                      {"key": "bad", "selectors": ["a["]}]}
    assert [c["key"] for c in O.enabled(st)] == ["price_block", "debug_banner", "newsletter"]
    assert O.enabled(None) == [] and O.enabled({}) == []


# ------------------------------------------------------------------ a real check
@pytest.fixture(scope="module")
def world(migrated, tmp_path_factory):
    from qc6 import services
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("wi2"))
    shop = Shop()
    import asyncpg
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        await pool.execute("TRUNCATE workspaces CASCADE")
        ws = await services.create_workspace(pool, "WIC Co", "lead@wic.test", "Lee Lead")
        sid = await services.create_site(pool, ws["workspace_id"], "Fixture shop", shop.base, {"rate_rps": 40})
        await pool.execute("UPDATE sites SET settings = settings || $2::jsonb WHERE id = $1", sid,
                           {"components": COMPONENTS, "wi_per_template": 1,
                            "wi_urls": [shop.base + "/p/4", shop.base + "/p/5", shop.base + "/p/6", shop.base + "/c/1",
                                        shop.base + "/p/99"]})
        rid = await services.start_run(pool, sid, "coverage", {"urls": [shop.base + u for u in PAGES]})
        await execute_run(pool, rid)
        run = await pool.fetchrow("SELECT status, summary FROM runs WHERE id = $1", rid)
        await pool.close()
        return {"site": sid, "run": rid, "status": run["status"], "summary": run["summary"]}
    w = asyncio.run(seed())
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    with TestClient(app) as c:
        w["c"], w["base"], w["dsn"] = c, shop.base, migrated
        yield w
    shop.close()


def _pages(w, key, **q):
    r = w["c"].get(f"/api/v2/sites/{w['site']}/wi/observations", params={"component": key, **q}, headers=H)
    assert r.status_code == 200, r.text
    return {p["url"].replace(w["base"], ""): p for p in r.json()["pages"]}


def test_the_check_completes_and_reports_the_stage(world):
    s = world["summary"]
    assert world["status"] == "completed", s
    assert s["wi_components"] == 3 and s["wi_pages"] == 7 and s["wi_browser_unavailable"] is False
    assert s["wi_browsed"] == s["wi_sampled"] >= 4 and s["wi_browser_failed"] == 0
    assert s["wi_urls_not_in_check"] == 1                                    # /p/99 was not part of this check


def test_price_block_status_per_page(world):
    p = _pages(world, "price_block")
    assert set(p) == {"/p/1", "/p/2", "/p/3", "/p/4", "/p/5", "/p/6"}           # /c/1: not expected, not found
    # in the server HTML: present even where the browser didn't look
    for u in ("/p/1", "/p/2", "/p/3"):
        assert p[u]["status"] == ST.PRESENT and p[u]["views"]["ssr"] is True and p[u]["ssr_text"] == "Rs 1,00" + u[-1]
    # client-rendered: found by the browser only
    assert p["/p/4"]["status"] == ST.PRESENT and p["/p/4"]["views"] == {"ssr": False, "dom": False, "hydrated": True, "visible": True}
    assert p["/p/4"]["evidence"]["client_only"] is True and p["/p/4"]["browser_text"] == "Rs 1,004"
    # in the HTML, never shown
    assert p["/p/5"]["views"]["visible"] is False and p["/p/5"]["evidence"]["hidden"] is True
    # missing in every view
    assert p["/p/6"]["status"] == ST.NOT_PRESENT and p["/p/6"]["views"] == {k: False for k in ST.VIEWS}


def test_forbidden_and_optional(world):
    d = _pages(world, "debug_banner")
    assert d["/p/2"]["status"] == ST.BROKEN
    for u, row in d.items():
        if u != "/p/2":
            assert row["status"] in (ST.NOT_APPLICABLE, ST.NOT_VERIFIED), (u, row)
            if row["status"] == ST.NOT_VERIFIED:                              # not opened in the browser
                assert row["evidence"]["reason"] == "Not in the browser sample" and not row["evidence"]["sampled"]
    n = _pages(world, "newsletter")
    assert n["/c/1"]["status"] == ST.PRESENT
    assert all(r["status"] in (ST.NOT_APPLICABLE, ST.NOT_VERIFIED) for u, r in n.items() if u != "/c/1")


def test_status_api(world):
    c = world["c"]
    s = c.get(f"/api/v2/sites/{world['site']}/wi/status", headers=H).json()
    assert s["run_id"] == world["run"]
    price = next(x for x in s["components"] if x["key"] == "price_block")
    assert price["counts"][ST.PRESENT] == 5 and price["counts"][ST.NOT_PRESENT] == 1 and price["pages"] == 6
    assert price["client_only"] == 1 and price["hidden"] == 1 and price["priority"] == "P1" and price["defined"]
    assert s["score"]["areas"]["components"]["bad"] >= 2                      # the missing price and the debug banner
    assert s["score"]["score"] is not None and s["score"]["score"] < 100
    only = c.get(f"/api/v2/sites/{world['site']}/wi/observations",
                 params={"component": "price_block", "status": ST.NOT_PRESENT}, headers=H).json()
    assert only["total"] == 1 and only["pages"][0]["url"].endswith("/p/6")
    assert c.get(f"/api/v2/sites/{world['site']}/wi/observations",
                 params={"component": "price_block", "status": "PASS"}, headers=H).status_code == 400
    assert c.get(f"/api/v2/sites/{world['site']}/wi/status?run=999999", headers=H).status_code == 404


def test_component_problems_do_not_change_the_health_score(world):
    """WI-7 adds WI_ problems (missing price, debug banner); they are shown but not scored: the check's health score
    is the same as the score of the same check without them (recomputed the way qc6.workers.analysis.snapshot_score does, WI_ fixes left out)."""
    import asyncpg
    from qc6.domain import score_scope

    async def go():
        c = await asyncpg.connect(world["dsn"])
        try:
            wi = await c.fetch("SELECT id, rule, severity FROM fixes WHERE site_id = $1 AND rule LIKE 'WI_%'", world["site"])
            stored = await c.fetchval("SELECT score FROM score_snapshots WHERE run_id = $1", world["run"])
            pages = await c.fetchval("SELECT count(*) FROM pages WHERE run_id = $1", world["run"])
        finally:
            await c.close()
        pool = await asyncpg.create_pool(world["dsn"], min_size=1, max_size=2)
        try:
            async with pool.acquire() as conn:
                tr = conn.transaction()
                await tr.start()
                await conn.execute("DELETE FROM fixes WHERE site_id = $1 AND rule LIKE 'WI_%'", world["site"])
                rows = await conn.fetch("SELECT rule, title, severity, dimension, pages_affected FROM fixes WHERE site_id = $1 "
                                        "AND status IN ('open', 'in_progress', 'fixed_pending_check') "
                                        "AND rule NOT LIKE 'ENV\\_URL\\_%'", world["site"])
                await tr.rollback()
        finally:
            await pool.close()
        from qc6.domain import score as S
        without = S.compute(pages, [dict(r) for r in rows if score_scope.scored(r["rule"])])["score"]
        return wi, stored, without
    wi, stored, without = asyncio.run(go())
    assert {r["rule"] for r in wi} == {"WI_COMPONENT_MISSING", "WI_COMPONENT_BROKEN"}
    assert all(not score_scope.scored(r["rule"]) for r in wi)
    assert stored is not None and stored == without


def test_browser_unavailable_is_not_verified(world):
    """When no browser can be started, pages the server HTML doesn't show a component on are NOT_VERIFIED, with
    the reason; nothing is passed for lack of evidence."""
    import asyncpg
    from qc6.db.pool import _init
    from qc6.workers import wi_stage

    class NoBrowser:
        async def new_context(self, **kw):
            raise RuntimeError("Executable doesn't exist")

    async def go():
        pool = await asyncpg.create_pool(world["dsn"], min_size=1, max_size=3, init=_init)
        try:
            site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", world["site"]))
            await pool.execute("UPDATE pages SET facts = facts - 'wi_browser' WHERE run_id = $1", world["run"])
            out = await wi_stage.run_wi_stage(pool, NoBrowser(), world["run"], site, {})
            rows = await pool.fetch("SELECT page_url, status, evidence FROM wi_observations WHERE run_id = $1 "
                                    "AND component_key = 'price_block' AND view = 'ssr'", world["run"])
            return out, {r["page_url"].replace(world["base"], ""): (r["status"], r["evidence"]) for r in rows}
        finally:
            await pool.close()
    out, rows = asyncio.run(go())
    assert out["wi_browser_unavailable"] is True and out["wi_browsed"] == 0
    assert rows["/p/1"][0] == ST.PRESENT                                     # seen in the server HTML
    for u in ("/p/4", "/p/6"):
        assert rows[u][0] == ST.NOT_VERIFIED and rows[u][1]["reason"].startswith("The browser could not be started")


def test_sample_settings_are_validated(world):
    c, sid = world["c"], world["site"]
    assert c.patch(f"/api/v2/sites/{sid}", json={"wi_per_template": 51}, headers=H).status_code == 422
    bad = c.patch(f"/api/v2/sites/{sid}", json={"wi_urls": ["/p/1"]}, headers=H)
    assert bad.status_code == 400 and "full http(s) address" in bad.json()["detail"]
    ok = c.patch(f"/api/v2/sites/{sid}", json={"wi_urls": [world["base"] + "/p/4", world["base"] + "/p/4", ""]}, headers=H)
    assert ok.status_code == 200 and ok.json()["settings"]["wi_urls"] == [world["base"] + "/p/4"]


def test_a_failing_components_stage_never_fails_the_check(world, monkeypatch):
    import asyncpg
    from qc6 import services
    from qc6.db.pool import _init
    from qc6.workers import wi_stage
    from qc6.workers.runner import execute_run

    async def boom(*a, **k):
        raise ValueError("selector engine exploded")
    monkeypatch.setattr(wi_stage, "run_wi_stage", boom)

    async def go():
        pool = await asyncpg.create_pool(world["dsn"], min_size=1, max_size=4, init=_init)
        try:
            rid = await services.start_run(pool, world["site"], "coverage", {"urls": [world["base"] + "/p/1"]})
            await execute_run(pool, rid)
            run = await pool.fetchrow("SELECT status, summary FROM runs WHERE id = $1", rid)
            ev = await pool.fetchval("SELECT message FROM run_events WHERE run_id = $1 AND kind = 'components_failed'", rid)
            return run, ev
        finally:
            await pool.close()
    run, ev = asyncio.run(go())
    assert run["status"] == "completed" and run["summary"]["wi_error"] is True
    assert ev == "Your components could not be checked: selector engine exploded"


SELECTORS = [".a", ".a-b", ".A", ".z", ".xa", "p.a", "#m .a", "[data-role=price]", "[data-role]", "a:not(.x)",
             "main > p", ".a, #nope", "li:has(.deep)", "[data-x^='p-']", "svg g.a", ".missing"]
TRICKY = ("<html><body><main id='m'><p class='a-b'>1</p><p class=' A x '>2</p><p class='xa'>3</p>"
          "<p class='a\ta a'>4</p><svg><g class='a'>5</g></svg><!-- .missing --><p class='a'>6</p>"
          "<span data-role='price'>7</span><a class='x'>8</a><a>9</a><ul><li><b class='deep'>10</b></li></ul>"
          "<i data-x='p-1'>11</i></main></body></html>")


@pytest.mark.parametrize("sel", SELECTORS)
def test_quick_paths_match_cssselect_exactly(sel):
    """The class index and the literal-word pre-filter are speed-ups only: same elements as cssselect's XPath."""
    import lxml.html
    from cssselect import HTMLTranslator
    from lxml import etree
    from qc6.wi.components import validate
    doc = lxml.html.document_fromstring(TRICKY.encode(), parser=lxml.html.HTMLParser(encoding="utf-8", remove_comments=True))
    expect = [e for e in etree.XPath(HTMLTranslator().css_to_xpath(sel))(doc) if hasattr(e, "tag")]
    got = O.SsrObserver(validate([{"key": "k1", "selectors": [sel]}])).run(TRICKY)["k1"]
    assert got["found"] == bool(expect) and got["count"] == len(expect), (sel, got, len(expect))
    if expect:
        assert got["text"] == " ".join(expect[0].text_content().split())


def test_required_words():
    assert O.required_words(".price-box") == [["price-box"]]
    assert O.required_words("div#Main .a.b") == [["a", "b", "main"]]
    assert O.required_words("a:not(.x)") == [[]] and O.required_words("li:has(.deep)") == [[]]
    assert O.required_words(".a, #b") == [["a"], ["b"]]
    assert O.required_words("[data-x=\"a&b\"]") == [["data-x"]]               # an unusual value is not required
