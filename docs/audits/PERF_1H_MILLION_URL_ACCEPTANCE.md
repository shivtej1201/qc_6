# PERF-1H — One-million-URL acceptance

| | |
|---|---|
| **Verdict** | **FAIL — one million URLs in four hours was not demonstrated.** The 1M run was not executed (§1, §9). |
| What was run instead | The largest run judged safe on this machine: **50,000 mixed URLs** (100,000 mixed would need ≈ 10 GB at the import peak and ≈ 15 GB of disk, estimated from this run), image checks on, on the combined code of PERF-1C…1G, with every required report built and checked |
| Measured end to end (50,000 URLs, reports included) | **≈ 4,030 s (67 min): ≈ 12.4 URLs/s** — the 4-hour target for 1M needs 69.4 URLs/s |
| Date | 2026-12-24/25 |

Labels: **measured** = taken on the test machine during this acceptance; **estimate** = arithmetic from those
measurements, shown, never a test result.

---

## 1. Preconditions

| Precondition | Status |
|---|---|
| All approved optimisation PRs merged | **Not met.** PERF-1C…1G are open and unmerged: [#121](https://github.com/shivtej1201/qc_6/pull/121) (1C), [#119](https://github.com/shivtej1201/qc_6/pull/119) (1D), [#117](https://github.com/shivtej1201/qc_6/pull/117) (1E), [#120](https://github.com/shivtej1201/qc_6/pull/120) (1F), [#118](https://github.com/shivtej1201/qc_6/pull/118) (1G). The brief says not to execute the final gate before they are merged; this run is the pre-merge evidence on a local combination, not the acceptance itself. |
| Exact code | Local branch `perf/1h-combined` at `4fe99af`: main `bb4a2b7` + 1C `3c8c165` + 1D `132d53d` + 1E `de88c7b` + 1F `d76586c` + 1G `c1b067d` (merges only, no conflicts, no other change). Not pushed. |
| Clean working tree | Yes (0 changed files) |
| Migrations | 33 files, `001`…`033`; none added by any PERF PR |
| Dependencies | Unchanged by every PERF PR. Python 3.13.18; fastapi 0.164.0, uvicorn 0.54.0, asyncpg 0.32.0, httpx 0.28.1, duckdb 2.0.1, pyarrow 26.0.1, openpyxl 3.1.5, xlsxwriter 3.2.9, reportlab 5.0.1, psutil 7.2.2 |
| Worker configuration | One worker, one check (one site cannot use more: `runner.CLAIM_SQL`); default concurrency; site rate cap 200 req/s; image checks on |
| Hardware | 4 vCPU Intel Xeon @ 2.10 GHz, 15 GiB RAM, virtio disk; container |
| PostgreSQL | 16.15, local; `shared_buffers` 160 MB, `work_mem` 4 MB, `max_connections` 100, **`fsync=off`** (test database only: writes are faster than on a durable production setting) |
| Disk / memory before the run | 19 GB free disk; 14.7 GB available memory |
| Backup and recovery readiness | Scratch databases and data directories created for this run only; no production data, nothing to back up |
| Isolation | Synthetic fixture on loopback (127.0.0.x); no external website was contacted |
| Full test suite on the exact combined code | **2,933 passed, 0 failed** (24 min 55 s, PostgreSQL 16) |

## 2. Dataset

Synthetic and reproducible: page *i* of *N* is decided by `i % 100` (`mix_site.py`, using the repository's
`scripts/bench_site.py` for typical pages and a real 150 KB public DOM for heavy pages).

| Share | Kind | 50,000-URL run |
|---|---|---|
| 60% | Typical HTML (≈ 300 words, 30 site links, 3 + 3 images, canonical, meta) | 30,000 |
| 20% | Small HTML | 10,000 |
| 5% | Heavy HTML (150 KB DOM, 1,000 site links) | 2,500 |
| 1% | Many links (2,000 site links) | 450 |
| 1% | Never answers (connection timeout) | 50 |
| 3% / 1% | 404 / 403 | 1,500 / 500 |
| 1% | 429 once with `Retry-After: 2`, then the page | 500 |
| 2% | 500 | 1,000 |
| 3% | 301 to a typical page | 1,500 |
| 2% | Slow (2.5 s) | 1,000 |
| 1% | Invalid markup | 500 |
| 1% | Non-HTML (PDF / JSON) | 500 |

Hashes (SHA-256): `mix_site.py` `88ca739f…74bfb1`, heavy body `ee54b3bf…16f98b`, `bench_site.py` `dc7a11ee…6eaf`;
all three concatenated `0bac2dd6b29cfe4679c7457c9700f7dfdfb18e6f2c602460898dac485076dd58`.

## 3. Stage durations (measured, 50,000 URLs)

The clock starts when the check starts and stops when the last required report is built. The check and the
reports were timed separately (reports cold, one at a time, on a fresh server each).

| # | Stage | Time | Notes |
|---|---|---|---|
| 1 | Discovery | < 40 s | Sitemap of 50,000 URLs read at the start; the first pages were parsed in the first 40 s sample window. Not separately instrumented. |
| 2–4 | Fetching, parsing, page-level audit (one pipeline) | **1,426 s** | 50,000 pages: **35.1 pages/s**. 54,853 requests (latency avg 177 ms, p95 236 ms); parse mean 42.7 ms, p50 17.6 ms, p95 291 ms over 49,450 HTML/other bodies; process CPU ≈ 103% (one core of four) |
| 2b | End-of-crawl second check of network failures | **1,076 s** | 51 URLs that never answer, re-tried 8 at a time with ≥ 45 s timeouts; the process is idle. All 51 confirmed. Pre-existing engine behaviour (§7.3). |
| 7a | CSV package (V5) | 285.2 s | |
| 7b | Link facts (Parquet, 5.8 M link rows) | 190.7 s | |
| 7c | Page weight sample | 13.5 s | |
| 5 | Cross-page audit (pages and problems, link intelligence) | 71.8 + 80.0 s | |
| 6 | Finding persistence (`fixes` step: 59,970 fixes, 1,086,762 findings) | 50.0 s | Findings written with one `COPY` + `INSERT … SELECT` (PERF-1E): 19.5 s server time |
| 8 | Scoring (lifecycle and score) | 14.9 s | PERF-1F's linear lifecycle; main took 78.6 s at 50,000 typical pages |
| — | **Check total** | **3,208.9 s** | |
| 9 | Excel, cold | 300.5 s full audit (102 MB) · 229.8 s management · 80.3 s one-sheet · 44.5 s non-domain · 25.9 s SEO | 680.9 s together |
| 10 | PDF, cold | 18.1 s executive · 19.3 s technical | 37.4 s |
| 11 | Report packaging (`report_package.build_files`) | 106.7 s | 7 files |
| — | **Total to every report** | **≈ 4,034 s (67.2 min)** | **12.4 URLs/s end to end** |

## 4. Resources (measured)

| Resource | Value |
|---|---|
| CPU | Process ≈ 103% during the crawl (one core of four); 2,198 s CPU in total (parse threads 527 s, worker threads 712 s, event loop 145 s); PostgreSQL ≈ 2% average |
| Memory | Crawl ≤ 1,123 MB; steps before the import ≤ 1,352 MB; **import peak 4,883 MB** (4,966 MB `ru_maxrss`); 1,675 MB after the check. Report builds: +60 to +826 MB above the idle server |
| GC | 38,764 / 3,524 / 120 collections (gen 0/1/2), 142 s in total; gen 2 alone 85.5 s |
| SQLite | Working file 3.87 GB; run directory 7.0 GB; 6,467,225 rows written; flush avg 6.3 s, p95 9.1 s; write queue at its 2,000 bound (writer saturated) |
| PostgreSQL | 764 MB database; 193,340 statements, 35.8 s total; largest `findings` 486 MB, `pages` 167 MB |
| Network | 54,853 requests, 21.6 req/s achieved against a 200 cap (CPU-bound, not rate-bound); 456 timeouts (the 50 dead URLs, retried) |
| Queues | parse queue peak 8; destination queue peak 276; write queue peak 1,999 |
| Disk throughput, WAL size, PostgreSQL connections | **Not captured** by this harness (the sampler's disk counters were not usable). The worker's pool is at most 10 connections. |
| Progress read | Off the event loop (PERF-1C): a 30 s `py-spy` sample late in the crawl shows the progress scan only on a worker thread (47 samples), none on the event loop |

## 5. Reconciliation (measured)

| Count | Value | Check |
|---|---|---|
| Input / discovered URLs | 50,000 / 50,000 | equal |
| Fetched | 50,000 | every URL has a terminal state; 0 pending, 0 blocked |
| 2xx | 46,950 | 30,000 typical + 10,000 small + 2,500 heavy + 450 many-link + 1,000 slow + 500 invalid + 500 non-HTML + 500 (429 → retried) + 1,500 (301 → followed) |
| 404 / 403 / 5xx / timeout | 1,500 / 500 / 1,000 / 50 | equal to the dataset |
| Redirected | 1,500 | equal |
| Retried | 549 | 500 × 429 (Retry-After honoured) + the dead URLs |
| Audited (HTML parsed) | 46,450 | 46,950 − 500 non-HTML |
| Links / images found | 5,809,382 links (5,829,000 occurrences), 453,000 images | |
| Findings / fixes / score | 1,086,762 / 59,970 / **39.0** | score equals the 10K mixed reference (39.0) |

**Deterministic reference (smaller dataset).** The same mixed dataset at 10,000 URLs gives the same findings
digest on main in 3 of 3 runs (`4a84f3df…`); the combined code on it: see §5.1.

### 5.1 Combined code vs main on the 10K mixed reference

Same dataset, 10,000 URLs, image checks off, rate cap 200; main = 3 runs on 2026-12-24 (PERF-1B), combined = 1 run.

| | main `bb4a2b7` (3 runs) | combined `4fe99af` |
|---|---|---|
| Findings digest (rule, severity, page, subject) | `4a84f3df0ba6c54a` × 3 | **`4a84f3df0ba6c54a`** |
| Fixes digest | `a3b8dccbcca8ae3b` × 3 | **`a3b8dccbcca8ae3b`** |
| Findings / fixes / audited pages / score | 247,142 / 12,221 / 9,290 / 39.0 | identical |
| Every output file (CSV / Parquet rows and headers, SQLite table counts) | | **identical** to main |
| End to end | 745.4 / 753.0 / 762.3 s | 724.2 s |
| Parse p95 | 287 / 304 / 302 ms | 262 ms |
| Post-crawl steps (sum) | 111.2 / 108.7 / 118.2 s | 100.0 s |
| `fixes` step / lifecycle step | 16.3 / 15.3 / 19.6 s; 5.9 / 5.0 / 5.9 s | 9.6 s; 2.7 s |
| Peak RSS | 1,259 / 1,324 / 1,285 MB | 1,315 MB |

No finding, fix, score or file differs from main on the mixed dataset (errors, redirects, retries, timeouts,
non-HTML and heavy pages included). At 10K the time saved is small (−3%); the stage gains grow with size
(lifecycle: §3).

## 6. Report validation

- Every report request answered 200. All five workbooks are valid ZIP files; both PDFs are complete (`%%EOF`;
  6 and 24 pages); the report package has its 7 files.
- Full audit workbook: 26 sheets. "QC Problems" 59,971 rows (59,970 fixes + header): complete.
- One-sheet export: says at the top "this sheet shows the first 988,570 of 1,086,762 page rows (Excel's limit per
  sheet). The CSV or ZIP download has every row." Correct.
- **"QC Problem Pages" stops at Excel's limit without saying so (pre-existing defect, not caused by any PERF PR).**
  The check has 1,086,762 page rows; the sheet holds 1,048,574 and its last row is an ordinary data row: the
  "Excel stops at …" note that `workbook.py` adds is never written, because the row source
  (`export.py`, `if n >= EXCEL_MAX_ROWS - 2: break`) stops exactly at the limit, so the writer never sees a further
  row. 38,188 page rows are missing from that sheet with no notice; the CSV / ZIP download has them all.
  `export.py` and `workbook.py` are unchanged by PERF-1C…1G. Owner decision needed (§10).
- `internal-tickets` API on this check: p50 21.0 s, p95 24.9 s, **3.35 MB** response (main at 100K typical pages:
  1.6 s, 42 KB). Not bounded; open item.

## 7. Failures and recovery (separate controlled tests; the acceptance run was not disturbed)

| Scenario | Evidence | Result |
|---|---|---|
| Worker crash | `test_crash_resume::test_killed_worker_resumes_with_identical_results`, `test_recovery::test_crashed_check_is_requeued_and_finishes`, `test_worker_supervision` (8), `test_spider_recovery::test_sigkill_mid_crawl_then_resume_from_sqlite`, `test_perf_1c_workers::test_a_crash_restarts_only_that_worker` | pass (full suite) |
| Application restart / graceful stop | Live, 6,000 pages (PERF-1C): SIGTERM at 2,059 pages → worker exit 0, check back to `queued` → new worker → `completed`, 6,000 pages, 90,184 findings, 6,186 fixes, score 43.3, per-rule digest equal to an uninterrupted run. `test_launcher_restarts_a_killed_worker_and_stops_cleanly` | pass |
| Database interruption | Live, 4,000 pages: every PostgreSQL connection of the check's database terminated twice, 5 s apart, at 1,325 pages fetched. The worker did not exit; the check completed with 4,000 pages, 60,195 findings, 4,172 fixes, score 43.2 and a per-rule digest equal to the uninterrupted run | pass |
| Interrupted report generation | Live, on the 50,000-URL check: full audit workbook requested, server killed (SIGKILL) 8 s into the build → no partial file left; new server, same request → 200, 102 MB, 26 sheets, valid ZIP, 313 s. `test_report_centre::test_a_failed_build_is_recorded_leaves_no_file_and_can_be_retried` | pass |
| Resume after interrupted crawl | Covered by the graceful-stop and crash rows above (resume from the SQLite working file) | pass |

### 7.3 Pre-existing behaviour that dominates at scale: the end-of-crawl second check

URLs that fail for a network reason are re-tried after the crawl, 8 at a time, with timeouts of at least 45 s
(`RECHECK_CONCURRENCY = 8`, unchanged from main). With 51 dead URLs this took 1,076 s, 34% of the check, with the
process idle. **Estimate** at 1M URLs with the same share of dead URLs (0.1%): 1,000 URLs ≈ 125 rounds × ≈ 154 s
≈ 5.3 h — on its own longer than the 4-hour target.

## 8. Throughput and the 1M target

| | Measured (50K mixed, combined code) | Needed for 1M in 4 h |
|---|---|---|
| Fetch + parse | 35.1 pages/s (one core) | ≥ ≈ 100 pages/s to leave time for the rest |
| End to end, reports included | 12.4 URLs/s | 69.4 URLs/s |
| Import peak memory | 4.9 GB | bounded (≈ 15 GiB here) |

**Estimates for 1M on this machine, from the 50K run (not results):** fetch + parse ≈ 7.9 h at 35 pages/s; second
check ≈ 5.3 h (§7.3); post-crawl steps ≈ 3.9 h if linear; import memory ≈ 4.9 GB × 20 ≈ 98 GB if linear — it does
not fit in 15 GiB, so the run would fail before it finished. Excel cannot hold the 1M page rows in one sheet.

## 9. Verdict

**FAIL.** PASS needs one million input URLs checked, with reports, within four hours. That was not run, for three
reasons, each measured:

1. **Memory:** the import holds the whole check in memory: 4.9 GB at 50K mixed URLs and 100K typical URLs;
   estimated ≈ 98 GB at 1M. The machine has 15 GiB.
2. **Throughput:** one check runs on one core: 35 pages/s fetch + parse on the mixed data; 12.4 URLs/s end to end.
3. **Idle tail:** the end-of-crawl second check grows with the number of dead URLs (≈ 5.3 h estimated at 1M).

The preconditions are also unmet (PRs not merged). No projection in this document is presented as a result.

### What did pass on the 50,000-URL run

Complete URL accounting; Retry-After honoured; every report built; 0 test failures; the five recovery scenarios;
correctness equal to main where compared (§5.1, and the per-PR comparisons in the PRs listed in §1).

## 10. Bottlenecks and next steps (ordered by measured effect at 50K)

| # | Bottleneck | Evidence | Next step | Owner decision? |
|---|---|---|---|---|
| 1 | Import memory linear in the check | 4.9 GB peak at 50K mixed / 100K typical; 2.8× the crawl's RSS | Stream pages and findings into PostgreSQL in batches instead of building the whole check in memory | no |
| 2 | One core per check | Process ≈ 103% CPU; 3 cores idle; parse threads + worker threads hold the GIL | Parsing in a process pool (needs the whole page pass in the child) | design review |
| 3 | End-of-crawl second check | 1,076 s idle for 51 dead URLs | Run it during the crawl, raise its concurrency for unresponsive hosts, or cap its total time | yes: how long to wait for dead URLs |
| 4 | CSV package + link facts | 476 s at 50K (link facts 25.6× from 10K → 100K on main) | Profile both; write in columnar batches | no |
| 5 | SQLite writer | Write queue at its bound; flush avg 6.3 s | Larger transactions or a second writer database for links | no |
| 6 | Excel at scale | Full audit workbook 300 s cold, 102 MB; one sheet truncates silently (§6) | Fix the missing truncation note; decide whether 1M-row reports are Excel at all | yes |
| 7 | Whole-check API endpoints | `internal-tickets` 21 s / 3.35 MB; `segments` 1.4 s; `structure` 0.8 s at 50K | Paginate / bound like `crawl-graph` (PERF-1G: 6.0 s → 0.27 s at 100K) | no |
| 8 | Agreed host rate | The product default is 12 req/s: 1M pages ≈ 24.9 h of requests alone | Not an engineering change | yes |

Hardware: 4 vCPU / 15 GiB is below what a 1M check needs today (memory above all). Responsible rate limits: this
test used a 200 req/s cap on a local fixture; a real site at the default 12 req/s cannot be checked at 1M in 4 h
by any amount of optimisation.

Do not merge or deploy further changes without owner approval.
