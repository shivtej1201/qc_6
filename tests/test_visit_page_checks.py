"""The visit's page-loading rules (qc6.visit_page_checks): the checks on stored facts, and a real Chromium visit of a
neutral fixture site with one template that shows all six problems and one that shows none."""
import asyncio
import http.server
import os
import socketserver
import threading
from types import SimpleNamespace

import pytest

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

from qc6 import visit_page_checks as vpc  # noqa: E402
from qc6.crawl.pacing import Persona  # noqa: E402
from qc6.workers import visit as V  # noqa: E402
from qc6.workers.visit_stage import VISIT_RULES, findings_from  # noqa: E402

FAST = Persona(think_median_s=0.2, think_min_s=0.05, think_max_s=0.4, scroll_pause_min_s=0.05, scroll_pause_max_s=0.1)
OWN = vpc.own_host("www.example.test")


def facts(**kw):
    base = {"eager_below": [], "eager_count": 0, "viewport_width": 412, "scroll_width": 412, "widest": None,
            "jsonld_types": [], "third_party_scripts": 0, "third_party_hosts": [], "requested_twice": [],
            "preload_unused": [], "server_types": []}
    return {**base, **kw}


def test_a_clean_page_shows_nothing_and_desktop_skips_the_phone_rules():
    assert vpc.check(facts(), "mobile") == {r: None for r in vpc.RULES}
    out = vpc.check(facts(scroll_width=900, server_types=["Product"]), "desktop")
    assert set(out) == set(vpc.RULES) - set(vpc.MOBILE_ONLY) and not any(out.values())


def test_each_rule_fires_on_its_own_evidence():
    out = vpc.check(facts(eager_below=["https://www.example.test/a.jpg"] * 3, eager_count=3, scroll_width=690,
                          widest={"element": "table.prices", "right": 690}, server_types=["Product", "Offer"],
                          jsonld_types=["Offer"], third_party_scripts=21, third_party_hosts=["cdn.other.test"],
                          requested_twice=[["https://www.example.test/app.js", 2]],
                          preload_unused=["https://www.example.test/font.woff2"]), "mobile")
    assert "3 images" in out["IMAGES_EAGER_BELOW_FOLD"] and "a.jpg" in out["IMAGES_EAGER_BELOW_FOLD"]
    assert "690 px wide on a 412 px screen" in out["MOBILE_HORIZONTAL_OVERFLOW"]
    assert "table.prices" in out["MOBILE_HORIZONTAL_OVERFLOW"]
    assert out["MOBILE_STRUCTURED_DATA_MISSING"].startswith("Product in the server HTML")
    assert "21 script files" in out["THIRD_PARTY_SCRIPTS_MANY"] and "cdn.other.test" in out["THIRD_PARTY_SCRIPTS_MANY"]
    assert "app.js (2 times)" in out["STATIC_FILE_REQUESTED_TWICE"]
    assert "font.woff2" in out["PRELOAD_UNUSED"]


@pytest.mark.parametrize("kw", [dict(eager_below=["https://x.test/a.jpg"] * 2, eager_count=2),   # under EAGER_MIN
                                dict(scroll_width=414),                                          # within 2 px
                                dict(third_party_scripts=19),                                    # under the minimum
                                dict(server_types=["Offer"], jsonld_types=["Product", "Offer"])])  # phone has more
def test_thresholds(kw):
    assert not any(vpc.check(facts(**kw), "mobile").values())


def test_recorder_counts_answered_static_requests_and_keeps_compact_facts():
    rec = vpc.Recorder()
    req = lambda url, t="script", m="GET": SimpleNamespace(url=url, resource_type=t, method=m)   # noqa: E731
    for r in (req("https://www.example.test/app.js"), req("https://www.example.test/app.js"),
              req("https://cdn.other.test/t.js"), req("https://www.example.test/api", "fetch"),
              req("https://www.example.test/p.js", m="POST"), req("data:image/png;base64,xx", "image"),
              req("https://www.example.test/far.jpg", "image")):
        rec.on_finished(r)
    rec.settle()
    rec.on_finished(req("https://www.example.test/later.jpg", "image"))         # answered after the page settled
    rec.on_console(SimpleNamespace(type="warning", text="The resource https://www.example.test/f.woff2 was preloaded "
                                                        "using link preload but not used within a few seconds"))
    rec.on_console(SimpleNamespace(type="error", text="The resource x was preloaded using link preload but not used"))
    pp = rec.facts({"below": ["https://www.example.test/far.jpg", "https://www.example.test/later.jpg"],
                    "viewport_width": 412, "scroll_width": 412, "jsonld_types": ["Offer"]},
                   "Product,Offer | error: Expecting value", OWN)
    assert pp["requested_twice"] == [["https://www.example.test/app.js", 2]]
    assert pp["eager_below"] == ["https://www.example.test/far.jpg"] and pp["eager_count"] == 1
    assert pp["third_party_scripts"] == 1 and pp["third_party_hosts"] == ["cdn.other.test"]
    assert pp["preload_unused"] == ["https://www.example.test/f.woff2"]
    assert pp["server_types"] == ["Offer", "Product"]
    assert rec.facts(None) is None                                             # facts not collected


