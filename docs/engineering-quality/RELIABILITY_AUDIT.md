# Reliability audit

| | |
|---|---|
| Tree audited | `main` `496a5f2` |
| Method | Read the code for each topic; map it to the tests that exercise it; try to reproduce failures. Only reproduced defects were fixed, each with a test that fails without the fix |
| Fixed | **1 reproduced defect** (temporary files left by failed exports), §2 |
| Architecture | Unchanged: modular monolith, FastAPI, PostgreSQL, SQLite crawl files, the existing worker registry. No Redis, Celery, new database or second worker system |

## 1. Topics

| Topic | What exists (code) | Evidence (tests) | Finding | Status |
|---|---|---|---|---|
| Worker shutdown | SIGTERM/SIGINT (CTRL_BREAK on Windows) → `drain`: the check in hand stops at its next step and goes back to the queue (`qc6/workers/runner.py` `main`); the launcher sends SIGTERM / CTRL_BREAK, then kills after a timeout (`qc6/launcher.py`) | `test_recovery.py::test_worker_stops_cleanly_and_hands_the_check_back`, `test_worker_supervision.py` (SIGTERM hand-over, kill after ignore, Windows process group) | None | Tested and verified |
| Worker restart | Supervisor restarts a crashed worker with growing back-off; stops retrying after repeated crashes, with a message | `test_worker_supervision.py` (7 tests), `test_perf_1c_workers.py::test_a_crash_restarts_only_that_worker` | None | Tested and verified |
| Stuck / orphaned checks | Heartbeat every 15 s; `recover_stale` re-queues a check whose worker is silent for 90 s, or whose registry entry is quiet for 45 s; fails it after 3 starts with a plain reason; `pausing` → `paused`, `cancelling` → `cancelled`; a `worker_lost` event explains it | `test_recovery.py` (crash → requeue → finish; keeps dying → failed), `test_crash_resume.py` (identical results after a kill) | None | Tested and verified |
| Duplicate jobs | `CLAIM_SQL` with `FOR UPDATE SKIP LOCKED`, plus a per-site advisory lock and a re-check in a fresh statement: two workers never run one site at once | `test_perf_1c_workers.py::test_two_workers_claiming_at_once_never_run_one_site_twice` | None | Tested and verified |
| Report jobs | Report Centre builds under a temporary name, renames when complete, re-queues a job whose worker stopped (`qc6/report_centre.py`, `report_package.recover`) | `test_report_centre.py` (8 tests) | None | Tested and verified |
| Logs | Request id on every request and log line; unhandled errors log the traceback server-side and return a reference id, no internals (`qc6/api/app.py` `_unexpected`). No log call writes a database URL, password, secret or token (searched: `grep` over `log.*(` calls) | `test_api.py`, `test_cross_platform.py` | None | Implemented; the search is not a proof |
| Health / readiness | `/metrics` (Prometheus; token or local only) reports queued and running checks and the oldest queued age; `/api/v2/worker` (signed in) says whether a worker is alive. **No unauthenticated health or readiness endpoint.** `GET /healthz` falls through to the web app and answers 200 with HTML, which a load balancer would read as healthy | `test_perf_1c_workers.py::test_worker_counts_from_the_registry` | Gap, not a defect | **Proposed but not implemented:** `GET /healthz` (process up, 200) and `GET /readyz` (database reachable and migrations current: 200 or 503), with no workspace data, so deployments can probe without credentials |
| Database connections | One asyncpg pool per event loop (`min_size=1, max_size=10`), `close_pool` on shutdown (`qc6/db/pool.py`) | `test_db_pool_loops.py` | None | Tested and verified |
| Temporary files | `mkstemp` everywhere (private, unique); callers delete after sending (`BackgroundTask(os.unlink)`) | `tests/test_temp_file_cleanup.py` (new) | **Defect reproduced and fixed**: §2 | Tested and verified |
| Cross-platform paths | `os.path` throughout; Windows signals and process groups handled; Windows file handles closed before deletion (the earlier `xlsx_check` WinError 32 fix) | `test_cross_platform.py`; full suite on Windows CI | None new | Tested and verified (CI Windows job) |
| Error reporting | Problem+JSON bodies with title, detail, code and request id; failed checks and reports keep a plain reason | `test_api.py`, `test_report_centre.py::test_a_failed_build_is_recorded_leaves_no_file_and_can_be_retried` | None | Tested and verified |
| Backup / restore | **No backup command exists** (planned as P7.3 in `docs/plans/PHASE_7_IMPLEMENTATION_PLAN.md`, not built). §3 documents a manual procedure, tested here | §3 | Gap | Procedure tested and verified (PostgreSQL 16, local); a built-in command is proposed but not implemented |

