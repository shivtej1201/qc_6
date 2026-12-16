"""Site-wide checks a desktop SEO spider makes after the crawl, from what each page's parse already kept:

* hreflang targets: an alternate that is broken, redirects, is noindex or has its canonical somewhere else, and
  relative hreflang addresses (the V5 engine already reports invalid codes, no self-reference, no x-default,
  conflicts and missing return links);
* mobile usability (from the HTML): a viewport that doesn't follow the screen width, or blocks zoom (the V5 engine
  already reports a missing viewport; exact duplicate content is V5's DUPLICATE_CONTENT);
* segments: your own named groups of URLs (e.g. "Blog" = /blog/), stored on each page so Pages and Problems filter
  by them;
* an XML sitemap generated from the crawl: the pages that answered 200, are indexable and canonical to themselves.

Nothing here fetches anything.
"""
from __future__ import annotations

import html as htmllib
import re
import urllib.parse
from typing import Any, Dict, Iterable, List, Optional, Tuple

_LINK = re.compile(r"<link\b[^>]*>", re.I)
_META = re.compile(r"<meta\b[^>]*>", re.I)
_ATTR = re.compile(r"""([\w:-]+)\s*=\s*("([^"]*)"|'([^']*)'|([^\s>]+))""", re.S)
_HEAD_END = re.compile(r"</head\s*>|<body\b", re.I)
MAX_SEGMENTS = 30


def _attrs(tag: str) -> Dict[str, str]:
    return {m.group(1).lower(): htmllib.unescape(m.group(3) if m.group(3) is not None else m.group(4) if m.group(4) is not None
                                                 else m.group(5)) for m in _ATTR.finditer(tag)}


def norm(url: str) -> str:
    p = urllib.parse.urlsplit((url or "").strip())
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path or "/", p.query, ""))


# ------------------------------------------------------------------ per page (inside the crawl's parse)
def page_signals(html: str, page_url: str, limit: int = 3_000_000) -> Tuple[Dict[str, Any], List[Tuple[str, str, str, List[str]]]]:
    """(signals kept for the site-wide pass, page problems as (rule, subject, value, examples))."""
    raw = (html or "")[:limit]
    m = _HEAD_END.search(raw)
    head = raw[:m.start()] if m else raw[:200_000]
    sig: Dict[str, Any] = {}
    out: List[Tuple[str, str, str, List[str]]] = []
    add = lambda rule, value, ex=None: out.append((rule, "", value[:300], (ex or [])[:10]))  # noqa: E731

    # hreflang (in <head>)
    hl: List[List[str]] = []
    relative = []
    for t in _LINK.finditer(head):
        a = _attrs(t.group(0))
        if "alternate" not in (a.get("rel") or "").lower().split() or not a.get("hreflang"):
            continue
        code, href = a["hreflang"].strip(), (a.get("href") or "").strip()
        if not href:
            continue
        if not urllib.parse.urlsplit(href).scheme:
            relative.append(href[:150])
        hl.append([code.lower(), urllib.parse.urljoin(page_url, href)])
    if hl:
        sig["hreflang"] = hl[:200]
        if relative:
            add("HREFLANG_RELATIVE", f"{len(relative)} hreflang address(es) are relative, e.g. {relative[0]}", relative)

    # viewport (mobile usability from the HTML)
    vp = None
    for t in _META.finditer(head):
        a = _attrs(t.group(0))
        if (a.get("name") or "").lower() == "viewport":
            vp = " ".join((a.get("content") or "").lower().split())
            break
    if vp is not None:
        kv = dict((k.strip(), v.strip()) for k, _, v in (p.partition("=") for p in re.split(r"[,;]", vp)) if k.strip())
        if kv.get("width") not in ("device-width",) and "initial-scale" not in kv:
            add("VIEWPORT_NOT_RESPONSIVE", f"Viewport doesn't follow the screen width: '{vp[:120]}'")
        try:
            max_scale = float(kv.get("maximum-scale", "10"))
        except ValueError:
            max_scale = 10
        if kv.get("user-scalable") in ("no", "0") or max_scale < 2:
            add("VIEWPORT_BLOCKS_ZOOM", f"Visitors can't zoom: '{vp[:120]}'")

    return sig, out


