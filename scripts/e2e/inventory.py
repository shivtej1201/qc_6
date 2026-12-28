"""Entry-point inventory: every FastAPI route, which web-client code calls it, and which tests reference it.

    python scripts/e2e/inventory.py OUT.json

Sources, all read from this checkout (nothing is assumed):
  - routes: the real FastAPI app object (qc6.api.app.app.routes);
  - UI: every "/api/..." address in web/src (template parts like ${site.id} become a wildcard), with the api.ts
    function that holds it and the views that call that function;
  - tests: every "/api/..." address in tests/*.py (f-string fields become a wildcard).
A route matches an address when every path segment is equal or either side is a wildcard. Static references only:
a route reached through a computed address shows as unreferenced and is checked by hand in the inventory.
"""
from __future__ import annotations

import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path[:0] = [ROOT, os.path.join(ROOT, "engine")]
os.environ.setdefault("QC6_ENV_FILE", "none")

W = "\x00"                                     # one wildcard path segment


def norm(path: str) -> tuple:
    path = path.split("?")[0].split("#")[0].rstrip("/") or "/"
    segs = []
    for s in path.split("/")[1:]:
        segs.append(W if ("{" in s or W in s) else s)
    return tuple(segs)


def matches(route: tuple, ref: tuple) -> bool:
    return len(route) == len(ref) and all(a == b or W in (a, b) for a, b in zip(route, ref))


def ui_refs() -> list:
    """[(normalised path, file, api.ts function or None)] for every /api/ address in the web client."""
    out = []
    tpl = re.compile(r"[`\"'](/api/[^`\"'\s]*)[`\"']")
    for f in glob.glob(os.path.join(ROOT, "web", "src", "**", "*.ts*"), recursive=True):
        if "__tests__" in f or f.endswith(".test.tsx") or f.endswith(".test.ts"):
            continue
        rel = os.path.relpath(f, ROOT)
        fn = None
        for line in open(f, encoding="utf-8"):
            m = re.match(r"\s*([A-Za-z0-9_]+)\s*[:=]\s*(async\s*)?\(", line)
            if m:
                fn = m.group(1)
            for p in tpl.findall(line):
                p = re.sub(r"\$\{[^}]*\}", W, p)
                out.append((norm(p), rel, fn if rel.endswith("api.ts") else None))
    return out


def test_refs() -> list:
    out = []
    lit = re.compile(r"[f]?[\"'](/api/[^\"'\s]*)[\"']")
    for f in glob.glob(os.path.join(ROOT, "tests", "*.py")):
        rel = os.path.relpath(f, ROOT)
        for line in open(f, encoding="utf-8"):
            for p in lit.findall(line):
                p = re.sub(r"\{[^}]*\}", W, p)
                out.append((norm(p), rel))
    return out


def api_callers() -> dict:
    """api.ts function name -> the files outside api.ts that call api.<name>(."""
    calls: dict = {}
    for f in glob.glob(os.path.join(ROOT, "web", "src", "**", "*.tsx"), recursive=True):
        if "__tests__" in f:
            continue
        rel = os.path.relpath(f, ROOT)
        for name in set(re.findall(r"\bapi\.([A-Za-z0-9_]+)\(", open(f, encoding="utf-8").read())):
            calls.setdefault(name, set()).add(rel)
    return {k: sorted(v) for k, v in calls.items()}


def main(out_path: str) -> None:
    from qc6.api.app import app
    routes = []
    for r in app.routes:
        methods = sorted(m for m in (getattr(r, "methods", None) or []) if m != "HEAD") or ["(mount)"]
        routes.append({"path": r.path, "methods": methods, "name": getattr(r, "name", ""),
                       "endpoint": getattr(getattr(r, "endpoint", None), "__module__", "") + "." + getattr(getattr(r, "endpoint", None), "__name__", "")})
    ui, tests, callers = ui_refs(), test_refs(), api_callers()
    for r in routes:
        key = norm(r["path"])
        u = [x for x in ui if matches(key, x[0])]
        r["ui_files"] = sorted({x[1] for x in u})
        r["api_functions"] = sorted({x[2] for x in u if x[2]})
        r["ui_views"] = sorted({v for fn in r["api_functions"] for v in callers.get(fn, [])} |
                               {x[1] for x in u if not x[1].endswith("api.ts")})
        r["tests"] = sorted({x[1] for x in tests if matches(key, x[0])})
    json.dump({"routes": routes}, open(out_path, "w"), indent=1)
    n = len(routes)
    print(f"{n} routes; referenced by the web client: {sum(1 for r in routes if r['ui_files'])}; "
          f"by tests: {sum(1 for r in routes if r['tests'])}; by neither: {sum(1 for r in routes if not r['ui_files'] and not r['tests'])}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "inventory.json")
