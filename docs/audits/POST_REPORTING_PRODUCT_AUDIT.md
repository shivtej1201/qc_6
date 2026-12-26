# CrawlPulse QC V6: post-reporting product and engineering audit

Audit only. No code, test, schema, setting or UI was changed. Branch `audit/post-reporting-product` adds four
documents to `main` at **`62cc034`** (verified against `origin/main` on 24 Dec 2026):
- this one;
- `docs/roadmaps/POST_REPORTING_DEVELOPMENT_ROADMAP.md`;
- `docs/audits/PRODUCT_FEATURE_COMPLETENESS_MATRIX.md`;
- `docs/audits/TECHNICAL_DEBT_REGISTER.md`.

PR #113 (Excel write path) is separate and unmerged. Nothing from it is in this tree, and nothing here duplicates it.

**Evidence labels.**
- **Measured**: run here, numbers given.
- **Tested**: a named test in the suite shows it.
- **Seen in code**: file and line given.
- **Unverified**: needs a person, another OS, a real external service or a larger crawl than the approved 10K.

**Environment.** Linux container, 4 vCPU; Python 3.13; PostgreSQL 16 on 127.0.0.1:5440; Chromium headless
(Playwright); LibreOffice 24.2.

**The 10K check.** A copy (`auditapp`) of the benchmark database: one site, check #1, 10,000 pages, 429,970 links,
180,160 findings, 10,197 fixes. Its data folder was copied, so the benchmark data stayed untouched. The fixture site
is uniform: every page returns 200 and is indexable, with one template and no images. It can't show redirects,
failures or image findings, so those rest on the tests.

## 0. Baseline and what was run

