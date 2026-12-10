"""Technical SEO gaps: links to non-canonical / noindex pages, indexable parameter URLs, Search Console against the crawl,
Google's URL Inspection (bulk, within the daily allowance), and a lazy-loaded main (LCP) image."""
import asyncio
import json
import os
import threading
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import httpx  # noqa: E402
import pytest  # noqa: E402

from qc6 import search_console as sc, services, tech_checks as T, url_inspection as UI  # noqa: E402
from qc6.domain import rules as R  # noqa: E402
from qc6.workers.runner import execute_run  # noqa: E402


def page(title, links=(), canonical=None, noindex=False):
    head = f"<title>{title} page title</title><meta name='description' content='{title} description text for the tests here.'>"
    if canonical:
        head += f"<link rel='canonical' href='{canonical}'>"
    if noindex:
        head += "<meta name='robots' content='noindex'>"
    body = "".join(f"<a href='{h}'>{h}</a> " for h in links)
    return f"<html lang='en'><head>{head}</head><body><nav>{body}</nav><main><h1>{title}</h1><p>Text about {title}.</p></main></body></html>"


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        b = f"http://{self.headers['Host']}"
        P = {
            "/": page("Home", ["/a", "/copy", "/cart", "/list?sort=price", "/list?page=2", "/list", "/quiet", "/notidx"]),
            "/a": page("A", ["/"]), "/copy": page("Copy", canonical=f"{b}/a"), "/cart": page("Cart", noindex=True),
            "/list": page("List"), "/list?sort=price": page("List by price"), "/list?page=2": page("List 2"),
            "/quiet": page("Quiet"), "/notidx": page("Not indexed"),
        }
        if self.path == "/moved-away":
            self.send_response(301); self.send_header("Location", "/a"); self.end_headers(); return
        if self.path not in P:
            self.send_response(404); self.end_headers(); self.wfile.write(b"gone"); return
        body = P[self.path].encode()
        self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers(); self.wfile.write(body)


