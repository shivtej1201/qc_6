"""Phase 3.3: the shared Excel presentation (qc6/xlsx_style.py) and how each workbook uses it.

D1 tests build small workbooks with each library through the adapters and read the result back with openpyxl and from
the XML; the workbook tests further down build the real reports from the existing fixtures."""
import re
import zipfile
from datetime import datetime, timezone

import openpyxl
import pytest

from qc6 import sheet_dates, xlsx_style as X


# ------------------------------------------------------------------ D1: tokens and pure helpers
def test_tokens_are_defined_once_and_reuse_the_product_ink_and_date_format():
    assert X.INK == "#14202A" and X.HEAD_FILL == "#E6ECEF" and X.LINE == "#D3DCE1"
    assert X.DATE == sheet_dates.DATE_FORMAT == 'dd mmm yyyy hh:mm "UTC"'
    assert X.COUNT == "#,##0"
    assert X.LINK_MAX_ROWS == 10_000 and X.EXCEL_LINK_LIMIT == 65_530
    assert set(X.SEVERITY) == {"Critical", "High", "Medium", "Low", "Info"}
    assert set(X.SEO_STATE) == {"Fail", "Warning", "Pass", "Not tested", "Not applicable"}
    assert set(X.PRIORITY) == {"P1 - Critical", "P2 - High", "P3 - Medium", "P4 - Low"}


@pytest.mark.parametrize("header", ["Status", "First status", "found_url_status", "HTTP status", "Answer", "#", "Sr.no",
                                    "Problem no.", "Sitemap #", "Check", "Check ID", "source_page_status"])
def test_codes_and_identifiers_keep_the_plain_format(header):
    assert X.plain_int(header) and X.number_format(header, 404) is None


@pytest.mark.parametrize("header", ["Pages", "Affected pages", "Occurrences", "Different URLs", "Found on (pages)",
                                    "Pages Checked", "Unique URLs", "found_on_pages", "Relationships Extracted", "Value"])
def test_counts_get_the_thousands_format_and_stay_integers(header):
    assert X.number_format(header, 10000) == X.COUNT


def test_only_integers_are_formatted_not_decimals_text_or_booleans():
    assert X.number_format("Pages", 4.9) is None
    assert X.number_format("Pages", "10000") is None
    assert X.number_format("Pages", True) is None
    assert X.number_format("Pages", None) is None


def test_widths_for_every_column_keep_given_ones_and_cap_at_the_maximum():
    w = X.widths_for(["URL", "Status", "What to do", "Pages", "Started (UTC)", "Something"], [70])
    assert w == [70, X.WIDTH["short"], X.WIDTH["prose"], X.WIDTH["short"], X.WIDTH["date"], X.WIDTH["text"]]
    assert X.widths_for(["Ticket text"], [120]) == [X.MAX_WIDTH]


def test_link_targets_are_only_http_addresses_excel_accepts():
    assert X.link_target("https://example.com/a?b=1") == "https://example.com/a?b=1"
    assert X.link_target("http://example.com/") == "http://example.com/"
    for bad in ("javascript:alert(1)", "ftp://x", "/relative", "mailto:a@b", "=HYPERLINK(\"http://x\")", "https://a b",
                "https://x\n", "https://" + "a" * 2100, None, 5):
        assert X.link_target(bad) is None


def test_link_column_is_the_first_address_column():
    assert X.link_column(["#", "Page", "Page type", "Detail"]) == 1
    assert X.link_column(["Template", "Pages", "Median KB"]) is None
    assert X.link_column(["source_page_url", "found_url"]) == 0


@pytest.mark.parametrize("n,small", [(0, True), (1, True), (9_999, True), (10_000, True), (10_001, False)])
def test_peek_decides_per_sheet_at_the_owner_threshold(n, small):
    head, rest, is_small = X.peek(([i] for i in range(n)))
    assert is_small is small
    assert len(head) + sum(1 for _ in rest) == n                  # nothing lost either way
    assert len(head) <= X.LINK_MAX_ROWS + 1                       # bounded memory


