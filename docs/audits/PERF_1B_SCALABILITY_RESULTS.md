# PERF-1B — Scalability results: 10K → 50K → 100K

| | |
|---|---|
| Main measured | `bb4a2b7957e005381f2d6018f8931ceec80cd534`, unmodified |
| Dataset | typical pages (`scripts/bench_site.py`, dataset B of [PERF_1B_BASELINE.md](PERF_1B_BASELINE.md)), one site, rate cap 200 req/s, image checks off, fresh database and data directory per run |
| Environment | as in the baseline: 4 vCPU, 15 GiB, PostgreSQL 16 with `fsync=off`, fixture over loopback |
| Ladder | 10K → 50K → 100K, one run each above 10K (each takes 18–37 min); nothing else ran on the machine except two 60-second and one 300-second `py-spy` samples of the 100K run (non-blocking, 50 Hz) |
| Stopped at | 100K. **250K and above were not run:** §7 gives the memory and disk arithmetic. |

Labels: **measured** = taken on the test machine; **estimate** = arithmetic from the measurements, shown.

---

## 1. Ladder results (measured)

| | 10K (typ_d) | 50K | 100K |
|---|---|---|---|
| End to end | 187.7 s | 1,085.0 s | 2,202.4 s (36.7 min) |
| Crawl | 120.7 s | 728.8 s | 1,370.6 s |
| Crawl pages/s | 82.9 | 68.6 | 73.0 |
| End-to-end pages/s | 53.3 | 46.1 | 45.4 |
| Steps before the import (report package, link facts, page weight) | 36.2 s | 152.8 s | 323.4 s |
| Import (pages and problems, link intelligence, fixes, lifecycle and score) | 29.6 s | 196.6 s | 496.9 s |
| Process CPU | 172.7 s | 1,081.5 s | 2,240.0 s |
| Parse mean / p50 / p95 | 18.2 / 18.4 / 28.1 ms | 21.9 / 21.5 / 33.8 ms | 20.5 / 20.1 / 31.7 ms |
| Requests / latency avg / p95 / timeouts | 10,752 / 112 / 150 ms / 0 | 50,752 / 114 / 152 ms / 0 | 100,752 / 118 / 162 ms / 0 |
| Pages fetched / audited / failed | 10,000 / 10,000 / 0 | 50,000 / 50,000 / 0 | 100,000 / 100,000 / 0 |
| Findings / fixes / score | 156,827 / 10,197 / 43.4 | 427,956 / 50,253 / 43.5 | 628,625 / 100,355 / 43.5 |
| PostgreSQL statements / time | 200,847 / 6.8 s | 599,954 / 25.2 s | 957,782 / 41.1 s |
| SQLite rows written / flush avg / `write_q` peak | 471,923 / 2.9 s / 1,999 | 2,351,923 / 3.6 s / 1,999 | 4,701,923 / 3.4 s / 1,999 |
| GC collections gen 0/1/2 (time) | 1,857 / 169 / 11 (4.4 s) | 8,731 / 793 / 25 (33.9 s) | 17,207 / 1,564 / 29 (68.1 s) |

Every page reached a terminal state (fetched and audited) at every step. Findings grow more slowly than pages because
the stored findings per fix are capped (`MAX_PAGES_PER_FIX`, 20,000 rows); fixes grow with pages (≈ 1 per page here).

## 2. Memory by phase (measured, from 1-second RSS samples)

| Phase | 10K | 50K | 100K | Growth per page, 50K → 100K |
|---|---|---|---|---|
| Crawl, highest RSS | 426 MB | 805 MB | 1,277 MB | ≈ 9.4 KB |
| Steps before the import, highest | 628 MB | 1,089 MB | 1,756 MB | ≈ 13 KB |
| **Import, peak** | **700 MB** | **2,718 MB** | **4,866 MB** (4,915 MB `ru_maxrss`) | **≈ 43 KB** |
| After the check | 641 MB | 1,393 MB | 2,154 MB | |
| Average over the check | 420 MB | 882 MB | 1,456 MB | |

**The memory peak is the import into PostgreSQL, not the crawl.** At 100K the import peak is 2.8× the crawl's highest
RSS, and it comes 82 s into the import (the pages-and-problems step). Memory is not released to the operating system
after the import (2.15 GB at the end of the 100K check).

## 3. Time by stage, and how each grows (measured)

