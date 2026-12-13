# Phase 2 — Implementation plan

Depends on: the audit in `PHASE_2_RULE_COVERAGE_AUDIT.md` (inventory, identity strategy, evidence proposal).
Status: **the historical-identity mechanism (step 3) is implemented and tested, and is presented for review.
Bulk implementation (steps 1-2 and 5-10) starts after that review.**

## Principles

* One issue engine: V5 rows keep flowing through `map_issue` -> `Item` -> `apply()` -> `fixes` / `findings`.
  No new queues or workers; crawler concurrency and crawl semantics untouched. The only schema change is the
  additive migration 030 (`superseded` status, `fixes.superseded_by`, the `fix_remaps` ledger; audit section 7).
* The fix identity architecture (`fix_key`, `UNIQUE (site_id, fix_key)`, one upsert), the scoring formula and the
  Phase 1 code are unchanged.
* The mapping is data: one table (`V5_MAP` in `qc6/domain/v5_map.py`) from V5 code (+ element category where it
  matters) to V6 rule and how to build the subject / value. `map_issue` becomes a lookup over that table, built
  once at import (no per-row registry scans).
* Every new rule uses the existing `Rule` model (`code, scope, severity, dimension, title, why, fix, verify`) plus
  a new optional, last `source_codes` tuple (the V5 codes it carries; default `()`). There is **no `/api/rules`
  endpoint today** (the first version of this plan was wrong about that). Fix responses keep their shape, and
  `source_codes` is not added to them. A rules endpoint, if wanted, is a new read-only `GET /api/rules`: additive,
  with no existing client.
* Each `V5_MAP` entry declares its identity kind (`one_to_one` or `split`) statically. The `Item` carries
  `legacy = Legacy(key, kind, v5_code)`, and `qc6/remap.py` handles rename, supersede, collision, merge, tickets
  and rollback (audit section 8).
* Nothing is invented: titles use only values V5 produced (`detail`, status, target, anchor / alt text).

## Steps

