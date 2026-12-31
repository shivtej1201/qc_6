"""SEO-1b: extract the SEO elements of one page, as found in its server HTML, with where each was found.

Runs in the coverage worker's parse step, on the HTML that step already holds (nothing is fetched again), next to
page_checks / seo_checks / schema_check. Extraction only: it decides nothing (no findings, no statuses, no score);
qc6.seo_status shows the values as evidence on the page's SEO cards.

Every list is capped; a capped element is named in "truncated", so a cut list is never shown as complete. The
distinctions the master prompt asks for are kept: an empty <title> / description is not a missing one, alt="" is not
a missing alt, HTML meta robots stays apart from the X-Robots-Tag header (parsed at read time from the stored
header), and JSON-LD, microdata and RDFa are reported separately. Structured data: types, @id and property names
only, not a validation.

Version 2 (SEO-1c) adds `alternates`: rel=alternate links without hreflang (a desktop page's mobile version with its
media query, feeds, AMP), for the mobile/desktop pair checks, and a JSON-LD Product node's own identifier
(`product_id`: sku / gtin / mpn value) for the canonical target comparison. Version-1 rows have neither: the checks
that need them are NOT_TESTED / leave that signal unknown.

Version 3 (SEO-1c.2) adds `html_lang`: the first <html> tag's lang attribute (None when absent or empty), for the hreflang
language check. Older rows have none: that check is NOT_TESTED.

Version 4 (Website Intelligence) adds `meta`: meta keywords, the Open Graph and Twitter card tags, the page's other
named meta tags (name, whether empty, length; not their values), tag manager container IDs and the script count, for the
SEO tags sheet. Older rows have none: those cells read "not recorded".

Not extracted: canonicals / hreflang sent in HTTP Link headers (the crawl doesn't keep that header).
"""
from __future__ import annotations

import json
import re
import urllib.parse
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple

VERSION = 4                                            # 2: rel=alternate links, Product identifier (SEO-1c)
                                                       # 3: <html lang> (SEO-1c.2)
                                                       # 4: meta / Open Graph / Twitter tags, scripts (Website Intelligence)
LIMIT_BYTES = 3_000_000                                # same cap as page_checks.scan
PRODUCT_KEYS = ("sku", "gtin", "gtin13", "gtin14", "gtin12", "gtin8", "mpn")
CAPS = {"canonicals": 20, "headings": 200, "hreflang": 200, "jsonld": 50, "jsonld_props": 40, "microdata": 50,
        "rdfa": 50, "props": 100, "alt_examples": 5, "robots": 20, "alternates": 20, "meta_other": 50,
        "tag_ids": 10}
TEXT = {"title": 300, "description": 500, "heading": 200, "href": 500, "meta": 500}
OG_KEYS = ("og:title", "og:description", "og:image", "og:url", "og:type", "og:locale", "og:site_name")
TWITTER_KEYS = ("twitter:card", "twitter:title", "twitter:description", "twitter:image")
# meta names read elsewhere or not page-specific: not listed among the page's other meta tags
_KNOWN_META = {"description", "keywords", "viewport", "generator", "theme-color", "format-detection", "referrer",
               "color-scheme", "msapplication-tilecolor", "msapplication-config", "apple-mobile-web-app-capable",
               "apple-mobile-web-app-status-bar-style", "apple-mobile-web-app-title", "application-name", "author",
               "google-site-verification", "msvalidate.01", "yandex-verification", "p:domain_verify", "facebook-domain-verification"}
_TAG_ID = re.compile(r"\bGTM-[A-Z0-9]{4,12}\b")
HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
_WS = re.compile(r"\s+")
_IMG_EXT = re.compile(r"\.(?:jpe?g|png|gif|webp|svg|avif|bmp|tiff?|heic)$", re.I)
_CAMERA = re.compile(r"^(?:img|dsc|dscn|dcim|pxl|photo|image|screenshot)[\s_-]*\d+", re.I)
_SLUG = re.compile(r"^[a-z0-9]+(?:[_-][a-z0-9]+)+$", re.I)
# meta names whose content is a robots directive list (robots plus the crawler-specific ones)
ROBOTS_NAMES = ("robots", "googlebot", "googlebot-news", "bingbot", "slurp", "yandex", "baiduspider", "duckduckbot")


