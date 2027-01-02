"""Each rule fires on the smallest page (or record) that has the problem, through the code that produces it in a real
check, and stays quiet on the same page without the problem.

Written for the 38 rules that no test named (full audit, 2 January 2027, T-1). Most come from the V5 page engine: HTML
-> V5 issue code -> qc6.workers.coverage.map_issue (the production mapping) -> V6 rule, so a test fails if either the
detection or the mapping breaks. The others come from V6 checkers (head placement, EMI, product data, host policy,
browser visits) and are called the same way a check calls them. Neutral test domains only.

These tests describe the current behaviour; they change no rule, threshold, severity or score.
"""
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engine"))

from qcv5.audit.on_page_issue_rules import link_issues, source_issues  # noqa: E402
from qcv5.audit.seo_audit import lastmod_state, page_facts, page_issues, url_structure_issues  # noqa: E402

from qc6 import host_audit, product, schema_check, seo_checks  # noqa: E402
from qc6.domain.rules import RULES  # noqa: E402
from qc6.workers.coverage import map_issue  # noqa: E402

PAGE = "https://shop.example.test/p"
HOST = "shop.example.test"


def _v6(code, category, target="", page=PAGE, status=None, el=""):
    """The V6 rule a V5 row becomes, through the production mapping."""
    row = {"rule_code": code, "category": category, "element_type": el, "page_url": page, "subject_url": target,
           "found_url": target, "detail": "", "http_status": status, "location": "", "final_url": "",
           "hop_count": None, "anchor_or_alt_text": ""}
    it = map_issue(row, 1, HOST)
    return it.rule if it else None


# ------------------------------------------------------------------ page HTML (V5 page engine)
def _page(html, url=PAGE, ct="text/html; charset=utf-8"):
    """{V5 code: category} for one page, as the crawl's page audit finds them."""
    from qcv5.crawler.on_page_audit_engine import extract_on_page_urls
    _, rels, parser = extract_on_page_urls(url, url, html)
    f = page_facts("J", url, url, parser, rels, "", "now", ct)
    f["source_page_url"] = url
    return {code: cat for cat, code, _, _ in page_issues(f, {url})}


DESC = "A description of this page that is long enough for results. " * 2          # 124 characters: 70-160 is fine
HEAD = ('<meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        '<title>A clear page title for the test shop</title>'
        '<meta name="description" content="' + DESC + '">'
        '<link rel="canonical" href="https://shop.example.test/p">'
        '<meta property="og:title" content="T"><meta property="og:description" content="D">'
        '<meta property="og:image" content="https://shop.example.test/i.jpg">'
        '<script type="application/ld+json">{"@context":"https://schema.org","@type":"WebPage","name":"p"}</script>')
BODY = '<h1>Shop</h1><h2>Part</h2><p>' + "word " * 80 + '</p><a href="/q">Next</a>'


def good(head="", body="", lang=' lang="en"'):
    return f"<!doctype html><html{lang}><head>{HEAD}{head}</head><body>{BODY}{body}</body></html>"


HREFLANG_OK = ('<link rel="alternate" hreflang="en" href="https://shop.example.test/p">'
               '<link rel="alternate" hreflang="x-default" href="https://shop.example.test/p">')

