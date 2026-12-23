# Phase 3.3 — Excel presentation

Branch `report/p3-3-excel-presentation`, based on `main` at `63de2b1` (merge of PR #104). Audit:
`PHASE_3_3_EXCEL_PRESENTATION_AUDIT.md`. Plan and final inventory: `PHASE_3_3_EXCEL_PRESENTATION_IMPLEMENTATION_PLAN.md`.
Owner decisions applied: D1–D5 approved; links only on sheets with at most 10,000 data rows (configurable); the full
audit's Contents sheet first; budget +10% time and +10% size, or measured exceptions recorded for owner review;
vernacular SEO is a separate workstream (not here).

Scope: presentation only. No value changes, no rows or columns removed or reordered, no sheet renamed, no library
change (XlsxWriter 3.2.9, openpyxl 3.1.5), no compression (Phase 3.4), no Report Centre (Phase 3.5), no API or
database change, no number converted to text, no row limits. Phase 3.1 date cells and numeric HTTP statuses kept.

## 1. What changed

### D1 — one shared presentation module (`qc6/xlsx_style.py`)

One set of tokens and two adapters, so XlsxWriter and openpyxl books look the same:

- Tokens: ink `#14202A`, header fill `#E6ECEF` with a 2 px ink bottom border, Calibri 10, link ink `#1D5578`;
  severity colours (Critical, High, Medium, Low, Info), ticket priorities (P1–P4), SEO states (Fail, Warning, Pass,
  Not tested, Not applicable); `#,##0` for counts; the Phase 3.1 `DATE_FORMAT`; widths by column kind (URL 60,
  prose 50, text 30, date 20, short 14, number 12, capped at 80).
- Number rule: an integer in a column that counts something gets `#,##0` and stays an integer. Codes and identifiers
  keep `General`: HTTP status of any kind, answer, `#`, Sr.no, problem no., sitemap #, check, ID, code, year, port.
  Decimals (KB, ms, Share %, Completion %) keep `General`; the `%` columns hold 0–100, so no percent format.
- Links: only `http(s)` text of at most 2,079 characters with no spaces, quotes, angle brackets or control
  characters; one URL column per sheet; only on sheets with at most `link_max_rows()` data rows, never more than
  Excel's 65,530 per sheet. The cell text is the address itself, unchanged.
- `XwStyle` (XlsxWriter): formats created once per book; `list_sheet` (widths, header row, 30 pt header height,
  frozen header, print setup), `autofilter` over the rows written (none on an empty sheet), `empty_state`, `rules`
  (one `cell == word` conditional format per value over the column's data range), `row_writer` (per-column formats
  decided once), document properties.
- `OpStyle` (openpyxl write-only): the same helpers. Count and link cells copy one style array built per workbook
  instead of assigning the format on every cell (about 20% faster for counts and twice as fast for links on long
  sheets, same XML).
- Print setup everywhere: landscape, one page wide, header row repeated, footer with sheet name and `Page n of N`.
- Document properties everywhere: title, subject (`site · check #N`), author and company `QC V6`, keywords, comments.

### D2 — consistent worksheets

Every list sheet in every book now has the shared header, a width for every column (was: some columns at Excel's
8.43 default), a frozen header row, a filter over the full data range, counts in `#,##0`, Severity / Priority
colours where the column exists, and print settings. Key/value sheets (`Item` / `Value`) get no filter and format each
value by its own label (so `Check` stays `1234`, `Pages` shows `10,000`).

### D3 — workbook-specific

| Workbook | Change |
|---|---|
| Full audit workbook | **Contents sheet first**: title, site and check; then each sheet with what it holds, its data rows (`—` for key/value sheets) and an `Open` link to its A1. Created last (row counts are only known then) and moved to index 0. All other sheets keep their order. |
| SEO workbook | Shared header (was bold only, no fill, no wrap). Severity colours on `SEO problems`; state colours on every page-state column of `Pages`. Empty states on Canonical, Mobile and Hreflang tell two cases apart: the check stored relationship data but found none of that kind (for example *"No page in this check has hreflang annotations, so there is nothing to compare."*), or the check has no relationship data at all (*"Not tested: this check has no relationship data (its crawl file is missing, or the check was made before canonical, mobile and hreflang comparison existed)."*). `SEO problems` empty: *"No SEO problems were found in this check."* |
| Ticket attachment | Frozen header, filter, widths, links, counts, document properties; SEC-1B text cells unchanged (text that starts with `=` stays text). |
| One-sheet report | Column A frozen. Its tables start below a summary block (the pages table header is near row 10,200 at 10K), so a header-row freeze is impossible; freezing the item column is the usable alternative (correction of audit H2). Shared tokens for its colours; document properties with site and check. |
| Management report | Look and its 440 links kept. The 20 Pivot Summary status labels stay text: they are category labels in a pivot, not measurements, so converting them would be wrong (audit N2). Print setup on list sheets; document properties with site and check. |
| Package books and non-domain audit | Shared look, counts, colours, links, properties. Books with no Summary of their own get an **About** sheet, placed last so sheet 0 is unchanged: title, site, check, made by, made (UTC, a date cell) and the list of sheets. Non-domain already has a Summary, so no About. |
| URL list | Shared header, frozen, filtered, links, properties. |

### D4 — charts only on real data

- SEO workbook, `Elements`: a stacked bar of results by state per element, drawn from the sheet's own cells. Skipped
  when there is no element or every count is zero.
- Package `Issue_Summary.xlsx`, `Issues by type`: affected pages per issue type, from the sheet's own cells. Skipped
  with fewer than two issue types, more than 30, or no page counted.
- Placed to the right of the table, never over data. No chart on the large list books.

Deviation from the audit proposal: the audit suggested "problems by severity" on the SEO Summary. That needs derived
counts that are not cells of the book; the Elements chart plots cells that are already there, so nothing in the chart
cannot be checked against the sheet.

### D5 — selective hyperlinks

- `QC6_XLSX_LINK_MAX_ROWS` (default 10,000; whole numbers only; clamped to 0..65,530; `0` turns links off).
- Decided per sheet: a streamed sheet reads at most threshold + 1 rows ahead (`peek`) to know its size, then writes
  every row. Above the threshold the sheet is written as plain text, as before. Boundaries tested at 0, 1, 9,999,
  10,000 and 10,001 rows.
- The Contents sheet uses internal links (`'Sheet'!A1`), one per sheet.

## 2. Files

| File | Change |
|---|---|
| `qc6/xlsx_style.py` | New: tokens, rules, both adapters |
| `qc6/report_package.py` | `_Xlsx` on the shared style; properties; About sheet; Issue_Summary chart |
| `qc6/host_audit.py` | Properties for the non-domain audit |
| `qc6/workbook.py` | `_Book` on `OpStyle`; Contents first; properties |
| `qc6/seo_report_render.py` | Shared style; colours; empty states; chart; properties |
| `qc6/internal_tickets.py` | Attachment on `OpStyle`; freeze, filter, links, properties |
| `qc6/export.py` | Column A frozen; shared tokens; properties |
| `qc6/smt_report.py` | Properties from the shared helper; print setup on list sheets |
| `qc6/jobs.py` | URL list on the shared style |
| `tests/test_xlsx_presentation.py` | New: 63 tests (27 functions, some parametrised) |
| `tests/test_jobs.py` | Full audit sheet order now starts with Contents (owner decision) |

## 3. Tests

All on commit `0e8b3cc` (the last code commit; only this document and its pictures come after it).

| Suite | Result |
|---|---|
| `tests/test_xlsx_presentation.py` (new, 63) | **63 passed** |
| The 18 test files that touch a workbook writer | **1,200 passed** |
| Full backend suite (Postgres 16, with the Playwright UI tests) | **2,043 passed, 1 failed** (25 min 28 s) |
| Frontend: Vitest | **74 / 74 passed** |
| Frontend: `npm run build` (type check + Vite) | **passed** |
| Lint (pyflakes) on changed files | no new warnings (the existing ones are also on main) |

**The one failure** was `tests/test_jobs.py::test_report_cache_reuses_crawl_figures_but_reads_live_data_fresh`: two
management-report builds of the same check, a second apart, had different shared strings. What was found:

- It passes on its own, with the rest of `test_jobs.py` (20 / 20, fresh database), in 50 more back-to-back builds,
  and in the full test order up to and including `test_jobs.py` (471 / 471) on **both** this branch and main
  `63de2b1`. So it is intermittent, and was not reproduced on either tree.
- The cause is in code Phase 3.3 did not touch: ticket queries that take "the first" of tied rows without saying
  which (`LIMIT 1` without `ORDER BY` for a finding's detail, listed addresses without an outer order, texts of fixes
  with the same page count). Postgres may return tied rows in any order, so two reads of unchanged data can differ.
  Phase 3.3's change to `qc6/internal_tickets.py` is only the attachment writer (from line 432); the queries are
  above it and unchanged.
- A test that makes the ties on purpose and moves rows between reads fails on these queries (run on the stacked
  Phase 3.5 tree, where lines 1–431 of `internal_tickets.py` are identical to main) and passes once each pick has a
  tie-breaker. That fix is Phase 5 (F3, its own PR). Nothing was
  changed or skipped here to make this suite pass.

Classification: **pre-existing intermittent failure, not introduced by Phase 3.3**; fixed in Phase 5.

## 4. Data integrity

Every cell of every sheet of all 13 workbooks at 10K (the six on-request books and the seven package books) was read
back with openpyxl from the `main` build (`63de2b1`) and the Phase 3.3 build of the same check, and compared by value
**and type** (`p33compare.py`).

| Result | Count |
|---|---|
| Cells identical in value and type | **5,978,733** |
| Unexpected differences | **0** |
| Build time cells (the time the file was made) | 3 |
| Contents sheet added (full audit) | 1 |
| About sheet added (package books without a Summary) | 5 |
| Empty-state note added under a header-only SEO sheet (Canonical, Mobile, Hreflang) | 3 |

Sheet names and order are otherwise unchanged; row counts are unchanged on every existing sheet. Integers stay integers
(the `#,##0` format changes the display only), HTTP statuses stay numbers, Phase 3.1 date cells stay date cells.


## 5. Performance at 10K

`p33bench.py`, check of 10,000 pages (DB `p31perf`), same machine, `main` (`63de2b1`) against this branch
(`3e598f0`; later commits change only the Contents subtitle and About alignment). Six workbooks over HTTP (warm-up,
then best of 5); the report package in-process. Sizes are exact; times on this shared 4-core container vary by about
±10% between identical runs, so single-digit time differences are noise.

| Workbook | Time | Δ | Size | Δ | Links | Charts | Styles (cellXfs) |
|---|---|---|---|---|---|---|---|
| Management report | 1.88 → 1.89 s | +0.5% | 1,327,329 → 1,327,858 | +0.0% | 440 → 440 | 4 → 4 | 28 → 28 |
| Full audit workbook | 3.88 → 3.78 s | −2.6% | 9,662,153 → 9,808,598 | +1.5% | 0 → 10,529 | 0 | 5 → 8 |
| One-sheet report | 3.49 → 3.20 s | −8.3% | 6,175,821 → 6,175,952 | +0.0% | 0 | 1 → 1 | 18 → 18 |
| Non-domain audit | 0.03 → 0.03 s | 0% | 2,029,056 → 2,029,401 | +0.0% | 0 → 1 | 0 | 2 → 5 |
| SEO workbook | 0.04 → 0.04 s | 0% | 754,268 → 864,898 | **+14.7%** | 0 → 10,000 | 0 → 1 | 3 → 6 |
| Ticket attachment (10K pages) | 0.77 → 1.17 s | **+51.9%** | 216,249 → 330,961 | **+53.0%** | 0 → 10,000 | 0 | 2 → 4 |
| Report package (7 books + CSVs) | 12.52 → 13.80 s | **+10.2%** | | | | | |
| Package `Issue_Summary.xlsx` | | | 7,489 → 11,767 | **+57.1%** | 0 → 7 | 0 → 1 | 2 → 7 |
| Package `URL_Audit.xlsx` | | | 1,420,229 → 1,425,547 | +0.4% | 0 | 0 | 2 → 6 |
| Package `Image_Audit.xlsx` | | | 6,351 → 7,546 | **+18.8%** | 0 | 0 | 2 → 6 |
| Package `Schema_Audit.xlsx` | | | 702,223 → 950,940 | **+35.4%** | 0 → 20,000 | 0 | 2 → 7 |
| Package `Page_Weight_Audit.xlsx` | | | 483,324 → 628,884 | **+30.1%** | 0 → 12,006 | 0 | 2 → 7 |
| Package `Non_Domain_URL_Audit.xlsx` | | | 2,034,429 → 2,035,906 | +0.1% | 0 → 1 | 0 | 2 → 5 |

Peak memory over HTTP: unchanged within 5 MB for every workbook. Report package process peak: 51 → 89 MB.

**Where the cost comes from (same benchmark with `QC6_XLSX_LINK_MAX_ROWS=0`, links off):**

| Workbook | Size Δ with links | Size Δ without links | Time Δ with links | Time Δ without links |
|---|---|---|---|---|
| SEO workbook | +14.7% | +0.9% | 0% | 0% |
| Ticket attachment | +53.0% | +0.3% | +51.9% (+0.40 s) | +4.2% |
| Schema_Audit | +35.4% | +1.6% | | |
| Page_Weight_Audit | +30.1% | +2.9% | | |
| Report package | | | +10.2% | +14.5%* |
| Package peak memory | 51 → 89 MB | 51 → 51 MB | | |

\* The links-off package run came before the `write_row` change (`3e598f0`); under the profiler that change brought
the package's extra work down to about 3%. Wall time for the package swings 11.9–16.1 s between identical runs of
`main` on this machine.

**Measured exceptions for owner review** (budget: +10% time and +10% size):

1. **Hyperlinks (owner decision, 10,000-row threshold):** each link adds about 11 bytes compressed (the address is
   stored a second time, in the sheet's relationships) and openpyxl/XlsxWriter keep the link list in memory until
   the sheet closes. That is why the SEO workbook (+14.7%), the ticket attachment (+53%, +0.40 s), Schema_Audit
   (+35%) and Page_Weight_Audit (+30%) are over budget, and the package process peaks at 89 MB. With links off the
   same books are within budget (+0.3% to +2.9% size). Lowering `QC6_XLSX_LINK_MAX_ROWS` (for example to 1,000)
   or setting it to 0 brings them back; the default stays at the owner's 10,000.
2. **Two tiny books:** `Issue_Summary.xlsx` (+4.3 KB: chart and styles) and `Image_Audit.xlsx` (+1.2 KB: styles and
   the About sheet). The percentage is large because the files are 6–8 KB.
3. **Report package time +10.2%** (+1.3 s on 12.5 s), at the edge of the budget and inside this machine's noise.


## 6. Open-file checks

- **LibreOffice 7 (headless):** all 13 workbooks at 10K opened and converted to CSV with exit 0 and one CSV per
  sheet (sheet counts match). Row counts match openpyxl on the largest sheets: QC Problem Pages 156,828; one-sheet
  167,055; SEO Pages 10,001; ticket Affected pages 10,001; Schema Pages 10,001.
- **openpyxl:** every workbook re-read in full (the integrity comparison above).
- **Screenshots** (first 30 rows of each sheet, rendered through LibreOffice HTML and Chromium; layout, widths,
  header style, colours, links and charts, not Excel's own rendering):
  `docs/implementation/phase-3-3/d-after-full-audit-and-ticket.png`, `e-after-seo-and-package.png`. Compare with
  the audit's `a`, `b` and `c` images.
- **Microsoft Excel:** not available in this environment. Not tested.


## 7. Not done, and open items

- Real Microsoft Excel (Windows and macOS) was not available here: files were opened with openpyxl and LibreOffice 7.
  Opening them in Excel is left to the owner.
- Bajaj Mall vernacular SEO: separate workstream, not in this phase.
- The management report's look (brand Dashboard) was kept on purpose; only properties and print setup changed.
