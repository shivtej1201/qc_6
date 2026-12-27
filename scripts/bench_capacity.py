"""PERF-1 capacity benchmark (no application code changed); the driver of the PERF-1B ladder and the release
benchmark (docs/audits/PERF_RELEASE_BENCHMARK.md). Linux only: it samples /proc for CPU and memory.

One Page check of scripts/bench_site.py (N pages, images off) run in THIS process by qc6.workers.runner.execute_run,
exactly as the worker runs it. Optional per-check knobs, passed the way a user passes them (site setting rate_rps,
run options source_concurrency / dest_concurrency): nothing in the code or its defaults is changed.

env: BENCH_ROOT (code tree), BENCH_PAGES (default 10000), BENCH_RATE (site rate_rps; unset = site default 12),
     BENCH_SRC (source_concurrency), BENCH_DEST (dest_concurrency), BENCH_OUT (output dir), BENCH_SLOW ("0.06,0.14")
     QC6_DATABASE_URL / QC6_DATA_DIR / QC6_ALLOW_PRIVATE_TARGETS=true / QC6_ENV_FILE=none set by the caller.

Writes BENCH_OUT/result.json and BENCH_OUT/samples.jsonl (one line a second: CPU per thread group of this process,
fixture server CPU, postgres CPU, RSS, I/O)."""
import asyncio
import gc as _gc
import hashlib
import json
import os
import resource
import socket
import sqlite3
import subprocess
import sys
import threading
import time
ROOT = os.environ["BENCH_ROOT"]
OUT = os.environ["BENCH_OUT"]
os.makedirs(OUT, exist_ok=True)
sys.path[:0] = [os.path.join(ROOT, "scripts"), ROOT, os.path.join(ROOT, "engine")]
import bench_spider as B  # noqa: E402

TCK = os.sysconf("SC_CLK_TCK")
parse_ms = []
from qc6.workers import coverage as CVmod  # noqa: E402
_op = CVmod.FingerprintEngine._parse_and_classify


def _timed(self, *a, **k):
    t = time.perf_counter()
    try:
        return _op(self, *a, **k)
    finally:
        parse_ms.append((time.perf_counter() - t) * 1000)


CVmod.FingerprintEngine._parse_and_classify = _timed
from qcv5.crawler.on_page_audit_engine import OnPageAuditEngine  # noqa: E402
perf = {}
_ps = OnPageAuditEngine.performance_summary


def _cap(self):
    o = _ps(self)
    perf.clear(); perf.update(o)
    return o


OnPageAuditEngine.performance_summary = _cap
marks = {}
_imp = CVmod.import_coverage


async def _timed_import(*a, **k):                       # the post-crawl import into PostgreSQL (crawl end -> import end)
    marks["import_start"] = time.monotonic()
    try:
        return await _imp(*a, **k)
    finally:
        marks["import_end"] = time.monotonic()


CVmod.import_coverage = _timed_import


def pct(xs, q):
    xs = sorted(xs)
    return round(xs[max(0, int(len(xs) * q) - 1)], 2) if xs else None


def proc_cpu(pid):
    try:
        f = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
        return (int(f[11]) + int(f[12])) / TCK
    except OSError:
        return 0.0


def threads_cpu():
    """CPU seconds of this process by thread group: main (event loop), onpage-parse, asyncio to_thread workers, other."""
    names = {t.native_id: t.name for t in threading.enumerate()}
    out = {}
    for t in os.listdir("/proc/self/task"):
        try:
            f = open(f"/proc/self/task/{t}/stat").read().rsplit(")", 1)[1].split()
        except OSError:
            continue
        name = names.get(int(t), "")
        g = ("main" if t == str(os.getpid()) else "parse" if name.startswith("onpage-parse") else
             "sampler" if name == "sampler" else "to_thread" if name.startswith(("asyncio", "ThreadPool")) else "other:" + (name or "native"))
        out[g] = out.get(g, 0.0) + (int(f[11]) + int(f[12])) / TCK
    return out


