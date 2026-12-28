# Connection-loss pause and resume: test report

What was run, on what, and what came out. Results below are from runs on the final source tree of this branch, with one
exception: the cross-platform CI results, which are added to the pull request when CI has run. Nothing here is
assumed or carried over from an earlier version of the code.

## 1. Where it was run

| Item | Value |
|---|---|
| Code | branch `feature/connection-loss-recovery`, based on `main` at 9ba9f33 |
| Machine | Linux container, Python 3.13.18, Node 22 (frontend), Chromium through Playwright |
| Database for the real-app runs | PostgreSQL 16 in its own cluster (port 5441), `fsync` on. Outages: `pg_ctl stop -m immediate` (the server dies without a clean shutdown, like a crash or a lost host), then `pg_ctl start`. |
| Database for the automated tests | PostgreSQL 16 (port 5440); outages through a TCP relay (`tests/db_proxy.py`) that drops every open connection and refuses new ones |
| Websites checked | neutral fixture sites on `.test` host names served on this machine (`good-site.test`, `faulty-site.test`); no public website was contacted |
| QC | the real app, started with `python -m qc6.launcher` (web app + worker processes), as a user would |

Timing figures come from one machine that was also running other test work. Treat them as indications, not benchmarks.

## 2. Real-app outages (scenarios A–E)

Script: `scripts/connection_recovery_e2e.py` (see §7 to run it). It starts QC, starts checks, stops the database
while they run, watches QC through its API, its status files and the browser, starts the database again, and then
reads the results straight from the database. The run below was made on the final code, with defect 6 (§3) fixed, on
a fresh database and data folder. An earlier run, before defect 6 was found, had the same outcome in every scenario.

| | Scenario | What happened | Result |
|---|---|---|---|
| A | Normal recovery (21 s outage) | The check paused by itself 5.7 s after the database stopped. The banner and the Live screen said "Paused: connection lost", showing the checkpoint (30 pages saved) and no Pause or Resume button. API calls got `503 DATABASE_UNAVAILABLE` with `Retry-After: 5`. It resumed 7.6 s after the database was back and completed. The banner said "Connection restored … resuming automatically", and Live showed "Completed" by itself once it had finished. | **PASS** |
| B | Extended outage (151 s) | Paused and kept trying: 13 attempts, with gaps of 1, 2, 3, 8, 11, 23, 18, 16, 19, 20 and 18 s, never over the 30 s cap. Resumed 18.2 s after the database was back. **Same run id, attempt counter still 1, no "worker lost" event.** | **PASS** |
| C | Restart during the outage | QC was stopped 6.0 s into the outage. Its worker's status file and the crawl's working file stayed. QC was started again while the database was still down: the launcher waited and said so. QC was answering 1.5 s after the database came back. The check was taken over from its checkpoint and completed 120 s after the database was back. Because the worker process really ended, this used one attempt (attempts = 2) and logged one "worker lost" event, as designed. | **PASS** |
| D | Data integrity against a control check | The same site was checked twice, once without an outage and once with a 15 s outage in the middle. Both had 30 pages and 406 findings. The page sets and finding sets are **identical**: no page or finding only in one of them, no duplicates. | **PASS** |
| E | Two checks, two workers, one outage | Two sites were checked at once by two worker processes. One 26 s outage paused both; both were listed as paused, and the first API request of each got a 503 on a connection that stayed open. Each resumed **exactly once** (one `connection_lost`, one `connection_restored`, one `resumed` line each) and completed, with no duplicates and attempts 1 each: 30 pages and 406 findings, and 39 pages and 546 findings. | **PASS** |

Across all five scenarios, checked in the database afterwards:

