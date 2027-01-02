"""Automatic pause and resume when the database connection is lost (qc6.connectivity).

Every outage below is real: QC talks to PostgreSQL through tests/db_proxy.DbProxy, and the test cuts that relay
(every open connection dropped, new ones refused) while a check, an audit, a findings write or a report build is under
way, then restores it. A test passes only if the operation paused by itself (status file PAUSED_CONNECTION_LOST),
resumed by itself under the same id, finished, and left the same data as a check without an outage. Monkeypatching is
used only to time a cut at an exact point (inside a transaction, inside a report build) and to shorten the backoff.
"""
import asyncio
import json
import os
import random
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from db_proxy import DbProxy  # noqa: E402
from fixture_site import FixtureSite  # noqa: E402
from qc6 import connectivity, services  # noqa: E402
from qc6.workers import runner  # noqa: E402
from qc6.workers.runner import CLAIM_SQL, execute_run, recover_stale, waiting_checks  # noqa: E402


@pytest.fixture(scope="module")
def site_srv():
    s = FixtureSite()
    yield s
    s.close()


@pytest.fixture(scope="module")
def site_srv_b():
    """A second fixture site on its own port, for tests with two sites. (Not "localhost": it can resolve to ::1,
    which QC never connects to.)"""
    s = FixtureSite()
    yield s
    s.close()


@pytest.fixture
def fast(monkeypatch, tmp_path):
    """Short backoff so an outage of a few seconds sees several reconnection attempts; data under tmp_path."""
    from qc6.settings import settings
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    monkeypatch.setattr(settings, "worker_id", f"w-test-{random.randrange(10**6)}")
    monkeypatch.setattr(connectivity, "BACKOFF_BASE_S", 0.2)
    monkeypatch.setattr(connectivity, "BACKOFF_CAP_S", 1.0)
    return tmp_path


@pytest.fixture
def proxied(migrated):
    proxies = []

    def make():
        p = DbProxy.for_dsn(migrated)
        proxies.append(p)
        return p
    yield make
    for p in proxies:
        p.close()


async def _pool(dsn):
    import asyncpg
    from qc6.db.pool import _init
    return await asyncpg.create_pool(dsn, min_size=1, max_size=4, init=_init)


async def _direct(migrated):
    import asyncpg
    from qc6.db.pool import _init
    return await asyncpg.create_pool(migrated, min_size=1, max_size=2, init=_init)


async def _new_check(pool, site_srv, name, n=8, rate=6, kind="coverage", urls=True):
    ws = await services.create_workspace(pool, f"{name} Co", f"{name.lower()}@conn.test", name)
    sid = await services.create_site(pool, ws["workspace_id"], name, site_srv.base, {"rate_rps": rate, "visitors": 1})
    await pool.execute("UPDATE runs SET status = 'cancelled' WHERE status IN ('queued', 'running', 'pausing')")
    opts = {"images": False}
    if urls:
        opts["urls"] = site_srv.urls(per_template=n)
    rid = await services.start_run(pool, sid, kind, opts)
    assert await pool.fetchval(CLAIM_SQL, "w-conn") == rid
    return sid, rid, opts.get("urls")


async def _wait(pred, timeout=60.0, every=0.1):
    t = time.time()
    while time.time() - t < timeout:
        v = pred()
        if asyncio.iscoroutine(v):
            v = await v
        if v:
            return v
        await asyncio.sleep(every)
    raise AssertionError("timed out waiting")


def _paused(data_dir, op_id=None):
    for st in connectivity.read_statuses(str(data_dir)):
        if st.get("state") in ("PAUSED_CONNECTION_LOST", "RECONNECTING") and (
                op_id is None or (st.get("operation") or {}).get("id") == op_id):
            return st
    return None


async def _facts(pool, rid):
    return {
        "status": await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid),
        "attempts": await pool.fetchval("SELECT attempts FROM runs WHERE id = $1", rid),
        "pages": await pool.fetchval("SELECT count(*) FROM pages WHERE run_id = $1", rid),
        "distinct_pages": await pool.fetchval("SELECT count(DISTINCT url) FROM pages WHERE run_id = $1", rid),
        "findings": await pool.fetchval("SELECT count(*) FROM findings WHERE run_id = $1", rid),
        "events": [r["kind"] for r in await pool.fetch("SELECT kind FROM run_events WHERE run_id = $1 ORDER BY id", rid)],
        "error": await pool.fetchval("SELECT error FROM runs WHERE id = $1", rid),
    }


def _assert_recovered(f, n_pages=None, outages=1):
    assert f["status"] == "completed", f
    assert f["error"] is None
    assert f["pages"] == f["distinct_pages"]                       # never a page twice
    if n_pages is not None:
        assert f["pages"] == n_pages
    assert f["events"].count("connection_lost") == outages, f["events"]
    assert f["events"].count("connection_restored") == outages
    assert f["events"].count("resumed") == outages
    assert "failed" not in f["events"]