def pg_pids():
    out = []
    for p in os.listdir("/proc"):
        if p.isdigit():
            try:
                if open(f"/proc/{p}/comm").read().strip() in ("postgres", "postmaster"):
                    out.append(int(p))
            except OSError:
                pass
    return out


def io(pid):
    d = {}
    try:
        for line in open(f"/proc/{pid}/io"):
            k, v = line.split(":")
            d[k] = int(v)
    except OSError:
        pass
    return d.get("read_bytes", 0), d.get("write_bytes", 0)


def rss_mb(pid="self"):
    for line in open(f"/proc/{pid}/status"):
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) / 1024
    return 0.0


STOP = threading.Event()
SAMPLES = []
_seen_pg = {}                                           # pid -> last cpu, so exited backends still count up to their exit


def sampler(site_pid):
    prev_t, prev_th, prev_site = time.monotonic(), threads_cpu(), proc_cpu(site_pid)
    prev_pg = sum(proc_cpu(p) for p in pg_pids())
    f = open(os.path.join(OUT, "samples.jsonl"), "w")
    while not STOP.wait(1.0):
        now = time.monotonic()
        th, site, pg = threads_cpu(), proc_cpu(site_pid), sum(proc_cpu(p) for p in pg_pids())
        dt = now - prev_t
        rb, wb = io("self")
        s = {"t": round(now - T0, 1), "rss_mb": round(rss_mb(), 1),
             "cpu_pct": {k: round(100 * max(0.0, th.get(k, 0) - prev_th.get(k, 0)) / dt, 1) for k in th},
             "proc_cpu_pct": round(100 * (sum(th.values()) - sum(prev_th.values())) / dt, 1),
             "site_cpu_pct": round(100 * (site - prev_site) / dt, 1), "pg_cpu_pct": round(100 * max(0.0, pg - prev_pg) / dt, 1),
             "read_mb": round(rb / 2**20, 1), "write_mb": round(wb / 2**20, 1)}
        SAMPLES.append(s)
        f.write(json.dumps(s) + "\n"); f.flush()
        prev_t, prev_th, prev_site, prev_pg = now, th, site, pg


async def pg(q, *args):
    import asyncpg
    c = await asyncpg.connect(os.environ["QC6_DATABASE_URL"])
    try:
        return await c.fetch(q, *args)
    finally:
        await c.close()


PGSS = ("SELECT calls, round(total_exec_time::numeric,1) AS total_ms, round(mean_exec_time::numeric,3) AS mean_ms, rows, "
        "left(regexp_replace(query, '\\s+', ' ', 'g'), 140) AS q FROM pg_stat_statements WHERE dbid = "
        "(SELECT oid FROM pg_database WHERE datname = current_database()) ORDER BY total_exec_time DESC LIMIT 12")
PGSS_TOT = ("SELECT sum(calls)::bigint AS calls, round(sum(total_exec_time)::numeric,1) AS total_ms FROM pg_stat_statements "
            "WHERE dbid = (SELECT oid FROM pg_database WHERE datname = current_database())")


async def run_check(port, pages):
    from qc6 import services
    from qc6.db.migrate import migrate
    from qc6.db.pool import get_pool
    from qc6.workers.runner import execute_run
    await migrate()
    await pg("CREATE EXTENSION IF NOT EXISTS pg_stat_statements")
    await pg("SELECT pg_stat_statements_reset()")
    pool = await get_pool()
    ws = await services.create_workspace(pool, "PERF-1", f"perf{time.time_ns()}@bench.test", "Bench")
    st = {"sitemap_url": f"http://127.0.0.1:{port}/sitemap.xml"}
    if os.environ.get("BENCH_RATE"):
        st["rate_rps"] = float(os.environ["BENCH_RATE"])
    sid = await services.create_site(pool, ws["workspace_id"], "Bench", f"http://127.0.0.1:{port}", st)
    opts = {"images": os.environ.get("BENCH_IMAGES", "").strip() == "1"}   # off unless BENCH_IMAGES=1
    if os.environ.get("BENCH_SRC"):
        opts["source_concurrency"] = int(os.environ["BENCH_SRC"])
    if os.environ.get("BENCH_DEST"):
        opts["dest_concurrency"] = int(os.environ["BENCH_DEST"])
    rid = await services.start_run(pool, sid, "coverage", opts)
    t0 = time.monotonic()
    await execute_run(pool, rid)
    took = time.monotonic() - t0
    r = await pool.fetchrow("SELECT status, summary, progress, options FROM runs WHERE id = $1", rid)
    await pool.close()
    import qc6.db.pool as P
    P._pool = None
    return sid, rid, took, t0, r


