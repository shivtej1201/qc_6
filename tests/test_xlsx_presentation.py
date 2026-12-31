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


# ------------------------------------------------------------------ D2-D5 in the real writers
def _cf_words(ws):
    return {r.formula[0].strip('"') for rng in ws.conditional_formatting for r in rng.rules}


def test_package_workbook_shared_look_filters_counts_links_severity_and_properties(tmp_path):
    from qc6.report_package import _Xlsx, _props
    path = str(tmp_path / "Issue_Summary.xlsx")
    x = _Xlsx(path, _props("Issue summary", "example.com", 9))
    rows = [["Missing title", "MISSING_TITLE", "HIGH", "content", 12345, 20000, "Product", "Main"],
            ["Broken link", "BROKEN_LINK", "low", "links", 3, 4, "Home", "Footer"]]
    assert x.sheet("Issues by type", ["Issue", "Rule", "Severity", "Category", "Affected pages", "Occurrences", "Templates",
                                      "Components"], rows, [34, 26, 10]) == 2
    assert x.bar_chart("Issues by type", 0, 4, 2, "Affected pages by issue type", "Affected pages", 9)
    x.sheet("Summary", ["Item", "Value"], [["Check", 1234], ["Pages", 10000]], [30, 20])
    x.sheet("Unique URLs", ["URL", "First status", "Found on (pages)"], [["https://example.com/a", 404, 2500],
                                                                          ["javascript:void(0)", 200, 1]], [70])
    x.sheet("Unique images", ["Image URL", "Status"], [], [70], "No images were found on the pages of this check.")
    x.close()
    wb = openpyxl.load_workbook(path)
    ws = wb["Issues by type"]
    assert ws["A1"].fill.fgColor.rgb.endswith("E6ECEF") and ws.freeze_panes == "A2" and ws.auto_filter.ref == "A1:H3"
    assert ws["E2"].value == 12345 and ws["E2"].number_format == X.COUNT and ws["C2"].value == "HIGH"
    assert _cf_words(ws) == set(X.SEVERITY) and {str(r.sqref) for r in ws.conditional_formatting} == {"C2:C3"}
    assert all(ws.column_dimensions[X.col_letter(i)].width for i in range(8))           # a width for every column
    assert len(ws._charts) == 1
    kv = wb["Summary"]
    assert kv.auto_filter.ref is None                                                    # key/value list: no filter
    assert kv["B2"].value == 1234 and kv["B2"].number_format == "General"                # 'Check' is an identifier
    assert kv["B3"].value == 10000 and kv["B3"].number_format == X.COUNT
    u = wb["Unique URLs"]
    assert u["A2"].hyperlink.target == "https://example.com/a" and u["A3"].hyperlink is None
    assert u["B2"].value == 404 and u["B2"].number_format == "General" and u["C2"].number_format == X.COUNT
    e = wb["Unique images"]
    assert e["A2"].value == "No images were found on the pages of this check." and e["A2"].font.i and e.auto_filter.ref is None
    assert wb.properties.title == "Issue summary - example.com - check #9" and wb.properties.creator == "QC V6"


def test_package_chart_needs_two_rows_of_real_data(tmp_path):
    from qc6.report_package import _Xlsx
    x = _Xlsx(str(tmp_path / "c.xlsx"))
    x.sheet("Issues by type", ["Issue", "Affected pages"], [["Only one", 5]], [20])
    assert x.bar_chart("Issues by type", 0, 1, 1, "t", "a", 3) is False
    assert x.bar_chart("Nope", 0, 1, 5, "t", "a", 3) is False
    x.close()
    assert not [n for n in zipfile.ZipFile(str(tmp_path / "c.xlsx")).namelist() if "chart" in n]