# ================================================================== no database needed
def test_classification_keeps_target_site_failures_apart():
    import asyncpg
    import httpx
    assert connectivity.is_db_connection_error(asyncpg.exceptions.ConnectionDoesNotExistError("closed"))
    assert connectivity.is_db_connection_error(asyncpg.exceptions.AdminShutdownError("shutdown"))
    assert connectivity.is_db_connection_error(asyncpg.exceptions.CannotConnectNowError("starting"))
    assert connectivity.is_db_connection_error(asyncpg.exceptions.TooManyConnectionsError("full"))
    try:
        try:
            raise asyncpg.exceptions.ConnectionDoesNotExistError("x")
        except Exception as e:
            raise RuntimeError("import failed") from e
    except RuntimeError as wrapped:
        assert connectivity.is_db_connection_error(wrapped)        # found through the cause chain
    assert not connectivity.is_db_connection_error(ValueError("bad"))
    assert not connectivity.is_db_connection_error(asyncpg.exceptions.UniqueViolationError("dup"))
    # a website refusing or timing out is a page result, never a database outage
    try:
        try:
            raise ConnectionRefusedError(111, "refused")
        except OSError as e:
            raise httpx.ConnectError("site refused") from e
    except httpx.ConnectError as site_err:
        assert not connectivity.maybe_db_connection_error(site_err)
        assert not connectivity.is_db_connection_error(site_err)
    assert not connectivity.maybe_db_connection_error(httpx.ReadTimeout("slow site"))
    assert connectivity.maybe_db_connection_error(ConnectionRefusedError(111, "refused"))   # decided by a probe


def test_a_refused_database_connect_is_an_outage_even_if_the_database_is_back_by_the_probe():
    """A connection refused while asyncpg was opening it is a database outage. It must not depend on a probe a moment
    later failing too: the database may already be back, and the check would then be marked failed, not resumed."""
    import socket
    import asyncpg
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()                                        # nothing listens on this port now

    async def refused():
        try:
            await asyncpg.connect(host="127.0.0.1", port=port, user="x", database="x", timeout=5, ssl=False)
        except Exception as e:
            return e
    err = asyncio.run(refused())
    assert isinstance(err, OSError), err
    assert connectivity.is_db_connection_error(err)
    try:
        raise RuntimeError("could not read the next batch") from err
    except RuntimeError as wrapped:
        assert connectivity.is_db_connection_error(wrapped)
    assert asyncio.run(connectivity.classify(None, err))        # decided without a probe (no pool needed)
    # the same error type raised anywhere else is still only "maybe", decided by a probe
    assert not connectivity.is_db_connection_error(ConnectionRefusedError(111, "refused"))


def test_backoff_is_bounded_with_jitter():
    b = connectivity.Backoff(base=1, cap=30, rng=random.Random(7))
    for n in range(1, 40):
        d = min(30, 2 ** (n - 1))
        for _ in range(20):
            v = b.delay(n)
            assert d / 2 <= v <= d
    assert len({round(b.delay(5), 6) for _ in range(20)}) > 10      # jittered: workers don't retry in step
    assert max(b.delay(1000) for _ in range(50)) <= 30              # never beyond the cap, however long the outage


def test_wait_for_db_keeps_paused_past_the_window_and_never_gives_up(tmp_path, monkeypatch):
    monkeypatch.setattr(connectivity, "SLOW_RETRY_S", 0.05)
    answers = iter([False] * 12 + [True])
    seen_states = []

    async def fake_usable(pool, timeout=0, write=None, expire=True):
        st = connectivity.read_statuses(str(tmp_path))
        seen_states.append(st[0]["state"] if st else None)
        return next(answers)
    monkeypatch.setattr(connectivity, "db_usable", fake_usable)
    slept = []

    async def sleep(s):
        slept.append(s)
        await asyncio.sleep(0)
    o = asyncio.run(connectivity.wait_for_db(
        object(), data_dir=str(tmp_path), worker_id="w-x", operation={"kind": "check", "id": 41, "name": "Check 41"},
        reason="test", checkpoint={"pages_done": 3}, window_s=0.0, sleep=sleep,
        backoff=connectivity.Backoff(base=0.01, cap=0.02)))
    assert o.restored_at is not None and o.attempts == 13 and o.window_exceeded
    assert set(seen_states) == {"RECONNECTING"}
    assert all(s == 0.05 for s in slept[1:])                         # past the window: slow, steady retries
    final = connectivity.read_statuses(str(tmp_path))[0]
    assert final["state"] == "RESUMING" and final["operation"]["id"] == 41 and final["checkpoint"] == {"pages_done": 3}
    kinds = [e["event"] for e in o.events]
    assert kinds[:2] == ["connection_lost", "operation_paused"] and kinds[-1] == "connection_restored"
    assert "recovery_window_exceeded" in kinds


def test_status_file_is_atomic_and_holds_no_secrets(tmp_path):
    connectivity.write_status(str(tmp_path), "w/../odd id", {"state": "PAUSED_CONNECTION_LOST", "reason": "r"})
    files = os.listdir(os.path.join(tmp_path, "status"))
    assert files == ["worker-w_.._odd_id.json"]                     # no path escapes, no temp file left behind
    text = open(os.path.join(tmp_path, "status", files[0])).read()
    assert "postgresql://" not in text and "password" not in text.lower()
    assert json.loads(text)["state"] == "PAUSED_CONNECTION_LOST"
    # a worker that died while paused stops showing once its file is no longer refreshed, and is cleaned up later
    path = os.path.join(tmp_path, "status", files[0])
    old = time.time() - connectivity.STATUS_FRESH_S - 5
    os.utime(path, (old, old))
    assert connectivity.read_statuses(str(tmp_path)) == [] and os.path.exists(path)
    ancient = time.time() - connectivity.STATUS_REMOVE_S - 5
    os.utime(path, (ancient, ancient))
    assert connectivity.read_statuses(str(tmp_path)) == [] and not os.path.exists(path)


