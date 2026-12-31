"""Website Intelligence WI-9: the values inside components (price, EMI amount, tenure, interest rate, down payment...)
are read in the server HTML, the page after scripts and the component's API, and checked: the sources agree, the EMI
fits the price, tenure and rate shown, the component's price is the page's price, a tenure shown is one the finance
API offers, and required values are shown. Nothing is invented: a value not on the page is not filled in."""
import asyncio
import json
import os
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6.wi import components as WC, fields as F, findings as WF, status as ST  # noqa: E402

H = {"X-QC-User": "lead@wid.test"}


# ------------------------------------------------------------------ reading values from text
@pytest.mark.parametrize("text, want", [
    ("EMI from ₹4,167/month for 12 months at 10.5% p.a.", {"emi_amount": "4167", "tenure_months": "12", "interest_rate": "10.5"}),
    ("Pay ₹ 8,792 x 12 months. No cost EMI. Price ₹1,05,500",
     {"emi_amount": "8792", "tenure_months": "12", "interest_rate": "0", "price": "105500"}),
    ("Instalments of Rs. 2,499 per month over 2 years, interest rate 12%",
     {"emi_amount": "2499", "tenure_months": "24", "interest_rate": "12"}),
    ("Down payment ₹5,000 · Loan amount ₹45,000 · Processing fee ₹499 · 6 EMIs of ₹7,750",
     {"emi_amount": "7750", "tenure_months": "6", "down_payment": "5000", "loan_amount": "45000", "processing_fee": "499"}),
    ("Starting at $83/mo for 12 months", {"emi_amount": "83", "tenure_months": "12"}),
    # a discount is not an interest rate; a bare amount with no label is not an EMI; a warranty is not a tenure
    ("10% off today! EMI ₹999/mo", {"emi_amount": "999"}),
    ("₹4,167 · 1 year warranty", {}),
    ("Easy EMI available", {}),
])
def test_values_read_from_text(text, want):
    spec = F.auto_spec()
    got = F.read_plans(spec, [{f["name"]: text for f in spec["fields"]}])
    assert {k: v["value"] for k, v in (got[0] if got else {}).items()} == want


def test_numbers_are_not_merged_across_elements():
    """Two elements side by side are two numbers ("₹4,167" then "12 months"), not "416712"."""
    from qc6.wi import observe
    import lxml.html
    el = lxml.html.fromstring("<div><span>EMI ₹4,167</span><span>12 months</span><script>var x=9</script></div>")
    assert observe.element_text(el) == "EMI ₹4,167 12 months"


def test_emi_arithmetic():
    sp = {"fields": [{"name": n, "kind": F.KNOWN[n][0], "required": False} for n in F.KNOWN], "tolerance_percent": "1"}

    def run(**v):
        plan = {k: {"value": str(x), "raw": str(x)} for k, x in v.items()}
        return {c["check"]: c for c in F.checks(sp, {"ssr": [plan]}, None, Decimal("50000"), None, ["ssr"])["plans"][0]["checks"]}
    ok = run(emi_amount=4442, tenure_months=12, interest_rate=12)
    assert ok["emi_arithmetic"]["result"] == "ok" and ok["emi_arithmetic"]["method"] == "reducing_balance"
    assert run(emi_amount=4667, tenure_months=12, interest_rate=12)["emi_arithmetic"]["method"] == "flat_rate"
    bad = run(emi_amount=5000, tenure_months=12, interest_rate=12)["emi_arithmetic"]
    assert bad["result"] == "mismatch" and "calculated 4442.44 (reducing balance) or 4666.67 (flat rate)" in bad["detail"]
    assert run(emi_amount=4167, tenure_months=12, interest_rate=0)["emi_arithmetic"]["result"] == "ok"   # 50000 / 12
    # the down payment comes off the price; a loan amount is used as it is
    assert run(emi_amount=3750, tenure_months=12, interest_rate=0, down_payment=5000)["emi_arithmetic"]["result"] == "ok"
    assert run(emi_amount=2000, tenure_months=12, interest_rate=0, loan_amount=24000)["emi_arithmetic"]["result"] == "ok"
    # no rate shown: not checked (never assumed), unless the EMI is the whole price or more
    assert run(emi_amount=4200, tenure_months=12)["emi_arithmetic"]["result"] == "not_checked"
    assert run(emi_amount=60000, tenure_months=12)["emi_arithmetic"]["result"] == "mismatch"
    assert run(emi_amount=4200)["emi_arithmetic"]["result"] == "not_checked"


