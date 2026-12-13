"""Image and pagination checks, from the HTML the crawl already fetched (run in the parse step, like schema_check).

Images (per <img>; tracking pixels, data: URIs, SVG and tiny icons are left out):
  IMAGE_DIMENSIONS_MISSING   no width or no height attribute (and no aspect-ratio / width+height in its inline style):
                             the browser can't reserve the space, so the layout shifts when it loads (CLS).
  IMAGE_NOT_RESPONSIVE       a large image (declared width >= 300 px, or a file over 100 KB once QC has fetched it)
                             with no srcset and not inside a <picture>: phones download the desktop-size file.

Pagination (series found by rel="next"/"prev" or a page number in the URL: ?page=2, ?p=2, ?pg=2, /page/2/, /p/2):
  PAGINATION_CANONICAL_TO_FIRST   page 2+ has a canonical pointing at page 1: search engines drop pages 2+ and the
                                  products / articles only linked from them.
  PAGINATION_NOINDEX              page 2+ is noindex: the series stops being followed over time.
  PAGINATION_REL_NOT_RECIPROCAL   A says rel=next is B, but B (crawled) doesn't say rel=prev is A (or the other way).
  PAGINATION_REL_INVALID          rel=next / prev points at the page itself or isn't a page URL.
"""
from __future__ import annotations

import html as htmlmod
import re
import urllib.parse
from typing import Any, Dict, Iterable, List, Optional, Tuple

_HEAD_LINK = re.compile(r"<link\b[^>]*>", re.I)
_META = re.compile(r"<meta\b[^>]*>", re.I)
_IMG = re.compile(r"<img\b[^>]*>", re.I)
_PICTURE = re.compile(r"<picture\b.*?</picture>", re.I | re.S)
_ATTR = re.compile(r"""([\w:-]+)\s*(?:=\s*(?:"([^"]*)"|'([^']*)'|([^\s>"']+)))?""")
_STRIP = re.compile(r"<(script|style|noscript|template)\b[^>]*>.*?</\1>", re.I | re.S)
_PAGE_Q = ("page", "p", "pg", "pagenumber", "page_no", "pageno", "paged")
_PAGE_PATH = re.compile(r"/(?:page|p|pg)/(\d{1,5})/?$", re.I)
_TRACKER = re.compile(r"(?:pixel|beacon|spacer|blank|1x1|tracking)\b|facebook\.com/tr|google-analytics|doubleclick", re.I)
LARGE_BYTES = 100_000
LARGE_WIDTH = 300
MAX_EXAMPLES = 20


def _attrs(tag: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    body = tag[1:].split(None, 1)
    if len(body) < 2:
        return out
    for m in _ATTR.finditer(body[1].rstrip("/>")):
        k = m.group(1).lower()
        if k not in out:
            out[k] = htmlmod.unescape(m.group(2) if m.group(2) is not None else m.group(3) if m.group(3) is not None
                                      else m.group(4) or "")
    return out


def _px(v: str) -> Optional[int]:
    m = re.match(r"\s*(\d{1,5})(?:\.\d+)?\s*(?:px)?\s*$", v or "")
    return int(m.group(1)) if m else None


def page_number(url: str) -> Optional[int]:
    """1, 2, 3... when the URL carries a page number; None when it doesn't."""
    p = urllib.parse.urlsplit(url)
    for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True):
        if k.lower() in _PAGE_Q and v.isdigit():
            return int(v)
    m = _PAGE_PATH.search(p.path)
    return int(m.group(1)) if m else None


def first_page(url: str) -> str:
    """The URL with its page number taken out (what page 1 of the series is usually called)."""
    p = urllib.parse.urlsplit(url)
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True) if k.lower() not in _PAGE_Q]
    path = _PAGE_PATH.sub("/", p.path) if _PAGE_PATH.search(p.path) else p.path
    return urllib.parse.urlunsplit((p.scheme, p.netloc, path, urllib.parse.urlencode(q), ""))