def test_status_file_of_an_ended_worker_is_dropped(tmp_path):
    """QC closed or restarted during an outage leaves its worker's status file behind. It must not keep showing a
    paused operation nor protect that check from being taken over by the new worker (runner.waiting_checks)."""
    import subprocess
    import sys
    import psutil
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    started = psutil.Process(child.pid).create_time() if psutil.pid_exists(child.pid) else time.time()
    child.wait()
    doc = {"state": "RECONNECTING", "operation": {"kind": "check", "id": 7}}
    connectivity.write_status(str(tmp_path), "w-alive", doc)                      # this process: alive
    connectivity.write_status(str(tmp_path), "w-ended", doc)
    p = os.path.join(connectivity.status_dir(str(tmp_path)), "worker-w-ended.json")
    with open(p, encoding="utf-8") as f:
        ended = json.load(f)
    ended.update(pid=child.pid, pid_started=started)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(ended, f)
    with open(os.path.join(connectivity.status_dir(str(tmp_path)), "worker-w-alive.json"), encoding="utf-8") as f:
        assert connectivity.writer_alive(json.load(f))
    assert [s["worker_id"] for s in connectivity.read_statuses(str(tmp_path))] == ["w-alive"]
    assert not os.path.exists(p)                                                  # removed, not just hidden
    assert waiting_checks(str(tmp_path)) == [7]                                   # only the live worker's check
    other = dict(ended, host="another-computer")                                  # can't be checked from here
    assert connectivity.writer_alive(other)


def test_launcher_waits_for_the_database_only_when_qc_was_used_before(tmp_path, monkeypatch):
    """A restart during an outage waits (bounded backoff, one line, then about one a minute); a first start with no
    database still stops with its plain setup message."""
    from qc6 import launcher
    assert not launcher.used_before(str(tmp_path))
    (tmp_path / "runs").mkdir()
    assert launcher.used_before(str(tmp_path))
    answers, lines, slept = iter([False, False, False, True]), [], []
    n = launcher.wait_for_database(lambda: next(answers), "127.0.0.1:5432", sleep=slept.append, out=lines.append,
                                   backoff=connectivity.Backoff(base=1, cap=4, rng=random.Random(1)))
    assert n == 4 and len(slept) == 3 and all(0.5 <= x <= 4 for x in slept)
    assert len(lines) == 2 and "waits for the database" in lines[0] and "after 4 attempts" in lines[1]
    assert not any("postgresql://" in x or "password" in x.lower() for x in lines)
    import socket
    assert not launcher._is_outage(socket.gaierror(-2, "Name or service not known"))
    assert launcher._is_outage(ConnectionRefusedError(111, "refused"))
    import asyncpg
    assert not launcher._is_outage(asyncpg.exceptions.InvalidPasswordError("bad password"))


def test_launcher_port_check_ignores_time_wait_but_not_a_listener():
    """Restarting QC right after stopping it (as after an outage) must not be refused because the port's closed
    connections are still in TIME_WAIT; a port something listens on is still reported as taken."""
    import socket
    from qc6 import launcher
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    assert not launcher.port_free(port)                       # a listener: taken
    cli = socket.create_connection(("127.0.0.1", port))
    conn, _ = srv.accept()
    conn.close()                                              # the server side closes first: its end waits in TIME_WAIT
    cli.close()
    srv.close()
    time.sleep(0.2)
    assert launcher.port_free(port)


# ================================================================== real outages through the relay
def test_db_outage_during_crawl_pauses_and_resumes_by_itself(site_srv, fast, proxied, migrated):
    """Scenario 1 and 7/8: the crawl goes on (it writes to its own working file), the first database write after the
    cut pauses the check, several reconnection attempts fail, and the check resumes and finishes by itself."""
    proxy = proxied()

    async def go():
        pool = await _pool(proxy.dsn(migrated))
        sid, rid, urls = await _new_check(pool, site_srv, "Crawl", n=8)
        task = asyncio.create_task(execute_run(pool, rid))
        await _wait(lambda: _pg_pages_done(pool, rid, 3))
        proxy.cut()
        st = await _wait(lambda: _paused(fast, rid), timeout=90)       # paused by itself, with a checkpoint
        # several failed attempts (each a refused connect: instant on Linux and macOS, about 2 s on Windows)
        await _wait(lambda: (_paused(fast, rid) or {}).get("attempts", 0) >= 3, timeout=60)
        attempts_while_down = _paused(fast, rid)["attempts"]
        proxy.restore()
        await asyncio.wait_for(task, 120)
        direct = await _direct(migrated)
        f = await _facts(direct, rid)
        prog = await direct.fetchval("SELECT progress->'connection' FROM runs WHERE id = $1", rid)
        await direct.close()
        await pool.close()
        return f, st, attempts_while_down, len(urls), prog
    f, st, attempts, n, prog = asyncio.run(go())
    _assert_recovered(f, n_pages=n)
    assert f["attempts"] == 1                                          # resumed in place: not a new attempt
    assert st["operation"]["id"] and st["connection"] == "postgresql"
    assert attempts >= 3
    assert prog["outages"] == 1 and prog["last"]["attempts"] >= 3
    assert connectivity.read_statuses(str(fast)) == []                 # nothing left showing "paused"


async def _pg_pages_done(pool, rid, n):
    try:
        p = await pool.fetchval("SELECT progress FROM runs WHERE id = $1", rid) or {}
    except Exception:
        return False
    return int(p.get("pages_done") or 0) >= n


