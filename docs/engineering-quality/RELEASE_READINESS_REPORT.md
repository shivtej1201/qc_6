# Release readiness report: Engineering Quality phase

| | |
|---|---|
| Date | 2026-12-27 |
| Start | `main` `496a5f2` |
| Pull requests | #152 `eq/python-lint` (`765c203`), #153 `eq/frontend-lint` (`d1f131e`), #154 `eq/quality-docs` (code `d816648`, docs after it); **none merged, nothing deployed** |
| Scoring, rule severity, API, database schema | **Unchanged** |

## 1. Verdict

The three PRs are **ready for review**. Every CI job that ran on them passed; §3 lists each platform. They change development tooling, one reliability defect and documentation; product behaviour on success paths is unchanged.

Two items remain blocked or open for a release that claims more:
- **Microsoft Excel compatibility is not verified.** Excel is not available. The structural checks and the validation pack pass; the Windows procedure is ready for someone with Excel (`EXCEL_COMPATIBILITY_VALIDATION.md` §3).
- **13 npm advisories** (2 runtime packages, react-router) remain until PR #146 lands. It is open and needs `main` merged in after the lint PRs (`DEPENDENCY_SECURITY_AUDIT.md` §3).

## 2. What changed, by status

| Item | Status | Evidence |
|---|---|---|
| Ruff lint for all Python code, CI job, 79 findings fixed | Tested and verified | `ruff check .` clean; CI job "Lint · Python (Ruff)" passed on #152–#154; full suites pass |
| ESLint for the web app, `npm run lint` with a warning cap, CI step | Tested and verified | 0 errors / 225 warnings; CI step passed on #153 and #154; tsc, Vitest (97) and build pass |
| Temp files removed after failed exports (one-sheet, URL list, management report, CSV zip) | Tested and verified | `tests/test_temp_file_cleanup.py`: 7 tests, 4 fail before the fix |
| Excel validation pack (small / medium / large) | Tested and verified (structural + LibreOffice) | 6 of 6 PASS; `tests/test_excel_validation_pack.py` |
| Microsoft Excel opens the files without repair | **Blocked by environment** | — |
| Backup / restore procedure | Tested and verified (PostgreSQL 16, local, small database) | identical tables and row counts after `pg_dump -Fc` / `pg_restore` |
| `<lastmod>` rules LM-1 … LM-5 | Proposed but not implemented | `LASTMOD_RULE_PROPOSAL.md` |
| `/healthz` and `/readyz` endpoints | Proposed but not implemented | `RELIABILITY_AUDIT.md` |
| Visible marker on text cut at 32,000 characters | Proposed but not implemented | `EXCEL_COMPATIBILITY_VALIDATION.md` |
| pip-audit / npm audit CI job; hashed Python lock | Proposed but not implemented | `DEPENDENCY_SECURITY_AUDIT.md` |
| Brand-neutral fixtures in the two files the lint change touched | Tested and verified | the host-audit tests pass with `example-shop.test` |

## 3. Test results

### Backend (pytest)

| Where | Tree | Result |
|---|---|---|
| Local, Linux, Python 3.13, PostgreSQL 16 | `d816648` (#154 code; later commits docs-only, checked with `git diff --name-only`) | **3168 passed, 0 failed, 0 skipped** (26 min 47 s) |
| CI #152 `765c203` | Linux 3.11 / 3.12 / 3.13 | 3159 / 3159 / 3159 passed |
| | macOS 3.12 | 3159 passed |
| | Windows 3.12 | 3154 passed, 5 skipped (POSIX-signal tests, skipped on Windows by design) |
| CI #153 `d1f131e` | Linux 3.11 / 3.12 / 3.13 | 3159 / 3159 / 3159 passed |
| | Windows 3.12 | 3154 passed, 5 skipped |
| | macOS 3.12 | first attempt: no runner was assigned (GitHub capacity, no test ran); re-run: 3159 passed |
| CI #154 `e3c8736` | Linux 3.12 | 3168 passed |
| | Linux 3.11 / 3.13 | 3168 / 3168 passed |
| | macOS 3.12 | 3168 passed |
| | Windows 3.12 | 3163 passed, 5 skipped |

Baseline before this phase: 3159 (the 9 new tests make 3168).

### Frontend

| Check | Result (tree `d1f131e`; `web/` unchanged after it) |
|---|---|
| `npm run lint` | 0 errors, 225 warnings (cap 225) |
| `tsc --noEmit` | clean |
| Vitest | 15 files, 97 tests passed |
| `npm run build` | succeeds; `web/dist` unchanged |

### Other
- `ruff check .`: All checks passed.
- Excel pack: 6/6 PASS.
- pip-audit: 1 advisory, not reachable, no fix.
- npm audit: 13 packages (same as `main`).

## 4. `main` after the Sitemap QC merges

| Run | Commit | Result |
|---|---|---|
| 52058113004 | `5da12ff` (#149) | passed |
| 52058197215 | `7b22849` (#150) | cancelled by GitHub (superseded pending run) |
| 52058229436 | `496a5f2` (#151) | **passed** on every job (Linux 3.11/3.12/3.13, macOS, Windows, wheels) |
| 52039771242 | `df3f315` (#148) | all passed except macOS, which got no runner (capacity) |

## 5. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| A removed unused import was used dynamically | Low | grep for attribute access before removal; full suites pass on three platforms |
| ESLint warning cap blocks an unrelated PR that adds a warning | Intended | fix the warning, or lower/raise the cap in review with a reason |
| PR #146 and #153 both change `web/package.json` and the lockfile | Certain to conflict | merge #146 after #153, regenerating the lockfile |
| Excel shows a repair prompt on some report | Unknown | the Windows procedure; structural check on every test workbook |
| macOS runners not assigned (GitHub capacity) | Recurring | re-run the job; a platform is only reported as passed when its job ran |

## 6. Recommended merge order

#152 → #153 → #154 (stacked; each retargets to `main` after the previous merge), then refresh and merge #146.
