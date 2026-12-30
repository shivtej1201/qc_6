"""The speed changes for large checks (docs/audits/SPEED_50K.md) give exactly what the code before them gave.

Each optimised function is compared with a copy of the code it replaced, on data made to catch the cases where
"faster" could change an answer: several jobs in one file, ties in ORDER BY, pages that redirect, noindex and
canonical targets, empty and None inputs."""
import importlib.util
import os
import random
import sqlite3

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

import qcv5.crawler.on_page_audit_engine as eng
from qc6 import facts, linkgraph, seo_status, smt_report, tech_checks
from qc6.settings import settings


# ------------------------------------------------------------------ the request path: no failed import per call
def test_sniffio_is_installed():
    # httpcore asks sniffio which event loop runs, several times per request. Without it Python searches sys.path for
    # the missing module on every call (~25 us each; without a rate limit a 50,000-page crawl went from 72 to 82 pages/s).
    assert importlib.util.find_spec("sniffio") is not None
    import asyncio
    from httpcore._synchronization import current_async_library

    async def lib():
        return current_async_library()
    assert asyncio.run(lib()) == "asyncio"


# ------------------------------------------------------------------ link facts export: rowid walk, not job index
def _links_db(path, jobs=("J", "K")):
    c = sqlite3.connect(path)
    eng.OnPageAuditEngine._ensure_schema(None, c)
    rnd = random.Random(7)
    n = 0
    for i in range(600):                                  # two jobs interleaved row by row in the same file
        job = jobs[i % len(jobs)] if rnd.random() < 0.8 else jobs[0]
        page, target = f"https://x.test/p{i % 40}", f"https://x.test/t{rnd.randrange(60)}"
        cur = c.execute("""INSERT OR IGNORE INTO on_page_link_relationships (job_id, source_page_url, found_url, normalized_found_url,
                           found_url_type, url_syntax_type, found_url_scope, validation_source, anchor_text, rel, occurrence_count,
                           representative_location) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (job, page, target, target, rnd.choice(["ANCHOR", "CANONICAL", "SCRIPT"]), "ABSOLUTE",
                         rnd.choice(["INTERNAL", "INTERNAL", "EXTERNAL"]), "NEW_CHECK", f"a{i}", rnd.choice(["", "nofollow"]),
                         rnd.randrange(1, 4), "body"))
        n += cur.rowcount
    for job in jobs:
        for t in range(60):
            code = rnd.choice([200, 200, 301, 404, None])
            c.execute("""INSERT OR IGNORE INTO on_page_validation_cache (job_id, normalized_url, url_scope, http_status,
                         initial_http_status, final_url, redirect_count, status_bucket) VALUES (?,?,?,?,?,?,?,?)""",
                      (job, f"https://x.test/t{t}", "INTERNAL", code, code, "https://x.test/new" if code == 301 else "",
                       1 if code == 301 else 0, "2xx" if code == 200 else "3xx" if code == 301 else "4xx" if code else "PENDING"))
    c.commit()
    c.close()
    return n


def test_link_facts_export_matches_job_index_order(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    monkeypatch.setattr(facts, "BATCH", 37)               # many batches: the keyset paging is exercised
    db = str(tmp_path / "c.db")
    _links_db(db)
    assert "+r.job_id" in facts.LINKS_SQL and "+r.job_id" in facts.IMAGES_SQL
    c = sqlite3.connect(db)
    for job, run in (("J", 1), ("K", 2)):
        got = facts.export(db, job, run)
        # the query before: WHERE r.job_id = ? (job index, then a sort by id), read in one go
        old = facts.LINKS_SQL.replace("+r.job_id", "r.job_id").replace(" AND r.id > ? ORDER BY r.id LIMIT ?", " ORDER BY r.id")
        want = c.execute(old, (job,)).fetchall()
        rows = pq.read_table(os.path.join(facts.facts_dir(run), "links.parquet")).to_pylist()
        assert got["links"] == len(want) == len(rows) > 0
        assert [r["source_page_url"] for r in rows] == [w[0] for w in want]
        assert [(r["url"], r["http_status"], r["final_url"], r["nofollow"]) for r in rows] == \
            [(w[2], w[8], w[10], w[15]) for w in want]
    c.close()


# ------------------------------------------------------------------ link targets: per-page rule worked out once
def _link_target_problems_before(pages, src, dst, sample):
    by_target = {}
    for i, j in zip(src, dst):
        s, t = pages[int(i)], pages[int(j)]
        if not tech_checks._ok(s) or not tech_checks._ok(t):
            continue
        if tech_checks._canonical_elsewhere(t):
            by_target.setdefault((int(j), "LINK_TO_NON_CANONICAL"), []).append(int(i))
        elif t.get("noindex"):
            by_target.setdefault((int(j), "LINK_TO_NOINDEX"), []).append(int(i))
    out = []
    for (j, rule), srcs in by_target.items():
        t = pages[j]
        fields = {"pages_total": len(srcs)}
        if rule == "LINK_TO_NON_CANONICAL":
            fields["value"] = tech_checks._canonical_elsewhere(t)
        for i in sorted(srcs, key=lambda x: pages[x]["url"])[:sample]:
            out.append((pages[i]["url"], rule, t["url"], dict(fields)))
    return out


def test_link_target_problems_unchanged():
    rnd = random.Random(3)
    for trial in range(30):
        n = rnd.randrange(2, 60)
        pages = []
        for k in range(n):
            u = f"https://x.test/p{k}" + ("/" if k % 7 == 0 else "")
            pages.append({"url": u, "http_status": rnd.choice([200, 200, 200, 301, 404, None]),
                          "final_url": rnd.choice([None, u, u.upper(), f"https://x.test/p{(k + 1) % n}"]),
                          "canonical_url": rnd.choice([None, "", u, f"https://X.test/p{k}", f"https://x.test/p{(k + 3) % n}", "  "]),
                          "noindex": rnd.random() < 0.2})
        m = rnd.randrange(0, 300)
        src = [rnd.randrange(n) for _ in range(m)]
        dst = [rnd.randrange(n) for _ in range(m)]
        sample = rnd.choice([1, 3, 200])
        assert tech_checks.link_target_problems(pages, src, dst, sample) == _link_target_problems_before(pages, src, dst, sample), trial


# ------------------------------------------------------------------ DuckDB lookups: one Arrow table, not one INSERT per row
def _parquet(tmp_path):
    p = str(tmp_path / "links.parquet")
    rows = [{"source_page_url": f"https://x.test/p{i % 9}", "url": f"https://x.test/t{i % 13}", "kind": "ANCHOR" if i % 4 else "anchor",
             "scope": "INTERNAL" if i % 5 else "EXTERNAL", "http_status": [200, 301, 404, None][i % 4],
             "final_url": None if i % 3 else f"https://x.test/t{(i + 1) % 13}"} for i in range(120)]
    pq.write_table(pa.Table.from_pylist(rows), p)
    return p


def test_link_status_map_unchanged(tmp_path):
    p = _parquet(tmp_path)

    def before(links_parquet, targets):
        targets = list({t for t in targets if t})
        if not targets:
            return {}
        con = duckdb.connect()
        con.execute("CREATE TEMP TABLE t(url VARCHAR)")
        con.executemany("INSERT INTO t VALUES (?)", [(t,) for t in targets])
        rows = con.execute(f"SELECT l.url, max(l.http_status), max(l.final_url) FROM read_parquet('{links_parquet}') l "
                           "JOIN t ON t.url = l.url GROUP BY l.url").fetchall()
        con.close()
        return {u: (s, f or "") for u, s, f in rows}
    for targets in ([], [None, ""], [f"https://x.test/t{i}" for i in range(20)] + [None, "https://x.test/t1", "https://nope.test/"]):
        assert linkgraph.link_status_map(p, targets) == before(p, targets)


def test_pages_linking_unfetched_unchanged(tmp_path):
    p = _parquet(tmp_path)

    def before(links_parquet, fetched):
        con = duckdb.connect()
        con.execute("CREATE TEMP TABLE f (u TEXT)")
        if fetched:
            con.executemany("INSERT INTO f VALUES (?)", [(u,) for u in fetched])
        rows = con.execute(f"""SELECT DISTINCT l.source_page_url FROM read_parquet('{links_parquet}') l
                               WHERE upper(l.kind) = 'ANCHOR' AND upper(l.scope) = 'INTERNAL'
                                 AND l.url NOT IN (SELECT u FROM f)
                                 AND coalesce(l.final_url, '') NOT IN (SELECT u FROM f)""").fetchall()
        con.close()
        return {r[0] for r in rows}
    for fetched in (set(), {f"https://x.test/t{i}" for i in range(0, 13, 2)}, {f"https://x.test/t{i}" for i in range(13)} | {""}):
        assert seo_status.pages_linking_unfetched(p, fetched) == before(p, fetched)
    assert seo_status.pages_linking_unfetched(str(tmp_path / "missing.parquet"), set()) is None


# ------------------------------------------------------------------ management report figures: table scan, same answers
def test_management_figures_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    run_id = 5
    db = smt_report.db_path(run_id)
    os.makedirs(os.path.dirname(db), exist_ok=True)
    _links_db(db, jobs=(f"RUN{run_id}", "OTHER"))
    c = sqlite3.connect(db)
    c.execute("UPDATE on_page_validation_cache SET referenced = 1")
    c.executemany("""INSERT INTO on_page_source_pages (job_id, source_page_url, source_page_id, normalized_source_url, crawl_state,
                     http_status, initial_http_status) VALUES (?,?,?,?,?,?,?)""",
                  [(f"RUN{run_id}", f"https://x.test/p{i}", str(i), f"https://x.test/p{i}", "COMPLETED",
                    200 if i % 6 else 404, 200 if i % 6 else 404) for i in range(40)])
    c.execute("UPDATE on_page_link_relationships SET page_type = CASE id % 3 WHEN 0 THEN 'Blog' WHEN 1 THEN 'NEEDS_REVIEW' ELSE '' END, "
              "business = CASE id % 2 WHEN 0 THEN 'Loans' ELSE 'NEEDS_REVIEW' END, language = CASE id % 4 WHEN 0 THEN 'en' ELSE '' END")
    c.commit()
    c.close()
    templates = {f"https://x.test/p{i}": ("Article" if i % 2 else "Home") for i in range(0, 40, 3)}
    new = smt_report.collect(run_id, templates)
    assert "INDEXED BY" not in smt_report.REL_SCAN and "INDEXED BY idx_oplr_dest" in smt_report.REL_JOIN
    monkeypatch.setattr(smt_report, "REL_SCAN", smt_report.REL_JOIN)          # the code before: every query on the index
    old = smt_report.collect(run_id, templates)
    assert new == old
    assert new["problem_links_total"] > 0 and new["codes"] and len(new["page_type"]) > 1
