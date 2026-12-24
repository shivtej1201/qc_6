# Phase 6 — Release readiness report

Branch `release/p6-readiness-report` (documentation only), stacked on Phase 5. **No release, tag, merge or
deployment was made.** This report says whether the stacked work (Phases 3.3 → 5) is ready for the owner to review and
merge, and what is still open. It describes the tree at the top of the stack; `main` is unchanged at `63de2b1`.

## Verdict

**READY WITH DOCUMENTED LIMITATIONS**

The work is implemented and tested locally on its final trees. There is no known wrong figure or unsafe behaviour,
and no unexpected cell difference in any workbook. The full backend suite passed locally on each phase's last code
commit (2,060–2,070 tests), and CI's Linux test job passed on every branch head (§3). It is not "READY" outright for
four reasons:
1. **Microsoft Excel has not opened the workbooks** (the Phase 3.3 look, the Phase 3.4 compacted files). Only
   openpyxl and LibreOffice 7 were used. That is why compaction ships off.
2. **macOS CI is incomplete.** Most macOS jobs are cancelled for lack of a runner. One run failed a timing test
   that this stack does not touch (§3).
3. **Python 3.11 is not covered by CI.** CI runs 3.12 only. One existing test file does not load on 3.11
   (pre-existing, §2). Phase 3.4 had a 3.13-only call that CI on 3.12 caught; it is fixed and tested on 3.11, 3.12
   and 3.13.
4. **Nothing is merged yet.** Seven stacked PRs await the owner's review, in order (§5, L6).

## 1. What the stack contains

| Phase | PR | Branch (base) | What | Code / docs |
|---|---|---|---|---|
| 3.3 Excel presentation | #105 | `report/p3-3-excel-presentation` (main) | Shared Excel style, Contents first, selective links, charts on real cells, About sheets | code + tests + docs |
| 3.4 Excel compression | #106 | `report/p3-4-excel-compression` (3.3) | Optional verified cell-address compaction, 67–81% smaller, off by default | code + tests + docs |
| 3.5 Report Centre | #107 | `report/p3-5-report-centre` (3.4) | Excel / PDF reports built in the worker's report loop, kept, with status / retry / history | code + UI + tests + docs |
| 4 Product audit | #108 | `audit/p4-product-consolidation` (3.5) | Read-only: screens, reports, settings matrices, P0–P3 backlog | docs only |
| 5 Reliability | #109, #110 | `reliability/p5-ticket-determinism` (4), `reliability/p5-download-menu-feedback` (5A) | F3: tie-breakers in ticket queries; F2: "Preparing…" in the Download report menu | code + tests + docs |
| 6 Readiness | #111 (this) | `release/p6-readiness-report` (5B) | This report | docs only |

## 2. Evidence by phase

Categories: Implemented · Tested locally · CI passed · Independently verified · Not tested · Blocked · Deferred.

| Phase | Implemented | Tested locally (exact tree) | CI (Linux, Python 3.12) | Not tested / limits |
|---|---|---|---|---|
| 3.3 | yes | 63 new tests. Full suite on `0e8b3cc`: 2,043 passed, 1 failed (pre-existing intermittent, F3, fixed in 5A). Every cell of 13 workbooks at 10K: 0 unexpected differences. LibreOffice opens all 13. | test passed (push and PR); macOS passed once on the push run | Microsoft Excel; owner review of the size exceptions (L2) |
| 3.4 | yes, **off by default** | 16 new tests. Full suite on `d5a0a00`: 2,060 passed. 0 cell differences; LibreOffice CSVs byte-identical. After the CI fix: compaction tests pass on Python 3.11, 3.12 and 3.13. | **first push failed** (see §3), fixed in `d1802ef`; test passed | Microsoft Excel (why it is off) |
| 3.5 | yes | 8 + 3 new tests, plus a browser step. Full suite on `5eb8865`: 2,068 passed. 10K: all 6 kinds built and kept. | test passed | Screen-reader pass with real assistive technology |
| 4 | docs | n/a (read-only audit) | test passed (unchanged suite) | — |
| 5A (F3) | yes | 2 new tests (one fails without the fix). Full suite on `5da0358`: 2,070 passed. 10K output and speed compared. | test passed | — |
| 5B (F2) | yes | 2 new Vitest tests, 79/79; e2e 23 passed. Full suite on `892ac32`: 2,070 passed. | test passed | — |

**Found and fixed during this work (before any merge):**
1. **Phase 3.4 on Python 3.11 / 3.12** (found by CI). `ZipInfo.compress_level` is Python 3.13-only. The fallback kept
   every original, but compaction could never apply on older Pythons. Fixed, tested on 3.11, 3.12 and 3.13, and
   merged up the stack.
2. **Phase 5A speed** (found by measuring before opening the PR). The first tie-breaker made Postgres walk the
   primary key: the ticket list 0.21 → 0.72 s, the attachment 1.13 → 1.70 s at 10K. Fixed without an index, so both
   are back to their old times.
3. **Download report menu layout** (found in the 10K screenshot). On `main`, every menu link ran its name into its
   description, because a responsive rule outranked the menu's own. Fixed in 5B.

