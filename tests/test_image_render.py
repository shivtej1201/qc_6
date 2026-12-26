"""Browser-level image check (qc6.image_render) and the evidence image findings carry (qc6.workers.coverage
image_evidence): unit tests of every status, the real Chromium script on a local page, and a real full check on
PostgreSQL in which the visits add the browser's view to the crawler's image findings."""
import asyncio
import io
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path[:0] = [os.path.join(os.path.dirname(__file__), ".."), os.path.join(os.path.dirname(__file__), "..", "engine")]
from qc6 import image_render as IR                      # noqa: E402
from qc6.workers.coverage import image_evidence, map_issue   # noqa: E402

P = "https://www.example.com/p"


def el(src="", current=None, complete=True, w=10, h=10, data_src="", loading="", srcset=False):
    return {"src": src, "data_src": data_src, "current": src if current is None else current, "complete": complete,
            "w": w, "h": h, "rw": w, "rh": h, "loading": loading, "srcset": srcset}


# ---- statuses --------------------------------------------------------------------------------------------------------
def test_rendered_failed_pending_and_no_source_elements():
    assert IR.state(el("/a.jpg")) == "rendered"
    assert IR.state(el("/a.jpg", w=0, h=0)) == "failed"
    assert IR.state(el("/a.jpg", complete=False, w=0)) == "pending"
    assert IR.state(el("", current="")) == "no_source"


def test_the_browser_renders_what_the_crawler_called_broken():
    v = IR.cross_check("https://www.example.com/img/a.jpg", P, [el("/img/a.jpg", current="https://www.example.com/img/a.jpg", w=900, h=506)])
    assert v["status"] == "rendered" and v["verdict"] == "RENDERS_IN_BROWSER" and v["natural"] == [900, 506]


def test_the_browser_confirms_a_broken_image():
    v = IR.cross_check("https://www.example.com/img/gone.jpg", P,
                       [el("/img/gone.jpg", current="https://www.example.com/img/gone.jpg", w=0, h=0)])
    assert v["status"] == "failed" and v["verdict"] == "BROKEN_IN_BROWSER"


def test_a_template_fallback_is_reported_only_on_reliable_evidence():
    fallback = el("/img/gone.jpg", current="https://www.example.com/static/placeholder.png", w=200, h=200)
    v = IR.cross_check("https://www.example.com/img/gone.jpg", P, [fallback])
    assert v["status"] == "replaced" and v["verdict"] == "TEMPLATE_MISMATCH"
    assert v["current_src"].endswith("/placeholder.png")
    # two elements reference the address with different results: no verdict
    v2 = IR.cross_check("https://www.example.com/img/gone.jpg", P, [fallback, el("/img/gone.jpg", w=0, h=0, current="https://www.example.com/x.png", complete=False)])
    assert v2["status"] == "ambiguous" and "verdict" not in v2
    # the replacement didn't render: not a mismatch
    v3 = IR.cross_check("https://www.example.com/img/gone.jpg", P,
                        [el("/img/gone.jpg", current="https://www.example.com/static/placeholder.png", complete=False, w=0)])
    assert v3["status"] == "pending" and "verdict" not in v3


def test_lazy_and_responsive_sources_and_absent_images():
    lazy = el("data:image/gif;base64,R0lGOD", data_src="/img/late.jpg", current="data:image/gif;base64,R0lGOD", complete=False, w=0, loading="lazy")
    v = IR.cross_check("https://www.example.com/img/late.jpg", P, [lazy])
    assert v["status"] == "pending" and v["lazy"] is True
    resp = el("/img/small.jpg", current="https://www.example.com/img/large.jpg", w=1600, h=900, srcset=True)
    v = IR.cross_check("https://www.example.com/img/large.jpg", P, [resp])
    assert v["status"] == "rendered" and v["responsive"] is True
    assert IR.cross_check("https://www.example.com/img/none.jpg", P, [resp]) == {"status": "not_on_page"}


