"""Aggregate the E2E evidence into one summary (JSON) and the results workbook (Excel).

    python scripts/e2e/report.py --inventory inventory.json --defects defects.json --out DIR \
        --pass "2|9ba9f33|main|out/results.jsonl|launcher.log,restart_launcher.log" --pass "3|b8048fb|fixes|..."

For each pass: its results (results.jsonl: every record kept; the latest record of an id is its result, earlier ones
are listed as superseded), its API sweep (api_sweep.json beside the results), and the request lines the app itself
logged (uvicorn access lines in the launcher logs), matched to the route templates of the inventory. A route counts
as exercised only when the app logged a request to it. Nothing is inferred from the test code.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from inventory import W, norm  # noqa: E402

ACCESS = re.compile(r'"(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS) (\S+) HTTP/[\d.]+" (\d{3})')


def load_results(path: str):
    rows = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
    latest: dict = {}
    for i, r in enumerate(rows):
        latest[r["id"]] = i
    final = [rows[i] for i in sorted(latest.values())]
    superseded = [r for i, r in enumerate(rows) if latest[r["id"]] != i]
    return rows, final, superseded


def route_index(routes: list):
    idx = []
    for r in routes:
        segs = norm(r["path"])
        idx.append((segs, sum(1 for s in segs if s == W), r))
    return idx


def match(idx, path: str):
    segs = norm(path)
    best = None
    for rsegs, wild, r in idx:
        if len(rsegs) == len(segs) and all(a == b or a == W for a, b in zip(rsegs, segs)):
            if best is None or wild < best[0]:
                best = (wild, r)
    return best[1] if best else None


def access_hits(paths: list, idx) -> dict:
    """(method, route path) -> Counter of status codes, from the app's own access lines."""
    hits: dict = collections.defaultdict(collections.Counter)
    for p in paths:
        if not os.path.exists(p):
            continue
        for line in open(p, encoding="utf-8", errors="replace"):
            m = ACCESS.search(line)
            if not m:
                continue
            method, url, status = m.group(1), m.group(2), int(m.group(3))
            if not url.startswith("/api/") and url != "/openapi.json":
                continue
            r = match(idx, url)
            hits[(method, r["path"] if r else "(no route) " + url.split("?")[0])][status] += 1
    return hits


