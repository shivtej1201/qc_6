"""Excel structural checks (qc6.xlsx_check): each rule catches the fault it exists for, and QC's own writers pass.

The planted faults are the known causes of Excel's "We found a problem with some content… repair?" prompt that openpyxl
and LibreOffice let through. tests/conftest.py also runs the check on every workbook any test writes."""
import csv
import io
import os
import re
import zipfile
from datetime import datetime

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import export as ex  # noqa: E402
from qc6 import sheet_safe, xlsx_check  # noqa: E402

BASE = "https://site.test"


def _book(tmp_path, **opts) -> bytes:
    import xlsxwriter
    path = tmp_path / "good.xlsx"
    wb = xlsxwriter.Workbook(str(path), {"strings_to_urls": False, **opts})
    ws = wb.add_worksheet("Pages")
    ws.write_row(0, 0, ["URL", "Title", "Checked"])
    ws.write_url(1, 0, f"{BASE}/a", string=f"{BASE}/a")
    ws.write(1, 1, "Ünïcödé · हिन्दी · العربية · 中文 · 🙂")
    ws.write_datetime(1, 2, datetime(2026, 12, 26, 9, 30), wb.add_format({"num_format": "yyyy-mm-dd hh:mm"}))
    ws.write_formula(2, 1, "=COUNTA(A2:A2)")
    ws.merge_range(4, 0, 4, 2, "band")
    ws.autofilter(0, 0, 1, 2)
    ws.freeze_panes(1, 0)
    wb.define_name("PageList", "=Pages!$A$1:$C$2")
    wb.close()
    return path.read_bytes()


def _edit(data: bytes, part: str, fn) -> bytes:
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for info in src.infolist():
            body = src.read(info.filename)
            if info.filename == part:
                body = fn(body.decode("utf-8")).encode("utf-8")
            if body is not None:
                z.writestr(info.filename, body)
    return out.getvalue()


def _drop(data: bytes, part: str) -> bytes:
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for info in src.infolist():
            if info.filename != part:
                z.writestr(info.filename, src.read(info.filename))
    return out.getvalue()


def test_a_well_formed_workbook_passes(tmp_path):
    assert xlsx_check.check(_book(tmp_path)) == []


SHEET = "xl/worksheets/sheet1.xml"
FAULTS = {
    "sheet name over 31 characters": ("xl/workbook.xml", lambda s: s.replace('name="Pages"', 'name="' + "P" * 32 + '"'),
                                      "32 characters"),
    "sheet name with a colon": ("xl/workbook.xml", lambda s: s.replace('name="Pages"', 'name="Pa:ges"'), "contains :"),
    "reserved sheet name": ("xl/workbook.xml", lambda s: s.replace('name="Pages"', 'name="History"'), "reserved"),
    "invalid defined name": ("xl/workbook.xml", lambda s: s.replace('name="PageList"', 'name="A1"'),
                             "not a valid Excel name"),
    "text over 32,767 characters": (SHEET, lambda s: s.replace("</sheetData>", '<row r="7"><c r="A7" t="inlineStr"><is><t>'
                                                               + "x" * 32768 + "</t></is></c></row></sheetData>"),
                                    "32,768 characters"),
    "style index out of range": (SHEET, lambda s: re.sub(r'<c r="B2"( s="\d+")?', '<c r="B2" s="999"', s, count=1), "style 999"),
    "shared string index out of range": (SHEET, lambda s: re.sub(r'(<c r="B2"[^>]*t="s"[^>]*><v>)\d+', r"\g<1>9999", s, count=1),
                                         "shared string 9999"),
    "cells out of order": (SHEET, lambda s: s.replace('<c r="B2"', '<c r="A2"', 1), "repeated or out of order"),
    "cell beyond XFD": (SHEET, lambda s: s.replace('<c r="B2"', '<c r="XFE2"', 1), "outside A1:XFD1048576"),
    "overlapping merges": (SHEET, lambda s: s.replace('<mergeCell ref="A5:C5"/>', '<mergeCell ref="A5:C5"/><mergeCell ref="B5:D6"/>'),
                           "merged ranges overlap"),
    "broken formula": (SHEET, lambda s: s.replace("COUNTA(A2:A2)", "COUNTA((A2:A2)"), "does not parse"),
    "column too wide": (SHEET, lambda s: s.replace("<sheetData", '<cols><col min="1" max="1" width="300" customWidth="1"/></cols><sheetData', 1)
                        if "<cols>" not in s else re.sub(r'width="[\d.]+"', 'width="300"', s, count=1), "300 wide"),
    "date serial out of range": (SHEET, lambda s: re.sub(r'(<c r="C2"[^>]*><v>)[\d.]+', r"\g<1>3000000", s, count=1),
                                 "outside Excel's date range"),
    "invalid autofilter": (SHEET, lambda s: s.replace('<autoFilter ref="A1:C2"', '<autoFilter ref="A1:ZZZZ2"'), "autofilter"),
    "hyperlink address over 2,079 characters": ("xl/worksheets/_rels/sheet1.xml.rels",
                                                lambda s: s.replace(f'Target="{BASE}/a"', f'Target="{BASE}/' + "a" * 2100 + '"'),
                                                "2,079"),
}


@pytest.mark.parametrize("fault", sorted(FAULTS))
def test_each_planted_fault_is_reported(tmp_path, fault):
    part, fn, expect = FAULTS[fault]
    bad = _edit(_book(tmp_path), part, fn)
    found = xlsx_check.check(bad)
    assert any(expect in line for line in found), (fault, found)


