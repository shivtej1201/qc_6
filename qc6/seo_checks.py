"""Extra on-page and technical SEO checks, the kind a desktop SEO spider reports, from the HTML the crawl already parsed
(run in the parse step next to page_checks / schema_check; nothing is fetched again).

Search snippet (Google shows titles in ~20 px Arial and descriptions in ~13 px Arial; the widths are estimates):
  TITLE_OVER_PIXELS            title wider than 561 px: cut off with "..." in search results
  DESCRIPTION_OVER_PIXELS      meta description wider than 985 px: cut off in search results
  TITLE_SAME_AS_H1             title and H1 are the same text: a chance to target a second phrasing is lost
Head elements in the wrong place (browsers move them into <body>, search engines may ignore them):
  TITLE_OUTSIDE_HEAD, DESCRIPTION_OUTSIDE_HEAD, ROBOTS_OUTSIDE_HEAD
Headings:
  H1_TOO_LONG (over 70 characters), H2_MISSING, H2_TOO_LONG (over 70 characters)
Canonical:
  CANONICAL_RELATIVE (a relative URL), CANONICAL_HAS_FRAGMENT (a #part), CANONICAL_INVALID (not an http(s) URL)
Directives:
  SNIPPET_BLOCKED              nosnippet / max-snippet:0 in meta robots or X-Robots: no description shown in results
Images:
  IMAGE_ALT_TOO_LONG           alt text over 100 characters (screen readers read all of it)
Links and security:
  UNSAFE_CROSS_ORIGIN_LINK     target="_blank" to another site without rel="noopener" / "noreferrer"
  PROTOCOL_RELATIVE_URL        a script, style, image or link starting with "//"
  FORM_INSECURE                a form that posts to http:// (or a password field on an http:// page)
  LINK_TO_LOCALHOST            links to localhost / 127.0.0.1 / 0.0.0.0 (left over from development)
  LINK_NO_ANCHOR_TEXT          internal links with no text, no image alt and no aria-label
  ANCHOR_NOT_DESCRIPTIVE       internal links reading "click here", "read more", "here", "learn more" …
  BROKEN_BOOKMARK              a link to "#part" of this page, but nothing on the page has that id / name
  HIGH_INTERNAL_OUTLINKS       more than 500 links to this site on one page
  HIGH_EXTERNAL_OUTLINKS       more than 100 links to other sites on one page
Content:
  PLACEHOLDER_TEXT             "lorem ipsum" left on a live page
  HEAD_VALUE_UNFILLED          a template value left empty in the title, meta description or Open Graph / Twitter
                               title or description: "{{price}}", "undefined", a currency sign with no amount,
                               "starting at ." (Website Intelligence; not scored)
Images (Website Intelligence; not scored):
  IMAGE_ALT_IS_FILENAME        alt text that is a file name or camera code ("IMG_1234", "front-view-2.jpg"), not a
                               description
Cross-page (Website Intelligence; not scored; qc6.workers.coverage after the crawl):
  OG_IMAGE_SHARED              one og:image on 10 or more different products' pages: a generic picture, not the
                               product, is shown when the page is shared
  READABILITY_DIFFICULT        English text with a Flesch reading ease under 30 (very difficult), 100+ words
URL:
  URL_NON_ASCII, URL_HAS_SPACE, URL_REPETITIVE_PATH (the same folder twice in a row, e.g. /shop/shop/)
Custom search (per site, settings.custom_search): up to 20 rules, each "contains", "does not contain", "matches regex"
or "doesn't match regex", on the page's visible text or its HTML. A page that matches becomes CUSTOM_SEARCH.
"""
from __future__ import annotations

import html as htmlmod
import re
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

TITLE_MAX_PX, DESC_MAX_PX = 561, 985
HEADING_MAX = 70
ALT_MAX = 100
HIGH_INTERNAL, HIGH_EXTERNAL = 500, 100
READABILITY_MIN, READABILITY_WORDS = 30.0, 100
MAX_CUSTOM = 20
MAX_EXAMPLES = 5

