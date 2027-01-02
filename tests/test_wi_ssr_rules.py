"""Website Intelligence, first rules (docs/website-intelligence/WI_0B_REFERENCE_ANALYSIS.md section 4A): read from the
server HTML the crawl already holds, no browser.

  HEAD_VALUE_UNFILLED     a template value left empty in the title / description / og: / twitter: texts
  IMAGE_ALT_IS_FILENAME   alt text that is a file name or camera code
  OG_IMAGE_SHARED         one og:image on 10+ different products' pages (cross-page, whole-site checks)
plus the SEO elements version 4 (meta keywords, Open Graph / Twitter tags, other meta tag names, tag manager IDs,
script counts) and the SEO workbook's "SEO tags" sheet. New rules: never scored (qc6.domain.score_scope)."""
import asyncio
import io
import json
import os
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import seo_checks as C  # noqa: E402
from qc6 import seo_extract as X  # noqa: E402
from qc6 import seo_status as S  # noqa: E402
from qc6.domain import rule_checkers as RC  # noqa: E402
from qc6.domain.rules import RULES  # noqa: E402
from qc6.domain.score_scope import scored  # noqa: E402
from wi_fixture_shop import FixtureShop, page_html  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}
NEW = ("HEAD_VALUE_UNFILLED", "IMAGE_ALT_IS_FILENAME", "OG_IMAGE_SHARED")


# ------------------------------------------------------------------ unfilled template values
@pytest.mark.parametrize("text", [
    "Fixture kettle at . Buy now", "EMI starting ₹ /month", "Price {{price}} | Shop", "undefined - Shop",
    "Starting at ${emi} a month", "Rs. only", "Yours for ₹ onwards", "EMI from ₹", "Kettle () in stock", "[object Object]",
    "Fixture kettle at Rs. . | Shop", "NaN off today"])
def test_template_leftovers_are_reported(text):
    found = C.unfilled_values({"title": text})
    assert found and found[0][0] == "title", text


@pytest.mark.parametrize("text", [
    "Fixture kettle | Shop", "Null and void: a novel", "Kettles from ₹1,999", "Rs. 2,999 only", "Rs 1 lakh", "$5 deals",
    "Prices in $ and €", "Pay in € or $.", "Mrs. Smith's kettles", "For more, see ...", "₹ 1,999/month", "Rs.2999",
    "Kettles under 2,000", "Undefined behaviour in C, explained"])
def test_ordinary_text_is_not_reported(text):
    assert C.unfilled_values({"title": text, "description": text}) == [], text


def test_every_head_text_is_read_and_the_first_kind_found_is_named():
    found = C.unfilled_values({"title": "Kettle | Shop", "description": "Buy at . today", "og:description": "{{desc}}",
                               "twitter:title": "EMI from ₹ /month"})
    assert [(f, k) for f, k, _ in found] == [("description", "word followed by nothing"),
                                            ("og:description", "template code"),
                                            ("twitter:title", "currency sign with no amount")]


def _rules(html, url="https://shop.test/p/1"):
    return {r[0]: r for r in C.scan(html, url)}


def test_scan_reports_an_unfilled_head_text_once_per_page_with_every_field_as_examples():
    page = page_html(1, {"title": "Fixture kettle at . | Fixture Shop", "og_description": "EMI from ₹ /month"})
    r = _rules(page)["HEAD_VALUE_UNFILLED"]
    assert r[2].startswith("title: word followed by nothing: 'Fixture kettle at . | Fixture Shop'") and "(+2 more)" in r[2]
    assert len(r[3]) == 3 and r[3][1].startswith("og:title:") and r[3][2].startswith("og:description: currency sign")
    assert "HEAD_VALUE_UNFILLED" not in _rules(page_html(2, {}))


# ------------------------------------------------------------------ alt text that is a file name
@pytest.mark.parametrize("alt,src,want", [
    ("IMG_1234", "/a.jpg", True), ("DSC0042", "/b.jpg", True), ("front-view-2.jpg", "/x.png", True),
    ("Kettle_Front_6", "/img/Kettle_Front_6.webp", True), ("kettle-6", "/img/KETTLE-6.png", True),
    ("Kettle front view", "/img/kettle-front-view.webp", False), ("Fixture kettle 6", "/k.webp", False),
    ("Model 3", "/m.jpg", False), ("", "/e.png", False), ("ab", "/ab.png", False)])
def test_alt_is_filename(alt, src, want):
    assert C.alt_is_filename(alt, src) is want


def test_scan_reports_filename_alt_with_the_image():
    r = _rules(page_html(5, {"alt": "IMG_2041"}))["IMAGE_ALT_IS_FILENAME"]
    assert r[2].startswith("1 image(s) whose alt text is a file name, e.g. alt 'IMG_2041' on https://shop.test/img/kettle-5.webp")
    assert "IMAGE_ALT_IS_FILENAME" not in _rules(page_html(5, {}))


