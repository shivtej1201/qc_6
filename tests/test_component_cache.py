"""P1: the parser works out each element's component words once per page instead of once per link or image inside it.
The labels must be exactly what the old per-link walk gave: every fixture is parsed with the old walk (kept here as
the oracle) and with the parser as it is, and the whole parser output and the link relationships must be identical."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engine"))
from qcv5.crawler import html_parser as HP  # noqa: E402
from qcv5.crawler.html_parser import Parser  # noqa: E402
from qcv5.crawler.on_page_audit_engine import extract_on_page_images, extract_on_page_urls  # noqa: E402

BASE = "https://www.example.com/p/1"


def _old_identify_component(self):
    """The walk before P1, verbatim: every ancestor's words matched again for every link and image."""
    landmark = None
    for tag, attrs in reversed(self.path):
        hay = ' '.join(str(attrs.get(k) or '') for k in ('class', 'id', 'role', 'aria-label', 'itemtype',
                                                         'data-component', 'data-section')).lower()
        if hay:
            for name, words in self._COMPONENT_WORDS:
                if any(w in hay for w in words):
                    return name
        if landmark is None and tag in self._LANDMARK:
            landmark = self._LANDMARK[tag]
            if landmark != 'Main content':
                return landmark
    return landmark or 'Content Section'


def _parse(html):
    p = Parser(BASE)
    p.feed(html)
    p.close()
    return {k: v for k, v in vars(p).items() if not k.startswith("_") and k not in ("rawdata", "lasttag", "cdata_elem")}


def _both(monkeypatch, html):
    new = _parse(html)
    with monkeypatch.context() as m:
        m.setattr(Parser, "_identify_component", _old_identify_component)
        old = _parse(html)
    return old, new


def _components(state):
    return [x.get("component") for k in ("links", "images", "all_on_page_urls", "all_on_page_images")
            for x in state.get(k, []) if isinstance(x, dict)]


def _nest(inner, depth, cls):
    return "".join(f'<div class="{cls}-{i} wrap">' for i in range(depth)) + inner + "</div>" * depth


LINKS = "".join(f'<a href="/p/{i}">Item {i}</a><img src="/i/{i}.jpg" alt="i{i}">' for i in range(40))
FIXTURES = {
    "landmarks and words": """<html><head><link rel="canonical" href="/p/1"><meta property="og:image" content="/og.jpg">
        </head><body><header><nav class="mega-menu"><a href="/m1">M</a><a href="/m2">M2</a></nav>
        <div class="breadcrumb"><a href="/cat">Cat</a></div></header>
        <main><ul class="product-grid"><li><a href="/p/2">P2</a><img src="/a.jpg"></li></ul>
        <section class="related-products"><a href="/r1">R</a></section><a href="/plain">plain</a></main>
        <aside><a href="/side">S</a></aside><dialog><a href="/modal">X</a></dialog>
        <footer><a href="/about">About</a><img src="/f.png" alt=""></footer></body></html>""",
    "repeated links in one element": '<div class="footer-links">' + '<a href="/same">x</a>' * 30 + "</div>"
                                     + '<div class="hero">' + '<a href="/a">a</a><img src="/h.jpg">' * 20 + "</div>",
    "deep nesting": "<html><body><main>" + _nest(_nest(LINKS, 12, "layout") + _nest(LINKS, 6, "product-list"), 8, "page")
                    + "</main><footer>" + _nest(LINKS, 10, "col") + "</footer></body></html>",
    "attributes missing, empty, valueless, upper-case": """<body><div CLASS="Main-Menu"><a href="/u">u</a></div>
        <div class><a href="/e">e</a></div><div id=""><a href="/i">i</a></div><div hidden><a href="/h">h</a></div>
        <div ROLE="Navigation"><a href="/r">r</a></div><div aria-label="Customer reviews"><a href="/rv">rv</a></div>
        <div itemtype="https://schema.org/Review"><a href="/it">it</a></div><div data-component="footer"><a href="/dc">dc</a></div>
        <div data-section="sidebar"><a href="/ds">ds</a></div><a>no href</a><a href="">empty href</a><img><img src=""></body>""",
    "malformed and unclosed": """<body><div class="banner"><p><a href="/1">1</a><img src="/x.jpg"><br><div><a href="/2">2
        </span></span><nav><a href="/3">3</nav></div></div></div></div><a href="/4">4<footer><a href="/5">5</a>
        <div class="sidebar"<a href="/6">6</a></div><a href='/7' class=menu>7</a></body>""",
    "empty elements and self-closing": """<body><div class="header"></div><div class="footer"/><a href="/a"/>
        <section class="slider"><img src="/s1.jpg"/><img src="/s2.jpg"/><picture><source srcset="/p.webp 1x"><img src="/p.jpg"></picture>
        </section><div></div><a href="/after">after</a><video poster="/v.jpg"><source src="/v.mp4"></video></body>""",
    "head and style urls": """<html><head><link rel="alternate" hreflang="de" href="/de"><style>.a{background:url(/bg.png)}</style>
        <link rel="icon" href="/favicon.ico"></head><body><div class="footer" style="background:url(/fb.png)"><a href="/f">f</a></div>
        </body></html>""",
}


