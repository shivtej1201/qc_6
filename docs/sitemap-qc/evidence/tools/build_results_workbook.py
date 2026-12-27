"""Build docs/sitemap-qc/excel/SITEMAP_QC_RESULTS.xlsx from the evidence files of the Sitemap QC documentation run.

Every value comes from a file in docs/sitemap-qc/evidence/ or from a table in SITEMAP_QC_COMPLETE_REPORT.md (feature
classification, scenarios), so the workbook and the report cannot disagree. usage: python build_results_workbook.py"""
import gzip
import json
import os
import re
import statistics

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(os.path.dirname(HERE))           # docs/sitemap-qc
EV = os.path.join(PKG, "evidence")
OUT = os.path.join(PKG, "excel", "SITEMAP_QC_RESULTS.xlsx")
HEAD = Font(bold=True, color="FFFFFF")
FILL = PatternFill("solid", fgColor="1F5F5B")
WRAP = Alignment(wrap_text=True, vertical="top")


def load(name):
    with open(os.path.join(EV, name), encoding="utf-8") as f:
        return json.load(f)


def md_table(md: str, heading: str):
    """Rows of the first Markdown table after the heading line that starts with `heading`."""
    lines = md.splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith(heading))
    rows = []
    for l in lines[start if heading.startswith("|") else start + 1:]:
        if l.startswith("|"):
            cells = [c.strip().replace("`", "").replace("**", "") for c in l.strip().strip("|").split("|")]
            if not all(re.fullmatch(r":?-+:?", c) for c in cells):
                rows.append(cells)
        elif rows:
            break
    return rows[0], rows[1:]


def sheet(wb, title, header, rows, widths=None):
    ws = wb.create_sheet(title)
    ws.append(header)
    for r in rows:
        ws.append(list(r))
    for c in ws[1]:
        c.font, c.fill, c.alignment = HEAD, FILL, WRAP
    for i, _ in enumerate(header, 1):
        w = (widths or {}).get(i) or min(60, max(10, max(len(str(ws.cell(r, i).value or "")) for r in range(1, min(ws.max_row, 200) + 1)) + 2))
        ws.column_dimensions[get_column_letter(i)].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = WRAP
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    return ws


def num(v):
    try:
        return int(v.replace(",", "")) if re.fullmatch(r"[\d,]+", v) else float(v) if re.fullmatch(r"\d+\.\d+", v) else v
    except (AttributeError, ValueError):
        return v


