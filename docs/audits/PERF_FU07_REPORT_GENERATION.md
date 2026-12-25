# PERF-FU-07 — Report generation: profile and what was changed

Base: `main` @ bb4a2b7. Machine: 4 vCPU, 15 GiB RAM, PostgreSQL 16 on the same machine. Measured figures only, unless
marked **estimate**. Excel compression stays off by default (unchanged; Microsoft Excel compatibility is not yet
validated on Windows and macOS).

## 1. Where report time goes at 50K (measured, PERF-1H, the 50,000-URL mixed check, main + PERF-1C…1G)

| Report | Cold: wall / CPU | Warm (cached inputs): wall / CPU | Size |
|---|---|---|---|
| Full audit workbook | 300.5 s / 248.8 s | 65.2 s / 8.2 s | 102 MB |
| Management workbook | 229.8 s / 181.9 s | 53.0 s / 3.0 s | 2.8 MB |
| One-sheet Excel | 80.3 s / 72.3 s | 12.1 s / 4.7 s | 40 MB |
| Non-domain workbook | 44.5 s / 44.2 s | 0.1 s | 13.5 MB |
| SEO workbook | 25.9 s / 22.5 s | 0.1 s | 4.2 MB |
| SEO PDF executive / technical | 18.1 s / 19.3 s | 1.8 s / 3.0 s | 0.2 / 0.8 MB |
| Report package (ZIP of CSVs) | 106.7 s | — | — |

The warm builds of the two largest workbooks spend almost all their time **waiting** (65 s wall for 8 s CPU; 53 s for
3 s): the cache holds the crawl-file parts, and what is left is PostgreSQL work done on every request.

## 2. Profiles

### 2.1 The waiting part: the per-check ticket list (fixed in PERF-FU-03)

Both workbooks call `internal_tickets.list_for_site(..., run_id=...)` (`export.py:505`, `smt_report.py:616`). On the
50K check it took **39.8 s** (1,553 tickets): each group's page count was a subquery run once per group over every
group's findings. PERF-FU-03 ([#124](https://github.com/shivtej1201/qc_6/pull/124)) makes it one grouped pass, byte-identical output, **2.2 s**.

Measured on the 50K check (full audit workbook without a crawl file, so the same work minus the crawl-file sheets; the
same machine and moment for both):

| | main | PERF-FU-03 |
|---|---|---|
| Full audit workbook | 133.9 s | **92.4 s** (−31 %) |
| Size / page rows | 42.7 MB / 1,086,762 | 42.7 MB / 1,086,762 |

The management workbook makes the same call, so it saves the same ≈ 38 s (**estimate**: its crawl file for this check
is no longer on disk, so it was not rebuilt).

### 2.2 The CPU part: the full audit workbook at 10K (py-spy, 40 samples/s, the 10,000-URL mixed check, main)

Built in 55.9 s, 21.7 MB.

| Share of samples | What |
|---|---|
| 58 % | openpyxl writing cells (`WriteOnlyWorksheet.append` → `lxml_write_cell`, `check_string`, coordinates) |
| 10 % | SQLite queries of the crawl file (`build` lambdas `q` / `one`) |
| 9.5 % | `_found_on`: per unique address, on how many pages and where (a window function over the link table, made once into a temporary table) |
| 6 % | the ZIP container (`zipfile` write) and `Workbook.save` |
| 3 % | the Ops-ticket rows (`ops_ticket.collect`) |

### 2.3 What is not duplicated

The full workbook, the CSV and the one-sheet report each read the page × problem rows once (`DETAIL_SQL`); the
workbook spills them to a temporary CSV on disk, so its memory is flat (171 MB peak for 1,086,762 rows, FU-01). The
crawl-file parts are cached per crawl file (`report_cache`), and the found-on table is built once per workbook and
shared by its sheets.

## 3. What was changed, and what was not

| Bottleneck | Measured cost | Action |
|---|---|---|
| Per-check ticket list (PostgreSQL) | 39.8 s per workbook at 50K | **Fixed** in PERF-FU-03, [#124](https://github.com/shivtej1201/qc_6/pull/124) (2.2 s, same bytes) |
| Rows past Excel's sheet limit | 38,188 rows silently missing at 50K | **Fixed** in PERF-FU-01, [#123](https://github.com/shivtej1201/qc_6/pull/123) (continuation sheets; build time unchanged, 130.8 s vs 132.2 s; peak RSS 171 MB both) |
| openpyxl cell writing | 58 % of the workbook's CPU | **Not changed.** The alternative is xlsxwriter (used by the SEO workbook), measured here at 2.1× faster (200,000 rows × 10 cells: openpyxl write-only 11.2 s, xlsxwriter constant_memory 5.3 s, with xlsxwriter also turning the URLs into links), but switching the 26-sheet workbook means re-validating its styles, links, date cells and Excel compatibility. Proposed as a separate, measured PR. |
| `_found_on` aggregation (SQLite) | 9.5 % | **Not changed.** An index on `(job_id, normalized_found_url, id)` in the crawl file would serve the window function; it changes the crawl file's schema (the engine's DDL), so it needs approval. |
| Excel compression | — | **Unchanged: off by default.** |

## 4. Remaining (estimates, not results)

- The full audit workbook at 50K cold: ≈ 300 s − 38 s (FU-03) ≈ 262 s, about 85 % of it CPU in the writer and the
  crawl-file queries. A faster writer is the only large lever left.
- At 1M URLs the page × problem rows alone (≈ 21.7 M at the 50K mixed density) would need about 21 sheets and
  ≈ 45 minutes of writing (**estimate**, linear from 1,086,762 rows in ≈ 130 s). For checks that large the CSV / ZIP download
  is the practical format; the workbook keeps every row (FU-01) but is slow to build and to open.
