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


# --- native findings: per-file records -> findings -> judged set ---------------------------------------------------
from qc6.sitemap_audit import CONCLUSIVE, FILE_RULES, file_records, findings, judged      # noqa: E402

E = "https://www.example.com"


def _rec(*files, cut=False):
    base = {"parent": "", "http_status": 200, "classification": "", "urls": 2, "size_bytes": 300, "duplicates": 0,
            "format_issues": [], "error": ""}
    return {"files": [{**base, **f} for f in files], "cut": cut}


def test_a_valid_sitemap_raises_nothing_and_judges_every_sitemap():
    rec = _rec({"url": f"{E}/sitemap.xml", "outcome": "ok"})
    assert findings(rec) == []
    assert judged(rec) == {}                  # whole tree read, all conclusive: removed sitemaps verify too


def test_each_site_fault_has_its_own_rule_and_evidence():
    rec = _rec({"url": f"{E}/gone.xml", "outcome": "not_found", "http_status": 404},
               {"url": f"{E}/broken.xml", "outcome": "invalid", "http_status": 200, "error": "Invalid XML: mismatched tag"},
               {"url": f"{E}/big.xml", "outcome": "ok", "urls": 50_001},
               {"url": f"{E}/huge.xml", "outcome": "too_large", "size_bytes": 60 * 1024 * 1024},
               {"url": f"{E}/dupes.xml", "outcome": "ok", "duplicates": 3},
               {"url": f"{E}/fmt.xml", "outcome": "ok",
                "format_issues": ["the <urlset> root has no sitemap namespace (expected xmlns=\"...\")",
                                  "2 <loc> addresses are relative, not absolute URLs (read against the sitemap address)",
                                  "1 entries without a <loc> address (skipped)",
                                  "4 <lastmod> values are not W3C dates",
                                  "1 elements a <urlset> may not contain (<foo>; ignored)"]})
    got = {(r, u) for r, u, _v, _e in findings(rec)}
    assert got == {("SITEMAP_UNAVAILABLE", f"{E}/gone.xml"), ("SITEMAP_FORMAT_INVALID", f"{E}/broken.xml"),
                   ("SITEMAP_TOO_LARGE", f"{E}/big.xml"), ("SITEMAP_TOO_LARGE", f"{E}/huge.xml"),
                   ("SITEMAP_DUPLICATE_URLS", f"{E}/dupes.xml"), ("SITEMAP_FORMAT_INVALID", f"{E}/fmt.xml")}
    by = {(r, u): (v, e) for r, u, v, e in findings(rec)}
    v, ev = by[("SITEMAP_FORMAT_INVALID", f"{E}/fmt.xml")]
    assert "namespace" in v and "relative" in v and "W3C dates" in v and len(ev["format_issues"]) == 5
    assert ev["sitemap"] == f"{E}/fmt.xml" and ev["component"] == "Sitemap" and ev["outcome"] == "ok"
    assert "404" in by[("SITEMAP_UNAVAILABLE", f"{E}/gone.xml")][0]
    assert "mismatched tag" in by[("SITEMAP_FORMAT_INVALID", f"{E}/broken.xml")][0]


def test_network_and_refusals_never_raise_and_hold_their_sitemap():
    rec = _rec({"url": f"{E}/a.xml", "outcome": "ok"},
               {"url": f"{E}/b.xml", "outcome": "blocked", "http_status": 403},
               {"url": f"{E}/c.xml", "outcome": "unreachable", "http_status": None, "classification": "SITEMAP_TIMEOUT"},
               {"url": f"{E}/d.xml", "outcome": "server_error", "http_status": 503},
               {"url": f"{E}/e.xml", "outcome": "failed", "http_status": 401})
    assert findings(rec) == []                # none of them is "unavailable" or "invalid"
    j = judged(rec)
    assert set(j) == set(FILE_RULES) and all(v == {f"{E}/a.xml"} for v in j.values())


def test_a_reader_stopped_at_a_limit_judges_only_what_it_read():
    rec = _rec({"url": f"{E}/a.xml", "outcome": "ok"}, cut=True)
    j = judged(rec)
    assert j["SITEMAP_UNAVAILABLE"] == {f"{E}/a.xml"} and j["SITEMAP_DUPLICATE_URLS"] == set()


