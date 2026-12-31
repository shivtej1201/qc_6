"""Connection loss and recovery (pause on a lost database, resume when it is back).

What each long-running operation needs, and what QC does when that connection goes away:

  postgresql      The web app, the worker's claims, heartbeats, stage results, findings, report jobs. A lost database
                  pauses the operation that needs it at that moment (PAUSED_CONNECTION_LOST); it resumes by itself when
                  the database answers again, from its last committed checkpoint, under the same run / report id.
  sqlite_working  The per-check WAL working file on local disk. It is not a network connection: a failure there is a
                  disk problem and is not handled here (the check fails with the disk error, as before).
  target_site     The website being checked. A timeout, refusal or HTTP error is a result about that page, recorded on
                  the page; it never pauses a check and is never treated as a database outage.
  internal        SMTP, Search Console and similar optional services: their failures are logged and skipped where they
                  are used (unchanged).

While the database is down nothing can be written to it, so the state of a paused operation is kept in a small local
status file (DATA_DIR/status/worker-<id>.json, written atomically) that the web app reads without the database
(GET /api/v2/system/connection). When the connection is back the pause, the reconnection attempts and the resume are
recorded on the check's timeline (run_events) with their original times.

Recovery uses bounded exponential backoff with jitter (1 s doubling to 30 s), and a connection counts as back only when
a fresh connection can read and write. Past the recovery window (QC6_DB_RECOVERY_WINDOW_S, default 15 minutes) the
operation stays paused, says so, and keeps trying every 60 s: a lost connection never turns a check into a failed one.
Nothing here logs a connection string, password or token: only categories, ids, counts and times.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional

log = logging.getLogger("qc6.connectivity")

POSTGRESQL = "postgresql"
STATES = ("RUNNING", "PAUSED_CONNECTION_LOST", "RECONNECTING", "RESUMING", "COMPLETED", "FAILED")
WAITING_STATES = ("PAUSED_CONNECTION_LOST", "RECONNECTING", "RESUMING")      # alive, waiting for the database


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


BACKOFF_BASE_S = _env_float("QC6_DB_RETRY_BASE_S", 1.0)
BACKOFF_CAP_S = _env_float("QC6_DB_RETRY_CAP_S", 30.0)
SLOW_RETRY_S = _env_float("QC6_DB_SLOW_RETRY_S", 60.0)          # past the recovery window
RECOVERY_WINDOW_S = _env_float("QC6_DB_RECOVERY_WINDOW_S", 900.0)
PROBE_TIMEOUT_S = 5.0


class ConnectionLost(Exception):
    """The database connection an operation needs went away. Raised in place of failing the operation."""

    def __init__(self, cause: BaseException, category: str = POSTGRESQL):
        super().__init__(f"{category} connection lost: {type(cause).__name__}")
        self.cause = cause
        self.category = category
        self.at = time.time()


# ---------------------------------------------------------------- classification
def _chain(exc: BaseException):
    seen = set()
    todo = [exc]
    while todo:
        e = todo.pop()
        if e is None or id(e) in seen:
            continue
        seen.add(id(e))
        yield e
        todo.extend(getattr(e, "exceptions", None) or ())          # ExceptionGroup
        todo.append(e.__cause__)
        todo.append(e.__context__)


_INTERFACE_LOST = ("connection is closed", "connection was closed", "pool is closed", "pool is closing",
                   "cannot perform operation: another operation", "connection lost")


def _raised_while_connecting(exc: BaseException) -> bool:
    """The exception passed through asyncpg's connection set-up: the database could not be reached at that moment,
    whatever a probe made a moment later says (it may already be back)."""
    tb = exc.__traceback__
    while tb is not None:
        if tb.tb_frame.f_globals.get("__name__") == "asyncpg.connect_utils":
            return True
        tb = tb.tb_next
    return False


def is_db_connection_error(exc: BaseException) -> bool:
    """True when the exception (or one it was raised from) is PostgreSQL / asyncpg saying the connection is gone or
    refused: the server shut down or restarted, the network dropped it, or no connection could be made."""
    import asyncpg
    from asyncpg import exceptions as ax
    for e in _chain(exc):
        if isinstance(e, ConnectionLost):
            return True
        if isinstance(e, (ax.PostgresConnectionError, ax.ConnectionDoesNotExistError, ax.AdminShutdownError,
                          ax.CannotConnectNowError, ax.CrashShutdownError, ax.TooManyConnectionsError)):
            return True
        if isinstance(e, asyncpg.InterfaceError) and any(s in str(e).lower() for s in _INTERFACE_LOST):
            return True
        if isinstance(e, (OSError, asyncio.TimeoutError, TimeoutError)) and not isinstance(e, FileNotFoundError) \
                and _raised_while_connecting(e):
            return True                                # refused or timed out opening a database connection
    return False


def _from_target_site(exc: BaseException) -> bool:
    """An error from the HTTP client fetching a website: a result about that site, never a database outage."""
    for e in _chain(exc):
        mod = type(e).__module__ or ""
        if mod.startswith(("httpx", "httpcore", "aiohttp", "playwright", "ssl")):
            return True
    return False


def maybe_db_connection_error(exc: BaseException) -> bool:
    """A plain socket error or timeout that did not come from fetching a website: it may be the database. Only a
    failed probe (db_usable) makes it a database outage."""
    if _from_target_site(exc):
        return False
    return any(isinstance(e, (OSError, asyncio.TimeoutError, TimeoutError)) and not isinstance(e, FileNotFoundError)
               for e in _chain(exc))


async def db_usable(pool, timeout: float = PROBE_TIMEOUT_S, write: Optional[Callable[[Any], Awaitable[Any]]] = None,
                    expire: bool = True) -> bool:
    """A fresh connection can read (and, given `write`, write). The check that decides a connection is back; a
    successful ping on a broken pooled connection is not enough, so connections from before the outage are retired."""
    try:
        retire = getattr(pool, "expire_connections", None) if expire else None
        if retire is not None:
            await retire()
        async with asyncio.timeout(timeout) if hasattr(asyncio, "timeout") else _Timeout(timeout):
            async with pool.acquire() as conn:
                if await conn.fetchval("SELECT 1") != 1:
                    return False
                if await conn.fetchval("SELECT pg_is_in_recovery()"):
                    return False                      # a read-only standby can't take the check's writes
                if write is not None:
                    await write(conn)
        return True
    except Exception:
        return False


class _Timeout:                                       # Python 3.10 has no asyncio.timeout(); the project needs 3.11+
    def __init__(self, s: float):
        self.s = s

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


async def classify(pool, exc: BaseException) -> bool:
    """Is this failure a lost database connection (pause and wait) rather than a fault of the operation (fail)?"""
    if is_db_connection_error(exc):
        return True
    if maybe_db_connection_error(exc):
        return not await db_usable(pool)
    return False


# ---------------------------------------------------------------- backoff
@dataclass
class Backoff:
    """Exponential backoff with equal jitter: attempt n waits between d/2 and d, d = min(cap, base * 2**(n-1))."""
    base: float = BACKOFF_BASE_S
    cap: float = BACKOFF_CAP_S
    rng: random.Random = field(default_factory=random.Random)

    def delay(self, attempt: int) -> float:
        d = min(self.cap, self.base * (2 ** max(0, attempt - 1)))
        return d / 2 + self.rng.uniform(0, d / 2)


# ---------------------------------------------------------------- status board (local file, readable without the DB)
def _now_iso(t: Optional[float] = None) -> str:
    return datetime.fromtimestamp(t if t is not None else time.time(), tz=timezone.utc).isoformat(timespec="seconds")


def status_dir(data_dir: str) -> str:
    return os.path.join(data_dir, "status")


def write_status(data_dir: str, worker_id: str, doc: Dict[str, Any]) -> None:
    """Atomic: written beside, then renamed over the old file (works on Windows, macOS and Linux)."""
    d = status_dir(data_dir)
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"worker-{_safe(worker_id)}.json")
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({**doc, "worker_id": worker_id, "updated_at": _now_iso(), **_writer()}, f)
    os.replace(tmp, path)


def _writer() -> Dict[str, Any]:
    """Which process wrote a status file, so a file left by a process that has since ended (QC closed or restarted
    during an outage) is not taken for a worker that is still waiting. The start time tells a reused pid apart."""
    import socket
    try:
        import psutil
        started = psutil.Process().create_time()
    except Exception:                                   # noqa: BLE001 - without it, freshness alone decides
        started = None
    return {"host": socket.gethostname(), "pid": os.getpid(), "pid_started": started}


def writer_alive(doc: Dict[str, Any]) -> bool:
    """False only when the process that wrote the status file ran on this computer and has ended. Files from other
    computers (a worker elsewhere using the same data folder) can't be checked here: their freshness decides."""
    import socket
    if doc.get("host") != socket.gethostname() or not doc.get("pid"):
        return True
    try:
        import psutil
    except ImportError:
        return True
    try:
        p = psutil.Process(int(doc["pid"]))
        started = doc.get("pid_started")
        return started is None or abs(p.create_time() - float(started)) < 2.0
    except psutil.NoSuchProcess:                         # ended (a zombie counts as ended too)
        return False
    except (psutil.Error, ValueError, TypeError):        # not allowed to look, or an odd file: freshness decides
        return True