PAGE_CASES = [
    # (V5 code, the same page with the problem, V6 rule)
    ("META_DESCRIPTION_MISSING", good().replace('<meta name="description" content="' + DESC + '">', ""),
     "DESCRIPTION_MISSING"),
    ("MULTIPLE_TITLE_TAGS", good(head="<title>A second title on the same page</title>"), "TITLE_MULTIPLE"),
    ("META_DESCRIPTION_TOO_LONG", good().replace(DESC, "A description that runs on. " * 8), "DESCRIPTION_TOO_LONG"),
    ("MULTIPLE_META_DESCRIPTIONS",
     good(head='<meta name="description" content="' + "Another description for the same page here. " * 2 + '">'),
     "DESCRIPTION_MULTIPLE"),
    ("HEADING_LEVEL_SKIPPED", good().replace("<h2>Part</h2>", "<h3>Part</h3>"), "HEADING_LEVEL_SKIPPED"),
    ("CANONICAL_OUTSIDE_HEAD", good(body='<link rel="canonical" href="https://shop.example.test/p">'),
     "CANONICAL_OUTSIDE_HEAD"),
    ("HREFLANG_INVALID_CODE", good(head=HREFLANG_OK + '<link rel="alternate" hreflang="english" '
                                                      'href="https://shop.example.test/en">'), "HREFLANG_INVALID_CODE"),
    ("HREFLANG_MISSING_SELF_REFERENCE",
     good(head='<link rel="alternate" hreflang="en" href="https://shop.example.test/en">'
               '<link rel="alternate" hreflang="x-default" href="https://shop.example.test/en">'), "HREFLANG_NO_SELF"),
    ("HREFLANG_CONFLICT", good(head=HREFLANG_OK + '<link rel="alternate" hreflang="en" '
                                                  'href="https://shop.example.test/other">'), "HREFLANG_CONFLICT"),
    ("INTERNAL_NOFOLLOW_LINKS", good(body='<a href="/r" rel="nofollow">R</a>'), "INTERNAL_NOFOLLOW"),
    ("PAGE_NOFOLLOW", good(head='<meta name="robots" content="index,nofollow">'), "PAGE_NOFOLLOW"),
    ("OPEN_GRAPH_INCOMPLETE",
     good().replace('<meta property="og:image" content="https://shop.example.test/i.jpg">', ""), "OPEN_GRAPH_INCOMPLETE"),
    ("HTML_EMPTY", '<html><head><meta charset="utf-8"></head><body></body></html>', "PAGE_EMPTY"),
]


def test_the_clean_page_raises_none_of_these():
    found = _page(good())
    assert not set(found) & {c for c, _, _ in PAGE_CASES}, found
    assert not set(_page(good(head=HREFLANG_OK))) & {"HREFLANG_INVALID_CODE", "HREFLANG_MISSING_SELF_REFERENCE",
                                                      "HREFLANG_CONFLICT"}


@pytest.mark.parametrize("code,html,rule", PAGE_CASES, ids=[r for _, _, r in PAGE_CASES])
def test_page_rule_fires(code, html, rule):
    found = _page(html)
    assert code in found, sorted(found)
    assert _v6(code, found[code]) == rule


# ------------------------------------------------------------------ URL shape (V5, per page address)
@pytest.mark.parametrize("url,code,rule", [
    ("https://shop.example.test/Shop/p", "URL_HAS_UPPERCASE", "URL_UPPERCASE"),
    ("https://shop.example.test/shop_items/p", "URL_HAS_UNDERSCORES", "URL_UNDERSCORES"),
    ("https://shop.example.test/shop//p", "URL_DOUBLE_SLASH", "URL_DOUBLE_SLASH"),
    ("https://shop.example.test/shop/p?ref=home", "SITEMAP_URL_HAS_PARAMETERS", "SITEMAP_URL_PARAMETERS"),
])
def test_url_rule_fires(url, code, rule):
    found = {c: cat for cat, c, _, _ in url_structure_issues(url)}
    assert code in found, found
    assert _v6(code, found[code], page=url) == rule


def test_a_clean_address_raises_no_url_rule():
    assert url_structure_issues("https://shop.example.test/shop/blue-shirt") == []


# ------------------------------------------------------------------ sitemap source pages (V5, the fetch of each URL)
def _src(**kw):
    r = {"crawl_state": "COMPLETED", "http_status": 200, "error_type": "", "remark": "", "error_message": "",
         "redirect_count": 0, "initial_http_status": 200, "final_url": PAGE, "normalized_source_url": PAGE,
         "content_type": "text/html; charset=utf-8", "html_truncated": 0, "html_bytes": 5000,
         "url_relationships": 4, "page_title": "A clear page title for the test shop", "response_time_ms": 120,
         "page_type": "PDP", "business": "Shop"}
    r.update(kw)
    return r


