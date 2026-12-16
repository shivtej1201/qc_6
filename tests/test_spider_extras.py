"""Semantic topics and similar pages (qc6.semantic), custom JavaScript (qc6.custom_js), the site structure view, and
saving / opening a crawl file (qc6.crawl_file), on a real crawl of the fixture site."""
import asyncio
import io
import json
import os
import time
import zipfile

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from fixture_site import FixtureSite  # noqa: E402
from qc6 import custom_js as J  # noqa: E402
from qc6 import semantic as S  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}

TOPICS = {
    "loan": "personal loan interest rate emi tenure eligibility salary lender approval borrow repayment credit score bank",
    "pan": "cast iron pan seasoning skillet cooking heat oil kitchen stove cookware handle sear crust",
    "trip": "beach holiday hotel flight booking travel island resort sunset passport luggage itinerary tour",
}


def words_for(topic, i, extra=""):
    base = TOPICS[topic].split()
    rot = base[i % len(base):] + base[:i % len(base)]
    return (" ".join(rot * 5) + " " + extra).split()


def test_page_terms_and_topics():
    assert S.page_terms("the and of a".split()) == ""
    t = S.page_terms(words_for("loan", 0))
    assert t.endswith(" !") and "loan" in t and "the" not in t.split()
    terms = {}
    for topic in TOPICS:
        for i in range(12):
            terms[f"https://x.test/{topic}/{i}"] = S.page_terms(words_for(topic, i, f"unique{topic}{i} word{i}x"))
    terms["https://x.test/short"] = S.page_terms("loan interest rate emi tenure".split())          # short: topic only
    res = S.analyse(terms)
    assert res["pages"] == 37 and 2 <= len(res["topics"]) <= S.MAX_TOPICS
    pt = res["page_topic"]
    for topic in TOPICS:                                         # every page of a topic lands in the same group
        assert len({pt[f"https://x.test/{topic}/{i}"] for i in range(12)}) == 1, topic
    assert len({pt[f"https://x.test/{t}/0"] for t in TOPICS}) == 3
    assert sum(t["pages"] for t in res["topics"]) == 37 and all(t["examples"] for t in res["topics"])
    sim = res["similar"]
    assert "https://x.test/loan/0" in sim and sim["https://x.test/loan/0"][0].startswith("https://x.test/loan/")
    assert "https://x.test/short" not in sim and all(s >= S.SIMILAR_AT for _, s in sim.values())
    # near-duplicates by text fingerprint are left to the near-duplicate rule
    fps = {u: 12345 for u in terms}
    assert S.analyse(terms, fps, 8)["similar"] == {}
    assert S.analyse(dict(list(terms.items())[:4]))["topics"] == []          # too few pages to group
    assert S.analyse(terms)["page_topic"] == pt                              # deterministic


def test_low_relevance_and_vectors():
    terms = {}
    for topic in ("loan", "trip"):
        for i in range(20):
            terms[f"https://x.test/{topic}/{i}"] = S.page_terms(words_for(topic, i, f"u{topic}{i}"))
    odd = "https://x.test/odd"
    terms[odd] = S.page_terms(words_for("pan", 0, "volcano lava magma eruption crater geology"))
    res = S.analyse(terms)
    assert odd in res["low_relevance"] and len(res["low_relevance"]) <= 3
    assert S.analyse(dict(list(terms.items())[:10]))["low_relevance"] == {}         # too few pages to say
    # vectors from an embedding service replace the word vectors
    import numpy as np
    urls = list(terms)
    rng = np.random.default_rng(1)
    centre = {"loan": rng.normal(size=16), "trip": rng.normal(size=16)}
    vec = {}
    for u in urls:
        base = centre["loan"] if "/loan/" in u else centre["trip"] if "/trip/" in u else rng.normal(size=16) * 3
        v = base + rng.normal(size=16) * 0.05
        vec[u] = v / np.linalg.norm(v)
    rv = S.analyse(terms, vectors=vec, similar_at=0.97)
    pt = rv["page_topic"]
    assert len({pt[f"https://x.test/loan/{i}"] for i in range(20)}) == 1 != len({pt[u] for u in urls if "/odd" not in u})
    assert rv["similar"] and all(s >= 0.97 for _, s in rv["similar"].values())