| Stage | 10K | 50K | 100K | 100K ÷ 10K (pages × 10) |
|---|---|---|---|---|
| Crawl | 120.7 s | 728.8 s | 1,370.6 s | 11.4× |
| Report package (V5 CSVs) | 18.0 s | 99.1 s | 196.0 s | 10.9× |
| Link facts (Parquet) | 4.0 s | 36.6 s | 102.2 s | **25.6×** |
| Page weight (fixed sample) | 14.2 s | 17.0 s | 25.2 s | 1.8× |
| Pages and problems | 5.6 s | 36.6 s | 73.1 s | 13.0× |
| Link intelligence | 7.0 s | 36.7 s | 78.8 s | 11.2× |
| Fixes | 11.0 s | 44.3 s | 65.5 s | 5.9× (capped findings) |
| **Lifecycle and score** | **5.9 s** | **78.6 s** | **278.8 s** | **47.6×** |

Two stages grow faster than the page count:

- **Lifecycle and score: quadratic, cause confirmed.** A 300-second `py-spy` sample of the 100K run put 79% of the
  samples in one line, `qc6/workers/analysis.py:323` (`not_inspected`): for every open fix it builds
  `rule_pages[rule] | handled`, a new set of every judged page. Measured cost of that expression at 100K: 2.4 ms per
  fix × 100,355 fixes ≈ 244 s of the 279 s. The same pattern is in `_generic_not_inspected`. It runs on the event loop.
  Fixed (same result, linear) in PERF-1F.
- **Link facts: 25.6×, not investigated.** Suspected: DuckDB working on a larger link table (4.3M link rows at 100K).

## 4. Crawl speed and the progress scan (measured)

Crawl speed held at 69–83 pages/s across the ladder; process CPU averaged 101–106% (one core plus threads that release
the GIL) at every size. Two 60-second `py-spy` samples of the 100K crawl:

| | At 9,191 pages | At 78,941 pages |
|---|---|---|
| Parse threads | 2,223 samples | 2,108 |
| Event-loop thread | 691 | 783 |
| …of which the progress scan (`crawl_figures`) | 111 (16% of the loop) | 196 (25% of the loop) |
| SQLite writer thread | 414 | 449 |

The progress read scans the crawl tables every 2 s on the event loop. Its cost grew from ≈ 0.07 s to ≈ 0.13 s per scan
between 9K and 79K pages, and fetching waits while it runs. **Estimate** at 1M pages, if growth stays linear in the
pages beyond 79K: ≈ 0.9 s per 2-second tick, nearly half of the event loop. PERF-1C moves the read to a thread with
its own connection.

## 5. Several sites at once (measured; from the baseline)

| Setup | Wall for 10,000 pages | Speed-up |
|---|---|---|
| 1 process × 10,000 | 186–188 s | 1.0× |
| 2 processes × 5,000 | 104.9 s | 1.78× |
| 4 processes × 2,500 | 60.3 s | 3.10× |

Saturation: one process per core. The fifth process would share a core (4 vCPU here; PostgreSQL and the fixture also
need CPU).

## 6. Saturation points

| Resource | Where it saturates (measured) |
|---|---|
| CPU, one check | ≈ 1 core: 67–85 pages/s typical, 15.6 pages/s mixed, at any rate cap ≥ 100 req/s (1A rate sweep) |
| SQLite writer | `write_q` at its 2,000 bound in every single-process run at ≥ 50 req/s; flushes 2.9–3.6 s per 250 pages |
| Event loop | progress scan 16% → 25% of the loop between 9K and 79K pages |
| Memory | import peak ≈ 43 KB per page (2.7 GB at 50K, 4.9 GB at 100K) |
| Post-crawl | lifecycle step quadratic (279 s at 100K) |
| Disk | run directory ≈ 55 KB per page (5.5 GB at 100K, of which `coverage.db` 3.0 GB); PostgreSQL ≈ 7.5 KB per page (750 MB) |
| API | `crawl-graph` p50 5.3–5.9 s and 1.7 GB server RSS on the 100K check (PERF-1G measurement) |

## 7. Why the ladder stopped at 100K

The next step, 250K, was judged unsafe on this machine (**estimate**, from the measured per-page growth):

- **Memory:** import peak ≈ 4.9 GB + 150,000 × 43 KB ≈ 11.3 GB. With PostgreSQL (`shared_buffers` 160 MB plus
  per-connection memory) and the OS, that leaves under 3 GB of 15 GiB. One allocation spike, or the mixed dataset
  (1.7× the memory of typical pages at 10K), would exhaust RAM.
- **Disk:** run directory ≈ 13.8 GB + PostgreSQL ≈ 1.9 GB ≈ 15.7 GB, against 13–16 GB free during the ladder.

Both limits are hit before 250K. The brief's rule ("Do not exceed 10K until the 10K result and capacity safety review
are approved") was taken as satisfied up to 100K by the owner's approval of all PERF prompts on 2026-12-24.

## 8. What was not done

- One run per step above 10K (each takes 18–37 minutes); the ±10% spread measured at 10K applies.
- The mixed dataset was run at 10K only.
- Link-facts growth (25.6×) not investigated.
