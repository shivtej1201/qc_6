# Automatic pause and resume on connection loss: technical design

QC pauses work automatically when its database connection is lost, and resumes the same work, under the same id,
from its last saved step once the connection is usable again. A lost connection never marks a check or a report
failed. This document covers the design, the state transitions and the checkpoints.
[TEST_REPORT.md](TEST_REPORT.md) has the measured results and [USER_GUIDE.md](USER_GUIDE.md) the user guide.

The architecture stays as it was:
- FastAPI modular monolith;
- PostgreSQL as the primary database;
- one SQLite (WAL) working file per check;
- the existing worker registry, claims and stale-check recovery.

No new queue, scheduler or service is added. Scoring, rules, severities and API contracts are unchanged.

## 1. Connection types and how failures are classified

| Connection | Used for | When it fails |
|---|---|---|
| PostgreSQL: web app ↔ database | every API request | The request answers **503** `DATABASE_UNAVAILABLE` with `Retry-After: 5` (it used to be a 500). The screens show the connection banner. |
| PostgreSQL: worker ↔ database | claims, heartbeats, progress, importing pages, findings, scores, report jobs | The operation **pauses** (`PAUSED_CONNECTION_LOST`), waits with backoff, then **resumes** |
| SQLite working file (`runs/<id>/coverage.db`) | the page crawl itself | Local file, not a network connection. The crawl keeps writing to it while PostgreSQL is away, and it is the checkpoint (§4). |
| Target websites | fetching pages, sitemaps, images | **Not a connection loss.** A timeout, refusal, DNS failure or HTTP error is a page result: recorded with the existing retry policy, host cooldowns and robots handling, and never pauses anything. |
| Internal services (worker supervisor, report loop) | | A worker that crashes is restarted by the launcher, as before. A worker that loses the database no longer crashes: it waits. |

`qc6/connectivity.py` makes the decision.
- `is_db_connection_error(exc)` walks the exception's cause chain for asyncpg's connection classes:
  - `PostgresConnectionError`, `ConnectionDoesNotExistError`, `AdminShutdownError`, `CannotConnectNowError`, `CrashShutdownError`, `TooManyConnectionsError`;
  - `InterfaceError` with a lost-connection message.
- `maybe_db_connection_error(exc)` covers OS-level socket errors and timeouts that could come from either side.
- An error raised by the website-fetching stack (httpx, httpcore, aiohttp, Playwright, ssl) is never treated as a database error, whatever its cause.
- `classify(pool, exc)` settles the ambiguous cases with a short probe of the database: an ambiguous error counts as a connection loss only if the database really does not answer.

## 2. States

The operation (a check or a report job) moves through these states:

```
              database write fails (connection class)
  RUNNING ──────────────────────────────────────────────► PAUSED_CONNECTION_LOST
     ▲                                                          │  backoff wait (1, 2, 4 … 30 s, jitter)
     │                                                          ▼
     │                                                     RECONNECTING ── probe fails ──► PAUSED_CONNECTION_LOST
     │                                                          │                        (past the recovery window:
     │                                                          │ probe succeeds          a retry every 60 s, still paused)
     │                                                          ▼
     └──────────── claim re-asserted, outage recorded ──── RESUMING
                                                                │ claim lost meanwhile (another worker took it over)
                                                                ▼
                                                        handed over (this worker stops; the other carries on)
  RUNNING ──► COMPLETED (normal end)      RUNNING ──► FAILED (a real error, never a lost connection)
```

- **PAUSED_CONNECTION_LOST**: work stopped at a safe point; waiting before the next attempt. The status file holds:
  - the reason;
  - the time it was lost;
  - the checkpoint;
  - the number of attempts so far;
  - the time of the next attempt.
- **RECONNECTING**: an attempt is in progress. `db_usable` retires the pool's old connections, then checks:
  - `SELECT 1`;
  - that the server accepts writes (`NOT pg_is_in_recovery()`);
  - for a check, a real write: the worker's row in the worker registry.

  A successful ping alone is not enough.
