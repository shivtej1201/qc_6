# PERF-1B — Performance baseline (measurement only)

| | |
|---|---|
| Main measured | `bb4a2b7957e005381f2d6018f8931ceec80cd534` (verified with `git fetch` on 2026-12-24), unmodified worktree |
| Scope | Prompt PERF-1B. **No application code, concurrency setting, schema or dependency changed.** Every run used a fresh PostgreSQL database and data directory, against local fixture sites only. Nothing merged or deployed. |
| Ladder | 10K (this document), then 50K and 100K ([PERF_1B_SCALABILITY_RESULTS.md](PERF_1B_SCALABILITY_RESULTS.md)). The owner approved all PERF prompts on 2026-12-24; 250K and above were **not run** (memory safety, §7 of the scalability document). |
| Companions | [PERF_1B_SCALABILITY_RESULTS.md](PERF_1B_SCALABILITY_RESULTS.md), [PERF_1B_CAPACITY_PROJECTION.md](PERF_1B_CAPACITY_PROJECTION.md); the 1A audit ([PERF_1A_ARCHITECTURE_AUDIT.md](PERF_1A_ARCHITECTURE_AUDIT.md)) holds the rate sweep and the report/API timings, which are not repeated here |

Labels: **measured** = taken on the test machine; **estimate** = arithmetic from measurements, shown.

---

## 1. Environment

| Item | Value |
|---|---|
| CPU | 4 vCPU, Intel Xeon @ 2.10 GHz (virtual machine) |
| Memory | 15 GiB |
| Disk | virtio block device; 14–23 GB free during the runs (benchmark files cleaned between steps) |
| OS / Python | Linux 6.18; Python 3.13.18; SQLite 3.53.1 |
| PostgreSQL | 16.15 on 127.0.0.1, `fsync=off`, `shared_buffers` 160 MB, `pg_stat_statements` on. **`fsync=off` makes database writes faster than on a real install.** |
| Network | Fixture sites on the same machine over loopback: no internet latency, no packet loss. Results are the **software ceiling**, not what a real site gives. |
| Harness | `bench.py` (kept out of the repository): starts a fixture site, creates a site and a check through the normal services, runs one worker iteration (`execute_run`) in-process, samples RSS / CPU per thread group / GC every second, then reads `coverage.db`, PostgreSQL and `pg_stat_statements`. |
| Rate cap | 200 requests/s unless stated, deliberately above the CPU ceiling so the software limit shows. The product default is 12 req/s (1A §6 measured it: rate-bound, 945 s for 10K). |

## 2. Datasets

| Brief | Fixture used | What a page is |
|---|---|---|
| A — small pages | 20% of the **mixed** fixture | ≈ 0.3 KB: a title, a heading, two sentences, 3 links |
| B — typical pages | `scripts/bench_site.py` (**typical**), and 60% of the mixed fixture | ≈ 4.9 KB HTML, ≈ 300 words, 30 internal + 5 category + 2 redirecting + 1 removed + 3 outbound links, 6 images on two hosts (image checks were off in these runs, as in 1A) |
| C — heavy pages | `heavy_site.py` (1K, 1A §5.4), and 5% of the mixed fixture | a real 150 KB storefront DOM with 1,000 links |
| D — failure scenarios | 18% of the mixed fixture, by `i % 100` | 404 (3%), 403 (1%), 429 once with `Retry-After: 2` then the page (1%), 500 (2%), 301 to a page (3%), slow 2.5 s (2%), invalid HTML (1%), PDF or JSON (1%), 2,000-link page (1%; every 1,000th never answers, a timeout) |
| E — single vs several domains | each fixture serves one site on 127.0.0.1 with an image host (127.0.0.2) and an "other sites" host (127.0.0.3); **several sites at once** = 2 and 4 checks of different sites in separate processes (§6) | |

The mixed fixture (`mix_site.py`) is deterministic: the same URL always gets the same answer.

## 3. Repeatability

Each 10K configuration was run three times where the brief asks for it; the table gives the median and the range.
Other work that shared the machine during a run is logged (§9); runs that overlapped are marked.

## 4. Results at 10,000 URLs — typical pages (dataset B), rate cap 200

| Run | End to end | Crawl | Crawl pages/s | Post-crawl steps | Import | Process CPU | Parse mean / p50 / p95 | Peak RSS | Avg RSS | Findings | Score |
|---|---|---|---|---|---|---|---|---|---|---|---|
| typ_d | 187.7 s | 120.7 s | 82.9 | 65.7 s | 29.6 s | 172.7 s | 18.2 / 18.4 / 28.1 ms | 752 MB | 420 MB | 156,827 | 43.4 |
| typ_e | 185.8 s | 118.3 s | 84.5 | 66.2 s | 29.5 s | 171.3 s | 17.6 / 18.0 / 27.0 ms | 761 MB | 409 MB | 156,827 | 43.4 |
| 1A r200 ×4 (same code, earlier) | 198–231 s | | 66.9–78.1 | | | | 19.3–22.5 ms (mean) | 749–778 MB | | 156,827 | 43.4 |

