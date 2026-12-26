"""Sitemap Audit: format checks on each sitemap file (namespace, <loc>, foreign elements, <lastmod>, the 50,000-URL
limit), discovery through an index with loops, failures told apart (not found / invalid / blocked / unreachable), and
the bounded summary a check keeps (runs.options["_sitemap_audit"]). Reported only: which pages are extracted is the
same as before."""
import asyncio
import gzip
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

from qcv5.crawler.sitemap_extractor import SITEMAP_NS, SitemapExtractor, format_issues   # noqa: E402
from qc6.sitemap_audit import MAX_DETAILS, outcome, summarise                               # noqa: E402

NS = f'xmlns="{SITEMAP_NS}"'


def urlset(locs, ns=NS, extra=""):
    body = "".join(f"<url><loc>{l}</loc></url>" for l in locs)
    return f'<?xml version="1.0" encoding="UTF-8"?><urlset {ns}>{body}{extra}</urlset>'.encode()


def parse(xml: bytes, base="https://s.ex/sitemap.xml"):
    r = SitemapExtractor()._stream_parse(xml, base, chunk=4096)
    kind = "sitemapindex" if r["is_index"] else "urlset"
    return r, format_issues(r["format"], kind, len(r["child_sitemaps"] if r["is_index"] else r["urls"]))


# ---------------------------------------------------------------------------------------------------------- format

def test_a_valid_sitemap_has_no_format_issues():
    r, issues = parse(urlset(["https://s.ex/a", "https://s.ex/b"]))
    assert issues == [] and [u["loc"] for u in r["urls"]] == ["https://s.ex/a", "https://s.ex/b"]
    idx = f'<sitemapindex {NS}><sitemap><loc>https://s.ex/1.xml</loc><lastmod>2026-01-02</lastmod></sitemap></sitemapindex>'
    r, issues = parse(idx.encode())
    assert r["is_index"] and issues == []


def test_missing_and_wrong_namespace():
    _, issues = parse(urlset(["https://s.ex/a"], ns=""))
    assert len(issues) == 1 and "no sitemap namespace" in issues[0]
    _, issues = parse(urlset(["https://s.ex/a"], ns='xmlns="http://www.google.com/schemas/sitemap/0.84"'))
    assert len(issues) == 1 and "google.com/schemas/sitemap/0.84" in issues[0]


def test_loc_problems_are_counted_and_extraction_is_unchanged():
    xml = urlset(["https://s.ex/a", "", "/relative", "ftp://s.ex/f", "javascript:alert(1)"])
    r, issues = parse(xml)
    text = " | ".join(issues)
    assert "1 entries without a <loc>" in text
    assert "1 <loc> addresses are relative" in text
    assert "2 <loc> addresses are not http(s)" in text
    # the same entries as before the audit: relative read against the sitemap, empty skipped, others passed on
    assert [u["loc"] for u in r["urls"]] == ["https://s.ex/a", "https://s.ex/relative", "ftp://s.ex/f", "javascript:alert(1)"]


def test_foreign_elements_and_mixed_structure():
    xml = urlset(["https://s.ex/a"], extra="<sitemap><loc>https://s.ex/x.xml</loc></sitemap><foo/>")
    r, issues = parse(xml)
    assert len(r["urls"]) == 1 and r["child_sitemaps"] == []
    assert any("2 elements a <urlset> may not contain (<foo>, <sitemap>" in i for i in issues)


def test_lastmod_format():
    xml = (f'<urlset {NS}><url><loc>https://s.ex/a</loc><lastmod>2026-01-02T10:00:00+05:30</lastmod></url>'
           f'<url><loc>https://s.ex/b</loc><lastmod>02/01/2026</lastmod></url>'
           f'<url><loc>https://s.ex/c</loc><lastmod>2026-13</lastmod></url></urlset>').encode()
    _, issues = parse(xml)
    assert issues == ["2 <lastmod> values are not W3C dates"]


