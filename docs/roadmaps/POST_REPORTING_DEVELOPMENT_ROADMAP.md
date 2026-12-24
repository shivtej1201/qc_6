# Post-reporting development roadmap

From `docs/audits/POST_REPORTING_PRODUCT_AUDIT.md` (findings A-xx) and `TECHNICAL_DEBT_REGISTER.md` (TD-xx), on main
`62cc034`. **Nothing here is approved.** Each item needs the owner's go-ahead, and items marked "separate approval"
need their own decision as well (a dependency, migration, UI or behaviour change).

**Fixed rules for every item:**
- No architecture rewrite, no database replacement, no Redis or Celery.
- No change to crawler semantics, the score formula (35 / 25 / 20 / 10 / 10) or fix identity.
- No removal of features. Security controls kept.
- Windows, macOS and Linux kept. Benchmarks ≤ 10K.
- PR #113 stays separate.

**Effort:** S ≤ 1 day · M 2–4 days · L 1–2 weeks (one developer, including tests).

## P0: critical

**None found.**
- No data corruption: every cell of 13 workbooks reconciled; reconciliation tests pass.
- No exploitable vulnerability: Host, Origin, CSRF and path checks were probed live. Each vulnerable dependency's use
  was traced, and none is reachable with untrusted input (A-14).
- No broken core function: 2,094 tests pass, and the live sweep had 0 failures.

The owner may re-rate A-02 (no backup) or A-14 (dependencies) as P0. The plan below doesn't change if so; only the
order does.

## P1: high

### R1-1 Fix-drawer sideways overflow and the macOS CI flake (A-01)

- **Problem.** The Problems fix drawer's entrance animation (`translateX(24px)` over 0.2 s) makes the page scroll
  sideways by up to 24 px. On slow runners it lasts up to 669 ms, and `test_every_screen_is_responsive` intermittently
  fails at 1024 px.
- **Evidence.**
  - Files: `web/src/styles/components.css:86-96`, `tokens.css:67`, `tests/test_e2e_ui.py:824-829`.
  - Measured frame by frame: 24 px max; overflow ends at 243–257 ms with normal CPU and at 347–669 ms with 6× CPU
    throttling.
  - CI failures on `28432ea` (18 px) and in job 159249907641 (2 px).
- **User impact.** A brief horizontal scrollbar flicker. CI on main shows red, which hides real failures.
- **Solution.** Clip the layer (`.drawer-layer { overflow: hidden }`), or keep the slide but use `clip-path` / opacity
  only. The test's 400 ms sample stays, and it stays strict.
- **Dependencies.** None.
- **Risk.** Low. Check that the drawer's shadow and focus ring are not clipped.
- **Effort.** S.
- **Acceptance.**
  - At 320–1440 px, with normal CPU and 6× throttling, `scrollWidth − clientWidth` is 0 in every animation frame
    after a click.
  - `test_every_screen_is_responsive` passes 10 times in a row with throttling.
- **Tests.**
  - A new e2e check that samples every frame under `Emulation.setCPUThrottlingRate(6)`.
  - The existing responsive test unchanged.
- **Separate approval.** Yes (UI change).

### R1-2 Backup and restore (A-02)

- **Problem.** There is no way to back up or restore QC's data. That data is the PostgreSQL database, the
  `QC6_DATA_DIR` folder (check files, report ZIPs) and `secret.key`.
- **Evidence.** No `pg_dump` or restore anywhere in `qc6/`, `scripts/` or `start.*`. README has 0 "backup" or
  "restore" sections; its only advice is to back up `var/` for the key.
- **User impact.** A disk failure, reinstall or mistaken database drop loses all sites, fixes, history and reports.
  Without the key, saved passwords can't be decrypted.
- **Solution.**
  - `python -m qc6.admin backup <file>`: `pg_dump -Fc`, plus a zip of `var/` with `secret.key` and a manifest
    (schema version, app version, created time).
  - `restore <file>`: refuses a non-empty database unless `--replace` is given, then runs migrations.
  - A README section for Windows, macOS and Linux.
  - Uses the PostgreSQL client tools the launcher already finds. No new dependency.
- **Dependencies.** None. It helps R2-3 (diagnostics).
- **Risk.** Medium: restore over existing data, and PostgreSQL client version mismatch. Both are covered by the
  refusal rule and a version check.
- **Effort.** M.
- **Acceptance.**
  - Back up the 10K database, restore it into an empty database, and get identical row counts per table.
  - The same report ZIP downloads, and saved SMTP passwords still decrypt.
  - Works on Linux CI and macOS CI. Windows covered by R1-3 or a manual run.
