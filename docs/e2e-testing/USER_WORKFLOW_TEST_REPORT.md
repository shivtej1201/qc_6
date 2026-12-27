# User workflow test report

The nine workflows (A–I) of the test plan, plus security, the API sweep and the command line. Every one ran against the
real app, a real PostgreSQL 16 and local fixture sites (no public sites). The steps are in
`scripts/e2e/workflows.py`, `platform_checks.py` and `cli_checks.py`, with the expected result written down before the
run. A check passes only when the screen, the API and the database agree. Most checks read all three.

Each tree ran the critical workflows at least twice:
- **main and b8048fb:** the whole programme ran on each, and the CLI checks twice on each.
- **9b4d0a4:** restart twice, start.sh twice, Docker twice.
- **Pass 1 (869d0a4, an older main):** the programme ran as well. It is supporting evidence only and is not counted.

| Pass | Tree | Workflow results |
|---|---|---|
| 2 | main 9ba9f33 | FAIL 5, PASS 57 |
| 3 | b8048fb | FAIL 1, PASS 60 |
| 4 | 9b4d0a4 | BLOCKED 2, PASS 6 (only what changed after b8048fb, plus the start-up paths) |

"—" means the check didn't run on that tree. Failures and their defects:
- **On main:** W-B2-1 (D-03), W-E2 (D-08), P-S1 (D-09), P-I2 (D-05/D-06) and C-12 (D-12).
- **On b8048fb:** P-I3 (D-11).
- **On 9b4d0a4:** none. C-10 (start.command) and C-11 (start.bat) are BLOCKED: no macOS or Windows machine here.

## A. Start-up and dashboard

