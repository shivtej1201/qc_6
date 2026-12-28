"""Neutral fixture sites for the E2E programme (local only; no public website is ever contacted).

    python scripts/e2e/fixture_sites.py PORT LOGDIR

Sites on one port, told apart by the Host header. The reserved .test names must point at 127.0.0.1, e.g. one line
in /etc/hosts (Windows: C:\\Windows\\System32\\drivers\\etc\\hosts):
    127.0.0.1 good-site.test faulty-site.test nositemap-site.test bench-site.test
  good-site.test       a clean sitemap tree: index -> child, gzip child, nested index -> child, a redirecting child
  faulty-site.test     one index listing every fault scenario (see FAULTS)
  nositemap-site.test  no Sitemap line in robots.txt and no /sitemap.xml (404)

Mode: "broken" (default) or "fixed"; GET /__fixture/mode?set=fixed (any host) switches it. In "fixed" mode faulty-site
serves a corrected tree (the second run, to verify the fixes). Every request is appended to LOGDIR/requests.log
(time, host, path, status, ms, mode).
"""
import gzip
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
LOGDIR = sys.argv[2] if len(sys.argv) > 2 else HERE
NS = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
LOG = os.path.join(LOGDIR, "requests.log")
_MODE = {"mode": "broken"}
_lock = threading.Lock()


def mode() -> str:
    return _MODE["mode"]


def base(host: str) -> str:
    return f"http://{host}:{PORT}"


def urlset(host: str, paths, lastmod="2026-12-01") -> bytes:
    body = "".join(f"<url><loc>{base(host)}{p}</loc>" + (f"<lastmod>{lastmod}</lastmod>" if lastmod else "") + "</url>"
                   for p in paths)
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset {NS}>{body}</urlset>\n'.encode()


def index(host: str, children) -> bytes:
    body = "".join(f"<sitemap><loc>{c if c.startswith('http') else base(host) + c}</loc><lastmod>2026-12-01</lastmod></sitemap>"
                   for c in children)
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<sitemapindex {NS}>{body}</sitemapindex>\n'.encode()


def pages(prefix: str, n: int):
    return [f"/{prefix}/page-{i:02d}" for i in range(1, n + 1)]


# ---------------------------------------------------------------- good-site.test
def good(host: str, path: str):
    if path == "/robots.txt":
        return 200, "text/plain", f"User-agent: *\nAllow: /\n\nSitemap: {base(host)}/sitemap_index.xml\n".encode()
    if path == "/sitemap_index.xml":
        return 200, "application/xml", index(host, ["/sitemaps/pages.xml", "/sitemaps/posts.xml.gz",
                                                     "/sitemaps/archive-index.xml", "/sitemaps/moved.xml"])
    if path == "/sitemaps/pages.xml":
        return 200, "application/xml", urlset(host, pages("pages", 12))
    if path == "/sitemaps/posts.xml.gz":
        return 200, "application/x-gzip", gzip.compress(urlset(host, pages("posts", 8)))
    if path == "/sitemaps/archive-index.xml":                      # a nested index
        return 200, "application/xml", index(host, ["/sitemaps/archive-2025.xml"])
    if path == "/sitemaps/archive-2025.xml":
        return 200, "application/xml", urlset(host, pages("archive", 6))
    if path == "/sitemaps/moved.xml":                             # a child that redirects once
        return 301, "text/plain", b"", {"Location": "/sitemaps/moved-here.xml"}
    if path == "/sitemaps/moved-here.xml":
        return 200, "application/xml", urlset(host, pages("moved", 4))
    return page(path)