- **RESUMING**: the database is usable again. The worker re-asserts its claim on the check: an `UPDATE` that only succeeds if this worker still owns it and the check is still running. It writes the outage to the check's timeline, then carries on. If the connection drops again during these steps, that is one more outage (back to PAUSED_CONNECTION_LOST), never an error of the check. An outage's timeline lines and its count are written in one transaction, marked with the outage's key: they are there whole or not at all, and writing them again never doubles them. An outage the database did not take is kept and written after the next reconnection, or when the check ends.
- The **recovery window** (`QC6_DB_RECOVERY_WINDOW_S`, default 15 min) only changes the pace. Past the window, attempts come every `QC6_DB_SLOW_RETRY_S` (60 s), and the status says "away for a long time". The operation is never converted into a failure.

What is stored where:

| What | Where | Readable while the database is down |
|---|---|---|
| Live pause state (state, reason, paused_at, checkpoint, attempts, next attempt) | `<data>/status/worker-<id>.json`, written atomically (temporary file + rename) | yes: `GET /api/v2/system/connection` reads it |
| Pages crawled so far | the check's SQLite working file | yes (local file) |
| Stages finished | `runs.progress.stages_done` (written before the outage) | after it |
| Outage history | `run_events` (`connection_lost`, `connection_restored`, `resumed`, with their real times) and `runs.progress.connection {outages, last}` | after it |

The run's own `status` stays `running` throughout. It cannot be written while the database is away, and it is not
changed afterwards. The screens read the status file, so a paused check is never shown as running (§6).

A status file names the process that wrote it (host, pid and the process start time, so a reused pid is told apart).
A file whose process has ended on this computer (QC closed or restarted during an outage) is removed at once. A file not
rewritten for 3 minutes (`STATUS_FRESH_S`) belongs to a worker that has gone, so it is not shown; this is what decides
for a worker on another computer. A waiting worker rewrites its file at least once a minute. A file older than a day
is removed.

## 3. Detecting a loss, pausing and resuming: the worker

| Place | Before | Now |
|---|---|---|
| `runner.execute_run` | A lost connection fell into the catch-all. The check was marked `failed` if the database was back by then; otherwise the failure write raised and crashed the worker loop. | `_execute_once` raises `ConnectionLost`. `execute_run` pauses (`wait_for_db`), re-asserts the claim and runs the check again from its checkpoint, in the same process and under the same run id and attempt number. |
| `worker_loop`: claim, heartbeat, recover, idle | `claim_next` sat outside any `try`, so an idle worker crashed on the first database error | A classified error leads to `wait_for_db` (operation "QC's worker"), then the loop carries on. Startup waits for the database (`_pool_when_reachable`) instead of exiting. |
| `watch()` (pause/cancel button) and `progress_loop` | Died on their first database error: progress stopped and Pause/Cancel stopped working | Tolerate errors and carry on. `progress_loop` logs one warning; the crawl goes on (it writes to its local file). |
| Heartbeat | | `UPDATE … RETURNING` with no row means another worker owns the check now: this worker gives up its claim |
| `recover_stale` (every caller) | Took any check with an old heartbeat | Never takes a check whose worker's status file is fresh, its process alive, and its state paused, reconnecting or resuming (`runner.waiting_checks`): that worker is alive and only waiting for the database. Found in the real-app scenario B: after a 150 s outage a screen asking for the job list took the paused check as "worker lost" and spent one of its attempts. |
| `recover_stale` right after an outage | | The worker loop skips it for one stale window (`STALE_S`) after its own reconnection. The web app does the same for every caller (`/api/v2/worker`, `/api/v2/lists`, Pause/Resume/Cancel) after it saw the outage, or while the PostgreSQL server has been up for less than `STALE_S`. Right after an outage every heartbeat is old, also those of workers reconnecting right now. |
| `report_package.process_one` / `report_centre.build` | The report was marked `failed`, or left `building` forever | The half-written `.part` file is removed. `ConnectionLost` is raised, the worker waits, and the job is queued again (`status='queued'`) to be built again in full. |
| `build_for_run` (package) | The management report's error was swallowed, so a package could be built without it | A connection error is re-raised, so the package is built again, never incomplete |