def _service_account(tmp_path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    p = tmp_path / "sa.json"
    p.write_text(json.dumps({"type": "service_account", "client_email": "qc@test.iam.gserviceaccount.com", "private_key": pem,
                             "token_uri": "https://oauth2.googleapis.com/token"}))
    return str(p)


PATHS = ["/", "/a", "/copy", "/cart", "/list", "/list?sort=price", "/list?page=2", "/quiet", "/notidx", "/gone", "/moved-away"]


@pytest.fixture(scope="module")
def checked(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("tech"))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    import asyncpg
    from qc6.db.pool import _init
    end = date.today() - timedelta(days=2)
    start = end - timedelta(days=27)

    async def go():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        ws = await services.create_workspace(pool, "Tech Co", "t@tech.test", "Tara")
        sid = await services.create_site(pool, ws["workspace_id"], "Tech", base, {"rate_rps": 40})
        # Search Console: impressions for /a, a page that now 404s and one that now redirects (synced before the check)
        await pool.execute("INSERT INTO search_syncs (site_id, start_date, end_date, gsc_rows) VALUES ($1, $2, $3, 3)", sid, start, end)
        await pool.executemany("INSERT INTO search_page_days (site_id, page, day, clicks, impressions, position) VALUES ($1, $2, $3, 1, $4, 8)",
                               [(sid, base + p, end, n) for p, n in (("/a", 900), ("/gone", 400), ("/moved-away", 50))])
        await pool.executemany("""INSERT INTO url_inspections (site_id, url, verdict, coverage_state, google_canonical, user_canonical)
                                  VALUES ($1, $2, $3, $4, $5, $6)""", [
            (sid, base + "/notidx", "NEUTRAL", "Crawled - currently not indexed", None, None),
            (sid, base + "/a", "PASS", "Submitted and indexed", base + "/list", base + "/a"),
            (sid, base + "/quiet", "PASS", "Submitted and indexed", base + "/quiet", base + "/quiet")])
        urls = [base + p for p in PATHS]
        rid = await services.start_run(pool, sid, "coverage", {"urls": urls, "images": False,
                                                               "_sitemaps": [base + "/sitemap.xml"], "_sm_idx": [0] * len(urls)})
        await execute_run(pool, rid)
        fixes = await pool.fetch("""SELECT f.rule, f.title, f.subject, array_agg(DISTINCT fd.page_url) AS pages FROM fixes f
                                    JOIN findings fd ON fd.fix_id = f.id WHERE f.site_id = $1 GROUP BY f.id""", sid)
        summary = await pool.fetchval("SELECT summary FROM runs WHERE id = $1", rid)
        await pool.close()
        return sid, rid, [dict(r) for r in fixes], summary
    out = asyncio.run(go())
    srv.shutdown()
    return base, out


def _fix(fixes, rule, base):
    return sorted((f["subject"][len(base):] if f["subject"].startswith(base) else f["subject"],
                   tuple(sorted(p[len(base):] for p in f["pages"]))) for f in fixes if f["rule"] == rule)


def test_link_targets(checked):
    base, (_, _, fixes, _) = checked
    assert _fix(fixes, "LINK_TO_NON_CANONICAL", base) == [("/copy", ("/",))]
    assert _fix(fixes, "LINK_TO_NOINDEX", base) == [("/cart", ("/",))]
    t = [f["title"] for f in fixes if f["rule"] == "LINK_TO_NON_CANONICAL"][0]
    assert t == "1 page links to a page whose canonical is another address"


def test_parameter_urls(checked):
    base, (_, _, fixes, _) = checked
    got = [p for f in fixes if f["rule"] == "PARAMETER_URL_INDEXABLE" for p in f["pages"]]
    assert [p[len(base):] for p in got] == ["/list?sort=price"]          # ?page=2 is pagination: left alone


def test_search_console_against_the_crawl(checked):
    base, (_, _, fixes, summary) = checked
    bad = {p[len(base):] for f in fixes if f["rule"] == "SEARCH_PAGE_NOT_OK" for p in f["pages"]}
    assert bad == {"/gone", "/moved-away"}
    titles = sorted(f["title"] for f in fixes if f["rule"] == "SEARCH_PAGE_NOT_OK")
    assert titles[0].startswith("A page Google shows in search is broken (404)") and "redirected to" in titles[1]
    quiet = {p[len(base):] for f in fixes if f["rule"] == "SITEMAP_PAGE_NO_IMPRESSIONS" for p in f["pages"]}
    assert "/quiet" in quiet and "/a" not in quiet and "/copy" not in quiet and "/cart" not in quiet
    assert _fix(fixes, "GOOGLE_NOT_INDEXED", base) == [("", ("/notidx",))]
    assert _fix(fixes, "GOOGLE_OTHER_CANONICAL", base) == [("/list", ("/a",))]
    assert summary["link_graph"]["search_problems"] >= 5


def test_pure_search_rules_need_fresh_enough_data():
    p = [{"url": "https://s.test/x", "http_status": 200, "in_sitemap": True}]
    assert T.search_problems(p, {}, 0) == []                             # no usable sync: no claim about impressions
    assert T.search_problems(p, {}, 10) == []                            # too few days to mean anything
    assert [r[1] for r in T.search_problems(p, {}, 28)] == ["SITEMAP_PAGE_NO_IMPRESSIONS"]
    assert T.search_problems([{**p[0], "noindex": True}], {"https://s.test/x": 5}, 28)[0][3]["value"] == "noindex"
    assert T.parameter_problems([{"url": "https://s.test/l?utm_source=a&id=2", "http_status": 200,
                                  "canonical_url": "https://s.test/l"}]) == []          # canonical to the clean URL: fine
    assert R.lint_copy() == []


def test_url_inspection_in_bulk(checked, tmp_path, monkeypatch, migrated):
    import asyncpg
    from qc6.db.pool import _init
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    base, (sid, rid, _, _) = checked
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_FILE", _service_account(tmp_path))
    monkeypatch.setenv("QC6_GSC_INSPECT_PER_DAY", "8")
    asked = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "ya29.t", "expires_in": 3600})
        assert req.headers["authorization"] == "Bearer ya29.t"
        body = json.loads(req.content)
        if "searchAnalytics" in req.url.path:                         # a sync: nothing new from Google
            return httpx.Response(200, json={"rows": []})
        assert req.url.path == "/v1/urlInspection/index:inspect"
        if body["siteUrl"] != "sc-domain:tech.test":
            return httpx.Response(403)                                # another test module's site
        u = body["inspectionUrl"]
        asked.append(u[len(base):])
        if u.endswith("/list"):
            return httpx.Response(500, json={"error": {"message": "backend error"}})
        idx = not u.endswith("/quiet")
        return httpx.Response(200, json={"inspectionResult": {"indexStatusResult": {
            "verdict": "PASS" if idx else "NEUTRAL", "coverageState": "Submitted and indexed" if idx else "Discovered - currently not indexed",
            "robotsTxtState": "ALLOWED", "indexingState": "INDEXING_ALLOWED", "pageFetchState": "SUCCESSFUL",
            "lastCrawlTime": "2026-12-01T10:00:00Z", "googleCanonical": u, "userCanonical": u, "crawledAs": "MOBILE"}}})
    sc.set_transport(httpx.MockTransport(handler))
    try:
        with TestClient(app) as c:
            H = {"X-QC-User": "t@tech.test"}
            assert c.post(f"/api/v2/sites/{sid}/growth/inspect", json={"limit": 5}, headers=H).status_code == 400   # no property yet
            assert c.patch(f"/api/v2/sites/{sid}", json={"gsc_property": "sc-domain:tech.test"}, headers=H).status_code == 200
            # the three rows seeded by the fixture were inspected today: 8 - 3 = 5 left
            r = c.post(f"/api/v2/sites/{sid}/growth/inspect", json={"limit": 50}, headers=H).json()
            assert r["queued"] == 5 and r["inspected"] + r["errors"] == 5 and r["left_today"] == 0
            # most important first: pages with impressions (/gone, /moved-away; /a was inspected today), then shallow pages
            assert asked[:2] == ["/gone", "/moved-away"] and "/a" not in asked and "/quiet" not in asked
            r2 = c.post(f"/api/v2/sites/{sid}/growth/inspect", json={"limit": 50}, headers=H).json()
            assert r2["queued"] == 0 and "allowance" in r2["note"]
            u = f"/api/v2/sites/{sid}/growth/urls"
            d = c.get(u, headers=H).json()
            assert d["inspect"] == {"per_day": 8, "used_today": 8} and d["counts"]["inspected"] == 8
            assert d["counts"]["not_indexed"] == 1 and d["counts"]["other_canonical"] == 1
            ni = c.get(u + "?show=not_indexed", headers=H).json()["rows"]
            assert [(x["url"][len(base):], x["coverage_state"]) for x in ni] == [("/notidx", "Crawled - currently not indexed")]
            oc = c.get(u + "?show=other_canonical", headers=H).json()["rows"]
            assert [(x["url"][len(base):], x["google_canonical"][len(base):]) for x in oc] == [("/a", "/list")]
            one = c.get(f"/api/v2/sites/{sid}/growth/url", params={"url": base + "/gone"}, headers=H).json()
            assert one["inspection"]["verdict"] == "PASS" and one["inspection"]["crawled_as"] == "MOBILE"
            if "/list" in asked:
                e = c.get(f"/api/v2/sites/{sid}/growth/url", params={"url": base + "/list"}, headers=H).json()["inspection"]
                assert e["error"].startswith("HTTP 500: backend error")
            csv = c.get(u + ".csv?show=not_indexed", headers=H).text.lstrip("﻿").splitlines()
            assert csv[0].endswith("Google index,Google's canonical,Inspected") and "Crawled - currently not indexed" in csv[1]
            assert c.post(f"/api/v2/sites/{sid}/growth/inspect", json={"limit": 0}, headers=H).status_code == 422

            # Google reports "/quiet/" and the check crawled "/quiet": one row, with Google's figures
            async def add_slash():
                db = await asyncpg.connect(migrated)
                await db.execute("INSERT INTO search_rows (site_id, query, page, clicks, impressions, ctr, position) VALUES ($1, 'quiet', $2, 4, 70, 0.057, 5)",
                                 sid, base + "/quiet/")
                await db.close()
            asyncio.run(add_slash())
            q = c.get(u + "?q=quiet", headers=H).json()
            assert [(x["url"][len(base):], x["crawled"], x["impressions"], x["verdict"]) for x in q["rows"]] == [("/quiet", True, 70, "PASS")]
            assert c.get(f"/api/v2/sites/{sid}/growth/url", params={"url": base + "/quiet"}, headers=H).json()["total_queries"] == 1

        # the worker's daily run: today's allowance is used, so it asks nothing, and only once a day
        async def daily():
            pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
            try:
                first = [r for r in await UI.daily(pool) if r["site_id"] == sid]
                again = [r for r in await UI.daily(pool) if r["site_id"] == sid]
                site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
                recent = await T.fresh_sync(pool, site)                      # the fixture's sync is from today
                os.environ["QC6_GSC_SYNC_MAX_AGE_HOURS"] = "0"
                try:
                    fresh = await T.fresh_sync(pool, site)
                finally:
                    os.environ.pop("QC6_GSC_SYNC_MAX_AGE_HOURS", None)
                synced_at = await pool.fetchval("SELECT synced_at > now() - interval '1 minute' FROM search_syncs WHERE site_id = $1", sid)
                return first, again, recent, fresh, synced_at
            finally:
                await pool.close()
        first, again, recent, fresh, synced_at = asyncio.run(daily())
        assert len(first) == 1 and first[0]["queued"] == 0 and again == []
        assert recent == "recent" and fresh == "synced" and synced_at
    finally:
        sc.set_transport(None)


