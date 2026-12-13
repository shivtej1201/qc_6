# Implementation status

| Phase | Status |
|---|---|
| 0 — Repository audit and baseline | Done (this file, `FEATURE_GAP_MATRIX.md`, `SEO_SPIDER_ROADMAP.md`, `REPORT_OPTIMISATION_PLAN.md`) |
| 1 — Native spider gaps | Implemented and validated on `feature/qc6-native-spider-phase1`; **awaiting review** (not merged) |
| 2 — Technical checks | Not started |
| 3 — Issue engine and scoring | Not started |
| 4 — Report data and accuracy | Not started |
| 5 — Formats | Not started |
| 6 — History | Not started |
| 7 — UX | Not started |
| 8 — Scale and production | Not started |

## Phase 0 — 12 Dec 2026

* **Files modified**: none in the application. Added `docs/implementation/*.md`.
* **Existing functionality reused**: all; nothing was changed.
* **New functionality**: none.
* **Database changes**: none. **API changes**: none.
* **Tests executed**: full suite, `python -m pytest tests` on Postgres 16 — **260 passed in 10 min 25 s**.
* **Benchmark** (stand-in site, 5,000 pages, Full check, Standard 12 req/s): 10 min 18 s end to end; crawl 8 min 52 s
  (93% of the agreed rate); post-crawl analysis ~35 s; executive report 0.22 s + PDF 0.46 s; one-sheet XLSX 7.8 s,
  full workbook 11.6 s, management workbook 4.6 s; every screen API call < 0.3 s.
* **Report reconciliation spot check** on that run: Excel KPIs equal the crawl file (5,651 links = 5,501 + 100 + 50;
  214,970 placements; 2,000 images); 2 template fixes are counted on 5,000 pages from 25 measured.
* **Remaining issues** (details in the gap matrix): no spider mode; ~70 V5 checks reported as generic fixes with
  lost severity; executive report not stored per check and mislabelled formula; no technical PDF; failed pages can
  verify fixes; projected counts not labelled; no automated reconciliation test; history lacks persistent / per-rule /
  category changes; no 100K+ V6 benchmark.

## Phase 1 — 12 Dec 2026 (native spider, crawl depth, unified indexability)

Design: `PHASE_1_TECHNICAL_DESIGN.md` (sections 1–8, design review 9.1–9.16, as built 9.17, results 9.18).

* **Summary.** Spider mode in the existing `OnPageAuditEngine` (no second crawler): internal links of parsed pages
  become audited source pages, with crawl depth, max depth and max pages. Admission is atomic (`_admit` + a SQLite
  unique index on `dedup_key`); every page keeps its minimum known depth without a refetch. One indexability
  evaluation (`qc6/indexability.py`) with a separate crawlability field; robots-blocked = unknown. Spider mode is
  never switched on automatically (`NO_SEEDS`). One crawl accounting (`crawl_figures`).
* **Files modified** (30, excluding the built `web/dist`): engine `engine/qcv5/crawler/on_page_audit_engine.py`;
  `qc6/indexability.py` (new), `qc6/presets.py`, `qc6/workers/runner.py`, `qc6/workers/coverage.py`,
  `qc6/inventory.py`, `qc6/compare.py`, `qc6/crawl_file.py`, `qc6/report.py`, `qc6/inspector.py`, `qc6/api/app.py`;
  migration `qc6/db/migrations/029_spider_indexability.sql` (new); web `web/src/api.ts`, `views/Live.tsx`,
  `views/Pages.tsx`, `views/Settings.tsx`, `styles/app.css`; scripts `scripts/bench_spider.py`,
  `scripts/bench_admission.py` (new); tests `tests/spider_site.py`, `test_spider.py`, `test_spider_admission.py`,
  `test_spider_recovery.py`, `test_spider_config.py`, `test_indexability.py`, `test_e2e_spider_ui.py` (new),
  `test_spider_extras.py` (one added assertion); docs under `docs/implementation/`.
* **Unchanged by design:** issue identity, issue rules, scoring weights, report architecture, worker architecture,
  rate limits / concurrency, robots.txt and Crawl-delay handling, SSRF guard, pause/resume. No Redis, no Celery.
