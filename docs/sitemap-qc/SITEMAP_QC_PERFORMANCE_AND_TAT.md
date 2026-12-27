---
title: "Sitemap QC — Performance and Turnaround Time"
subtitle: "CrawlPulse QC V6 · measured stage timings, benchmark matrix, TAT estimation"
version: "1.1"
date: "27 December 2026"
---

# Sitemap QC — Performance and Turnaround Time (TAT)

| | |
|---|---|
| Product | CrawlPulse QC V6, version 6.0.0 |
| Document | Performance and TAT, version 1.1, 27 December 2026 (functional completion: whole-site fix confirmation, Sitemap files screen, retries, `<lastmod>` forms) |
| Code state | commit `4210acb` |
| Machine | Linux, 4 CPUs, 15 GB RAM, local SSD; PostgreSQL 16 on the same machine |
| Network | Loopback only: the fixture server ran on 127.0.0.1 |

**Measured** means taken from a run on the machine above. **Estimated** means calculated from the measurements with the stated assumptions, and is never a guarantee. Real websites add network latency, rate limits and CDN behaviour that loopback does not have.

## 1. How the timings were measured

| Source | What it measures |
|---|---|
| App database `runs.started_at` / `finished_at` | Duration of each check |
| App log (timestamps of each HTTP request, `[QC6] step` lines) | Discovery window, sitemap fetches, page crawl, post-crawl steps |
| Fixture server request log | Server-side answer time per sitemap file |
| `evidence/tools/stage_bench.py` | The app's own `discover_urls()` with timers wrapped around the reader's methods (no application code changed): HTTP fetch, gzip, parse/extract/validate, robots tests, normalisation, safety check, dedupe, summary, file records, findings, gzip save; peak RSS; Python heap peak (tracemalloc, separate run) |
| `curl -w` on the export endpoints | Excel and PDF generation time |

The stage timers nest: parsing calls normalisation and the safety check, and extraction calls the robots test. **Stages therefore do not add up to the total.** The total is `discover_s`, measured around `discover_urls()`.

## 2. Stage timings: measured in the app (checks #1, #2, #5)

| Stage | Check #1 (faulty, broken) | Check #5 (faulty, fixed) | Check #2 (good) |
|---|---|---|---|
| Check claimed by the worker | 18:43:17.62 | 18:46:57.91 | 18:44:56.21 |
| robots.txt (discovery) | 18:43:17.74 (0.12 s after the claim) | 18:46:57.92 | 18:44:56.22 |
| Sitemap fetches | 18:43:18.43 to 18:43:19.70 for 19 files, then `slow.xml` until about 18:43:34.7 (15 s timeout) | 18:46:58.31 to about 18:46:59.3 for 15 files | 18:44:56.63 to about 18:44:57.2 for 6 files |
| Discovery total (claim → first page request) | **17.4 s**, of which 15 s was one timeout | **1.4 s** | **1.0 s** |
| Page crawl (HTTP) | 18:43:35.0 to 18:43:38.0, 33 pages | 18:46:59.3 to 18:47:03.4, 50 pages | 18:44:57.2 to 18:44:59.6, 30 pages |
| Real-browser visits | 25 pages, until the end of the check | 25 pages | 25 pages |
| Post-crawl: report_package / link_facts / page_weight / pages_and_problems / link_intelligence / fixes / lifecycle_and_score | 0.03 / 0.08 / 0.01 / 0.04 / 0.11 / 0.05 / 0.06 s | 0.04 / 0.01 / 0.00 / 0.04 / 0.10 / 0.04 / 0.06 s | 0.03 / 0.01 / 0.01 / 0.04 / 0.10 / 0.04 / 0.04 s |
| Check duration | **56.4 s** | **40.9 s** | **39.1 s** |

Two observations:

