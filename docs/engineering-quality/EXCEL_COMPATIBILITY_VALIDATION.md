# Excel compatibility validation

| | |
|---|---|
| Status | **Blocked by environment** for Microsoft Excel itself. Structural and LibreOffice checks: **tested and verified** |
| Microsoft Excel available here? | **No.** Development and CI run on Linux, macOS and Windows runners without Microsoft Office. Compatibility with Microsoft Excel **has not been verified** |
| Earlier evidence | `docs/implementation/EXCEL_VALIDATION.md` (structural checker, per-test checking, planted faults, LibreOffice runs) |
| New in this phase | `scripts/excel_validation_pack.py`: small, medium and large workbooks from QC's own writers, with a manifest, and a `verify` step that works on the original files and on copies Excel saved |

## 1. What is verified without Excel

| Evidence | Scope | Status |
|---|---|---|
| `qc6/xlsx_check.py`: package parts, sheet names, defined names, cell bounds and order, 32,767-character text limit, shared-string and style indexes, formulas, column widths, row heights, merges, filters, frozen panes, hyperlinks (≤ 65,530 per sheet, ≤ 2,079 characters) | every workbook any test writes (`tests/conftest.py` wraps both writers) | Tested and verified (each CI run) |
| The checker catches planted faults | `tests/test_xlsx_check.py` | Tested and verified |
| Row-limit splitting: past 1,048,575 data rows a table goes on over numbered sheets (FU-01) | `qc6/workbook.py` `_Book.table`, tests with a lowered limit | Tested and verified |
| Small, medium and large pack (this phase): rows, last row, longest text, non-ASCII text, structural check, LibreOffice row count | §2 | Tested and verified on Linux with LibreOffice 24.2.7.2 |
| Opening in Microsoft Excel without a repair prompt; Excel's own row count; Excel round trip | §3 | **Blocked by environment** |

## 2. The validation pack (results on this branch)

```bash
python scripts/excel_validation_pack.py make out/excel-pack
```

```bash
python scripts/excel_validation_pack.py verify out/excel-pack --libreoffice
```

The data is synthetic and neutral:
- example.test URLs;
- row 1 holds a 32,767-character text (Excel's cell limit);
- row 2 holds non-ASCII text (`Prüfung · परीक्षण · テスト · ✓`);
- every other row holds a short note and a date text.

The URL list uses XlsxWriter in constant-memory mode. The audit table uses openpyxl in write-only mode, with a Contents sheet first. The medium size is exactly the hyperlink threshold (10,000 rows, links on); the large size has no links.

| File | Writer | Data rows | Links | Text kept | Size | Result |
|---|---|---:|---|---:|---:|---|
| url-list-small.xlsx | XlsxWriter | 100 | yes | 32,767 | 10.6 KB | PASS (incl. LibreOffice rows) |
| audit-table-small.xlsx | openpyxl | 100 | yes | 32,000 | 11.2 KB | PASS |
| url-list-medium.xlsx | XlsxWriter | 10,000 | yes | 32,767 | 0.40 MB | PASS (incl. LibreOffice rows) |
| audit-table-medium.xlsx | openpyxl | 10,000 | yes | 32,000 | 0.41 MB | PASS |
| url-list-large.xlsx | XlsxWriter | 200,000 | no | 32,767 | 5.6 MB | PASS (incl. LibreOffice rows) |
| audit-table-large.xlsx | openpyxl | 200,000 | no | 32,000 | 5.6 MB | PASS |

`make` took 10.5 s and `verify --libreoffice` took 23 s. The LibreOffice count covers the first sheet only, so it applies to the URL lists; the audit tables' first sheet is Contents.

**Truncation findings**
- **No row was lost** in any file, and the last row matches the manifest in every file.
- **Text over 32,000 characters is cut, without a visible marker**, by the audit workbook writer (`qc6/workbook.py` `_cell`). The same cap is in the one-sheet report, report package, SEO workbook and management report writers. This is deliberate, below Excel's 32,767 limit, and **unchanged** here, since changing writer behaviour needs approval. The URL list keeps the full 32,767. **Proposed, not implemented:** end a cut text with a visible "… (cut at 32,000 characters)" marker, so a reader knows it is incomplete.
- XlsxWriter 3.2.9 leaves its temporary row file behind for a constant-memory sheet that ends up with no cell at all. QC's sheets always have a header row, so QC never writes such a sheet. Recorded in `RELIABILITY_AUDIT.md`.

`tests/test_excel_validation_pack.py` keeps the pack honest. The pack it writes passes `verify`, and a copy one row short fails it.

## 3. Reproducible procedure in Microsoft Excel (Windows)

**Needs:** a Windows PC with Microsoft Excel (Microsoft 365 desktop; also Excel 2019/2021 if supported), Python 3.11+, and this repository with `pip install -r requirements.txt`. No Office automation is used; the person opens the files.

1. Generate the pack, or copy one generated elsewhere together with its `manifest.json`:

   ```bash
   python scripts\excel_validation_pack.py make C:\qc-excel-pack
   ```

2. Open each of the six files in Excel by double-clicking it. For each file, record:
   - **Repair prompt.** Does a "We found a problem with some content" dialog or a Protected View error appear? Expected: no.
   - **Sheets.** The URL list has one sheet, `URLs`; the audit table has `Contents` first, then `Pages`.
   - **Last row.** On the data sheet, press Ctrl+End. Expected row: data rows + 1 (header). The last URL must equal `last_url` in the manifest.
   - **Long text.** In an empty cell, enter `=LEN(C2)` on the data sheet. Expected: 32767 for the URL list, 32000 for the audit table.
   - **Non-ASCII text.** C3 shows `Prüfung · परीक्षण · テスト · ✓` intact.
   - **Links.** Small and medium: the URL cells are clickable links. Large: plain text. Expected as in the manifest's `links`.
   - **Frozen header and filter.** Scroll down: the header row stays; the filter buttons work.
   - **Contents sheet** (audit table): its link to `Pages` jumps to the sheet.
3. Round trip: in Excel, File > Save As > Excel Workbook (*.xlsx) into a new folder, keeping the same names. Copy `manifest.json` into it, then run:

   ```bash
   python scripts\excel_validation_pack.py verify C:\qc-excel-pack-saved
   ```

   Every line must say PASS. A FAIL means Excel dropped or cut something.
4. Also open one real report of each kind from a check on a test site: management report, full audit workbook, one-sheet report, SEO workbook, ticket workbook, and the report package. Record the same items.
5. Record per file: Excel version and build (File > Account > About Excel), Windows version, the date, and pass/fail per item. Add the results to this document under a new section "Results in Microsoft Excel", with the commit tested.

Until that has been done, the release notes must say that Excel compatibility is **structurally checked, not verified in Microsoft Excel**.

## 4. Limitations

- LibreOffice and openpyxl accept some files that Excel refuses. The structural checker covers the known causes of a repair prompt, but not every one.
- Compressed workbooks (Phase 3.4, off by default) were not part of the pack. They are only enabled per kind after the owner opens the compacted file in Excel (`qc6/xlsx_compact.py`).
- The 1,048,576-row split was tested with a lowered limit, not at full size. No million-row workbook was written in this phase.