def _visit(url, tpl, device, pp):
    return SimpleNamespace(url=url, device=device, template_id=tpl, status="ok", screenshot=None,
                           render_diff={} if pp is None else {vpc.KEY: pp})


def test_template_threshold_holds_and_missing_facts():
    bad = facts(requested_twice=[["https://www.example.test/app.js", 2]])
    item = lambda rule, v, tpl, value, ev: (rule, v.url, v.device, value, ev)   # noqa: E731
    items, below = vpc.findings({7: [_visit("/a", 7, "desktop", bad), _visit("/b", 7, "desktop", bad),
                                     _visit("/c", 7, "desktop", facts())]}, item)
    assert {(r, u) for r, u, *_ in items} == {("STATIC_FILE_REQUESTED_TWICE", "/a"), ("STATIC_FILE_REQUESTED_TWICE", "/b")}
    assert items[0][4]["examples"] == [["https://www.example.test/app.js", 2]] and items[0][4]["device"] == "desktop"
    items, below = vpc.findings({7: [_visit("/a", 7, "desktop", bad), _visit("/b", 7, "desktop", facts()),
                                     _visit("/c", 7, "desktop", facts())]}, item)
    assert items == [] and ("STATIC_FILE_REQUESTED_TWICE", "", "/a", "desktop") in below     # under half: held
    items, below = vpc.findings({7: [_visit("/a", 7, "mobile", None)]}, item)                  # facts missing: held
    assert items == [] and below == {(r, "", "/a", "mobile") for r in vpc.RULES}
    items, below = vpc.findings({7: [_visit("/a", 7, "desktop", None)]}, item)
    assert below == {(r, "", "/a", "desktop") for r in vpc.RULES if r not in vpc.MOBILE_ONLY}


def test_rules_are_registered_unscored_and_visit_rules():
    from qc6.domain.rule_checkers import CHECKERS
    from qc6.domain.rules import RULES
    from qc6.domain.score_scope import SCORE_EXCLUDED_RULES
    from qc6.ruleset_refs import REFS
    for r in vpc.RULES:
        assert r in VISIT_RULES and r in SCORE_EXCLUDED_RULES and r in REFS, r
        assert RULES[r].scope == "template", r
    assert set(CHECKERS["visit_loading"].rules) == set(vpc.RULES)


# ------------------------------------------------------------------ a real visit
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c63600000020001"
                    "54a24f5d0000000049454e44ae426082")
LD = '<script type="application/ld+json">{"@context":"https://schema.org","@type":"Product","name":"Lamp"}</script>'


# Another site's host for the third-party scripts. Chromium maps it straight to the fixture server (no DNS), so it
# works the same everywhere: "localhost" resolved to IPv6 ::1 first on Windows, where the server doesn't listen.
THIRD_HOST = "cdn.third-party.test"


def _bad(port: int) -> str:
    third = "".join(f'<script src="http://{THIRD_HOST}:{port}/t/{i}.js"></script>' for i in range(vpc.THIRD_PARTY_MIN))
    far = "".join(f'<img src="/img/far{i}.png" width="40" height="40" alt="">' for i in range(vpc.EAGER_MIN))
    return (f'<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>Lamp</title>{LD}<link rel="preload" href="/unused.css" as="style">'
            f'<script src="/nostore.js"></script><script src="/nostore.js"></script>{third}'
            # the phone gets a page without the structured data the server sent
            '<script>if (innerWidth < 600) document.querySelectorAll(\'script[type="application/ld+json"]\')'
            '.forEach(s => s.remove());</script></head><body style="margin:0"><h1>Lamp</h1>'
            '<div style="height:4000px"></div>' + far +
            '<table style="width:700px" class="prices"><tr><td>wide</td></tr></table></body></html>')


GOOD = ('<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>Note'
        '</title>' + LD + '<script src="/app.js"></script></head><body style="margin:0"><h1>Note</h1>'
        '<img src="/img/top.png" width="40" height="40" alt=""><div style="height:4000px"></div>'
        '<img src="/img/far.png" width="40" height="40" alt="" loading="lazy"></body></html>')


