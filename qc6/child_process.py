"""Run one blocking, self-contained step in a fresh Python process, so it uses another CPU core.

QC's post-crawl and report work is pure Python. Two steps in threads share one core (the interpreter lock), which made
them slower than running one after the other: 149 s against 116 s for the per-check CSV package beside the link facts
export of a 50,000-page check. In a child process the two really run at the same time (103 s).

Only for steps that read and write files by path and return plain data (they must be importable module-level
functions, and their arguments and result must pickle). Small checks stay in a thread: starting a process (about a
second) costs more than it saves there.
"""
from __future__ import annotations

import asyncio
import concurrent.futures as cf
import functools
import logging
import multiprocessing as mp
from typing import Any, Callable, Optional

log = logging.getLogger("qc6.child_process")

FROM_PAGES = 5_000          # checks with at least this many pages use a child process; smaller ones a thread, as before


def worth_it(pages: int) -> bool:
    return int(pages or 0) >= FROM_PAGES


def _init(data_dir: Optional[str]) -> None:
    """In the child: the same data folder as the worker (it may have been set in code, not only from the environment)."""
    if data_dir:
        from qc6.settings import settings
        settings.data_dir = data_dir


def _in_zone(zone: Optional[str], fn: Callable[..., Any], *args: Any, **kw: Any) -> Any:
    """fn(*args, **kw) with the caller's report time zone (qc6.timezones), in the child as in a thread."""
    from qc6 import timezones
    if zone is None:
        return fn(*args, **kw)
    with timezones.reporting(zone):
        return fn(*args, **kw)


async def run(fn: Callable[..., Any], *args: Any, data_dir: Optional[str] = None, **kw: Any) -> Any:
    """fn(*args, **kw) in a child process ("spawn": the same on Windows, macOS and Linux), awaited without blocking.

    An exception raised by fn is raised here, as it would be from a thread. If no child can be started, or the child
    dies (killed, out of memory), the step runs here in a thread instead: the same function on the same files, so the
    same result. If the caller is cancelled (the worker stopping), the child is stopped too."""
    from qc6 import timezones
    call = functools.partial(_in_zone, timezones._report.get(), fn, *args, **kw)   # the report zone crosses over too
    try:
        ex = cf.ProcessPoolExecutor(1, mp_context=mp.get_context("spawn"), initializer=_init, initargs=(data_dir,))
        fut = ex.submit(call)
    except Exception as e:                       # noqa: BLE001 - no process could be started: the thread still works
        log.warning("could not start a child process for %s (%s); running it in this process",
                    getattr(fn, "__name__", fn), e)
        return await asyncio.to_thread(call)
    try:
        return await asyncio.wrap_future(fut)
    except cf.process.BrokenProcessPool:
        log.warning("the child process for %s ended unexpectedly; running it in this process", getattr(fn, "__name__", fn))
        return await asyncio.to_thread(call)
    finally:
        if not fut.done():                       # cancelled while the child works: stop it, don't leave it running
            for p in list((getattr(ex, "_processes", None) or {}).values()):
                p.terminate()
        ex.shutdown(wait=False, cancel_futures=True)
