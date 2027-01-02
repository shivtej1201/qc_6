"""The ruleset backlog's trust, accessibility, security and content checks (qc6.ruleset_trust_checks, run in the same
scan record as qc6.answer_checks): About and contact links and the declared icon on the home page, a terms link where
the page sells, the navigation landmark, table headers, integrity on fixed-version CDN files, a word repeated far
beyond the others, default image file names.

New rules: never scored. Each applies only where the page has something to check."""
import asyncio
import json
import os
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import answer_checks as A  # noqa: E402
from qc6 import ruleset_trust_checks as T  # noqa: E402
from qc6 import seo_status as S  # noqa: E402
from qc6.components import component  # noqa: E402
from qc6.domain import rule_checkers as RC  # noqa: E402
from qc6.domain.rules import RULES  # noqa: E402
from qc6.domain.score_scope import scored  # noqa: E402
from qc6.ruleset_refs import REFS  # noqa: E402
from wi_fixture_shop import FixtureShop  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}
HOME, INNER = "https://shop.test/", "https://shop.test/p/kettle"
ICON = '<link rel="icon" href="/favicon.ico">'
NAV = '<nav><a href="/">Home</a><a href="/about-us">About us</a><a href="/contact">Contact</a></nav>'


def page(body="", head="", nav=NAV):
    return (f"<!doctype html><html lang=\"en\"><head><title>Fixture</title>{head}</head>"
            f"<body><header>{nav}</header><main><h1>Fixture page</h1>{body}</main></body></html>")


def rules(html, url=INNER, facts=None):
    return {r: (s, v, ex) for r, s, v, ex in A.scan(html, url, facts=facts)}


def test_registered_like_every_rule_and_never_scored():
    assert set(T.RULES) <= set(A.RULES) and set(T.APPLIES) <= set(A.APPLIES)
    for r in T.RULES:
        assert r in RULES and RC.RULE_CHECKER[r] == "answer_scan" and not scored(r), r
        assert REFS[r], r
    assert S.CATEGORY_OF["TERM_REPEATED"] == "content" and S.CATEGORY_OF["IMAGE_FILENAME_UNINFORMATIVE"] == "images"
    assert S.RULES_SINCE["TERM_REPEATED"] == 5 <= S.RULES_VERSION
    assert component("ABOUT_LINK_MISSING") == component("TERMS_LINK_MISSING") == "Trust and contact"
    assert component("SCRIPT_INTEGRITY_MISSING") == "Page resources" and component("IMAGE_FILENAME_UNINFORMATIVE") == "Images"


# ------------------------------------------------------------------ the home page: TRST-002, TRST-003, META-021
@pytest.mark.parametrize("url,home", [("https://shop.test/", True), ("https://shop.test", True),
                                      ("https://shop.test/index.html", True), ("https://shop.test/?utm=x", True),
                                      ("https://shop.test/p/1", False), ("https://shop.test/about", False), ("", False)])
def test_the_home_page_is_the_root_address(url, home):
    assert T.is_home(url) is home


def test_home_page_without_about_contact_or_icon():
    facts = {}
    got = rules(page(nav='<nav><a href="/">Home</a><a href="/shop">Shop</a></nav>'), HOME, facts)
    assert got["ABOUT_LINK_MISSING"][1] == "The home page has no link to an About page"
    assert got["CONTACT_ROUTE_MISSING"][1].startswith("The home page has no link to a contact page")
    assert got["FAVICON_MISSING"][1] == 'The home page\'s head has no <link rel="icon">'
    assert facts["home"] == 1


@pytest.mark.parametrize("nav", ['<a href="/ueber-uns">Über uns</a><a href="tel:+912012345678">Call</a>',
                                 '<a href="/company/our-story">Our story</a><a href="mailto:help@shop.test">Mail</a>',
                                 '<a href="/who-we-are">Team</a><a href="/customer-service">Help</a>'])