def test_more_than_50000_urls_is_flagged():
    xml = urlset([f"https://s.ex/p/{i}" for i in range(50_001)])
    r, issues = parse(xml)
    assert len(r["urls"]) == 50_001 and issues == ["50,001 entries: more than the 50,000 a sitemap file may list"]
    r, issues = parse(urlset([f"https://s.ex/p/{i}" for i in range(50_000)]))
    assert issues == []


def test_malformed_xml_and_wrong_root_still_fail():
    with pytest.raises(ValueError, match="Malformed XML"):
        SitemapExtractor()._stream_parse(b"<urlset><url><loc>x</loc></urlset>", "")
    with pytest.raises(ValueError, match="Unrecognized XML sitemap root"):
        SitemapExtractor()._stream_parse(b"<html><body>Not a sitemap</body></html>", "")


# ---------------------------------------------------------------------------------------------- discovery (local site)

class Site:
    def __init__(self):
        self.pages = {}
        self.delays = {}
        site = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                key = self.path.split("?", 1)[0]
                if key in site.delays:
                    time.sleep(site.delays[key])
                code, headers, body = site.pages.get(key, (404, {"Content-Type": "text/html"}, b"<h1>404</h1>"))
                try:
                    self.send_response(code)
                    for k, v in headers.items():
                        self.send_header(k, v)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def xml(self, path, body, code=200, ctype="application/xml"):
        self.pages[path] = (code, {"Content-Type": ctype}, body)


@pytest.fixture()
def site():
    s = Site()
    yield s
    s.httpd.shutdown()


def _extract(entry, **kw):
    async def go():
        ex = SitemapExtractor(allow_local=True, use_browser_fallback=False, **kw)
        try:
            return await ex.extract_all(entry)
        finally:
            await ex.close()
    return asyncio.run(go())


def test_index_children_loops_failures_and_summary(site):
    b = site.base
    site.pages["/robots.txt"] = (200, {"Content-Type": "text/plain"}, b"User-agent: *\nAllow: /\n")
    children = ["/good.xml", "/nested-index.xml", "/missing.xml", "/broken.xml", "/blocked.xml", "/nons.xml.gz",
                "/sitemap-index.xml", "/moved.xml"]                      # the index lists itself: a loop
    site.xml("/sitemap-index.xml", (f'<sitemapindex {NS}>' + "".join(
        f"<sitemap><loc>{b}{c}</loc></sitemap>" for c in children) + "</sitemapindex>").encode())
    site.xml("/good.xml", urlset([f"{b}/a", f"{b}/b", f"{b}/a"]))                         # a repeat inside the file
    site.xml("/nested-index.xml", f'<sitemapindex {NS}><sitemap><loc>{b}/deep.xml</loc></sitemap>'
                                  f'<sitemap><loc>{b}/sitemap-index.xml</loc></sitemap></sitemapindex>'.encode())
    site.xml("/deep.xml", urlset([f"{b}/c", f"{b}/b"]))                                    # /b again, across files
    site.xml("/broken.xml", b"<urlset><url><loc>oops</url>")
    site.pages["/blocked.xml"] = (403, {"Content-Type": "text/html"}, b"Access Denied")
    site.pages["/nons.xml.gz"] = (200, {"Content-Type": "application/x-gzip"},
                                  gzip.compress(urlset(["/d", ""], ns="")))
    site.pages["/moved.xml"] = (301, {"Location": f"{b}/good.xml"}, b"")
    res = _extract([f"{b}/sitemap-index.xml"])
    got = sorted(u["normalized_url"].rsplit("/", 1)[-1] for u in res["unique_urls"])
    assert got == ["a", "b", "c", "d"]                                    # every page once; loops read once
    by = {s["sitemap_url"].replace(b, ""): s for s in res["sitemap_sources"]}
    assert by["/sitemap-index.xml"]["status"] == "INDEX_PARSED" and by["/sitemap-index.xml"]["format_issues"] == []
    assert by["/good.xml"]["format_issues"] == [] and by["/good.xml"]["duplicates"] == 1
    assert by["/deep.xml"]["duplicates"] == 1 and by["/deep.xml"]["depth"] == 2
    nons = by["/nons.xml.gz"]["format_issues"]
    assert any("no sitemap namespace" in i for i in nons) and any("relative" in i for i in nons) \
        and any("without a <loc>" in i for i in nons)
    assert by["/missing.xml"]["classification"] == "SITEMAP_HTTP_404"
    assert by["/broken.xml"]["classification"] == "SITEMAP_XML_INVALID"
    assert by["/blocked.xml"]["classification"] in ("SITEMAP_HTTP_403", "BLOCKED_BY_TARGET_OR_WAF")
    assert sum(1 for s in res["sitemap_sources"] if s["sitemap_url"] == f"{b}/sitemap-index.xml") == 1
    assert by["/moved.xml"]["status"] == "PARSED" and by["/moved.xml"]["redirects"] == 1     # followed (checked) once

    sm = summarise(res)
    assert sm["files"] == len(res["sitemap_sources"]) and sm["indexes"] == 2
    assert sm["outcomes"]["not_found"] == 1 and sm["outcomes"]["invalid"] == 1 and sm["outcomes"]["blocked"] == 1
    assert sm["format_issue_files"] == 1 and sm["urls_extracted"] == 4 and sm["duplicates"] == res["duplicate_count"]
    det = {d["url"].replace(b, ""): d for d in sm["details"]}
    assert set(det) == {"/missing.xml", "/broken.xml", "/blocked.xml", "/nons.xml.gz"}       # problems only
    assert det["/blocked.xml"]["outcome"] == "blocked"                       # a refusal is not "not found"
    assert det["/nons.xml.gz"]["outcome"] == "ok" and det["/nons.xml.gz"]["format_issues"]


