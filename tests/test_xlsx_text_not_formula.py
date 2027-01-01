"""Crawled text shaped like "{=...}" is saved as text in every Excel file QC writes, never as a live formula.

XlsxWriter's write() turns "{=...}" into an array formula even with strings_to_formulas off (that option only covers
text starting with "="). Any page can put such text in its title, headings or alt text, so before this fix a report
could open with a working HYPERLINK / WEBSERVICE formula in it. See qc6/sheet_safe.py.
"""
import ast
import asyncio
import io
import os
import re
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from qc6 import sheet_safe

ARRAY = '{=HYPERLINK("http://evil.test/a","click")}'
PLAIN = '=HYPERLINK("http://evil.test/b","click")'
QC6 = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "qc6")


def _sheets(data: bytes):
    """(member name, xml) of every worksheet in an xlsx, given its bytes."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return [(n, z.read(n).decode("utf-8")) for n in z.namelist() if n.startswith("xl/worksheets/sheet")]


def _formulas(data: bytes):
    return [(n, f) for n, x in _sheets(data) for f in re.findall(r"<f\b[^>]*>(.*?)</f>", x, re.S)]


def _text(data: bytes) -> str:
    """All text of an xlsx: inline strings and the shared-string table, unescaped enough to find the payloads."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        parts = [z.read(n).decode("utf-8") for n in z.namelist()
                 if n.startswith("xl/worksheets/sheet") or n == "xl/sharedStrings.xml"]
    return "".join(parts).replace("&quot;", '"').replace("&amp;", "&")


# ------------------------------------------------------------------ the guard itself, on every write path
def test_every_write_path_stores_formula_shaped_text_as_text(tmp_path):
    p = str(tmp_path / "t.xlsx")
    wb = sheet_safe.xlsx_workbook(p, {"constant_memory": False, "strings_to_formulas": True})   # forced off
    ws = wb.add_worksheet("S")
    ws.write(0, 0, ARRAY)
    ws.write(0, 1, PLAIN)
    ws.write_row(1, 0, [ARRAY, 7, "{not a formula}", ""])
    ws.write_column(2, 5, [ARRAY, 1.5])
    ws.merge_range(5, 0, 5, 2, ARRAY)
    ws.add_table(7, 0, 8, 1, {"data": [[ARRAY, 3]], "columns": [{"header": "a"}, {"header": "b"}]})
    wb.add_worksheet("Second").write(0, 0, ARRAY)                  # a sheet added later is guarded too
    wb.close()
    data = open(p, "rb").read()
    assert _formulas(data) == []
    import openpyxl
    book = openpyxl.load_workbook(p)
    s = book["S"]
    assert [s["A1"].value, s["B1"].value, s["A2"].value, s["B2"].value, s["C2"].value] == [ARRAY, PLAIN, ARRAY, 7, "{not a formula}"]
    assert s["A1"].data_type == "s" and s["F3"].value == ARRAY and s["F4"].value == 1.5
    assert s["A6"].value == ARRAY and s["A9"].value == ARRAY and s["B9"].value == 3
    assert book["Second"]["A1"].value == ARRAY


def test_plain_xlsxwriter_would_have_made_a_formula(tmp_path):
    """The reason for the guard: without it, the same write is a live array formula."""
    import xlsxwriter
    p = str(tmp_path / "raw.xlsx")
    wb = xlsxwriter.Workbook(p, {"strings_to_formulas": False})
    wb.add_worksheet().write(0, 0, ARRAY)
    wb.close()
    assert _formulas(open(p, "rb").read()) == [("xl/worksheets/sheet1.xml", 'HYPERLINK("http://evil.test/a","click")')]


def test_no_xlsxwriter_book_in_qc6_skips_the_guard():
    raw = []
    for root, _, files in os.walk(QC6):
        for fn in files:
            if not fn.endswith(".py"):
                continue
            path = os.path.join(root, fn)
            rel = os.path.relpath(path, QC6).replace(os.sep, "/")
            for node in ast.walk(ast.parse(open(path, encoding="utf-8").read())):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "Workbook" \
                        and isinstance(node.func.value, ast.Name) and node.func.value.id == "xlsxwriter":
                    raw.append((rel, node.lineno))
    assert [r for r in raw if r[0] != "sheet_safe.py"] == [], "use sheet_safe.xlsx_workbook"


