# Speed at 50,000 pages: where the time goes and what changed

Measured on a generated 50,000-page site (about 43 links per page, 2,149,970 link rows, 441,289 findings,
50,253 fixes), one whole-site Page check with `scripts/bench_capacity.py`, PostgreSQL 16 on the same machine.
Baseline: `main` at d396d0a. After: this branch. Same machine, same settings, one run each.

Scope agreed for this work: **code only**. Request rates, worker counts, robots handling, retries, host cooldowns,
Excel writer settings, scoring, rules and fix identity are unchanged.

## Results

### Whole check (benchmark rate 200 requests/s, so the crawl is not held back by the rate limit)

| | main | this branch | change |
|---|---:|---:|---:|
| Whole check, start to finish | 986.6 s | 832.8 s | −154 s (−16%) |
| Crawl speed | 71.7 pages/s | 81.8 pages/s | +14% |
| Post-crawl steps, total | 281.9 s | 213.9 s | −68 s (−24%) |
| Process CPU (user) | 846.8 s | 725.5 s | −14% |
| Peak memory | 2,132 MB | 2,130 MB | same |

Post-crawl steps:

| Step | main | this branch |
|---|---:|---:|
| report_package (per-check CSVs) | 100.6 s | 95.8 s |
| link_facts (links to Parquet) | 39.6 s | 18.9 s |
| link_intelligence | 41.5 s | 15.5 s |
| lifecycle_and_score | 15.2 s | 2.3 s |
| pages_and_problems | 33.0 s | 33.6 s |
| fixes | 32.8 s | 31.1 s |
| page_weight | 19.1 s | 16.8 s |

### Same answers

| | main | this branch |
|---|---|---|
| Findings | 441,289 · 70745ede14f0d7c2 | 441,289 · 70745ede14f0d7c2 |
| Fixes | 50,253 · 98a993c8a58347ee | 50,253 · 98a993c8a58347ee |
| Score | 43.5 · 92e0744d733264d1 | 43.5 · 92e0744d733264d1 |
| Findings with evidence | cde74416134aadb0 | cde74416134aadb0 |

The benchmark's own evidence hash differs between the two runs (18f3076443fa5d7e / 900ab36055797ca7). The only
cause is the port of the fixture's second host (127.0.0.2), which changes every run and which the hash does not
normalise. With both hosts normalised, every one of the 441,289 rows matches (last row of the table).

Report package CSVs, compared as sorted rows without per-run columns (timestamps, response times): 13 of 18 files
are identical. 00 and 01 hold run times and file sizes. 03, 12 and 14 differ only in fields that depend on crawl
timing, and those also differ in files whose code did not change. Example: whether an address was "already
validated" or "joined the in-flight check" when a second page reached it, and which page saw an address first.
Run against the same database, the changed 03 query gives byte-identical output (ace235978be5b03f).

### Report downloads (same 50K check, built the way the report worker builds them)

| Report | main | this branch |
|---|---:|---:|
| Report package (ZIP) | 132.4 s | 101.8 s |
| Management report | 59.9 s | 3.2 s ¹ |
| Full audit | 100.9 s | 102.3 s |
| One-sheet | 39.2 s | 41.5 s |
| Non-domain URLs | 23.9 s | 25.5 s |
| SEO workbook | 21.5 s | 22.0 s |
| Summary PDF | 8.6 s | 4.9 s |
| **All seven** | **386.4 s** | **301.2 s** |

¹ Built straight after the package in the same process, so it reuses the figures the package just worked out
(exact-input cache, `qc6/report_cache.py`). Built on its own it still works them out. That step went from
44.7 s to 25.1 s; a standalone management build was not timed.

Full audit, one-sheet, non-domain and SEO workbook were not changed. Their differences are run-to-run noise.
Most of their time is spent writing rows to the workbook (openpyxl, write-only mode).

### Screens and start-up

All 38 routes, opened in a real browser against the 50K data, two passes (cold and warm). Main and this branch
were run against the **same** database:

