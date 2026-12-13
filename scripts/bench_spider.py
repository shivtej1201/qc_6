"""Phase 1 benchmark: the same local test site checked sitemap-only and with the native spider.

  python scripts/bench_spider.py --pages 5000 --mode sitemap
  python scripts/bench_spider.py --pages 5000 --mode spider

Starts scripts/bench_site.py on 127.0.0.1 (never a real site), creates a throwaway workspace + site in the database
named by QC6_DATABASE_URL, runs one Page check in this process and prints one JSON line of figures. Run each mode in
its own process so the peak memory figure is that mode's. Needs QC6_ALLOW_PRIVATE_TARGETS=true and its own
QC6_DATA_DIR. Request rates and concurrency are the site defaults: nothing is raised for the benchmark.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import resource
import socket
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "engine"))


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


async def main(a) -> dict:
    from qc6 import services
    from qc6.db.migrate import migrate
    from qc6.db.pool import get_pool
    from qc6.workers.runner import execute_run
    from qcv5.crawler.on_page_audit_engine import OnPageAuditEngine

    perf: dict = {}
    orig = OnPageAuditEngine.performance_summary

    def capture(self):
        out = orig(self)
        perf.clear()
        perf.update(out)
        return out
    OnPageAuditEngine.performance_summary = capture

    await migrate()
    pool = await get_pool()
    ws = await services.create_workspace(pool, f"Bench {a.mode} {time.time():.0f}", f"bench{time.time_ns()}@bench.test", "Bench")
    st = {"sitemap_url": f"http://127.0.0.1:{a.port}/sitemap.xml", "spider": a.mode == "spider"}
    if a.max_depth is not None:
        st["max_depth"] = a.max_depth
    sid = await services.create_site(pool, ws["workspace_id"], "Bench", f"http://127.0.0.1:{a.port}", st)
    rid = await services.start_run(pool, sid, "coverage", {"images": False} if a.no_images else {})
    a.run_dir = os.path.join(os.environ.get("QC6_DATA_DIR", ""), "runs", str(rid))   # removed afterwards (--keep)
    t0 = time.monotonic()
    await execute_run(pool, rid)
    took = time.monotonic() - t0
    r = await pool.fetchrow("SELECT status, summary, progress FROM runs WHERE id = $1", rid)
    summ = r["summary"] if isinstance(r["summary"], dict) else json.loads(r["summary"] or "{}")
    prog = r["progress"] if isinstance(r["progress"], dict) else json.loads(r["progress"] or "{}")
    by = {x["discovery_source"] or "": x["n"] for x in await pool.fetch(
        "SELECT discovery_source, count(*) AS n FROM pages WHERE run_id = $1 GROUP BY 1", rid)}
    ix = {x["indexability"] or "not_recorded": x["n"] for x in await pool.fetch(
        "SELECT indexability, count(*) AS n FROM pages WHERE run_id = $1 GROUP BY 1", rid)}
    crawl = {x["crawlability"] or "not_recorded": x["n"] for x in await pool.fetch(
        "SELECT crawlability, count(*) AS n FROM pages WHERE run_id = $1 GROUP BY 1", rid)}
    depth = {str(x["crawl_depth"]): x["n"] for x in await pool.fetch(
        "SELECT crawl_depth, count(*) AS n FROM pages WHERE run_id = $1 GROUP BY 1 ORDER BY 1", rid)}
    await pool.close()
    sp = (summ.get("spider") or {})
    seen, dup = sp.get("links_seen") or 0, (sp.get("rejected") or {}).get("duplicate") or 0
    return {
        "mode": a.mode, "pages_on_site": a.pages, "run_id": rid, "status": r["status"], "seconds": round(took, 1),
        "pages_in_check": sum(by.values()), "by_source": by, "by_depth": depth, "indexability": ix, "crawlability": crawl,
        "accounting": {k: prog.get(k) for k in ("urls_discovered", "pages_pending", "pages_blocked", "pages_fetched",
                                                "pages_failed", "pages_http_error", "pages_audited", "deepest_depth")},
        "spider_memory_bytes": sp.get("memory_bytes"), "spider_memory_bytes_per_url": sp.get("memory_bytes_per_url"),
        "spider_queue_ms_p50": sp.get("queue_ms_p50"), "spider_queue_ms_p95": sp.get("queue_ms_p95"),
        "urls_discovered": prog.get("urls_discovered"), "pages_fetched": prog.get("pages_fetched"),
        "pages_audited": prog.get("pages_audited"), "pages_failed": prog.get("pages_failed"),
        "pages_per_sec": round(sum(by.values()) / max(took, 1e-6), 2),
        "http_requests": perf.get("http_requests_total"), "achieved_primary_rps": perf.get("achieved_primary_rps"),
        "target_rps": perf.get("target_rps_final"), "crawl_seconds": perf.get("elapsed_sec"),
        "spider_links_seen": seen, "spider_duplicates": dup, "duplicate_share": round(dup / seen, 4) if seen else None,
        "spider": sp,
        "sqlite_flush_avg_ms": perf.get("db_flush_avg_ms"), "sqlite_flush_p95_ms": perf.get("db_flush_p95_ms"),
        "sqlite_rows_written": perf.get("db_rows_written"),
        "queue_peaks": {k: perf.get(k) for k in ("parse_q_peak", "write_q_peak", "dest_q_peak")},
        "engine_rss_peak_mb": perf.get("rss_peak_mb"),
        "process_peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
        "post_crawl_steps_s": summ.get("timings"),
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, default=5000)
    ap.add_argument("--mode", choices=("sitemap", "spider"), required=True)
    ap.add_argument("--max-depth", type=int, default=None)
    ap.add_argument("--no-images", action="store_true")
    ap.add_argument("--keep", action="store_true", help="keep the run's working files (coverage.db, reports)")
    a = ap.parse_args()
    a.run_dir = None
    import shutil
    import signal

    def _term(*_):                                   # SIGTERM -> normal exit, so the finally below cleans up
        raise SystemExit(143)
    signal.signal(signal.SIGTERM, _term)
    a.port = free_port()
    site = subprocess.Popen([sys.executable, os.path.join(ROOT, "scripts", "bench_site.py"), "--pages", str(a.pages),
                             "--port", str(a.port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", a.port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.1)
        print(json.dumps(asyncio.run(main(a)), default=str))
    finally:
        site.terminate()
        if a.run_dir and not a.keep and os.environ.get("QC6_DATA_DIR"):
            shutil.rmtree(a.run_dir, ignore_errors=True)   # only the folder this run created