def test_no_record_judges_nothing():
    assert judged(None) == {r: set() for r in FILE_RULES} == judged({"files": [], "cut": False})


def test_the_over_limit_sentence_is_not_reported_twice():
    rec = _rec({"url": f"{E}/big.xml", "outcome": "ok", "urls": 60_000,
                "format_issues": ["60,000 entries: more than the 50,000 a sitemap file may list"]})
    assert [r for r, *_ in findings(rec)] == ["SITEMAP_TOO_LARGE"]


def test_file_records_from_a_real_extraction(site):
    """A nested index with a gzip child, a 404 child and a child with format problems: one record per file."""
    b = site.base
    site.pages["/robots.txt"] = (200, {"Content-Type": "text/plain"}, b"User-agent: *\nAllow: /\n")
    site.xml("/index.xml", (f'<sitemapindex {NS}>' + "".join(f"<sitemap><loc>{b}{c}</loc></sitemap>" for c in
                            ("/inner.xml", "/gone.xml")) + "</sitemapindex>").encode())
    site.xml("/inner.xml", (f'<sitemapindex {NS}><sitemap><loc>{b}/pages.xml.gz</loc></sitemap>'
                            f'<sitemap><loc>{b}/nons.xml</loc></sitemap></sitemapindex>').encode())
    site.pages["/pages.xml.gz"] = (200, {"Content-Type": "application/x-gzip"}, gzip.compress(urlset([f"{b}/a", f"{b}/b"])))
    site.xml("/nons.xml", f'<urlset><url><loc>{b}/c</loc><lastmod>yesterday</lastmod></url></urlset>'.encode())
    rec = file_records(_extract([b + "/index.xml"], max_urls=1000))
    by = {f["url"].rsplit("/", 1)[-1]: f for f in rec["files"]}
    assert by["pages.xml.gz"]["outcome"] == "ok" and by["pages.xml.gz"]["urls"] == 2       # gzip read
    assert by["gone.xml"]["outcome"] == "not_found" and by["inner.xml"]["outcome"] == "ok"  # nested index
    assert rec["cut"] is False
    got = {(r, u.rsplit("/", 1)[-1]) for r, u, _v, _e in findings(rec)}
    assert got == {("SITEMAP_UNAVAILABLE", "gone.xml"), ("SITEMAP_FORMAT_INVALID", "nons.xml")}
    nons = next(e for r, u, _v, e in findings(rec) if u.endswith("/nons.xml"))
    assert any("namespace" in x for x in nons["format_issues"]) and any("W3C" in x for x in nons["format_issues"])


# --- end to end: real checks on PostgreSQL find, keep and verify the sitemap fixes ------------------------------------
def _index(base, children):
    return (200, {"Content-Type": "application/xml"},
            f'<?xml version="1.0"?><sitemapindex xmlns="{SITEMAP_NS}">'
            + "".join(f"<sitemap><loc>{base}{c}</loc></sitemap>" for c in children) + "</sitemapindex>")


def _urlset(base, body_extra="", ns=True, lastmod="2026-12-01", dup=False):
    x = f' xmlns="{SITEMAP_NS}"' if ns else ""
    urls = f"<url><loc>{base}/</loc><lastmod>{lastmod}</lastmod></url><url><loc>{base}/b</loc></url>"
    if dup:
        urls += f"<url><loc>{base}/b</loc></url>"
    return (200, {"Content-Type": "application/xml"}, f'<?xml version="1.0"?><urlset{x}>{urls}{body_extra}</urlset>')


