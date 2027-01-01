"""Sitemap downloads: bounded retries of transient failures (qcv5.crawler.retry_policy, shared with the page crawler).

Retried: timeouts (2 attempts at most: each costs up to the read timeout), connection failures, 429, 502, 503, 504
(3 attempts at most), honouring Retry-After (seconds or an HTTP date) up to 30 s. Never retried: the site's own 4xx
(404, 410, 403 ...), 500, invalid XML, an oversized file, a DNS failure, a safety refusal. One file at a time, as
before, and at most `retry_budget_s` of waiting and retried requests per extraction. Every attempt is recorded in the
file record, and the outcomes (and so the sitemap rules) mean what they meant before.
"""
import asyncio
import os
import socket
import sys
import threading
import time
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engine"))
from qcv5.crawler.sitemap_extractor import SitemapExtractor  # noqa: E402
from qc6 import sitemap_audit  # noqa: E402

NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


class Seq:
    """A local server whose paths answer from a list, in order; the last answer repeats. Records each request."""

    def __init__(self):
        self.script = {}
        self.hits = []
        seq = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                path = self.path.split("?", 1)[0]
                # perf_counter: time.monotonic() ticks every ~15.6 ms on Windows, enough to make a real 0.2 s gap
                # between two requests read as 0.187 s
                seq.hits.append((time.perf_counter(), path))
                answers = seq.script.get(path) or [(404, {}, b"", 0)]
                n = sum(1 for _, p in seq.hits if p == path)
                code, headers, body, delay = answers[min(n, len(answers)) - 1]
                if delay:
                    time.sleep(delay)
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

    def count(self, path):
        return sum(1 for _, p in self.hits if p == path)


def urlset(base, n=2):
    return (f'<?xml version="1.0"?><urlset xmlns="{NS}">'
            + "".join(f"<url><loc>{base}/p{i}</loc></url>" for i in range(n)) + "</urlset>").encode()


OK = lambda base: (200, {"Content-Type": "application/xml"}, urlset(base), 0)  # noqa: E731


@pytest.fixture()
def srv():
    s = Seq()
    yield s
    s.httpd.shutdown()


def extract(url, **kw):
    kw.setdefault("timeout", 2.0)

    async def go():
        ex = SitemapExtractor(allow_local=True, use_browser_fallback=False, **kw)
        try:
            return await ex.extract_all([url])
        finally:
            await ex.close()
    t0 = time.monotonic()
    res = asyncio.run(go())
    return res, sitemap_audit.file_records(res)["files"][0], time.monotonic() - t0


# ------------------------------------------------------------------------------------------- recovered
@pytest.mark.parametrize("code", [503, 502, 504, 429])
def test_a_transient_answer_is_asked_again_and_recovers(srv, code):
    srv.script["/sm.xml"] = [(code, {}, b"busy", 0), OK(srv.base)]
    res, f, _ = extract(srv.base + "/sm.xml")
    assert srv.count("/sm.xml") == 2
    assert f["outcome"] == "ok" and f["urls"] == 2 and f["attempts"] == 2
    assert [(a["http_status"], a["result"]) for a in f["attempt_log"]] == [(code, "retried"), (200, "ok")]
    assert f["attempt_log"][0]["reason"] == f"HTTP {code}" and f["attempt_log"][0]["wait_s"] > 0
    assert res["extraction_completeness"] == "COMPLETE"                    # the recovered file leaves no error


def test_retry_after_in_seconds_is_honoured(srv):
    srv.script["/sm.xml"] = [(429, {"Retry-After": "1"}, b"", 0), OK(srv.base)]
    _, f, took = extract(srv.base + "/sm.xml")
    t = [t for t, p in srv.hits if p == "/sm.xml"]
    assert t[1] - t[0] >= 1.0 and f["attempt_log"][0]["wait_s"] >= 1.0 and f["outcome"] == "ok"


def test_retry_after_as_an_http_date_is_honoured(srv):
    when = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=2), usegmt=True)
    srv.script["/sm.xml"] = [(503, {"Retry-After": when}, b"", 0), OK(srv.base)]
    _, f, _ = extract(srv.base + "/sm.xml")
    t = [t for t, p in srv.hits if p == "/sm.xml"]
    assert t[1] - t[0] >= 0.9 and f["outcome"] == "ok"                     # HTTP dates have 1 s resolution


def test_a_retry_after_longer_than_qc_waits_is_not_waited_for(srv):
    srv.script["/sm.xml"] = [(429, {"Retry-After": "120"}, b"", 0), OK(srv.base)]
    _, f, took = extract(srv.base + "/sm.xml")
    assert srv.count("/sm.xml") == 1 and took < 5
    assert f["outcome"] == "blocked" and f["attempts"] == 1
    assert "asked QC to wait 120 s, more than the 30 s QC waits" in f["attempt_log"][0]["reason"]


def test_a_file_that_keeps_failing_gets_three_attempts(srv):
    srv.script["/sm.xml"] = [(503, {}, b"", 0)]
    _, f, _ = extract(srv.base + "/sm.xml")
    assert srv.count("/sm.xml") == 3 and f["attempts"] == 3 and f["outcome"] == "server_error"
    assert [a["result"] for a in f["attempt_log"]] == ["retried", "retried", "final"]
    assert "no retry left (3 attempts at most)" in f["attempt_log"][-1]["reason"]