def test_embedding_services(monkeypatch):
    import httpx
    import numpy as np
    from qc6 import ai
    seen = []

    def handler(req: httpx.Request):
        body = json.loads(req.content)
        seen.append((str(req.url), dict(req.headers), body))
        if req.url.path == "/api/embed":
            return httpx.Response(200, json={"embeddings": [[1.0, 0.0], [0.0, 2.0]]})
        if req.url.path.endswith("/embeddings"):
            return httpx.Response(200, json={"data": [{"index": 1, "embedding": [0, 3]}, {"index": 0, "embedding": [4, 0]}]})
        if "batchEmbedContents" in req.url.path:
            return httpx.Response(200, json={"embeddings": [{"values": [5, 0]}, {"values": [0, 6]}]})
        return httpx.Response(500)
    ai.set_transport(httpx.MockTransport(handler))
    try:
        for k in ("QC6_EMBED_MODEL", "QC6_EMBED_PROVIDER"):
            monkeypatch.delenv(k, raising=False)
        assert S.embed_config() is None
        monkeypatch.setenv("QC6_EMBED_MODEL", "an-embedding-model")
        for prov, key_env in (("ollama", None), ("openai", "QC6_OPENAI_API_KEY"), ("gemini", "QC6_GEMINI_API_KEY")):
            monkeypatch.setenv("QC6_EMBED_PROVIDER", prov)
            if key_env:
                monkeypatch.setenv(key_env, "test-key")
            X = asyncio.run(S.embed(["first page", "second page"]))
            assert X.shape == (2, 2) and np.allclose(X, [[1, 0], [0, 1]]), prov
            url, headers, body = seen[-1]
            if prov == "openai":
                assert headers["authorization"] == "Bearer test-key" and body["input"] == ["first page", "second page"]
            if prov == "gemini":
                assert headers["x-goog-api-key"] == "test-key" and len(body["requests"]) == 2
        ai.set_transport(httpx.MockTransport(lambda r: httpx.Response(503)))
        with pytest.raises(Exception):
            asyncio.run(S.embed(["x"]))
    finally:
        ai.set_transport(None)


def test_snippet_validation():
    for bad, word in (([{"name": "", "code": "return 1"}], "name and some"), ([{"name": "a", "code": "1 + 1"}], "must return"),
                      ([{"name": "a", "code": "return 1", "mode": "x"}], "flags a problem"),
                      ([{"name": "a", "code": "return 1"}, {"name": "A", "code": "return 2"}], "own name"),
                      ([{"name": f"s{i}", "code": "return 1"} for i in range(11)], "Up to 10"),
                      ([{"name": "a", "code": "return '" + "x" * 20001 + "'"}], "under"), ({"name": "a"}, "list")):
        with pytest.raises(J.SnippetError) as e:
            J.validate(bad)
        assert word in str(e.value), (bad, e.value)
    assert J.validate([{"name": " Price  count ", "code": " return 1 ", "junk": 1}]) == [{"name": "Price count", "code": "return 1", "mode": "value"}]
    acts = J.validate([{"name": "v", "code": "return 1"}, {"name": "click", "code": "document.body.click()", "mode": "action"}])
    assert [a["mode"] for a in acts] == ["value", "action"]
    assert [J.flagged(v) for v in (True, 0, 3, "", " no ", "yes", [], [1], {}, None)] == \
        [True, False, True, False, False, True, False, True, False, False]