def _clean(s: str, n: int) -> str:
    return _WS.sub(" ", s or "").strip()[:n]


def filename_like(alt: str) -> bool:
    """alt text that reads like a file name rather than a description: 'IMG_1234', 'hero-banner-2.jpg', 'dsc0042'."""
    a = (alt or "").strip()
    if not a:
        return False
    return bool(_IMG_EXT.search(a) or _CAMERA.match(a) or (_SLUG.match(a) and any(ch.isdigit() for ch in a)))


def parse_directives(value: str) -> List[str]:
    """'noindex, nofollow, max-snippet:50' -> ['noindex', 'nofollow', 'max-snippet:50'] (lower case, order kept)."""
    out = []
    for part in (value or "").split(","):
        d = _WS.sub("", part.strip().lower())
        if d and d not in out:
            out.append(d)
    return out


_BOT_PREFIX = re.compile(r"^\s*([a-z][a-z0-9_-]*)\s*:\s*(?!\s*\d)(.*)$", re.I)


def parse_x_robots(header: str) -> List[Dict[str, Any]]:
    """X-Robots-Tag value(s) -> [{"bot": "all" | name, "directives": [...]}]. 'googlebot: noindex' names a crawler;
    'max-snippet: 20' does not (a number follows the colon)."""
    out: List[Dict[str, Any]] = []
    for line in re.split(r"[\r\n]+", header or ""):
        if not line.strip():
            continue
        m = _BOT_PREFIX.match(line)
        bot, rest = (m.group(1).lower(), m.group(2)) if m and m.group(1).lower() not in (
            "max-snippet", "max-image-preview", "max-video-preview", "unavailable_after") else ("all", line)
        ds = parse_directives(rest)
        if ds:
            out.append({"bot": bot, "directives": ds})
    return out[:CAPS["robots"]]


def url_parts(url: str) -> Dict[str, Any]:
    """The address itself (derived, not extracted): scheme, host, path segments, query parameters, trailing slash,
    percent-encoding, non-ASCII characters, length."""
    p = urllib.parse.urlsplit(url or "")
    segs = [s for s in p.path.split("/") if s]
    q = urllib.parse.parse_qsl(p.query, keep_blank_values=True)
    return {"scheme": p.scheme, "host": p.hostname or "", "port": p.port, "path": p.path or "/", "segments": segs[:50],
            "depth": len(segs), "query": [{"name": k[:100], "value": v[:200]} for k, v in q[:50]],
            "trailing_slash": (p.path or "/").endswith("/"), "fragment": bool(p.fragment),
            "percent_encoded": bool(re.search(r"%[0-9A-Fa-f]{2}", url or "")),
            "non_ascii": any(ord(ch) > 127 for ch in url or ""), "length": len(url or "")}


def _resolve(base: str, href: str) -> Tuple[Optional[str], str]:
    h = (href or "").strip()
    if not h:
        return None, ""
    try:
        a = urllib.parse.urljoin(base, h)
        p = urllib.parse.urlsplit(a)
    except ValueError:
        return None, ""
    if p.scheme not in ("http", "https"):
        return None, ""
    return a[:TEXT["href"]], (p.hostname or "")


def _jsonld_nodes(data: Any, out: List[Dict[str, Any]], truncated: set, depth: int = 0) -> None:
    if depth > 12:
        return
    if isinstance(data, list):
        for x in data:
            _jsonld_nodes(x, out, truncated, depth + 1)
        return
    if not isinstance(data, dict):
        return
    t = data.get("@type")
    if t is not None:
        if len(out) >= CAPS["jsonld"]:
            truncated.add("jsonld")
        else:
            types = [str(x)[:100] for x in (t if isinstance(t, list) else [t])][:10]
            props = [k[:100] for k in data if not k.startswith("@")]
            if len(props) > CAPS["jsonld_props"]:
                truncated.add("jsonld_props")
            node = {"types": types, "id": str(data["@id"])[:300] if data.get("@id") is not None else None,
                    "props": props[:CAPS["jsonld_props"]]}
            if "Product" in types:                     # v2: the product's own identifier (SEO-1c page relations)
                pid = next((data.get(k) for k in PRODUCT_KEYS if isinstance(data.get(k), (str, int)) and str(data.get(k)).strip()), None)
                node["product_id"] = str(pid).strip()[:100] if pid is not None else None
            out.append(node)
    for k, v in data.items():
        if k != "@context" and isinstance(v, (dict, list)):
            _jsonld_nodes(v, out, truncated, depth + 1)