def clear_status(data_dir: str, worker_id: str) -> None:
    try:
        os.remove(os.path.join(status_dir(data_dir), f"worker-{_safe(worker_id)}.json"))
    except FileNotFoundError:
        pass
    except OSError:
        log.warning("could not remove the connection status file of worker %s", worker_id)


# A waiting worker rewrites its file at every attempt, so at least once a SLOW_RETRY_S (plus a probe). A file not
# rewritten for longer belongs to a worker that has gone (stopped or killed while paused): it is not shown, and after
# a day it is removed. The check it was running is not lost: the next worker takes it over (runner.recover_stale).
STATUS_FRESH_S = max(180.0, 2 * SLOW_RETRY_S + 30)
STATUS_REMOVE_S = 24 * 3600.0


def read_statuses(data_dir: str, max_age_s: Optional[float] = None) -> List[Dict[str, Any]]:
    """The current status files of waiting workers: fresh ones (see STATUS_FRESH_S) whose process is still running.
    A file left by a process that has ended is removed (the check it was running is taken over by the next worker)."""
    max_age_s = STATUS_FRESH_S if max_age_s is None else max_age_s
    out = []
    d = status_dir(data_dir)
    try:
        names = os.listdir(d)
    except FileNotFoundError:
        return out
    for n in sorted(names):
        if not (n.startswith("worker-") and n.endswith(".json")):
            continue
        p = os.path.join(d, n)
        try:
            age = time.time() - os.path.getmtime(p)
            if age > STATUS_REMOVE_S:
                os.remove(p)
                continue
            if age > max_age_s:
                continue
            with open(p, encoding="utf-8") as f:
                doc = json.load(f)
            if not writer_alive(doc):                    # its worker has ended: nothing is waiting there any more
                os.remove(p)
                continue
            out.append(doc)
        except (OSError, ValueError):
            continue
    return out


