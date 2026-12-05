"""Security headers and HTTPS, redirect chains / loops, named page checks, CO2 per page, crawling behind a login form,
log file analysis and backlink numbers."""
import asyncio
import gzip
import json
import os
import time
import zipfile

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"
os.environ.setdefault("QC6_SECRET_KEY", "test-secret-key-for-sealing-logins")

import httpx  # noqa: E402
import pytest  # noqa: E402

from fixture_site import FixtureSite  # noqa: E402
from qc6 import backlinks as B  # noqa: E402
from qc6 import carbon, form_login, log_files as L, security_checks as SC  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}


# ---------------------------------------------------------------- units
def test_security_headers_rules():
    rules = lambda url, h: [r for r, _ in SC.page_findings(url, h)]  # noqa: E731
    assert rules("http://x.test/a", {}) == ["PAGE_NOT_HTTPS", "SECURITY_NO_CSP", "SECURITY_NO_NOSNIFF",
                                            "SECURITY_NO_FRAME_PROTECTION", "SECURITY_NO_REFERRER_POLICY"]
    good = {"strict-transport-security": "max-age=31536000; includeSubDomains", "content-security-policy": "default-src 'self'",
            "x-content-type-options": "nosniff", "x-frame-options": "SAMEORIGIN", "referrer-policy": "strict-origin-when-cross-origin"}
    assert rules("https://x.test/a", good) == []
    assert rules("https://x.test/a", {**good, "strict-transport-security": "max-age=300"}) == ["SECURITY_NO_HSTS"]
    no_xfo = {k: v for k, v in good.items() if k != "x-frame-options"}
    assert rules("https://x.test/a", no_xfo) == ["SECURITY_NO_FRAME_PROTECTION"]
    assert rules("https://x.test/a", {**no_xfo, "content-security-policy": "frame-ancestors 'self'"}) == []
    assert rules("https://x.test/a", {**good, "referrer-policy": "no-referrer, unsafe-url"}) == ["SECURITY_NO_REFERRER_POLICY"]


def test_carbon():
    assert carbon.page(None) is None and carbon.page(0) is None
    g, r = carbon.page(1_000_000)                      # 1 MB: 0.001 GB x 0.3 kWh/GB x 494 g/kWh
    assert abs(g - 0.001 * 0.3 * 494) < 1e-3 and r == "C"
    assert [carbon.rating(x) for x in (0.01, 0.05, 0.1, 0.2, 0.25, 0.3, 0.5)] == ["A+", "A", "B", "C", "D", "E", "F"]


def test_logout_addresses_never_get_the_session():
    from qc6.site_access import headers_for, private_headers
    for u in ("https://x.test/logout", "https://x.test/account/sign-out?next=/", "https://x.test/?action=logoff"):
        assert form_login.is_logout(u), u
    assert not form_login.is_logout("https://x.test/blog/logging-tips")
    site = {"access_token": "t", "settings": {}, "_session_cookie": "sid=1"}
    h = private_headers(site)
    assert h["Cookie"] == "sid=1"
    assert "Cookie" not in headers_for("https://x.test/logout", h) and headers_for("https://x.test/a", h)["Cookie"] == "sid=1"


COMBINED = (
    '66.249.66.1 - - [05/Dec/2026:10:00:01 +0000] "GET {p1} HTTP/1.1" 200 5 "-" "Mozilla/5.0 (Linux; Android 6.0.1) Mobile '
    'Safari/537.36 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"\n'
    '66.249.66.1 - - [05/Dec/2026:11:00:01 +0000] "GET {p1} HTTP/1.1" 200 5 "-" "Mozilla/5.0 (compatible; Googlebot/2.1)"\n'
    '66.249.66.2 - - [06/Dec/2026:11:00:01 +0000] "GET /old-page?x=1 HTTP/1.1" 404 5 "-" "Googlebot/2.1"\n'
    '66.249.66.2 - - [06/Dec/2026:11:00:02 +0000] "GET /moved HTTP/1.1" 301 5 "-" "Googlebot/2.1"\n'
    '9.9.9.9 - - [06/Dec/2026:12:00:00 +0000] "GET /product/2 HTTP/1.1" 200 5 "-" "Mozilla/5.0 (compatible; Googlebot/2.1)"\n'
    '1.2.3.4 - - [06/Dec/2026:12:00:00 +0000] "GET /product/3 HTTP/1.1" 200 5 "-" "Mozilla/5.0 Chrome/120"\n'
    '157.55.39.1 - - [06/Dec/2026:13:00:00 +0000] "GET /img/a.png HTTP/1.1" 200 5 "-" "Mozilla/5.0 (compatible; bingbot/2.0)"\n'
    '157.55.39.1 - - [06/Dec/2026:13:00:01 +0000] "POST /product/1 HTTP/1.1" 200 5 "-" "Mozilla/5.0 (compatible; bingbot/2.0)"\n'
    '20.1.1.1 - - [06/Dec/2026:14:00:00 +0000] "GET /article/1 HTTP/1.1" 200 5 "-" "Mozilla/5.0 (compatible; GPTBot/1.2)"\n'
    'garbage line\n')