def test_about_and_contact_links_in_any_form(nav):
    got = rules(page(head=ICON, nav=f"<nav>{nav}</nav>"), HOME)
    assert not {"ABOUT_LINK_MISSING", "CONTACT_ROUTE_MISSING", "FAVICON_MISSING"} & set(got)


@pytest.mark.parametrize("icon", ['<link rel="shortcut icon" href="/f.ico">', '<link rel="apple-touch-icon" href="/t.png">',
                                  '<link href="/f.png" rel="icon" type="image/png">'])
def test_declared_icons(icon):
    assert "FAVICON_MISSING" not in rules(page(head=icon), HOME)


def test_other_pages_are_not_judged_for_home_page_rules():
    facts = {}
    got = rules(page(nav=""), INNER, facts)
    assert not {"ABOUT_LINK_MISSING", "CONTACT_ROUTE_MISSING", "FAVICON_MISSING"} & set(got)
    assert not {"ABOUT_LINK_MISSING", "FAVICON_MISSING"} & set(A.applicable(facts))


def test_words_outside_links_are_not_links():
    got = rules(page(head=ICON, body="<p>About us: we sell kettles. Contact us by post.</p>",
                     nav='<nav><a href="/">Home</a></nav>'), HOME)
    assert "ABOUT_LINK_MISSING" in got and "CONTACT_ROUTE_MISSING" in got


# ------------------------------------------------------------------ TRST-005
OFFER = ('<script type="application/ld+json">' + json.dumps(
    {"@context": "https://schema.org", "@type": "Product", "name": "K",
     "offers": {"@type": "Offer", "price": "10", "priceCurrency": "INR"}}) + "</script>")


@pytest.mark.parametrize("html", [page(head=OFFER), page(body='<button class="buy">Add to cart</button>'),
                                  page(body='<input type="submit" value="Buy now">')])
def test_a_page_that_sells_needs_a_terms_link(html):
    facts = {}
    assert "TERMS_LINK_MISSING" in rules(html, facts=facts) and facts["sells"] == 1


@pytest.mark.parametrize("link", ['<a href="/terms-and-conditions">T&amp;C</a>', '<a href="/agb">AGB</a>',
                                  '<a href="/legal/sale">Conditions of sale</a>', '<a href="/tos">Rules</a>'])
def test_terms_links(link):
    assert "TERMS_LINK_MISSING" not in rules(page(head=OFFER, body=f"<footer>{link}</footer>"))


def test_pages_that_dont_sell_need_no_terms_link():
    facts = {}
    rules(page(body="<p>About kettles.</p>"), facts=facts)
    assert "TERMS_LINK_MISSING" not in A.applicable(facts)


# ------------------------------------------------------------------ ACCESS-007 / ACCESS-009
def test_many_links_and_no_navigation_landmark():
    links = "".join(f'<a href="/c/{i}">Category {i}</a>' for i in range(6))
    got = rules(page(nav=f'<div class="menu">{links}</div>'))
    assert got["NAV_LANDMARK_MISSING"][1] == '6 links and no <nav> element or role="navigation"'
    assert "NAV_LANDMARK_MISSING" not in rules(page(nav=f'<div role="navigation">{links}</div>'))
    facts = {}
    rules(page(nav='<a href="/">Home</a>'), facts=facts)
    assert "NAV_LANDMARK_MISSING" not in A.applicable(facts)


def test_data_table_without_headers():
    table = "<table><tr><td>Size</td><td>1.5 l</td></tr><tr><td>Power</td><td>2 kW</td></tr></table>"
    got = rules(page(body=table))
    assert got["TABLE_HEADERS_MISSING"][1] == "1 data table(s) with no header cell (<th>): a table of 2 rows and 2 columns"


