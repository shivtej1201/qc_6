"""Search Console in detail (Growth > Overview, All queries), site options for Search Console and Settings > Server,
against a fake Google (no network)."""
import asyncio
import json
import os
from datetime import date, timedelta

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import httpx  # noqa: E402
import pytest  # noqa: E402

from qc6 import search_console as sc, services  # noqa: E402
from test_growth import _service_account  # noqa: E402

B = "https://detail.test"
END = date.today() - timedelta(days=2)


def _period(body):
    """'cur' for the synced window, 'prev' for the one before it (decided by the request's end date)."""
    return "cur" if body["endDate"] == END.isoformat() else "prev"


QUERY = {"cur": [("acme loan", 100, 1000, 1.2), ("personal loan", 150, 5000, 6.0), ("emi calculator", 30, 900, 12.0)],
         "prev": [("acme loan", 80, 900, 1.4), ("personal loan", 60, 4000, 9.0), ("old query", 20, 300, 8.0)]}
PAGE = {"cur": [(f"{B}/product/0", 200, 4000, 5.0), (f"{B}/article/0", 30, 900, 11.0)],
        "prev": [(f"{B}/product/0/", 50, 3000, 8.0), (f"{B}/article/0", 60, 1200, 9.0)]}
DIM = {("device", "cur"): [("MOBILE", 200, 5000), ("DESKTOP", 80, 1900)], ("device", "prev"): [("MOBILE", 100, 3500), ("DESKTOP", 40, 1700)],
       ("country", "cur"): [("ind", 250, 6000), ("usa", 30, 900)], ("country", "prev"): [("ind", 120, 4800)]}
TYPE = {("web", "cur"): (280, 6900), ("image", "cur"): (5, 400), ("web", "prev"): (140, 5200)}


