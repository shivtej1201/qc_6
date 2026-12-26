"""PERF-FU-01: no row of a report disappears at Excel's row limit.

A table longer than one sheet goes on over numbered sheets with the same header (name_2, name_3 ..., the report
package's convention), the Contents sheet (full workbook) or the Summary (SEO workbook) says so with each part's rows,
and the rows of every part together are the source rows, in order. Excel's limit (1,048,576 rows a sheet) is patched
down to a few rows so the boundaries are tested quickly; the code reads the limit at call time.

Before this change the full workbook's page rows were cut at the limit where they were read (export.py), so the sheet
stopped there without its note (measured: 38,188 of 1,086,762 page rows missing on a 50,000-URL check), and the SEO
workbook (xlsxwriter) dropped rows past the limit with no notice at all."""
from __future__ import annotations

import asyncio
import csv
import io
import os

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import openpyxl  # noqa: E402
import pytest  # noqa: E402

from qc6 import workbook  # noqa: E402


def _book_with(n, cap_rows, monkeypatch, tmp_path):
    monkeypatch.setattr(workbook, "EXCEL_MAX_ROWS", cap_rows)
    book = workbook._Book()
    src = [[f"https://s.example/p/{i}", i, "High" if i % 2 else "Low"] for i in range(n)]
    written = book.table("Big table", ["Page", "Number", "Severity"], iter(src), [40, 10, 10])
    book.table("Small", ["Page"], iter([["https://s.example/"]]))
    book.contents("T", "Sheets." + book.split_note(), {"Big table": "Every big row.", "Small": "One row."})
    path = book.save()
    try:
        wb = openpyxl.load_workbook(path)
        sheets = {ws.title: [list(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets}
    finally:
        os.unlink(path)
    return src, written, sheets


@pytest.mark.parametrize("n", [0, 1, 4, 5, 6, 10, 11, 23])
def test_table_goes_on_over_numbered_sheets_and_keeps_every_row(n, monkeypatch, tmp_path):
    cap = 5                                               # data rows a sheet holds under its header (limit 6 rows)
    src, written, sheets = _book_with(n, cap + 1, monkeypatch, tmp_path)
    parts = max(1, -(-n // cap))
    names = ["Big table"] + [f"Big table_{k}" for k in range(2, parts + 1)]
    assert [t for t in sheets if t.startswith("Big table")] == names
    assert written == n
    got = []
    for name in names:
        rows = sheets[name]
        assert rows[0] == ["Page", "Number", "Severity"]                    # every part has the header
        assert len(rows) - 1 <= cap
        got += rows[1:]
    if n == 0:
        assert got == [["Nothing to report.", None, None]]                  # the empty note, as before
    else:
        assert got == [[r[0], r[1], r[2]] for r in src]                     # every row, in order, nothing else
    contents = {r[0]: r for r in sheets["Contents"][4:] if r and r[0]}
    for k, name in enumerate(names, start=1):
        rows_here = len(sheets[name]) - 1 if n else 0
        assert contents[name][2] == rows_here
        if parts > 1:
            first = (k - 1) * cap + 1
            assert f"Part {k} of {parts}: rows {first:,} to {first + rows_here - 1:,} of {n:,}." in contents[name][1]
            assert contents[name][1].startswith("Every big row.")
        else:
            assert contents[name][1] == "Every big row."
    sub = sheets["Contents"][1][0]
    assert (("go on over numbered sheets" in sub) == (parts > 1)) and contents["Small"][2] == 1


def test_exactly_full_sheet_has_no_continuation_and_keeps_its_filter(monkeypatch, tmp_path):
    monkeypatch.setattr(workbook, "EXCEL_MAX_ROWS", 6)
    book = workbook._Book()
    book.table("Full", ["Page", "Severity"], iter([[f"u{i}", "High"] for i in range(5)]))
    book.contents("T", "x", {})
    path = book.save()
    try:
        wb = openpyxl.load_workbook(path)
        assert wb.sheetnames == ["Contents", "Full"]
        assert wb["Full"].auto_filter.ref == "A1:B6" and wb["Full"].max_row == 6        # the old code dropped this filter
        assert not any("Excel stops" in str(c.value) for row in wb["Full"].iter_rows() for c in row)
    finally:
        os.unlink(path)


def test_seo_workbook_list_goes_on_over_numbered_sheets(monkeypatch, tmp_path):
    from qc6 import seo_report_render as RR, seo_status as S
    monkeypatch.setattr(RR, "SHEET_MAX_ROWS", 4)            # three data rows a sheet
    cats = [{"label": "Titles", "counts": {s: 0 for s in S.STATES}, "rules": []}]
    pages = [[f"https://example.com/p/{i}", 200, S.PASS] for i in range(7)]
    summ = {"check": {"id": 5, "kind": "coverage", "status": "completed", "started_at": "2026-12-22T15:59:00+00:00",
                      "finished_at": "2026-12-22T16:15:00+00:00", "score": 43.4, "spot": False, "record": {"whole": True}},
            "coverage": {"recorded": True, "pages": 7, "pages_with_answer": 7, "pages_extracted": 7}, "issue_count": 0,
            "totals": {s: 0 for s in S.STATES}, "categories": cats, "issues": [], "top_issues": [], "pages": pages}
    path = str(tmp_path / "seo.xlsx")
    RR.write_xlsx(path, {"name": "Site"}, summ, str(tmp_path / "none.db"))
    wb = openpyxl.load_workbook(path)
    assert [n for n in wb.sheetnames if n.startswith("Pages")] == ["Pages", "Pages_2", "Pages_3"]
    got = []
    for name in ("Pages", "Pages_2", "Pages_3"):
        rows = [list(r) for r in wb[name].iter_rows(values_only=True)]
        assert rows[0][0] == "Page" and len(rows) - 1 <= 3
        got += [r[0] for r in rows[1:]]
    assert got == [p[0] for p in pages]
    notes = [list(r) for r in wb["Summary"].iter_rows(values_only=True) if r[0] == "Pages: sheets"]
    assert notes and "7 rows over 3 sheets (Pages, Pages_2, Pages_3)" in notes[0][1] and "nothing is left out" in notes[0][1]


def test_full_workbook_page_rows_reconcile_with_findings_and_csv(pg_pool, monkeypatch):
    """Findings in the database = page rows over every 'QC Problem Pages' sheet = page rows of the CSV export."""
    from qc6 import export as ex, services
    from qc6.workers import analysis
    from qc6.workers.analysis import Item

    async def go():
        pool = await pg_pool()
        ws = (await services.create_workspace(pool, "Rows Co", "r@rows.test", "Rae"))["workspace_id"]
        base = "https://rows.example"
        sid = await services.create_site(pool, ws, "rows", base)
        rid = await services.start_run(pool, sid, "coverage", {})
        items = [Item("TITLE_MISSING", f"{base}/p/{i}", "coverage") for i in range(23)]
        items += [Item("H1_MISSING", f"{base}/p/{i}", "coverage") for i in range(14)]
        await analysis.apply(pool, rid, sid, items)
        await pool.execute("UPDATE runs SET status = 'completed', finished_at = now() WHERE id = $1", rid)
        site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
        n_find = await pool.fetchval("SELECT count(*) FROM findings WHERE run_id = $1", rid)
        assert not os.path.exists(workbook.db_path(rid))
        monkeypatch.setattr(workbook, "EXCEL_MAX_ROWS", 11)     # ten page rows a sheet: 37 rows -> 4 sheets
        path = await ex.workbook_file(pool, site, rid)
        csv_text = b"".join([c async for c in ex.csv_stream(pool, site, rid)]).decode("utf-8-sig")
        await pool.close()
        return n_find, path, csv_text

    n_find, path, csv_text = asyncio.run(go())
    try:
        wb = openpyxl.load_workbook(path, read_only=True)
        names = [n for n in wb.sheetnames if n.startswith("QC Problem Pages")]
        assert names == ["QC Problem Pages", "QC Problem Pages_2", "QC Problem Pages_3", "QC Problem Pages_4"]
        in_book = [r for n in names for r in list(wb[n].iter_rows(values_only=True))[1:]]
        contents = [r for r in wb["Contents"].iter_rows(values_only=True)]
        wb.close()
    finally:
        os.unlink(path)
    rows = list(csv.reader(io.StringIO(csv_text)))
    head = next(i for i, r in enumerate(rows) if r and r[0] == ex.DETAIL_HEADER[0] and len(r) == len(ex.DETAIL_HEADER))
    in_csv = [r for r in rows[head + 1:] if r]
    assert n_find == 37 and len(in_book) == 37 and len(in_csv) == 37
    assert sorted(r[0] for r in in_book) == sorted(r[0] for r in in_csv)    # the same pages in both
    part_rows = {r[0]: r[2] for r in contents if r and r[0] in names}
    assert part_rows == {"QC Problem Pages": 10, "QC Problem Pages_2": 10, "QC Problem Pages_3": 10, "QC Problem Pages_4": 7}