def test_snippets_in_a_real_browser_and_findings():
    from playwright.async_api import async_playwright
    from qc6.workers.visit import VisitResult
    from qc6.workers.visit_stage import findings_from
    rules = J.validate([{"name": "Prices", "code": "return [...document.querySelectorAll('.price')].map(e => e.textContent)"},
                        {"name": "Late", "code": "await new Promise(r => setTimeout(r, 50)); return document.title"},
                        {"name": "No H1", "code": "return !document.querySelector('h1')", "mode": "flag"},
                        {"name": "Broken", "code": "return window.nothing.here"},
                        {"name": "Slow", "code": "await new Promise(r => setTimeout(r, 9000)); return 1"},
                        {"name": "Big", "code": "return 'y'.repeat(5000)"}])

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await b.new_page()
            await page.set_content("<title>Pan</title><span class=price>Rs 1</span><span class=price>Rs 2</span>")
            t0 = time.time()
            out = await J.run(page, rules)
            assert time.time() - t0 < 9
            await b.close()
            return out
    out = asyncio.run(go())
    assert out["Prices"] == {"value": ["Rs 1", "Rs 2"]} and out["Late"] == {"value": "Pan"}
    assert out["No H1"] == {"value": True, "flag": True}
    assert "error" in out["Broken"] and "longer than 5 s" in out["Slow"]["error"] and len(out["Big"]["value"]) == J.MAX_VALUE
    ok = VisitResult("https://x.test/a", "desktop", 7, render_diff={"custom_js": out})
    clean = VisitResult("https://x.test/b", "mobile", 7, render_diff={"custom_js": {"No H1": {"value": False, "flag": False}}})
    items = [i for i in findings_from([ok, clean], "x.test")["items"] if i.rule == "CUSTOM_JS_FLAG"]
    assert [(i.page_url, i.subject) for i in items] == [("https://x.test/a", "No H1")]


@pytest.fixture(scope="module")
def env(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("spider"))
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


