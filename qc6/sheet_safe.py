"""Spreadsheet-safe cells for every CSV and Excel file QC writes (SEC-1B: SEC-02, SEC-03).

Text that a spreadsheet would read as a formula (= + - @, or a tab / carriage return / line feed in front) comes from
pages QC crawled, server logs, Search Console queries and uploads, so anyone on the internet can put it there. When
someone opens the export, Excel / LibreOffice / Google Sheets would run it (HYPERLINK phishing, WEBSERVICE data leaks).

- CSV: such text gets a leading apostrophe, the OWASP-recommended neutralisation that spreadsheets show as plain text.
  Also when spaces come first (owner decision D3): some spreadsheet apps trim them on import.
- XLSX (openpyxl): a string cell is stored with the string type, so it is never a formula; the text is unchanged.
- XLSX (XlsxWriter): every book is made with `xlsx_workbook`. `strings_to_formulas=False` only covers text starting
  with "="; XlsxWriter's write() still saves text shaped like "{=...}" as a live array formula, whatever the options.
  Each sheet of an `xlsx_workbook` stores that text as text too, unchanged.

Numbers, dates and other non-text values pass through unchanged, so they stay numbers in the spreadsheet.
"""
from __future__ import annotations

import csv
from typing import Any, Iterable, List

TRIGGERS = ("=", "+", "-", "@", "\t", "\r", "\n")


def risky(v: Any) -> bool:
    """True for text a spreadsheet would read as a formula, also after leading whitespace."""
    if not isinstance(v, str) or not v:
        return False
    return v[0] in TRIGGERS or v.lstrip()[:1] in TRIGGERS


def csv_cell(v: Any) -> Any:
    """One CSV value: risky text gets a leading apostrophe; None becomes an empty cell; anything else is unchanged."""
    if v is None:
        return ""
    if risky(v):
        return "'" + v
    return v


def csv_row(values: Iterable[Any]) -> List[Any]:
    return [csv_cell(v) for v in values]


class writer:
    """csv.writer with every value passed through csv_cell (a drop-in for csv.writer(f, ...))."""

    def __init__(self, f: Any, *args: Any, **kw: Any) -> None:
        self._w = csv.writer(f, *args, **kw)

    def writerow(self, row: Iterable[Any]) -> Any:
        return self._w.writerow(csv_row(row))

    def writerows(self, rows: Iterable[Iterable[Any]]) -> None:
        for r in rows:
            self._w.writerow(csv_row(r))


def _text_not_array_formula(ws: Any, row: int, col: int, token: str, *args: Any) -> Any:
    """XlsxWriter write handler for str: "{=...}" is written as a string; anything else goes on to write() as usual."""
    if token.startswith("{=") and token.endswith("}"):
        return ws.write_string(row, col, token, *args)
    return None


def guard_xlsx_sheet(ws: Any) -> Any:
    """Make one XlsxWriter sheet store "{=...}" text as text. Covers write, write_row, write_column, merge_range and
    table data, which all go through write()."""
    ws.add_write_handler(str, _text_not_array_formula)
    return ws


def xlsx_workbook(path: Any, options: Any = None) -> Any:
    """An xlsxwriter.Workbook whose text never becomes a formula: strings_to_formulas is always off, and every sheet
    it adds is guarded. Use it in place of xlsxwriter.Workbook for every book QC writes."""
    import xlsxwriter

    class _Book(xlsxwriter.Workbook):
        def add_worksheet(self, name: Any = None, worksheet_class: Any = None) -> Any:
            return guard_xlsx_sheet(super().add_worksheet(name, worksheet_class))

    opts = dict(options or {})
    opts["strings_to_formulas"] = False
    return _Book(path, opts)


def xlsx_row(ws: Any, values: Iterable[Any]) -> List[Any]:
    """One row for an openpyxl write-only sheet: every text value is a string-typed cell (never a formula), shown
    exactly as written; other values are passed as they are."""
    from openpyxl.cell import WriteOnlyCell
    out: List[Any] = []
    for v in values:
        if isinstance(v, str):
            c = WriteOnlyCell(ws, value=v)
            c.data_type = "s"                        # openpyxl makes "=..." a formula on assignment; force plain text
            out.append(c)
        else:
            out.append(v)
    return out