class _H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        p, port = self.path, self.server.server_address[1]
        if p.startswith("/bad/"):
            body, ct, cc = _bad(port).encode(), "text/html", "no-store"
        elif p.startswith("/good/"):
            body, ct, cc = GOOD.encode(), "text/html", "no-store"
        elif p.endswith(".js"):
            body, ct, cc = b"void 0;", "application/javascript", "no-store" if p == "/nostore.js" else "max-age=600"
        elif p.endswith(".css"):
            body, ct, cc = b"b{}", "text/css", "max-age=600"
        elif p.endswith(".png"):
            body, ct, cc = PNG, "image/png", "max-age=600"
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        for k, v in (("Content-Type", ct), ("Cache-Control", cc), ("Content-Length", str(len(body)))):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)


class _Server(socketserver.ThreadingTCPServer):
    # The bad page asks for 20 scripts from another host name at once, each on its own HTTP/1.0 connection, and two
    # visitors load pages side by side. Python's default queue of 5 waiting connections can overflow; Linux then
    # drops the extra SYN (the browser retries), Windows may refuse the connection (the request fails).
    request_queue_size = 128
    daemon_threads = True


@pytest.fixture(scope="module")
def loading_site():
    srv = _Server(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def test_a_real_visit_finds_the_six_problems_on_one_template_only(loading_site, monkeypatch, tmp_path):
    from playwright.async_api import async_playwright
    monkeypatch.setattr(V.settings.__class__, "objects_dir", property(lambda self: str(tmp_path)))
    monkeypatch.setattr(V, "Persona", lambda *a, **k: FAST)
    raw = {"schema_types": "Product", "h1_count": 1, "internal_links": 0}
    targets = [V.VisitTarget(f"{loading_site}/{t}/{i}", d, tid, raw)
               for tid, t in ((0, "bad"), (1, "good")) for i, d in enumerate(("mobile", "desktop"))]

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch(args=[f"--host-resolver-rules=MAP {THIRD_HOST} 127.0.0.1"])
            orig_ctx = b.new_context

            async def watched_context(*a, **k):          # every request the browser gave up on, for the message
                ctx = await orig_ctx(*a, **k)
                ctx.on("requestfailed", lambda r: failed.append((r.url, r.failure)))
                return ctx
            b.new_context = watched_context
            orig = V.Visitor.__init__

            def fast_init(self, *a, **k):
                k["persona"] = FAST
                orig(self, *a, **k)
            V.Visitor.__init__ = fast_init
            try:
                return await V.run_visits(b, {"id": 1, "primary_host": "127.0.0.1", "access_token": "tok-test", "settings": {}},
                                          targets,
                                          budget=None, visitors=2)
            finally:
                V.Visitor.__init__ = orig
                await b.close()
    failed: list = []
    results = asyncio.run(go())
    assert all(r.status == "ok" for r in results), [(r.url, r.status, r.error) for r in results]
    third = {(r.url.rsplit("/", 2)[-2], r.device): (r.render_diff.get(vpc.KEY) or {}).get("third_party_scripts")
             for r in results}
    why = f"third-party scripts counted {third}; failed requests ({len(failed)}): {failed[:12]}"
    assert all(isinstance(r.render_diff.get(vpc.KEY), dict) for r in results)
    f = findings_from(results, "127.0.0.1")
    got = {(it.rule, it.template_id, it.evidence["device"]) for it in f["items"] if it.rule in vpc.RULES}
    want = {(r, 0, d) for r in vpc.RULES for d in ("mobile", "desktop") if r not in vpc.MOBILE_ONLY or d == "mobile"}
    seen = {(r.url, r.device): r.render_diff.get(vpc.KEY) for r in results if "/bad/" in r.url}
    if got != want:                                   # pytest.fail: the whole message, never cut
        pytest.fail(f"findings differ: {sorted(got ^ want)}\n{why}\nvisits: {seen}")
    bad = next(r for r in results if "/bad/" in r.url and r.device == "mobile").render_diff[vpc.KEY]
    assert bad["eager_count"] == vpc.EAGER_MIN and bad["third_party_scripts"] == vpc.THIRD_PARTY_MIN
    assert bad["requested_twice"][0][0].endswith("/nostore.js") and bad["requested_twice"][0][1] == 2
    assert bad["preload_unused"][0].endswith("/unused.css")
    assert bad["widest"]["element"] == "table.prices" and bad["scroll_width"] > bad["viewport_width"]
    assert bad["server_types"] == ["Product"] and "Product" not in bad["jsonld_types"]
    good = next(r for r in results if "/good/" in r.url and r.device == "mobile").render_diff[vpc.KEY]
    assert good["jsonld_types"] == ["Product"] and good["requested_twice"] == [] and good["eager_count"] == 0
