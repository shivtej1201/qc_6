# Phase 3.3 — Excel presentation

Branch `report/p3-3-excel-presentation`, based on `main` at `63de2b1` (merge of PR #104). **Merged into `main` by PR
#105 on the owner's approval (merge commit `887fdfd`, whose tree is identical to `4ec269c`).** Exact source validated
below: `4ec269c` (last code commit `0e8b3cc`; `4ec269c` adds only this document and its pictures). Sections 3, 5, 6
and 7 were rewritten after the final validation gate (24 Dec 2026) and replace the preliminary results that were
here at merge time; §8 lists what changed and why. Audit:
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

All on the exact final source `4ec269c` (worktree clean), Python 3.13, Postgres 16, 24 Dec 2026:

| Suite | Result | Category |
|---|---|---|
| Focused: `tests/test_xlsx_presentation.py` | **63 passed** | Tested locally |
| Phase 3.1 report correctness: `tests/test_report_correctness.py` | **35 passed** | Tested locally |
| Related report and ticket suites (jobs 20, report cache 10, ticket 21, export, host audit, SEO report, PDF reports, report score, reports screen) | all passed (see the full run) | Tested locally |
| End-to-end (Playwright, 12 files incl. reports, responsive, UI, SEO report) | **42 passed** | Tested locally |
| **Complete backend suite** | **2,044 passed, 0 failed** (23 min 22 s) | Tested locally |
| Same suite, same order, on the baseline `main` `63de2b1` | **1,981 passed, 0 failed** (23 min 8 s); test by test, the only difference is the 63 new `test_xlsx_presentation.py` tests | Tested locally |
| Frontend unit tests (Vitest) | **74 / 74 passed** | Tested locally |
| Frontend type-check (`tsc --noEmit`) | **passed** | Tested locally |
| Frontend production build (`vite build`, to a scratch folder) | **passed; output byte-identical to the committed `web/dist`** | Tested locally |
| CI on `4ec269c` (push run) | test, wheels, macOS **all passed** | CI passed |
| CI on `4ec269c` (PR #105 run) | test and wheels passed; macOS **cancelled** (shown as a failed run; the same commit passed macOS on the push run) | CI passed (macOS cancelled once) |
| CI on `main` `887fdfd` after the merge (push run) | test, wheels, macOS **all passed** | CI passed |

**The intermittent failure seen once before merge.** In the pre-merge full run on `0e8b3cc`,
`tests/test_jobs.py::test_report_cache_reuses_crawl_figures_but_reads_live_data_fresh` failed once: two management
reports of the same check, a second apart, had different shared strings. It passed in the gate run above. The
classification "pre-existing" does **not** rest on it passing alone; the evidence is:

1. **Cause, shown directly on the baseline.** Ticket queries take "the first" of tied rows without a tie-breaker
   (`LIMIT 1` without `ORDER BY`, listed addresses without an outer order, `ARRAY_AGG … ORDER BY pages_affected DESC`),
   and Postgres may return ties in any order. `tests/test_ticket_determinism.py` (written in Phase 5A) forces those
   ties and moves rows between reads. Run unchanged against fresh, clean checkouts: **it fails on the baseline
   `main` `63de2b1`** ("the per-check ticket list changed between reads of the same data") **and fails identically
   on `4ec269c`**. So the non-determinism exists before Phase 3.3.
2. **Phase 3.3 does not touch those queries.** `qc6/internal_tickets.py` differs between `63de2b1` and `4ec269c` only
   from line 435 (the attachment writer); the queries (lines 273–351) are above it, byte-identical.
3. **Same test order on both trees.** The complete suite in the same order passed on both trees in the gate (2,044 and
   1,981, above), with `test_jobs.py` passing on both; it was not reproduced on either.
4. **Fix:** Phase 5A, PR #109 (tie-breakers by id; the forcing test passes there), not merged.

Classification: **pre-existing intermittent failure in baseline code, not introduced by Phase 3.3.**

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


## 5. Performance at 10K (final)

**Method** (`gate_bench.py`, 24 Dec 2026). Check of 10,000 pages (DB `p31perf`), three variants on the same machine:
`main` = baseline `63de2b1`; **links on** = `4ec269c` with default settings (hyperlinks on sheets with at most 10,000
data rows); **links off** = `4ec269c` with `QC6_XLSX_LINK_MAX_ROWS=0`. Five rounds, **interleaved** (each workbook
built by all three variants in turn, the order rotated every round), every build in a **fresh process** so the
in-memory `report_cache` is empty and the whole build is measured:
- on-request workbooks: a fresh server per build, one request; wall = request time; CPU = the server's user + system
  time for the request (all threads); peak = the server's VmHWM (reset just before the request);
- the report package: a fresh process per build running `report_package.build_files`; each book timed from open to
  close inside that build (wall, process CPU, peak since the book opened, which includes the process's ~40 MB base).
Medians of 5 with [min–max]. Rows / cells / hyperlinks are counted from the files' XML. The machine is a shared
4-core container; ranges show the noise.

| Workbook | Wall s: main · links on · links off (median [range]) | CPU s: main · on · off (median) | Wall Δ on / off | CPU Δ on / off | Over budget? |
|---|---|---|---|---|---|
| Full audit workbook | 21.96 [20.93–32.47] · 23.73 [20.18–24.90] · 22.36 [19.73–23.99] | 20.30 · 22.07 · 20.74 | +8.1% / +1.8% | +8.7% / +2.2% | no |
| Management report | 10.23 [8.78–10.51] · 9.85 [9.34–10.35] · 10.07 [9.71–11.75] | 10.02 · 9.63 · 9.84 | -3.7% / -1.5% | -3.9% / -1.8% | no |
| One-sheet report | 13.00 [12.50–13.86] · 12.68 [11.71–13.06] · 13.17 [12.74–13.34] | 11.37 · 10.76 · 11.18 | -2.5% / +1.3% | -5.4% / -1.7% | no |
| Non-domain audit | 4.04 [3.58–4.70] · 4.53 [3.92–5.08] · 4.42 [4.11–4.70] | 3.98 · 4.49 · 4.36 | +12.3% / +9.6% | +12.8% / +9.5% | **yes (+0.49 s); not links (1 link): the row writer** |
| SEO workbook | 1.45 [1.43–2.67] · 1.69 [1.55–2.03] · 1.51 [1.43–1.55] | 1.64 · 1.85 · 1.68 | +16.5% / +3.8% | +12.8% / +2.4% | yes (links) |
| Ticket attachment (10K pages) | 0.65 [0.60–0.83] · 1.03 [1.00–1.06] · 0.71 [0.70–0.78] | 0.85 · 1.20 · 0.89 | +59.3% / +9.7% | +41.2% / +4.7% | yes (links) |
| Package Schema_Audit | 0.89 [0.82–1.00] · 1.36 [1.23–1.46] · 1.06 [0.87–1.10] | 0.87 · 1.34 · 1.04 | +53.5% / +19.5% | +54.1% / +19.9% | **yes, also without links** |
| Package Page_Weight_Audit | 0.70 [0.55–0.72] · 0.86 [0.73–0.96] · 0.72 [0.61–0.75] | 0.68 · 0.85 · 0.70 | +23.5% / +2.2% | +25.0% / +3.7% | yes (links) |
| Report package (7 books + CSVs) | 13.39 [13.07–13.56] · 14.77 [14.14–15.80] · 14.18 [13.85–14.89] | 13.17 · 14.64 · 14.05 | +10.3% / +5.9% | +11.2% / +6.7% | yes (links) |
| Package URL_Audit | 3.35 [3.04–3.64] · 3.85 [3.52–5.02] · 3.86 [3.65–4.00] | 3.32 · 3.83 · 3.84 | +15.1% / +15.3% | +15.3% / +15.6% | **yes, also without links** |
| Package Non_Domain_URL_Audit | 3.94 [3.87–4.45] · 4.33 [3.73–4.62] · 4.31 [4.04–4.96] | 3.88 · 4.28 · 4.26 | +9.8% / +9.3% | +10.2% / +9.7% | no |
| Package Issue_Summary | 0.03 [0.03–0.04] · 0.04 [0.03–0.05] · 0.03 [0.03–0.04] | 0.03 · 0.03 · 0.03 | +18.1% / +13.4% | +14.3% / +13.6% | +0.006 s (a 7 KB file): noise level |
| Package Image_Audit | 0.01 [0.00–0.01] · 0.01 [0.01–0.01] · 0.01 [0.01–0.01] | 0.00 · 0.01 · 0.00 | +14.9% / +1.8% | +42.0% / +18.8% | +0.001 s (a 6 KB file): noise level |

| Workbook | Size bytes: main → links on → links off | Size Δ on / off | Peak MB: main → on → off | Rows | Cells | Hyperlinks: main → on → off |
|---|---|---|---|---|---|---|
| Full audit workbook | 9,662,153 → 9,808,622 → 9,673,833 | +1.5% / +0.1% | 135 → 157 → 135 | 208,437 → 208,466 | 2,500,478 → 2,500,587 | 0 → 10,529 → 25 |
| Management report | 1,327,330 → 1,327,858 → 1,327,857 | +0.0% / +0.0% | 179 → 179 → 179 | 30,261 → 30,261 | 352,847 → 352,847 | 440 → 440 → 440 |
| One-sheet report | 6,175,821 → 6,175,953 → 6,175,954 | +0.0% / +0.0% | 92 → 92 → 92 | 167,053 → 167,053 | 1,711,134 → 1,711,134 | 0 → 0 → 0 |
| Non-domain audit | 2,029,055 → 2,029,401 → 2,029,008 | +0.0% / -0.0% | 82 → 89 → 82 | 30,029 → 30,029 | 540,118 → 540,118 | 0 → 1 → 0 |
| SEO workbook | 754,269 → 864,901 → 760,936 | +14.7% / +0.9% | 106 → 112 → 106 | 20,371 → 20,374 | 222,845 → 222,848 | 0 → 10,000 → 0 |
| Ticket attachment (10K pages) | 216,253 → 330,965 → 216,899 | +53.0% / +0.3% | 94 → 116 → 94 | 10,048 → 10,048 | 40,096 → 40,096 | 0 → 10,000 → 0 |
| Package Schema_Audit | 702,223 → 950,950 → 713,480 | +35.4% / +1.6% | 42 → 56 → 42 | 20,002 → 20,009 | 190,030 → 190,043 | 0 → 20,000 → 0 |
| Package Page_Weight_Audit | 483,324 → 628,898 → 497,470 | +30.1% / +2.9% | 47 → 70 → 47 | 12,010 → 12,018 | 132,076 → 132,090 | 0 → 12,006 → 0 |
| Report package (7 books + CSVs) | — | — | 50 → 75 → 50 (process) | | | |
| Package URL_Audit | 1,420,229 → 1,425,559 → 1,425,561 | +0.4% / +0.4% | 42 → 50 → 42 | 31,304 → 31,311 | 345,649 → 345,662 | 0 → 0 → 0 |
| Package Non_Domain_URL_Audit | 2,034,429 → 2,035,906 → 2,035,512 | +0.1% / +0.1% | 50 → 75 → 50 | 30,029 → 30,029 | 540,118 → 540,118 | 0 → 1 → 0 |
| Package Issue_Summary | 7,491 → 11,779 → 11,320 | +57.2% / +51.1% | 39 → 39 → 39 | 16 → 23 | 180 → 193 | 0 → 7 → 0 |
| Package Image_Audit | 6,351 → 7,560 → 7,560 | +19.0% / +19.0% | 42 → 47 → 42 | 4 → 11 | 25 → 38 | 0 → 0 → 0 |

**Budget: +10% time, +10% size.** Within budget with links on: full audit (+8.1%), management, one-sheet,
package Non_Domain_URL_Audit (+9.8%). **Over budget:**

| Workbook | Over by | Cause (measured) |
|---|---|---|
| Ticket attachment | +59% time (+0.38 s), +53% size, peak 94 → 116 MB | hyperlinks (10,000): with links off +9.7% / +0.3% |
| Package Schema_Audit | +54% time (+0.47 s), +35% size | hyperlinks (20,000) **and** the row writer: +19.5% time with links off |
| Package Page_Weight_Audit | +24% time (+0.16 s), +30% size | hyperlinks (12,006): links off +2.2% / +2.9% |
| SEO workbook | +16.5% time (+0.24 s), +14.7% size | hyperlinks (10,000): links off +3.8% / +0.9% |
| Package URL_Audit | +15% time (+0.50 s), size +0.4% | **not links** (none on this book): the row writer |
| Non-domain audit | +12% time (+0.49 s), size 0% | **not links** (1 link): the row writer |
| Report package | +10.3% time (+1.38 s), peak 50 → 75 MB | mostly links: +5.9% with links off |
| Issue_Summary, Image_Audit | +4.3 KB / +1.2 KB (+57% / +19%), a few ms | chart, styles, About sheet on 6–8 KB files |

**Hyperlink impact.** Each link stores its address a second time (the sheet's relationships), about 11 bytes
compressed, and both libraries keep the link list in memory until the sheet closes. Links account for all of the
size overruns and for most of the time and memory overruns. `QC6_XLSX_LINK_MAX_ROWS` lowers or removes them without
a code change; the default stays at the owner's 10,000.

**Row-writer overhead (the overruns that remain with links off).** Profiled with `cProfile` on one package build per
tree, links off: `main` makes **93,397** decorated XlsxWriter write calls (essentially one `write_row` per row);
Phase 3.3 makes **1,280,728** (1,023,343 single-cell `write`, 194,014 `write_number`, 63,324 `write_row`). The cause
is in `xlsx_style.XwStyle.row_writer`: it treats every column whose header is not a known plain-integer header as a
possible count column (the value's type is only known per row), so nearly every column takes the per-cell path and
the `write_row` runs it was built around rarely apply. That is the extra 0.2–0.5 s on URL_Audit, Schema_Audit and
the non-domain audit, and most of the package's +5.9% without links. A fix that keeps the output identical is
available (write the whole row with one `write_row`, then rewrite only the integer cells of count columns with
`write_number`, or limit count columns to headers that name counts), but it is a code change after merge: it needs
its own branch, tests, a re-run of this benchmark and owner approval. **Not changed here.**

**Correction of the preliminary §5.** The table here at merge time timed the full audit, one-sheet, non-domain and
SEO workbooks as the best of five repeated requests to one server; repeats after the first were served whole from
`report_cache` (Phase 3.2), so those four rows measured the cache, not the build (0.03 s and 0.04 s for non-domain
and SEO), and "peak memory unchanged within 5 MB" did not hold for fresh builds (full audit 135 → 157 MB, ticket
94 → 116 MB). The tables above replace them.

## 6. Open-file checks and integrity (final)

**Integrity** (`gate_verify.py`): the 13 representative workbooks (six on request, seven package books) of each
Phase 3.3 variant against `main`, from the benchmark's final round:

| Check | Links on | Links off |
|---|---|---|
| Cells identical in value **and** type | **5,978,733** | **5,978,733** |
| Unexpected differences (any check below) | **0** | **0** |
| Formulas | none in any of the 13 workbooks, on either tree | same |
| Date cells | every date cell keeps a date format | same |
| Number formats | only `General → #,##0` on integer counts (full audit 93,470 cells, Schema 100,000, …); no status, code or id column changed | same |
| Hyperlinks | 62,519 added, each on a sheet with ≤ 10,000 data rows; every target equals the cell's own address text, http(s) only; the existing 440 (management) unchanged | 0 added (the full audit's Contents keeps its 25 internal links) |
| Sheet names and order | unchanged, plus Contents first (full audit) and About last (5 package books) | same |
| Row and column counts | unchanged on every existing sheet (empty-state notes below aside) | same |
| Freeze panes | added on the ticket attachment (A2) and the one-sheet report (B1, column A); others kept | same |
| Filters | 22 widened from the header row only (`A1:M1` on `main`) to the full data range (`A1:M10001`); 1 added (ticket); **not set on 3 key/value Summary sheets and 4 empty-state sheets** that had a header-only filter on `main` (approved D2 rule: none on key/value or empty sheets) | same |
| Merged cells | unchanged | same |
| Empty-state notes | 3 added (SEO Canonical, Mobile, Hreflang: header-only sheets on `main`); existing notes ("No external URL.", "No images were found…") unchanged | same |
| Build-time stamps | 3 cells differ (the time each file was made) | same |

**LibreOffice 24.2.7.2 (headless)** (`gate_lo.py`): all 39 files (13 per variant, `main`, links on, links off)
opened and exported every sheet to CSV with raw values, exit 0, one CSV per sheet. Every sheet's CSV equals
`main`'s, except the added Contents / About sheets and the 3 SEO empty-state notes. (Earlier text in this report
said "LibreOffice 7"; the installed version is 24.2.7.2.)

**Microsoft Excel (Windows / macOS): not tested.** LibreOffice and openpyxl results do not prove Excel
compatibility. Phase 3.4 compaction stays **off by default** until the owner has checked files in Excel on both.

**Screenshots** (LibreOffice HTML through Chromium, not Excel's rendering):
`docs/implementation/phase-3-3/d-after-full-audit-and-ticket.png`, `e-after-seo-and-package.png`.

## 7. Known limitations, owner decisions, deviations

| # | Item | Status |
|---|---|---|
| 1 | **Microsoft Excel** on Windows and macOS not tested | Owner action |
| 2 | **Hyperlink overruns** (ticket +59% time / +53% size, Schema, Page_Weight, SEO, package +10.3%, peaks up to +25 MB) | Owner decision: keep the 10,000-row threshold, or lower / switch off `QC6_XLSX_LINK_MAX_ROWS` |
| 3 | **Row-writer overruns without links** (URL_Audit +15%, non-domain +12%, Schema +19.5%; 0.2–0.5 s each) | Deviation from the +10% time budget, caused by per-cell writes (§5). Output-identical fix described in §5; needs owner approval and its own PR |
| 4 | Tiny books Issue_Summary / Image_Audit +57% / +19% size (+4.3 KB / +1.2 KB) | Recorded exception (chart, styles, About) |
| 5 | Filters not set on key/value and empty-state sheets that had a header-only filter on `main` | Approved D2 rule; listed here because a filter that existed on `main` is gone from 7 sheets |
| 6 | The pre-merge intermittent test failure | Pre-existing (§3); fixed by PR #109 (not merged) |
| 7 | The preliminary §5 times for four workbooks measured the cache | Corrected in §5 |
| 8 | Vernacular (multi-language) SEO for one external site | Separate workstream |
| 9 | Management report look (brand Dashboard) | Kept on purpose; only properties and print setup changed |

## 8. What changed in this document after the merge

Sections 3, 5, 6 and 7 were rewritten from the final validation gate. Corrections: the four cached timings in §5;
the peak-memory statement; the LibreOffice version; the list of budget overruns (URL_Audit, non-domain and Schema
without links were missing); the intermittent-failure evidence (now run directly on the baseline).