Every pass started QC with `python -m qc6.launcher` (the start scripts' last step); the Command Center was opened in both states at three widths (route checks `R-*-today`).

| Check | Entry point | main | b8048fb | 9b4d0a4 | What was seen (latest pass) |
|---|---|---|---|---|---|
| C-9 | ./start.sh (Linux) | — | — | PASS | {"fresh": {"seconds_to_answer": 11.8, "me": 200, "index": 200, "ctrl_c_stopped_s": 2.5, "launcher_left": false, "worker_left": false}, "reuse": {"seconds_to_answer": 1.1, "me": 200, "index": 200, "ctrl_c_stopped_s": 3.0, "launcher_left": false, "worker_left":… |
| C-12 | docker compose up --build (Dockerfile, docker-compose.yml), README 'Docker' | FAIL | — | PASS | {"after_sign_in_h1": "New check", "me": 200, "site_create": 201, "run_create": 201, "run_status": "completed", "run_seconds": 4.0, "pages_done": 4, "report_request": 202, "report_download": {"status": 200, "bytes": 102885, "pdf": true}, "live_h1": "New check"… |
| P-I3 | start again after a stop | PASS | FAIL | PASS | {"started": true, "seconds_to_answer": 0.5, "before": ["3", "9", "229", "72", "15"], "after": ["3", "9", "229", "72", "15"], "report_download": {"kind": "summary_pdf", "status": 200, "bytes": 121072}, "launcher_pid": 14003} |

## B. Sites

| Check | Entry point | main | b8048fb | 9b4d0a4 | What was seen (latest pass) |
|---|---|---|---|---|---|
| W-B1 | #/sites > Add site | PASS | PASS | — | {"site_id": 1, "db": [["Content fixture", "http://127.0.0.1:43469", "127.0.0.1"]], "api_name": "Content fixture", "h1_after_refresh": ["127.0.0.1"]} |
| W-B2-0 | #/sites > Add site (invalid) | PASS | PASS | — | {"aria_invalid": "true", "message": ["Enter the site's address, for example https://www.example.com"], "rows_added": 0} |
| W-B2-1 | #/sites > Add site (invalid) | FAIL | PASS | — | {"aria_invalid": "true", "message": ["That address has a space or another character a site's address can't have. Check it, for example https://www.example.com"], "rows_added": 0} |
| W-B2-2 | #/sites > Add site (invalid) | PASS | PASS | — | {"aria_invalid": "true", "message": ["Enter the site's address, for example https://www.example.com"], "rows_added": 0} |
| W-B2-3 | #/sites > Add site (invalid) | PASS | PASS | — | {"aria_invalid": "true", "message": ["That address has a port QC can't read. Use a number, for example https://example.com:8443"], "rows_added": 0} |
| W-B3 | #/sites > Add site (duplicate) | PASS | PASS | — | {"rows_added": 0, "says_already": true} |
| W-B4 | #/site?tab=settings > Save | PASS | PASS | — | {"api": ["fixture", "e2e brand"], "db": [["[\"fixture\", \"e2e brand\"]"]], "shown_after_refresh": "fixture, e2e brand"} |
| W-B5 | #/site?tab=danger > Delete | PASS | PASS | — | {"api_status_after": 404, "db_rows": [["0"]], "old_link_shows": ["Site"]} |

## C. Crawl

| Check | Entry point | main | b8048fb | 9b4d0a4 | What was seen (latest pass) |
|---|---|---|---|---|---|
| W-C1 | #/start > Sitemap > Get the URLs | PASS | PASS | — | {"list_id": 1, "api_url_count": 30, "db": [["ready", "30", "3"]], "list_urls_rows": "30", "csv_rows": 30, "note": {"capped": false, "sources": 1, "rejected": 0, "sitemaps": 4, "duplicates": 0, "other_hosts": 0, "outside_scope": 0, "hreflang_pairs": 0}} |
| W-C2 | #/start > Start crawling | PASS | PASS | — | {"run_id": 1, "statuses_seen": ["completed", "queued", "running"], "db_pages": [["30", "30"]], "db_run": [["completed", "coverage", "t", "1"]], "secs": 5} |
| W-C3 | #/live?run= | PASS | PASS | — | {"h1": ["Live crawl"], "mentions_30": true} |
| W-C4 | #/pages | PASS | PASS | — | {"api_total": null, "api_page_rows": 30, "table_rows": 30} |
| W-C5 | #/live > Pause / Resume / Cancel | PASS | PASS | — | {"run_id": 2, "paused_at": 11, "no_progress_while_paused": true, "final": "cancelled", "final_done": 11, "total": 40} |
| W-C6 | POST /sites/{id}/checks/urls (failing pages) | PASS | PASS | — | {"accepted": {"run_id": 3, "urls": 3, "other_hosts": 1, "other_examples": ["http://unresolvable-host.invalid/page"], "duplicates": 0, "spot": true, "label": "3 pages"}, "final": "completed", "pages": [["http://127.0.0.1:43469/article/1", "200"], ["http://127.… |

## D. Audit findings

The findings themselves are checked against the database in every report check (W-G1, W-G2).

| Check | Entry point | main | b8048fb | 9b4d0a4 | What was seen (latest pass) |
|---|---|---|---|---|---|
| W-D1 | #/fixes + GET /sites/{id}/fixes | PASS | PASS | — | {"api_by_severity": {"high": 1, "medium": 2, "low": 10}, "db_by_severity": {"medium": "2", "high": "1", "low": "10"}} |

## E. Fixes

| Check | Entry point | main | b8048fb | 9b4d0a4 | What was seen (latest pass) |
|---|---|---|---|---|---|
| W-E1 | #/fixes?fix= > status buttons | PASS | PASS | — | {"fix_id": 7, "transitions": [["Start working", "in_progress"], ["I've fixed it", "fixed_pending_check"], ["Won't fix", "wont_fix"], ["Reopen", "open"]], "events": [["found", ""], ["status", "in_progress"], ["status", "fixed_pending_check"], ["status", "wont_… |
| W-E2 | #/fixes?fix= > Check this fix now (page level) | FAIL | PASS | — | {"fix_id": 7, "run_id": 7, "spot_and_urls": [["t", "30"]], "pages_affected": "30", "status_after": "open"} |
| W-E3 | #/fixes?fix= > Check the whole site now (still broken) | PASS | PASS | — | {"run_id": 5, "second_request": {"run_id": 5, "kind": "coverage", "scope": "site", "joined": true, "pages": null}, "statuses_after": ["open"]} |
| W-E4 | POST /fixes/{id}/recheck (whole site, repaired) | PASS | PASS | — | {"recheck": {"run_id": 6, "kind": "coverage", "scope": "site", "joined": false, "pages": null}, "fix_statuses": [["verified", "14"]], "events_on_fix": [["5"]], "page_says_verified": true} |

## F. Sitemap QC

See SITEMAP_QC_E2E_REPORT.md.

| Check | Entry point | main | b8048fb | 9b4d0a4 | What was seen (latest pass) |
|---|---|---|---|---|---|
| W-F1 | #/today > Check the site now | PASS | PASS | — | {"run_id": 4, "status": "completed", "secs": 75, "error": null} |
| W-F2 | GET /sites/{id}/sitemap-files | PASS | PASS | — | {"files": 21, "summary": {"complete": "PARTIAL", "files": 21, "indexes": 1, "outcomes": {"ok": 11, "blocked": 2, "invalid": 2, "rejected": 1, "not_found": 2, "too_large": 1, "unreachable": 1, "server_error": 1}, "urls_listed": 50044, "urls_extracted": 39, "du… |
| W-F3 | sitemap retry policy | PASS | PASS | — | {"429": [["final", "HTTP 429; the site asked QC to wait 120 s, more than the 30 s QC waits", 0.0]], "timeout": [["retried", "timeout", 0.59], ["final", "timeout; no retry left (2 attempts at most)", 0.0]], "500": [["final", "", 0.0]], "404": [["final", "", 0.… |
| W-F4 | #/sitemaps > file drawer (lastmod) | PASS | PASS | — | {"lastmod": {"missing": 2, "invalid": 1, "future": 1}, "findings": [["SITEMAP_FORMAT_INVALID", "1 <lastmod> values are not W3C dates"]], "lastmod_fix_rows": [], "drawer_says": ["noted, not a problem", "(allowed)"]} |
| W-F5 | #/sitemaps (filter, search, refresh) | PASS | PASS | — | {"rows_all": 21, "rows_problems": 18, "api_counts": {"all": 21, "problems": 18, "ok": 11, "unread": 5}, "rows_search_lastmod": 2, "rows_after_refresh": 21} |
| W-F6 | sitemap findings -> fixes | PASS | PASS | — | {"db": [["SITEMAP_DUPLICATE_URLS", "2"], ["SITEMAP_FORMAT_INVALID", "8"], ["SITEMAP_TOO_LARGE", "2"], ["SITEMAP_UNAVAILABLE", "2"]], "api_sitemap_fixes": 14} |

## G. Reports and exports

See REPORT_EXPORT_VALIDATION.md.

| Check | Entry point | main | b8048fb | 9b4d0a4 | What was seen (latest pass) |
|---|---|---|---|---|---|
| W-G1-0 | #/reports > Download Management report (Excel) | PASS | PASS | — | {"file": "run1-qc-management-report-good-site.test-check-1.xlsx", "kind": "xlsx", "bytes": 21492, "secs": 0.2, "sheets": {"Dashboard": 60, "Pivot Summary": 48, "Non-200 Responses": 2, "Tickets": 14, "Problem Links": 2}, "formula_cells": 0, "distinct_page_urls… |
| W-G1-1 | #/reports > Download Full audit workbook (Excel) | PASS | PASS | — | {"file": "run1-qc-audit-workbook-good-site.test-check-1.xlsx", "kind": "xlsx", "bytes": 60649, "secs": 0.3, "sheets": {"Contents": 29, "Summary": 22, "Ops Ticket": 25, "Broken Links": 2, "Broken Images": 2, "Redirects": 2, "Pages Not OK": 2, "Tickets": 14, "E… |
| W-G1-2 | #/reports > Download Excel, one sheet | PASS | PASS | — | {"file": "run1-qc-report-good-site.test-check-1.xlsx", "kind": "xlsx", "bytes": 26944, "secs": 0.1, "sheets": {"QC report": 425}, "formula_cells": 0, "distinct_page_urls": 31, "missing_pages": [], "extra_addresses": []} |
| W-G1-3 | #/reports > Download Non-domain URL audit (Excel) | PASS | PASS | — | {"file": "run1-qc-non-domain-urls-good-site.test-check1.xlsx", "kind": "xlsx", "bytes": 10247, "secs": 0.1, "sheets": {"Summary": 22, "Issues": 2, "Hosts": 2, "QA-UAT-Dev-subdomain URLs": 2, "External URLs": 2}, "formula_cells": 0, "distinct_page_urls": 0} |
| W-G1-4 | #/reports > Download Excel, one sheet as CSV (ZIP) | PASS | PASS | — | {"file": "run1-qc-report-good-site.test-check-1.zip", "kind": "zip", "bytes": 3971, "secs": 0.1, "members": ["qc-report-good-site.test-check-1.csv"], "crc_ok": true} |
| W-G1-5 | #/reports > Download CSV | PASS | PASS | — | {"file": "run1-qc-report-good-site.test-check-1.csv", "kind": "csv", "bytes": 50352, "secs": 0.1, "rows": 425, "distinct_page_urls": 31, "missing_pages": [], "extra_addresses": []} |
| W-G1-6 | #/reports > Download Crawl file (.qccrawl) | PASS | PASS | — | {"file": "run1-good-site.test-check1.qccrawl", "bytes": 9366, "secs": 0.1} |
| W-G2-0 | #/reports > Build Management report (Excel) in the background | PASS | PASS | — | {"report_id": 7, "secs": 1.1, "kind": "xlsx", "bytes": 21493, "content_disposition": "attachment; filename=\"qc-management-report-good-site.test-check-1.xlsx\"", "sheets": {"Dashboard": 60, "Pivot Summary": 48, "Non-200 Responses": 2, "Tickets": 14, "Problem … |
| W-G2-1 | #/reports > Build Full audit workbook (Excel) in the background | PASS | PASS | — | {"report_id": 8, "secs": 2.1, "kind": "xlsx", "bytes": 60647, "content_disposition": "attachment; filename=\"qc-audit-workbook-good-site.test-check-1.xlsx\"", "sheets": {"Contents": 29, "Summary": 22, "Ops Ticket": 25, "Broken Links": 2, "Broken Images": 2, "… |
| W-G2-2 | #/reports > Build Excel, one sheet in the background | PASS | PASS | — | {"report_id": 9, "secs": 2.1, "kind": "xlsx", "bytes": 26944, "content_disposition": "attachment; filename=\"qc-report-good-site.test-check-1.xlsx\"", "sheets": {"QC report": 425}, "formula_cells": 0} |
| W-G2-3 | #/reports > Build Non-domain URL audit (Excel) in the background | PASS | PASS | — | {"report_id": 10, "secs": 2.0, "kind": "xlsx", "bytes": 10247, "content_disposition": "attachment; filename=\"qc-non-domain-urls-good-site.test-check1.xlsx\"", "sheets": {"Summary": 22, "Issues": 2, "Hosts": 2, "QA-UAT-Dev-subdomain URLs": 2, "External URLs":… |
| W-G2-4 | #/reports > Build SEO workbook (Excel) in the background | PASS | PASS | — | {"report_id": 11, "secs": 2.1, "kind": "xlsx", "bytes": 24414, "content_disposition": "attachment; filename=\"qc-seo-workbook-good-site.test-check-1.xlsx\"", "sheets": {"Summary": 22, "Elements": 13, "Rules": 141, "SEO problems": 8, "Pages": 31, "Canonical": … |
| W-G2-5 | #/reports > Build Summary for people (PDF) in the background | PASS | PASS | — | {"report_id": 12, "secs": 3.2, "kind": "pdf", "bytes": 121072, "content_disposition": "attachment; filename=\"qc-report-good-site.test-check-1.pdf\"", "pdf_pages": 4, "mentions_host": true} |
| W-G3 | exports: formula injection | PASS | PASS | — | {"spot_run": 8, "failed": [], "pages-inventory-csv": {"status": 200, "formula_cells": 0, "texts_found": ["'=HYPERLINK(\"http://attacker.test/\",\"open\")"], "csv_cells_left_runnable": []}, "one-sheet-xlsx": {"status": 200, "formula_cells": 0, "texts_found": [… |
| W-G4 | exports: bad requests | PASS | PASS | — | {"/api/v2/sites/3/export.xlsx?run=999999": 404, "/api/v2/sites/3/export.nope": 404, "/api/v2/runs/999999/report.zip": 404, "/api/v2/reports/999999/download": 404, "/api/v2/runs/1/seo/report.nope": 404, "POST kind=nope": 400} |
| W-G5 | LibreOffice open test | PASS | PASS | — | {"run1-qc-report-good-site.test-check-1.xlsx": "opened", "run1-qc-audit-workbook-good-site.test-check-1.xlsx": "opened", "run1-qc-management-report-good-site.test-check-1.xlsx": "opened", "run1-qc-non-domain-urls-good-site.test-check1.xlsx": "opened", "run1-c… |
| W-G6 | temp-file cleanup | PASS | PASS | — | {"new_temp_files": [], "data_dir_checked": true} |

## H. Settings

| Check | Entry point | main | b8048fb | 9b4d0a4 | What was seen (latest pass) |
|---|---|---|---|---|---|
| P-H1 | PUT /api/v2/mail, GET /api/v2/mail | PASS | PASS | — | {"status": 200, "host": "127.0.0.1", "port": 46283, "password_in_api_or_db_plaintext": false, "keys": ["attach_report", "can_edit", "enabled", "host", "last_result", "max_attach_mb", "password_set", "port", "recipients", "secret_key_set", "security", "sender"… |
| P-H2 | POST /api/v2/mail/test | PASS | PASS | — | {"status": 200, "received": true, "to": ["<lead@e2e.test>"], "subject": "Subject: [QC] Test e-mail", "signed_in_with_the_saved_password": true} |
| P-H3 | POST /api/v2/mail/test (nothing listening) | PASS | PASS | — | {"status": 502, "title": "The test e-mail wasn't sent", "detail": "Nothing is listening at 127.0.0.1:40555 (connection refused)."} |
| P-H4 | PUT /api/v2/mail (invalid) | PASS | PASS | — | {"security": 400, "host": 400} |
| P-H5 | GET/PUT /api/v2/server-settings | PASS | PASS | — | {"before": {"value": "24", "source": "default"}, "saved": {"value": "36.0", "source": "app"}, "after_reset": {"value": "24", "source": "default"}, "invalid": 400, "not_listed": 400} |

## I. Worker

| Check | Entry point | main | b8048fb | 9b4d0a4 | What was seen (latest pass) |
|---|---|---|---|---|---|
| P-I1 | worker killed (SIGKILL) during a check | PASS | PASS | — | {"run": 9, "worker_killed": 24325, "worker_restarted_as": 850, "pages_before_kill": 6, "status_at_kill": "running", "status": "completed", "pages": "30", "distinct_pages": "30", "events": ["created", "worker", "started", "reuse", "worker_lost", "worker", "sta… |
| P-I2 | Ctrl+C (SIGINT) to the launcher | FAIL | PASS | PASS | {"stopped_within_60s": true, "seconds": 0.5, "needed_second_ctrl_c": false, "had_to_kill": false, "worker_still_running": false} |
| P-I3 | start again after a stop | PASS | FAIL | PASS | {"started": true, "seconds_to_answer": 0.5, "before": ["3", "9", "229", "72", "15"], "after": ["3", "9", "229", "72", "15"], "report_download": {"kind": "summary_pdf", "status": 200, "bytes": 121072}, "launcher_pid": 14003} |

## Security

| Check | Entry point | main | b8048fb | 9b4d0a4 | What was seen (latest pass) |
|---|---|---|---|---|---|
| P-S1 | checks of local, private and metadata addresses | FAIL | PASS | — | {"tree": "defsuite", "by_target": {"http://127.0.0.1:43409/": {"run": "failed", "pages": ""}, "http://localhost:43409/": {"run": "failed", "pages": ""}, "http://good-site.test:43409/": {"run": "failed", "pages": ""}, "http://0.0.0.0:43409/": {"run": "failed",… |
| P-API2 | POST /api/v2/sites, DELETE /api/v2/sites/{id} from another website; GET with another Host name | PASS | PASS | PASS | {"post_from_other_origin": 403, "delete_from_other_origin": 403, "other_host_name": 400, "site_created": false} |

## API sweep

| Check | Entry point | main | b8048fb | 9b4d0a4 | What was seen (latest pass) |
|---|---|---|---|---|---|
| P-API1 | 147 operations from /openapi.json | PASS | PASS | PASS | {"calls": 147, "by_status": {"200": 14, "422": 26, "404": 106, "400": 1}, "server_errors": [], "not_called (whole-workspace actions, covered by workflows)": 20} |

## Command line

| Check | Entry point | main | b8048fb | 9b4d0a4 | What was seen (latest pass) |
|---|---|---|---|---|---|
| C-1 | python -m qc6.db.migrate | PASS | PASS | — | {"first": {"exit": 0, "applied": "33", "s": 0.2, "out": ".sql', '026_url_key.sql', '027_search_detail.sql', '028_app_config.sql', '029_spider_indexability.sql', '030_fix_remaps.sql', '031_score_explain.sql', '032_fix_counts.sql', '033_fix_counts_title.sql']"}… |
| C-2 | python -m qc6.admin create-workspace / add-member / list | PASS | PASS | — | {"create": [0, "Workspace 1 created; lead@e2e.test is its owner."], "add_member": [0, "editor@e2e.test added as editor (member 2)."], "list": [0, "1  E2E Studio                      lead@e2e.test                        owner\n   1  E2E Studio                 … |
| C-3 | python -m qc6.cli check --url ... --run-here --fail-on critical | PASS | PASS | — | {"sites_before": [0, "No sites yet."], "check_exit": 0, "seconds": 1.6, "answer": {}, "run": [["completed", "3"]], "stderr": "ge open (http://good-site.test:8765/robots.txt -> 200 on probe #1)\n[QC6] step report_package: 0.02 s\n[QC6] step link_facts: 0.07 s\… |
| C-4 | python -m qc6.cli status / problems / page / export | PASS | PASS | — | {"status": [0, "Check 1 of good-site.test: completed\n  3 pages: 3 OK, 0 redirects, 0 errors\n  Problems found: 1 high, 2 medium, 9 low"], "problems": [0, "tatus\": \"open\",\n      \"example_url\": \"http://good-site.test:8765/\",\n      \"regressed\": false… |
| C-5 | python -m qc6.mcp_server (JSON-RPC over stdio) | PASS | PASS | — | {"exit": 0, "tools": ["list_sites", "start_check", "check_status", "list_problems", "page_info", "update_problem"], "list_sites": "{\"content\": [{\"type\": \"text\", \"text\": \"[\\n {\\n  \\\"id\\\": 1,\\n  \\\"name\\\": \\\"good-site.test\\\",\\n  \\\"prim… |
| C-6 | python -m qc6.import_v5 list / inventory / import | PASS | PASS | — | {"list": [0, "          COMPLETED         3 pages       30 issues  2026-12-20T08:02  synthetic onpage_gc_1\nonpage_gc_2              COMPLETED         3 pages       29 issues  2026-12-20T08:02  synthetic onpage_gc_2"], "inventory": [0, "qlite_sequence        … |
| C-7 | python -m qc6.xlsx_check FILE | PASS | PASS | — | {"workbook": "run1-qc-audit-workbook-good-site.test-check-1.xlsx", "exit": 0, "out": "e2eh2/out/downloads/run1-qc-audit-workbook-good-site.test-check-1.xlsx: ok", "broken_file": [1, "e2eh3/cli/not_a_workbook.xlsx: 1 problem(s)\n  not a zip package: File is no… |
| C-8 | python -m qc6.db.find_server | PASS | PASS | — | {"port_5432_in_use": false, "exit": 2, "expected_exit": 2, "out": ""} |
| C-9 | ./start.sh (Linux) | — | — | PASS | {"fresh": {"seconds_to_answer": 11.8, "me": 200, "index": 200, "ctrl_c_stopped_s": 2.5, "launcher_left": false, "worker_left": false}, "reuse": {"seconds_to_answer": 1.1, "me": 200, "index": 200, "ctrl_c_stopped_s": 3.0, "launcher_left": false, "worker_left":… |
| C-10 | ./start.command (macOS) | — | — | BLOCKED | BLOCKED: no macOS machine here. CI's macOS job checks start.sh's syntax, that start.sh and start.command are executable, and that find_server finds the Mac's PostgreSQL, then runs the full suite; it does not start QC with start.command. |
| C-11 | start.bat (Windows) | — | — | BLOCKED | BLOCKED: no Windows machine here. CI's Windows job runs the full suite under Windows; it does not start QC with start.bat. |
| C-12 | docker compose up --build (Dockerfile, docker-compose.yml), README 'Docker' | FAIL | — | PASS | {"after_sign_in_h1": "New check", "me": 200, "site_create": 201, "run_create": 201, "run_status": "completed", "run_seconds": 4.0, "pages_done": 4, "report_request": 202, "report_download": {"status": 200, "bytes": 102885, "pdf": true}, "live_h1": "New check"… |

## Steps and expected results

| Check | Steps | Expected |
|---|---|---|
| C-9 | fresh checkout of 9b4d0a4 with no .venv; PORT=8107, its own database and data folder; wait until it answers; Ctrl+C; start it again (now reusing .venv); Ctrl+C | first start makes .venv, installs requirements, applies migrations, starts the app and a worker; the second reuses them; both answer; Ctrl+C stops the app and the worker |
| C-12 | round 2 on 9b4d0a4: build the image (plus 3 lines that trust this test machine's TLS proxy, test-only), compose up with a test override (a fixture site in the compose network; private targets allowed for it), admin create-workspace and set-password as README says, sign in with Chromium at http://localhost:8003, add the fixture site, run a check, build and download the summary PDF, compose down -v | image builds; migrate exits 0; api and worker run; sign-in works; the check completes; the report downloads; no 500s; no password or key in the logs |
| P-I3 | start the launcher again with the same database and data folder; compare sites, checks, pages, fixes and ready reports; download a report made before the restart | everything is still there and the old report downloads |
| W-B1 | type the fixture site address and a name, Add site; refresh | site page opens; one new sites row with that name; API returns it; still there after refresh |
| W-B2-0 | Add site with 'ftp://bad.example' (not http(s)) | refused with a message on the field; no row added |
| W-B2-1 | Add site with 'not a web address' (free text) | refused with a message on the field; no row added |
| W-B2-2 | Add site with 'http://' (no host) | refused with a message on the field; no row added |
| W-B2-3 | Add site with 'javascript:alert(1)' (script address) | refused with a message on the field; no row added |
| W-B3 | add the same address again (trailing slash) | told it is already set up, with a link to it; no second row |
| W-B4 | change Brand terms, Save 1 change, refresh | saved: API, database and the field after refresh all show the new value |
| W-B5 | add a throwaway site, Danger zone, type its name, Delete the site; open the old link | back on Sites; API 404; row gone; the old link explains the site is gone |
| W-C1 | New check, Sitemap, paste the good fixture's sitemap index (index > 4 children incl. gzip, nested index, redirect), Get the URLs; download the CSV | 30 addresses (12+8+6+4) listed; url_lists and list_urls agree; the CSV has 30 rows |
| W-C2 | Start crawling; watch progress; wait for the end | statuses move queued/running -> completed; 30 pages stored, all HTTP 200; the card says finished |
| W-C3 | open Live crawl for the finished check | shows the finished check with its 30 pages |
| W-C4 | open All pages | the discovered pages are listed (API total >= 30) |
| W-C5 | start a slow 40-page check; Pause; wait; refresh; Resume; Cancel | paused (no progress while paused, survives refresh), resumes, then ends cancelled |
| W-C6 | check a 404, a bot-challenge 403 and an address on another host alongside a good page | the check completes; failures are recorded as such, other-host address left out |
| W-D1 | open Fixes; compare its list with the database | the screen loads; the API's fixes by severity match the database |
| W-E1 | Start working, I've fixed it, Won't fix, Reopen | each button moves the fix to the expected status in the database and records history |
| W-E2 | ask for a page check of a fix whose pages are unchanged | a spot check of exactly the affected pages runs; the problem is still there, so the fix is not marked verified |
| W-E3 | open a sitemap fix while the files are still broken, Check the whole site now; ask again while it runs | the second request joins the running check (same run, joined=true); after it, no sitemap fix is marked verified because nothing was repaired |
| W-E4 | repair the fixture's sitemaps, ask for a whole-site check from one sitemap fix | the check reads every listed file; all 14 sitemap fixes become verified |
| W-F1 | pick the faulty fixture site, Check the site now, wait | a whole-site check runs and completes despite 20 faulty sitemap files |
| W-F2 | read the inventory of the check | 21 files; each file's outcome and sitemap rules match the fixture's design (index, gzip, nested, 404/410, 403/429 blocked, 500, timeout, DNS refusal, oversize, >50,000 entries, malformed, empty, HTML, namespace, bad loc, duplicates, lastmod) |
| W-F3 | inspect the attempt log of the 429 (Retry-After 120), timeout, 500 and 404 files | 429 asking for more than the 30 s cap is not waited for and says so; a timeout is retried once (2 attempts); 500 and 404 are final answers (1 attempt) |
| W-F4 | open the file with valid, future, missing and invalid lastmod values | counts 2 missing / 1 future / 1 invalid; only the invalid value raises a (format) finding; missing and future stay informational, unscored, no fix of their own |
| W-F5 | open Sitemap files; All; With problems; search 'lastmod'; refresh | 21 rows; the problem filter matches the API count; search finds the 2 lastmod files; refresh shows the whole list |
| W-F6 | read the site's fixes (DB and API) | one fix per faulty file and rule: 8 format, 2 duplicate, 2 too large, 2 unavailable (14) |
| W-G1-0 | open Reports for check 1, Download Management report (Excel) | a xlsx file downloads and opens; page rows match the 30 stored pages where the file lists pages |
| W-G1-1 | open Reports for check 1, Download Full audit workbook (Excel) | a xlsx file downloads and opens; page rows match the 30 stored pages where the file lists pages |
| W-G1-2 | open Reports for check 1, Download Excel, one sheet | a xlsx file downloads and opens; page rows match the 30 stored pages where the file lists pages |
| W-G1-3 | open Reports for check 1, Download Non-domain URL audit (Excel) | a xlsx file downloads and opens; page rows match the 30 stored pages where the file lists pages |
| W-G1-4 | open Reports for check 1, Download Excel, one sheet as CSV (ZIP) | a zip file downloads and opens; page rows match the 30 stored pages where the file lists pages |
| W-G1-5 | open Reports for check 1, Download CSV | a csv file downloads and opens; page rows match the 30 stored pages where the file lists pages |
| W-G1-6 | open Reports for check 1, Download Crawl file (.qccrawl) | a qccrawl file downloads and opens; page rows match the 30 stored pages where the file lists pages |
| W-G2-0 | Build Management report (Excel); wait for the worker; refresh; download | the worker builds it; it is listed as ready with a download link after refresh; the file opens |
| W-G2-1 | Build Full audit workbook (Excel); wait for the worker; refresh; download | the worker builds it; it is listed as ready with a download link after refresh; the file opens |
| W-G2-2 | Build Excel, one sheet; wait for the worker; refresh; download | the worker builds it; it is listed as ready with a download link after refresh; the file opens |
| W-G2-3 | Build Non-domain URL audit (Excel); wait for the worker; refresh; download | the worker builds it; it is listed as ready with a download link after refresh; the file opens |
| W-G2-4 | Build SEO workbook (Excel); wait for the worker; refresh; download | the worker builds it; it is listed as ready with a download link after refresh; the file opens |
| W-G2-5 | Build Summary for people (PDF); wait for the worker; refresh; download | the worker builds it; it is listed as ready with a download link after refresh; the file opens |
| W-G3 | check a page whose title, h1, h2 and description start with = + @ -; export the check as Excel, full workbook and CSV | the texts appear as text: no formula cells in the workbooks; every such CSV cell starts with an apostrophe |
| W-G4 | ask for exports of a missing check, an unknown format, a missing report, an unknown kind | each answers 4xx with a message, never 5xx |
| W-G5 | convert every downloaded workbook with LibreOffice (headless) | LibreOffice opens each one (this is not a Microsoft Excel validation) |
| W-G6 | compare temp files (system temp and the data folder) before and after every export | no temporary export file is left behind |
| P-H1 | save SMTP settings with a password, read them back, look for the password in the answer and the database | saved; the password is never returned and is stored sealed (not as plain text) |
| P-H2 | send the test e-mail to a local SMTP sink (AUTH PLAIN) with the password field left empty, so the saved (sealed) password must be used | 200; the sink is signed in to with the saved password and receives one message to the recipient |
| P-H3 | send the test e-mail to a port where nothing listens | 502 with a plain reason, no server error, no password in the answer |
| P-H4 | save an unknown security mode, then a host with spaces | 400 for both with a plain reason; nothing saved |
| P-H5 | save REUSE_HOURS=36, read back, reset, then try an invalid value and a setting that isn't in the list | saved and shown; reset restores the earlier value; 400 for the invalid value and for the unlisted setting |
| P-I1 | start a 30-page check at 2 requests/s, kill the worker process (SIGKILL) once 3 pages are read, wait | the launcher starts a new worker; the check is picked up again and completes with every page exactly once |
| P-I2 | stop the running app the documented way and time it | the app and its worker stop within 60 s |
| P-S1 | on a second instance without QC6_ALLOW_PRIVATE_TARGETS, add a site for each address and run a check of it; a local server counts every request it receives | every check ends without fetching; the local server receives no request |
| P-API2 | send changes with Origin: another website (what a page elsewhere would send), then a read under a host name the server doesn't own (DNS rebinding) | 403 for both changes, 400 for the unknown host name, nothing created |
| P-API1 | call every GET (unknown ids where the path has one) and every POST/PUT/PATCH/DELETE that names an object, with an unknown id and an empty body | no 5xx and no dropped connection; unknown objects answer 4xx |
| C-1 | run on an empty database, then again | every migration applied once; the second run changes nothing; exit 0 both times |
| C-2 | create a workspace, add an editor, list; then add a member with a role that doesn't exist | created and listed; the unknown role is refused with a message and a non-zero exit, no traceback |
| C-3 | list sites (none yet), then check three pages of the fixture site in this process | the check completes with all three pages; exit 0, or 1 only if critical problems were found |
| C-4 | read the check's status, the site's problems and one page; export its report; ask for a check that doesn't exist | each answers with what the check found; the report file is written; the unknown check is a plain message and a non-zero exit, no traceback |
| C-5 | initialize, list tools, call list_sites and check_status, then an unknown tool and an unknown method | the server names itself, lists its tools, answers with the site and the completed check, and answers the unknown tool and method with errors |
| C-6 | build a QC5 audit database from the repo's synthetic fixture (tests/fixtures/v5/gc.sql), list it, show its inventory, import it into the site; then give it a file that isn't a QC5 database | listed and imported as new checks; the other file is refused with a message, no traceback |
| C-7 | check a workbook QC produced (--workbook), then a file that isn't a workbook | the QC workbook passes (exit 0); the broken file is reported (non-zero exit), no traceback |
| C-8 | run the start scripts' database finder on this machine (nothing listens on 5432 here; the test server is on another port) | exit 2 (its documented 'nothing answers on the port') when nothing answers on 5432 (exit 0 if something does; the start scripts print the message for each exit code); never a password in the output |
| C-10 | start QC this way | QC starts and answers |
| C-11 | start QC this way | QC starts and answers |


---

Tested trees: main **9ba9f33** (pass 2), **b8048fb** (pass 3: #156 before D-11 and D-12), **9b4d0a4** (pass 4: #156 as it stands). Every figure here comes from `evidence/` (see README.md).
