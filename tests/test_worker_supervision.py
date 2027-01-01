"""Phase 4.2: the launcher keeps the worker running (qc6.launcher.WorkerSupervisor).

Unit tests use small stand-in commands instead of the real worker, so they need no database; the last test starts the
real launcher (web app + worker) against the test database, kills the worker and checks that a new one takes over."""
from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time

import pytest

from qc6 import launcher

PY = sys.executable
SLEEPER = [PY, "-c", "import time\nwhile True: time.sleep(0.1)"]
CRASHER = [PY, "-c", "import sys; sys.exit(3)"]
CLEAN = [PY, "-c", "import sys; sys.exit(0)"]
# exits 0 on SIGTERM, like the real worker's drain
DRAINER = [PY, "-c", "import signal, sys, time\nsignal.signal(signal.SIGTERM, lambda *a: sys.exit(0))\n"
                     "while True: time.sleep(0.05)"]


def _sup(cmd, lines, **kw):
    kw.setdefault("poll_s", 0.05)
    kw.setdefault("backoff", (0.1,))
    return launcher.WorkerSupervisor(cmd=cmd, cwd=os.getcwd(), env=os.environ.copy(), out=lines.append, **kw)


def _until(cond, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_killed_worker_is_started_again():
    lines = []
    sup = _sup(SLEEPER, lines)
    sup.start()
    try:
        first = sup.proc
        first.kill()                                        # what a crash, an OOM kill or kill -9 looks like
        assert _until(lambda: sup.restarts == 1 and sup.proc is not first and sup.proc.poll() is None)
        assert any("stopped unexpectedly" in x for x in lines)
        assert any("running again" in x for x in lines)
        second = sup.proc
        second.kill()                                       # and again: each crash is handled
        assert _until(lambda: sup.restarts == 2 and sup.proc is not second and sup.proc.poll() is None)
    finally:
        sup.stop(timeout=5)
    assert sup.proc.poll() is not None                     # stop leaves nothing running


def test_worker_that_keeps_crashing_is_left_stopped_with_a_message():
    lines = []
    sup = _sup(CRASHER, lines)
    sup.start()
    try:
        assert _until(lambda: sup.gave_up)
        assert sup.restarts == launcher.WorkerSupervisor.MAX_CRASHES - 1
        assert "stopped restarting it" in lines[-1] and "exit code 3" in lines[-1]
        n = sup.restarts
        time.sleep(0.5)
        assert sup.restarts == n                           # no more attempts after giving up
    finally:
        sup.stop(timeout=5)


def test_clean_exit_is_not_a_crash():
    """Ctrl+C reaches the worker directly on macOS and Linux; its drain ends with exit 0. That must not restart it."""
    lines = []
    sup = _sup(CLEAN, lines)
    sup.start()
    try:
        assert _until(lambda: any("The worker stopped." in x for x in lines))
        time.sleep(0.3)
        assert sup.restarts == 0 and not sup.gave_up
    finally:
        sup.stop(timeout=5)


def test_backoff_grows_and_caps():
    lines = []
    sup = _sup(CRASHER, lines, backoff=(0.05, 0.1, 0.2))
    sup.start()
    try:
        assert _until(lambda: sup.gave_up)
    finally:
        sup.stop(timeout=5)
    waits = [x.split("again in ")[1].split(" s")[0] for x in lines if "again in " in x]
    assert waits == ["0.05", "0.1", "0.2", "0.2"]


def test_stop_during_backoff_starts_nothing_new():
    lines = []
    sup = _sup(SLEEPER, lines, backoff=(5.0,))
    sup.start()
    first = sup.proc
    first.kill()
    assert _until(lambda: any("again in 5 s" in x for x in lines))
    t = time.monotonic()
    sup.stop(timeout=5)
    assert time.monotonic() - t < 3                        # doesn't sit out the wait
    assert sup.proc is first and sup.restarts == 0


@pytest.mark.skipif(os.name == "nt", reason="SIGTERM semantics; Windows uses CTRL_BREAK, covered by the same stop()")
def test_stop_hands_over_with_sigterm_then_exits():
    lines = []
    sup = _sup(DRAINER, lines)
    sup.start()
    time.sleep(0.3)
    p = sup.proc
    sup.stop(timeout=5)
    assert p.returncode == 0                               # drained on SIGTERM, not killed
    assert sup.restarts == 0 and not any("unexpectedly" in x for x in lines)


@pytest.mark.skipif(os.name == "nt", reason="uses SIGTERM/SIGKILL")
def test_stop_kills_a_worker_that_ignores_sigterm():
    lines = []
    stubborn = [PY, "-c", "import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\nwhile True: time.sleep(0.05)"]
    sup = _sup(stubborn, lines)
    sup.start()
    time.sleep(0.3)
    p = sup.proc
    sup.stop(timeout=0.5)
    assert p.returncode == -signal.SIGKILL


# ---------------------------------------------------------------- the real launcher, web app and worker
def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _children(pid: int):
    import psutil
    return psutil.Process(pid).children(recursive=True)


def _runner_pids(pid: int):
    import psutil
    out = []
    for c in _children(pid):
        try:
            if c.status() != psutil.STATUS_ZOMBIE and "qc6.workers.runner" in " ".join(c.cmdline()):
                out.append(c.pid)
        except psutil.Error:                               # exited between listing and reading it
            pass
    return out


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
def test_launcher_restarts_a_killed_worker_and_stops_cleanly(tmp_path):
    url = os.environ.get("QC6_TEST_DATABASE_URL")
    if not url:
        pytest.skip("QC6_TEST_DATABASE_URL not set")
    from urllib.parse import urlsplit, urlunsplit
    u = urlsplit(url)                                      # a database of its own (the launcher creates it): its real
    url = urlunsplit(u._replace(path=u.path.rstrip("/") + "_launcher"))   # worker must not pick up other tests' runs
    port = _free_port()
    env = {**os.environ, "QC6_DATABASE_URL": url, "QC6_DATA_DIR": str(tmp_path / "data"), "PORT": str(port),
           "QC6_NO_BROWSER": "1", "PYTHONUNBUFFERED": "1"}
    env.pop("QC6_PORT", None)
    log = open(tmp_path / "launcher.log", "w+")
    root = os.path.dirname(os.path.dirname(os.path.abspath(launcher.__file__)))
    p = subprocess.Popen([PY, "-m", "qc6.launcher"], cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        assert _until(lambda: len(_runner_pids(p.pid)) == 1, 60), open(tmp_path / "launcher.log").read()
        first = _runner_pids(p.pid)[0]
        os.kill(first, signal.SIGKILL)
        assert _until(lambda: [x for x in _runner_pids(p.pid) if x != first], 15), open(tmp_path / "launcher.log").read()
        assert _until(lambda: "ready" in open(tmp_path / "launcher.log").read().split("running again")[-1], 30)
        out = open(tmp_path / "launcher.log").read()
        assert "stopped unexpectedly (exit code -9)" in out and "The worker is running again." in out
        p.send_signal(signal.SIGINT)                       # what Ctrl+C sends to the launcher
        p.wait(timeout=45)
        kids = []
    finally:
        if p.poll() is None:
            kids = _children(p.pid)
            p.kill()
            for k in kids:
                k.kill()
    import psutil
    assert not [pid for pid in [first] if psutil.pid_exists(pid) and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE]
    out = open(tmp_path / "launcher.log").read()
    assert out.count("stopped unexpectedly") == 1          # the Ctrl+C stop is not counted as a crash


def test_windows_worker_gets_its_own_process_group(monkeypatch):
    """stop() sends Ctrl+Break on Windows; outside its own process group that reaches the whole console (the CI
    shell dropped into its debugger). The supervisor adds the flag itself, keeping any flags it was given."""
    monkeypatch.setattr(launcher, "_win", lambda: True)
    flag = getattr(launcher.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
    assert launcher.WorkerSupervisor(cmd=SLEEPER).popen_kw["creationflags"] == flag
    assert launcher.WorkerSupervisor(cmd=SLEEPER, popen_kw={"creationflags": 0x8}).popen_kw["creationflags"] == flag | 0x8
    monkeypatch.setattr(launcher, "_win", lambda: False)
    assert "creationflags" not in launcher.WorkerSupervisor(cmd=SLEEPER).popen_kw


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals; Windows stops the worker with CTRL_BREAK")
def test_launcher_stopped_with_sigterm_stops_its_worker_too(tmp_path):
    """E2E D-06: `kill`, a service manager or `docker stop` sends SIGTERM to the launcher. uvicorn shuts down and then
    raises the signal again, which with the default SIGTERM action ended the launcher before it stopped its worker: the
    worker went on running (and claiming checks) without the app. The worker must get its own SIGTERM and stop."""
    url = os.environ.get("QC6_TEST_DATABASE_URL")
    if not url:
        pytest.skip("QC6_TEST_DATABASE_URL not set")
    from urllib.parse import urlsplit, urlunsplit
    u = urlsplit(url)
    url = urlunsplit(u._replace(path=u.path.rstrip("/") + "_launcher_term"))
    port = _free_port()
    env = {**os.environ, "QC6_DATABASE_URL": url, "QC6_DATA_DIR": str(tmp_path / "data"), "PORT": str(port),
           "QC6_NO_BROWSER": "1", "PYTHONUNBUFFERED": "1"}
    env.pop("QC6_PORT", None)
    log = open(tmp_path / "launcher.log", "w+")
    root = os.path.dirname(os.path.dirname(os.path.abspath(launcher.__file__)))
    p = subprocess.Popen([PY, "-m", "qc6.launcher"], cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
    worker = None
    try:
        assert _until(lambda: len(_runner_pids(p.pid)) == 1, 60), open(tmp_path / "launcher.log").read()
        worker = _runner_pids(p.pid)[0]
        assert _until(lambda: "ready" in open(tmp_path / "launcher.log").read(), 30)
        # QC is fully up: the web app too, not only the worker (its start-up waits up to 15 s for the database)
        assert _until(lambda: "Application startup complete" in open(tmp_path / "launcher.log").read(), 60), \
            open(tmp_path / "launcher.log").read()
        p.send_signal(signal.SIGTERM)                      # what kill, a service manager or docker stop sends
        try:
            p.wait(timeout=45)
        except subprocess.TimeoutExpired:                  # say what it was doing, not only that it took too long
            import psutil
            state = {w: (psutil.Process(w).status() if psutil.pid_exists(w) else "gone") for w in [worker]}
            pytest.fail(f"the launcher did not stop within 45 s of SIGTERM; worker {state}; launcher log:\n"
                        + open(tmp_path / "launcher.log").read()[-4000:])
    finally:
        if p.poll() is None:
            kids = _children(p.pid)
            p.kill()
            for k in kids:
                k.kill()
    import psutil
    alive = worker is not None and psutil.pid_exists(worker) and psutil.Process(worker).status() != psutil.STATUS_ZOMBIE
    if alive:
        psutil.Process(worker).kill()                      # don't leave it running after the test
    assert not alive, "the launcher stopped but its worker is still running"
    assert "stopped" in open(tmp_path / "launcher.log").read().split("Shutting down")[-1]   # the worker said so