def main():
    md = open(os.path.join(PKG, "SITEMAP_QC_COMPLETE_REPORT.md"), encoding="utf-8").read()
    runs = load("runs.json")
    fixes = load("sitemap_fixes.json")
    events = load("sitemap_fix_events.json")
    scores = load("score_snapshots.json")
    matrix = [json.loads(l) for l in open(os.path.join(EV, "stage-timing-matrix.jsonl"), encoding="utf-8")]
    matrix2 = [json.loads(l) for l in open(os.path.join(EV, "stage-timing-matrix-p2.jsonl"), encoding="utf-8")]

    wb = Workbook()
    ws = wb.active
    ws.title = "README"
    for line in [
        ["Sitemap QC results workbook"],
        ["Product", "CrawlPulse QC V6, version 6.0.0"],
        ["Document version", "1.1, 27 December 2026 (UTC): adds the benchmark matrix re-measured after the functional-completion changes"],
        ["Code state", "commit 4210acb, branch sitemap-qc/accuracy-and-docs; Benchmark after changes: commit 32f8323, branch sitemap-qc/p2-lastmod-consistency"],
        ["Test sites", "local fixture sites (good-site.test, faulty-site.test, nositemap-site.test, bench-site.test); no live website"],
        ["Sources", "docs/sitemap-qc/evidence/*.json, *.json.gz, *.tsv, stage-timing-matrix.jsonl, stage-timing-matrix-p2.jsonl; SITEMAP_QC_COMPLETE_REPORT.md"],
        ["Validation", "structure and row counts (qc6.xlsx_check, openpyxl); not opened in Microsoft Excel"],
        ["Sheets", "Feature status, Checks, Sitemap inventory, Findings, Fix events, Score, Scenarios, Benchmark matrix, Stage timings, Benchmark after changes, Fixture requests"],
    ]:
        ws.append(line)
    ws["A1"].font = Font(bold=True, size=14)
    ws.column_dimensions["A"].width = 20
    ws.column_dimensions["B"].width = 110

    h, rows = md_table(md, "## 2. Feature verification")
    sheet(wb, "Feature status", h, rows, {1: 14, 2: 50, 3: 40, 4: 50})

    sheet(wb, "Checks", ["Check", "Site", "Base address", "Kind", "Status", "Started (UTC)", "Finished (UTC)", "Seconds",
                         "Pages", "Sitemap files", "Indexes", "Tree", "URLs listed", "URLs extracted", "Duplicates",
                         "Rejected", "Format-issue files", "Outcomes", "Error"],
          [[r["id"], r["site"], r["base_url"], r["kind"], r["status"], str(r["started_at"])[:19], str(r["finished_at"])[:19],
            float(r["seconds"]) if r["seconds"] is not None else None, (r["summary"] or {}).get("pages"),
            (r["sitemap_audit"] or {}).get("files"), (r["sitemap_audit"] or {}).get("indexes"), (r["sitemap_audit"] or {}).get("complete"),
            (r["sitemap_audit"] or {}).get("urls_listed"), (r["sitemap_audit"] or {}).get("urls_extracted"),
            (r["sitemap_audit"] or {}).get("duplicates"), (r["sitemap_audit"] or {}).get("rejected"),
            (r["sitemap_audit"] or {}).get("format_issue_files"),
            ", ".join(f"{k} {v}" for k, v in ((r["sitemap_audit"] or {}).get("outcomes") or {}).items()), r["error"] or ""]
           for r in runs])

    inv = []
    site_of = {r["id"]: r["site"] for r in runs}
    for name in sorted(os.listdir(EV)):
        m = re.fullmatch(r"run(\d+)-sitemap_files\.json\.gz", name)
        if not m:
            continue
        rec = json.load(gzip.open(os.path.join(EV, name), "rt", encoding="utf-8"))
        for f in rec["files"]:
            inv.append([int(m.group(1)), site_of.get(int(m.group(1))), f["url"], f["parent"], f["outcome"], f["http_status"],
                        f["classification"], f["urls"], f["size_bytes"], f["duplicates"], len(f["format_issues"]),
                        "; ".join(f["format_issues"]), f["error"], rec["cut"]])
    inv.sort(key=lambda r: r[0])
    sheet(wb, "Sitemap inventory", ["Check", "Site", "Sitemap", "Parent", "Outcome", "HTTP", "Classification", "URLs",
                                    "Bytes", "Duplicates", "Format issues (count)", "Format issues", "Error", "Tree cut"],
          inv, {3: 55, 4: 45, 12: 70, 13: 50})

    sheet(wb, "Findings", ["Fix ID", "Site ID", "Rule", "Severity", "Dimension", "Sitemap (subject)", "Title", "Status",
                           "Pages affected", "First seen check", "Last seen check", "Regressed", "Evidence (why it matters)"],
          [[f["id"], f["site_id"], f["rule"], f["severity"], f["dimension"], f["subject"], f["title"], f["status"],
            f["pages_affected"], f["first_seen_run"], f["last_seen_run"], f["regressed"],
            ((f.get("texts") or {}).get("why") or (f.get("texts") or {}).get("why_it_matters") or "")] for f in fixes],
          {6: 55, 7: 45, 13: 80})

    sheet(wb, "Fix events", ["Event ID", "Fix ID", "Rule", "Sitemap", "Kind", "Check", "Time (UTC)"],
          [[e["id"], e["fix_id"], e["rule"], e["subject"], e["kind"], e["run_id"], str(e["created_at"])[:19]] for e in events],
          {4: 55})

    srows = []
    for s in scores:
        t = s["explain"]["dimensions"]["technical"]
        sm = [x for x in t["top"] if "SITEMAP" in x["rule"]]
        srows.append([s["run_id"], s["formula"], s["score"], s["explain"]["pages_total"], t["score"], t["points_lost"],
                      round(sum(x["points"] for x in sm), 2), "; ".join(f"{x['rule']} {x['points']}" for x in sm)]
                     + [s["dimensions"].get(k) for k in ("technical", "links", "content", "performance", "security")])
    sheet(wb, "Score", ["Check", "Formula", "Health score", "Pages checked", "Technical", "Technical points lost",
                        "Sitemap points (listed rules)", "Sitemap rules in breakdown", "Technical (dim)", "Links", "Content",
                        "Performance", "Security"], srows, {8: 60})

    h, rows = md_table(md, "| ID | Fixture")
    sheet(wb, "Scenarios", h, [[num(c) for c in r] for r in rows], {2: 45, 8: 40, 9: 35})

    mrows, by = [], {}
    for d in matrix:
        r = d["r"] or {}
        by.setdefault(d["test"], []).append(d)
        mrows.append([d["test"], d["rep"], r.get("pages"), r.get("files"), r.get("discover_s"), r.get("maxrss_mb"),
                      r.get("tracemalloc_peak_mb"), (r.get("summary") or {}).get("complete"), r.get("findings"),
                      r.get("file_records_gz_bytes")])
    sheet(wb, "Benchmark matrix", ["Tier", "Run", "Addresses", "Files", "Discovery (s)", "Peak RSS (MB)",
                                   "Python heap peak (MB)", "Tree", "Findings", "File records gzip (bytes)"], mrows)

    st = []
    for tier, ds in by.items():
        reps = [d["r"] for d in ds if d["rep"] != "mem" and d["r"]]
        for k in sorted(reps[0]["stages"]):
            st.append([tier, k, round(statistics.median(x["stages"][k]["s"] for x in reps), 4),
                       reps[0]["stages"][k]["calls"], len(reps)])
    sheet(wb, "Stage timings", ["Tier", "Stage (nested timers; do not add up)", "Median seconds", "Calls", "Runs"], st)

    before = {t: statistics.median(d["r"]["discover_s"] for d in ds if d["rep"] != "mem") for t, ds in by.items()}
    m2 = []
    for d in matrix2:
        r = d["r"] or {}
        b = before.get(d["test"]) if d["rep"] != "mem" else None
        m2.append([d["test"], d["rep"], r.get("pages"), r.get("files"), r.get("discover_s"), b, r.get("maxrss_mb"),
                   r.get("tracemalloc_peak_mb"), (r.get("summary") or {}).get("complete"), r.get("findings")])
    sheet(wb, "Benchmark after changes", ["Tier", "Run", "Addresses", "Files", "Discovery (s)", "Before: median (s)",
                                          "Peak RSS (MB)", "Python heap peak (MB)", "Tree", "Findings"], m2)

    fr = []
    for name in ("run1-fixture-requests.tsv", "run5-fixture-requests.tsv"):
        for line in open(os.path.join(EV, name), encoding="utf-8"):
            p = line.rstrip("\n").split("\t")
            fr.append([int(name[3]), p[0], p[1], p[2], p[3], float(p[4]), p[5]])
    sheet(wb, "Fixture requests", ["Check", "Time (UTC)", "Host", "Path", "Status", "Server ms", "Fixture mode"], fr)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    wb.save(OUT)
    print(OUT, {w.title: w.max_row for w in wb.worksheets})


if __name__ == "__main__":
    main()