@pytest.mark.parametrize("n,linked", [(1, True), (10_000, True), (10_001, False)])
def test_package_links_follow_the_threshold_per_sheet(tmp_path, n, linked):
    from qc6.report_package import _Xlsx
    path = str(tmp_path / "u.xlsx")
    x = _Xlsx(path)
    x.sheet("Big", ["URL", "Pages"], ([f"https://example.com/{i}", i] for i in range(n)), [60])
    x.sheet("Small", ["URL", "Pages"], [["https://example.com/s", 1]], [60])       # decided per sheet, not per book
    x.close()
    z = zipfile.ZipFile(path)
    names = {re.search(r'name="([^"]+)"', m).group(1): m for m in re.findall(r"<sheet [^>]*/>", z.read("xl/workbook.xml").decode())}
    big = z.read("xl/worksheets/sheet1.xml").decode()
    small = z.read("xl/worksheets/sheet2.xml").decode()
    assert big.count("<hyperlink ") == (n if linked else 0) and small.count("<hyperlink ") == 1
    assert big.count("<row ") == n + 1 and "Big" in names                                # every row written either way
    assert x.links == (n if linked else 0) + 1 <= X.EXCEL_LINK_LIMIT + 1


def _seo_summ(categories, issues=(), pages=()):
    return {"check": {"id": 5, "kind": "coverage", "status": "completed", "started_at": "2026-12-22T15:59:00+00:00",
                      "finished_at": "2026-12-22T16:15:00+00:00", "score": 43.4, "spot": False, "record": {"whole": True}},
            "coverage": {"recorded": True, "pages": len(pages), "pages_with_answer": len(pages), "pages_extracted": len(pages)},
            "issue_count": len(issues), "totals": {s: 0 for s in __import__("qc6.seo_status", fromlist=["S"]).STATES},
            "categories": categories, "issues": list(issues), "top_issues": [], "pages": list(pages)}


def test_seo_workbook_empty_states_tell_not_tested_from_nothing_found(tmp_path):
    import sqlite3
    from qc6 import seo_report_render as RR, seo_status as S
    cats = [{"label": "Titles", "counts": {s: 0 for s in S.STATES}, "rules": []}]
    missing = str(tmp_path / "missing.xlsx")
    RR.write_xlsx(missing, {"name": "Site"}, _seo_summ(cats), str(tmp_path / "no-such.db"))
    wb = openpyxl.load_workbook(missing)
    for name in ("Canonical", "Mobile", "Hreflang"):
        assert wb[name]["A2"].value == RR.NOT_RECORDED and wb[name]["A2"].font.i and wb[name].auto_filter.ref is None
    assert wb["SEO problems"]["A2"].value == "No SEO problems were found in this check."
    assert wb["SEO tags"]["A2"].value.startswith("No HTML page's SEO elements were recorded")         # WI-A sheet
    assert len(wb["Elements"]._charts) == 0                                               # all zero: no chart
    db = str(tmp_path / "coverage.db")
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE qc_seo_relations (job_id TEXT, source_url TEXT, target_url TEXT, kind TEXT, verdict TEXT, data TEXT)")
    c.commit()
    c.close()
    found = str(tmp_path / "found.xlsx")
    RR.write_xlsx(found, {"name": "Site"}, _seo_summ(cats), db)
    wb = openpyxl.load_workbook(found)
    for name, kind in (("Canonical", "canonical"), ("Mobile", "mobile"), ("Hreflang", "hreflang")):
        assert wb[name]["A2"].value == RR.EMPTY_RELATION[kind]
    assert wb.sheetnames == ["Summary", "Elements", "Rules", "SEO problems", "Pages", "SEO tags", "Canonical", "Mobile",
                             "Hreflang"]