**Pre-existing, not changed (recorded for the owner):**
- `tests/test_phase345.py` line 220 uses an f-string that needs Python 3.12. On Python 3.11, which the project
  declares it supports, that test file does not even load. CI uses 3.12 only, so it never shows. Fix: a one-line
  quote change, plus a 3.11 CI job. Not done here (outside these phases).
- macOS CI jobs are usually cancelled for lack of a runner.

## 3. CI

State when this report was written, for the head commit of each branch. "test" is the main Linux job: the full
backend suite, Vitest and the build, on Python 3.12. GitHub shows a run as failed if any job fails or is cancelled,
so the per-job results below are the useful ones.

| PR | Head | test (Linux) | wheels | macOS |
|---|---|---|---|---|
| #105 (3.3) | `4ec269c` | **passed** (push and PR) | passed | passed (push); cancelled (PR) |
| #106 (3.4) | `d1802ef` | **passed** (push and PR) | passed | cancelled (PR); **1 failed of 2,060** (push), see below |
| #107 (3.5) | `58fc7cc` | **passed** (push and PR) | passed | cancelled |
| #108 (4) | `0792218` | **passed** (push and PR) | passed | **passed** (PR); cancelled (push) |
| #109 (5A) | `3bdb048` | **passed** (push and PR) | passed | cancelled |
| #110 (5B) | `015a2e6` | **passed** (push and PR) | passed | cancelled |

**History.** On the first 3.4 push (`bfe764f`), test **failed**: 6 compaction tests, because of the Python 3.13-only
`ZipInfo.compress_level` (§2, item 1). The 3.5 and 4 heads that still lacked the fix failed the same way. Every
current head includes the fix.

**The one macOS test failure** is `tests/test_core.py::test_host_budget_enforces_rate`. It allows 0.7–1.6 s for a
rate-limit wait, and the macOS runner took 1.637 s. Neither that test nor the crawl code it checks changes anywhere
in this stack. It is a timing margin on a slow runner, so it is classed as **pre-existing**. As instructed, macOS was
not re-run. Most macOS jobs are cancelled because no runner is available.

## 4. Governance checks

| Rule | Status |
|---|---|
| No architecture rewrite; Postgres and SQLite kept; no Redis / Celery | Kept: the Report Centre reuses the `reports` table and the worker's report loop |
| No migration without approval | **None added** (the `reports.kind` column was already free text) |
| No change to crawler semantics, scoring formula or weights, fix identity, historical verification | None. F3 adds tie-breakers to ticket *display* queries only; which fix, finding or address is chosen when there is no tie is unchanged |
| No feature removed; existing download URLs work | All on-request endpoints unchanged; the Report Centre is additive; `POST /runs/{id}/reports` without a body behaves as before |
| Security kept (SSRF, sign-in, workspace isolation, CSRF header) | Unchanged; Report Centre downloads keep the workspace and path checks and add `nosniff` / `no-store`; tested |
| No dependency upgrade | None |
| No secrets or local databases committed | None (checked `git diff --stat` per branch) |
| Windows / macOS / Linux | No OS-specific code added; compaction uses `os.replace` and the standard zip module. macOS CI: one full pass (3.3 push, 4 PR), most runs cancelled for lack of a runner, one pre-existing timing failure (§3). Windows: not tested (no CI job, as before) |
| Benchmarks ≤ 10K | All on the 10K check |
| Real results reported; pre-existing failures separated | Phase 3.3: one intermittent failure, traced to pre-existing queries and fixed in Phase 5 with a test that fails without the fix. CI's first 3.4 failure reported and fixed (§2). macOS timing failure and the Python 3.11 test file classed as pre-existing, with reasons |
| No merge / release / deploy without approval | None made |

## 5. Known limitations and owner actions

| # | Item | Owner action |
|---|---|---|
| L1 | Excel not tested (3.3 look, 3.4 compacted files) | Open one workbook of each kind in Excel on Windows and macOS; then choose `QC6_XLSX_COMPACT` kinds |
| L2 | Phase 3.3 measured exceptions: hyperlinks make the SEO workbook +14.7%, the ticket attachment +53%, Schema +35%, Page_Weight +30% larger; package peak 51 → 89 MB | Keep the 10,000-row link threshold, or lower `QC6_XLSX_LINK_MAX_ROWS` |
| L3 | Compaction costs about 2 s per million cells (package +3 s) | Enable only where size matters (e-mail, downloads) |
| L4 | macOS CI has no runner | Re-run when a runner is available, or accept Linux CI |
| L5 | Phase 4 P2 / P3 items and two product decisions (one home for the score; Design system in the menu) | Choose which to schedule |
| L6 | Stack merge order | Merge in order 3.3 → 3.4 → 3.5 → 4 → 5A → 5B → 6, each after its CI and your review. After merging one, change the next PR's base to `main` (Edit, next to the title); its diff then shows only its own phase. Branches are not deleted. |
| L7 | `tests/test_phase345.py` does not load on Python 3.11 (pre-existing f-string) | Approve a one-line quote fix and a 3.11 CI job, or raise the stated minimum to 3.12 |
| L8 | macOS timing test `test_host_budget_enforces_rate` (0.7–1.6 s window, 1.637 s on the runner) | Re-run when a runner is free; if it recurs, widen the window (owner decision: it is an existing test) |

## 6. Not done

No release notes published, no tag, no deployment, no merge. Nothing was pushed to `main`.