- **Tests.**
  - Round-trip test on the test database.
  - Refusal test for a non-empty target.
  - Key-missing message test.
- **Separate approval.** Yes (new command; restore semantics are an owner decision, audit §11 Q2).

### R1-3 Windows and Python 3.11 in CI (A-03)

- **Problem.**
  - CI runs Ubuntu and macOS (often cancelled) on Python 3.12 only. The project declares Python ≥ 3.11 and supports
    Windows, but neither is tested.
  - `tests/test_phase345.py:220` doesn't parse on 3.11.
- **Evidence.** `.github/workflows/ci.yml` (no `windows-latest`, `python-version: "3.12"`). The 3.11 parse error was
  measured with `/usr/bin/python3.11`.
- **User impact.** A Windows or 3.11 regression would reach users unseen.
- **Solution.**
  - Change the one f-string's quotes.
  - Add a 3.11 Linux job (or a matrix).
  - Add a `windows-latest` job: PostgreSQL service via the runner's installed PostgreSQL or Chocolatey, then
    `pytest`. Start without the e2e browser tests if runner time is a problem, and say so in the job name.
- **Dependencies.** None. Runner minutes.
- **Risk.** Low for 3.11. Medium for Windows (first runs may expose real issues, which is the point).
- **Effort.** S (3.11) + M (Windows).
- **Acceptance.** The full suite passes on 3.11 Linux, and the agreed subset passes on Windows.
- **Tests.** CI only.
- **Separate approval.** Yes (CI cost; whether to keep 3.11 or raise the minimum to 3.12, audit §11 Q3).

### R1-4 Extraction memory, issue #77 (A-07)

- **Problem.** Each page's SEO extraction is kept as a Python dict for the whole check: about 3.7 KB per page,
  +37 MB at 10K, growing linearly.
- **Evidence.** `qc6/workers/coverage.py:165` (`pchk["el"]`), `:177` (`self.page_checks[src_url] = pchk`). Issue #77
  measurement.
- **User impact.** Larger sites need more RAM. Above 10K it is **Unverified**: not benchmarked by rule.
- **Solution.** As in #77:
  - Store the extraction as a compact JSON string, or drop it from the in-memory record once it is persisted.
  - No change to what is extracted, to `qc_seo_elements`, or to the API.
- **Dependencies.** None.
- **Risk.** Low to medium: resume and recovery paths read `page_checks` (`coverage.py:196-220`).
- **Effort.** S–M.
- **Acceptance.**
  - #77's own criteria: crawler peak within +5% of main at 10K (4 alternating rounds).
  - Same rows after pause, resume and SIGKILL.
