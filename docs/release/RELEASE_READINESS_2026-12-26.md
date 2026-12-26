# Release readiness, 2026-12-26 (post-merge hardening)

Baseline: `main` at `c34f7ea`, with every pending pull request merged (#118, #119, #129, #134, #142, #143, #144, #145).
This report keeps the earlier readiness reports as they are and adds what the hardening phase verified. No deployment
was made.

## 1. Status at a glance
| Area | Status | Evidence |
|---|---|---|
| Merged baseline | **verified** | every PR head is an ancestor of `c34f7ea`; full suite on `c34f7ea`: 3,057 passed, 0 failed (local, 27 min) |
| CI on `main` `c34f7ea` | **all green** | Linux 3.11 / 3.12 + web / 3.13, macOS, Windows (3,052 passed, 5 skipped, 0 failed), Wheels |
| Web dependency advisories | **0** after #146 (13 before: 4 critical, 3 high, 6 moderate) | `docs/security/DEPENDENCY_AUDIT_2026-12-26.md` |
| Python dependency advisories | 1 (Pillow `ImageMath`), **not reachable** from QC's code; no fixed release exists | same |
| Windows | full suite passes; CI job **blocking** from this PR (time limit 90 min) | `docs/implementation/WINDOWS_COMPATIBILITY.md` |
| Excel structure | every workbook the suite writes passes the structural check (275 workbooks, 0 problems); LibreOffice opens all 275 | `docs/implementation/EXCEL_VALIDATION.md` |
| Excel in Microsoft Excel | **not validated**: no Microsoft Excel on the test machines | checklist in the same doc |
| Broken-image entry (earlier report) | **unverified**: the evidence is not available (see §3) | |
| Performance | 125,000 pages in 38.7 min, peak 4.5 GB (25 % more pages than the old 100K run, 5 % more time) | `docs/audits/PERF_RELEASE_BENCHMARK.md` |
| 500,000 pages | **not run**: about 32 GB of disk needed, 21–23 GB free | same, §4 |

## 2. What changed in this phase
* **#146** (web): React Router 6.30.6 → 7.18.8 (the only fixed line), Vite 6.4.6, Vitest 4.1.12, jsdom 31.3.0.
  Two screens' markup was corrected so their accessible names keep a space (jsdom 31 reads them more strictly).
  `npm audit`: 0. Vitest 85/85; the browser tests on the rebuilt app: 75 passed.
* **This PR** (#147): the Excel structural check (`qc6/xlsx_check.py`) on every workbook the tests write; Windows CI
  blocking with a 90-minute limit and macOS 60; CI runs once per change (pull request, or push to `main`) and a newer
  push to a pull request cancels the older run; the testing guide; these documents; the benchmark driver
  (`scripts/bench_capacity.py`).

## 3. Known limitations (carried into the release)
1. **Excel**: the workbooks are checked against Excel's documented limits and open in LibreOffice; they have not been
   opened in Microsoft Excel. Run the checklist in `EXCEL_VALIDATION.md` on a machine with Excel before telling a
   customer the files open without a repair prompt.
2. **The broken-image entry** from an earlier client report stays unverified. The only report in the repository's
   history (removed later as client data) has no broken images and no image addresses among its broken links, and
   no issue or pull request names the image addresses. The image audit itself is covered by 46 tests, and the
   browser view never reclassifies a finding (`overrides_finding: false`). Re-test the case when the client's image
   addresses are available.
3. **Pillow advisory** GHSA-rr9w-vmjp-9cg9: no fixed version yet; QC never calls `ImageMath`. Upgrade when a fix ships.
4. **Coverage baseline**: Vitest 4 measures coverage differently (AST-aware). The figure fell from 45.6 % to 34.3 %
   of lines because the totals changed (4,349 → 2,725 statements counted), not because tests were removed. There is
   no coverage threshold; read the new figure as the new baseline.
5. **Bundle**: the entry chunk grew from 126 KB to 138.6 KB gzipped with React Router 7; the UI plan's budget is
   150 KB (not enforced by CI).
6. **Windows is slower**: about 2.3× the Linux time for the same suite; the job has 90 minutes for about 59.
7. **Requiring the checks for merge** is a repository setting (branch protection on `main`, none today). It is the
   owner's decision; this work does not change repository settings.

## 4. Before tagging a release
* Merge #146 and #147 once their checks are green (owner's decision).
* Optionally: the Excel checklist on Windows / macOS Excel, and branch protection with the six jobs required.
