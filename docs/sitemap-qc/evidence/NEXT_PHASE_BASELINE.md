# Sitemap QC — next development phase: baseline

Date: 26 December 2026. Every statement below was checked against the code and its tests, not against earlier reports.

## 1. Code state

| Item | Value |
|---|---|
| `main` at the start | `0656944`: merge of PR #147 (release hardening). |
| PR #148 (Sitemap QC accuracy and documentation) | Merged into `main` as `df3f315`, from head `7c19d77`. This phase started from `4776bda` (#148's branch with `main` merged in) and merged `df3f315` in once #148 was merged. `7c19d77` added one fix to #148: the Excel structural check left each part's stream open until garbage collection, so Windows could not delete the checked workbook (WinError 32). That failure was already on `main` at `0656944`. With the fix, CI on `7c19d77` passed on Linux (Python 3.11, 3.12, 3.13), macOS, Windows (3077 passed, 5 skipped) and the wheels job; the local full suite passed 3082 of 3082. |
| PR #147 contents present | `qc6/xlsx_check.py`, `tests/test_xlsx_check.py`, the workbook check hook in `tests/conftest.py`, the blocking Windows job in `.github/workflows/ci.yml`, `docs/release/RELEASE_READINESS_2026-12-26.md`. |
| PR #148 contents present | `docs/sitemap-qc/` (85 files), the six accuracy fixes in `qc6/sitemap_audit.py` and `engine/qcv5/crawler/sitemap_extractor.py`, 27 tests in `tests/test_sitemap_audit.py`. |

## 2. Test counts at the start

| Suite | Result | Where |
|---|---|---|
| Backend, full | 3,061 passed, 0 failed, 0 skipped (27:09) on `4210acb`, the #148 code before `main` was merged in | local, PostgreSQL 16, Python 3.13 |
| Backend, CI on #147 (`7857f52`) | all 6 jobs passed. Windows: 3,072 passed, 5 skipped. | GitHub Actions |
| Combined code (`4776bda`): sitemap, workbook check, core, identity and extraction tests | 62 passed. The host-budget timing test passed 5 of 5 runs. | local |
| Frontend (`vitest`) | 85 passed in 13 files | local |
| Frontend type check (`tsc --noEmit`) | 0 errors | local |
| Frontend lint | **not configured**: no ESLint configuration and no lint script in `web/package.json` | — |

One CI failure was seen on #148 before the update: `test_host_budget_enforces_rate` took 3.72 s against a 3.5 s ceiling on a loaded runner. That test measures elapsed time. Its code is not touched by #148. It passed in #148's other run and 5 of 5 times locally. The test was not changed.

## 3. Known limitations carried over (Sitemap QC documentation, section 10)

1. **Check this fix now** on a sitemap fix ran a spot check, which cannot verify it. The fix stayed open, and the toast suggested the fix would be confirmed.
2. No screen or sheet in the app lists the sitemap files one by one. The records are saved with each check (`runs/<id>/sitemap_files.json.gz`).
3. Sitemap downloads are not retried and run one at a time. A file that never answers costs 15 s.
4. V6 does not detect future or missing `<lastmod>`. The rules exist with V5 texts only.
5. `<lastmod>` values of the form `YYYY` and `YYYY-MM` are flagged, although the W3C date format allows them.
6. No live website was tested. Excel compatibility was not tried in Microsoft Excel.

## 4. New defects found while inspecting the code

| ID | Defect | Reproduction | Severity of the defect (not a rule severity) |
|---|---|---|---|
| N1 | `fix_tools.recheck()` never consults `analysis.judged_site_wide()`. Every fix gets a spot check, including the sitemap, cross-page and site-dependent fixes that a spot check can never verify. This is limitation 1 above, and it also affects duplicates, orphans and canonical-target rules. | `POST /api/v2/fixes/{sitemap fix}/recheck` gives 201 with a 1-page `coverage` check. The fix stays open (documented check #6). | High: misleading |
| N2 | `services.start_run()` looks for a check under way and then inserts, in two statements with no lock. Two requests at the same moment can both start a check of the same site, against the one-check-per-site rule. | Four concurrent `start_run` calls on one site: more than one check could be created (now covered by `test_two_requests_at_once_start_one_check`). | Medium |
| N3 | The fix history has no text for `recheck` events: the panel shows the raw word "recheck". | Open a fix after using **Check this fix now**. | Low |
| N4 | An open fix panel never refreshes. A check that finishes while the panel is open still shows as under way until it is reopened. Found while validating N1 in the real app. | Open a fix, start its check, wait: the panel does not change. | Low |

## 5. Plan, in priority order

| Priority | Work | Branch |
|---|---|---|
| P0 | N1–N4: confirm site-wide fixes only by a whole-site check (start or join, never two), show the verification state, history text, auto-refresh | `sitemap-qc/p0-fix-verification` |
| P1 | Sitemap inventory in the app, from the saved per-file records | stacked on P0 |
| P1 | Bounded retries for transient sitemap failures (5xx, 429, timeout, connection), with `Retry-After`, attempt records and a time budget | stacked |
| P2 | `<lastmod>` precision (`YYYY`, `YYYY-MM`), defined treatment of missing and future values, without new scored rules | stacked |
| P2 | Report and evidence consistency tests across the UI, API, Excel and PDF | stacked |
| — | Benchmarks against the documented baseline, the full regression, documentation, PDFs and the workbook | last branch |
