"""Mapping overhead of Phase 2: V5 rows -> findings with the old (generic fallback) and new (V5_MAP) map_issue.

Rows are the fixture's representative rows repeated with distinct page and target URLs up to N, so every code and
emission path is in the mix. Usage: python scripts/bench_mapping.py 5000 10000
"""
import statistics
import sys
import time

sys.path[:0] = [".", "engine", "tests"]

from fixtures import legacy_map_issue as old_map  # noqa: E402
from fixtures.v5_emissions import rows  # noqa: E402
from qc6.workers.coverage import map_issues  # noqa: E402


def make(n):
    base, out = rows(), []
    for i in range(n):
        r = dict(base[i % len(base)])
        r["page_url"] = f"https://www.example.com/p/{i}"
        for k in ("subject_url", "found_url"):
            if r.get(k):
                r[k] = f"{r[k]}?n={i}"
        out.append(r)
    return out


def best(fn, reps=7):
    t = []
    for _ in range(reps):
        s = time.perf_counter(); fn(); t.append(time.perf_counter() - s)
    return min(t), statistics.median(t)


if __name__ == "__main__":
    for n in [int(a) for a in sys.argv[1:]] or [5000, 10000]:
        rs = make(n)
        old = best(lambda: [old_map.map_issue(r, 7, "www.example.com") for r in rs])
        new = best(lambda: map_issues(rs, lambda u: 7, "www.example.com"))
        print(f"{n:>6} rows  old {old[0]*1000:7.1f} ms (median {old[1]*1000:.1f})  new {new[0]*1000:7.1f} ms "
              f"(median {new[1]*1000:.1f})  extra {(new[1]-old[1])*1000:+.1f} ms  per row {(new[1]-old[1])/n*1e6:+.2f} us")
