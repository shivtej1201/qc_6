"""Request ids on log lines, and log files on disk.

Every record written while an API request runs carries record.request_id.

setup_file_logging(component) adds a rotating log file in the data folder (<data>/logs/<component>.log, or
QC6_LOG_DIR), so an error or a crash trace is still there after the window is closed or the container restarts.
Each process writes its own file (api.log, worker-<id>.log): a file is never shared between processes, which rotation
on Windows can't handle. Secrets are masked in everything written to the file (redact). QC6_LOG_FILES=0 turns the
files off; QC6_LOG sets the level (INFO by default).
"""
from __future__ import annotations

import contextvars
import logging
import logging.handlers
import os
import re
import sys
from typing import Optional

REQUEST_ID: contextvars.ContextVar[str] = contextvars.ContextVar("qc6_request_id", default="-")
_old_factory = logging.getLogRecordFactory()


def _factory(*args, **kwargs):
    record = _old_factory(*args, **kwargs)
    record.request_id = REQUEST_ID.get()
    return record


logging.setLogRecordFactory(_factory)

FORMAT = "%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s"
MAX_BYTES = 10 * 1024 * 1024          # per file; BACKUPS older files are kept, so one process uses at most 60 MB
BACKUPS = 5
# loggers that don't pass their records on to the root logger but should be in the file too. Not uvicorn.access:
# a shared feed's secret link is in its address.
EXTRA_LOGGERS = ("uvicorn", "uvicorn.error")

_MASK = "***"
_SECRETS = (
    # scheme://user:password@host - a database or mail server address with its password
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://[^\s:/@]*:)([^\s@/]+)(@)"), r"\1" + _MASK + r"\3"),
    # Authorization: Bearer <token>, Basic <...>, or a bare bearer token
    (re.compile(r"(?i)\b(authorization[\"']?\s*[:=]\s*[\"']?(?:bearer|basic|token)?\s*)([^\s,;\"']+)"), r"\1" + _MASK),
    (re.compile(r"(?i)\b(bearer\s+)([A-Za-z0-9._~+/=-]{6,})"), r"\1" + _MASK),
    # password=..., "token": "...", api_key: ..., secret_key=... (in text, JSON, query strings)
    (re.compile(r"(?i)\b((?:[a-z0-9]+[_-])*(?:password|passwd|pwd|secret|token|api[_-]?key|apikey|secret[_-]?key|"
                r"access[_-]?key|private[_-]?key|session|cookie)[\"']?\s*[:=]\s*[\"']?)([^\s,;&\"'}]+)"),
     r"\1" + _MASK),
)


def redact(text: str) -> str:
    """The text with passwords, tokens and keys replaced by ***."""
    for pattern, repl in _SECRETS:
        text = pattern.sub(repl, text)
    return text


class RedactingFormatter(logging.Formatter):
    """Formats as usual, then masks secrets in the whole line, the traceback included."""

    def __init__(self, fmt: str = FORMAT) -> None:
        super().__init__(fmt, defaults={"request_id": "-"})

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def _on(name: str, default: str) -> bool:
    return os.environ.get(name, default).strip().lower() not in ("0", "false", "no", "off", "")


def level() -> int:
    value = logging.getLevelName(os.environ.get("QC6_LOG", "INFO").strip().upper())
    return value if isinstance(value, int) else logging.INFO


def log_dir() -> str:
    from qc6.settings import settings
    return os.environ.get("QC6_LOG_DIR", "").strip() or os.path.join(settings.data_dir, "logs")


def setup_file_logging(component: str) -> Optional[str]:
    """Add this process's log file (once) and return its path; None when files are turned off or can't be made.
    The console keeps showing what it showed before: without handlers of its own, the root logger printed warnings
    and errors (Python's last-resort handler); adding the file handler would stop that, so a console handler for
    warnings is added with it."""
    if not _on("QC6_LOG_FILES", "1"):
        return None
    name = re.sub(r"[^A-Za-z0-9._-]", "_", component)[:80] or "qc6"
    path = os.path.join(log_dir(), f"{name}.log")
    root = logging.getLogger()
    if any(getattr(h, "qc6_path", None) == path for h in root.handlers):
        return path
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUPS,
                                                       encoding="utf-8", delay=True)
    except OSError as e:                                  # a read-only or full disk: run on without the file
        logging.getLogger("qc6.logs").warning("log file %s can't be written (%s); logging to the console only",
                                              path, type(e).__name__)
        return None
    handler.qc6_path = path
    handler.setFormatter(RedactingFormatter())
    lvl = level()
    handler.setLevel(lvl)
    if not root.handlers:
        console = logging.StreamHandler(sys.stderr)
        console.setLevel(logging.WARNING)
        console.setFormatter(RedactingFormatter("%(message)s"))
        root.addHandler(console)
    root.addHandler(handler)
    if root.level == logging.NOTSET or root.level > lvl:
        root.setLevel(lvl)
    for extra in EXTRA_LOGGERS:
        lg = logging.getLogger(extra)
        if not lg.propagate and handler not in lg.handlers:
            lg.addHandler(handler)
    return path
