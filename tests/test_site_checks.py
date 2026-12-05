"""Site-wide checks (qc6.site_checks): hreflang targets, viewport, segments, XML sitemap; and the API around them."""
import asyncio
import io
import os
import time
import zipfile

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from fixture_site import FixtureSite  # noqa: E402
from qc6 import site_checks as S  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}


def page(alts, viewport='<meta name="viewport" content="width=device-width, initial-scale=1">'):
    links = "".join(f'<link rel="alternate" hreflang="{c}" href="{h}">' for c, h in alts)
    return f"<html><head><title>x</title>{viewport}{links}</head><body><p>Hello</p></body></html>"


def test_viewport_rules():
    rules = lambda vp: {r for r, *_ in S.page_signals(page([], vp), "https://a.example/")[1]}  # noqa: E731
    assert rules('<meta name="viewport" content="width=device-width, initial-scale=1">') == set()
    assert rules("") == set()                                     # missing: the V5 engine reports VIEWPORT_MISSING
    assert rules('<meta name="viewport" content="width=1024">') == {"VIEWPORT_NOT_RESPONSIVE"}
    assert rules('<meta name="viewport" content="width=device-width, user-scalable=no">') == {"VIEWPORT_BLOCKS_ZOOM"}
    assert rules('<meta name="viewport" content="width=device-width,maximum-scale=1.0">') == {"VIEWPORT_BLOCKS_ZOOM"}
    assert rules('<meta name="viewport" content="initial-scale=1, maximum-scale=5">') == set()


def test_hreflang_targets_across_pages():
    en, de, fr, es, it, gone = (f"https://a.example/{x}" for x in ("en", "de", "fr", "es", "it", "gone"))
    alts = [("en", en), ("de", de), ("fr", fr), ("es", es), ("it", it), ("pt", gone), ("x-default", en)]
    sig_en, probs = S.page_signals(page(alts), en)
    assert probs == [] and len(sig_en["hreflang"]) == 7
    _, rel = S.page_signals(page([("en", "/en"), ("de", "/de")]), en)
    assert [r for r, *_ in rel] == ["HREFLANG_RELATIVE"]
    pages = [{"url": en, "http_status": 200}, {"url": de, "http_status": 404},
             {"url": fr, "http_status": 301, "final_url": "https://a.example/fr/"},
             {"url": es, "http_status": 200, "noindex": True},
             {"url": it, "http_status": 200, "canonical_url": "https://a.example/it-it"}]
    res = S.analyse(pages, {en: sig_en}, {gone: (410, "")})
    got = {rule: (subject, f["value"]) for url, rule, subject, f in res["problems"]}
    assert got == {"HREFLANG_TO_BROKEN": (de, 2), "HREFLANG_TO_REDIRECT": (fr, 1), "HREFLANG_TO_NOINDEX": (es, 1),
                   "HREFLANG_TO_NON_CANONICAL": (it, 1)}
    assert res["hreflang_pages"] == 1
    # all good: nothing
    ok = [{"url": en, "http_status": 200}, {"url": de, "http_status": 200}]
    assert S.analyse(ok, {en: S.page_signals(page([("en", en), ("de", de)]), en)[0]})["problems"] == []


def test_segments():
    seg = S.segmenter(S.validate_segments([{"name": "Blog", "match": "starts", "value": "/blog/"},
                                           {"name": "Products", "match": "regex", "value": r"/product/\d+$"},
                                           {"name": "Sale", "value": "sale"}]))
    assert seg("https://a.example/blog/post-1") == "Blog" and seg("https://a.example/product/12") == "Products"
    assert seg("https://a.example/SALE/shoes") == "Sale" and seg("https://a.example/about") is None
    for bad, word in (([{"name": "", "value": "x"}], "name"), ([{"name": "a", "match": "regex", "value": "("}], "regular"),
                      ([{"name": "a", "value": "x"}, {"name": "A", "value": "y"}], "own name"),
                      ([{"name": "a", "match": "ends", "value": "x"}], "contains"), ("x", "list")):
        with pytest.raises(S.SegmentError) as e:
            S.validate_segments(bad)
        assert word in str(e.value)