**Median of the six runs at this setting: ≈ 77 crawl pages/s; spread ±10%** (1A found the same spread; runs must be interleaved
for comparisons). Every run fetched and audited all 10,000 pages with no errors; fixes (10,197) and score (43.4) are identical.

## 5. Results at 10,000 URLs — mixed pages (datasets A + B + C + D), rate cap 200

| Run | End to end | Crawl | Crawl pages/s | Post-crawl steps | Import | Process CPU | Parse mean / p50 / p95 | Peak RSS | Avg RSS | GC collections (s) | Findings digest |
|---|---|---|---|---|---|---|---|---|---|---|---|
| mix_a | 745.4 s | 631.7 s | 15.83 | 111.2 s | 44.9 s | 366.4 s | 40.1 / 16.4 / 286.9 ms | 1,259 MB | 549 MB | 5,738 / 521 / 37 (12.6 s) | `4a84f3df` |
| mix_b ¹ | 753.0 s | 641.9 s | 15.58 | 108.7 s | 41.4 s | 366.2 s | 41.8 / 16.4 / 304.1 ms | 1,324 MB | 550 MB | 5,709 / 519 / 37 (13.1 s) | `4a84f3df` |
| mix_c ¹ | 762.3 s | 641.3 s | 15.59 | 118.2 s | 48.8 s | 381.7 s | 41.9 / 17.0 / 301.7 ms | 1,285 MB | 556 MB | 5,707 / 518 / 37 (13.6 s) | `4a84f3df` |
| **median (range)** | **753 s (745–762)** | **641 s** | **15.6 (15.6–15.8)** | **111 s** | **44.9 s** | **366 s** | **41.8 / 16.4 / 301.7** | **1,285 MB (1,259–1,324)** | **550 MB** | | identical |

¹ shared the machine with other niced work for part of the run (§9). Their crawl was 1.5% slower than mix_a.

What each mixed check recorded (identical in all three runs):

| Measure | Value |
|---|---|
| Pages fetched / audited / failed / HTTP error | 10,000 / 9,290 / 110 / 500 |
| Status | 2xx 9,390 · 403 100 · 404 300 · 5xx 200 · no answer 10 |
| Redirects followed at the first hop | 300 |
| Pages retried (attempts > 1) / total attempts | 109 / 10,119 (the transient 429s and the timeouts) |
| Error types | broken URL 300, HTTP 403 100, server error 200, timeout 10 |
| Content types | HTML 9,890, PDF 50, JSON 50, none 10 |
| Links extracted / link occurrences | 1,146,182 / 1,165,800 |
| HTML bytes | 140 MB (none truncated) |
| Requests (engine) / timeouts / network errors | 11,210 / 96 / 0 |
| Latency avg / p95 | 192 / 382 ms |
| Findings / fixes / score | 247,142 / 12,221 / 39.0 |

**Why mixed is 5× slower than typical (measured):** parsing. Mean parse time is 2.3× the typical page's, and p95 is 10×
(287–304 ms: the heavy and 2,000-link pages). Parse time totals 396 s of a 632 s crawl. The slow (2.5 s) pages and the
timeouts do not limit throughput, because 64 page tasks run at once.

## 6. Several sites at once (dataset E), 10,000 URLs in total, rate cap 200

Separate processes, each running one check of its own fixture site (what `QC6_WORKER_PROCESSES` in PERF-1C enables;
here started as separate harness processes on current main).

| Setup | Wall time for all 10,000 pages | Speed-up | Crawl pages/s per process | Peak RSS per process |
|---|---|---|---|---|
| 1 process, 10,000 pages (typ_d / typ_e) | 186–188 s | 1.0× | 83–85 | 752–761 MB |
| 2 processes × 5,000 | 104.9 s | 1.78× | 79.5 / 80.5 | 627 / 640 MB |
| 4 processes × 2,500 | 60.3 s | 3.10× | 81.7–83.3 | ≈ 428 MB |

Each process keeps its single-core crawl speed while there is a free core. The four-process speed-up is helped by
smaller checks (post-crawl work per check is partly fixed: the page-weight sample takes ≈ 14 s at every size), so
3.1× overstates what four 10K checks would gain. One check of one site cannot use this: a site's checks never run in
parallel (`runner.CLAIM_SQL`).

## 7. Metrics by area (10K, medians of the runs above)

**Crawl:** typical 86.6 achieved req/s, latency 112 ms avg / 150 ms p95, 0 timeouts; mixed 17.4 req/s, 96 timeouts.
1.075 requests per page (typical; 1A).

