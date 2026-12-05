"""SEO-spider style checks (qc6.seo_checks): snippet pixel widths, head placement, headings, canonical form, links,
security, content and URL checks; custom search; and a real crawl that turns them into fixes."""
import asyncio
import os
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from fixture_site import FixtureSite  # noqa: E402
from qc6 import seo_checks as S  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}


def rules(html, url="https://ex.test/page", **kw):
    return {r[0]: r for r in S.scan(html, url, **kw)}


GOOD = """<html lang="en"><head><title>Cast iron pans | Fixture Store</title><meta name="description" content="Pre-seasoned pans.">
<link rel="canonical" href="https://ex.test/page"></head><body><h1>Cast iron pans</h1><h2>Sizes</h2>
<a href="/pans/10-inch">10 inch cast iron pan</a> <a href="https://other.test/" target="_blank" rel="noopener">Guide</a>
<a href="#sizes">Jump to sizes</a><section id="sizes"><p>Short sentences. Easy words.</p></section>
<img src="/a.png" alt="A pan" width="300" height="200"><form action="/search"></form></body></html>"""


def test_a_clean_page_has_none():
    assert rules(GOOD) == {}


def test_pixel_widths_and_snippet():
    assert S.title_px("") == 0 and S.title_px("iiii") < S.title_px("WWWW")
    t60 = "Personal Loan Online - Apply for Instant Approval | Bank Name"
    assert 450 < S.title_px(t60) < 620
    long_title = "Personal Loans Online: Compare Interest Rates, EMI, Eligibility and Documents Required in 2026"
    r = rules(GOOD.replace("Cast iron pans | Fixture Store", long_title))
    assert "TITLE_OVER_PIXELS" in r and "px (over 561 px)" in r["TITLE_OVER_PIXELS"][2]
    long_desc = "Pre-seasoned cast iron pans that last for generations. " * 4
    r = rules(GOOD.replace("Pre-seasoned pans.", long_desc))
    assert "DESCRIPTION_OVER_PIXELS" in r
    sn = S.snippet(long_title, long_desc)
    assert sn["title_shown"].endswith(" ...") and S.title_px(sn["title_shown"]) <= 561 and sn["title_px"] > 561
    assert sn["description_shown"].endswith(" ...") and S.description_px(sn["description_shown"]) <= 985
    assert S.snippet("Short", "Short")["title_shown"] == "Short"


def test_head_placement_headings_and_directives():
    html = GOOD.replace("<title>Cast iron pans | Fixture Store</title>", "").replace(
        "<h1>Cast iron pans</h1>", "<title>Cast iron pans</title><meta name=robots content='index, nosnippet'>"
        "<meta name=description content=x><h1>Cast iron pans</h1>")
    r = rules(html)
    assert {"TITLE_OUTSIDE_HEAD", "ROBOTS_OUTSIDE_HEAD", "SNIPPET_BLOCKED", "TITLE_SAME_AS_H1"} <= set(r)
    assert "SNIPPET_BLOCKED" in rules(GOOD, x_robots="max-snippet:0")
    h = GOOD.replace("<h2>Sizes</h2>", "").replace("<h1>Cast iron pans</h1>", "<h1>" + "Cast iron pan " * 7 + "</h1>")
    r = rules(h)
    assert "H2_MISSING" in r and "H1_TOO_LONG" in r
    assert "H2_TOO_LONG" in rules(GOOD.replace("<h2>Sizes</h2>", "<h2>" + "Sizes " * 15 + "</h2>"))
    # an <svg><title> in the body is not a title
    assert "TITLE_OUTSIDE_HEAD" not in rules(GOOD.replace("<h2>", "<svg><title>icon</title></svg><h2>"))


def test_canonical_forms():
    rel = rules(GOOD.replace('href="https://ex.test/page"', 'href="/page#top"'))
    assert {"CANONICAL_RELATIVE", "CANONICAL_HAS_FRAGMENT"} <= set(rel)
    assert "CANONICAL_INVALID" in rules(GOOD.replace('href="https://ex.test/page"', 'href="ftp://ex.test/page"'))


def test_links_security_content_url():
    body = """<a href="https://other.test/x" target="_blank">x</a><a href="http://localhost:8080/p">dev</a>
      <a href="/a"></a><a href="/b"><img src="/i.png" alt="Pans"></a><a href="/c" aria-label="Cart"><svg></svg></a>
      <a href="/d">Click here</a><a href="/e">Read more »</a><a href="#nowhere">x</a><a href="#top">top</a>
      <script src="//cdn.test/lib.js"></script><img src="/big.png" alt="%s">
      <form action="http://ex.test/apply"><input type=password></form><p>Lorem ipsum dolor sit amet.</p>""" % ("word " * 30)
    r = rules(GOOD.replace("<form action=\"/search\"></form>", body))
    for code in ("UNSAFE_CROSS_ORIGIN_LINK", "LINK_TO_LOCALHOST", "LINK_NO_ANCHOR_TEXT", "ANCHOR_NOT_DESCRIPTIVE",
                 "BROKEN_BOOKMARK", "PROTOCOL_RELATIVE_URL", "IMAGE_ALT_TOO_LONG", "FORM_INSECURE", "PLACEHOLDER_TEXT"):
        assert code in r, code
    assert r["LINK_NO_ANCHOR_TEXT"][2].startswith("1 internal")            # image alt and aria-label count as text
    assert r["ANCHOR_NOT_DESCRIPTIVE"][2].startswith("2 internal")
    assert r["BROKEN_BOOKMARK"][2].startswith("1 link")                    # #top is fine
    assert "FORM_INSECURE" in rules(GOOD.replace("</form>", "<input type='password'></form>"), "http://ex.test/login")
    many = "".join(f'<a href="/p/{i}">Pan {i}</a>' for i in range(501)) + "".join(f'<a href="https://o{i}.test/">o</a>' for i in range(101))
    r = rules(GOOD.replace("<h2>Sizes</h2>", "<h2>Sizes</h2>" + many))
    assert "HIGH_INTERNAL_OUTLINKS" in r and "HIGH_EXTERNAL_OUTLINKS" in r
    hard = "<p>" + " ".join(["Notwithstanding the aforementioned considerations, comprehensive institutional "
                             "responsibilities necessitate extraordinarily sophisticated organisational deliberation"] * 12) + ".</p>"
    assert "READABILITY_DIFFICULT" in rules(GOOD.replace("<h2>Sizes</h2>", "<h2>Sizes</h2>" + hard))
    assert "READABILITY_DIFFICULT" not in rules(GOOD.replace('lang="en"', 'lang="hi"').replace("<h2>Sizes</h2>", "<h2>Sizes</h2>" + hard))
    u = rules(GOOD, "https://ex.test/shop/shop/caf%C3%A9 pans")
    assert {"URL_REPETITIVE_PATH", "URL_NON_ASCII", "URL_HAS_SPACE"} <= set(u)