| # | Work | Files | Verified by |
|---|---|---|---|
| 1 | **Done, for review.** 58 new rules with texts (title / why / fix / verify), `source_codes` on new and reused rules | `qc6/domain/rules.py` | `lint_copy()` clean (193 rules); scope / severity / dimension of all 58 equal the approved audit table (`test_v5_map.py::test_row_maps_to_the_approved_rule`); `source_codes` on all 61 mapped rules, empty on the rest (`test_source_codes_on_every_mapped_rule`) |
| 2 | **Done, for review.** `V5_MAP` + rewritten `map_issue`; explicit fallback for unknown codes, counted as `unmapped_v5_codes` in the run summary | `qc6/domain/v5_map.py`, `qc6/workers/coverage.py` | `tests/test_v5_map.py`: for each of the 295 fixture rows, the rule equals the audit proposal (`tests/fixtures/phase2_spec.py`), texts render with no unfilled `{field}`, evidence keeps `v5_rule` / `detail` / status; `legacy.key` equals the key of the frozen pre-Phase-2 mapping (`tests/fixtures/legacy_map_issue.py`) and the kind matches; unknown codes fall back flagged and counted; PostgreSQL run moving a site from old to new mapping |
| 3 | **Done, for review.** Legacy identity: migration 030; `qc6/remap.py` (rename 1:1 in place; supersede on split / collision / merge; ledger + events in `apply()`'s transaction; per-site advisory lock; group-ticket reconciliation in `close_run`); `superseded` excluded from open / close_run / page issues; UI status, details and history texts | `qc6/db/migrations/030_fix_remaps.sql`, `qc6/remap.py`, `qc6/workers/analysis.py`, `qc6/domain/fixes.py`, `qc6/internal_tickets.py`, `qc6/repo/pages.py`, `web/src/*` | `tests/test_remap_identity.py` (13 PostgreSQL tests, audit 8.7). Each V5_MAP row now has that test: `test_v5_map.py::test_legacy_key_is_the_key_the_row_had_before` (295 cases) |
| 4 | **Done, for review.** Rollback: dry run by default, `--apply`, `--site`, `--skip-incompatible`; refuses incompatible records; exit code 2 on refusal | `scripts/phase2_identity_rollback.py`, `qc6.remap.rollback` | the rollback tests in `tests/test_remap_identity.py`; CLI smoke-tested (dry run, exit codes) |
| 5 | **Done, for review.** Consumers: `CROSS_PAGE_RULES`, `opportunity.CONTENT_SUBJECTS` (new + legacy form), ticket group names, components | `qc6/workers/analysis.py`, `qc6/opportunity.py`, `qc6/internal_tickets.py`, `qc6/components.py` | full suite; `test_cross_page_rules_are_dropped_on_spot_checks`. Components need no change: `ev["component"]` is still computed from the V5 code |
| 6 | **Done, for review.** Evidence classification module and producers | `qc6/evidence.py`, `qc6/workers/extras.py`, `qc6/workers/visit_stage.py`, `qc6/workers/coverage.py`, `qc6/page_weight.py` | unit tests per producer: type, source, unit; absent metadata stays absent |
| 7 | **Done, for review.** Readers: Insights basis + per-metric type, Page vitals label, issue-details evidence badge (Field / Lab / Real browser / Crawler estimate). Field and lab values are never combined in one figure | `qc6/insights.py`, `web/src/views/Insights.tsx`, `web/src/views/Page.tsx`, fix details view, `web/src/api.ts` | **API:** `/api/fixes/{id}` and the Insights endpoint return each measurement's `type` and `source` for one finding per category. **UI:** Playwright reads the badge text for all four categories plus the corrected Insights wording; axe in light and dark. `tsc` and build |
| 8 | **Done, for review.** Exports: `evidence_type`, `evidence_source` columns in findings / fixes CSV and XLSX; specific rule names already flow through | `qc6/export.py`, `qc6/smt_report.py` | **CSV and XLSX** generated from a run that has one FIELD, one LAB, one REAL_BROWSER and one CRAWLER_ESTIMATE finding, read back (csv module / openpyxl): each row carries its own category and source; rows without measurements stay empty, never guessed |
| 9 | **Done.** Benchmarks: mapping + rename time at 5K and 10K pages, separate from crawl and report time | `scripts/bench_mapping.py`, `scripts/bench_remap.py` (PostgreSQL: baseline / remap / steady / per-site lock) | recorded in the validation report |
| 10 | Full regression on a fresh database, frontend build, Playwright, migration tests; docs | `docs/implementation/*` | `PHASE_2_VALIDATION_REPORT.md` |

## Added during implementation (approved stage: rules, map, duplicates, evidence)

* **Duplicate prevention** (`coverage.drop_overlaps`): a V5 finding a native check already reports on the same
  page is dropped and its old key travels on the native finding. Audit 8.10.
* **Compare count fix** and **target kept in evidence** for direct mappings. Audit 8.11.
* **Run summary** gains `unmapped_v5_codes` and `v5_duplicates_dropped`.

Actual results of this stage: `PHASE_2_VALIDATION_REPORT.md`.

## Test results (identity mechanism, actual)

Throwaway PostgreSQL 16, a fresh database for each full run.

| Run | Scope | Result | Duration |
|---|---|---|---|
| Full backend suite, before the group-ticket fix (`0e649b6`) | all tests except the 3 browser e2e files | **342 passed, 0 failed** | 8 min 29 s |
| Full suite, final code (identical to `754ded5`) | all tests **including** the browser e2e files (`test_e2e_ui.py` with axe, `test_e2e_signin.py`, `test_e2e_spider_ui.py`) | **364 passed, 0 failed, 0 skipped** | 11 min 39 s |
| `tests/test_remap_identity.py` | identity, tickets, consumers, rollback, migration | **17 passed** | 1.8 s |
| Frontend | `tsc --noEmit` and `vite build` | no type errors; build succeeded (only the content hashes of `web/dist` changed) | 2.7 s build |

Per-test detail: audit section 8.7. Migration results: audit section 7.

## Performance evidence categories (preserved end to end)

The four categories from audit section 9 are fixed: `FIELD` (CrUX via PSI, page or origin), `LAB` (PSI /
Lighthouse), `REAL_BROWSER` (QC's own Playwright visits), `CRAWLER_ESTIMATE` (response time, transfer sizes, CO2
model). One verification chain covers all of them: producer unit test -> stored `findings.evidence.measurements`
-> API response -> UI badge -> CSV and XLSX cell. Unknown metadata (CrUX sample size, collection period) stays
absent and is listed as a limitation.

## Not in Phase 2

Scoring, priority or effort changes; Phase 3 history comparison; AI remediation; the canonical / hreflang double
report (audit defect 4); severity changes to existing rules.
