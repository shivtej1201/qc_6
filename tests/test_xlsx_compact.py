"""Phase 3.4: qc6.xlsx_compact drops only implied cell addresses, proves it, and keeps the original on any doubt."""
import hashlib
import os
import re
import zipfile
from datetime import datetime

import openpyxl
import pytest

from qc6 import xlsx_compact as C
from qc6 import xlsx_style as X


def _sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def _facts(path):
    """Everything a reader sees: values, types, number formats, fonts, fills, links, merges, panes, filters, rules,
    charts, sheet names and order, column widths."""
    wb = openpyxl.load_workbook(path)
    out = {"sheets": wb.sheetnames}
    for ws in wb.worksheets:
        cells = []
        for row in ws.iter_rows():
            for c in row:
                if c.value is not None or c.has_style:
                    cells.append((c.coordinate, c.value, type(c.value).__name__, c.number_format, c.font.b, c.font.i,
                                  c.fill.fgColor.rgb, c.hyperlink.target if c.hyperlink else None,
                                  c.hyperlink.location if c.hyperlink else None))
        out[ws.title] = {"cells": cells, "merged": sorted(str(m) for m in ws.merged_cells.ranges),
                         "freeze": ws.freeze_panes, "filter": ws.auto_filter.ref,
                         "rules": sorted(str(r.sqref) for r in ws.conditional_formatting), "charts": len(ws._charts),
                         "widths": {k: v.width for k, v in ws.column_dimensions.items()},
                         "print_titles": ws.print_title_rows}
    return out


def _xw_book(path, constant_memory=True):
    import xlsxwriter
    wb = xlsxwriter.Workbook(path, {"constant_memory": constant_memory, "strings_to_urls": False})
    st = X.XwStyle(wb)
    ws = wb.add_worksheet("Data")
    header = ["URL", "Pages", "Status", "Note", "Checked"]
    st.list_sheet(ws, header, [60, 12, 10, 30, 20])
    write = st.row_writer(header, 0)
    for r in range(1, 40):
        write(ws, r, [f"https://example.com/{r}", r * 1000, 404 if r % 3 else 200, "" if r % 4 else f"=note {r}", None])
        if r % 5 == 0:
            ws.write_datetime(r, 4, datetime(2026, 12, 22, 15, r), st.date)
    ws.write(41, 2, "after a gap row and two blank columns")
    st.autofilter(ws, 0, 39, len(header))
    st.rules(ws, 1, 39, 3, X.SEVERITY)
    ch = wb.add_chart({"type": "bar"})
    ch.add_series({"categories": ["Data", 1, 0, 5, 0], "values": ["Data", 1, 1, 5, 1]})
    ws.insert_chart(1, 7, ch)
    s2 = wb.add_worksheet("Sheet two's")
    if not constant_memory:
        s2.merge_range(0, 0, 0, 3, "merged title", st.title)
    else:
        s2.write(0, 0, "title", st.title)
    s2.write(2, 1, 7)
    s2.write(2, 5, "far")
    wb.close()


def _op_book(path):
    st = X.OpStyle()
    wb = openpyxl.Workbook(write_only=True)
    ws = wb.create_sheet("List")
    st.list_sheet(ws, ["Page", "Pages", "Status"], [60, 12, 10])
    for r in range(30):
        ws.append([st.link_cell(ws, f"https://e.com/{r}", target=f"https://e.com/{r}"), st.count_cell(ws, r * 999),
                   None if r % 2 else 500])
    st.autofilter(ws, 3, 30)
    c = wb.create_sheet("Contents")
    c.append([st.link_cell(c, "Open", location="'List'!A1")])
    wb.save(path)


@pytest.mark.parametrize("raw,kind,want", [("", "seo", False), ("off", "seo", False), ("all", "seo", True),
                                           ("seo,ticket", "ticket", True), ("seo, ticket", "full_audit", False),
                                           ("ON", "management", True)])
def test_setting(monkeypatch, raw, kind, want):
    monkeypatch.setenv(C.SETTING, raw)
    assert C.enabled(kind) is want


def test_off_by_default_leaves_the_file_byte_identical(tmp_path, monkeypatch):
    monkeypatch.delenv(C.SETTING, raising=False)
    p = str(tmp_path / "a.xlsx")
    _xw_book(p)
    before = _sha(p)
    r = C.compact(p, "seo")
    assert not r.applied and "off" in r.reason and _sha(p) == before