# ---- evidence of image findings ---------------------------------------------------------------------------------------
def _row(**kw):
    base = {"rule_code": "IMAGE_NOT_FOUND", "category": "IMAGE", "element_type": "IMG_SRC", "page_url": P,
            "subject_url": "https://cdn.example.com/a.jpg", "found_url": "/a.jpg", "anchor_or_alt_text": "",
            "location": "", "http_status": 404, "initial_status": 301, "final_url": "https://cdn.example.com/b.jpg",
            "hop_count": 1, "detail": "HTTP 404 Not Found (confirmed on a second check)"}
    base.update(kw)
    return base


def test_broken_image_findings_carry_the_request_chain_and_reference():
    it = map_issue(_row(), None, "www.example.com")
    ev = it.evidence
    assert it.rule == "BROKEN_IMAGE" and ev["image_status"] == "BROKEN"
    assert ev["initial_status"] == 301 and ev["final_url"].endswith("/b.jpg") and ev["hops"] == 1
    assert ev["reference"] == "IMG_SRC" and ev["as_written"] == "/a.jpg" and ev["second_check"] == "confirmed"
    assert it.subject == "https://cdn.example.com/a.jpg"            # identity unchanged: evidence only


def test_content_checks_and_recovered_bytes_are_structured():
    ev = image_evidence(_row(detail="NOT_AN_IMAGE_CONTENT_TYPE: HTTP 200 returned an HTML page instead of an image",
                             http_status=200, initial_status=200, final_url=None, hop_count=0))
    assert ev["content_check"] == "NOT_AN_IMAGE_CONTENT_TYPE" and "initial_status" not in ev and "hops" not in ev
    ev = image_evidence(_row(rule_code="IMAGE_REDIRECTED", http_status=200,
                             detail="redirected; image bytes: JPEG 40x30 (worked on a second check; first try: timeout)"))
    assert ev["bytes"] == {"format": "JPEG", "width": 40, "height": 30} and ev["second_check"] == "recovered"


# ---- the real script in Chromium -------------------------------------------------------------------------------------
def _png(w=20, h=12):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (w, h), (10, 120, 200)).save(b, "PNG")
    return b.getvalue()


@pytest.fixture()
def img_site():
    pages = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            code, ctype, body = pages.get(self.path.split("?")[0], (404, "text/html", b"<h1>404</h1>"))
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    pages["/ok.png"] = (200, "image/png", _png())
    pages["/placeholder.png"] = (200, "image/png", _png(5, 5))
    pages["/corrupt.png"] = (200, "image/png", b"\x89PNG\r\n\x1a\nthis is not a png")
    pages["/page"] = (200, "text/html", (
        "<html><body>"
        '<img id="ok" src="/ok.png">'
        '<img id="gone" src="/missing.png">'
        '<img id="bad" src="/corrupt.png">'
        '<img id="fb" src="/missing2.png" onerror="this.onerror=null;this.src=\'/placeholder.png\'">'
        '<div style="height:6000px"></div>'
        '<img id="lazy" loading="lazy" src="/ok.png?late=1">'
        "</body></html>").encode())
    yield base, pages
    httpd.shutdown()


def test_the_script_in_a_real_browser(img_site):
    base, _ = img_site
    from playwright.async_api import async_playwright

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            try:
                ctx = await b.new_context()
                await ctx.add_init_script(IR.FIRST_SRC_JS)
                page = await ctx.new_page()
                await page.goto(base + "/page", wait_until="load")
                return await page.evaluate(IR.IMAGES_JS, [IR.MAX_IMAGES, 1500])
            finally:
                await b.close()
    els = asyncio.run(go())
    by = {e["src"]: e for e in els}
    assert IR.state(by["/ok.png"]) == "rendered" and by["/ok.png"]["w"] == 20
    assert IR.state(by["/missing.png"]) == "failed"                           # 404 in the browser
    assert IR.state(by["/corrupt.png"]) == "failed"                           # decode error
    assert IR.state(by["/ok.png?late=1"]) == "pending"                        # lazy, never scrolled to
    fb = IR.cross_check(base + "/missing2.png", base + "/page", els)
    assert fb["status"] == "replaced" and fb["verdict"] == "TEMPLATE_MISMATCH" and fb["current_src"].endswith("/placeholder.png")
    assert IR.cross_check(base + "/missing.png", base + "/page", els)["verdict"] == "BROKEN_IN_BROWSER"


