"""PERF-1F: open fixes that a check could not judge are found without building a union of every judged page per fix
(qc6.workers.analysis.judged_on_all), so the lifecycle step grows linearly with the check instead of quadratically."""
from __future__ import annotations

import inspect
import os
import time

# Set before any qc6 module reads its settings (as the other test modules do): settings are read once, at import.
os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

from qc6.workers import coverage as CV  # noqa: E402


# ---------------------------------------------------------------- not_inspected without a union per fix (PERF-1F)

def test_judged_on_all_gives_what_the_set_union_gave():
    import random
    from qc6.workers.analysis import judged_on_all
    rnd = random.Random(1201)
    universe = [f"https://s.example/p/{i}" for i in range(300)]
    for _ in range(3000):
        judged = set(rnd.sample(universe, rnd.randint(0, 300)))
        handled = set(rnd.sample(universe, rnd.randint(0, 40)))
        pages = rnd.sample(universe, rnd.randint(0, 12)) + (rnd.sample(universe, 2) if rnd.random() < 0.3 else [])
        assert judged_on_all(pages, judged, handled) == (set(pages) <= (judged | handled))
    assert judged_on_all([], set(), set()) is True                   # a fix with no pages: nothing left unjudged


def test_not_inspected_scale_is_linear():
    """100,000 judged pages and 50,000 fixes (the 100K check's shape): the old expression built one 100,000-page union
    per fix; this must finish in well under a second."""
    from qc6.workers.analysis import judged_on_all
    judged = {f"https://s.example/p/{i}" for i in range(100_000)}
    handled = {f"https://s.example/x/{i}" for i in range(200)}
    rows = [[f"https://s.example/p/{i}"] for i in range(50_000)]
    t0 = time.perf_counter()
    kept = [k for k, pages in enumerate(rows) if not judged_on_all(pages, judged, handled)]
    assert kept == [] and time.perf_counter() - t0 < 1.0


def test_both_callers_use_it():
    from qc6.workers import analysis
    assert "judged_on_all(r[\"pages\"], rule_pages[r[\"rule\"]], handled)" in inspect.getsource(analysis.not_inspected)
    assert "judged_on_all(r[\"pages\"], rule_pages[codes[r[\"subject\"]]], handled)" in inspect.getsource(CV._generic_not_inspected)
