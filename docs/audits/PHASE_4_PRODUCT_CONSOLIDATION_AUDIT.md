# Phase 4 — Product consolidation audit (read-only)

Branch `audit/p4-product-consolidation`, stacked on the Phase 3.5 branch (so it describes the product **with**
Phases 3.3–3.5, none of which is merged). No code, test, schema or setting was changed for this audit. Every
statement below comes from the source tree (file and line where useful) or from a test run named in the text;
anything that needs a person to look is marked **Not verified**.

Evidence words used: **Seen in code**, **Tested** (a test in the suite shows it), **Not verified** (needs a person or
a real Excel / browser session).

## 1. What the product is today

| Surface | Count | Where |
|---|---|---|
| Navigation entries | 26 in 7 groups (+ page detail, site page, account) | `web/src/main.tsx` `NAV_GROUPS` |
| Screen files | 39 (`web/src/views/*.tsx`, 7,680 lines) | |
| HTTP API routes | 167 (`/api/v2/sites/...` 78, `runs` 26, `auth` 13, `lists` 11, `fixes` 7, …) | `qc6/api/app.py` |
| Other ways in | CLI (`qc6/cli.py`), MCP server (`qc6/mcp_server.py`), CSV feed for Looker Studio / Sheets (`/api/v2/feed/...`), e-mail summary, schedules | |
| Report files | 7 Excel books, 2 PDF reports (+ page PDF), CSV / ZIP exports, complete report ZIP, crawl file | Phase 3.0 inventory |
| Backend tests | 2,068 (full run on the Phase 3.5 branch, all passed) | `tests/` |
| Frontend tests | 77 Vitest | `web/src/**/__tests__` |

Every API route is used by the app, a test or another module. A scan of every route against `web/src`, `tests/`
and `qc6/` found none without a caller (**Seen in code**). The few that looked unused are built from template strings
(`export.${fmt}`, `report.${fmt}`) or come from the CLI or feed.

## 2. Matrix A: screens and the data they read

| Area | Screen | API it reads (`api.*`) | Overlaps with |
|---|---|---|---|
| Overview | Command Center (`Today`) | today, insights, opportunities, access, startRun | Health & trends, Performance, Search growth |
| | Sites / Site page | sites, site, runs, siteDuplicates, me, createSite, deleteSite | Site › History = History entry |
| Crawl | New check (`Start`) | lists, jobs, worker, runReports, buildReport, opsTicket … | Reports (package panel), Live (pause/resume) |
| | Live crawl | run, runs, timeline, pause/resume/cancel/retry/delete | New check, Crawl queue |
| | Crawl queue | queue, runs, retryFailed | Live crawl |
| | Schedules | schedules CRUD, runSchedule | Email summary (both send mail) |
| | History | (Site page tab) runs | Reports' check list, All pages › compare |
| Intelligence | Health & trends (`Insights`) | **insights** | Command Center, Performance |
| | Performance | **insights** | Health & trends |
| | SEO report | seoSummary, seoHistory, seoCompare | All pages › page SEO, Problems |
| | All pages | inventory, compare, structure, segments, templates, openCrawlFile … | History, SEO report |
| | Links / Images | facts, anchors, runs | Data explorer, Custom search |
| Work | Problems (`Fixes`) | fixes, fix, patchFix, recheckFix, ai*, createTicket | Tickets |
| | Tickets | internalTickets, markRaised, ticket template / grouping | Problems |
| Reports | Reports | siteReports, runReports, buildReport | "Download report" menu (3 screens), SEO report downloads, New check package panel |
| | Email summary | mail, saveMail, testMail, sendSummary | Schedules |
| Data | Search growth (+ GSC overview / queries / URLs) | opportunities, search* | Command Center |
| | Log files, Journeys | logs*, journeys* | — |
| | Data explorer | explore, exploreSchema | Custom search, Links |
| | Custom search | patchSite (settings) | Data explorer |
| Settings | Settings | serverSettings, patchSite | Site › Settings (same component) |
| | Connections | connections, aiStatus, feed, backlinks | Settings |
| | Account | auth* | — |
| | Design system | none (sample data) | — (a developer page in the main menu) |