def test_real_checks_find_hold_and_verify_sitemap_fixes(pg_pool, tmp_path, monkeypatch):
    from spider_site import SpiderSite
    from test_fix_verification import _go
    from qc6 import services
    from qc6.settings import settings
    from qc6.workers.runner import CLAIM_SQL, execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    with SpiderSite(sitemap=True) as s:
        b = s.base
        other = (200, {"Content-Type": "application/xml"},
                 f'<?xml version="1.0"?><urlset xmlns="{SITEMAP_NS}"><url><loc>{b}/a</loc></url></urlset>')
        broken = {"/sitemap.xml": _index(b, ["/sm-other.xml", "/sm-pages.xml", "/sm-gone.xml"]), "/sm-other.xml": other,
                  "/sm-pages.xml": _urlset(b, ns=False, lastmod="01/12/2026", dup=True),
                  "/sm-gone.xml": (404, {"Content-Type": "text/html"}, "Not here")}

        async def body(pool):
            ws = await services.create_workspace(pool, "Example Co", "owner@example.test", "Owner")
            sid = await services.create_site(pool, ws["workspace_id"], "Example", b, {"rate_rps": 50})

            async def check():
                rid = await services.start_run(pool, sid, "coverage", {})
                assert await pool.fetchval(CLAIM_SQL, "w-smf") == rid
                await execute_run(pool, rid)
                assert await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid) == "completed"
                return rid

            async def fixes():
                rows = await pool.fetch("SELECT rule, subject, status FROM fixes WHERE site_id = $1 AND rule = ANY($2::text[])",
                                        sid, list(FILE_RULES))
                return {(r["rule"], r["subject"].rsplit("/", 1)[-1]): r["status"] for r in rows}

            s.pages.update(broken)
            r1 = await check()
            f1 = await fixes()
            assert f1 == {("SITEMAP_DUPLICATE_URLS", "sm-pages.xml"): "open",
                          ("SITEMAP_FORMAT_INVALID", "sm-pages.xml"): "open",
                          ("SITEMAP_UNAVAILABLE", "sm-gone.xml"): "open"}, f1
            ev = await pool.fetchval("""SELECT fd.evidence FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                                        WHERE fd.run_id = $1 AND f.rule = 'SITEMAP_FORMAT_INVALID'""", r1)
            assert ev["sitemap"].endswith("/sm-pages.xml") and ev["parent"].endswith("/sitemap.xml")
            assert any("namespace" in x for x in ev["format_issues"]) and any("W3C" in x for x in ev["format_issues"])
            assert (await pool.fetchval("SELECT options FROM runs WHERE id = $1", r1)).get("_sitemap_files_file")

            # the CDN now refuses the sitemap with the problems: nothing is verified, nothing new is raised
            s.pages["/sm-pages.xml"] = (403, {"Content-Type": "text/html"}, "Access Denied")
            await check()
            f2 = await fixes()
            assert f2[("SITEMAP_DUPLICATE_URLS", "sm-pages.xml")] == "open"
            assert f2[("SITEMAP_FORMAT_INVALID", "sm-pages.xml")] == "open"
            assert f2[("SITEMAP_UNAVAILABLE", "sm-gone.xml")] == "open"      # found again

            # repaired: one clean sitemap, the 404 one no longer listed -> all three verified
            s.pages.update({"/sitemap.xml": _index(b, ["/sm-other.xml", "/sm-pages.xml"]), "/sm-pages.xml": _urlset(b)})
            await check()
            f3 = await fixes()
            assert set(f3.values()) == {"verified"}, f3
        _go(pg_pool, body)


# ------------------------------------------------------------------- sitemap QC accuracy (documentation run findings)

def test_lastmod_must_be_a_real_date_and_time():
    def bad(values):
        body = "".join(f"<url><loc>https://s.ex/{i}</loc><lastmod>{v}</lastmod></url>" for i, v in enumerate(values))
        return parse(f'<urlset {NS}>{body}</urlset>'.encode())[1]
    assert bad(["2026-12-01", "2026-12-01T10:00Z", "2026-12-01T10:00:00+05:30", "2024-02-29", "2026-12-31T23:59:59.5Z"]) == []
    assert bad(["2026-13-45", "2026-02-30", "2025-02-29", "2026-12-01T25:00Z", "2026-12-01T10:61:00Z"]) == \
        ["5 <lastmod> values are not W3C dates"]


