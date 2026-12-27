# Engineering quality baseline

| | |
|---|---|
| Date | 2026-12-27 |
| Baseline commit | `main` **`496a5f2`** (merge of PR #151) |
| Purpose | The starting point of the Engineering Quality phase: exact commits, CI state, tooling and known gaps before any change |

## 1. Sitemap QC pull requests (all merged)

| PR | Content | Head tested in CI | Merge commit (main) |
|---|---|---|---|
| #149 | P0: sitemap fix verification | `b6f77c5`: Linux 3097 passed; Windows 3092 passed, 5 skipped | `5da12ff` |
| #150 | P1: Sitemap files screen, bounded download retries | `87ab136`: Linux 3121; Windows 3116 + 5 skipped | `7b22849` |
| #151 | P2: W3C `<lastmod>` forms, missing/future counts, report consistency | `bed1a60`: Linux 3159; Windows 3154 + 5 skipped | `496a5f2` |

`main`'s tree at `496a5f2` is identical to `bed1a60`'s tree (`git rev-parse 496a5f2^{tree}` = `bed1a60^{tree}`), so the CI results of #151 apply to it. A local full run on that code (`827d22f`, same source) gave 3159 passed, 0 failed, 0 skipped.

## 2. CI on `main`

| Run | Commit | Result |
|---|---|---|
| 52039771242 | `df3f315` (#148) | Linux 3.11/3.12/3.13, Windows and wheels passed. **macOS: "The job was not acquired by Runner of type hosted even after multiple attempts"**: runner capacity, not a test failure |
| 52058113004 | `5da12ff` (#149) | in progress at baseline time |
| 52058197215 | `7b22849` (#150) | cancelled by GitHub: a newer pending run in the same concurrency group replaces a pending one |
| 52058229436 | `496a5f2` (#151) | pending (waits for the `5da12ff` run; `main` runs are never cancelled in progress) |

Each PR head had full green CI before merge; the post-merge `main` runs were still queued or running when this baseline was taken.

## 3. Branches and working trees

- The primary checkout (`feature/qc6-seo1c2-mobile-hreflang` at `a75d398`) is clean and was not touched.
- All scratch worktrees are clean and pushed; none was deleted.
- Open PRs at baseline: **#146** (React Router 7 and dev toolchain security updates), which now conflicts with `main` in rebuilt `web/dist` assets only.
- Issue #77 is open and untouched.

## 4. Test and CI configuration

| Area | Configuration |
|---|---|
| Backend tests | pytest 9.1.1, `testpaths = ["tests"]`, `pythonpath = [".", "engine", "tests"]`; PostgreSQL via `QC6_TEST_DATABASE_URL`; every workbook a test writes passes the structural Excel check |
| Frontend tests | Vitest 2.1.8 + jsdom, 15 files, 97 tests; `tsc --noEmit` in `npm run build` |
| CI (`.github/workflows/ci.yml`) | push to `main`, every pull request, manual. Jobs: Linux full suite on Python 3.11, 3.12 (+ web build, Vitest with coverage), 3.13; wheels for macOS, Windows, Linux; macOS 3.12 full suite; Windows 3.12 full suite (blocking) |
| Lint | **none**: no Ruff, flake8 or ESLint configuration, no lint step in CI |
| Types | `tsc` strict for the web app; no Python type checker configured |

## 5. Lint findings at baseline (measured, nothing changed)

| Tool | Rule set | Findings |
|---|---|---:|
| Ruff 0.17.8 | default, no configuration | 5,451 (319 files, about 78,000 lines) |
| Ruff | correctness core `E4`, `E7`, `E9`, `F` | 212 |
| Ruff | bugbear `B` | 384 (162 are FastAPI `Depends` false positives) |
| ESLint 10 + typescript-eslint + react-hooks 7 | recommended | 163 errors, 63 warnings (86 files) |

What was adopted and fixed is in `PYTHON_LINTING_GUIDE.md` and `FRONTEND_LINTING_GUIDE.md`.

## 6. Dependencies and advisories at baseline

| Ecosystem | Result |
|---|---|
| Python (pip-audit, 47 packages) | 1 advisory: pillow 13.0.0, GHSA-rr9w-vmjp-9cg9, not reachable; no fixed release |
| Web (npm audit) | 13 packages, 33 advisories (4 critical, 3 high, 6 moderate by package); 2 runtime packages (react-router), the rest dev tooling. All addressed by open PR #146 |

Details: `DEPENDENCY_SECURITY_AUDIT.md`.

## 7. Documentation present

`docs/sitemap-qc/` (v1.1 package), `docs/release/` (Phase 6 readiness, 2026-12-26 readiness), `docs/security/DEPENDENCY_AUDIT_2026-12-26.md`, `docs/implementation/EXCEL_VALIDATION.md`.

## 8. Limitations of this baseline

- Microsoft Excel is not available in this environment or in CI.
- The post-merge `main` CI runs had not finished. Their result is reported in `RELEASE_READINESS_REPORT.md` if known by then.
- A prohibited reference was present in a host-policy docstring and its test fixtures, in two files the Python lint change touched. It was replaced there with `example-shop.test`. Three older documents outside this phase's scope still contain it, listed here for a separate cleanup without repeating the reference: `docs/implementation/PHASE_3_3_EXCEL_PRESENTATION.md`, `docs/implementation/PHASE_3_3_EXCEL_PRESENTATION_IMPLEMENTATION_PLAN.md`, `docs/unification/U1_UNIFIED_ARCHITECTURE.md`.