def _norm(u: str) -> str:
    p = urllib.parse.urlsplit(u)
    path = p.path or "/"
    if len(path) > 1:
        path = path.rstrip("/") or "/"
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), path, p.query, ""))


def scan(html: str, page_url: str, limit: int = 3_000_000) -> Dict[str, Any]:
    """One page: {"next", "prev", "canonical", "noindex", "page", "imgs", "no_dims": [...], "not_responsive": [...]}.
    not_responsive entries are (url, declared width or None); the file size is looked up after the crawl."""
    html = _STRIP.sub(" ", (html or "")[:limit])
    base = page_url
    m = re.search(r"<base\b[^>]*href\s*=\s*[\"']([^\"']+)", html, re.I)
    if m:
        base = urllib.parse.urljoin(page_url, m.group(1).strip())
    out: Dict[str, Any] = {"next": "", "prev": "", "canonical": "", "noindex": False, "page": page_number(page_url),
                           "imgs": 0, "no_dims": [], "not_responsive": []}
    for t in _HEAD_LINK.findall(html):
        a = _attrs(t)
        rel = set((a.get("rel") or "").lower().split())
        href = (a.get("href") or "").strip()
        if not href:
            continue
        absu = urllib.parse.urljoin(base, href)
        for k in ("next", "prev", "canonical"):
            if (k in rel or (k == "prev" and "previous" in rel)) and not out[k]:
                out[k] = absu
    for t in _META.findall(html):
        a = _attrs(t)
        if (a.get("name") or "").lower() in ("robots", "googlebot") and "noindex" in (a.get("content") or "").lower():
            out["noindex"] = True
    in_picture = set()
    for pm in _PICTURE.finditer(html):
        if re.search(r"<source\b[^>]*srcset", pm.group(0), re.I):
            for im in _IMG.finditer(pm.group(0)):
                in_picture.add(im.group(0))
    for t in _IMG.findall(html):
        a = _attrs(t)
        src = (a.get("src") or a.get("data-src") or a.get("data-lazy-src") or "").strip()
        if not src or src.lower().startswith("data:"):
            continue
        absu = urllib.parse.urljoin(base, src).split("#", 1)[0]
        w, h = _px(a.get("width", "")), _px(a.get("height", ""))
        if (w is not None and w <= 2 and h is not None and h <= 2) or _TRACKER.search(absu) \
                or urllib.parse.urlsplit(absu).path.lower().endswith(".svg") \
                or (w is not None and w < 48 and h is not None and h < 48):
            continue                                              # pixels, icons, vector art
        out["imgs"] += 1
        style = (a.get("style") or "").lower()
        sized_by_css = "aspect-ratio" in style or ("width" in style and "height" in style)
        if (w is None or h is None) and not sized_by_css and len(out["no_dims"]) < MAX_EXAMPLES:
            out["no_dims"].append(absu)
        responsive = bool(a.get("srcset") or a.get("data-srcset")) or t in in_picture
        if not responsive and (w is None or w >= LARGE_WIDTH) and len(out["not_responsive"]) < MAX_EXAMPLES:
            out["not_responsive"].append((absu, w))
    return out


def image_findings(url: str, res: Dict[str, Any], size_of) -> List[Tuple[str, str, Dict[str, Any]]]:
    """size_of(image_url) -> bytes or None (from the image validation the crawl already did)."""
    out: List[Tuple[str, str, Dict[str, Any]]] = []
    nd = res.get("no_dims") or []
    if nd:
        out.append(("IMAGE_DIMENSIONS_MISSING", "", {"value": f"{len(nd)} image(s), e.g. {nd[0]}", "examples": nd[:5]}))
    big = []
    for u, w in res.get("not_responsive") or []:
        size = size_of(u)
        if (size is not None and size > LARGE_BYTES) or (w is not None and w >= LARGE_WIDTH and (size is None or size > 30_000)):
            big.append((u, size))
    if big:
        u, size = big[0]
        out.append(("IMAGE_NOT_RESPONSIVE", "", {"value": f"{len(big)} image(s), e.g. {u}" + (f" ({size // 1024} KB)" if size else ""),
                                                 "examples": [b[0] for b in big[:5]]}))
    return out


