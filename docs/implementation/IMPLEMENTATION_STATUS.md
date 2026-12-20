# Implementation status

| Phase | Status |
|---|---|
| 0 — Repository audit and baseline | Done (this file, `FEATURE_GAP_MATRIX.md`, `SEO_SPIDER_ROADMAP.md`, `REPORT_OPTIMISATION_PLAN.md`) |
| 1 — Native spider gaps | Merged (PR #58, `65c6355`) |
| 2 — Technical checks | Merged (PR #59, `0c6cc4c`) |
| 3.1 — Trustworthy fix verification | Merged (PR #60, `2d176bd`) |
| 3.2 — Report accuracy and score explanation | Merged (PR #61, `47aad90`) |
| 3.3 — Superseded fix hygiene | Merged (PR #62, `9e7c1a9`) |
| 3.4 — Per-check fix counts: measured vs projected, report reconciliation | Merged to `main` (PR #63, merge `659e94a`, 16 Dec 2026); post-merge review in `PHASE_3_4_POST_MERGE_REVIEW.md`; departure 5 approved as is, departure 2 approved for a follow-up change (scope: `PHASE_3_4_FIX_COUNTS_SCOPE.md`, revision 3, approved) |
| Later stages (roadmap Phase 3 items 2–3; report plan Phases 4–8) | Not started; each needs separate owner approval |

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
  `unverified` event per fix per run (`detail = {pages, example, why}`). Pages the check didn't inspect at all
  verify nothing (see "Final verification policy" below).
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

### Coverage safety (same branch)

The rule: a fix is verified only when its page (or journey) was actually covered by the check and the answer was
conclusive. A check finishing (nothing pending) is not proof that every relevant page was inspected.

* **URL lists cut before the check.** In the sitemap -> list -> crawl flow (also used by schedules and the command
  line), the list is made first and the check runs on it later. A list can lose pages when it is made: the sitemap
  reader stops at the page limit, or the intake refuses URLs over the limit. Lists now record this
  (`url_lists.note.truncated`). Lists made earlier still say it as `note.capped` or `intake.capped`, and both are
  read. `start_crawl` copies the reason into `runs.options._truncated`. That is stored with the run, so it
  survives pause, resume and repeated closes, and the check closes as partial. Before, a sitemap list became a
  whole-site check that verified the left-out pages' fixes by absence. Complete lists are unchanged. A list cut
  from a sheet or pasted text is a spot check and was already limited to its own URLs.
* **Spider depth.** A page the current check's depth limit kept out was not inspected. A spider check whose depth
  limit bit closes as partial (`spider_max_depth`). The signals are: links refused for depth, pages at the limit
  not followed, or, surviving a resume, a page of this run at crawl depth >= `max_depth`. A shallow check
  therefore leaves fixes found on deeper pages by an earlier check unchanged (no event). A later deep check that
  inspects the page verifies it. Pages within depth verify as before. Crawl depth and discovery are unchanged.
* **LCP element after resume.** `LCP_IMAGE_LAZY` is judged per template on at least half of the successful visits.
  The LCP element had no column, so visits stored before a pause came back without it. The template could then
  miss the majority, the finding disappeared, and `close_run` verified the fix (a wrong finding, wrong evidence
  and a false verification). It is now stored inside `visits.render_diff` under `_lcp_element` (no migration) and
  taken back out when visits are read after a resume. Visits stored before this change still lack it (handled below: held, never guessed).

### Final verification policy (same branch)

**Absence from discovery is never proof of resolution. Only direct, conclusive inspection can verify a page-level
fix.** A missing sitemap entry, a missing internal link, or a page absent from the crawl inventory, a URL list or
the spider's results says nothing about a fix. This now applies to complete, uncut checks as well as to cut ones.

| Page result in this check | Decision |
|---|---|
| 2xx fetched and parsed | eligible (verified if the problem is gone) |
| 404 / 410 on the page itself | eligible, verified as a page removal (`basis = page_removed`) |
| 3xx | eligible only by where it ended (`pages.http_status` is the final status); an unresolved redirect is held |
| 401/403, 429, 5xx, other 4xx, timeout, DNS/network, robots-blocked, not fetched, not parsed, unknown | held (`unverified` event) |
| Not discovered, not reached, excluded by depth, omitted by a cap | kept as is (no event) |

What each close treats as inspected:

* **Coverage, whole-site check** (`coverage.inspected_pages`): the pages the check has a record of (`pages` rows;
  failed ones are then held by their outcome), robots.txt when it answered 2xx or 404/410, and the sitemaps that
  supplied its pages (`options._sitemaps`). A fix is judged only when every page it was last found on is in that
  set. Cross-page rules (duplicates, orphans, sitemap membership, sitemap files) are judged only by a whole-site
  check the limits didn't cut (`close_run(judge_cross_page=)`); a cut check or a spot check leaves them as they are.
  `coverage_partial` is still reported for cut checks.
* **Coverage, spot check**: its own URLs, as before.
* **Visits** (`visit_stage.close_visits`): template fixes only for templates with at least one successful visit
  in this check (`close_run(templates=)`); a template not sampled, or whose visits all failed, keeps its fixes.
  JavaScript flags only from pages where the snippets ran on the visit.
* **Custom JavaScript stage** (`js_stage.close_js`): only pages the snippets ran on. A page left out by
  `js_max_pages` keeps its fixes; a page that didn't load holds them (`js_page_error`).
* **Integrations** (Nu, LanguageTool, Lighthouse): only the templates whose page was actually checked (one page
  per template, top 10 by size). Tool or fetch failures hold, as before.
* **Journeys**: only journeys that ran and passed, as before.

Held or kept fixes keep their status, owner, ticket, history and `updated_at`; no `verified`, `regressed` or
resolved event is written for them, and template fixes are not closed because some of their pages were absent.
Closing the same check twice gives the same result (the `unverified` event is written once per fix and check).
Phase 2 remap and `superseded` fixes are untouched.

**Visits paused before the LCP element was stored.** Successful visits now always store `_lcp_element` (empty when
the page reported none), so a successful visit row without the key is known to predate the change
(`VisitResult.lcp_known = False`); no element is invented for it. Per template, if the visits with a known element
can't decide `LCP_IMAGE_LAZY` on their own but the unknown ones could tip it, there is no finding and the
template's open `LCP_IMAGE_LAZY` fix is held (`unverified`, `why = lcp_evidence_missing`). When the known visits
decide it either way, the verdict stands.

**Follow-up, not built: direct recheck of previously known URLs.** A bounded pass that requests URLs with open
fixes which the check didn't rediscover would let a removed page (404/410) close its fixes. It is not built in
this phase because it would be a material change: the URLs would have to go through the crawl as extra seeds
(`discovery_source = 'recheck'`) to keep the same robots.txt, rate, concurrency, SSRF and redirect handling, and the
report, page counts and score would need to treat those pages as rechecked rather than discovered. Until then,
such fixes stay open until a check inspects their page.

### Verification-scope audit (same branch)

The audit checked which pages and resources each fix's verdict was actually drawn from. Gaps found and closed:

* **Visit template rules.** The 25 visits per template are a fresh random sample, and the device is random per
  visit. A template fix is now judged only when every page (and device) its last findings were recorded on had an ok
  visit in this check. If any of them was not visited, failed, was challenged or was not sampled, the fix keeps its
  status with no event. One successful visit of a different page decides nothing, and no sampling threshold is
  assumed. A page that still shows the problem, below the template's half-of-the-sample threshold, holds the fix
  (`still_seen`). `ACCESS_CHALLENGED` is host-level and is still judged by any challenge-free check.
  `CUSTOM_JS_FLAG` uses the same page-and-device rule.
* **Integrations (Nu, LanguageTool, Lighthouse/PageSpeed).** Sampling and requests are unchanged: one page per
  template, top 10 templates. Each fix is now judged only from the page it was found on, and only by a tool that ran
  and answered fully. These answers keep the fix:
  * the tool is not configured (nothing judged, no event);
  * the request failed (held with `<tool>_error`);
  * the answer was incomplete (held with `tool_incomplete`): Nu without a message list or with a
    `non-document-error`, LanguageTool without `matches`, a Lighthouse category score missing, or PageSpeed field
    data that is origin-only or missing a metric.

  Local Lighthouse has no field data, so it never judges `FIELD_EXPERIENCE_POOR`.
* **Coverage checkers that failed or didn't run.** Each rule is judged only on the pages its checker ran on. A fix
  whose last findings fall outside that set keeps its status with no event. The checkers covered are:
  * robots.txt lint;
  * the http -> https request (now a timeout is no answer, only a refused connection is);
  * the environment audit;
  * page weight;
  * security headers (only pages with headers);
  * link graph;
  * Search Console (spot checks, stale data, failure);
  * URL Inspection (only inspected URLs);
  * hreflang target checks;
  * semantic clustering (embeddings fallback or failure);
  * `ROBOTS_TXT_BLOCKS_ASSETS` when more than 5,000 assets would have been listed.

  A page whose own SEO / signal / semantic scan raised holds its fixes (`checks_incomplete`). So does every
  page when the image or pagination checks raised.
* **Rules that depend on another URL's answer** are now judged like cross-page rules, only by a spot-free, uncut,
  complete check:
  * canonical targets (broken / noindex / redirect);
  * hreflang targets;
  * links to noindex / non-canonical pages;
  * semantic similarity;
  * low relevance;
  * blocked assets.

  A link-target fix is kept when this check could not validate the target (`LINK_NOT_VERIFIED`, unresolved
  redirect, access denied, robots-blocked, or the V5 network-error codes).
* **Cross-page verdicts need every page to have answered.** In an uncut, complete check where any page failed (5xx,
  timeout, network or other non-final outcome), open cross-page and site-dependent fixes are held (`site_incomplete`)
  instead of verified. Removed pages (404/410) do not count as failures. This hold is strict: one failed page holds
  every unseen cross-page fix. Robots-blocked pages are handled rule by rule; see the acceptance audit below, which
  replaces the earlier blanket exemption.

No change was needed for:
* the other robots.txt rules (judged from the fetched file, or kept when the fetch failed);
* sitemap files and sitemap membership (both revised in the acceptance audit below);
* `NOT_IN_SITEMAP`: recorded on the linked URL itself, so a URL variant (tracking parameters) that the check doesn't
  fetch stays unchanged;
* orphans and duplicates, beyond the cross-page rules above;
* top-10 template selection;
* page removal, depth, caps, resume, LCP and superseded fixes.

A Lighthouse category with a null score used to be read as 0. That is fixed in the acceptance audit below.

### Final acceptance audit (same branch)

The machine-readable map of `rule_code -> checker -> scope level (page / page + device / template / host / whole
site) -> evidence source -> inspected scope -> conclusive result -> failed / skipped / incomplete behaviour` is
`qc6/domain/rule_checkers.py`. The reference [RULE_CHECKER_MAP.md](RULE_CHECKER_MAP.md) is generated from it with
`python -m qc6.domain.rule_checkers`. Tests check that:
* each of the 193 rules appears exactly once, and no rule is unmapped;
* the committed file equals the generated text, so it can't drift from the registry;
* a real coverage check hands every rule whose checker decides only some pages its own judged set.

Coverage takes its rule groups from that map. Six sitemap-file rules have no live V6 producer and are always
unchanged.

**Robots-blocked pages, rule by rule.** HTTP availability, crawl permission and evidence completeness stay separate.
A robots-blocked page is never marked successful or failed globally. Its own fixes are held by its page outcome, as
before. For other pages' fixes, it depends on the evidence each rule needs:

| Evidence the verdict needs | Rules | Robots-blocked page present |
|---|---|---|
| HTML / title / text of every page | title, description, H1 and content duplicates; `NEAR_DUPLICATE`; `SEMANTIC_SIMILAR`; `LOW_RELEVANCE`; `PRODUCT_DATA_MISSING` (template peers); `ROBOTS_TXT_BLOCKS_ASSETS` (assets of every page) | held (`robots_blocked_pages`). A product-data fix whose pages now have product data is decided by those pages. |
| Internal links / link graph | `ORPHAN_PAGE`, `DEEP_PAGE`, `NOT_REACHABLE_FROM_HOME` | judged. A link or path seen through fetched pages proves the fix; links on unread pages could only add to it. |
| Canonical / hreflang declarations of a target | `CANONICAL_TO_*`, `CANONICAL_CHAIN`, `HREFLANG_TO_*`, `HREFLANG_NO_RETURN_LINK`, `LINK_TO_NOINDEX`, `LINK_TO_NON_CANONICAL`, `PAGINATION_REL_NOT_RECIPROCAL` | unchanged only when the fix's own target is unread. Other fixes are judged. |
| Sitemap membership | `NOT_IN_SITEMAP`, `SITEMAP_SLASH_DUPLICATE`, `NOINDEX_IN_SITEMAP` | judged (sitemap files plus the URL's own page) |
| robots metadata only | `ROBOTS_TXT_*` (except `BLOCKS_ASSETS`), `SITEMAP_URL_BLOCKED_BY_ROBOTS` | judged from robots.txt / the URL's own outcome |

**Gaps found and closed:**
* **Unread targets.** These checkers skipped a target they hadn't fetched, so a fix's absence proved nothing:
  * canonical targets (`linkgraph.canonical_judged`);
  * hreflang targets (`site_checks.hreflang_judged`);
  * V5 hreflang return links: V5 skips any target without hreflang of its own;
  * links to noindex or non-canonical pages;
  * pagination reciprocity (`page_checks.reciprocal_judged`).

  Each rule is now judged only on pages whose targets were fetched. `NOINDEX` and `NON_CANONICAL` also need the
  target's HTML. `BROKEN` and `REDIRECT` also accept a validated link status.
* **Depth and reach.** `DEEP_PAGE` and `NOT_REACHABLE_FROM_HOME` are computed only when the home page is in the crawl,
  and only for pages reached from it. They are now judged only there.
* **Sitemap membership.** V5 compares links against the check's own source pages. A URL list is not the sitemap,
  and the spider makes every linked page a source. So `NOT_IN_SITEMAP` is judged only in sitemap checks with the
  spider off, and `SITEMAP_SLASH_DUPLICATE` only when the pages came from the sitemap.
* **Sitemap-file rules.** The lastmod, unavailable, duplicate-URL and too-large rules are only written from V5
  per-sitemap tables that V6 never fills. Their fixes exist only from imported V5 history, and a V6 check never
  judges them.
* **Scan records.** The parse-hook scan record is checkpointed once a minute, so a crash can lose a finished page's
  record. These rules are now judged only on pages that have one:
  * the SEO scan, page signals, images and pagination, and schema / EMI rules;
  * product fields, and only when product data exists.

  Near-duplicate and topic rules need every page's scan record.
* **Page weight.** `ASSET_NOT_COMPRESSED` was missing from the page-weight rule group, so an unmeasured check
  verified it.
* **Topic analysis not run.** When no page gave topic words, the topic analysis was skipped, but `SEMANTIC_SIMILAR`
  and `LOW_RELEVANCE` fell back to the generic whole-site decision and an old fix verified. Found in the release
  review; now unchanged.
* **Historical generic sitemap-file fixes (acceptance gate, F1).** V5 imports made before Phase 2 stored the six
  per-sitemap codes (`SITEMAP_LASTMOD_INVALID`, `SITEMAP_LASTMOD_FUTURE`, `SITEMAP_LASTMOD_MISSING`,
  `SITEMAP_FETCH_FAILED`, `SITEMAP_TOO_LARGE`, `SITEMAP_DUPLICATE_URLS`) as generic `PAGE_CHECK` fixes. V6 never
  produces these codes, so the fixes are never renamed. Their `SITEMAP_` subject made them cross-page, and a complete
  check that fetched the sitemap address as a 2xx page verified them. They are now always unchanged, like the specific
  rules (`rule_checkers.LEGACY_SITEMAP_FILE_SUBJECTS`).
* **Orphan check not run (acceptance gate, F2).** V5 checks orphan pages only when 2 or more source pages answered
  2xx. With fewer, no `ORPHAN_PAGE` is raised, and the fix verified although nothing was evaluated. Coverage now reads
  whether the check ran (`_v5_orphan_ran`). If it didn't, `ORPHAN_PAGE` fixes, specific or generic, are unchanged.
* **Generic forms of restricted rules (final audit, G2).** Pre-Phase-2 imports also stored V5 codes whose rule has a
  checker-specific judged set as generic `PAGE_CHECK` fixes (for example `NOT_IN_SITEMAP`, `TRAILING_SLASH_DUPLICATE`
  for `SITEMAP_SLASH_DUPLICATE`, `HREFLANG_NOT_RECIPROCAL` for `HREFLANG_NO_RETURN_LINK`, `LARGE_IMAGE` for
  `HEAVY_ASSET`, `STRUCTURED_DATA_NO_TYPE` for `SCHEMA_FIELD_MISSING`). The judged set restricted only the specific
  rule, so the generic fix verified while the specific one stayed open. A generic fix now takes the judged set of the
  rule its code maps to (`coverage.GENERIC_CODE_RULE`, `_generic_not_inspected`); this also covers generic
  `ORPHAN_PAGE`, which F2 wired by hand.
* **Image audit off (final audit, G1).** With the run option `images: false` (reachable through the API only; no
  screen or preset sets it), V5 skips the image audit and raises no image finding, but open image fixes were verified.
  Now every open coverage fix the image audit found (`BROKEN_IMAGE`, `IMAGE_ALT_MISSING`, a last finding with an `IMAGE_*`, `MISSING_ALT`, `EMPTY_ALT`, `LARGE_IMAGE`, `INVALID_IMAGE_URL` or
  `MIXED_CONTENT_IMAGE` code, image targets of the shared link rules included, and their generic forms) is unchanged,
  unless all its pages were removed or otherwise decided by their own outcome. This gap predates Phase 3.1.
* **Removal regression from the previous round.** A checker that skips a page (for example, weight for a 404) no
  longer hides that page's outcome. A 404 verifies as removed again, and a failed page is held with an event.

**Host-level challenge (`ACCESS_CHALLENGED`).** One successful sampled visit is not enough. A WAF can guard one
section only, and a failed, skipped or blocked-status visit (401 / 403 / 429 / 5xx) may be the challenge in another
form.
* Visits: the fix is verified only when no visit was challenged, every visit loaded, and the challenged page itself
  had an ok visit. If any visit didn't load (failed, skipped, no HTTP answer, 401 / 403 / 429 / 5xx), the fix is held
  (`visits_incomplete`). If the challenged page wasn't sampled, or is still challenged, the fix stays open.
* Coverage: the rule is site-wide. It is judged only by an uncut whole-site check in which every page answered,
  including the challenged page.
* Because the sample is random, a visit challenge fix can stay open for several checks. The direct-recheck follow-up
  would close this.

**Lighthouse completeness.** A category that is missing, has a null score or has no score key is now stored as
`None`, not 0. The rule is held (`tool_incomplete`) and no finding is raised, the same as a missing category or a
failed run. A real score of 0 stays 0. No missing measurement turns into a finding or a verification.

### Truncation sources

Partial coverage is decided at close time from data stored with the run, so a repeated close gets the same answer.
How each source behaves when a cap is reached exactly versus when URLs are actually omitted:

| Source | Stored as | Survives pause/resume | Cap reached exactly | URLs actually omitted |
|---|---|---|---|---|
| Sitemap reader `max_urls` (outer loop, with error) | `options._truncated` at discovery | yes (run options) | partial (conservative) | partial |
| Sitemap reader inner loop (stops silently) | same (`entries >= limit`) | yes | partial (conservative) | partial |
| URL list slicing (`kept[:limit]`) | same (`len > limit`) | yes | complete (nothing cut) | partial |
| Spider seed slicing | same (`max_pages_seeds`) | yes | complete | partial |
| Spider admission at `max_pages` | `summary.spider` (`rejected.limit`, `inventory_rows`) | yes (inventory re-counted on resume) | partial (conservative) | partial |
| Spider depth limit | `summary.spider` + max `pages.crawl_depth` | yes (crawl depth in `pages`) | partial (conservative) | partial |
| List creation (sitemap reader / intake) | `url_lists.note.truncated` -> `options._truncated` | yes | partial for a sitemap list at the limit (conservative) | partial |

Conservative means that coverage is treated as partial even if nothing beyond the cap existed. The only effect is
that fixes on pages absent from that check are not verified by absence. They stay open until a check that covers
them.

### Tests and performance

`tests/test_fix_verification.py`: 162 tests. They include end-to-end runs through the real worker and crawler:
a sitemap list cut at creation, then paused and resumed; a spider check cut by `max_pages`; a deep, then shallow,
then deep spider sequence; and a complete, uncut spider check after the only link to a page was removed. Policy
tests cover a page omitted from a complete sitemap check, a template fix with absent pages, cross-page fixes in
cut, spot and uncut checks, robots.txt, visit templates not sampled, legacy visit rows without the LCP element,
the JavaScript stage cap and page failures, and integration templates not checked. Mutation checks: restoring the
old absence rule, ignoring `templates`, ignoring `hold`, treating legacy LCP rows as known, dropping the JavaScript
page set and always judging cross-page rules each made tests fail, and they passed again when restored.
The scope audit added 23 tests:
* a template visit of another page, or on another device;
* below-threshold `still_seen`;
* the host-level challenge;
* integration fixes from another page, an unconfigured tool or an incomplete answer;
* `lab_complete`;
* site-dependent rules in cut, spot and `site_incomplete` checks;
* checkers that didn't run;
* the http redirect timeout;
* unvalidated link targets;
* a URL variant;
* an end-to-end check where the robots.txt lint and one page's SEO scan fail.

Each of the 13 mutations of the new rules made at least one of these tests fail.
The acceptance audit added 16 tests and rewrote 2:
* the checker map;
* robots-blocked duplicate, orphan, own-page and product cases;
* canonical / hreflang judged sets;
* a canonical fix with a blocked target;
* link-to-noindex targets;
* depth / reach without the home page;
* pagination reciprocity;
* sitemap membership by check kind;
* sitemap-file rules;
* V5 return-link judgement;
* removal through a skipping checker;
* coverage and visit challenge;
* Lighthouse and PageSpeed null scores;
* an end-to-end lost scan record.

The end-to-end failing-checkers test now also holds a duplicate title while `/private/x` is robots-blocked, then
verifies it once robots.txt allows the page. Each of 16 mutations of the new rules made at least one test fail.

The release review added 1 test and extended 2:
* the generated map must equal the committed file;
* the host challenge stays open while the challenged page is still challenged, and is held when a visit had no
  HTTP answer or a 503;
* in a real coverage check, every rule with a checker-specific judged set reaches the close with it, and the topic
  rules are unchanged when the analysis didn't run.

The acceptance gate added 5 tests:
* the legacy subjects equal V5's per-sitemap codes;
* each legacy generic sitemap fix stays open in complete checks, with and without `/sitemap.xml` fetched as a 2xx
  page, while unrelated generic fixes still verify;
* V5's orphan threshold (one 2xx page with a 404, a robots-blocked, a failed page; none; two);
* orphan fixes with the check not run (removed, blocked, failed other page), other whole-site rules unchanged, and
  verification once it runs;
* end to end through the worker and the V5 engine: only the home page answering 2xx keeps its orphan fixes open; with
  the other pages back, they verify.

The final audit added 5 tests:
* generic forms of five restricted rules stay open with their specific fixes while the rule is restricted, and
  verify once judged; a generic form of an unrestricted rule still verifies;
* the image-audit code set;
* images off keeps image rules, image targets of shared link rules (redirect, redirect chain, malformed URL, mixed
  content, large image) and generic image forms with no verified event, while the same non-image link rules and a
  generic non-image link fix verify, a removed page still verifies its image fix (`page_removed`), and images on is
  unchanged;
* end to end through the worker and the V5 engine: a still-broken image, its missing alt and a redirected image,
  found with images on, are unchanged by a check with images off, with no verified event (they used to verify).

Its 8 mutations (generic keep dropped, the judged set ignored, the images flag not wired, image keep dropped, image
codes in evidence ignored, generic image forms ignored, removed pages kept, the `IMAGE_` prefix dropped) each made a
test fail, as did the 22 earlier mutations rerun on the same tree. The earlier F2 generic orphan mutation was
replaced: generic orphan fixes now go through the general generic-form rule.
The owner's follow-up brief added 4 mutations, each caught: dropping the generic `NOT_IN_SITEMAP`,
`TRAILING_SLASH_DUPLICATE` or `HREFLANG_NOT_RECIPROCAL` mapping, and an image guard that holds every fix (non-image
link fixes included). With the 30 above, 34 mutations, all caught.

Its 4 mutations (legacy subjects not kept, a one-page orphan threshold, the specific and the generic orphan wiring)
each made a test fail, as did the 19 below, rerun on the same tree.

The release review's 19 mutations are the 16 above, plus a visit without an HTTP answer counted as clean, a drifted
map file, and the topic analysis falling back when not run. All 19 made a test fail. The return-link mutation had
survived until the wiring assertion was added.

On a 10K-page check with 2,000 open fixes (median of 5, inspected set plus `close_run`): complete 0.51 s, partial
(half the site reached) 0.31 s. A partial close is quicker because unreached fixes are skipped without writes; the
time is dominated by the existing per-fix update.

### Limitations

* Historical sitemap-file fixes (both forms) and orphan fixes on sites with fewer than two 2xx pages stay open until
  closed by hand: V6 has no producer for the first, and V5 doesn't evaluate the second.
* Imported V5 jobs are assumed to have run the image audit (V5 records no flag for it); only V6 checks with
  `images: false` keep image fixes unchanged. Fixes kept that way stay open until a check with images on.
* Duplicate fixes are held while any robots-blocked page exists, even if the fix's own pages no longer share the
  value (conservative: the blocked page's title is unknown).
* Fixes on pages a check no longer discovers (dropped from the sitemap, unlinked, beyond the limits) stay open
  until a check inspects the page again; the direct recheck pass above is a follow-up.
* Cross-page findings recorded on URLs the check doesn't fetch (for example `NOT_IN_SITEMAP` on a linked URL
  variant with tracking parameters) can only be verified once that exact URL is inspected.
* Template fixes from visits and integrations are judged only when the exact pages they were found on are in this
  check's sample. Because the sample is random, a visit fix can stay open for several checks; the direct recheck
  follow-up would close this gap.
* A single failed page holds every unseen cross-page fix (`site_incomplete`) until a check where every page answers.
* While a linked page stays robots-blocked, duplicate, near-duplicate, topic, product-peer and blocked-asset fixes
  stay held (`robots_blocked_pages`). Their verdict needs that page's content.
* A visit challenge fix needs the challenged page in the random sample.
* A journey that errors (could not run) is reported as failed (existing journey behaviour).
* The spider's depth and page-limit signals are conservative: a spider check of a site deeper than `max_depth`
  (default 10) is always partial, so cross-page fixes there are not judged.

## Phase 3.2 — 16 Dec 2026 (report accuracy and score explanation)

Branch `feature/qc6-phase3-2-report-score`, stacked on Phase 3.1 (PR #60). Gaps G2 and G3 in the Phase 3 proposal.
The score formula (`qcv6-health-2.0`) and weights are unchanged: `score.compute` is untouched and guarded by a golden
test.

**G2: the executive report.**
* **Wrong formula.** The footer said `qcv6-health-1.0`. It now names the formula stored with the snapshot it shows,
  or says the check has no health score.
* **Not tied to a check.** `report.gather(pool, site, run_id=None)` anchors every block to one completed whole-site
  check. `GET /api/v2/sites/{id}/report.{html,pdf}?run=N` reports on check N as it was: its score and areas, its
  explanation, its trend up to N, the problems seen in it (pages = pages the problem was seen on in that check), the
  comparison with the check before it, its opportunities, indexability and visits. Blocks that exist only as current
  state (owners, statuses, time to confirm, page types, journeys) are left out of such a report, which says it shows
  the site as it was. Another site's check, an unfinished check or a spot check gives 404.
* **Default report.** Without `run`, the report is the latest completed whole-site check with today's fixes, as
  before. One correction: the comparison, opportunities and indexability used the newest check with pages, which
  could be a spot check; they now use the same check as the score.
* The download menu's PDF link carries the check on screens that show one (it was hidden there before).

**G3: why the score is what it is.** Migration `031_score_explain.sql` adds a nullable `score_snapshots.explain`
JSONB. `analysis.snapshot_score` stores `score.explain()` next to the score: per area, its score, the points lost
(100 × severity weight × share of pages for each open fix), whether the floor at 0 was hit, and the five costliest
fixes by name with the rest summed. It uses the same inputs and arithmetic as `compute`: each area's score equals
`compute`'s, and its contributions re-add to the points lost. Insights returns it (`score.explain`) and shows a
"What the score is made of" card; the report has the same section. Snapshots made before 031 keep NULL and say the
breakdown wasn't stored; history is never recomputed.

**Rollback.** `ALTER TABLE score_snapshots DROP COLUMN explain; DELETE FROM schema_migrations WHERE version =
'031_score_explain.sql';` (in the migration header), then revert the code.

**Tests** (`tests/test_report_score.py`, 33 tests, plus `test_api.py`):
* `compute` golden output unchanged;
* `explain` re-adds to `compute` on 25 random fixture sets (area scores equal, contributions re-add within rounding,
  floor flag, ordering), names fixes and folds experience into performance;
* the footer states the stored formula, or says there is no score;
* snapshots store the explanation, equal to the stored areas;
* a report for check 1 built after check 2 shows check 1's score, explanation, trend and problems, and the default
  report shows check 2; another site's check, an unknown check and a spot check are refused;
* a snapshot without a stored breakdown says so;
* migration 031 on a fresh database, and upgrade / rollback / re-upgrade with snapshot data intact;
* the API serves `?run=` and refuses another site's or an unknown check.

**Limitations.**
* A report for an older check lists the problems seen in it; fixes that were open but not seen in that check (kept
  because their pages weren't judged) count in its score and explanation but aren't listed among its problems.
* Explanations exist only for checks scored after migration 031.
feature/qc6-phase3-2-report-score


## Phase 3.3 — 16 Dec 2026 (superseded fix hygiene)

Branch `feature/qc6-phase3-3-superseded-fix-hygiene`, from `main` at `47aad90`. Gap G4 in the Phase 3 proposal; closes
the Phase 2 limitation "Comments, owner and ticket link can still be set on a superseded fix through the API"
(`PHASE_2_VALIDATION_REPORT.md`, which is left as written). Scope and owner decisions:
`PHASE_3_3_SUPERSEDED_FIX_HYGIENE_SCOPE.md`.

**What changed.** A superseded fix is history only. Every user-facing change to one is refused with HTTP 409 before
anything is written, and before any page fetch, model call, ticket-service call or request to the site:

| Path | Guard |
|---|---|
| `PATCH /api/v2/fixes/{id}` (status, owner, unassign, comment, ticket link) | `services.update_fix_in`, right after the existing `SELECT … FOR UPDATE`; a request changing several fields is refused as a whole |
| `POST /api/v2/fixes/{id}/ticket` | refused before the claim; the claim (`repo.update_fixes_for_create_ticket`) also requires `status <> 'superseded'`, so a fix superseded after the first read is still refused and the ticket service is never called |
| `PATCH /api/v2/ai/{sid}` approve | `services.lock_fix_unless_superseded` locks and checks the fix before the draft row is updated; the draft decision and the fix's note are now written in one transaction |
| `PATCH /api/v2/ai/{sid}` reject | **allowed** (only the draft row changes) |
| `POST /api/v2/fixes/{id}/ai` | refused before the page fetch and the model call |
| `POST /api/v2/fixes/{id}/recheck` | refused before a check is created |
| `automation.update_problem` (command line `problem`, MCP `update_problem`) | the same service guard; `AutomationError.detail` carries `code`, `fix_id`, `successor_ids` |

The 409 uses the existing problem format: `title` "This fix was replaced", `detail`, `status`, `code` =
`FIX_SUPERSEDED`, `request_id`, `fix_id`, `successor_ids`. Successors: `fixes.superseded_by` when set, else the
latest not-rolled-back superseding row in `fix_remaps`; an empty list (with a sentence saying no successor was
recorded) when neither exists.

**Unchanged.** Existing owners, ticket links and keys, comments, `superseded_by`, `fix_remaps` and `fix_events`.
Ticket sync (selects only open / in-progress fixes), remap apply and rollback, `close_run` and the workers, the
`pages_affected` refresh, activity deletion, every non-superseded fix, the UI (it already hides the actions). No
migration; no change to the crawler, sampling, scoring, fix identity or network protections.

**Tests.** `tests/test_superseded_hygiene.py` (9: service, successors, lock helper, other fixes, ticket claim, ticket
sync selection, automation, MCP, command line) and `tests/test_superseded_api.py` (13: every endpoint above, the
ticket-claim race, the control cases, AI-draft rejection, ticket sync, history still readable), sharing
`tests/superseded_seed.py`. Each refusal compares the fix rows, events, audit log count, AI drafts, remap rows and
run count before and after. Stubs assert that the ticket service, the claim, the page fetcher, the model and the spot
check are never called.

**Mutation testing.** 25 mutations (the 17 planned, plus guards moved after a write or an external call, the AI-draft
generation and recheck guards, over-blocking, and the error mapping): all 25 caught.

**Limitations.**
* The read-only counts in the scope (section 6) come from throwaway development databases. They show the cases the
  contract must handle; they say nothing about how many real users or fixes are affected. Before rollout, the
  appendix queries can be run read-only on a production copy chosen by the owner.
* Owners and tickets set on superseded fixes before this change stay as they are (by decision); they can no longer be
  changed.
* Fixes in other non-actionable statuses (`verified`, `wont_fix`) keep today's behaviour.

## Phase 3.4 — 16 Dec 2026 (per-check fix counts: measured vs projected, report reconciliation)

**Status:** merged to `main` by PR #63 (merge commit `659e94a`, tree `89ff6e8`, identical to the tested tree).
Owner decisions (17 Dec 2026): departure 5 (past-check ordering by the number shown) approved as implemented;
departure 2 (deleted-check label) approved as option (d), a distinct label plus an API reason field, to be scoped
and implemented separately. See `PHASE_3_4_POST_MERGE_REVIEW.md`.

Branch `feature/qc6-phase3-4-fix-counts`, from `main` at `9e7c1a9`. Gaps C5 (projected counts shown as measured) and
C4 (one check, different counts in different outputs). Governing specification: `PHASE_3_4_FIX_COUNTS_SCOPE.md`
(revision 3, approved, including the final review in section 13).

**What changed.**

* **Migration 032 `fix_counts`** (additive: one new table and one index, no existing column changed, no data deleted,
  no backfill, no retention or cleanup). One row per fix per check: `run_id`, `fix_id`, `fix_key` (the key at that
  check), `pages_checked`, `pages_found`, `pages_counted`, `count_method` (`measured` / `projected`), the projection
  basis (`projection_template_id`, `_name`, `_pages`, copied at that check), `examples_stored`, `recorded_at`.
  Rollback (header of the file): `DROP TABLE IF EXISTS fix_counts;` then
  `DELETE FROM schema_migrations WHERE version = '032_fix_counts.sql';`.
* **Write paths.** `analysis.apply` writes the records with one `INSERT … SELECT FROM unnest … ON CONFLICT` statement per call, in the same transaction as the
  fix upsert, just before `remap.finish`. `pages_found` is taken before projection; `pages_counted` is exactly the
  `pages_affected` value the same call writes (the score input is unchanged); `projected` if and only if projection
  raised the count. Pages checked per producer: crawl rules = pages of the check (`coverage`, saved crawl file);
  visits = distinct pages with a successful visit in the fix's templates (a page visited on desktop and mobile counts
  once, `visit_stage.visited_pages`); integrations = distinct pages judged per template
  (`extras._checked_per_template`); JavaScript checks = pages the script ran on; journeys = not applicable (NULL).
  `crawl_file.open_file` writes measured records after its `pages_affected` update. No other write path for fixes or
  findings exists (checked: `INSERT INTO fixes|findings` and `pages_affected =` across `qc6/`).
* **One read rule** (`qc6/fix_counts.py`). A check is pre-3.4 when `runs.started_at < schema_migrations.applied_at`
  of `032_fix_counts.sql`, compared in SQL on the stored timestamps (no rounding); otherwise it is 3.4 onwards.
  Pre-3.4: no record is read (a partial record from a check that was running during the upgrade is ignored), the
  existing number is kept and labelled "Count method not recorded", the API's `counts` is `null`. 3.4 onwards: only
  that check's record is read; a missing record raises `FixCountsMissing`, mapped to HTTP 500 `FIX_COUNTS_MISSING`
  (problem format, with `run_id`, `fix_ids`, `request_id`; logged at error level) and no output. There is no fallback
  to `fixes.pages_affected` or to the example-row count. A check with no fixes, or that never started, needs no
  record and is not an error.
* **The six outputs**, all reading that record:

| Output | 3.4 onwards | Pre-3.4 (unchanged number, labelled) |
|---|---|---|
| O1 Problems screen | list: the number counted plus "projected from 3 of 4" / "measured"; detail: the full approved wording; board card: the short form; "Pages (N)" is now "Example pages (N listed)" | `pages_affected`, "Count method not recorded" |
| O2 Insights | backlog pages = sum of `pages_counted` per severity, with `pages_projected`; score explanation entries name the evidence ("projected from 3 of 4 checked" / "measured") | `pages_affected`, `pages_not_recorded` |
| O3 current-check PDF | each listed fix carries its last check's record; the table shows the full wording and the method in words; a note says what "Pages" means | `pages_affected`, labelled |
| O4 past-check PDF (`?run=N`) | check N's records: pages = `pages_counted`, severity totals = their sum | the example-row count, as before, labelled |
| O5 Excel export | `Pages` = pages counted for the score, plus `Pages Checked`, `Pages Found`, `Count Method`; summary severity rows say "N pages counted for the score (includes projected counts)" | `Pages` = example-row count, the three columns "Count method not recorded" |
| O6 API (`GET /sites/{id}/fixes`, `GET /fixes/{id}`) | `counts`: `run_id`, `pages_checked`, `pages_found`, `pages_counted`, `count_method`, `projection` {`template_id`, `template_name`, `template_pages`} or null, `examples_stored`; `pages_affected` unchanged | `counts: null` |

The full wording is the approved D3 text, e.g. "Found on 3 of 4 pages checked · counted as 5,000 pages (all pages of
the Product template)"; "measured" and "projected" are always words, never colour alone.

**Unchanged (STOP conditions held).** `score.compute`, weights, severity weights, the `pages_affected` computation and
values, score snapshots and the 031 `explain` JSON (Insights adds the evidence to a copy when reading); crawl scope,
sampling, the visit threshold, the projection rule; fix identity, remaps, lifecycle, the 3.1 verification rules; no
schema change other than 032; no retention, cleanup, deletion or backfill.

**Out of scope, still showing `pages_affected` without the measured / projected distinction (known limitations; not
all QC outputs are reconciled).** The ten consumers in scope section 4.3: Looker Studio feed CSV; SMT management
report; internal tickets workbook; GitHub / Jira ticket body; notifications, e-mails and schedule digests; command-line
listings; MCP / automation problem listings; dashboard and inventory; the run CSV's per-example-page detail rows (not
a count); the ZIP package (it contains the Excel above, so it inherits O5). Changing any of them needs separate
approval.

**Implementation decisions and deviations for review.**
* `pages_checked` is nullable (the indicative DDL had it NOT NULL): journeys and other site-level findings have no
  page set; the outputs say "not applicable".
* The measured wording says "of N pages checked" for every source, including crawl rules (the scope's example said
  "pages crawled" for crawl rules); the record doesn't store the producer, and one word keeps the six outputs alike.
* The CSV, ZIP, full workbook and command-line / MCP file exports share the Excel's summary and problem rows
  (`export.summary_rows`, `export.problem_rows`), so they carry the same columns and the same strict error
  (`automation.export` maps it to `AutomationError` with `code` FIX_COUNTS_MISSING, `run_id`, `fix_ids`). The CSV
  endpoint checks the records before it starts streaming, so it never sends a partial file.
* Ordering: for 3.4+ checks the past-check PDF and the Excel problem table are ordered by severity, then the number
  counted (that check's `pages_affected`), then id; before, they were ordered by the example-row count. Pre-3.4
  checks keep the old order.
* `PATCH /fixes/{id}` still returns the fix without `counts` (the screen reloads the fix).
* A fix whose check was deleted (`fixes.last_seen_run` set to NULL by the existing foreign key; its records cascade)
  reads as not recorded, with its `pages_affected`, rather than failing.
* V5 imports keep the V5 job's original start time as `started_at`, so a V5 check imported after the upgrade is
  pre-3.4 by the approved rule and shows "Count method not recorded".
* The score explanation counts the pages of each named fix up to the check's page total (unchanged since 3.2: a
  5,000-page projection in a 259-page check shows "259 of 259 pages"); the explanation now adds the evidence beside
  it ("projected from 3 of 4 checked").
* Insights reads a named fix's evidence from the latest whole-site (non-spot) check up to the snapshot's check that
  has findings for it.

**Tests.** `tests/test_fix_counts.py` (18, PostgreSQL; every expectation comes from the synthetic input or an
independent query on the source tables, never from another output):
* records from every producer: sampled template (5,000-page Product template, 4 distinct pages visited on desktop and
  mobile, problem on 3: checked 4 · found 3 · counted 5,000 · projected, template name and size stored), fully visited
  template (3 · 3 · 3 · measured), integration (1 · 1 · 300 · projected), link target (250 linking pages, sample 200:
  found 250 · counted 250 · 200 examples · measured), crawl rule (checked = pages of the check), capped examples
  (lowered `MAX_PAGES_PER_FIX`), spot check (own measured record; site-wide `pages_affected` and last-seen check
  unchanged); `pages_counted` = the `pages_affected` written by the same apply, and the stored score equals
  `score.compute` on `pages_counted`;
* reproducibility: check 1's PDF, Excel and Insights still say 5,000 and "Product" after the template is renamed and
  grows to 8,000 for check 2;
* the six outputs agree for one check (API list and detail, Excel read back with openpyxl, CSV, current and `?run=N`
  report data and HTML, Insights backlog and explanation);
* the approved wording, word for word;
* pre-3.4 compatibility on all six outputs (the number each showed before 3.4, labelled, `counts: null`, a partial
  record from a check running during the upgrade ignored);
* strict 3.4+ behaviour: a missing record gives 500 `FIX_COUNTS_MISSING` naming the check and fix on the fixes list
  and detail, Insights, the current report (HTML and PDF), the past-check report and every export format (no BOM or
  ZIP bytes sent), and an `AutomationError` from the command-line / MCP export; the same at the function level; and
  for a closed fix that only the past-check PDF and Excel list;
* the boundary at −1 µs (pre-3.4), equal and +1 µs (3.4 onwards), with the stored difference checked exactly; a
  never-started check and a 3.4+ check without fixes give normal empty outputs; a deleted check reads as not recorded;
* resumed visit stage: one row, updated; counts written in the apply transaction (a failure rolls back the fixes and
  findings too);
* remap after a check: check 1's records and keys stay as recorded; the superseded fix keeps its check-1 record;
* migration 032: additive and transactional (two `CREATE … IF NOT EXISTS` statements only), rollback SQL taken from
  the header, fresh / at 031 with data / rollback / re-apply, constraint checks, existing checks pre-3.4 after the
  upgrade.

`tests/test_e2e_fix_counts.py` (Chromium, light and dark): the list cell says "5,000 projected from 3 of 4" and
"3 measured", the detail shows the approved wording and "Example pages (3 listed)", board cards use the short form,
Insights names the evidence; axe finds nothing serious or critical on any of them. `tests/test_spider_extras.py` now
also checks the records of a check opened from a saved crawl file. Existing tests adapted, not weakened:
`test_report_score.py` (031 is applied in order; later migrations may follow) and `test_export.py` (columns found by
header name, since three columns were added).

**Mutation testing.** The 16 mutations of scope section 8, with a second variant where the scope names two failure
modes (M6, M11, M14, M15, M16): 21 variants, all caught (`test_fix_counts.py`). M14b (past-check PDF falling back to
the example rows) was first masked by Insights failing earlier in the same request; a test for a closed fix that only
the past-check outputs list now catches it on its own.

**Performance** (`scripts/bench_remap.py 5000 10000`; `main` at `9e7c1a9` and the branch alternated on the same machine
and PostgreSQL, fresh database each run, 3 runs each, medians):

| Steady fix update | main | branch | change |
|---|---|---|---|
| 5K, set 1 (per-row `executemany`) | 6.34 s (5.54–6.69) | 6.85 s (5.62–7.59) | +8.0% |
| 10K, set 1 | 14.99 s (10.21–15.33) | 14.24 s (11.22–15.48) | −5.0% |
| 5K, set 2 (final code: one `INSERT … SELECT FROM unnest` per call) | 5.85 s (5.64–7.09) | 6.72 s (5.97–6.97) | **+14.9%** |
| 10K, set 2 | 12.45 s (11.39–12.48) | 13.12 s (12.55–14.84) | +5.4% |

The run-to-run spread on this machine (main alone: 5.64–7.09 s at 5K) is as large as the effect, so the medians swing.
Measured directly inside the same benchmark, the new work (`record_counts`) takes 0.255 s of a 7.03 s steady apply at
5K (3.6%) and 0.659 s of 15.36 s at 10K (4.3%). **The ≤ 10% criterion is met at 10K in both sets; at 5K it is met in
set 1 and not in set 2 by the agreed method.** This is reported as measured for the owner's decision.

**Paired performance review (after the owner rejected the 5K result above).** Pre-registered protocol: 6 interleaved
ABBA blocks per size, unmodified `bench_remap.py`, fresh database per run, verdict rule fixed in advance.
* **5K: PASS.** Median block degradation −2.4% (90% bootstrap CI −9.5% to +5.1%).
* **10K: INCONCLUSIVE.** +7.9% (CI +2.7% to +11.5%).
* Diagnostics: `record_counts` costs 5.2% of `main`'s apply at 5K and 3.9% at 10K, about 85% of it the single
  upsert, with nothing wasteful left in it. The rest of the transaction is unchanged within noise. The same apply
  repeated on a settled database varies by about 10%.
* **The owner accepted the 10K result as a measured overhead of about 4% (17 Dec 2026).** No optimisation was made.
  Details: `PHASE_3_4_POST_MERGE_REVIEW.md`.

**Migration evidence** (throwaway database): a fresh `migrate` applies 32 files ending `030`, `031`, `032`, and a
second `migrate` applies nothing; the table has the columns, primary key `(run_id, fix_id)`, the five checks and both
cascading foreign keys; the header's rollback SQL (in one transaction) removes the table and the `schema_migrations`
row and keeps every other row; re-apply gives `['032_fix_counts.sql']`, then nothing; a check that existed before the
upgrade is pre-3.4 (`started_at < applied_at`).

## Phase 3.4.1 — 17 Dec 2026 (count label for fixes whose check was deleted)

Branch `feature/qc6-phase3-4-1-deleted-check-label`, from `main` at `659e94a`. The owner decided on Phase 3.4
departure 2, option (d). Governing specification: `PHASE_3_4_1_DELETED_CHECK_LABEL_SCOPE.md`, approved with the
label in its section 2. The phase-table row is left to the docs PR (#64), which edits the neighbouring row, so the
two PRs don't conflict.

**What changed.**
* **Read rule (`qc6/fix_counts.py`):**
  * `lookup` returns a new `DELETED` value for a pair whose check id is NULL, instead of the pre-3.4 `LEGACY`;
  * new helpers: `status` ("recorded" / "not_recorded" / "check_deleted"), `public` (the record or null), `of` and
    `unrecorded_label`;
  * `text`, `short` and `method` print **"Count method unavailable (check deleted)"** for it.
  * A NULL `fixes.last_seen_run` happens only when the check is deleted: both fix inserts always set it.
* **API** (fixes list and fix detail): `counts` stays `null`. A new `counts_status` field says which case applies.
* **Insights:**
  * new per-severity `pages_check_deleted`; these pages are no longer counted in `pages_not_recorded`;
  * `pages` is the same total as before;
  * explanation entries carry `counts_status`. "check_deleted" there means no remaining whole-site check up to the
    snapshot has findings for that fix.
* **Current-check report:** rows carry `counts` and `counts_status`. The method word and the "Pages =" note use the
  new label where it applies.
* **Web app:**
  * `CountsStatus` type;
  * `countText`, `countShort` and `countMethod` take the status;
  * the Problems list, detail and board, and the Insights explanation and backlog tooltip, show the label in words.
* **Not changed:**
  * the past-check report and the Excel / CSV / ZIP exports: they always name an existing check;
  * the ten section 4.3 surfaces;
  * `score.compute`, `pages_affected`, the strict 3.4+ rule (500 `FIX_COUNTS_MISSING`) and the pre-3.4 rule and its
    label;
  * deletion, the foreign keys, fix identity, remaps and lifecycle;
  * the schema: no migration.

**Tests.** `tests/test_fix_counts.py`:
* `test_deleted_check_reads_as_not_recorded` is replaced by `test_deleted_check_is_labelled_check_deleted_everywhere`.
  It runs for a deleted 3.4+ check and for a deleted pre-3.4 check. Two whole-site checks are made, check 2 is deleted
  through `deletion.delete_check`, and every fix survives with `last_seen_run` NULL. The test checks:
  * `pages_affected` is unchanged;
  * the API list and detail return `counts: null` and `counts_status: "check_deleted"`;
  * the Insights backlog has `pages` = `pages_check_deleted` = the open fixes' `pages_affected`;
  * the current-check report rows and HTML use the new label and never the pre-3.4 one;
  * check 1's own past-check report is unaffected.
* `test_deleted_check_rule_functions` covers:
  * DELETED versus LEGACY versus record;
  * an existing 3.4+ check missing a record still raises in the same call;
  * the status, public and label helpers;
  * an explanation naming a fix that no remaining check counted.
* The pre-3.4 and six-outputs tests also assert `counts_status` ("not_recorded" / "recorded") and
  `pages_check_deleted` = 0.

`tests/test_e2e_fix_counts.py` (Chromium, light and dark) adds `test_deleted_check_is_labelled_in_words`: after a
second check is deleted, the list cell, the detail, the board cards and the Insights backlog tooltip say "Count method
unavailable (check deleted)", and axe finds nothing serious or critical.

**Mutation testing.** The scope's 3.4.1 mutations, with the Insights one in two variants:
* N1: a NULL check id mapped back to LEGACY;
* N2: `counts_status` hard-coded to "not_recorded";
* N3a: deleted-check pages reported as not recorded;
* N3b: deleted-check pages lost from the total;
* N4: a missing record on an existing 3.4+ check read as deleted;
* N5: the web app ignoring `counts_status`;
* N6: the report ignoring `counts_status`.

All 7 are caught. The 21 Phase 3.4 variants were rerun on this tree, with their label patterns updated to the new
helper, and all 21 are still caught. Total: 28 of 28.
 main