def test_definitions():
    d = WC.validate_one({"key": "fin", "type": "finance", "selectors": [".f"]})
    assert d["data"]["auto"] and [f["name"] for f in d["data"]["fields"]] == list(F.AUTO_FIELDS)
    assert "data" not in WC.validate_one({"key": "bb", "type": "badge", "selectors": [".b"]})
    for bad, why in [
        ({"fields": [{"name": "emi_amount", "api_field": "data.x"}]}, "must be one of the API fields kept"),
        ({"fields": [{"name": "emi_amount", "kind": "text"}]}, "always read as amount"),
        ({"fields": [{"name": "colour"}]}, "say where the value is"),
        ({"fields": [{"name": "emi_amount", "pattern": "(a)(b)"}]}, "at most one group"),
        ({"plan_selector": "[[", "fields": ["emi_amount"]}, "plan selector"),
        ({"tolerance_percent": 50}, "tolerance"),
    ]:
        with pytest.raises(WC.ComponentError) as e:
            WC.validate_one({"key": "fin", "type": "finance", "selectors": [".f"], "data": bad})
        assert why in str(e.value)
    # the automatic reading is not written out on export, and comes back the same
    comps = WC.validate([{"key": "fin", "type": "finance", "selectors": [".f"]}])
    assert "data" not in WC.export(comps) and WC.parse_import(WC.export(comps)) == comps


# ------------------------------------------------------------------ a real check
COMPONENTS = [
    {"key": "price_block", "type": "price", "selectors": [".price-box"]},
    {"key": "finance_box", "type": "finance", "selectors": [".fin"]},          # values read from its text
    {"key": "emi_table", "type": "finance", "selectors": [".emi-table"],
     "finance": {"plans_field": "data.plans[].months"},
     "api": {"url_pattern": "^/api/plans", "fields": ["data.plans[].months"]},
     "data": {"plan_selector": ".row", "fields": [
         {"name": "emi_amount", "selector": ".emi", "required": True},
         {"name": "tenure_months", "selector": ".months", "required": True},
         {"name": "interest_rate", "selector": ".rate"}]}},
]


def page(n, body):
    return f"<!doctype html><html><head><title>Item {n}</title></head><body><main>{body}</main></body></html>"


def row(months, emi, rate="12% p.a."):
    return f"<tr class='row'><td class='months'>{months} months</td><td class='emi'>₹{emi}</td><td class='rate'>{rate}</td></tr>"