- The post-crawl rows follow the order of the checks in the log, which is #1, #2, #4, #5.
- **Findings and DB persistence** of the sitemap findings are part of the `fixes` and `lifecycle_and_score` steps: 0.04–0.06 s for these checks.

Export generation (measured with `curl -w` against the running app):

| Export | Check #1 | Check #5 |
|---|---:|---:|
| Full workbook (`export.workbook.xlsx`) | 0.29 s (71 KB) | 0.19 s (79 KB) |
| Management workbook (`export.report.xlsx`) | 0.06 s (23 KB) | 0.04 s (22 KB) |
| Summary PDF (`report.pdf`) | 0.67 s (126 KB, 4 pages) | 0.62 s (139 KB, 5 pages) |

## 3. Stage timings: the sitemap stage on its own

Sitemap-stage figures for the two real-app sites, from `stage_bench.py`:

| Stage | Good site (6 files, 30 URLs), median of 3 | Faulty site (20 files, 50,038 URLs listed), 1 run |
|---|---:|---:|
| Discovery total | 0.350 s | 16.512 s |
| robots.txt discovery (before the reader starts) | 0.117 s | — |
| HTTP fetch (all files) | 0.181 s (6 calls) | 15.802 s (19 calls; 15 s is the `slow.xml` timeout) |
| gzip decompress | 0.0002 s | 0.0002 s |
| Parse, extract and validate | 0.0012 s | 0.190 s (11 files parsed) |
| URL normalisation | 0.0003 s | 0.168 s (50,056 calls) |
| URL safety check | 0.0003 s | 0.068 s |
| robots test per page | 0.044 s (30) | 0.044 s (33) |
| Page dedupe / scope | 0.0002 s / 0.0000 s | 0.0002 s / 0.0000 s |
| Summary, file records, findings | < 0.001 s | < 0.001 s |
| Save file records (gzip) | 0.0005 s (326 bytes) | 0.0007 s (1,355 bytes) |
| Peak RSS | 65.8 MB | 148.1 MB |
| Retries | 0 (the reader did not retry when this was measured; it now retries transient failures only, see the technical specification §4 and §4.1 below) | 0 |

## 4. Benchmark matrix (sitemap stage)

Set-up:

- Generated sitemaps on `bench-site.test`. Every entry has a `<loc>` and a `<lastmod>`.
- The 100K tier is an index plus two files of 50,000 addresses each. The gzip variant uses the same content.
- Three timed runs and one memory run per tier.
- The whole `discover_urls()` was run, with robots tests per page, dedupe and scope.
- 1,000,000 was not run, as instructed.

| Tier | Addresses | Files | Bytes (uncompressed) | Discovery: runs 1 / 2 / 3 | Median | Throughput (median) | Peak RSS | Python heap peak |
|---|---:|---:|---:|---|---:|---:|---:|---:|
| Small | 1,000 | 1 | 95,110 | 0.157 / 0.179 / 0.161 s | **0.161 s** | 6,200 URLs/s | 66.5 MB | 13.5 MB |
| Medium | 10,000 | 1 | 960,110 | 0.491 / 0.506 / 0.485 s | **0.491 s** | 20,400 URLs/s | 77.3 MB | 23.3 MB |
| Large | 50,000 | 1 | 4,800,110 | 2.043 / 2.012 / 2.004 s | **2.012 s** | 24,900 URLs/s | 122.5 MB | 67.4 MB |
| Stress | 100,000 | 3 | 9,700,479 | 4.057 / 4.114 / 4.217 s | **4.114 s** | 24,300 URLs/s | 170.8 MB | 108.2 MB |
| Stress, gzip | 100,000 | 3 | 276,458 gzip | 3.922 / 4.080 / 3.963 s | **3.963 s** | 25,200 URLs/s | 165.2 MB | 115.1 MB |

Stage medians in seconds (calls in brackets):

