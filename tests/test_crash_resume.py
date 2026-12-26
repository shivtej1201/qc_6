"""Phase 4.1: a check whose worker is killed mid-crawl (SIGKILL: no cleanup, no final save) and then resumed gives the
same results as the same check run without interruption: every finding, fix, page and the score.

Before Phase 4.1 the per-page analysis was kept in memory and saved once a minute, while the pages themselves were
already marked finished in the crawl file; a crash lost the analysis of every page finished since the last save and
the check still completed (771 of 6,498 findings missing in the Phase 4.0 audit)."""
import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from fixture_site import FixtureSite  # noqa: E402
from qc6 import services  # noqa: E402
from qc6.workers.runner import execute_run  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CHILD = r"""
import asyncio, os, sys
sys.path[:0] = [{root!r}, {root!r} + "/engine", {root!r} + "/tests"]
from qc6.db.pool import _init
from qc6.workers.runner import execute_run
import asyncpg

async def main():
    pool = await asyncpg.create_pool(sys.argv[1], min_size=1, max_size=4, init=_init)
    await execute_run(pool, int(sys.argv[2]))
asyncio.run(main())
"""


@pytest.fixture(scope="module")
def site_srv():
    s = FixtureSite()
    yield s
    s.close()


def _completed(db):
    try:
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1)
        n = c.execute("SELECT COUNT(*) FROM on_page_source_pages WHERE crawl_state = 'COMPLETED'").fetchone()[0]
        p = c.execute("SELECT COUNT(*) FROM on_page_source_pages WHERE crawl_state = 'PENDING'").fetchone()[0]
        c.close()
        return n, p
    except sqlite3.Error:
        return 0, 0


async def _results(pool, rid):
    s = await pool.fetchval("SELECT summary FROM runs WHERE id = $1", rid)
    s = json.loads(s) if isinstance(s, str) else s
    by_rule = {r["rule"]: r["n"] for r in await pool.fetch(
        "SELECT f.rule, COUNT(*) n FROM findings fi JOIN fixes f ON f.id = fi.fix_id WHERE fi.run_id = $1 GROUP BY 1", rid)}
    pairs = {(r["rule"], r["page_url"]) for r in await pool.fetch(
        "SELECT f.rule, fi.page_url FROM findings fi JOIN fixes f ON f.id = fi.fix_id WHERE fi.run_id = $1", rid)}
    pages = await pool.fetchval("SELECT COUNT(*) FROM pages WHERE run_id = $1", rid)
    tpl = await pool.fetchval("SELECT COUNT(DISTINCT template_id) FROM pages WHERE run_id = $1", rid)
    return {"findings": s.get("findings"), "links": s.get("links"), "images": s.get("images"), "score": s.get("score"),
            "issues_v5": s.get("issues_v5"), "trust_gate": s.get("trust_gate"), "by_rule": by_rule, "pairs": pairs,
            "pages": pages, "templates": tpl}