def _safe(s: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in str(s))[:80]


def event(name: str, **data: Any) -> Dict[str, Any]:
    """One structured line in the worker log for each connection event (never a DSN, password or token)."""
    rec = {"event": name, "at": _now_iso(), **{k: v for k, v in data.items() if v is not None}}
    log.warning("connection_event %s", json.dumps(rec, default=str, sort_keys=True))
    return rec


# ---------------------------------------------------------------- waiting for the connection
@dataclass
class Outage:
    category: str
    operation: Optional[Dict[str, Any]]
    lost_at: float
    reason: str
    checkpoint: Dict[str, Any] = field(default_factory=dict)
    attempts: int = 0
    restored_at: Optional[float] = None
    window_exceeded: bool = False
    events: List[Dict[str, Any]] = field(default_factory=list)

    def summary(self) -> Dict[str, Any]:
        return {"category": self.category, "lost_at": _now_iso(self.lost_at), "reason": self.reason,
                "restored_at": _now_iso(self.restored_at) if self.restored_at else None, "attempts": self.attempts,
                "seconds": round((self.restored_at or time.time()) - self.lost_at, 1), "checkpoint": self.checkpoint,
                "window_exceeded": self.window_exceeded}


async def wait_for_db(pool, *, data_dir: str, worker_id: str, operation: Optional[Dict[str, Any]] = None,
                      reason: str = "", checkpoint: Optional[Dict[str, Any]] = None, window_s: Optional[float] = None,
                      backoff: Optional[Backoff] = None, sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
                      write: Optional[Callable[[Any], Awaitable[Any]]] = None, stop: Optional[asyncio.Event] = None,
                      lost_at: Optional[float] = None) -> Outage:
    """Wait (never giving up) until the database is usable again; keep the status file up to date meanwhile. Returns
    the outage record. `stop` set: return early (the worker is shutting down) with restored_at None."""
    window = RECOVERY_WINDOW_S if window_s is None else window_s
    bo = backoff or Backoff()
    o = Outage(POSTGRESQL, operation, lost_at or time.time(), reason or "the database stopped answering",
               dict(checkpoint or {}))
    op_id = (operation or {}).get("id")
    o.events.append(event("connection_lost", category=POSTGRESQL, operation=op_id, reason=o.reason, checkpoint=o.checkpoint or None))
    if operation:
        o.events.append(event("operation_paused", category=POSTGRESQL, operation=op_id, state="PAUSED_CONNECTION_LOST",
                              checkpoint=o.checkpoint or None))

    def board(state: str, next_in: Optional[float] = None) -> None:
        try:
            write_status(data_dir, worker_id, {
                "state": state, "connection": POSTGRESQL, "operation": operation, "reason": o.reason,
                "paused_at": _now_iso(o.lost_at), "checkpoint": o.checkpoint, "attempts": o.attempts,
                "next_attempt_at": _now_iso(time.time() + next_in) if next_in is not None else None,
                "window_exceeded": o.window_exceeded, "recovery_window_s": window})
        except OSError:
            log.warning("could not write the connection status file")

    board("PAUSED_CONNECTION_LOST")
    while True:
        if stop is not None and stop.is_set():
            return o
        o.attempts += 1
        board("RECONNECTING")
        ok = await db_usable(pool, write=write)
        o.events.append(event("reconnect_attempt", category=POSTGRESQL, operation=op_id, attempt=o.attempts, ok=ok))
        if ok:
            o.restored_at = time.time()
            o.events.append(event("connection_restored", category=POSTGRESQL, operation=op_id, attempts=o.attempts,
                                  seconds=round(o.restored_at - o.lost_at, 1)))
            board("RESUMING" if operation else "RUNNING")
            return o
        if not o.window_exceeded and time.time() - o.lost_at > window:
            o.window_exceeded = True
            o.events.append(event("recovery_window_exceeded", category=POSTGRESQL, operation=op_id, attempts=o.attempts,
                                  window_s=window))
        wait = SLOW_RETRY_S if o.window_exceeded else bo.delay(o.attempts)
        board("PAUSED_CONNECTION_LOST", wait)
        if stop is not None:
            try:
                await asyncio.wait_for(stop.wait(), timeout=wait)
            except asyncio.TimeoutError:
                pass
        else:
            await sleep(wait)


