"""Image audit accuracy: an image is reported broken only on reproducible evidence, never because QC got no answer.

* image_sniff: the first bytes of a response say what it is (JPEG / PNG / WebP / GIF ... with their dimensions, an HTML
  page, empty, unknown).
* _image_issue: a 2xx image whose bytes are a valid image is fine whatever its Content-Type (application/octet-stream);
  an HTML page or bytes that aren't the declared image are broken; responses without bytes keep the old rules.
* v5_map / coverage: images that timed out, failed DNS / connection / TLS are LINK_NOT_VERIFIED ("could not verify"),
  not BROKEN_IMAGE ("restore the image"); links with the same statuses are unchanged; every image finding carries
  image_status (BROKEN / REDIRECTED / BLOCKED_OR_UNVERIFIED).
* End to end: the V5 engine on a local site (one page, every case below as an <img>), the V5 packager, then QC6's
  map_issues - the same path a check takes. All fixtures are local; nothing here touches the internet.
"""
import asyncio
import http.server
import io
import os
import socket
import socketserver
import sqlite3
import threading

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402
from PIL import Image  # noqa: E402

from qc6.domain import v5_map  # noqa: E402
from qc6.workers.coverage import map_issue, map_issues  # noqa: E402
from qcv5.audit.image_sniff import IMAGE_SNIFF_BYTES, sniff  # noqa: E402
from qcv5.crawler.on_page_audit_engine import OnPageAuditEngine  # noqa: E402
from qcv5.reports.on_page_csv_packager import build_on_page_csv_package  # noqa: E402


def encoded(fmt, size=(900, 506), **kw):
    buf = io.BytesIO()
    Image.new("RGB", size, (180, 40, 40)).save(buf, fmt, **kw)
    return buf.getvalue()


JPEG, PNG, WEBP, GIF = encoded("JPEG"), encoded("PNG", (40, 30)), encoded("WEBP", (64, 32)), encoded("GIF", (12, 8))
HTML_ERROR = b"<!DOCTYPE html><html><head><title>Not found</title></head><body>Sorry</body></html>"
GARBAGE = b"\x00\x13this is not an image at all" * 10


# ------------------------------------------------------------------ what the bytes are
def test_sniff_reads_format_and_dimensions():
    assert sniff(JPEG) == {"kind": "image", "format": "JPEG", "width": 900, "height": 506}
    assert sniff(PNG) == {"kind": "image", "format": "PNG", "width": 40, "height": 30}
    assert sniff(WEBP) == {"kind": "image", "format": "WEBP", "width": 64, "height": 32}
    assert sniff(GIF) == {"kind": "image", "format": "GIF", "width": 12, "height": 8}
    assert sniff(encoded("JPEG", (33, 22), progressive=True))["width"] == 33
    assert sniff(b'<?xml version="1.0"?>\n<svg xmlns="http://www.w3.org/2000/svg"/>')["format"] == "SVG"
    assert sniff(HTML_ERROR) == {"kind": "html"} and sniff(b"\n  <html><body>") == {"kind": "html"}
    assert sniff(b"") == {"kind": "empty"} and sniff(None) == {"kind": "empty"}
    assert sniff(GARBAGE) == {"kind": "unknown"}


def test_sniff_only_needs_the_first_bytes():
    noise = Image.frombytes("RGB", (2000, 1500), os.urandom(2000 * 1500 * 3))
    buf = io.BytesIO()
    noise.save(buf, "JPEG", quality=95)
    big = buf.getvalue()
    assert len(big) > 4 * IMAGE_SNIFF_BYTES                 # only the first 64 KB are ever read
    assert sniff(big[:IMAGE_SNIFF_BYTES]) == {"kind": "image", "format": "JPEG", "width": 2000, "height": 1500}


# ------------------------------------------------------------------ the verdict on one response
def _issue(ct, head=None, status=200, url="https://img.example/a.jpg", **kw):
    res = {"terminal_state": "VALIDATED", "http_status": status, "content_type": ct, **kw}
    if head is not None:
        res["image_head"] = head
    return OnPageAuditEngine._image_issue(url, res)


@pytest.mark.parametrize("ct,head", [("image/jpeg", JPEG), ("image/png", PNG), ("image/webp", WEBP), ("image/gif", GIF),
                                     ("application/octet-stream", JPEG), ("binary/octet-stream", PNG), ("", WEBP),
                                     ("text/plain", JPEG)])
