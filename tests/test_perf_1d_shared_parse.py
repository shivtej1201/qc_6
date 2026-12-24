"""PERF-1D: one tokenization per page (qcv5 html_tee) gives exactly what three separate passes gave.

For every page of a fixed corpus and of a seeded random corpus (malformed, truncated, unusual markup), the V5 Parser's
whole state, the collapsed link relationships, the layout SimHash and the SEO elements are compared between the old
separate passes and the shared tokenization."""
from __future__ import annotations

import importlib.util
import os
import random

# Set before any qc6 module reads its settings (as the other test modules do): settings are read once, at import.
os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qcv5.crawler.html_tee import TeeParser  # noqa: E402
from qcv5.crawler.on_page_audit_engine import extract_on_page_urls  # noqa: E402
from qc6 import seo_extract  # noqa: E402
from qc6.domain import templates as T  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = "https://shop.example.com/c/shoes/page-2"

TOKENIZER_FIELDS = {"rawdata", "lasttag", "interesting", "cdata_elem", "lineno", "offset", "_escapable", "_pending",
                    "_pending_len", "_parse_threshold", "_support_cdata", "convert_charrefs", "scripting", "tee",
                    "tee_error", "_HTMLParser__starttag_text"}

FRAGMENTS = [
    "<!doctype html>", "<html lang='en'>", "<head>", "</head>", "<body class='home page-12'>", "</body>", "</html>",
    "<title>Shoes &amp; boots</title>", "<title>Unclosed title", "<meta name=description content='Cheap &quot;shoes&quot;'>",
    "<meta name='robots' content='noindex, nofollow'>", "<meta name=googlebot content=nosnippet>",
    "<link rel=canonical href='/c/shoes'>", "<link rel='alternate' hreflang='de' href='https://shop.example.de/'>",
    "<link rel=alternate media='only screen' href='https://m.shop.example.com/'>", "<base href='https://cdn.example.com/x/'>",
    "<nav class='main-nav'><ul><li><a href='/a'>A</a></li><li><a href='/b?x=1#f'>B</a></li></ul></nav>",
    "<footer id=footer><a href='/about'>About</a> <a href='mailto:a@b.c'>Mail</a></footer>",
    "<a href='javascript:void(0)'>js</a>", "<a href='tel:+1'>tel</a>", "<a href=''>empty</a>", "<a href='#top'>top</a>",
    "<a href='//other.example.org/p'>other</a>", "<a href='HTTP://Shop.Example.com/UPPER/../x'>up</a>",
    "<a href='http://[bad'>bad</a>", "<a href='/dup'>dup</a>", "<a href='/dup'>dup again</a>", "<a href=/dup>dup 3</a>",
    "<h1>Heading <b>one</b></h1>", "<h2><img src=h.png alt='Alt heading'></h2>", "<h3>", "<h1></h1>",
    "<img src='/i/1.jpg' alt='IMG_1234.JPG'>", "<img src=/i/2.png>", "<img srcset='/a.jpg 1x, /b.jpg 2x' alt=''>",
    "<picture><source srcset='/p.webp'><img src='/p.jpg' alt='p'></picture>",
    "<script type='application/ld+json'>{\"@type\":\"Product\",\"name\":\"X\",\"offers\":{\"price\":\"9\"}}</script>",
    "<script type='application/ld+json'>{broken json</script>", "<script>var a = '<a href=/no>';</script>",
    "<style>.x{background:url('/bg.png')}</style>", "<div style=\"background-image:url('/inline.png')\">bg</div>",
    "<div itemscope itemtype='https://schema.org/Offer'><span itemprop='price'>1</span></div>",
    "<div typeof='Product' vocab='https://schema.org/'><span property='name'>N</span></div>",
    "<meta property='og:title' content='OG'>", "<svg><title>svg title</title><path d='M0'/></svg>",
    "<!-- comment <a href=/c> -->", "<![CDATA[ x ]]>", "<?php echo 1 ?>", "<!bogus>", "&copy; &#169; &#xA9; &nosuch;",
    "<p>Text with < lone bracket and & amp</p>", "<div class=\"a\"<p>broken attr</div>", "<b><i>mis</b></i>",
    "<table><tr><td>c<td>d</table>", "<form action='/search'><input name=q></form>", "<iframe src='/frame'></iframe>",
    "<area href='/area'>", "<div data-pagetype='PLP'>", "<textarea><a href=/ta></textarea>", "<noscript><a href=/ns>x</a></noscript>",
    "\n\n", "    ", "<p>über ünïcödé — ✓</p>", "<A HREF='/Caps'>Caps</A>", "<br/>", "<img/>", "<a href=/x/>slash</a>",
]
ENDINGS = ["", "<a href='/trailing", "<", "&am", "&#12", "<!--", "</di", "<script>never closed", "text at the end",
           "<title>t", "<h2>open heading"]