# ---- a real full check: the visits add the browser's view to the crawler's image findings ---------------------------
def test_a_full_check_adds_the_browser_view_to_image_findings(pg_pool, tmp_path, monkeypatch):
    from spider_site import SpiderSite
    from test_fix_verification import _go
    from qc6 import services
    from qc6.settings import settings
    from qc6.workers.runner import CLAIM_SQL, execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    monkeypatch.setattr(settings, "allow_private_targets", True)     # the stand-in site is on 127.0.0.1
    html = {"Content-Type": "text/html"}
    page = ('<html><head><title>Images on a page</title></head><body><h1>Images</h1><p>' + "text " * 80 + '</p>'
            '<img src="/img/ok.png" alt="ok"><img src="/img/gone.png" alt="gone">'
            '<img src="/img/gone2.png" alt="fallback" onerror="this.onerror=null;this.src=\'/img/placeholder.png\'">'
            '</body></html>')
    extra = {"/imgs": (200, html, page), "/img/ok.png": (200, {"Content-Type": "image/png"}, _png()),
             "/img/placeholder.png": (200, {"Content-Type": "image/png"}, _png(4, 4))}
    with SpiderSite(sitemap=True, extra=extra) as s:
        async def body(pool):
            ws = await services.create_workspace(pool, "Example Co", "owner@example.test", "Owner")
            sid = await services.create_site(pool, ws["workspace_id"], "Example", s.base, {"rate_rps": 50, "visitors": 1})
            rid = await services.start_run(pool, sid, "full", {"urls": [s.base + "/imgs"], "fast_visits": True, "per_template": 2})
            assert await pool.fetchval(CLAIM_SQL, "w-img") == rid
            await execute_run(pool, rid)
            assert await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid) == "completed"
            rows = await pool.fetch("""SELECT f.rule, f.subject, fd.evidence FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                                       WHERE fd.run_id = $1 AND fd.evidence ? 'image_status'""", rid)
            return {r["subject"].rsplit("/", 1)[-1]: (r["rule"], r["evidence"]) for r in rows}
        got = _go(pg_pool, body)
    assert got["gone.png"][0] == "BROKEN_IMAGE" and got["gone2.png"][0] == "BROKEN_IMAGE"
    assert got["gone.png"][1]["browser"]["verdict"] == "BROKEN_IN_BROWSER"
    fb = got["gone2.png"][1]["browser"]
    assert fb["verdict"] == "TEMPLATE_MISMATCH" and fb["current_src"].endswith("/img/placeholder.png")
    assert "ok.png" not in got                                    # a valid image raises nothing


def test_the_browser_view_never_reclassifies_a_finding():
    """The browser renders an image the crawler called broken (RENDERS_IN_BROWSER): the finding gets the browser's
    view as evidence, marked overrides_finding = false, and nothing else is written: no rule, fix, status or score."""
    from qc6.workers.visit import VisitResult
    from qc6.workers.visit_stage import annotate_image_findings
    page_url, img = "https://site.example.test/p", "https://site.example.test/a.png"

    class Pool:
        def __init__(self):
            self.sql = []

        async def fetch(self, q, *a):
            self.sql.append(q)
            return [{"id": 7, "page_url": page_url, "subject": f"img|{img}"}]

        async def execute(self, q, *a):
            self.sql.append((q, a))

    pool = Pool()
    visit = VisitResult(url=page_url, device="desktop", template_id=None,
                        render_diff={"images_render": [el(src=img, current=img, w=40, h=30)]})
    assert asyncio.run(annotate_image_findings(pool, 1, [visit])) == 1
    writes = [w for w in pool.sql if isinstance(w, tuple)]
    assert len(writes) == 1
    q, (fid, ev) = writes[0]
    assert q.strip() == "UPDATE findings SET evidence = evidence || $2::jsonb WHERE id = $1" and fid == 7
    assert ev["browser"]["status"] == "rendered" and ev["browser"]["verdict"] == "RENDERS_IN_BROWSER"
    assert ev["browser"]["overrides_finding"] is False
    assert list(ev) == ["browser"]                                   # only the browser key is added
    assert not any(isinstance(w, str) and w.lstrip().upper().startswith(("UPDATE", "INSERT", "DELETE")) for w in pool.sql)
