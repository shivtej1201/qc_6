"""PERF-1G: the crawl diagram picks its pages in the database and reads only the links that start on them.

The answer must be exactly what the old code gave: the old path (every page of the check sorted in Python, every
internal link read from the Parquet file) is run beside the new one on the same check, with ties, missing values,
non-ASCII addresses, redirects and links from pages outside the diagram."""
from __future__ import annotations

import asyncio
import json
import os
import random

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import duckdb  # noqa: E402
import numpy as np  # noqa: E402

from qc6 import linkgraph, services  # noqa: E402
from qc6.repo import analysis as repo  # noqa: E402

BASE = "https://graph.example"


def _old_choice(rows, nodes):
    ranked = sorted(rows, key=lambda r: (r["depth"] != 0, -(r["authority"] or 0), -(r["inlinks"] or 0),
                                         r["depth"] if r["depth"] is not None else 99, r["url"]))
    return ranked[:nodes]


def _pages(rng):
    out = []
    paths = ["/", "/a", "/b", "/é", "/Z", "/z", "/ß", "/日本", "/a b", "/A"] + [f"/p/{i}" for i in range(290)]
    for k, p in enumerate(paths):
        f = {}
        if k == 0:
            f["depth"] = 0
        elif rng.random() < 0.9:
            f["depth"] = rng.choice([1, 2, 3, 4])
        if rng.random() < 0.85:                        # many ties on authority and inlinks; some missing
            f["authority"] = rng.choice([0.0, 0.1, 0.25, 0.5, 1.0])
        if rng.random() < 0.85:
            f["inlinks"] = rng.choice([0, 1, 2, 5])
        if rng.random() < 0.3:
            f["topic"] = rng.choice(["shoes", "hats"])
        final = None
        r = rng.random()
        if r < 0.1:
            final = BASE + rng.choice(paths)            # a redirect (sometimes to itself)
        elif r < 0.15:
            final = ""
        elif r < 0.5:
            final = BASE + p
        out.append((BASE + p, p, rng.choice([200, 200, 301, 404]), final, f))
    return out


def test_crawl_graph_pages_and_edges_match_the_old_way(pg_pool, tmp_path):
    rng = random.Random(1207)
    pages = _pages(rng)

    async def go():
        pool = await pg_pool()
        ws = (await services.create_workspace(pool, "Graph Co", "g@graph.test", "Gia"))["workspace_id"]
        sid = await services.create_site(pool, ws, "graph", BASE)
        rid = await services.start_run(pool, sid, "coverage", {})
        tpl = await pool.fetchval("INSERT INTO templates (site_id, fingerprint, name) VALUES ($1, 0, 'Product') RETURNING id", sid)
        await pool.executemany("INSERT INTO pages (run_id, url, path, http_status, final_url, facts, template_id) VALUES ($1,$2,$3,$4,$5,$6,$7)",
                               [(rid, u, p, s, f, fa, tpl if i % 3 == 0 else None) for i, (u, p, s, f, fa) in enumerate(pages)])
        fixes = []
        for i in range(4):
            fixes.append(await pool.fetchval("""INSERT INTO fixes (site_id, fix_key, rule, scope, title, status, severity, dimension, source)
                                                VALUES ($1, $2, 'TITLE_MISSING', 'page', 't', $3, 'medium', 'seo', 'coverage') RETURNING id""",
                                             sid, f"k{i}", "open" if i < 3 else "verified"))
        rows = []
        for u, *_ in pages:
            for fx in rng.sample(fixes, rng.randint(0, 4)):
                rows.append((rid, fx, u, "", "{}", "coverage"))
        await pool.executemany("INSERT INTO findings (run_id, fix_id, page_url, subject, evidence, source) VALUES ($1,$2,$3,$4,$5::jsonb,$6)",
                               [(a, b, c, d, json.loads(e), f) for a, b, c, d, e, f in rows])
        res = {}
        for nodes in (10, 40, 150, 400):
            old_rows = await repo.list_pages_for_crawl_graph(pool, rid, sid)
            old = _old_choice(old_rows, nodes)
            new = await repo.list_top_pages_for_crawl_graph(pool, rid, sid, nodes)
            res[nodes] = ([dict(r) for r in old], [dict(r) for r in new], len(old_rows),
                          await repo.count_pages_for_crawl_graph(pool, rid),
                          {r["url"]: r["final_url"] for r in old_rows if r["final_url"]},
                          await repo.redirects_for_crawl_graph(pool, rid))
        await pool.close()
        return res

    res = asyncio.run(go())
    links = tmp_path / "links.parquet"
    urls = [u for u, *_ in pages] + [BASE + "/outside", "https://other.example/x"]
    edges = []
    for _ in range(6000):
        s, t = rng.choice(urls), rng.choice(urls)
        edges.append((s, t, rng.choice([None, t, BASE + "/"]), rng.choice(["ANCHOR", "anchor", "IMAGE"]),
                      rng.choice(["INTERNAL", "internal", "EXTERNAL"])))
    con = duckdb.connect()
    con.execute("CREATE TABLE l (source_page_url VARCHAR, url VARCHAR, final_url VARCHAR, kind VARCHAR, scope VARCHAR)")
    con.executemany("INSERT INTO l VALUES (?,?,?,?,?)", edges)
    con.execute(f"COPY l TO '{links}' (FORMAT PARQUET)")
    con.close()

    for nodes, (old, new, n_old, n_new, fin_old, fin_new) in res.items():
        assert new == old, nodes                                    # same pages, same order, same columns and values
        assert n_new == n_old == len(pages)
        index = {r["url"]: i for i, r in enumerate(new)}
        a = linkgraph.load_edges(str(links), index, fin_old)
        b = linkgraph.load_edges(str(links), index, fin_new, True)
        assert np.array_equal(a[0], b[0]) and np.array_equal(a[1], b[1]), nodes
        assert len(a[0]) > 0
    assert len(res[400][1]) == len(pages) == 300                     # more nodes asked than pages: all of them


def test_load_edges_with_no_pages_or_no_file(tmp_path):
    a = linkgraph.load_edges(str(tmp_path / "missing.parquet"), {"x": 0}, {}, True)
    assert len(a[0]) == 0
    p = tmp_path / "l.parquet"
    con = duckdb.connect()
    con.execute(f"COPY (SELECT 'a' AS source_page_url, 'b' AS url, NULL::VARCHAR AS final_url, 'ANCHOR' AS kind, 'INTERNAL' AS scope) TO '{p}' (FORMAT PARQUET)")
    con.close()
    assert len(linkgraph.load_edges(str(p), {}, {}, True)[0]) == 0
    s, d = linkgraph.load_edges(str(p), {"a": 0, "b": 1}, {}, True)
    assert s.tolist() == [0] and d.tolist() == [1]