- **Tests.** `test_seo_extract` (33), `test_crash_resume`, `test_pause_resume`, plus a memory benchmark at 10K.
- **Separate approval.** Yes (issue #77 says so).

### R1-5 Direct tests for the 50 untested rule codes (A-11)

- **Problem.** 50 of 199 rule codes are named in no test. Among them: the critical `PAGE_SERVER_ERROR`,
  `REDIRECT_LOOP`, `HREFLANG_*`, `SITEMAP_*`, `SCHEMA_*`, and `CANONICAL_ELSEWHERE`.
- **Evidence.** A regex over `tests/*.py` against `qc6/domain/rules.py`. The list is in TD-01.
- **User impact.** A false positive or negative in those rules (and in the score they feed) would not be caught.
- **Solution.**
  - For each code, a fixture page in `tests/fixture_site.py` / `spider_site.py` that must raise it, and a near-miss
    that must not.
  - Group by module (sitemaps, hreflang, schema, URLs, links).
  - No rule, weight or scoring change.
- **Dependencies.** None.
- **Risk.** Low. A test may reveal a real rule bug; fixing that is a separate approved item.
- **Effort.** M–L (about 50 positive + 50 negative cases).
- **Acceptance.** Every rule code is named in at least one positive and one negative test, and the full suite passes.
- **Tests.** As described. Plus a meta-test that fails when a rule code has no test.
- **Separate approval.** Yes (tests only, but it may surface behaviour changes that need decisions).

### R1-6 Dependency security upgrades (A-14)

- **Problem.** Pinned versions have published advisories:
  - Pillow 12.3.0: 43 advisories (fixed in 13.0.0).
  - pypdf 6.17.0: 26 advisories (fixed by 7.2.0; tests only).
  - react-router-dom 6.28.0: high ReDoS and open-redirect issues.
  - zod 3.24.1: high.
  - vite / vitest / tinypool / jsdom: critical, dev only.
- **Evidence.** `pip-audit` (PyPI data) and `npm audit` (24 Dec 2026). Usage traced:
  - Pillow only on QC's own screenshots (`qc6/domain/visual.py`).
  - pypdf has no `qc6/` import.
  - The router is a client-only hash router.
  - zod only checks local forms.
- **User impact.** Low today (no untrusted input reaches them). Developers running a reachable Vite dev server are
  exposed.
- **Solution.** Upgrade one ecosystem per PR: Python runtime (Pillow), Python test (pypdf), frontend runtime
  (react-router 6.30+, zod), frontend dev (vite, vitest). Rebuild `web/dist` and run `scripts/check_wheels.py` for
  all platforms (Intel-Mac wheel availability).
- **Dependencies.** R1-3 helps (more platforms checked).
- **Risk.** Medium for major versions (vite / vitest majors, Pillow 13).
- **Effort.** S per PR (×4).
- **Acceptance.**
  - pip-audit and npm audit report no known advisory for runtime packages.
  - Full suite, Vitest and the build pass; `web/dist` is rebuilt and the bundle size reported.
- **Tests.** Existing.
- **Separate approval.** **Yes, each upgrade** (standing rule: no dependency upgrade without approval).

### R1-7 Microsoft Excel verification (A-15): owner action

- **Problem.** No workbook has been opened in Microsoft Excel. Compression stays off until it is.
- **Evidence.** Phase 3.3 / 3.4 docs and the PR #113 review: LibreOffice only.
- **User impact.** Unknown rendering or repair prompts in Excel.
- **Solution.** The owner opens one workbook of each kind (13 books + compacted variants) in Excel on Windows and on
  macOS and records the result. The checklist (to write with the owner) covers: opens without a repair prompt, Contents links, hyperlinks, freeze panes, filters, number formats, charts, and compacted files.
- **Dependencies.** Excel licences.
- **Risk.** None to code.
- **Effort.** S (owner).
- **Acceptance.** A signed checklist. Then the owner decides `QC6_XLSX_COMPACT` per kind.
- **Tests.** Manual.
- **Separate approval.** Owner task. Enabling compression is a separate decision.

## P2: medium

### R2-1 Page SEO report: a way in from the page detail (A-04)

- **Problem.** `GET /runs/{id}/seo/page-report.{pdf,html}` exists and is tested, but no screen links to it.
- **Evidence.** `qc6/api/app.py:3722`; `tests/test_pdf_reports.py:204`; `git log -S"seo/page-report" -- web/src` is
  empty.
- **Impact.** A finished feature nobody can reach.
- **Solution.** A "Page SEO report (PDF)" action on `#/page`, using the existing `MadeOnRequest` button pattern.
- **Dependencies.** None.
- **Risk.** Low.
- **Effort.** S.
- **Acceptance.** It downloads from page detail for a finished check, and shows the 409 message while the check runs.
- **Tests.** One Vitest test and one e2e step.
- **Separate approval.** Yes (UI).

### R2-2 SEO PDFs on the Reports screen and in the Report Centre; one label list (A-12, Phase 4 F5 / F7)

- **Problem.**
  - The executive and technical SEO PDFs are missing from the Reports screen and the Report Centre kinds
    (`qc6/report_centre.py:32-42`).
  - Menu and screen use different names.
- **Evidence.** `web/src/ui.tsx:270-271` (menu: executive only); `SeoReport.tsx:35` (technical only there).
- **Impact.** "Every report in one place" isn't true.
- **Solution.**
  - Add `seo_pdf_executive` and `seo_pdf_technical` kinds. `reports.kind` is free text, so **no migration**.
  - One shared label list taken from `KINDS`.
- **Dependencies.** None.
- **Risk.** Low.
- **Effort.** M.
- **Acceptance.** Both PDFs can be built, kept, listed, retried and downloaded from the Centre. Labels are identical
  in the menu and on the screen.
- **Tests.** `test_report_centre` cases, plus Vitest for labels.
- **Separate approval.** Yes.

### R2-3 Persistent logs and a diagnostics bundle (A-09)

- **Problem.** API and worker logs go only to the console window. A crash trace is lost when the window closes.
- **Evidence.** No `FileHandler` in `qc6/`; `runner.py:596`, `launcher.py:235`.
- **Impact.** Unexpected failures can't be diagnosed after the fact.
- **Solution.**
  - A rotating file log in `QC6_DATA_DIR/logs/` (size-capped, for example 5 × 5 MB) for the launcher, API and
    worker, with request ids (`qc6/logs.py` already adds them).
  - `python -m qc6.admin diagnostics` zips the logs, versions, migration state and worker table, **without secrets**:
    env values masked, no `secret.key`.
- **Dependencies.** R1-2 shares the admin command plumbing.
- **Risk.** Low. Never write passwords or tokens (existing log hygiene, plus a test).
- **Effort.** M.
- **Acceptance.**
  - After `kill -9` of the worker, its last lines and the supervisor's restart line are in the file.
  - The bundle contains no value of any `*_PASSWORD`, `*_TOKEN` or `*_KEY` variable.
- **Tests.** A rotation test; a secret-masking test.
- **Separate approval.** Yes.

### R2-4 Health / readiness endpoint (A-13)

- **Problem.** There is no single check that the API, database, migrations and worker are ready. Only `/metrics` and
  `/api/v2/worker` exist.
- **Evidence.** The route list in `qc6/api/app.py` has no `/health` or `/ready`. `GET /api/v2/worker` answers
  `{"alive":true,"waiting":0}` (Measured). The launcher checks only that the port is free (`qc6/launcher.py:209-232`).
- **Impact.** When something is wrong (PostgreSQL stopped, worker given up), a user or a monitor has no one place to
  see which part failed.
- **Solution.** `GET /api/v2/health`: database reachable, migrations current, worker seen within 45 s, data folder
  writable, free disk. It returns 200 / 503 with plain reasons. The launcher waits on it before opening the browser.
  No auth details are leaked.
- **Dependencies.** None. R2-3 can reuse the same checks for its diagnostics bundle.
- **Risk.** Low.
- **Effort.** S.
- **Acceptance.** It returns 503 with a reason when PostgreSQL is stopped or the worker is killed, and 200 when
  everything is up.
- **Tests.** API tests for each failing component.
- **Separate approval.** Yes.

### R2-5 One scheduler (A-05)

- **Problem.**
  - `sites.settings.check_schedule` (`scheduler.py:64`) and the `check_schedules` table (`schedules.py`) both start
    checks.
  - The first has no UI and starts `full` checks.
- **Evidence.** Seen in code:
  - Both are ticked every minute by the worker (`qc6/workers/runner.py:549, 556-560`).
  - `check_schedule` is accepted by `PATCH /sites/{id}` (`qc6/api/app.py:389, 425`).
  - No reference to it in `web/src`.
- **Impact.** A schedule set through the API runs checks that the Schedules screen doesn't show, and two code paths
  must be kept correct for one concept.
- **Solution.**
  - **No removal.** Show any site `check_schedule` on the Schedules screen as read-only "set through the API".
  - Converting it to a `check_schedules` row happens only if the owner approves.
  - Journey schedules stay as they are.
- **Dependencies.** Owner decision on conversion.
- **Risk.** Medium: duplicate runs if converted without disabling the old path. Covered by a test.
- **Effort.** M.
- **Acceptance.** A site with both schedules starts exactly one check per due time.
- **Tests.** A `scheduler.tick` + `schedules.tick` interaction test.
- **Separate approval.** Yes.

### R2-6 Time-zone default (A-06)

- **Problem.** `Asia/Kolkata` is hard-coded as the default in 7 places.
- **Evidence.** `grep -rln "Asia/Kolkata" qc6` (Measured) finds:
  - `scheduler.py`, `schedules.py`, `services.py`, `ops_ticket.py`, `workers/journey.py`, `workers/visit.py`;
  - migration `022_check_schedules.sql`.
- **Impact.** A user outside India gets schedules and times in IST unless they change each one.
- **Solution.** One `settings.default_timezone`: the `QC6_TIMEZONE` env, else the machine's local zone (`tzlocal`
  logic via `datetime.now().astimezone()`, no new dependency), else UTC. Existing rows keep their stored zone, and
  the migration default is unchanged.
