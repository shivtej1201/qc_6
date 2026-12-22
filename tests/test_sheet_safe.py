"""SEC-1B: spreadsheet formula injection (SEC-02, SEC-03). Text a spreadsheet would run as a formula is neutralised in
every CSV QC writes, and the ops ticket workbook stores text as text. Numbers stay numbers; normal text is unchanged."""
import ast
import csv
import io
import os
import sqlite3

import pytest

from qc6 import sheet_safe as S

PAYLOADS = ['=HYPERLINK("http://evil.test","x")', "+cmd|' /C calc'!A0", "-2+3", "@SUM(1+1)", "\t=1+1", "\r=1+1",
            "\n=1+1", "  =1+1", " \t@SUM(1)",
            "\nplain", "\tplain", "\rplain"]           # the control character itself counts, not only what follows it
PLAIN = ["https://shop.test/p?q=1", "Phones | Shop", "a=b", "", "'already quoted", "café — 5 ★"]


@pytest.mark.parametrize("v", PAYLOADS)
def test_formula_text_gets_an_apostrophe(v):
    assert S.csv_cell(v) == "'" + v


@pytest.mark.parametrize("v", PLAIN)
def test_plain_text_is_unchanged(v):
    assert S.csv_cell(v) == v


def test_non_text_values_pass_through():
    assert S.csv_cell(-5) == -5 and S.csv_cell(3.5) == 3.5 and S.csv_cell(0) == 0 and S.csv_cell(True) is True
    assert S.csv_cell(None) == ""


def test_writer_neutralises_every_cell_and_writerows():
    buf = io.StringIO()
    w = S.writer(buf)
    w.writerow(["=1+1", 7, None, "ok"])
    w.writerows([["@x", -1], ["fine", "-y"]])
    rows = list(csv.reader(io.StringIO(buf.getvalue())))
    assert rows == [["'=1+1", "7", "", "ok"], ["'@x", "-1"], ["fine", "'-y"]]


def test_xlsx_row_stores_text_as_text_not_formula(tmp_path):
    import openpyxl
    wb = openpyxl.Workbook(write_only=True)
    ws = wb.create_sheet("S")
    ws.append(S.xlsx_row(ws, ['=HYPERLINK("http://evil.test","x")', 42, None, "plain", "@SUM(1)"]))
    p = str(tmp_path / "x.xlsx")
    wb.save(p)
    row = list(openpyxl.load_workbook(p)["S"].iter_rows())[0]
    assert row[0].data_type == "s" and row[0].value == '=HYPERLINK("http://evil.test","x")'   # text, shown as written
    assert row[1].data_type == "n" and row[1].value == 42
    assert row[3].value == "plain" and row[4].data_type == "s"


# ------------------------------------------------------------------ the writers SEC-03 / SEC-02 named
EVIL = '=HYPERLINK("http://evil.test","click")'


def _rows(path, enc="utf-8-sig"):
    with open(path, encoding=enc, newline="") as f:
        return list(csv.reader(f))


def test_report_package_csv(tmp_path):
    from qc6.report_package import _csv
    p = str(tmp_path / "Pages.csv")
    assert _csv(p, ["url", "title", "words"], [["https://shop.test/", EVIL, 120], ["https://shop.test/a", None, 0]]) == 2
    assert _rows(p) == [["url", "title", "words"], ["https://shop.test/", "'" + EVIL, "120"], ["https://shop.test/a", "", "0"]]


def test_job_url_csv():
    from qc6.jobs import urls_csv
    out = b"".join(urls_csv([[1, "https://shop.test/", "sitemap", "2026-01-01"], [2, "@evil", "=x", ""]])).decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(out)))
    assert rows[1] == ["1", "https://shop.test/", "sitemap", "2026-01-01"]
    assert rows[2] == ["2", "'@evil", "'=x", ""]


def test_html_store_index(tmp_path):
    from qc6.html_store import HtmlStore
    st = HtmlStore(str(tmp_path))
    st("https://shop.test/=x", "=cmd|' /C calc'!A0", 200, "<html></html>")
    st.close()
    rows = _rows(os.path.join(str(tmp_path), "html", "index.csv"), enc="utf-8")
    assert rows[1][0] == "https://shop.test/=x" and rows[1][1] == "'=cmd|' /C calc'!A0" and rows[1][2] == "200"


def test_data_explorer_export(tmp_path, monkeypatch):
    from qc6 import data_explorer as D
    db = str(tmp_path / "run.db")
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE t (url TEXT, title TEXT, n INTEGER)")
    con.execute("INSERT INTO t VALUES ('https://shop.test/', ?, -3)", (EVIL,))
    con.commit()
    con.close()
    monkeypatch.setattr(D, "db_path", lambda run_id: db)
    dest = str(tmp_path / "out.csv")
    assert D.export_csv(1, 'SELECT url, title, n, \'=1+1\' AS "=col" FROM t', dest) == 1
    assert _rows(dest) == [["url", "title", "n", "'=col"], ["https://shop.test/", "'" + EVIL, "-3", "'=1+1"]]