def test_oversized_file_and_timeout_are_not_called_missing(site):
    b = site.base
    site.pages["/robots.txt"] = (200, {"Content-Type": "text/plain"}, b"User-agent: *\nAllow: /\n")
    site.xml("/big.xml", urlset([f"{b}/p/{i}" for i in range(3000)]))
    site.xml("/slow.xml", urlset([f"{b}/s"]))
    site.delays["/slow.xml"] = 3
    res = _extract([f"{b}/big.xml", f"{b}/slow.xml"], max_response_size=20_000, timeout=1.0)
    by = {s["sitemap_url"].replace(b, ""): s for s in res["sitemap_sources"]}
    assert by["/big.xml"]["status"] == "FAILED" and "exceeded" in by["/big.xml"]["error_message"].lower()
    assert by["/big.xml"]["classification"] == "SITEMAP_TOO_LARGE" and outcome(by["/big.xml"]) == "too_large"
    assert outcome(by["/slow.xml"]) == "unreachable", by["/slow.xml"]
    sm = summarise(res)
    assert sm["outcomes"] == {"too_large": 1, "unreachable": 1}


def test_summary_is_bounded():
    srcs = [{"sitemap_url": f"https://s.ex/{i}.xml", "status": "FAILED", "classification": "SITEMAP_HTTP_404",
             "error_message": "x" * 1000} for i in range(500)]
    sm = summarise({"sitemap_sources": srcs})
    assert sm["files"] == 500 and sm["outcomes"] == {"not_found": 500}
    assert len(sm["details"]) == MAX_DETAILS and sm["details_omitted"] == 500 - MAX_DETAILS
    assert all(len(d["error"]) <= 200 for d in sm["details"])