def test_sitemap_selection_and_xml():
    pages = [{"url": "https://a.example/", "http_status": 200},
             {"url": "https://a.example/b", "http_status": 200, "canonical_url": "/b"},
             {"url": "https://a.example/c", "http_status": 200, "canonical_url": "https://a.example/b"},
             {"url": "https://a.example/d", "http_status": 200, "noindex": True},
             {"url": "https://a.example/e", "http_status": 404},
             {"url": "https://a.example/f", "http_status": 200, "final_url": "https://a.example/g"},
             {"url": "https://a.example/q?a=1&b=2", "http_status": 200}]
    urls = S.sitemap_urls(pages)
    assert urls == ["https://a.example/", "https://a.example/b", "https://a.example/q?a=1&b=2"]
    x = S.sitemap_xml(urls, "2026-12-05", {"https://a.example/b": ["https://a.example/i.png"]})
    import xml.etree.ElementTree as ET
    root = ET.fromstring(x)
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9", "i": "http://www.google.com/schemas/sitemap-image/1.1"}
    assert [e.text for e in root.findall("s:url/s:loc", ns)] == urls
    assert [e.text for e in root.findall("s:url/i:image/i:loc", ns)] == ["https://a.example/i.png"]
    assert root.find("s:url/s:lastmod", ns).text == "2026-12-05"
    idx = ET.fromstring(S.sitemap_index(["https://a.example/sitemap-1.xml"]))
    assert idx.find("s:sitemap/s:loc", ns).text == "https://a.example/sitemap-1.xml"


@pytest.fixture(scope="module")
def env(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("sitechecks"))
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


