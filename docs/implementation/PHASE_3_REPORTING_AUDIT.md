# Phase 3.0: reporting audit (read-only)

**Status:** for owner review. Nothing in this phase changes application code. Phase 3.1 starts only after approval.
**Baseline:** main `f4ccf45` (PR 102 merged on 23 December 2026). PR 102 changed no file under `qc6/`, `engine/` or
`tests/`, so every measurement below, taken on that backend, holds for this main.
**Data:** the 10,000-page benchmark check (check 1: 10,000 pages, 429,970 links, 10,651 unique URLs), copied into a
scratch database. No production data and nothing above 10K URLs.
**Naming:** this "Phase 3" is the UI revamp's Phase 3 (reporting intelligence). The older `PHASE_3_3_*` and `PHASE_3_4_*`
files in this folder belong to an earlier, unrelated phase numbering (fix hygiene and fix counts).

Summary of what the audit found:

1. **Reports are mostly correct and reconcile.** The health score recomputes from its five parts with the approved
   weights (0.35 × 99.7 + 0.25 × 0 + 0.20 × 0.2 + 0.10 × 85 + 0.10 × 0 = 43.4). Page, link and problem totals agree
   wherever two reports count the same thing.
2. **Five correctness defects** are confirmed (section 6). The worst: in a per-check Excel file, ticket counts are
   site-wide current values, not that check's; the one-sheet export names the retired formula `qcv6-health-1.0`; and the
   full audit workbook stores 156,626 HTTP statuses and 51,201 dates as text.
3. **Excel is generated in the request, up to 21.7 s**, and history covers only the complete report ZIP. On-request
   files are never recorded, so they have no history, size or retry.
4. **Workbook size is driven by cell volume, not styles.** Style records number 2–28 per workbook and only the
   management report uses shared strings. Phase 0's prototype (dropping redundant cell addresses) cut sizes by
   55–81% with identical values. It still needs your Excel check before any code.
5. **Presentation is uneven.** Two of six workbooks set a number format (international `#,##0`), none writes a real
   date cell, and only the management report has hyperlinks.

---

## 1. Current architecture

```
Crawl (V5 engine, worker)                       Report builders (qc6/)                         Delivery
-------------------------                       ----------------------                         --------
runs/<id>/coverage.db  (SQLite WAL,      ──►  export.py      one-sheet XLSX / CSV / ZIP    ──►  in the request (StreamingResponse,
  pages, links, validation cache,             workbook.py    full audit workbook (25 sh.)        Response or FileResponse)
  relationships, page analysis)               smt_report.py  management report (charts)
runs/<id>/page_analysis.db                    host_audit.py  non-domain URL audit
runs/<id>/facts/*.parquet (links, images)     seo_report.py + seo_report_render.py
runs/<id>/seo_summary*.json (cache)                          SEO workbook, SEO HTML/PDF
Postgres: runs, pages, templates, fixes,      report.py      executive summary HTML/PDF
  findings, fix_counts, issue_tickets,        internal_tickets.py  ticket attachment XLSX
  url_lists, members, reports                 report_package.py    complete report ZIP   ──►  worker report loop → runs/<id>/package/
                                              report_cache.py      in-memory, exact-input cache    `reports` row → /reports/{id}/download
```

- **Reading:** every builder reads the check's own SQLite files read-only (`qc6/sqlite_ro.py`, `mode=ro` URIs) and
  Postgres for fixes, findings, tickets and templates. `smt_report` builds temporary tables on its read-only
  connection; nothing writes to crawl data during reporting.
- **Writing:** two libraries are used. XlsxWriter writes the one-sheet export (`export.py`), the management report
  (`smt_report.py`, charts and shared strings), the SEO workbook (`seo_report_render.py`), the package's workbooks
  (`report_package._Xlsx`) and the non-domain audit (`host_audit.py`, through `_Xlsx`), mostly in `constant_memory`
  mode (inline strings). openpyxl write-only writes the full audit workbook (`workbook.py`) and the ticket attachment
  (`internal_tickets.py`). (Corrected in Phase 3.1: the first version of this audit listed the SEO workbook, the
  package and the non-domain audit under openpyxl.)
- **PDF:** HTML rendered in Python (`report.py`, `seo_report_render.py`) and printed by local Chromium through
  Playwright (`report.to_pdf`). The browser launches per request, one PDF at a time (`_pdf_lock`), with scripts off and
  every network request refused. If Chromium is missing, the API returns 503 and points to the HTML version.