- **Dependencies.** None. Do it before or with R2-5.
- **Risk.** Low.
- **Effort.** S.
- **Acceptance.** A new schedule on a machine in another zone defaults to that zone. DST transitions fire once.
- **Tests.** A time-zone and DST test for `scheduler.next_due` (also covers row 8 of the matrix).
- **Separate approval.** Yes (behaviour change for new records).

### R2-7 Seed list out of `runs.options` (A-08)

- **Problem.** The full seed URL list is kept in `runs.options._urls` and read with every `SELECT * FROM runs` of
  that check.
- **Evidence.** `pg_column_size(options)` = 47,724 bytes for the 10K check (Measured). The list is written by
  `qc6/workers/runner.py:377-378`, and its size grows linearly with the number of pages.
- **Impact.** Heavier run-row reads for large checks. Above 10K: **Unverified** (not benchmarked, per the rules).
- **Solution.** Keep it in `<data>/runs/<id>/seeds.json.gz`, as `sitemap_alternates.json.gz` already is
  (`runner.py:376`). Keep reading `_urls` for old checks. **No migration.**
- **Dependencies.** None.
- **Risk.** Low to medium (resume path).
- **Effort.** S–M.
- **Acceptance.**
  - Resume after SIGKILL crawls the same pages.
  - `pg_column_size(options)` under 2 KB for new checks.
  - Old checks still resume.
