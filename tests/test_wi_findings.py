"""Website Intelligence WI-7: component problems in Problems, with the fix lifecycle, not scored.

A fixture shop is checked three times:
  1. a required component is missing on one page, an accordion doesn't open, a price differs from its JSON-LD;
  2. browser views are off: a component absent from the server HTML is NOT_VERIFIED (not "missing") and the click
     doesn't run, so those two fixes are held, not closed; the price still differs between the server HTML and its
     structured data (two sources, no browser needed), so that fix is seen again;
  3. everything is repaired: the three fixes are verified.
"""
import asyncio
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6.domain import rule_checkers as RC, rules as R, score_scope  # noqa: E402
from qc6.wi import findings as WF, status as ST  # noqa: E402

H = {"X-QC-User": "lead@wif.test"}

COMPONENTS = [
    {"key": "trust_badge", "type": "badge", "selectors": [".trust"], "expectation": "required",
     "expected_on": {"url_patterns": ["^/p/"]}},
    {"key": "faq", "type": "accordion", "selectors": [".faq"],
     "interaction": {"click": ".faq-q", "expect": {"state": "visible", "selector": ".faq-a"}}},
    {"key": "price_block", "type": "price", "selectors": [".price-box"]},
    # WI-9: the EMI block must show its amount and tenure (read from its text)
    {"key": "emi_offer", "type": "emi", "selectors": [".emi"],
     "data": {"fields": [{"name": "emi_amount", "required": True}, {"name": "tenure_months", "required": True}]}},
]
STATE = {"fixed": False}


def ld(price):
    return ('<script type="application/ld+json">' + json.dumps({"@context": "https://schema.org", "@type": "Product",
            "name": "Lamp", "sku": "L-1", "offers": {"@type": "Offer", "price": str(price), "priceCurrency": "INR"}}) + "</script>")


def pages():
    ok = STATE["fixed"]
    faq_js = ("<script>document.querySelector('.faq-q').addEventListener('click', () => "
              "{document.querySelector('.faq-a').style.display = 'block';});</script>") if ok else ""
    p1 = ("<div class='trust'>Secure</div><div class='faq'><button class='faq-q'>Q</button>"
          "<div class='faq-a' style='display:none'>A</div></div><div class='price-box'>Rs 2,000</div>" + faq_js +
          ("<div class='emi'>EMI ₹167/month for 12 months</div>" if ok else "<div class='emi'>Pay monthly</div>"))
    p2 = ("<div class='trust'>Secure</div>" if ok else "") + "<div class='price-box'>Rs 2,100</div>"
    body = lambda n, b, head="": f"<!doctype html><html><head><title>Fixture {n}</title>{head}</head><body><main>{b}</main></body></html>"  # noqa: E731
    return {"/p/1": body(1, p1, ld(2000)), "/p/2": body(2, p2, ld(2100 if ok else 2500))}