def test_properties_name_the_site_and_check():
    p = X.properties("QC report", "example.com", 7, "Full audit")
    assert p["title"] == "QC report" and p["author"] == "QC V6" and p["subject"] == "example.com · check #7"
    assert "check 7" in p["keywords"] and "Full audit" in p["keywords"]
    assert X.properties("T")["subject"] == ""


def test_col_letter():
    assert [X.col_letter(i) for i in (0, 25, 26, 51, 701, 702)] == ["A", "Z", "AA", "AZ", "ZZ", "AAA"]


# ------------------------------------------------------------------ D1: XlsxWriter adapter
def _xw_book(tmp_path, rows, link=True):
    import xlsxwriter
    path = str(tmp_path / "xw.xlsx")
    wb = xlsxwriter.Workbook(path, {"constant_memory": True, "strings_to_urls": False, "strings_to_formulas": False})
    st = X.XwStyle(wb)
    st.set_properties(X.properties("Test book", "example.com", 3, "Test"))
    ws = wb.add_worksheet("Data")
    header = ["URL", "Status", "Pages", "Severity", "Checked (UTC)"]
    st.list_sheet(ws, header, [70])
    links = 0
    for r, row in enumerate(rows, 1):
        for c, v in enumerate(row):
            if c == 4:
                (ws.write_datetime if isinstance(v, datetime) else ws.write_number)(r, c, v, st.date)
            else:
                links += st.write_value(ws, r, c, header[c], v, link=link and c == 0)
    st.autofilter(ws, 0, len(rows), len(header))
    st.rules(ws, 1, len(rows), 3, X.SEVERITY)
    e = wb.add_worksheet("Empty")
    st.list_sheet(e, ["Page", "Verdict"])
    st.empty_state(e, 1, "No canonical problems were found in this check.")
    st.autofilter(e, 0, 0, 2)
    wb.close()
    return path, links


def test_xlsxwriter_adapter_writes_the_shared_look_and_keeps_types(tmp_path):
    when = datetime(2026, 12, 23, 9, 18, tzinfo=timezone.utc)
    path, links = _xw_book(tmp_path, [["https://example.com/a", 404, 12345, "high", sheet_dates.to_excel(when)],
                                      ["not a url", 200, 3, "Low", sheet_dates.to_excel(when)]])
    assert links == 1
    wb = openpyxl.load_workbook(path)
    ws = wb["Data"]
    h = ws["A1"]
    assert h.font.b and h.font.name == "Calibri" and h.font.sz == 10 and h.font.color.rgb.endswith("14202A")
    assert h.fill.fgColor.rgb.endswith("E6ECEF") and h.border.bottom.style == "medium" and h.alignment.wrap_text
    assert ws.row_dimensions[1].height == X.HEADER_HEIGHT
    assert ws.freeze_panes == "A2" and ws.auto_filter.ref == "A1:E3"
    assert ws["B2"].value == 404 and ws["B2"].data_type == "n" and ws["B2"].number_format == "General"   # status stays a code
    assert ws["C2"].value == 12345 and ws["C2"].number_format == X.COUNT                                   # count, still a number
    assert isinstance(ws["E2"].value, datetime) and ws["E2"].number_format == X.DATE                        # date cell
    assert ws["A2"].hyperlink.target == "https://example.com/a" and ws["A2"].value == "https://example.com/a"
    assert ws["A3"].hyperlink is None and ws["A3"].value == "not a url"
    got = [ws.column_dimensions[c].width for c in "ABCDE"]           # XlsxWriter stores Excel's padded widths
    assert all(abs(g - w) <= 1 for g, w in zip(got, [70, 14, 14, 14, 20])), got
    assert ws.page_setup.orientation == "landscape" and ws.print_title_rows == "$1:$1"
    rules = [r for rng in ws.conditional_formatting for r in rng.rules]
    assert sorted(r.formula[0] for r in rules) == sorted(f'"{w}"' for w in X.SEVERITY)
    assert {str(rng.sqref) for rng in ws.conditional_formatting} == {"D2:D3"}                            # populated rows only
    e = wb["Empty"]
    assert e["A2"].value == "No canonical problems were found in this check." and e["A2"].font.i
    assert e.auto_filter.ref is None                                                                   # no filter without rows
    assert wb.properties.title == "Test book" and wb.properties.creator == "QC V6"
    assert wb.properties.subject == "example.com · check #3"