# ------------------------------------------------------------------ after the crawl
def analyse(pages: List[Dict[str, Any]], signals: Dict[str, Dict[str, Any]],
            link_status: Optional[Dict[str, Tuple[Optional[int], str]]] = None) -> Dict[str, Any]:
    """pages: url, final_url, http_status, canonical_url, noindex. signals: url -> page_signals()[0].
    Returns {"problems": [(url, rule, subject, fields)], "hreflang_pages": n}."""
    link_status = link_status or {}
    by_url: Dict[str, Dict[str, Any]] = {}
    for p in pages:
        by_url[norm(p["url"])] = p
        if p.get("final_url"):
            by_url.setdefault(norm(p["final_url"]), p)
    problems: List[Tuple[str, str, str, Dict[str, Any]]] = []

    # hreflang across pages
    hreflang_pages = 0
    for url, s in signals.items():
        hl = s.get("hreflang")
        if not hl:
            continue
        hreflang_pages += 1
        me = norm(url)
        broken, redirect, noindex, noncanon = [], [], [], []
        for code, href in hl:
            t = norm(href)
            if t == me:
                continue
            tp = by_url.get(t)
            if tp is not None:
                st = tp.get("http_status")
                if st is not None and st >= 400:
                    broken.append(f"{code}: {href}")
                elif (st is not None and 300 <= st < 400) or (tp.get("final_url") and norm(tp["final_url"]) != t):
                    redirect.append(f"{code}: {href}")
                elif tp.get("noindex"):
                    noindex.append(f"{code}: {href}")
                elif tp.get("canonical_url") and norm(tp["canonical_url"]) != t:
                    noncanon.append(f"{code}: {href}")
            else:
                st = (link_status.get(href) or (None, ""))[0]
                if st is not None and st >= 400:
                    broken.append(f"{code}: {href}")
                elif st is not None and 300 <= st < 400:
                    redirect.append(f"{code}: {href}")
        for rule, xs in (("HREFLANG_TO_BROKEN", broken), ("HREFLANG_TO_REDIRECT", redirect),
                         ("HREFLANG_TO_NOINDEX", noindex), ("HREFLANG_TO_NON_CANONICAL", noncanon)):
            if xs:
                problems.append((url, rule, xs[0].split(": ", 1)[1], {"value": len(xs), "examples": xs[:10]}))

    return {"problems": problems, "hreflang_pages": hreflang_pages, "judged": hreflang_judged(pages, signals, link_status)}


HREFLANG_TARGET_RULES = ("HREFLANG_TO_BROKEN", "HREFLANG_TO_REDIRECT", "HREFLANG_TO_NOINDEX", "HREFLANG_TO_NON_CANONICAL")


def hreflang_judged(pages: List[Dict[str, Any]], signals: Dict[str, Dict[str, Any]],
                    link_status: Optional[Dict[str, Tuple[Optional[int], str]]] = None) -> Dict[str, set]:
    """rule -> pages (with signals) whose hreflang target rules analyse() could decide (Phase 3.1 acceptance audit):
    every target fetched by this check (NOINDEX / NON_CANONICAL need its HTML; a target known only by a 2xx link status
    decides BROKEN / REDIRECT alone). A target not fetched (robots-blocked, failed, never validated) says nothing.
    Pages without signals are not listed here: the caller adds the scanned pages that have no hreflang."""
    link_status = link_status or {}
    by_url: Dict[str, Dict[str, Any]] = {}
    for p in pages:
        by_url[norm(p["url"])] = p
        if p.get("final_url"):
            by_url.setdefault(norm(p["final_url"]), p)
    out: Dict[str, set] = {r: set() for r in HREFLANG_TARGET_RULES}
    for url, s in signals.items():
        ok = set(HREFLANG_TARGET_RULES)
        me = norm(url)
        for _, href in s.get("hreflang") or []:
            t = norm(href)
            if t == me:
                continue
            tp = by_url.get(t)
            if tp is not None:
                if tp.get("http_status") is None:
                    ok = set()
            else:
                st, final = link_status.get(href) or (None, "")
                if st is None:
                    ok = set()
                elif 200 <= st < 300 and not (final and final != href):
                    ok &= {"HREFLANG_TO_BROKEN", "HREFLANG_TO_REDIRECT"}
        for r in ok:
            out[r].add(url)
    return out