def _source(row, canon=(1, PAGE), anchors=3):
    return {code: cat for cat, code, _, _ in source_issues(row, canon, anchors)}


SOURCE_CASES = [
    ("SOURCE_CLIENT_ERROR", _src(http_status=400), {}, "PAGE_CLIENT_ERROR"),
    ("SOURCE_ACCESS_DENIED", _src(http_status=403), {}, "PAGE_CLIENT_ERROR"),
    ("SOURCE_SERVER_ERROR", _src(http_status=503), {}, "PAGE_SERVER_ERROR"),
    ("SOURCE_TIMEOUT", _src(crawl_state="TIMED_OUT", http_status=None), {}, "PAGE_UNREACHABLE"),
    ("SOURCE_FETCH_FAILED", _src(crawl_state="FAILED", http_status=None, error_type="DNS Error"), {}, "PAGE_UNREACHABLE"),
    ("SOURCE_BROKEN_REDIRECT", _src(crawl_state="FAILED", http_status=None, error_type="Redirect Loop"), {},
     "PAGE_UNREACHABLE"),
    ("SOURCE_ROBOTS_BLOCKED", _src(crawl_state="BLOCKED", http_status=None, error_type="ROBOTS"), {},
     "SITEMAP_URL_BLOCKED_BY_ROBOTS"),
    ("SOURCE_UNSAFE", _src(crawl_state="BLOCKED", http_status=None, error_type="SSRF"), {}, "SITEMAP_URL_PRIVATE"),
    ("SITEMAP_URL_REDIRECTS", _src(redirect_count=1, initial_http_status=301), {}, "SITEMAP_URL_REDIRECTS"),
    ("NON_HTML_SOURCE", _src(content_type="application/pdf"), {}, "SITEMAP_URL_NOT_HTML"),
    ("PAGE_TRUNCATED", _src(html_truncated=1), {}, "PAGE_TOO_LARGE_TO_AUDIT"),
    ("NO_LINKS_EXTRACTED", _src(), {"anchors": 0}, "PAGE_NO_LINKS"),
    ("SITEMAP_URL_NOT_CANONICAL", _src(), {"canon": (1, "https://shop.example.test/elsewhere")}, "CANONICAL_ELSEWHERE"),
]


def test_a_healthy_source_page_raises_none_of_these():
    found = _source(_src())
    assert not set(found) & {c for c, _, _, _ in SOURCE_CASES}, found


@pytest.mark.parametrize("code,row,kw,rule", SOURCE_CASES, ids=[c for c, _, _, _ in SOURCE_CASES])
def test_source_page_rule_fires(code, row, kw, rule):
    found = _source(row, **kw)
    assert code in found, sorted(found)
    assert _v6(code, found[code], status=row["http_status"]) == rule


# ------------------------------------------------------------------ links (V5, each validated destination)
def _link(**kw):
    r = {"internal_external": "INTERNAL", "element_type": "ANCHOR", "found_url": "https://shop.example.test/q",
         "normalized_url": "https://shop.example.test/q", "source_page_url": PAGE, "status_bucket": "2xx",
         "http_status": 200, "initial_status": 200, "hop_count": 0, "error_type": "", "status_classification": "",
         "validation_state": "DONE", "base_validation_source": "", "error_message": ""}
    r.update(kw)
    return r


LINK_CASES = [
    ("REDIRECT_UNRESOLVED", _link(status_bucket="3xx", http_status=302, initial_status=301, hop_count=1),
     "LINK_REDIRECT_UNRESOLVED"),
    ("UNSAFE_DESTINATION", _link(status_bucket="Other errors", http_status=None, status_classification="Blocked (SSRF)",
                                 normalized_url="https://10.0.0.5/admin"), "LINK_TO_PRIVATE_ADDRESS"),
    ("INSECURE_HTTP_LINK", _link(normalized_url="http://shop.example.test/q", found_url="http://shop.example.test/q"),
     "LINK_INSECURE_HTTP"),
]