Backoff: `Backoff(base=1, cap=30)` with equal jitter, so attempt *n* waits between *d*/2 and *d*, where *d* = min(30, 2^(n-1)).
A connection that keeps dropping starts each new outage from a higher base (it doubles per outage of the same check, up to the cap). There is never a tight retry loop.

Pool limits: `db_usable` uses the existing pool (max 10 connections) and holds one connection per probe. The web app
probes at most once every 2 s however many screens poll, and without retiring the pool's connections.

## 4. Checkpoints: what is resumed, and why nothing is done twice

A check is a sequence of stages:
1. coverage (the page crawl);
2. javascript;
3. visits (real browser);
4. extras;
5. journeys;
6. score.

| Boundary | Confirmed by | On resume |
|---|---|---|
| Pages crawled | The SQLite working file: each page's status is committed there before the next one is taken | `run_pipeline` resumes the existing job `RUN<id>`. Pages already done are not fetched again; pending ones are. |
| Pages imported into PostgreSQL | `import_coverage` runs in one transaction; `pages` has a unique `(run_id, url)` and `ON CONFLICT DO NOTHING` | A transaction cut halfway is rolled back by PostgreSQL. The import runs again in full, and any row already there is skipped. |
| Findings and fixes | `analysis.apply` / `close_run` run in transactions. Fixes upsert on `(site_id, fix_key)`; findings are unique on `(run_id, fix_id, page_url, subject)` with `ON CONFLICT DO NOTHING`. | A rolled-back transaction leaves nothing behind. The recomputation writes each finding once. |
| Stages finished | `runs.progress.stages_done`, written after each stage | Finished stages are skipped |
| Report files | Written under a temporary name (`.part`) and renamed (`os.replace`) only when complete; the database row is updated after the rename | A half-written file is deleted and the job is rebuilt from the start. A complete file is never half-replaced. |

Several workers:
- Claims (`FOR UPDATE SKIP LOCKED` plus the per-site advisory lock) are unchanged.
- A worker that comes back after its check was requeued and taken by another worker finds its claim gone, records the outage as `resumed=false` and stops (the "handed over" path).
- Both workers never write the same check.

A worker that dies while paused:
- The check stays `running` with an old heartbeat. Its status file is removed as soon as anything reads it (its process has ended).
- The existing stale recovery (`recover_stale`, 90 s) requeues it, and the next worker resumes it from the same checkpoint.
- This is the existing attempt mechanism (`MAX_ATTEMPTS` = 3): a process that really ended counts as an attempt.

## 5. Web app and launcher

- **Exception handlers**: a database connection error in any request answers 503 problem JSON with `code: DATABASE_UNAVAILABLE` and `Retry-After: 5`.
  - The body says that work in progress is paused and resumes by itself.
  - Ambiguous errors (plain socket errors) count only if a probe of the database fails, so a website's error is never reported as a database outage.
  - The 503 comes from handlers registered for the database error classes (`OSError`, `TimeoutError`, `asyncpg.InterfaceError`, `asyncpg.PostgresError`, `ConnectionLost`). The catch-all `Exception` handler keeps the same check but is a fallback. Starlette re-raises whatever reaches the catch-all after sending its response, and the server then closes the connection. In the real-app scenario E that made the next request on the same connection fail with "connection reset". Errors that aren't a lost database go on to the catch-all (500) as before.
- **Live event stream** (`/api/v2/stream`): it LISTENs on a pooled database connection. When that connection dies, the stream now ends instead of staying open with keep-alives only (asyncpg detaches the dead connection; that counts as gone). Before, the Live screen kept showing "Running" after the check had finished (real-app scenario A).
- **`GET /api/v2/system/connection`**: no sign-in lookup and no database read, so it answers during an outage.
  - Fields: `database` (`ok` or `unavailable`, probed at most every 2 s), `checked_at`, `operations[]` (from the status files) and `details_shown`.
  - Operation details go only to callers QC already trusts without sign-in: this machine, or the dev-mode clients. Everyone else gets only the database state.
  - Never a connection string, password or token.