def classify(statuses: collections.Counter) -> str:
    if not statuses:
        return "not exercised"
    if any(s >= 500 and s != 502 for s in statuses):
        return "server error seen"                    # 502 is the app's answer when another server refused (SMTP, ...)
    if any(200 <= s < 400 for s in statuses):
        return "exercised (success seen)"
    return "exercised (refusals only)"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--inventory", required=True)
    ap.add_argument("--defects", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--withdrawn", default="", help="JSON: [{pass, id, reason}] results withdrawn as test errors")
    ap.add_argument("--pass", dest="passes", action="append", required=True,
                    help="no|sha|label|results.jsonl|log1,log2 (logs: the app's launcher logs for that pass)")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    routes = json.load(open(a.inventory))["routes"]
    idx = route_index(routes)
    defects = json.load(open(a.defects))
    summary = {"routes_total": len(routes), "api_routes": sum(1 for r in routes if r["path"].startswith("/api/")),
               "passes": [], "defects": defects}
    per_route: dict = {}
    all_final = []
    withdrawn = {(int(w["pass"]), w["id"]): w["reason"] for w in (json.load(open(a.withdrawn)) if a.withdrawn else [])}
    for spec in a.passes:
        no, sha, label, res_path, logs = spec.split("|")
        rows, final, sup = load_results(res_path)
        for r in final:
            r["_pass"], r["_sha"] = int(no), sha
            if (int(no), r["id"]) in withdrawn:        # a test error: neither a product failure nor a pass
                r["result"], r["withdrawn_reason"] = "WITHDRAWN (test error)", withdrawn[(int(no), r["id"])]
        all_final += final
        hits = access_hits([x for x in logs.split(",") if x], idx)
        sweep_path = os.path.join(os.path.dirname(res_path), "api_sweep.json")
        sweep = json.load(open(sweep_path)) if os.path.exists(sweep_path) else []
        by_area = collections.defaultdict(collections.Counter)
        for r in final:
            by_area[r.get("area", "?")][r["result"]] += 1
        counts = collections.Counter(r["result"] for r in final)
        for r in routes:
            for m in r["methods"]:
                key = (m, r["path"])
                st = hits.get(key, collections.Counter())
                pr = per_route.setdefault(key, {"method": m, "path": r["path"], "ui_views": r.get("ui_views", []),
                                                "tests": len(r.get("tests", [])), "passes": {}})
                pr["passes"][no] = {"requests": sum(st.values()), "statuses": dict(sorted(st.items())), "class": classify(st)}
        unmatched = {f"{k[0]} {k[1]}": dict(v) for k, v in hits.items() if k[1].startswith("(no route)")}
        summary["passes"].append({
            "pass": int(no), "sha": sha, "label": label, "records": len(rows), "results": len(final),
            "superseded": len(sup), "counts": dict(counts), "by_area": {k: dict(v) for k, v in sorted(by_area.items())},
            "requests_logged": sum(sum(v.values()) for v in hits.values()),
            "server_errors_logged": {f"{k[0]} {k[1]}": {s: n for s, n in v.items() if s >= 500 and s != 502}
                                     for k, v in hits.items() if any(s >= 500 and s != 502 for s in v)},
            "upstream_refusals_logged": {f"{k[0]} {k[1]}": v[502] for k, v in hits.items() if v.get(502)},
            "unmatched_requests": unmatched, "sweep_calls": len(sweep),
            "sweep_server_errors": [s for s in sweep if not isinstance(s["status"], int) or s["status"] >= 500],
            "failures": [{"id": r["id"], "area": r.get("area"), "actual": str(r.get("actual"))[:400]}
                         for r in final if r["result"] == "FAIL"],
            "withdrawn": [{"id": r["id"], "reason": r["withdrawn_reason"]} for r in final if r.get("withdrawn_reason")],
            "blocked": [{"id": r["id"], "area": r.get("area"), "actual": str(r.get("actual"))[:400]}
                        for r in final if r["result"] == "BLOCKED"],
            "superseded_records": [{"id": r["id"], "result": r["result"], "at": r.get("at")} for r in sup]})
    ops = list(per_route.values())
    for op in ops:
        classes = [p["class"] for p in op["passes"].values()]
        op["overall"] = ("server error seen" if "server error seen" in classes else
                         "exercised (success seen)" if "exercised (success seen)" in classes else
                         "exercised (refusals only)" if "exercised (refusals only)" in classes else "not exercised")
    oc = collections.Counter(op["overall"] for op in ops)
    summary["operations_total"] = len(ops)
    summary["operations_by_class"] = dict(oc)
    summary["operation_coverage_pct"] = round(100 * (len(ops) - oc.get("not exercised", 0)) / len(ops), 1)
    summary["operation_success_coverage_pct"] = round(100 * oc.get("exercised (success seen)", 0) / len(ops), 1)
    json.dump(summary, open(os.path.join(a.out, "summary.json"), "w"), indent=1)
    json.dump(ops, open(os.path.join(a.out, "api_operations.json"), "w"), indent=1)
    write_workbook(os.path.join(a.out, "E2E_RESULTS.xlsx"), summary, ops, all_final, defects)
    print(json.dumps({k: summary[k] for k in ("operations_total", "operations_by_class", "operation_coverage_pct",
                                              "operation_success_coverage_pct")}))
    for p in summary["passes"]:
        print(p["pass"], p["sha"], p["counts"], "superseded", p["superseded"], "requests", p["requests_logged"],
              "5xx", p["server_errors_logged"], "unmatched", len(p["unmatched_requests"]))


def write_workbook(path, summary, ops, final, defects):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    bold = Font(bold=True)
    head = PatternFill("solid", fgColor="DDE3EA")

    def sheet(title, header, rows, widths=None):
        ws = wb.create_sheet(title)
        ws.append(header)
        for c in ws[1]:
            c.font, c.fill = bold, head
        for r in rows:
            ws.append([("" if v is None else v) for v in r])
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for i, w in enumerate(widths or [], 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        for row in ws.iter_rows(min_row=2):
            for c in row:
                c.alignment = Alignment(vertical="top", wrap_text=isinstance(c.value, str) and len(c.value) > 40)
        return ws

    ws = wb.active
    ws.title = "Summary"
    ws.append(["CrawlPulse QC V6: end-to-end test results"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([])
    ws.append(["Pass", "Source tree (SHA)", "What", "Results", "PASS", "FAIL", "BLOCKED", "NOT APPLICABLE",
               "Superseded records", "Requests the app logged"])
    for c in ws[3]:
        c.font, c.fill = bold, head
    for p in summary["passes"]:
        c = p["counts"]
        ws.append([p["pass"], p["sha"], p["label"], p["results"], c.get("PASS", 0), c.get("FAIL", 0), c.get("BLOCKED", 0),
                   c.get("NOT APPLICABLE", 0), p["superseded"], p["requests_logged"]])
    ws.append([])
    ws.append(["API operations (method + route)", summary["operations_total"]])
    for k, v in sorted(summary["operations_by_class"].items()):
        ws.append(["  " + k, v])
    ws.append(["Operations exercised against the real app (%)", summary["operation_coverage_pct"]])
    ws.append(["Operations with a successful answer seen (%)", summary["operation_success_coverage_pct"]])
    ws.append([])
    ws.append(["Excel compatibility: this workbook was checked with openpyxl and LibreOffice only. It has not been "
               "opened in Microsoft Excel."])
    for i, w in enumerate([44, 18, 34, 10, 8, 8, 10, 16, 18, 22], 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    sheet("Results", ["Pass", "SHA", "ID", "Area", "Phase", "Entry point", "Steps", "Expected", "Actual", "Result",
                      "Evidence", "Console errors", "Network errors", "ms", "At"],
          [[r["_pass"], r["_sha"], r["id"], r.get("area"), r.get("phase"), r.get("entry"), r.get("steps"), r.get("expected"),
            json.dumps(r.get("actual"), ensure_ascii=False)[:2000] if not isinstance(r.get("actual"), str) else r["actual"][:2000],
            r["result"], ", ".join(map(str, r.get("evidence") or []))[:500], len(r.get("console") or []),
            len(r.get("network") or []), r.get("ms"), r.get("at")] for r in final],
          [6, 10, 34, 22, 20, 30, 40, 40, 60, 10, 30, 8, 8, 8, 18])
    passes = sorted({p for op in ops for p in op["passes"]})
    sheet("API operations", ["Method", "Route", "Overall"] + [f"Pass {p} requests" for p in passes]
          + [f"Pass {p} statuses" for p in passes] + ["Web views that call it", "Test files that name it"],
          [[op["method"], op["path"], op["overall"]] + [op["passes"].get(p, {}).get("requests", 0) for p in passes]
           + [json.dumps(op["passes"].get(p, {}).get("statuses", {})) for p in passes]
           + [", ".join(op["ui_views"])[:300], op["tests"]] for op in sorted(ops, key=lambda o: (o["path"], o["method"]))],
          [8, 52, 24] + [10] * len(passes) + [24] * len(passes) + [40, 10])
    sheet("Defects", ["ID", "Priority", "Area", "Title", "Found by", "Status", "Fix", "Regression test", "PR"],
          [[d["id"], d["priority"], d["area"], d["title"], d["found_by"], d["status"], d.get("fix", ""),
            d.get("test", ""), d.get("pr", "")] for d in defects],
          [7, 9, 16, 60, 30, 14, 50, 50, 10])
    wb.save(path)


if __name__ == "__main__":
    main()
