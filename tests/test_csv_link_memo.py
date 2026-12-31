"""The CSV package works out the link rules once per distinct input and reuses the answer for the other placements
(LinkIssueMemo). It must give exactly what link_issues gives on every row: generated rows over every value the rules
read, in an order where pages switch scheme, plus the cache bound clearing on the way."""
import itertools
import random

from qcv5.audit.on_page_issue_rules import link_issues
from qcv5.reports.on_page_csv_packager import URL_COLS, URL_HEADER, LinkIssueMemo

POOLS = {
    "internal_external": ["INTERNAL", "EXTERNAL", "INVALID", "OTHER", None],
    "element_type": ["ANCHOR", "CANONICAL", "HREFLANG", "IMG", "SCRIPT", "FORM", None],
    "base_validation_source": ["NEW_CHECK", "REUSED", "NOT_REQUESTED", None],
    "validation_state": ["VALIDATED", "FAILED", None, ""],
    "status_bucket": ["2xx", "3xx", "4xx", "5xx", "TIMEOUT", "BLOCKED", None],
    "http_status": [200, 301, 302, 404, 410, 500, 503, None],
    "initial_status": [200, 301, 302, 404, None],
    "hop_count": [0, 1, 2, 5, None],
    "error_type": ["", "TIMEOUT", "DNS", "TLS", None],
    "status_classification": ["", "OK", "REDIRECT", "CLIENT_ERROR", "SERVER_ERROR", None],
    "error_message": ["", "connect timeout", "name not resolved", None],
}
PAGES = ["https://a.example.test/p/1", "http://a.example.test/p/2", "HTTPS://a.example.test/p/3", "/relative", "", None]
LINKS = ["http://b.example.test/x", "https://b.example.test/y", "HTTP://b.example.test/z", "mailto:x@example.test",
         "//cdn.example.test/z", "", None]


def _rows(n, seed):
    rnd = random.Random(seed)
    page = PAGES[0]
    for i in range(n):
        if rnd.random() < 0.2:                                   # mostly grouped by page, sometimes switching
            page = rnd.choice(PAGES)
        r = [None] * len(URL_HEADER)
        for k, pool in POOLS.items():
            r[URL_COLS[k]] = rnd.choice(pool)
        r[URL_COLS["source_page_url"]] = page
        r[URL_COLS["normalized_url"]] = rnd.choice(LINKS)
        r[URL_COLS["found_url"]] = f"{rnd.choice(LINKS)}#{i}"     # found_url only matters for malformed links
        yield tuple(r)


def test_same_issues_as_the_rules_on_every_row():
    memo = LinkIssueMemo()
    rows = list(_rows(30_000, 7))
    for row in rows:
        assert memo.issues(row) == link_issues(dict(zip(URL_HEADER, row))), row
    kinds = {t for row in rows for _c, t, _s, _d in link_issues(dict(zip(URL_HEADER, row)))}
    assert {"INVALID_URL", "INSECURE_HTTP_LINK"} <= kinds and len(kinds) >= 6   # the rows reach the rules' branches


def test_reused_like_a_real_crawl():
    """A crawl places the same destinations on many pages: each destination has one status, so the rules run once per
    distinct status, not once per placement."""
    rnd = random.Random(5)
    dests = [next(_rows(1, 100 + i)) for i in range(40)]           # 40 destinations, each with its own status
    memo = LinkIssueMemo()
    n = 0
    for p in range(500):
        page = f"https://a.example.test/p/{p}"
        for d in rnd.sample(dests, 20):
            row = list(d)
            row[URL_COLS["source_page_url"]] = page
            row = tuple(row)
            assert memo.issues(row) == link_issues(dict(zip(URL_HEADER, row)))
            n += 1
    assert n == 10_000 and len(memo.memo) <= 40


def test_bounded_caches_give_the_same_answers():
    memo = LinkIssueMemo(cap=5)
    for row in itertools.islice(_rows(5_000, 11), None):
        assert memo.issues(row) == link_issues(dict(zip(URL_HEADER, row)))
        assert len(memo.memo) <= 5 and len(memo.dest) <= 5


def test_malformed_link_text_is_never_reused():
    memo = LinkIssueMemo()
    base = list(next(_rows(1, 3)))
    base[URL_COLS["internal_external"]] = "INVALID"
    a, b = list(base), list(base)
    a[URL_COLS["found_url"]], b[URL_COLS["found_url"]] = "ht!tp://one", "ht!tp://two"
    assert memo.issues(tuple(a))[0][3].endswith("ht!tp://one") and memo.issues(tuple(b))[0][3].endswith("ht!tp://two")