# ------------------------------------------------------------------ one og:image on many products
def test_og_image_is_absolute_and_from_the_head_only():
    assert C.og_image(page_html(1, {"og_image": "/img/brand.png"}), "https://shop.test/p/1") == "https://shop.test/img/brand.png"
    assert C.og_image(page_html(1, {"og_image": ""}), "https://shop.test/p/1") is None
    body_only = "<html><head><title>x</title></head><body><meta property='og:image' content='/late.png'></body></html>"
    assert C.og_image(body_only, "https://shop.test/") is None


def _p(n, img, sku=None, status=200, product=True):
    return {"url": f"https://shop.test/p/{n}", "og_image": img, "http_status": status,
            "product": {"name": True, "identifier": True} if product else None,
            "product_key": C.product_key_of(X.extract(page_html(n, {"sku": sku or f"FX-{n}"}), f"https://shop.test/p/{n}"))}


def test_product_key_is_the_identifier_else_the_title():
    assert C.product_key_of(X.extract(page_html(1, {"sku": "FX-9"}), "https://shop.test/p/1")) == "id:FX-9"
    assert C.product_key_of(X.extract(page_html(1, {"sku": None}), "https://shop.test/p/1")) == "title:Fixture kettle 1 | Fixture Shop"
    assert C.product_key_of(None) is None and C.product_key_of("failed") is None


def test_og_shared_counts_different_products_not_addresses():
    ten = [_p(n, "https://shop.test/brand.png") for n in range(10)]
    got = C.og_shared(ten)
    assert len(got) == 10 and {g[1] for g in got} == {"https://shop.test/brand.png"} and {g[2] for g in got} == {10}
    assert C.og_shared(ten[:9]) == []                                          # 9 products: not reported
    variants = ten[:9] + [_p(100 + k, "https://shop.test/brand.png", sku="FX-0") for k in range(5)]
    assert C.og_shared(variants) == []                                         # variants of one product count once
    others = ten[:9] + [_p(20, "https://shop.test/brand.png", status=404), _p(21, "https://shop.test/brand.png", product=False),
                        _p(22, None)]
    assert C.og_shared(others) == []                                           # error pages, non-products, no og:image
    own = [_p(n, f"https://shop.test/{n}.png") for n in range(30)]
    assert C.og_shared(own) == []


# ------------------------------------------------------------------ SEO elements version 4
def test_extraction_v4_keeps_meta_social_tags_tag_ids_and_scripts_without_other_meta_values():
    extra = ('<meta name="keywords" content="kettle, steel"><meta property="og:locale" content="en_IN">'
             '<meta property="og:site_name" content="Fixture Shop"><meta name="twitter:card" content="summary">'
             '<meta name="site-tag-1" content="private-looking value"><meta name="site-tag-2" content="">'
             '<script src="/a.js"></script><script>var id = "GTM-FX12AB3";</script>'
             '<noscript><iframe src="https://tags.example/ns.html?id=GTM-FX12AB3"></iframe></noscript>')
    e = X.extract(page_html(7, {"extra_head": extra}), "https://shop.test/p/7")
    m = e["meta"]
    assert e["v"] == X.VERSION and X.VERSION >= 4                  # v5 (data workbook) keeps every v4 field
    assert m["keywords"] == "kettle, steel" and m["viewport"] == "width=device-width"
    assert m["og"]["og:locale"] == "en_IN" and m["og"]["og:site_name"] == "Fixture Shop" and m["og"]["og:image"] == "/img/kettle-7.webp"
    assert m["twitter"] == {"twitter:card": "summary"}
    assert m["other"] == [{"name": "site-tag-1", "empty": False, "chars": 21}, {"name": "site-tag-2", "empty": True, "chars": 0}]
    assert "private-looking value" not in json.dumps(e)                       # other meta: names and lengths only
    assert m["tag_manager_ids"] == ["GTM-FX12AB3"]
    assert m["scripts"] == 3 and m["scripts_external"] == 1                   # JSON-LD, the loader and one inline script
    assert e["structured"]["jsonld"][0]["types"] == ["Product"]                # JSON-LD still read


def test_extraction_caps_other_meta_tags_and_says_so():
    many = "".join(f'<meta name="x-tag-{k}" content="v">' for k in range(X.CAPS["meta_other"] + 5))
    e = X.extract(page_html(1, {"extra_head": many}), "https://shop.test/p/1")
    assert len(e["meta"]["other"]) == X.CAPS["meta_other"] and "meta_other" in e["truncated"]


# ------------------------------------------------------------------ registered, never scored, never PASS on old checks
def test_new_rules_are_registered_unscored_and_cross_page_where_needed():
    from qc6.workers.analysis import CROSS_PAGE_RULES
    for r in NEW:
        assert r in RULES and r in RC.RULE_CHECKER and not scored(r), r
    assert RC.RULE_CHECKER["HEAD_VALUE_UNFILLED"] == RC.RULE_CHECKER["IMAGE_ALT_IS_FILENAME"] == "seo_scan"
    assert RC.RULE_CHECKER["OG_IMAGE_SHARED"] == "og_shared" and "OG_IMAGE_SHARED" in CROSS_PAGE_RULES
    assert RC.needs_every_page_content("OG_IMAGE_SHARED", "")
    assert S.CATEGORY_OF["HEAD_VALUE_UNFILLED"] == "content" and S.CATEGORY_OF["IMAGE_ALT_IS_FILENAME"] == "images"
    assert RULES["HEAD_VALUE_UNFILLED"].severity == "high" and RULES["OG_IMAGE_SHARED"].scope == "subject"