## 2. Defect fixed: a failed export left files in the system temp folder

**Reproduction** (before the fix): point the temp folder at an empty one and make a writer fail part way.

| Writer | Left behind after the failure |
|---|---|
| One-sheet report (`qc6/export.py` `_write_xlsx`) | the half-written `.xlsx` **and** XlsxWriter's constant-memory row file |
| URL-list workbook (`qc6/jobs.py` `urls_xlsx`) | the `.xlsx` and the row file |
| Management report (`qc6/smt_report.py` `build`) | the `.xlsx` |
| CSV in a zip (`qc6/export.py` `zip_file`) | the `.zip` |

The cause: each writer creates its file with `mkstemp` and returns the path to a caller, who deletes it after sending. When writing raised, no path was returned, so nobody deleted the file. In constant-memory mode XlsxWriter keeps each sheet's rows in its own temporary file, and only `close()` removes it. A server producing many failed exports (a lost database connection during an export, for example) slowly fills its temp folder.

**Fix.** Each writer removes what it made when writing fails, then lets the error propagate.
- `xlsx_style.discard(wb, path)` closes and removes the sheets' row files, closing first because Windows cannot delete an open file, then removes the half-written workbook.
- The one-sheet report's content moved unchanged into `_fill_xlsx`, so the cleanup wraps it without re-indenting 120 lines.
- Writer options, output and the success path are unchanged.

**Tests.** `tests/test_temp_file_cleanup.py` has 7 tests; 4 fail on the code before the fix. The success paths still produce a valid workbook and leave only that file.

**Related observations** (recorded, not changed):
- XlsxWriter 3.2.9 itself leaves the row file of a constant-memory sheet that ends up with **no cell at all**. QC's sheets always have a header, so QC never writes such a sheet.
- The Report Centre and package builders already wrote under a temporary name and removed it on failure (`test_a_failed_build_is_recorded_leaves_no_file_and_can_be_retried`).

## 3. Backup and restore (manual procedure, tested)

What to keep:

| Item | Where | Notes |
|---|---|---|
| The database | PostgreSQL (`QC6_DATABASE_URL`) | sites, checks, pages, problems, fixes, users, settings, report records |
| The data folder | `QC6_DATA_DIR` (default `./var`): `runs/<id>/` (crawl files, report files, packages), `lists/`, `uploads/`, `objects/` | the database refers to these files; back them up together |
| The encryption key | `QC6_SECRET_KEY`, or `<data folder>/secret.key` | seals saved SMTP passwords and staging logins. **Without it those values cannot be read after a restore.** Store it separately from the backup, with the same care as a password |

Procedure (stop the workers first so no check is mid-write; the web app may stay up):

```bash
pg_dump -Fc -f qc6-YYYYMMDD.dump "$QC6_DATABASE_URL"
```

```bash
tar -czf qc6-data-YYYYMMDD.tar.gz -C "$QC6_DATA_DIR" --exclude=secret.key .
```

Restore into an empty database (then start QC; migrations already applied are skipped):

```bash
pg_restore --no-owner --exit-on-error -d "$QC6_DATABASE_URL" qc6-YYYYMMDD.dump
```

```bash
tar -xzf qc6-data-YYYYMMDD.tar.gz -C "$QC6_DATA_DIR"
```

**Tested here.** A migrated test database (50 tables, 2,114 rows) was dumped with `pg_dump -Fc` (PostgreSQL 16.15) and restored into a new database with `pg_restore --no-owner --exit-on-error`. The two databases have the same tables and identical row counts per table, `schema_migrations` included.
- This was a small local database: no production data, and no restore across PostgreSQL major versions.
- Windows uses the same commands from the PostgreSQL `bin` folder; a zip tool can replace `tar`. Not tested on Windows.

## 4. Test-suite fragility found (not a product defect)

`qc6.settings.settings` is built once, at the first import of `qc6.settings`. Some test modules set `QC6_*` variables at import (for example `QC6_ALLOW_PRIVATE_TARGETS` in `tests/test_report_centre.py`). They therefore depend on being imported before any module that imports `qc6.settings` at collection time.

Running `test_report_centre.py` after a module that imports `qc6.jobs` at top level made its fixture site's sitemap fetch be refused, and 8 tests errored. The full suite passes only because of collection order. The new test module imports the writers inside each test to avoid this.

**Proposed, not implemented:** set test-only variables in `tests/conftest.py` before anything is imported, or read them through a fixture that resets `settings`.