W3C = ("#Software: Microsoft Internet Information Services 10.0\n"
       "#Fields: date time s-ip cs-method cs-uri-stem cs-uri-query s-port cs-username c-ip cs(User-Agent) sc-status\n"
       "2026-12-07 08:00:00 10.0.0.1 GET /article/2 - 443 - 66.249.66.9 Mozilla/5.0+(compatible;+bingbot/2.0) 200\n")


def test_log_parsing_formats_and_verification(tmp_path):
    site = {"primary_host": "x.test", "base_url": "https://x.test"}
    plain = tmp_path / "access.log"
    plain.write_text(COMBINED.format(p1="/product/1"))
    gz = tmp_path / "access.log.gz"
    gz.write_bytes(gzip.compress(W3C.encode()))
    zp = tmp_path / "logs.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("a.log", COMBINED.format(p1="https://x.test/product/1"))
        z.writestr("b.log.gz", gzip.compress(W3C.encode()))
    r = L.analyse([(str(plain), "access.log"), (str(gz), "access.log.gz")], site)
    s = r["summary"]
    assert s["bots"] == {"Googlebot desktop": 4, "Googlebot smartphone": 1, "AI crawlers": 1, "Bingbot": 1}
    assert s["files_skipped"] == 1 and s["first_day"] == "2026-12-05" and s["last_day"] == "2026-12-07"
    rows = {(u, b): (h, ls) for u, b, h, _, _, ls in r["rows"]}
    assert rows[("https://x.test/old-page?x=1", "Googlebot desktop")] == (1, 404)
    assert rows[("https://x.test/article/2", "Bingbot")] == (1, 200)
    assert ("https://x.test/product/3", "Googlebot desktop") not in rows          # a browser, not a bot
    rz = L.analyse([(str(zp), "logs.zip")], site)
    assert rz["summary"]["bots"] == s["bots"]
    # fake Googlebots (9.9.9.9 isn't Google) are dropped after the DNS check
    rv = L.analyse([(str(plain), "access.log")], site, verify=True, resolver=lambda ip, bot: ip.startswith("66.249."))
    assert rv["summary"]["unverified_dropped"] == 1 and ("https://x.test/product/2", "Googlebot desktop") not in \
        {(u, b) for u, b, *_ in rv["rows"]}
    bad = tmp_path / "x.txt"
    bad.write_text("hello\nworld\n")
    assert L.analyse([(str(bad), "x.txt")], site)["rows"] == []