def test_a_check_recorded_before_the_rules_shows_them_not_tested():
    base = {"modes": {}, "listed": set(), "relations": 2, "whole": True, "spot": False}
    args = dict(url="https://shop.test/p/1", found=None, local={}, page_outcome=None, capped=set(), inconclusive_links=False)
    for r in ("HEAD_VALUE_UNFILLED", "IMAGE_ALT_IS_FILENAME"):
        assert S.rule_state(r, record=base, **args) == (S.NOT_TESTED, "rule_newer")
        assert S.rule_state(r, record={**base, "rules": S.RULES_VERSION}, **args) == (S.PASS, None)
    assert S.rule_state("H2_MISSING", record=base, **args) == (S.PASS, None)   # older rules: as before


# ------------------------------------------------------------------ a real check, and the workbook
@pytest.fixture(scope="module")
def env(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("wi"))
    brand = "/img/brand-banner.png"
    pages = [{"og_image": brand} for _ in range(12)]
    pages[10]["sku"] = pages[11]["sku"] = "FX-0010"                  # two addresses of one product: 11 products share it
    pages[3]["title"] = "Fixture kettle 3 at . | Fixture Shop"
    pages[4]["og_description"] = "EMI from ₹ /month"
    pages[5]["alt"] = "IMG_2041"
    pages[6].update(photo="Kettle_Front_6.webp", alt="Kettle_Front_6")
    pages[7]["extra_head"] = ('<meta name="keywords" content="kettle"><meta name="site-tag-2" content="">'
                              '<script>var id = "GTM-FX12AB3";</script>')
    pages.append({})                                                 # 12: a product with its own photo
    pages.append({"og_image": brand, "sku": None})                   # 13: not a product page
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


def test_a_check_reports_them_unscored_and_the_workbook_lists_the_seo_tags(env):
    import asyncpg
    import openpyxl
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
        fixes = await pool.fetch("SELECT rule, subject, pages_affected FROM fixes WHERE site_id = $1", sid)
        pages = await pool.fetch("""SELECT fd.page_url FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                                    WHERE f.site_id = $1 AND f.rule = 'OG_IMAGE_SHARED' AND fd.run_id = $2""", sid, rid)
        await pool.close()
        return st, fixes, pages
    status, fixes, og_pages = asyncio.run(run())
    assert status == "completed"
    by = {}
    for f in fixes:
        by.setdefault(f["rule"], []).append(f)
    og = by["OG_IMAGE_SHARED"]
    assert len(og) == 1 and og[0]["subject"] == shop.base + "/img/brand-banner.png" and og[0]["pages_affected"] == 12
    assert {r["page_url"] for r in og_pages} == {f"{shop.base}/p/{n}" for n in range(12)}   # not 12 (own photo), not 13
    assert sum(f["pages_affected"] for f in by["HEAD_VALUE_UNFILLED"]) == 2
    assert sum(f["pages_affected"] for f in by["IMAGE_ALT_IS_FILENAME"]) == 2
    listed = c.get(f"/api/v2/sites/{sid}/fixes?view=all").json()
    rows = listed.get("fixes", listed.get("items", []))
    mine = [r for r in rows if r.get("rule") in NEW]
    assert {r["rule"] for r in mine} == set(NEW) and all(r["scored"] is False for r in mine), mine

    wb = c.get(f"/api/v2/runs/{rid}/seo/report.xlsx")
    assert wb.status_code == 200
    book = openpyxl.load_workbook(io.BytesIO(wb.content), read_only=True)
    assert "SEO tags" in book.sheetnames
    rows = list(book["SEO tags"].iter_rows(values_only=True))
    head = list(rows[0])
    assert head[0] == "Page" and head[-1] == "Recorded" and len(head) == 27
    by_url = {r[0]: dict(zip(head, r)) for r in rows[1:]}
    p7 = by_url[f"{shop.base}/p/7"]
    assert p7["Meta keywords"] == "kettle" and p7["Tag manager IDs"] == "GTM-FX12AB3" and p7["Empty meta tags"] == "site-tag-2"
    assert p7["og:image"] == "/img/brand-banner.png" and p7["Scripts"] == 2 and p7["H1"] == 1 and p7["H2"] == 1
    assert p7["Schema types"] == "Offer, Product" and p7["Recorded"] == "yes"     # the Offer node inside the Product
    assert by_url[f"{shop.base}/p/3"]["Title"] == "Fixture kettle 3 at . | Fixture Shop"
    problems = list(book["SEO problems"].iter_rows(values_only=True))
    rules_listed = {r[2]: r for r in problems[1:]}
    assert rules_listed["HEAD_VALUE_UNFILLED"][5] == "no"                     # "Scored": no