@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_parser_output_identical_to_the_old_walk(monkeypatch, name):
    old, new = _both(monkeypatch, FIXTURES[name])
    assert _components(old), "fixture must yield components"
    assert new == old


@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_link_relationships_and_images_identical(monkeypatch, name):
    def run():
        raw, rels, p = extract_on_page_urls(BASE, BASE, FIXTURES[name])
        ri, imgs = extract_on_page_images(p, "www.example.com")
        return raw, rels, p.excluded_urls, ri, imgs, p.excluded_images
    new = run()
    with monkeypatch.context() as m:
        m.setattr(Parser, "_identify_component", _old_identify_component)
        old = run()
    assert new == old


def test_labels_are_the_expected_ones():
    p = Parser(BASE)
    p.feed(FIXTURES["landmarks and words"])
    got = {x["component"] for x in p.all_on_page_urls}
    # an unclosed <img> is never popped from the path (existing behaviour, same in the old walk), so "/plain" after
    # the product grid still reads as "Product listing"; "Main content" is checked on its own below
    assert {"Navigation", "Breadcrumb", "Product listing", "Related / recommendations", "Sidebar", "Modal / popup",
            "Footer", "Head"} <= got
    q = Parser(BASE)
    q.feed('<body><main><div class="text"><a href="/m">m</a></div></main><div><a href="/c">c</a></div></body>')
    assert [x["component"] for x in q.all_on_page_urls] == ["Main content", "Content Section"]


def test_nearest_word_match_wins_over_an_outer_landmark_and_inner_landmark_over_outer_words():
    p = Parser(BASE)
    p.feed('<footer><div class="product-grid"><a href="/a">a</a></div></footer>'
           '<div class="sidebar"><nav><a href="/b">b</a></nav></div>'
           '<div class="megamenu"><main><a href="/c">c</a></main></div>')
    by = {x["url"] if "url" in x else x.get("raw_url"): x["component"] for x in p.all_on_page_urls}
    comps = [x["component"] for x in p.all_on_page_urls]
    assert comps == ["Product listing", "Navigation", "Navigation"], (comps, by)


def test_each_element_is_matched_once_however_many_links_it_holds(monkeypatch):
    calls = []
    real = Parser._component_word_match
    monkeypatch.setattr(Parser, "_component_word_match", lambda self, attrs: calls.append(1) or real(self, attrs))
    html = "<body><main>" + _nest('<a href="/x">x</a>' * 200, 15, "wrap") + "</main></body>"
    p = Parser(BASE)
    p.feed(html)
    assert len(p.all_on_page_urls) == 200
    # once per element: the 200 anchors, the 15 wrappers, <main> and <body> (the old walk: ~200 x 18 = 3,600)
    assert len(calls) == 200 + 15 + 2


def test_an_element_seen_again_after_its_attrs_were_freed_is_never_given_a_stale_label():
    """The cache keeps each attrs dict alive, so a later element can't reuse its id; still checked by identity."""
    p = Parser(BASE)
    p.feed('<div class="footer"><a href="/1">1</a></div>' * 50 + '<div class="hero"><a href="/2">2</a></div>' * 50)
    comps = [x["component"] for x in p.all_on_page_urls]
    assert comps == ["Footer"] * 50 + ["Banner / carousel"] * 50


def test_a_large_document_matches_the_old_walk(monkeypatch):
    blocks = []
    for i in range(300):
        cls = ("product-card", "footer-col", "nav-menu", "review", "layout", "", "sidebar", "hero")[i % 8]
        blocks.append(_nest(f'<a href="/p/{i}">p</a><img src="/i/{i}.jpg"><a href="/q/{i}">q</a>', 1 + i % 18, cls or "x"))
    html = "<html><body><header>" + "".join(blocks[:40]) + "</header><main>" + "".join(blocks[40:260]) + \
           "</main><footer>" + "".join(blocks[260:]) + "</footer></body></html>"
    old, new = _both(monkeypatch, html)
    assert len(new["all_on_page_urls"]) == 600
    assert new == old


def test_a_new_parser_starts_with_an_empty_cache():
    a, b = Parser(BASE), Parser(BASE)
    a.feed('<div class="footer"><a href="/1">1</a></div>')
    assert a._component_words and not b._component_words
    assert HP.Parser is Parser