class _Parser(HTMLParser):
    def __init__(self, base: str):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.in_head_zone = True                       # until <body> or a body-only element
        self.svg = 0
        self.title_count = 0
        self.title_parts: Optional[List[str]] = None
        self.title_text: Optional[str] = None
        self.desc: List[str] = []
        self.robots: List[Dict[str, Any]] = []
        self.canonicals: List[Dict[str, Any]] = []
        self.hreflang: List[Dict[str, Any]] = []
        self.html_lang: Optional[str] = None
        self.alternates: List[Dict[str, Any]] = []
        self.headings: List[Dict[str, Any]] = []
        self.h_open: Optional[Dict[str, Any]] = None
        self.h_parts: List[str] = []
        self.h_alt: List[str] = []
        self.alt = {"images": 0, "missing": 0, "empty": 0, "filename_like": 0, "examples": []}
        self.jsonld_raw: List[str] = []
        self.script_ld: Optional[List[str]] = None
        self.md_items: List[Dict[str, Any]] = []
        self.md_props: List[str] = []
        self.rdfa_items: List[Dict[str, Any]] = []
        self.rdfa_props: List[str] = []
        self.keywords: Optional[str] = None           # v4: meta keywords, Open Graph / Twitter tags, other meta, scripts
        self.og: Dict[str, str] = {}
        self.twitter: Dict[str, str] = {}
        self.viewport: Optional[str] = None
        self.meta_other: List[Dict[str, Any]] = []
        self.scripts = 0
        self.scripts_external = 0
        self.truncated: set = set()

    def _add(self, lst: List, item: Any, cap: str) -> None:
        if len(lst) >= CAPS[cap]:
            self.truncated.add(cap)
        else:
            lst.append(item)

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "svg":
            self.svg += 1
        if tag == "html" and self.html_lang is None:     # v3: the page's own language (SEO-1c.2 hreflang check)
            self.html_lang = a.get("lang", "").strip()[:35] if "lang" in a else ""
        if tag == "body" or (self.in_head_zone and tag in ("div", "p", "main", "article", "section", "h1", "img", "a")):
            self.in_head_zone = False
        where = "head" if self.in_head_zone else "body"
        if tag == "title" and not self.svg:
            self.title_count += 1
            if self.title_parts is None and self.title_text is None:
                self.title_parts = []
        elif tag == "meta":
            name = a.get("name", "").strip().lower()
            if name == "description":
                self.desc.append(a.get("content", ""))
            elif name in ROBOTS_NAMES:
                self._add(self.robots, {"name": name, "directives": parse_directives(a.get("content", "")),
                                        "where": where}, "robots")
            content = _clean(a.get("content", ""), TEXT["meta"])
            prop = a.get("property", "").strip().lower()
            if prop in OG_KEYS and prop not in self.og:
                self.og[prop] = content
            elif name in TWITTER_KEYS and name not in self.twitter:
                self.twitter[name] = content
            elif name == "keywords" and self.keywords is None:
                self.keywords = content
            elif name == "viewport" and self.viewport is None:
                self.viewport = content
            elif name and name not in _KNOWN_META and name not in ROBOTS_NAMES and not name.startswith(("og:", "twitter:")):
                self._add(self.meta_other, {"name": name[:80], "empty": not content, "chars": len(content)}, "meta_other")
        elif tag == "link":
            rels = a.get("rel", "").lower().split()
            if "canonical" in rels:
                href = a.get("href", "")
                resolved, host = _resolve(self.base, href)
                self._add(self.canonicals, {"href": href.strip()[:TEXT["href"]], "resolved": resolved, "host": host,
                                            "where": where, "line": self.getpos()[0]}, "canonicals")
            if "alternate" in rels and a.get("hreflang"):
                href = a.get("href", "")
                resolved, _ = _resolve(self.base, href)
                self._add(self.hreflang, {"lang": a["hreflang"].strip()[:35], "href": href.strip()[:TEXT["href"]],
                                          "resolved": resolved, "media": a.get("media") or None}, "hreflang")
            elif "alternate" in rels and a.get("href", "").strip():    # mobile version, feed, AMP … (SEO-1c pairs)
                href = a["href"]
                resolved, host = _resolve(self.base, href)
                self._add(self.alternates, {"href": href.strip()[:TEXT["href"]], "resolved": resolved, "host": host,
                                            "media": a.get("media") or None, "type": a.get("type") or None,
                                            "where": where, "line": self.getpos()[0]}, "alternates")
        elif tag in HEADINGS and not self.svg:
            self._close_heading()
            self.h_open = {"level": HEADINGS[tag], "line": self.getpos()[0]}
            self.h_parts, self.h_alt = [], []
        elif tag == "img":
            self.alt["images"] += 1
            if "alt" not in a:
                self.alt["missing"] += 1
                if len(self.alt["examples"]) < CAPS["alt_examples"]:
                    self.alt["examples"].append({"src": a.get("src", "")[:300], "alt": None})
            elif not a["alt"].strip():
                self.alt["empty"] += 1             # alt="": decorative on purpose, not missing
            else:
                if filename_like(a["alt"]):
                    self.alt["filename_like"] += 1
                    if len(self.alt["examples"]) < CAPS["alt_examples"]:
                        self.alt["examples"].append({"src": a.get("src", "")[:300], "alt": a["alt"][:200]})
                if self.h_open is not None:
                    self.h_alt.append(a["alt"])
        elif tag == "script" and "ld+json" in a.get("type", "").lower():
            self.script_ld = []
        if tag == "script" and not self.svg:          # v4: every script, inline or loaded
            self.scripts += 1
            if a.get("src", "").strip():
                self.scripts_external += 1
        if "itemscope" in a:
            self._add(self.md_items, {"itemtype": a.get("itemtype", "")[:200] or None, "line": self.getpos()[0]}, "microdata")
        if a.get("itemprop"):
            for p in a["itemprop"].split():
                if p not in self.md_props:
                    self._add(self.md_props, p[:100], "props")
        if a.get("typeof"):
            self._add(self.rdfa_items, {"typeof": a["typeof"][:200], "vocab": a.get("vocab") or None,
                                        "line": self.getpos()[0]}, "rdfa")
        if a.get("property") and tag != "meta":   # <meta property="og:…"> is Open Graph, not RDFa content
            for p in a["property"].split():
                if p not in self.rdfa_props:
                    self._add(self.rdfa_props, p[:100], "props")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag == "svg":
            self.svg = max(0, self.svg - 1)

    def handle_endtag(self, tag):
        if tag == "svg":
            self.svg = max(0, self.svg - 1)
        elif tag == "title" and self.title_parts is not None:
            self.title_text = _clean("".join(self.title_parts), TEXT["title"])
            self.title_parts = None
        elif tag in HEADINGS and self.h_open is not None:
            self._close_heading()
        elif tag == "script" and self.script_ld is not None:
            self.jsonld_raw.append("".join(self.script_ld))
            self.script_ld = None
        elif tag == "head":
            self.in_head_zone = False

    def handle_data(self, data):
        if self.title_parts is not None:
            self.title_parts.append(data)
        if self.h_open is not None:
            self.h_parts.append(data)
        if self.script_ld is not None:
            self.script_ld.append(data)

    def _close_heading(self):
        h = self.h_open
        if h is None:
            return
        text = _clean("".join(self.h_parts), TEXT["heading"])
        alt = _clean(" ".join(self.h_alt), TEXT["heading"])
        self._add(self.headings, {"level": h["level"], "text": text or alt, "empty": not text and not alt,
                                  "from_alt": bool(not text and alt), "pos": len(self.headings) + 1, "line": h["line"]},
                  "headings")
        self.h_open = None

    def close(self):
        super().close()
        self._close_heading()
        if self.title_parts is not None:           # <title> never closed
            self.title_text = _clean("".join(self.title_parts), TEXT["title"])