- **Background work:** only the complete report package is built in the background. The worker runner enqueues it
  when a check finishes (`workers/runner.py:465`) and builds it in its report loop (`runner.py:530`, `FOR UPDATE SKIP
  LOCKED`, recovery of stale `building` rows). Everything else is built inside the HTTP request.
- **Caching:** `report_cache` caches whole Excel files and slow crawl-file aggregates in process memory (8 entries,
  200 MB cap), keyed on the SQLite files' size and mtime plus a digest of every live input. Separately,
  `seo_report.summary` caches the SEO summary as JSON next to the crawl file.
- **Concurrency guards:** the SEO workbook builds one at a time (`_SEO_WORKBOOK_BUILDS`, measured event-loop stalls of
  1.2 s with 4 at once), and PDFs one at a time. The other Excel builds have no limit, beyond running in a thread.
- **Safety:** formula injection is guarded by `qc6/sheet_safe.py` (SEC-1B) and by each writer's own prefix check;
  every XlsxWriter workbook turns `strings_to_formulas` off. `workbook.py` keeps a second, older check (a leading `= + - @` only). Downloads of
  stored files check that the path is inside `runs/<id>/`.

## 2. Backend file inventory

| File | Lines | Role | Library |
|---|---|---|---|
| `qc6/api/app.py` (report sections) | ~600 of 3,900 | 24 report and export endpoints (section 4) | FastAPI |
| `qc6/export.py` | 528 | One-sheet report: summary, problems, every page × problem; CSV stream, XLSX, CSV ZIP; inputs of the full workbook | XlsxWriter, csv |
| `qc6/workbook.py` | 496 | Full audit workbook (V5 layout, 25 sheets) | openpyxl write-only |
| `qc6/smt_report.py` | 644 | Management report: dashboard with 4 charts, pivot summary, non-200 links, tickets, problem links | XlsxWriter |
| `qc6/host_audit.py` | 356 | Non-domain / environment URL audit (QA, UAT, dev hosts) | XlsxWriter (`report_package._Xlsx`) |
| `qc6/seo_report.py` | 359 | SEO summary (counts per element and rule, top problems), JSON cache, compare | — |
| `qc6/seo_report_render.py` | 332 | SEO HTML (executive, technical, one page) and the SEO workbook | XlsxWriter |
| `qc6/report.py` | 319 | Executive summary HTML, `to_pdf` (Chromium) | Playwright |
| `qc6/report_package.py` | 612 | Complete report ZIP: 7 workbooks, 20 CSVs and a README; queue, recovery, `reports` rows | XlsxWriter, csv, zipfile |
| `qc6/report_cache.py` | 119 | Exact-input in-memory cache, single-flight | — |
| `qc6/internal_tickets.py` | 429 | Ticket groups and the ticket attachment workbook | openpyxl write-only |
| `qc6/fix_counts.py` | 173 | Per-check counted pages for each fix (Phase 3.4 of the earlier numbering) | — |
| `qc6/sheet_safe.py` | 68 | Formula-injection guard for cells | — |
| `qc6/facts.py`, `qc6/data_explorer.py` | 265, — | Link and image CSV export, ad-hoc SQL CSV | DuckDB |
| `engine/qcv5/reports/on_page_csv_packager.py` | 963 | V5 CSV package reused inside the ZIP (`data/`) | csv |
| `qc6/db/migrations/019_reports.sql`, `021_report_queue.sql` | — | `reports` table: run, site, kind (free text), file name and type, path, status (`queued`, `building`, `ready`, `failed`, `replaced`, `deleted`), size, files, detail JSON, error, downloads, timestamps | Postgres |

## 3. Frontend file inventory

| File | What it does for reports |
|---|---|
| `web/src/views/Reports.tsx` (175 lines) | Reports screen: the site's last 50 checks, ten per page; per check the summary (preview, PDF), the complete report (via `ReportPackage`), and seven Excel and data files. On-request files show "Preparing… N s" and can't be requested twice at once. Polls every 5 s while a check or package is pending. |
| `web/src/views/Start.tsx` (`ReportPackage`, ~60 lines) | Complete report status: queued, building, ready (size, files, download), failed (error, Try again → rebuild). |
| `web/src/views/SeoReport.tsx` | SEO executive PDF, technical PDF, SEO workbook. |
| `web/src/ui.tsx` (`DownloadMenu`) | The download menu on site screens: the same files, with or without `?run=` (without it, the latest check). |
| `web/src/views/Tickets.tsx` | Ticket CSV and each ticket's attachment workbook. |
| `web/src/api.ts` | `siteReports`, `runReports`, `buildReport`, `getFile` (blob download with the file name from the header), CSV link builders for inventory, compare, growth, extract, links and images, logs. |

