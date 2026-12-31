"""Website Intelligence WI-4: prices compared across the server HTML, the page after scripts, JSON-LD Offer and the
page's own API (DATA_MISMATCH when they disagree); finance components' auto-lead flag only from the configured
signal (never inferred from EMI visibility) and the plans the API returned (never calculated)."""
import asyncio
import json
import os
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6.wi import components as WC, pricing as P, status as ST  # noqa: E402

H = {"X-QC-User": "lead@wip.test"}


# ------------------------------------------------------------------ amounts
@pytest.mark.parametrize("value, amount", [
    ("Rs 1,299", "1299"), ("₹ 1,00,000.50", "100000.50"), ("EMI ₹999/month", "999"), ("$12.5", "12.5"),
    ("Price: 2 499", "2499"), (1001, "1001"), (12.5, "12.5"), (Decimal("7"), "7"), ("1299", "1299"),
])
def test_amounts_read(value, amount):
    assert P.parse_amount(value) == Decimal(amount)


@pytest.mark.parametrize("value", [None, True, "", "Out of stock", "Pack of 2, 3 sizes", -5, "Call for a price"])
def test_no_amount(value):
    assert P.parse_amount(value) is None


def test_compare():
    assert P.compare({"ssr": "Rs 1,001", "jsonld": 1001, "api": "1001.00"}) == \
        {"amounts": {"ssr": "1001", "jsonld": "1001", "api": "1001.00"}, "compared": 3, "consistent": True}
    assert P.compare({"ssr": "Rs 1,002", "jsonld": 1200})["consistent"] is False
    assert P.compare({"ssr": "Rs 1,002"}) == {"amounts": {"ssr": "1002"}, "compared": 1, "consistent": None}
    assert P.compare({"ssr": "Call us", "jsonld": 5})["consistent"] is None      # one readable source: not compared
    assert P.compare({"other": 1, "ssr": 1})["compared"] == 1


def test_plans_and_values_are_only_what_was_returned():
    f = {"data.plans[].months": [3, 6, 9], "data.price": 1001}
    assert P.plans(f, "data.plans[].months") == [3, 6, 9] and P.plans(f, "data.x") is None and P.plans({}, None) is None
    assert P.first_value(f, "data.plans[].months") == 3 and P.first_value(f, "data.price") == 1001


def test_definition_rules():
    base = {"key": "fin1", "type": "finance", "selectors": [".f"],
            "api": {"url_pattern": "/api/fin/", "fields": ["data.plans[].months", "data.auto"]}}
    ok = WC.validate_one({**base, "finance": {"plans_field": "data.plans[].months",
                                              "auto_lead_signal": {"kind": "api_field", "name": "data.auto"}}})
    assert ok["finance"]["plans_field"] == "data.plans[].months"
    for fin, words in (({"plans_field": "data.other[].x"}, "plans field"),
                       ({"auto_lead_signal": {"kind": "api_field", "name": "data.other"}}, "API fields kept")):
        with pytest.raises(WC.ComponentError) as e:
            WC.validate_one({**base, "finance": fin})
        assert words in str(e.value)
    with pytest.raises(WC.ComponentError):
        WC.validate_one({"key": "p1", "type": "price", "selectors": [".p"],
                         "api": {"url_pattern": "/api/p/", "fields": ["data.price"], "value_field": "data.mrp"}})


# ------------------------------------------------------------------ a real check
COMPONENTS = [
    {"key": "price_block", "type": "price", "selectors": [".price-box"], "expectation": "required",
     "expected_on": {"url_patterns": ["^/p/"]},
     "api": {"url_pattern": "^/api/price/", "fields": ["data.price"], "value_field": "data.price"}},
    {"key": "finance_offer", "type": "finance", "selectors": [".finance"],
     "finance": {"auto_lead_signal": {"kind": "attribute", "name": "data-auto-lead"},
                 "plans_field": "data.plans[].months"},
     "api": {"url_pattern": "^/api/fin/", "fields": ["data.plans[].months"]}},
    {"key": "loan_banner", "type": "finance", "selectors": [".loan"],
     "finance": {"auto_lead_signal": {"kind": "datalayer_key", "name": "autoLead", "yes_values": ["yes"], "no_values": ["no"]}}},
    {"key": "emi_block", "type": "finance", "selectors": [".emi"]},          # no signal configured
]


def ld(price):
    return ('<script type="application/ld+json">' + json.dumps(
        {"@context": "https://schema.org", "@type": "Product", "name": "Kettle", "sku": "FX-1",
         "offers": {"@type": "Offer", "price": str(price), "priceCurrency": "INR"}}) + "</script>")


def page(n, body, head=""):
    return f"<!doctype html><html><head><title>Fixture {n}</title>{head}</head><body><main>{body}</main></body></html>"