@pytest.mark.parametrize("table", [
    "<table><thead><tr><th>Spec</th><th>Value</th></tr></thead><tr><td>Size</td><td>1.5 l</td></tr></table>",
    "<table><tr><th scope='row'>Size</th><td>1.5 l</td></tr><tr><th>Power</th><td>2 kW</td></tr></table>",
    "<table role='presentation'><tr><td>a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr></table>",
    "<table><tr><td>one cell</td></tr><tr><td>another</td></tr></table>",
    "<table><tr><td>a</td><td>b</td></tr></table>"])
def test_tables_with_headers_layout_tables_and_single_rows_are_fine(table):
    assert "TABLE_HEADERS_MISSING" not in rules(page(body=table))


# ------------------------------------------------------------------ SEC-004
@pytest.mark.parametrize("tag", [
    '<script src="https://cdn.jsdelivr.net/npm/lib@3.1.2/dist/lib.min.js"></script>',
    '<script src="https://cdnjs.cloudflare.com/ajax/libs/lib/2.0.1/lib.min.js"></script>',
    '<link rel="stylesheet" href="https://unpkg.com/ui@1.4.0/ui.css">',
    '<script src="//code.jquery.com/jquery-3.7.1.min.js"></script>'])
def test_fixed_version_cdn_files_without_integrity(tag):
    facts = {}
    got = rules(page(head=tag), facts=facts)
    assert got["SCRIPT_INTEGRITY_MISSING"][1].startswith("1 file(s) from a public CDN with no integrity attribute")
    assert facts["cdn_files"] == 1


@pytest.mark.parametrize("tag", [
    '<script src="https://cdn.jsdelivr.net/npm/lib@3.1.2/dist/lib.min.js" integrity="sha384-abc" crossorigin="anonymous"></script>',
    '<script src="https://cdn.jsdelivr.net/npm/lib/dist/lib.min.js"></script>',            # "latest": can't be pinned
    '<script src="https://analytics.test/tag.js?id=1"></script>',                          # not a library CDN
    '<script src="/js/app.3f2a.js"></script>', '<link rel="preconnect" href="https://cdn.jsdelivr.net">'])
def test_pinned_latest_other_hosts_and_own_files_are_fine(tag):
    assert "SCRIPT_INTEGRITY_MISSING" not in rules(page(head=tag))


