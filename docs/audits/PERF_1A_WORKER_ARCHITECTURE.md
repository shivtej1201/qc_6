# PERF-1A — Worker architecture and lifecycle

Status: **read-only audit**. Main audited: `bb4a2b7957e005381f2d6018f8931ceec80cd534`. Every statement below was
checked against the source at that commit. File and line references are to that commit.
Companion: [PERF_1A_ARCHITECTURE_AUDIT.md](PERF_1A_ARCHITECTURE_AUDIT.md).

## 1. Diagram

```
 launcher (python -m qc6 / qc6/launcher.py)                       PostgreSQL (asyncpg pool, max 10 per process)
 ├─ web app: uvicorn qc6.api.app  ◄──── browser (React)            ┌──────────────────────────────────────────┐
 └─ WorkerSupervisor (thread) ── restarts on crash ──┐             │ runs (queued/running/pausing/paused/...) │
      backoff 1,2,5,10,30 s; gives up at 5 in 60 s   │             │ workers (id, last_seen, run_id, pid, ...)│
                                                     ▼             │ reports (queued/building/ready)          │
 ┌───────────────────── worker process: python -m qc6.workers.runner ──────────────────────────────────────────┐
 │ ONE asyncio event loop, ONE Python interpreter (one GIL)                                                     │
 │                                                                                                              │
 │ worker_loop ── every 2 s: worker_seen → recover_stale → CLAIM_SQL (FOR UPDATE SKIP LOCKED,                   │
 │   │                       one running check per site) ── every 60 s: settings, prune, scheduler, schedules   │
 │   ├─ report_loop (task) ── builds queued report packages beside the check, same process and GIL               │
 │   ├─ _heartbeat (task) ── runs.heartbeat_at every 15 s                                                         │
 │   └─ execute_run(run) ── watch() polls runs.status every 1 s (pause / cancel / delete → engine.request_stop)   │
 │        └─ stages: coverage → visits → extras → journeys → render → javascript (stages_done skip on resume)     │
 │             └─ run_coverage                                                                                   │
 │                 ├─ progress_loop (task, every 2 s): crawl_figures() on coverage.db  ── sync, on the loop ──►  │
 │                 │                                     runs.progress + NOTIFY + run_minutes                    │
 │                 └─ OnPageAuditEngine.run()                                                                     │
 │                      seeds ─► fetch_q (2×page_workers) ─► page fetchers  (max(source,64) tasks) ──┐           │
 │                                     ▲                       │ HostRateBudget (1/rps spacing)        │          │
 │                                     │ spider admissions     │ AdaptiveLimit per host (rate×latency) │          │
 │                                     │                       ▼ httpx AsyncClient, PerHostPoolTransport│         │
 │                                     │                 parse_q (8) ─► parse_worker tasks (2) ─────────┤         │
 │                                     │                       │   run_in_executor ─► ThreadPool "onpage-parse"   │
 │                                     │                       │        (2 OS threads, GIL-bound):                │
 │                                     │                       │        V5 Parser + FingerprintEngine passes      │
 │                                     │                       │        + PageAnalysisStore.put (fsync/page) ──► page_analysis.db
 │                                     │                       ▼                                         │         │
 │                                     └────────────────  write_q (2,000) ─► _writer_loop (1 task)       │         │
 │                                                             │   asyncio.to_thread(executemany batch) ──► coverage.db (WAL)
 │                         dest_q (5,000) ─► link-target checkers (max(dest,64) tasks) ─────────────────┘         │
 │                         img_q (20,000) ─► image checkers (max(image,48) tasks)                                 │
 │                 after the last page: close_coverage (CSV package, Parquet facts) → import_coverage             │
 │                 (pages, findings, link intelligence, page weight, fixes, score) ─► PostgreSQL ─► report queued │
 └──────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

## 2. Answers to the brief, item by item

| Question | Answer at `bb4a2b7` | Source |
|---|---|---|
| How workers are created | The launcher starts one `python -m qc6.workers.runner` subprocess through `WorkerSupervisor`, in its own process group (Windows: new process group so Ctrl+C reaches it in order). A worker can also be started by hand; any number can run against one database. | `qc6/launcher.py:121–228` |
| asyncio / threads / processes | **A combination.** One process per worker. In it: one asyncio loop (fetchers, link and image checkers, writer coordinator, progress, heartbeat, report loop); a 2-thread pool for parsing; `asyncio.to_thread` for SQLite writes and post-crawl steps. All under one GIL. | `on_page_audit_engine.py:3876, 4407`; `runner.py:526–580` |
| Registry | `workers (id, last_seen, run_id, hostname, pid, status)`, upserted by `worker_seen` on every loop pass (≤ 2 s idle; a check's heartbeat every 15 s). A worker is "alive" if `last_seen` is under 45 s old (`WORKER_QUIET_S`). Rows older than 7 days are pruned. | `runner.py:83–100`; migration `010_jobs.sql` |
| Default / maximum worker processes | Default **1** (the launcher starts one). **No configured maximum.** Nothing stops a second process, and `CLAIM_SQL` keeps two processes off the same site. | `launcher.py:135`; `runner.py:22–29` |
| Default / maximum crawl concurrency | Per check: page tasks `max(source_concurrency, 64)`, link-target tasks `max(dest, 64)`, image tasks `max(image, 48)`, parse threads 2. Presets: source 20 (default) to 35 (Large-site). The request rate is governed separately (12 req/s default, 18 max preset; API accepts ≤ 200). | `qc6/presets.py`; `on_page_audit_engine.py:867–907` |
| Configuration source | Site settings (`settings.rate_rps`, preset) and run options (`source_concurrency` etc.) through `qc6/presets.py`; engine defaults in `engine/qcv5/core/config.py`; `parse_workers` is not exposed (engine default 2). Settings changed in the web app reach the worker within 60 s (`runtime_config.apply`). | `coverage.py:401–406`; `runner.py:540–543` |
| Queue implementation | Check queue: the `runs` table (status `queued`), claimed with `FOR UPDATE SKIP LOCKED`. Inside a check: bounded `asyncio.Queue`s. | `runner.py:22`; `on_page_audit_engine.py:3901` |
| Queue capacity | `fetch_q` 2 × page tasks; `parse_q` max(4, 4 × parse threads) = 8; `write_q` 2,000; `dest_q` 5,000; `img_q` 20,000. | engine `run()` |
| Backpressure | Every crawl queue is bounded: a full `write_q` blocks parsing, a full `parse_q` blocks fetchers. **Measured** at ≥ 100 req/s: `write_q` peaked at 1,999 of 2,000 and crawl RSS stayed flat at 425–427 MB. Backpressure works; it also shows where the work piles up (the writer). | capacity runs, see the architecture audit §6 |
| Restart on crash | Supervisor restarts after 1/2/5/10/30 s; after 5 crashes within 60 s it stops and says so. The web app keeps running. | `launcher.py:121–190` |
| Failure recovery | `recover_stale` (every loop pass) re-queues a `running` check whose heartbeat is > 90 s old, or whose worker's `last_seen` is > 45 s old. A third failure marks the check `failed` with a plain reason (`MAX_ATTEMPTS = 3`). `pausing` becomes `paused`; `cancelling` becomes `cancelled`. | `runner.py:31–80` |
| Graceful shutdown | SIGTERM/SIGINT (Windows: SIGBREAK through `signal.signal`) → `drain()`: the worker marks itself `draining`, sets the check to `pausing`; the engine stops at its checkpoint, in-flight pages finish, queued items stay `PENDING`; the check is re-queued for the next worker; open report builds go back to `queued`; the worker row is deleted. A second signal exits at once (the heartbeat timeout hands the check on). | `runner.py:495–520, 584–590` |
| Resume | A re-claimed check skips finished stages (`progress.stages_done`) and reuses its stored seed list (`runs.options._urls`). In `coverage.db`, finished pages stay finished; `PENDING` pages and destinations are fetched again. `page_analysis.db` restores every finished page's V6 analysis (`PageAnalysisStore.finished`). | `runner.py:368–375`; `coverage.py:46–90`; engine `request_stop` (`:3092`) |
| Duplicate-work prevention | Across processes: `CLAIM_SQL` (`SKIP LOCKED` + one running check per site). Inside a check: the inventory is seeded idempotently (`INSERT OR IGNORE` on `(job_id, source_page_url)`), in-memory `_inflight` / `_dest_state` maps keep one request per destination URL, and the spider's `_spider_fetched` set keeps one fetch per normalized URL. Findings: `ON CONFLICT DO NOTHING`. | engine `:1265`, `:2106`; `analysis.py:263` |
| Progress reporting | `progress_loop` every 2 s: `crawl_figures()` (one aggregate query over the page inventory) → `runs.progress` JSONB, `NOTIFY`, per-minute `run_minutes`. **Measured** 15 ms per call at 10K pages; it runs synchronously on the event loop. See finding B10 in the architecture audit. | `coverage.py:376, 490–508`; engine `:785` |

## 3. Lifecycle of one check

1. **Queued.** `POST /api/v2/sites/{id}/runs` writes `runs(status='queued', options)`.
2. **Claimed.** A worker's `CLAIM_SQL` sets it to `running`, sets `worker_id`, increments `attempts`, and records a
   `worker` event. The heartbeat task starts.
3. **Seeds.** `check_seeds` reads the sitemaps, or the URL list, up to `max_pages` (default 300,000, maximum
   1,000,000). The full list is stored in `runs.options._urls` so a resume crawls the same pages. At 1M, that is one
   JSONB value of tens of MB.
4. **Crawl** (concurrent, inside one process):
   - fetch tasks pace requests per host;
   - parse threads run the V5 parse, then the V6 passes, then save the page analysis (fsync);
   - the single writer task stores pages, links, images and their states in `coverage.db`;
   - link-target and image checkers validate destinations;
   - `progress_loop` reports every 2 s;
   - `watch()` polls for pause or cancel every 1 s.
5. **Close** (sequential): end-of-crawl recheck of transient failures (`RECHECK_CONCURRENCY = 8`), the CSV package,
   the Parquet facts export, and the checkpoint.
6. **Import** (sequential, mostly `asyncio.to_thread`):
   - pages and problems; link facts; link intelligence (DuckDB, PageRank); page weight;
   - fixes: one PostgreSQL transaction (`apply`), with findings via `executemany`;
   - lifecycle and score; report package.
7. **Completed.** Then `report_loop` builds the queued report package, in the same worker process, beside the next
   check.

What runs concurrently and what runs in sequence:
- **Concurrent:** fetching, parsing and writing, across pages.
- **Concurrent but serialised by the one GIL:** parse threads, the event loop and the writer's Python work.
- **Sequential:** seeds → crawl → close → import steps (one after another) → report package. Checks of different
  sites run concurrently only if more than one worker process runs.

## 4. Points that matter for 1M (details and measurements in the architecture audit)

- One check is bound to one process, so its CPU ceiling is one core: **measured** ≈ 67–82 pages/s on light pages. A
  second worker process helps only a *second site*.
- The worker count cannot be configured today: the launcher always starts one. No hardware-specific number should be
  introduced; see PERF-1C.
- Report building shares the worker's interpreter with the next check.
- The progress query is a full scan on the event loop: 15 ms at 10K, ≈ 1.5 s at 1M (**estimate**). It should move to
  a thread, or to counters kept by the writer, before large runs.
- The stored seed list (`runs.options._urls`) becomes a tens-of-MB JSONB value at 1M. It is read on each resume and
  excluded from API payloads since PR #101.