def test_outage_during_audit_and_findings_matches_a_control_check(site_srv, fast, proxied, migrated, monkeypatch):
    """Scenarios 2, 4, 14 and D: the connection drops inside the findings transaction of the audit. The transaction
    is rolled back, the check resumes, and its pages, fixes and findings equal those of a check without an outage."""
    from qc6.workers import analysis
    proxy = proxied()
    real = analysis.insert_findings
    state = {"cut": 0}

    async def cutting_insert(conn, run_id, rows):
        if state["cut"] == 0 and state.get("armed") == run_id:
            state["cut"] = 1
            proxy.cut()                                                # mid-transaction: the next statement fails
        return await real(conn, run_id, rows)
    monkeypatch.setattr(analysis, "insert_findings", cutting_insert)

    async def go():
        pool = await _pool(proxy.dsn(migrated))
        _, control, urls = await _new_check(pool, site_srv, "Control", n=6)
        await execute_run(pool, control)
        _, rid, _ = await _new_check(pool, site_srv, "Audit", n=6)
        state["armed"] = rid
        task = asyncio.create_task(execute_run(pool, rid))
        await _wait(lambda: _paused(fast, rid), timeout=120)
        await asyncio.sleep(1.0)
        proxy.restore()
        await asyncio.wait_for(task, 120)
        direct = await _direct(migrated)
        fc, fo = await _facts(direct, control), await _facts(direct, rid)
        dup = await direct.fetchval("SELECT count(*) FROM (SELECT fix_id, page_url, subject FROM findings WHERE run_id = $1 "
                                    "GROUP BY 1, 2, 3 HAVING count(*) > 1) d", rid)
        rules = lambda r: direct.fetch("SELECT f.rule, count(*) AS n FROM findings x JOIN fixes f ON f.id = x.fix_id "  # noqa: E731
                                       "WHERE x.run_id = $1 GROUP BY 1 ORDER BY 1", r)
        rc, ro = [tuple(r) for r in await rules(control)], [tuple(r) for r in await rules(rid)]
        await direct.close()
        await pool.close()
        return fc, fo, dup, rc, ro
    fc, fo, dup, rc, ro = asyncio.run(go())
    assert state["cut"] == 1
    _assert_recovered(fo)
    assert fc["status"] == "completed" and "connection_lost" not in fc["events"]
    assert fo["pages"] == fc["pages"] and fo["findings"] == fc["findings"] and dup == 0
    assert ro == rc                                                     # the same problems, each counted once


def test_outage_while_reading_sitemaps_pauses_then_completes(site_srv, fast, proxied, migrated):
    """Scenario 3: the cut comes while the check discovers its pages from the sitemap (no address list given)."""
    proxy = proxied()

    async def go():
        pool = await _pool(proxy.dsn(migrated))
        _, rid, _ = await _new_check(pool, site_srv, "Sitemap", urls=False)
        proxy.cut()                                                   # before discovery finishes its first write
        task = asyncio.create_task(execute_run(pool, rid))
        await _wait(lambda: _paused(fast, rid), timeout=90)
        await asyncio.sleep(1.5)
        proxy.restore()
        await asyncio.wait_for(task, 180)
        direct = await _direct(migrated)
        f = await _facts(direct, rid)
        seeds = await direct.fetchval("SELECT (options->>'_seeds')::int FROM runs WHERE id = $1", rid)   # list: run folder
        await direct.close()
        await pool.close()
        return f, seeds
    f, seeds = asyncio.run(go())
    _assert_recovered(f)
    assert seeds and f["pages"] >= seeds


def test_connection_that_keeps_dropping_still_finishes_once(site_srv, fast, proxied, migrated):
    """Scenario 9: three separate outages during one check; it resumes after each, no rapid loop, data once."""
    proxy = proxied()

    async def go():
        pool = await _pool(proxy.dsn(migrated))
        # 2 requests a second, not 4: the check runs long enough that it can't finish between two cuts when the
        # machine is busy (at 4 it did once in a full-suite run: the second cut found the check already done)
        _, rid, urls = await _new_check(pool, site_srv, "Flap", n=10, rate=2)
        task = asyncio.create_task(execute_run(pool, rid))
        outages = 0
        for _ in range(3):
            await _wait(lambda: _pg_pages_done(pool, rid, 1), timeout=90)
            proxy.cut()
            try:
                await _wait(lambda: _paused(fast, rid) or task.done(), timeout=90)
            finally:
                proxy.restore()
            if task.done():
                break
            outages += 1
            # running again before the next cut: the worker clears its status file only once it has resumed (not
            # while it is still RESUMING, i.e. re-asserting its claim and writing the outage)
            await _wait(lambda: task.done() or not any((st.get("operation") or {}).get("id") == rid
                                                       for st in connectivity.read_statuses(str(fast))), timeout=60)
        await asyncio.wait_for(task, 180)
        direct = await _direct(migrated)
        f = await _facts(direct, rid)
        await direct.close()
        await pool.close()
        return f, outages, len(urls)
    f, outages, n = asyncio.run(go())
    assert outages >= 2
    _assert_recovered(f, n_pages=n, outages=outages)


