# Phase 3.4 — Excel compression

Branch `report/p3-4-excel-compression`, stacked on `report/p3-3-excel-presentation` (Phase 3.3, not merged yet), so
the files measured here are the Phase 3.3 workbooks. Plan: `PHASE_3_REPORTING_AUDIT.md` section 10 ("3.4 Excel
size") and the Phase 0 probe (`noref_probe.py`, scratch only).

Scope: smaller Excel files with identical contents. No library replaced (XlsxWriter 3.2.9, openpyxl 3.1.5), no data
removed, no sheet removed, no API or database change, no change to what a reader sees.

## 1. Re-measured baseline: where the size is

Phase 3.0 found that about 81% of a large sheet's compressed size is the address written on every cell
(`<c r="B12" ...>`), and that the usual suspects are not the cause: style records are few (2–28 per book), shared
strings made files larger in the Phase 0 trial, ZIP level 9 saves only 2–6%. Re-measured on the Phase 3.3 files at
10K (same check as every earlier phase, DB `p31perf`):

| Workbook | Size (Phase 3.3) | Cells | Cells whose address is implied by position |
|---|---|---|---|
| Full audit workbook | 9,808,598 | 2,500,587 | 2,500,587 (100%) |
| One-sheet report | 6,175,952 | 1,711,134 | 1,711,134 (100%) |
| Non-domain audit | 2,029,401 | 540,118 | 540,118 (100%) |
| Management report | 1,327,858 | 352,847 | 352,735 |
| SEO workbook | 864,898 | 222,848 | 222,848 |
| Ticket attachment (10K pages) | 330,961 | 40,096 | 40,096 |
| Package URL_Audit | 1,425,547 | 345,662 | 335,010 |
| Package Schema_Audit | 950,940 | 190,043 | 140,042 |
| Package Page_Weight_Audit | 628,884 | 132,090 | 130,082 |

## 2. What was built

`qc6/xlsx_compact.py`: `compact(path, kind)` rewrites a finished workbook and drops a cell's address only where the
schema implies it (a cell without `r` is the next column of its row; the first one is column A). A cell after a gap,
or the first cell of a row that starts after column A, keeps its address.

- **Off unless asked, per workbook kind.** `QC6_XLSX_COMPACT` = empty / `off` (default), `all`, or a comma list of
  `management`, `full_audit`, `one_sheet`, `non_domain`, `seo`, `ticket`, `package`, `url_list`. In the report ZIP,
  `Crawl_Summary.xlsx` follows `management` and `Non_Domain_URL_Audit.xlsx` follows `non_domain`. Reason: Microsoft
  Excel has not opened compacted files in this project yet (Phase 0 decision 2); each kind should be turned on after
  the owner opens its compacted file in Excel.
- **Streamed.** The worksheet is read in 1 MiB pieces cut after `</row>`, so a row is never split and a sheet is
  never held whole. Rows whose cells run A, B, C… with no gap (nearly all) are handled with C-level regex calls;
  rows with gaps cell by cell.
- **Verified before the original is replaced.** While the original is read, two digests per worksheet are taken:
  the XML with every cell address removed, and the sequence of every cell's address. The rewritten worksheet is then
  read back and must give the same two digests (its addresses written or implied). Every other part of the file
  (styles, shared strings, links, drawings, charts, workbook, relationships) must keep its CRC-32 and size. BLAKE2b,
  256-bit.
- **Fallback.** Any error, any difference, or a file that would not get smaller: the temporary file is deleted, the
  original is kept and delivered, the reason is logged (`qc6.xlsx_compact`, warning) and returned. It never raises.
  A file with nothing to drop is left alone without a warning.
- **Hooked into every writer** (management, full audit, one-sheet, non-domain, SEO, ticket attachment, package books,
  URL list): one call after the file is closed, with the writer's kind.
- **ZIP level 6** (zlib's default): level 9 made the full audit 2% smaller and the rewrite 50% slower; level 1 lost
  6 points of saving. Measured in section 3.

## 3. Results at 10K

Each workbook compacted with `force=True` (the setting's effect), same container as Phase 3.3 (4 cores, shared; the
Phase 3.3 full test suite was running at the same time, so the seconds are on the high side).

| Workbook | Before | After | Saved | Rewrite + verify |
|---|---|---|---|---|
| Full audit workbook | 9,808,598 | 2,527,535 | **74.2%** | 5.7 s |
| One-sheet report | 6,175,952 | 1,187,762 | **80.8%** | 4.0 s |
| Non-domain audit | 2,029,401 | 594,651 | **70.7%** | 1.4 s |
| Management report (and `Crawl_Summary.xlsx`) | 1,327,858 | 354,629 | **73.3%** | 0.6 s |
| SEO workbook | 864,898 | 282,492 | **67.3%** | 0.8 s |
| Ticket attachment (10K pages) | 330,961 | 215,626 | **34.8%** | 0.14 s |
| Package URL_Audit | 1,425,547 | 564,537 | **60.4%** | 1.1 s |
| Package Non_Domain_URL_Audit | 2,035,906 | 593,547 | **70.8%** | 1.3 s |
| Package Schema_Audit | 950,940 | 561,944 | **40.9%** | 1.0 s |
| Package Page_Weight_Audit | 628,884 | 288,219 | **54.2%** | 0.5 s |
| Package Issue_Summary | 11,767 | 11,320 | 3.8% | 0.01 s |
| Package Image_Audit | 7,546 | 7,459 | 1.2% | 0.004 s |

The Phase 0 range (55–81% on the large books) is reproduced: 67–81% on the six large data books. Books with many
hyperlinks save less (34.8–60%) because each link's address is also stored in the sheet's relationships part, which
is not touched.

ZIP level, measured on the two largest books:

| Level | Full audit | Time | One-sheet | Time |
|---|---|---|---|---|
| 1 | 3,084,154 (68.6%) | 5.0 s | 1,315,197 (78.7%) | 4.4 s |
| 3 | 2,938,101 (70.0%) | 6.1 s | 1,297,784 (79.0%) | 3.3 s |
| **6** | **2,527,535 (74.2%)** | **5.0 s** | **1,187,762 (80.8%)** | **3.8 s** |
| 9 | 2,352,829 (76.0%) | 7.3 s | 1,145,491 (81.5%) | 5.0 s |

**End to end** (`p33bench.py`, Phase 3.3 branch against this branch with `QC6_XLSX_COMPACT=all`, the same 10K
check, warm-up then best of 5 over HTTP; the report package in-process; the machine otherwise idle):

| Workbook | Time | Δ | Size | Δ |
|---|---|---|---|---|
| Management report | 2.10 → 2.45 s | +16.7% | 1,327,858 → 354,630 | **−73.3%** |
| Full audit workbook | 3.89 → 3.76 s | −3.3%* | 9,808,625 → 2,527,556 | **−74.2%** |
| One-sheet report | 3.19 → 3.22 s | +0.9%* | 6,175,953 → 1,187,767 | **−80.8%** |
| Non-domain audit | 0.03 → 0.03 s | 0%* | 2,029,401 → 594,651 | **−70.7%** |
| SEO workbook | 0.04 → 0.04 s | 0%* | 864,899 → 282,493 | **−67.3%** |
| Ticket attachment (10K pages) | 1.13 → 1.30 s | +15.0% | 330,961 → 215,629 | **−34.8%** |
| Report package (7 books + CSVs) | 13.06 → 16.09 s | **+23.2%** (+3.0 s) | (books below) | |
| Package URL_Audit / Non_Domain / Page_Weight / Schema | | | | −60.4% / −70.8% / −54.2% / −40.9% |
| Package Issue_Summary / Image_Audit | | | | −3.8% / −1.2% |

\* These four are served from `report_cache` (Phase 3.2) after the first request, so best-of-5 times measure the
cache, not the build; the first build pays the rewrite time in the table above (full audit about 5 s). The package
compacts six books on every build: +3.0 s on 13 s. Peak memory: unchanged within 7 MB (package 88 → 95 MB).
Every cell of these 13 files against the uncompacted Phase 3.3 files: **5,978,898 identical, 0 unexpected** (plus 8
build-time cells).

**Time cost, for the owner.** Compaction trades build time for size: about 2 s per million cells (full audit +5 s
on its first build, report package +3 s), for files a quarter of the size, which matters for e-mail attachments
(the management report is attached to the summary e-mail) and downloads over slow links. It is per kind, so it can
be turned on only where size matters.

## 4. Integrity

- **Every cell, value and type:** all 13 compacted workbooks against their originals with `p33compare.py`:
  **5,978,906 cells identical, 0 differences**, same sheets in the same order.
- **LibreOffice 7:** every compacted workbook opened and converted to CSV (exit 0, one CSV per sheet), and the CSVs
  are **byte-identical** to those of the uncompacted files for all 70 sheets.
- **Everything else a reader sees** (number formats, fonts, fills, links and internal links, merges, panes, filters,
  conditional formats, charts, widths, print titles): compared in tests on XlsxWriter (constant-memory and normal)
  and openpyxl books; at 10K it is guaranteed by the verification (every non-worksheet part byte-identical, every
  worksheet identical except the dropped addresses).
- **Microsoft Excel:** not available here. **Not tested.** This is why the setting is off by default.

## 5. Tests

`tests/test_xlsx_compact.py` (16): the setting; off by default leaves the file byte-identical; round trips through
three kinds of books with tiny pieces (rows across piece boundaries) keep everything a reader sees; addresses after
gaps are kept; a deliberately wrong rewrite is caught and the original kept byte for byte; broken input is kept; a
second pass does nothing; writers compact only the kinds the setting names.

Results on commit `d5a0a00` (this branch's code with the Phase 3.3 docs merged; only this document comes after it):

| Suite | Result |
|---|---|
| `tests/test_xlsx_compact.py` (new) | **16 passed** |
| Full backend suite (Postgres 16, with the Playwright UI tests) | **2,060 passed, 0 failed** (25 min 22 s) |
| Frontend | no frontend change in this phase |
| Lint (pyflakes) on changed files | no new warnings |

With the setting off (the default) every writer's output is byte-identical to Phase 3.3 (tested), so the full suite
runs the existing workbook tests against unchanged files; the compaction itself is covered by the 16 tests and the
10K checks above.

**Found by CI, fixed after the first push.** The local runs above used Python 3.13. CI (Python 3.12) failed 6 of the
16 compaction tests: `ZipInfo.compress_level` exists only from Python 3.13, and on 3.11 / 3.12 `ZipInfo` has
`__slots__`, so setting it raised. The safety net did its job: every file was **kept as it was** and the reason was
logged. But compaction could never apply on 3.11 or 3.12. The fix sets whichever name this Python defines
(`compress_level` from 3.13, `_compresslevel` before).

After the fix:

| Check | Result |
|---|---|
| `tests/test_xlsx_compact.py` on Python **3.11, 3.12 and 3.13** | 16 passed on each |
| ZIP level honoured (level 1 against level 9 gives different sizes) | yes, on all three |
| Full suite on the fixed tree | CI on the PR (Python 3.12) |

## 6. Not done, and why

- **Not styling cells that need no format** (Phase 3.0 idea for the one-sheet report, which styles all 1.7 million
  cells through 16 formats): that changes what a reader sees (borders, fonts), so it is a presentation decision, not
  compression. Not done.
- **Shared strings:** Phase 0 measured them 1–4% larger with doubled writer memory. Not done.
- **Turning a kind on by default:** needs the owner's Excel check (Windows and macOS) of each kind's compacted file.

## 7. How to turn it on

```
QC6_XLSX_COMPACT=all                       # every workbook
QC6_XLSX_COMPACT=package,full_audit        # only these kinds
```

Check the log for `qc6.xlsx_compact` warnings: each one names the file and why the original was kept.