def pagination_findings(scans: Dict[str, Dict[str, Any]], status: Optional[Dict[str, int]] = None) -> List[Tuple[str, str, str, Dict[str, Any]]]:
    """(page, rule, subject, fields) across the crawled pages. status: url -> HTTP status (only 2xx pages count)."""
    ok = {u for u, s in (status or {}).items() if s and 200 <= s < 300} if status is not None else set(scans)
    by_norm = {_norm(u): u for u in scans if u in ok}
    out: List[Tuple[str, str, str, Dict[str, Any]]] = []
    for u, r in scans.items():
        if u not in ok:
            continue
        n = r.get("page")
        if (n is not None and n >= 2) or r.get("prev"):          # page 2+ of a series
            can = r.get("canonical") or ""
            if can and _norm(can) != _norm(u) and _norm(can) == _norm(first_page(u)):
                out.append((u, "PAGINATION_CANONICAL_TO_FIRST", "", {"value": can}))
            if r.get("noindex"):
                out.append((u, "PAGINATION_NOINDEX", "", {"value": "noindex"}))
        for k, back in (("next", "prev"), ("prev", "next")):
            tgt = r.get(k) or ""
            if not tgt:
                continue
            if _norm(tgt) == _norm(u):
                out.append((u, "PAGINATION_REL_INVALID", f"rel={k}", {"value": f"rel={k} points at the page itself"}))
                continue
            if urllib.parse.urlsplit(tgt).scheme not in ("http", "https"):
                out.append((u, "PAGINATION_REL_INVALID", f"rel={k}", {"value": f"rel={k} is not a page URL: {tgt[:120]}"}))
                continue
            other = by_norm.get(_norm(tgt))
            if other is None:
                continue                                            # not crawled: can't say
            ob = scans[other].get(back) or ""
            if not ob or _norm(ob) != _norm(u):
                out.append((u, "PAGINATION_REL_NOT_RECIPROCAL", f"rel={k}",
                            {"value": f"rel={k} is {tgt}, but that page's rel={back} is {ob or 'missing'}"}))
    return out


def reciprocal_judged(scans: Dict[str, Dict[str, Any]], status: Optional[Dict[str, int]] = None) -> set:
    """Pages for which pagination_findings() could decide PAGINATION_REL_NOT_RECIPROCAL: every rel=next / prev target
    (a page URL other than itself) is a scanned 2xx page of this check. A target that wasn't (robots-blocked, failed,
    not crawled) is skipped there ("can't say"), so its silence verifies nothing (Phase 3.1 acceptance audit)."""
    ok = {u for u, s in (status or {}).items() if s and 200 <= s < 300} if status is not None else set(scans)
    by_norm = {_norm(u) for u in scans if u in ok}
    out = set()
    for u, r in scans.items():
        tg = [r.get(k) or "" for k in ("next", "prev")]
        tg = [t for t in tg if t and _norm(t) != _norm(u) and urllib.parse.urlsplit(t).scheme in ("http", "https")]
        if all(_norm(t) in by_norm for t in tg):
            out.add(u)
    return out


def slim(res: Dict[str, Any]) -> Dict[str, Any]:
    return {k: res[k] for k in ("next", "prev", "canonical", "noindex", "page", "imgs", "no_dims", "not_responsive")}


def iter_rows(scans: Dict[str, Dict[str, Any]]) -> Iterable[Tuple]:
    for u, r in scans.items():
        yield (u, r.get("page"), r.get("prev") or "", r.get("next") or "", r.get("canonical") or "", int(bool(r.get("noindex"))),
               r.get("imgs") or 0, len(r.get("no_dims") or []), len(r.get("not_responsive") or []),
               " ".join((r.get("no_dims") or [])[:5]), " ".join(x[0] for x in (r.get("not_responsive") or [])[:5]))