## 4. API mapping

Every frontend action and the endpoint it calls. "Request" = built inside the HTTP request; "Worker" = background.

| Frontend action | Endpoint | Built | Run-scoped |
|---|---|---|---|
| Reports screen list | `GET /api/v2/sites/{id}/reports` | read-only | lists checks |
| Complete report status | `GET /api/v2/runs/{run}/reports` | read-only | yes |
| Complete report: build / try again | `POST /api/v2/runs/{run}/reports` (202) | Worker | yes |
| Complete report: download | `GET /api/v2/reports/{id}/download`, `GET /runs/{run}/report.zip`, `/runs/{run}/package.zip` | stored file | yes |
| Summary preview / PDF | `GET /sites/{id}/report.html?run=` / `report.pdf?run=` | Request (PDF ≈1.3 s) | with `run`; without it, the latest check **plus current fix states** |
| Management report | `GET /sites/{id}/export.report.xlsx?run=` | Request (9–16 s) | yes, except tickets (D1) |
| Full audit workbook | `GET /sites/{id}/export.workbook.xlsx?run=` | Request (21.7 s) | yes, except tickets (D1) |
| Excel, one sheet / CSV / ZIP | `GET /sites/{id}/export.xlsx` / `.csv` / `.zip?run=` | Request (13 s / streamed / 2.8 s) | yes; without `run`, the latest whole-site check |
| Non-domain URL audit | `GET /runs/{run}/non-domain.xlsx` | Request (4.4 s) | yes |
| SEO executive / technical PDF, SEO workbook | `GET /runs/{run}/seo/report.pdf[?audience=technical]`, `.xlsx` | Request (0.6 s / 1.5 s) | yes |
| One page's SEO report | `GET /runs/{run}/seo/page-report.html/.pdf?url=` | Request | yes |
| Ticket attachment | `GET /sites/{id}/internal-tickets/{tid}/attachment.xlsx` | Request (0.7 s) | site-wide by design |
| Crawl file | `GET /sites/{id}/runs/{run}/crawl-file` | stored | yes |
| Other screen CSVs (inventory, compare, growth, extract, links and images, logs, explore, URL lists, tickets) | about a dozen `*.csv` endpoints | Request | per screen |

There is no endpoint to list, retry or re-download an on-request Excel or PDF file: each is rebuilt on every click.

## 5. Existing report formats

| Format | Reports |
|---|---|
| PDF (Chromium) | Executive summary; SEO executive; SEO technical; one page's SEO report |
| HTML | The same four, viewable in the browser (strict CSP) |
| Excel | Management report; full audit workbook; one sheet; non-domain audit; SEO workbook; ticket attachment; 7 workbooks inside the ZIP (`Crawl_Summary` = the management report, `Issue_Summary`, `URL_Audit`, `Image_Audit`, `Schema_Audit`, `Page_Weight_Audit`, `Non_Domain_URL_Audit`) |
| CSV | One-sheet report (streamed); 20 CSVs in the ZIP (`data/`, including 429,970 link rows); about a dozen screen CSVs |
| ZIP | One-sheet CSV compressed; complete report package (stored, recorded in `reports`) |

## 6. Data integrity risks

Confirmed defects (each reproduced on the 10K check or read in the code, with its location):

