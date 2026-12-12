"""HTML inspector: everything QC can read from one page's HTML, as 11 tabs.

  overview         status, final URL, redirects, answer time, size, key response headers, and every problem found
  head             title, meta description, charset, viewport, lang, base, every <meta>, head order problems
  indexing         meta robots / googlebot, X-Robots-Tag, canonical, hreflang, rel prev / next, robots.txt verdict
  headings         h1..h6 outline with skipped levels
  links            every <a href>: resolved URL, text, rel, internal / external, nofollow, status from the last check
  images           every <img> / <picture> source: alt, width / height, srcset, loading, size / status from the last check
  scripts          external and inline scripts: async / defer / module, third-party, render-blocking in <head>
  styles           stylesheets (render-blocking or not), inline <style>, resource hints (preload, preconnect...)
  structured_data  JSON-LD blocks (parsed, with errors), microdata types, schema problems (qc6.schema_check)
  social           Open Graph and Twitter / X card tags, with the ones a share preview needs
  raw              response headers and the HTML itself (as text; nothing in it runs)

The HTML is the copy saved by the check (QC6_KEEP_HTML) or one fetch made on request by `fetch()` (site hosts only,
QC's honest User-Agent, private addresses refused, redirects re-checked hop by hop).
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple

from qc6 import page_checks, schema_check

MAX_HTML = 8 * 1024 * 1024
RAW_LIMIT = 2 * 1024 * 1024
MAX_ROWS = 3000
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
HEAD_KEYS = ("canonical", "robots", "description", "viewport", "charset")
OG_NEEDED = ("og:title", "og:type", "og:image", "og:url")
TW_NEEDED = ("twitter:card",)


class _Walk(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: List[str] = []
        self.in_head = False
        self.head_closed = False
        self.title_parts: List[str] = []
        self.titles: List[str] = []
        self.metas: List[Dict[str, Any]] = []
        self.links: List[Dict[str, Any]] = []          # <link>
        self.anchors: List[Dict[str, Any]] = []
        self.images: List[Dict[str, Any]] = []
        self.scripts: List[Dict[str, Any]] = []
        self.styles: List[Dict[str, Any]] = []
        self.headings: List[Dict[str, Any]] = []
        self.html_attrs: Dict[str, str] = {}
        self.base = ""
        self.microdata: List[str] = []
        self._a: Optional[Dict[str, Any]] = None
        self._h: Optional[Dict[str, Any]] = None
        self._script: Optional[Dict[str, Any]] = None
        self._style: Optional[Dict[str, Any]] = None
        self._in_title = False
        self._picture = 0
        self._picture_sources = 0
        self.text_words = 0
        self._skip = 0                                   # inside script/style/noscript/template

    # ---- helpers
    def _where(self) -> str:
        return "head" if self.in_head and not self.head_closed else "body"

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v if v is not None else "") for k, v in attrs}
        if tag == "html":
            self.html_attrs = a
        elif tag == "head":
            self.in_head = True
        elif tag == "body":
            self.in_head, self.head_closed = False, True
        if tag not in _VOID:
            self.stack.append(tag)
        line = self.getpos()[0]
        if "itemtype" in a:
            self.microdata.append(a["itemtype"].rsplit("/", 1)[-1])
        if tag == "title":
            self._in_title = True
            self.title_parts = []
        elif tag == "meta":
            self.metas.append({"name": a.get("name") or a.get("property") or a.get("http-equiv") or ("charset" if "charset" in a else a.get("itemprop", "")),
                               "kind": "property" if "property" in a else "http-equiv" if "http-equiv" in a else
                               "charset" if "charset" in a else "itemprop" if "itemprop" in a else "name",
                               "content": a.get("content", a.get("charset", "")), "where": self._where(), "line": line})
        elif tag == "base" and a.get("href") and not self.base:
            self.base = a["href"]
        elif tag == "link":
            self.links.append({"rel": " ".join(a.get("rel", "").lower().split()), "href": a.get("href", ""),
                               "hreflang": a.get("hreflang", ""), "media": a.get("media", ""), "as": a.get("as", ""),
                               "type": a.get("type", ""), "where": self._where(), "line": line})
        elif tag == "a":
            self._a = {"href": a.get("href"), "rel": " ".join(a.get("rel", "").lower().split()), "target": a.get("target", ""),
                       "title": a.get("title", ""), "text": [], "img_alt": "", "line": line}
        elif tag == "img" or (tag == "source" and self._picture):
            if tag == "source":
                self._picture_sources += 1
            self.images.append({"tag": tag, "src": a.get("src") or a.get("data-src") or a.get("data-lazy-src") or "",
                                "srcset": a.get("srcset") or a.get("data-srcset") or "", "sizes": a.get("sizes", ""),
                                "alt": a.get("alt"), "width": a.get("width", ""), "height": a.get("height", ""),
                                "loading": a.get("loading", ""), "fetchpriority": a.get("fetchpriority", ""),
                                "decoding": a.get("decoding", ""), "in_picture": bool(self._picture),
                                "type": a.get("type", ""), "media": a.get("media", ""), "line": line})
            if tag == "img" and self._a is not None:
                self._a["img_alt"] = a.get("alt") or ""
        elif tag == "picture":
            self._picture += 1
        elif tag == "script":
            self._skip += 1
            self._script = {"src": a.get("src", ""), "type": a.get("type", ""), "async": "async" in a, "defer": "defer" in a,
                            "module": a.get("type", "") == "module", "nomodule": "nomodule" in a, "id": a.get("id", ""),
                            "where": self._where(), "bytes": 0, "line": line, "_buf": []}
        elif tag == "style":
            self._skip += 1
            self._style = {"media": a.get("media", ""), "where": self._where(), "bytes": 0, "line": line}
        elif tag in ("noscript", "template"):
            self._skip += 1
        elif re.fullmatch(r"h[1-6]", tag):
            self._h = {"level": int(tag[1]), "text": [], "line": line}

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in self.stack:
            while self.stack and self.stack.pop() != tag:
                pass
        if tag == "head":
            self.in_head, self.head_closed = False, True
        elif tag == "title" and self._in_title:
            self._in_title = False
            self.titles.append(" ".join("".join(self.title_parts).split()))
        elif tag == "a" and self._a is not None:
            self._a["text"] = " ".join(" ".join(self._a["text"]).split())[:300]
            self.anchors.append(self._a)
            self._a = None
        elif tag == "picture" and self._picture:
            self._picture -= 1
        elif tag == "script" and self._script is not None:
            s = self._script
            body = "".join(s.pop("_buf"))
            s["bytes"] = len(body.encode("utf-8", "replace"))
            if s["type"] == "application/ld+json":
                s["jsonld"] = body
            self.scripts.append(s)
            self._script = None
            self._skip = max(0, self._skip - 1)
        elif tag == "style" and self._style is not None:
            self.styles.append(self._style)
            self._style = None
            self._skip = max(0, self._skip - 1)
        elif tag in ("noscript", "template"):
            self._skip = max(0, self._skip - 1)
        elif self._h is not None and tag == f"h{self._h['level']}":
            self._h["text"] = " ".join(" ".join(self._h["text"]).split())[:300]
            self.headings.append(self._h)
            self._h = None

    def handle_data(self, data):
        if self._script is not None:
            self._script["_buf"].append(data)
            return
        if self._style is not None:
            self._style["bytes"] += len(data.encode("utf-8", "replace"))
            return
        if self._in_title:
            self.title_parts.append(data)
            return
        if self._skip:
            return
        if self._a is not None:
            self._a["text"].append(data)
        if self._h is not None:
            self._h["text"].append(data)
        if not self.in_head or self.head_closed:
            self.text_words += len(data.split())


def _host(u: str) -> str:
    return (urllib.parse.urlsplit(u).hostname or "").lower()


def _same_site(h: str, primary: str) -> bool:
    h, p = h.lower().removeprefix("www."), primary.lower().removeprefix("www.")
    return bool(h) and (h == p or h.endswith("." + p))


def _abs(base: str, href: Optional[str]) -> str:
    if href is None:
        return ""
    href = href.strip()
    if not href or href.startswith("#"):
        return href
    try:
        return urllib.parse.urljoin(base, href).split("#", 1)[0] if not re.match(r"(?i)(javascript|mailto|tel|data):", href) else href
    except ValueError:
        return href


def _problem(out: List[Dict[str, str]], tab: str, sev: str, text: str) -> None:
    out.append({"tab": tab, "severity": sev, "text": text})


def analyse(html: str, url: str, *, status: Optional[int] = None, final_url: Optional[str] = None,
            headers: Optional[Dict[str, str]] = None, redirects: Optional[List[Dict[str, Any]]] = None,
            ms: Optional[float] = None, primary_host: str = "", robots_text: Optional[str] = None,
            crawl: Optional[Dict[str, Dict[str, Any]]] = None, source: str = "") -> Dict[str, Any]:
    """The 11 tabs for one page. crawl: {"links": url -> {status, remark}, "images": url -> {status, bytes}}."""
    html = (html or "")[:MAX_HTML]
    final = final_url or url
    hdr = {k.lower(): v for k, v in (headers or {}).items()}
    primary = primary_host or _host(final)
    w = _Walk()
    try:
        w.feed(html)
        w.close()
    except Exception:                                    # broken markup: keep what was read
        pass
    base = urllib.parse.urljoin(final, w.base) if w.base else final
    crawl = crawl or {}
    probs: List[Dict[str, str]] = []

    # ---------------- head
    title = w.titles[0] if w.titles else ""
    meta_by: Dict[str, List[Dict[str, Any]]] = {}
    for m in w.metas:
        meta_by.setdefault((m["name"] or "").lower(), []).append(m)
    desc = (meta_by.get("description") or [{}])[0].get("content", "")
    charset = bool(meta_by.get("charset")) or any("charset" in (m.get("content") or "").lower() for m in meta_by.get("content-type", []))
    viewport = (meta_by.get("viewport") or [{}])[0].get("content", "")
    lang = w.html_attrs.get("lang", "")
    if not title:
        _problem(probs, "head", "high", "No <title>.")
    elif len(w.titles) > 1:
        _problem(probs, "head", "medium", f"{len(w.titles)} <title> elements; search engines use one.")
    if title and not (10 <= len(title) <= 65):
        _problem(probs, "head", "low", f"Title is {len(title)} characters (aim for about 30-60).")
    if not desc:
        _problem(probs, "head", "medium", "No meta description.")
    elif not (50 <= len(desc) <= 165):
        _problem(probs, "head", "low", f"Meta description is {len(desc)} characters (aim for about 70-155).")
    if len(meta_by.get("description", [])) > 1:
        _problem(probs, "head", "medium", "More than one meta description.")
    if not charset and "charset" not in hdr.get("content-type", "").lower():
        _problem(probs, "head", "low", "No character set declared (meta charset or Content-Type header).")
    if not viewport:
        _problem(probs, "head", "medium", "No viewport meta: phones show the desktop layout.")
    elif "user-scalable=no" in viewport.replace(" ", "").lower() or re.search(r"maximum-scale\s*=\s*1(\.0)?\b", viewport):
        _problem(probs, "head", "low", "Viewport stops zooming (user-scalable=no / maximum-scale=1): an accessibility problem.")
    if not lang:
        _problem(probs, "head", "low", "No lang on <html>.")
    misplaced = [m for m in w.metas if m["where"] == "body" and (m["name"] or "").lower() in HEAD_KEYS] + \
                [l for l in w.links if l["where"] == "body" and l["rel"] == "canonical"]
    for m in misplaced:
        _problem(probs, "head", "high", f"{(m.get('name') or m.get('rel'))} is in <body> (line {m['line']}): search engines ignore it there.")
    head = {"title": title, "title_length": len(title), "titles": w.titles, "description": desc, "description_length": len(desc),
            "charset": charset, "viewport": viewport, "lang": lang, "dir": w.html_attrs.get("dir", ""), "base": w.base,
            "metas": w.metas[:500], "misplaced": len(misplaced)}
    from qc6.seo_checks import snippet
    head["snippet"] = snippet(title, desc)

    # ---------------- indexing
    robots_meta = [m["content"] for m in w.metas if (m["name"] or "").lower() in ("robots", "googlebot", "bingbot")]
    directives = {d.strip().lower() for c in robots_meta + [hdr.get("x-robots-tag", "")] for d in re.split(r"[,\s]+", c or "") if d.strip()}
    noindex = bool(directives & {"noindex", "none"})
    canon = [l for l in w.links if "canonical" in l["rel"].split()]
    canon_url = _abs(base, canon[0]["href"]) if canon else ""
    hreflang = [{"lang": l["hreflang"], "href": _abs(base, l["href"])} for l in w.links if "alternate" in l["rel"].split() and l["hreflang"]]
    nxt = next((_abs(base, l["href"]) for l in w.links if "next" in l["rel"].split()), "")
    prv = next((_abs(base, l["href"]) for l in w.links if l["rel"] in ("prev", "previous")), "")
    robots_verdict = None
    if robots_text is not None:
        from qcv5.crawler.robots_rules import Robots
        rb = Robots(robots_text)
        ok, rule = rb.check(final, "Googlebot")
        robots_verdict = {"allowed": ok, "rule": rule}
        if not ok:
            _problem(probs, "indexing", "critical", f"robots.txt blocks this page for Googlebot ({rule}).")
    if noindex:
        _problem(probs, "indexing", "high", "The page is noindex" + (" (X-Robots-Tag header)" if "noindex" in hdr.get("x-robots-tag", "").lower() else "") + ".")
    if len(canon) > 1:
        _problem(probs, "indexing", "high", f"{len(canon)} canonical tags; search engines may ignore all of them.")
    if not canon:
        _problem(probs, "indexing", "medium", "No canonical tag.")
    elif page_checks._norm(canon_url) != page_checks._norm(final):
        _problem(probs, "indexing", "medium", f"Canonical points elsewhere: {canon_url}")
    if noindex and canon_url and page_checks._norm(canon_url) != page_checks._norm(final):
        _problem(probs, "indexing", "medium", "noindex together with a canonical to another page sends mixed signals.")
    if hreflang:
        langs = [h["lang"].lower() for h in hreflang]
        if "x-default" not in langs:
            _problem(probs, "indexing", "low", "hreflang set has no x-default.")
        if not any(page_checks._norm(h["href"]) == page_checks._norm(final) for h in hreflang):
            _problem(probs, "indexing", "medium", "hreflang set doesn't include this page itself.")
        bad = [h["lang"] for h in hreflang if not re.fullmatch(r"(?i)x-default|[a-z]{2,3}(-[a-z]{4})?(-([a-z]{2}|\d{3}))?", h["lang"])]
        if bad:
            _problem(probs, "indexing", "medium", f"Invalid hreflang codes: {', '.join(bad[:5])}")
        if len(set(langs)) != len(langs):
            _problem(probs, "indexing", "low", "The same hreflang code appears more than once.")
    from qc6 import indexability as IX                # the same evaluation the crawl stores per page
    first = (redirects or [{}])[0].get("status") if redirects else None
    ixr = IX.evaluate(crawl_state="COMPLETED" if status is not None else "FAILED", http_status=status,
                      initial_http_status=first if isinstance(first, int) else None, redirect_count=len(redirects or []),
                      url=url, final_url=final, content_type=hdr.get("content-type", ""), parsed=bool(html),
                      robots_status="DISALLOWED" if robots_verdict and not robots_verdict["allowed"] else "ALLOWED",
                      robots_rule=(robots_verdict or {}).get("rule") or "", meta_robots=" , ".join(robots_meta),
                      x_robots_tag=hdr.get("x-robots-tag", ""), canonical=canon[0]["href"] if canon else "",
                      canonicals=[c_["href"] for c_ in canon], redirect_chain=redirects or [])
    indexing = {"indexable": ixr.indexable is True, "indexability": ixr.as_dict(),
                "noindex": noindex, "directives": sorted(directives), "meta_robots": robots_meta,
                "x_robots_tag": hdr.get("x-robots-tag", ""), "canonical": canon_url, "canonicals": len(canon),
                "canonical_self": bool(canon_url) and page_checks._norm(canon_url) == page_checks._norm(final),
                "hreflang": hreflang[:500], "next": nxt, "prev": prv, "page_number": page_checks.page_number(final),
                "robots_txt": robots_verdict}

    # ---------------- headings
    hs = [{"level": h["level"], "text": h["text"], "line": h["line"]} for h in w.headings][:MAX_ROWS]
    prev_level = 0
    for h in hs:
        h["skip"] = prev_level and h["level"] > prev_level + 1
        prev_level = h["level"]
    h1 = [h for h in hs if h["level"] == 1]
    if not h1:
        _problem(probs, "headings", "high", "No <h1>.")
    elif len(h1) > 1:
        _problem(probs, "headings", "low", f"{len(h1)} <h1> elements.")
    if any(h["level"] == 1 and not h["text"] for h in hs):
        _problem(probs, "headings", "medium", "An <h1> is empty.")
    skips = sum(1 for h in hs if h["skip"])
    if skips:
        _problem(probs, "headings", "low", f"{skips} heading level skip(s) (e.g. h2 straight to h4).")

    # ---------------- links
    links: List[Dict[str, Any]] = []
    link_status = crawl.get("links") or {}
    link_norm = {page_checks._norm(k): v for k, v in link_status.items() if k.startswith(("http://", "https://"))}
    for a in w.anchors[:MAX_ROWS]:
        href = a["href"]
        u = _abs(base, href)
        kind = "empty" if not (href or "").strip() else "fragment" if u.startswith("#") else \
            "javascript" if u.lower().startswith("javascript:") else "mailto" if u.lower().startswith(("mailto:", "tel:")) else \
            "internal" if _same_site(_host(u), primary) else "external"
        rel = set(a["rel"].split())
        st = link_status.get(u) or (link_norm.get(page_checks._norm(u)) if u.startswith(("http://", "https://")) else None) or {}
        links.append({"url": u, "href": href or "", "text": a["text"] or (f"[image: {a['img_alt']}]" if a["img_alt"] else ""),
                      "kind": kind, "rel": a["rel"], "nofollow": "nofollow" in rel or "ugc" in rel or "sponsored" in rel,
                      "new_tab": a["target"] == "_blank", "unsafe_new_tab": a["target"] == "_blank" and not rel & {"noopener", "noreferrer"},
                      "status": st.get("status"), "remark": st.get("remark", ""), "line": a["line"]})
    no_text = sum(1 for l in links if l["kind"] in ("internal", "external") and not l["text"])
    if no_text:
        _problem(probs, "links", "medium", f"{no_text} link(s) with no text (screen readers and search engines get nothing).")
    if any(l["kind"] == "empty" for l in links):
        _problem(probs, "links", "low", f"{sum(1 for l in links if l['kind'] == 'empty')} link(s) with an empty href.")
    if any(l["kind"] == "javascript" for l in links):
        _problem(probs, "links", "low", f"{sum(1 for l in links if l['kind'] == 'javascript')} javascript: link(s) crawlers can't follow.")
    broken = [l for l in links if l["status"] and l["status"] >= 400]
    if broken:
        _problem(probs, "links", "high", f"{len(broken)} link(s) answered 4xx / 5xx in the last check, e.g. {broken[0]['url']}")
    int_nf = sum(1 for l in links if l["kind"] == "internal" and l["nofollow"])
    if int_nf:
        _problem(probs, "links", "low", f"{int_nf} internal link(s) are nofollow.")
    if len(links) >= MAX_ROWS:
        _problem(probs, "links", "low", f"Over {MAX_ROWS:,} links; only the first {MAX_ROWS:,} are listed.")

    # ---------------- images
    imgs: List[Dict[str, Any]] = []
    img_info = crawl.get("images") or {}
    img_norm = {page_checks._norm(k): v for k, v in img_info.items() if k.startswith(("http://", "https://"))}
    for i in w.images[:MAX_ROWS]:
        u = _abs(base, i["src"]) if i["src"] else ""
        info = img_info.get(u) or (img_norm.get(page_checks._norm(u)) if u.startswith(("http://", "https://")) else None) or {}
        imgs.append({**{k: i[k] for k in ("tag", "srcset", "sizes", "alt", "width", "height", "loading", "fetchpriority",
                                          "decoding", "in_picture", "type", "media", "line")},
                     "url": u, "alt_missing": i["tag"] == "img" and i["alt"] is None,
                     "status": info.get("status"), "bytes": info.get("bytes")})
    content = [x for x in imgs if x["tag"] == "img" and x["url"] and not x["url"].lower().startswith("data:")]
    if any(x["alt_missing"] for x in content):
        _problem(probs, "images", "medium", f"{sum(1 for x in content if x['alt_missing'])} image(s) without an alt attribute.")
    pc = page_checks.scan(html, final)
    if pc["no_dims"]:
        _problem(probs, "images", "medium", f"{len(pc['no_dims'])} image(s) without width and height (layout shift).")
    big = [u for u, wd in pc["not_responsive"]
           if ((img_info.get(u) or img_norm.get(page_checks._norm(u)) or {}).get("bytes") or 0) > page_checks.LARGE_BYTES
           or (wd or 0) >= page_checks.LARGE_WIDTH]
    if big:
        _problem(probs, "images", "low", f"{len(big)} large image(s) without srcset.")
    if content and content[0]["loading"] == "lazy":
        _problem(probs, "images", "low", "The first image is loading=lazy: if it's the main image, it appears later than it should (LCP).")
    if any((x["status"] or 0) >= 400 for x in imgs):
        _problem(probs, "images", "high", f"{sum(1 for x in imgs if (x['status'] or 0) >= 400)} image(s) answered 4xx / 5xx in the last check.")

    # ---------------- scripts
    scripts = []
    for s in w.scripts[:MAX_ROWS]:
        u = _abs(base, s["src"]) if s["src"] else ""
        blocking = s["where"] == "head" and bool(u) and not (s["async"] or s["defer"] or s["module"]) and \
            s["type"] in ("", "text/javascript", "application/javascript")
        scripts.append({"url": u, "inline": not u, "type": s["type"] or ("module" if s["module"] else ""), "async": s["async"],
                        "defer": s["defer"], "module": s["module"], "where": s["where"], "bytes": s["bytes"],
                        "third_party": bool(u) and not _same_site(_host(u), primary), "host": _host(u) if u else "",
                        "render_blocking": blocking, "line": s["line"]})
    nb = sum(1 for s in scripts if s["render_blocking"])
    if nb:
        _problem(probs, "scripts", "medium", f"{nb} render-blocking script(s) in <head> (no async / defer).")
    inline_kb = sum(s["bytes"] for s in scripts if s["inline"] and s["type"] != "application/ld+json") // 1024
    if inline_kb > 100:
        _problem(probs, "scripts", "low", f"{inline_kb} KB of inline JavaScript in the HTML.")
    tp_hosts = sorted({s["host"] for s in scripts if s["third_party"]})

    # ---------------- styles
    sheets, hints = [], []
    for l in w.links:
        rels = set(l["rel"].split())
        if "stylesheet" in rels:
            u = _abs(base, l["href"])
            media = (l["media"] or "all").lower()
            sheets.append({"url": u, "media": l["media"], "where": l["where"], "third_party": not _same_site(_host(u), primary),
                           "render_blocking": l["where"] == "head" and media in ("all", "screen", "") and "alternate" not in rels,
                           "line": l["line"]})
        if rels & {"preload", "preconnect", "dns-prefetch", "prefetch", "modulepreload", "prerender"}:
            hints.append({"rel": l["rel"], "url": _abs(base, l["href"]), "as": l["as"], "line": l["line"]})
    inline_styles = [{"media": s["media"], "where": s["where"], "bytes": s["bytes"], "line": s["line"]} for s in w.styles[:MAX_ROWS]]
    if sum(1 for s in sheets if s["render_blocking"]) > 5:
        _problem(probs, "styles", "low", f"{sum(1 for s in sheets if s['render_blocking'])} render-blocking stylesheets; combine or inline the critical CSS.")
    if any(h for h in hints if "preload" in h["rel"].split() and not h["as"]):
        _problem(probs, "styles", "low", "A preload hint has no 'as' (the browser may fetch it twice).")

    # ---------------- structured data
    blocks = []
    for s in w.scripts:
        if s["type"] != "application/ld+json":
            continue
        raw = (s.get("jsonld") or "").strip()
        try:
            obj = json.loads(raw)
            nodes: List[Dict[str, Any]] = []
            schema_check._walk(obj, nodes)
            blocks.append({"ok": True, "types": sorted({t for n in nodes for t in schema_check._types(n)}),
                           "json": json.dumps(obj, indent=2, ensure_ascii=False)[:200_000], "line": s["line"]})
        except ValueError as e:
            blocks.append({"ok": False, "error": str(e), "json": raw[:20_000], "line": s["line"]})
    sch = schema_check.check(html, final)
    for p in sch["problems"]:
        sev = "low" if p["kind"] == "recommended" else "medium"
        _problem(probs, "structured_data", sev, f"{p['type']}.{p['field']}: {p['kind']}" + (f" ({p['detail']})" if p["detail"] else ""))
    if not blocks and not w.microdata:
        _problem(probs, "structured_data", "low", "No structured data on this page.")
    structured = {"blocks": blocks, "types": sch["types"], "microdata": sorted(set(w.microdata)),
                  "problems": sch["problems"], "emi": sch["emi"], "product": sch["product"], "price": sch["price"],
                  "currency": sch["currency"]}

    # ---------------- social
    og = {m["name"]: m["content"] for m in w.metas if (m["name"] or "").lower().startswith("og:")}
    tw = {m["name"]: m["content"] for m in w.metas if (m["name"] or "").lower().startswith("twitter:")}
    og_missing = [k for k in OG_NEEDED if not og.get(k)]
    tw_missing = [k for k in TW_NEEDED if not tw.get(k)]
    if og_missing:
        _problem(probs, "social", "low", "Open Graph missing: " + ", ".join(og_missing))
    if tw_missing and not og:
        _problem(probs, "social", "low", "No Twitter / X card tags (and no Open Graph to fall back on).")
    if og.get("og:image") and not _abs(base, og["og:image"]).startswith(("http://", "https://")):
        _problem(probs, "social", "low", "og:image is not a full URL.")
    social = {"og": og, "twitter": tw, "og_missing": og_missing, "twitter_missing": tw_missing,
              "preview": {"title": og.get("og:title") or tw.get("twitter:title") or title,
                          "description": og.get("og:description") or tw.get("twitter:description") or desc,
                          "image": _abs(base, og.get("og:image") or tw.get("twitter:image") or ""),
                          "site": og.get("og:site_name") or _host(final)}}

    # ---------------- overview
    size = len(html.encode("utf-8", "replace"))
    if status is not None and status >= 400:
        _problem(probs, "overview", "critical", f"The page answered {status}.")
    if redirects:
        _problem(probs, "overview", "low" if len(redirects) == 1 else "medium", f"{len(redirects)} redirect(s) before the page.")
    if ms is not None and ms > 3000:
        _problem(probs, "overview", "medium", f"The server took {ms / 1000:.1f} s to answer.")
    if size > 2 * 1024 * 1024:
        _problem(probs, "overview", "medium", f"The HTML is {size // 1024:,} KB.")
    if final.startswith("https://") and "strict-transport-security" not in hdr and headers is not None:
        _problem(probs, "overview", "low", "No Strict-Transport-Security header.")
    if w.text_words < 150 and status in (None, 200):
        _problem(probs, "overview", "low", f"Only {w.text_words} words of text in the HTML (thin, or shown only after JavaScript).")
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    probs.sort(key=lambda p: order.get(p["severity"], 9))
    keep = ("content-type", "content-length", "content-encoding", "cache-control", "last-modified", "etag", "server",
            "x-robots-tag", "strict-transport-security", "content-security-policy", "x-frame-options", "vary", "age",
            "x-cache", "cf-cache-status", "link")
    counts = {"links": len(links), "internal": sum(1 for l in links if l["kind"] == "internal"),
              "external": sum(1 for l in links if l["kind"] == "external"), "images": len(content), "scripts": len(scripts),
              "third_party_hosts": len(tp_hosts), "stylesheets": len(sheets), "jsonld_blocks": len(blocks),
              "headings": len(hs), "words": w.text_words}
    overview = {"url": url, "final_url": final, "status": status, "redirects": redirects or [], "ms": ms, "bytes": size,
                "source": source, "key_headers": {k: hdr[k] for k in keep if k in hdr}, "counts": counts,
                "weight": crawl.get("weight"),
                "problems": probs, "by_tab": {t: sum(1 for p in probs if p["tab"] == t) for t in TABS}}
    return {"overview": overview, "head": head, "indexing": indexing, "headings": {"items": hs, "h1": [h["text"] for h in h1]},
            "links": {"items": links, "counts": {k: sum(1 for l in links if l["kind"] == k) for k in
                                                 ("internal", "external", "fragment", "javascript", "mailto", "empty")}},
            "images": {"items": imgs, "no_dimensions": pc["no_dims"], "not_responsive": big},
            "scripts": {"items": scripts, "third_party_hosts": tp_hosts, "inline_kb": inline_kb},
            "styles": {"sheets": sheets, "inline": inline_styles, "hints": hints},
            "structured_data": structured, "social": social,
            "raw": {"headers": dict(headers or {}), "html": html[:RAW_LIMIT], "truncated": len(html) > RAW_LIMIT}}


TABS = ("overview", "head", "indexing", "headings", "links", "images", "scripts", "styles", "structured_data", "social", "raw")


# ------------------------------------------------------------------ one honest fetch, on request
async def fetch(site: Dict[str, Any], url: str, timeout: float = 20.0) -> Dict[str, Any]:
    """GET one page of the site (its own hosts only), following up to 5 redirects that each stay on a safe
    address. Returns {"html", "status", "final_url", "headers", "redirects", "ms"}."""
    import httpx
    from qcv5.crawler.url_normalizer import URLNormalizer
    from qc6.settings import settings
    from qc6.site_access import httpx_hook, is_site_url
    from qc6.workers.coverage import identity_headers
    primary = site.get("primary_host") or _host(site.get("base_url", ""))
    if not is_site_url(url, primary):
        raise ValueError("Only pages of this site can be inspected.")
    redirects: List[Dict[str, Any]] = []
    t0 = time.perf_counter()
    async with httpx.AsyncClient(headers=identity_headers(site), follow_redirects=False, timeout=timeout,
                                 event_hooks={"request": [httpx_hook(site)]}) as client:
        cur = url
        for _ in range(6):
            if not URLNormalizer.is_safe_url(cur, allow_local=settings.allow_private_targets):
                raise ValueError("That address isn't allowed (private or local network).")
            async with client.stream("GET", cur) as r:
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location") and len(redirects) < 5:
                    nxt = urllib.parse.urljoin(cur, r.headers["location"])
                    redirects.append({"url": cur, "status": r.status_code, "to": nxt})
                    cur = nxt
                    continue
                buf = bytearray()
                async for chunk in r.aiter_bytes():
                    buf.extend(chunk)
                    if len(buf) > MAX_HTML:
                        break
                ms = round((time.perf_counter() - t0) * 1000, 1)
                enc = r.charset_encoding or "utf-8"
                try:
                    text = bytes(buf[:MAX_HTML]).decode(enc, "replace")
                except LookupError:
                    text = bytes(buf[:MAX_HTML]).decode("utf-8", "replace")
                out = {"html": text, "status": r.status_code, "final_url": str(r.url), "headers": dict(r.headers),
                       "redirects": redirects, "ms": ms, "robots_text": None}
                break
        else:
            raise ValueError("Too many redirects.")
        p = urllib.parse.urlsplit(out["final_url"])
        robots_url = f"{p.scheme}://{p.netloc}/robots.txt"
        if is_site_url(robots_url, primary) and URLNormalizer.is_safe_url(robots_url, allow_local=settings.allow_private_targets):
            try:
                rr = await client.get(robots_url, timeout=8.0)
                out["robots_text"] = rr.text[:600_000] if rr.status_code == 200 else ""
            except httpx.HTTPError:
                pass
        return out


def crawl_facts(db_path: str, page_url: str, limit: int = MAX_ROWS) -> Dict[str, Dict[str, Any]]:
    """Status of the page's links and images as the check found them (read-only, from the check's own database)."""
    import os
    import sqlite3
    from qc6.sqlite_ro import ro_uri
    out: Dict[str, Dict[str, Any]] = {"links": {}, "images": {}}
    if not os.path.exists(db_path):
        return out
    c = sqlite3.connect(ro_uri(db_path), uri=True, timeout=5)
    try:
        have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if {"on_page_link_relationships", "on_page_validation_cache"} <= have:
            for found, norm, st, remark in c.execute(
                    """SELECT r.found_url, r.normalized_found_url, v.http_status, v.remark FROM on_page_link_relationships r
                       LEFT JOIN on_page_validation_cache v ON v.job_id = r.job_id AND v.normalized_url = r.normalized_found_url
                       WHERE r.source_page_url = ? LIMIT ?""", (page_url, limit)):
                rec = {"status": st, "remark": remark or ""}
                out["links"][norm] = rec
                out["links"].setdefault(found, rec)
        if {"on_page_image_relationships", "on_page_image_validation_cache"} <= have:
            for found, norm, st, n in c.execute(
                    """SELECT r.image_url, r.normalized_image_url, v.http_status, v.content_length FROM on_page_image_relationships r
                       LEFT JOIN on_page_image_validation_cache v ON v.job_id = r.job_id AND v.normalized_url = r.normalized_image_url
                       WHERE r.source_page_url = ? LIMIT ?""", (page_url, limit)):
                rec = {"status": st, "bytes": n}
                out["images"][norm] = rec
                out["images"].setdefault(found, rec)
        if "qc_page_weight" in have:
            w = c.execute("""SELECT total_bytes, html_bytes, image_bytes, js_bytes, css_bytes, font_bytes, third_party_bytes,
                                    requests, unknown_size, heaviest FROM qc_page_weight WHERE page_url = ? LIMIT 1""", (page_url,)).fetchone()
            if w:
                out["weight"] = dict(zip(("total", "html", "image", "js", "css", "font", "third_party", "requests", "unknown"), w[:9]))
                out["weight"]["heaviest"] = json.loads(w[9] or "[]")
    except sqlite3.Error:
        pass
    finally:
        c.close()
    return out