def test_seo_workbook_colours_states_and_severity_and_charts_real_counts(tmp_path):
    from qc6 import seo_report_render as RR, seo_status as S
    cats = [{"label": "Titles", "counts": {S.FAIL: 3, S.WARNING: 0, S.NOT_TESTED: 1, S.PASS: 6, S.NOT_APPLICABLE: 0}, "rules": []},
            {"label": "Links", "counts": {S.FAIL: 0, S.WARNING: 2, S.NOT_TESTED: 0, S.PASS: 8, S.NOT_APPLICABLE: 0}, "rules": []}]
    issues = [{"severity": "high", "title": "t", "rule": "R", "category": "Titles", "pages": 12000, "scored": True,
               "recommendation": "", "why": "", "fix_id": 1}]
    pages = [["https://example.com/", 200, S.FAIL, S.PASS], ["https://example.com/b", 404, S.PASS, S.WARNING]]
    path = str(tmp_path / "seo.xlsx")
    RR.write_xlsx(path, {"name": "Site"}, _seo_summ(cats, issues, pages), str(tmp_path / "none.db"))
    wb = openpyxl.load_workbook(path)
    assert len(wb["Elements"]._charts) == 1
    p = wb["Pages"]
    assert _cf_words(p) == set(X.SEO_STATE) and p["B3"].value == 404 and p["B3"].number_format == "General"
    assert p["A2"].hyperlink.target == "https://example.com/"
    sp = wb["SEO problems"]
    assert _cf_words(sp) == set(X.SEVERITY) and sp["E2"].value == 12000 and sp["E2"].number_format == X.COUNT
    s = wb["Summary"]
    vals = {r[0].value: r[1] for r in s.iter_rows(min_row=2)}
    assert vals["Check"].value == 5 and vals["Check"].number_format == "General"
    assert isinstance(vals["Started (UTC)"].value, datetime) and vals["Started (UTC)"].number_format == X.DATE
    assert s.auto_filter.ref is None and s["A1"].fill.fgColor.rgb.endswith("E6ECEF")
    assert wb.properties.title == "SEO workbook - Site - check #5" and wb.properties.creator == "QC V6"


def test_full_audit_book_contents_first_with_working_links(tmp_path):
    from qc6 import workbook as W
    b = W._Book()
    b.key_values("Summary", "URL QC", [("Check ID", "#3")], [("Pages", None), ("Pages checked", 10000)])
    b.table("Broken Links", ["Broken link", "Status", "Found on (pages)", "What to do"],
            [["https://example.com/x", "404 Not Found", 2500, "Fix it"]], [70])
    b.table("QC Problems", ["Problem no.", "Severity", "Pages"], [[1, "High", 3]], [12])
    b.table("Pages Not OK", ["Page", "Status"], [], [80], note_if_empty="Every page answers 200.")
    b.contents("Title", "Sub", W.ABOUT)
    wb = openpyxl.load_workbook(b.save())
    assert wb.sheetnames == ["Contents", "Summary", "Broken Links", "QC Problems", "Pages Not OK"]
    c = wb["Contents"]
    rows = [[x.value for x in r] for r in c.iter_rows(min_row=5)]
    assert [r[0] for r in rows] == ["Summary", "Broken Links", "QC Problems", "Pages Not OK"]
    assert [r[2] for r in rows] == ["—", 1, 1, 0]
    for r in c.iter_rows(min_row=5):
        target = r[3].hyperlink.location
        assert target == f"'{r[0].value}'!A1" and r[0].value in wb.sheetnames           # every link lands on a sheet
    bl = wb["Broken Links"]
    assert bl["A2"].hyperlink.target == "https://example.com/x" and bl["A2"].value == "https://example.com/x"
    assert bl["C2"].value == 2500 and bl["C2"].number_format == X.COUNT and bl.auto_filter.ref == "A1:D2"
    assert bl["A1"].fill.fgColor.rgb.endswith("E6ECEF") and bl.print_title_rows == "$1:$1"
    q = wb["QC Problems"]
    assert q["A2"].value == 1 and q["A2"].number_format == "General" and _cf_words(q) == set(X.SEVERITY)
    s = wb["Summary"]
    assert s["A5"].value == "Pages" and s["B6"].value == 10000 and s["B6"].number_format == X.COUNT
    e = wb["Pages Not OK"]
    assert e["A2"].value == "Every page answers 200." and e["A2"].font.i and e.auto_filter.ref is None