| # | Finding | Evidence | Effect |
|---|---|---|---|
| D1 | **Ticket counts are not run-scoped.** For a per-check Excel file, `internal_tickets.list_for_site(run_id=…)` chooses tickets seen in that check, but their counts (`open_fixes`, `pages_sum`, regressed, last seen) come from `GROUPS_SQL`, which aggregates every fix of the site as it is now | `internal_tickets.py:225-233, 250-253`; used by `smt_report.report_file` and `export._workbook_inputs` | The Tickets sheet of check N changes after check N+1 or a status change. Not visible on a site with one check, so it needs a two-check test |
| D2 | **Stale formula name.** The one-sheet export labels the score "Health score (qcv6-health-1.0)" | `export.py:90`; the formula in use is `FORMULA = "qcv6-health-2.0"` (`domain/score.py:10`) | Wrong label on a correct score |
| D3 | **Numbers stored as text.** The full audit workbook's "QC Problem Pages" sheet writes the HTTP status (Answer) as text: 156,626 cells. The one-sheet export writes the same values as numbers | Cell-type scan of the downloaded file | Filtering and sorting by status behave as text; the column disagrees with the one-sheet export |
| D4 | **Dates stored as text, in four formats.** No workbook has a real date cell. The full audit workbook has 51,201 `checked_at` values like `2026-12-22T15:59:28.007696Z`; the SEO workbook uses `+00:00` with microseconds; the one-sheet export uses `22 Dec 2026 15:59`; the full audit summary uses `2026-12-22 15:59` | Cell-type scan | Dates can't be sorted or filtered as dates; readers see four styles |
| D5 | **Registrable domain wrong for IP hosts.** `host_audit.registrable("127.0.0.1")` returns `0.1`, shown as "Primary domain" | non-domain workbook, Summary and 30,000 rows | Affects IP-address sites only (local and test). A real domain is unaffected |

Risks to design around (not defects today):

- **Summary without `run` mixes two times.** `report.pdf` without `?run=` shows the latest check and the site's fixes
  as they are now (documented in `report.gather`). The Reports screen always passes `run`; the download menu does not
  when it is opened without a check. A Report Centre must always name the check.
- **Same word, different unit.** "Broken links" is 50 (unique URLs) in the management report and 10,000
  (relationships) in the full audit workbook. Both are right and both are labelled, but a reader comparing files sees
  different numbers. Likewise "SEO problems found" 10,190 (SEO rules only) vs "New problems in this check" 10,197
  (all rules).
- **Empty outputs.** The ZIP always contains `Image_Audit.xlsx`, with 0 rows when a check has no images. The brief
  asks for no empty sheets; removing a file from the package changes its layout, so it needs a decision (keep with a
  "No images found" row, or leave out and say so in `README.txt`).
- **Not byte-deterministic.** Two builds of the same check differ by 2–4 bytes (build time in the file). Cell content
  is identical. Tests should compare cell values, not bytes.
- **Missing vs zero.** The one-sheet export writes "not scored (spot check)" instead of a blank. Elsewhere, an empty
  cell sometimes means 0 and sometimes "not measured" (for example `Image_Audit` vs a check that didn't collect
  images). Each needs a rule in Phase 3.1.

## 7. Performance bottlenecks