PAGES = {
    # no-cost EMI: 12,000 / 12 = 1,000; the component's price is the page's price
    "/p/1": page(1, "<div class='price-box'>₹12,000</div>"
                    "<div class='fin'>Price ₹12,000 · No cost EMI ₹1,000/month for 12 months</div>"),
    # 12 % a year over 12 months on 50,000: 4,442 by the reducing-balance method
    "/p/2": page(2, "<div class='price-box'>₹50,000</div><div class='fin'>EMI ₹4,442/month for 12 months at 12% p.a.</div>"),
    # no-cost EMI that doesn't fit: 30,000 / 12 is 2,500, the page says 3,000
    "/p/3": page(3, "<div class='price-box'>₹30,000</div><div class='fin'>No cost EMI ₹3,000/month for 12 months</div>"),
    # the script changes the EMI after load: server HTML 999, page after scripts 1,099
    "/p/4": page(4, "<div class='price-box'>₹5,994</div><div class='fin' id='f'>No cost EMI ₹999/month for 6 months</div>"
                    "<script>window.addEventListener('load', () => setTimeout(() => {document.getElementById('f')"
                    ".textContent = 'No cost EMI ₹1,099/month for 6 months';}, 30));</script>"),
    # the finance box quotes another price than the page's price block
    "/p/5": page(5, "<div class='price-box'>₹20,000</div>"
                    "<div class='fin'>Price ₹21,000 · No cost EMI ₹1,750 x 12</div>"),
    # an EMI table: 3 months fits, 6 months doesn't (1,700), 9 months is not a plan the API returns
    "/p/6": page(6, "<div class='price-box'>₹9,000</div><table class='emi-table'>" + row(3, "3,060") + row(6, "1,700")
                    + row(9, "1,051") + "</table><script>fetch('/api/plans').then(r => r.json()).catch(() => null);</script>"),
    # an EMI table that doesn't show the EMI amounts (required)
    "/p/7": page(7, "<div class='price-box'>₹9,000</div><table class='emi-table'><tr class='row'><td class='months'>3 months</td>"
                    "<td>Ask us</td></tr></table>"),
    # "EMI available" and nothing else: nothing is read, nothing is filled in
    "/p/8": page(8, "<div class='price-box'>₹7,000</div><div class='fin'>Easy EMI available</div>"),
}
API = {"/api/plans": {"data": {"plans": [{"months": 3}, {"months": 6}]}}}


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
    settings.data_dir = str(tmp_path_factory.mktemp("wi9"))
    shop = Shop()
    import asyncpg
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run
    urls = [shop.base + u for u in PAGES]

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        await pool.execute("TRUNCATE workspaces CASCADE")
        ws = await services.create_workspace(pool, "WID Co", "lead@wid.test", "Lee Lead")
        sid = await services.create_site(pool, ws["workspace_id"], "Fixture shop", shop.base, {"rate_rps": 40})
        await pool.execute("UPDATE sites SET settings = settings || $2::jsonb WHERE id = $1", sid,
                           {"components": COMPONENTS, "wi_per_template": 0, "wi_urls": urls})
        rid = await services.start_run(pool, sid, "coverage", {"urls": urls})
        await execute_run(pool, rid)
        out = {"site": sid, "run": rid, "status": await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid),
               "fixes": {(r["rule"], r["subject"]): dict(r) for r in await pool.fetch(
                   "SELECT rule, subject, status, pages_affected FROM fixes WHERE site_id = $1 AND rule LIKE 'WI_%'", sid)}}
        await pool.close()
        return out
    w = asyncio.run(seed())
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    with TestClient(app) as c:
        w["c"], w["base"] = c, shop.base
        w["data"] = c.get(f"/api/v2/sites/{w['site']}/wi/data", params={"problems_only": False, "limit": 500}, headers=H).json()
        yield w
    shop.srv.shutdown()


def _page(w, key, path):
    return next(p for p in w["data"]["pages"] if p["component"] == key and p["url"] == w["base"] + path)


def _vals(p, i=0):
    return {k: v["value"] for k, v in p["plans"][i]["fields"].items()}


def _chk(p, i=0):
    return {c["check"]: c for c in p["plans"][i]["checks"]}


def test_values_and_checks_that_pass(world):
    assert world["status"] == "completed"
    p1 = _page(world, "finance_box", "/p/1")
    assert _vals(p1) == {"price": "12000", "emi_amount": "1000", "tenure_months": "12", "interest_rate": "0"}
    assert p1["plans"][0]["fields"]["emi_amount"]["sources"] == {"ssr": "1000", "hydrated": "1000"}
    assert p1["plans"][0]["fields"]["emi_amount"]["consistent"] is True
    c = _chk(p1)
    assert c["emi_arithmetic"]["result"] == "ok" and c["price_matches"]["result"] == "ok"
    assert p1["status"] == ST.PRESENT and p1["problems"] == [] and p1["auto"] is True
    p2 = _page(world, "finance_box", "/p/2")
    assert _chk(p2)["emi_arithmetic"]["method"] == "reducing_balance" and p2["status"] == ST.PRESENT


