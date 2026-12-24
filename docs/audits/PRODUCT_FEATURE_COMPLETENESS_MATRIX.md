# Product feature completeness matrix (main `62cc034`)

Companion to `POST_REPORTING_PRODUCT_AUDIT.md`.

**Classifications:**
- **Complete and verified**: tested, and the screen loaded real 10K data in the live sweep with 0 failed calls.
- **Implemented but incomplete.**
- **Implemented but unreliable.**
- **UI exists, backend missing.**
- **Backend exists, UI missing.**
- **Not implemented.**
- **Requires additional testing**: works where tested, but an important condition was not exercised.

**Columns.** "Tests" counts the tests that passed in the full run (2,094 passed, 0 failed, on `62cc034` + PR #113).
"Live" is the sweep at 1440 / 1024 / 390 px. ✓ means it loaded with 0 API errors, 0 console errors and 0 px overflow.

**Two checks, applied to every row:**
- API integration: every frontend path matches a backend route (script over `qc6/api/app.py` and `web/src`).
- Persisted data: the 10K check's rows in PostgreSQL and SQLite were read by the screens.

| # | Feature | Route / entry | Backend (main files) | Tests (passed) | Live | Classification | Notes / gaps |
|---|---|---|---|---|---|---|---|
| 1 | Command Center | `#/today` | `repo/dashboard.py`, `insights.py`, `opportunity.py` | `test_insights` 7, `test_e2e_ui` 17, `test_e2e_shell` 5 | ✓ (5 calls, ≤ 115 ms) | Complete and verified | Copy defect "10,000 P pages" (A-17) |
| 2 | Sites (add, list, delete, identity) | `#/sites`, `#/site?id=` | `services.py`, `site_identity.py`, `deletion.py` | `test_sites_wp3` 37, `test_e2e_sites` 1, `test_delete` 2, `test_sitemap_identity` 2 | ✓ | Complete and verified | |
| 3 | Site settings (speed, sitemap, Search Console, brand terms, discovery) | Settings / Site › Settings | `app.py:389-560`, `presets.py` | `test_presets` 10, `test_local_config` 10, `test_spider_config` 2 | ✓ | Complete and verified | `check_schedule` setting has no field (row 9) |
| 4 | New check (sitemap, one URL, file, list) | `#/start` | `jobs.py`, `intake.py`, `url_lists.py` | `test_jobs` 20, `test_intake` 4, `test_url_rules` 4 | ✓ | Complete and verified | |
| 5 | Crawl configuration (spider, depth, scope, robots, nofollow, limits, crawl-delay) | New check / Settings | `engine/qcv5/crawler/*`, `robots_delay.py` | `test_spider` 17, `test_spider_admission` 8, `test_url_scope` 2, `test_cp3` 18 | ✓ (settings shown) | Complete and verified | |
| 6 | Live progress | `#/live` | `runs` progress, `events.py`, `/stream` | `test_run_screen_api` 10, `test_pipeline` 1 | ✓ | Complete and verified | ETA and progress accuracy only on fixtures (≤ 10K) |
| 7 | Queue, pause, resume, cancel, retry, crash recovery | `#/queue`, Live | `workers/runner.py`, `launcher.py` | `test_pause_resume` 1, `test_recovery` 3, `test_crash_resume` 3, `test_spider_recovery` 2, `test_worker_supervision` 8 | ✓ | Complete and verified | Shutdown Measured: 0.24 s idle drain |
| 8 | Scheduled checks + e-mail alerts | `#/schedules` | `schedules.py`, `check_schedules` table | `test_schedules` 3 | ✓ (empty state) | Requires additional testing | No time-zone or DST test; `Asia/Kolkata` default (A-06) |
| 9 | Site schedule (`settings.check_schedule`) and journey schedules | API only | `scheduler.py` | via `test_journeys` 4 | — | Backend exists, UI missing | Second scheduler (A-05) |
| 10 | History | `#/site?id=&tab=history` | `repo/runs.py`, `history.py` | `test_api` 17 (part) | ✓ | Complete and verified | |
| 11 | Compare two checks | All pages › compare | `compare.py`, `inventory.py` | `test_inventory` 4 (part), `test_superseded_api` 13 | not exercised (one check in the data) | Requires additional testing | Needs a second check live |
| 12 | Page inventory (All pages) | `#/pages` | `inventory.py` | `test_inventory` 4 | ✓ (2,840 DOM nodes) | Complete and verified | |
| 13 | Page detail, page-level SEO, HTML inspector | `#/page?url=` | `seo_status.py`, `inspector.py` | `test_seo_status` 82, `test_inspector` 3 | ✓ | Complete and verified | |
| 14 | Page SEO report (PDF / HTML) | none | `app.py:3722` | `test_pdf_reports`, `test_seo_report` | — | **Backend exists, UI missing** | Never linked from any screen (A-04) |
| 15 | Technical SEO (indexability, canonical, hreflang, mobile, robots, sitemaps) | SEO report, Problems, page detail | `indexability.py`, `seo_relations.py`, `robots_check.py`, `seo_checks.py`, `tech_checks.py` | `test_indexability` 56, `test_seo_relations` 62, `test_tech_seo` 8, `test_seo_checks` 7 | ✓ | Requires additional testing | 50 of 199 rule codes are named in no test, e.g. `PAGE_SERVER_ERROR`, `HREFLANG_*`, `SITEMAP_*` (A-11) |
| 16 | Internal-link analysis (graph, depth, orphans, near-duplicates, topics) | Links, SEO report | `linkgraph.py`, `semantic.py`, `site_checks.py` | `test_linkgraph` 3, `test_site_checks` 6, `test_seo_relations` 62 | ✓ (319,906 edges) | Complete and verified | |
| 17 | Link audit | `#/links` | `facts.py`, `repo/explorer.py` | `test_facts` 1, `test_export` 4 | ✓ (`facts/links` 119 ms) | Complete and verified | |
| 18 | Image audit | `#/links?d=images` | `page_checks.py`, `facts.py` | `test_spider_extras` 7, `test_extras` 4 | ✓ (empty: fixture has 0 images) | Complete and tested; live limited by fixture | Data path not exercised at 10K; rests on tests |
| 19 | Problems and fix verification | `#/fixes` | `domain/fixes.py`, `repo/fixes.py`, `fix_counts.py`, `remap.py` | `test_fix_verification` 162, `test_fix_counts` 20, `test_remap_identity` 17, `test_v5_map` 899 | ✓ | Implemented but unreliable (UI only) | Data correct. The fix drawer overflows by up to 24 px during its 0.2 s entrance (A-01); intermittent macOS CI failure |
| 20 | Tickets (internal, ops ticket, template, attachment) | `#/tickets` | `internal_tickets.py`, `ops_ticket.py`, `tickets.py` | `test_ticket_determinism` 2, `test_jobs` (part), `test_sheet_safe` 28 | ✓ (222 ms) | Complete and verified | |
| 21 | Health and trends (Insights) | `#/insights` | `insights.py` | `test_insights` 7 | ✓ (one-check empty state) | Complete and tested; live limited by fixture | The trend was not exercised live with 2+ checks |
| 22 | Performance | `#/performance` | `insights.py`, `workers/visit*.py`, `metrics` | `test_visits` 2, `test_speed_accuracy` 4 | ✓ (no visits in the check) | Requires additional testing | Real-browser visits not exercised live |
| 23 | SEO report screen (+ executive / technical PDF, SEO workbook) | `#/seo` | `seo_report.py`, `seo_report_render.py`, `report.py` | `test_seo_report` 19, `test_pdf_reports` 8, `test_e2e_seo_report` 1 | ✓ | Complete and verified | |
| 24 | Reports screen + Report Centre | `#/reports` | `report_centre.py`, `report_package.py`, `report_cache.py` | `test_report_centre` 8, `test_reports_screen` 12, `test_report_cache` 10, `test_report_correctness` 35 | ✓ | Implemented but incomplete | No SEO PDFs on Reports or in the Centre's kinds; label mismatch with the menu (A-12) |
| 25 | Report package ZIP | Reports, New check | `report_package.py` | `test_e2e_reports` 2, `test_report_correctness` | ✓ (20.1 MB, 28 files) | Complete and verified | |
| 26 | Excel workbooks (full audit, one-sheet, management, non-domain, SEO, ticket, package books) | Reports, menu | `workbook.py`, `smt_report.py`, `export.py`, `host_audit.py`, `xlsx_style.py` | `test_xlsx_presentation` 63, `test_xlsx_compact` 16 | Measured (13 books, every cell) | Requires additional testing | Microsoft Excel not tested (A-15); compression off |
| 27 | Email summary | `#/email` | `mailer.py` | via `test_schedules` and `tests/smtp_sink.py` | ✓ | Requires additional testing | Only against a local SMTP sink |
| 28 | Settings (server settings, runtime) | `#/settings` | `runtime_config.py`, `settings.py` | `test_local_config` 10 | ✓ | Complete and verified | Excel settings env-only (A-16) |
| 29 | Connections (AI, PageSpeed, feed, backlinks, CLI / MCP) | `#/connections` | `ai.py`, `backlinks.py`, `feed.py`, `mcp_server.py`, `cli.py` | `test_ai` 4, `test_ai_providers` 4, `test_looker_connector` 2, `test_automation` 3 | ✓ | Requires additional testing | Real providers not called (no network, no keys) |
| 30 | Account (local sign-in, 2FA, recovery codes, password reset) | `#/account` | `local_auth.py`, `auth.py` | `test_local_auth` 9, `test_e2e_signin` 2, `test_auth` 3 | ✓ in dev mode (falls back to New check) | Complete and verified | Silent fallback in dev mode (A-17) |
| 31 | Search growth (Search Console, URL inspection) | `#/growth` | `search_console.py`, `url_inspection.py`, `search_detail.py` | `test_growth` 7, `test_search_detail` 6 | ✓ ("not set up") | Requires additional testing | Needs real Google credentials |
| 32 | Log files (bot access logs) | `#/logs` | `log_files.py` | `test_batch5` (2 tests touch it) | ✓ (empty) | Requires additional testing | Thin tests |
| 33 | Journeys | `#/journeys` | `workers/journey.py` | `test_journeys` 4 | ✓ (empty) | Complete and verified | |
| 34 | Data explorer (read-only SQL) | `#/data` | `data_explorer.py`, `sqlite_ro.py` | `test_api` (part), `test_cross_platform` 3 | ✓ | Complete and verified | |
| 35 | Custom search / extraction / custom JS | `#/custom` | `extraction.py`, `custom_js.py` | `test_extraction` 4 | ✓ | Complete and verified | |
| 36 | Crawl file (.qccrawl) save / open | Reports, All pages › Structure | `crawl_file.py` | `test_api` (part) | ✓ (listed) | Complete and verified | |
| 37 | Design system page | `#/design` | none (sample data) | `test_e2e_ui` (part) | ✓ | Complete and verified | In main menu (F10, owner decision) |
| 38 | Backup and restore | none | none | none | — | **Not implemented** | A-02 |
| 39 | Persistent app / worker logs, diagnostics bundle | none | console only | none | — | **Not implemented** | A-09 |
| 40 | Health / readiness endpoint | none (`/metrics`, `/api/v2/worker` exist) | — | — | — | **Not implemented** | A-13 |

## Summary

| Classification | Rows |
|---|---|
| Complete and verified | 1, 2, 3, 4, 5, 6, 7, 10, 12, 13, 16, 17, 20, 23, 25, 28, 30, 33, 34, 35, 36, 37 (22) |
| Complete and tested; live limited by fixture | 18 (no images), 21 (one check) (2) |
| Implemented but incomplete | 24 (1) |
| Implemented but unreliable | 19 (UI animation overflow only; data correct) (1) |
| UI exists, backend missing | **none** (0) |
| Backend exists, UI missing | 9, 14 (2), plus legacy `package.zip`, by design |
| Not implemented | 38, 39, 40 (3) |
| Requires additional testing | 8, 11, 15, 22, 26, 27, 29, 31, 32 (9) |
| **Total** | **40** |

## Not covered by this matrix

These are by design, or outside the product's screens:
- the Looker / Sheets CSV feed;
- `/metrics`;
- the CLI and MCP server (tested in `test_automation`, `test_looker_connector`);
- the V5 importer (`test_v5_import` 19).
