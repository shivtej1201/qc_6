"""Shared Excel presentation for every workbook QC writes (Phase 3.3, D1).

Two libraries write QC's workbooks and both stay: XlsxWriter (management report, one-sheet report, SEO workbook, the
report package and the non-domain audit, the URL list) and openpyxl in write-only mode (full audit workbook, ticket
attachment). The look is defined once here, as plain tokens, and two small adapters turn the tokens into each library's
objects: `XwStyle` (XlsxWriter formats, created once per workbook) and `OpStyle` (openpyxl fonts, fills and borders,
created once per workbook).

What the helpers do, and what they never do:
- They style the header row, set widths for every column, freeze the header, put a filter over the rows written, add
  print settings, and colour severity and status words with one conditional-format rule per column range.
- Number formats change how a number looks, never what it is: an integer stays an integer cell. Codes and identifiers
  (HTTP statuses, row numbers, check numbers) keep the plain format; decimals keep theirs.
- Text never becomes a formula (SEC-1B): XlsxWriter books keep `strings_to_formulas` off, and openpyxl text cells
  keep going through `sheet_safe` / the writer's own guard.
- Hyperlinks only for http(s) addresses Excel accepts (at most 2,079 characters), only on sheets with at most
  `LINK_MAX_ROWS` data rows (owner decision: 10,000), and never past Excel's 65,530 links per sheet.
- No styling of whole columns or million-row ranges, no per-cell borders on data rows.
"""
from __future__ import annotations

import copy
import os
import re
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from qc6 import sheet_dates

# ------------------------------------------------------------------ tokens
LINK_MAX_ROWS = 10_000          # owner decision 23 Dec 2026: links only on sheets with at most this many data rows
LINK_ENV = "QC6_XLSX_LINK_MAX_ROWS"   # optional override (0 turns links off); clamped to 0..EXCEL_LINK_LIMIT
EXCEL_LINK_LIMIT = 65_530       # Excel's own limit of hyperlinks on one worksheet
URL_MAX_CHARS = 2_079           # the longest address Excel keeps as a hyperlink
MAX_WIDTH = 80
HEADER_HEIGHT = 30

FONT = "Calibri"
SIZE = 10                       # header and title body size; data cells keep the library default
INK = "#14202A"                 # body ink and header text (the product's ink)
MUTED = "#55626C"               # secondary text, empty-state notes
HEAD_FILL = "#E6ECEF"           # header background
LINE = "#D3DCE1"                # borders
TITLE_FILL = INK
TITLE_INK = "#FFFFFF"
LINK_INK = "#1D5578"

# (background, text) pairs
SUCCESS = ("#DCEFE3", "#1B6650")
WARNING = ("#F7EBC6", "#6B4700")
ERROR = ("#F8D7D0", "#8A1F11")
SERIOUS = ("#FBE1CF", "#8A3A0C")
INFO = ("#D6E8F5", "#1D5578")
NEUTRAL = ("#ECEFF1", "#3F4C56")

# The application's own words only (Excel compares text without case, so "high" and "High" both match).
SEVERITY = {"Critical": ERROR, "High": SERIOUS, "Medium": WARNING, "Low": INFO, "Info": NEUTRAL}
PRIORITY = {"P1 - Critical": ERROR, "P2 - High": SERIOUS, "P3 - Medium": WARNING, "P4 - Low": INFO}
SEO_STATE = {"Fail": ERROR, "Warning": WARNING, "Pass": SUCCESS, "Not tested": NEUTRAL, "Not applicable": NEUTRAL}

COUNT = "#,##0"                 # integers that count something
PLAIN = "General"               # codes and identifiers, decimals
PERCENT = "0.0%"                # only for fractions (0.25 -> 25.0%); QC's "%" columns hold 0-100 and stay as written
DATE = sheet_dates.DATE_FORMAT  # dd mmm yyyy hh:mm "UTC" (Phase 3.1); a workbook uses sheet_dates.date_format(): its zone

WIDTH = {"url": 60, "prose": 50, "text": 30, "short": 14, "number": 12, "date": 20}

# Headers whose integers are codes or identifiers, not counts: shown as written (404, 1234), never 1,234.
_PLAIN_INT = re.compile(r"\bstatus\b|\banswer\b|^#$|\bno\.?$|^sr\.?\s?no|\bid\b|\bcheck\b|sitemap #|\bcode\b|\byear\b|\bport\b")
_URL_HEADERS = {"url", "page", "link", "address", "image url", "source page", "example page", "broken link", "broken image",
                "final url", "goes to", "link goes to", "found url (as written)", "page url", "desktop page", "mobile page",
                "canonical target", "target", "file", "image_url", "source_page_url", "page_url", "normalized_url",
                "first_found_on", "example url", "desktop url"}