| Check | Result |
|---|---|
| Checks completed | 7 of 7 (A, B, C, the D control, the D outage check, and both E checks); none failed |
| Duplicate pages / duplicate findings | 0 / 0 in every check |
| Timeline | every outage has exactly one lost, one restored and one resumed line; its count in `runs.progress.connection` is 1 |
| Report packages | 7 of 7 built (110–118 KB each). Six were still queued when the script stopped QC after the last scenario; they were built within 10 s of QC being started again. |
| Run ids | every check kept its id through its outage |
| Structured events in the log | 6 `connection_lost`, 6 `operation_paused`, 38 `reconnect_attempt`, 5 `connection_restored`, 5 `operation_resumed` (C's worker was closed during its outage, so it never reported a restore) |
| Secrets | no connection string, password or token in the log or the status files (searched for `postgresql://`, `password`, `token=`) |

Screenshots (from scenario A, kept with the run's evidence, not committed): the banner and Live screen while paused,
the "connection restored" banner, and Live after completion.

### Measurements

| Measure | A | B | D | E (two checks) |
|---|---|---|---|---|
| Outage length | 20.9 s | 151.0 s | 15.3 s | 25.9 s |
| Database stopped → pause seen | 5.7 s | 6.2 s | 6.2 s | 1.6 s |
| Reconnection attempts made | 6 | 13 | 5 | 7 and 6 |
| Outage as the worker saw it (lost → usable) | 23.2 s | 162.8 s | 11.6 s | 47.0 s and 21.8 s |
| Database back → resumed | 7.6 s | 18.2 s | 2.5 s | up to 21 s |
| Check length, start to finish | 130 s | 270 s | 118 s (control 105 s) | 157 s and 165 s |

The pause is detected at the worker's next database write (progress is written every few seconds), which is why it
takes 2 to 7 s. The time from the database's return to the resume depends on where the backoff stands: with
attempts 1, 2, 4, 8, 16 s apart and then at most 30 s (with jitter), a worker resumes at most about 30 s after the
database is back. The D outage check took 13 s longer than its control, about the length of the outage.

## 3. Defects found, and fixed

Defects 1 to 5 were found by the real-app runs; every one of them had passed the automated tests. Each now has a regression test that fails
without its fix and passes with it (both directions were run).

| # | Found in | Defect | Fix | Regression test |
|---|---|---|---|---|
| 1 | B | After an outage longer than the stale window (90 s), a screen asking for the job list ran the stale-check recovery. It took the paused check from its live, reconnecting worker as "worker lost" and spent one of its 3 attempts. Repeated long outages could have ended with the check marked failed. | `recover_stale` never takes a check whose worker's status file says it is waiting for the database. The web app applies the outage / young-server guard to every caller, not only `/api/v2/worker`. | `test_a_long_outage_does_not_cost_a_paused_check_an_attempt` |
| 2 | C (diagnostic run) | After the fix for 1, a worker that had really ended (QC closed during the outage) left a fresh-looking status file, which would have held its check for up to 3 minutes. | Status files name their writer (host, pid, process start time). A file whose process has ended on this computer is removed when read. | `test_status_file_of_an_ended_worker_is_dropped`; `test_worker_restart_while_paused_resumes_from_the_checkpoint` (extended) |
| 3 | E | The first request after the database stopped got its 503, but the server then closed the connection: the 503 came from the catch-all handler, which Starlette re-raises. The next request on the same connection failed with "connection reset". | 503 handlers registered for the database error classes, which Starlette does not re-raise | `test_web_app_says_database_unavailable_and_shows_paused_checks` (clients now re-raise any escaped exception; more routes checked) |
| 4 | A | After an outage, Live kept showing "Running" (and "3 of 25 visits") after the check had finished. The live event stream LISTENs on a database connection that had died, yet stayed open with keep-alives only. | The stream ends when its connection is gone. Live opens a new one when the connection is back, and its 8 s refresh now updates the check's status and progress and notices the end. | `test_live_stream_ends_when_its_database_connection_is_lost`; two Live tests in `connection.test.tsx` |
| 5 | C (diagnostic run) | Restarting QC right after stopping it was refused ("Something is already using port …"), because the port's closed connections were still in TIME_WAIT. | The launcher's port check binds the way the web server does (`SO_REUSEADDR`, not on Windows). A port something listens on is still reported as taken. | `test_launcher_port_check_ignores_time_wait_but_not_a_listener` |

A sixth defect was found by CI rather than by a real-app run. It needs a connection that drops again within a fraction
of a second, which a slower runner produced:

| # | Found in | Defect | Fix | Regression test |
|---|---|---|---|---|
| 6 | CI (Linux, Python 3.12), keeps-dropping test | When the connection dropped again while an outage was being written to the timeline, that outage's lines and its count were lost (each line was written on its own, and a failed line was only logged). A drop during the claim re-assert would have escaped as an error of the check. | An outage's lines and its count are written in one transaction, keyed to the outage so a second write never doubles it. An outage not written is kept and written after the next reconnection. Any loss while resuming is one more outage. | `test_connection_lost_again_while_an_outage_is_recorded`, `test_outage_record_is_written_whole_once_or_not_at_all` |

Later CI runs found two more test-only timing assumptions, also fixed. The keeps-dropping test treated "not paused" as
"resumed", so it could cut again while the worker was still RESUMING; it now waits until the worker has cleared its
status file. In the two-worker test, worker B's check could finish before the cut on a slow Windows runner; B now has
more pages at a gentler rate, and the test checks that both checks are still running when the connections drop.

CI also failed two tests for a reason in the tests themselves: their second site was `localhost`, which on the CI
machines resolves to `::1`. QC's address guard refuses that address, so those checks failed on a website error, as
designed. The tests now use a second fixture server on 127.0.0.1. The guard is unchanged.

## 4. Automated backend tests

`tests/test_connection_recovery.py`, 22 tests. Each outage in them is a real dropped connection through the TCP relay,
not a mocked response. Monkeypatching only times a cut to an exact point (inside a transaction, inside a report build)
and shortens the backoff.

| Test | What it covers |
|---|---|
| `test_classification_keeps_target_site_failures_apart` | Database errors vs website errors (httpx, timeouts of a site) are classified separately |
| `test_backoff_is_bounded_with_jitter` | 1, 2, 4, 8, 16, then 30 s cap, equal jitter |
| `test_wait_for_db_keeps_paused_past_the_window_and_never_gives_up` | Past the recovery window: stays paused, `window_exceeded`, slow retries, never failed |
| `test_status_file_is_atomic_and_holds_no_secrets` | Atomic write; no DSN or password; stale files hidden, then removed |
| `test_status_file_of_an_ended_worker_is_dropped` | Defect 2 |
| `test_launcher_waits_for_the_database_only_when_qc_was_used_before` | Restart during an outage waits; a first start keeps the setup message |
| `test_launcher_port_check_ignores_time_wait_but_not_a_listener` | Defect 5 |
| `test_db_outage_during_crawl_pauses_and_resumes_by_itself` | Outage during the crawl: pause, resume, every page once |
| `test_outage_during_audit_and_findings_matches_a_control_check` | Cut inside the findings transaction: rolled back, redone once, identical to a control check |
| `test_outage_while_reading_sitemaps_pauses_then_completes` | Outage during sitemap discovery |
| `test_connection_that_keeps_dropping_still_finishes_once` | Three outages in one check; no rapid loop |
| `test_connection_lost_again_while_an_outage_is_recorded` | Defect 6: lost again while the first outage is being written |
| `test_outage_record_is_written_whole_once_or_not_at_all` | Defect 6: an outage record is atomic and never doubled |
| `test_several_checks_paused_by_one_outage_each_resume_exactly_once` | Two checks, one outage |
| `test_one_worker_resumes_while_another_is_still_recovering` | Two workers, connections back at different times |
| `test_worker_restart_while_paused_resumes_from_the_checkpoint` | Worker dies while paused; takeover only once its status file is stale |
| `test_a_long_outage_does_not_cost_a_paused_check_an_attempt` | Defect 1 |
| `test_report_build_interrupted_by_an_outage_is_rebuilt_not_failed` | Half-written report removed, job queued again (not failed), rebuilt complete |
| `test_target_site_failures_never_pause_a_check` | 404s, refused connections and timeouts of a website never pause a check |
| `test_worker_starts_while_the_database_is_down_and_waits` | Worker started during an outage waits with backoff |
| `test_web_app_says_database_unavailable_and_shows_paused_checks` | 503s, the connection endpoint, a web-app restart during the outage; defect 3 |
| `test_live_stream_ends_when_its_database_connection_is_lost` | Defect 4 (server side) |

Result on the final tree: see §6.

## 5. Automated frontend tests

`web/src/__tests__/connection.test.tsx`, 12 tests: the connection store and its backoff; which failed requests count
as an outage; the banner's states (lost, past the window, restored); Live while paused (figures from the checkpoint,
never "Running", no Pause or Resume); Live with the connection fine; the stream re-opened after an outage; and a check
that finished while the stream was silent shown as finished after one refresh.

| Check | Result on the final tree |
|---|---|
| Vitest, whole web app | 16 files, 109 tests, all passed |
| TypeScript (`tsc --noEmit`) | no errors |
| ESLint | 0 errors, 225 warnings (the existing baseline the lint script allows; none added) |
| Production build | built; `web/dist` committed with it |

## 6. Full regression

| Suite | Result |
|---|---|
| Ruff on every changed Python file | passed |
| `tests/test_connection_recovery.py` | 22 passed. The outage-heavy six were also run 5 times in a row with three processes keeping the CPU busy: 5 of 5 passed |
| Full backend suite (`pytest`, every test module, Python 3.13, Linux) | **3190 passed, 0 failed, 0 skipped** in 29 min, on the product code of commit ff47ef4. Two tests changed after that run started (a wait instead of a fixed sleep in one connection test, a wait for the site switcher in `tests/test_e2e_routes.py`). Both were then run again: passed |
| CI (Linux 3.11 / 3.12 + web / 3.13, macOS 3.12, Windows 3.12, Ruff, Wheels) | All 7 jobs passed on cd59055 (run 52120455485), which has the same code as this report's commit: full suites on Linux 3.11, 3.12 and 3.13, macOS 3.12 and Windows 3.12, plus Ruff and Wheels. Earlier runs and what they found are in §3 |

## 7. Running them yourself

The backend tests need a PostgreSQL database they may use freely:

```bash
QC6_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:5432/qc6_test python -m pytest -q tests/test_connection_recovery.py
```

The real-app scenarios need a PostgreSQL server you may stop and start (never a shared or production one) and two
websites you may check repeatedly. The runs above used two static fixture sites served on this machine under `.test`
host names; any local test site works (`QC6_ALLOW_PRIVATE_TARGETS` is set by the script):

```bash
python scripts/connection_recovery_e2e.py --out out --data data --dsn postgresql://postgres@127.0.0.1:5441/qc6_conn --port 8095 --site http://good-site.test:8765 --site2 http://faulty-site.test:8765 --db-stop "pg_ctl -D /path/to/data -m immediate -w stop" --db-start "pg_ctl -D /path/to/data -w start" --scenario A,B,C,D,E
```

`out/results.json` holds every figure above; `out/shots/` holds the screenshots.

## 8. Not tested here, and known limits

| Item | Status |
|---|---|
| Real database outages on Windows and macOS | Not run on those systems by hand. The backend tests above (with real dropped connections through the relay) run in CI on Windows and macOS. |
| An outage longer than the 15-minute recovery window, on the real app | Not run (it would take over 15 minutes). The past-the-window behaviour is covered by `test_wait_for_db_keeps_paused_past_the_window_and_never_gives_up` and the banner test. |
| Workers on several computers sharing one database | Not run. Limit documented in DESIGN.md §9: such a check may be handed over once and cost one attempt. |
| Microsoft Excel | Not relevant to this feature; no Excel claim is made. |

## 9. Merging together with the E2E fixes (#156)

The E2E defect fixes (#156) touch the same code in three places, plus `web/dist`. #156 is now on main, and main has been
merged into this branch with the resolution below. It is the same one a trial merge had already passed. On the merged
tree: Ruff clean; 49 backend tests across the stream, launcher, connection-recovery, recovery, worker and other touched
modules passed; Vitest 117 of 117 passed. The full suites run in CI.

- `qc6/api/app.py`, the `finally` of `/api/v2/stream`. This PR checks `_listener_gone` but awaits `remove_listener`
  and `release` unshielded. When a browser closes a Live page, Starlette cancels the stream and those awaits are
  cancelled before they finish, so the connection is never given back (#156's D-05: ten closed Live pages exhaust the
  pool). Before this merge, this branch still had that leak. The merge keeps both changes:

  ```python
  with anyio.CancelScope(shield=True):
      if not _listener_gone(conn):
          await conn.remove_listener("qc6", on_msg)
          await pool.release(conn, timeout=10)
  ```

- `qc6/launcher.py`, `port_free`: both PRs make the same TIME_WAIT change (`SO_REUSEADDR` on POSIX). The merge keeps this PR's docstring.
- `web/src/views/Live.tsx`: this PR's outage condition, inside #156's `PageHeader` view, around the `ErrorBox`.
- `web/dist`: rebuilt from the merged source.