| | main | this branch |
|---|---:|---:|
| Start-up to first API answer | 0.62 s | 0.63 s |
| 38 screens, cold, total | 16.0 s | 16.4 s |
| 38 screens, warm, total | 14.6 s | 14.4 s |
| Slowest screen (Tickets) | 1.26 s | 1.33 s |

Screens and start-up were already fast on this data and were not changed. The measurement's 0.2 s settle steps
account for the small differences. Limitation: the benchmark data has one site and one check, so screens that list
many sites or compare many checks were not tested at scale.

Tickets is the slowest screen. Its `to_raise` query spends 0.87 s counting distinct pages per ticket group over
441,289 findings, and the sorts spill to disk at PostgreSQL's default 4 MB `work_mem`. A larger `work_mem` for
that query gave 0.63 s with identical rows. That is a database memory setting rather than a code fix, so it is
not part of this change.

## What changed

1. **sniffio pinned** (`requirements.txt`, `pyproject.toml`). httpcore asks sniffio which event loop is running,
   several times per request. When the module is missing, each call searches `sys.path` again: 25.2 µs per call,
   against 0.30 µs with it installed. This change is the main reason crawl speed rose from 71.7 to 81.8 pages/s
   when the crawl is not rate-limited.
2. **Link facts export and the 03 URL audit walk the table in id order** (`qc6/facts.py`,
   `engine/qcv5/reports/on_page_csv_packager.py`). `+r.job_id` tells SQLite not to use the job index and then sort
   2.15M rows; the rows come out in the same order. Link facts: 30.2 s → 13.1 s, identical row hash.
3. **DuckDB lookups load their address list as one Arrow table** instead of one INSERT per address
   (`qc6/linkgraph.py`, `qc6/seo_status.py`). Canonical-target status: 12.5 s → 0.2 s, identical result. The
   same applies to the "links to pages that were not fetched" check in the lifecycle step (about 9 s).
4. **The link-target check works out each target page's rule once** (`qc6/tech_checks.py`), not once per link.
   Same output, in the same order.
5. **Management report figures read the links in table order** (`qc6/smt_report.py` `REL_SCAN`). This applies
   only to figures that don't depend on read order: counts, sums, distinct counts, MIN, and ORDER BY clauses that
   name every tie-breaker. The one GROUP_CONCAT query keeps the index. `collect()`: 44.7 s → 25.1 s, identical
   result. The report package now shares the exact-input figure cache with the management report.

`tests/test_speed_equivalence.py` compares each change with a copy of the code it replaced. The test data is
designed to catch order and edge cases: two checks in one file, ties, redirects, noindex and canonical targets,
and empty or missing inputs.

## What was looked at and left alone

- **Per-page analysis store** (`synchronous=FULL`, one commit per page): deliberate crash safety. Its cost is
  mostly disk waits that don't hold the interpreter lock.
- **Fixes upsert**, one statement per fix (50,253 calls, about 3 s in PostgreSQL plus Python overhead). Batching
  it could save roughly 8–10 s, but it touches how fix identity is assigned. It needs its own change and its own
  review.
- Host audit row query (0.7 s to gain), robots items (4 s), trust-gate counts (about 7 s), CSV re-validation
  (an intended independent check), CSV writing (C code), workbook "found on" (its GROUP_CONCAT order matters).

## What this means at the default rate

At the default 12 requests per second, a 50,000-page check makes about 50,750 requests, which takes about 70
minutes. The crawl is held back by the rate limit, not by CPU. These changes don't shorten that part, and the
rate is a policy setting that only the owner can change. What they shorten is everything after the crawl
(about 68 s less), report downloads (about 85 s less across all seven) and CPU use during the crawl.

## How to repeat

```bash
BENCH_PAGES=50000 BENCH_RATE=200 BENCH_OUT=out QC6_DATABASE_URL=postgresql://…/bench QC6_DATA_DIR=data \
  QC6_ALLOW_PRIVATE_TARGETS=true QC6_ENV_FILE=none python scripts/bench_capacity.py
```