# ------------------------------------------------------------------------------------------- never retried
@pytest.mark.parametrize("code,outcome", [(404, "not_found"), (410, "not_found"), (403, "blocked"), (500, "server_error"),
                                          (401, "failed")])
def test_final_answers_are_not_asked_again(srv, code, outcome):
    srv.script["/sm.xml"] = [(code, {"Content-Type": "text/html"}, b"<h1>no</h1>", 0), OK(srv.base)]
    _, f, _ = extract(srv.base + "/sm.xml")
    assert srv.count("/sm.xml") == 1 and f["attempts"] == 1, f
    assert f["outcome"] == outcome and f["attempt_log"][0]["result"] == "final"
    if code == 401:
        assert f["classification"] == "SITEMAP_HTTP_401"           # an HTTP error, not "connection error"


def test_invalid_xml_and_an_oversized_file_are_not_asked_again(srv):
    srv.script["/bad.xml"] = [(200, {"Content-Type": "application/xml"}, b"<urlset><url><loc>oops</url>", 0)]
    _, f, _ = extract(srv.base + "/bad.xml")
    assert srv.count("/bad.xml") == 1 and f["outcome"] == "invalid"
    srv.script["/big.xml"] = [(200, {"Content-Type": "application/xml"}, urlset(srv.base, 200), 0)]
    _, f, _ = extract(srv.base + "/big.xml", max_response_size=2000)
    assert srv.count("/big.xml") == 1 and f["outcome"] == "too_large"


def test_dns_certificate_and_safety_failures_are_final():
    t = SitemapExtractor.transient
    assert t(0, {"what_happened": "Failed to download sitemap: [Errno -2] Name or service not known"}) is None
    assert t(0, {"what_happened": "Failed to download sitemap: [SSL: CERTIFICATE_VERIFY_FAILED]"}) is None
    assert t(0, {"what_happened": "Failed to download sitemap: Response size exceeded limit of 50 bytes"}) is None
    assert t(403, {"classification": "SSRF_PROHIBITED"}) is None
    assert t(0, {"what_happened": "Failed to download sitemap: timeout: no answer within 15 s (ReadTimeout)"}) == "timeout"
    assert t(0, {"what_happened": "Failed to download sitemap: All connection attempts failed"}) == "connection"


# ------------------------------------------------------------------------------------------- timeouts, connection
def test_a_timeout_is_asked_again_once(srv):
    srv.script["/slow.xml"] = [(200, {}, urlset(srv.base), 3)]
    _, f, took = extract(srv.base + "/slow.xml", timeout=0.5)
    assert srv.count("/slow.xml") == 2 and f["attempts"] == 2 and f["outcome"] == "unreachable"
    assert f["attempt_log"][0]["reason"] == "timeout" and "2 attempts at most" in f["attempt_log"][-1]["reason"]


def test_a_slow_first_answer_then_a_quick_one_recovers(srv):
    srv.script["/slow.xml"] = [(200, {}, urlset(srv.base), 3), OK(srv.base)]
    _, f, _ = extract(srv.base + "/slow.xml", timeout=0.5)
    assert f["outcome"] == "ok" and f["attempts"] == 2


def test_a_refused_connection_is_asked_again_within_the_limits():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()                                                      # nothing listens there now
    _, f, _ = extract(f"http://127.0.0.1:{port}/sm.xml")
    assert f["outcome"] == "unreachable" and f["attempts"] == 3
    assert f["attempt_log"][0]["reason"] == "connection"


# ------------------------------------------------------------------------------------------- limits
def test_the_retry_budget_caps_retries_across_the_whole_extraction(srv):
    srv.script["/sm.xml"] = [(503, {}, b"", 0), OK(srv.base)]
    _, f, _ = extract(srv.base + "/sm.xml", retry_budget_s=0)
    assert srv.count("/sm.xml") == 1 and f["outcome"] == "server_error"
    assert "retry time (0 s) is used up" in f["attempt_log"][0]["reason"]


def test_files_are_still_read_one_at_a_time(srv):
    """Retries never overlap other requests: the reader asks for one file at a time, as before."""
    idx = (f'<?xml version="1.0"?><sitemapindex xmlns="{NS}">'
           + "".join(f"<sitemap><loc>{srv.base}/c{i}.xml</loc></sitemap>" for i in range(3)) + "</sitemapindex>").encode()
    srv.script["/index.xml"] = [(200, {}, idx, 0)]
    for i in range(3):
        srv.script[f"/c{i}.xml"] = [(503, {}, b"", 0.2), (200, {}, urlset(srv.base), 0.2)]
    res, _, _ = extract(srv.base + "/index.xml")
    assert all(s["status"] == "PARSED" for s in res["sitemap_sources"][1:])
    hits = [t for t, p in srv.hits if p.startswith("/c")]
    assert len(hits) == 6 and all(b - a >= 0.19 for a, b in zip(hits, hits[1:]))   # never two at once


def test_the_record_keeps_response_time_kind_and_redirect(srv):
    srv.script["/old.xml"] = [(301, {"Location": "/new.xml"}, b"", 0)]
    srv.script["/new.xml"] = [OK(srv.base)]
    _, f, _ = extract(srv.base + "/old.xml")
    assert f["outcome"] == "ok" and f["kind"] == "urlset" and f["redirects"] == 1
    assert f["final_url"] == srv.base + "/new.xml"
    assert isinstance(f["response_time_ms"], float) and f["response_time_ms"] >= 0 and f["attempts"] == 1