def test_xlsxwriter_formats_are_created_once_per_workbook(tmp_path):
    path, _ = _xw_book(tmp_path, [["https://example.com/%d" % i, 200, i, "Medium", 46000.5] for i in range(300)])
    styles = zipfile.ZipFile(path).read("xl/styles.xml").decode()
    assert int(re.search(r'<cellXfs count="(\d+)"', styles).group(1)) < 15


# ------------------------------------------------------------------ D1: openpyxl adapter
def _op_book(tmp_path):
    wb = openpyxl.Workbook(write_only=True)
    st = X.OpStyle()
    st.set_properties(wb, X.properties("Op book", "example.com", 4, "Test"))
    ws = wb.create_sheet("Data")
    header = ["Page", "Answer", "Pages", "Priority"]
    st.list_sheet(ws, header, [80])
    rows = [["https://example.com/p", 200, 10000, "P2 - High"], ["https://example.com/q", 404, 7, "P4 - Low"]]
    for r in rows:
        ws.append([st.link_cell(ws, r[0], target=X.link_target(r[0])), r[1], st.count_cell(ws, r[2]), r[3]])
    st.autofilter(ws, len(header), len(rows))
    st.rules(ws, 3, 2, len(rows) + 1, X.PRIORITY)
    c = wb.create_sheet("Contents")
    c.append([st.link_cell(c, "Data", location="'Data'!A1")])
    c.append([st.note_cell(c, "Nothing else.")])
    wb._sheets.insert(0, wb._sheets.pop())
    path = str(tmp_path / "op.xlsx")
    wb.save(path)
    return path


def test_openpyxl_adapter_matches_the_xlsxwriter_header_and_keeps_types(tmp_path):
    wb = openpyxl.load_workbook(_op_book(tmp_path))
    assert wb.sheetnames == ["Contents", "Data"]
    ws = wb["Data"]
    h = ws["A1"]
    assert h.font.b and h.font.name == "Calibri" and h.font.sz == 10 and h.font.color.rgb.endswith("14202A")
    assert h.fill.fgColor.rgb.endswith("E6ECEF") and h.border.bottom.style == "medium" and h.alignment.wrap_text
    assert ws.freeze_panes == "A2" and ws.auto_filter.ref == "A1:D3"
    assert ws["B2"].value == 200 and ws["B2"].number_format == "General"
    assert ws["C2"].value == 10000 and ws["C2"].number_format == X.COUNT
    assert ws["A2"].hyperlink.target == "https://example.com/p" and ws["A2"].value == "https://example.com/p"
    assert round(ws.column_dimensions["A"].width) == 80 and round(ws.column_dimensions["D"].width) == X.WIDTH["short"]
    assert {str(r.sqref) for r in ws.conditional_formatting} == {"D2:D3"}
    assert ws.page_setup.orientation == "landscape" and ws.print_title_rows == "$1:$1"
    c = wb["Contents"]
    assert c["A1"].hyperlink.location == "'Data'!A1" and c["A2"].font.i
    assert wb.properties.title == "Op book" and wb.properties.creator == "QC V6"


def test_both_adapters_emit_the_same_header_style(tmp_path):
    xw, _ = _xw_book(tmp_path, [["https://example.com/", 200, 1, "Low", 46000.0]])
    a = openpyxl.load_workbook(xw)["Data"]["A1"]
    b = openpyxl.load_workbook(_op_book(tmp_path))["Data"]["A1"]
    key = lambda c: (c.font.b, c.font.name, c.font.sz, c.font.color.rgb[-6:], c.fill.fgColor.rgb[-6:],    # noqa: E731
                     c.border.bottom.style, c.border.bottom.color.rgb[-6:], c.alignment.wrap_text, c.alignment.vertical)
    assert key(a) == key(b)