async def record_outage(pool, run_id: int, o: Outage, resumed: bool = True) -> bool:
    """Put the outage on the check's timeline once the database is back (the times are when things happened), and
    count it in runs.progress.connection. All of it is written in one transaction, marked with the outage's key, so
    it is there whole or not at all, and writing it again never doubles it. False: not written (the connection was
    lost again meanwhile); the caller keeps the outage and writes it once the database is back."""
    s = o.summary()
    key = f"{o.lost_at:.6f}"
    rows = [("connection_lost",
             f"Paused: the database connection was lost ({o.reason}). Work finished before it stays saved.",
             {"state": "PAUSED_CONNECTION_LOST", "category": o.category, "lost_at": s["lost_at"], "checkpoint": o.checkpoint}),
            ("connection_restored",
             f"The database answered again after {s['seconds']:g} s and {o.attempts} reconnection "
             f"attempt{'s' if o.attempts != 1 else ''}" + (" (longer than the recovery window)" if o.window_exceeded else ""),
             {"category": o.category, "attempts": o.attempts, "restored_at": s["restored_at"], "seconds": s["seconds"],
              "window_exceeded": o.window_exceeded})]
    if resumed:
        rows.append(("resumed", "Resumed by itself from the last saved checkpoint", {"state": "RESUMING", "checkpoint": o.checkpoint}))
    try:
        async with pool.acquire() as conn:
            async with conn.transaction():
                if await conn.fetchval("SELECT 1 FROM run_events WHERE run_id = $1 AND kind = 'connection_lost' "
                                       "AND data->>'outage' = $2", run_id, key):
                    return True                  # written before (its reply was lost with the connection)
                for kind, message, data in rows:
                    await conn.execute("INSERT INTO run_events (run_id, kind, message, data) VALUES ($1, $2, $3, $4)",
                                       run_id, kind, message[:500], {**data, "outage": key})
                await conn.execute("""UPDATE runs SET progress = progress || jsonb_build_object('connection',
                                          jsonb_build_object('outages', COALESCE((progress->'connection'->>'outages')::int, 0) + 1,
                                                             'last', $2::jsonb)) WHERE id = $1""", run_id, s)
        return True
    except Exception as e:
        log.warning("could not write the outage of run %s yet (%s); it is kept and written once the database is back",
                    run_id, type(e).__name__)
        return False