def test_a_check_keeps_the_summary(site):
    from qc6.workers.runner import discover_urls
    b = site.base
    site.pages["/robots.txt"] = (200, {"Content-Type": "text/plain"}, f"User-agent: *\nAllow: /\nSitemap: {b}/sm.xml\n".encode())
    site.xml("/sm.xml", urlset([f"{b}/a", "/b"], ns=""))
    opts = {}
    urls = asyncio.run(discover_urls({"id": 1, "base_url": b, "primary_host": "127.0.0.1", "access_token": "t", "settings": {}}, opts))
    assert sorted(u.rsplit("/", 1)[-1] for u in urls) == ["a", "b"]
    sm = opts["_sitemap_audit"]
    assert sm["files"] == 1 and sm["outcomes"] == {"ok": 1} and sm["format_issue_files"] == 1
    assert any("relative" in i for i in sm["details"][0]["format_issues"])


def test_a_blocked_sitemap_is_reported_as_blocked(site):
    from qc6.workers.runner import discover_urls
    b = site.base
    site.pages["/sm.xml"] = (403, {"Content-Type": "text/html"}, b"Access Denied")
    opts = {"sitemap": f"{b}/sm.xml"}
    with pytest.raises(RuntimeError, match="refused to show QC its sitemap"):
        asyncio.run(discover_urls({"id": 1, "base_url": b, "primary_host": "127.0.0.1", "access_token": "t", "settings": {}}, opts))
    assert opts["_sitemap_audit"]["outcomes"] == {"blocked": 1}


# --- the summary is saved with the check, also when discovery fails (real execute_run on PostgreSQL) -----------------
def _real_check(pg_pool, tmp_path, monkeypatch, extra):
    from spider_site import SpiderSite
    from test_fix_verification import _go
    from qc6 import services
    from qc6.settings import settings
    from qc6.workers.runner import CLAIM_SQL, execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    with SpiderSite(sitemap=True, extra=extra) as s:
        async def body(pool):
            ws = await services.create_workspace(pool, "Example Co", "owner@example.test", "Owner")
            sid = await services.create_site(pool, ws["workspace_id"], "Example", s.base, {"rate_rps": 50})
            rid = await services.start_run(pool, sid, "coverage", {})
            assert await pool.fetchval(CLAIM_SQL, "w-sm") == rid
            raised = None
            try:
                await execute_run(pool, rid)
            except Exception as e:                                  # noqa: BLE001 - the failing case raises
                raised = e
            r = await pool.fetchrow("SELECT status, options FROM runs WHERE id = $1", rid)
            return raised, r["status"], dict(r["options"] or {})
        return _go(pg_pool, body)


def test_a_real_check_saves_the_summary(pg_pool, tmp_path, monkeypatch):
    raised, status, opts = _real_check(pg_pool, tmp_path, monkeypatch, None)
    assert raised is None and status == "completed"
    sm = opts["_sitemap_audit"]
    assert sm["files"] >= 1 and sm["outcomes"].get("ok", 0) >= 1


def test_a_refused_sitemap_still_saves_the_summary(pg_pool, tmp_path, monkeypatch):
    raised, status, opts = _real_check(pg_pool, tmp_path, monkeypatch,
                                       lambda b: {"/sitemap.xml": (403, {"Content-Type": "text/html"}, "Access Denied")})
    assert status == "failed"                           # the check still fails as before
    sm = opts.get("_sitemap_audit")
    assert sm is not None and sm["outcomes"] == {"blocked": 1} and sm["details"][0]["outcome"] == "blocked"


def test_the_run_payload_keeps_counts_not_file_details():
    from qc6.api.app import _client_run
    big = {"files": 30, "outcomes": {"not_found": 30}, "details": [{"url": "https://www.example.com/s.xml"}] * 20}
    out = _client_run({"id": 1, "options": {"_sitemap_audit": big, "_urls": ["x"], "max_pages": 5}})
    assert out["options"]["_sitemap_audit"] == {"files": 30, "outcomes": {"not_found": 30}}
    assert "_urls" not in out["options"] and out["options"]["max_pages"] == 5
    assert big["details"]                               # the stored summary itself is not changed
