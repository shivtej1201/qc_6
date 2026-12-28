"""Start QC on this machine: the same steps on Windows, macOS and Linux (`python -m qc6.launcher`).

start.bat (Windows) and start.sh / start.command (macOS, Linux) only find Python, make the virtual environment and
install packages; everything after that is here, so the two can't drift apart:

  1. the database: QC6_DATABASE_URL if set, else the local PostgreSQL (your login without a password, "postgres"
     without one, then "postgres" with a password typed here, not saved)
  2. the data folder (QC6_DATA_DIR, default ./var) and the encryption key (QC6_SECRET_KEY, else one made once and kept
     in <data>/secret.key) that seals the SMTP password and staging logins
  3. the database tables (migrations)
  4. the worker (checks queue here; started again if it dies) and the web app on http://127.0.0.1:<PORT> (default 8003), opened in the browser
  5. Ctrl+C (or closing the window) stops both; the worker hands a running check back to the queue first
"""
from __future__ import annotations

import asyncio
import getpass
import os
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def say(msg: str = "") -> None:
    print(msg, flush=True)


def fail(msg: str) -> None:
    print("\n" + msg, file=sys.stderr, flush=True)
    sys.exit(1)


def _mac() -> bool:
    return sys.platform == "darwin"


def _win() -> bool:
    return os.name == "nt"


def _data_folder() -> str:
    return os.path.abspath(os.environ.get("QC6_DATA_DIR") or os.path.join(HERE, "var"))


def used_before(data_dir: str = None) -> bool:
    """Has QC run with this data folder before? Then a database that doesn't answer at start is an outage to wait out
    (QC was restarted while the database was away), not a first-time setup problem to explain and stop on."""
    d = data_dir or _data_folder()
    return any(os.path.exists(os.path.join(d, x)) for x in ("runs", "status", "secret.key"))


def wait_for_database(attempt, describe: str, sleep=time.sleep, out=say, backoff=None) -> int:
    """Call attempt() until it returns True, with bounded exponential backoff and jitter (qc6.connectivity). Says what
    it waits for once, then about once a minute. Ctrl+C stops QC as usual. Returns the number of attempts."""
    from qc6 import connectivity
    b = backoff or connectivity.Backoff()
    n, last_said = 0, 0.0
    while True:
        n += 1
        if attempt():
            if n > 1:
                out(f"The database answers again after {n} attempts. Starting QC.")
            return n
        now = time.monotonic()
        if n == 1 or now - last_said >= 60:
            out(f"The database isn't answering ({describe}). QC was used with this data folder before, so it waits for "
                "the database and starts by itself when it is back; checks that were paused carry on. Ctrl+C to stop.")
            last_said = now
        sleep(b.delay(n))


def _is_outage(e: BaseException) -> bool:
    import socket as _s
    from qc6 import connectivity
    if isinstance(e, _s.gaierror):
        return False                                         # a wrong host name is a setting to fix, not an outage
    return connectivity.is_db_connection_error(e) or connectivity.maybe_db_connection_error(e)