def test_valid_image_bytes_are_never_broken(ct, head):
    assert _issue(ct, head) == ""


def test_html_page_with_200_is_not_an_image():
    got = _issue("image/jpeg", HTML_ERROR)
    assert got.startswith("NOT_AN_IMAGE_CONTENT_TYPE:") and "HTML page" in got
    assert _issue("text/html", HTML_ERROR).startswith("NOT_AN_IMAGE_CONTENT_TYPE:")


def test_bytes_that_are_not_the_declared_image_are_broken():
    assert "not a valid image" in _issue("image/jpeg", GARBAGE)
    assert _issue("image/jpeg", b"").startswith("EMPTY_IMAGE:")
    assert _issue("image/jxl", GARBAGE) == ""                # an image type QC can't read: no verdict, not "broken"


def test_without_bytes_the_content_type_rules_are_unchanged():
    assert _issue("text/html").startswith("CONTENT_TYPE_MISMATCH:")          # .jpg path, non-image type
    assert _issue("text/html", url="https://img.example/pic").startswith("NOT_AN_IMAGE_CONTENT_TYPE:")
    assert _issue("image/jpeg", content_length=0).startswith("EMPTY_IMAGE:")
    assert _issue("image/jpeg") == ""
    assert _issue("image/jpeg", status=404) == ""          # status issues are judged elsewhere (IMAGE_NOT_FOUND)


# ------------------------------------------------------------------ rule mapping
@pytest.mark.parametrize("status", sorted(v5_map.IMAGE_UNVERIFIED))
def test_image_that_gave_no_answer_is_not_verified_not_broken(status):
    assert v5_map.resolve("IMAGE_" + status, "IMAGE").rule == "LINK_NOT_VERIFIED"


@pytest.mark.parametrize("status", ["NOT_FOUND", "GONE", "SERVER_ERROR", "CLIENT_ERROR", "NOT_AN_IMAGE", "EMPTY",
                                    "CONTENT_TYPE_MISMATCH", "REDIRECT_TO_BROKEN", "REDIRECT_LOOP"])
def test_confirmed_failures_stay_broken(status):
    assert v5_map.resolve("IMAGE_" + status, "IMAGE").rule == "BROKEN_IMAGE"


@pytest.mark.parametrize("status,rule", [("WAF_BLOCKED", "LINK_NOT_VERIFIED"), ("RATE_LIMITED", "LINK_NOT_VERIFIED"),
                                         ("ACCESS_DENIED", "LINK_ACCESS_DENIED"), ("ROBOTS_BLOCKED", "LINK_BLOCKED_BY_ROBOTS")])
def test_blocked_images_are_unchanged(status, rule):
    assert v5_map.resolve("IMAGE_" + status, "IMAGE").rule == rule


def test_second_check_reads_image_bytes_and_keeps_link_calls_unchanged(monkeypatch):
    """The calm second check of an image that timed out keeps its first bytes too (a recovered image is judged by its
    bytes); a link's second check is called exactly as before (no new argument)."""
    import qcv5.crawler.on_page_audit_engine as eng

    async def no_sleep(*a, **k):
        return None
    monkeypatch.setattr(eng.asyncio, "sleep", no_sleep)
    e = object.__new__(OnPageAuditEngine)
    e.job_id, e.metrics, e._stop_requested = "j", {}, False
    e._rechecking, e._recheck_items, e._dest_state, e._img_state = False, [], {}, {}
    e.connect_timeout, e.read_timeout = 5.0, 15.0
    calls = {}
    jpeg = encoded("JPEG")

    def res(status, ct, bucket, remark, **extra):
        return {"terminal_state": "done", "initial_http_status": status, "http_status": status, "final_url": "",
                "redirect_count": 0, "redirect_chain": [], "response_time_ms": 5, "content_type": ct,
                "content_length": "", "status_bucket": bucket, "status_classification": bucket, "remark": remark,
                "error_type": "" if status else bucket, "error_message": "", "robots_status": "", "waf_status": "", **extra}

    async def fetch(client, url, need_body=False, kind="", timeout=None, **kw):
        calls[url] = kw
        if url.endswith(".jpg"):
            return res(200, "application/octet-stream", "2xx", "OK", image_head=jpeg if kw.get("sniff_head") else None)
        return res(200, "text/html", "2xx", "OK")

    e.fetch_url_manual_redirects = fetch
    timeout = res(None, "", "Timeout", "Read timeout")
    e._note_recheck("image", "https://img.example/a.jpg", e._image_record("https://img.example/a.jpg", "content", "external", timeout))
    e._note_recheck("dest", "https://a.test/page", e._dest_record("https://a.test/page", "external", timeout))

    async def go():
        e._write_q = asyncio.Queue()
        await e._recheck_transient(None)
        out = {}
        while not e._write_q.empty():
            kind, rec = e._write_q.get_nowait()
            out[kind] = rec
        return out
    out = asyncio.run(go())
    # images also ask for the body (visual image QC decodes it); the link's call is unchanged
    assert calls == {"https://img.example/a.jpg": {"sniff_head": True, "inspect_body": True}, "https://a.test/page": {}}
    img = out["image"]
    assert img["http_status"] == 200 and "image bytes: JPEG 900x506" in img["remark"]
    assert "worked on a second check" in img["remark"]
    assert "image_issue" in img and img["image_issue"] == ""            # octet-stream JPEG: no CONTENT_TYPE_MISMATCH