FETCH = "<script>fetch('{u}').then(r => r.json()).catch(() => null);</script>"
PAGES = {
    "/p/1": page(1, "<div class='price-box'>Rs 1,001</div><div class='finance' data-auto-lead='true'>Pay in parts</div>"
                    "<div class='loan'>Loan</div>" + FETCH.format(u="/api/price/1") + FETCH.format(u="/api/fin/1"),
                 ld(1001) + "<script>window.dataLayer=[{event:'view_item', autoLead:'yes'}];</script>"),
    "/p/2": page(2, "<div class='price-box'>Rs 1,002</div><div class='finance' data-auto-lead='false'>Pay in parts</div>",
                 ld(1200)),
    # the script changes the price shown after load
    "/p/3": page(3, "<div class='price-box' id='pb'>Rs 1,003</div><div class='finance'>Pay in parts</div>"
                    "<script>window.addEventListener('load', () => setTimeout(() => "
                    "{document.getElementById('pb').textContent = 'Rs 999';}, 30));</script>"),
    "/p/4": page(4, "<div class='price-box'>Call for a price</div>"),
    # an EMI amount is visible, but no auto-lead signal exists: the flag stays UNKNOWN
    "/p/5": page(5, "<div class='price-box'>Rs 5,000</div><div class='emi'>EMI from ₹ 834/month</div>"),
}
API = {"/api/price/1": {"data": {"price": 1001}}, "/api/fin/1": {"data": {"plans": [{"months": 3}, {"months": 6}, {"months": 9}]}}}