def find_database() -> None:
    if os.environ.get("QC6_DATABASE_URL"):
        return
    from qc6.db import find_server
    import contextlib
    import io

    def attempt() -> tuple:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = asyncio.run(find_server.main())
        return rc, buf.getvalue().strip()
    rc, url = attempt()
    if rc == 3 and not os.environ.get("QC6_DB_PASSWORD"):
        say("")
        say('PostgreSQL is running but wants a password. Enter the password of the "postgres" user')
        say("(the one you chose when you installed PostgreSQL). It is used for this run only, not saved.")
        os.environ["QC6_DB_PASSWORD"] = getpass.getpass("PostgreSQL password: ")
        rc, url = attempt()
    if rc == 2 and used_before():                            # the local PostgreSQL is away: wait for it
        box = {}

        def again() -> bool:
            box["rc"], box["url"] = attempt()
            return box["rc"] != 2
        wait_for_database(again, "the local PostgreSQL")
        rc, url = box["rc"], box["url"]
    if rc == 0:
        os.environ["QC6_DATABASE_URL"] = url
        return
    if rc == 2:
        if _win():
            fail("PostgreSQL isn't running on this PC. Install PostgreSQL 16 from https://www.postgresql.org/download/windows/ "
                 "(it starts by itself as a Windows service), or start the \"postgresql-x64-16\" service in Services. "
                 "Then run start.bat again.")
        if _mac():
            fail("PostgreSQL isn't running on this Mac. Either:\n  brew install postgresql@16 && brew services start postgresql@16\n"
                 "or install Postgres.app (https://postgresapp.com), open it and press Initialize. Then run ./start.sh again.")
        fail("PostgreSQL isn't running. Install and start it (e.g. sudo apt install postgresql && sudo systemctl start postgresql),\n"
             "or set QC6_DATABASE_URL to your server. Then run ./start.sh again.")
    fail("PostgreSQL didn't accept that password. Start QC again, or set QC6_DATABASE_URL (and QC6_DB_PASSWORD) yourself,\n"
         "e.g. postgresql://postgres@127.0.0.1:5432/qc6")


def data_dir_and_key() -> None:
    d = _data_folder()
    os.makedirs(d, exist_ok=True)
    os.environ["QC6_DATA_DIR"] = d
    if os.environ.get("QC6_SECRET_KEY"):
        return
    path = os.path.join(d, "secret.key")
    if not os.path.exists(path):
        key = secrets.token_urlsafe(48)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(key)
        say(f"Made an encryption key for saved passwords: {path} (keep it with the data folder; back it up with it).")
    with open(path, encoding="ascii") as f:
        os.environ["QC6_SECRET_KEY"] = f.read().strip()


