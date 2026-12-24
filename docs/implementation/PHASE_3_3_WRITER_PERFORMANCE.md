# Phase 3.3 — Excel writer performance

Branch `report/p3-3-writer-perf`, from `main` at `32cd6ab`. Code commit `f3f0d2f`. Owner decisions applied: hyperlink
threshold stays at 10,000 rows; a separate write-path optimization approved; Phase 3.4 compaction stays off by default
until the owner has checked files in Microsoft Excel.

## 1. Summary

- **Change:** the shared XlsxWriter row writer (`qc6/xlsx_style.XwStyle.row_writer`) now writes ordinary cells in runs
  with one `write_row` call each; only integers in count columns (the `#,##0` format) and linkable addresses in the
  link column get their own call. One file, one function; no other writer changed.
- **Output:** byte-identical to Phase 3.3 for all 13 representative workbooks at 10K, apart from the file's creation
  time and the build-time cells (§4). Against base `63de2b1`: 5,978,733 cells identical in value and type, 0
  unexpected differences.
- **Calls:** decorated XlsxWriter calls for the report package **1,280,923 → 443,678 (−65%)**; base 93,582.
- **Time:** URL_Audit, the non-domain audit and the whole package are back within +10% of base. **Not within budget:**
  ticket attachment, SEO, Schema_Audit and Page_Weight_Audit with links on (hyperlink cost, policy kept), and
  Schema_Audit with links off (+20%), which is the cost of the approved `#,##0` format itself (§3.4), not the call
  pattern. No budget was raised.

## 2. Audit of the writers that use `qc6.xlsx_style`

| Writer | Library | Workbooks | Data-row path | Per-cell work needed | Changed |
|---|---|---|---|---|---|
| `report_package._Xlsx.sheet` | XlsxWriter | 7 package books; the non-domain audit (via `host_audit.write_report`) | `row_writer` | count integers, link cells | **yes (via `row_writer`)** |
| `seo_report_render.write_xlsx` | XlsxWriter | SEO workbook | `row_writer` (+ key/value Summary) | count integers, link cells, Summary dates | **yes (via `row_writer`)** |
| `jobs` URL list | XlsxWriter | URL list export | `row_writer` | link cells | **yes (via `row_writer`)** |
| `workbook.Book.table` | openpyxl write-only | Full audit workbook | one cell object per value (`ws.append`) | dates, count integers, links | no: openpyxl builds a cell per value on `main` too; within budget (−1.0%) |
| `internal_tickets.write_attachment` | openpyxl write-only | Ticket attachment | `xlsx_row` (SEC-1B) then count/link cells | count integers, link cells | no: links off it is +0.8%; the overrun is hyperlinks |
| `export._write_xlsx` | XlsxWriter | One-sheet report | its own per-cell writes, unchanged by Phase 3.3 | per-cell formats by design | no: −0.4% |
| `smt_report` | XlsxWriter | Management report | its own writer; Phase 3.3 added properties and print setup only | — | no: +0.6% |