def test_crawl_structure_topics_js_and_crawl_file(env, tmp_path):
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
    assert c.get(f"/api/v2/sites/{sid}/structure").json() == {"run_id": None, "tree": None, "depth": [], "topics": []}
    bad = c.patch(f"/api/v2/sites/{sid}", json={"custom_js": [{"name": "x", "code": "1"}]}, headers=H)
    assert bad.status_code == 400 and "return" in bad.json()["detail"]
    snip = [{"name": "Prices", "code": "return document.querySelectorAll('.price').length"}]
    assert c.patch(f"/api/v2/sites/{sid}", json={"custom_js": snip}, headers=H).status_code == 200
    rid = c.post(f"/api/v2/lists/{j['id']}/start", json={}, headers=H).json()["run_id"]

    async def go():
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=3, init=_init)
        await pool.execute("UPDATE sites SET settings = settings || '{\"rate_rps\": 40}'::jsonb")
        await execute_run(pool, rid)
        # what a full check's browser visit stores (the browser stage itself is covered by the visit tests)
        await pool.execute("""INSERT INTO visits (run_id, page_url, device, status, render_diff)
                              VALUES ($1, $2, 'desktop', 'ok', $3), ($1, $4, 'mobile', 'ok', $5)""",
                           rid, site.base + "/product/1", {"custom_js": {"Prices": {"value": 1}}},
                           site.base + "/article/1", {"custom_js": {"Prices": {"error": "took longer than 5 s"}}})
        await pool.close()
    asyncio.run(go())

    st = c.get(f"/api/v2/sites/{sid}/structure").json()
    assert st["run_id"] == rid and st["tree"]["pages"] >= 90
    kids = {k["name"]: k for k in st["tree"]["children"]}
    assert kids["product"]["pages"] == 30 and kids["product"]["path"] == "/product/" and kids["article"]["pages"] == 30
    assert sum(k["pages"] for k in st["tree"]["children"]) == st["tree"]["pages"]
    leaf = kids["product"]["children"][0]
    assert kids["product"]["with_problems"] > 0 and leaf["page"] and leaf["pages"] == 1 and not leaf["path"].endswith("/")
    assert len(kids["product"]["children"]) == 26 and kids["product"]["children"][-1]["name"] == "5 more"
    assert st["depth"] and sum(d["pages"] for d in st["depth"]) == st["tree"]["pages"]
    assert st["topics"] and all(t["topic"] and t["pages"] for t in st["topics"])
    topic = st["topics"][0]["topic"]
    inv = c.get(f"/api/v2/sites/{sid}/inventory", params={"topic": topic}).json()
    assert inv["total"] == st["topics"][0]["pages"] and all(r["topic"] == topic for r in inv["pages"])

    js = c.get(f"/api/v2/sites/{sid}/custom-js").json()
    assert js["run_id"] == rid and js["names"] == ["Prices"] and js["total"] == 2 and js["errors"] == {"Prices": 1}
    csv = c.get(f"/api/v2/sites/{sid}/custom-js.csv")
    lines = csv.text.lstrip("﻿").splitlines()
    assert lines[0] == "URL,Device,Prices" and any("Error: took longer" in ln for ln in lines)

    # save the check as a crawl file, then open it again
    f = c.get(f"/api/v2/sites/{sid}/runs/{rid}/crawl-file")
    assert f.status_code == 200 and f".qccrawl" in f.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(f.content))
    m = json.loads(z.read("manifest.json"))
    assert m["format"] == "qc6-crawl" and m["run"]["id"] == rid and m["counts"]["pages"] >= 90 and m["counts"]["findings"] > 0
    assert "urls" not in m["run"]["options"]
    opened = c.post("/api/v2/crawl-files", files={"file": ("old.qccrawl", f.content, "application/zip")}, headers=H)
    assert opened.status_code == 200, opened.text
    o = opened.json()
    assert o["site_id"] == sid and o["pages"] == m["counts"]["pages"] and o["findings"] == m["counts"]["findings"]
    assert o["new_problems"] == 0                     # the same problems, linked, not duplicated
    runs = c.get(f"/api/v2/sites/{sid}/runs").json()["runs"]
    new = next(r for r in runs if r["id"] == o["run_id"])
    assert new["status"] == "completed"
    same = c.get(f"/api/v2/sites/{sid}/inventory", params={"run": o["run_id"]}).json()
    assert same["total"] == m["counts"]["pages"]
    assert c.get(f"/api/v2/sites/{sid}/structure").json()["run_id"] == rid      # latest full check, not the opened file

    # into another workspace: the site and its problems are made there
    async def elsewhere():
        from qc6 import crawl_file, services
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=3, init=_init)
        ws = (await services.create_workspace(pool, "Other", "other@example.com", "Other"))["workspace_id"]
        me = dict(await pool.fetchrow("SELECT * FROM members WHERE workspace_id = $1", ws))
        p = tmp_path / "x.qccrawl"
        p.write_bytes(f.content)
        got = await crawl_file.open_file(pool, me, str(p), "x.qccrawl")
        n_open = await pool.fetchval("SELECT count(*) FROM fixes WHERE site_id = $1 AND status = 'open'", got["site_id"])
        # Phase 3.4: the opened file's check records its counts (measured, one row per fix, counted = pages_affected)
        bad = await pool.fetchval(
            """SELECT count(*) FROM (SELECT DISTINCT fd.fix_id FROM findings fd WHERE fd.run_id = $1) x
               LEFT JOIN fix_counts c ON c.run_id = $1 AND c.fix_id = x.fix_id LEFT JOIN fixes f ON f.id = x.fix_id
               WHERE c.fix_id IS NULL OR c.count_method <> 'measured' OR c.pages_counted <> f.pages_affected
                  OR c.pages_found > c.pages_checked""", got["run_id"])
        n_rec = await pool.fetchval("SELECT count(*) FROM fix_counts WHERE run_id = $1", got["run_id"])
        await pool.close()
        return got, n_open, bad, n_rec
    got, n_open, bad, n_rec = asyncio.run(elsewhere())
    assert got["site_id"] != sid and got["new_problems"] > 0 and n_open == got["new_problems"]
    assert bad == 0 and n_rec >= got["new_problems"]

    for content, word in ((b"not a zip", "isn't a QC crawl file"), (_zip({"x.txt": "1"}), "no manifest"),
                          (_zip({"manifest.json": json.dumps({"format": "qc6-crawl", "version": 99})}), "newer QC"),
                          (_zip({"manifest.json": json.dumps({"format": "qc6-crawl", "version": 1, "site": {"base_url": "ftp://x"}})}), "which site")):
        r = c.post("/api/v2/crawl-files", files={"file": ("x.qccrawl", content, "application/zip")}, headers=H)
        assert r.status_code == 400 and word in r.json()["detail"], (word, r.text)
    assert c.get(f"/api/v2/sites/{sid}/runs/999999/crawl-file").status_code == 404

    # the crawl diagrams: the home page first, the strongest pages, links between them, parents one click closer
    g = c.get(f"/api/v2/sites/{sid}/crawl-graph", params={"run": rid, "nodes": 40}).json()
    assert g["run_id"] == rid and len(g["nodes"]) == 40 and g["total_pages"] >= 90 and g["edges"]
    root = g["root"]                                    # the home page, or (none in this sitemap) the page reaching the most
    assert root is not None and g["nodes"][root]["parent"] is None
    auth = [x["authority"] or 0 for x in g["nodes"]]
    assert auth[0] == max(auth)                         # strongest first
    n = len(g["nodes"])
    assert all(0 <= a < n and 0 <= b < n and a != b for a, b in g["edges"])
    for x in g["nodes"]:
        if x["parent"] is not None:
            assert [x["parent"], x["id"]] in g["edges"]
            seen, p = set(), x["id"]                     # every chain leads back to the root, without loops
            while g["nodes"][p]["parent"] is not None:
                assert p not in seen
                seen.add(p)
                p = g["nodes"][p]["parent"]
            assert p == root
    assert sum(1 for x in g["nodes"] if x["parent"] is not None) > 10
    assert c.get(f"/api/v2/sites/{sid}/crawl-graph", params={"nodes": 5}).status_code == 422
    env_state["sid"], env_state["list"] = sid, j["id"]