- **Tests.** `test_crash_resume`, `test_recovery`; an old-format test.
- **Separate approval.** Yes.

### R2-8 Measure report build next to a crawl (A-10)

- **Problem.** The package build runs in a thread of the crawling worker process. GIL contention could slow the next
  crawl. **Unmeasured.**
- **Evidence.** Seen in code:
  - The report loop runs in the worker's event loop (`qc6/workers/runner.py:520-534`).
  - `build_files` runs in a thread (`qc6/report_package.py:670`).
  - The package takes about 17 s of CPU at 10K (PR #113 benchmark).
- **Impact.** **Unverified**: possibly slower crawls while a report builds.
- **Solution.** Measurement first: crawl throughput on the 10K fixture with and without a concurrent package build
  (5 rounds). Only if the effect is above about 10%, propose a separate report process under the same supervisor. No
  new queue technology.
- **Dependencies.** None.
- **Risk.** None (measurement).
- **Effort.** S.
- **Acceptance.** Numbers published. A decision record.
- **Tests.** Benchmark script only.
- **Separate approval.** The measurement, no. Any change, yes.

### R2-9 Configuration completeness (A-16, Phase 4 F9)

- **Problem.**
  - The Excel settings are environment-only.
  - 10 `QC6_*` names are undocumented.
- **Evidence.**
  - The settings are read in `qc6/xlsx_style.py:31` and `qc6/xlsx_compact.py:37`, and are absent from
    `qc6/runtime_config.py`.
  - Scan of `QC6_*` names in the code against the docs (Measured). Undocumented: `QC6_DB_HOST`, `QC6_DB_NAME`,
    `QC6_DB_PORT`, `QC6_LOG`, `QC6_NO_BROWSER`, `QC6_OWNER_EMAIL`, `QC6_OWNER_NAME`, `QC6_PORT`,
    `QC6_SMTP_STARTTLS`, `QC6_WORKSPACE`.
- **Impact.** Admins need shell access and a restart to change the Excel settings, and some settings can only be
  found by reading code.
- **Solution.** Add `QC6_XLSX_LINK_MAX_ROWS` and `QC6_XLSX_COMPACT` to the runtime registry, admins only, same
  defaults (compression stays off). Document all names in README "Configuration".
- **Dependencies.** R1-7 decides whether compaction is ever switched on; this item doesn't change the default.
- **Risk.** Low.
- **Effort.** S.
- **Acceptance.** Changing either setting in Settings takes effect within a minute, as for other settings. A docs
  check lists 0 undocumented names.
- **Tests.** A runtime-config test; a docs-coverage test.
- **Separate approval.** Yes.

### R2-10 Copy and small UI defects (A-17)

- **Problem.**
  - "10,000 **P pages** link to …": a template name in front of "pages".
  - The Reports detail shows the date twice in two formats.
  - `#/account` in dev mode renders New check silently.
- **Evidence.** Live-sweep screenshots `1440-today.png` and `390-reports.png` (Measured). The `#/account` sweep entry
  showed the New check empty state.
- **Impact.** Small polish and trust cost. No wrong data.
- **Solution.**
  - Quote or label the template name ("pages of the *P* template").
  - Use one date formatter (`lib` number/date formatter).
  - Show a short "Sign-in is off (dev mode)" note on `#/account`.
- **Dependencies.** None.
- **Risk.** Low.
- **Effort.** S.
- **Acceptance.** Screenshots at 1440 and 390 px. Vitest for the formatter.
- **Separate approval.** Yes (UI copy).

## P3: future

### R3-1 Phase 4 owner decisions and cross-links (A-18)

- **Problem.** Five Phase 4 items are still open:
  - F6: one home for the score.
  - F8: e-mail features cross-linked.
  - F10: Design system page out of the main menu.
  - F11: Data explorer ↔ Custom search.
  - F13: Live ↔ Queue.
- **Evidence.** `docs/audits/PHASE_4_PRODUCT_CONSOLIDATION_AUDIT.md` §6. Re-checked on `62cc034`:
  - The score is still on Command Center, Health and trends, and Performance.
  - "Design system" is still in `NAV_GROUPS` (`web/src/main.tsx:103`).
- **Impact.** Some repetition and navigation noise. No functional gap.
- **Solution.** The owner decides F6 and F10. Then add cross-links (no merging of screens).
- **Dependencies.** Owner decisions.
- **Risk.** Low.
- **Effort.** S each.
- **Acceptance.** Each decision recorded. Links present at all widths, with the responsive test passing.
- **Tests.** Vitest + e2e navigation steps.
- **Separate approval.** Yes (UI and owner decisions).

### R3-2 Code health (A-19, TD-03 / 05 / 06)

- **Problem.** No linter in CI; 60 unused imports; one 4,015-line API module with 167 routes.
- **Evidence.** `pyflakes qc6 engine`: 81 warnings (Measured). `wc -l qc6/api/app.py` and the route count (Measured).
- **Impact.** Slower review, merge conflicts, and dead imports that hide real ones.
- **Solution.**
  - Add `pyflakes` to CI and remove the 60 unused imports (no behaviour change).
  - Split `qc6/api/app.py` into `APIRouter` modules **without changing a single path or response**, one router per
    PR, with the existing tests as the guard.
- **Dependencies.** None. Best after R1-3, so every platform checks the split.
- **Risk.** Medium for the split (large diffs). Mitigated by one router per PR and the full suite.
- **Effort.** M–L.
- **Acceptance.** pyflakes is clean in CI. The OpenAPI path list is identical before and after each split PR. The
  full suite passes.
- **Tests.** Existing suite, plus an OpenAPI path-list snapshot test.
- **Separate approval.** Yes (large diff, zero behaviour change).

### R3-3 Live verification of multi-check features

- **Problem.** Compare, the trends, the Image audit and the Performance screen with visits were not exercised live:
  the 10K data has one uniform check.
- **Evidence.** Matrix rows 11, 18, 21 and 22. The 10K check has 0 images, all pages are 200, and there are no visits
  (Measured).
- **Impact.** Volume or multi-check regressions in those screens could go unseen.
- **Solution.** Run two checks on a mixed fixture site (redirects, 404s, images, hreflang), ≤ 10K pages, then sweep
  those screens.
- **Dependencies.** None. TD-19 (a mixed fixture) helps.
- **Risk.** None (test-only).
- **Effort.** S.
- **Acceptance.** A sweep report with 0 API or console errors and the expected counts on those screens.
- **Tests.** The sweep script, optionally as an e2e test.
- **Separate approval.** No for a manual run. Yes if added to CI.

### R3-4 Operations docs

- **Problem.** Three things are not explained in the README:
  - `/metrics` alerts;
  - the Looker / Sheets feed;
  - the legacy `package.zip` (Phase 4 F12).
- **Evidence.** All three routes have no UI reference (contract scan, Measured). README "Operations" lists
  `/metrics` without alert examples.
- **Impact.** Operators and integrators must read code.
- **Solution.** A README section with examples. No code.
- **Dependencies.** None.
- **Risk.** None.
- **Effort.** S.
- **Acceptance.** Each route documented with an example request.
- **Tests.** None (docs).
- **Separate approval.** No (documentation).

## Recommended next phase

**Phase 7: reliability and operations hardening (proposed, not approved).** It is no-migration and scoring-neutral,
and all of it can be tested in CI.

**Proposed scope:**
1. **R1-1**: fix-drawer overflow (unblocks a green macOS CI).
2. **R1-3**: Python 3.11 + Windows CI.
3. **R1-2**: backup and restore.
4. **R2-3**: persistent logs and diagnostics.
5. **R2-4**: health endpoint.
6. **R1-5**: rule tests, first batch: the critical and high-severity untested codes.

**Order and decisions:**
- Before Phase 7: the owner's decision on PR #113 (review: PASS WITH FOLLOW-UPS).
- In parallel with Phase 7: R1-7 (the owner's Excel check).
- Each needs its own approval, one PR per change: R1-4 (#77) and R1-6 (each dependency upgrade).