def test_a_healthy_link_raises_nothing():
    assert link_issues(_link()) == []


@pytest.mark.parametrize("code,row,rule", LINK_CASES, ids=[r for _, _, r in LINK_CASES])
def test_link_rule_fires(code, row, rule):
    found = {c: cat for cat, c, _, _ in link_issues(row)}
    assert code in found, found
    assert _v6(code, found[code], target=row["normalized_url"], el="ANCHOR") == rule


def test_an_insecure_canonical_is_a_signal_rule_not_a_link_rule():
    row = _link(element_type="CANONICAL", normalized_url="http://shop.example.test/p")
    found = {c: cat for cat, c, _, _ in link_issues(row)}
    assert _v6("INSECURE_HTTP_LINK", found["INSECURE_HTTP_LINK"], target=row["normalized_url"]) == "SIGNAL_URL_INSECURE_HTTP"


# ------------------------------------------------------------------ sitemap lastmod (V5 sitemap audit)
def test_lastmod_in_the_future():
    now = "2027-01-02T10:00:00Z"
    assert lastmod_state("2027-03-01", now) == "FUTURE"
    assert lastmod_state("2027-01-03", now) == ""                  # within a day: clocks and time zones differ
    assert lastmod_state("2026-12-30", now) == ""
    assert _v6("SITEMAP_LASTMOD_FUTURE", "SITEMAP", target=PAGE, page="https://shop.example.test/sitemap.xml") \
        == "SITEMAP_LASTMOD_FUTURE"


# ------------------------------------------------------------------ V6 checkers
def test_description_outside_head():
    late = good().replace("</head><body>", '</head><body><meta name="description" content="Late description">')
    assert "DESCRIPTION_OUTSIDE_HEAD" in {r for r, *_ in seo_checks.scan(late, PAGE)}
    assert "DESCRIPTION_OUTSIDE_HEAD" not in {r for r, *_ in seo_checks.scan(good(), PAGE)}


def _product(offer):
    return ('<html><head><script type="application/ld+json">{"@context":"https://schema.org","@type":"Product",'
            f'"name":"Blue shirt","image":"https://shop.example.test/s.jpg","sku":"S1","offers":{offer}}}</script>'
            '</head><body><h1>Blue shirt</h1></body></html>')


OFFER = '{"@type":"Offer","price":"1499.00","priceCurrency":"INR","availability":"https://schema.org/InStock"}'


def _emi(html):
    return {r for r, _, _ in schema_check.findings(PAGE, schema_check.check(html, PAGE, {"min_price": 100}))}


def test_emi_missing_and_invalid():
    assert "EMI_MISSING" in _emi(_product(OFFER))                              # a price, and no EMI anywhere
    mentioned = _product(OFFER).replace("<h1>Blue shirt</h1>", "<h1>Blue shirt</h1><p>EMI available</p>")
    assert "EMI_INVALID" in _emi(mentioned)                                    # EMI named, with no amount
    fine = _product(OFFER).replace("<h1>Blue shirt</h1>", "<h1>Blue shirt</h1><p>EMI from ₹250 per month</p>")
    assert not _emi(fine) & {"EMI_MISSING", "EMI_INVALID"}


def _product_rules(html):
    page = {"url": PAGE, "template_id": 1, "product": product.extract(html), "site_type": "PDP", "http_status": 200}
    return {rule for _, rule, _ in product.problems([page])}


def test_product_name_and_currency_missing():
    assert not _product_rules(_product(OFFER)) & {"PRODUCT_NAME_MISSING", "PRODUCT_CURRENCY_MISSING"}
    assert "PRODUCT_NAME_MISSING" in _product_rules(_product(OFFER).replace('"name":"Blue shirt",', ""))
    assert "PRODUCT_CURRENCY_MISSING" in _product_rules(_product(OFFER.replace(',"priceCurrency":"INR"', "")))
    assert "PRODUCT_CURRENCY_MISSING" in _product_rules(_product(OFFER.replace('"INR"', '"Rupees"')))   # not a 3-letter code