def test_ops_ticket_workbook_keeps_crawled_text_as_text():
    """SEC-02: before the fix, title, template text and crawled detail were saved as live formulas (type 'f')."""
    import openpyxl
    from qc6.internal_tickets import write_attachment
    ticket = {"ticket_id": "QC-1", "issue": "broken-links", "priority": "High", "affected": 1, "type": "Bug",
              "title": EVIL, "text": "Line one\n" + EVIL + "\n@SUM(1)"}
    addrs = [{"subject": "https://shop.test/x", "detail": EVIL, "value": None, "fix_text": "", "pages_affected": 2,
              "example_url": "=example", "page_type": "+product"}]
    pairs = [{"page_url": "https://shop.test/", "subject": "https://shop.test/x", "detail": EVIL}]
    path = write_attachment(ticket, addrs, pairs)
    try:
        wb = openpyxl.load_workbook(path)
        formulas = [(ws.title, c.coordinate, c.value) for ws in wb.worksheets for row in ws.iter_rows() for c in row
                    if c.data_type == "f"]
        assert formulas == [], formulas
        about = {r[0].value: r[1].value for r in wb["About"].iter_rows() if r[0].value}
        assert about["Title"] == EVIL                                    # the text itself is unchanged
        aff = [c.value for c in list(wb["Affected addresses"].iter_rows())[1]]
        assert aff[0] == 1 and aff[2] == EVIL and aff[4] == 2 and aff[5] == "=example"
    finally:
        os.unlink(path)



def test_ops_ticket_workbook_affected_pages_sheet_keeps_text():
    """The other layout (tickets about pages, not addresses): page type and crawled detail stay text too."""
    import openpyxl
    from qc6.internal_tickets import write_attachment
    ticket = {"ticket_id": "QC-2", "issue": "missing-title", "priority": "Low", "affected": 1, "type": "SEO",
              "title": "Missing title", "text": "Pages without a title"}
    addrs = [{"subject": "Missing <title>", "detail": None, "value": None, "fix_text": "", "pages_affected": 1,
              "example_url": None, "page_type": None}]
    pairs = [{"page_url": "https://shop.test/p", "page_type": "=product", "detail": EVIL}]
    path = write_attachment(ticket, addrs, pairs)
    try:
        wb = openpyxl.load_workbook(path)
        assert "Affected pages" in wb.sheetnames
        formulas = [(ws.title, c.coordinate) for ws in wb.worksheets for row in ws.iter_rows() for c in row if c.data_type == "f"]
        assert formulas == [], formulas
        row = [c.value for c in list(wb["Affected pages"].iter_rows())[1]]
        assert row == [1, "https://shop.test/p", "=product", EVIL]
    finally:
        os.unlink(path)


# ------------------------------------------------------------------ no new raw writer (acceptance criterion 6)
QC6 = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "qc6")
# Writers whose every value already goes through an existing escape helper (verified, D4: left as they are), or that
# write only QC's own fixed values.
VERIFIED_HELPERS = {                                                # file: (helper every row uses, raw writers allowed)
    "compare.py": ("_cell", 1), "feed.py": ("_cell", 1), "export.py": ("cell(", 2), "inventory.py": ("_cell", 1),
    "extraction.py": ("_cell", 2),
    "api/app.py": ("_cell(r[\"url\"])", 1),                         # custom JavaScript results CSV
    "host_audit.py": ("sheet_safe.csv_row", 1),
}


def test_every_csv_writer_in_qc6_is_neutralised():
    raw = []
    for root, _, files in os.walk(QC6):
        for fn in files:
            if not fn.endswith(".py"):
                continue
            path = os.path.join(root, fn)
            rel = os.path.relpath(path, QC6).replace(os.sep, "/")
            src = open(path, encoding="utf-8").read()
            for node in ast.walk(ast.parse(src)):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "writer" \
                        and isinstance(node.func.value, ast.Name) and node.func.value.id in ("csv", "_csv"):
                    raw.append((rel, node.lineno))
    unexplained = [(rel, ln) for rel, ln in raw if rel != "sheet_safe.py" and rel not in VERIFIED_HELPERS]
    assert unexplained == [], f"csv.writer without sheet_safe: {unexplained}"
    for rel, (helper, allowed) in VERIFIED_HELPERS.items():         # no extra raw writer, and the helper is used
        assert sum(1 for r, _ in raw if r == rel) <= allowed, (rel, [ln for r, ln in raw if r == rel])
        assert helper in open(os.path.join(QC6, rel), encoding="utf-8").read(), rel