def port_free(port: int) -> bool:
    """Is nothing listening on the port? Closed connections still waiting out TIME_WAIT (QC was stopped a moment ago)
    don't count: the web server binds with SO_REUSEADDR, so this check does too (not on Windows, where that option
    would let two servers share a port; there TIME_WAIT doesn't block binding)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if not _win():
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def migrate() -> None:
    from qc6.db.migrate import _explain, migrate as run
    dsn = os.environ.get("QC6_DATABASE_URL", "")
    try:
        applied = asyncio.run(run())
    except Exception as e:                                   # noqa: BLE001 - one plain sentence on first start
        if not (_is_outage(e) and used_before()):
            fail(_explain(e, dsn))
        from urllib.parse import urlsplit
        u = urlsplit(dsn)
        box = {}

        def again() -> bool:
            try:
                box["applied"] = asyncio.run(run())
                return True
            except Exception as e2:                          # noqa: BLE001
                if not _is_outage(e2):
                    fail(_explain(e2, dsn))
                return False
        wait_for_database(again, f"{u.hostname}:{u.port or 5432}")   # host and port only, never the password
        applied = box["applied"]
    if applied:
        say("Database updated: " + ", ".join(applied))


class WorkerSupervisor:
    """Keeps the worker process running beside the web app (Phase 4.2).

    A worker that dies on its own (crash, killed, out of memory) is started again after a short wait (1, 2, 5, 10, then
    30 s), with a line in this window each time. A new worker hands the lost check back to the queue by itself
    (runner.recover_stale) and carries on. A worker that ends cleanly (exit 0) was asked to stop - Ctrl+C reaches it
    directly on macOS and Linux - and is not restarted. After MAX_CRASHES crashes within WINDOW_S seconds it is left
    stopped with a plain message; the web app keeps running and its Start screen says no worker is running."""

    BACKOFF_S = (1.0, 2.0, 5.0, 10.0, 30.0)
    MAX_CRASHES = 5
    WINDOW_S = 60.0

    def __init__(self, cmd=None, cwd: str = HERE, env=None, popen_kw=None, poll_s: float = 0.5, backoff=None,
                 out=say) -> None:
        self.cmd = list(cmd or [sys.executable, "-m", "qc6.workers.runner"])
        self.cwd, self.env = cwd, env
        self.popen_kw = dict(popen_kw or {})
        if _win():                             # stop() sends Ctrl+Break: safe only to a process in its own group.
            # Without the flag Windows delivers it to every process on the console (the shell included).
            self.popen_kw["creationflags"] = (self.popen_kw.get("creationflags", 0)
                                              | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200))
        self.poll_s = poll_s
        self.backoff = tuple(backoff or self.BACKOFF_S)
        self.out = out
        self.proc = None
        self.restarts = 0
        self.gave_up = False
        self._crashes = []                     # monotonic times of recent crashes
        self._stopping = threading.Event()
        self._lock = threading.Lock()
        self._thread = None

    def _spawn(self):
        env = self.env if self.env is not None else os.environ.copy()
        return subprocess.Popen(self.cmd, cwd=self.cwd, env=env, **self.popen_kw)

    def start(self) -> None:
        with self._lock:
            self.proc = self._spawn()
        self._thread = threading.Thread(target=self._watch, name="qc6-worker-supervisor", daemon=True)
        self._thread.start()

    def _watch(self) -> None:
        while not self._stopping.is_set():
            with self._lock:
                proc = self.proc
            rc = proc.poll() if proc is not None else None
            if rc is None:
                self._stopping.wait(self.poll_s)
                continue
            if self._stopping.is_set():
                return
            if rc == 0:                        # asked to stop (a signal reached it): not a crash
                self.out("The worker stopped. New checks wait in the queue until QC is started again.")
                return
            now = time.monotonic()
            self._crashes = [t for t in self._crashes if now - t < self.WINDOW_S] + [now]
            if len(self._crashes) >= self.MAX_CRASHES:
                self.gave_up = True
                self.out(f"The worker stopped unexpectedly {len(self._crashes)} times within {self.WINDOW_S:g} s "
                         f"(last exit code {rc}), so QC stopped restarting it. Checks wait in the queue. Look at the lines "
                         "above for the error, then stop QC (Ctrl+C) and start it again.")
                return
            wait = self.backoff[min(len(self._crashes) - 1, len(self.backoff) - 1)]
            self.out(f"The worker stopped unexpectedly (exit code {rc}). Starting it again in {wait:g} s; "
                     "a check it was running goes back to the queue and carries on.")
            if self._stopping.wait(wait):      # Ctrl+C during the wait: don't start a new one
                return
            with self._lock:
                if self._stopping.is_set():
                    return
                self.proc = self._spawn()
                self.restarts += 1
            self.out("The worker is running again.")

    def stop(self, timeout: float = 30.0) -> None:
        """Hand a running check back and stop: CTRL_BREAK on Windows, SIGTERM elsewhere; killed after timeout."""
        self._stopping.set()
        with self._lock:
            proc = self.proc
        if self._thread is not None:
            self._thread.join(timeout=5)
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.send_signal(signal.CTRL_BREAK_EVENT if _win() else signal.SIGTERM)
            proc.wait(timeout=timeout)
        except Exception:                                     # noqa: BLE001
            proc.kill()
            proc.wait(timeout=5)


MAX_WORKER_PROCESSES = 8   # each worker opens up to 10 PostgreSQL connections: 8 x 10 + the web app's 10 stays under
                           # PostgreSQL's default max_connections (100)


def worker_processes(env=None, cpus=None) -> int:
    """How many worker processes the launcher starts: QC6_WORKER_PROCESSES, default 1 (one check at a time, as before).

    Each worker process runs one check at a time, and never two checks of the same site (runner.CLAIM_SQL), so more
    processes only help when checks of different sites are queued; one site's check is limited by its own request
    rate and by one CPU core. Each running check needs its own memory (about 0.8 GB at 10,000 pages today).
    Raises ValueError with a plain message for a value that is not a whole number from 1 to MAX_WORKER_PROCESSES, or
    one above this computer's CPU count unless QC6_WORKER_PROCESSES_OVERRIDE=1 says that is intended."""
    env = os.environ if env is None else env
    raw = (env.get("QC6_WORKER_PROCESSES") or "").strip()
    if not raw:
        return 1
    try:
        n = int(raw)
    except ValueError:
        raise ValueError(f"QC6_WORKER_PROCESSES should be a whole number from 1 to {MAX_WORKER_PROCESSES}, not {raw!r}.") from None
    if not 1 <= n <= MAX_WORKER_PROCESSES:
        raise ValueError(f"QC6_WORKER_PROCESSES should be from 1 to {MAX_WORKER_PROCESSES}; it is {n}.")
    cpus = cpus if cpus is not None else (os.cpu_count() or 1)
    if n > cpus and (env.get("QC6_WORKER_PROCESSES_OVERRIDE") or "").strip() != "1":
        raise ValueError(f"QC6_WORKER_PROCESSES is {n} but this computer has {cpus} CPU cores. Each running check uses "
                         "up to one core; set QC6_WORKER_PROCESSES_OVERRIDE=1 to start more anyway.")
    return n


