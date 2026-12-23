"""Phase 3.4: smaller Excel files, same contents.

Most of a large worksheet's compressed size is the address written on every cell (`<c r="B12" ...>`). The
Office Open XML schema makes that attribute optional: a cell without it is the next column of its row (the first cell
of a row without it is column A). `compact()` rewrites a finished .xlsx and drops the address only where it says
exactly that, so every cell keeps its position. Row tags, values, styles, links, merged cells, filters, panes, charts,
conditional formats and every other part of the file are copied unchanged.

Safety, in this order:

1. Off unless the setting asks for it, per workbook kind (`QC6_XLSX_COMPACT`: empty or `off`, `all`, or a comma list
   such as `full_audit,one_sheet`). The owner turns a kind on after opening its compacted file in Microsoft Excel.
2. The rewrite is streamed (a worksheet is never held whole in memory) and written to a temporary file next to the
   original.
3. Verification, before the original is replaced: for every worksheet, the rewritten XML with all cell addresses
   removed must equal the original with all cell addresses removed (byte for byte, by BLAKE2b), and the address each
   cell has in the rewritten file (written or implied) must equal its original address, cell by cell (by BLAKE2b of
   the sequence). Every other part must have the same CRC-32 and size as the original.
4. Any error or any difference: the temporary file is deleted, the original is kept and delivered, and the reason is
   logged and returned. Nothing raises to the caller.

No library is replaced; XlsxWriter and openpyxl write the files exactly as before.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import time
import zipfile
from dataclasses import dataclass, field
from typing import IO, Dict, Iterator, List, Optional, Tuple

log = logging.getLogger("qc6.xlsx_compact")

SETTING = "QC6_XLSX_COMPACT"
KINDS = ("management", "full_audit", "one_sheet", "non_domain", "seo", "ticket", "package", "url_list")
LEVEL = 6                       # zlib level for the rewritten file (measured in PHASE_3_4_EXCEL_COMPRESSION.md)
CHUNK = 1 << 20                 # bytes read per step from a worksheet
_SHEET = re.compile(r"xl/worksheets/sheet\d+\.xml$")


def enabled(kind: str) -> bool:
    raw = os.environ.get(SETTING, "").strip().lower()
    if not raw or raw in ("0", "off", "no", "false"):
        return False
    if raw in ("all", "1", "on", "yes", "true"):
        return True
    return kind in {k.strip() for k in raw.split(",")}


def _letters(n: int) -> bytes:
    s = b""
    while n:
        n, r = divmod(n - 1, 26)
        s = bytes((65 + r,)) + s
    return s


MAX_COL = 16384                                         # Excel's last column, XFD
LET = [b""] + [_letters(i) for i in range(1, MAX_COL + 1)]
COL = {x: i for i, x in enumerate(LET) if i}
LETTERS = LET[1:]
_ROW_OPEN = re.compile(rb'<row r="([0-9]+)"[^>]*?(/?)>')
_ADDR = re.compile(rb'<c r="([A-Z]{1,3}[0-9]+)"(?=[ />])')
_ADDR_SUB = re.compile(rb'<c r="[A-Z]{1,3}[0-9]+"(?=[ />])')
_CELL = re.compile(rb'<c(?: r="([A-Z]{1,3})([0-9]+)")?(?=[ />])')
_ROW_END = b"</row>"


def _pieces(f: IO[bytes]) -> Iterator[bytes]:
    """The member in pieces that end just after a '</row>' (a row is never split between pieces)."""
    carry = b""
    while True:
        block = f.read(CHUNK)
        if not block:
            if carry:
                yield carry
            return
        data = carry + block
        cut = data.rfind(_ROW_END)
        if cut < 0:
            carry = data
            continue
        cut += len(_ROW_END)
        yield data[:cut]
        carry = data[cut:]


class _Walker:
    """Walks a worksheet piece by piece, row by row. Feeds two digests: canon (the bytes with every cell address
    removed) and addrs (each cell's address, written or implied, row by row). With rewrite, also returns the piece
    with each address dropped where it is implied by the cell's position."""

    def __init__(self, rewrite: bool) -> None:
        self.rewrite = rewrite
        self.canon = hashlib.blake2b(digest_size=32)
        self.addrs = hashlib.blake2b(digest_size=32)
        self.cells = 0
        self.dropped = 0

    def _slow_row(self, rnum: int, body: bytes) -> Tuple[List[bytes], bytes]:
        """A row with gaps or with some addresses already implied: cell by cell."""
        rb = str(rnum).encode()
        nxt, addrs, out, pos = 1, [], [], 0
        for m in _CELL.finditer(body):
            letters, digits = m.group(1), m.group(2)
            if letters is None:
                col, r, rbytes = nxt, rnum, rb
            else:
                col, r, rbytes = COL[letters], int(digits), digits
                if self.rewrite and r == rnum and col == nxt:
                    out.append(body[pos:m.start()])
                    out.append(b"<c")
                    pos = m.end()
                    self.dropped += 1
            addrs.append(LET[col] + rbytes)
            nxt = col + 1
        out.append(body[pos:])
        return addrs, b"".join(out)

    def feed(self, piece: bytes) -> bytes:
        out: List[bytes] = []
        pos = 0
        rows: List[bytes] = []
        for m in _ROW_OPEN.finditer(piece):
            if m.start() < pos:
                continue                                 # inside a row already handled (cannot happen in valid XML)
            rnum = int(m.group(1))
            rb = m.group(1)
            if m.group(2):                               # <row .../>: no cells
                rows.append(rb + b":")
                continue
            start = m.end()
            end = piece.find(_ROW_END, start)
            if end < 0:
                raise ValueError("row without </row>")
            body = piece[start:end]
            explicit = _ADDR.findall(body)
            n = body.count(b"<c ") + body.count(b"<c>") + body.count(b"<c/")
            implied = (rb + b";").join(LETTERS[:n]) + rb if n else b""     # b"A5;B5;C5": what A, B, C... would be
            if explicit and len(explicit) == n and b";".join(explicit) == implied:
                joined = implied                         # A, B, C... with no gap: every address is implied
                new = _ADDR_SUB.sub(b"<c", body) if self.rewrite else body
                self.dropped += n if self.rewrite else 0
            elif not explicit:
                joined, new = implied, body
            else:
                addrs, new = self._slow_row(rnum, body)
                joined = b";".join(addrs)
            self.cells += n
            rows.append(rb + b":" + joined)
            if self.rewrite:
                out.append(piece[pos:start])
                out.append(new)
            pos = end
        self.addrs.update(b"|".join(rows) + b"|")
        self.canon.update(_ADDR_SUB.sub(b"<c", piece))
        if not self.rewrite:
            return b""
        out.append(piece[pos:])
        return b"".join(out)


@dataclass
class Result:
    kind: str
    path: str
    applied: bool = False
    reason: str = ""
    before: int = 0
    after: int = 0
    seconds: float = 0.0
    cells: int = 0
    dropped: int = 0
    sheets: List[str] = field(default_factory=list)

    @property
    def saved_pct(self) -> float:
        return round(100 * (1 - self.after / self.before), 1) if self.before and self.applied else 0.0


def _digest(z: zipfile.ZipFile, name: str) -> Tuple[str, str, int]:
    w = _Walker(rewrite=False)
    with z.open(name) as f:
        for piece in _pieces(f):
            w.feed(piece)
    return w.canon.hexdigest(), w.addrs.hexdigest(), w.cells


def compact(path: str, kind: str, force: bool = False, level: int = LEVEL) -> Result:
    """Rewrite path in place when the setting enables kind (or force). Never raises; on any doubt the file is kept."""
    res = Result(kind=kind, path=path)
    if not (force or enabled(kind)):
        res.reason = "off for this workbook kind"
        return res
    t0 = time.perf_counter()
    tmp = path + ".compact.tmp"
    try:
        res.before = os.path.getsize(path)
        expected: Dict[str, Tuple[str, str, int]] = {}
        with zipfile.ZipFile(path) as zin:
            infos = zin.infolist()
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=level, allowZip64=True) as zout:
                for info in infos:
                    new = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                    new.compress_type, new.external_attr = zipfile.ZIP_DEFLATED, info.external_attr
                    # the per-entry level: "compress_level" from Python 3.13, "_compresslevel" before (3.11, 3.12);
                    # ZipInfo has __slots__, so only the name this Python defines can be set
                    setattr(new, "compress_level" if hasattr(new, "compress_level") else "_compresslevel", level)
                    if _SHEET.match(info.filename):
                        w = _Walker(rewrite=True)
                        with zin.open(info) as src, zout.open(new, "w", force_zip64=info.file_size > 0x7FFF0000) as dst:
                            for piece in _pieces(src):
                                dst.write(w.feed(piece))
                        res.cells += w.cells
                        res.dropped += w.dropped
                        res.sheets.append(info.filename)
                        expected[info.filename] = (w.canon.hexdigest(), w.addrs.hexdigest(), w.cells)
                    else:
                        zout.writestr(new, zin.read(info))
        if res.dropped == 0:
            res.reason = "nothing to compact: no cell address is implied by its position"
            res.after = res.before
            return res
        problem = _verify(path, tmp, expected)
        if problem:
            raise ValueError(problem)
        res.after = os.path.getsize(tmp)
        if res.after >= res.before:
            raise ValueError("not smaller")
        os.replace(tmp, path)
        res.applied = True
    except Exception as e:                               # keep the original whatever happened
        res.reason = f"kept the original: {type(e).__name__}: {e}"
        res.after = res.before
        log.warning("xlsx compact %s %s: %s", kind, os.path.basename(path), res.reason)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        res.seconds = round(time.perf_counter() - t0, 3)
    return res


def _verify(original: str, rewritten: str, expected: Dict[str, Tuple[str, str, int]]) -> Optional[str]:
    """None when rewritten holds exactly what original holds; else the first difference found. expected: each
    worksheet's digests taken from the original while it was being read."""
    with zipfile.ZipFile(original) as a, zipfile.ZipFile(rewritten) as b:
        ia, ib = a.infolist(), b.infolist()
        if [i.filename for i in ia] != [i.filename for i in ib]:
            return "different parts or part order"
        for x, y in zip(ia, ib):
            if _SHEET.match(x.filename):
                if _digest(b, y.filename) != expected.get(x.filename):
                    return f"{x.filename}: cells differ"
            elif (x.CRC, x.file_size) != (y.CRC, y.file_size) or len(b.read(y.filename)) != x.file_size:
                return f"{x.filename}: content differs"          # b.read also checks the stored CRC-32
    return None