def extract(html: str, page_url: str, fed: Optional["_Parser"] = None,
            error: Optional[BaseException] = None) -> Dict[str, Any]:
    """The SEO elements of one page (see the module docstring for the shape).

    fed (PERF-1D): a parser from parser() that a shared tokenization of this page has already fed (qcv5 html_tee),
    page events and close-time events; the result is the same as tokenizing the page here. error: what stopped that
    parser during the shared tokenization; it is raised here, where tokenizing here would have raised it."""
    if fed is None:
        p = _Parser(page_url)
        p.feed(html[:LIMIT_BYTES])
        p.close()
        return _elements(p, html)
    if error is not None:
        raise error
    fed.close()                                        # its own tokenizer has nothing left; runs the post-processing
    return _elements(fed, html)


def parser(page_url: str) -> "_Parser":
    """A fresh SEO-elements parser, for a caller that tokenizes the page itself (PERF-1D, qcv5 html_tee). It must be
    fed the page's events and its close-time events, then extract(html, page_url, fed=it) gives the page's elements."""
    return _Parser(page_url)


def _elements(p: "_Parser", html: str) -> Dict[str, Any]:
    cut = len(html) > LIMIT_BYTES
    jsonld: List[Dict[str, Any]] = []
    invalid = 0
    for raw in p.jsonld_raw:
        try:
            _jsonld_nodes(json.loads(raw), jsonld, p.truncated)
        except ValueError:
            invalid += 1
    first_desc = p.desc[0] if p.desc else None
    out = {
        "v": VERSION,
        "title": {"present": p.title_count > 0, "count": p.title_count,
                  "empty": p.title_count > 0 and not p.title_text, "text": p.title_text or ""},
        "description": {"present": bool(p.desc), "count": len(p.desc), "empty": bool(p.desc) and not (first_desc or "").strip(),
                        "text": _clean(first_desc or "", TEXT["description"])},
        "robots_meta": p.robots,
        "canonicals": p.canonicals,
        "headings": p.headings,
        "hreflang": p.hreflang,
        "html_lang": p.html_lang or None,
        "alternates": p.alternates,
        "structured": {"jsonld": jsonld, "jsonld_blocks": len(p.jsonld_raw), "jsonld_invalid": invalid,
                       "microdata": p.md_items, "microdata_props": p.md_props,
                       "rdfa": p.rdfa_items, "rdfa_props": p.rdfa_props},
        "images_alt": p.alt,
        "meta": {"keywords": p.keywords, "viewport": p.viewport, "og": p.og, "twitter": p.twitter,
                 "other": p.meta_other, "tag_manager_ids": _tag_ids(html, p.truncated),
                 "scripts": p.scripts, "scripts_external": p.scripts_external},
        "truncated": sorted(p.truncated | ({"html"} if cut else set())),
    }
    return out


def _tag_ids(html: str, truncated: set) -> List[str]:
    """Tag manager container IDs named on the page (public IDs, e.g. in the loader script or its noscript frame)."""
    out: List[str] = []
    for m in _TAG_ID.finditer((html or "")[:LIMIT_BYTES]):
        if m.group(0) not in out:
            if len(out) >= CAPS["tag_ids"]:
                truncated.add("tag_ids")
                break
            out.append(m.group(0))
    return out


def summary_counts(el: Dict[str, Any]) -> Dict[str, int]:
    """Counts per heading level (H1-H6) and empties, for the cards."""
    hs = el.get("headings") or []
    out = {f"h{n}": sum(1 for h in hs if h["level"] == n) for n in range(1, 7)}
    out["empty"] = sum(1 for h in hs if h["empty"])
    return out
