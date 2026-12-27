"""Structural check of an .xlsx file against the limits Microsoft Excel enforces (Phase H, Excel validation).

openpyxl and LibreOffice read many files that Excel refuses or "repairs" ("We found a problem with some content…").
This reads the package parts directly, streaming each sheet, and reports what Excel would object to:

- package: the zip opens; [Content_Types].xml, _rels/.rels and xl/workbook.xml exist; every part has a content type;
  every internal relationship points at a part that exists; nothing is duplicated in the zip;
- sheet names: 1-31 characters, none of  [ ] : * ? / \\ , no apostrophe at either end, unique ignoring case, not the
  reserved name History;
- defined names: valid characters, not a cell reference, unique in their scope;
- cells: inside A1:XFD1048576; rows and the cells in each row in ascending order with no repeats; text at most 32,767
  characters; a shared-string index that exists; a style index that exists; formulas that tokenize;
- columns at most 255 wide, rows at most 409 points high;
- merged ranges that do not overlap; a valid autofilter range and frozen-pane cell;
- hyperlinks: at most 65,530 per sheet, each relationship id present, external addresses at most 2,079 characters.

It is evidence that a file is free of these known causes of an Excel repair prompt. It is not a test in Excel: that
still needs Excel itself (docs/implementation/EXCEL_VALIDATION.md has the checklist).

Use: python -m qc6.xlsx_check report.xlsx [more.xlsx …]   (exit status 1 when a problem is found)
The XML is QC's own output; the standard-library parser is used (no external entities are resolved by it)."""
from __future__ import annotations

import io
import posixpath
import re
import sys
import zipfile
from typing import IO, Dict, List, Optional, Set, Tuple, Union
from xml.etree import ElementTree as ET

MAX_ROWS, MAX_COLS = 1_048_576, 16_384
MAX_TEXT = 32_767
MAX_LINKS = 65_530
MAX_URL = 2_079
MAX_COL_WIDTH, MAX_ROW_HEIGHT = 255.0, 409.0
BAD_SHEET_CHARS = set("[]:*?/\\")

M = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"
CT = "{http://schemas.openxmlformats.org/package/2006/content-types}"
REF = re.compile(r"^\$?([A-Z]{1,3})\$?(\d{1,7})$")
CELL_LIKE = re.compile(r"^(?:[A-Za-z]{1,3}\d+|[Rr]\d*[Cc]\d*|[Rr]|[Cc])$")
NAME_OK = re.compile(r"^[A-Za-z_\\][A-Za-z0-9_.\\]*$")

Source = Union[str, bytes, IO[bytes]]


def _col_num(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n


def parse_ref(ref: str) -> Optional[Tuple[int, int]]:
    """'B7' -> (7, 2): row and column, both counted from 1; None when it is not a cell reference."""
    m = REF.match(ref or "")
    return (int(m.group(2)), _col_num(m.group(1))) if m else None


def _in_bounds(rc: Optional[Tuple[int, int]]) -> bool:
    return rc is not None and 1 <= rc[0] <= MAX_ROWS and 1 <= rc[1] <= MAX_COLS


def _range(ref: str) -> Optional[Tuple[int, int, int, int]]:
    parts = (ref or "").split(":")
    a = parse_ref(parts[0])
    b = parse_ref(parts[-1])
    if not (_in_bounds(a) and _in_bounds(b)) or len(parts) > 2:
        return None
    return min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])


def _rels(z: zipfile.ZipFile, part: str) -> Dict[str, Tuple[str, str]]:
    """Relationship id -> (target, mode) for one part; the target is resolved to a zip path for internal ones."""
    d, base = posixpath.split(part)
    name = posixpath.join(d, "_rels", base + ".rels")
    if name not in z.namelist():
        return {}
    out = {}
    for rel in ET.fromstring(z.read(name)).iter(PR + "Relationship"):
        target, mode = rel.get("Target", ""), rel.get("TargetMode", "Internal")
        if mode != "External":
            target = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(d, target))
        out[rel.get("Id", "")] = (target, mode)
    return out