def test_link_target_sample_keeps_the_full_count():
    pages = [{"url": f"https://s.test/p{i}", "http_status": 200} for i in range(5)] + \
            [{"url": "https://s.test/copy", "http_status": 200, "canonical_url": "https://s.test/main"}]
    got = T.link_target_problems(pages, [0, 1, 2, 3, 4], [5] * 5, sample=2)
    assert [(u, r, s, f) for u, r, s, f in got] == [
        ("https://s.test/p0", "LINK_TO_NON_CANONICAL", "https://s.test/copy", {"pages_total": 5, "value": "https://s.test/main"}),
        ("https://s.test/p1", "LINK_TO_NON_CANONICAL", "https://s.test/copy", {"pages_total": 5, "value": "https://s.test/main"})]
    assert T.key("HTTPS://S.test/A/?x=1#top") == "https://s.test/A?x=1" and T.key("https://s.test/") == "https://s.test"
    # Search Console's "/a/" counts for the crawled "/a"
    assert T.search_problems([{"url": "https://s.test/a", "http_status": 404}], {"https://s.test/a/": 9}, 28)[0][1] == "SEARCH_PAGE_NOT_OK"


def test_inspection_parse_and_quota_answer():
    x = UI.parse({"inspectionResult": {"indexStatusResult": {"verdict": "FAIL", "coverageState": "Not found (404)",
                                                             "lastCrawlTime": "bad"}}})
    assert x["verdict"] == "FAIL" and x["coverage_state"] == "Not found (404)" and x["last_crawl_time"] is None
    assert UI.parse({}) ["verdict"] is None