def worker_envs(n: int, base=None) -> list:
    """One environment per worker process. Every worker needs its own id in the worker registry: the default id is
    per process ("w-<pid>"); a fixed QC6_WORKER_ID gets "-1", "-2", ... when more than one worker runs."""
    base = dict(os.environ if base is None else base)
    if n <= 1:
        return [base]
    out = []
    for k in range(1, n + 1):
        e = dict(base)
        if (base.get("QC6_WORKER_ID") or "").strip():
            e["QC6_WORKER_ID"] = f"{base['QC6_WORKER_ID'].strip()}-{k}"
        out.append(e)
    return out


def main() -> None:
    if sys.version_info < (3, 11):
        fail(f"QC needs Python 3.11 or newer; this is {sys.version.split()[0]}.")
    os.chdir(HERE)
    try:
        port = int(os.environ.get("QC6_PORT") or os.environ.get("PORT") or "8003")
    except ValueError:
        fail("PORT should be a number, e.g. 8003.")
    find_database()
    data_dir_and_key()
    try:
        n_workers = worker_processes()
    except ValueError as e:
        fail(str(e))
    if not port_free(port):
        fail(f"Something is already using port {port} (another QC window?). Close it, or start with another port: "
             + ("set PORT=8004 then start.bat" if _win() else "PORT=8004 ./start.sh"))
    migrate()

    # the worker in its own process (same Python, same settings); new process group on Windows so Ctrl+C reaches it
    # through us, in order. Supervised: a worker that dies is started again (WorkerSupervisor).
    # QC6_WORKER_PROCESSES > 1 starts that many, each with its own supervisor (a crash restarts only that worker).
    kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if _win() else {}
    workers = [WorkerSupervisor(popen_kw=kw, env=e) for e in worker_envs(n_workers)]
    for w in workers:
        w.start()
    if n_workers > 1:
        say(f"{n_workers} QC workers are running: checks of different sites run at the same time.")
    url = f"http://127.0.0.1:{port}"
    say("")
    say(f"QC V6 is running: {url}   (Ctrl+C or close this window to stop)")
    threading.Timer(2.0, lambda: webbrowser.open(url)).start() if os.environ.get("QC6_NO_BROWSER") != "1" else None
    if not _win():
        # SIGTERM (kill, a service manager, docker stop): uvicorn shuts down, then raises the signal again, and the
        # default action would end this process before the finally below stops the workers, leaving them running
        # without the app. As a Python handler it raises here instead, as Ctrl+C does with KeyboardInterrupt.
        signal.signal(signal.SIGTERM, lambda signum, frame: sys.exit(128 + signum))
    try:
        import uvicorn
        uvicorn.run("qc6.api.app:app", host="127.0.0.1", port=port, log_level="info")
    finally:
        for w in workers:                                     # hand each running check back, then exit
            w.stop()


if __name__ == "__main__":
    main()
