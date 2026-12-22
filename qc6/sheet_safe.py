"""Spreadsheet-safe cells for every CSV and Excel file QC writes (SEC-1B: SEC-02, SEC-03).

Text that a spreadsheet would read as a formula (= + - @, or a tab / carriage return / line feed in front) comes from
pages QC crawled, server logs, Search Console queries and uploads, so anyone on the internet can put it there. When
someone opens the export, Excel / LibreOffice / Google Sheets would run it (HYPERLINK phishing, WEBSERVICE data leaks).

- CSV: such text gets a leading apostrophe, the OWASP-recommended neutralisation that spreadsheets show as plain text.
  Also when spaces come first (owner decision D3): some spreadsheet apps trim them on import.
- XLSX (openpyxl): a string cell is stored with the string type, so it is never a formula; the text is unchanged.
  (The xlsxwriter books already set strings_to_formulas=False.)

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
