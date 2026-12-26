"""PERF-FU-04: the post-crawl import reads the V5 rows and the link table a block at a time instead of holding them
all, with the same results.

- linkgraph.load_edges: the same (source, target) arrays as the old all-rows version (kept below as the reference)
  on generated link tables, whatever the block size; rows are fetched in blocks, never all at once.
- import_coverage: the V5 rows reach map_issues as a stream, and the run's issues_v5 count still equals the rows of
  the crawl file (test_v5_import checks the same on the V5 import path).
"""
import asyncio
import os
import random
import sqlite3
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import numpy as np  # noqa: E402
import pytest  # noqa: E402

from qc6 import linkgraph as G  # noqa: E402


def _old_load_edges(links_parquet, index, final_of):
    """main @ bb4a2b7 qc6/linkgraph.load_edges, unchanged: the reference."""
    if not os.path.exists(links_parquet):
        return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64)
    import duckdb
    con = duckdb.connect()
    try:
        rows = con.execute(f"""SELECT DISTINCT source_page_url, url, final_url FROM read_parquet('{links_parquet.replace("'", "''")}')
                               WHERE upper(kind) = 'ANCHOR' AND upper(scope) = 'INTERNAL'""").fetchall()
    finally:
        con.close()
    src, dst = [], []
    for s, u, f in rows:
        i = index.get(s)
        j = index.get(u)
        if j is None and f:
            j = index.get(f)
        if j is None and u in final_of:
            j = index.get(final_of[u])
        if i is not None and j is not None and i != j:
            src.append(i)
            dst.append(j)
    if not src:
        return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64)
    pairs = np.unique(np.stack([np.array(src, dtype=np.int64), np.array(dst, dtype=np.int64)], axis=1), axis=0)
    return pairs[:, 0], pairs[:, 1]


def _write_links(path, rows):
    import duckdb
    con = duckdb.connect()
    try:
        con.execute("CREATE TABLE l (source_page_url VARCHAR, url VARCHAR, final_url VARCHAR, kind VARCHAR, scope VARCHAR)")
        if rows:
            con.executemany("INSERT INTO l VALUES (?, ?, ?, ?, ?)", rows)
        con.execute(f"COPY l TO '{path}' (FORMAT PARQUET)")
    finally:
        con.close()