def corpus():
    spec = importlib.util.spec_from_file_location("bench_site", os.path.join(ROOT, "scripts", "bench_site.py"))
    bs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bs)
    pages = [bs.page(i, "127.0.0.1:9").decode() for i in range(5)]
    pages += ["", "plain text, no tags", "<html><body>" + "".join(FRAGMENTS) + "</body></html>"]
    pages += ["<ul>" + "".join(f"<li><a href='/p/{k % 300}'>L{k}</a></li>" for k in range(2000)) + "</ul>"]   # many, repeated
    rng = random.Random(1201)
    for _ in range(400):
        doc = "".join(rng.choice(FRAGMENTS) for _ in range(rng.randint(1, 60))) + rng.choice(ENDINGS)
        pages.append(doc)
    clean = [f for f in FRAGMENTS if "[bad" not in f]          # and 400 more that never hit the urljoin error above
    for _ in range(400):
        pages.append("".join(rng.choice(clean) for _ in range(rng.randint(1, 80))) + rng.choice(ENDINGS))
    return pages


def _state(parser):
    out = {}
    for k, v in vars(parser).items():
        if k in TOKENIZER_FIELDS:
            continue
        if hasattr(v, "hexdigest"):                          # running hash objects compare by digest
            v = v.hexdigest()
        elif k == "_component_words":                        # per-element memo keyed by object id: compare contents
            v = list(v.values())
        out[k] = v
    return out


def _old(html):
    try:
        raw, rels, parser = extract_on_page_urls(BASE, BASE, html)
    except ValueError as e:      # pre-existing on main: e.g. href="http://[bad" makes urljoin raise (see the PR notes)
        return ("raises", str(e))
    fp = T.simhash(html)
    try:
        el = seo_extract.extract(html, BASE)
    except Exception as e:                                   # noqa: BLE001
        el = ("error", type(e).__name__)
    return raw, rels, _state(parser), fp, el


def _new(html):
    sk, sx = T.skeleton(), seo_extract.parser(BASE)
    try:
        raw, rels, parser = extract_on_page_urls(BASE, BASE, html, None, (sk, sx), (sx,))
    except ValueError as e:
        return ("raises", str(e))
    fp = T.simhash_of(sk.paths)
    try:
        el = seo_extract.extract(html, BASE, fed=sx, error=getattr(sx, "tee_error", None))
    except Exception as e:                                   # noqa: BLE001
        el = ("error", type(e).__name__)
    return raw, rels, _state(parser), fp, el


@pytest.mark.parametrize("i_html", list(enumerate(corpus())), ids=lambda x: f"page{x[0]}")
def test_shared_tokenization_gives_identical_results(i_html):
    _, html = i_html
    if not html:                                             # FingerprintEngine never parses an empty page
        return
    old, new = _old(html), _new(html)
    if old[0] == "raises" or new[0] == "raises":
        assert new == old                                    # both fail the same way
        return
    assert new[0] == old[0]                                  # raw link occurrences
    assert new[1] == old[1]                                  # collapsed relationships: urls, types, anchors, locations
    assert new[2] == old[2]                                  # the whole V5 Parser state (links, images, meta, title, ...)
    assert new[3] == old[3]                                  # layout SimHash
    assert new[4] == old[4]                                  # SEO elements, line numbers included


def test_an_error_in_one_parser_stops_only_that_parser():
    from html.parser import HTMLParser

    class Boom(HTMLParser):
        def __init__(self):
            super().__init__()
            self.seen = []

        def handle_starttag(self, tag, attrs):
            self.seen.append(tag)
            if tag == "b":
                raise RuntimeError("boom")

    class Count(HTMLParser):
        def __init__(self):
            super().__init__()
            self.tags = []

        def handle_starttag(self, tag, attrs):
            self.tags.append(tag)

    boom, count = Boom(), Count()
    tee = TeeParser([boom, count]).run("<a><b><c><d>")
    assert boom.seen == ["a", "b"] and isinstance(boom.tee_error, RuntimeError)
    assert count.tags == ["a", "b", "c", "d"] and getattr(count, "tee_error", None) is None
    assert tee.error_of(boom) is boom.tee_error


def test_close_time_events_reach_only_the_closers():
    from html.parser import HTMLParser

    class Data(HTMLParser):
        def __init__(self):
            super().__init__()
            self.data = []

        def handle_data(self, d):
            self.data.append(d)

    feeder, closer = Data(), Data()
    TeeParser([feeder, closer]).run("<p>x</p>&am", closers=[closer])    # "&am" waits for more input until close()
    solo_f, solo_c = Data(), Data()
    solo_f.feed("<p>x</p>&am")
    solo_c.feed("<p>x</p>&am")
    solo_c.close()
    assert feeder.data == solo_f.data and closer.data == solo_c.data and closer.data != feeder.data


def test_parsers_with_other_charref_handling_are_refused():
    from html.parser import HTMLParser
    with pytest.raises(ValueError):
        TeeParser([HTMLParser(convert_charrefs=False)])