Three screens read the same `GET /sites/{id}/insights` (Command Center, Health & trends, Performance): that is good
reuse, but a reader meets the score and its trend in three places (**Seen in code**; whether they read as one story
is **Not verified**).

## 3. Matrix B: every report and where it can be reached

| Report | Reports screen (made on request) | Report Centre (kept) | "Download report" menu (New check, Health & trends, All pages) | Other screen | API |
|---|---|---|---|---|---|
| Management report (Excel) | yes, "Preparing… N s" | yes | yes, plain link | in the package ZIP; e-mail attachment | `export.report.xlsx` |
| Full audit workbook (Excel) | yes | yes | yes, plain link | — | `export.workbook.xlsx` |
| Excel, one sheet | yes | yes | yes, plain link | — | `export.xlsx` |
| CSV / ZIP of it | yes (streamed / made) | — | yes | — | `export.csv`, `export.zip` |
| Non-domain URL audit (Excel) | yes | yes | with a check only | in the package ZIP | `non-domain.xlsx` |
| SEO workbook (Excel) | **no** | yes | with a check only | SEO report screen | `seo/report.xlsx` |
| Summary for people (PDF / preview) | yes | yes (PDF) | yes ("PDF summary") | — | `report.pdf`, `report.html` |
| SEO report, executive / technical (PDF) | **no** | **no** | executive only, with a check | SEO report screen | `seo/report.pdf?audience=` |
| Page SEO report (PDF) | no | no | no | page detail | `seo/page-report.pdf` |
| Complete report (ZIP) | yes (stored) | — (it is the package) | with a check only | New check package panel | `report.zip`, `reports/{id}/download` |
| Data package (older checks) | via `report.zip` | — | — | — | `package.zip` (legacy V5 path, falls back to the report ZIP) |
| Crawl file (.qccrawl) | yes | — | with a check only | All pages › Structure (open) | `runs/{id}/crawl-file` |
| Ticket attachment (Excel) | no | no | no | Tickets | `internal-tickets/...` |