def test_package_faults_are_reported(tmp_path):
    good = _book(tmp_path)
    assert any("missing part xl/workbook.xml" in p for p in xlsx_check.check(_drop(good, "xl/workbook.xml")))
    assert any("points at missing part xl/styles.xml" in p for p in xlsx_check.check(_drop(good, "xl/styles.xml")))
    assert xlsx_check.check(b"not a zip")[0].startswith("not a zip package")


def test_the_one_sheet_report_passes_with_hostile_content():
    """Text a crawled page can carry: every script and emoji, right-to-left text, formula look-alikes, control
    characters, 40,000-character values, very long addresses, missing values, dates, big numbers."""
    from qc6.export import DETAIL_HEADER, PROBLEM_HEADER
    hostile = ["=HYPERLINK(\"http://evil.test\",\"x\")", "+1+1", "-2", "@SUM(A1)", "\tTab", " =lead",
               "Ünïcödé · हिन्दी · العربية · עברית · 中文 · 日本語 · 한국어 · 🙂👍🏽", "\u202eRTL override", "bell\x07nul\x00",
               "x" * 40_000, f"{BASE}/" + "p" * 5000, None, "", 2 ** 53, -1.5, datetime(2026, 12, 26, 23, 59, 59)]
    width = len(DETAIL_HEADER)
    rows = [["QC REPORT"], ["Health score", 71], ["Critical problems", 3], ["  pages", 5], [],
            ["PROBLEMS"], list(PROBLEM_HEADER)]
    for i, v in enumerate(hostile):
        rows.append([v if k == i % len(PROBLEM_HEADER) else f"p{i}" for k in range(len(PROBLEM_HEADER))])
    rows += [[], ["PAGES AND PROBLEMS"], list(DETAIL_HEADER)]
    for i, v in enumerate(hostile):
        rows.append([v] * width)
    path = ex._write_xlsx(iter(rows), {"name": "Ünïcödé site · 🙂"}, 1)
    try:
        assert xlsx_check.check(path) == []
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True)
        values = [c for r in wb.active.iter_rows(values_only=True) for c in r if isinstance(c, str)]
        wb.close()
        assert "'=HYPERLINK(\"http://evil.test\",\"x\")" in values         # neutralised text (export.cell), never a formula
        with zipfile.ZipFile(path) as z:
            assert b"<f>" not in z.read("xl/worksheets/sheet1.xml")
        assert any(v.startswith("Ünïcödé · हिन्दी") for v in values)
        assert max(len(v) for v in values) <= xlsx_check.MAX_TEXT
    finally:
        os.unlink(path)


def test_csv_neutralises_every_formula_trigger():
    buf = io.StringIO()
    w = sheet_safe.writer(buf)
    cases = ["=1+1", "+1", "-1", "@SUM(A1)", "\t=1", "\r=1", "\n=1", "  =1", "plain", "Ünïcödé"]
    w.writerow(cases)
    out = next(csv.reader(io.StringIO(buf.getvalue())))
    for given, written in zip(cases, out):
        if given[:1] in sheet_safe.TRIGGERS or given.lstrip()[:1] in sheet_safe.TRIGGERS:
            assert written == "'" + given, (given, written)
        else:
            assert written == given


def test_every_workbook_the_suite_writes_is_checked(tmp_path):
    """tests/conftest.py wraps the writers, and a faulty file is recorded against the test that wrote it."""
    if os.environ.get("QC6_TEST_XLSX_CHECK", "1") == "0":
        pytest.skip("turned off with QC6_TEST_XLSX_CHECK=0")
    import conftest
    import xlsxwriter
    from openpyxl.workbook.workbook import Workbook
    assert xlsxwriter.Workbook.close.__name__ == "checked_close" and Workbook.save.__name__ == "checked_save"
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(_edit(_book(tmp_path), "xl/workbook.xml", lambda s: s.replace('name="Pages"', 'name="History"')))
    conftest._check_written(str(bad), keep=False)
    recorded = conftest._XLSX_PROBLEMS[:]
    conftest._XLSX_PROBLEMS.clear()                   # this test planted the fault itself
    assert recorded and recorded[0][0] == str(bad) and any("reserved" in p for p in recorded[0][1])


def test_the_check_leaves_no_file_open(tmp_path):
    """Windows can't delete a file that is still open: check() must close the workbook, member streams included,
    without waiting for garbage collection (it failed on the Windows runner as WinError 32)."""
    import gc
    path = ex._write_xlsx(iter([["QC REPORT"], ["PROBLEMS"], ["Problem no.", "What's wrong"], [1, "x" * 50]]), {"name": "s"}, 1)
    try:
        was = gc.isenabled()
        gc.disable()
        try:
            assert xlsx_check.check(path) == []
            fd_dir = "/proc/self/fd"
            if os.path.isdir(fd_dir):                          # Linux: no descriptor may still point at the file
                real = os.path.realpath(path)
                assert not [f for f in os.listdir(fd_dir) if os.path.realpath(os.path.join(fd_dir, f)) == real]
            os.replace(path, path + ".moved")                  # Windows refuses this while the file is open
            os.replace(path + ".moved", path)
        finally:
            if was:
                gc.enable()
    finally:
        os.unlink(path)
