"""PERF-1C: worker processes, progress off the event loop, worker observability.

Unit tests: no database needed except the last (worker counts from the registry), which uses the test PostgreSQL."""
from __future__ import annotations

import asyncio
import inspect
import os
import sqlite3
import sys
import time

# Set before any qc6 module reads its settings (as the other test modules do): settings are read once, at import.
os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import launcher  # noqa: E402
from qc6.workers import coverage  # noqa: E402

PY = sys.executable
SLEEPER = [PY, "-c", "import time\nwhile True: time.sleep(0.1)"]


# ---------------------------------------------------------------- QC6_WORKER_PROCESSES
def test_default_is_one_worker():
    assert launcher.worker_processes({}) == 1
    assert launcher.worker_processes({"QC6_WORKER_PROCESSES": "  "}) == 1


def test_valid_counts_up_to_the_cpu_count():
    assert launcher.worker_processes({"QC6_WORKER_PROCESSES": "2"}, cpus=4) == 2
    assert launcher.worker_processes({"QC6_WORKER_PROCESSES": "4"}, cpus=4) == 4


@pytest.mark.parametrize("value", ["0", "-1", "two", "1.5", "9", "100"])
def test_invalid_counts_are_refused_with_a_message(value):
    with pytest.raises(ValueError) as e:
        launcher.worker_processes({"QC6_WORKER_PROCESSES": value}, cpus=64)
    assert "QC6_WORKER_PROCESSES" in str(e.value)


def test_more_workers_than_cores_needs_the_override():
    with pytest.raises(ValueError) as e:
        launcher.worker_processes({"QC6_WORKER_PROCESSES": "3"}, cpus=2)
    assert "QC6_WORKER_PROCESSES_OVERRIDE" in str(e.value)
    assert launcher.worker_processes({"QC6_WORKER_PROCESSES": "3", "QC6_WORKER_PROCESSES_OVERRIDE": "1"}, cpus=2) == 3
    with pytest.raises(ValueError):                      # the override never lifts the hard limit
        launcher.worker_processes({"QC6_WORKER_PROCESSES": "9", "QC6_WORKER_PROCESSES_OVERRIDE": "1"}, cpus=2)


def test_each_worker_gets_its_own_registry_id():
    assert launcher.worker_envs(1, {"QC6_WORKER_ID": "box"})[0]["QC6_WORKER_ID"] == "box"     # unchanged for one
    ids = [e.get("QC6_WORKER_ID") for e in launcher.worker_envs(3, {"QC6_WORKER_ID": "box"})]
    assert ids == ["box-1", "box-2", "box-3"]
    envs = launcher.worker_envs(2, {"PATH": "x"})          # default ids are per process (w-<pid>): left unset
    assert all("QC6_WORKER_ID" not in e and e["PATH"] == "x" for e in envs)


def test_a_crash_restarts_only_that_worker():
    lines = []
    sups = [launcher.WorkerSupervisor(cmd=SLEEPER, cwd=os.getcwd(), env=e, out=lines.append, poll_s=0.05, backoff=(0.1,))
            for e in launcher.worker_envs(2)]
    for s in sups:
        s.start()
    try:
        a, b = sups[0].proc, sups[1].proc
        a.kill()
        end = time.monotonic() + 10
        while time.monotonic() < end and not (sups[0].restarts == 1 and sups[0].proc.poll() is None):
            time.sleep(0.05)
        assert sups[0].restarts == 1 and sups[0].proc is not a
        assert sups[1].restarts == 0 and sups[1].proc is b and b.poll() is None     # the other kept running
    finally:
        for s in sups:
            s.stop(timeout=5)
    assert all(s.proc.poll() is not None for s in sups)