# ------------------------------------------------------------------ a real check of pages carrying the payloads
PAGE = ('<!doctype html><html lang="en"><head><title>{t}</title><meta name="description" content="{d}">'
        '<link rel="canonical" href="{c}"></head><body><main><h1>{h}</h1><p>Some text for the page body.</p>'
        '<img src="/img.png" alt="{a}"><a href="/p/2">{a}</a></main></body></html>')


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")


class _Site:
    def __init__(self):
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.startswith("/p/"):
                    body = PAGE.format(t=_esc(ARRAY), d=_esc(ARRAY), h=_esc(PLAIN), a=_esc(ARRAY),
                                       c=f"{outer.base}{self.path}").encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                elif self.path == "/img.png":
                    body = b"\x89PNG\r\n\x1a\n"
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                else:
                    body = b"not found"
                    self.send_response(404)
                    self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture(scope="module")
def books(migrated, tmp_path_factory):
    """Every per-check workbook of one real check, as {name: bytes}; report-package books as pkg/<member>."""
    import asyncpg
    from qc6 import export as ex
    from qc6 import host_audit, report_package, services, smt_report
    from qc6 import seo_report as SR
    from qc6 import seo_report_render as RR
    from qc6.db.pool import _init
    from qc6.settings import settings
    from qc6.workers.runner import execute_run
    settings.data_dir = str(tmp_path_factory.mktemp("xtext"))
    tmp = str(tmp_path_factory.mktemp("xtext-out"))
    site = _Site()

    async def go():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        try:
            ws = await services.create_workspace(pool, "Text Co", "t@text.test", "Tara")
            sid = await services.create_site(pool, ws["workspace_id"], "Text", site.base, {"rate_rps": 40})
            rid = await services.start_run(pool, sid, "coverage", {"urls": [f"{site.base}/p/{i}" for i in range(3)],
                                                                   "images": False})
            await execute_run(pool, rid)
            s = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
            run = dict(await pool.fetchrow("SELECT * FROM runs WHERE id = $1", rid))
            paths = {"management": await smt_report.report_file(pool, s, rid),
                     "workbook": await ex.workbook_file(pool, s, rid),
                     "one_sheet": await ex.xlsx_file(pool, s, rid),
                     "non_domain": os.path.join(tmp, "nd.xlsx"), "seo": os.path.join(tmp, "seo.xlsx")}
            templates = {r["url"]: r["name"] for r in await pool.fetch(
                "SELECT p.url, t.name FROM pages p LEFT JOIN templates t ON t.id = p.template_id WHERE p.run_id = $1", rid)}
            await asyncio.to_thread(host_audit.write_report, rid, s, templates, paths["non_domain"])
            await asyncio.to_thread(RR.write_xlsx, paths["seo"], s, await SR.summary(pool, run, detail=True), SR.db_path(rid))
            pkg = await report_package.build_for_run(pool, rid, s)
            out = {k: open(p, "rb").read() for k, p in paths.items()}
            with zipfile.ZipFile(pkg["path"]) as z:
                for n in z.namelist():
                    if n.endswith(".xlsx"):
                        out["pkg/" + n] = z.read(n)
            return out
        finally:
            await pool.close()
    try:
        yield asyncio.run(go())
    finally:
        site.close()


def test_the_payloads_reached_the_reports(books):
    """So the next test is not passing on empty sheets: the crawled title is in the main reports, as text."""
    for name in ("workbook", "one_sheet"):
        assert ARRAY in _text(books[name]), name
    assert any(ARRAY in _text(b) for b in books.values())


def test_no_workbook_of_the_check_holds_a_formula(books):
    found = {name: _formulas(b) for name, b in books.items()}
    assert {k: v for k, v in found.items() if v} == {}