def test_emi_that_does_not_fit(world):
    p = _page(world, "finance_box", "/p/3")
    c = _chk(p)["emi_arithmetic"]
    assert c["result"] == "mismatch" and c["expected"] == "2500" and p["status"] == ST.DATA_MISMATCH
    assert "EMI 3000 doesn't fit price 30000, 12 months, 0% a year: calculated 2500 (no interest)" in p["problems"]


def test_emi_changed_by_script(world):
    p = _page(world, "finance_box", "/p/4")
    f = p["plans"][0]["fields"]["emi_amount"]
    assert f["sources"] == {"ssr": "999", "hydrated": "1099"} and f["consistent"] is False
    assert "EMI amount: Server HTML 999 vs Page after scripts 1099" in p["problems"]
    assert _chk(p)["emi_arithmetic"]["result"] == "mismatch"      # what visitors see (1,099 x 6) isn't 5,994 either
    assert p["status"] == ST.DATA_MISMATCH


def test_component_price_against_the_page(world):
    p = _page(world, "finance_box", "/p/5")
    assert _chk(p)["price_matches"]["result"] == "mismatch"
    assert "Price in the component 21000 vs the page's price 20000" in p["problems"]
    assert _chk(p)["emi_arithmetic"]["result"] == "ok"           # 21,000 / 12 = 1,750: the box agrees with itself


def test_emi_table_plans(world):
    p = _page(world, "emi_table", "/p/6")
    assert [_vals(p, i) for i in range(3)] == [
        {"emi_amount": "3060", "tenure_months": "3", "interest_rate": "12"},
        {"emi_amount": "1700", "tenure_months": "6", "interest_rate": "12"},
        {"emi_amount": "1051", "tenure_months": "9", "interest_rate": "12"}]
    assert [_chk(p, i)["emi_arithmetic"]["result"] for i in range(3)] == ["ok", "mismatch", "ok"]
    assert [_chk(p, i)["tenure_offered"]["result"] for i in range(3)] == ["ok", "ok", "mismatch"]
    assert "The page shows 9 months; the finance API's plans are 3, 6 months (plan 3)" in p["problems"]
    assert p["auto"] is False and p["status"] == ST.DATA_MISMATCH


def test_required_value_missing(world):
    p = _page(world, "emi_table", "/p/7")
    assert p["missing"] == ["emi_amount"] and p["status"] == ST.BROKEN
    assert _chk(p)["emi_arithmetic"]["result"] == "not_checked"


def test_nothing_invented(world):
    p = _page(world, "finance_box", "/p/8")
    assert p["plans"] == [] and p["problems"] == [] and p["missing"] == [] and p["status"] == ST.PRESENT
    obs = world["c"].get(f"/api/v2/sites/{world['site']}/wi/observations", params={"component": "finance_box"},
                         headers=H).json()
    ev = {x["url"].replace(world["base"], ""): x["evidence"] for x in obs["pages"]}
    shown = {u: e for u, e in ev.items() if u not in ("/p/6", "/p/7")}            # the pages with the finance box
    assert len(shown) == 6 and all(e["auto_lead"] == "UNKNOWN" for e in shown.values())   # an EMI never makes it YES


def test_summary_and_problems_only(world):
    by = {c["component"]: c for c in world["data"]["components"]}
    fb = by["finance_box"]
    assert fb["pages"] == 6 and fb["pages_with_mismatch"] == 3 and fb["auto"] is True
    # /p/4: the EMI shown after scripts (1,099 x 6) doesn't fit the price (5,994) either
    assert fb["values_read"]["emi_amount"] == 5 and fb["checks"]["emi_arithmetic"] == {"ok": 3, "mismatch": 2, "not_checked": 0}
    assert by["emi_table"]["pages_missing_values"] == 1 and by["emi_table"]["checks"]["tenure_offered"]["mismatch"] == 1
    r = world["c"].get(f"/api/v2/sites/{world['site']}/wi/data", headers=H).json()
    assert r["total_pages"] == 5
    assert sorted((p["component"], p["url"].replace(world["base"], "")) for p in r["pages"]) == [
        ("emi_table", "/p/6"), ("emi_table", "/p/7"), ("finance_box", "/p/3"), ("finance_box", "/p/4"), ("finance_box", "/p/5")]