class Shop:
    def __init__(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                path = self.path.split("?")[0]
                pg = pages()
                code, body = (200, "User-agent: *\nAllow: /\n") if path == "/robots.txt" else \
                    (200, pg[path]) if path in pg else (404, "not found")
                b = body.encode()
                self.send_response(code)
                self.send_header("Content-Type", "text/plain" if path == "/robots.txt" else "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()


def test_rules_registered_unscored():
    for r in WF.RULES:
        assert r in R.RULES and RC.RULE_CHECKER[r] == "wi_components" and not score_scope.scored(r)
    assert R.RULES["WI_COMPONENT_MISSING"].severity == "medium"              # a missing component is not made critical
    assert score_scope.scored("TITLE_MISSING")                                 # other rules keep their scoring


def test_decided():
    faq = COMPONENTS[1]
    assert not WF.decided("WI_COMPONENT_BROKEN", faq, ST.PRESENT, {"interaction": {"ran": False}})
    assert WF.decided("WI_COMPONENT_BROKEN", faq, ST.PRESENT, {"interaction": {"ran": True, "ok": True}})
    assert not WF.decided("WI_COMPONENT_MISSING", COMPONENTS[0], ST.NOT_VERIFIED, {})
    assert not WF.decided("WI_COMPONENT_MISSING", COMPONENTS[0], None, {})
    assert WF.decided("WI_COMPONENT_MISSING", COMPONENTS[0], ST.PRESENT, {})
    assert not WF.decided("WI_DATA_MISMATCH", COMPONENTS[2], ST.PRESENT, {"prices": {"consistent": None}})
    assert WF.decided("WI_DATA_MISMATCH", COMPONENTS[2], ST.PRESENT, {"prices": {"consistent": True}})


@pytest.fixture(scope="module")
def world(migrated, tmp_path_factory):
    from qc6 import services
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("wif"))
    shop = Shop()
    import asyncpg
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run
    urls = [shop.base + u for u in ("/p/1", "/p/2")]
    w = {"base": shop.base, "fixes": []}

    async def check(pool, sid, browser_off=False):
        if browser_off:
            await pool.execute("UPDATE sites SET settings = settings || '{\"wi_per_template\": 0, \"wi_urls\": []}'::jsonb WHERE id = $1", sid)
        else:
            await pool.execute("UPDATE sites SET settings = settings || $2::jsonb WHERE id = $1", sid,
                               {"wi_per_template": 0, "wi_urls": urls})
        rid = await services.start_run(pool, sid, "coverage", {"urls": urls})
        await execute_run(pool, rid)
        rows = await pool.fetch("SELECT rule, subject, status, pages_affected FROM fixes WHERE site_id = $1 AND rule LIKE 'WI_%' "
                                "ORDER BY rule", sid)
        held = await pool.fetch("""SELECT f.rule FROM fix_events e JOIN fixes f ON f.id = e.fix_id
                                   WHERE e.run_id = $1 AND e.kind = 'unverified'""", rid)
        return {"run": rid, "status": await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid),
                "fixes": {r["rule"]: dict(r) for r in rows}, "held": sorted(r["rule"] for r in held),
                "summary": await pool.fetchval("SELECT summary FROM runs WHERE id = $1", rid)}

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        await pool.execute("TRUNCATE workspaces CASCADE")
        ws = await services.create_workspace(pool, "WIF Co", "lead@wif.test", "Lee Lead")
        sid = await services.create_site(pool, ws["workspace_id"], "Fixture shop", shop.base, {"rate_rps": 40})
        await pool.execute("UPDATE sites SET settings = settings || $2::jsonb WHERE id = $1", sid, {"components": COMPONENTS})
        w["site"] = sid
        STATE["fixed"] = False
        w["fixes"].append(await check(pool, sid))
        w["fixes"].append(await check(pool, sid, browser_off=True))
        STATE["fixed"] = True
        w["fixes"].append(await check(pool, sid))
        await pool.close()
    asyncio.run(seed())
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    with TestClient(app) as c:
        w["c"] = c
        yield w
    shop.srv.shutdown()


def test_first_check_opens_one_fix_per_component_problem(world):
    first = world["fixes"][0]
    assert first["status"] == "completed"
    f = first["fixes"]
    assert set(f) == {"WI_COMPONENT_MISSING", "WI_COMPONENT_BROKEN", "WI_DATA_MISMATCH", "WI_DATA_MISSING"}
    assert f["WI_COMPONENT_MISSING"]["subject"] == "trust_badge" and f["WI_COMPONENT_MISSING"]["pages_affected"] == 1
    assert f["WI_COMPONENT_BROKEN"]["subject"] == "faq" and f["WI_DATA_MISMATCH"]["subject"] == "price_block"
    assert f["WI_DATA_MISSING"]["subject"] == "emi_offer" and f["WI_DATA_MISSING"]["pages_affected"] == 1   # WI-9
    assert all(x["status"] == "open" for x in f.values())


def test_problems_screen_shows_them_unscored(world):
    rows = world["c"].get(f"/api/v2/sites/{world['site']}/fixes", params={"view": "all"}, headers=H).json()["fixes"]
    mine = [r for r in rows if str(r.get("rule", "")).startswith("WI_")]
    assert {r["rule"] for r in mine} == set(WF.RULES) and all(r["scored"] is False for r in mine)


def test_browser_unavailable_confirms_nothing(world):
    second = world["fixes"][1]
    f = second["fixes"]
    assert {r: x["status"] for r, x in f.items()} == {r: "open" for r in WF.RULES}
    assert second["held"] == ["WI_COMPONENT_BROKEN", "WI_COMPONENT_MISSING"] and second["summary"]["wi_fixes_held"] == 2


def test_repaired_site_verifies_the_fixes(world):
    third = world["fixes"][2]
    f = third["fixes"]
    assert {r: x["status"] for r, x in f.items()} == {r: "verified" for r in WF.RULES}