def test_backlink_services(monkeypatch):
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        if req.url.host == "lsapi.seomoz.com":
            n = len(json.loads(req.content)["targets"])
            return httpx.Response(200, json={"results": [{"page_authority": 30 + i, "domain_authority": 50,
                                                          "root_domains_to_page": i, "external_pages_to_page": 10 * i}
                                                         for i in range(n)]})
        if req.url.host == "api.majestic.com":
            n = int(req.url.params["items"])
            return httpx.Response(200, json={"Code": "OK", "DataTables": {"Results": {"Data": [
                {"Item": req.url.params[f"item{i}"], "TrustFlow": 20, "CitationFlow": 30, "ExtBackLinks": 99, "RefDomains": 7}
                for i in range(n)]}}})
        if req.url.host == "api.ahrefs.com":
            if req.headers.get("authorization") != "Bearer ah-key":
                return httpx.Response(401)
            return httpx.Response(200, json={"metrics": {"live": 12, "all_time": 40, "live_refdomains": 3, "all_time_refdomains": 9}})
        return httpx.Response(500)
    B.set_transport(httpx.MockTransport(handler))
    try:
        for k in ("QC6_MOZ_ACCESS_ID", "QC6_MOZ_SECRET_KEY", "QC6_MAJESTIC_API_KEY", "QC6_AHREFS_API_KEY", "QC6_BACKLINKS"):
            monkeypatch.delenv(k, raising=False)
        assert B.provider() is None
        with pytest.raises(B.BacklinkError):
            asyncio.run(B.fetch(["https://x.test/a"]))
        urls = [f"https://x.test/p{i}" for i in range(120)]
        monkeypatch.setenv("QC6_MOZ_ACCESS_ID", "id")
        monkeypatch.setenv("QC6_MOZ_SECRET_KEY", "secret")
        got = asyncio.run(B.fetch(urls))
        assert len(got) == 120 and got[urls[1]] == {"ref_domains": 1, "backlinks": 10, "page_score": 31, "domain_score": 50, "provider": "moz"}
        assert sum(1 for r in seen if r.url.host == "lsapi.seomoz.com") == 3 and seen[-1].headers["authorization"].startswith("Basic ")
        monkeypatch.setenv("QC6_MAJESTIC_API_KEY", "mj")
        monkeypatch.setenv("QC6_BACKLINKS", "majestic")
        got = asyncio.run(B.fetch(urls))
        assert got[urls[5]]["page_score"] == 20 and got[urls[5]]["ref_domains"] == 7 and got[urls[5]]["provider"] == "majestic"
        monkeypatch.setenv("QC6_AHREFS_API_KEY", "ah-key")
        monkeypatch.setenv("QC6_BACKLINKS", "ahrefs")
        got = asyncio.run(B.fetch(urls[:3]))
        assert got[urls[0]] == {"ref_domains": 3, "backlinks": 12, "page_score": None, "domain_score": None, "provider": "ahrefs"}
        monkeypatch.setenv("QC6_AHREFS_API_KEY", "wrong")
        with pytest.raises(B.BacklinkError) as e:
            asyncio.run(B.fetch(urls[:1]))
        assert "refused the key" in str(e.value)
    finally:
        B.set_transport(None)


@pytest.fixture(scope="module")
def env(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("batch5"))
    site = FixtureSite()
    import asyncpg

    async def wipe():
        c = await asyncpg.connect(migrated)
        await c.execute("TRUNCATE workspaces CASCADE")
        await c.close()
    asyncio.run(wipe())
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    with TestClient(app) as c:
        yield c, site, migrated, None
    site.srv.shutdown()


def _crawl(c, site, dsn):
    import asyncpg
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run
    j = c.post("/api/v2/lists", json={"source": "sitemap", "url": site.base + "/sitemap.xml"}, headers=H).json()
    for _ in range(100):
        j = c.get(f"/api/v2/lists/{j['id']}").json()
        if j["status"] != "extracting":
            break
        time.sleep(0.1)
    rid = c.post(f"/api/v2/lists/{j['id']}/start", json={}, headers=H).json()["run_id"]

    async def go():
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=3, init=_init)
        await pool.execute("UPDATE sites SET settings = settings || '{\"rate_rps\": 40}'::jsonb")
        await execute_run(pool, rid)
        await pool.close()
    asyncio.run(go())
    return j["site_id"], rid


