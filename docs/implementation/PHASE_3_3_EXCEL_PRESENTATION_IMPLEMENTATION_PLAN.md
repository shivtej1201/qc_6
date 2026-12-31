# Phase 3.3 — Excel presentation: implementation plan (Stage 0)

Owner approval: D1–D5 approved on 23 December 2026, with these decisions:

- Hyperlinks only on worksheets with at most 10,000 data rows. Bigger sheets keep plain URL text.
- The full audit workbook's `Contents` sheet goes first.
- Budget: at most +10% generation time and +10% file size, or a measured exception for the owner to review.
- Vernacular (multi-language) SEO for one external site is a separate future workstream and is not part of this phase.

## 1. Verified repository state

| Item | Value |
|---|---|
| `origin/main` | `63de2b13becef36ea1ca983aaa173f8e8083b60d` (merge of PR #104, Phase 3.2) |
| Branch | `report/p3-3-excel-presentation`, based on `63de2b1` (`git merge-base --is-ancestor` passes) |
| Local commits on the branch | `5ff6d71` Phase 3.3.0 audit (doc and three screenshots); kept as is |
| Working tree | clean before this document |
| Pushed | no |

## 2. Main CI on `63de2b1` (run 51378100895)

test **success**, wheels **success**, macOS **cancelled for lack of a runner** (details at the end of this document).

## 3. Documents read

`PHASE_3_3_EXCEL_PRESENTATION_AUDIT.md`; `PHASE_3_REPORTING_AUDIT.md` (this is the Phase 3.0 audit; there is no file
named `PHASE_3_0_…`); `PHASE_3_1_REPORT_CORRECTNESS.md`; `PHASE_3_2_PDF_REPORTING.md`. Points carried forward:

- Phase 3.1 D3/D4: HTTP statuses are numbers, and dates are real date cells in `sheet_dates.DATE_FORMAT`. Both must
  survive, and they are tested (`tests/test_report_correctness.py`, 35 tests).
- Phase 3.1 empty-output decision: `Image_Audit.xlsx` stays and says why it is empty; every package sheet has a note.
- SEC-1B: text is never written as a formula. The XlsxWriter books turn `strings_to_formulas` off; the openpyxl books
  write text through `sheet_safe.xlsx_row` or `workbook._cell`. No workbook contains a formula today (scan: 0
  formulas in all 11 measured files), so "formulas preserved" means "still none, and text never becomes one".

## 4. Final workbook inventory (resolves 12 vs 13)

Measured: the audit's 13 tables cover 11 distinct files plus the package's `Crawl_Summary.xlsx` (a byte copy of the
management report) and the URL list (not part of the 10K data). Counted three ways:

- **Download names a user can get: 14.** 6 on request, 7 in the report package, 1 URL list.
- **Distinct layouts: 12.** `Crawl_Summary.xlsx` is the management report, and `Non_Domain_URL_Audit.xlsx` is the
  non-domain audit file.
- **Writer code paths: 8.** Listed below.

The Phase 3.0 audit's "13" was the 6 on-request plus 7 package files; the Phase 3.3 audit's "12" was the distinct
layouts, the URL list included. Phase 3.3 covers all 12 layouts, and with them all 14 names.

| # | Workbook | Writer (function) | Library | Entry point | Sheets (data rows × columns at 10K) | Formatting today | Hyperlinks | Empty states | Size / time at 10K |
|---|---|---|---|---|---|---|---|---|---|
| 1 | Management report (also package `Crawl_Summary.xlsx`) | `smt_report.report_file` → `_write` | XlsxWriter (normal mode) | `GET /sites/{id}/export.report.xlsx?run=`; report package | Dashboard 30×22, Pivot Summary 59×7, Non-200 Responses 150×14, Tickets 17×12, Problem Links 30,000×12 | Brand dashboard, 4 charts, 52 merged cells, `#,##0` and `0.0%`, condfmt 5, 28 xf | 440 (Pivot Summary, Non-200) | written per section | 1.33 MB / 16.0 s |
| 2 | Full audit workbook | `workbook.build` (`_Book`) | openpyxl write-only | `GET /sites/{id}/export.workbook.xlsx?run=` | 25 sheets; largest QC Problem Pages 156,827×10, Redirect URLs 20,000×20, All URLs 10,651×17, QC Problems 10,197×14, Broken URLs 10,000×20 | bold header with fill and wrap, freeze A2, filter, dates; counts in General; 5 xf | none | note row ("No broken images.") | 9.66 MB / 29.1 s |
| 3 | One-sheet report | `export._write_xlsx` | XlsxWriter constant_memory | `GET /sites/{id}/export.xlsx?run=` | QC report 167,052×14 (summary, problems, pages) | title band, severity condfmt, chart, `#,##0`, dates, print setup; no freeze | none | — | 6.18 MB / 15.7 s |
| 4 | Non-domain audit (also package `Non_Domain_URL_Audit.xlsx`) | `host_audit.write_report` via `report_package._Xlsx` | XlsxWriter constant_memory | `GET /runs/{id}/non-domain.xlsx`; package | Summary 21×2, Issues, Hosts, QA-UAT-Dev URLs 30,000×18, External URLs | `_Xlsx` header, freeze, filter | none | note row (Phase 3.1) | 2.03 MB / 5.0 s |
| 5 | SEO workbook | `seo_report_render.write_xlsx` | XlsxWriter constant_memory | `GET /runs/{id}/seo/report.xlsx` (one workbook; executive and technical are PDFs, Phase 3.2) | Summary 21×2, Elements 12×6, Rules 140×9, SEO problems 10,190×9, Pages 10,000×14, Canonical, Mobile, Hreflang | bold header only, freeze, filter, 3 dates | none | **none**: Canonical, Mobile, Hreflang header only | 0.75 MB / 1.7 s |
| 6 | Ticket attachment | `internal_tickets.write_attachment` | openpyxl write-only | `GET /sites/{id}/internal-tickets/{tid}/attachment.xlsx` | About; Affected addresses + Where found, or Affected pages (10,000×4) | bold + fill header, freeze A2; no filter | none | — | 0.22 MB / 0.75 s |
| 7 | Issue_Summary | `report_package.build_files` (`_Xlsx`) | XlsxWriter constant_memory | report package | Template-wise issues 7×15, Issues by type 7×8 | `_Xlsx` | none | note | 7 KB |
| 8 | URL_Audit (link audit) | same | same | same | Unique URLs 10,651×14, Problem links by component 20,651×11 | `_Xlsx` | none | note | 1.42 MB |
| 9 | Image_Audit | same | same | same | Unique images, Problem images by component (both empty at 10K: no images) | `_Xlsx` | none | "No images were found…" / "Images were not checked…" | 6 KB |
| 10 | Schema_Audit | same | same | same | Pages 10,000×17, Schema & EMI 10,000×13 | `_Xlsx` | none | note | 0.70 MB |
| 11 | Page_Weight_Audit | same | same | same | By template, Pages 10,000×12, Files 2,006×8 | `_Xlsx` | none | note | 0.48 MB |
| 12 | URL list | `jobs.urls_xlsx` | XlsxWriter constant_memory | `GET /lists/{lid}/urls.{fmt}` | URLs (list size × 4) | bold header, widths | none | — | not in 10K data |

The whole package (workbooks 7–11, plus 4 and 1 copied, plus CSVs) took 20.1 s at 10K.

Readers only, out of scope: `intake.py`, `url_lists.py`. The PDFs are Phase 3.2 and not touched here.

## 5. Architecture and writer mapping

New module `qc6/xlsx_style.py`, next to `sheet_safe.py` and `sheet_dates.py`, which it uses.

- **Tokens:** colours, fonts, number formats, width classes, severity and status colours. One definition for both
  libraries, reusing the product's existing ink colours (`#14202A`, `#E6ECEF`, `#D3DCE1`) and the severity colours
  already in `export.SEV_COLOURS`.
- **XlsxWriter adapter** `XwStyles(workbook)`: creates each format once per workbook (cached), plus helpers
  `list_sheet`, `empty_state`, `severity_rules`, `status_rules`, `doc_properties`, `print_setup`, `url_or_text`.
- **openpyxl adapter** `OpStyles()`: `Font`/`PatternFill`/`Border`/`Alignment` objects built once, plus the same
  helpers for write-only worksheets (column dimensions, freeze, auto_filter, conditional_formatting, print options).

| Writer | Integration |
|---|---|
| `report_package._Xlsx` (workbooks 4, 7–11) | header from the shared formats; column formats by type (counts `#,##0`); severity rules; print setup; doc properties; hyperlinks on sheets ≤ 10,000 rows (buffered decision, see D5); empty states through the helper |
| `seo_report_render.write_xlsx` | shared header; status/severity rules; empty states that tell "none found" from "not tested"; doc properties; chart (D4) |
| `workbook._Book` | shared header, title and fills; `#,##0` on integer cells; widths for every column; severity rules; print setup; doc properties; `Contents` sheet first, with internal links (D3) |
| `internal_tickets.write_attachment` | shared header; filter; widths; doc properties; links on the page column (≤ 10,000 rows) |
| `export._write_xlsx` | shared tokens for its existing formats; freeze column A (see D2); doc properties already set, add author |
| `smt_report._write` | keep its look; doc properties and print setup for list sheets; Pivot status labels reviewed (D3) |
| `jobs.urls_xlsx` | shared header, freeze, filter, doc properties |

## 6. D1–D5 plan

**D1 — shared module.** As in section 5. No library change.

**D2 — consistent sheets.**

- Header: Calibri 10 bold, ink `#14202A` on `#E6ECEF`, medium bottom border, wrap, vertically centred; row height 30.
- Freeze A2 on list sheets. Key/value sheets keep no freeze. The one-sheet report cannot freeze its pages header
  (row ~10,200: every row above would freeze), so it freezes column A (the page) and keeps its filter; this corrects
  the audit's H2.
- Widths for every column by kind: URL 60, long text 50, text 30, short 14, number 12, date 20. Maximum 80.
- Wrap only on headers and named prose columns ("What to do", "Fix", "Why", "Ticket text").
- `#,##0` on integer cells, without touching HTTP status columns, IDs, years or "#" columns (written as General).
- Severity/priority colours (critical/high/medium/low, `P1 - Critical`…) and SEO states (Fail, Warning, Not tested,
  Pass, Not applicable), as conditional formats over the populated range only.
- Print: landscape, fit to one page wide, repeat row 1, footer with sheet name and page number.
- Doc properties: title, subject (site · check #N), author `QC V6`, keywords.

**D3 — workbook-specific.**

- Full audit: `Contents` first (title, site, check, sheet, what it holds, row count, link to each sheet that exists).
- Ticket attachment: filter and widths.
- One-sheet: freeze column A.
- SEO: empty states for Canonical, Mobile and Hreflang. "No … found in this check." when the relation table exists;
  "Not tested: this check has no … data (crawl file missing or made before this analysis)." when it does not.
- Management report: Pivot Summary status labels stay text, because they are category labels next to bucket names in
  one column. Changing them would mix types in that column. Recorded, not changed.
- Package files: site and check in the document properties, and in the first sheet's note where a book has no summary
  sheet.

**D4 — charts on real data.**

- SEO workbook: a "Problems by severity" bar on Summary, from the `SEO problems` counts.
- Issue_Summary: pages per issue type.
- No chart when every value is zero or the data is absent. No chart in the large list books.

**D5 — hyperlinks.**

- One URL column per sheet, only on sheets with at most 10,000 data rows (module constant `LINK_MAX_ROWS = 10_000`).
- Only `http(s)://` values of at most 2,079 characters (Excel's limit). Anything else stays text.
- Never more than 65,530 links on a sheet.
- Streaming writers buffer the first 10,001 rows to decide, then write. Memory cost is bounded at 10,001 rows.
- Existing management-report links stay unchanged.
- Internal links on the full audit `Contents` sheet.

## 7. Test plan

New `tests/test_xlsx_presentation.py`, plus additions to existing report tests where a fixture already builds the
workbook:

- **Module:** tokens; both adapters produce the header style, number and date formats; formats are cached (one xf per
  style); freeze, filter, empty state, metadata, print setup.
- **Per workbook** (existing fixtures): list sheets have freeze, a filter over the data range, a width for every
  column, the shared header; integer cells carry `#,##0`; HTTP status cells stay numbers; dates stay date cells.
- **Contents:** first position; one link per existing sheet; targets exist.
- **Hyperlinks:** 10,000 rows get links; 10,001 rows do not; non-http values and values over 2,079 characters stay
  text; the management report's links are unchanged.
- **Empty states:** SEO none-found vs not-tested; Image_Audit's two messages; full-audit notes.
- **Charts:** drawn with data, absent when all values are zero.
- **Integrity:** values cell by cell against `main` for every workbook (the Phase 3.1 comparison); only styles,
  hyperlinks, the new Contents sheet and build times may differ.
- **Regression:** `test_report_correctness.py`, `test_export.py`, `test_seo_report.py`, `test_host_audit.py`,
  `test_jobs.py`, `test_sheet_safe.py`, then the full backend suite; frontend tests, type check and build. No frontend
  code changes, so these are regression checks only.

## 8. Performance plan

Same harness and data as the audit (`p31baseline.py` over HTTP for the six on-request workbooks; an in-process run of
`build_files` for the package), 10K only, best of 3. Measured: generation time, server peak memory, file size,
sheets, rows, cells, `cellXfs`, charts, hyperlinks. The baseline is `p32b-new/baseline.json` (identical to `main`),
re-run on `main` for timing under the same machine load. Budget: +10% time and size per workbook, or a measured
exception for the owner. Hyperlink growth is reported per sheet.

## 9. Risk register

| Risk | Likelihood | Mitigation |
|---|---|---|
| Per-cell styles on 156K-row sheets slow the full audit (openpyxl write-only creates a cell object per styled value) | medium | integer formatting only on numeric cells, one shared style; measure; drop to column-only formats if over budget |
| Hyperlinks grow files past +10% | medium | ≤ 10,000-row rule; size reported per sheet; exception to the owner if needed |
| `Contents` first breaks code or users that open sheet 1 | low | no test reads the full audit's first sheet by index (checked); documented |
| openpyxl write-only lacks a feature (links, condfmt, sheet move) | low | spike in D1 tests; fall back to what the library supports |
| Two libraries drift again | medium | one token module; a test compares the header style both produce |
| SEC-1B formula safety weakened | low | text keeps going through `sheet_safe` / `_cell`; SEC tests unchanged |
| LibreOffice / Excel render differently | low | XML facts tested in CI; owner's Excel check listed as open |

## 10. Expected file changes

- New: `qc6/xlsx_style.py`, `tests/test_xlsx_presentation.py`, `docs/implementation/PHASE_3_3_EXCEL_PRESENTATION.md`,
  `docs/implementation/phase-3-3/*-after.png`.
- Changed: `qc6/report_package.py`, `qc6/host_audit.py` (only if its sheets need kinds), `qc6/seo_report_render.py`,
  `qc6/workbook.py`, `qc6/internal_tickets.py`, `qc6/export.py`, `qc6/smt_report.py`, `qc6/jobs.py`; the audit
  doc (outcomes).
- Not changed: APIs, database, migrations, crawler, scoring, PDFs, frontend, dependencies.

Commit order: (1) shared module, (2) workbook-specific formatting, (3) conditional formatting, links and charts,
(4) tests, (5) docs.

### CI result (to be filled)

Run 51378100895 on `63de2b1` (https://github.com/shivtej1201/qc_6/actions/runs/51378100895):

- test: **success**
- wheels: **success** (16:13 UTC)
- macOS: **cancelled, never started**. GitHub: "The job was not acquired by Runner of type hosted even after
  multiple attempts … capacity constraints". Not retried, per the standing macOS rule. The same tree passed macOS in
  PR run 51334836054: `63de2b1`'s tree is identical to the tested head `edc1fae`.