# ------------------------------------------------------------------ CONT-006
def filler(n):
    words = ["river", "stone", "garden", "window", "letter", "summer", "orange", "market", "silver", "pocket",
             "ticket", "bridge", "candle", "forest", "planet", "rocket", "pencil", "castle", "button", "jacket"]
    return " ".join(words[i % len(words)] + ("s" if i // len(words) % 2 else "") for i in range(n))


def test_a_word_repeated_far_beyond_the_others():
    text = filler(200) + " " + " ".join(["kettle"] * 30)
    _s, value, _ex = rules(page(body=f"<p>{text}</p>"))["TERM_REPEATED"]
    assert value.startswith("'kettle' appears 30 times in ") and "the next most frequent word:" in value
    assert "%" not in value and "density" not in value.lower()


@pytest.mark.parametrize("text", [
    filler(200) + " " + " ".join(["kettle"] * 12),                                   # frequent, not extreme
    " ".join(["kettle"] * 30) + " " + filler(60),                                    # a short page
    filler(300) + " " + " ".join(["about", "this", "with", "there"] * 30)])          # function words
def test_ordinary_text_is_fine(text):
    facts = {}
    assert "TERM_REPEATED" not in rules(page(body=f"<p>{text}</p>"), facts=facts)


def test_short_pages_are_not_applicable():
    facts = {}
    rules(page(body="<p>A kettle.</p>"), facts=facts)
    assert "TERM_REPEATED" not in A.applicable(facts)


# ------------------------------------------------------------------ IMG-013
@pytest.mark.parametrize("src", ["/uploads/IMG_4021.JPG", "/u/DSC00042.jpg", "/a/image1.png", "/a/Screenshot%202026-05-01.png",
                                 "/a/untitled.webp", "/a/WhatsApp-Image-2026.jpeg", "https://cdn.test/x/photo.jpg?w=300"])
def test_default_file_names(src):
    facts = {}
    got = rules(page(body=f'<img src="{src}" alt="A kettle">'), facts=facts)
    assert "IMAGE_FILENAME_UNINFORMATIVE" in got and facts["images"] == 1


@pytest.mark.parametrize("src", ["/img/steel-kettle-1-5-litre.jpg", "/img/12345.jpg", "/img/a3f9c2e1b7d4.webp",
                                 "/img/p1234.jpg", "/icons/image.svg", "data:image/png;base64,AAAA", "/img/spinner.gif"])
def test_descriptive_numbered_hashed_and_vector_files_are_fine(src):
    assert "IMAGE_FILENAME_UNINFORMATIVE" not in rules(page(body=f'<img src="{src}" alt="A kettle">'))


def test_odd_input_never_raises():
    for html in ("", "<table>", "<table><tr><td>a", "<a href>" * 10, "<script src=>", "<img src=>",
                 "<link rel=icon>", page(body="<table><tr><td>" * 50)):
        A.scan(html, HOME)
        A.scan(html, "http://[bad")


# ------------------------------------------------------------------ a real check
@pytest.fixture(scope="module")
def env(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("rtc"))
    pages = [{"body": "<table><tr><td>a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr></table>"},     # 0 table
             {"extra_head": '<script src="https://cdn.jsdelivr.net/npm/lib@3.1.2/lib.min.js"></script>'},   # 1 SRI
             {"body": '<img src="/u/IMG_4021.jpg" alt="Kettle">'},                                     # 2 file name
             {"body": '<footer><a href="/terms">Terms</a></footer>'}]                                 # 3 clean
    shop = FixtureShop(pages)
    import asyncpg

    async def wipe():
        c = await asyncpg.connect(migrated)
        await c.execute("TRUNCATE workspaces CASCADE")
        await c.close()
    asyncio.run(wipe())
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    with TestClient(app) as c:
        yield c, shop, migrated
    shop.close()


def test_a_check_reports_them_unscored(env):
    import asyncpg
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run
    c, shop, dsn = env
    j = c.post("/api/v2/lists", json={"source": "sitemap", "url": shop.base + "/sitemap.xml"}, headers=H).json()
    for _ in range(100):
        j = c.get(f"/api/v2/lists/{j['id']}").json()
        if j["status"] != "extracting":
            break
        time.sleep(0.1)
    sid = j["site_id"]
    rid = c.post(f"/api/v2/lists/{j['id']}/start", json={}, headers=H).json()["run_id"]

    async def run():
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=3, init=_init)
        await pool.execute("UPDATE sites SET settings = settings || '{\"rate_rps\": 40}'::jsonb")
        await execute_run(pool, rid)
        st = await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid)
        rows = await pool.fetch("""SELECT f.rule, fd.page_url FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                                   WHERE f.site_id = $1 AND fd.run_id = $2""", sid, rid)
        await pool.close()
        return st, rows
    status, rows = asyncio.run(run())
    assert status == "completed"
    pages_of = {}
    for r in rows:
        pages_of.setdefault(r["rule"], set()).add(r["page_url"].rsplit("/", 1)[-1])
    assert pages_of["TABLE_HEADERS_MISSING"] == {"0"}
    assert pages_of["SCRIPT_INTEGRITY_MISSING"] == {"1"}
    assert pages_of["IMAGE_FILENAME_UNINFORMATIVE"] == {"2"}
    assert pages_of["TERMS_LINK_MISSING"] == {"0", "1", "2"}      # the fixture's product pages sell; 3 links to terms
    listed = c.get(f"/api/v2/sites/{sid}/fixes?view=all").json()
    mine = [r for r in listed.get("fixes", listed.get("items", [])) if r.get("rule") in T.RULES]
    assert mine and all(r["scored"] is False for r in mine)