def _text_len(el: ET.Element) -> int:
    return sum(len(t.text or "") for t in el.iter(M + "t"))


def check(source: Source) -> List[str]:
    """Every problem found, as one line each ('' sheet prefix for the package); an empty list means none."""
    if isinstance(source, (bytes, bytearray)):
        source = io.BytesIO(source)
    problems: List[str] = []
    try:
        z = zipfile.ZipFile(source)
    except zipfile.BadZipFile as e:
        return [f"not a zip package: {e}"]
    with z:
        names = z.namelist()
        if len(names) != len(set(names)):
            problems.append("the zip holds the same part twice")
        for req in ("[Content_Types].xml", "_rels/.rels", "xl/workbook.xml"):
            if req not in names:
                problems.append(f"missing part {req}")
        if problems:
            return problems
        ct = ET.fromstring(z.read("[Content_Types].xml"))
        defaults = {d.get("Extension", "").lower() for d in ct.iter(CT + "Default")}
        overrides = {o.get("PartName", "").lstrip("/") for o in ct.iter(CT + "Override")}
        for n in names:
            if not n.endswith("/") and n not in overrides and n.rsplit(".", 1)[-1].lower() not in defaults:
                problems.append(f"part {n} has no content type")
        for n in names:
            if n.endswith(".rels"):
                owner = posixpath.join(posixpath.dirname(posixpath.dirname(n)), posixpath.basename(n)[:-5])
                for rid, (target, mode) in _rels(z, owner).items():
                    if mode != "External" and target not in names:
                        problems.append(f"{n}: relationship {rid} points at missing part {target}")

        xf_count, date_xfs = _styles(z, names, problems)
        sst_count = _shared_strings(z, names, problems)
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        wb_rels = _rels(z, "xl/workbook.xml")
        sheets = list(wb.iter(M + "sheet"))
        if not sheets:
            problems.append("the workbook has no sheets")
        seen: Set[str] = set()
        for s in sheets:
            name = s.get("name", "")
            why = sheet_name_problem(name)
            if why:
                problems.append(f"sheet name {name!r}: {why}")
            if name.lower() in seen:
                problems.append(f"sheet name {name!r} is used twice (names are compared ignoring case)")
            seen.add(name.lower())
        _defined_names(wb, len(sheets), problems)
        for s in sheets:
            target = wb_rels.get(s.get(R + "id", ""), ("", ""))[0]
            if target not in names:
                problems.append(f"sheet {s.get('name')!r}: its part {target!r} is missing")
                continue
            if "worksheets/" in target:
                _sheet(z, target, s.get("name", ""), xf_count, sst_count, date_xfs, problems)
    return problems


def sheet_name_problem(name: str) -> str:
    if not name:
        return "empty"
    if len(name) > 31:
        return f"{len(name)} characters (Excel allows 31)"
    bad = sorted(set(name) & BAD_SHEET_CHARS)
    if bad:
        return f"contains {''.join(bad)}"
    if name[0] == "'" or name[-1] == "'":
        return "starts or ends with an apostrophe"
    if name.lower() == "history":
        return "History is reserved by Excel"
    return ""


def _defined_names(wb: ET.Element, n_sheets: int, problems: List[str]) -> None:
    seen: Set[Tuple[str, str]] = set()
    for dn in wb.iter(M + "definedName"):
        name, scope = dn.get("name", ""), dn.get("localSheetId", "")
        if not name.startswith("_xlnm.") and (not NAME_OK.match(name) or CELL_LIKE.match(name) or parse_ref(name.upper())):
            problems.append(f"defined name {name!r} is not a valid Excel name")
        if scope and not (scope.isdigit() and int(scope) < n_sheets):
            problems.append(f"defined name {name!r} is scoped to a sheet that does not exist")
        if (name.lower(), scope) in seen:
            problems.append(f"defined name {name!r} is defined twice in the same scope")
        seen.add((name.lower(), scope))


BUILTIN_DATE_FMTS = set(range(14, 23)) | {45, 46, 47}


