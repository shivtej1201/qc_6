"""Custom extraction (qc6.extraction): CSS selectors, XPath and regex; text / HTML / attribute / count; validation;
try-on-a-page; a real crawl storing the values per page; the results list and the CSV."""
import asyncio
import os
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from fixture_site import FixtureSite  # noqa: E402
from qc6 import extraction as X  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}

PAGE = """<html><head><title>Pan</title><meta name="author" content="Asha Rao">
<script type="application/ld+json">{"@type": "Product", "sku": "PAN-10"}</script></head><body>
<nav class="breadcrumb"><a href="/">Home</a> <a href="/pans">Pans</a></nav>
<h1>Cast iron <b>pan</b></h1><span class="price"> Rs 1,299 </span><span class="price old">Rs 1,599</span>
<a href="/a">A</a><img src="/1.png"><img src="/2.png"><!-- GTM-HIDDEN --><script>gtm('GTM-AB12CD')</script>
<p>Published on 2026-11-30</p></body></html>"""


def run(rules, html=PAGE):
    return X.Extractor(X.validate(rules)).run(html)


def test_css_xpath_regex_and_values():
    got = run([{"name": "Price", "kind": "css", "expr": ".price"},
               {"name": "Old price", "kind": "css", "expr": ".price.old"},
               {"name": "Crumbs", "kind": "css", "expr": "nav.breadcrumb a"},
               {"name": "Crumb links", "kind": "css", "expr": "nav.breadcrumb a", "value": "attr", "attr": "href"},
               {"name": "H1 html", "kind": "css", "expr": "h1", "value": "html"},
               {"name": "Images", "kind": "css", "expr": "img", "value": "count"},
               {"name": "Author", "kind": "xpath", "expr": "//meta[@name='author']/@content"},
               {"name": "H1 text", "kind": "xpath", "expr": "string(//h1)"},
               {"name": "Links", "kind": "xpath", "expr": "count(//a)"},
               {"name": "SKU", "kind": "regex", "expr": r'"sku":\s*"([^"]+)"'},
               {"name": "GTM", "kind": "regex", "expr": r"GTM-[A-Z0-9]+"},
               {"name": "GTM count", "kind": "regex", "expr": r"GTM-[A-Z0-9]+", "value": "count"},
               {"name": "Date", "kind": "regex", "expr": r"\d{4}-\d{2}-\d{2}"},
               {"name": "Missing", "kind": "css", "expr": ".no-such-thing"}])
    assert got["Price"] == ["Rs 1,299", "Rs 1,599"] and got["Old price"] == ["Rs 1,599"]
    assert got["Crumbs"] == ["Home", "Pans"] and got["Crumb links"] == ["/", "/pans"]
    assert got["H1 html"] == ["<h1>Cast iron <b>pan</b></h1>"] and got["Images"] == ["2"]
    assert got["Author"] == ["Asha Rao"] and got["H1 text"] == ["Cast iron pan"] and got["Links"] == ["3"]
    assert got["SKU"] == ["PAN-10"] and got["GTM"] == ["GTM-HIDDEN", "GTM-AB12CD"] and got["GTM count"] == ["2"]
    assert got["Date"] == ["2026-11-30"] and got["Missing"] == []


def test_limits_and_odd_pages():
    many = "<ul>" + "".join(f"<li>{'x' * 600}{i}</li>" for i in range(30)) + "</ul>"
    got = run([{"name": "Items", "kind": "css", "expr": "li"}, {"name": "N", "kind": "css", "expr": "li", "value": "count"}], many)
    assert len(got["Items"]) == X.MAX_VALUES and all(len(v) == X.MAX_CHARS for v in got["Items"]) and got["N"] == ["30"]
    assert run([{"name": "P", "kind": "css", "expr": "p"}], "") == {}
    assert run([{"name": "P", "kind": "css", "expr": "p"}], "%PDF-1.4 binary \x00\x01")["P"] == []
    assert X.Extractor([]).run(PAGE) == {} and not X.Extractor(None)


