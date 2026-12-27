# Excel compatibility: what is validated, how to repeat it, and what still needs Excel

Status on 2026-12-26: **validated as far as the tools available here allow; not validated in Microsoft Excel.**
Microsoft Excel was not available, so whether Excel opens every QC workbook without a repair prompt has **not** been
tested. Everything below is evidence from other tools; none of it replaces opening the files in Excel.

## 1. What runs automatically on every test run

### 1.1 The structural check (`qc6/xlsx_check.py`)
openpyxl and LibreOffice read many files that Excel refuses or offers to repair ("We found a problem with some
content…"). The check reads the package parts directly, streaming each sheet, and reports what Excel objects to:

| Area | Rule (Excel's limit or requirement) |
|---|---|
| Package | the zip opens; `[Content_Types].xml`, `_rels/.rels`, `xl/workbook.xml` exist; every part has a content type; every internal relationship points at a part that exists; no part twice |
| Sheet names | 1–31 characters; none of `[ ] : * ? / \`; no apostrophe at either end; unique ignoring case; not `History` |
| Defined names | valid characters, not a cell reference, unique in their scope, scoped to a sheet that exists |
| Cells | inside `A1:XFD1048576`; rows and cells in ascending order, no repeats; text ≤ 32,767 characters; shared-string and style indexes that exist; formulas that tokenize with balanced brackets and quotes; date cells inside Excel's date range |
| Layout | columns ≤ 255 wide; rows ≤ 409 points; merged ranges that do not overlap; valid autofilter range and frozen-pane cell |
| Hyperlinks | ≤ 65,530 per sheet; each relationship present; external addresses ≤ 2,079 characters |

Run it on any file: `python -m qc6.xlsx_check report.xlsx [more.xlsx …]` (exit status 1 on a problem).

### 1.2 Every workbook the test suite writes is checked
`tests/conftest.py` wraps XlsxWriter's `Workbook.close` and openpyxl's `Workbook.save` for the whole run. Every workbook
any test writes, through any writer (one-sheet report, full audit, per-check workbooks, SEO report, ticket and
management workbooks, report package, compressed variants), is checked. A problem fails the test that wrote the file.
`QC6_TEST_XLSX_CHECK=0` turns this off; nothing else changes.

### 1.3 The checker is tested against planted faults (`tests/test_xlsx_check.py`)
* 15 faults, one per rule, each planted in an otherwise valid workbook, each reported.
* Package faults (missing workbook part, missing styles part, not a zip) reported.
* The one-sheet report written from hostile content passes: every script and emoji, right-to-left text, a
  right-to-left override character, formula look-alikes (`=HYPERLINK(…)`, `+`, `-`, `@`, tab, leading space), control
  characters, a 40,000-character value, a 5,000-character address, missing values, dates, 2⁵³.
  Formula look-alikes stay text, and the sheet holds no formula.
* CSV: every formula trigger (`= + - @`, tab, CR, LF, also after spaces) gets the leading apostrophe; other text,
  including Unicode, is unchanged.
* A test proves the writers are wrapped, so the suite-wide check cannot silently stop.

## 2. What was run for this release (2026-12-26, on `main` + this branch)

| Check | Result |
|---|---|
| Structural check on the workbooks of the 21 test files that write workbooks | **275 workbooks, 0 problems** (315 tests passed) |
| Structural check on the earlier phases' benchmark workbooks (10K-page full audit, one-sheet, SEO, ticket, management, non-domain, the seven per-check books; with and without link columns) | **40 workbooks, 0 problems** |
| LibreOffice 24.2 headless: open and convert all 275 workbooks | see §2.1 |
| Formula-injection guard (CSV `sheet_safe`, XlsxWriter `strings_to_formulas=False`, one-sheet `export.cell`) | tests pass |
| Row limit: data past 1,048,576 rows continues on numbered sheets (FU-01) | tests pass |
| Excel compression stays off by default (`QC6_XLSX_COMPACT` unset) | tests pass |
| Memory on large exports: XlsxWriter constant-memory mode for the one-sheet report and the row writer (Phase 3.3) | earlier benchmarks: see `PHASE_3_3_WRITER_PERFORMANCE.md` |

### 2.1 LibreOffice
**275 of 275 workbooks open and convert** (LibreOffice 24.2.7, headless, `--convert-to ods`). One batch call over
all 275 stopped after 246 without an error message; the remaining 29 were then converted one by one, and all 29
converted (and pass the structural check again). The stop was LibreOffice's batch run, not a file.
This shows LibreOffice reads every file; it says nothing about Excel's repair prompt.

## 3. What only Excel can confirm
* No repair prompt on open (desktop Excel on Windows and macOS, and Excel for the web).
* Conditional formats and data bars render; charts draw (the one-sheet report's severity chart).
* Excel-specific behaviour of freeze panes, filters and print settings (fit to page, landscape, footer).
* Hyperlinks open on click.
* Date cells sort and filter as dates in Excel's locale.

## 4. Repeatable Excel checklist
1. Produce the set (any OS with Python, PostgreSQL and the requirements):
   * macOS / Linux:
     ```bash
     QC6_TEST_XLSX_KEEP=excel-set QC6_TEST_DATABASE_URL=postgresql://USER@127.0.0.1:5432/qc6_test python -m pytest -q tests/test_jobs.py tests/test_report_centre.py tests/test_report_correctness.py tests/test_xlsx_presentation.py tests/test_xlsx_compact.py tests/test_export.py tests/test_seo_report.py tests/test_xlsx_check.py
     ```
   * Windows (PowerShell):
     ```powershell
     $env:QC6_TEST_XLSX_KEEP = "excel-set"; $env:QC6_TEST_DATABASE_URL = "postgresql://postgres:PASSWORD@127.0.0.1:5432/qc6_test"; python -m pytest -q tests/test_jobs.py tests/test_report_centre.py tests/test_report_correctness.py tests/test_xlsx_presentation.py tests/test_xlsx_compact.py tests/test_export.py tests/test_seo_report.py tests/test_xlsx_check.py
     ```
   The folder gets one file per workbook, named after the test that wrote it. Also download, from a real check in the
   app, the full audit workbook, the one-sheet export and the report package (zip).
2. Open each `.xlsx` in desktop Excel (Windows, and macOS if it matters) and in Excel for the web.
   * Pass: no "We found a problem with some content…" prompt. Record any prompt with the file name.
3. On every sheet of the real-check files:
   * the header row is frozen;
   * filters work;
   * dates are date cells (sortable), numbers are numbers, percentages show as percentages;
   * hyperlinks open;
   * no `#VALUE!`, `#NAME?` or `#REF!`;
   * Unicode text (accents, Devanagari, Arabic, CJK, emoji) shows as written;
   * empty values are empty cells, not `None` or `0`.
4. A site with more than 1,048,576 rows in a sheet: continuation sheets exist and the row counts add up.
5. With `QC6_XLSX_COMPACT` on, repeat step 2 for the compressed workbooks.
6. Record the Excel version, the OS and the result per file. Until this is done, Excel compatibility stays
   **not validated in Excel**.