def test_lazy_main_image_from_visits():
    from qc6.workers.visit import VisitResult
    from qc6.workers.visit_stage import findings_from
    lazy = {"tag": "IMG", "loading": "lazy", "src": "https://s.test/img/hero-banner.jpg?w=1200"}
    vs = [VisitResult("https://s.test/p/1", "mobile", 7, vitals={"LCP": 1800}, lcp_element=lazy),
          VisitResult("https://s.test/p/2", "desktop", 7, vitals={"LCP": 1500}, lcp_element=lazy),
          VisitResult("https://s.test/p/3", "desktop", 7, vitals={"LCP": 1500}, lcp_element={"tag": "IMG", "loading": ""}),
          VisitResult("https://s.test/q/1", "desktop", 8, vitals={"LCP": 900}, lcp_element={"tag": "IMG", "loading": "lazy"}),
          VisitResult("https://s.test/q/2", "desktop", 8, vitals={"LCP": 900}, lcp_element={"tag": "H1"}),
          VisitResult("https://s.test/q/3", "desktop", 8, vitals={"LCP": 900}, lcp_element={"tag": "H1"})]
    items = [i for i in findings_from(vs, "s.test")["items"] if i.rule == "LCP_IMAGE_LAZY"]
    assert sorted(i.page_url for i in items) == ["https://s.test/p/1", "https://s.test/p/2"]       # 1 of 3 on template 8: no
    assert items[0].fields["value"] == "hero-banner.jpg"
    assert R.render("LCP_IMAGE_LAZY", template="Product pages", value="hero.jpg")["title"] == "The main image of Product pages is lazy-loaded"