# Arial advance widths per 1000 em (what Google uses for snippets); anything else counts as 556, wide scripts as 1000.
_W = {" ": 278, "!": 278, '"': 355, "#": 556, "$": 556, "%": 889, "&": 667, "'": 191, "(": 333, ")": 333, "*": 389,
      "+": 584, ",": 278, "-": 333, ".": 278, "/": 278, ":": 278, ";": 278, "<": 584, "=": 584, ">": 584, "?": 556,
      "@": 1015, "[": 278, "\\": 278, "]": 278, "^": 469, "_": 556, "`": 333, "{": 334, "|": 260, "}": 334, "~": 584,
      "–": 556, "—": 1000, "·": 278, "’": 222, "‘": 222, "“": 333, "”": 333, "…": 1000, "₹": 556, "©": 737, "®": 737,
      "f": 278, "i": 222, "j": 222, "l": 222, "m": 833, "r": 333, "t": 278, "w": 722, "c": 500, "k": 500, "s": 500,
      "v": 500, "x": 500, "y": 500, "z": 500,
      "A": 667, "B": 667, "C": 722, "D": 722, "E": 667, "F": 611, "G": 778, "H": 722, "I": 278, "J": 500, "K": 667,
      "L": 556, "M": 833, "N": 722, "O": 778, "P": 667, "Q": 778, "R": 722, "S": 667, "T": 611, "U": 722, "V": 667,
      "W": 944, "X": 667, "Y": 667, "Z": 611}


def text_px(text: str, size: float) -> int:
    """Estimated width in pixels of text in Arial at `size` px."""
    total = 0
    for ch in text or "":
        w = _W.get(ch)
        if w is None:
            w = 1000 if ord(ch) >= 0x1100 and not 0x2000 <= ord(ch) <= 0x206F else 556
        total += w
    return round(total * size / 1000)