What this shows (**Seen in code**):
1. **Three ways to the same Excel file**, with two different behaviours: the Reports screen shows "Preparing… N s"
   and stops a second click (`MadeOnRequest`, `web/src/views/Reports.tsx`); the "Download report" menu
   (`DownloadMenu`, `web/src/ui.tsx:228`) is a plain link, so a 10K full audit workbook (≈5–14 s, Phase 3.3
   benchmark) shows nothing while it is made, and a second click makes it again (report_cache makes the second one
   cheap, but the person doesn't know).
2. **The Reports screen, "every report of every check in one place", has no SEO PDF or SEO workbook** among its
   made-on-request files (the Report Centre now has the SEO workbook, not the SEO PDFs).
3. **The menu and the Reports screen list the files with different names** ("PDF summary" vs "Summary for people";
   "ZIP" vs "Excel, one sheet as CSV (ZIP)").

## 4. Matrix C: where settings live

| Setting | Settings | Site › Settings | Connections | Email summary | Schedules | Server env (`QC6_*`) |
|---|---|---|---|---|---|---|
| Crawl speed, sitemap, Search Console, brand terms | yes | yes (same component `SiteSettings`) | — | — | — | defaults |
| Server settings (runtime, no restart) | yes (admins) | — | — | — | — | yes (fallback) |
| AI service, PageSpeed, site login, backlinks, feed, CLI / MCP | — | — | yes | — | — | keys |
| SMTP and summary e-mail | — | — | — | yes | — | password |
| Alert e-mails on a timetable | — | — | — | — | yes | — |
| Custom search / extraction / snippets | — (own screen) | — | — | — | — | — |
| Excel link threshold, compaction (Phases 3.3–3.4) | — | — | — | — | — | `QC6_XLSX_LINK_MAX_ROWS`, `QC6_XLSX_COMPACT` |

Two places send e-mail after a check (Email summary, Schedules); `schedules.after_report` decides which one
(`report_package.process_one`). The Phase 3.3–3.4 Excel settings are environment-only; they are not in the runtime
server settings registry (**Seen in code**).

## 5. Matrix D: how a report file is made (backend)

| Path | Triggered by | Cached | Recorded | Kept |
|---|---|---|---|---|
| On-request endpoint | a click (Reports screen, menu, SEO screen) | `report_cache` (Phase 3.2: same inputs → same bytes) | audit log only | no (temp file) |
| Report Centre (Phase 3.5) | Build in the Report Centre | uses the same `report_cache` | `reports` row (kind, status, size, seconds, who) | yes, beside the ZIP |
| Package (complete report ZIP) | end of every check, or Rebuild | — | `reports` row (kind package) | yes |
| E-mail summary | end of check (after the package) | — | mail log | attachment |

## 6. Findings and backlog

Priority: **P0** wrong or unsafe result, **P1** a person is misled or blocked, **P2** consolidation that makes the
product clearer, **P3** tidy-up. None is implemented here.

| # | P | Finding | Evidence | Proposed action |
|---|---|---|---|---|
| F1 | — | No P0 found: no report gives a wrong figure or unsafe download in the inventory above. | Phase 3.1 reconciliation tests, Phase 3.3 / 3.4 cell comparisons (0 unexpected differences), Phase 3.5 download tests | — |
| F2 | P1 | "Download report" menu gives no feedback while a large Excel is made and allows a second click. | `ui.tsx:228` plain `<a download>`; Reports uses `MadeOnRequest` | Use the same made-on-request button in the menu (or link to the Report Centre's kept copy when one exists). |
| F3 | P1 | Two downloads of the same check's ticket attachment or management report can differ: ticket queries pick "the first" of tied rows (same page count, several findings per fix) without a tie-breaker, and Postgres may return ties in any order. This made a byte-for-byte test fail once in the Phase 3.3 full run (it passes alone). | `qc6/internal_tickets.py` (`LIMIT 1` without `ORDER BY`, `ARRAY_AGG … ORDER BY pages_affected DESC`, `WHERE rn <= 20` without an outer order), `qc6/smt_report._ticket_texts`; `tests/test_jobs.py::test_report_cache_reuses_crawl_figures_but_reads_live_data_fresh` | Phase 5: add `id` tie-breakers to those queries (same choice when there is no tie) and a test that forces ties; do not weaken the existing test. |
| F4 | P1 | Excel compaction (Phase 3.4, 67–81% smaller) is off until someone opens the files in Microsoft Excel. | `QC6_XLSX_COMPACT` default off | Owner: open one compacted file of each kind in Excel (Windows, macOS), then enable kinds. |
| F5 | P2 | The Reports screen lacks the SEO PDFs and the SEO workbook among made-on-request files. | Matrix B | Add them to the Reports screen's file list (same endpoints). |
| F6 | P2 | The score and its trend appear on three screens fed by one endpoint. | Matrix A | Decide one home (Health & trends) and make the other two link to it. **Owner decision.** |
| F7 | P2 | Report names differ between the menu and the Reports screen. | Matrix B | One label list shared by both (the Report Centre's `KINDS` labels). |
| F8 | P2 | Two e-mail features after a check (Email summary, Schedules alerts) live on two screens. | Matrix C | Show on each screen what the other sends, with a link. |
| F9 | P2 | Phase 3.3–3.4 Excel settings exist only as environment variables. | Matrix C | Add them to the runtime server settings registry (admins), with the same defaults. |
| F10 | P3 | The Design system page is in the main menu of the product. | `main.tsx` NAV_GROUPS Settings | Move it under a developer / help link. **Owner decision.** |
| F11 | P3 | Data explorer and Custom search both "find things in the crawl" from two menu entries. | Matrix A | Cross-link them; no merge. |
| F12 | P3 | `package.zip` is a legacy V5 path kept for older checks. | `app.py run_package` | Keep; document as legacy in the API docs. |
| F13 | P3 | Crawl queue and Live crawl both show a running check's progress. | Matrix A | Cross-link (Live → its queue). |

## 7. What Phase 5 takes from this

Phase 5 (reliability and performance) takes the **P1** items it can fix without a product decision: F2 (feedback in
the "Download report" menu) and F3 (tie-breakers in the ticket queries). F4 is an owner action. P2 and P3 items and both
owner decisions (F6, F10) are left for the owner to choose.