@pytest.mark.parametrize("n,linked", [(3, True), (10_001, False)])
def test_ticket_attachment_frozen_filtered_and_links_by_threshold(tmp_path, n, linked):
    from qc6 import internal_tickets as T
    t = {"ticket_id": "QC-0002", "issue": "i", "priority": "P2 - High", "affected": "x", "type": "Links", "title": "=t",
         "text": "line\n=evil()", "site": "example.com"}
    pairs = [{"page_url": f"https://example.com/p/{i}", "page_type": "P", "detail": "=1+1"} for i in range(n)]
    wb = openpyxl.load_workbook(T.write_attachment(t, [], pairs))
    ws = wb["Affected pages"]
    assert ws.freeze_panes == "A2" and ws.auto_filter.ref == f"A1:D{n + 1}" and ws["A1"].fill.fgColor.rgb.endswith("E6ECEF")
    assert (ws["B2"].hyperlink is not None) is linked and ws["B2"].value == "https://example.com/p/0"
    assert ws["A2"].value == 1 and ws["A2"].number_format == "General"
    assert ws["D2"].value == "=1+1" and ws["D2"].data_type == "s"                        # SEC-1B: text, not a formula
    assert wb["About"]["B6"].value == "=t" and wb["About"]["B6"].data_type == "s"
    assert ws.max_row == n + 1
    assert wb.properties.title == "Ticket QC-0002 attachment - example.com"


def test_url_list_and_one_sheet_and_management_list_sheets(tmp_path):
    from qc6 import export, jobs, smt_report
    wb = openpyxl.load_workbook(jobs.urls_xlsx([[1, "https://example.com/", "sitemap", "2026-12-22"]], "My list"))
    u = wb["URLs"]
    assert u.freeze_panes == "A2" and u.auto_filter.ref == "A1:D2" and u["B2"].hyperlink.target == "https://example.com/"
    assert u["A1"].fill.fgColor.rgb.endswith("E6ECEF") and wb.properties.title == "URL list - My list"
    one = openpyxl.load_workbook(export._write_xlsx([["QC REPORT"], ["Site", "S"]], {"name": "S"}, 4))
    assert one["QC report"].freeze_panes == "B1" and one.properties.creator == "QC V6"
    assert one.properties.subject == "S · check #4"
    import xlsxwriter
    path = str(tmp_path / "m.xlsx")
    xb = xlsxwriter.Workbook(path)
    F = smt_report._formats(xb)
    smt_report._table_sheet(xb.add_worksheet("Problem Links"), F, ["Sr.no", "URL"], [8, 60], iter([[1, "https://example.com/"]]),
                            link_cols=(1,))
    xb.close()
    m = openpyxl.load_workbook(path)["Problem Links"]
    assert m.print_title_rows == "$1:$1" and m.page_setup.orientation == "landscape" and m["B2"].hyperlink is not None


def test_package_book_without_summary_gets_an_about_sheet_last(tmp_path):
    from qc6.report_package import _Xlsx, _props
    path = str(tmp_path / "Page_Weight_Audit.xlsx")
    x = _Xlsx(path, _props("Page weight audit", "example.com", 7))
    x.sheet("Pages", ["Page", "KB"], [["https://example.com/", 12.5]], [60])
    x.sheet("By template", ["Template", "Pages"], [["Product", 12]], [30])
    x.order(["By template"])
    x.close()
    wb = openpyxl.load_workbook(path)
    assert wb.sheetnames == ["By template", "Pages", "About"]                       # sheet 0 unchanged, About last
    a = wb["About"]
    vals = {r[0].value: r[1].value for r in a.iter_rows(min_row=2) if r[0].value}
    assert a["A1"].value == "Page weight audit - example.com - check #7"
    assert vals["Site"] == "example.com" and vals["Check"] == 7 and isinstance(vals["Made (UTC)"], datetime)
    assert [r[1].value for r in a.iter_rows(min_row=8)] == ["By template", "Pages"]
    y = _Xlsx(str(tmp_path / "nd.xlsx"), _props("Non-domain URL audit", "example.com", 7))
    y.sheet("Summary", ["Item", "Value"], [["Check", 7]], [30, 20])
    y.close()
    assert openpyxl.load_workbook(str(tmp_path / "nd.xlsx")).sheetnames == ["Summary"]   # has its own Summary