def _site(n_pages, seed):
    """A link table with everything load_edges must handle: duplicates, self links, links to redirected pages (by the
    link's final address and by the page's own final address), unknown pages, external and non-anchor rows, mixed case."""
    rnd = random.Random(seed)
    urls = [f"https://ex.test/p{i}" for i in range(n_pages)]
    final_of = {u: u for u in urls}
    for u in rnd.sample(urls, n_pages // 10):                       # some pages redirect elsewhere on the site
        final_of[u] = rnd.choice(urls)
    index = {u: i for i, u in enumerate(urls)}
    for i, u in enumerate(urls):
        f = final_of[u]
        if f not in index:
            index[f] = i
    rows = []
    for _ in range(n_pages * 12):
        s = rnd.choice(urls)
        r = rnd.random()
        if r < 0.70:
            u, f = rnd.choice(urls), None
        elif r < 0.78:
            u = f"https://ex.test/old{rnd.randrange(n_pages)}"
            f = rnd.choice(urls)                                      # link to an old address that lands on a page
        elif r < 0.84:
            u, f = s, None                                            # self link
        elif r < 0.90:
            u, f = f"https://ex.test/unknown{rnd.randrange(50)}", None
        else:
            u, f = rnd.choice(urls), None
        kind = rnd.choice(["ANCHOR", "anchor", "Anchor"]) if rnd.random() < 0.9 else rnd.choice(["IMAGE", "script"])
        scope = rnd.choice(["INTERNAL", "internal"]) if rnd.random() < 0.85 else "EXTERNAL"
        rows.append((s, u, f, kind, scope))
    rows += rows[: len(rows) // 5]                                    # repeated rows (DISTINCT removes them)
    return rows, index, final_of


@pytest.mark.parametrize("block", [1, 7, 1000, G.EDGE_BLOCK])
@pytest.mark.parametrize("seed", [1, 2])
def test_load_edges_same_as_reference(tmp_path, monkeypatch, block, seed):
    rows, index, final_of = _site(400, seed)
    p = str(tmp_path / "links.parquet")
    _write_links(p, rows)
    monkeypatch.setattr(G, "EDGE_BLOCK", block)
    s_old, d_old = _old_load_edges(p, index, final_of)
    s_new, d_new = G.load_edges(p, index, final_of)
    assert len(s_old) > 1000                                          # a real graph, not an empty one
    assert s_new.dtype == d_new.dtype == np.int64
    assert np.array_equal(s_old, s_new) and np.array_equal(d_old, d_new)


def test_load_edges_empty_cases(tmp_path):
    rows, index, final_of = _site(50, 3)
    missing = str(tmp_path / "none.parquet")
    for s, d in (G.load_edges(missing, index, final_of), _old_load_edges(missing, index, final_of)):
        assert len(s) == len(d) == 0 and s.dtype == np.int64
    only_external = str(tmp_path / "ext.parquet")
    _write_links(only_external, [(r[0], r[1], r[2], "ANCHOR", "EXTERNAL") for r in rows[:100]])
    s, d = G.load_edges(only_external, index, final_of)
    assert len(s) == len(d) == 0 and s.dtype == d.dtype == np.int64
    empty = str(tmp_path / "empty.parquet")
    _write_links(empty, [])
    assert len(G.load_edges(empty, index, final_of)[0]) == 0


def test_load_edges_reads_in_blocks(tmp_path, monkeypatch):
    """The link rows are fetched a block at a time, never with fetchall."""
    import duckdb
    rows, index, final_of = _site(300, 4)
    p = str(tmp_path / "links.parquet")
    _write_links(p, rows)
    seen = {"fetchmany": [], "fetchall": 0}
    real_connect = duckdb.connect

    class Cur:
        def __init__(self, cur):
            self._cur = cur

        def fetchmany(self, n):
            out = self._cur.fetchmany(n)
            seen["fetchmany"].append(len(out))
            return out

        def fetchall(self):
            seen["fetchall"] += 1
            return self._cur.fetchall()

    class Con:
        def __init__(self, con):
            self._con = con

        def execute(self, *a, **k):
            return Cur(self._con.execute(*a, **k))

        def close(self):
            self._con.close()

    monkeypatch.setattr(duckdb, "connect", lambda *a, **k: Con(real_connect(*a, **k)))
    monkeypatch.setattr(G, "EDGE_BLOCK", 250)
    s, _ = G.load_edges(p, index, final_of)
    assert seen["fetchall"] == 0
    assert len(seen["fetchmany"]) > 3 and max(seen["fetchmany"]) <= 250 and seen["fetchmany"][-1] == 0
    assert len(s) > 0


# ------------------------------------------------------------------ the import, end to end on a small crawl

def _html(title, links=()):
    body = "".join(f"<a href='{h}'>{h}</a> " for h in links)
    return (f"<html lang='en'><head><title>{title}</title></head>"
            f"<body><main><h1>{title}</h1><p>Short page.</p>{body}</main></body></html>")


class _H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        pages = {"/": _html("Home", ["/a", "/b", "/gone1", "/gone2"]), "/a": _html("A", ["/b", "/gone1"]),
                 "/b": _html("B", ["/", "/gone3"])}
        if self.path not in pages:
            self.send_response(404); self.end_headers(); self.wfile.write(b"gone"); return
        body = pages[self.path].encode()
        self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
        self.wfile.write(body)


def test_import_streams_v5_rows(migrated, tmp_path, monkeypatch):
    from qc6 import services
    from qc6.settings import settings
    from qc6.workers import coverage as CV
    from qc6.workers.runner import execute_run
    settings.data_dir = str(tmp_path)
    got = {}
    real_map = CV.map_issues

    def spy(issues, template_of, host):
        got["type"] = type(issues)
        return real_map(issues, template_of, host)
    monkeypatch.setattr(CV, "map_issues", spy)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    import asyncpg
    from qc6.db.pool import _init

    async def go():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        try:
            ws = await services.create_workspace(pool, "Mem Co", "m@mem.test", "Mira")
            sid = await services.create_site(pool, ws["workspace_id"], "Mem", base, {"rate_rps": 40})
            rid = await services.start_run(pool, sid, "coverage", {"urls": [base + p for p in ("/", "/a", "/b")], "images": False})
            await execute_run(pool, rid)
            run = await pool.fetchrow("SELECT status, summary, options FROM runs WHERE id = $1", rid)
            findings = await pool.fetchval("SELECT count(*) FROM findings WHERE run_id = $1", rid)
            return rid, dict(run), findings
        finally:
            await pool.close()
    try:
        rid, run, findings = asyncio.run(go())
    finally:
        srv.shutdown()
    assert run["status"] == "completed"
    assert got["type"] is types.GeneratorType                       # a stream, not a list of all rows
    c = sqlite3.connect(os.path.join(str(tmp_path), "runs", str(rid), "coverage.db"))
    try:
        rows = c.execute("SELECT count(*) FROM on_page_issues").fetchone()[0]
    finally:
        c.close()
    assert rows > 0 and run["summary"]["issues_v5"] == rows
    assert findings > 0