def test_crawl_segments_and_sitemap(env):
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
    assert c.get(f"/api/v2/sites/{sid}/segments").json()["run_id"] is None
    assert c.get(f"/api/v2/sites/{sid}/sitemap.xml").status_code == 404
    bad = c.patch(f"/api/v2/sites/{sid}", json={"segments": [{"name": "x", "match": "regex", "value": "(("}]}, headers=H)
    assert bad.status_code == 400 and "regular" in bad.json()["detail"]
    segs = [{"name": "Products", "match": "starts", "value": "/product/"}, {"name": "Articles", "match": "contains", "value": "/article"}]
    assert c.patch(f"/api/v2/sites/{sid}", json={"segments": segs}, headers=H).json()["settings"]["segments"][0]["name"] == "Products"
    rid = c.post(f"/api/v2/lists/{j['id']}/start", json={}, headers=H).json()["run_id"]

    async def go():
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=3, init=_init)
        await pool.execute("UPDATE sites SET settings = settings || '{\"rate_rps\": 40}'::jsonb")
        await execute_run(pool, rid)
        await pool.close()
    asyncio.run(go())
    s = c.get(f"/api/v2/sites/{sid}/segments").json()
    assert s["run_id"] == rid
    by = {x["segment"]: x for x in s["segments"]}
    assert by["Products"]["pages"] == 30 and by[None]["pages"] > 0 and s["segments"][0]["segment"] == "Products"
    assert by["Products"]["problems"] > 0
    inv = c.get(f"/api/v2/sites/{sid}/inventory?segment=Products&limit=5").json()
    assert inv["total"] == 30 and all(p["segment"] == "Products" for p in inv["pages"])
    assert c.get(f"/api/v2/sites/{sid}/inventory?segment=none").json()["total"] == by[None]["pages"]
    csv = c.get(f"/api/v2/sites/{sid}/inventory.csv?segment=Products").text.splitlines()
    assert "segment" in csv[0] and len(csv) == 31
    sm = c.get(f"/api/v2/sites/{sid}/sitemap.xml")
    assert sm.status_code == 200 and sm.headers["content-type"].startswith("application/xml")
    assert f"check{rid}.xml" in sm.headers["content-disposition"]
    import xml.etree.ElementTree as ET
    locs = [e.text for e in ET.fromstring(sm.content).iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
    assert site.base + "/product/7" in locs and all(u.startswith(site.base) for u in locs)
    statuses = {r["url"]: r["http_status"] for r in c.get(f"/api/v2/sites/{sid}/inventory?limit=500").json()["pages"]}
    assert all(statuses.get(u) == 200 for u in locs) and len(locs) == sum(1 for v in statuses.values() if v == 200)
    with_img = c.get(f"/api/v2/sites/{sid}/sitemap.xml?images=true")
    assert with_img.status_code == 200
    # over 50,000 addresses: a ZIP with an index (shrink the limit for the test)
    old = S.SITEMAP_MAX
    S.SITEMAP_MAX = 25
    try:
        z = c.get(f"/api/v2/sites/{sid}/sitemap.xml")
    finally:
        S.SITEMAP_MAX = old
    assert z.headers["content-type"] == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    assert "sitemap_index.xml" in names and "sitemap-1.xml" in names and len(names) == 1 + -(-len(locs) // 25)


def test_looker_studio_feed(env):
    """After the crawl above: make a feed link, read the three CSVs without signing in, replace it, turn it off."""
    import csv as _csv
    c, site, dsn = env
    sid = c.get("/api/v2/sites").json()
    sid = (sid.get("sites") if isinstance(sid, dict) else sid)[0]["id"]
    assert c.get(f"/api/v2/sites/{sid}/feed").json()["enabled"] is False
    made = c.post(f"/api/v2/sites/{sid}/feed", headers=H).json()
    tok = made["token"]
    assert tok.startswith("qcf_") and set(made["urls"]) == {"checks", "problems", "segments"}
    info = c.get(f"/api/v2/sites/{sid}/feed").json()
    assert info["enabled"] and info["hint"] == tok[-4:]
    assert tok not in str(c.get("/api/v2/sites").json())                  # only the hash is kept
    anon = c                                                               # the feed route asks for no sign-in (no current_member)
    checks = list(_csv.DictReader(anon.get(f"/api/v2/feed/{tok}/checks.csv").text.splitlines()))
    assert len(checks) == 1 and int(checks[0]["pages"]) == 90 and int(checks[0]["ok_pages"]) == 90
    assert checks[0]["health_score"] != "" and sum(int(checks[0][f"{s}_found"]) for s in ("critical", "high", "medium", "low")) > 0
    probs = list(_csv.DictReader(anon.get(f"/api/v2/feed/{tok}/problems.csv").text.splitlines()))
    assert probs and {"problem", "severity", "pages_affected"} <= set(probs[0]) and probs[0]["severity"] in ("critical", "high")
    segs = list(_csv.DictReader(anon.get(f"/api/v2/feed/{tok}/segments.csv").text.splitlines()))
    assert {s["segment"] for s in segs} >= {"Products", "(none)"} and sum(int(s["pages"]) for s in segs) == 90
    r = anon.get(f"/api/v2/feed/{tok}/checks.csv")
    assert r.headers["x-robots-tag"] == "noindex" and r.headers["content-type"].startswith("text/csv")
    assert anon.get(f"/api/v2/feed/{tok}/secrets.csv").status_code == 404
    assert anon.get(f"/api/v2/feed/qcf_{'x' * 32}/checks.csv").status_code == 404
    new = c.post(f"/api/v2/sites/{sid}/feed", headers=H).json()["token"]
    assert anon.get(f"/api/v2/feed/{tok}/checks.csv").status_code == 404    # replaced: the old link stops working
    assert anon.get(f"/api/v2/feed/{new}/checks.csv").status_code == 200
    assert c.delete(f"/api/v2/sites/{sid}/feed", headers=H).json()["ok"]
    assert anon.get(f"/api/v2/feed/{new}/checks.csv").status_code == 404