def test_problems_opened_unscored(world):
    f = world["fixes"]
    assert f[("WI_DATA_MISMATCH", "finance_box")]["pages_affected"] == 3
    assert f[("WI_DATA_MISMATCH", "emi_table")]["pages_affected"] == 1
    assert f[("WI_DATA_MISSING", "emi_table")]["pages_affected"] == 1
    assert ("WI_DATA_MISMATCH", "price_block") not in f
    from qc6.domain import score_scope
    assert not score_scope.scored("WI_DATA_MISSING")
    rows = world["c"].get(f"/api/v2/sites/{world['site']}/fixes", params={"view": "all"}, headers=H).json()["fixes"]
    mm = next(r for r in rows if r["rule"] == "WI_DATA_MISSING")
    assert mm["scored"] is False


def test_findings_value_text():
    ev = {"data": {"problems": ["EMI amount: Server HTML 999 vs Page after scripts 1099"], "missing": ["emi_amount"],
                   "compared": True}}
    assert WF.value("WI_DATA_MISMATCH", {}, ev).startswith("EMI amount: Server HTML 999")
    assert WF.value("WI_DATA_MISSING", {}, ev) == "not shown: EMI amount"
    assert WF.rules_for(ST.BROKEN, {"expectation": "optional"}, ev, False) == ["WI_DATA_MISSING", "WI_DATA_MISMATCH"]
    assert WF.decided("WI_DATA_MISMATCH", {}, ST.PRESENT, {"data": {"compared": False}}) is False


def test_workbook_sheet(world):
    import openpyxl
    from qc6 import report_centre as RC

    async def build():
        import asyncpg
        from qc6.db.pool import _init
        pool = await asyncpg.create_pool(os.environ["QC6_TEST_DATABASE_URL"], min_size=1, max_size=2, init=_init)
        try:
            site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", world["site"]))
            rid = await RC.enqueue(pool, world["run"], site, "components")
            await pool.execute("UPDATE reports SET status = 'building' WHERE id = $1", rid)
            return await RC.build(pool, rid)
        finally:
            await pool.close()
    out = asyncio.run(build())
    wb = openpyxl.load_workbook(out["path"], read_only=True)
    rows = list(wb["Component values"].iter_rows(values_only=True))
    head = rows[0]
    by = {(r[0].replace(world["base"], ""), r[1], r[2]): dict(zip(head, r)) for r in rows[1:]}
    r = by[("/p/3", "finance_box", 1)]
    assert r["EMI amount"] == 3000 and r["Tenure (months)"] == 12 and r["Interest rate (% a year)"] == 0
    assert r["EMI check"].startswith("Mismatch: EMI 3000") and r["Expected EMI (calculated for the check)"] == "2500"
    assert r["Read from"] == "Server HTML, Page after scripts" and r["Read from the text by itself"] == "Yes"
    assert by[("/p/6", "emi_table", 3)]["Tenure offered by the API"].startswith("Mismatch: The page shows 9 months")
    # each plan's problem is on that plan's row
    assert [by[("/p/6", "emi_table", i)]["Problems"] or "" for i in (1, 2, 3)] == [
        "", "EMI 1700 doesn't fit price 9000, 6 months, 12% a year: calculated 1552.94 (reducing balance) or 1590 "
            "(flat rate) (plan 2)", "The page shows 9 months; the finance API's plans are 3, 6 months (plan 3)"]
    assert by[("/p/4", "finance_box", 1)]["Problems"].startswith("EMI amount: Server HTML 999 vs Page after scripts 1099; ")
    assert by[("/p/7", "emi_table", 1)]["Required but not shown"] == "EMI amount"
    assert ("/p/8", "finance_box", 1) in by and by[("/p/8", "finance_box", 1)]["EMI amount"] in (None, "")
