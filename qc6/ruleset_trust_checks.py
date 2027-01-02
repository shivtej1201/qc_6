"""SEO / GEO / AEO ruleset backlog: trust, accessibility, security and content checks on one page's server HTML. Run
by qc6.ruleset_page_checks.scan in the same scan record; nothing is fetched. New rules, so not scored (D4).

On the home page only (the site's root address: "/", or /index.html and the like)
  ABOUT_LINK_MISSING              no link to an About page (TRST-002)
  CONTACT_ROUTE_MISSING           no link to a contact page, no tel: or mailto: link (TRST-003; LOC-011 in part: that
                                  the contact page is reachable from the home page)
  FAVICON_MISSING                 no <link rel="icon"> (or apple-touch-icon): search engines take the site's icon
                                  from the home page's head (META-021)
On every page it applies to
  TERMS_LINK_MISSING              a page that sells (a priced product offer, or an add-to-cart / buy-now button) with
                                  no link to terms and conditions (TRST-005)
  NAV_LANDMARK_MISSING            a page with 5 or more links and no <nav> or role="navigation" (ACCESS-007)
  TABLE_HEADERS_MISSING           a data table (2 or more rows and columns) with no <th> header cell; tables marked
                                  role="presentation" or "none" are layout and don't count (ACCESS-009)
  SCRIPT_INTEGRITY_MISSING        a script or stylesheet of a fixed version from a public library CDN (cdnjs,
                                  jsDelivr, unpkg ...) with no integrity attribute (SEC-004). Scripts that change
                                  behind the same address (analytics, tag managers, chat widgets) can't carry one and
                                  aren't reported.
  TERM_REPEATED                   one word far more frequent than any other in the page's text: at least 20 times, at
                                  least 3 times the next word and 6% of the words, on a page of 150 words or more
                                  (CONT-006). A sign for a person to read the page, never a verdict, and never shown as
                                  a keyword density.
  IMAGE_FILENAME_UNINFORMATIVE    images whose file names are a camera's or a tool's default (IMG_1234.jpg, DSC0042,
                                  image1.png, Screenshot ..., untitled) (IMG-013). Hashed names made by a build step
                                  are deliberate and aren't reported.
"""
from __future__ import annotations

import re
import urllib.parse
from collections import Counter
from typing import Callable, Dict, Optional

RULES = ("ABOUT_LINK_MISSING", "CONTACT_ROUTE_MISSING", "FAVICON_MISSING", "TERMS_LINK_MISSING", "NAV_LANDMARK_MISSING",
         "TABLE_HEADERS_MISSING", "SCRIPT_INTEGRITY_MISSING", "TERM_REPEATED", "IMAGE_FILENAME_UNINFORMATIVE")
APPLIES = {"ABOUT_LINK_MISSING": "home", "CONTACT_ROUTE_MISSING": "home", "FAVICON_MISSING": "home",
           "TERMS_LINK_MISSING": "sells", "NAV_LANDMARK_MISSING": "links5", "TABLE_HEADERS_MISSING": "data_tables",
           "SCRIPT_INTEGRITY_MISSING": "cdn_files", "TERM_REPEATED": "words150", "IMAGE_FILENAME_UNINFORMATIVE": "images"}
# the start of words in a link's address or text (lower case) naming each kind of page, in English and the common
# European languages
ABOUT_STEMS = ("about", "who-we-are", "who we are", "our-story", "our story", "ueber-uns", "uber-uns", "über uns",
               "über-uns", "a-propos", "à propos", "a propos", "quienes-somos", "quiénes somos", "sobre-nosotros",
               "sobre nosotros", "chi-siamo", "chi siamo", "over-ons", "over ons", "om-oss", "om oss", "qui-sommes")
CONTACT_STEMS = ("contact", "kontakt", "contatt", "contato", "get-in-touch", "get in touch", "customer-service",
                 "customer service", "customer-care", "customer care", "support", "tel:", "mailto:", "wa.me/")
TERMS_STEMS = ("terms", "condition", "condicion", "agb", "términos", "terminos", "cgv", "cgu", "termini", "voorwaarden",
               "villkor", "legal", "/tos")
# public library CDNs that serve fixed versions (an integrity hash can be pinned to the file)
CDN_HOSTS = ("cdnjs.cloudflare.com", "cdn.jsdelivr.net", "unpkg.com", "code.jquery.com", "stackpath.bootstrapcdn.com",
             "maxcdn.bootstrapcdn.com", "ajax.googleapis.com", "cdn.datatables.net", "ajax.aspnetcdn.com",
             "cdn.skypack.dev", "esm.sh")