| Stage | 1K | 10K | 50K | 100K | 100K gzip |
|---|---:|---:|---:|---:|---:|
| HTTP fetch | 0.029 (1) | 0.031 (1) | 0.041 (1) | 0.059 (3) | 0.032 (3) |
| gzip decompress | 0.000 | 0.000 | 0.000 | 0.000 | 0.015 |
| Parse, extract, validate | 0.009 | 0.088 | 0.436 | 0.890 | 0.865 |
| Normalisation (nested) | 0.004 | 0.039 | 0.194 | 0.400 | 0.386 |
| Safety check (nested) | 0.005 | 0.040 | 0.193 | 0.395 | 0.390 |
| robots test per page | 0.008 | 0.064 | 0.328 | 0.761 | 0.718 |
| Page dedupe | 0.007 | 0.068 | 0.358 | 0.709 | 0.700 |
| Reader total (`extract_all`) | 0.061 | 0.326 | 1.544 | 3.204 | 3.106 |
| Summary + file records + findings + save | < 0.001 | < 0.001 | < 0.001 | < 0.001 | < 0.001 |

Reading the matrix:

- Time and memory grow roughly linearly with the number of addresses: about 40 µs per address, and about 1 MB of RSS per 1,000 addresses above a fixed base of about 66 MB.
- The per-file work (summary, records, findings) is constant and negligible.
- gzip reduces transfer size 35-fold and costs 15 ms to decompress 9.7 MB.
- On loopback the HTTP fetch is a small share. On a real network it is not (§5).

The raw results are in `evidence/stage-timing-matrix.jsonl`.

### 4.1 Re-measured after the functional-completion changes (retries, `<lastmod>` forms and counts, inventory fields)

The same matrix (`run_matrix.py`, same fixture, same machine, three timed runs and one memory run per tier), on the new code. Raw results: `evidence/stage-timing-matrix-p2.jsonl`. 1,000,000 was not run.

| Tier | Discovery: runs 1 / 2 / 3 | Median | Before (§4) | Change | Peak RSS (timed runs) | Python heap peak | Retries |
|---|---|---:|---:|---:|---:|---:|---:|
| Small, 1,000 | 0.183 / 0.171 / 0.154 s | **0.171 s** | 0.161 s | +6 % | 66.5 MB | 13.5 MB | 0 |
| Medium, 10,000 | 0.524 / 0.567 / 0.506 s | **0.524 s** | 0.491 s | +7 % | 77.4 MB | 23.3 MB | 0 |
| Large, 50,000 | 2.007 / 1.941 / 1.921 s | **1.941 s** | 2.012 s | −4 % | 122.5 MB | 67.4 MB | 0 |
| Stress, 100,000 | 4.110 / 4.075 / 3.972 s | **4.075 s** | 4.114 s | −1 % | 170.7 MB | 108.2 MB | 0 |
| Stress gzip, 100,000 | 3.935 / 3.972 / 3.832 s | **3.935 s** | 3.963 s | −1 % | 164.8 MB | 115.1 MB | 0 |

Stage medians at 100,000 (new code): HTTP fetch 0.054 s (3 calls), parse/extract/validate 1.038 s, robots test per page 0.707 s, page dedupe 0.650 s, reader total 3.267 s, saving the file records 0.0008 s.

To separate the code from the machine, the old tree (before these changes) and the new tree were also run back to back once each: 50,000 took 2.153 s (old) and 1.959 s (new), 100,000 took 3.881 s (old) and 4.080 s (new), with the same peak RSS (122.4 / 122.5 MB and 170.5 / 170.7 MB). The differences are within run-to-run noise; there is no measurable cost from the per-entry future-date check or the larger file records. The memory runs (with `tracemalloc`) show a higher RSS (261.5 MB at 100,000) because tracing itself uses memory; compare memory runs only with memory runs.