# ---------------------------------------------------------------- progress figures off the event loop
def _coverage_db(path, n):
    c = sqlite3.connect(path)
    c.execute("""CREATE TABLE on_page_source_pages (job_id TEXT, crawl_state TEXT, robots_status TEXT, error_type TEXT,
                 redirect_count INT, initial_http_status INT, http_status INT, waf_status TEXT, crawl_depth INT,
                 discovery_source TEXT, response_time_ms REAL)""")
    rows = []
    for i in range(n):
        if i % 10 == 0:
            rows.append(("j", "PENDING", None, None, 0, None, None, None, None, "sitemap", None))
        elif i % 10 == 1:
            rows.append(("j", "COMPLETED", None, "Broken URL", 0, 404, 404, "NONE", 0, "sitemap", 20.0))
        else:
            rows.append(("j", "COMPLETED", None, None, 0, 200, 200, "NONE", 1, "link", 10.0))
    c.executemany("INSERT INTO on_page_source_pages VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    c.commit()
    c.close()


def test_read_progress_gives_the_same_figures_as_before(tmp_path):
    db = str(tmp_path / "coverage.db")
    _coverage_db(db, 1000)
    c = sqlite3.connect(db)
    direct = coverage.crawl_progress(c, "j")
    c.close()
    got = coverage.read_progress(db, "j")
    assert got == direct
    assert got["urls_discovered"] == 1000 and got["pages_pending"] == 100 and got["pages_http_error"] == 100
    assert got["pages_done"] == 900


def test_progress_read_runs_in_a_thread_and_the_loop_keeps_running(tmp_path):
    db = str(tmp_path / "coverage.db")
    _coverage_db(db, 300_000)
    src = inspect.getsource(coverage.run_coverage)
    assert "asyncio.to_thread(read_progress" in src            # the 2-second progress read is not on the event loop

    async def go():
        gaps, last, stop = [], time.perf_counter(), False

        async def ticker():
            nonlocal last
            while not stop:
                await asyncio.sleep(0.005)
                now = time.perf_counter()
                gaps.append(now - last)
                last = now

        t = asyncio.create_task(ticker())
        await asyncio.sleep(0.02)
        t0 = time.perf_counter()
        await asyncio.to_thread(coverage.read_progress, db, "j")
        took = time.perf_counter() - t0
        stop = True
        await t
        return took, max(gaps)

    took, worst_gap = asyncio.run(go())
    # the read itself takes a while; the loop never waits for all of it (it does still share the interpreter)
    assert worst_gap < max(0.05, took * 0.8), (took, worst_gap)


# ---------------------------------------------------------------- worker observability
def test_queue_depths_and_pipeline_figures():
    from qcv5.crawler.on_page_audit_engine import OnPageAuditEngine

    class Eng:
        queue_depths = OnPageAuditEngine.queue_depths
        target_rps = 12.0

        def __init__(self):
            self._fetch_q = asyncio.Queue(maxsize=8)
            self._parse_q = None
            self._write_q = asyncio.Queue(maxsize=2000)
            self.metrics = {"started_monotonic": time.monotonic() - 10, "retries": 3, "http_requests": 120,
                            "primary_requests": 110}

    e = Eng()
    e._fetch_q.put_nowait(1)
    q = e.queue_depths()
    assert q == {"fetch": {"depth": 1, "max": 8}, "write": {"depth": 0, "max": 2000}}     # missing queues left out
    f = coverage.pipeline_figures(e)
    assert f["queues"] == q and f["retries"] == 3 and f["target_rps"] == 12.0
    assert 10 <= f["requests_per_sec"] <= 12.1 and 9 <= f["primary_requests_per_sec"] <= 11.1


def test_pipeline_figures_never_raise():
    class Broken:
        def queue_depths(self):
            raise RuntimeError("no")
    assert coverage.pipeline_figures(Broken()) == {}


def test_worker_counts_from_the_registry(pg_pool):
    from qc6 import services
    from qc6.workers import runner

    async def go():
        pool = await pg_pool()
        ws = await services.create_workspace(pool, "Count Co", "c@count.test", "Cora")
        sid = await services.create_site(pool, ws["workspace_id"], "C", "https://c.example")
        rid = await services.start_run(pool, sid, "coverage", {})
        await pool.execute("DELETE FROM workers")
        await pool.execute("INSERT INTO workers (id, last_seen, run_id, status) VALUES ('a', now(), NULL, 'idle'), "
                           "('b', now(), $1, 'busy'), ('old', now() - interval '1 hour', NULL, 'idle')", rid)
        got = await runner.worker_counts(pool)
        await pool.execute("DELETE FROM workers")
        await pool.close()
        return got

    assert asyncio.run(go()) == {"total": 2, "busy": 1, "idle": 1}        # the hour-old entry is not counted


# ---------------------------------------------------------------- duplicate prevention with several workers
def test_two_workers_claiming_at_once_never_run_one_site_twice(pg_pool):
    """Defence in depth. Worker A has claimed site S's first check but not committed yet when worker B claims. Plain CLAIM_SQL lets B
    take S's second check (the race); claim_next makes B wait for A, see A's check, and leave the second one queued."""
    from qc6 import services
    from qc6.workers import runner

    async def go():
        pool = await pg_pool()
        ws = await services.create_workspace(pool, "Race Co", "r@race.test", "Ravi")
        sid = await services.create_site(pool, ws["workspace_id"], "S", "https://s.example")
        other = await services.create_site(pool, ws["workspace_id"], "T", "https://t.example")
        await pool.execute("UPDATE runs SET status = 'cancelled' WHERE status IN ('queued', 'running', 'pausing', 'cancelling')")
        r1 = await services.start_run(pool, sid, "coverage", {})
        # a second waiting check of the same site: start_run refuses one, so this only arises if two starts race past
        # its check-then-insert; inserted directly here to exercise the workers' side
        r2 = await pool.fetchval("INSERT INTO runs (site_id, kind, options) VALUES ($1, 'coverage', '{}') RETURNING id", sid)
        out = {}

        async def a_claims_and_holds(use_lock):
            async with pool.acquire() as conn:
                tr = conn.transaction()
                await tr.start()
                out["a"] = await conn.fetchval(runner.CLAIM_SQL, "w-a")
                if use_lock:
                    await conn.execute("SELECT pg_advisory_xact_lock(hashtext('qc6.claim.site'), $1::int)", sid)
                await asyncio.sleep(0.5)                 # B claims meanwhile
                await tr.commit()

        # 1) the race, with plain CLAIM_SQL on both sides
        ta = asyncio.create_task(a_claims_and_holds(False))
        await asyncio.sleep(0.1)
        out["b_plain"] = await pool.fetchval(runner.CLAIM_SQL, "w-b")
        await ta
        raced = sorted([out["a"], out["b_plain"]])
        # reset both to queued
        await pool.execute("UPDATE runs SET status = 'queued', worker_id = NULL WHERE id = ANY($1::bigint[])", [r1, r2])
        # 2) with claim_next: B waits for A's per-site lock, then sees A's check and claims nothing of site S
        ta = asyncio.create_task(a_claims_and_holds(True))
        await asyncio.sleep(0.1)
        out["b"] = await runner.claim_next(pool, "w-b")
        await ta
        st = dict(await pool.fetch("SELECT id, status FROM runs WHERE id = ANY($1::bigint[])", [r1, r2]))
        # 3) a check of another site is still claimed straight away
        r3 = await services.start_run(pool, other, "coverage", {})
        out["c"] = await runner.claim_next(pool, "w-c")
        await pool.execute("UPDATE runs SET status = 'cancelled' WHERE id = ANY($1::bigint[])", [r1, r2, r3])
        await pool.close()
        return raced, out, st, r1, r2, r3

    raced, out, st, r1, r2, r3 = asyncio.run(go())
    assert raced == [r1, r2]                       # the race exists with plain CLAIM_SQL: both checks of S claimed
    assert out["a"] == r1 and out["b"] is None     # claim_next: B got nothing of S ...
    assert st == {r1: "running", r2: "queued"}     # ... and S's second check is still waiting, not lost
    assert out["c"] == r3


def test_launcher_starts_two_supervised_workers_and_stops_both(tmp_path):
    """QC6_WORKER_PROCESSES=2 against a database of its own: two worker processes register, a killed one is restarted
    on its own while the other keeps running, and Ctrl+C stops both."""
    import signal
    import subprocess
    from tests.test_worker_supervision import _children, _free_port, _runner_pids, _until
    url = os.environ.get("QC6_TEST_DATABASE_URL")
    if not url:
        pytest.skip("QC6_TEST_DATABASE_URL not set")
    if os.name == "nt":
        pytest.skip("signals differ on Windows; the supervisor unit tests cover it")
    from urllib.parse import urlsplit, urlunsplit
    u = urlsplit(url)
    url = urlunsplit(u._replace(path=u.path.rstrip("/") + "_launcher2"))
    port = _free_port()
    env = {**os.environ, "QC6_DATABASE_URL": url, "QC6_DATA_DIR": str(tmp_path / "data"), "PORT": str(port),
           "QC6_NO_BROWSER": "1", "PYTHONUNBUFFERED": "1", "QC6_WORKER_PROCESSES": "2", "QC6_WORKER_PROCESSES_OVERRIDE": "1"}
    env.pop("QC6_PORT", None)
    log = open(tmp_path / "launcher.log", "w+")
    root = os.path.dirname(os.path.dirname(os.path.abspath(launcher.__file__)))
    p = subprocess.Popen([PY, "-m", "qc6.launcher"], cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
    read = lambda: open(tmp_path / "launcher.log").read()  # noqa: E731
    try:
        assert _until(lambda: len(_runner_pids(p.pid)) == 2, 60), read()
        assert "2 QC workers are running" in read()
        a, b = sorted(_runner_pids(p.pid))
        os.kill(a, signal.SIGKILL)
        assert _until(lambda: len(_runner_pids(p.pid)) == 2 and a not in _runner_pids(p.pid), 20), read()
        assert b in _runner_pids(p.pid)                    # the other worker was not touched
        p.send_signal(signal.SIGINT)
        p.wait(timeout=60)
    finally:
        if p.poll() is None:
            kids = _children(p.pid)
            p.kill()
            for k in kids:
                k.kill()
    out = read()
    assert out.count("stopped unexpectedly") == 1


def test_launcher_refuses_an_invalid_worker_count(tmp_path):
    import subprocess
    root = os.path.dirname(os.path.dirname(os.path.abspath(launcher.__file__)))
    env = {**os.environ, "QC6_WORKER_PROCESSES": "zero", "QC6_NO_BROWSER": "1"}
    url = os.environ.get("QC6_TEST_DATABASE_URL")
    if not url:
        pytest.skip("QC6_TEST_DATABASE_URL not set")
    env["QC6_DATABASE_URL"] = url
    env["QC6_DATA_DIR"] = str(tmp_path / "data")
    r = subprocess.run([PY, "-m", "qc6.launcher"], cwd=root, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode != 0
    assert "QC6_WORKER_PROCESSES should be a whole number" in (r.stdout + r.stderr)