LINKS_FOR_NAV = 5
WORDS_MIN, TERM_MIN, TERM_RATIO, TERM_SHARE = 150, 20, 3.0, 0.06
STOPWORDS = frozenset("""
    about above after again against also been before being below between both could does doing down during each from
    further have having here into itself just more most other over same should some such than that their theirs them
    then there these they this those through under until very what when where which while will with would your yours
    yourself only once ours ourselves because were
    aber auch dass dich diese dieser eine einen einer eines haben mein nach nicht noch oder sein sich sind über unter
    wenn werden wird como esta este para pero porque sobre todo cette dans elle avec leur mais nous pour sont vous
    della delle degli dello sono anche come questo""".split())

_HOME = re.compile(r"^/?(?:index\.(?:html?|php|aspx?|jsp))?$", re.I)
_ICON = re.compile(r"""<link\b[^>]*\brel\s*=\s*["']?[^"'>]*\b(?:icon|apple-touch-icon(?:-precomposed)?)\b""", re.I)
_SELLS = re.compile(r"add[\s_-]*to[\s_-]*(?:cart|bag|basket)|buy[\s_-]*now|in\s+den\s+warenkorb|añadir\s+al\s+carrito|"
                    r"ajouter\s+au\s+panier|aggiungi\s+al\s+carrello")
# the word each button ends with: the pattern is tried only just before them
_SELL_NOUNS = ("cart", "bag", "basket", "now", "warenkorb", "carrito", "panier", "carrello")
_NAV = re.compile(r"<nav\b|\brole\s*=\s*[\"']?navigation\b", re.I)
_TABLE = re.compile(r"<table\b([^>]*)>(.*?)</table\s*>", re.I | re.S)
_TR = re.compile(r"<tr\b[^>]*>(.*?)(?=<tr\b|</table|</tbody|</thead|</tfoot|$)", re.I | re.S)
_TD = re.compile(r"<t[dh]\b", re.I)
_ROLE_LAYOUT = re.compile(r"""\brole\s*=\s*["']?(?:presentation|none)\b""", re.I)
_SCRIPT_SRC = re.compile(r"""<(script|link)\b([^>]*)>""", re.I)
_SRC = re.compile(r"""\b(src|href)\s*=\s*["']?([^"'\s>]+)""", re.I)
_REL_STYLESHEET = re.compile(r"""\brel\s*=\s*["']?[^"'>]*\bstylesheet\b""", re.I)
_VERSIONED = re.compile(r"[@/-]v?\d+\.\d+(?:\.\d+)?(?:[-.][\w.]+)?(?=/|$|\.(?:min\.)?(?:js|css))", re.I)
_IMG_SRC = re.compile(r"""<img\b[^>]*?\bsrc\s*=\s*["']?([^"'\s>]+)""", re.I)
# (pure numbers and product codes are how many catalogues name their pictures on purpose, so they aren't here)
_DEFAULT_NAME = re.compile(r"^(?:img|dsc|dscn|dscf|dcim|pxl|gopr|mvimg|sam)[-_ ]?\d{3,}|^image[-_ ]?\d*$|"
                           r"^photo[-_ ]?\d*$|^pic[-_ ]?\d*$|^picture[-_ ]?\d*$|^untitled(?:[-_ ]?\d+)?$|"
                           r"^screenshot|^screen[-_ ]shot|^whatsapp[-_ ]image|^scan[-_ ]?\d*$|^download(?:[-_ ]?\d+)?$",
                           re.I)


def _path(page_url: str) -> str:
    try:
        return urllib.parse.urlsplit(page_url).path or "/"
    except ValueError:
        return "/"


def is_home(page_url: str) -> bool:
    return bool(page_url) and bool(_HOME.match(_path(page_url)))


def link_text(low: str) -> str:
    """Every link of the page (from <a to </a>: its address, title, label and text), one per line. low: the HTML, lower
    case. One pass over the page."""
    out = []
    for piece in low.split("<a")[1:]:
        if not piece or piece[0] not in " \t\n\r>":
            continue                                         # <abbr>, <article> ...
        end = piece.find("</a")
        out.append(piece[:end] if end >= 0 else piece[:300])
    return "\n".join(out)


def has_link_with(links: str, stems) -> bool:
    """A stem in one of the links (link_text)."""
    return any(stem in links for stem in stems)


def data_tables(body: str) -> tuple:
    """(data tables, [the ones with no header cell])."""
    n, bad = 0, []
    for m in _TABLE.finditer(body):
        if _ROLE_LAYOUT.search(m.group(1)):
            continue
        inner = m.group(2)
        if "<table" in inner.lower():                     # a table inside a table: layout, not data
            continue
        rows = [len(_TD.findall(r)) for r in _TR.findall(inner)]
        rows = [r for r in rows if r]
        if len(rows) < 2 or max(rows) < 2:
            continue
        n += 1
        if "<th" not in inner.lower():
            bad.append(f"a table of {len(rows)} rows and {max(rows)} columns")
    return n, bad


def _host(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(url if "//" in url else "").hostname or "").lower()
    except ValueError:
        return ""


