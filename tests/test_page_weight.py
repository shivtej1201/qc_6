"""Page weight: bytes per page by type, files measured once (HEAD, GET when needed), compression, budgets."""
import asyncio
import gzip
import os
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ.setdefault("QC6_ALLOW_PRIVATE_TARGETS", "true")

from qc6 import page_weight as pw  # noqa: E402

BIG_JS = b"var a = 1;\n" * 60_000            # ~660 KB, compresses well
CSS = b"body { color: red }\n" * 2_000       # ~40 KB
HITS = []


class _Assets(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body_only: bool):
        HITS.append((self.command, self.path))
        if self.path == "/robots.txt":
            body, h = b"User-agent: *\nDisallow: /private/\n", {}
        elif self.path == "/app.js":                              # compressed, with a length
            body, h = gzip.compress(BIG_JS), {"Content-Encoding": "gzip"}
        elif self.path == "/plain.css":                           # uncompressed: HEAD can't tell, the GET confirms
            body, h = CSS, {}
        elif self.path == "/nolen.js":                            # no Content-Length on HEAD
            body, h = b"x" * 5000, {"_nolen": "1"}
        elif self.path == "/font.woff2":
            body, h = b"f" * 300_000, {}
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        for k, v in h.items():
            if not k.startswith("_"):
                self.send_header(k, v)
        if not (self.command == "HEAD" and h.get("_nolen")):
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not body_only:
            self.wfile.write(body)

    def do_HEAD(self):
        self._send(True)

    def do_GET(self):
        self._send(False)


def _db(path, base):
    c = sqlite3.connect(path)
    c.executescript("""
      CREATE TABLE on_page_excluded_urls (job_id, source_page_url, kind, found_url, normalized_url, url_type, reason, occurrence_count, location);
      CREATE TABLE on_page_image_relationships (job_id, source_page_url, normalized_image_url);
      CREATE TABLE on_page_image_validation_cache (job_id, normalized_url, content_length, http_status);""")
    rows = []
    for page in ("/a", "/b"):
        for u, t, r in (("/app.js", "SCRIPT", "JS"), ("/plain.css", "STYLESHEET", "CSS"), ("/nolen.js", "SCRIPT", "JS"),
                        ("/font.woff2", "LINK_RESOURCE", "Font"), ("/private/x.js", "SCRIPT", "JS")):
            rows.append(("J", base + page, "url", base + u, base + u, t, r, 1, "Head"))
    c.executemany("INSERT INTO on_page_excluded_urls VALUES (?,?,?,?,?,?,?,?,?)", rows)
    c.executemany("INSERT INTO on_page_image_relationships VALUES (?,?,?)",
                  [("J", base + "/a", base + "/hero.jpg"), ("J", base + "/b", base + "/hero.jpg"), ("J", base + "/b", base + "/x.jpg")])
    c.executemany("INSERT INTO on_page_image_validation_cache VALUES (?,?,?,?)",
                  [("J", base + "/hero.jpg", 2_400_000, 200), ("J", base + "/x.jpg", None, 200)])
    c.commit()
    c.close()


def test_page_weight_end_to_end(tmp_path):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Assets)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    db = str(tmp_path / "c.db")
    _db(db, base)
    site = {"primary_host": "127.0.0.1", "base_url": base + "/", "access_token": "t", "settings": {}}
    HITS.clear()
    try:
        res = asyncio.run(pw.run(db, "J", site, {base + "/a": 50_000, base + "/b": 80_000}))
    finally:
        srv.shutdown()
    f = res["files"]
    assert f[base + "/app.js"]["bytes"] == len(gzip.compress(BIG_JS)) and f[base + "/app.js"]["encoding"] == "gzip"
    assert f[base + "/plain.css"]["bytes"] == len(CSS) and f[base + "/plain.css"]["encoding"] == ""
    assert f[base + "/nolen.js"]["bytes"] == 5000                                   # measured by GET
    assert f[base + "/private/x.js"]["bytes"] is None and "robots.txt" in f[base + "/private/x.js"]["why"]
    assert f[base + "/font.woff2"]["kind"] == "font" and f[base + "/hero.jpg"]["kind"] == "image"
    # each file fetched once for the two pages; the blocked one never
    gets = [p for m, p in HITS if m == "GET"]
    assert gets.count("/plain.css") == 1 and gets.count("/nolen.js") == 1 and "/app.js" not in gets
    assert not any(p.startswith("/private/") for _, p in HITS)
    a = res["pages"][base + "/a"]
    assert a["html"] == 50_000 and a["image"] == 2_400_000 and a["font"] == 300_000
    assert a["js"] == len(gzip.compress(BIG_JS)) + 5000 and a["css"] == len(CSS)
    assert a["total"] == sum(a[k] for k in ("html", "image", "js", "css", "font")) and a["unknown"] == 1
    assert res["pages"][base + "/b"]["unknown"] == 2 and a["heaviest"][0]["url"] == base + "/hero.jpg"
    found = {(r, s) for _, r, s, _ in pw.findings(res["pages"], res["files"], {**pw.DEFAULTS, "max_kb": 2000, "js_max_kb": 1})}
    assert ("PAGE_WEIGHT_HEAVY", "") in found and ("PAGE_JS_HEAVY", "") in found
    assert ("HEAVY_ASSET", base + "/hero.jpg") in found and ("HEAVY_ASSET", base + "/font.woff2") in found
    assert ("ASSET_NOT_COMPRESSED", base + "/plain.css") in found
    assert ("ASSET_NOT_COMPRESSED", base + "/app.js") not in found and ("HEAVY_ASSET", base + "/app.js") not in found
    c = sqlite3.connect(db)
    assert c.execute("SELECT COUNT(*) FROM qc_page_weight").fetchone()[0] == 2
    assert c.execute("SELECT COUNT(*) FROM qc_assets").fetchone()[0] == 7
    c.close()


def test_settings_and_rule_texts():
    from qc6.domain import rules as R
    assert pw.cfg({"settings": {"page_weight": {"max_kb": 1500}}})["max_kb"] == 1500
    assert pw.cfg({})["check"] is True
    for code in ("PAGE_WEIGHT_HEAVY", "PAGE_JS_HEAVY", "HEAVY_ASSET", "ASSET_NOT_COMPRESSED"):
        assert R.RULES[code].dimension == "performance"
    assert R.lint_copy() == []