@pytest.mark.parametrize("maker", ["xw_constant", "xw_normal", "openpyxl"])
def test_round_trip_keeps_everything_a_reader_sees(tmp_path, monkeypatch, maker):
    monkeypatch.setattr(C, "CHUNK", 97)                  # tiny pieces: rows straddle many piece boundaries
    p = str(tmp_path / "b.xlsx")
    {"xw_constant": lambda: _xw_book(p), "xw_normal": lambda: _xw_book(p, constant_memory=False),
     "openpyxl": lambda: _op_book(p)}[maker]()
    before = _facts(p)
    r = C.compact(p, "x", force=True)
    assert r.applied, r.reason
    assert r.after < r.before and r.dropped > 0 and r.cells >= r.dropped
    assert _facts(p) == before
    with zipfile.ZipFile(p) as z:
        assert z.testzip() is None
        xml = z.read("xl/worksheets/sheet1.xml").decode()
    assert '<c r="A2"' not in xml                       # implied: dropped


def test_addresses_after_a_gap_are_kept(tmp_path):
    p = str(tmp_path / "g.xlsx")
    _xw_book(p)
    assert C.compact(p, "x", force=True).applied
    with zipfile.ZipFile(p) as z:
        xml2 = z.read("xl/worksheets/sheet2.xml").decode()
        xml1 = z.read("xl/worksheets/sheet1.xml").decode()
    assert '<c r="B3"' in xml2 and '<c r="F3"' in xml2   # B after a blank A; F after blank C-E
    assert '<c r="C42"' in xml1                         # first cell of its row is C, not A


def test_a_wrong_rewrite_is_caught_and_the_original_kept(tmp_path, monkeypatch):
    p = str(tmp_path / "w.xlsx")
    _xw_book(p)
    before = _sha(p)
    real = C._Walker._slow_row

    def broken(self, rnum, body):                       # drops an address that is NOT implied (after a gap)
        addrs, new = real(self, rnum, body)
        if self.rewrite:
            new = re.sub(rb'<c r="[A-Z]+[0-9]+"', b"<c", new, count=1)
        return addrs, new
    monkeypatch.setattr(C._Walker, "_slow_row", broken)
    r = C.compact(p, "x", force=True)
    assert not r.applied and "cells differ" in r.reason
    assert _sha(p) == before and not os.path.exists(p + ".compact.tmp")


def test_broken_input_is_kept_and_reported(tmp_path):
    p = str(tmp_path / "bad.xlsx")
    open(p, "wb").write(b"PK\x03\x04 not really a zip")
    r = C.compact(p, "x", force=True)
    assert not r.applied and r.reason.startswith("kept the original") and open(p, "rb").read().startswith(b"PK")
    assert not os.path.exists(p + ".compact.tmp")


def test_second_pass_has_nothing_to_do(tmp_path):
    p = str(tmp_path / "t.xlsx")
    _xw_book(p)
    assert C.compact(p, "x", force=True).applied
    once = _sha(p)
    r = C.compact(p, "x", force=True)
    assert not r.applied and r.reason.startswith("nothing to compact") and _sha(p) == once


def test_writers_compact_only_the_kinds_the_setting_names(tmp_path, monkeypatch):
    from qc6.report_package import _Xlsx

    def build(name, kind):
        p = str(tmp_path / name)
        x = _Xlsx(p, kind=kind)
        x.sheet("U", ["URL", "Pages"], [[f"https://example.com/{i}", i] for i in range(20)], [60])
        x.close()
        with zipfile.ZipFile(p) as z:
            return z.read("xl/worksheets/sheet1.xml").decode()
    monkeypatch.setenv(C.SETTING, "package")
    assert '<c r="B2"' not in build("p.xlsx", "package")
    assert '<c r="B2"' in build("n.xlsx", "non_domain")
    monkeypatch.setenv(C.SETTING, "")
    assert '<c r="B2"' in build("o.xlsx", "package")


def test_result_reports_saving(tmp_path):
    p = str(tmp_path / "s.xlsx")
    _xw_book(p)
    r = C.compact(p, "x", force=True)
    assert r.saved_pct > 0 and r.seconds >= 0 and r.sheets == ["xl/worksheets/sheet1.xml", "xl/worksheets/sheet2.xml"]