| Item | Result |
|---|---|
| main | `62cc034` (Merge PR #111). Open PRs: #113 (Excel write path, under review), #72 (U-Reports, kept open by owner) |
| Open issue | #77: extraction memory, +37 MB at 10K. Still valid: `qc6/workers/coverage.py:165` keeps `pchk["el"]` for every page in `self.page_checks` (line 177) for the whole check |
| Backend suite | **2,094 passed, 0 failed** (26:08) on `main` + PR #113 merged locally (`a3cd318`). That is main's 2,070 tests plus PR #113's 24. CI's Linux `test` job passed on `62cc034` (push) |
| Frontend | Vitest 79/79, `tsc` OK, `vite build` byte-identical to the committed `web/dist` (on the same merged tree) |
| Live sweep | Every navigation route plus page detail (28 routes) at 1440, 1024 and 390 px on the 10K check with a real worker running: see §6 |
| CI history (main, push) | Linux `test` and `wheels` passed on every merge since `887fdfd`. macOS: passed on `8a4ebd7`, `28f747d`, `d7a8151`. Failed on `28432ea` (fix-drawer overflow, §6.2). Cancelled (no runner) on `62cc034` and `5e78174` |
| Dependency scan | `pip-audit` (PyPI advisory data, pinned `requirements.txt`, `--no-deps`); `npm audit` on `web/package-lock.json`. See §9 |

**Overall maturity:**
- The core loop works end to end on the 10K check and is well tested: add a site, crawl, see problems, fix,
  verify, report.
- No P0 was found: no data corruption, no exploitable vulnerability and no broken core function. §10 lists the P0
  candidates considered and why each was ruled out.
- The gaps are in operations around the product: backup and restore, persistent logs, and OS/Python coverage in CI.
- Other gaps: unverified compatibility (Excel, Windows), thin tests on a quarter of the rule codes, a CI-reddening UI
  flake, and a handful of features whose backend exists without a way in from the UI.

## 1. Repository and architecture

| Layer | Where | Size (Measured: `wc -l`) | Notes |
|---|---|---|---|
| HTTP API | `qc6/api/app.py` | 4,015 lines, **167 routes** in one module (sites 78, runs 26, auth 13, lists 11, fixes 7, schedules 5, briefs 5, …) | Middleware: `csrf_guard` (`app.py:74`), `host_origin_guard` (`:84`), `security_headers` (`:98`) |
| Services / repositories | `qc6/services.py`, `qc6/repo/*` (17 files, 1,381 lines) | | SQL lives in both `repo/` and feature modules (`internal_tickets.py`, `inventory.py`, `report_centre.py` …). There is no single data-access layer (TD-03) |
| Domain | `qc6/domain/*` (1,946 lines): 199 rules (`rules.py`), score (`score.py`), fixes, templates, V5 map | | Score weights `score.py:11` = Technical 0.35, Links 0.25, Content 0.20, Performance 0.10, Security 0.10. `experience` rules fold into Performance (`:12`). **Unchanged by this audit** |
| Worker | `qc6/workers/runner.py` (597): claim with `FOR UPDATE SKIP LOCKED`, heartbeat 15 s, stale 90 s, max 3 attempts, worker-quiet 45 s; stages coverage → JS → visits → extras → journeys | | One worker process runs one check at a time plus the report loop (`runner.py:520-534`) in the same event loop; CPU-heavy steps use `asyncio.to_thread` |
| Crawl engine | `engine/qcv5/*` (36 files, 11,422 lines; `on_page_audit_engine.py` 4,508) | | The V5 engine, writing a per-check SQLite file (`<data>/runs/<id>/coverage.db`, WAL) |
| Launcher | `qc6/launcher.py`; `start.sh`, `start.command`, `start.bat` | | Finds PostgreSQL, data folder and key, runs migrations, and supervises the worker: restart backoff 1/2/5/10/30 s, gives up after 5 crashes in 60 s (`launcher.py:120-207`). Then runs uvicorn on 127.0.0.1 |
| Frontend | `web/src` (79 files, 11,241 lines; 40 views) | | React 18.3, hash router (`main.tsx:389`), TanStack Query behind a `useLoad` hook (68 uses), one `api.ts` (578 lines). 26 navigation entries in 7 groups (`main.tsx:70-104`) |
| Migrations | `qc6/db/migrations/001…033` | 33 SQL files, additive | Applied by `qc6.db.migrate` at every start |

**PostgreSQL vs SQLite.**
- PostgreSQL holds workspaces, members, sites, runs, pages, findings, fixes, tickets, reports, schedules, settings,
  the audit log and run events.
- Each check's crawl detail lives in SQLite: `coverage.db` (URL results, links, resources) and `page_analysis.db`,
  plus `facts/` (Parquet/DuckDB) and `reports/`.
- The Data explorer reads the SQLite file read-only, with an authorizer (`qc6/data_explorer.py:1-10`).
- Retention removes working files of older checks and keeps their report ZIP (`runner.prune` → `qc6/retention.py`).

**API ↔ frontend contract (Measured, script over `app.py` and `web/src`).**
- Every path the frontend builds has a backend route. In the live sweep, 0 API calls failed.
- Five routes have no reference in `web/src`:
  - `/api/v2/feed/{token}/{name}.csv`: Looker Studio / Sheets, by design.
  - `/metrics`: operations, by design.
  - `/api/v2/reports/{id}/download`: the URL is returned by the API (`app.py:2882`), so this one is fine.
  - `/api/v2/runs/{id}/package.zip`: legacy V5 path, documented (Phase 4 F12).
  - **`/api/v2/runs/{id}/seo/page-report.{pdf,html}`** (`app.py:3722`, tested in `tests/test_pdf_reports.py:204` and
    `tests/test_seo_report.py:150`). It has **no way in from the UI and never had one**: `git log -S` over `web/src`
    finds no reference. The Phase 4 audit's "page detail" entry for it was wrong (A-04).

**Duplication and inconsistency (Seen in code):**
- **Two schedulers** (A-05):
  - `qc6/scheduler.py:64` `tick` fires `sites.settings.check_schedule` and journey schedules. It can be set through
    `PATCH /sites/{id}` (`app.py:389,425`) but no screen sets it.
  - `qc6/schedules.py` fires the `check_schedules` table, which is what the Schedules screen manages.
  - Both are ticked every minute by the worker (`runner.py:549, 556-560`).
- **A hard-coded `Asia/Kolkata` default time zone** in 7 modules: `scheduler.py`, `schedules.py`, `services.py`,
  `ops_ticket.py`, `workers/journey.py`, `workers/visit.py`, and migration `022`. Elsewhere this is a local-first
  surprise (A-06).
- **Two `.drawer` rule sets.** `web/src/styles/app.css:122-123` (fixed) and `components.css:86-96` (absolute, animated)
  both sit in the `components` layer (`tailwind.css:12-13`). Which one applies depends on import order (TD-08).
- **Report writers.** Seven Excel writers (`workbook.py`, `smt_report.py`, `export.py`, `host_audit.py`,
  `seo_report_render.py`, `internal_tickets.py`, `engine/qcv5/reports/on_page_csv_packager.py`) share
  `qc6/xlsx_style.py` since Phase 3.3. Further consolidation is not needed (no finding).
- **Static analysis.** `pyflakes` on `qc6` and `engine`: 81 warnings (60 unused imports, 4 unused locals, 16
  star-import notes, 1 f-string without placeholders). CI runs no linter (TD-05).

**Configuration.**
- 78 `QC6_*` names are read in code. 10 of them appear in no document: `QC6_DB_HOST`, `QC6_DB_NAME`, `QC6_DB_PORT`,
  `QC6_LOG`, `QC6_NO_BROWSER`, `QC6_OWNER_EMAIL`, `QC6_OWNER_NAME`, `QC6_PORT`, `QC6_SMTP_STARTTLS`, `QC6_WORKSPACE`.
- The Excel settings (`QC6_XLSX_LINK_MAX_ROWS`, `QC6_XLSX_COMPACT`) are still environment-only, not in the runtime
  server settings (Phase 4 F9, still open).

## 2. Product functionality

The full classification is in `PRODUCT_FEATURE_COMPLETENESS_MATRIX.md` (40 features).

| Classification | Count |
|---|---|
| Complete and verified (tested + live on 10K) | 22 |
| Complete and tested; live check limited by the uniform fixture | 2 (Image audit: 0 images; Health and trends: one check) |
| Implemented but incomplete | 1 (Reports / Report Centre lack the SEO PDFs; label mismatch) |
| Implemented but unreliable | 1 (Problems: fix drawer overflows sideways during its animation; CI flake. Data correct) |
| UI exists, backend missing | **0** (contract scan and sweep) |
| Backend exists, UI missing | 2 (page SEO report; site `check_schedule`), plus legacy `package.zip` by design |
| Not implemented | 3 (backup and restore; persistent app logs or a diagnostics bundle; a health/readiness endpoint) |
| Requires additional testing | 9 (Schedules: 3 tests, no time-zone or DST test; Compare: needs a second check; Technical SEO: 50 rule codes not named in tests; Performance: needs real-browser visits; Excel workbooks: Microsoft Excel; Email: real SMTP; Connections: real providers; Search growth: Google credentials; Log files: 2 tests) |

Windows is a platform gap, not a feature row (§7).

## 3. Crawl intelligence and reliability

| Area | Evidence | Status |
|---|---|---|
| Interruption, worker crash, restart | `tests/test_crash_resume.py` (SIGKILL mid-crawl gives the same findings, fixes, pages and score as an uninterrupted check), `test_recovery.py`, `test_pause_resume.py`, `test_spider_recovery.py` (no duplicate rows, finished pages not fetched again, limit holds), `test_worker_supervision.py` (8 tests: the launcher restarts a killed worker). All passed in the full run | Tested |
| Graceful shutdown | SIGTERM to an idle worker: "stopping … handing check None back to the queue", stopped in 0.24 s (Measured, `sweep/worker.log`). With a check in hand it is set to `pausing` and re-queued (`runner.py:498-509, 584-585`) | Tested + Measured |
| Stale-run recovery | `RECOVER_SQL` (`runner.py:36-54`): heartbeat > 90 s, or worker quiet > 45 s, re-queues the run; after 3 attempts it fails with a plain reason | Tested |
| Spider: depth, robots, nofollow, scope, limits, redirects keep depth | `tests/test_spider.py` (17), `test_spider_admission.py` (8), `test_spider_config.py`, `test_url_scope.py`, fixture `tests/spider_site.py` | Tested |
| Indexability, canonical, hreflang, mobile pairs | `test_indexability.py` (56), `test_seo_relations.py` (62), `test_seo_status.py` (82) | Tested |
| Counts reconcile (DB, API, reports) | Phase 3.1 reconciliation `tests/test_report_correctness.py` (35). On the 10K check `runs.summary.pages` = 10,000 = `pages` rows = status 200 rows = UI "Pages checked 10,000" (Measured: SQL plus the 1440 screenshot) | Tested + Measured (uniform fixture only) |
| Sitemap discovery and reconciliation | `test_sitemap_identity.py`, `test_intake.py`, SITEMAP_* rules. 7 SITEMAP_* rule codes are named in no test (§4) | Partly tested |
| Large-site memory | Issue #77: crawler peak 310 → 347 MB at 10K; about 3.7 KB per page kept in memory for the whole check (still on main, `coverage.py:165,177`). Seed list kept in `runs.options._urls`: **47,724 bytes at 10K** (Measured with `pg_column_size`), growing linearly and rewritten with `options` updates (`runner.py:377-378`). Above 10K: **Unverified** (not benchmarked, per the rules) | A-07, A-08 |
| Error visibility | Per-check events with plain messages (`events.record`: `no_seeds`, `crawl_delay`, `worker_lost`, `failed`) shown on Live. Process logs go **only to the console**: there is no `FileHandler` anywhere in `qc6/`, and `runner.py:596` uses `basicConfig` to stderr. When the window closes, the crash trace is lost | A-09 |
| Report build alongside a crawl | The report loop runs in the worker's event loop. `build_files` runs in a thread (`report_package.py:670`), so CPU-bound Excel writing (about 17 s of CPU at 10K, PR #113 benchmark) shares the GIL with the next check's crawl. The effect on crawl throughput is **Unverified** (not measured) | A-10 |

**Throughput (Measured, 10K check #1).**
- 10,000 pages took 15 min 48 s end to end, about 10.5 pages/s, against a local fixture with no network delay.
- Post-crawl stages, in seconds: fixes 12.6, link facts 4.8, page weight 14.7, report package 21.1, link intelligence
  8.0, pages and problems 7.0, lifecycle and score 6.1. That is 74.3 s in total (`runs.summary.timings`).
- Real-site throughput depends on rate limits and `Crawl-delay` and is not comparable.

## 4. SEO and analysis coverage

- **The catalogue** (`qc6/domain/rules.py`) has 199 rules.
  - By dimension: technical 84, content 49, links 24, experience 16 (scored as Performance), security 14,
    performance 12.
  - By severity: critical 5, high 39, medium 78, low 77.
  - Every rule code is emitted somewhere in `qc6/` or `engine/`, so no rule is dead.
- **50 of 199 rule codes (25%) are named in no test** (Measured: a regex over `tests/*.py`). A rule may still be
  exercised indirectly, for example through V5 code mapping in `test_v5_map.py` (899 tests), so this is a lower bound
  on direct coverage, not proof of no coverage. They include:
  - The critical **`PAGE_SERVER_ERROR`**, and `PAGE_CLIENT_ERROR`, `PAGE_UNREACHABLE`, `REDIRECT_LOOP`.
  - `CANONICAL_ELSEWHERE`, `CANONICAL_OUTSIDE_HEAD`, `NOINDEX_IN_SITEMAP`.
  - Hreflang: `HREFLANG_INVALID_CODE`, `HREFLANG_NO_SELF`, `HREFLANG_CONFLICT`.
  - Sitemaps: `SITEMAP_UNAVAILABLE`, `SITEMAP_TOO_LARGE`, `SITEMAP_DUPLICATE_URLS`, `SITEMAP_LASTMOD_INVALID`,
    `SITEMAP_LASTMOD_FUTURE`, `SITEMAP_URL_REDIRECTS`, `SITEMAP_URL_BLOCKED_BY_ROBOTS`.
  - Schema: `SCHEMA_JSON_INVALID`, `SCHEMA_MISSING`, `PRODUCT_NAME_MISSING`, `PRODUCT_CURRENCY_MISSING`,
    `EMI_MISSING`, `EMI_INVALID`.
  - Links: `LINK_INSECURE_HTTP`, `LINK_TO_PRIVATE_ADDRESS`, `LINK_REDIRECT_UNRESOLVED`, `LINK_BLOCKED_BY_ROBOTS`,
    `LINK_ACCESS_DENIED`.
  - Content and meta: `TITLE_MULTIPLE`, `DESCRIPTION_MISSING`, `DESCRIPTION_TOO_LONG`, `DESCRIPTION_MULTIPLE`,
    `HEADING_LEVEL_SKIPPED`, `OPEN_GRAPH_INCOMPLETE`, `PAGE_EMPTY`, `JS_SHELL_SUSPECTED`.
  - URLs: `URL_UPPERCASE`, `URL_UNDERSCORES`, `URL_DOUBLE_SLASH`.
  - The full list is in the debt register (TD-01). False positives and negatives in these rules are not guarded by a
    direct test (A-11).
- **The uniform 10K fixture** shows only part of the analysis: 0 images, 1 template, no redirects, no hreflang. Live
  accuracy for those areas rests on the fixture-site tests. Reproducing it on a mixed real site is **Unverified**.
- **Scoring.** The formula and weights are unchanged, and no new rule is proposed for scoring. The SEO-1c rules are
  shown but not scored (`app.py:737`, `scored()`).

## 5. Reporting and data integrity

| Output | Evidence | Status |
|---|---|---|
| Executive / technical PDF | `tests/test_pdf_reports.py` (8), `test_report_score.py` (32); technical PDF reachable only from the SEO report screen (`web/src/views/SeoReport.tsx:35`) | Tested |
| Full audit, SEO, one-sheet, non-domain, management, ticket workbooks; package (URL_Audit, Image_Audit, Schema, Page_Weight, Non_Domain, Issue_Summary, Crawl_Summary) | Every cell of 13 workbooks compared with the pre-Phase-3.3 baseline: 5,978,727 identical in value and type, plus the approved Phase 3.3 additions. 6 cells differ by tied-example choice: #109's deterministic tie-breaker, the same on main and #113 (Measured, PR #113 review) | Measured |
| Excel compatibility | LibreOffice 24.2 opens and exports all 39 files tested. **Microsoft Excel: not tested** | Unverified |
| Compression | Off by default: `qc6/xlsx_compact.py:37` `SETTING = "QC6_XLSX_COMPACT"`, empty means off. Kept off | Seen in code |
| Generation time (10K, fresh process, 5 rounds, median CPU on main) | Full audit 29.4 s; one-sheet 13.3 s; management 10.7 s; non-domain 4.9 s; SEO 2.1 s; ticket 1.3 s; whole package 19.0 s (about 17.5 s at 9 rounds). Second request served from `report_cache`: full audit 28.6 → 3.5 s | Measured |
| Size and memory (10K, main) | Full audit 9.81 MB, one-sheet 6.18 MB, non-domain 2.03 MB, management 1.33 MB, SEO 0.86 MB, ticket 0.33 MB. Peaks: full audit 158 MB, management 182 MB, package 77 MB | Measured |
| Report Centre history and downloads | `tests/test_report_centre.py` (8), `test_reports_screen.py` (12). Downloads keep the workspace and path checks plus `nosniff` / `no-store`. A crafted id `..%2F..%2Fetc%2Fpasswd` returns 404 (Measured) | Tested + Measured |
| Background generation and recovery | `report_package.recover`; on shutdown the worker re-queues `building` reports (`runner.py:587-588`) | Tested |
| Historical reproducibility | `report_cache`: same inputs give the same bytes (Phase 3.2). Ticket tie order is fixed by #109 (`tests/test_ticket_determinism.py`, 2 tests, passed) | Tested |
| Gaps | The SEO PDFs are not among the Reports screen's on-request files or the Report Centre's kinds (`qc6/report_centre.py:32-42`; Phase 4 F5, still open). Page SEO report has no UI (A-04). Report names still differ between the Download menu and the Reports screen (F7, still open) | A-12 |

## 6. UI/UX

### 6.1 Live sweep (Measured)

The 28 routes covered every navigation entry plus site, history and page detail, at 1440×900, 1024×768 and 390×844,
on the 10K check with a worker running. Script: `sweep.js` in the scratch folder; results in `sweep.json`.

- **API calls:** 0 failed, 0 status ≥ 400.
- **Console:** 0 errors and 0 warnings. **Page errors:** 0.
- **Sideways overflow** (`scrollWidth − clientWidth`): 0 px on every screen at every width.
- **Slowest API answers at 10K:** `sites/1/insights` 227 ms; `internal-tickets` 222 ms; `runs/1/facts/links` 119 ms;
  everything else ≤ 67 ms.
- **Load time:** every screen settled within the fixed 600 ms wait after network idle. The Command Center took
  1.4 s (5 calls). The largest DOM is All pages, with 2,840 nodes.
- **Accessibility basics at 1440:** 0 controls without an accessible name, 0 unlabelled inputs, 0 duplicate ids,
  exactly one `h1` on every screen, 0 images without `alt`. A screen-reader pass with real assistive technology is
  **Unverified**.
- **Empty states:** clear and actionable on every screen without data (Schedules, Journeys, Log files, Performance
  without visits, trends with one check).
- **Copy defects seen in screenshots:**
  - The Command Center reads "10,000 **P pages** link to …". The template name "P" is put in front of "pages".
  - The Reports detail shows the date twice in two formats: "Dec 22, 2026, 04:15 PM (22 Dec, 04:15 pm)".
  - `#/account` in dev auth renders New check without saying why.

### 6.2 The intermittent macOS fix-drawer overflow: root cause reproduced (A-01)

**Symptom.** In CI, `tests/test_e2e_ui.py::test_every_screen_is_responsive` fails with "1024:fix drawer: page
scrolls sideways by 18px" (push run on `28432ea`) or "…2px" (rerun of #111's push, job 159249907641).

**Cause.**
- `.drawer` enters with `animation: drawer-in var(--t-med)`, which starts at `transform: translateX(24px)`
  (`web/src/styles/components.css:89,96`; `--t-med: 0.2s`, `tokens.css:67`).
- Its `.drawer-layer` (`position: fixed; inset: 0`, `components.css:86`) does not clip it. While the animation runs,
  the root document scrolls sideways by up to 24 px.
- The test measures 400 ms after `#fix-title` appears (`test_e2e_ui.py:825-827`).

**Measured here** (`drawer.js`: every animation frame for 900 ms after the click, 3 clicks per case):

| CPU | Width | Max overflow | Last frame with overflow |
|---|---|---|---|
| normal | 1024 | 24 px | 243–246 ms |
| normal | 1440 | 24 px | 255–257 ms |
| 6× throttled (slow runner) | 1024 | 24 px | 365–669 ms |
| 6× throttled | 1440 | 24 px | 347–614 ms |

A slow macOS runner can therefore still be mid-animation at the test's 400 ms sample. 18 px and 2 px both fall on
the 24 → 0 px curve. The same flicker reaches real users as a 0.2 s horizontal scrollbar. The fix is small and
belongs in a separate, approved UI change: clip the layer (`overflow: hidden` on `.drawer-layer`), or make the test
wait for `animationend`. Do not weaken the assertion.

### 6.3 Other UI findings

- The Design system page is in the main menu (Phase 4 F10, owner decision, still open).
- The score appears on 3 screens from one endpoint (F6, owner decision, still open).

## 7. Local-first maturity

| Area | Evidence | Status |
|---|---|---|
| Start scripts | `start.sh` (macOS and Linux, bash 3.2-safe), `start.command`, `start.bat`. **There is no `dev.sh` or `dev.ps1` in the repository**: the brief's names don't exist, and these are the real equivalents | Seen in code |
| Environment validation | Launcher checks Python ≥ 3.11, PostgreSQL reachable (asks for the password, not saved), port free, migrations, data folder, encryption key (`launcher.py:209-232`) | Tested (`test_cross_platform.py`, `test_local_config.py`) |
| PostgreSQL readiness | Found or explained in one plain sentence (`db.migrate._explain`). There is no wait loop for a PostgreSQL that is still starting (Seen in code: `find_database`) | Partly |
| Migrations | 33 additive SQL files applied at start | Tested |
| Worker supervision and recovery | See §3 | Tested |
| Health checks | Only `/metrics` (Prometheus) and `GET /api/v2/worker` (`{"alive":true,"waiting":0}`, Measured). There is no `/health` or `/ready` for the API and database together | A-13 |
| Logs and diagnostics | Console only (§3, A-09) | Not implemented |
| **Backup and restore** | **None.** No `pg_dump` or restore command anywhere in `qc6/`, `scripts/` or the start scripts. README has no backup or restore section (0 matches). The only backup advice is "Back it up with the `var` folder" for `secret.key` (README "Encryption key"). A disk failure or mistaken `DROP DATABASE` loses every site, fix and report history | A-02 |
| Persistence | PostgreSQL + `QC6_DATA_DIR` (default `var`); retention keeps report ZIPs | Seen in code |
| Python versions | Product code parses on 3.11, 3.12 and 3.13. `tests/test_phase345.py:220` does not parse on 3.11 (f-string with nested quotes, Measured with `/usr/bin/python3.11`). CI runs only 3.12 (`.github/workflows/ci.yml:18,41,53`) | A-03 |
| OS coverage | CI: `ubuntu-latest` (test, wheels) and `macos-latest` (often cancelled, no runner). **No Windows job.** Windows is covered only by unit tests of the path and launcher logic (`test_cross_platform.py`) | A-03 (Unverified on real Windows) |
| Onboarding docs | README sections for Windows, macOS, Linux and Docker. 10 env names undocumented (§1) | Partly |

## 8. Performance (10K limit only)

**Confirmed (Measured):**
1. **Report generation.** The full audit workbook takes about 29 s of CPU at 10K (fresh process). It is the slowest
   output, and it reaches the browser only through the Report Centre or the menu's "Preparing…" state (Phase 5 F2).
2. **Excel hyperlinks and the `#,##0` count format.** They are the measured cost behind Schema / Page_Weight
   (+50–70% writer CPU over pre-Phase-3.3). The cost is policy-bound (PR #113 review).
3. **Heaviest SQL during the sweep** (`pg_stat_statements`): the internal-tickets list query averaged 157.5 ms
   (3 calls). Measurement lookups (`DISTINCT ON … jsonb_array_elements`) averaged 20.2 ms (12 calls). The fix
   history query averaged 20.7 ms (10 calls). No screen query is above 240 ms at 10K.
4. **Crawl.** About 10.5 pages/s end to end on a local fixture; post-crawl stages take 74 s (§3).

**Assumptions, not confirmed (Unverified):**
- Crawl slowdown while a report builds in the same worker (A-10).
- Linear memory growth past 10K (#77, A-07).
- `runs.options._urls` size above 10K (A-08).
- Frontend: the entry bundle is 396 KB JS plus 123 KB CSS. The 3D link view (502 KB) and GSAP (70 KB) are lazy
  (`web/dist/assets`, Measured). Time to interactive was not measured separately from the sweep's settle time.
- Concurrency: one worker runs one check at a time by design. Concurrency was not increased or tested.

## 9. Security and quality

| Control | Evidence | Status |
|---|---|---|
| Host header (DNS rebinding) | `Host: evil.example` gives **400** (Measured); `tests/test_host_origin_guard.py` (28) | Tested + Measured |
| Origin / CSRF | Cross-site `Origin` POST gives **403**. Same-origin POST without the app header gives 400 (dev). The cookie mode requires `X-QC-Requested-With` (`app.py:74-81`) | Tested + Measured |
| Response headers | CSP `default-src 'self'` … `frame-ancestors 'none'`; `X-Frame-Options: DENY`; `nosniff`; `Referrer-Policy` (Measured with `curl -I /`) | Measured |
| SSRF | Pinned transport for the inspector and integrations; page-weight redirects checked (SEC-1A, SEC-1D merged); `tests/test_safe_net.py`, `test_site_access.py`. Not re-attacked live: no external targets were contacted | Tested |
| Formula injection | `qc6/sheet_safe.py`, `tests/test_sheet_safe.py` (28). XlsxWriter `strings_to_formulas: False` in the shared writer | Tested |
| Credentials | SMTP and site-login passwords sealed with `QC6_SECRET_KEY` (AES-256-GCM, `mailer.py` docstring). The key is in `var/secret.key` when not set | Seen in code |
| Data explorer | Read-only file, SQLite authorizer, single statement, time and row caps (`data_explorer.py:1-10`) | Tested |
| Audit log | `audit_log` table for every change (README "Operations") | Seen in code |
| **Python dependencies** (pip-audit, 24 pinned packages) | **Pillow 12.3.0: 43 advisories**, fixed in 13.0.0. Used only in `qc6/domain/visual.py` on QC's own Playwright screenshots, never on crawled images, so exposure is low. **pypdf 6.17.0: 26 advisories** (fixed by 7.2.0); used in tests only (no `qc6/` import). Every other package: no known advisory | A-14 |
| **Frontend dependencies** (npm audit) | 15 packages flagged: 4 critical, 6 high, 5 moderate. **Runtime:** `react-router-dom` 6.28.0 / `@remix-run/router` (high ReDoS in `matchPath`; moderate open-redirect issues in `redirect()`, which the client-only hash router with a single `*` route doesn't use); `zod` 3.24.1 (high, memory with oversized collections; used only for local form schemas). **Build/test only:** `vite`, `vitest`, `tinypool`, `@vitest/coverage-v8`, `jsdom`, `esbuild` (critical RCE when a dev server is reachable from a network). End users run the prebuilt `web/dist`, so they are not exposed; developers are | A-14 |

Upgrades are dependency changes and need owner approval. None was made.

## 10. Findings index

Each finding is linked to the roadmap.

**P0 candidates considered and ruled out, with reasons:**
- **Vulnerable dependencies.** No exploitable path was found in how QC uses them (A-14).
- **No backup.** Nothing is corrupted today, but data is unprotected. Rated high (P1), not critical (A-02).
- **The CI flake.** It is cosmetic for users (A-01).

The owner may re-rate any of these.

| ID | Priority | Finding | Roadmap |
|---|---|---|---|
| A-01 | P1 | Fix drawer overflows by up to 24 px for 0.2–0.67 s; reddens macOS CI intermittently | R1-1 |
| A-02 | P1 | No backup and restore for PostgreSQL + data folder + key | R1-2 |
| A-03 | P1 | Windows and Python 3.11 not in CI; a test file doesn't parse on 3.11 | R1-3 |
| A-07 | P1 | Extraction memory, linear per page (#77) | R1-4 |
| A-11 | P1 | 50 of 199 rule codes named in no test, including the critical `PAGE_SERVER_ERROR` | R1-5 |
| A-14 | P1 | Known-vulnerable Pillow, pypdf, react-router, zod, vite/vitest pins | R1-6 |
| A-15 | P1 | Microsoft Excel compatibility unverified (owner action); compression stays off | R1-7 |
| A-04 | P2 | Page SEO report has no UI entry; the Phase 4 doc was wrong about it | R2-1 |
| A-12 | P2 | SEO PDFs missing from Reports and Report Centre; label mismatch | R2-2 |
| A-09 | P2 | No persistent logs or diagnostics bundle | R2-3 |
| A-13 | P2 | No health/readiness endpoint | R2-4 |
| A-05 | P2 | Two schedulers; the site `check_schedule` is API-only | R2-5 |
| A-06 | P2 | `Asia/Kolkata` default in 7 modules | R2-6 |
| A-08 | P2 | Seed list stored in `runs.options` (47.7 KB at 10K, linear) | R2-7 |
| A-10 | P2 | Report build shares the worker's process and GIL with the next crawl (unmeasured) | R2-8 |
| A-16 | P2 | Excel settings env-only (F9); 10 env names undocumented | R2-9 |
| A-17 | P2 | Copy defects: "P pages", duplicated date, silent `#/account` fallback | R2-10 |
| A-18 | P3 | Phase 4 owner decisions still open (F6 score home, F10 design page) and cross-links (F8, F11, F13) | R3-1 |
| A-19 | P3 | 81 pyflakes warnings, no linter in CI; 4,015-line `app.py` | R3-2, TD |

## 11. Unresolved questions for the owner

1. Is a 0.2 s horizontal scrollbar on the fix drawer acceptable to users? The test treats any overflow as failure,
   and this audit agrees.
2. Backup format: a `pg_dump` custom-format file plus a zip of `var/` (including `secret.key`). Should restore
   overwrite an existing database, or require an empty one?
3. Should Python 3.11 stay supported? (CI job vs raising the stated minimum to 3.12.)
4. Are Windows checks a release requirement? (A `windows-latest` CI job needs PostgreSQL set up on the runner.)
5. Which home for the score (F6), and does the Design system page stay in the menu (F10)?
6. May dependency upgrades be scheduled (Pillow 13, pypdf 7, react-router 6.30+, zod 3.25+/4, vite/vitest)? Each is
   a separate approval.
