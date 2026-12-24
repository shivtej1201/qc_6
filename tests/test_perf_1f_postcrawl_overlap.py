"""PERF-1F: the independent post-crawl steps run at the same time, with the old one-by-one behaviour kept for
QC6_POSTCRAWL_OVERLAP=0. End-to-end equality of results is covered by the full-check tests (test_jobs, test_pipeline)
and the 10K benchmark digests in the PR."""
from __future__ import annotations

import os

import asyncio
import inspect
import threading
import time

# Set before any qc6 module reads its settings (as the other test modules do): settings are read once, at import.
os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6.workers import coverage as CV  # noqa: E402


def _jobs(log, fail=None, secs=0.3):
    def step(name):
        async def fn():
            def work():
                log.append(("start", name, threading.get_ident()))
                time.sleep(secs)                                  # a thread doing blocking work (like the CSV package)
                if name == fail:
                    raise RuntimeError(f"{name} failed")
                log.append(("end", name))
                return name.upper()
            return await asyncio.to_thread(work)
        return fn

    async def weight():
        await asyncio.sleep(secs)                                 # network-bound, on the event loop (page weight)
        log.append(("end", "page_weight"))
        return {"pages": {}}
    return [("report_package", step("report_package")), ("link_facts", step("link_facts")), ("page_weight", weight)]


def test_steps_overlap_and_keep_their_own_timings():
    log, steps = [], CV._Steps()
    t0 = time.perf_counter()
    got = asyncio.run(CV._independent_steps(_jobs(log), steps, True))
    took = time.perf_counter() - t0
    assert got == {"report_package": "REPORT_PACKAGE", "link_facts": "LINK_FACTS", "page_weight": {"pages": {}}}
    assert took < 0.75                                           # ~0.3 s together, not ~0.9 s one after another
    assert set(steps.out) == {"report_package", "link_facts", "page_weight"}
    assert all(0.25 <= v <= 0.75 for v in steps.out.values())


def test_one_by_one_when_switched_off():
    log, steps = [], CV._Steps()
    t0 = time.perf_counter()
    got = asyncio.run(CV._independent_steps(_jobs(log), steps, False))
    assert time.perf_counter() - t0 >= 0.85
    assert [x[1] for x in log if x[0] == "end"] == ["report_package", "link_facts", "page_weight"]
    assert list(got) == ["report_package", "link_facts", "page_weight"] and set(steps.out) == set(got)


def test_a_failure_is_raised_after_every_step_has_finished():
    log, steps = [], CV._Steps()
    with pytest.raises(RuntimeError, match="report_package failed"):
        asyncio.run(CV._independent_steps(_jobs(log, fail="report_package"), steps, True))
    ends = {x[1] for x in log if x[0] == "end"}
    assert ends == {"link_facts", "page_weight"}                 # nothing still running when the check stops


def test_the_first_failure_in_listed_order_wins():
    async def bad(msg, delay):
        await asyncio.sleep(delay)
        raise ValueError(msg)
    jobs = [("a", lambda: bad("a", 0.2)), ("b", lambda: bad("b", 0.0))]
    with pytest.raises(ValueError, match="^a$"):
        asyncio.run(CV._independent_steps(jobs, CV._Steps(), True))


def test_run_coverage_uses_it_for_exactly_these_three_steps():
    src = inspect.getsource(CV.run_coverage)
    assert '_independent_steps(jobs, steps, POSTCRAWL_OVERLAP)' in src
    assert '("report_package", _package), ("link_facts", _facts)' in src and '("page_weight", _weight)' in src