def test_connection_lost_again_while_an_outage_is_recorded(site_srv, fast, proxied, migrated, monkeypatch):
    """Scenario 9, the narrow case: the connection drops again just while the first outage is being written to the
    check's timeline. That outage is written later, once, as a whole: every outage ends up with its lost, restored
    and resumed lines and is counted once."""
    proxy = proxied()
    calls = []
    record = connectivity.record_outage

    async def drops_while_recording(pool, run_id, o, resumed=True):
        calls.append(o.lost_at)
        if len(calls) == 1:
            proxy.cut()
        return await record(pool, run_id, o, resumed=resumed)
    monkeypatch.setattr(connectivity, "record_outage", drops_while_recording)

    async def go():
        pool = await _pool(proxy.dsn(migrated))
        _, rid, urls = await _new_check(pool, site_srv, "Rewrite", n=6)
        task = asyncio.create_task(execute_run(pool, rid))
        await _wait(lambda: _pg_pages_done(pool, rid, 1), timeout=90)
        proxy.cut()
        await _wait(lambda: _paused(fast, rid), timeout=90)
        proxy.restore()
        await _wait(lambda: calls and _paused(fast, rid), timeout=90)       # lost again while recording
        proxy.restore()
        await asyncio.wait_for(task, 180)
        direct = await _direct(migrated)
        f = await _facts(direct, rid)
        conn = await direct.fetchval("SELECT progress->'connection'->>'outages' FROM runs WHERE id = $1", rid)
        await direct.close()
        await pool.close()
        return f, conn, len(urls)
    f, outages_counted, n = asyncio.run(go())
    _assert_recovered(f, n_pages=n, outages=2)
    assert outages_counted == "2"


def test_outage_record_is_written_whole_once_or_not_at_all(fast, proxied, migrated):
    """An outage's timeline lines and its count are written together: a lost connection writes none of them (and says
    so, so the worker keeps it and writes it later), and writing it again never doubles it."""
    proxy = proxied()

    async def go():
        pool = await _pool(proxy.dsn(migrated))
        ws = await services.create_workspace(pool, "Record Co", "record@conn.test", "Record")
        sid = await services.create_site(pool, ws["workspace_id"], "Record", "http://record-site.test/", {})
        rid = await services.start_run(pool, sid, "coverage", {"urls": ["http://record-site.test/"]})
        o = connectivity.Outage(connectivity.POSTGRESQL, {"kind": "check", "id": rid}, time.time() - 5, "test outage",
                                {"pages_done": 1}, attempts=3, restored_at=time.time())
        proxy.cut()
        cut = await connectivity.record_outage(pool, rid, o)
        proxy.restore()
        direct = await _direct(migrated)

        async def written():
            kinds = [r["kind"] for r in await direct.fetch(
                "SELECT kind FROM run_events WHERE run_id = $1 AND kind IN ('connection_lost', 'connection_restored', "
                "'resumed') ORDER BY id", rid)]
            return kinds, await direct.fetchval("SELECT progress->'connection'->>'outages' FROM runs WHERE id = $1", rid)
        after_cut = await written()
        first = await connectivity.record_outage(pool, rid, o)
        again = await connectivity.record_outage(pool, rid, o)
        after = await written()
        await pool.execute("UPDATE runs SET status = 'cancelled' WHERE id = $1", rid)
        await direct.close()
        await pool.close()
        return cut, after_cut, first, again, after
    cut, after_cut, first, again, after = asyncio.run(go())
    assert cut is False and after_cut == ([], None)
    assert first is True and again is True
    assert after == (["connection_lost", "connection_restored", "resumed"], "1")


def test_several_checks_paused_by_one_outage_each_resume_exactly_once(site_srv, site_srv_b, fast, proxied, migrated):
    """Scenario 12 and E: two checks of two sites share one database; one outage pauses both; both resume once."""
    proxy = proxied()

    async def go():
        pool = await _pool(proxy.dsn(migrated))
        _, r1, u1 = await _new_check(pool, site_srv, "Multi A", n=6)
        ws = await services.create_workspace(pool, "Multi B Co", "b@conn.test", "B")
        s2 = await services.create_site(pool, ws["workspace_id"], "Multi B", site_srv_b.base,
                                        {"rate_rps": 6, "visitors": 1})
        u2 = site_srv_b.urls(per_template=6)
        r2 = await services.start_run(pool, s2, "coverage", {"urls": u2, "images": False})
        assert await pool.fetchval(CLAIM_SQL, "w-conn-2") == r2
        t1, t2 = asyncio.create_task(execute_run(pool, r1)), asyncio.create_task(execute_run(pool, r2))
        await _wait(lambda: _pg_pages_done(pool, r1, 2))
        proxy.cut()
        await _wait(lambda: _paused(fast), timeout=90)
        await asyncio.sleep(2)
        proxy.restore()
        await asyncio.wait_for(asyncio.gather(t1, t2), 180)
        direct = await _direct(migrated)
        f1, f2 = await _facts(direct, r1), await _facts(direct, r2)
        await direct.close()
        await pool.close()
        return f1, f2, len(u1), len(u2)
    f1, f2, n1, n2 = asyncio.run(go())
    for f, n in ((f1, n1), (f2, n2)):
        assert f["status"] == "completed" and f["pages"] == f["distinct_pages"] == n
        assert f["events"].count("resumed") == f["events"].count("connection_lost") <= 1
        assert "failed" not in f["events"]
    assert f1["events"].count("connection_lost") + f2["events"].count("connection_lost") >= 1


