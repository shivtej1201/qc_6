"""Exact-input cache for the slow, read-only parts of on-request reports (roadmaps R1, R2).

Only a part whose result depends on nothing but a finished check's own crawl file and the arguments named in its key
is cached here. Everything that can change after a check (ticket states, fix texts, site settings) stays outside and is
read fresh on every request, so a cached report is the same report the uncached path would make.

- The key holds the identity of every file the part reads (size and mtime of the SQLite file, size of its -wal) plus the
  hashed arguments. Any write to the file changes the key; a missing file is never cached (the caller's own
  "no data" path runs).
- One computation per key at a time: concurrent identical requests wait for the same result (single-flight), in a
  small thread pool, shielded from a client that disconnects.
- Held in this process's memory only, as pickled bytes made here (never read back from disk); each hit gets a fresh
  copy, so a caller changing its result cannot change the cache. Bounded: the oldest entries go first.
- R2 also caches whole Excel files: the caller reads every live input fresh and passes a digest of all of it as args,
  so the key changes whenever anything the file shows changes (the build-time stamp inside the file excepted).
"""
from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import os
import pickle
import threading
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable, Dict, Iterable, Optional, Tuple

from qc6 import timezones

MAX_ENTRIES = 8                     # a few checks' report inputs and Excel files; each a few MB at 10K pages
MAX_BYTES = 200 * 1024 * 1024       # and never more than this in total

_mu = threading.Lock()
_store: "OrderedDict[Tuple, bytes]" = OrderedDict()
_inflight: Dict[Tuple, Future] = {}
_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="qc6-report-cache")
stats = {"hits": 0, "misses": 0, "joined": 0, "uncached": 0}


def file_identity(paths: Iterable[str]) -> Optional[Tuple]:
    """(path, size, mtime_ns) of each file plus the size of its SQLite -wal file; None if a main file is missing."""
    out = []
    for p in paths:
        try:
            st = os.stat(p)
        except OSError:
            return None
        out.append((p, st.st_size, st.st_mtime_ns))
        # The -wal by size only, a missing one counting as empty: a reader creates an empty -wal or touches its mtime.
        # New frames grow it, and it is only reset after a checkpoint, which writes the main file (size / mtime above).
        try:
            out.append((p + "-wal", os.stat(p + "-wal").st_size))
        except OSError:
            out.append((p + "-wal", 0))
    return tuple(out)


def _digest(parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()


def _put(key: Tuple, blob: bytes) -> None:
    _store[key] = blob
    _store.move_to_end(key)
    while len(_store) > MAX_ENTRIES or (len(_store) > 1 and sum(len(b) for b in _store.values()) > MAX_BYTES):
        _store.popitem(last=False)


def _work(key: Tuple, files: Tuple[str, ...], ident: Tuple, compute: Callable[[], Any]) -> bytes:
    try:
        blob = pickle.dumps(compute(), protocol=pickle.HIGHEST_PROTOCOL)
        with _mu:
            if file_identity(files) == ident:          # the file changed while we read it: don't keep this result
                _put(key, blob)
        return blob
    finally:
        with _mu:
            _inflight.pop(key, None)


async def cached(kind: str, files: Iterable[str], args: Any, compute: Callable[[], Any],
                 discard: Optional[Callable[[], None]] = None) -> Any:
    """compute() (blocking; run in a thread), or its cached result for the same files and args.
    discard: called (before any wait) when this caller's compute will not run because a stored or in-flight result
    is used instead, so it can free what it prepared for compute (compute frees it itself when it runs)."""
    files = tuple(files)
    ident = file_identity(files)
    if ident is None:                                   # nothing to key on: behave exactly as without the cache
        stats["uncached"] += 1
        return await asyncio.to_thread(compute)
    key = (kind, ident, _digest(args), timezones.report_zone())   # the same report in another zone shows other times
    joined = False
    with _mu:
        blob = _store.get(key)
        if blob is not None:
            _store.move_to_end(key)
            stats["hits"] += 1
        else:
            fut = _inflight.get(key)
            joined = fut is not None
            if joined:
                stats["joined"] += 1
            else:
                stats["misses"] += 1
                fut = _pool.submit(contextvars.copy_context().run, _work, key, files, ident, compute)   # keeps the zone
                _inflight[key] = fut
    if blob is not None or joined:
        if discard is not None:
            discard()
        if blob is not None:
            return pickle.loads(blob)
    blob = await asyncio.shield(asyncio.wrap_future(fut))
    return pickle.loads(blob)


def clear() -> None:
    with _mu:
        _store.clear()
    for k in stats:
        stats[k] = 0
