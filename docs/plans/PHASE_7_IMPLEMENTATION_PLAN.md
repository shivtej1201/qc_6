# Phase 7: reliability and operations — Stage 0 findings and Stage 1 plan

**Status:** approved by the owner on 24 Dec 2026 with the recommended decisions (table at the end). Workstreams are
delivered one PR at a time, in order. P7.1: `docs/implementation/PHASE_7_1_FIX_DRAWER.md` (what changed against this
plan, and why). The Stage 0 findings below describe `main` at `62cc034`, before Phase 7. Since then PR #113 and
PR #114 have been merged (`main` `bb4a2b7`); neither touches the files of any Phase 7 workstream.

Evidence labels:
- **Verified**: checked on main `62cc034` on 24 Dec 2026, by code reading, a command run, or a live browser probe.
- **Unverified**: will only be known once it runs, for example the first Windows CI job.

## Stage 0: baseline

| Item | State |
|---|---|
| `main` | `62cc034` (Merge PR #111). Unchanged since the audit |
| PR #113 (Excel row writer) | Open, unmerged, head `f21d7f8`. Separate decision; Phase 7 does not touch its files |
| PR #114 (audit docs) | **Open, not merged**, head `8f89642`. Wheels passed; test job still running at the time of writing; macOS queued. The audit documents are on that branch, not on `main` |
| PR #72, issue #77 | Open. Not touched |
| Declared Python | `requires-python = ">=3.11"` (`pyproject.toml:9`). Both start scripts check `>= (3, 11)` |
| CI today | `ubuntu-latest` test + wheels, `macos-latest` test. All on Python 3.12 only. No Windows job. The `wheels` job already checks wheel availability for 3.11–3.13 on all three OSs |
| PostgreSQL | The README and launcher tell users to install PostgreSQL 16. CI uses 16 (Linux container, Homebrew) |

### Verification of each workstream against the code

**P7.1: drawer.** Verified, and the root cause is **more specific than the audit said**:
- The Problems fix drawer (`FixDrawer`, `web/src/views/Fixes.tsx:111-150`) does **not** use the shared `Drawer` component or its fixed `.drawer-layer`. It renders `.drawer-back` and `aside.drawer` straight into the view.
- Two `.drawer` rules apply to it, both in the `components` cascade layer:
  - `app.css:123` says `position: fixed`.
  - `components.css:88` says `position: absolute`, plus the `drawer-in` animation.

  `components.css` is imported later (`tailwind.css:12-13`), so it wins.
- Live probe, at 1024, 1440 and 390 px: `position: absolute`, `offsetParent` = `BODY`, not in a layer. The aside mixes properties from both rules (z-index 41 and 22 px padding from `app.css`; position and animation from `components.css`).
- **Effect 1: the overflow.** An absolutely positioned box is part of the page's scrollable area. While it is shifted 24 px right it widens the page, and the frame-by-frame measurements in the audit show exactly that.
- **Effect 2: a new defect found in this check.** On desktop, a mouse-wheel scroll over the dimmed backdrop scrolls the page *and the drawer with it*. The drawer ended at `top: −600 px` after one 600 px scroll, at 1440 and 1024. At 390 px the drawer covers the full width, so the wheel lands inside it.
- **Two entrance animations run at once.**
  - The CSS `drawer-in` animation: 24 px, 0.2 s.
  - The GSAP `slideIn()` tween (`motion.ts:74-80`): `x: 24`, 0.3 s, `power3.out`. GSAP loads lazily, so on a slow machine it can start late. That fits the longer overflow seen under CPU throttling.
- The other drawers (Tickets, Schedules) use the shared `Drawer` component inside the fixed layer and are **not** affected (fixed boxes don't widen the page).
- The audit's suggested fix (`overflow: hidden` on `.drawer-layer`) **would not fix the fix drawer on its own**, because the fix drawer isn't in that layer.

**P7.2: CI.** Verified:
- Only one file fails to parse on Python 3.11: `tests/test_phase345.py:220`, a nested same-quote f-string (3.12 syntax). Every `.py` file in `qc6/`, `engine/`, `tests/` and `scripts/` was parsed with Python 3.11.18.
- No 3.12-only standard-library calls were found (no `itertools.batched`, `typing.override` or `datetime.UTC`).
- Windows blockers in the **tests** (product code already handles Windows):
  - `os.kill(p.pid, signal.SIGKILL)` in 4 tests (`test_crash_resume.py:101`, `test_seo_extract.py:431`, `test_seo_relations.py:627`, `test_spider_recovery.py:72`). `signal.SIGKILL` doesn't exist on Windows, so this raises `AttributeError`.
  - `tests/test_recovery.py:104` sends SIGTERM to the test process itself. On Windows that **terminates pytest**.
  - Product code: `runner.py:511-520` already falls back to `signal.signal` on Windows, and `launcher.py:202` uses `CTRL_BREAK_EVENT`. `test_worker_supervision.py` already skips its POSIX-signal tests on Windows.
- **Unverified until the first run:** PostgreSQL setup on the Windows runner; temp-file cleanup while SQLite or log files are open (Windows can't delete open files); and Playwright tests on Windows. The tests use stand-in sites on 127.0.0.2–9; Windows treats all of 127/8 as loopback, so these should work.

**P7.3: backup.** Verified:
- Nothing exists. There is no `pg_dump` call, and nothing in the code locates PostgreSQL client tools.
- `qc6/admin.py` is the existing command-line admin entry point (`python -m qc6.admin ...`), so backup and restore subcommands fit there.
- What must be saved:
  - **PostgreSQL.**
  - **`QC6_DATA_DIR`:**
    - each check's SQLite files in `runs/<id>/`, kept in WAL mode with `-wal`/`-shm` files;
    - `facts/`, `package/` and `reports/` folders;
    - `objects/` (screenshots).
  - **`secret.key`** (`launcher.py:84-98`). It decrypts site passwords and sign-in tokens (`site_access.py`: AES-256-GCM, older Fernet).
- The 10K check's data folder is 363 MB.
- Schema version is tracked in `schema_migrations`, with 33 migrations so far.

**P7.4: logging.** Verified:
- `logging.basicConfig` sends output to the console only (`runner.py:596`). The launcher uses `say()`, also console only. uvicorn uses its own console log config. No file handler exists.
- Crawl failures (`runner.py:433`), report failures (`report_centre` logger), scheduler failures (`runner.py:552`) and API 500s (`app.py:182,191`) are already logged, but only to the console.
- `qc6/logs.py` already adds request ids.
- There is no redaction filter. `settings.clean_dsn` only cleans the DSN.

**P7.5: health.** Verified:
- Existing: `GET /api/v2/worker` (signed-in users; worker alive + queue length) and `/metrics` (localhost or token).
- Worker liveness comes from `workers.last_seen`, quiet after 45 s (`runner.py:55`).
- Both schedulers tick **inside the worker** (`runner.py:540-560`). Their last tick time is held only in worker memory, so the API process can't read it today.
- Migration state can be computed: files in `qc6/db/migrations` minus `schema_migrations`.

**P7.6: rule tests.** Verified: 50 of 199 rule codes are named in no test (same list as the audit). By severity:
- 1 critical: `PAGE_SERVER_ERROR`.
- 8 high: `PAGE_CLIENT_ERROR`, `PAGE_UNREACHABLE`, `PAGE_EMPTY`, `PAGE_TOO_LARGE_TO_AUDIT`, `REDIRECT_LOOP`, `NOINDEX_IN_SITEMAP`, `SITEMAP_UNAVAILABLE`, `SITEMAP_TOO_LARGE`.
- 21 medium, 20 low.

How they are produced and tested today:
- Most come from the V5 page audit, mapped through `qc6/domain/v5_map.py` (for example `SOURCE_SERVER_ERROR` → `PAGE_SERVER_ERROR` at `v5_map.py:43` and `coverage.py:231`). The HTTP status is recorded as the finding's value (`coverage.py:269`).
- `tests/spider_site.py` serves any status, headers and body per path, so 5xx pages, redirect loops and bad sitemaps can be added without new infrastructure.

### Files each workstream touches (overlap)

| File | 7.1 | 7.2 | 7.3 | 7.4 | 7.5 | 7.6 |
|---|---|---|---|---|---|---|
| `web/src/views/Fixes.tsx`, `web/src/styles/*.css`, `web/dist/*` | ● | | | | | |
| `tests/test_e2e_ui.py` (+ new `tests/test_e2e_drawers.py`) | ● | | | | | |
| `.github/workflows/ci.yml` | | ● | (○ pg client check) | | | |
| `tests/test_phase345.py`, 4 kill tests, `test_recovery.py` | | ● | | | | |
| `qc6/admin.py`, new `qc6/backup.py`, README | | | ● | ○ | ○ | |
| new `qc6/logsetup.py`, `qc6/launcher.py`, `qc6/workers/runner.py`, `qc6/db/migrate.py` | | | | ● | ○ | |
| `qc6/api/app.py`, new `qc6/health.py` | | | | ○ | ● | |
| new `tests/test_rules_*.py`, `tests/spider_site.py` | | | | | | ● |

● = main change; ○ = small touch.

Overlaps:
- 7.4 and 7.5 both touch `launcher.py`, `runner.py` and `app.py`.
- 7.3 and 7.4 both touch the README and `admin.py`.

The approved order (7.1 → 7.6, one at a time) avoids conflicts. **7.2 should land before 7.3–7.5**, so that backup, logging and health are tested on Windows from their first PR.

---

## Stage 1: implementation plans

Rules for every PR:
- One branch and one PR per workstream, from current `main`.
- Full suite, Vitest, type-check and build run on the exact final commit.
- Rollback is `git revert` of the merge commit unless stated otherwise.
- No migration, dependency upgrade, scoring change or crawler change.
- Compression stays off. PR #113 is untouched.

### P7.1 Fix drawer: no sideways scroll, no drifting

**Branch:** `fix/p7-1-fix-drawer`

**Changes (smallest that removes the cause):**
1. **`Fixes.tsx`:** wrap the fix drawer's backdrop and panel in the same fixed `div.drawer-layer` the shared `Drawer` uses, and render it into `document.body` with a portal, as `Drawer` does. Being fixed takes the panel out of the page's scrollable area, which fixes both the overflow and the drift.
   - Focus handling, Escape, the close button, `aria-modal` and `aria-labelledby` stay as they are.
   - **Not** migrating it to the shared `Drawer`: that would change its markup, focus trap and inert behaviour. It could be a later, separate change.
2. **`components.css`:** add `overflow: hidden` to `.drawer-layer`. It clips only the layer's own children, which are already viewport-sized, so no legitimate page overflow is hidden; the drawer body keeps its own `overflow-y: auto`.
3. **One entrance animation instead of two:** keep the CSS `drawer-in` (24 px slide + fade, 0.2 s; works without GSAP, and the global reduced-motion rule at `app.css:521` turns it off), and remove the duplicate GSAP `slideIn` call on the panel. The backdrop fade stays. Owner decision **D1**.
4. **Legacy rule:** remove the duplicate legacy `.drawer` / `.drawer-back` rule in `app.css:122-124` (TD-08). Move the properties the fix drawer actually needs (22 px padding, 4 px gap, `overflow-y: auto`) to a `.drawer.fix-drawer` modifier, so its look is unchanged (checked with before/after screenshots).
5. Rebuild `web/dist`.

**Tests:**
- **New `tests/test_e2e_drawers.py`:** for the fix drawer, the ticket drawer and the schedule drawer.
  - At 320, 390, 768, 1024 and 1440 px, with normal CPU and 6× throttling (`Emulation.setCPUThrottlingRate`), sample `scrollWidth − clientWidth` on every animation frame for 1 s after the click. It must be 0 in every frame.
  - After a 600 px wheel scroll over the backdrop, the panel's `top` must still be 0.
  - With reduced motion: no animation, panel in place immediately.
  - Focus on open, Escape closes, focus returns to the row.
- **Existing tests:**
  - `test_every_screen_is_responsive`: kept, its 400 ms sample unchanged and still strict. Run 10 times in a row under throttling.
  - Vitest drawer primitive tests: unchanged.
- **Screenshots:** before and after at 1440, 1024 and 390 px (drawer closed, opening, open).

**Risk:** low.
- The shadow or focus ring could be clipped by the layer; checked in screenshots.
- The portal changes DOM order; checked by the focus tests.

**Rollback:** revert the PR. CSS and component only, no data.

**Acceptance:**
- 0 px overflow in every sampled frame, all widths, both CPU rates, all three drawers.
- The drawer never moves with the page.
- No visual or accessibility change other than the removed duplicate animation.
- macOS CI green on the PR (if a runner is available; if not, reported as such).

**Measurements:** max overflow and last overflowing frame, before and after (the before numbers are already in the audit).

### P7.2 Cross-platform CI

**Branch:** `ci/p7-2-cross-platform`

**Changes:**
1. **Python 3.11 fix:** `tests/test_phase345.py:220`, change the inner quotes (`'Product'`). No assertion changes.
2. **Portable process kill:** in the 4 kill tests, `os.kill(p.pid, signal.SIGKILL)` becomes `p.kill()`. That is SIGKILL on POSIX and TerminateProcess on Windows, so the test keeps its meaning (no cleanup, no final save).
3. **`tests/test_recovery.py`:** skip on Windows (`os.name == "nt"`), with the reason given; its POSIX test is unchanged. On Windows the shutdown path is a real Ctrl+Break, already covered by `launcher.stop()`.
4. **`ci.yml`:**
   - **`test`:** a matrix of Python 3.11, 3.12 and 3.13 on `ubuntu-latest`.
     - Full suite on all three.
     - Web build, Vitest and Lighthouse only on 3.12, to save time; the web build doesn't depend on Python.
     - `fail-fast: false`.
   - **New `windows`:** `windows-latest`, Python 3.12, owner decision **D2**.
     - PostgreSQL: the runner image's preinstalled PostgreSQL, started with `pg_ctl` (no third-party action). If its version is below 16, that is reported, and the owner chooses between installing 16 and accepting the image version.
     - Then `pip install -r requirements.txt`, `playwright install chromium`, and the full `pytest`.
   - **`macos`:** unchanged (3.12). It is often cancelled for lack of a runner; per the standing rule, reported, not retried in a loop.
5. **Windows failures:** the first Windows run is a **discovery run** on the draft PR. Every failure is classified:
   - (a) test portability: fixed in this PR, e.g. closing files before temp cleanup;
   - (b) a real product bug on Windows: reported, then fixed in this PR only if small and approved, otherwise a separate issue;
   - (c) runner environment.

   Nothing is skipped silently. Every Windows skip has a reason and appears in the report.

**Not changing:** the minimum Python (stays 3.11) and the dependency versions. If 3.11 fails because of a dependency, the plan stops and reports it.

**Risk:** medium; it depends on what the discovery run shows. CI time goes up (about 3 extra runner jobs per push).

**Rollback:** revert. CI and test files only.

**Acceptance:**
- Green on Linux 3.11, 3.12 and 3.13, and on Windows 3.12.
- macOS green when a runner is available.
- Each job name says what it covers.
- A list of every test skipped on Windows, with reasons.

**Measurements:** job duration per platform.

### P7.3 Backup and restore

**Branch:** `ops/p7-3-backup-restore`

**Safe restore behaviour (defined before any code):**
1. Restore **never** writes into a database or data folder that already holds QC data, unless `--replace` is given **and** confirmed interactively by typing the database name. Scripts use `--replace --yes`.
2. Even with `--replace`, nothing is deleted:
   - The backup is restored into a **new staging database** (`<db>_restore_<ts>`) and a staging data folder, and checked there.
   - Only then are they swapped in by renaming. The old ones are **kept** as `<db>_before_restore_<ts>` and `<data>.before-restore-<ts>`, and the command prints how to remove or recover them.
   - This needs the database user to be allowed to create databases. The local install's user is (`postgres`, or the Homebrew user). If it isn't, restore works only into an empty target and says so. Owner decision **D3c**.
3. QC must be stopped during a restore. The command refuses if the API port answers or a worker was seen within 45 s.

**Backup format:** `qc6-backup-<YYYYmmdd-HHMMSS>.qc6backup`, a ZIP64 archive containing:

| Entry | Content |
|---|---|
| `manifest.json` | `format: 1`; created time (UTC); QC version; last applied migration; PostgreSQL server and `pg_dump` versions; OS; row counts per table; SHA-256 and size of every entry; options used |
| `db.dump` | `pg_dump -Fc --no-owner --no-acl` (one consistent snapshot) |
| `data/runs/<id>/*.db` | Each SQLite file copied with SQLite's **online backup API**, so the WAL is folded in and nothing is half-written; `-wal` and `-shm` files are not copied |
| `data/{facts,package,reports,objects}/…` | Plain copies |
| `secret.key` | See decision **D3a** |

**Commands** (in `qc6/admin.py`; logic in a new `qc6/backup.py`):

```
python -m qc6.admin backup [--out DIR] [--no-reports]
python -m qc6.admin verify-backup FILE
python -m qc6.admin restore FILE [--replace [--yes]] [--key-file PATH]
```

**Backup steps:**
1. Refuse if any check is `running` or `pausing`, with a message to pause or wait (decision **D3b**).
2. Locate `pg_dump`. Order: `QC6_PG_BIN`, then `PATH`, then the usual install folders: Windows `Program Files\PostgreSQL\<v>\bin`, Homebrew `postgresql@16`, Postgres.app, `/usr/lib/postgresql/<v>/bin`. Check that its major version is ≥ the server's.
3. Dump, copy, hash, and write the manifest last.
4. Write to `*.partial`, `fsync`, then rename, so an interrupted backup never looks complete.
5. Print the size, file path and a one-line restore command.

**Restore steps:**
1. Verify: manifest format known; every entry's SHA-256 matches; the backup's migration ≤ this code's latest. A **newer** backup is refused ("update QC first").
2. Restore into the staging database (`pg_restore --no-owner`) and the staging folder.
3. Run migrations (brings an older backup up to date).
4. **Validate before the swap:**
   - row counts equal the manifest;
   - every SQLite file passes `PRAGMA quick_check`;
   - if encrypted values exist, one is decrypted with the key to prove the key matches.
5. Swap (rename), or write directly into an empty target.
6. Print what was restored and where the old copies are.

Any failure before the swap removes the staging copies, and nothing else has changed. A failure during the swap renames back automatically. A manual recovery section in the README covers the rest.

**Tests (new `tests/test_backup.py`):**
- **Round trip:** a site, a small crawl on `spider_site`, a report ZIP and an encrypted site password. Back up, restore into a new database and data folder, then compare:
  - row counts and per-table checksums;
  - SQLite query results;
  - the report file hash;
  - the decrypted password.
- **Bad backups:** each of the following must fail with a clear message and **no change**:
  - one byte flipped in `db.dump`;
  - a truncated archive;
  - a `.partial` file;
  - a manifest from a newer format;
  - a backup from newer migrations;
  - the wrong key.
- **Protecting existing data:**
  - Non-empty target without `--replace`: refused, target unchanged.
  - With `--replace --yes`: the old database and folder are preserved under their `before_restore` names.
  - Backup while a check is running: refused.
  - Restore while QC is running: refused.
- **Paths:** Windows-style folders with spaces and `#`. These run on all three OSs once P7.2 is in.

**Docs:** a README section "Back up and restore" for Windows, macOS and Linux, including recovery from a failed restore.

**Risk:** medium.
- `pg_dump` / `pg_restore` version mismatch: checked up front with a plain message.
- Large data folders: streamed, never loaded into memory. Measured on the 10K data (363 MB).

**Rollback:** revert. It is a new command only: no schema change, and nothing runs automatically.

**Acceptance:** exactly the four criteria in the brief, each tested:
- restore into a clean environment works;
- records and crawl data are verified;
- invalid backups fail safely;
- existing data is never silently overwritten.

**Measurements:** backup and restore time and size for the 10K data, and peak memory.

### P7.4 Persistent application logging

**Branch:** `ops/p7-4-persistent-logs`

**Changes:**
1. **New `qc6/logsetup.py`:** `configure(role)` adds a `RotatingFileHandler` to the root logger.
   - Called by the launcher (`role="launcher"`), the API at start-up (`"api"`) and the worker (`"worker"`, replacing the bare `basicConfig` at `runner.py:596`; console output stays the same).
   - **One file per process:** `launcher.log`, `api.log`, `worker.log`. When several workers run, the file name carries the worker id.
   - Windows can't rename a log file another process holds open, so processes never share a file. That keeps rotation safe on Windows.
   - Defaults: 5 MB × 5 files per process (≤ 90 MB in total), UTF-8.
2. **Settings:**
   - `QC6_LOG_DIR` (default `<QC6_DATA_DIR>/logs`), `QC6_LOG_MAX_MB`, `QC6_LOG_BACKUPS`.
   - `QC6_LOG_FILE=off` to disable.
   - `QC6_LOG` keeps setting the level.
3. **Redaction filter** on **all** handlers, console included:
   - masks DSN passwords (`scheme://user:***@`), `Authorization`/`Bearer` values, and `password=` / `token=` / `secret=` / `api_key=` pairs;
   - masks the exact values of `QC6_SECRET_KEY`, `QC6_DB_PASSWORD`, `QC6_SMTP_PASSWORD` and `QC6_METRICS_TOKEN`, and any setting marked secret in `runtime_config`.
4. **Events added:**
   - start-up: version, Python, OS, data folder, port. In the local file only, never over HTTP.
   - migrations applied or failed (`migrate.py`);
   - clean shutdown;
   - worker crash and restart, and the "gave up" message (the supervisor's `say()` also goes to `launcher.log`);
   - uncaught exceptions (`sys.excepthook`, `threading.excepthook`);
   - hard crashes through `faulthandler` into `crash.log`.

   uvicorn errors go to `api.log`. **Access lines** are not written to file unless `QC6_LOG_ACCESS=on` (size).
5. README "Logs" section: where the files are and what they never contain.

**Tests (new `tests/test_logsetup.py`):**
- Rotation at a small size, with backups kept and the count capped.
- Two processes writing their own files at the same time (no `PermissionError` on Windows CI).
- Redaction: each secret form, through console and file.
- A worker killed with `kill -9` (or `p.kill()`): its last line and the supervisor's restart line are on disk afterwards.
- `QC6_LOG_FILE=off` writes nothing.
- An unwritable log folder: QC still starts and prints one warning to the console.

**Risk:** low.
- Disk use: capped.
- Performance: file writes on a hot path. Logging per page doesn't exist today (only per run and per error), so it should be negligible; this is measured, not assumed.

**Rollback:** `QC6_LOG_FILE=off`, or revert.

**Acceptance:**
- Logs survive a restart, and a crash trace is readable after the window is closed.
- Rotation is safe on all three OSs.
- No secret appears in any log, by test.
- 10K crawl throughput, logs on vs off, over 3 alternating rounds: difference within run-to-run noise, reported with the numbers.

**Measurements:**
- 10K crawl pages/s, CPU, peak memory, logs on vs off;
- start-up and shutdown time;
- log size after a 10K check.

### P7.5 Health endpoints

**Branch:** `ops/p7-5-health`

**Endpoints** (new `qc6/health.py`; routes in `app.py`). All go through the existing Host and Origin checks.

| Route | Auth | Answers |
|---|---|---|
| `GET /api/v2/health/live` | none | `200 {"status":"ok"}` if the process answers. No database access |
| `GET /api/v2/health/ready` | none | `200` when the **required** components are OK, `503` otherwise. Body: `{"status":"ready" or "not_ready" or "degraded", "components":{name: state}}`. Names and states only |
| `GET /api/v2/health` | signed-in member (dev mode: open, as today) | Per component: state, a plain reason, the time checked, and short figures (pending migrations, worker last seen in seconds, free disk in GB). No paths, DSNs, hostnames or versions |

**Components:**

| Component | Required? | Check | Timeout |
|---|---|---|---|
| database | yes | `SELECT 1` on the pool | 1 s |
| migrations | yes | migration files minus `schema_migrations` = 0 | (in the database check) |
| storage | yes | data folder writable (temp file create and delete); free space ≥ 1 GB; `degraded` below 5 GB | 0.5 s |
| worker | **no**: QC still serves results without one | `workers.last_seen` within 45 s | (in the database check) |
| scheduler | no | Runs inside the worker. Without a migration it can only be reported as "follows the worker", plus the time of the last schedule-started check from `runs` (decision **D5c**) | — |
| working files | no | For each `running` check: its `coverage.db` opens read-only | 0.5 s |

Behaviour:
- Overall `ready` means every required component is OK.
- `degraded` (still `200`) means a required component is OK but low on disk, or an optional component (worker, scheduler, working files) failed.
- `not_ready` (`503`) means any required component failed.

So a stopped worker never marks the database or storage unavailable. Results are cached for 2 s so frequent polling stays cheap. Total time is capped at about 1.5 s.

**Launcher (optional, decision D5b):** wait for `/health/ready` instead of only the open port before opening the browser, with a plain message naming the failing component.

**Tests (new `tests/test_health.py`):**
- Each component failing on its own: database unreachable (pool pointed at a closed port), pending migration, data folder read-only, worker stale, working file missing. Check the right overall status and that the other components stay `ok`.
- Live returns 200 without a database.
- No path, DSN, hostname or version appears in any response (asserted on the JSON text).
- A foreign Host header gets 400.
- The detail endpoint refuses unauthenticated requests in local-auth mode.
- Response time < 1.5 s with the database down (timeout honoured).

**Risk:** low. New routes only.

**Rollback:** revert.

**Acceptance:**
- States match reality in each failure test.
- An optional failure doesn't fail readiness.
- Live < 50 ms; ready < 1.5 s worst case.
- No sensitive detail in any response.

### P7.6 SEO rule test coverage

**Branch:** `test/p7-6-rule-coverage`, possibly split into two PRs (decision **D6a**).

**Batch 1 (18 rules):**
- **Critical and high (9):** `PAGE_SERVER_ERROR`, `PAGE_CLIENT_ERROR`, `PAGE_UNREACHABLE`, `REDIRECT_LOOP`, `PAGE_EMPTY`, `PAGE_TOO_LARGE_TO_AUDIT`, `NOINDEX_IN_SITEMAP`, `SITEMAP_UNAVAILABLE`, `SITEMAP_TOO_LARGE`.
- **Canonical and indexability (5):** `CANONICAL_ELSEWHERE`, `CANONICAL_OUTSIDE_HEAD`, `PAGE_NOFOLLOW`, `SITEMAP_URL_BLOCKED_BY_ROBOTS`, `SITEMAP_URL_REDIRECTS`.
- **Structured data (4):** `SCHEMA_JSON_INVALID`, `SCHEMA_MISSING`, `PRODUCT_NAME_MISSING`, `PRODUCT_CURRENCY_MISSING`.

**Batch 2 (the other 32):** links, content, hreflang, sitemap lastmod and URL-shape rules.

**For each rule, three test layers:**
1. **Unit:** the producing function or the V5-code mapping (`v5_map.resolve`). Covers the positive case, the negative case and boundaries. Examples for `PAGE_SERVER_ERROR`:
   - 500, 503 and 599 raise it;
   - 499 gives `PAGE_CLIENT_ERROR`, not this rule;
   - 200 gives nothing;
   - no status at all gives `PAGE_UNREACHABLE`.
2. **Through a real check:** a `spider_site` page that must raise the rule, plus a near-miss page that must not (false-positive guard). It also checks the **evidence**: the affected URL, the recorded value (for example the HTTP status, `coverage.py:269`) and the example page.
3. **Catalogue contract:** severity, scope and dimension asserted against `RULES` (a deliberate tripwire: a change shows up in review), and the fix identity stays the same across two checks.

   Historical compatibility: the rule's V5 source codes still resolve to it, so fixes created by older versions keep matching.

**Meta-test:** every code in `RULES` must be named in at least one test. Batch-2 codes are listed in an explicit allowlist in the test, which shrinks to empty when batch 2 lands. No rule can silently lose coverage afterwards.

**If a test exposes a real rule bug:** this PR does **not** change rule behaviour. The test is recorded as `xfail(strict=True)` with the bug described, and the bug is reported for a separate decision. A strict xfail fails the build as soon as the behaviour changes, so nothing is hidden. Owner decision **D6b**.

**Risk:** low. Tests only, plus fixture pages.

**Rollback:** revert.

**Acceptance:**
- The 18 batch-1 rules each have a positive, a negative, a boundary or malformed case, an evidence check and a catalogue check.
- The meta-test passes, with the allowlist holding exactly the batch-2 codes.
- No change to `qc6/domain/rules.py`, `score.py` or any producer.

---

## Measurements plan (10K only)

Measured on the existing 10K fixture (`p31perf`), as alternating before/after rounds, with medians and ranges reported:

| Workstream | What is measured |
|---|---|
| P7.1 | Drawer overflow per frame (already measured for "before") |
| P7.3 | Backup and restore time, size, peak memory |
| P7.4 | Crawl pages/s, CPU, peak memory, logs on vs off (3 rounds each); start-up and shutdown time |
| P7.5 | Endpoint latency, healthy and failing |

Other workstreams have nothing to measure beyond CI duration. No benchmark above 10K.

## Decisions for the owner

| ID | Decision | Recommendation |
|---|---|---|
| D1 | P7.1: remove the duplicate GSAP slide on the fix drawer, keeping the CSS one | Yes |
| D1b | P7.1: also stop the page behind a drawer from scrolling (a behaviour change) | No, not in this phase. The drawer stops drifting either way |
| D2 | P7.2: Windows Python version, and whether the Windows job is **required** from day one | 3.12; advisory for the first PR, then required once green |
| D2b | P7.2: add Python 3.13 to the matrix | Yes; the wheels job already covers it |
| D3a | P7.3: `secret.key` in the backup | Separate `<backup>.key` file next to the backup by default (a backup alone doesn't expose saved passwords). `--include-key` puts it inside |
| D3b | P7.3: backup while a check runs | Refuse, with a message |
| D3c | P7.3: restore with `--replace` uses staging + rename (needs create-database permission) | Yes; empty-target-only as the fallback |
| D3d | P7.3: rely on `pg_dump` / `pg_restore` (shipped with every PostgreSQL install), not a custom export | Yes |
| D4 | P7.4: file logs on by default, in `<data>/logs`, 5 MB × 5 per process, no access lines | Yes |
| D5a | P7.5: component detail for signed-in members only | Yes |
| D5b | P7.5: launcher waits on readiness before opening the browser | Yes |
| D5c | P7.5: scheduler health without a migration (follows the worker), or a migration recording the last tick | No migration |
| D6a | P7.6: batch 2 as a second PR | Yes |
| D6b | P7.6: strict `xfail` for a rule bug found by a test (reported, behaviour unchanged) | Yes |
| D7 | Where this plan lives: added to PR #114, or committed with the P7.1 PR as `docs/plans/PHASE_7_IMPLEMENTATION_PLAN.md` | With P7.1 |