def cdn_files(raw: str) -> tuple:
    """(fixed-version files from public library CDNs, [those without an integrity attribute])."""
    n, bad = 0, []
    for m in _SCRIPT_SRC.finditer(raw):
        tag, attrs = m.group(1).lower(), m.group(2)
        if tag == "link" and not _REL_STYLESHEET.search(attrs):
            continue
        src = next((s.group(2) for s in _SRC.finditer(attrs) if s.group(1).lower() == ("src" if tag == "script" else "href")),
                   "")
        host = _host(src)
        if not host or not any(host == h or host.endswith("." + h) for h in CDN_HOSTS):
            continue
        if not _VERSIONED.search(urllib.parse.urlsplit(src).path):
            continue                                       # "latest": the file changes, a hash can't be pinned
        n += 1
        if not re.search(r"\bintegrity\s*=", attrs, re.I):
            bad.append(f"{tag} {src[:120]}")
    return n, bad


def sells_button(low: str) -> bool:
    """An add-to-cart or buy-now label. low: the HTML, lower case."""
    for noun in _SELL_NOUNS:
        i = low.find(noun)
        while i >= 0:
            if _SELLS.search(low, max(0, i - 30), i + len(noun)):
                return True
            i = low.find(noun, i + 1)
    return False


def repeated_term(visible: str) -> Optional[str]:
    """What a word repeated far beyond any other says, or None. visible: the page's text, lower case, words separated by
    one blank and no punctuation (qc6.answer_checks._norm)."""
    words = visible.split()
    total = len(words)
    if total < WORDS_MIN:
        return None
    word, n, second = "", 0, 0
    for w, c in Counter(words).items():
        if c > second and len(w) >= 4 and w.isalpha() and w not in STOPWORDS:
            if c > n:
                word, n, second = w, c, n
            else:
                second = c
    if not n:
        return None
    if n >= TERM_MIN and n >= TERM_RATIO * max(second, 1) and n >= TERM_SHARE * total:
        nxt = f"; the next most frequent word: {second} times" if second else ""
        return f"{word!r} appears {n} times in {total} words of text{nxt}"
    return None


def default_image_names(body: str) -> tuple:
    """(content images, [file names that are a camera's or tool's default])."""
    n, bad, seen = 0, [], set()
    for m in _IMG_SRC.finditer(body):
        src = m.group(1)
        if src.startswith("data:"):
            continue
        name = urllib.parse.unquote(urllib.parse.urlsplit(src).path.rsplit("/", 1)[-1])
        stem, _dot, ext = name.rpartition(".")
        if not stem or ext.lower() in ("svg", "gif"):
            continue
        n += 1
        if _DEFAULT_NAME.match(stem) and name not in seen:
            seen.add(name)
            bad.append(name[:80])
    return n, bad


def scan(raw: str, body: str, page_url: str, visible: str, facts: Dict[str, int], add: Callable[..., None]) -> None:
    """Add this module's problems for one page (see qc6.ruleset_page_checks.scan). visible: the page's text, lower case
    (qc6.answer_checks)."""
    low = body.lower()
    home = is_home(page_url)
    facts["home"] = 1 if home else 0
    sells = bool(facts.get("priced_offers")) or sells_button(low)
    links = link_text(low) if home or sells else ""
    if home:
        if not has_link_with(links, ABOUT_STEMS):
            add("ABOUT_LINK_MISSING", "The home page has no link to an About page")
        if not has_link_with(links, CONTACT_STEMS):
            add("CONTACT_ROUTE_MISSING", "The home page has no link to a contact page, and no phone or e-mail link")
        if not _ICON.search(raw):
            add("FAVICON_MISSING", "The home page's head has no <link rel=\"icon\">")
    facts["sells"] = 1 if sells else 0
    if sells and not has_link_with(links, TERMS_STEMS):
        add("TERMS_LINK_MISSING", "The page sells and has no link to terms and conditions")
    links = low.count("<a ")
    facts["links5"] = 1 if links >= LINKS_FOR_NAV else 0
    if links >= LINKS_FOR_NAV and not _NAV.search(body):
        add("NAV_LANDMARK_MISSING", f"{links} links and no <nav> element or role=\"navigation\"")
    n, tables = data_tables(body)
    facts["data_tables"] = n
    if tables:
        add("TABLE_HEADERS_MISSING", f"{len(tables)} data table(s) with no header cell (<th>): {tables[0]}", tables)
    n, files = cdn_files(raw)
    facts["cdn_files"] = n
    if files:
        add("SCRIPT_INTEGRITY_MISSING", f"{len(files)} file(s) from a public CDN with no integrity attribute: {files[0]}",
            files)
    facts["words150"] = 1 if visible and visible.count(" ") + 1 >= WORDS_MIN else 0    # visible: one blank between words
    rep = repeated_term(visible) if facts["words150"] else None
    if rep:
        add("TERM_REPEATED", rep)
    n, names = default_image_names(body)
    facts["images"] = n
    if names:
        add("IMAGE_FILENAME_UNINFORMATIVE", f"{len(names)} image(s) with a default file name: {names[0]}", names)
