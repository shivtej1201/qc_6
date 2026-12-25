# PERF-1A — Architecture and capacity audit (read-only)

| | |
|---|---|
| Main audited | `bb4a2b7957e005381f2d6018f8931ceec80cd534` ("Merge pull request #114"), verified with `git fetch` on 2026-12-24 |
| Scope | Prompt 1 of the Million-URL programme. Read-only: no application code, dependency, schema or worker configuration changed. Nothing merged or deployed; no branch or worktree deleted or reset. |
| Measurements | Light-page fixture `scripts/bench_site.py`, at most **10,000 URLs**: 11 full 10K checks and 3 smaller ones (1K, 2.5K, 5K), one 1K heavy-page check, report, API and frontend timings. Nothing above 10K was run. |
| Companion | [PERF_1A_WORKER_ARCHITECTURE.md](PERF_1A_WORKER_ARCHITECTURE.md): diagram and worker lifecycle |
| Next stage | PERF-1B (baseline and scalability documents) waits for owner review of this audit |

Numbers are labelled:
- **measured:** taken on the test machine in this audit;
- **estimate:** extrapolated, with the arithmetic given.

A bottleneck is called **confirmed** only when a measurement shows it. Bottlenecks supported only by reading the code
are listed separately, as **suspected** (§10).

---

## 1. Summary for the owner

1. **One check runs in one process, so it gets one CPU core.** Fetching, parsing, the V6 page passes and SQLite
   writing all share one Python interpreter (one GIL).
   - **Measured:** throughput rises with the rate cap only until process CPU reaches 100%. Light pages top out at
     **≈ 67–82 pages/s** on this machine: 4 vCPU at 2.1 GHz.
   - Doubling crawl concurrency (20 → 40) gains nothing beyond run-to-run noise.
   - Three of the four cores sit idle during a crawl.
2. **The agreed per-host rate limits single-host 1M checks before the code does.** 1M pages need ≈ 1.075M requests
   (**measured** 1.075 requests per page).
   - The default rate of 12 req/s means **≈ 24.9 h of crawl alone**; the Large-site preset's 18 req/s means ≈ 16.6 h
     (**estimate**).
   - Four hours needs ≈ 75 req/s sustained on one host, or many hosts. That is an owner decision about the target
     site, not an engineering change.
3. **Memory grows with every page.** **Measured** peak RSS:
   - light pages: 319 MB at 1K, 423 MB at 2.5K, 592 MB at 5K, 749–778 MB at 10K;
   - heavy pages: 847 MB at 1K.
   - The largest retained structure found is the V6 per-page record kept for the whole check: **measured** 11.4 KB per
     light page, so ≈ 11 GB at 1M.
   - Peak growth of ≈ 40–60 KB per page means **≈ 40–60 GB at 1M (estimate)**. The test machine has 15 GiB.
4. **Post-crawl work starts only after the crawl ends: ≈ 7 ms per page, serial.** **Measured:** 68–80 s per 10K
   pages. **Estimate:** ≈ 2 h at 1M if linear.
5. **The parser-cache prototype `f282f61` is already on main.** It was merged in PR #100. It has not been
   cherry-picked again; its effect was re-measured on current main (§5.4):
   - **measured** heavy-page parse p50: 611–661 ms before P1 → 370–422 ms in the prototype → **304 ms on current main**;
   - **measured** light pages at the default 12 req/s: parse 18.3 → 10.2 ms per page, process CPU −30%;
   - light-page findings digest identical to the pre-P1 baseline.
6. **End to end on this machine, today's code would need ≈ 5.5–6 h for 1M light pages, even with no rate limit**
   (**estimate**: 1M ÷ 73 pages/s ≈ 3.8 h, plus ≈ 2 h post-crawl). That also requires the memory problem fixed
   first; as written, the run would exhaust RAM well before 1M.
7. **Owner decisions are needed before 1M acceptance can be defined.** §12 lists them: workload type, hardware,
   processing mode, agreed host rate, stored-findings cap, Excel row limit.

**Maximum safe concurrency in the current implementation:**
- Keep the presets: source concurrency 20 (64 page tasks), rate as agreed per host.
- On one host, concurrency above that gains nothing, because CPU saturates first: process CPU reached 78% at
  50 req/s and 100% at 100 req/s.
- The bounded queues keep memory flat when the writer falls behind.
- **No worker-count or concurrency increase is recommended until parsing can use more than one core (§11, step 3).**

---

## 2. Repository verification

