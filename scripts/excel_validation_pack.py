"""Excel validation pack: small, medium and large workbooks written by QC's own writers, with a manifest of what each
must contain, so the same files can be opened in Microsoft Excel and compared (docs/engineering-quality/
EXCEL_COMPATIBILITY_VALIDATION.md).

    python scripts/excel_validation_pack.py make   OUT_DIR       # write the pack and OUT_DIR/manifest.json
    python scripts/excel_validation_pack.py verify OUT_DIR       # re-read every file and compare it with the manifest
    python scripts/excel_validation_pack.py verify OUT_DIR --libreoffice   # also convert with LibreOffice and count rows

`verify` also accepts a copy that Excel saved ("Save As" over the same names), which shows whether a round trip
through Excel lost or cut anything. Nothing here drives Office: the comparison reads the files themselves.

Data is neutral: example.test URLs, a 32,767-character text (Excel's cell limit) and non-ASCII text in every file.
Writers: the URL-list workbook (XlsxWriter, constant-memory mode) and the audit workbook's table writer (openpyxl,
write-only mode, with the Contents sheet).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Dict, Iterator, List

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "engine")]

SIZES = {"small": 100, "medium": 10_000, "large": 200_000}   # medium = the hyperlink threshold; large has no links
MAX_TEXT = 32_767
# The audit workbook's writer keeps at most 32,000 characters of a text cell, by design (qc6/workbook.py _cell); the
# URL list keeps Excel's full 32,767. The manifest records what each writer must keep, so a cut by Excel shows.
AUDIT_TEXT_CAP = 32_000
WIDE_TEXT = "Prüfung · परीक्षण · テスト · ✓"                    # non-ASCII text, to see encoding problems


def _url(i: int) -> str:
    return f"https://www.example.test/section-{i % 37}/page-{i}"


def _rows(n: int) -> Iterator[List[Any]]:
    for i in range(1, n + 1):
        note = ("x" * MAX_TEXT) if i == 1 else (WIDE_TEXT if i == 2 else f"row {i}")
        yield [i, _url(i), note, f"2026-12-{(i % 28) + 1:02d} 10:00"]


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def make(out: str) -> Dict[str, Any]:
    from qc6 import jobs
    from qc6.workbook import _Book
    os.makedirs(out, exist_ok=True)
    files = []
    for size, n in SIZES.items():
        name = f"url-list-{size}.xlsx"
        tmp = jobs.urls_xlsx(list(_rows(n)), f"Validation {size}")
        shutil.move(tmp, os.path.join(out, name))
        files.append({"file": name, "writer": "XlsxWriter (constant memory)", "sheets": {"URLs": n},
                      "links": n <= 10_000, "last_url": _url(n), "longest_text": MAX_TEXT})

        name = f"audit-table-{size}.xlsx"
        book = _Book()
        written = book.table("Pages", ["#", "URL", "Remark", "Checked At"], _rows(n), [8, 90, 60, 20])
        book.contents(f"Validation {size}", "Excel validation pack", {"Pages": "Synthetic rows for the Excel check."})
        tmp = book.save()
        shutil.move(tmp, os.path.join(out, name))
        files.append({"file": name, "writer": "openpyxl (write-only)", "sheets": {"Pages": written},
                      "links": n <= 10_000, "last_url": _url(n), "longest_text": AUDIT_TEXT_CAP})
    for f in files:
        f["sha256"] = _sha256(os.path.join(out, f["file"]))
        f["bytes"] = os.path.getsize(os.path.join(out, f["file"]))
    manifest = {"about": "QC Excel validation pack; compare each file with these figures after opening it in Excel.",
                "files": files}
    with open(os.path.join(out, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False)
    return manifest


def _read(path: str, sheet: str) -> Dict[str, Any]:
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb[sheet]
        rows, last_url, longest, wide = 0, None, 0, False
        for r in ws.iter_rows(min_row=2, values_only=True):
            if r is None or r[0] is None:
                continue
            rows += 1
            last_url = r[1]
            text = "" if r[2] is None else str(r[2])
            longest = max(longest, len(text))
            wide = wide or text == WIDE_TEXT
        return {"rows": rows, "last_url": last_url, "longest_text": longest, "wide_text_intact": wide,
                "sheets": wb.sheetnames}
    finally:
        wb.close()


def _libreoffice_rows(path: str, soffice: str) -> int:
    """Data rows of the first sheet after LibreOffice converts it to CSV (header excluded)."""
    with tempfile.TemporaryDirectory() as d:
        subprocess.run([soffice, "--headless", "--convert-to", "csv", "--outdir", d, path], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600)
        out = os.path.join(d, os.path.splitext(os.path.basename(path))[0] + ".csv")
        with open(out, encoding="utf-8", errors="replace", newline="") as f:
            return sum(1 for _ in csv.reader(f)) - 1


def verify(out: str, libreoffice: bool = False) -> int:
    from qc6 import xlsx_check
    with open(os.path.join(out, "manifest.json"), encoding="utf-8") as fh:
        manifest = json.load(fh)
    soffice = shutil.which("soffice") if libreoffice else None
    if libreoffice and not soffice:
        print("LibreOffice (soffice) not found: the conversion check is skipped")
    problems = 0
    for f in manifest["files"]:
        path = os.path.join(out, f["file"])
        (sheet, expected), = f["sheets"].items()
        got = _read(path, sheet)
        structural = xlsx_check.check(path)
        checks = {
            "rows": got["rows"] == expected,
            "last row": got["last_url"] == f["last_url"],
            "longest text kept": got["longest_text"] == f["longest_text"],
            "non-ASCII text intact": got["wide_text_intact"],
            "structural check": not structural,
        }
        if soffice and sheet == got["sheets"][0]:            # LibreOffice converts the first sheet only
            checks["LibreOffice rows"] = _libreoffice_rows(path, soffice) == expected
        ok = all(checks.values())
        problems += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {f['file']}: {got['rows']:,} of {expected:,} rows; "
              + ", ".join(f"{k} {'ok' if v else 'FAILED'}" for k, v in checks.items()))
        for p in structural[:5]:
            print("      ", p)
    return 1 if problems else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("action", choices=("make", "verify"))
    ap.add_argument("out")
    ap.add_argument("--libreoffice", action="store_true", help="also convert each file with LibreOffice and count rows")
    a = ap.parse_args()
    if a.action == "make":
        m = make(a.out)
        print(f"wrote {len(m['files'])} workbooks and manifest.json to {a.out}")
        return 0
    return verify(a.out, a.libreoffice)


if __name__ == "__main__":
    sys.exit(main())