def fit(text: str, size: float, max_px: int) -> str:
    """The text as a search result would show it: cut at a word with "..." when wider than max_px."""
    t = " ".join((text or "").split())
    if text_px(t, size) <= max_px:
        return t
    room = max_px - text_px(" ...", size)
    out = ""
    for word in t.split(" "):
        nxt = (out + " " + word).strip()
        if text_px(nxt, size) > room:
            break
        out = nxt
    return (out or t[: max(1, len(t) // 2)]) + " ..."


def snippet(title: str, description: str) -> Dict[str, Any]:
    """Pixel widths and the search-result look of a title and description."""
    return {"title_px": title_px(title), "title_max_px": TITLE_MAX_PX, "title_shown": fit(title, 20, TITLE_MAX_PX),
            "description_px": description_px(description), "description_max_px": DESC_MAX_PX,
            "description_shown": fit(description, 13, DESC_MAX_PX)}


def title_px(t: str) -> int:
    return text_px(" ".join((t or "").split()), 20)


def description_px(d: str) -> int:
    return text_px(" ".join((d or "").split()), 13)


_SVG = re.compile(r"<svg\b.*?</svg>", re.I | re.S)
_STRIP = re.compile(r"<(script|style|noscript|template)\b[^>]*>.*?</\1>", re.I | re.S)
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_HEAD_END = re.compile(r"</head\s*>|<body\b", re.I)
_TAG = re.compile(r"<[^>]+>")
_ATTR = re.compile(r"""([\w:-]+)\s*(?:=\s*(?:"([^"]*)"|'([^']*)'|([^\s>"']+)))?""")
_A = re.compile(r"<a\b([^>]*)>(.*?)</a\s*>", re.I | re.S)
_H = re.compile(r"<h([12])\b[^>]*>(.*?)</h\1\s*>", re.I | re.S)
_IMG_ALT = re.compile(r"<img\b[^>]*>", re.I)
_FORM = re.compile(r"<form\b[^>]*>", re.I)
_IDS = re.compile(r"""\b(?:id|name)\s*=\s*["']?([^"'\s>]+)""", re.I)
_PROTO_REL = re.compile(r"""<(?:script|img|link|iframe|source|video|audio)\b[^>]*\b(?:src|href)\s*=\s*["']?(//[^"'\s>]+)""", re.I)
_LOCALHOST = re.compile(r"^https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0)(?::\d+)?(?:/|$)", re.I)
_VAGUE = {"click here", "here", "read more", "more", "learn more", "click", "this", "link", "this link", "go",
          "continue", "continue reading", "more info", "find out more", "details", "view more", "see more", "know more"}
_LOREM = re.compile(r"\blorem ipsum\b|\bdolor sit amet\b", re.I)
# a template value left empty in a head text (title / description / social cards). Each pattern is a sign that the
# page's template printed a variable without its value; ordinary words ("null and void") are not matched.
_UNFILLED = (
    ("template code", re.compile(r"\{\{.*?\}\}|\$\{[^}]*\}|<%.*?%>|\[object Object\]", re.S)),
    ("missing value", re.compile(r"(?<![\w-])(?:undefined|NaN)(?![\w-])")),
    ("currency sign with no amount", re.compile(
        r"(?:[₹$€£¥]|\bRs\b(?!\.?\s*\d)\.?)(?!\s*\d)(?:\s*[/,;:|)\-–]|\s+\.|\s*(?:only|onwards|per|a month|p\.?m\.?)\b)"
        r"|\b(?:from|at|of|starting|emi|price|mrp|just|only|for)\s+(?:[₹$€£¥]|Rs\b\.?)\s*$", re.I)),
    ("empty brackets", re.compile(r"\(\s*\)|\[\s*\]")),
    ("word followed by nothing", re.compile(r"\b(?:at|from|of|for|only|just)\s+[.,;:!?|](?=\s|$)", re.I)),
)
UNFILLED_FIELDS = ("title", "description", "og:title", "og:description", "twitter:title", "twitter:description")
OG_SHARED_MIN = 10                     # OG_IMAGE_SHARED: different products' pages sharing one og:image (as CANONICAL_SHARED)
_WORD = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?")
_SENT = re.compile(r"[.!?]+(?:\s|$)")


def _attrs(s: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for m in _ATTR.finditer(s or ""):
        k = m.group(1).lower()
        if k not in out:
            out[k] = htmlmod.unescape(m.group(2) if m.group(2) is not None else m.group(3) if m.group(3) is not None
                                      else m.group(4) or "")
    return out


def _tag_attrs(tag: str) -> Dict[str, str]:
    body = tag[1:].split(None, 1)
    return _attrs(body[1].rstrip("/>")) if len(body) > 1 else {}


def _text(fragment: str) -> str:
    return " ".join(htmlmod.unescape(_TAG.sub(" ", fragment or "")).split())


_SYL_END = re.compile(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$")
_SYL_V = re.compile(r"[aeiouy]{1,2}")


def _syllables(word: str) -> int:
    w = word.lower()
    if len(w) <= 3:
        return 1
    w = _SYL_END.sub("", w).lstrip("y")
    return max(1, len(_SYL_V.findall(w)))


def flesch(text: str) -> Optional[Tuple[float, int]]:
    """Flesch reading ease (0-100+, higher is easier) and the word count; None for too little text."""
    words = _WORD.findall(text or "")
    if len(words) < READABILITY_WORDS:
        return None
    sentences = max(1, len(_SENT.findall(text)))
    sample = words[:1500]                       # syllables per word from a sample: long pages cost the same
    syl = sum(_syllables(w) for w in sample) / len(sample)
    return 206.835 - 1.015 * (len(words) / sentences) - 84.6 * syl, len(words)


def _custom(cfg: List[Dict[str, Any]], text: str, raw: str) -> List[Tuple[str, str]]:
    out = []
    for r in (cfg or [])[:MAX_CUSTOM]:
        name, mode, value = r.get("name") or "", r.get("mode") or "contains", r.get("value") or ""
        if not value:
            continue
        hay = raw if r.get("where") == "html" else text
        try:
            if mode in ("regex", "not_regex"):
                m = re.search(value, hay, re.I)
                hit = m.group(0)[:80] if m else None
            else:
                i = hay.lower().find(value.lower())
                hit = hay[max(0, i - 30): i + len(value) + 30].strip() if i >= 0 else None
        except re.error:
            continue
        if mode in ("contains", "regex") and hit is not None:
            out.append((name, f"Found: …{hit}…"))
        elif mode in ("not_contains", "not_regex") and hit is None:
            out.append((name, f"Not found: {value[:80]}"))
    return out


def validate_custom(rules: Any) -> List[Dict[str, str]]:
    """Clean the per-site custom search rules; raises ValueError in plain words."""
    if not isinstance(rules, list):
        raise ValueError("Custom search must be a list of rules.")
    if len(rules) > MAX_CUSTOM:
        raise ValueError(f"Up to {MAX_CUSTOM} custom searches.")
    out = []
    for r in rules:
        if not isinstance(r, dict):
            raise ValueError("Each custom search needs a name, what to look for and how.")
        name = " ".join(str(r.get("name") or "").split())[:80]
        value = str(r.get("value") or "")[:500]
        mode = r.get("mode") or "contains"
        where = r.get("where") or "text"
        if not name or not value:
            raise ValueError("Each custom search needs a name and what to look for.")
        if mode not in ("contains", "not_contains", "regex", "not_regex"):
            raise ValueError("How: contains, does not contain, matches regex or doesn't match regex.")
        if where not in ("text", "html"):
            raise ValueError("Where: the page's text or its HTML.")
        if mode in ("regex", "not_regex"):
            try:
                re.compile(value)
            except re.error as e:
                raise ValueError(f"{name}: the regular expression doesn't work ({e}).")
        out.append({"name": name, "mode": mode, "value": value, "where": where})
    if len({r["name"].lower() for r in out}) != len(out):
        raise ValueError("Give each custom search its own name.")
    return out


def unfilled_values(fields: Dict[str, str]) -> List[Tuple[str, str, str]]:
    """[(field, kind, text)] for head texts that show a template value left empty (see _UNFILLED)."""
    out = []
    for f in UNFILLED_FIELDS:
        text = fields.get(f) or ""
        for kind, rx in _UNFILLED:
            if text and rx.search(text):
                out.append((f, kind, text))
                break
    return out


_EXT = re.compile(r"\.(?:jpe?g|png|gif|webp|svg|avif|bmp|tiff?|heic)$", re.I)


def alt_is_filename(alt: str, src: str) -> bool:
    """alt text that is a file name rather than a description: one that reads like a file name or camera code
    (qc6.seo_extract.filename_like), or the image file's own name without spaces ('Product_Shot_12' on
    Product_Shot_12.webp). A descriptive alt that happens to match a descriptive file name, with spaces, is fine."""
    from qc6.seo_extract import filename_like
    a = (alt or "").strip()
    if not a:
        return False
    if filename_like(a):
        return True
    stem = _EXT.sub("", urllib.parse.unquote(urllib.parse.urlsplit(src or "").path.rsplit("/", 1)[-1]))
    return len(stem) >= 3 and not any(ch.isspace() for ch in a) and _EXT.sub("", a).lower() == stem.lower()


_OG_IMAGE = re.compile(r"<meta\b[^>]*>", re.I)


def og_image(html: str, page_url: str, limit: int = 3_000_000) -> Optional[str]:
    """The page's first og:image, as an absolute address (None when it has none); for OG_IMAGE_SHARED."""
    raw = _COMMENT.sub(" ", (html or "")[:limit])
    m = _HEAD_END.search(raw)
    for t in _OG_IMAGE.finditer(raw[:m.start()] if m else raw):
        a = _tag_attrs(t.group(0))
        if (a.get("property") or "").strip().lower() == "og:image":
            v = (a.get("content") or "").strip()
            return urllib.parse.urljoin(page_url, v)[:500] if v else None
    return None


def og_shared(pages: List[Dict[str, Any]], minimum: int = OG_SHARED_MIN) -> List[Tuple[str, str, int]]:
    """pages: url, og_image, product (qc6.product.extract or None), product_key, http_status. [(url, image, products
    sharing it)] for product pages (2xx, with product data) whose og:image is shared by `minimum` or more different
    products. A product is told apart by product_key (its JSON-LD identifier, else its title; product_key_of), so
    variant addresses of one product sharing its picture are fine."""
    by_img: Dict[str, Dict[str, List[str]]] = {}
    for p in pages:
        img, prod, st = p.get("og_image"), p.get("product"), p.get("http_status")
        if not img or not prod or not st or not 200 <= st < 300:
            continue
        key = str(p.get("product_key") or p["url"]).strip().lower()
        by_img.setdefault(img, {}).setdefault(key, []).append(p["url"])
    out = []
    for img, products in by_img.items():
        if len(products) >= minimum:
            out.extend((u, img, len(products)) for urls in products.values() for u in urls)
    return sorted(out)


def product_key_of(elements: Any) -> Optional[str]:
    """What tells one product from another for OG_IMAGE_SHARED, from the page's SEO elements (qc6.seo_extract): the
    JSON-LD Product identifier (sku / gtin / mpn), else the page title; None when neither is known."""
    if not isinstance(elements, dict):
        return None
    for n in (elements.get("structured") or {}).get("jsonld") or []:
        if n.get("product_id"):
            return "id:" + str(n["product_id"])
    t = ((elements.get("title") or {}).get("text") or "").strip()
    return "title:" + t if t else None


def scan(html: str, page_url: str, x_robots: str = "", custom: Optional[List[Dict[str, Any]]] = None,
         limit: int = 3_000_000) -> List[Tuple[str, str, str, List[str]]]:
    """[(rule, subject, value, examples)] for one page."""
    raw = (html or "")[:limit]
    doc = _SVG.sub(" ", _COMMENT.sub(" ", _STRIP.sub(" ", raw)))
    out: List[Tuple[str, str, str, List[str]]] = []
    add = lambda rule, value, ex=None, subject="": out.append((rule, subject, value[:300], (ex or [])[:MAX_EXAMPLES]))  # noqa: E731
    m = _HEAD_END.search(doc)
    head, body = (doc[:m.start()], doc[m.start():]) if m else (doc, "")
    host = urllib.parse.urlsplit(page_url).netloc.lower()
    https_page = page_url.lower().startswith("https://")

    # title / description / robots, and where they are
    tm = re.search(r"<title\b[^>]*>(.*?)</title\s*>", doc, re.I | re.S)
    title = _text(tm.group(1)) if tm else ""
    if tm and m and tm.start() >= m.start():
        add("TITLE_OUTSIDE_HEAD", "The <title> is after the end of <head>")
    desc = ""
    robots = []
    social: Dict[str, str] = {}
    for t in re.finditer(r"<meta\b[^>]*>", doc, re.I):
        a = _tag_attrs(t.group(0))
        nm = (a.get("name") or "").lower()
        key = (a.get("property") or "").strip().lower() or nm
        if key in UNFILLED_FIELDS[2:] and key not in social:
            social[key] = " ".join((a.get("content") or "").split())
        if nm == "description":
            desc = desc or " ".join((a.get("content") or "").split())
            if m and t.start() >= m.start():
                add("DESCRIPTION_OUTSIDE_HEAD", "The meta description is after the end of <head>")
        elif nm in ("robots", "googlebot"):
            robots.append((a.get("content") or "").lower())
            if m and t.start() >= m.start():
                add("ROBOTS_OUTSIDE_HEAD", f"meta {nm} is after the end of <head>: search engines may ignore it")
    if title and (px := title_px(title)) > TITLE_MAX_PX:
        add("TITLE_OVER_PIXELS", f"{px} px (over {TITLE_MAX_PX} px): '{title[:120]}'")
    if desc and (px := description_px(desc)) > DESC_MAX_PX:
        add("DESCRIPTION_OVER_PIXELS", f"{px} px (over {DESC_MAX_PX} px), {len(desc)} characters")
    unfilled = unfilled_values({"title": title, "description": desc, **social})
    if unfilled:
        field, kind, text = unfilled[0]
        add("HEAD_VALUE_UNFILLED", f"{field}: {kind}: '{text[:160]}'" + (f" (+{len(unfilled) - 1} more)" if len(unfilled) > 1 else ""),
            [f"{f}: {k}: '{t[:160]}'" for f, k, t in unfilled])
    directives = " ".join(robots + [(x_robots or "").lower()])
    if re.search(r"\bnosnippet\b|max-snippet\s*:\s*0\b", directives):
        add("SNIPPET_BLOCKED", f"Directives: {directives.strip()[:120]}")

    # headings
    h1s, h2s = [], []
    for hm in _H.finditer(doc):
        (h1s if hm.group(1) == "1" else h2s).append(_text(hm.group(2)))
    if h1s and h1s[0] and len(h1s[0]) > HEADING_MAX:
        add("H1_TOO_LONG", f"{len(h1s[0])} characters: '{h1s[0][:120]}'")
    if title and h1s and h1s[0] and title.strip().lower() == h1s[0].strip().lower():
        add("TITLE_SAME_AS_H1", f"'{title[:120]}'")
    if not [h for h in h2s if h]:
        add("H2_MISSING", "No H2 on the page")
    long2 = [h for h in h2s if len(h) > HEADING_MAX]
    if long2:
        add("H2_TOO_LONG", f"{len(long2)} H2 over {HEADING_MAX} characters, e.g. '{long2[0][:100]}'", long2)

    # canonical
    for t in re.finditer(r"<link\b[^>]*>", head, re.I):
        a = _tag_attrs(t.group(0))
        if "canonical" not in (a.get("rel") or "").lower().split():
            continue
        href = (a.get("href") or "").strip()
        if not href:
            break
        sch = urllib.parse.urlsplit(href).scheme.lower()
        if sch and sch not in ("http", "https"):
            add("CANONICAL_INVALID", f"Canonical is not a web address: {href[:150]}")
        elif not sch:
            add("CANONICAL_RELATIVE", f"Canonical is relative: {href[:150]}")
        if "#" in href:
            add("CANONICAL_HAS_FRAGMENT", f"Canonical has a #part: {href[:150]}")
        break

    # images: long alt, alt that is a file name
    long_alt, file_alt = [], []
    for t in _IMG_ALT.finditer(body or doc):
        a = _tag_attrs(t.group(0))
        if len(a.get("alt") or "") > ALT_MAX:
            long_alt.append(urllib.parse.urljoin(page_url, a.get("src") or ""))
        if alt_is_filename(a.get("alt") or "", a.get("src") or a.get("data-src") or ""):
            file_alt.append(f"alt '{(a.get('alt') or '')[:80]}' on {urllib.parse.urljoin(page_url, a.get('src') or '')[:200]}")
    if long_alt:
        add("IMAGE_ALT_TOO_LONG", f"{len(long_alt)} image(s) with alt text over {ALT_MAX} characters", long_alt)
    if file_alt:
        add("IMAGE_ALT_IS_FILENAME", f"{len(file_alt)} image(s) whose alt text is a file name, e.g. {file_alt[0]}", file_alt)

    # links
    ids = {x for x in _IDS.findall(doc)}
    internal = external = 0
    unsafe, local, empty, vague, bookmarks = [], [], [], [], []
    for am in _A.finditer(body or doc):
        a = _attrs(am.group(1))
        href = (a.get("href") or "").strip()
        if not href or href.lower().startswith(("javascript:", "mailto:", "tel:", "data:")):
            continue
        if href.startswith("#"):
            frag = urllib.parse.unquote(href[1:])
            if frag and frag != "top" and not frag.startswith(("!", "/")) and frag not in ids:
                bookmarks.append(href[:120])
            continue
        absu = urllib.parse.urljoin(page_url, href)
        p = urllib.parse.urlsplit(absu)
        if p.scheme not in ("http", "https"):
            continue
        if _LOCALHOST.match(absu):
            local.append(absu)
            continue
        same = p.netloc.lower() == host or p.netloc.lower().removeprefix("www.") == host.removeprefix("www.")
        if same:
            internal += 1
            label = _text(am.group(2))
            inner_alt = " ".join(_tag_attrs(i.group(0)).get("alt", "") for i in _IMG_ALT.finditer(am.group(2))).strip()
            if not label and not inner_alt and not (a.get("aria-label") or a.get("title") or "").strip():
                empty.append(absu)
            elif label and label.lower().strip(" .:›»→>") in _VAGUE:
                vague.append(f"'{label}' -> {absu}")
            if p.fragment and p.path == urllib.parse.urlsplit(page_url).path and p.fragment not in ids:
                bookmarks.append(absu[:120])
        else:
            external += 1
            rel = (a.get("rel") or "").lower().split()
            if (a.get("target") or "").lower() == "_blank" and "noopener" not in rel and "noreferrer" not in rel:
                unsafe.append(absu)
    if unsafe:
        add("UNSAFE_CROSS_ORIGIN_LINK", f"{len(unsafe)} link(s) open another site in a new tab without rel=noopener", unsafe)
    if local:
        add("LINK_TO_LOCALHOST", f"{len(local)} link(s) to a development address, e.g. {local[0][:120]}", local)
    if empty:
        add("LINK_NO_ANCHOR_TEXT", f"{len(empty)} internal link(s) with no text, e.g. {empty[0][:120]}", empty)
    if vague:
        add("ANCHOR_NOT_DESCRIPTIVE", f"{len(vague)} internal link(s) like {vague[0][:120]}", vague)
    if bookmarks:
        add("BROKEN_BOOKMARK", f"{len(bookmarks)} link(s) to a part of the page that doesn't exist, e.g. {bookmarks[0]}", bookmarks)
    if internal > HIGH_INTERNAL:
        add("HIGH_INTERNAL_OUTLINKS", f"{internal:,} links to this site (over {HIGH_INTERNAL})")
    if external > HIGH_EXTERNAL:
        add("HIGH_EXTERNAL_OUTLINKS", f"{external:,} links to other sites (over {HIGH_EXTERNAL})")

    # resources and forms
    found = _PROTO_REL.findall(_COMMENT.sub(" ", raw))           # scripts count here, so not the stripped copy
    if found:
        add("PROTOCOL_RELATIVE_URL", f"{len(found)} resource(s) start with //, e.g. {found[0][:120]}",
            [urllib.parse.urljoin(page_url, u) for u in found])
    bad_forms = []
    for f in _FORM.finditer(body or doc):
        action = (_tag_attrs(f.group(0)).get("action") or "").strip()
        if action.lower().startswith("http://"):
            bad_forms.append(action)
    if not https_page and re.search(r"<input\b[^>]*type\s*=\s*[\"']?password", doc, re.I):
        bad_forms.append("password field on an http:// page")
    if bad_forms:
        add("FORM_INSECURE", f"{len(bad_forms)} form(s) send data without encryption: {bad_forms[0][:120]}", bad_forms)

    # content
    text = _text(body or doc)
    if _LOREM.search(text):
        lm = _LOREM.search(text)
        add("PLACEHOLDER_TEXT", f"…{text[max(0, lm.start() - 30): lm.end() + 40]}…")
    lang = (re.search(r"<html\b[^>]*\blang\s*=\s*[\"']?([A-Za-z-]+)", raw, re.I) or [None, ""])[1].lower()
    if not lang or lang.startswith("en"):
        fr = flesch(text)
        if fr and fr[0] < READABILITY_MIN:
            add("READABILITY_DIFFICULT", f"Flesch reading ease {fr[0]:.0f} (under {READABILITY_MIN:.0f}: very difficult), {fr[1]:,} words")

    # URL
    path = urllib.parse.urlsplit(page_url).path
    if any(ord(c) > 127 for c in urllib.parse.unquote(page_url)):
        add("URL_NON_ASCII", f"Characters outside A-Z/0-9 in the address: {urllib.parse.unquote(page_url)[:150]}")
    if " " in page_url or "%20" in page_url:
        add("URL_HAS_SPACE", f"A space in the address: {page_url[:150]}")
    parts = [x for x in path.lower().split("/") if x]
    if any(a == b for a, b in zip(parts, parts[1:])):
        add("URL_REPETITIVE_PATH", f"The same folder twice in a row: {path[:150]}")

    for name, value in _custom(custom or [], text, raw):
        out.append(("CUSTOM_SEARCH", name, value[:300], []))
    return out