# ------------------------------------------------------------------ segments
class SegmentError(ValueError):
    pass


def validate_segments(rules: Any) -> List[Dict[str, str]]:
    """[{name, match: "contains"|"starts"|"regex", value}] (first match wins)."""
    if not isinstance(rules, list):
        raise SegmentError("Segments must be a list.")
    if len(rules) > MAX_SEGMENTS:
        raise SegmentError(f"Up to {MAX_SEGMENTS} segments.")
    out = []
    for r in rules:
        if not isinstance(r, dict):
            raise SegmentError("Each segment needs a name and a rule.")
        name = " ".join(str(r.get("name") or "").split())[:40]
        value = str(r.get("value") or "").strip()[:300]
        match = r.get("match") or "contains"
        if not name or not value:
            raise SegmentError("Each segment needs a name and what the address contains.")
        if match not in ("contains", "starts", "regex"):
            raise SegmentError("A segment matches when the address contains, starts with, or matches a regex.")
        if match == "regex":
            try:
                re.compile(value)
            except re.error as e:
                raise SegmentError(f"{name}: the regular expression doesn't work ({e}).")
        out.append({"name": name, "match": match, "value": value})
    if len({r["name"].lower() for r in out}) != len(out):
        raise SegmentError("Give each segment its own name.")
    return out


def segmenter(rules: Optional[List[Dict[str, str]]]):
    """url -> segment name (or None). Matches on the path + query, case-insensitive for contains / starts."""
    comp = []
    for r in rules or []:
        v = r["value"]
        if r["match"] == "regex":
            rx = re.compile(v, re.I)
            comp.append((r["name"], lambda s, rx=rx: bool(rx.search(s))))
        elif r["match"] == "starts":
            comp.append((r["name"], lambda s, v=v.lower(): s.lower().startswith(v) or urllib.parse.urlsplit(s).path.lower().startswith(v)))
        else:
            comp.append((r["name"], lambda s, v=v.lower(): v in s.lower()))

    def seg(url: str) -> Optional[str]:
        for name, f in comp:
            if f(url):
                return name
        return None
    return seg


# ------------------------------------------------------------------ XML sitemap
SITEMAP_MAX = 50_000


def sitemap_urls(pages: Iterable[Dict[str, Any]]) -> List[str]:
    """Pages that belong in a sitemap: answered 200 (no redirect), HTML, indexable, canonical to themselves."""
    out, seen = [], set()
    for p in pages:
        if p.get("http_status") != 200:
            continue
        u = p["url"]
        if p.get("final_url") and norm(p["final_url"]) != norm(u):
            continue
        if p.get("noindex"):
            continue
        c = p.get("canonical_url")
        if c and norm(urllib.parse.urljoin(u, c)) != norm(u):
            continue
        ct = (p.get("content_type") or "text/html").lower()
        if "html" not in ct:
            continue
        if u not in seen:
            seen.add(u)
            out.append(u)
    return sorted(out)


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;").replace("'", "&apos;")


def sitemap_xml(urls: List[str], lastmod: Optional[str] = None, images: Optional[Dict[str, List[str]]] = None) -> str:
    ns = ' xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
    if images:
        ns += ' xmlns:image="http://www.google.com/schemas/sitemap-image/1.1"'
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', f"<urlset{ns}>"]
    for u in urls:
        lines.append(f"  <url><loc>{_esc(u)}</loc>" + (f"<lastmod>{lastmod}</lastmod>" if lastmod else ""))
        for im in (images or {}).get(u, [])[:1000]:
            lines.append(f"    <image:image><image:loc>{_esc(im)}</image:loc></image:image>")
        lines[-1] += "</url>" if not (images or {}).get(u) else ""
        if (images or {}).get(u):
            lines.append("  </url>")
    lines.append("</urlset>")
    return "\n".join(lines) + "\n"


def sitemap_index(locs: List[str], lastmod: Optional[str] = None) -> str:
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc in locs:
        lines.append(f"  <sitemap><loc>{_esc(loc)}</loc>" + (f"<lastmod>{lastmod}</lastmod>" if lastmod else "") + "</sitemap>")
    lines.append("</sitemapindex>")
    return "\n".join(lines) + "\n"