_PROSE = re.compile(r"what to do|\bfix\b|\bwhy\b|ticket text|detail|explanation|remark|note|recommendation|description|"
                    r"example pages|more example pages|differences|reasons")
_DATE_HEAD = re.compile(r"\(utc\)|checked_at|first found|last seen|\bdate\b|\btime\b \(utc\)")
_SHORT = re.compile(r"status|severity|priority|scope|kind|type|verdict|scored|state|bucket|lang|http|indexable|count|pages|"
                    r"occurrences|urls|redirects|\bkb\b|\bms\b|%|#|length|words|blocks")


def _norm(header: Any) -> str:
    return str(header or "").strip().lower().replace("_", " ")


def plain_int(header: Any) -> bool:
    """True when the integers under this header are codes or identifiers (HTTP status, row number, check number)."""
    return bool(_PLAIN_INT.search(_norm(header)))


_URL_NUMBERED = re.compile(r"^example (page|url)( \d+)?$")


def is_url_header(header: Any) -> bool:
    h = str(header or "").strip().lower()
    return h in _URL_HEADERS or _norm(header) in _URL_HEADERS or bool(_URL_NUMBERED.match(h))


def kind(header: Any) -> str:
    h = _norm(header)
    if is_url_header(header):
        return "url"
    if _DATE_HEAD.search(h):
        return "date"
    if _PROSE.search(h):
        return "prose"
    if _SHORT.search(h):
        return "short"
    return "text"


def widths_for(header: Sequence[Any], given: Optional[Sequence[int]] = None) -> List[float]:
    """A width for every column: the writer's own where it gave one, else one by the column's kind; at most MAX_WIDTH."""
    given = list(given or [])
    return [min(MAX_WIDTH, given[i] if i < len(given) and given[i] else WIDTH[kind(h)]) for i, h in enumerate(header)]


def number_format(header: Any, value: Any) -> Optional[str]:
    """The format a value gets under this header: COUNT for an integer that counts something, None otherwise."""
    if type(value) is int and not plain_int(header):
        return COUNT
    return None


def link_target(value: Any) -> Optional[str]:
    """The address to link, or None: only http(s) text Excel accepts, never anything else."""
    if not isinstance(value, str) or len(value) > URL_MAX_CHARS or not value.startswith(("http://", "https://")):
        return None
    if any(ch in value for ch in ("\r", "\n", "\t", '"', "<", ">", " ")):
        return None
    return value


def link_column(header: Sequence[Any]) -> Optional[int]:
    """The one column of a sheet that gets links (its first address column), or None."""
    for i, h in enumerate(header):
        if is_url_header(h):
            return i
    return None


def discard(wb: Any, path: str) -> None:
    """Writing an XlsxWriter workbook failed: remove what it left on disk, then let the error go on. In constant-memory
    mode each sheet keeps its rows in its own temporary file until close(), so without this both that file and the
    half-written workbook stay in the system temp folder after every failed export (closed first: Windows cannot
    delete an open file)."""
    for ws in wb.worksheets():
        fh, name = getattr(ws, "row_data_fh", None), getattr(ws, "row_data_filename", None)
        if fh is not None:
            try:
                fh.close()
            except OSError:
                pass
        if name:
            _remove(name)
    _remove(path)