def _is_date_code(code: str) -> bool:
    code = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]', "", code)       # drop quoted text, escapes, colours / conditions
    return bool(re.search(r"[dmyhs]", code, re.I)) and not re.fullmatch(r"[#0.,%E+\-\s@;]*", code)


def _styles(z: zipfile.ZipFile, names: List[str], problems: List[str]) -> Tuple[int, Set[int]]:
    if "xl/styles.xml" not in names:
        return 1, set()
    st = ET.fromstring(z.read("xl/styles.xml"))
    date_fmt_ids = set(BUILTIN_DATE_FMTS)
    for nf in st.iter(M + "numFmt"):
        fid, code = int(nf.get("numFmtId", "0")), nf.get("formatCode", "")
        if fid < 164 and fid not in (5, 6, 7, 8, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 41, 42, 43, 44,
                                     50, 51, 52, 53, 54, 55, 56, 57, 58):
            problems.append(f"styles: custom number format id {fid} is below 164")
        if not code:
            problems.append(f"styles: number format {fid} has no format code")
        if _is_date_code(code):
            date_fmt_ids.add(fid)
    xfs = st.find(M + "cellXfs")
    xf_list = list(xfs) if xfs is not None else []
    date_xfs = {i for i, xf in enumerate(xf_list) if int(xf.get("numFmtId", "0")) in date_fmt_ids}
    return max(len(xf_list), 1), date_xfs


def _iterparse(z: zipfile.ZipFile, part: str):
    """ET.iterparse over one part, closing the part's stream when the loop ends. A part left open keeps the workbook
    file open after the ZipFile is closed, until garbage collection, and Windows can't delete an open file."""
    fh = z.open(part)
    try:
        yield from ET.iterparse(fh)
    finally:
        fh.close()


def _shared_strings(z: zipfile.ZipFile, names: List[str], problems: List[str]) -> int:
    if "xl/sharedStrings.xml" not in names:
        return 0
    n = 0
    for _, el in _iterparse(z, "xl/sharedStrings.xml"):
        if el.tag == M + "si":
            k = _text_len(el)
            if k > MAX_TEXT:
                problems.append(f"shared string {n}: {k:,} characters (Excel allows {MAX_TEXT:,})")
            n += 1
            el.clear()
    return n


def formula_problem(text: str) -> str:
    """Why a formula (as stored, without the leading =) would not parse in Excel, or ''."""
    from openpyxl.formula.tokenizer import Tokenizer
    try:
        Tokenizer("=" + text)
    except Exception as e:  # noqa: BLE001 - any tokenizer error is a broken formula
        return str(e)
    depth, quote = 0, ""
    for ch in text:
        if quote:
            if ch == quote:
                quote = ""                      # a doubled quote reopens at once on the next character: still balanced
        elif ch in "\"'":
            quote = ch
        elif ch in "({":
            depth += 1
        elif ch in ")}":
            depth -= 1
            if depth < 0:
                return "a closing bracket has no opening one"
    if quote:
        return "a quote is not closed"
    return "a bracket is not closed" if depth else ""


