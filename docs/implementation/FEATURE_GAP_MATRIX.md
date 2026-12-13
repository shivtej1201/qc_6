# Feature gap matrix (Phase 0)

Audited on `main` at `376c671` (12 Dec 2026). Every status below comes from reading the code path **and** either a
test or a measured run, not from a file existing. Measured run = `scripts/bench_site.py` stand-in site, 5,000 pages,
Full check at the default 12 requests a second (`qc6_speed` database, run 1).

Legend: **Verified** (code path read and exercised by a test or the measured run) · **Incomplete** (works, but a
named part is missing or wrong) · **Broken** (gives a wrong result) · **Missing** · **Bottleneck** (works, too slow
or too heavy at scale).

## 1. Crawler (SEO spider)

| Capability | Status | Evidence / where |
|---|---|---|
| URL discovery from XML sitemaps (index → child, gz, streaming, hreflang in sitemaps) | Verified | `engine/qcv5/crawler/sitemap_extractor.py`; `test_jobs.py::test_sitemap_to_report`, `test_sitemap_identity.py` |
| URL discovery from robots.txt `Sitemap:` lines, then `/sitemap.xml` | Verified | `qc6/workers/runner.py::discover_urls` |
| URL list / sheet upload (CSV, TSV, TXT, XLSX), single URL | Verified | `qc6/intake.py`; `test_intake.py`, `test_spot.py` |
| **Spider mode: follow internal links to find pages** | **Verified (Phase 1)** | `OnPageAuditEngine` spider (`_spider_candidates`, rows written in the parent's transaction); home page seed when spider is on; spider off + no sitemap fails with `NO_SEEDS` (no automatic activation); atomic admission (`_admit` + `dedup_key` unique index); `test_spider.py`, `test_spider_admission.py`, `test_spider_recovery.py`, `test_spider_config.py`. Was: sitemap / list only, link-only pages status-checked but never audited |
| Crawl depth limit / max depth from start page | **Verified (Phase 1)** | site setting `max_depth` (default 10, 0..100) + run option; `crawl_depth` per page, always the minimum known depth (lowered after fetch without refetch, final BFS pass); Settings → Discovery; `test_spider.py` depth tests |
| robots.txt (RFC 9309), Crawl-delay, honest user agent | Verified | `robots_rules.py`, `qc6/robots_delay.py`; `test_url_rules.py`, `test_seo_gaps.py` |
| URL normalisation and deduplication | Verified | `url_normalizer.py`; `qc_url_key()` SQL (migration 026); measured: 5,651 unique link URLs = 5,651 rows |
| Crawl scope, include / exclude patterns | Verified | `qc6/site_access.apply_scope`, `url_rules.py`; `test_url_scope.py` |
| HTTP status codes, redirect chains and loops | Verified | engine `_validate`; measured: 100 × 301→200, 50 × 404 found and placed |
| HTML parsing: title, description, headings, canonical, robots meta, X-Robots-Tag, hreflang, OG, schema | Verified | `html_parser.py`, `seo_audit.py`; `test_seo_checks.py` |
| Indexability (noindex, canonical elsewhere, robots-blocked) | **Verified (Phase 1)** | `qc6/indexability.py`: one result (indexable / non-indexable / unknown + reason + details) plus a separate crawlability (crawled / robots_blocked / fetch_failed / pending) stored per page (migration 029); robots-blocked = unknown; read by inventory, URL explorer, compare, executive report, inspector; `test_indexability.py` |
| Hreflang | **Verified (Phase 2)** | Target checks `HREFLANG_TO_*`; V5 return links, x-default, self reference, invalid codes and conflicts are now `HREFLANG_NO_RETURN_LINK` / `NO_X_DEFAULT` / `NO_SELF` / `INVALID_CODE` / `CONFLICT` (`qc6/domain/v5_map.py`); `test_v5_map.py` |
| Internal / external links, anchors, nofollow | Verified | Parquet link facts (`qc6/facts.py`), anchors report; `test_facts.py`, `test_cp3.py` |
| Images: status, alt, size, dimensions, responsive | Verified | image validation cache; page weight; `test_page_weight.py` |
| Structured data: JSON-LD, Microdata, RDFa; schema.org field checks | Verified | `qc6/schema_check.py`; `test_schema_emi.py` |
| Custom extraction (CSS / XPath / regex) | Verified | `qc6/extraction.py`; `test_extraction.py` |
| Custom search | Verified | `test_seo_checks.py::test_crawl_reports_them_and_custom_search` |
| JavaScript rendering | Incomplete | Only the first `QC6_RENDER_MAX` (50) JavaScript-built pages, or custom JavaScript pages, are opened in Chromium (`js_stage.py`); no "render every page" crawl mode with rendered-vs-raw comparison per page |
| Crawl visualisation (diagram, 3D link map) | Verified | `/crawl-graph`; `CrawlDiagram.tsx`, `LinkTopology3D.tsx` |
| URL-level inspection (11-tab HTML inspector) | Verified | `qc6/inspector.py`; `test_inspector.py` |
| SSRF + DNS-rebinding guard (connect to the checked IP) | Verified | `safe_net.py`; `test_safe_net.py` |
| Pause / resume, crash recovery | Verified | `test_pause_resume.py`, `test_recovery.py` |

## 2. Technical SEO checks

135 V6 rules (`qc6/domain/rules.py`): technical 45, links 15, content 39, performance 12, security 11, experience 13
(experience counts under Performance in the score).

| Area | Status | Notes |
|---|---|---|
| 4xx / 5xx pages, broken links, broken images | Verified | `PAGE_NOT_FOUND`, `PAGE_SERVER_ERROR`, `BROKEN_LINK`, `BROKEN_IMAGE` |
| Redirect chains, loops, redirected links | Verified | `REDIRECT_CHAIN`, `REDIRECT_LOOP`, `REDIRECTED_LINK` |
| HTTP / HTTPS | Verified | `PAGE_NOT_HTTPS`, `HTTP_NOT_REDIRECTED`, `MIXED_CONTENT`, HSTS |
| Canonical errors | **Verified (Phase 2)** | Targets (broken / redirect / noindex / chain) are V6 rules; missing, multiple, outside `<head>` and cross-domain canonicals are `CANONICAL_MISSING` / `MULTIPLE` / `OUTSIDE_HEAD` / `CROSS_DOMAIN` |
| Duplicate URLs / content | **Verified (Phase 2)** | `NEAR_DUPLICATE`, `SEMANTIC_SIMILAR`; V5 exact duplicates and trailing-slash twins are `CONTENT_DUPLICATE` / `SITEMAP_SLASH_DUPLICATE` |
| Orphan pages, crawl depth | **Verified (Phase 2)** | `NOT_REACHABLE_FROM_HOME`, `DEEP_PAGE`, and `ORPHAN_PAGE` (sitemap URL nobody links to, a cross-page rule: dropped on spot checks). With spider mode (Phase 1) link-only pages are in the graph |
| Titles / descriptions: missing, duplicate, short, over pixels | Verified | `TITLE_*`, `DESCRIPTION_*` |
| Title / description too long (characters), multiple title tags | **Verified (Phase 2)** | `TITLE_TOO_LONG`, `DESCRIPTION_TOO_LONG`, `TITLE_MULTIPLE`, `DESCRIPTION_MULTIPLE` |
| Headings | **Verified (Phase 2)** | `H1_MISSING`, `H1_MULTIPLE`, `H1_DUPLICATE`, `H1_EMPTY`, `HEADING_LEVEL_SKIPPED` |
| Thin content | **Verified (Phase 2)** | `THIN_CONTENT` (also counted as a content reason in opportunities) |
| Soft 404 | **Broken (severity)** | V5 rates `SOFT_404` HIGH; V6 stores it as `PAGE_CHECK` = medium, **content** dimension |
| Open Graph | **Verified (Phase 2)** | `OPEN_GRAPH_INCOMPLETE` |
| Structured data missing / invalid | **Verified (Phase 2)** | `SCHEMA_JSON_INVALID`, `SCHEMA_MISSING`; missing `@context` / `@type` reuse `SCHEMA_FIELD_MISSING` |
| Pagination | Verified | `PAGINATION_*` |
| Sitemap hygiene (URL redirects, parameters, lastmod, duplicates, not in sitemap) | **Verified (Phase 2)** | `SITEMAP_URL_REDIRECTS` / `PARAMETERS` / `BLOCKED_BY_ROBOTS` / `PRIVATE` / `NOT_HTML`, `SITEMAP_LASTMOD_INVALID` / `FUTURE` / `MISSING`, `SITEMAP_UNAVAILABLE` / `TOO_LARGE` / `DUPLICATE_URLS`, `NOT_IN_SITEMAP` (one fix per sitemap file where the problem is the file) |
| PageSpeed Insights: lab and CrUX field data (LCP, INP, CLS) | Verified | `engine/qcv5/integrations/pagespeed.py`, `qc6/workers/extras.py`; `LAB_PERFORMANCE`, `FIELD_EXPERIENCE_POOR` |
| Real-browser web-vitals (LCP, CLS, INP estimate) | Verified | `qc6/workers/visit.py` (web-vitals library) |
| Field vs lab vs crawler estimate labelled separately | Incomplete | Stored apart, but reports and fix texts don't consistently label which kind a number is |

**The generic-fix gap (closed in Phase 2).** Before Phase 2, `map_issue` mapped about 35 V5 codes to specific
rules and every other code became `PAGE_CHECK` / `LINK_CHECK`, losing severity and dimension. Phase 2 adds 58 rules
and `qc6/domain/v5_map.py`: all 127 V5 codes in the emission fixture (295 rows, every emission path) now reach a
specific rule, checked row by row against the approved audit proposal in `tests/test_v5_map.py`. A code with no
mapping still becomes a generic check, flagged `unmapped` in its evidence and counted in the run summary as
`unmapped_v5_codes`. Existing generic fixes keep their history: 1:1 moves rename the fix in place, splits supersede
it (audit section 8).

## 3. Issue engine and scoring

| Item | Status | Evidence |
|---|---|---|
| Identity | Differs from the brief | Code: `fixes UNIQUE (site_id, fix_key)`; `fix_key` = rule + template / subject / page (`qc6/domain/fixes.py`). Page-level evidence is in `findings (run_id, fix_id, page_url, subject, evidence)`. The brief's `(project_id, page_url, rule_code)` is the *finding* grain, not the fix grain. Kept as is |
| Fields: rule, category (dimension), severity, title / why / fix / verify texts, evidence, first / last seen run, status, regressed | Verified | `fixes`, `findings`, `fix_events` |
| Priority, implementation effort | Missing | Severity only; the opportunity score ranks pages, not fixes |
| Verification status | Verified | `fixed_pending_check` → `verified` only by a complete run (`domain/fixes.py::can_move`) |
| Weights 35 / 25 / 20 / 10 / 10, versioned formula | Verified | `qc6/domain/score.py` (`qcv6-health-2.0`), snapshot per run in `score_snapshots` |
| Deterministic, explainable score | Incomplete | Deterministic, but template fixes are projected to every page of their template. Measured: `SLOW_MAIN_CONTENT` and `A11Y_SERIOUS` seen on 25 visited pages count as 5,000 pages affected; reports don't say "projected from 25 measured" |
| No resolve on an incomplete crawl | Incomplete | `close_run(complete=…)` skips unseen fixes when pages are still pending, and spot checks only verify fixes whose pages they covered. But "complete" = no page pending: pages that **failed** (timeout, 5xx, WAF) count as done, so fixes last seen on pages that failed this time can be marked verified |

## 4. Reports and exports

| Report | Status | Evidence |
|---|---|---|
| Executive report (HTML / PDF) | Incomplete + **Broken (label)** | `qc6/report.py`. Score, open fixes by severity, top 10 fixes, since-last-check, opportunities, page types, visits. **Missing**: crawl summary (crawled / unique / indexable / status code totals), per-category scores with change, all findings by priority. **Wrong**: footer says `qcv6-health-1.0`, the formula is `qcv6-health-2.0` |
| Executive report immutability | **Missing** | Built per *site* from live tables on every request (`/sites/{id}/report.{fmt}`); never stored. An old check's report can't be reproduced, and it changes when someone edits a fix |
| Detailed technical PDF | Missing | — |
| Report package ZIP (CSV per topic, V5 package, seeds, README) per check | Verified | `qc6/report_package.py`, `reports` table, background queue; `test_jobs.py` |
| Full workbook (`workbook.py`), one-sheet XLSX / CSV (`export.py`), management workbook (`smt_report.py`) | Verified | `test_export.py`, `test_jobs.py`. Measured KPIs reconcile with the crawl file: 5,651 links = 5,501 OK + 100 redirected + 50 broken; 214,970 link placements; 2,000 images |
| Per-issue: what / why / affected URLs / evidence / how to fix | Incomplete | Present for specific rules (`texts` from `rules.py`); generic `PAGE_CHECK` fixes carry the V5 one-liner only. Effort missing |
| AI | Verified (scope) | `qc6/ai.py`: per-fix drafts (title, description, brief) from evidence, local Ollama by default. No AI report narrative |
| Report numbers reconcile with crawl data (automated) | Missing | Reconciliation is spot-checked by hand; no test asserts report totals = source totals |

## 5. Historical comparison

| Item | Status | Evidence |
|---|---|---|
| New, confirmed fixed, came back; pages added / removed; score change | Verified | `qc6/inventory.compare`, `test_inventory.py` |
| Indexability changes | **Verified (Phase 1)** | compare kind `indexability`, measures indexable / non-indexable / unknown (`qc6/compare.py`) |
| Persistent issues, per-rule count up / down, category score changes | Missing | Not in the comparison output |
| Trend of the score | Verified | `score_snapshots`, Insights |

## 6. Performance (measured)

| Step | 5,000 pages | Note |
|---|---|---|
| Crawl | 8 min 52 s | ~5,950 requests at 12 /s = 93% of the agreed rate; rate-bound, not CPU-bound |
| Post-crawl analysis (report package, facts, page weight, problems, fixes) | ~35 s | `summary.timings` |
| Executive report gather / PDF | 0.22 s / 0.46 s | |
| One-sheet XLSX / full workbook / management workbook | 7.8 s / 11.6 s / 4.6 s | **Bottleneck**: grows with rows; not measured beyond 20K pages in V6 |
| Screen API calls | < 0.3 s (anchors 0.15 s first time, then cached) | |
| 100K / 300K / 500K V6 runs | Not measured | Only the V5 engine alone (300K in 3 h 22 min) and V6 at 20K pages (post-crawl timings in README) |

## 7. Front end

| Item | Status |
|---|---|
| Overview (Today, Insights), URL explorer (All pages), issue explorer (Problems), URL inspection, comparison, exports | Verified (Playwright e2e, axe in light and dark, phone width) |
| Category-wise analysis screen | Missing (dimensions shown only as numbers on Insights) |
| Report preview with format choice | Incomplete (report links scattered across Today, Queue, Mail) |
| Front-end unit tests | Missing (only Playwright e2e) |

## 8. Baseline

`python -m pytest tests` against Postgres 16: **260 passed in 10 min 25 s**. Slowest: responsive e2e 99 s, UI e2e 38 s.
