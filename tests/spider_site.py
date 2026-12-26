"""A small site for spider tests, served on 127.0.0.1, that logs every request path.

Link graph (depth from the home page):
  /                 -> /a, /b, /c (relative, root-relative, absolute), /a#top (fragment), /a?utm_source=x (tracking),
                       mailto:, tel:, javascript:, https://elsewhere.example/ (external), /file.pdf, /private/x (robots),
                       /skip/x (scope-excluded in tests), /moved (301 -> /b2), rel=nofollow /hidden
  /a                -> /a/deep (relative 'deep'), /
  /b                -> /b/one, /c
  /c                -> (no links)
  /a/deep           -> /a/deep/deeper
  /a/deep/deeper    -> /a/deep/deeper/deepest
  /b2               -> /from-redirect      (reached through the /moved redirect: depth must not grow on the hop)
  /noindex-meta, /noindex-header, /canonical-other, /canonical-bad, /canonical-self, /gone (404), /oops (500),
  /redirect-page (302 -> /c): reachable from /b/one, used by the indexability tests
/robots.txt disallows /private/
/sitemap.xml lists only / and /b (so /a, /c and deeper pages are link-only)
"""
from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, List, Tuple


def page(title: str, links: List[str], head: str = "") -> str:
    a = "".join(f'<a href="{h}">{t}</a> ' for h, t in links)
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>{head}</head>'
            f'<body><h1>{title}</h1><p>Words for {title} ' + "lorem " * 40 + f'</p><nav>{a}</nav></body></html>')


def build(base: str) -> Dict[str, Tuple[int, Dict[str, str], str]]:
    S: Dict[str, Tuple[int, Dict[str, str], str]] = {}
    html = {"Content-Type": "text/html; charset=utf-8"}
    S["/"] = (200, html, page("Home", [("a", "A relative"), ("/b", "B root"), (f"{base}/c", "C absolute"),
                                        ("/a#top", "A fragment"), ("/a?utm_source=x", "A tracking"),
                                        ("mailto:x@example.com", "mail"), ("tel:+100", "call"), ("javascript:void(0)", "js"),
                                        ("https://elsewhere.example/", "external"), ("/file.pdf", "pdf"),
                                        ("/private/x", "private"), ("/skip/x", "skipped"), ("/moved", "moved"),
                                        ('/hidden" rel="nofollow', "hidden")]))
    S["/a"] = (200, html, page("A", [("a/deep", "deep (relative to /a -> /a/deep)"), ("/", "home")]))
    S["/b"] = (200, html, page("B", [("/b/one", "one"), ("/c", "c")]))
    S["/c"] = (200, html, page("C", []))
    S["/b/one"] = (200, html, page("B one", [("/noindex-meta", "x"), ("/noindex-header", "x"), ("/canonical-other", "x"),
                                             ("/canonical-bad", "x"), ("/canonical-self", "x"), ("/gone", "x"),
                                             ("/oops", "x"), ("/redirect-page", "x")]))
    S["/a/deep"] = (200, html, page("Deep", [("/a/deep/deeper", "deeper")]))
    S["/a/deep/deeper"] = (200, html, page("Deeper", [("/a/deep/deeper/deepest", "deepest")]))
    S["/a/deep/deeper/deepest"] = (200, html, page("Deepest", []))
    S["/moved"] = (301, {"Location": "/b2"}, "")
    S["/b2"] = (200, html, page("B2", [("/from-redirect", "after redirect")]))
    S["/from-redirect"] = (200, html, page("From redirect", []))
    S["/skip/x"] = (200, html, page("Skipped", []))
    S["/private/x"] = (200, html, page("Private", []))
    S["/hidden"] = (200, html, page("Hidden", []))
    S["/file.pdf"] = (200, {"Content-Type": "application/pdf"}, "%PDF-1.4")
    S["/noindex-meta"] = (200, html, page("Noindex meta", [], '<meta name="robots" content="noindex, follow">'))
    S["/noindex-header"] = (200, {**html, "X-Robots-Tag": "noindex"}, page("Noindex header", []))
    S["/canonical-other"] = (200, html, page("Canonical other", [], f'<link rel="canonical" href="{base}/c">'))
    S["/canonical-bad"] = (200, html, page("Canonical bad", [], '<link rel="canonical" href="ftp://x">'))
    S["/canonical-self"] = (200, html, page("Canonical self", [], f'<link rel="canonical" href="{base}/canonical-self">'))
    S["/gone"] = (404, html, page("Not found", []))
    S["/oops"] = (500, html, page("Server error", []))
    S["/redirect-page"] = (302, {"Location": "/c"}, "")
    S["/robots.txt"] = (200, {"Content-Type": "text/plain"}, "User-agent: *\nDisallow: /private/\n")
    S["/sitemap.xml"] = (200, {"Content-Type": "application/xml"},
                         '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                         f"<url><loc>{base}/</loc></url><url><loc>{base}/b</loc></url></urlset>")
    return S


class SpiderSite:
    """`extra` adds or replaces pages ({path: (status, headers, body)}, or a callable(base) returning that dict);
    `delays` holds seconds to wait before answering a path (prefix match when the key ends with '*')."""

    def __init__(self, sitemap: bool = True, extra=None, delays: Dict[str, float] = None):
        self.requests: List[str] = []
        self.sitemap = sitemap
        self.delays = dict(delays or {})
        self._lock = threading.Lock()
        site = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                with site._lock:
                    site.requests.append(self.path)
                key = self.path.split("?", 1)[0]
                wait = site.delay_for(key)
                if wait:
                    time.sleep(wait)
                spec = site.pages.get(key)
                if spec is None or (key == "/sitemap.xml" and not site.sitemap):
                    spec = (404, {"Content-Type": "text/html"}, "<h1>404</h1>")
                code, headers, body = spec
                data = body if isinstance(body, bytes) else body.encode()     # images: raw bytes
                self.send_response(code)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_HEAD = do_GET

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.pages = build(self.base)
        if extra:
            self.pages.update(extra(self.base) if callable(extra) else extra)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()

    def delay_for(self, path: str) -> float:
        v = self.delays.get(path)
        if v is None:
            v = next((d for k, d in self.delays.items() if k.endswith("*") and path.startswith(k[:-1])), 0.0)
        return float(v() if callable(v) else v)

    def hits(self, path: str) -> int:
        """Requests for exactly this path (query string included)."""
        return sum(1 for p in self.requests if p == path)
