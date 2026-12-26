# Release benchmark on final `main` (2026-12-26)

All numbers below were **measured** on this machine; none are projections. The earlier PERF-1B ladder
(`PERF_1B_SCALABILITY_RESULTS.md`) is kept as it was: its 10K, 50K and 100K runs are the "before" here.

## 1. Method
* **Code**: `main` at `c34f7ea` (all pending work merged: PERF-1C/D/E/F/G, sitemap findings, image evidence,
  #142–#145). Before: `main` before the PERF work (the PERF-1B ladder, same driver).
* **Driver**: `scripts/bench_capacity.py` (the PERF-1B driver, unchanged, now in the repository; Linux only). It runs one whole-site Page check in-process through
  `qc6.workers.runner.execute_run` against the stand-in site `scripts/bench_site.py` on this machine: N pages,
  about 43 links a page, all answering 200, images off (as in the ladder). Site rate limit 200 requests a second;
  QC's own presets for rate and concurrency (unchanged). A new empty PostgreSQL database and data folder for each run.
* **Machine**: 4 CPUs, 15 GB RAM, PostgreSQL 16 on the same machine (`fsync=off`, as for every earlier ladder run),
  Linux, Python 3.12. Nothing else heavy ran during a benchmark.
* **Measured by the driver**: wall time (total, crawl and parse until import, import), crawl pages a second, peak
  and average RSS of the QC process (sampled), disk (run folder, `coverage.db`, the PostgreSQL database), the
  post-crawl steps (seconds each, from the worker's own step timer), findings, fixes and the health score.

## 2. Results

| Run | Code | Pages | Total | Crawl + parse | Import | Crawl pages/s | End-to-end pages/s | Peak RSS | Avg RSS |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| R5k | final `main` | 5,000 | **104.1 s** | 91.8 s | 12.3 s | 77.4 | 48.0 | 610 MB | 337 MB |
| typ_d | before PERF | 10,000 | 187.7 s | 158.0 s | 29.6 s | 82.8 | 53.3 | 752 MB | 420 MB |
| L50k | before PERF | 50,000 | 1,085.0 s | 888.1 s | 196.6 s | 68.6 | 46.1 | 2,718 MB | 882 MB |
| L100k | before PERF | 100,000 | 2,202.4 s | 1,705.1 s | 496.9 s | 73.0 | 45.4 | 4,915 MB | 1,456 MB |
| **R125k** | **final `main`** | **125,000** | **2,321.5 s** | 2,029.8 s | **291.0 s** | **79.6** | **53.8** | **4,465 MB** | 1,506 MB |

Every run: every page answered 200, 0 errors, 0 retries; health score 43.3–43.5 (the same stand-in site).
R125k: 742,314 findings, 125,430 fixes, 5,374,970 links extracted, 631 MB of HTML; parse 18.7 ms a page (p95 27.4).

### Disk
| Run | Run folder | of which `coverage.db` | PostgreSQL | Run folder a page | PostgreSQL a page |
|---|---:|---:|---:|---:|---:|
| R5k | 0.29 GB | 0.15 GB | 82 MB | 55.9 KB | 16.0 KB |
| L100k | 5.78 GB | 3.13 GB | 787 MB | 56.5 KB | 7.7 KB |
| R125k | 7.25 GB | 3.92 GB | 963 MB | 56.7 KB | 7.7 KB |

### Post-crawl steps (seconds; report and Excel generation is `report_package`)
| Step | R5k | 10K (before) | 100K (before) | **125K (final)** |
|---|---:|---:|---:|---:|
| lifecycle and score | 1.3 | 5.9 | 278.8 | **30.5** |
| report package (workbooks, CSVs, PDF summary) | 10.0 | 18.0 | 196.0 | 257.2 |
| link facts | 2.7 | 4.0 | 102.2 | 162.9 |
| link intelligence | 3.5 | 7.0 | 78.8 | 93.9 |
| pages and problems | 3.3 | 5.6 | 73.1 | 89.6 |
| fixes | 4.2 | 11.0 | 65.5 | 76.3 |
| page weight | 13.8 | 14.2 | 25.2 | 25.1 |
| **all steps** | 38.8 | 65.7 | 819.6 | **735.5** |

## 3. Comparison (per page, so the sizes compare)
| | 100K before | 125K final | Change |
|---|---:|---:|---:|
| Total time a page | 22.0 ms | 18.6 ms | **−16 %** |
| Import a page | 4.97 ms | 2.33 ms | **−53 %** |
| Lifecycle and score a page | 2.79 ms | 0.24 ms | **−91 %** |
| Report package a page | 1.96 ms | 2.06 ms | +5 % (the same work; it grows with links) |
| Link facts a page | 1.02 ms | 1.30 ms | +27 % (more links in all: 125K pages) |
| Crawl pages a second | 73.0 | 79.6 | **+9 %** |
| Peak RSS | 4,915 MB | 4,465 MB | **−9 %, with 25 % more pages** |

* 25 % more pages took 5 % more time in all.
* The PERF-1E/1F changes show where they were aimed: import (findings by COPY) and the fix lifecycle and score.
* Report package and link facts still grow a little faster than the page count (they handle every link: 5.4 million
  at 125K). They are the largest post-crawl steps now and the next place to look.
* 5K: 104 s in all, 39 s of it post-crawl steps. A small site is dominated by fixed costs: page weight's 14 s is about
  the same at 5K and 125K.

## 4. 500,000 pages: not run
Not practical on this machine, and so not measured:
* **Disk**: 56.7 KB of run folder and 7.7 KB of PostgreSQL a page (both measured at 125K, flat from 100K) give
  about **28 GB + 4 GB** at 500K. This machine had 21–23 GB free.
* **Time**: at the measured 18.6 ms a page, about 2.6 hours; peak memory would pass the 15 GB of this machine if it
  kept growing as from 5K to 125K (this is not measured and may not hold).
Neither figure is a result. A 500K run needs a machine with at least 64 GB of free disk and 32 GB of RAM.
No 1M run was made.

## 5. Reproduce
```bash
# the stand-in site, the driver and one run (fresh database and data folder)
psql -h 127.0.0.1 -p 5440 -U postgres -c "CREATE DATABASE perf1_r125k"
BENCH_ROOT=<checkout of main> BENCH_PAGES=125000 BENCH_RATE=200 BENCH_OUT=out_R125k \
QC6_DATABASE_URL=postgresql://postgres@127.0.0.1:5440/perf1_r125k QC6_DATA_DIR=data_R125k \
QC6_ALLOW_PRIVATE_TARGETS=true QC6_ENV_FILE=none python3 scripts/bench_capacity.py
```
PostgreSQL needs `shared_preload_libraries=pg_stat_statements` for its
per-statement figures.