* **Database.** PostgreSQL migration 029 (follows 028, the latest on main): `pages.crawl_depth`, `discovery_source`,
  `discovered_from`, `indexability`, `indexability_reason`, `crawlability` (all nullable; older checks read as "not
  recorded") and indexes `(run_id, indexability)`, `(run_id, crawl_depth)`, `(run_id, crawlability)`. Rollback SQL is
  in the file header. Verified: fresh database (suite), existing database with main's 28 migrations and 2,000 page
  rows (applies, rows kept, rollback works, re-apply idempotent). SQLite working file: `dedup_key` column + partial
  unique index, back-filled on resume (first row per key wins; legacy duplicates stay unkeyed; tested).
* **API (additive).** Site settings and run options `spider`, `max_depth` (validated 0–100); inventory filters
  `indexability`, `reason`, `crawl_depth`, `crawl_depth_max`, `source`, `crawlability`; sort keys `crawl_depth`,
  `indexability`, `source`, `crawlability`; page rows carry `crawlability`, `discovered_from`, `redirect_hops`; CSV
  adds those columns; run progress adds `urls_discovered`, `pages_fetched`, `pages_audited`, `pages_pending`,
  `pages_blocked`, `pages_failed`, `pages_http_error`, `deepest_depth`, `current_depth`; summary `spider` block; a
  failed run without seeds has `summary.error_code = "NO_SEEDS"`; indexability summary adds `by_crawlability`;
  compare adds a `crawlability` kind.
* **Frontend.** Settings → Discovery (spider toggle, deepest crawl depth, most pages); Live crawl figures (discovered,
  fetched, audited, pending, blocked by robots.txt, fetch failed, HTTP errors, depth); All pages columns
  Indexability, Crawlability, Crawl depth, Found via (parent URL on hover) and the matching filters. Sitemap-only
  sites are unchanged (spider off by default; `test_spider.py::test_spider_off_keeps_sitemap_only_behaviour`).

### Tests

Command (fresh PostgreSQL 16 database, commit `488c3e3`):

```
QC6_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:5440/qc6_full python -m pytest -q -p no:warnings -rfEs tests
```

Result: **347 passed, 0 failed, 0 skipped, in 714.4 s (11 min 54 s)**. Includes the Playwright suites
(`test_e2e_ui.py` with axe, `test_e2e_signin.py`, `test_e2e_spider_ui.py`), migration tests, API tests, and the
Phase 1 files. Frontend: `cd web && node_modules/.bin/tsc --noEmit -p . && npm run build`, clean. Repetition of
timing-sensitive tests: SIGKILL recovery 20/20; concurrent admission / depth / pause tests 3/3 runs.

### Benchmarks (stand-in site on 127.0.0.1, Page check, Standard preset 12 req/s, images on)

Commit `488c3e3` except the 5K sitemap column (commit `bfd5c59`; the later commits do not touch sitemap-only code
paths). Each mode in its own process.

| Measure | 5K sitemap | 5K spider | 10K sitemap | 10K spider |
|---|---|---|---|---|
| End to end (s) | 534.5 | 536.1 | 975.0 | 977.1 |
| Crawl (s) | 496.3 | 496.4 | 913.0 | 913.1 |
| Achieved req/s | 11.99 | 11.99 | 12.0 | 11.99 |
| HTTP requests | 7752 | 7752 | 12752 | 12752 |
| URLs discovered | 5000 | 5351 | 10000 | 10351 |
| Pages admitted by links | 0 | 350 | 0 | 350 |
| Pages fetched | 5000 | 5351 | 10000 | 10351 |
| Pages audited | 5000 | 5301 | 10000 | 10301 |
| Links seen / duplicates | n/a | 214,200 / 198,550 | n/a | 424,200 / 393,550 |
| Robots-blocked | 0 | 0 | 0 | 0 |
| HTTP errors | 0 | 50 | 0 | 50 |
| SQLite flush avg / p95 (ms) | 26.36 / 52.76 | 28.47 / 53.4 | 33.13 / 59.15 | 33.28 / 55.92 |
| PostgreSQL import (s) | 2.97 | 2.93 | 5.81 | 6.01 |
| Engine RSS peak (MB) | 284.4 | 289.0 | 312.3 | 317.5 |
| Process peak RSS (MB) | 547.5 | 516.9 | 711.2 | 710.8 |
| Spider structures (bytes / per URL) | n/a | 2,127,230 / 397.5 | n/a | 3,664,750 / 354.0 |
| Spider queue wait p50 / p95 (s) | n/a | 466 / 471 | n/a | 882 / 888 |
| Depth corrections | n/a | 0 | n/a | 0 |

Comparable earlier measurements (same machine type, same site, same driver):

| Measure | Pre-review Phase 1, 5K sitemap | Pre-review Phase 1, 5K spider | Final, 5K sitemap | Final, 5K spider |
|---|---|---|---|---|
| End to end (s) | 533.9 | 535.1 | 534.5 | 536.1 |
| Crawl (s) | 496.3 | 496.3 | 496.3 | 496.4 |
| SQLite flush avg / p95 (ms) | 25.8 / 48.9 | 26.3 / 49.3 | 26.36 / 52.76 | 28.47 / 53.4 |
| PostgreSQL import (s) | 2.67 | 2.75 | 2.97 | 2.93 |
| Engine RSS peak (MB) | 286 | 289 | 284.4 | 289.0 |
| Process peak RSS (MB) | 559 | 571 | 547.5 | 516.9 |

Reading: the corrections cost no crawl time (the crawl is bound by the agreed 12 req/s; both modes send the same
7,752 / 12,752 requests). SQLite flush p95 is ~3–4 ms higher at 5K (within run-to-run noise at 10K, where spider is
lower than sitemap). No performance improvement is claimed. The Phase 0 baseline (10 min 18 s for 5,000 pages) was
a **Full** check with real-visitor stages and is **not comparable** with these Page checks. The stand-in site has
no robots.txt-disallowed pages (robots-blocked accounting is covered by tests). The 50 HTTP errors in spider mode are
link-only 404 pages the sitemap run only link-checks. Spider queue wait is long by design: link-found pages (depth 1)
wait behind all 5,000 / 10,000 sitemap seeds (depth 0).

### Admission memory (`python scripts/bench_admission.py 50000 100000 300000`, no network)

| URLs | Spider structures | Bytes / URL | tracemalloc current / peak | RSS growth | SQLite file (bytes / URL) | Admit / write µs per URL |
|---|---|---|---|---|---|---|
| 50,000 | 20.4 MB | 407 | 14.0 / 43.0 MB | 129.4 MB | 43.5 MB (869) | 61.2 / 61.4 |
| 100,000 | 38.6 MB | 386 | 25.5 / 85.9 MB | 254.3 MB | 86.7 MB (867) | 63.7 / 78.2 |
| 300,000 | 110.4 MB | 368 | 70.0 / 254.1 MB | 588.4 MB | 263.5 MB (878) | 68.9 / 94.5 |

The spider's own structures measure **~370–410 bytes per URL (110 MB at 300K)**: the earlier 30 MB estimate was
wrong by ~3.7x. Below the 256 MB threshold set in 9.5, so the compact key form was not built. RSS growth is larger
than the structures because it includes the benchmark's own input list and the row dicts held until each write
(freed memory is not returned to the OS); tracemalloc peak is dominated by those transient rows.

### Defects found and fixed during validation

1. Depth-fix `UPDATE` did not use the dedup-key index (bound key cannot prove the partial-index condition): now
   `SEARCH USING INDEX idx_opsp_dedup`.
2. Settings help text still described the removed no-sitemap fallback.
3. The final progress snapshot did not carry `spider=true`, so short spider runs showed "Crawl depth" instead of
   "Deepest depth" on Live.
4. Benchmark scripts did not clean temporary files on exceptions / SIGTERM.
5. CI timing flakes in UI tests (test-only fixes): the Phase 1 UI test read the table header before it rendered;
   the axe step in `test_e2e_ui.py` did not wait for GSAP fades (requestAnimationFrame + inline opacity are invisible
   to `getAnimations()`), so on a macOS runner a half-faded Settings group was measured as low contrast. The new
   Discovery group made the reveal stagger longer. Both waits are fixed; no assertion was removed or relaxed.

### Known limitations and deferred work

* Benchmarks use a local stand-in site, not production CDN latency; 100K+ end-to-end spider crawls **NOT RUN**
  (memory is measured by the admission benchmark instead).
* A page beyond `max_depth` that the final depth pass later admits gets its earlier link-status check plus one page
  fetch (two requests, one audited row).
* Canonical / hreflang targets are not spider seeds; JavaScript-only links are not discovered; no per-directory
  depth limits (roadmap, later phases).
* A database that applied the pre-review 029 from this branch (never merged) must drop its `schema_migrations` row
  for 029 to receive the two added columns; main and production databases are unaffected.
* Housekeeping note: to free disk during this work, a 21 GB working folder from an earlier 300K speed benchmark run
  in this container (`/tmp/qc300_work`) and pytest temporary folders were removed; no database, repository or user
  data was deleted.

**Phase 1 status:** acceptance criteria met on the evidence above; ready for review, not merged.

## Phase 2 — 13 Dec 2026 (technical rule coverage, V5 mapping, issue identity, performance evidence)

Docs: `PHASE_2_RULE_COVERAGE_AUDIT.md` (audit, duplicate cases 8.10, behaviour changes 8.11, evidence 9.1),
`PHASE_2_IMPLEMENTATION_PLAN.md`, `PHASE_2_VALIDATION_REPORT.md` (results). Draft PR #59, stacked on Phase 1.

* **Rules and mapping.** 58 new rules (193 total). `qc6/domain/v5_map.py` maps all 127 audited V5 codes: 126
  specific, 1 intentionally skipped (`CLASSIFICATION_NEEDS_REVIEW`), 0 left on generic `PAGE_CHECK`/`LINK_CHECK`.
  Unknown future codes still fall back to the generic rule and are counted in `summary.unmapped_v5_codes`.
* **Identity.** Migration `030_fix_remaps.sql` and `qc6/remap.py` move existing fixes to their new rules
  (1:1 carry-over, 1:N split, collisions). Superseded fixes stay historical. Per-site advisory lock. Rollback:
  `scripts/phase2_identity_rollback.py`.
* **Duplicates.** `coverage.drop_overlaps` keeps the native finding when V5 reports the same issue (title/description
  pixels, near-duplicates, heavy assets). Remaining known cases are listed in audit 8.10.
* **Evidence.** `qc6/evidence.py` adds FIELD, LAB, REAL_BROWSER and CRAWLER_ESTIMATE measurements. They are
  written by PageSpeed/Lighthouse, browser visits and crawler timings/weights/CO2. They are read by the fix API,
  Insights, CSV/XLSX exports and the UI badges. Insights no longer calls browser visits "lab data".
* **Consumers.** Opportunity reasons, ticket groups, component labels and cross-page rules are updated. Scoring
  formula and weights are unchanged. Compare counts now match the compare list.

### Tests

Fresh PostgreSQL 16 database, commit `4abe666` (later commits are docs only):
**1273 passed, 0 failed, 0 skipped, in 716 s (11 min 56 s)**. This run includes the Playwright and axe suites.
`tsc --noEmit` and `vite build` are clean. Benchmarks and limitations are in `PHASE_2_VALIDATION_REPORT.md`
sections 3 and 6.

## Phase 3.1 — 13 Dec 2026 (trustworthy fix verification)

Branch `feature/qc6-phase3-1-fix-verification`. Gap G1 in the Phase 3 proposal.

* **Problem.** A check closed with `complete=True` once no page was still *pending*. Pages that failed (timeout,
  DNS, 5xx, 429, robots-blocked, 401/403) counted as done, so their open fixes were "not seen" and moved to
  `verified`. On the next healthy check the same fixes came back as `regressed`.
* **Rule.** A fix only moves to `verified` when every page it was last seen on gave a usable answer in this check:
  2xx (parsed), 404 or 410 (page removed; the event carries `detail.basis = "page_removed"`), or a redirect whose
  final status is one of those. Anything else (3xx still unresolved, 401/403, 429, 5xx, other 4xx, timeout,
  DNS/network, robots-blocked, not fetched, not parsed, unknown) holds the fix in its current status and writes one
  `unverified` event per fix per run (`detail = {pages, example, why}`). Pages not in the check keep the earlier
  rule (full check: verified; spot check: only covered pages).
* **Where.** `qc6/workers/analysis.py` (`page_outcome`, `page_outcomes`, `visit_outcomes`, `close_run(outcomes=)`),
  wired into coverage, visit, custom-JS and integration (Nu, LanguageTool, Lighthouse) closes. Journeys unchanged.
* **Insights.** `fix_flow` runs gain `verified_removed` and `unverified`. Held fixes never count as verified or
  regressed. Fix history shows "page removed" and "not checked this time" events.
* **No migration.** `fix_events.kind` is free text. No scoring, crawler or HTTP change. One extra indexed query per
  close (2–8 ms on a 10K-page run).

### Hardening (same branch)

* **Page limit.** "Nothing pending" means processing finished, not that every page was reached. The page limit can
  cut the sitemap, a URL list or the spider seeds (`runs.options._truncated`, set at discovery), or stop spider
  admission (`summary.spider`: links refused for the limit, or inventory full, which also survives a resume). A
  check cut short this way closes like a spot check over the pages it reached. Fixes on unreached pages keep their
  status, and the coverage `lifecycle` shows `coverage_partial`. Spot checks and checks that weren't cut are
  unchanged.
* **Visits.** `visit_stage._all_results` (used after a resume) built `VisitResult` positionally, so every field
  after `vitals` was shifted by one (a11y read as `lcp_element`, `duration_ms` read as `error`). It now uses
  keyword arguments, and the latest row per page and device wins. A visit with status `ok` but no HTTP answer is
  inconclusive (`visit_no_response`).
* **Page fetches for integrations.** `extras.fetch_page` returns `(html, reason)`. It catches httpx errors, socket
  errors and SSRF refusals (reason `fetch_error: <Exception>: <message>`, kept in the report); programming errors
  still raise. Before, a DNS or connection error escaped and failed the whole integrations stage. `fetch_html`
  keeps its signature for the AI and brief endpoints.
* **Journeys.** Journey closes only touch `JOURNEY_FAILED` fixes (source `journey`), keyed by journey name. A
  journey fix is now verified only when that journey ran and passed in this check. Before, a run limited to
  `journey_ids`, or a disabled or deleted journey, verified the fixes of journeys that never ran. A journey that
  errors (could not run) is still reported as failed (existing behaviour).

Tests: `tests/test_fix_verification.py` (81 tests).