def _sheet(z: zipfile.ZipFile, part: str, title: str, xf_count: int, sst_count: int, date_xfs: Set[int],
           problems: List[str]) -> None:
    rels = _rels(z, part)
    p = f"sheet {title!r}"
    last_row, last_col = 0, 0
    merges: List[Tuple[int, int, int, int]] = []
    links = 0
    limit = 50                                    # per-sheet cap on reported cell problems, so a bad file stays readable
    bad = 0

    def cell_problem(msg: str) -> None:
        nonlocal bad
        bad += 1
        if bad <= limit:
            problems.append(f"{p}: {msg}")

    for _, el in _iterparse(z, part):
        tag = el.tag
        if tag == M + "c":
            ref = el.get("r", "")
            rc = parse_ref(ref)
            if rc is None or not _in_bounds(rc):
                cell_problem(f"cell reference {ref!r} is outside A1:XFD1048576")
            else:
                if rc[0] != last_row:
                    if rc[0] < last_row:
                        cell_problem(f"row {rc[0]} comes after row {last_row}")
                    last_row, last_col = rc[0], 0
                if rc[1] <= last_col:
                    cell_problem(f"cell {ref} is repeated or out of order in its row")
                last_col = rc[1]
            s = int(el.get("s", "0"))
            if s >= xf_count:
                cell_problem(f"cell {ref} uses style {s}; the workbook has {xf_count}")
            t = el.get("t", "n")
            v = el.find(M + "v")
            if t == "s" and v is not None:
                i = int(v.text or "-1")
                if not 0 <= i < sst_count:
                    cell_problem(f"cell {ref} points at shared string {i}; there are {sst_count}")
            elif t == "inlineStr":
                k = _text_len(el)
                if k > MAX_TEXT:
                    cell_problem(f"cell {ref}: {k:,} characters (Excel allows {MAX_TEXT:,})")
            elif t == "str" and v is not None and len(v.text or "") > MAX_TEXT:
                cell_problem(f"cell {ref}: formula result of {len(v.text or ''):,} characters")
            if t == "n" and v is not None and v.text and s in date_xfs:
                try:
                    if not -1 < float(v.text) < 2958466:   # 9999-12-31 is serial 2958465
                        cell_problem(f"cell {ref}: date serial {v.text} is outside Excel's date range")
                except ValueError:
                    cell_problem(f"cell {ref}: number {v.text!r} is not a number")
            f = el.find(M + "f")
            if f is not None and f.text:
                why = formula_problem(f.text)
                if why:
                    cell_problem(f"cell {ref}: formula {f.text[:60]!r} does not parse ({why})")
            el.clear()
        elif tag == M + "row":
            ht = el.get("ht")
            if ht and float(ht) > MAX_ROW_HEIGHT:
                cell_problem(f"row {el.get('r')} is {ht} points high (Excel allows 409)")
            el.clear()
        elif tag == M + "col":
            w = el.get("width")
            if w and float(w) > MAX_COL_WIDTH:
                problems.append(f"{p}: column {el.get('min')} is {w} wide (Excel allows 255)")
        elif tag == M + "mergeCell":
            rg = _range(el.get("ref", ""))
            if rg is None:
                problems.append(f"{p}: merged range {el.get('ref')!r} is not valid")
            else:
                merges.append(rg)
        elif tag == M + "autoFilter":
            if _range(el.get("ref", "")) is None:
                problems.append(f"{p}: autofilter range {el.get('ref')!r} is not valid")
        elif tag == M + "pane":
            tl = el.get("topLeftCell")
            if tl and not _in_bounds(parse_ref(tl)):
                problems.append(f"{p}: frozen-pane cell {tl!r} is not valid")
        elif tag == M + "hyperlink":
            links += 1
            if not _in_bounds(parse_ref(el.get("ref", "").split(":")[0])):
                problems.append(f"{p}: hyperlink at {el.get('ref')!r} is not on a valid cell")
            rid = el.get(R + "id")
            if rid:
                if rid not in rels:
                    problems.append(f"{p}: hyperlink at {el.get('ref')} names relationship {rid}, which is missing")
                elif rels[rid][1] == "External" and len(rels[rid][0]) > MAX_URL:
                    problems.append(f"{p}: hyperlink at {el.get('ref')} is {len(rels[rid][0]):,} characters "
                                    f"(Excel allows {MAX_URL:,})")
    if bad > limit:
        problems.append(f"{p}: … and {bad - limit:,} more cell problems")
    if links > MAX_LINKS:
        problems.append(f"{p}: {links:,} hyperlinks (Excel allows {MAX_LINKS:,} per sheet)")
    merges.sort()
    for i, a in enumerate(merges):                # sorted by first row: only later ranges starting above a's end overlap
        for b in merges[i + 1:]:
            if b[0] > a[2]:
                break
            if b[1] <= a[3] and a[1] <= b[3]:
                problems.append(f"{p}: merged ranges overlap ({a} and {b}, as row, column, row, column)")


def main(argv: List[str]) -> int:
    status = 0
    for path in argv:
        found = check(path)
        print(f"{path}: {'ok' if not found else str(len(found)) + ' problem(s)'}")
        for line in found:
            print("  " + line)
        status = status or (1 if found else 0)
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