def test_crawl_named_checks_security_co2_logs_backlinks(env, tmp_path, monkeypatch):
    import asyncpg
    c, site, dsn, _ = env
    sid, rid = _crawl(c, site, dsn)

    async def q(sql, *a):
        conn = await asyncpg.connect(dsn)
        try:
            return await conn.fetch(sql, *a)
        finally:
            await conn.close()
    fixes = asyncio.run(q("SELECT rule, subject, pages_affected, title FROM fixes WHERE site_id = $1 AND status = 'open'", sid))
    rules = {f["rule"] for f in fixes}
    # the fixture serves http:// pages with no security headers
    assert {"PAGE_NOT_HTTPS", "SECURITY_NO_CSP", "SECURITY_NO_NOSNIFF", "SECURITY_NO_FRAME_PROTECTION",
            "SECURITY_NO_REFERRER_POLICY"} <= rules
    assert "SECURITY_NO_HSTS" not in rules                    # only asked of https pages
    assert sum(f["pages_affected"] for f in fixes if f["rule"] == "SECURITY_NO_CSP") == 90
    # V5's own checks arrive as named problems, not generic page checks
    generic = {f["subject"] for f in fixes if f["rule"] == "PAGE_CHECK"}
    for code in ("MULTIPLE_H1", "TITLE_TOO_SHORT", "META_DESCRIPTION_TOO_SHORT", "MISSING_ALT", "URL_HAS_UPPERCASE",
                 "DUPLICATE_META_DESCRIPTION", "DUPLICATE_H1", "URL_TOO_LONG"):
        assert code not in generic, code
    named = rules & {"H1_MULTIPLE", "TITLE_TOO_SHORT", "DESCRIPTION_TOO_SHORT", "IMAGE_ALT_MISSING", "DESCRIPTION_DUPLICATE", "H1_DUPLICATE"}
    assert named, rules
    for f in fixes:
        if f["rule"] in ("DESCRIPTION_DUPLICATE", "H1_DUPLICATE"):
            assert f["subject"] and f["pages_affected"] >= 2, f
    # CO2 per page, from the measured page weight
    co2 = asyncio.run(q("SELECT facts->>'co2_g' AS g, facts->>'co2_rating' AS r, (facts->>'page_bytes')::int AS b FROM pages "
                        "WHERE run_id = $1 AND facts ? 'page_bytes'", rid))
    if co2:
        assert all(x["g"] and x["r"] in ("A+", "A", "B", "C", "D", "E", "F") for x in co2)
        inv = c.get(f"/api/v2/sites/{sid}/inventory", params={"sort": "co2", "desc": "true", "limit": 3}).json()
        assert inv["pages"][0]["co2_g"] is not None

    # log file analysis against this check
    p1 = "/product/1"
    log = tmp_path / "access.log"
    log.write_text(COMBINED.format(p1=p1))
    up = c.post(f"/api/v2/sites/{sid}/logs", files={"file": ("access.log", log.read_bytes(), "text/plain")}, headers=H)
    assert up.status_code == 201, up.text
    a = up.json()
    assert a["run_id"] == rid and a["summary"]["bot_requests"] == 6
    cmp = a["compare"]
    assert cmp["not_in_check"] == 2 and cmp["errors"] == 1 and cmp["redirects"] == 1
    assert cmp["check_pages"] == 90 and cmp["not_crawled"] == 88          # Googlebot asked for product/1 and product/2
    v = c.get(f"/api/v2/sites/{sid}/logs/{a['id']}/urls", params={"view": "not_in_check"}).json()
    assert {r["url"] for r in v["rows"]} == {site.base + "/old-page?x=1", site.base + "/moved"}
    v = c.get(f"/api/v2/sites/{sid}/logs/{a['id']}/urls", params={"view": "not_crawled", "limit": 5}).json()
    assert v["total"] == 88 and len(v["rows"]) == 5
    v = c.get(f"/api/v2/sites/{sid}/logs/{a['id']}/urls", params={"bot": "Googlebot desktop"}).json()
    byurl = {r["url"]: r for r in v["rows"]}
    assert byurl[site.base + p1]["check_status"] == 200 and byurl[site.base + "/moved"]["check_status"] is None
    csv = c.get(f"/api/v2/sites/{sid}/logs/{a['id']}/urls.csv", params={"view": "errors"}).text.lstrip("﻿").splitlines()
    assert csv[0].startswith("URL,Bot,Requests") and len(csv) == 2
    assert c.get(f"/api/v2/sites/{sid}/logs").json()["analyses"][0]["id"] == a["id"]
    bad = c.post(f"/api/v2/sites/{sid}/logs", files={"file": ("x.log", b"nothing here\n", "text/plain")}, headers=H)
    assert bad.status_code == 400
    assert c.delete(f"/api/v2/sites/{sid}/logs/{a['id']}", headers=H).status_code == 200
    assert c.get(f"/api/v2/sites/{sid}/logs/{a['id']}").status_code == 404

    # backlink numbers onto the strongest pages
    def handler(req):
        n = len(json.loads(req.content)["targets"])
        return httpx.Response(200, json={"results": [{"page_authority": 20, "domain_authority": 40, "root_domains_to_page": 5,
                                                      "external_pages_to_page": 9}] * n})
    B.set_transport(httpx.MockTransport(handler))
    monkeypatch.setenv("QC6_MOZ_ACCESS_ID", "id")
    monkeypatch.setenv("QC6_MOZ_SECRET_KEY", "secret")
    try:
        assert c.get("/api/v2/connections").json()["backlinks_provider"] == "moz"
        r = c.post(f"/api/v2/sites/{sid}/backlinks", json={"pages": 10}, headers=H)
        assert r.status_code == 200 and r.json()["pages"] == 10, r.text
    finally:
        B.set_transport(None)
    inv = c.get(f"/api/v2/sites/{sid}/inventory", params={"sort": "ref_domains", "desc": "true", "limit": 20}).json()
    assert sum(1 for x in inv["pages"] if x["ref_domains"] == 5) == 10