# ---------------------------------------------------------------- faulty-site.test
FAULTS = [
    ("/sitemaps/valid.xml", "a valid child (control)"),
    ("/sitemaps/valid.xml.gz", "a valid gzip child"),
    ("/sitemaps/malformed.xml", "XML that is not well-formed but still has <loc> entries"),
    ("/sitemaps/not-a-sitemap.xml", "an HTML page served where a sitemap should be (invalid XML)"),
    ("/sitemaps/empty.xml", "an empty 200 response"),
    ("/sitemaps/wrong-namespace.xml", "a <urlset> with the wrong namespace"),
    ("/sitemaps/bad-locs.xml", "entries with an empty, a relative and an ftp: <loc>"),
    ("/sitemaps/duplicates.xml", "addresses repeated in the file and from valid.xml"),
    ("/sitemaps/bad-lastmod.xml", "<lastmod> values that are not W3C dates"),
    ("/sitemaps/lastmod-mix.xml", "valid, future, missing and invalid <lastmod> values in one file"),
    ("/sitemaps/unexpected.xml", "elements a <urlset> may not contain"),
    ("/sitemaps/too-many.xml", "50,001 entries (over the 50,000 limit)"),
    ("/sitemaps/oversize.xml", "a response over 50 MB"),
    ("/sitemaps/missing.xml", "HTTP 404"),
    ("/sitemaps/gone.xml", "HTTP 410"),
    ("/sitemaps/forbidden.xml", "HTTP 403"),
    ("/sitemaps/rate-limited.xml", "HTTP 429"),
    ("/sitemaps/server-error.xml", "HTTP 500 in the first run (transient), 200 in the second"),
    ("/sitemaps/slow.xml", "no answer within the 15 s read timeout"),
    ("http://unresolvable-host.invalid/sitemap.xml", "a host name that does not resolve (DNS failure)"),
]
FIXED_CHILDREN = ["/sitemaps/valid.xml", "/sitemaps/valid.xml.gz", "/sitemaps/malformed.xml",
                  "/sitemaps/not-a-sitemap.xml", "/sitemaps/empty.xml", "/sitemaps/wrong-namespace.xml",
                  "/sitemaps/bad-locs.xml", "/sitemaps/duplicates.xml", "/sitemaps/bad-lastmod.xml", "/sitemaps/lastmod-mix.xml",
                  "/sitemaps/unexpected.xml", "/sitemaps/too-many-1.xml", "/sitemaps/too-many-2.xml",
                  "/sitemaps/oversize.xml", "/sitemaps/server-error.xml"]


