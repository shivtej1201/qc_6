# Phase 2 — Implementation plan

Depends on: the audit in `PHASE_2_RULE_COVERAGE_AUDIT.md` (inventory, identity strategy, evidence proposal).
Status: **plan only. Implementation starts after review of audit section 8 (historical identity).**

## Principles

* One issue engine: V5 rows keep flowing through `map_issue` -> `Item` -> `apply()` -> `fixes` / `findings`.
  No new tables, queues or workers; crawler concurrency and crawl semantics untouched.
* The mapping is data: one table (`V5_MAP` in `qc6/domain/v5_map.py`) from V5 code (+ element category where it
  matters) to V6 rule and how to build the subject / value. `map_issue` becomes a lookup over that table, built
  once at import (no per-row registry scans).
* Every new rule uses the existing `Rule` model (`code, scope, severity, dimension, title, why, fix, verify`) plus
  a new optional `source_codes` tuple (the V5 codes it carries), exposed by `/api/rules`.
* Nothing is invented: titles use only values V5 produced (`detail`, status, target, anchor / alt text).

## Steps

| # | Work | Files | Verified by |
|---|---|---|---|
| 1 | 58 new rules with texts (title / why / fix / verify), `source_codes` on new and reused rules | `qc6/domain/rules.py` | registry tests: every rule renders with typical values, title <= 140 chars, severity / dimension in the taxonomy |
| 2 | `V5_MAP` + rewritten `map_issue`; explicit fallback for unknown codes, counted as `unmapped_v5_codes` in the run summary | `qc6/domain/v5_map.py`, `qc6/workers/coverage.py` | parameterised test over all 295 fixture rows: intended rule, severity, dimension, populated texts, evidence keeps `v5_rule` + `detail` + status + target |
| 3 | Legacy identity: `legacy_key()` per mapping; bulk rename in `apply()`; `remapped` / `superseded` events | `qc6/workers/analysis.py`, `qc6/domain/fixes.py` | Postgres tests: a database with generic fixes, findings, events, a ticket and statuses (open, verified, wont_fix) -> run with the new mapping -> same fix ids, statuses, first_seen, findings and events kept; verified one regresses; no duplicates; second run idempotent; 1:N split; spot check |
| 4 | Rollback script for renames (dry run + apply) | `scripts/phase2_identity_rollback.py` | test: rename -> rollback -> keys, rules, subjects identical to before |
| 5 | Consumers: `CROSS_PAGE_RULES`, `opportunity.CONTENT_SUBJECTS` (new + legacy form), ticket group names, components | `qc6/workers/analysis.py`, `qc6/opportunity.py`, `qc6/internal_tickets.py`, `qc6/components.py` | existing tests + new assertions |
| 6 | Evidence classification module and producers | `qc6/evidence.py`, `qc6/workers/extras.py`, `qc6/workers/visit_stage.py`, `qc6/workers/coverage.py`, `qc6/page_weight.py` | unit tests per producer: type, source, unit; absent metadata stays absent |
| 7 | Readers: Insights basis + per-metric type, Page vitals label, issue-details evidence badge | `qc6/insights.py`, `web/src/views/Insights.tsx`, `web/src/views/Page.tsx`, fix details view, `web/src/api.ts` | `tsc`, build, Playwright + axe (light and dark) |
| 8 | Exports: `evidence_type`, `evidence_source` columns in findings / fixes CSV and XLSX; specific rule names already flow through | `qc6/export.py`, `qc6/smt_report.py` | export tests reading the files back |
| 9 | Benchmarks: mapping + rename time at 5K and 10K pages, separate from crawl and report time | `scripts/bench_mapping.py` | recorded in the validation report |
| 10 | Full regression on a fresh database, frontend build, Playwright, migration tests; docs | `docs/implementation/*` | `PHASE_2_VALIDATION_REPORT.md` |

## Not in Phase 2

Scoring, priority or effort changes; Phase 3 history comparison; AI remediation; the canonical / hreflang double
report (audit defect 4); severity changes to existing rules.