Measured on the 10K check, one fresh server per export (cold in-process cache). Times are two runs; peak memory is the
server process above its idle size (Chromium's own memory is not included for PDFs).

| Export | Time (s) | Server peak (MB) | Note |
|---|---|---|---|
| Full audit workbook | 21.7 / 21.7 | +70 | Built in the request; page rows spilled to a temporary CSV first |
| Management report | 15.8 / 9.1 | +114 | Highest memory: crawl-file aggregates held for charts; first run on a cold file cache |
| Excel, one sheet | 12.9 / 13.6 | +27 | 167,055 rows, every cell styled |
| Non-domain audit | 4.4 / 4.3 | +16 | |
| CSV (streamed) / CSV ZIP | 2.7 / 2.8 | +26 / +24 | 21.4 MB CSV; 0.53 MB ZIP |
| SEO workbook | 1.5 / 1.4 | +41 | Summary detail read only on a cache miss |
| Executive summary PDF | 1.3 | +28 | Launches Chromium per request |
| SEO executive / technical PDF | 0.6 / 0.6 | +26 | |
| Ticket attachment (10K pages) | 0.7 | +28 | |
| Complete report package (worker) | 26.5 | 130 total | 20.7 MB ZIP, 28 files, 234 MB uncompressed |

Bottlenecks, in order of user impact:

1. **Long builds inside the request.** The full audit workbook keeps an HTTP request open for 22 s; the screen shows
   "Preparing… N s". The worker already runs a report loop that could take these builds.
2. **Repeated identical work.** The management report is built twice for a finished check: once in the package
   (`Crawl_Summary.xlsx`) and again on every click. The in-memory cache helps only within one server process, and
   only until something evicts it.
3. **Chromium launch per PDF** (about 0.5 s of each PDF). Acceptable at today's volume; it matters once PDFs grow
   (technical report) or are batched.
4. **Opening cost for the reader.** The full audit workbook is 9.7 MB on disk but 139.8 MB of XML inside. openpyxl
   needs 25.7 s and 61 MB to read it streaming, or 28.7 s and 1,150 MB to load it fully. Excel's own figures are not
   available here.
5. **No N+1 queries were found** in the builders: page rows come from one server-side cursor, tickets and texts in
   batched queries. `_ticket_texts` scans every fix of the site per request, which is fine at 10K fixes.

## 8. Excel size problems

The six workbooks (the same six as Phase 0's sample set). Inspection reads each file's parts directly; parsing is
openpyxl in a fresh process (peak memory from that process's own high-water mark).

| Workbook | Size (MB) | XML inside (MB) | Sheets | Rows | Widest | Cells | Styles (cell formats / fonts / fills / number formats / differential) | Shared strings | Inline strings | Images | Charts | Formulas | Generation (s) | Server peak (MB) | Parse, streaming | Parse, full load |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Management report | 1.33 | 13.2 | 5 | 30,300 | 22 | 352,847 | 28 / 16 / 12 / 2 / 4 | 261,607 refs, 10,513 unique | 0 | 0 | 4 | 0 | 15.8 / 9.1 | +114 | 1.6 s, 49 MB | 2.4 s, 195 MB |
| Full audit workbook | 9.69 | 139.8 | 25 | 208,437 | 22 | 2,500,478 | 4 / 3 / 4 / 0 / 0 | none | 2,146,955 | 0 | 0 | 0 | 21.7 / 21.7 | +70 | 25.7 s, 61 MB | 28.7 s, 1,150 MB |
| Excel, one sheet | 6.19 | 94.5 | 1 | 167,055 | 14 | 1,711,134 | 16 / 12 / 9 / 1 / 5 | none | 912,398 | 0 | 1 | 0 | 12.9 / 13.6 | +27 | 11.2 s, 59 MB | 17.7 s, 753 MB |
| Non-domain audit | 2.03 | 35.2 | 5 | 30,029 | 18 | 540,118 | 2 / 2 / 3 / 0 / 0 | none | 480,099 | 0 | 0 | 0 | 4.4 / 4.3 | +16 | 4.9 s, 48 MB | 6.9 s, 273 MB |
| SEO workbook | 0.75 | 14.2 | 8 | 20,371 | 14 | 222,845 | 2 / 2 / 2 / 0 / 0 | none | 201,882 | 0 | 0 | 0 | 1.5 / 1.4 | +41 | 2.0 s, 47 MB | 2.4 s, 140 MB |
| Ticket attachment (10K pages) | 0.22 | 3.0 | 2 | 10,048 | 4 | 40,096 | 2 / 2 / 3 / 0 / 0 | none | 30,096 | 0 | 0 | 0 | 0.7 / 0.7 | +28 | 0.6 s, 47 MB | 0.4 s, 63 MB |

Features present (to be preserved by any optimisation): freeze panes on 39 sheets, autofilters on 31 (the one-sheet export has a filter but no freeze panes; the ticket attachment has neither), merged cells (63,
management report and one sheet), conditional formatting (9 ranges; the management report's data bars use an Excel
extension that openpyxl drops when it re-saves), 440 hyperlinks (management report only), 5 charts, 1 hidden column,
31 defined names. No images, no formulas, no data validation, no hidden rows. Every part uses ZIP deflate.

Where the size comes from (Phase 0 measurements, unchanged by any later commit):

- **Cell addresses.** About 81% of a large sheet's compressed size is the per-cell reference attribute (`r="A123"`).
  Excel doesn't require it when cells are in order. Phase 0's prototype dropped it only where a cell is the next
  column in its row: 55–81% smaller files; openpyxl re-read all 208,437 + 167,055 rows with 0 differences, and
  LibreOffice converted original and rewritten files to byte-identical CSV. **Microsoft Excel has not opened these
  files yet** (Phase 0 decision 2), so this stays a hypothesis until it does.
- **Not the usual suspects.** Style records are 2–28 per workbook (no style bloat). Shared strings made the files 1–4%
  larger and doubled writer memory in the Phase 0 trial (the data has few repeats). ZIP level 9 saves only 2–6%.
- **No formatting on empty ranges** was found: styled cells are the data cells (the one-sheet export styles all
  1.7 million of them, through 16 formats).
- **Real reductions beyond the prototype** come from not repeating data: the full audit workbook repeats
  per-relationship rows that the CSV package already holds. Removing sheets is a content change and needs a decision,
  not a compressor.

No compression percentage is claimed for Phase 3.4 yet: it will be measured on these six files after Phase 3.3 changes
the number and date formats (which change the XML).

Number formats today: `#,##0` (international grouping) in the management report and the one-sheet export; nothing
elsewhere, so counts show as `10000`. Excel has no built-in Indian grouping. The usual custom format
`[>=10000000]##\,##\,##\,##0;[>=100000]##\,##\,##0;##,##0` keeps the cell numeric and shows `4,29,970`. It needs your
Excel check: its third section uses the computer's own thousands separator, and negative numbers (only in change
columns) fall into that third section, so they show with ordinary grouping.

## 9. Existing test coverage

Backend tests that open report outputs: `test_seo_report` (19), `test_fix_counts` (19, per-check counts in reports),
`test_sheet_safe` (12, formula injection per writer), `test_report_cache` (10), `test_report_score` (8, summary score),
`test_reports_screen` (7, Reports API and package), `test_export` (4), `test_host_audit` (3), `test_e2e_reports` (2,
browser), `test_e2e_seo_report` (browser). Line coverage of the report modules (Phase 1 baseline): `report.py` 96%,
`seo_report.py` 94%, all of `qc6/` 91%.

Gaps that matter for Phase 3:

- **No test imports `smt_report`** (the management report): it is exercised only through endpoints. No test calls
  `to_pdf` directly or checks PDF content or page count.
- **No cross-report reconciliation test**: nothing compares totals between two reports of the same check.
- **No run-isolation test with two checks** (the reason D1 went unnoticed).
- **No test checks workbook features**: freeze panes, filters, number formats, hyperlinks, charts, cell types.
- **No large-report test** beyond the manual 10K benchmark.
- **Frontend:** no Vitest test covers the Reports screen; `test_reports_screen` checks it from Python.

## 10. Proposed implementation plan

Each step keeps the existing architecture: the same builders, libraries, worker loop and `reports` table. There is no
new queue, service or database, and no scoring, crawl or fix-identity change.

**3.1 Report correctness and data.**
Fix D1–D5:

- D1: ticket counts from the check's own findings and `fix_counts`, as `report.gather` already does for problems.
- D2: read `FORMULA`.
- D3: write the status as a number.
- D4: real date cells with one date format.
- D5: an IP host is its own domain.

Then add rules for missing vs zero, a reconciliation test over one fixture (pages, links, unique URLs, broken,
redirects, problems by severity, score parts) and a two-check run-isolation test for every builder. Determinism is
tested on cell values. No new data layer: the builders already share one read path.

**3.2 PDF.**
Keep HTML + Chromium:

- headers, footers and page numbers (Chromium's header and footer templates);
- page-break rules and severity markers;
- one shared stylesheet for the four reports;
- executive and technical sections only where the data exists (the SEO summary has 12 elements, canonical, mobile and
  hreflang records, indexability; the summary has score parts, history, comparison);
- a technical report with top-N lists that point to the workbook for the full list, so PDFs stay bounded at 10K pages;
- one reused browser per server instead of one per PDF, if measurement shows it pays.

**3.3 Excel presentation.**
One small presentation helper used by the seven writers (header style, widths, freeze, filter, number and date formats,
hyperlinks, severity styles), in both libraries, without merging the writers. It covers:

- the Indian number format (after your Excel check), with values kept numeric;
- hyperlinks on URL columns up to Excel's limit of 65,530 per sheet, plain text beyond it, said in a note;
- empty sheets and files handled by the rule you choose.

**3.4 Excel size.**
Measure the six files again after 3.3, then:

- the streaming cell-address rewrite (XML-aware, never blind recompression);
- avoid styling cells that need no format;
- ZIP level per measurement.

Every output is re-read and compared cell by cell (values, types, number formats, hyperlinks, sheet names and order,
filters, freeze panes, charts, conditional formats, merged cells, hidden columns). On any difference or error, the
original is kept, the error recorded, and the original delivered. The rewrite ships behind a setting, workbook by
workbook, after the Excel check.

**3.5 Report Centre.**
Record every on-request Excel and PDF build in `reports` (kind = report type; the table already allows any kind). Build
them in the worker's existing report loop with status, error, retry, size, timestamps and downloads, and keep a ready
file for reuse instead of rebuilding.

- The existing download URLs keep working: they build in the request, or serve the stored file when one is ready for
  the same inputs.
- New API, additive only: `POST /runs/{run}/reports` accepts an optional `{"kind": ...}`, and `GET` lists every kind.
  This is the API change that needs your approval.
- The Reports screen is rebuilt on the Phase 1 design system with real states only: queued, building, ready, failed,
  retry, history, size, time.

## 11. PR boundaries

| PR | Branch | Contents | Depends on |
|---|---|---|---|
| 1 | `report/p3-1-correctness` | D1–D5, missing-vs-zero rules, reconciliation, run-isolation and determinism tests | — |
| 2 | `report/p3-2-pdf` | PDF presentation, technical report sections, PDF tests (content, pages, empty and missing data, 10K) | 1 |
| 3 | `report/p3-3-excel-presentation` | Presentation helper, number and date formats, hyperlinks, empty-sheet rule, workbook feature tests | 1; your Excel check for the Indian format |
| 4 | `report/p3-4-excel-size` | Size measurement, safe optimisations, validation and fallback, results table | 3; your Excel check for the address rewrite |
| 5 | `report/p3-5-report-centre` | Recorded builds in the worker loop, additive API, Report Centre UI, API and Vitest tests | 1 (and 3 and 4, for what it lists) |

This is the brief's order, with two changes the audit supports. PR 2 and PR 3 are independent after PR 1, so either can
go first. PR 4 must follow PR 3, because the formats change the XML that PR 4 compresses.

## 12. Risk register

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Excel rejects or repairs files without redundant cell addresses | Unknown until checked | High: corrupted-looking files | Your check in Excel on Windows and macOS before code; behind a setting; every output re-read; original kept on failure |
| Indian number format shows wrongly in some Excel locales | Medium | Medium | Excel check on your machines; values stay numeric, so only the display is at stake; fallback to `#,##0` per setting |
| Fixing D1 changes ticket numbers people have seen in old files | Certain for multi-check sites | Low: old numbers were wrong | Say so in the release note; the files are rebuilt on request anyway |
| Moving builds to the worker leaves files stuck when no worker runs | Medium (local launcher without worker) | Medium | Keep the in-request path as fallback; show "worker not running" (the package already shows "Waiting for the worker") |
| openpyxl-based validation can't read Excel extensions (data bars) | Certain for the management report | Medium | Validate XML parts directly for features openpyxl drops; never re-save through openpyxl |
| Hyperlinks beyond 65,530 per sheet | Certain on large sheets | Low | Link the first 65,530, note the rest |
| Technical PDF grows large at 10K pages | Medium | Medium | Top-N lists in the PDF, full lists in the workbook; a 10K PDF test with page-count and memory limits |
| Recording on-request builds fills the disk | Low | Medium | One ready file per check and kind; older ones marked `replaced` and deleted, as the package already does |
| Changing date cells breaks someone's formulas or imports | Low | Low | Release note; CSVs keep their current text format |
| Formula-injection guard lost in a rewrite | Low | High | Keep `sheet_safe`; merge `workbook.py`'s older check into it; one injection test per writer before touching it |

Decisions needed from you before Phase 3.1:

1. Approve the plan and PR order above.
2. Run the Excel check (Phase 0 decision 2) if not done yet. It gates the Indian format in PR 3 and the address
   rewrite in PR 4. I can provide the sample files.
3. Empty outputs: keep `Image_Audit.xlsx` with a "No images found" row, or leave it out of the ZIP and say so in
   `README.txt`.
4. Approve the additive API change for the Report Centre (`POST /runs/{run}/reports` with an optional kind, `GET`
   listing every kind). No migration is needed.

---

### Method

- Six workbooks, the CSVs and three PDFs fetched from a fresh uvicorn server each (local launcher mode, scratch
  database, copied 10K check). Generation time came from curl, and server peak memory from `VmHWM` reset after a
  warm-up request. Two runs each for the workbooks and CSVs.
- Each file inspected part by part (styles, shared strings, sheets, cells, features), parsed by openpyxl 3.1.5
  streaming and fully in a fresh process, and cell types scanned (numbers and dates stored as text).
- The package built once with `report_package.build_for_run` against a cloned database and a copied data folder.
- Code read: the files in section 2 and the screens in section 3.