def test_custom_search_rules():
    cfg = S.validate_custom([{"name": "Old phone", "mode": "contains", "value": "1800-000"},
                             {"name": "GTM", "mode": "not_contains", "value": "gtm.js", "where": "html"},
                             {"name": "Sold out", "mode": "regex", "value": r"sold\s+out"},
                             {"name": "Has price", "mode": "not_regex", "value": r"Rs\s?\d+"}])
    html = GOOD.replace("<h2>Sizes</h2>", "<h2>Sizes</h2><p>Call 1800-000 today. Sold  out.</p>")
    hits = {r[1]: r[2] for r in S.scan(html, "https://ex.test/page", custom=cfg) if r[0] == "CUSTOM_SEARCH"}
    assert set(hits) == {"Old phone", "GTM", "Sold out", "Has price"} and "1800-000" in hits["Old phone"]
    hits = {r[1] for r in S.scan(GOOD.replace("</body>", "<script src='/gtm.js'></script><p>Rs 999</p></body>"),
                                 "https://ex.test/page", custom=cfg) if r[0] == "CUSTOM_SEARCH"}
    assert hits == set()
    for bad, word in (([{"name": "", "value": "x"}], "name"), ([{"name": "a", "value": "(", "mode": "regex"}], "regular expression"),
                      ([{"name": "a", "value": "x", "mode": "maybe"}], "How"), ([{"name": "a", "value": "x"}] * 2, "own name"),
                      ([{"name": f"a{i}", "value": "x"} for i in range(21)], "Up to 20"), ("x", "list")):
        with pytest.raises(ValueError) as e:
            S.validate_custom(bad)
        assert word in str(e.value), (bad, e.value)


# ------------------------------------------------------------------ a real crawl
@pytest.fixture(scope="module")
def env(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("seo"))
    site = FixtureSite()
    import asyncpg

    async def wipe():
        c = await asyncpg.connect(migrated)
        await c.execute("TRUNCATE workspaces CASCADE")
        await c.close()
    asyncio.run(wipe())
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    with TestClient(app) as c:
        yield c, site, migrated
    site.srv.shutdown()


def test_crawl_reports_them_and_custom_search(env):
    import asyncpg
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run
    c, site, dsn = env
    j = c.post("/api/v2/lists", json={"source": "sitemap", "url": site.base + "/sitemap.xml"}, headers=H).json()
    for _ in range(100):
        j = c.get(f"/api/v2/lists/{j['id']}").json()
        if j["status"] != "extracting":
            break
        time.sleep(0.1)
    sid = j["site_id"]
    bad = c.patch(f"/api/v2/sites/{sid}", json={"custom_search": [{"name": "x", "mode": "regex", "value": "("}]}, headers=H)
    assert bad.status_code == 400 and "regular expression" in bad.json()["detail"]
    ok = c.patch(f"/api/v2/sites/{sid}", json={"custom_search": [
        {"name": "Seasoned iron", "mode": "contains", "value": "Seasoned iron."},
        {"name": "No price", "mode": "not_regex", "value": r"Rs \d+"}]}, headers=H)
    assert ok.status_code == 200 and len(ok.json()["settings"]["custom_search"]) == 2
    rid = c.post(f"/api/v2/lists/{j['id']}/start", json={}, headers=H).json()["run_id"]

    async def run():
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=3, init=_init)
        await pool.execute("UPDATE sites SET settings = settings || '{\"rate_rps\": 40}'::jsonb")
        await execute_run(pool, rid)
        rows = await pool.fetch("SELECT rule, subject, pages_affected FROM fixes WHERE site_id = $1", sid)
        await pool.close()
        return rows
    rows = asyncio.run(run())
    by = {}
    for r in rows:
        by.setdefault(r["rule"], []).append(r)
    custom = {r["subject"]: r["pages_affected"] for r in by.get("CUSTOM_SEARCH", [])}
    assert custom.get("Seasoned iron") == 30                              # every product page says it
    assert custom.get("No price", 0) > 0 and "Seasoned iron" in custom    # articles / cities have no price
    assert "H2_MISSING" in by                                             # the fixture pages have no H2s
    fx = c.get(f"/api/v2/sites/{sid}/fixes?view=all&q=Custom search").json()
    titles = " ".join(f["title"] for f in fx.get("fixes", fx.get("items", [])))
    assert "Custom search 'Seasoned iron': 30 pages" in titles, titles[:500]