| Item | Verified state |
|---|---|
| `origin/main` HEAD | `bb4a2b7` (PR #114) |
| Main checkout (`/home/user/qc_6`) | Branch `feature/qc6-seo1c2-mobile-hreflang`; `git status` shows **no uncommitted changes** |
| Worktrees | 53 additional worktrees, all kept. Benchmarks ran in a detached worktree at `bb4a2b7`, unmodified (`git diff` empty). |
| Open work held back | PR #115 (P7.1) open, not merged. Branch `ci/p7-2-cross-platform` pushed at `b96e291`, no PR: **paused** under the PERF instruction "do not start Phase 7.2 … in parallel". |
| CI (`.github/workflows/ci.yml` on main) | `test`: ubuntu, Python 3.12, 40 min; Lighthouse 12.2.1, web build, Vitest, `pytest -q`. `wheels`: 15 min. `macos`: Python 3.12, 40 min. **No Windows job, no Python 3.11 job** on main (both are on the paused P7.2 branch). No performance benchmark in CI. |

| Performance branch | Ahead / behind main | State |
|---|---|---|
| `perf/p1-component-cache` (`f282f61`) | 0 / 69 | Merged, PR #100 (`990de37`) |
| `perf/p2-p3-run-api` | 0 / 66 | Merged, PR #101 |
| `report/p3-3-writer-perf` | 0 / 34 | Merged, PR #113 |
| `feature/qc6-r1-report-input-cache`, `feature/qc6-r2-workbook-export-cache` | 0 / 180, 0 / 181 | Merged, PRs #68, #69, #74 |
| `claude/speed-full-rate`, `claude/post-crawl-optimise`, `claude/speed-accuracy`, `claude/ticket-speed` | 0 / 260–345 | Merged, PRs #56, #35, #24, #26 |
| `claude/speed` | **56 / 373** (45 patches not in main) | Unmerged and **outdated**: last commit 2026-11-22, before the V6 engine changes. Not a candidate for reuse. |

---

## 3. Current architecture (overview)

- **One FastAPI process** (`qc6.api.app`) serves the React app and the API.
- **Worker processes:** one by default (`python -m qc6.workers.runner`), supervised by the launcher.
- **PostgreSQL** holds:
  - sites, runs, the worker registry, pages, fixes, findings, counts and reports;
  - asyncpg pools of at most 10 connections per process.
- **SQLite per check** (`data/runs/<id>/`):
  - `coverage.db` (WAL): the V5 crawl working file;
  - `page_analysis.db` (WAL, `synchronous=FULL`): each page's V6 analysis, for crash resume;
  - Parquet facts and the CSV package.

Full worker lifecycle and diagram: [PERF_1A_WORKER_ARCHITECTURE.md](PERF_1A_WORKER_ARCHITECTURE.md).

---

## 4. Network and HTTP

| Topic | Implementation at `bb4a2b7` | Source |
|---|---|---|
| Client | One `httpx.AsyncClient` per check, `follow_redirects=False`, with a custom `PerHostPoolTransport` | engine `:3885`; `engine/qcv5/crawler/http_pool.py` |
| Connection pooling and keep-alive | Per-host pools, sharded so one host's keep-alive connections are spread over several httpx pools. `max_connections = max(256, 2 × workers)`; keep-alive expiry 30 s; other hosts get 8 keep-alive connections. Connections are reused. | `http_pool.py:23–60` |
| DNS | System resolver through httpcore. Each new connection resolves, and the transport is pinned (`pin(..., allow_local)`) so the SSRF guard checks the resolved address. No separate DNS cache; reuse through keep-alive avoids most lookups. | `http_pool.py:54` |
| Timeouts | connect 5 s, read 15 s, write 10 s, pool 10 s | `engine/qcv5/core/config.py:22–25` |
| Retries | `NET_RETRIES = 2` for transport failures. Bounded retries with backoff for 429/502/503/504. A numeric `Retry-After` is honoured up to 30 s. Other 4xx, robots and SSRF refusals are never retried. Transient failures get one calm end-of-crawl recheck (8 at a time). | engine `:86–93`, `:1598`, `:1795`, `:617` |
| Redirects | Followed manually, up to 10 hops, with loop detection. Each hop is checked against robots and SSRF rules. | engine `:1587`, `:1711–1754` |
| Per-host limit and rate | `HostRateBudget`: strict 1/rps spacing with no bursts; after 5 WAF answers in a row, −15% rate and a 60 s pause, then gradual recovery. `AdaptiveLimit`: in-flight slots = rate × answer time. Circuit breaker: 8 transport failures in a row open the circuit for 60 s. | engine `:565–700` |
| Global concurrency | Per check: 64+ page tasks, 64+ link-target tasks, 48+ image tasks; parse threads 2. Nothing global across checks: each worker process is independent. | engine `:867–907` |
| Streaming and body limit | Bodies capped at 1 MB (`MAX_PAYLOAD_SIZE_BYTES`). With `need_body=False`, link-target checks skip the body except for 403/429 diagnostics. Page weight streams raw bytes up to its cap. | `config.py:75`; engine `:1600`; `qc6/page_weight.py` |
| Compression | `Accept-Encoding: gzip, deflate` (crawler); page weight also asks for `br, zstd` to measure real transfer sizes | engine `:3891`; `page_weight.py:108` |

**Does connection set-up or waiting cost avoidable time?** **Measured** on loopback:
- latency p95 139–151 ms, which is the fixture's own pacing;
- 0 errors and 0 timeouts in every run;
- the event loop's select plus socket writes take ≈ 6% of samples, and httpx ≈ 4.5%.

Network waiting is covered by concurrency: the achieved rate equals the cap up to the CPU knee. Nothing showed
connection churn as a cost. On the internet the picture depends on remote latency; PERF-1B should measure it with a
slow-response dataset.

---

## 5. HTML processing

### 5.1 Pipeline per page

There is no DOM tree. Parsing is event-based (`html.parser.HTMLParser`, pure Python), and nothing keeps the HTML
after the page is processed. Each page is processed in these passes:

| Pass | What it extracts | Where |
|---|---|---|
| 1. V5 `Parser` | links with component and location labels (`_identify_component`, `_component_word_match`), images, meta, canonical, robots | `engine/qcv5/crawler/html_parser.py`; `extract_on_page_urls` (engine `:245`) |
| URL handling | `classify_and_normalize_discovered_url` → `URLNormalizer.normalize` → `UrlRules.classify`, once per found URL occurrence | engine `:168–223`; `url_normalizer.py` |
| 2. Layout skeleton | second `HTMLParser` pass → SimHash of tag paths | `qc6/domain/templates.py:39–77` |
| 3. Text | main-text words, text SimHash | `qc6/linkgraph.py:41–57` |
| 4. Checks on raw HTML | `schema_check.check` (JSON-LD, microdata, EMI; regex), `seo_checks.scan` (regex; readability via `flesch`/`_syllables`), `page_checks.scan`, `site_checks.page_signals`, `semantic.page_terms`, `product.extract` | `qc6/*.py` |
| 5. SEO elements | third `HTMLParser` pass (`seo_extract.extract`): title, description, headings, hreflang and others | `qc6/seo_extract.py:246–300` |
| 6. Custom extraction (optional) | lxml | `qc6/extraction.py` |
| 7. Persist | `PageAnalysisStore.put`: `json.dumps`, then one commit with fsync per page | `qc6/workers/coverage.py:67–72` |

### 5.2 Most expensive operations (measured)

Source: py-spy at 40 Hz over one full 10K check at rate cap 200; 8,211 samples. Shares are of the whole run,
post-crawl included.

| Operation | Share of samples |
|---|---|
| V6 passes around the V5 parse (passes 2–5, 7) | **≈ 29%**: layout SimHash 4.8%, `PageAnalysisStore.put` 4.9% (JSON + commit), `seo_checks.scan` ≈ 5% (`flesch` 1.4%), `seo_extract.extract` 3.5%, `schema_check.check` 1.8%, text SimHash and main text 1.6%, `product.extract` 0.4% |
| V5 parse and link extraction | **13.9%**: `extract_on_page_urls` 8.9%, stdlib tokenizer (`goahead`, `parse_starttag`) ≈ 2.5%, `_component_word_match` ≈ 1.6%, URL normalisation ≈ 2% |
| SQLite writer (`_flush_pipeline_sync`) | 10.3% |
| Event loop and network | ≈ 11% |
| Post-crawl (CSV package 9.2%, Parquet 2.5%, import 3.7%, other import steps) | ≈ 25% |

**Measured** parse wall time per page (V5 + V6) on light pages:
- 10.3 ms mean, p95 16.3 ms at 25 req/s, where the parse threads are not contended;
- 17–24 ms at ≥ 50 req/s: the same work, waiting for the interpreter lock.

### 5.3 Repeated work

- **Three full tokenizations per page:** V5, skeleton, SEO elements. Several regex passes run over the same HTML.
  This is the main repeated work. **Confirmed** by the profile.
- **URL normalisation runs once per link occurrence.** **Measured** ≈ 2% of samples on the fixture (30 links per
  page). It will weigh more on heavy pages with thousands of links (suspected; PERF-1D should measure).
- **Component identification is already memoised per element** by `f282f61`. The cache lives on the per-page
  `Parser` instance, keyed by attribute-dict identity, with a liveness check. Nothing is shared across pages.

### 5.4 Parser-cache prototype `f282f61`, re-checked on current main

| Question | Finding |
|---|---|
| On main? | Yes. Merged by PR #100 (`990de37`); no unmerged remainder (0 ahead). |
| Changes output? | No. Light 10K findings digest `e0926b88c7e5d9fa` on current main at 12 req/s (1 run) and 25 req/s (3 runs) equals the pre-P1 baseline of 22 Dec; fixes and score are identical. |
| Effect, light fixture (10K, product default 12 req/s) | **Measured:** parse 18.3 ms per page (pre-P1, 22 Dec) → 10.2 ms (current main); process CPU 299.7 s → 208.5 s. Wall time unchanged at ≈ 945 s, because the rate decides it. |
| Cache key and shared state | Per `Parser` instance (one per page), keyed by `id(attrs)` with an identity check (`e[0] is attrs`). No module-level or cross-page state. |
| Memory | Bounded by one page's element count; released with the parser. |
| Effect, heavy fixture (1K pages, 150 KB DOM) | **Measured** parse p50: pre-P1 611 / 632 / 661 ms (22 Dec, 3 runs) → prototype 370 / 422 ms (22 Dec, 2 runs) → **current main 304 ms** (p95 401 ms; 1 run today, beside a rate-limited 10K run). Within the 25% target of PERF-1D. A new PERF-1D baseline should be taken from current main, not from the historical 611 ms. |

---

## 6. Capacity measured on the test machine

Test machine:
- 4 vCPU Intel Xeon @ 2.10 GHz, 15 GiB RAM, virtio disk (≈ 26 GB free);
- Linux 6.18; Python 3.13.18 (SQLite 3.53.1);
- PostgreSQL 16.15 on localhost (`fsync=off`, so write timings are optimistic; `shared_buffers` 160 MB;
  `max_connections` 100);
- the fixture on the same machine, over loopback.

The results are therefore the **software ceiling**. Internet latency is not included.

**Rate sweep, 10,000 light pages (≈ 9 KB, 30 links), images off**

| Rate cap | Runs | Achieved req/s | Crawl pages/s | Process CPU (crawl median) | Parse ms (mean) | `write_q` peak | End to end |
|---|---|---|---|---|---|---|---|
| 12 (product default) | 1 | 12.0 | 11.48 | 18% | 10.2 | — | 945 s |
| 25 | 3 | 24.98 | 23.89 (all 3) | 33% | 10.3 | 7 | 483–488 s |
| 50 | 1 | 49.9 | 47.7 | 78% | 17.1 | 100 | 292 s |
| 100 | 1 | 66.6 | 63.8 | 100% | 23.7 | 1,999 | 230 s |
| 200 | 4 | 69.9–81.7 | **66.9–78.1 (median 73.0)** | 100% | 19.3–22.5 | 1,999 | 198–231 s |
| 200, source concurrency 40 | 1 | 85.2 | 81.5 | 100% | 18.5 | 1,999 | 192 s |

How to read this:
- The CPU knee is between 50 and 100 req/s.
- Run-to-run spread at the ceiling is ≈ ±10%, so future comparisons must interleave runs and use medians.
- Every run fetched and audited all 10,000 pages with 0 errors.
- Fixes (10,197), `pages_affected` and the score (43.4) are identical in all 11 runs at 10K.
- At the product default (12 req/s), current main takes 945 s end to end, the same as the pre-P1 baseline of 22 Dec (947 s): the run is rate-bound. Parse time is 10.2 ms against 18.3 ms, and process CPU 208.5 s against 299.7 s (−30%), with an identical findings digest.
- The 12 req/s run overlapped the report benchmark and the heavy-page run for part of its time; its crawl was rate-bound, so only its post-crawl timing may be slightly high.

**Size sweep (rate cap 200):** crawl RSS, peak RSS and on-disk size.

| Pages | Crawl RSS | Peak RSS | `coverage.db` | Run dir | PostgreSQL DB | Findings rows |
|---|---|---|---|---|---|---|
| 1,000 | 204 MB | 319 MB | 31 MB | 57 MB | 27 MB | 16,196 |
| 2,500 | 279 MB | 423 MB | 78 MB | 143 MB | 50 MB | 40,192 |
| 5,000 | 377 MB | 592 MB | 155 MB | 286 MB | 82 MB | 80,181 |
| 10,000 | 425–427 MB | 749–778 MB | 309 MB | 572 MB | 142 MB | 156,827 |

**CPU per page (measured):** 18–21 ms of process CPU for the whole check per light page, at every rate. Of that,
≈ 13 ms is crawl and parse.

---

## 7. Database architecture

### 7.1 SQLite

- **One writer per check.** `_writer_loop` batches by size or time and runs `executemany` through `to_thread`.
  - WAL mode, `synchronous=NORMAL`, `busy_timeout` 15 s, a 128 MB page cache, temp store in memory.
  - With a single writer, lock contention between writers cannot happen. Readers (progress, close) use read-only
    URIs.
- **Measured** flush time:
  - average 58 ms (p95 81 ms) at 25 req/s, 471,923 rows in total;
  - 316 ms at 50 req/s;
  - **2.9–3.6 s at ≥ 100 req/s, with `write_q` full.**
  - The writer is late because its Python row-building competes for the one interpreter. No lock waits were
    observed; the writer is the only one.
- `page_analysis.db` takes one fsync'd commit per page, by design, for crash resume. **Measured** 4.9% of CPU samples.
  Its fsync latency could not be measured on this virtio disk; on HDD or network storage it could cap throughput
  (suspected, §10).
- **Growth:** `coverage.db` ≈ 31 KB per page; run directory ≈ 57 KB per page (**measured**, linear from 1K to 10K).
  **Estimate:** ≈ 31 GB and ≈ 57 GB per 1M check.
- **Disk writes:** 2.2–4.4 GB per 10K check, sampled from `/proc/<pid>/io`. **Estimate:** ≈ 220–440 GB written per
  1M check.

### 7.2 PostgreSQL

- **Pool:** `asyncpg.create_pool(min_size=1, max_size=10)` per process (`qc6/db/pool.py:22`). One worker plus one web
  process use at most 20 of the server's 100 connections.
- **During the crawl:** ≈ 0–0.5% PostgreSQL CPU (**measured**). Its work is the progress update every 2 s, the
  heartbeat and the status poll every 1 s.
- **After the crawl** (**measured**, `pg_stat_statements`, one 10K check):
  - 205,477 statements, 7.2 s of execution in total;
  - **170,160 of them are `INSERT INTO findings`**, from `executemany` in `apply()` (`qc6/workers/analysis.py:263`):
    4.45 s;
  - the rest are page and count upserts.
  - There is no N+1 pattern in the crawl path. The per-row findings insert is the batch opportunity (`COPY`).
- **Transaction size:** all fixes and findings of a check go in through one transaction (`apply`). At 1M that is up
  to ≈ 15.7M finding rows uncapped (**estimate**), or the capped subset (§10, S4). It has not been measured at that
  size.
- **Growth:** ≈ 14 KB per page (findings 77 MB, pages 44 MB at 10K). **Estimate:** ≈ 14 GB per 1M check, for as long
  as retention keeps it.
- **Indexes** were not changed or measured for write cost. The findings insert time above already includes index
  maintenance.

---

## 8. Memory lifecycle

| Phase | What is held | Measured |
|---|---|---|
| Seeds | the seed list (also stored in `runs.options._urls`) | 113–146 MB process RSS before the crawl |
| Crawl, per page in flight | response body (≤ 1 MB), parse results, write batch; bounded by the queues (`parse_q` 8, `write_q` 2,000) | crawl RSS flat at 425–427 MB at ≥ 100 req/s for 10K |
| Crawl, retained per page for the whole check | `FingerprintEngine` dictionaries: `page_checks` (images, pagination, SEO elements), `schema`, `fingerprints`, `text_fps`, `products`, `sec_headers`. Engine maps and sets: `_dest_state`, `_seen_http_dests`, `_spider_keys`, `_source_seeded`, `_img_state`. | V6 records **11.4 KB per page** as Python objects: `page_checks` 9.8 KB, `schema` 1.2 KB, the rest < 0.2 KB. Measured by rebuilding them from the 10K check's `page_analysis.db` under tracemalloc. JSON on disk: 2.3 KB per page. |
| Post-crawl | the above, plus `page_scans` (text, signals, terms, elements), all `Item`s (156,827 at 10K), the link edge list from `linkgraph.load_edges` (`fetchall`), DuckDB results | peak 749–778 MB at 10K (crawl end ≈ 425 MB) |
| Reports | per build: see §9.2 | +26 to +138 MB above the idle server |
| Heavy pages | the same structures, larger | 847 MB peak for 1K heavy pages |

- **Linear?** Yes, after a ≈ 200–270 MB base. Peak grows by +36–68 KB per light page between sizes; crawl RSS by
  ≈ 10–25 KB per page.
- **Estimate:** 40–60 GB peak at 1M; ≈ 11 GB for the V6 records alone.

**Bounded-memory design (proposal for PERF-1E; no code written):**
1. During the crawl, stop keeping the V6 per-page records in dictionaries once `page_analysis.db` holds them. The
   resume path already reads them from there.
2. Post-crawl steps that work one page at a time read `page_analysis.db` / Parquet in chunks of, for example, 5,000
   pages: per-page items, schema and page checks, SEO elements.
3. Cross-page steps keep compact arrays only:
   - integer page ids;
   - numpy arrays for edges (≈ 30M int32 pairs ≈ 240 MB at 1M on the fixture's link density);
   - 64-bit SimHashes (8 MB at 1M).
4. Findings go to PostgreSQL in streamed `COPY` batches inside the existing transaction, instead of building every
   `Item` first.
5. Guard: the benchmark harness asserts the peak-RSS slope between 5K and 10K stays near zero.

Correctness rule: nothing is released before its last consumer has read it. Near-duplicates, templates and link
intelligence keep their full-input semantics; only the representation changes.

---

## 9. Post-crawl and report workflow

### 9.1 Post-crawl steps (measured, 10K, median of 4 runs at rate cap 200)

| Step (in order) | Time | Notes |
|---|---|---|
| End-of-crawl recheck, CSV package, Parquet facts, checkpoint | ≈ 40 s (crawl end → import start) | CSV package 9.2% and Parquet 2.5% of all profile samples, row by row in Python |
| `pages_and_problems` | 6.1–6.8 s | includes `host_audit.findings`, robots, per-page checks |
| `link_facts` | 4.5–5.7 s | |
| `link_intelligence` | 6.9–7.4 s | DuckDB over `links.parquet`, then a Python edge list (`load_edges` `fetchall`), PageRank and click depth (numpy); near-duplicates by banding (not quadratic) |
| `page_weight` | 14.2–14.4 s | **fixed size:** ≤ 3,000 asset requests, 4 per host (13.9 s at 1K too) |
| `fixes` | 10.4–11.1 s | `apply()`: one transaction; findings by `executemany` |
| `lifecycle_and_score` | 4.7 s | fix verification, then the score |
| `report_package` | 20.6–22.1 s | |
| **Total, crawl end → completed** | **68–80 s** (≈ 7 ms/page) | sequential |

Dependencies:
- Cross-page rules need the complete page and link set: canonical chains, near-duplicates, depth, reachability,
  link-to-noindex.
- The score needs the fixes.
- Some parts could overlap the crawl or run beside each other (§11): the CSV package, the Parquet export, the page
  weight sample and the per-page items.

### 9.2 Reports (measured on the finished 10K check)

- **Cold:** a fresh server process, with the SEO summary cache files deleted.
- **Warm:** the same request again in the same process.
- Each figure is the median of 3, with the range.
- CPU is the server process's own and excludes the PDF renderer subprocess.

| Report | Cold wall (range) | Cold CPU | Peak above idle | Warm wall | Size |
|---|---|---|---|---|---|
| Full audit workbook | **27.3 s** (26.6–28.4) | 25.8 s | +93 MB | 2.73 s | 9.8 MB |
| One-sheet report | 13.3 s (12.8–13.8) | 12.0 s | +29 MB | 2.11 s | 6.2 MB |
| Management workbook | 11.5 s (10.9–12.7) | 11.1 s | +121 MB | 1.81 s | 1.3 MB |
| SEO workbook | 5.3 s (5.1–5.6) | 4.7 s | +137 MB | 0.05 s | 0.86 MB |
| SEO PDF, technical | 4.7 s (4.7–5.1) | 3.2 s | +137 MB | 1.30 s | 247 KB |
| Non-domain workbook | 4.6 s (4.6–5.2) | 4.6 s | +26 MB | 0.03 s | 2.0 MB |
| SEO PDF, executive | 4.3 s (4.2–7.5) | 3.2 s | +138 MB | 0.83 s | 115 KB |
| SEO summary (JSON, feeds the SEO reports) | 3.4 s (3.3–3.6) | 3.1 s | +137 MB | 0.05 s | 37 KB |
| Report package (`build_files`, fresh process) | 11.3 s (10.7–11.8) | 10.6–11.4 s | 88 MB peak | — | 7 files, 5.1 MB |

Notes:
- The warm figures of 1.8–2.7 s for the workbooks are the input-fingerprint check of the R1/R2 caches, not a
  rebuild. Cold figures are the honest build cost.
- At 1M the cost is ≈ 100× if linear (**estimate**): ≈ 45 min for the full audit workbook alone. But Excel's limit
  of 1,048,576 rows per sheet truncates link-level sheets well before 1M pages (≈ 30 link rows per page). Complete
  data at that size exists only in CSV/Parquet (§12).

### 9.3 API and frontend (measured on the same check)

- **Slowest endpoints** (p50 / p95 of 30 requests after 5 warm-ups):

  | Endpoint | p50 | p95 | Response |
  |---|---|---|---|
  | `crawl-graph` | 639 ms | 728 ms | 33 KB |
  | `structure` | 302 ms | 355 ms | |
  | `internal-tickets` | 253 ms | 301 ms | |
  | `inventory?limit=100` | 244 ms | 272 ms | 69 KB |
  | `segments` | 194 ms | 261 ms | |
  | `insights` | 127 ms | 177 ms | |

- All other endpoints answer in under 81 ms.
- **Largest payloads:** `fixes?view=all&limit=500` is 587 KB; the default `limit=100` is 123 KB.
- **These grow with the page count:** endpoints that compute over the whole check per request (`crawl-graph`,
  `structure`, `segments`, `inventory`) are the ones to watch at 1M. That is suspected and needs PERF-1B/1G
  measurement at 50K+.
- **Frontend** (headless Chromium, 1440×900, built `web/dist` at `892ac32`, median of 5 fresh loads):
  - Dashboard, Problems, Reports, All pages and Insights show their heading in 169–218 ms. Their API calls settle in
    185–336 ms.
  - No long tasks.
  - Lists are paginated server-side: 50 rows on Problems, up to 2,830 DOM nodes on All pages.
  - Problems filter: 13–18 ms from keystroke to updated list. Scrolling held 16.7 ms frames, none over 50 ms.
  - Browser JS heap was reported as 9.5 MB on every screen; the headless memory API is coarse, so treat it as
    indicative only.
  - The UI is responsive at 10K. Whether it stays so at 1M depends on the server-side endpoints above, not on
    rendering.

---

## 10. Bottlenecks

### Confirmed (each backed by a measurement in this audit)

| # | Bottleneck | Evidence | Effect on 1M |
|---|---|---|---|
| C1 | **One interpreter per check:** parsing, V6 passes and writing share one core | CPU pinned at 100% from 100 req/s; flat 67–82 pages/s from 100 to 200 req/s; concurrency 20 → 40 gives no gain; 3 cores idle | Caps a single check at ≈ 73 pages/s here, below the 90–100 target |
| C2 | **Repeated tokenization in V6 page passes** | ≈ 29% of samples, three `HTMLParser` passes per page plus regex scans | ≈ ⅔ of per-page parse CPU |
| C3 | **Memory linear in pages** | Peak 319 → 778 MB from 1K to 10K; V6 records 11.4 KB per page; heavy pages 847 MB at 1K | Estimate 40–60 GB peak: does not fit |
| C4 | **Serial post-crawl, Python row by row** | 68–80 s per 10K; CSV package and Parquet ≈ 12% of samples; 170,160 single-row finding inserts | Estimate ≈ 2 h at 1M, after the crawl |
| C5 | **SQLite writer starved at high rate** | Flush 2.9–3.6 s with `write_q` full at ≥ 100 req/s; writer 10.3% of samples | Next limit once C1 is lifted |
| C6 | **Agreed host rate** | Achieved = cap (24.98 of 25, 49.9 of 50) | 24.9 h at 12 req/s, 16.6 h at 18 req/s (single host) |
| C7 | **Progress query is a full scan on the event loop** | `crawl_figures` 15 ms per call at 10K, every 2 s, synchronous in `progress_loop` | Estimate ≈ 1.5 s every 2 s at 1M: a loop stall that pauses all fetching |
| C8 | **Report build cost linear and serial** | Full audit workbook 27 s cold at 10K; reports run in the worker beside the next check | Estimate ≈ 45 min at 1M, within the 4 h budget; truncated by Excel's limit |

### Suspected (code reading only; to be measured in PERF-1B)

| # | Suspected bottleneck | Why suspected | How to measure |
|---|---|---|---|
| S1 | Per-page fsync in `PageAnalysisStore` on slow disks | One `synchronous=FULL` commit per page; virtio hides fsync cost | fsync rate of the target disk; a 10K run on that disk |
| S2 | URL normalisation on many-link pages | Once per link occurrence; ≈ 2% on 30-link pages | Heavy and many-link datasets |
| S3 | Single PostgreSQL transaction for all findings at 1M | `apply()` holds every row of a check; with `fsync=off` locally | 50K / 100K runs with production PostgreSQL settings |
| S4 | **Stored findings depend on crawl order** (correctness and scale) | `MAX_PAGES_PER_FIX = 20000` counts rows before page dedupe, in crawl-completion order (`analysis.py:35, 266`). **Measured:** `ENV_URL_DEV` stores 6,667 of 10,000 pages, a different subset at high rates (counts, fixes and score unchanged; identical at 25 req/s). | Determinism test with shuffled completion order |
| S5 | Whole-check API endpoints at 1M | `crawl-graph`, `structure`, `segments`, `inventory` compute per request | API sweep on 50K and 100K checks |
| S6 | Seed list as one JSONB value | `runs.options._urls` holds every seed; tens of MB at 1M; read on resume | 50K / 100K seed timing |
| S7 | Report builds sharing the worker interpreter | `report_loop` runs beside the next check | A report build during a crawl at the CPU knee |

---

## 11. Recommended optimisation sequence

One PR per item, each approved separately, ≤ 10K benchmarks until the owner approves larger ones. Each maps to a
programme stage.

| Step | Stage | Change (proposal only) | Measurable target at 10K | Main correctness risk |
|---|---|---|---|---|
| 1 | PERF-1B | Benchmark harness and mixed datasets (small, typical, heavy, failures, slow, multi-host); queue-wait and per-stage timers; disk, fsync, SQLite and PostgreSQL capacity figures | Reproduces today's numbers within ±10% | None (tooling) |
| 2 | PERF-1E (prerequisite) | Move the progress query off the event loop, or keep counters in the writer (C7) | Progress cost flat with page count; figures identical | Progress accuracy |
| 3 | PERF-1C/1D | Optional process pool for parse + V6 passes; thread mode stays the default until measured (C1). Measure 1/2/3/4 processes and find the knee, IPC cost included. | ≥ 1.8× crawl pages/s at 4 vCPU; identical digests | Durability order; per-page caches |
| 4 | PERF-1D | One tokenization feeding skeleton, SEO elements and tag-level checks (C2) | −30% parse CPU on light and heavy pages; every evidence field identical | Malformed-HTML edge cases |
| 5 | PERF-1E | Bounded memory, per §8 (C3) | Peak at 10K ≤ 1.2× peak at 5K | Order-dependent cross-page steps |
| 6 | PERF-1E/1F | Findings by `COPY` in the same transaction; streamed edges; CSV/Parquet built with SQL where byte-identical; independent post-crawl steps concurrent (C4) | Crawl end → completed ≤ 35 s (today 68–80 s) | Row order; duplicate handling |
| 7 | PERF-1E | Writer row building and group commit for page analysis, only if step 3 shows them as the next limit (C5, S1) | `write_q` not at its cap at the new knee; kill -9 never loses a finished page | Crash-recovery invariant |
| 8 | PERF-1F | Report builds in a child process; owner decision on full datasets beyond Excel's limit (C8) | Full audit workbook cold −50%; peak memory flat 5K → 10K | Values, styles, hyperlinks |
| 9 | PERF-1G | Whole-check endpoints answered from stored aggregates; payloads trimmed only additively (S5) | From PERF-1B measurements at 50K+ | API contracts |
| 10 | PERF-1H | Acceptance ladder 50K → 100K → 250K → 500K → 1M, each step approved | Programme acceptance criteria | — |

**Hardware estimate after steps 2–8** (to be confirmed by the ladder):
- 8 vCPU at ≥ 3 GHz;
- 16–32 GB RAM;
- NVMe SSD with ≥ 200 GB free;
- PostgreSQL on SSD with `fsync=on`;
- an agreed total rate of ≥ 75–100 req/s across the target hosts.

On this 4 vCPU / 2.1 GHz machine, 1M in 4 h is not expected even after these steps (**estimate** 4.5–6 h).

---

## 12. Decisions needed from the owner

| Decision | Why it matters | What the measurements suggest |
|---|---|---|
| Workload: one domain with 1M URLs, many domains, or both | One domain is limited by its agreed rate (C6). Many domains can use several worker processes (one check per site per process). | For one domain, 4 h needs ≈ 75–100 req/s agreed with the site owner. Many domains already scale by running more worker processes. |
| Target hardware | Sets the CPU and memory budget | This machine (4 vCPU / 15 GiB) does not reach 4 h; see §11 |
| Processing mode: one QC at a time, several concurrently, or both | Several concurrent checks multiply memory and disk needs | Concurrent checks are already possible with more worker processes. Memory must be bounded first (step 5). |
| Agreed rate for the acceptance site | The only way a single-host 1M fits in 4 h | No default rate is raised by any step |
| Stored findings at scale (S4) | The 20,000-row cap counts rows and depends on crawl order | Cap per distinct page in a deterministic order, or keep the cap and reconcile 1M by counts and CSV |
| Excel row limit (1,048,576) | Link-level sheets cannot hold 1M pages × ≈ 30 links | Workbooks keep the truncation note; complete data in CSV/Parquet. No field removed. |

## 13. What was not done

- PERF-1B deliverables (baseline, scalability results, capacity projection) wait for review of this audit. Their raw
  10K data is already collected and is summarised in §6 and §9.
- These datasets have not been built or run: small pages, failure scenarios (404/403/429/500, timeouts, slow, invalid
  HTML, non-HTML) and multi-host. Neither has a run with more than one worker process.
- A disk, fsync, SQLite and PostgreSQL micro-benchmark was attempted and not run (the action was not permitted in
  this session). It is listed for PERF-1B.
- The heavy-page fixture was run once on current main, not three times.
- No code, configuration, schema or dependency was changed. No PR has been opened for these documents.