def _remove(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def compact(path: str, kind: str) -> Any:
    """Phase 3.4: hand a finished workbook to qc6.xlsx_compact (does nothing unless QC6_XLSX_COMPACT enables kind)."""
    from qc6 import xlsx_compact
    return xlsx_compact.compact(path, kind)


def link_max_rows() -> int:
    """The link threshold: LINK_MAX_ROWS, or the QC6_XLSX_LINK_MAX_ROWS setting when it is a whole number. Never above
    Excel's per-sheet hyperlink limit; 0 means no links."""
    raw = os.environ.get(LINK_ENV, "").strip()
    try:
        n = int(raw) if raw else LINK_MAX_ROWS
    except ValueError:
        n = LINK_MAX_ROWS
    return max(0, min(n, EXCEL_LINK_LIMIT))


def peek(rows: Iterable[Sequence[Any]], limit: Optional[int] = None) -> Tuple[List[Sequence[Any]], Iterator[Sequence[Any]], bool]:
    """Reads at most limit + 1 rows (default: link_max_rows()) to learn whether a streamed sheet is small enough for
    links. Returns (first rows, the rest of the iterator, small). Memory is bounded by limit + 1 rows."""
    limit = link_max_rows() if limit is None else limit
    it = iter(rows)
    if limit <= 0:
        return [], it, False
    head: List[Sequence[Any]] = []
    for r in it:
        head.append(r)
        if len(head) > limit:
            return head, it, False
    return head, it, True


def col_letter(i: int) -> str:
    """0-based column index -> Excel letters."""
    s, i = "", i + 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def properties(title: str, site: str = "", check: Any = None, kind_of: str = "") -> Dict[str, str]:
    """Document properties every workbook carries (title, subject, author, keywords, comments)."""
    subject = " · ".join(x for x in (site, f"check #{check}" if check not in (None, "") else "") if x)
    return {"title": title, "subject": subject, "author": "QC V6", "company": "QC V6",
            "keywords": ", ".join(x for x in ("QC V6", kind_of, f"check {check}" if check not in (None, "") else "") if x),
            "comments": f"Made by QC V6{(' for ' + subject) if subject else ''}."}


# ------------------------------------------------------------------ XlsxWriter adapter
class XwStyle:
    """XlsxWriter formats from the tokens, created once per workbook, and the sheet helpers."""

    def __init__(self, wb: Any) -> None:
        self.wb = wb
        f = wb.add_format
        self.head = f({"bold": True, "font_name": FONT, "font_size": SIZE, "font_color": INK, "bg_color": HEAD_FILL,
                       "bottom": 2, "bottom_color": INK, "text_wrap": True, "valign": "vcenter"})
        self.title = f({"bold": True, "font_name": FONT, "font_size": 14, "font_color": TITLE_INK, "bg_color": TITLE_FILL,
                        "valign": "vcenter", "indent": 1})
        self.subtitle = f({"font_name": FONT, "font_size": SIZE, "font_color": MUTED, "italic": True})
        self.key = f({"bold": True, "font_name": FONT, "font_size": SIZE, "font_color": INK})
        self.note = f({"italic": True, "font_color": MUTED})
        self.count = f({"num_format": COUNT})
        self.date = f({"num_format": sheet_dates.date_format(), "align": "left"})
        self.link = f({"font_color": LINK_INK, "underline": 1})
        self.wrap = f({"text_wrap": True, "valign": "top"})
        self._cf: Dict[Tuple[str, str], Any] = {}

    def cf(self, colours: Tuple[str, str]) -> Any:
        bg, fg = colours
        if (bg, fg) not in self._cf:
            self._cf[(bg, fg)] = self.wb.add_format({"bg_color": bg, "font_color": fg})
        return self._cf[(bg, fg)]

    def set_properties(self, props: Dict[str, str]) -> None:
        self.wb.set_properties(props)

    def list_sheet(self, ws: Any, header: Sequence[Any], widths: Optional[Sequence[int]] = None, row: int = 0,
                   freeze: bool = True) -> List[float]:
        """Header row (shared style), a width for every column, frozen header and print settings. Returns the widths."""
        w = widths_for(header, widths)
        for i, x in enumerate(w):
            ws.set_column(i, i, x)
        ws.set_row(row, HEADER_HEIGHT)
        ws.write_row(row, 0, list(header), self.head)
        if freeze:
            ws.freeze_panes(row + 1, 0)
        self.print_setup(ws, row)
        return w

    @staticmethod
    def print_setup(ws: Any, header_row: Optional[int] = 0) -> None:
        ws.set_landscape()
        ws.fit_to_pages(1, 0)
        if header_row is not None:
            ws.repeat_rows(header_row)
        ws.set_footer("&L&8&A&R&8Page &P of &N")

    @staticmethod
    def autofilter(ws: Any, header_row: int, last_row: int, ncols: int) -> bool:
        """A filter over the header and the rows written; none on a sheet without data rows."""
        if last_row <= header_row or ncols <= 0:
            return False
        ws.autofilter(header_row, 0, last_row, ncols - 1)
        return True

    def empty_state(self, ws: Any, row: int, message: str) -> None:
        ws.write_string(row, 0, message, self.note)

    def rules(self, ws: Any, first: int, last: int, col: int, palette: Dict[str, Tuple[str, str]]) -> int:
        """One 'cell equals' rule per word over the populated rows of one column. Returns the number of rules."""
        if last < first:
            return 0
        for word, colours in palette.items():
            ws.conditional_format(first, col, last, col, {"type": "cell", "criteria": "==", "value": f'"{word}"',
                                                          "format": self.cf(colours)})
        return len(palette)

    def row_writer(self, header: Sequence[Any], link_col: Optional[int] = None, kv: bool = False):
        """A fast writer for one sheet's data rows: decisions per column are made once here, not per cell.
        write(ws, r, values) -> number of hyperlinks written. kv: a key-value list, where each value is formatted by
        the label in its first cell (so 'Check 1234' stays 1234 and 'Pages 10000' shows 10,000)."""
        counts = [None if plain_int(h) else self.count for h in header]
        link_fmt, count_fmt = self.link, self.count

        if kv:
            def write_kv(ws: Any, r: int, values: Sequence[Any]) -> int:
                for i, v in enumerate(values):
                    if i and type(v) is int and not plain_int(values[0]):
                        ws.write_number(r, i, v, count_fmt)
                    else:
                        ws.write(r, i, v)
                return 0
            return write_kv

        # Only two kinds of cell need their own call: an integer in a count column (it carries the COUNT format) and a
        # linkable address in the link column. Which cells those are depends on the values, so it is decided per row:
        # every other cell, including text or blanks in a count column, goes into runs written with one write_row call
        # each. The cells written are exactly those of writing each value on its own (same value, same format), so the
        # sheet is unchanged; what changes is the number of XlsxWriter calls (one write_row per run, not one per cell).
        special = [i for i in range(len(header)) if counts[i] is not None or i == link_col]

        def run(ws: Any, r: int, c: int, values: Sequence[Any]) -> None:
            if ws.write_row(r, c, values):               # write_row stops at a cell it reports (e.g. a string over
                for k, v in enumerate(values):           # Excel's limit): write the run cell by cell, so none is dropped
                    ws.write(r, c + k, v)

        def write(ws: Any, r: int, values: Sequence[Any]) -> int:
            links = 0
            start, m = 0, len(values)
            for i in special:
                if i >= m:
                    break
                v = values[i]
                if i == link_col:
                    target = link_target(v)
                    if target is not None:
                        if i > start:
                            run(ws, r, start, values[start:i])
                        ws.write_url(r, i, target, link_fmt, v)
                        links += 1
                        start = i + 1
                        continue
                if type(v) is int and counts[i] is not None:
                    if i > start:
                        run(ws, r, start, values[start:i])
                    ws.write_number(r, i, v, count_fmt)
                    start = i + 1
            if start < m:
                run(ws, r, start, values[start:] if start else values)
            return links
        return write

    def value_format(self, header: Any, value: Any) -> Any:
        return self.count if number_format(header, value) else None

    def write_value(self, ws: Any, r: int, c: int, header: Any, value: Any, link: bool = False) -> bool:
        """One data cell: integers that count get COUNT, a linkable address gets a hyperlink (its text unchanged).
        Returns True when a hyperlink was written."""
        if link:
            target = link_target(value)
            if target is not None:
                ws.write_url(r, c, target, self.link, value)
                return True
        fmt = self.value_format(header, value)
        if fmt is not None:
            ws.write_number(r, c, value, fmt)
        else:
            ws.write(r, c, value)
        return False


# ------------------------------------------------------------------ openpyxl (write-only) adapter
def _rgb(hex_colour: str) -> str:
    return hex_colour.lstrip("#").upper()


class OpStyle:
    """openpyxl style objects from the tokens, created once per workbook, and helpers for write-only sheets."""

    def __init__(self) -> None:
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        self.head_font = Font(name=FONT, size=SIZE, bold=True, color=_rgb(INK))
        self.head_fill = PatternFill("solid", fgColor=_rgb(HEAD_FILL))
        self.head_border = Border(bottom=Side(style="medium", color=_rgb(INK)))
        self.head_align = Alignment(vertical="center", wrap_text=True)
        self.title_font = Font(name=FONT, size=16, bold=True, color=_rgb(TITLE_INK))
        self.title_fill = PatternFill("solid", fgColor=_rgb(TITLE_FILL))
        self.key_font = Font(name=FONT, size=SIZE, bold=True, color=_rgb(INK))
        self.note_font = Font(italic=True, color=_rgb(MUTED))
        self.link_font = Font(color=_rgb(LINK_INK), underline="single")
        self._styles: Dict[Tuple[int, str], Tuple[Any, Any]] = {}

    def _style(self, ws: Any, key: str) -> Any:
        """The style array of a count or link cell, built once per workbook and copied onto each cell: the same result
        as setting the format on every cell, without the per-cell style lookup (long sheets)."""
        wb = ws.parent
        hit = self._styles.get((id(wb), key))
        if hit is None or hit[0] is not wb:
            from openpyxl.cell import WriteOnlyCell
            t = WriteOnlyCell(ws)
            if key == "count":
                t.number_format = COUNT
            else:
                t.font = self.link_font
            hit = self._styles[(id(wb), key)] = (wb, t._style)
        return hit[1]

    def head_cells(self, ws: Any, values: Sequence[Any]) -> List[Any]:
        from openpyxl.cell import WriteOnlyCell
        out = []
        for v in values:
            c = WriteOnlyCell(ws, value=v)
            c.font, c.fill, c.border, c.alignment = self.head_font, self.head_fill, self.head_border, self.head_align
            out.append(c)
        return out

    def note_cell(self, ws: Any, text: str) -> Any:
        from openpyxl.cell import WriteOnlyCell
        c = WriteOnlyCell(ws, value=text)
        c.font = self.note_font
        return c

    def count_cell(self, ws: Any, value: int) -> Any:
        from openpyxl.cell import WriteOnlyCell
        c = WriteOnlyCell(ws, value=value)
        c._style = copy.copy(self._style(ws, "count"))
        return c

    def link_cell(self, ws: Any, text: str, target: Optional[str] = None, location: Optional[str] = None) -> Any:
        """A hyperlink cell; its text is kept exactly. target = an http(s) address; location = a place in the book."""
        from openpyxl.cell import WriteOnlyCell
        from openpyxl.worksheet.hyperlink import Hyperlink
        c = WriteOnlyCell(ws, value=text)
        c.hyperlink = Hyperlink(ref="", location=location) if location else target
        c._style = copy.copy(self._style(ws, "link"))
        return c

    def list_sheet(self, ws: Any, header: Sequence[Any], widths: Optional[Sequence[int]] = None, freeze: bool = True) -> List[float]:
        """Widths for every column, frozen header, print settings, then the styled header row. Call before any row."""
        w = widths_for(header, widths)
        for i, x in enumerate(w):
            ws.column_dimensions[col_letter(i)].width = x
        if freeze:
            ws.freeze_panes = "A2"
        ws.row_dimensions[1].height = HEADER_HEIGHT
        self.print_setup(ws, repeat_header=True)
        ws.append(self.head_cells(ws, header))
        return w

    @staticmethod
    def print_setup(ws: Any, repeat_header: bool = True) -> None:
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        if repeat_header:
            ws.print_title_rows = "1:1"
        ws.oddFooter.left.text = "&A"
        ws.oddFooter.left.size = 8
        ws.oddFooter.right.text = "Page &P of &N"
        ws.oddFooter.right.size = 8

    @staticmethod
    def autofilter(ws: Any, ncols: int, data_rows: int) -> bool:
        if data_rows <= 0 or ncols <= 0:
            return False
        ws.auto_filter.ref = f"A1:{col_letter(ncols - 1)}{data_rows + 1}"
        return True

    @staticmethod
    def rules(ws: Any, col: int, first_row: int, last_row: int, palette: Dict[str, Tuple[str, str]]) -> int:
        """One 'cell equals' rule per word over the populated rows of one column (1-based rows)."""
        if last_row < first_row:
            return 0
        from openpyxl.formatting.rule import CellIsRule
        from openpyxl.styles import Font, PatternFill
        rng = f"{col_letter(col)}{first_row}:{col_letter(col)}{last_row}"
        for word, (bg, fg) in palette.items():
            ws.conditional_formatting.add(rng, CellIsRule(operator="equal", formula=[f'"{word}"'],
                                                          fill=PatternFill("solid", bgColor=_rgb(bg)), font=Font(color=_rgb(fg))))
        return len(palette)

    @staticmethod
    def set_properties(wb: Any, props: Dict[str, str]) -> None:
        p = wb.properties
        p.title, p.subject, p.creator, p.keywords, p.description = (props.get("title"), props.get("subject"), props.get("author"),
                                                                    props.get("keywords"), props.get("comments"))