def test_validation_in_plain_words():
    for bad, word in (([{"name": "", "expr": "p"}], "name and a selector"), ([{"name": "a", "kind": "css", "expr": "p[["}], "CSS selector"),
                      ([{"name": "a", "kind": "xpath", "expr": "//p[@"}], "XPath"), ([{"name": "a", "kind": "regex", "expr": "("}], "regular"),
                      ([{"name": "a", "kind": "jq", "expr": "."}], "CSS selector, an XPath"),
                      ([{"name": "a", "expr": "a", "value": "attr"}], "which attribute"),
                      ([{"name": "a", "expr": "a", "value": "colour"}], "Read the element"),
                      ([{"name": "a", "expr": "p"}, {"name": "A", "expr": "h1"}], "own name"),
                      ([{"name": f"r{i}", "expr": "p"} for i in range(21)], "Up to 20"), ({"name": "a"}, "list")):
        with pytest.raises(X.ExtractError) as e:
            X.validate(bad)
        assert word in str(e.value), (bad, e.value)
    ok = X.validate([{"name": "  Price  tag ", "expr": " .price ", "value": "attr", "attr": "data-value", "junk": 1}])
    assert ok == [{"name": "Price tag", "kind": "css", "expr": ".price", "value": "attr", "attr": "data-value"}]


@pytest.fixture(scope="module")
def env(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("extract"))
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


def test_try_crawl_results_and_csv(env):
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
    assert c.get(f"/api/v2/sites/{sid}/extract").json() == {"run_id": None, "names": [], "total": 0, "rows": [], "filled": {}}
    assert c.get(f"/api/v2/sites/{sid}/extract.csv").status_code == 404
    rules = [{"name": "Price", "kind": "css", "expr": ".price"},
             {"name": "Title", "kind": "xpath", "expr": "//title/text()"},
             {"name": "Similar", "kind": "css", "expr": ".tile a", "value": "count"},
             {"name": "Formula", "kind": "regex", "expr": r"=cmd\|[^<]+"}]
    bad = c.patch(f"/api/v2/sites/{sid}", json={"custom_extract": [{"name": "x", "kind": "xpath", "expr": "//p[@"}]}, headers=H)
    assert bad.status_code == 400 and "XPath" in bad.json()["detail"]
    t = c.post(f"/api/v2/sites/{sid}/extract/test", json={"url": site.base + "/product/7", "rules": rules}, headers=H)
    assert t.status_code == 200, t.text
    assert t.json()["values"]["Price"] == ["Rs 1007"] and t.json()["values"]["Similar"] == ["6"] and t.json()["status"] == 200
    assert c.post(f"/api/v2/sites/{sid}/extract/test", json={"url": "ftp://x", "rules": rules}, headers=H).status_code == 400
    assert c.patch(f"/api/v2/sites/{sid}", json={"custom_extract": rules}, headers=H).status_code == 200
    rid = c.post(f"/api/v2/lists/{j['id']}/start", json={}, headers=H).json()["run_id"]

    async def go():
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=3, init=_init)
        await pool.execute("UPDATE sites SET settings = settings || '{\"rate_rps\": 40}'::jsonb")
        await execute_run(pool, rid)
        await pool.close()
    asyncio.run(go())
    r = c.get(f"/api/v2/sites/{sid}/extract").json()
    assert r["run_id"] == rid and r["filled"]["Price"] == 30 and r["filled"]["Title"] >= 80 and r["filled"]["Similar"] >= 30
    assert {"Price", "Title", "Similar"} <= set(r["names"]) and "Formula" not in r["filled"]
    one = c.get(f"/api/v2/sites/{sid}/extract?q=/product/7").json()
    assert one["total"] == 1 and one["rows"][0]["values"]["Price"] == ["Rs 1007"]
    assert c.get(f"/api/v2/sites/{sid}/extract?q=Rs 1012").json()["total"] == 1          # find by a value too
    assert c.get(f"/api/v2/sites/{sid}/extract?run=999999").status_code == 404
    csv = c.get(f"/api/v2/sites/{sid}/extract.csv")
    assert csv.status_code == 200 and f"check{rid}.csv" in csv.headers["content-disposition"]
    lines = csv.text.lstrip("﻿").splitlines()
    assert lines[0] == "URL,Status,Price,Title,Similar,Formula" and len(lines) == 1 + r["total"]
    assert any("/product/7," in ln and "Rs 1007" in ln for ln in lines)