def test_one_worker_resumes_while_another_is_still_recovering(site_srv, site_srv_b, fast, proxied, migrated):
    """Scenario 13: two workers on separate connections; A's connection comes back first and finishes while B stays
    paused; then B's comes back and B finishes. Neither touches the other's check."""
    pa, pb = proxied(), proxied()

    async def go():
        pool_a, pool_b = await _pool(pa.dsn(migrated)), await _pool(pb.dsn(migrated))
        _, ra, _ = await _new_check(pool_a, site_srv, "Worker A", n=5)
        ws = await services.create_workspace(pool_b, "Worker B Co", "wb@conn.test", "WB")
        # B has more pages at a gentler rate, so it is still crawling when the connections drop, also on a slow machine
        sb = await services.create_site(pool_b, ws["workspace_id"], "Worker B", site_srv_b.base,
                                        {"rate_rps": 2, "visitors": 1})
        rb = await services.start_run(pool_b, sb, "coverage", {"urls": site_srv_b.urls(per_template=8),
                                                               "images": False})
        assert await pool_b.fetchval(CLAIM_SQL, "w-conn-b") == rb
        ta, tb = asyncio.create_task(execute_run(pool_a, ra)), asyncio.create_task(execute_run(pool_b, rb))
        await _wait(lambda: _pg_pages_done(pool_a, ra, 1))
        await _wait(lambda: _pg_pages_done(pool_b, rb, 1))
        assert not ta.done() and not tb.done()                         # both still at work when the connections drop
        pa.cut()
        pb.cut()
        await _wait(lambda: _paused(fast, ra), timeout=90)
        await _wait(lambda: _paused(fast, rb), timeout=90)
        pa.restore()
        await asyncio.wait_for(ta, 120)
        b_still_paused = not tb.done()
        pb.restore()
        await asyncio.wait_for(tb, 120)
        direct = await _direct(migrated)
        fa, fb = await _facts(direct, ra), await _facts(direct, rb)
        await direct.close()
        await pool_a.close()
        await pool_b.close()
        return fa, fb, b_still_paused
    fa, fb, b_still_paused = asyncio.run(go())
    assert b_still_paused
    _assert_recovered(fa)
    _assert_recovered(fb)


def test_worker_restart_while_paused_resumes_from_the_checkpoint(site_srv, fast, proxied, migrated):
    """Scenario 11 and C: the worker dies while the check is paused for a lost connection; the database comes back;
    the stale-check recovery hands it to a new worker, which finishes it from its checkpoint with every page once."""
    proxy = proxied()

    async def go():
        pool = await _pool(proxy.dsn(migrated))
        _, rid, urls = await _new_check(pool, site_srv, "Restart", n=8)
        task = asyncio.create_task(execute_run(pool, rid))
        await _wait(lambda: _pg_pages_done(pool, rid, 2))
        proxy.cut()
        st = await _wait(lambda: _paused(fast, rid), timeout=90)
        task.cancel()                                                 # the worker process dies while paused
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass
        await pool.close()
        proxy.restore()
        direct = await _direct(migrated)
        assert await direct.fetchval("SELECT status FROM runs WHERE id = $1", rid) == "running"   # never "failed"
        await direct.execute("UPDATE runs SET heartbeat_at = now() - interval '5 minutes' WHERE id = $1", rid)
        # while the dead worker's status file still looks fresh, nobody takes the check (it may only be waiting) ...
        assert rid in waiting_checks(fast) and await recover_stale(direct) == []
        assert await direct.fetchval("SELECT attempts FROM runs WHERE id = $1", rid) == 1
        # ... once it has gone quiet past the freshness limit, the worker is judged gone and the check is taken over
        old = time.time() - connectivity.STATUS_FRESH_S - 5
        for n in os.listdir(connectivity.status_dir(fast)):
            os.utime(os.path.join(connectivity.status_dir(fast), n), (old, old))
        assert waiting_checks(fast) == []
        assert await recover_stale(direct) == [{"id": rid, "status": "queued"}]
        assert await direct.fetchval(CLAIM_SQL, "w-new") == rid
        await execute_run(direct, rid)
        f = await _facts(direct, rid)
        await direct.close()
        return f, st, len(urls)
    f, st, n = asyncio.run(go())
    assert f["status"] == "completed" and f["pages"] == f["distinct_pages"] == n
    assert st["checkpoint"].get("pages_done", 0) >= 1                # the checkpoint shown while paused
    assert "failed" not in f["events"]


def test_a_long_outage_does_not_cost_a_paused_check_an_attempt(site_srv, fast, proxied, migrated):
    """Found in the real-app scenario B: after an outage longer than the stale window, a screen asking for the job list
    took the paused check from its (alive, reconnecting) worker as 'worker lost' and spent one of its MAX_ATTEMPTS.
    A check whose worker reports it is waiting for the database is never taken; the web app also waits one stale
    window after it saw the outage. The worker then resumes it itself: attempts stay 1, no 'worker_lost' event."""
    from qc6.api import app as webapp
    proxy = proxied()

    async def go():
        pool = await _pool(proxy.dsn(migrated))
        _, rid, urls = await _new_check(pool, site_srv, "Long outage", n=6)
        task = asyncio.create_task(execute_run(pool, rid))
        await _wait(lambda: _pg_pages_done(pool, rid, 2))
        proxy.cut()
        await _wait(lambda: _paused(fast, rid), timeout=90)
        direct = await _direct(migrated)
        # as if the outage had lasted longer than STALE_S: every heartbeat is old
        await direct.execute("UPDATE runs SET heartbeat_at = now() - interval '10 minutes' WHERE id = $1", rid)
        await direct.execute("UPDATE workers SET last_seen = now() - interval '10 minutes'")
        assert rid in waiting_checks(fast)
        assert await recover_stale(direct) == []                      # the job list, a pause button, the worker page
        webapp._DB_SEEN["trouble_at"] = time.time()                   # the web app itself saw the outage just now
        await webapp._recover_stale_when_settled(direct)
        assert await direct.fetchval("SELECT status FROM runs WHERE id = $1", rid) == "running"
        proxy.restore()
        await asyncio.wait_for(task, 120)
        f = await _facts(direct, rid)
        attempts = await direct.fetchval("SELECT attempts FROM runs WHERE id = $1", rid)
        await direct.close()
        await pool.close()
        return f, attempts, len(urls)
    try:
        f, attempts, n = asyncio.run(go())
    finally:
        from qc6.api import app as webapp
        webapp._DB_SEEN["trouble_at"] = 0.0
    _assert_recovered(f, n)
    assert attempts == 1 and "worker_lost" not in f["events"]