def _row(code, category, el="", target="https://img.example/a.jpg", status=None):
    return {"rule_code": code, "category": category, "element_type": el, "page_url": "https://site.example/p",
            "subject_url": target, "found_url": target, "detail": "", "http_status": status, "location": "",
            "final_url": "", "hop_count": None, "anchor_or_alt_text": ""}


def test_link_statuses_are_unchanged():
    assert map_issue(_row("TIMEOUT", "LINK", "ANCHOR"), None, "site.example").rule == "BROKEN_LINK"
    assert map_issue(_row("DNS_FAILURE", "LINK", "ANCHOR"), None, "site.example").rule == "BROKEN_LINK"


def test_image_findings_carry_their_status():
    cases = {("IMAGE_NOT_FOUND", 404): ("BROKEN_IMAGE", "BROKEN"), ("IMAGE_TIMEOUT", None): ("LINK_NOT_VERIFIED", "BLOCKED_OR_UNVERIFIED"),
             ("IMAGE_WAF_BLOCKED", 403): ("LINK_NOT_VERIFIED", "BLOCKED_OR_UNVERIFIED"),
             ("IMAGE_REDIRECTED", 301): ("REDIRECTED_LINK", "REDIRECTED")}
    for (code, st), (rule, status) in cases.items():
        it = map_issue(_row(code, "IMAGE", "IMAGE", status=st), None, "site.example")
        assert (it.rule, it.evidence.get("image_status")) == (rule, status), code
    # the unprefixed form some V5 rows use for <img> link rows
    it = map_issue(_row("TIMEOUT", "IMAGE", "IMAGE"), None, "site.example")
    assert (it.rule, it.evidence["image_status"]) == ("LINK_NOT_VERIFIED", "BLOCKED_OR_UNVERIFIED")
    assert "image_status" not in map_issue(_row("NOT_FOUND", "LINK", "ANCHOR", status=404), None, "site.example").evidence


# ------------------------------------------------------------------ end to end: engine -> packager -> QC6 findings
def _closed_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class _Site:
    """One page with every case as an <img>; robots.txt keeps QC out of /blocked/."""

    def __init__(self):
        dead = f"http://127.0.0.1:{_closed_port()}/gone.jpg"           # nothing listens: connection refused
        files = {"/img/ok.jpg": ("image/jpeg", JPEG), "/img/ok.png": ("image/png", PNG), "/img/ok.webp": ("image/webp", WEBP),
                 "/img/octet.jpg": ("application/octet-stream", JPEG), "/img/html200.jpg": ("image/jpeg", HTML_ERROR),
                 "/img/garbage.jpg": ("image/jpeg", GARBAGE), "/img/lazy.jpg": ("image/jpeg", JPEG),
                 "/blocked/x.jpg": ("image/jpeg", JPEG)}
        page = ("<html><head><title>Images</title></head><body><h1>Images</h1>"
                + "".join(f'<img src="{p}" alt="x">' for p in files if p != "/img/lazy.jpg")
                + '<img data-src="/img/lazy.jpg" loading="lazy" alt="lazy"><img src="/img/missing.jpg" alt="x">'
                + '<img src="/img/error500.jpg" alt="x"><img src="/img/moved.jpg" alt="x">'
                + f'<img src="{dead}" alt="x"></body></html>').encode()
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                p = self.path
                if p == "/robots.txt":
                    return self._send(200, "text/plain", b"User-agent: *\nDisallow: /blocked/\n")
                if p == "/":
                    return self._send(200, "text/html", page)
                if p == "/img/moved.jpg":
                    self.send_response(301)
                    self.send_header("Location", "/img/ok.jpg")
                    self.send_header("Content-Length", "0")
                    return self.end_headers()
                if p == "/img/error500.jpg":
                    return self._send(500, "text/html", b"oops")
                if p in files:
                    return self._send(200, *files[p])
                return self._send(404, "text/html", b"<html>not found</html>")

            def _send(self, code, ct, body):
                self.send_response(code)
                self.send_header("Content-Type", ct)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
        self.srv = S(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.srv.server_port}"
        self.dead = dead
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        outer.files = files

    def close(self):
        self.srv.shutdown()


