# PERF-1B — Capacity projection

| | |
|---|---|
| Based on | the measurements in [PERF_1B_BASELINE.md](PERF_1B_BASELINE.md) and [PERF_1B_SCALABILITY_RESULTS.md](PERF_1B_SCALABILITY_RESULTS.md) (main `bb4a2b7`, 10K / 50K / 100K) and the 1A rate sweep |
| Status | **Everything above 100K in this document is an estimate.** No check above 100,000 URLs was run. These figures are not million-URL test results. |

---

## 1. Measured throughput

| Workload (one check, one process) | Crawl pages/s | Pages per minute | Pages per hour | End to end, pages/s |
|---|---|---|---|---|
| Typical pages, 10K, cap 200 (median of 6 runs, ±10%) | ≈ 77 | ≈ 4,600 | ≈ 277,000 | 53 |
| Typical pages, 100K, cap 200 | 73.0 | 4,380 | 263,000 | 45.4 |
| Mixed pages (small, typical, heavy, failures), 10K, cap 200 | 15.6 | 936 | 56,000 | 13.3 |
| Typical pages at the product default 12 req/s (1A) | 11.5 | 689 | 41,000 | 10.6 |
| Four checks of four sites at once, 2.5K each (aggregate) | ≈ 330 | ≈ 19,900 | ≈ 1.2 M | 166 |

## 2. What limits each number (measured)

| Limit | Evidence |
|---|---|
| One core per check | Process CPU 100–106% at every rate cap ≥ 100 req/s; four processes on four cores each keep their single-process speed |
| Parsing | Parse threads take ≈ 2/3 of the samples in the crawl (`py-spy`); mixed pages spend 396 s of a 632 s crawl parsing |
| SQLite writer | write queue full (2,000) in every single-process run at the ceiling |
| Event loop | the 2-second progress scan grows with the check (16% → 25% of the loop, 9K → 79K pages) |
| Post-crawl | lifecycle step quadratic (5.9 → 78.6 → 278.8 s); the rest ≈ 5.4 ms per page at 100K |
| Memory | import peak ≈ 43 KB per page |
| Responsible rate | the product default (12 req/s) makes any large single-host check rate-bound: 1M pages need ≈ 1.075M requests |

## 3. Projection for today's main (estimates)

Arithmetic from the 100K run, typical pages, one site, rate cap 200 (no rate limit in practice), image checks off.
"Linear" means the per-page cost measured at 100K.

| Pages | Crawl (73 pages/s) | Post-crawl without lifecycle (5.4 ms/page) | Lifecycle (quadratic: 279 s × (N/100K)²) | Total | Import peak RSS (4.9 GB + 43 KB/page) | Disk (55 KB + 7.5 KB per page) |
|---|---|---|---|---|---|---|
| 100K (measured) | 22.8 min | 9.0 min | 4.6 min | 36.7 min | 4.9 GB | 6.3 GB |
| 250K | 57 min | 23 min | 29 min | ≈ 1.8 h | ≈ 11.3 GB | ≈ 16 GB |
| 500K | 1.9 h | 45 min | 1.9 h | ≈ 4.6 h | ≈ 22 GB | ≈ 31 GB |
| 1M | 3.8 h | 1.5 h | 7.7 h | **≈ 13 h** | **≈ 44 GB** | **≈ 63 GB** |

Not included: Excel / PDF generation (full audit workbook 27 s cold at 10K, 1A §9.2), image checks, internet
latency, the mixed workload (1M mixed pages at 15.6 pages/s ≈ 17.8 h of crawl alone), and responsible rate limits
(at 12 req/s, 1M pages ≈ 24.9 h of crawl alone).

**On this machine (15 GiB) today's main cannot finish a 1M check:** the import would need ≈ 44 GB.

## 4. What a 1M check in 4 hours requires

1M ÷ 14,400 s = **69.4 pages/s end to end, sustained, reports included.**

| Requirement | Today | Gap |
|---|---|---|
| Crawl ≥ ≈ 100 pages/s (to leave ≈ 1 h for post-crawl and reports) | 73 typical, 15.6 mixed, on one core | parsing on several cores (PERF-1D design: a process pool needs the whole page pass in the child; deferred), and the host rate |
| Agreed host rate ≥ ≈ 110 req/s (1.075 requests per page) | default 12, Large-site preset 18 | owner decision with the target site; not an engineering change |
| Post-crawl + import ≤ ≈ 1 h at 1M | ≈ 9.2 h estimated (lifecycle 7.7 h) | lifecycle fix (PERF-1F, measured in its PR); link-facts growth; report package |
| Import memory bounded | ≈ 44 GB estimated | stream the import instead of holding every page (follow-up to PERF-1E) |
| Disk ≈ 63 GB free | 13–23 GB on this machine | larger disk, or a smaller crawl database |

## 5. Optimal worker count

- **One site:** one worker. A site's checks never run in parallel (`runner.CLAIM_SQL`); extra workers do not speed up
  one check.
- **Several sites:** `min(CPU cores, floor((RAM − 3 GB) ÷ peak RSS per check))`. Measured: 4 processes on 4 cores gave
  3.1× at 2.5K pages each. Peak per check (typical pages): 0.75 GB at 10K, 2.7 GB at 50K, 4.9 GB at 100K. On this
  machine (4 cores, 15 GiB): 4 workers for 10K checks, 4 for 50K checks only if they do not import at the same moment
  (4 × 2.7 GB), 2 for 100K checks.
- PERF-1C adds `QC6_WORKER_PROCESSES` (default 1, refuses more than the CPU count without an explicit override).

## 6. Recommendations (ordered by measured effect)

1. **Lifecycle step: remove the per-fix union** (PERF-1F). Measured 244 of 279 s at 100K; quadratic.
2. **Progress scan off the event loop** (PERF-1C). Grows with every page; ≈ 0.13 s per 2-second tick at 79K.
3. **Parsing:** one tokenization for three passes (PERF-1D; measured end to end: heavy pages −13% parse p50, typical
   pages no measurable change), then a
   process-pool design for real multi-core parsing.
4. **Import memory:** stream pages and findings into PostgreSQL in batches instead of building the whole check in
   memory; the import peak is 2.8× the crawl's RSS at 100K.
5. **Several sites:** run one worker per core when several sites are queued (PERF-1C).
6. **API:** bound per-request work to what is shown (PERF-1G, `crawl-graph`: 5.9 s → 0.27 s at 100K).
7. **Owner decisions** (1A §12): target workload (typical or mixed), hardware, agreed host rate, stored-findings cap,
   Excel row limit.