@pytest.fixture(scope="module")
def world(migrated, tmp_path_factory):
    tmp = tmp_path_factory.mktemp("detail")
    os.environ["GOOGLE_SERVICE_ACCOUNT_FILE"] = _service_account(tmp)
    seen = {"bodies": []}

    def row(keys, c, i, pos):
        return {"keys": keys, "clicks": c, "impressions": i, "ctr": c / i if i else 0, "position": pos}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "ya29.test", "expires_in": 3600})
        if req.method == "GET" and req.url.path.endswith("/sitemaps"):
            return httpx.Response(200, json={"sitemap": [
                {"path": f"{B}/sitemap.xml", "type": "sitemap", "isSitemapsIndex": False, "isPending": False,
                 "lastSubmitted": "2026-11-01T10:00:00Z", "lastDownloaded": "2026-12-01T10:00:00.5Z", "warnings": "2", "errors": "0",
                 "contents": [{"type": "web", "submitted": "10", "indexed": "0"}, {"type": "image", "submitted": "4", "indexed": "0"}]}]})
        body = json.loads(req.content)
        seen["bodies"].append(body)
        dims, per = body.get("dimensions") or [], _period(body)
        if body.get("startRow", 0) > 0:
            return httpx.Response(200, json={"rows": []})
        if dims == ["query", "page"]:
            return httpx.Response(200, json={"rows": [row(["acme loan", f"{B}/"], 100, 1000, 1.2),
                                                      row(["personal loan", f"{B}/product/0"], 140, 4500, 6.0),
                                                      row(["personal loan", f"{B}/article/0"], 10, 500, 14.0),
                                                      row(["emi calculator", f"{B}/article/0"], 30, 900, 12.0)]})
        if dims == ["page", "date"]:
            return httpx.Response(200, json={"rows": [row([f"{B}/product/0", END.isoformat()], 200, 4000, 5.0)]})
        if dims == ["date"]:
            start = date.fromisoformat(body["startDate"])
            n = (END - start).days + 1
            mid = start + timedelta(days=n // 2)            # the first half of the range is the previous period
            return httpx.Response(200, json={"rows": [row([(start + timedelta(days=i)).isoformat()],
                                                          10 if start + timedelta(days=i) >= mid else 5,
                                                          100 if start + timedelta(days=i) >= mid else 80, 7.0) for i in range(n)]})
        if dims in (["device"], ["country"]):
            return httpx.Response(200, json={"rows": [row([k], c, i, 6.0) for k, c, i in DIM.get((dims[0], per), [])]})
        if dims == ["query"]:
            return httpx.Response(200, json={"rows": [row([k], c, i, p) for k, c, i, p in QUERY[per]]})
        if dims == ["page"]:
            return httpx.Response(200, json={"rows": [row([k], c, i, p) for k, c, i, p in PAGE[per]]})
        if not dims and body.get("type"):
            t = TYPE.get((body["type"], per))
            return httpx.Response(200, json={"rows": [row([], t[0], t[1], 6.5)] if t else []})
        return httpx.Response(400)
    sc.set_transport(httpx.MockTransport(handler))
    import asyncpg
    from qc6.db.pool import _init

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        await services.create_workspace(pool, "Server", "first@detail.test", "First")     # never the site's workspace
        ws = await services.create_workspace(pool, "Detail Co", "d@detail.test", "Dev")
        sid = await services.create_site(pool, ws["workspace_id"], "Detail", B, {"gsc_property": "sc-domain:detail.test"})
        await services.add_member(pool, ws["workspace_id"], "v@detail.test", "Vee", "viewer")
        first = await pool.fetchval("SELECT min(id) FROM workspaces")
        await services.add_member(pool, first, "admin@detail.test", "Admin", "owner")
        return pool, sid
    loop = asyncio.new_event_loop()
    pool, sid = loop.run_until_complete(seed())
    yield {"loop": loop, "pool": pool, "site": sid, "seen": seen}
    sc.set_transport(None)
    os.environ.pop("GOOGLE_SERVICE_ACCOUNT_FILE", None)
    loop.run_until_complete(pool.execute("DELETE FROM app_config"))
    loop.run_until_complete(pool.close())
    loop.close()


def _client():
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    return TestClient(app)


H = {"X-QC-User": "d@detail.test"}


def test_sync_fetches_the_detail(world):
    w = world
    with _client() as c:
        out = c.post(f"/api/v2/sites/{w['site']}/growth/sync", headers=H).json()
        assert out["detail"] is True and out["detail_error"] is None and out["days"] == 28
        n = w["loop"].run_until_complete(w["pool"].fetchrow(
            """SELECT (SELECT count(*) FROM search_site_days WHERE site_id = $1) AS days,
                      (SELECT count(*) FROM search_dims WHERE site_id = $1) AS dims,
                      (SELECT count(*) FROM search_sitemaps WHERE site_id = $1) AS sitemaps,
                      (SELECT prev_end FROM search_syncs WHERE site_id = $1) AS prev_end""", w["site"]))
        assert n["days"] == 56 and n["sitemaps"] == 1 and n["prev_end"] == END - timedelta(days=28)
        assert n["dims"] == 4 + 3 + 3 + 6 + 4            # devices, countries, types, queries, pages (both periods)


def test_overview(world):
    w = world
    with _client() as c:
        assert c.patch(f"/api/v2/sites/{w['site']}", json={"brand_terms": ["Acme", " acme ", ""]}, headers=H).status_code == 200
        o = c.get(f"/api/v2/sites/{w['site']}/growth/overview", headers=H).json()
    t = o["totals"]
    assert o["period"]["days"] == 28 and o["detail"] and o["brand_terms"] == ["Acme"]
    assert t["cur"]["clicks"] == 280 and t["prev"]["clicks"] == 140 and t["change"]["clicks"] == 100.0
    assert t["cur"]["impressions"] == 2800 and t["change"]["impressions"] == 25.0 and t["change"]["position"] == 0
    assert len(o["days"]) == 28 and len(o["prev_days"]) == 28 and o["days"][0]["day"] == (END - timedelta(days=27)).isoformat()
    assert [(d["key"], d["clicks"], d["prev_clicks"]) for d in o["devices"]] == [("MOBILE", 200, 100), ("DESKTOP", 80, 40)]
    assert [(d["key"], d["prev_clicks"]) for d in o["countries"]] == [("ind", 120), ("usa", None)]
    assert [(d["key"], d["clicks"]) for d in o["types"]] == [("web", 280), ("image", 5)]
    assert o["brand"]["cur"]["branded"]["clicks"] == 100 and o["brand"]["cur"]["other"]["clicks"] == 180
    assert o["brand"]["prev"]["other"]["queries"] == 2
    assert o["churn"] == {"new": 1, "lost": 1, "queries": 3}
    assert {b["band"]: b.get("cur", {}).get("queries") for b in o["bands"]} == {"1-3": 1, "4-10": 1, "11-20": 1, "21-50": None, "51+": None}
    m = o["movers"]
    assert [(x["key"], x["change"]) for x in m["queries_up"]] == [("personal loan", 90), ("emi calculator", 30), ("acme loan", 20)]
    assert [(x["key"], x["change"]) for x in m["queries_down"]] == [("old query", -20)]
    assert [x["key"] for x in m["pages_down"]] == [f"{B}/article/0"]
    sm = o["sitemaps"][0]
    assert sm["submitted"] == 14 and sm["warnings"] == 2 and sm["errors"] == 0 and sm["last_downloaded"].startswith("2026-12-01")


def test_all_queries(world):
    w = world
    u = f"/api/v2/sites/{w['site']}/growth/queries"
    with _client() as c:
        r = c.get(u, headers=H).json()
        assert r["counts"]["all"] == 4 and r["counts"]["branded"] == 1 and r["counts"]["new"] == 1 and r["counts"]["lost"] == 1
        assert r["counts"]["top3"] == 1 and r["counts"]["striking"] == 2 and r["counts"]["page2"] == 1 and r["counts"]["falling"] == 1
        top = r["rows"][0]
        assert (top["query"], top["clicks"], top["prev_clicks"], top["change"], top["pages"]) == ("personal loan", 150, 60, 90, 2)
        assert top["top_page"] == f"{B}/product/0" and top["branded"] is False and r["detail"] is True
        lost = c.get(u + "?show=lost", headers=H).json()["rows"]
        assert [(x["query"], x["clicks"], x["prev_clicks"], x["change"]) for x in lost] == [("old query", 0, 20, -20)]
        assert [x["query"] for x in c.get(u + "?show=new", headers=H).json()["rows"]] == ["emi calculator"]
        assert [x["query"] for x in c.get(u + "?sort=change&dir=asc&limit=2", headers=H).json()["rows"]] == ["old query", "acme loan"]
        assert [x["query"] for x in c.get(u + "?q=LOAN&sort=query&dir=asc", headers=H).json()["rows"]] == ["acme loan", "personal loan"]
        assert c.get(u + "?show=branded", headers=H).json()["rows"][0]["query"] == "acme loan"
        for bad in ("show=nope", "sort=x", "dir=up"):
            assert c.get(f"{u}?{bad}", headers=H).status_code == 400
        csv = c.get(u + ".csv?show=all", headers=H)
        lines = csv.text.lstrip("﻿").splitlines()
        assert lines[0].startswith("Query,Branded,Clicks") and len(lines) == 5
        assert lines[1] == f"personal loan,no,150,5000,3.0,6.0,60,4000,9.0,90,2,{B}/product/0"
        q = c.get(f"/api/v2/sites/{w['site']}/growth/query", params={"query": "personal loan"}, headers=H).json()
        assert [p["page"] for p in q["pages"]] == [f"{B}/product/0", f"{B}/article/0"]
        # All URLs: the change against the previous period, with /product/0/ (trailing slash) matched to /product/0
        rows = {x["url"]: x for x in c.get(f"/api/v2/sites/{w['site']}/growth/urls", headers=H).json()["rows"]}
        p0 = rows[f"{B}/product/0"]
        assert p0["prev_clicks"] == 50 and p0["change"] == 150


def test_search_console_site_options(world):
    w = world
    s = f"/api/v2/sites/{w['site']}"
    with _client() as c:
        r = c.patch(s, json={"gsc_days": 90, "auto_inspect": False, "auto_inspect_limit": 300,
                             "striking_min_impressions": 100, "cannibal_min_impressions": 50}, headers=H)
        st = r.json()["settings"]
        assert r.status_code == 200 and st["gsc_days"] == 90 and st["auto_inspect"] is False and st["auto_inspect_limit"] == 300
        assert c.patch(s, json={"gsc_days": 3}, headers=H).status_code == 422
        assert c.patch(s, json={"brand_terms": ["x" * 81]}, headers=H).status_code == 400
        assert c.patch(s, json={"gsc_days": 90}, headers={"X-QC-User": "v@detail.test"}).status_code == 403
        g = c.get(s + "/growth/search", headers=H).json()
        assert g["thresholds"] == {"striking_min_impressions": 100, "cannibal_min_impressions": 50}
        w["seen"]["bodies"].clear()
        out = c.post(s + "/growth/sync", headers=H).json()
        assert out["days"] == 90 and date.fromisoformat(out["end"]) - date.fromisoformat(out["start"]) == timedelta(days=89)
        assert any(b.get("dimensions") == ["date"] and b["startDate"] == (END - timedelta(days=179)).isoformat() for b in w["seen"]["bodies"])
        assert c.patch(s, json={"auto_inspect_limit": 0}, headers=H).json()["settings"].get("auto_inspect_limit") is None


def test_detail_failure_keeps_the_main_sync(world):
    w = world
    calls = {"n": 0}

    def handler(req):
        if req.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        body = json.loads(req.content)
        if body.get("dimensions") in (["query", "page"], ["page", "date"]):
            calls["n"] += 1
            return httpx.Response(200, json={"rows": []})
        return httpx.Response(500)
    sc.set_transport(httpx.MockTransport(handler))
    try:
        with _client() as c:
            out = c.post(f"/api/v2/sites/{w['site']}/growth/sync", headers=H).json()
            assert out["detail"] is False and "HTTP 500" in out["detail_error"] and calls["n"] == 2
            o = c.get(f"/api/v2/sites/{w['site']}/growth/overview", headers=H).json()
            assert "HTTP 500" in o["detail_error"]
    finally:
        w["loop"].run_until_complete(w["pool"].execute("UPDATE sites SET settings = settings - 'gsc_days' WHERE id = $1", w["site"]))


def test_server_settings(world):
    from qc6 import runtime_config
    w = world
    w["loop"].run_until_complete(w["pool"].execute("DELETE FROM app_config"))   # start from no saved server settings
    logged = w["loop"].run_until_complete(w["pool"].fetchval("SELECT count(*) FROM audit_log WHERE action = 'server.settings'"))
    runtime_config._apply({})
    A = {"X-QC-User": "admin@detail.test"}
    os.environ["QC6_GSC_INSPECT_AGAIN_DAYS"] = "9"
    try:
        with _client() as c:
            mine = c.get("/api/v2/server-settings", headers=H).json()
            assert mine["can_edit"] is False                   # an owner, but not of the server's first workspace
            assert c.put("/api/v2/server-settings", json={"values": {"GSC_INSPECT_AUTO": "5"}}, headers=H).status_code == 403
            assert c.put("/api/v2/server-settings", json={"values": {"GSC_INSPECT_AUTO": "5"}},
                         headers={"X-QC-User": "v@detail.test"}).status_code == 403
            r = c.get("/api/v2/server-settings", headers=A).json()
            by = {s["key"]: s for s in r["settings"]}
            assert r["can_edit"] and by["GSC_INSPECT_AGAIN_DAYS"]["value"] == "9" and by["GSC_INSPECT_AGAIN_DAYS"]["source"] == "environment"
            assert by["GSC_INSPECT_AUTO"]["source"] == "default" and by["GSC_INSPECT_AUTO"]["value"] == "1000"
            assert "SECRET_KEY" not in by and "DATABASE_URL" not in by and all("API_KEY" not in k for k in by)
            ok = c.put("/api/v2/server-settings", json={"values": {"GSC_INSPECT_AUTO": "5", "KEEP_HTML": "on",
                                                                  "GSC_INSPECT_AGAIN_DAYS": "3", "AI_PROVIDER": "gemini"}}, headers=A)
            assert ok.status_code == 200 and ok.json()["saved"]["KEEP_HTML"] == "true"
            from qc6 import html_store, url_inspection
            assert url_inspection.auto_per_day() == 5 and url_inspection.again_days() == 3 and html_store.enabled()
            by = {s["key"]: s for s in ok.json()["settings"]}
            assert by["GSC_INSPECT_AUTO"]["source"] == "app" and by["GSC_INSPECT_AUTO"]["updated_by"] == "Admin"
            for bad in ({"GSC_INSPECT_AUTO": "9999"}, {"GSC_INSPECT_AUTO": "x"}, {"AI_PROVIDER": "nope"}, {"SECRET_KEY": "a"},
                        {"NU_URL": "file:///etc/passwd"}, {"DATABASE_URL": None}):
                assert c.put("/api/v2/server-settings", json={"values": bad}, headers=A).status_code == 400, bad
            assert url_inspection.auto_per_day() == 5                  # a refused change saves nothing
            back = c.put("/api/v2/server-settings", json={"values": {"GSC_INSPECT_AGAIN_DAYS": None, "KEEP_HTML": "__reset__"}}, headers=A)
            by = {s["key"]: s for s in back.json()["settings"]}
            assert by["GSC_INSPECT_AGAIN_DAYS"]["value"] == "9" and by["GSC_INSPECT_AGAIN_DAYS"]["source"] == "environment"
            assert url_inspection.again_days() == 9 and not html_store.enabled()
            log = w["loop"].run_until_complete(w["pool"].fetchval("SELECT count(*) FROM audit_log WHERE action = 'server.settings'"))
            assert log - logged == 2
    finally:
        w["loop"].run_until_complete(w["pool"].execute("DELETE FROM app_config"))
        w["loop"].run_until_complete(runtime_config.apply(w["pool"]))
        assert os.environ.get("QC6_GSC_INSPECT_AUTO") is None       # the environment is as it was before the test
        os.environ.pop("QC6_GSC_INSPECT_AGAIN_DAYS", None)