@pytest.fixture(scope="module")
def audited(tmp_path_factory):
    site = _Site()
    tmp = tmp_path_factory.mktemp("img")
    db = str(tmp / "c.db")
    try:
        eng = OnPageAuditEngine(db_path=db, job_id="J", allow_local=True, primary_domain="127.0.0.1", target_rps=50,
                                min_rps=10, max_rps=100, audit_images=True, probe_url=None, read_timeout=5.0,
                                connect_timeout=2.0)
        eng.initialize_inventory([{"url": site.base + "/", "normalized_url": site.base + "/", "crawl_depth": 0,
                                   "discovery_source": "list"}])
        asyncio.run(eng.run())
        eng.close()
        build_on_page_csv_package(db, "J", str(tmp / "out"))
        c = sqlite3.connect(db)
        c.row_factory = sqlite3.Row
        issues = c.execute("SELECT * FROM on_page_issues WHERE job_id = 'J'").fetchall()
        cache = {r["normalized_url"]: dict(r) for r in c.execute("SELECT * FROM on_page_image_validation_cache")}
        c.close()
        items, _ = map_issues(issues, lambda u: None, "127.0.0.1")
        by_img = {}
        for it in items:
            img = it.subject if it.subject.startswith("http") else it.evidence.get("target", "")
            if img:
                by_img.setdefault(img.replace(site.base, ""), set()).add((it.rule, it.evidence.get("image_status")))
        yield site, by_img, cache
    finally:
        site.close()


def test_end_to_end_valid_images_raise_nothing(audited):
    site, by_img, cache = audited
    for p in ("/img/ok.jpg", "/img/ok.png", "/img/ok.webp", "/img/octet.jpg", "/img/lazy.jpg"):
        assert not {r for r, _ in by_img.get(p, set())} & {"BROKEN_IMAGE", "LINK_NOT_VERIFIED"}, (p, by_img.get(p))
    assert "image bytes: JPEG 900x506" in cache[site.base + "/img/ok.jpg"]["remark"]       # evidence of what was checked
    assert "image bytes: JPEG 900x506" in cache[site.base + "/img/octet.jpg"]["remark"]
    assert "image bytes: WEBP 64x32" in cache[site.base + "/img/ok.webp"]["remark"]


def test_end_to_end_broken_images_are_broken(audited):
    _, by_img, _ = audited
    for p in ("/img/html200.jpg", "/img/garbage.jpg", "/img/missing.jpg", "/img/error500.jpg"):
        assert ("BROKEN_IMAGE", "BROKEN") in by_img.get(p, set()), (p, by_img.get(p))


def test_end_to_end_redirect_blocked_and_unreachable(audited):
    site, by_img, _ = audited
    assert ("REDIRECTED_LINK", "REDIRECTED") in by_img["/img/moved.jpg"]
    assert ("LINK_BLOCKED_BY_ROBOTS", "BLOCKED_OR_UNVERIFIED") in by_img["/blocked/x.jpg"]
    dead = by_img[site.dead]
    assert ("LINK_NOT_VERIFIED", "BLOCKED_OR_UNVERIFIED") in dead and not {r for r, _ in dead} & {"BROKEN_IMAGE"}
