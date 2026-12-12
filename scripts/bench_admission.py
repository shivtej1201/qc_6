"""Spider admission and inventory memory benchmark (design review 9.5): admit N synthetic discovered URLs through
the engine's real admission path (_admit), persist them with the real writer (_write_spider_parts, INSERT OR IGNORE
on the dedup-key unique index), mark half of them fetched, and measure:

  * tracemalloc: Python heap allocated by admission + persistence (current and peak)
  * RSS: process resident memory before / after / peak (each N runs in its own process)
  * spider_memory_bytes(): the spider's own structures, per URL
  * admission and persistence time per URL, SQLite file size

Usage: python scripts/bench_admission.py 50000 100000 300000   (prints one JSON line per N)
"""
import json
import os
import resource
import subprocess
import sys
import tempfile
import time
import tracemalloc

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "engine")]


def rss_mb() -> float:
    with open("/proc/self/statm") as f:
        return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1e6


def one(n: int) -> dict:
    tmp = tempfile.mkdtemp(prefix="qc6-bench-admission-")
    try:
        return _measure(n, tmp)
    finally:                                          # also on an exception, Ctrl+C or SIGTERM
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


def _measure(n: int, tmp: str) -> dict:
    from qcv5.crawler.on_page_audit_engine import OnPageAuditEngine
    from qc6.url_lists import dedup_key
    base = "https://shop.example"
    db = os.path.join(tmp, "a.db")
    eng = OnPageAuditEngine(db_path=db, job_id="B1", allow_local=True, primary_domain="shop.example",
                            target_rps=10, min_rps=1, max_rps=20, audit_images=False, probe_url=None)
    eng.spider, eng.spider_max_depth, eng.spider_max_pages = True, 50, n + 1
    eng.spider_hosts, eng.spider_key = {"shop.example"}, dedup_key
    eng.initialize_inventory([{"url": base + "/", "normalized_url": base + "/", "crawl_depth": 0,
                               "discovery_source": "homepage"}])
    eng.conn = eng.conn or eng._connect_db()
    eng._spider_load()
    urls = [f"{base}/catalogue/category-{i % 900}/sub-{i % 37}/product-name-number-{i}?colour=blue&size={i % 7}"
            for i in range(n)]
    r0 = rss_mb()
    tracemalloc.start()
    t0 = time.perf_counter()
    admitted = []
    for i, u in enumerate(urls):
        row = eng._admit(eng._spider_key_of(u), u, 1 + i % 6, base + "/")
        admitted.append(row)
    t_admit = time.perf_counter() - t0
    t0 = time.perf_counter()
    for s in range(0, n, 500):
        part = admitted[s:s + 500]
        for r in part:
            r["crawl_state"] = "PENDING"
        with eng.conn:
            eng._write_spider_parts([{"_spider": part, "_spider_feed": []}])
        eng._spider_after_flush()
    t_write = time.perf_counter() - t0
    del admitted
    for u in urls[: n // 2]:                          # half of them fetched: the fetched set fills
        norm = u
        eng._spider_fetched.add(eng._spider_keys[eng._spider_key_of(u)][1])
        eng._spider_unfetched.pop(norm, None)
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    r1 = rss_mb()
    spider = eng.spider_memory_bytes()
    rows = eng.conn.execute("SELECT COUNT(*), COUNT(DISTINCT dedup_key) FROM on_page_source_pages").fetchone()
    eng.close()
    size = os.path.getsize(db) + (os.path.getsize(db + "-wal") if os.path.exists(db + "-wal") else 0)
    return {"urls": n, "rows": rows[0], "unique_keys": rows[1],
            "admit_us_per_url": round(t_admit / n * 1e6, 2), "write_us_per_url": round(t_write / n * 1e6, 2),
            "tracemalloc_current_mb": round(cur / 1e6, 1), "tracemalloc_peak_mb": round(peak / 1e6, 1),
            "spider_structures_mb": round(spider / 1e6, 1), "spider_bytes_per_url": round(spider / len(eng._spider_keys)),
            "rss_before_mb": round(r0, 1), "rss_after_mb": round(r1, 1), "rss_growth_mb": round(r1 - r0, 1),
            "rss_peak_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
            "sqlite_mb": round(size / 1e6, 1), "sqlite_bytes_per_url": round(size / max(1, rows[0]))}


if __name__ == "__main__":
    import signal

    def _term(*_):                                   # SIGTERM -> normal exit, so finally blocks clean up
        raise SystemExit(143)
    signal.signal(signal.SIGTERM, _term)
    if len(sys.argv) == 3 and sys.argv[1] == "--one":
        print(json.dumps(one(int(sys.argv[2]))))
    else:
        for n in [int(a) for a in sys.argv[1:]] or [50_000, 100_000, 300_000]:
            out = subprocess.run([sys.executable, __file__, "--one", str(n)], capture_output=True, text=True)
            print(out.stdout.strip().splitlines()[-1] if out.returncode == 0 else json.dumps({"urls": n, "error": out.stderr[-500:]}))
