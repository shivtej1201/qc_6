"""A small, neutral fixture shop for the Website Intelligence tests: product pages with Product JSON-LD, built from a
per-page spec, served from 127.0.0.1 with a sitemap. Names, prices and identifiers are made up (Fixture kettle 1 ...);
nothing here describes a real site.

Each page spec (a dict) may set:
  name, sku          product name and identifier (Product JSON-LD); sku=None leaves the page without product data
  title, description the head texts (default: "<name> | Fixture Shop" and a plain sentence); None leaves the tag out
  og_image           og:image content (default: the page's own photo)
  og_description     og:description content (default: none)
  alt                alt text of the product photo (default: the product name)
  photo              photo file name (default: kettle-<n>.webp)
  extra_head         HTML added to <head> (meta tags, scripts)
  body               HTML added to <main>
"""
from __future__ import annotations

import html
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional


def page_html(n: int, spec: Dict[str, Any]) -> str:
    name = spec.get("name", f"Fixture kettle {n}")
    title = spec.get("title", f"{name} | Fixture Shop")
    desc = spec.get("description", f"{name}: a plain kettle for the test suite.")
    photo = spec.get("photo", f"kettle-{n}.webp")
    og = spec.get("og_image", f"/img/{photo}")
    head = []
    if title is not None:
        head += [f"<title>{html.escape(title)}</title>", f'<meta property="og:title" content="{html.escape(title)}">']
    if desc is not None:
        head.append(f'<meta name="description" content="{html.escape(desc)}">')
    if og:
        head.append(f'<meta property="og:image" content="{html.escape(og)}">')
    if spec.get("og_description") is not None:
        head.append(f'<meta property="og:description" content="{html.escape(spec["og_description"])}">')
    if spec.get("sku", f"FX-{n:04d}") is not None:
        ld = {"@context": "https://schema.org", "@type": "Product", "name": name, "sku": spec.get("sku", f"FX-{n:04d}"),
              "image": f"/img/{photo}", "offers": {"@type": "Offer", "price": str(1000 + n), "priceCurrency": "INR",
                                                   "availability": "https://schema.org/InStock"}}
        head.append(f'<script type="application/ld+json">{json.dumps(ld)}</script>')
    head.append(spec.get("extra_head", ""))
    alt = spec.get("alt", name)
    return ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width\">" + "".join(head) + "</head><body>"
            "<header><nav><a href=\"/\">Home</a></nav></header>"
            f"<main><h1>{html.escape(name)}</h1><h2>Details</h2>"
            f"<img src=\"/img/{photo}\" width=\"300\" height=\"300\" alt=\"{html.escape(alt)}\">"
            f"<p>A plain kettle used by the test suite. It boils water.</p>{spec.get('body', '')}</main>"
            "<footer><p>Fixture Shop</p></footer></body></html>")


class _Handler(BaseHTTPRequestHandler):
    shop: "FixtureShop"

    def do_GET(self):  # noqa: N802
        p = self.path.split("?", 1)[0]
        pages = self.server.shop.pages              # type: ignore[attr-defined]
        if p == "/robots.txt":
            return self._send(200, self.server.shop.robots, "text/plain")   # type: ignore[attr-defined]
        if p == "/sitemap.xml":
            base = self.server.shop.base            # type: ignore[attr-defined]
            locs = "".join(f"<url><loc>{base}/p/{n}</loc></url>" for n in range(len(pages)))
            return self._send(200, f'<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{locs}</urlset>',
                              "application/xml")
        if p == "/":
            links = "".join(f'<a href="/p/{n}">Kettle {n}</a> ' for n in range(len(pages)))
            return self._send(200, f"<!doctype html><html lang=\"en\"><head><title>Fixture Shop</title></head><body><h1>Shop</h1>"
                                   f"<h2>All</h2>{links}</body></html>", "text/html; charset=utf-8")
        if p.startswith("/p/") and p[3:].isdigit() and int(p[3:]) < len(pages):
            n = int(p[3:])
            return self._send(200, page_html(n, pages[n]), "text/html; charset=utf-8",
                              self.server.shop.headers)                  # type: ignore[attr-defined]
        if p.startswith("/img/"):
            return self._send(200, b"\x89PNG\r\n\x1a\n", "image/png", self.server.shop.image_headers)  # type: ignore[attr-defined]
        return self._send(404, "<html><title>Not found</title><body>Not found</body></html>", "text/html")

    def _send(self, code, body, ctype, extra=None):
        b = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *a):
        pass


class FixtureShop:
    def __init__(self, pages: List[Dict[str, Any]], robots: str = "User-agent: *\nAllow: /\n",
                 headers: Optional[Dict[str, str]] = None, image_headers: Optional[Dict[str, str]] = None):
        self.pages = pages
        self.robots = robots
        self.headers = headers or {}                # extra response headers of the product pages
        self.image_headers = image_headers or {}    # ... and of the images
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.srv.shop = self                        # type: ignore[attr-defined]
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