def digests(rid, sid, base):
    async def go():
        rows = await pg("""SELECT f.rule, f.severity, fd.page_url, fd.subject, fd.evidence::text AS ev FROM findings fd
                           JOIN fixes f ON f.id = fd.fix_id WHERE fd.run_id = $1""", rid)
        fixes = await pg("SELECT rule, severity, scope, subject, status, pages_affected FROM fixes WHERE site_id = $1", sid)
        score = await pg("SELECT formula, score, dimensions::text AS d FROM score_snapshots WHERE run_id = $1 ORDER BY formula", rid)
        pages = await pg("SELECT count(*) AS n, count(*) FILTER (WHERE http_status = 200) AS ok, count(*) FILTER (WHERE http_status >= 400) AS err, "
                         "count(*) FILTER (WHERE http_status BETWEEN 300 AND 399) AS redir FROM pages WHERE run_id = $1", rid)
        sizes = await pg("SELECT relname, pg_total_relation_size(c.oid) AS b FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                         "WHERE n.nspname = 'public' AND c.relkind = 'r' ORDER BY 2 DESC LIMIT 8")
        dbsize = await pg("SELECT pg_database_size(current_database()) AS b")
        counts = {t: (await pg(f"SELECT count(*) AS n FROM {t} WHERE run_id = $1", rid))[0]["n"]
                  for t in ("pages", "findings", "links", "page_links") if (await pg("SELECT to_regclass($1) AS r", t))[0]["r"]}
        return rows, fixes, score, pages, sizes, dbsize, counts
    rows, fixes, score, pages, sizes, dbsize, counts = asyncio.run(go())
    nb = lambda s: str(s).replace(base, "BASE")  # noqa: E731
    f1 = sorted("|".join(nb(r[k]) for k in ("rule", "severity", "page_url", "subject")) for r in rows)
    f2 = sorted("|".join(nb(r[k]) for k in ("rule", "page_url", "subject", "ev")) for r in rows)
    fx = sorted("|".join(nb(r[k]) for k in ("rule", "severity", "scope", "subject", "status", "pages_affected")) for r in fixes)
    h = lambda xs: hashlib.sha256("\n".join(xs).encode()).hexdigest()[:16]  # noqa: E731
    return {"findings": len(rows), "findings_sha": h(f1), "findings_evidence_sha": h(f2), "fixes": len(fixes), "fixes_sha": h(fx),
            "score": [(r["formula"], float(r["score"])) for r in score], "score_sha": h([json.dumps([r["formula"], float(r["score"]), r["d"]]) for r in score]),
            "pages": dict(pages[0]), "row_counts": counts, "pg_db_bytes": dbsize[0]["b"],
            "pg_largest_tables": {r["relname"]: r["b"] for r in sizes}}


GC = {"collections": [0, 0, 0], "seconds": [0.0, 0.0, 0.0], "_t": 0.0}
def _gc_cb(phase, info):
    if phase == "start":
        GC["_t"] = time.perf_counter()
    else:
        g = info.get("generation", 0); GC["collections"][g] += 1; GC["seconds"][g] += time.perf_counter() - GC["_t"]
_gc.callbacks.append(_gc_cb)
EPOCH = time.time() - time.monotonic()


def crawl_outcomes(db):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        q = lambda sql: c.execute(sql).fetchall()  # noqa: E731
        st = dict(q("""SELECT CASE WHEN http_status IS NULL THEN 'none' WHEN http_status < 300 THEN '2xx' WHEN http_status < 400 THEN '3xx'
                       WHEN http_status < 500 THEN cast(http_status AS TEXT) ELSE '5xx' END, count(*) FROM on_page_source_pages GROUP BY 1"""))
        return {"status": st,
                "initial_redirects": q("SELECT count(*) FROM on_page_source_pages WHERE redirect_count > 0")[0][0],
                "retried_pages": q("SELECT count(*) FROM on_page_source_pages WHERE attempts > 1")[0][0],
                "attempts_total": q("SELECT sum(attempts) FROM on_page_source_pages")[0][0],
                "error_types": dict(q("SELECT COALESCE(error_type, ''), count(*) FROM on_page_source_pages WHERE COALESCE(error_type,'') != '' GROUP BY 1")),
                "content_types": dict(q("SELECT substr(COALESCE(content_type,''),1,24), count(*) FROM on_page_source_pages GROUP BY 1 ORDER BY 2 DESC LIMIT 8")),
                "links_extracted": q("SELECT count(*) FROM on_page_link_relationships")[0][0],
                "link_occurrences": q("SELECT sum(occurrence_count) FROM on_page_link_relationships")[0][0],
                "images_extracted": q("SELECT count(*) FROM on_page_image_relationships")[0][0],
                "html_bytes_total": q("SELECT sum(html_bytes) FROM on_page_source_pages")[0][0],
                "html_truncated": q("SELECT count(*) FROM on_page_source_pages WHERE html_truncated = 1")[0][0]}
    finally:
        c.close()


if __name__ == "__main__":
    pages = int(os.environ.get("BENCH_PAGES", "10000"))
    port = B.free_port()
    cmd = [sys.executable, os.environ.get("BENCH_SITE") or os.path.join(ROOT, "scripts", "bench_site.py"), "--pages", str(pages), "--port", str(port)]
    if os.environ.get("BENCH_SLOW"):
        cmd += ["--slow", os.environ["BENCH_SLOW"]]
    site = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close(); break
            except OSError:
                time.sleep(0.1)
        T0 = time.monotonic()
        th0 = threads_cpu()
        smp = threading.Thread(target=sampler, args=(site.pid,), daemon=True, name="sampler"); smp.start()
        site_cpu0 = proc_cpu(site.pid)
        sid, rid, took, t_run0, r = asyncio.run(run_check(port, pages))
        STOP.set(); smp.join(3)
        th1 = threads_cpu()
        site_cpu = proc_cpu(site.pid) - site_cpu0
        pgss = asyncio.run(pg(PGSS)); pgtot = asyncio.run(pg(PGSS_TOT))
        summ = r["summary"] if isinstance(r["summary"], dict) else json.loads(r["summary"] or "{}")
        prog = r["progress"] if isinstance(r["progress"], dict) else json.loads(r["progress"] or "{}")
        run_dir = os.path.join(os.environ["QC6_DATA_DIR"], "runs", str(rid))
        db = os.path.join(run_dir, "coverage.db")
        dirsize = sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(run_dir) for f in fs)
        crawl_end = marks.get("import_start", T0) - t_run0
        imp = marks.get("import_end", 0) - marks.get("import_start", 0)
        ru = resource.getrusage(resource.RUSAGE_SELF)
        res = {
            "root": ROOT, "pages": pages, "rate": os.environ.get("BENCH_RATE") or "site default (12)",
            "source_concurrency": os.environ.get("BENCH_SRC") or "preset", "dest_concurrency": os.environ.get("BENCH_DEST") or "preset",
            "run_id": rid, "site_id": sid, "status": r["status"], "seconds_total": round(took, 1),
            "seconds_crawl_to_import": round(crawl_end, 1), "seconds_import": round(imp, 1),
            "seconds_after_import": round(took - crawl_end - imp, 1),
            "completed_pages_per_s_end_to_end": round(pages / took, 2),
            "crawl_pages_per_s": round(pages / max(perf.get("elapsed_sec") or 1e-6, 1e-6), 2),
            "engine": {k: perf.get(k) for k in ("elapsed_sec", "http_requests_total", "achieved_primary_rps", "target_rps_final",
                                                "latency_avg_ms", "latency_p95_ms", "network_errors", "timeouts", "cpu_avg_pct",
                                                "cpu_peak_pct", "rss_peak_mb", "db_flush_avg_ms", "db_flush_p95_ms", "db_rows_written",
                                                "parse_q_peak", "write_q_peak", "dest_q_peak", "waf_events", "cooldowns")},
            "accounting": {k: prog.get(k) for k in ("urls_discovered", "pages_pending", "pages_blocked", "pages_fetched", "pages_failed",
                                                    "pages_http_error", "pages_audited")},
            "post_crawl_steps_s": summ.get("timings"),
            "parse_ms": {"n": len(parse_ms), "mean": round(sum(parse_ms) / max(1, len(parse_ms)), 2), "p50": pct(parse_ms, .5),
                         "p95": pct(parse_ms, .95), "total_s": round(sum(parse_ms) / 1000, 1)},
            "cpu_s": {"process_user": round(ru.ru_utime, 1), "process_sys": round(ru.ru_stime, 1),
                      "by_thread_group_live_at_end": {k: round(th1.get(k, 0) - th0.get(k, 0), 1) for k in th1},
                      "by_thread_group_sampled": {g: round(sum(x["cpu_pct"].get(g, 0) for x in SAMPLES) / 100, 1)
                                                  for g in sorted({g for x in SAMPLES for g in x["cpu_pct"]})},
                      "postgres_sampled": round(sum(x["pg_cpu_pct"] for x in SAMPLES) / 100, 1),
                      "fixture_site": round(site_cpu, 1)},
            "peak_rss_mb": round(ru.ru_maxrss / 1024, 1),
            "rss_avg_mb": round(sum(x["rss_mb"] for x in SAMPLES) / max(1, len(SAMPLES)), 1),
            "rss_end_mb": SAMPLES[-1]["rss_mb"] if SAMPLES else None,
            "gc": {"collections": GC["collections"], "seconds": [round(x, 2) for x in GC["seconds"]]},
            "epoch": {"run_start": round(EPOCH + t_run0, 2), "import_start": round(EPOCH + marks.get("import_start", 0), 2),
                      "import_end": round(EPOCH + marks.get("import_end", 0), 2), "run_end": round(EPOCH + t_run0 + took, 2),
                      "crawl_start_est": round(EPOCH + marks.get("import_start", 0) - (perf.get("elapsed_sec") or 0), 2)},
            "site": os.environ.get("BENCH_SITE") or "scripts/bench_site.py",
            "outcomes": crawl_outcomes(db) if os.path.exists(db) else None,
            "samples": len(SAMPLES),
            "coverage_db_bytes": os.path.getsize(db) if os.path.exists(db) else None, "run_dir_bytes": dirsize,
            "pg_statements": {"total": dict(pgtot[0]), "top": [dict(x) for x in pgss]},
            **digests(rid, sid, f"http://127.0.0.1:{port}"),
        }
        json.dump(res, open(os.path.join(OUT, "result.json"), "w"), indent=1, default=str)
        print(json.dumps({k: res[k] for k in ("status", "seconds_total", "seconds_crawl_to_import", "seconds_import", "crawl_pages_per_s",
                                              "findings_sha", "fixes_sha", "score", "peak_rss_mb")}, default=str))
    finally:
        STOP.set()
        site.terminate(); site.wait(10)