def test_killed_worker_resumes_with_identical_results(pg_pool, migrated, site_srv, tmp_path, monkeypatch):
    from qc6.settings import settings
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    urls = site_srv.urls(per_template=20)                           # 60 pages, about 10 s at 6 requests a second
    opts = {"urls": urls, "images": False}

    async def setup():
        pool = await pg_pool()
        out = []
        for name in ("Clean", "Crashed"):                          # same site, same settings, two workspaces
            ws = await services.create_workspace(pool, f"{name} Co", f"x@{name.lower()}.test", name)
            sid = await services.create_site(pool, ws["workspace_id"], name, site_srv.base, {"rate_rps": 6})
            out.append(await services.start_run(pool, sid, "coverage", opts))
        await pool.close()
        return out
    clean, crashed = asyncio.run(setup())

    # the crashed check: a worker process, SIGKILLed while pages are finished and others still pending
    env = {**os.environ, "QC6_DATA_DIR": str(tmp_path), "QC6_DATABASE_URL": migrated}
    p = subprocess.Popen([sys.executable, "-c", CHILD.format(root=ROOT), migrated, str(crashed)], cwd=ROOT, env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    db = os.path.join(str(tmp_path), "runs", str(crashed), "coverage.db")
    t0 = time.time()
    while time.time() - t0 < 90 and p.poll() is None:
        done, pending = _completed(db)
        if done >= 12 and pending > 0:
            break
        time.sleep(0.05)
    assert p.poll() is None, "the crawl finished before it could be killed"
    p.kill()                    # SIGKILL on POSIX, TerminateProcess on Windows: no cleanup, no final save (P7.2)
    p.wait()
    done_at_kill, pending_at_kill = _completed(db)
    assert done_at_kill >= 12 and pending_at_kill > 0
    assert not os.path.exists(os.path.join(str(tmp_path), "runs", str(crashed), "fingerprints.json"))

    async def finish():
        pool = await pg_pool()
        # what recover_stale does once the dead worker's heartbeat is old: back in the queue, picked up again
        await pool.execute("UPDATE runs SET status = 'queued', worker_id = NULL WHERE id = $1", crashed)
        await execute_run(pool, crashed)
        await execute_run(pool, clean)
        st = {r["id"]: r["status"] for r in await pool.fetch("SELECT id, status FROM runs WHERE id = ANY($1)", [clean, crashed])}
        a, b = await _results(pool, clean), await _results(pool, crashed)
        await pool.close()
        return st, a, b
    st, a, b = asyncio.run(finish())
    assert st == {clean: "completed", crashed: "completed"}
    assert a["pages"] == b["pages"] == 60 and a["trust_gate"] == b["trust_gate"] == "PASS"
    assert b["by_rule"] == a["by_rule"]                            # every rule, the same number of pages
    assert b["pairs"] == a["pairs"]                                # and the same pages
    for k in ("findings", "links", "images", "issues_v5", "score", "templates"):
        assert b[k] == a[k], k
    assert a["findings"] > 0 and a["by_rule"]


def test_store_keeps_only_finished_pages_and_survives_reopen(tmp_path):
    """Unit: the saved analysis comes back after a reopen; a page still PENDING in the crawl file is left out (it is
    parsed again), so a resumed check never carries analysis an uninterrupted check wouldn't have."""
    from qc6.workers.coverage import PageAnalysisStore
    db = str(tmp_path / "coverage.db")
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE on_page_source_pages (job_id TEXT, source_page_url TEXT, crawl_state TEXT)")
    c.executemany("INSERT INTO on_page_source_pages VALUES (?,?,?)",
                  [("RUN1", "https://a/1", "COMPLETED"), ("RUN1", "https://a/2", "PENDING"), ("RUN1", "https://a/3", "FAILED"),
                   ("RUN2", "https://a/4", "PENDING")])
    c.commit()
    c.close()
    s = PageAnalysisStore(str(tmp_path))
    rec = {"layout": str(2 ** 63 + 5), "text": None, "product": {"name": "x"}, "schema": {"types": ["Product"]},
           "page_checks": {"seo": [["H2_MISSING", "", {}]], "hdr": {"x-frame-options": "DENY"}}}
    for u in ("https://a/1", "https://a/2", "https://a/3", "https://a/4"):
        s.put(u, rec)
    s.close()                                                       # a new worker opens the same file
    s2 = PageAnalysisStore(str(tmp_path))
    got = s2.finished(db, "RUN1")
    s2.close()
    assert set(got) == {"https://a/1", "https://a/3", "https://a/4"}   # a/2 is pending in this job
    assert got["https://a/1"] == rec
    got["https://a/3"] = {**rec, "text": str(2 ** 62 + 7)}           # a page with a main-text fingerprint

    from qc6.workers.coverage import FingerprintEngine
    eng = FingerprintEngine.__new__(FingerprintEngine)
    import threading
    eng._fp_lock = threading.Lock()
    eng.fingerprints, eng.text_fps, eng.products, eng.schema, eng.page_checks = {}, {}, {}, {}, {}
    eng.restore_analysis(got)
    assert eng.fingerprints["https://a/1"] == 2 ** 63 + 5 and "https://a/1" not in eng.text_fps
    assert eng.text_fps == {"https://a/3": 2 ** 62 + 7}           # near-duplicate detection reads these
    assert eng.page_checks["https://a/1"]["hdr"] == {"x-frame-options": "DENY"}
    assert eng.schema["https://a/3"] == {"types": ["Product"]} and eng.products["https://a/4"] == {"name": "x"}


def test_retention_removes_the_page_analysis_file(tmp_path, monkeypatch):
    from qc6 import retention
    from qc6.settings import settings
    from qc6.workers.coverage import PageAnalysisStore
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    d = tmp_path / "runs" / "7"
    d.mkdir(parents=True)
    s = PageAnalysisStore(str(d))
    s.put("https://a/1", {"layout": "1", "text": None, "product": None, "schema": None, "page_checks": {}})
    s.close()
    (d / "package").mkdir()
    (d / "package" / "r.zip").write_bytes(b"zip")
    assert retention.free_run(7) > 0
    assert not [n for n in os.listdir(d) if n.startswith("page_analysis")]
    assert (d / "package" / "r.zip").exists()