def _host_db(path):
    c = sqlite3.connect(path)
    c.executescript("""
      CREATE TABLE on_page_source_pages (job_id, source_page_url, page_type);
      CREATE TABLE on_page_link_relationships (id INTEGER PRIMARY KEY, job_id, source_page_url, found_url,
        normalized_found_url, found_url_type, found_url_scope, representative_location, occurrence_count);
      CREATE TABLE on_page_validation_cache (job_id, normalized_url, http_status, status_bucket, final_url,
        first_seen_source_url);
      CREATE TABLE on_page_image_relationships (id INTEGER PRIMARY KEY, job_id, source_page_url, image_url,
        normalized_image_url, image_type, representative_location, occurrence_count);
      CREATE TABLE on_page_image_validation_cache (job_id, normalized_url, http_status, status_bucket, final_url,
        first_seen_source_url);
    """)
    c.execute("INSERT INTO on_page_source_pages VALUES ('J', ?, 'PDP')", (PAGE,))
    c.execute("INSERT INTO on_page_link_relationships (job_id, source_page_url, found_url, normalized_found_url, "
              "found_url_type, found_url_scope, representative_location, occurrence_count) VALUES (?,?,?,?,?,?,?,?)",
              ("J", PAGE, "https://api.example.test/x", "https://api.example.test/x", "ANCHOR", "INTERNAL", "Footer", 1))
    c.commit()
    c.close()


def test_other_subdomain_is_reported_only_when_the_site_flags_it(tmp_path):
    db = str(tmp_path / "coverage.db")
    _host_db(db)
    assert host_audit.Policy(HOST).classify("api.example.test") == "Other subdomain"
    assert host_audit.findings(db, "J", host_audit.Policy(HOST)) == []            # not flagged by default
    flagged = host_audit.Policy(HOST, {"flag": ["QA", "UAT", "Dev / staging", "Other subdomain"]})
    assert [(r, h) for _, r, h, _, _ in host_audit.findings(db, "J", flagged)] == [
        ("ENV_URL_OTHER_SUBDOMAIN", "api.example.test")]


def test_slow_response_to_tap():
    from qc6.workers.visit import VisitResult
    from qc6.workers.visit_stage import INP_POOR_MS, findings_from

    def rules(inp):
        vs = [VisitResult(f"https://shop.example.test/p/{i}", d, 1, vitals={"LCP": 900, "CLS": 0.0, "INP": inp})
              for i in range(2) for d in ("desktop", "mobile")]
        return {it.rule for it in findings_from(vs, HOST)["items"]}

    assert "SLOW_RESPONSE_TO_TAP" in rules(INP_POOR_MS + 150)
    assert "SLOW_RESPONSE_TO_TAP" not in rules(INP_POOR_MS)                     # the threshold itself is not poor


# ------------------------------------------------------------------ the list itself
COVERED = ({r for _, _, r in PAGE_CASES} | {"URL_UPPERCASE", "URL_UNDERSCORES", "URL_DOUBLE_SLASH", "SITEMAP_URL_PARAMETERS"}
           | {r for _, _, _, r in SOURCE_CASES} | {r for _, _, r in LINK_CASES}
           | {"SITEMAP_LASTMOD_FUTURE", "DESCRIPTION_OUTSIDE_HEAD", "EMI_MISSING", "EMI_INVALID", "PRODUCT_NAME_MISSING",
              "PRODUCT_CURRENCY_MISSING", "ENV_URL_OTHER_SUBDOMAIN", "SLOW_RESPONSE_TO_TAP"})


def test_every_covered_code_is_a_real_rule():
    assert COVERED <= set(RULES), COVERED - set(RULES)
    assert len(COVERED) == 38