env_state = {}


def test_javascript_on_every_page(env):
    """custom_js_scope = all: every HTML page (up to js_max_pages) opens in a browser after the crawl; actions run first."""
    import asyncpg
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run
    c, site, dsn = env
    sid = env_state["sid"]
    snip = [{"name": "No H1", "code": "return !document.querySelector('h1')", "mode": "flag"},
            {"name": "Marker", "code": "return document.body.dataset.qc || null"},
            {"name": "Mark", "code": "document.body.dataset.qc = 'acted'", "mode": "action"}]
    bad = c.patch(f"/api/v2/sites/{sid}", json={"custom_js_scope": "sometimes"}, headers=H)
    assert bad.status_code == 400
    r = c.patch(f"/api/v2/sites/{sid}", json={"custom_js": snip, "custom_js_scope": "all", "js_max_pages": 12}, headers=H)
    assert r.status_code == 200, r.text
    assert [x["name"] for x in r.json()["settings"]["custom_js"]][0] == "No H1"
    j = c.post("/api/v2/lists", json={"source": "sitemap", "url": site.base + "/sitemap.xml"}, headers=H).json()
    for _ in range(100):
        j = c.get(f"/api/v2/lists/{j['id']}").json()
        if j["status"] != "extracting":
            break
        time.sleep(0.1)
    rid = c.post(f"/api/v2/lists/{j['id']}/start", json={}, headers=H).json()["run_id"]

    async def go():
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4, init=_init)
        await execute_run(pool, rid)
        rows = await pool.fetch("SELECT url, facts->'custom_js' AS js FROM pages WHERE run_id = $1 AND facts ? 'custom_js'", rid)
        run = await pool.fetchrow("SELECT status, summary FROM runs WHERE id = $1", rid)
        fixes = await pool.fetch("SELECT status, pages_affected FROM fixes WHERE site_id = $1 AND rule = 'CUSTOM_JS_FLAG'", sid)
        seeds = await pool.fetch("SELECT DISTINCT discovery_source, crawl_depth FROM pages WHERE run_id = $1", rid)
        await pool.close()
        return rows, run, fixes, seeds
    rows, run, fixes, seeds = asyncio.run(go())
    assert [tuple(x) for x in seeds] == [("sitemap", 0)]      # sitemap -> URL list -> start: sitemap seeds, no spider
    assert run["status"] == "completed", run
    assert len(rows) == 12
    for r in rows:
        js = r["js"]
        assert js["Mark"] == {"done": True} and js["Marker"] == {"value": "acted"}, js      # the action ran first
        has_h1 = "/product/" not in r["url"]
        assert js["No H1"]["flag"] is (not has_h1), (r["url"], js)
    flagged = sum(1 for r in rows if r["js"]["No H1"]["flag"])
    assert flagged and fixes and sum(f["pages_affected"] for f in fixes if f["status"] == "open") == flagged
    res = c.get(f"/api/v2/sites/{sid}/custom-js").json()
    assert res["run_id"] == rid and res["total"] == 12 and res["flagged"]["No H1"] == flagged
    assert {x["device"] for x in res["rows"]} == {"every page"}


def _zip(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, t in files.items():
            z.writestr(n, t)
    return b.getvalue()