Retry overhead: none on a healthy site (one attempt per file in every run above). On a failing file it is bounded: at most 3 attempts (2 for a timeout) and at most 30 s of waits and retried requests per check. In the real check of the Faulty site (check 13), the one file that timed out cost 15.0 s more (a second 15 s attempt after a 0.6 s wait); the 429 file asked for 120 s and was not waited for; the 500 file is final and was not retried.

## 5. TAT estimation method

The turnaround time (TAT) of a Sitemap QC request is the time from **Check the site now** until the results can be exported.

```
TAT ≈ queue wait
    + discovery  ≈ robots.txt + Σ over files (latency + size ÷ bandwidth) + 15 s × unanswered files
                   + 40 µs × addresses (parse, validate, dedupe; measured)
    + page crawl ≈ pages ÷ crawl rate  (+ real-browser visits)
    + post-crawl ≈ measured: 0.4 s at 33 pages; 38.8 s at 5,000; 735.5 s at 125,000 pages
    + export     ≈ 0.2–0.7 s at small sizes (measured)
```

Assumptions behind the estimates below (not measured on a live site):

- 300 ms latency per sitemap file;
- 10 MB/s bandwidth;
- no unanswered file;
- the default **Standard** speed preset of 12 requests a second;
- an idle queue.

| Size | Example | Discovery (estimate) | Page crawl at 12 req/s (estimate) | Post-crawl | Sitemap-stage TAT (estimate) | Whole-check TAT (estimate) |
|---|---|---:|---:|---:|---:|---:|
| Small | 1 sitemap, 1,000 addresses | ≈ 0.6 s | ≈ 1.4 min | ≈ 10 s | **under 1 s** | **≈ 2 min** |
| Medium | index + 2 files, 10,000 addresses | ≈ 2 s | ≈ 14 min | ≈ 1 min | **≈ 2 s** | **≈ 15 min** |
| Large | index + 4 files, 100,000 addresses (≈ 10 MB) | ≈ 7 s | ≈ 2.3 h | ≈ 10 min | **≈ 7 s** | **≈ 2.5 h** |

The post-crawl figures are interpolated from the measured 5,000-page (38.8 s) and 125,000-page (735.5 s) release benchmarks.

These are **estimates, not guarantees**. The sitemap stage itself is a small share of the turnaround. The page crawl dominates, and it is governed by the agreed speed preset.

### 5.1 Factors that increase TAT

| Factor | Effect |
|---|---|
| A sitemap that never answers | +15 s each. Files are read one at a time, so the delays add up. |
| High latency per file (distant server, slow CDN) | + latency × number of files. Many small sitemaps cost more than a few large ones. |
| Many nested indexes | One more round trip per file. Depth is capped at 5. |
| 403 or 429 on sitemaps | No time lost, but the run is incomplete. A re-check is needed after access is allowed, which doubles the TAT. |
| Large or many pages | The page crawl grows with the number of pages. The sitemap stage grows only by 40 µs per address. |
| A lower speed preset or the site's rate limits | The page crawl grows in proportion. Do not raise the preset without the site owner's agreement. |
| Page limit reached | The sitemap tree is cut, sitemaps are not judged, and a second run with a higher limit is needed. |
| Other checks in the queue | Queue wait. |

### 5.2 What is not a factor

- Gzip sitemaps: decompression is fast.
- The number of sitemap problems: findings take under 1 ms.
- Score and lifecycle steps for sitemap fixes: under 0.1 s in these checks.

## 6. Reproduce

```bash
python evidence/tools/fixture_server.py 8765
```

Map the fixture host names to 127.0.0.1 in the hosts file, start the app with `QC6_ALLOW_PRIVATE_TARGETS=true`, and add a site for `http://bench-site.test:8765`. Then, from the repository root:

```bash
python docs/sitemap-qc/evidence/tools/stage_bench.py <site id> http://bench-site.test:8765/s100k-index.xml
```

Add `--mem` for the Python heap peak. `evidence/tools/make_bench_sitemaps.py` generates the sitemaps.