def test_recovered_malformed_xml_is_reported_as_a_format_problem():
    xml = urlset(["https://s.ex/a", "https://s.ex/b"]).replace(b"</url><url>", b"</url><url", 1)
    r = SitemapExtractor().parse_sitemap_xml(xml, "https://s.ex/sitemap.xml")
    assert r["recovered_from_malformed_xml"] and [u["loc"] for u in r["urls"]] == ["https://s.ex/a", "https://s.ex/b"]
    issues = format_issues(r["format"], "urlset", len(r["urls"]))
    assert len(issues) == 1 and "not well-formed XML" in issues[0] and "2 <loc> addresses" in issues[0]
    rec = _rec({"url": f"{E}/malformed.xml", "outcome": "ok", "format_issues": issues})
    assert [r for r, *_ in findings(rec)] == ["SITEMAP_FORMAT_INVALID"]


def test_gone_timeout_empty_and_refused_child_are_told_apart(site):
    b = site.base
    site.pages["/robots.txt"] = (200, {"Content-Type": "text/plain"}, b"User-agent: *\nAllow: /\n")
    kids = [f"{b}/gone.xml", f"{b}/slow.xml", f"{b}/empty.xml", f"{b}/ok.xml", "http://no-such-host.invalid/sitemap.xml"]
    site.xml("/index.xml", (f'<sitemapindex {NS}>' + "".join(f"<sitemap><loc>{k}</loc></sitemap>" for k in kids)
                            + "</sitemapindex>").encode())
    site.pages["/gone.xml"] = (410, {"Content-Type": "text/html"}, b"Gone")
    site.xml("/slow.xml", urlset([f"{b}/s"]))
    site.delays["/slow.xml"] = 3
    site.xml("/empty.xml", b"")
    site.xml("/ok.xml", urlset([f"{b}/a"]))
    site.xml("/broken.xml", b"<urlset><url><loc>oops</url>")
    res = _extract([f"{b}/index.xml", f"{b}/broken.xml"], timeout=1.0)
    by = {s["sitemap_url"].replace(b, ""): s for s in res["sitemap_sources"]}
    assert by["/gone.xml"]["classification"] == "SITEMAP_HTTP_410" and outcome(by["/gone.xml"]) == "not_found"
    assert by["/slow.xml"]["classification"] == "SITEMAP_TIMEOUT" and "timeout" in by["/slow.xml"]["error_message"]
    assert outcome(by["/slow.xml"]) == "unreachable"
    assert by["/empty.xml"]["error_message"] == "the sitemap answered HTTP 200 with an empty body"
    refused = by["http://no-such-host.invalid/sitemap.xml"]
    assert refused["classification"] == "SITEMAP_REJECTED" and outcome(refused) == "rejected"
    assert refused["parent_sitemap_url"] == f"{b}/index.xml" and refused["depth"] == 1
    assert res["hierarchy_summary"]["invalid_xml"] == 1 and res["hierarchy_summary"]["not_found_404"] == 0

    from qc6.sitemap_audit import file_records
    rec = file_records(res)
    got = {(r, u.replace(b, "")) for r, u, _v, _e in findings(rec)}
    assert ("SITEMAP_UNAVAILABLE", "/gone.xml") in got and ("SITEMAP_FORMAT_INVALID", "/empty.xml") in got
    assert not any(u.endswith(("slow.xml", "sitemap.xml")) for _r, u in got)    # timeout / refused: no finding
    j = judged(rec)            # a refused child was never read: the tree is not complete, only conclusive files judged
    assert j != {} and "http://no-such-host.invalid/sitemap.xml" not in j["SITEMAP_UNAVAILABLE"]
    assert f"{b}/gone.xml" in j["SITEMAP_UNAVAILABLE"] and f"{b}/slow.xml" not in j["SITEMAP_UNAVAILABLE"]


def test_a_download_stopped_at_the_size_limit_does_not_claim_zero_bytes():
    rec = _rec({"url": f"{E}/huge.xml", "outcome": "too_large", "urls": 0, "size_bytes": 0})
    (rule, _u, value, _e), = findings(rec)
    assert rule == "SITEMAP_TOO_LARGE"
    assert value == "over 52,428,800 bytes: QC stopped downloading at the limit (limits: 50,000 addresses, 50 MB)"