**Parsing:** typical 18 ms mean per page; mixed 40–42 ms mean, 287–304 ms p95. The heavy-page p50 on main is 304 ms
(1A §5.4).

**SQLite (one writer thread per check):**

| | Typical | Mixed |
|---|---|---|
| Rows written | 471,923 | 1,187,859 |
| Flush (250 pages) avg / p95 | 2.9 / 3.4 s | 5.0 / 7.5 s |
| `write_q` peak (capacity 2,000) | 1,999 | 1,999 |
| `coverage.db` / run directory | 294 MB / 545 MB | 676 MB / 1,227 MB |

The write queue reaches its bound in every single-process run at this rate, so page tasks wait for the writer.
That is back-pressure working as designed, but it means the writer is on the critical path at the ceiling. With four
processes at once, the queue peaked at 176–212 and flushes took 0.54–0.59 s. **Why the same per-process load flushes 5×
faster beside three other processes was not explained** (suspected: thread scheduling inside one busy interpreter; to be
measured in PERF-1E).

**PostgreSQL (import, `pg_stat_statements`):**

| | Typical | Mixed |
|---|---|---|
| Statements | 200,847 | 300,642 |
| Total statement time | 6.8 s | 9.7 s |
| Findings inserts | 170,160 calls, 4.2 s | 260,342 calls, 6.6 s |
| Database size | 135 MB | 173 MB (findings table 116 MB) |

The import step takes 29.5 s (typical) and 41–49 s (mixed); the statements themselves are ≈ 7–10 s of it.

**Worker CPU by thread group (sampled, typical):** parse 62 s, `to_thread` work 39 s (SQLite writer and post-crawl
steps), event loop 28 s; PostgreSQL 9 s; fixture 4 s.

**Post-crawl steps (seconds, typical → mixed):** report package 18.0 → 44.0; fixes 11.0 → 16.3; page weight 14.2 → 9.5;
link intelligence 7.0 → 11.7; pages and problems 5.6 → 10.9; lifecycle and score 5.9 → 5.9; link facts 4.0 → 13.0.

**Memory:** typical 752–761 MB peak, 409–420 MB average, 641 MB at the end. Mixed 1,259–1,324 MB peak, 549–556 MB average.
GC: typical 1,857 / 169 / 11 collections (generations 0/1/2), 4.4–4.8 s in total; mixed 12.6–13.6 s. The peak comes after
the crawl (1A §8: the CSV/Parquet export and the import), not during it.

## 8. Observations recorded during the runs

1. **A persistent 429 on some URLs pauses the whole host (measured).** The first version of the mixed fixture answered
   429 *every time* for 1% of URLs. The engine's responsible back-off then took repeated 120 s host-wide cool-downs and
   lowered its rate (200 → 170 → 144.5 → …); 500 pages had not finished after more than 10 minutes. This is correct
   politeness, but at 1M scale a few URLs that always answer 429 can stall a whole check. The fixture was changed to a
   transient 429 (once per URL), which the engine handled with a single retry each. Log kept with the benchmark files.
2. **At the 200 req/s cap, 12 of 156,827 findings on the typical site depend on timing (main, pre-existing).** typ_d and
   typ_e have the same counts, fixes and score; 12 `ENV_URL_DEV` rows (host 127.0.0.3) name a different set of pages
   (same count, 6,667). At 12 and 25 req/s the findings digest is identical across runs (1A). Before/after comparisons
   on this dataset must use row diffs, not the digest. The mixed dataset's digest was identical in all three runs.
3. **One malformed `href` makes a whole page's link extraction fail (main, pre-existing).** `href="http://[bad"` raises
   `ValueError: Invalid IPv6 URL` from `urljoin` inside `classify_and_normalize_discovered_url`, so that page's links are
   lost. Found by PERF-1D's random-document tests; reproduced on unmodified main. Not fixed in the PERF work (it is a
   behaviour change, not a performance one); recommended as its own fix.
4. **The mixed workload needs ≈ 1.7× the memory of the typical one** at the same page count (1.29 GB vs 0.76 GB peak).

## 9. Other work on the machine during the runs (UTC, 2026-12-24)

| Time | Work | Runs affected |
|---|---|---|
| 19:05–19:13 | tracemalloc 2.5K check (nice 19), stopped early | start of mix_b |
| 19:11–19:12 | frontend build and unit tests (nice 19), ≈ 10 s each | mix_b |
| 19:13–19:34 | pytest suites for PERF-1C/1D/1E (nice 19) | mix_b end, typ_e, mix_c |

mix_a, typ_d, the two- and four-process runs and the 50K/100K steps ran with nothing else on the machine.

## 10. What was not done

- No run above 100K (see the scalability document).
- No real-internet site (policy: fixtures only).
- No Windows or macOS measurement; this machine is Linux.
- The disk, fsync and PostgreSQL capacity micro-tests listed in 1A were not run (the command was refused by the
  session's safety check); open item.