def test_report_build_interrupted_by_an_outage_is_rebuilt_not_failed(site_srv, fast, proxied, migrated, monkeypatch):
    """Scenarios 5 and 15: the connection drops while a report file is being written. The half-written file is
    removed, the job is not marked failed, it is queued again when the database is back and built complete."""
    from qc6 import report_centre, report_package
    proxy = proxied()
    real = report_centre.BUILDERS["one_sheet"]
    state = {"cut": 0}

    async def cutting_builder(pool, site, run_id, part):
        await real(pool, site, run_id, part)                         # the file is written under its temporary name ...
        if state["cut"] == 0 and state.get("armed"):
            state["cut"] = 1
            assert os.path.exists(part)
            proxy.cut()                                               # ... and the database goes away before it is final
            await pool.fetchval("SELECT 1")
    monkeypatch.setitem(report_centre.BUILDERS, "one_sheet", cutting_builder)

    async def go():
        pool = await _pool(proxy.dsn(migrated))
        _, rid, _ = await _new_check(pool, site_srv, "Report", n=4)
        await execute_run(pool, rid)
        await report_package.process_queue(pool, "w-rep")             # the package a finished check queues by itself
        site = dict(await pool.fetchrow("SELECT s.* FROM sites s JOIN runs r ON r.site_id = s.id WHERE r.id = $1", rid))
        job = await report_centre.enqueue(pool, rid, site, "one_sheet", None)
        state["armed"] = True
        t = asyncio.create_task(report_package.process_one(pool, "w-rep"))
        await _wait(lambda: _paused(fast, job), timeout=60)
        parts = [f for r, _, fs in os.walk(fast) for f in fs if f.endswith(".part")]
        await asyncio.sleep(1)
        proxy.restore()
        await asyncio.wait_for(t, 60)
        mid = await pool.fetchval("SELECT status FROM reports WHERE id = $1", job)
        await report_package.process_one(pool, "w-rep")              # the requeued job is built again, completely
        r = await pool.fetchrow("SELECT status, path, error FROM reports WHERE id = $1", job)
        ev = [x["kind"] for x in await pool.fetch("SELECT kind FROM run_events WHERE run_id = $1", rid)]
        await pool.close()
        return parts, mid, r, ev
    parts, mid, r, ev = asyncio.run(go())
    assert state["cut"] == 1
    assert parts == []                                                # no half-written file left while paused
    assert mid == "queued"                                            # requeued, never "failed"
    assert r["status"] == "ready" and r["error"] is None and os.path.getsize(r["path"]) > 0
    import openpyxl
    assert openpyxl.load_workbook(r["path"]).sheetnames                  # the rebuilt file opens
    assert "connection_lost" in ev


def test_target_site_failures_never_pause_a_check(site_srv, fast, migrated):
    """Ordinary website failures (404, refused connection, timeouts of the site) are page results: no pause, no
    connection events, no status file."""
    async def go():
        pool = await _direct(migrated)
        ws = await services.create_workspace(pool, "Target Co", "t@conn.test", "T")
        sid = await services.create_site(pool, ws["workspace_id"], "Target", site_srv.base, {"rate_rps": 6, "visitors": 1})
        await pool.execute("UPDATE runs SET status = 'cancelled' WHERE status IN ('queued', 'running', 'pausing')")
        urls = site_srv.urls(per_template=3) + [site_srv.base + "/no-such-page-404", site_srv.base + "/missing/again"]
        rid = await services.start_run(pool, sid, "coverage", {"urls": urls, "images": False})
        assert await pool.fetchval(CLAIM_SQL, "w-t") == rid
        await execute_run(pool, rid)
        f = await _facts(pool, rid)
        await pool.close()
        return f
    f = asyncio.run(go())
    assert f["status"] == "completed" and "connection_lost" not in f["events"]
    assert connectivity.read_statuses(str(fast)) == []


def test_worker_starts_while_the_database_is_down_and_waits(fast, proxied, migrated, monkeypatch):
    """Scenario 6 and 10: a worker started during an outage waits with backoff (status file RECONNECTING) instead of
    crashing, and gets its pool as soon as the database answers."""
    from qc6.settings import settings
    proxy = proxied()
    proxy.cut()
    monkeypatch.setattr(settings, "database_url", proxy.dsn(migrated))
    from qc6.db import pool as pool_mod

    async def go():
        t = asyncio.create_task(runner._pool_when_reachable())
        st = await _wait(lambda: _paused(fast), timeout=30)
        assert not t.done()
        await asyncio.sleep(1.5)
        proxy.restore()
        pool = await asyncio.wait_for(t, 30)
        ok = await pool.fetchval("SELECT 1")
        await pool_mod.close_pool()
        return st, ok
    st, ok = asyncio.run(go())
    assert st["state"] == "RECONNECTING" and st["attempts"] >= 1 and ok == 1
    assert connectivity.read_statuses(str(fast)) == []


