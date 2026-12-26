"""Sitemap QC stage timings: the app's own discovery (qc6.workers.runner.discover_urls) on one site, with timers wrapped
around the steps it calls. No application code is changed; the wrappers only measure.

usage (from the checkout): python stage_bench.py SITE_ID [SITEMAP_URL|robots] [--mem]
prints one JSON line."""
import asyncio
import json
import os
import resource
import sys
import time
import tracemalloc

sys.path.insert(0, ".")
import qc6  # noqa: E402,F401
import asyncpg  # noqa: E402
from qcv5.crawler import sitemap_extractor as SE  # noqa: E402
from qcv5.crawler.url_normalizer import URLNormalizer  # noqa: E402
from qc6 import sitemap_audit  # noqa: E402
from qc6.workers import runner  # noqa: E402
from qc6 import url_lists, site_access  # noqa: E402

T = {}      # stage -> [seconds, calls]
MARK = {}


def add(k, dt):
    v = T.setdefault(k, [0.0, 0])
    v[0] += dt
    v[1] += 1


def wrap_sync(obj, name, key, static=False, cls=False):
    f = getattr(obj, name)
    raw = f.__func__ if cls else f

    def w(*a, **k):
        t = time.perf_counter()
        try:
            return raw(*a, **k)
        finally:
            add(key, time.perf_counter() - t)
    setattr(obj, name, staticmethod(w) if static else classmethod(w) if cls else w)


def wrap_async(obj, name, key):
    f = getattr(obj, name)

    async def w(*a, **k):
        t = time.perf_counter()
        try:
            return await f(*a, **k)
        finally:
            add(key, time.perf_counter() - t)
    setattr(obj, name, w)


wrap_async(SE.SitemapExtractor, "_safe_fetch", "http_fetch")
wrap_sync(SE.SitemapExtractor, "_decompress_if_gzip", "gzip_decompress", cls=True)
wrap_sync(SE.SitemapExtractor, "_stream_parse", "xml_parse_extract_validate")
wrap_async(SE.RobotsManager, "is_allowed", "robots_check_per_url")
wrap_async(SE.RobotsManager, "get_parser", "robots_fetch_for_urls")
wrap_sync(URLNormalizer, "normalize", "normalize_and_dedupe_key", static=True)
wrap_sync(URLNormalizer, "is_safe_url", "url_safety_check", static=True)
wrap_sync(sitemap_audit, "summarise", "summary")
wrap_sync(sitemap_audit, "file_records", "file_records")
wrap_sync(url_lists, "dedupe", "page_dedupe")
wrap_sync(site_access, "apply_scope", "scope_filter")
_init = SE.SitemapExtractor.__init__


def init(self, *a, **k):
    MARK.setdefault("extractor_created", time.perf_counter())
    _init(self, *a, **k)


SE.SitemapExtractor.__init__ = init
_ext = SE.SitemapExtractor.extract_all


async def ext(self, *a, **k):
    t = time.perf_counter()
    try:
        return await _ext(self, *a, **k)
    finally:
        add("extract_all_total", time.perf_counter() - t)
SE.SitemapExtractor.extract_all = ext


async def main(site_id: int, sm: str, mem: bool):
    pool = await asyncpg.create_pool(os.environ["QC6_DATABASE_URL"], min_size=1, max_size=2)
    row = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", site_id))
    await pool.close()
    row["settings"] = json.loads(row["settings"]) if isinstance(row["settings"], str) else (row["settings"] or {})
    opts = {"max_pages": 300_000}
    if sm != "robots":
        opts["sitemap"] = sm
    if mem:
        tracemalloc.start()
    t0 = time.perf_counter()
    urls = await runner.discover_urls(row, opts)
    t1 = time.perf_counter()
    rec = opts.get("_sitemap_files") or {}
    tf = time.perf_counter()
    fnd = sitemap_audit.findings(rec)
    jd = sitemap_audit.judged(rec)
    add("findings_and_judged", time.perf_counter() - tf)
    ts = time.perf_counter()
    path = os.path.join(os.environ.get("BENCH_TMP") or __import__("tempfile").gettempdir(), f"sm_files_{os.getpid()}.json.gz")
    runner.save_sitemap_files(opts, path)
    add("save_file_records_gzip", time.perf_counter() - ts)
    size = os.path.getsize(path) if os.path.exists(path) else 0
    if os.path.exists(path):
        os.remove(path)
    out = {"site_id": site_id, "sitemap": sm, "pages": len(urls), "files": len(rec.get("files") or []),
           "summary": {k: v for k, v in (opts.get("_sitemap_audit") or {}).items() if k != "details"},
           "findings": len(fnd), "judged_all": jd == {}, "discover_s": round(t1 - t0, 4),
           "robots_discovery_s": round(MARK.get("extractor_created", t0) - t0, 4) if sm == "robots" else None,
           "file_records_gz_bytes": size,
           "stages": {k: {"s": round(v[0], 4), "calls": v[1]} for k, v in sorted(T.items())},
           "maxrss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)}
    if mem:
        cur, peak = tracemalloc.get_traced_memory()
        out["tracemalloc_peak_mb"] = round(peak / 1e6, 1)
    print(json.dumps(out))


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else "robots", "--mem" in sys.argv))