@pytest.mark.parametrize("raw,want", [("", 10_000), ("0", 0), ("250", 250), ("999999", X.EXCEL_LINK_LIMIT), ("-5", 0),
                                      ("lots", 10_000)])
def test_link_threshold_setting(monkeypatch, raw, want):
    monkeypatch.setenv(X.LINK_ENV, raw)
    assert X.link_max_rows() == want
    head, rest, small = X.peek(iter([[i] for i in range(3)]))
    assert small is (want >= 3) and len(head) + len(list(rest)) == 3                 # rows never lost either way


def test_links_off_by_setting_writes_every_row_without_links(tmp_path, monkeypatch):
    from qc6.report_package import _Xlsx
    monkeypatch.setenv(X.LINK_ENV, "0")
    path = str(tmp_path / "u.xlsx")
    x = _Xlsx(path)
    x.sheet("U", ["URL", "Pages"], [["https://example.com/a", 1], ["https://example.com/b", 2]], [60])
    x.close()
    ws = openpyxl.load_workbook(path)["U"]
    assert [c.value for c in ws["A"]] == ["URL", "https://example.com/a", "https://example.com/b"]
    assert all(c.hyperlink is None for c in ws["A"])


def test_openpyxl_styles_shared_per_workbook_are_correct_in_each_book(tmp_path):
    st = X.OpStyle()
    for k in range(2):                                                                  # one OpStyle, two books
        wb = openpyxl.Workbook(write_only=True)
        ws = wb.create_sheet("S")
        ws.append([st.count_cell(ws, 12345), st.link_cell(ws, "https://e.com/", target="https://e.com/")])
        p = str(tmp_path / f"b{k}.xlsx")
        wb.save(p)
        r = openpyxl.load_workbook(p)["S"]
        assert r["A1"].number_format == X.COUNT and r["B1"].font.u == "single" and r["B1"].hyperlink.target == "https://e.com/"


@pytest.mark.parametrize("header", [["Name", "Pages", "URL", "Status", "Note"], ["Pages"], ["Name", "Note"],
                                    ["URL", "Pages"], ["Name", "Pages"]])
def test_row_writer_runs_write_every_value_in_its_column(tmp_path, header):
    import xlsxwriter
    path = str(tmp_path / "r.xlsx")
    wb = xlsxwriter.Workbook(path, {"constant_memory": True, "strings_to_urls": False})
    st = X.XwStyle(wb)
    ws = wb.add_worksheet("S")
    lc = X.link_column(header)
    write = st.row_writer(header, lc)
    rows = [[f"https://e.com/{k}" if X.is_url_header(h) else (k * 1000 + j if h in ("Pages", "Status") else f"t{k}{j}")
             for j, h in enumerate(header)] + ["extra", 7] for k in range(3)]
    rows.append([None] * len(header))                                                   # blanks stay blank
    rows.append(header[:1] and ["short"])                                               # fewer values than columns
    for r, v in enumerate(rows, start=1):
        write(ws, r, v)
    wb.close()
    got = openpyxl.load_workbook(path)["S"]
    for r, v in enumerate(rows, start=1):
        assert [got.cell(r + 1, j + 1).value for j in range(len(v))] == list(v)
    for j, h in enumerate(header):
        c = got.cell(2, j + 1)
        assert (c.number_format == X.COUNT) is (h == "Pages")
        assert (c.hyperlink is not None) is (j == lc)