- **Starting the web app while the database is away** (a restart during an outage): it starts, answers 503s, and connects on the first request after the database is back. It used to exit at startup.
- **Launcher**:
  - If QC was used before with this data folder, a database that doesn't answer at start is treated as an outage: the launcher waits with the same backoff and says so once a minute (host and port only, never a password), then starts.
  - On a first start the plain setup messages are unchanged ("PostgreSQL isn't running …").
  - A wrong host name or a wrong password still stops with its message.
- **Worker supervisor**: unchanged. A worker no longer crashes during an outage, so outages no longer use up its restart budget.

## 6. Screens

- `api.ts` reports every failed request to `connection.ts`: a 503 `DATABASE_UNAVAILABLE`, or no answer at all.
- `connection.ts` polls `/api/v2/system/connection`: every 30 s when all is well; while there is trouble 2, 4, 8, 16, then 30 s, with jitter.
- **ConnectionBanner** (above every screen, `role="status"`) shows:
  - the state (Paused: connection lost / Reconnecting / Resuming);
  - since when;
  - for each paused operation: name and id, connection type, reason, paused-at time, checkpoint (*n of m pages saved, k to go*), reconnection attempt, next try;
  - that it resumes automatically.

  There is no Resume button for a lost connection. Past the recovery window it says the database has been away for a long time and that nothing is marked failed. When the connection is back it says so for 6 s and refreshes the screen's data.
- **Live screen**: a check paused for a lost connection shows the paused state, never "Running". Its Pause, Resume and Cancel buttons are hidden while it is paused this way, and the data already shown stays (no error box). After an outage it notes "This check paused once … and resumed by itself".
  - Its event stream is opened again when the connection is back (`restoredCount` in `connection.ts`).
  - Its 8-second refresh now also brings the check's status and progress up to date and notices when the check has ended, whatever the stream does.

## 7. Structured events

Each event is one JSON line in the worker log (`connection_event {...}`), with the operation id, category, attempt,
checkpoint and timestamps:
- `connection_lost`, `operation_paused`, `reconnect_attempt` (with `ok`);
- `connection_restored` (with `seconds`, `attempts`);
- `operation_resumed`, `operation_handed_over`;
- `recovery_window_exceeded`.

The same outage is written to the check's timeline (`run_events`) once the database is back. Passwords, connection
strings and tokens are never logged: messages carry exception class names, and the launcher names only host:port.

## 8. Settings

| Variable | Default | Meaning |
|---|---|---|
| `QC6_DB_RETRY_BASE_S` | 1 | First wait between attempts |
| `QC6_DB_RETRY_CAP_S` | 30 | Longest wait between attempts within the recovery window |
| `QC6_DB_RECOVERY_WINDOW_S` | 900 | After this, attempts slow to one every `QC6_DB_SLOW_RETRY_S`; still paused, never failed |
| `QC6_DB_SLOW_RETRY_S` | 60 | Wait between attempts past the window |

## 9. Limits (known, by design)

- A check whose worker process **dies** while paused (or QC is closed during an outage) is resumed through the existing stale recovery. Its attempt counter goes up by one, and after `MAX_ATTEMPTS` (3) such deaths it is failed, as before. A worker that stays alive resumes in place with no attempt used, however long the outage.
- Workers on **another computer** sharing the database: this computer can't see their status files, so a check of theirs whose heartbeat is older than `STALE_S` may be requeued by this computer once the database is back and the PostgreSQL server has been up for `STALE_S`. The worker that comes back finds its claim gone and stops ("handed over"); the check resumes from its checkpoint on the other worker and costs one attempt.
- The run's stored `status` remains `running` during an outage (it cannot be written). The pause is visible through the status files and the connection endpoint, and afterwards in the check's timeline.
- Operation details in the banner are shown on the computer QC runs on (or to dev-mode clients). Other callers see only that the database is not answering.