**Columns that genuinely need per-cell formatting:** an integer under a header that is not a code or identifier
(`plain_int`: status, code, id, check, #, year, port...) gets `#,##0`; the first address column of a sheet with at
most 10,000 rows gets hyperlinks. Text, blanks, decimals and plain integers need nothing. Whether a cell in a count
column is an integer is only known per row (count columns also hold text and blanks), so the decision is per row.

## 3. Performance at 10K

### 3.1 Method
Same harness as the Phase 3.3 gate (`gate_bench.py`, here with four variants): check of 10,000 pages (DB `p31perf`);
**base** = `63de2b1` (before Phase 3.3, the budget reference); **Phase 3.3** = `4ec269c` (its code is identical to
`main` `32cd6ab`); **opt** = this branch `f3f0d2f`; **opt, links off** = this branch with `QC6_XLSX_LINK_MAX_ROWS=0`.
Five interleaved rounds, the order rotated every round, a fresh process per build (empty report cache): on-request
workbooks through a fresh server (wall = request, CPU = server user+system, peak = VmHWM); the package in a fresh
process with each book timed open-to-close. A second run built only the package, 9 interleaved rounds (§3.3). Shared
4-core container: the ranges show the noise.

### 3.2 Five interleaved rounds, all workbooks

| Workbook | Wall s median [range]: base · Phase 3.3 · optimized · optimized, links off | CPU s median: base · 3.3 · opt · opt off | Wall Δ vs base: 3.3 → **opt** (links off) | CPU Δ vs base: 3.3 → **opt** (links off) |
|---|---|---|---|---|
| Full audit | 25.42 [22.92–26.60] · 25.31 [21.65–26.93] · 25.16 [22.78–27.87] · 24.81 [23.85–29.83] | 22.27 · 23.55 · 23.09 · 23.13 | -0.4% → **-1.0%** (-2.4%) | +5.7% → **+3.7%** (+3.9%) |
| Management | 10.20 [9.70–10.60] · 10.42 [10.06–12.57] · 10.26 [10.12–12.10] · 10.35 [9.90–10.44] | 9.92 · 10.15 · 10.00 · 10.11 | +2.2% → **+0.6%** (+1.5%) | +2.3% → **+0.8%** (+1.9%) |
| One-sheet | 13.66 [13.38–17.63] · 13.38 [13.00–13.84] · 13.60 [12.83–15.01] · 13.26 [12.20–14.05] | 11.81 · 11.59 · 11.80 · 11.41 | -2.1% → **-0.4%** (-2.9%) | -1.9% → **-0.1%** (-3.4%) |
| Non-domain | 4.42 [3.59–4.74] · 4.68 [4.63–5.06] · 4.48 [4.38–5.00] · 4.43 [3.73–4.62] | 4.34 · 4.64 · 4.43 · 4.37 | +5.9% → **+1.5%** (+0.3%) | +6.9% → **+2.1%** (+0.7%) |
| SEO | 1.52 [1.47–1.68] · 1.82 [1.65–1.94] · 1.72 [1.64–1.82] · 1.53 [1.46–1.64] | 1.70 · 1.97 · 1.89 · 1.71 | +19.2% → **+12.6%** (+0.3%) | +15.9% → **+11.2%** (+0.6%) |
| Ticket attachment | 0.70 [0.68–0.79] · 1.07 [0.99–1.12] · 1.08 [1.06–1.27] · 0.71 [0.68–0.80] | 0.87 · 1.24 · 1.24 · 0.88 | +52.1% → **+52.9%** (+0.8%) | +42.5% → **+42.5%** (+1.1%) |
| Package Schema_Audit | 0.90 [0.72–0.98] · 1.36 [1.19–1.59] · 1.36 [1.18–1.38] · 1.08 [0.87–1.12] | 0.88 · 1.34 · 1.34 · 1.06 | +51.5% → **+50.8%** (+19.8%) | +52.6% → **+52.0%** (+20.6%) |
| Package Page_Weight_Audit | 0.66 [0.60–0.94] · 0.86 [0.74–0.87] · 0.85 [0.69–0.91] · 0.73 [0.72–0.82] | 0.64 · 0.84 · 0.83 · 0.71 | +29.8% → **+28.4%** (+10.5%) | +30.6% → **+28.9%** (+11.3%) |
| Package URL_Audit | 3.66 [3.62–3.77] · 3.83 [3.35–3.95] · 3.91 [3.64–4.85] · 3.91 [3.80–4.52] | 3.63 · 3.80 · 3.88 · 3.88 | +4.6% → **+6.6%** (+6.7%) | +4.5% → **+6.6%** (+6.7%) |
| Package Non_Domain_URL_Audit | 4.58 [4.50–5.57] · 4.62 [3.93–4.67] · 4.63 [4.38–5.26] · 4.75 [4.65–4.83] | 4.53 · 4.57 · 4.57 · 4.70 | +0.9% → **+1.1%** (+3.7%) | +1.0% → **+0.9%** (+3.8%) |
| Package Issue_Summary | 0.03 [0.03–0.04] · 0.04 [0.03–0.04] · 0.04 [0.04–0.04] · 0.04 [0.03–0.04] | 0.03 · 0.03 · 0.03 · 0.03 | +13.7% → **+13.8%** (+10.9%) | +7.4% → **+8.0%** (+6.2%) |
| Package Image_Audit | 0.01 [0.00–0.01] · 0.01 [0.01–0.01] · 0.01 [0.01–0.01] · 0.01 [0.01–0.01] | 0.00 · 0.00 · 0.01 · 0.01 | +34.5% → **+40.8%** (+55.7%) | +28.6% → **+37.0%** (+47.8%) |
| Report package (whole) | 14.07 [13.56–15.91] · 14.80 [14.13–16.10] · 15.86 [14.62–16.05] · 14.78 [14.42–15.46] | 13.96 · 14.67 · 15.70 · 14.67 | +5.1% → **+12.7%** (+5.0%) | +5.1% → **+12.5%** (+5.1%) |

| Workbook | Size bytes: base → 3.3 → opt (opt off) | Size Δ opt vs base | opt = 3.3 size? | Peak MB: base · 3.3 · opt · opt off | Rows / cells (opt) | Links: base · 3.3 · opt · opt off |
|---|---|---|---|---|---|---|
| Full audit | 9,662,152 → 9,808,622 → 9,808,624 (9,673,832) | +1.5% | yes | 135 · 157 · 156 · 135 | 208,466 / 2,500,587 | 0 · 10,529 · 10,529 · 25 |
| Management | 1,327,330 → 1,327,856 → 1,327,857 (1,327,857) | +0.0% | yes | 179 · 179 · 179 · 179 | 30,261 / 352,847 | 440 · 440 · 440 · 440 |
| One-sheet | 6,175,819 → 6,175,954 → 6,175,952 (6,175,953) | +0.0% | yes | 91 · 92 · 92 · 91 | 167,053 / 1,711,134 | 0 · 0 · 0 · 0 |
| Non-domain | 2,029,056 → 2,029,402 → 2,029,402 (2,029,008) | +0.0% | yes | 82 · 89 · 89 · 82 | 30,029 / 540,118 | 0 · 1 · 1 · 0 |
| SEO | 754,269 → 864,902 → 864,901 (760,935) | +14.7% | yes | 106 · 112 · 112 · 106 | 20,374 / 222,848 | 0 · 10,000 · 10,000 · 0 |
| Ticket attachment | 216,250 → 330,962 → 330,965 (216,896) | +53.0% | NO: 3 | 94 · 115 · 115 · 94 | 10,048 / 40,096 | 0 · 10,000 · 10,000 · 0 |
| Package Schema_Audit | 702,223 → 950,949 → 950,950 (713,479) | +35.4% | yes | 42 · 56 · 56 · 42 | 20,009 / 190,043 | 0 · 20,000 · 20,000 · 0 |
| Package Page_Weight_Audit | 483,325 → 628,898 → 628,895 (497,470) | +30.1% | NO: -3 | 47 · 70 · 70 · 47 | 12,018 / 132,090 | 0 · 12,006 · 12,006 · 0 |
| Package URL_Audit | 1,420,230 → 1,425,560 → 1,425,560 (1,425,559) | +0.4% | yes | 42 · 49 · 49 · 42 | 31,311 / 345,662 | 0 · 0 · 0 · 0 |
| Package Non_Domain_URL_Audit | 2,034,429 → 2,035,906 → 2,035,906 (2,035,512) | +0.1% | yes | 50 · 75 · 75 · 50 | 30,029 / 540,118 | 0 · 1 · 1 · 0 |
| Package Issue_Summary | 7,490 → 11,779 → 11,779 (11,322) | +57.3% | yes | 39 · 39 · 39 · 39 | 23 / 193 | 0 · 7 · 7 · 0 |
| Package Image_Audit | 6,352 → 7,558 → 7,560 (7,559) | +19.0% | yes | 42 · 47 · 47 · 42 | 11 / 38 | 0 · 0 · 0 · 0 |
| Report package (whole) | — | — | — | 49 · 75 · 75 · 50 (process) | | |

### 3.3 Report package, 9 interleaved rounds (CPU s, median [range])

| | base | Phase 3.3 | opt | opt, links off |
|---|---|---|---|---|
| Whole package (wall) | 13.97 [13.66–14.33] | 14.92 [14.50–15.24] (+6.8%) | **14.70 [13.88–14.99] (+5.2%)** | 14.70 [14.11–15.19] (+5.2%) |
| URL_Audit | 3.617 | 3.810 (+5.3%) | **3.737 (+3.3%)** | 3.833 (+6.0%) |
| Non_Domain_URL_Audit | 4.373 | 4.468 (+2.2%) | **4.466 (+2.1%)** | 4.638 (+6.1%) |
| Schema_Audit | 0.875 | 1.331 (+52%) | 1.318 (+51%) | 1.053 (+20%) |
| Page_Weight_Audit | 0.645 | 0.835 (+29%) | 0.824 (+28%) | 0.708 (+9.8%) |
| Issue_Summary / Image_Audit | 0.030 / 0.004 | 0.032 / 0.005 | 0.033 / 0.005 | 0.032 / 0.005 |

The five-round run put the opt package at +12.7% (median 15.86 s, range 14.62–16.05 s, overlapping Phase 3.3's
14.13–16.10 s); the nine-round package-only run, with less contention, gives +5.2%. Both are reported; neither is
dropped.

### 3.4 Writer only (the same real rows, same process, 7 alternating repetitions, CPU incl. zip, links off)

| Book | base | Phase 3.3 | opt |
|---|---|---|---|
| URL_Audit (10,651 + 20,651 rows) | 1.439 s | 1.647 s (+14.5%) | **1.542 s (+7.2%)** |
| Non_Domain_URL_Audit (30,000 rows) | 2.253 s | 2.472 s (+9.7%) | **2.312 s (+2.6%)** |
| Schema_Audit (2 × 10,000 rows) | 0.779 s | 0.954 s (+22.4%) | 0.918 s (+17.8%) |
| Page_Weight_Audit (10,000 + 2,006 rows) | 0.472 s | 0.570 s (+20.9%) | 0.581 s (+23.3%) |

**Why Schema and Page_Weight stay over without links.** About half of their cells are integers in count columns
(Schema: 100,000 of 190,030 cells). In XlsxWriter a number with a format costs about 40% more than one without,
however it is written (`write_number` per cell, or `write_row` with a format: measured 0.62 s vs 0.42 s for 200,000
numbers), because each cell's XML gets a style attribute and a style lookup. That is the cost of the approved D2
`#,##0` format, not of the call pattern, and no public XlsxWriter call avoids it. Options, **not taken** (they need
owner approval): (a) leave integers below 1,000 in General format, which displays them identically but changes the
cell format the requirement says to preserve; (b) call XlsxWriter's private `_write_number` to skip the decorator
(about a third of the remaining overhead; relies on internals of the pinned 3.2.9).

### 3.5 XlsxWriter call counts (every decorated `Worksheet` call, one fresh process per build)

| Workbook | base | Phase 3.3 | opt | opt, links off |
|---|---|---|---|---|
| Package URL_Audit | 31,333 | 334,368 | 115,254 | 115,254 |
| Package Schema_Audit | 20,036 | 300,051 | 180,051 | 160,051 |
| Package Page_Weight_Audit | 12,046 | 136,113 | 58,082 | 46,076 |
| Package Non_Domain_URL_Audit | 30,093 | 510,131 | 90,122 | 90,121 |
| Package Issue_Summary / Image_Audit | 43 / 31 | 216 / 44 | 125 / 44 | 118 / 44 |
| **Report package total** | **93,582** | **1,280,923** | **443,678** | **411,664** |
| Non-domain audit (on request) | 30,093 | 510,131 | 90,122 | 90,121 |
| SEO workbook | 233,162 | 233,236 | 51,816 | 41,816 |
| Management report / One-sheet report | 352,695 / 1,711,107 | unchanged | unchanged | unchanged |

Package calls by kind — Phase 3.3: `write` 991,329, `write_number` 194,014, `write_row` 63,324, `write_url` 32,014;
opt: `write_row` 217,317, `write_number` 194,014, `write_url` 32,014, `write` 91. The remaining `write_number` calls
are the formatted counts (one per count integer, required). The full audit and the ticket attachment use openpyxl.

### 3.6 Budget (+10% time and size against base), workbook by workbook

| Workbook | Phase 3.3 gate | This branch | Cause if over |
|---|---|---|---|
| Full audit, Management, One-sheet | within | within | — |
| Non-domain audit | over (+12.3%) | **within** (+1.5%) | — |
| Package URL_Audit | over (+15%) | **within** (+6.6% / +3.3%) | — |
| Package Non_Domain_URL_Audit | within (+9.8%) | within (+1.1% / +2.1%) | — |
| Report package | over (+10.3%) | **within** in the 9-round run (+5.2%); +12.7% in the noisier 5-round run | — |
| SEO | over (+16.5%, +14.7% size) | over (+12.6%, +14.7% size); links off +0.3% | hyperlinks (policy kept) |
| Ticket attachment | over (+59%, +53% size) | over (+52.9%, +53% size); links off +0.8% | hyperlinks (policy kept) |
| Package Page_Weight_Audit | over (+23.5%, +30% size) | over (+28%, +30% size); links off +10.5% / +9.8% | hyperlinks; count format |
| Package Schema_Audit | over (+53.5%, +35% size) | over (+51%, +35% size); **links off +20%** | hyperlinks; **count format (§3.4)** |
| Issue_Summary, Image_Audit | over in size (+4.3 KB, +1.2 KB) | unchanged | chart, styles, About on 6–8 KB files (recorded exception) |

Sizes and peak memory are unchanged from Phase 3.3: the files are the same bytes.

## 4. Integrity

- **Optimized vs Phase 3.3, byte for byte** (`zipcompare.py`, every part of every workbook, same check): 13 / 13
  workbooks have the same parts; every part is identical except `docProps/core.xml` (creation time) and, in 8
  workbooks, one worksheet whose only difference is the build-time cell (checked cell by cell on the 94 MB
  one-sheet sheet: 1 of 1,711,135 cells differs, B7, the build time).
- **Optimized vs base, cell by cell** (`gate_verify.py`, as in the gate), links on and links off: **5,978,733 cells
  identical in value and type; 0 unexpected differences**; formats only `General → #,##0` on integer counts; date
  cells keep date formats; no formulas; 62,519 hyperlinks (links on) each on a sheet with ≤ 10,000 rows and equal to
  its own address text, 0 with links off; sheet names and order, row and column counts, freeze panes, filters, merged
  cells and empty-state notes exactly as in the Phase 3.3 gate.
- **LibreOffice 24.2.7.2 (headless):** all 39 files (base, opt, opt links off) opened and exported every sheet to CSV,
  exit 0, one CSV per sheet; every sheet equals base except the Contents / About sheets and the 3 SEO empty-state
  notes added by Phase 3.3.
- **Microsoft Excel: not tested.** LibreOffice results do not prove Excel compatibility. Phase 3.4 compaction stays off
  by default.

## 5. Tests

| Suite | Result |
|---|---|
| New `tests/test_xlsx_row_writer_equivalence.py` (24): the previous writer kept verbatim in the test; worksheet XML compared byte for byte on 7 real headers × mixed values (ints, plain ints, decimals, booleans, blanks, text, formula-like text, good and bad addresses, over-long addresses) × short, empty and long rows × links on/off; typed columns like the real writers; call counts; a cell XlsxWriter reports (string over 32,767) does not drop the rest of the row; key/value writer unchanged | **24 passed** |
| `tests/test_xlsx_presentation.py` | **63 passed** |
| Complete backend suite on `f3f0d2f` (Postgres 16, with the Playwright end-to-end tests) | **2,068 passed, 0 failed** (24 min 2 s; 2,044 before + 24 new) |
| Frontend: Vitest / type-check / production build | **74 / 74**, **passed**, **passed** (output byte-identical to the committed `web/dist`) |

## 6. Not changed

Hyperlink threshold and policy; report data, database schema, APIs, crawler, scoring, report caching; dependencies
(XlsxWriter 3.2.9, openpyxl 3.1.5); the openpyxl writers, the one-sheet and management writers; Phase 3.4 compaction
default (off).