def faulty(host: str, path: str):
    fixed = mode() == "fixed"
    if path == "/robots.txt":
        return 200, "text/plain", (f"User-agent: *\nDisallow: /private/\n\nSitemap: {base(host)}/sitemap_index.xml\n").encode()
    if path == "/sitemap_index.xml":
        return 200, "application/xml", index(host, FIXED_CHILDREN if fixed else [p for p, _ in FAULTS])
    ok = lambda paths, **kw: (200, "application/xml", urlset(host, paths, **kw))     # noqa: E731
    if path == "/sitemaps/valid.xml":
        return ok(pages("shop", 10))
    if path == "/sitemaps/valid.xml.gz":
        return 200, "application/x-gzip", gzip.compress(urlset(host, pages("news", 5)))
    if path == "/sitemaps/malformed.xml":
        if fixed:
            return ok(pages("guides", 3))
        b = urlset(host, pages("guides", 3)).decode().replace("</url><url>", "</url><url", 1)   # one tag left open
        return 200, "application/xml", b.encode()
    if path == "/sitemaps/not-a-sitemap.xml":
        if fixed:
            return ok(pages("help", 2))
        return 200, "text/html", b"<!doctype html><html><head><title>Home</title></head><body><p>Welcome<br></body></html>"
    if path == "/sitemaps/empty.xml":
        return ok(pages("events", 2)) if fixed else (200, "application/xml", b"")
    if path == "/sitemaps/wrong-namespace.xml":
        if fixed:
            return ok(pages("team", 2))
        return 200, "application/xml", urlset(host, pages("team", 2)).replace(
            b"http://www.sitemaps.org/schemas/sitemap/0.9", b"http://www.example.com/schemas/sitemap/0.8")
    if path == "/sitemaps/bad-locs.xml":
        if fixed:
            return ok(pages("docs", 3))
        good_ = "".join(f"<url><loc>{base(host)}{p}</loc></url>" for p in pages("docs", 3))
        bad = "<url><loc></loc></url><url><loc>/docs/relative-page</loc></url><url><loc>ftp://files.example/file</loc></url>"
        return 200, "application/xml", f'<?xml version="1.0"?>\n<urlset {NS}>{good_}{bad}</urlset>'.encode()
    if path == "/sitemaps/duplicates.xml":
        paths = pages("blog", 4) if fixed else pages("blog", 4) + ["/blog/page-01", "/blog/page-02", "/shop/page-01"]
        return ok(paths)
    if path == "/sitemaps/bad-lastmod.xml":
        if fixed:
            return ok(pages("press", 3))
        e = [("/press/page-01", "yesterday"), ("/press/page-02", "01/12/2026"), ("/press/page-03", "2026-12-01T10:00")]
        body = "".join(f"<url><loc>{base(host)}{p}</loc><lastmod>{lm}</lastmod></url>" for p, lm in e)
        return 200, "application/xml", f'<?xml version="1.0"?>\n<urlset {NS}>{body}</urlset>'.encode()
    if path == "/sitemaps/lastmod-mix.xml":
        if fixed:
            return ok(pages("mix", 6))
        e = [("/mix/page-01", "2026-11-30"), ("/mix/page-02", "2026-11-30T08:15:00+05:30"), ("/mix/page-03", "2099-01-01"),
             ("/mix/page-04", None), ("/mix/page-05", None), ("/mix/page-06", "31-11-2026")]
        body = "".join(f"<url><loc>{base(host)}{p}</loc>" + (f"<lastmod>{lm}</lastmod>" if lm else "") + "</url>" for p, lm in e)
        return 200, "application/xml", f'<?xml version="1.0"?>\n<urlset {NS}>{body}</urlset>'.encode()
    if path == "/sitemaps/unexpected.xml":
        if fixed:
            return ok(pages("careers", 2))
        body = "".join(f"<url><loc>{base(host)}{p}</loc></url>" for p in pages("careers", 2))
        return 200, "application/xml", f'<?xml version="1.0"?>\n<urlset {NS}>{body}<note>internal</note><extra/></urlset>'.encode()
    if path == "/sitemaps/too-many.xml":                       # 50,001 entries naming 20 addresses again and again
        ps = pages("shop", 10) + pages("blog", 4) + pages("docs", 3) + pages("press", 3)
        return ok([ps[i % len(ps)] for i in range(50_001)], lastmod="")
    if path in ("/sitemaps/too-many-1.xml", "/sitemaps/too-many-2.xml"):
        return ok(pages("catalog-a" if path.endswith("1.xml") else "catalog-b", 5))
    if path == "/sitemaps/oversize.xml":
        if fixed:
            return ok(pages("media", 2))
        return 200, "application/xml", urlset(host, pages("media", 2)).replace(b"</urlset>", b" " * (51 * 1024 * 1024) + b"</urlset>")
    if path == "/sitemaps/missing.xml":
        return 404, "text/html", b"<h1>Not found</h1>"
    if path == "/sitemaps/gone.xml":
        return 410, "text/html", b"<h1>Gone</h1>"
    if path == "/sitemaps/forbidden.xml":
        return 403, "text/html", b"<h1>Forbidden</h1>"
    if path == "/sitemaps/rate-limited.xml":
        return 429, "text/html", b"<h1>Too many requests</h1>", {"Retry-After": "120"}
    if path == "/sitemaps/server-error.xml":
        return ok(pages("store", 2)) if fixed else (500, "text/html", b"<h1>Internal error</h1>")
    if path == "/sitemaps/slow.xml":
        time.sleep(20)
        return ok(pages("slow", 1))
    return page(path)