class Shop:
    def __init__(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                path = self.path.split("?")[0]
                if path == "/robots.txt":
                    code, ctype, body = 200, "text/plain", "User-agent: *\nAllow: /\n"
                elif path in PAGES:
                    code, ctype, body = 200, "text/html; charset=utf-8", PAGES[path]
                elif path in API:
                    code, ctype, body = 200, "application/json", json.dumps(API[path])
                else:
                    code, ctype, body = 404, "text/plain", "not found"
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
    settings.data_dir = str(tmp_path_factory.mktemp("wi4"))
    shop = Shop()
    import asyncpg
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        await pool.execute("TRUNCATE workspaces CASCADE")
        ws = await services.create_workspace(pool, "WIP Co", "lead@wip.test", "Lee Lead")
        sid = await services.create_site(pool, ws["workspace_id"], "Fixture shop", shop.base, {"rate_rps": 40})
        await pool.execute("UPDATE sites SET settings = settings || $2::jsonb WHERE id = $1", sid,
                           {"components": COMPONENTS, "wi_per_template": 0, "wi_urls": [shop.base + u for u in PAGES]})
        rid = await services.start_run(pool, sid, "coverage", {"urls": [shop.base + u for u in PAGES]})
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


def _obs(w, key):
    r = w["c"].get(f"/api/v2/sites/{w['site']}/wi/observations", params={"component": key}, headers=H).json()
    return {p["url"].replace(w["base"], ""): p for p in r["pages"]}


def test_prices_across_sources(world):
    assert world["status"] == "completed"
    p = _obs(world, "price_block")
    assert p["/p/1"]["status"] == ST.PRESENT
    assert p["/p/1"]["evidence"]["prices"] == {"amounts": {"ssr": "1001", "hydrated": "1001", "jsonld": "1001.0", "api": "1001"},
                                               "compared": 4, "consistent": True}
    assert p["/p/2"]["status"] == ST.DATA_MISMATCH and p["/p/2"]["evidence"]["prices"]["amounts"]["jsonld"] == "1200.0"
    assert p["/p/3"]["status"] == ST.DATA_MISMATCH
    assert p["/p/3"]["evidence"]["prices"]["amounts"] == {"ssr": "1003", "hydrated": "999"}
    assert p["/p/4"]["status"] == ST.PRESENT and p["/p/4"]["evidence"]["prices"]["consistent"] is None


def test_pricing_endpoint(world):
    r = world["c"].get(f"/api/v2/sites/{world['site']}/wi/pricing", headers=H).json()
    assert r["components"]["price_block"] == {"consistent": 2, "mismatch": 2, "not_compared": 1}
    assert r["total_mismatches"] == 2
    assert sorted(m["url"].replace(world["base"], "") for m in r["mismatches"]) == ["/p/2", "/p/3"]


def test_auto_lead_only_from_the_signal(world):
    f = _obs(world, "finance_offer")
    assert f["/p/1"]["evidence"]["auto_lead"] == "YES" and f["/p/2"]["evidence"]["auto_lead"] == "NO"
    assert f["/p/3"]["evidence"]["auto_lead"] == "UNKNOWN"
    assert f["/p/3"]["evidence"]["auto_lead_why"] == "The configured signal was not observed on this page"
    assert f["/p/1"]["evidence"]["plans"] == {"count": 3, "values": [3, 6, 9]}
    assert "plans" not in f["/p/2"]["evidence"]                               # no API call: nothing filled in
    assert _obs(world, "loan_banner")["/p/1"]["evidence"]["auto_lead"] == "YES"     # from the dataLayer key
    emi = _obs(world, "emi_block")["/p/5"]["evidence"]
    assert emi["auto_lead"] == "UNKNOWN" and emi["auto_lead_why"] == "No auto-lead signal is configured for this component"


def test_finance_endpoint(world):
    r = world["c"].get(f"/api/v2/sites/{world['site']}/wi/finance", headers=H).json()
    by = {c["component"]: c for c in r["components"]}
    assert by["finance_offer"]["auto_lead"] == {"YES": 1, "NO": 1, "UNKNOWN": 1} and by["finance_offer"]["pages_with_plans"] == 1
    assert by["emi_block"]["auto_lead"] == {"YES": 0, "NO": 0, "UNKNOWN": 1}


# ------------------------------------------------------------------ WI-6: the component workbook (Report Centre)
def test_component_workbook(world):
    import openpyxl
    from qc6 import report_centre as RC

    async def build():
        import asyncpg
        from qc6.db.pool import _init
        pool = await asyncpg.create_pool(os.environ["QC6_TEST_DATABASE_URL"], min_size=1, max_size=2, init=_init)
        try:
            site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", world["site"]))
            assert await RC.why_not(pool, world["run"], "components") is None
            rid = await RC.enqueue(pool, world["run"], site, "components")
            await pool.execute("UPDATE reports SET status = 'building' WHERE id = $1", rid)
            return await RC.build(pool, rid)
        finally:
            await pool.close()
    out = asyncio.run(build())
    wb = openpyxl.load_workbook(out["path"], read_only=True)
    assert wb.sheetnames == ["Summary", "Pages", "Prices", "Finance", "Component values", "Interactions", "API calls",
                             "Analytics"]
    pages = list(wb["Pages"].iter_rows(values_only=True))
    assert pages[0][:3] == ("URL", "Component", "Status")
    by = {(r[0].replace(world["base"], ""), r[1]): r for r in pages[1:]}
    assert by[("/p/2", "price_block")][2] == "Data mismatch" and by[("/p/1", "price_block")][2] == "Present"
    prices = {r[0].replace(world["base"], ""): r for r in list(wb["Prices"].iter_rows(values_only=True))[1:]}
    assert prices["/p/2"][2] == "No" and prices["/p/1"][2] == "Yes" and prices["/p/4"][2] == "Not compared"
    assert prices["/p/1"][4:8] == ("1001", "1001", "1001.0", "1001")
    fin = {(r[0].replace(world["base"], ""), r[1]): r for r in list(wb["Finance"].iter_rows(values_only=True))[1:]}
    assert fin[("/p/1", "finance_offer")][2:5] == ("YES", None, 3) and fin[("/p/5", "emi_block")][2] == "UNKNOWN"
    api = list(wb["API calls"].iter_rows(values_only=True))
    assert {r[3].replace(world["base"], "") for r in api[1:]} == {"/api/price/1", "/api/fin/1"}
    summary = list(wb["Summary"].iter_rows(values_only=True))
    assert summary[2][0] == "WI score (separate from the SEO score)" and isinstance(summary[2][1], (int, float))
    r = world["c"].get(f"/api/v2/sites/{world['site']}/reports", headers=H).json()
    assert [c for c in r["checks"] if c["id"] == world["run"]][0]["can"]["components"] is True


def test_long_lists_continue_on_new_sheets(tmp_path, monkeypatch):
    import openpyxl
    import xlsxwriter
    from qc6 import xlsx_style as X
    from qc6.wi import workbook as WB
    monkeypatch.setattr(WB, "SHEET_ROWS", 3)
    path = str(tmp_path / "w.xlsx")
    wb = xlsxwriter.Workbook(path, {"constant_memory": True})
    lst = WB._Lists(wb, X.XwStyle(wb), "Pages", WB.PAGES_HEAD, [10] * len(WB.PAGES_HEAD))
    for i in range(7):
        lst.add([f"https://site.test/{i}", "c"] + [""] * (len(WB.PAGES_HEAD) - 2))
    lst.finish("none")
    wb.close()
    book = openpyxl.load_workbook(path, read_only=True)
    assert book.sheetnames == ["Pages", "Pages (2)", "Pages (3)"] and lst.total == 7
    assert [len(list(book[n].iter_rows(values_only=True))) - 1 for n in book.sheetnames] == [3, 3, 1]   # nothing cut