def test_web_app_says_database_unavailable_and_shows_paused_checks(fast, proxied, migrated, monkeypatch):
    """The web app during an outage: API calls get 503 DATABASE_UNAVAILABLE (not 500); /api/v2/system/connection
    answers without the database and lists the paused check from the worker's status file; after the outage both are
    back to normal. Also run across a restart of the web app (a new TestClient) while the database is down.
    The clients re-raise any exception that escapes the app: an outage must be answered, never escape (found in the
    real-app scenario E, where the escaped exception made the server close the connection after its 503)."""
    from fastapi.testclient import TestClient
    from qc6.settings import settings
    proxy = proxied()
    monkeypatch.setattr(settings, "database_url", proxy.dsn(migrated))
    connectivity.write_status(str(fast), "w-elsewhere", {"state": "PAUSED_CONNECTION_LOST", "connection": "postgresql",
                                                         "operation": {"kind": "check", "id": 77, "name": "Check 77"},
                                                         "reason": "test", "attempts": 4, "checkpoint": {"pages_done": 12}})
    from qc6.api import app as app_mod
    monkeypatch.setitem(app_mod._DB_SEEN, "probe_at", 0.0)
    with TestClient(app_mod.app) as c:
        assert c.get("/api/v2/system/connection").json()["database"] == "ok"
        proxy.cut()
        app_mod._DB_SEEN["probe_at"] = 0.0
        r = c.get("/api/v2/sites")
        assert r.status_code == 503 and r.json()["code"] == "DATABASE_UNAVAILABLE" and r.headers["retry-after"] == "5"
        for path in ("/api/v2/runs/1", "/api/v2/lists", "/api/v2/worker"):
            r = c.get(path)
            assert r.status_code == 503 and r.json()["code"] == "DATABASE_UNAVAILABLE", (path, r.status_code)
        s = c.get("/api/v2/system/connection").json()
        assert s["database"] == "unavailable" and s["details_shown"]
        assert s["operations"][0]["operation"]["id"] == 77 and s["operations"][0]["checkpoint"] == {"pages_done": 12}
        assert "postgresql://" not in json.dumps(s)
    with TestClient(app_mod.app) as c:                                  # the web app restarted during the outage
        app_mod._DB_SEEN["probe_at"] = 0.0
        assert c.get("/api/v2/system/connection").json()["database"] == "unavailable"
        proxy.restore()
        connectivity.clear_status(str(fast), "w-elsewhere")
        app_mod._DB_SEEN["probe_at"] = 0.0
        ok = None
        for _ in range(50):
            ok = c.get("/api/v2/system/connection").json()
            if ok["database"] == "ok":
                break
            app_mod._DB_SEEN["probe_at"] = 0.0
            time.sleep(0.1)
        assert ok["database"] == "ok" and ok["operations"] == []
        assert c.get("/api/v2/sites").status_code == 200


def test_live_stream_ends_when_its_database_connection_is_lost(fast, proxied, migrated, monkeypatch):
    """The Live screen's event stream LISTENs on a database connection. Found in the real-app scenario A: after an
    outage that connection was dead, yet the stream stayed open sending only keep-alives, so the screen kept showing
    'Running' after the check had finished. Now the stream ends; the screen opens a new one when the database is back."""
    import threading
    from fastapi.testclient import TestClient
    from qc6.settings import settings
    proxy = proxied()
    monkeypatch.setattr(settings, "database_url", proxy.dsn(migrated))
    from qc6.api import app as app_mod
    with TestClient(app_mod.app) as c:
        name = f"Stream {random.randint(1, 10**9)}"
        r = c.post("/api/v2/sites", json={"name": name, "base_url": "http://stream-site.test/"})
        assert r.status_code in (200, 201), r.text
        sid = r.json().get("id") or r.json()["site"]["id"]
        r = c.post(f"/api/v2/sites/{sid}/runs", json={"kind": "full"})
        assert r.status_code in (200, 201), r.text
        rid = r.json()["run_id"]
        got = {}

        def listen():
            try:
                resp = c.get(f"/api/v2/stream?run={rid}")         # returns only once the stream has ended
                got.update(status=resp.status_code, body=resp.text[:200])
            except Exception as e:                               # noqa: BLE001 - reported by the assertion below
                got.update(status=None, body=repr(e)[:300])
        t = threading.Thread(target=listen, daemon=True)
        t.start()
        time.sleep(1.5)                                          # subscribed; nothing happens to the check
        assert t.is_alive()                                      # a healthy stream stays open
        proxy.cut()
        t.join(30)
        assert not t.is_alive(), "the stream stayed open on a dead database connection"
        assert got["status"] == 200 and got["body"].startswith("retry: 3000"), got
        proxy.restore()
        app_mod._DB_SEEN["probe_at"] = 0.0
    direct = asyncio.run(_close_run(migrated, rid))
    assert direct == "cancelled"


async def _close_run(migrated, rid):
    pool = await _direct(migrated)
    try:
        await pool.execute("UPDATE runs SET status = 'cancelled', finished_at = now() WHERE id = $1", rid)
        return await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid)
    finally:
        await pool.close()