# ---------------------------------------------------------------- nositemap-site.test
def nositemap(host: str, path: str):
    if path == "/robots.txt":
        return 200, "text/plain", b"User-agent: *\nAllow: /\n"
    if path == "/sitemap.xml":
        return 404, "text/html", b"<h1>Not found</h1>"
    return page(path)


FORMULA_TEXTS = ['=HYPERLINK("http://attacker.test/","open")', "+SUM(1,2)", "@cmd", "-2+3"]


def page(path: str):
    if path == "/pages/formula-title":         # spreadsheet formula injection: every text a report copies starts with = + @ -
        t, h, d, a = FORMULA_TEXTS
        html = (f"<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>{t}</title>"
                f"<meta name=\"description\" content=\"{d} fixture page whose texts look like spreadsheet formulas.\">"
                f"</head><body><h1>{h}</h1><h2>{a}</h2><p>A neutral fixture page.</p></body></html>")
        return 200, "text/html; charset=utf-8", html.encode()
    if path == "/" or path.count("/") == 2 and "/page-" in path or path.endswith("relative-page"):
        title = path.strip("/").replace("/", " ").replace("-", " ").title() or "Home"
        links = "".join(f'<li><a href="/pages/page-{i:02d}">Page {i}</a></li>' for i in range(1, 4))
        html = (f"<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>{title} | Fixture site</title>"
                f"<meta name=\"description\" content=\"Fixture page {title} for the sitemap QC run.\">"
                f"<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
                f"<link rel=\"canonical\" href=\"{path}\"></head><body><h1>{title}</h1><p>A neutral fixture page used to "
                f"test sitemap quality control. It has enough words to be a normal page for the checks that read text, "
                f"and nothing else.</p><ul>{links}</ul></body></html>")
        return 200, "text/html; charset=utf-8", html.encode()
    return 404, "text/html", b"<h1>Not found</h1>"


def bench(host: str, path: str):
    """Generated sitemaps (LOGDIR/benchfiles/, optional, for timing runs); pages answer 200."""
    if path == "/robots.txt":
        return 200, "text/plain", b"User-agent: *\nAllow: /\n"
    f = os.path.join(LOGDIR, "benchfiles", os.path.basename(path))
    if path.startswith("/s") and os.path.isfile(f):
        return 200, "application/x-gzip" if f.endswith(".gz") else "application/xml", open(f, "rb").read()
    if "/page-" in path:
        return 200, "text/html; charset=utf-8", (f"<!doctype html><html lang=\"en\"><head><title>{path}</title></head>"
                                                 f"<body><h1>{path}</h1><p>Benchmark page.</p></body></html>").encode()
    return 404, "text/html", b"<h1>Not found</h1>"


SITES = {"bench-site.test": bench, "good-site.test": good, "faulty-site.test": faulty, "nositemap-site.test": nositemap}


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _go(self, head: bool):
        t = time.perf_counter()
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        fn = SITES.get(host)
        path = self.path.split("?")[0]
        if path == "/__fixture/mode":
            q = self.path.partition("?")[2]
            if q.startswith("set=") and q[4:] in ("broken", "fixed"):
                _MODE["mode"] = q[4:]
            res = (200, "text/plain", _MODE["mode"].encode())
        elif fn is None:
            res = (404, "text/plain", b"unknown fixture host")
        else:
            res = fn(host, path)
        status, ctype, body = res[0], res[1], res[2]
        extra = res[3] if len(res) > 3 else {}
        try:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in extra.items():
                self.send_header(k, v)
            self.end_headers()
            if not head:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            status = f"{status}-aborted"
        with _lock, open(LOG, "a") as f:
            f.write(f"{time.strftime('%H:%M:%S')}\t{host}\t{path}\t{status}\t{(time.perf_counter() - t) * 1000:.1f}\t{mode()}\n")

    def do_GET(self):
        self._go(False)

    def do_HEAD(self):
        self._go(True)


if __name__ == "__main__":
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
