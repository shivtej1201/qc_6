# Phase 2 — Validation report

Branch `feature/qc6-technical-rule-coverage-phase2`, stacked on `feature/qc6-native-spider-phase1` (draft PR #59).
Every number below was measured in this container on 13 Dec 2026: throwaway PostgreSQL 16 on 127.0.0.1:5440, a fresh
database for each run. Nothing here is an estimate unless it says so.

## 1. Mapping coverage

Source: `tests/fixtures/v5_emissions.py`, one realistic row per V5 code and emission path (295 rows, 127 codes),
built from the emission sites in `engine/qcv5`.

| | Codes | Rows |
|---|---|---|
| Were generic (`PAGE_CHECK` / `LINK_CHECK`), now a specific rule | 91 | 168 |
| Already specific before Phase 2, unchanged | 35 | 126 |
| Intentionally not reported (`CLASSIFICATION_NEEDS_REVIEW`: internal bookkeeping) | 1 | 1 |
| **Still generic** | **0** | **0** |

* 58 new rules (193 rules in the registry, `lint_copy()` clean); 3 existing rules reused (`BROKEN_IMAGE`,
  `HEAVY_ASSET`, `SCHEMA_FIELD_MISSING`); 85 distinct rules reached from the fixture.
* Of the 168 rows that were generic: 71 move 1:1 (fix renamed in place, history kept), 97 split (generic fix
  superseded, one new fix per address or page).
* A code with no mapping still becomes a generic check, flagged `unmapped` in evidence and counted as
  `unmapped_v5_codes` in the run summary (tested with an invented code).
* Severity / scope / dimension of all 58 equal the approved audit table; every rule renders with no unfilled field.

## 2. Tests

| Run | Result | Duration |
|---|---|---|
| Full backend suite, fresh DB, **including** browser e2e + axe (`test_e2e_ui.py`, `test_e2e_signin.py`, `test_e2e_spider_ui.py`) | **1273 passed, 0 failed, 0 skipped** (run at commit 4abe666) | 11 min 56 s |
| `tests/test_v5_map.py` (per-row mapping, legacy keys, coverage, targets, duplicates, consumers, PostgreSQL move) | 899 passed | ~2 s |
| `tests/test_evidence.py` (producers, API, CSV, XLSX) | 9 passed | ~1 s |
| `tests/test_remap_identity.py` (identity: 1:1, split, collision, merge, repeat, concurrency, crash, rollback, tickets, migration) | 17 passed | ~2 s |
| Frontend `tsc --noEmit`, `vite build` | no type errors; build succeeded | ~3 s |

What the mapping tests prove, per fixture row (295 parameterised cases each):
* `test_row_maps_to_the_approved_rule`: the rule equals the approved proposal (`tests/fixtures/phase2_spec.py`,
  written independently of `v5_map.py`); texts render; evidence keeps `v5_rule`, `detail`, status.
* `test_legacy_key_is_the_key_the_row_had_before`: `legacy.key` equals the key the frozen pre-Phase-2 mapping
  (`tests/fixtures/legacy_map_issue.py`, verified identical to Phase 1's `map_issue` on all rows) produces;
  the kind (1:1 / split) matches the scope relation; the component (ticket grouping) is unchanged.
* `test_actual_target_address_is_kept`: the address V5 reported is the subject, the page or `evidence.target`.
* `test_all_127_codes_are_mapped_or_documented_as_skipped`.
* `test_generic_fixes_move_to_specific_rules` (PostgreSQL): run 1 with the old mapping, run 2 with the new one on
  the same site: no generic fix stays open, renamed fixes keep their id.

Browser: `test_evidence_badges_and_insights_wording` opens a fix with all four kinds and reads the badges (Field data,
Lab test, Real browser, Crawler estimate), checks Insights no longer says "lab data" and does say "not field data",
and runs axe on both views (no serious / critical violations).

## 3. Benchmarks (mapping, remap, per-site lock)

`scripts/bench_remap.py`: 8 V5 rows per page (5 page checks, 3 link / image checks with their own target), 10
templates, PostgreSQL. Apply + close_run only: no crawl, no report.

| | 5,000 pages (40,000 rows) | 10,000 pages (80,000 rows) |
|---|---|---|
| Map rows: old `map_issue` | 0.15 s | 0.37 s |
| Map rows: Phase 2 (`map_issues` + `drop_overlaps`) | 0.28 s | 0.60 s |
| Extra per row | 3.4 µs | 2.8 µs |
| **Before Phase 2**: apply + close_run of the generic items | 7.25 s | 15.22 s |
| **One-time remap run** (renames, supersedes, ledger, ticket reconciliation) | 16.94 s (apply 12.31 s) | 32.88 s (apply 24.57 s) |
| Ledger rows written | 15,050 | 30,050 |
| **Every later run** (steady state) | 6.43 s | 12.03 s |
| Two runs at once, **same** site (serialised by the lock) | 14.10 s | 25.34 s |
| Two runs at once, **two** sites (independent) | 8.17 s | 14.84 s |
| Lock statement alone (in its own transaction) | 208 µs | 195 µs |

Reading: the remap costs about one extra check's worth of apply time **once** per site; afterwards a check is no
slower than before (slightly faster here: fewer, more specific fixes). The per-site lock serialises two writers on
the same site (≈ the sum of both) and costs nothing across sites. `scripts/bench_mapping.py` (pure Python, fixture
mix) gave +2.7 µs / +3.2 µs per row at 5K / 10K rows.

## 4. Duplicate prevention, evidence, consumers

* Duplicates: four V5 / native pairs merged on the same page (audit 8.10), tested in
  `test_native_check_wins_over_the_same_v5_problem_on_the_same_page`, `test_heavy_asset_needs_the_same_file`; the
  remaining known cases are listed in audit 8.10.
* Evidence: five producers, four readers, exports (audit 9.1); tested from producer to API, CSV and XLSX cells
  (`test_evidence.py`, `test_extras.py::test_pagespeed_insights`) and in the browser.
* Consumers: cross-page rules dropped on spot checks; opportunity content reasons for the new rules count exactly
  like the generic form (same weight, scoring formula unchanged); ticket group names and per-address fix text for
  the new link rules; components unchanged for every V5 row; superseded records excluded from open lists, scores,
  page issues and ticket counts (identity tests).

## 5. Boundaries kept

No change to the crawler / spider, the V5 engine, the scoring formula or weights, priority / effort, queues or
workers. No Phase 3 work. Not merged, not deployed; PR #59 stays a draft.

## 6. Remaining risks and limitations

* Per-site lock: two checks of one site wait for each other (measured above).
* The one-time remap run costs about 2.3x a normal apply at 5K-10K pages; ~33 s at 10K pages in this container.
* Rollback leaves successor fixes in place; it needs workers stopped (audit 8.6, 8.9).
* Comments, owner and ticket link can still be set on a superseded fix through the API (the UI hides the actions).
* Superseded fixes have no retention rule.
* Duplicate reporting where V5 and native thresholds disagree, and the other cases in audit 8.10.
* `NOT_IN_SITEMAP` sits on the missing address, which in list mode may not be a checked page.
* PageSpeed Insights gives no CrUX sample size or collection period: absent, stated as a limitation.
* QC's INP is from one scripted key press: labelled an estimate.
* `META_REFRESH` is both a V5 code and a rule name, so its component stays "Page" to keep ticket groups stable.
* Benchmarks use a local database and synthetic rows; the fixture rows are realistic per emission path but not a
  production distribution.
