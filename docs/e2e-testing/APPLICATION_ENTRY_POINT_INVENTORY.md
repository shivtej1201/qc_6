# Application entry point inventory

Every way into QC, with the status it ended with. The inventory was built from the code, not from memory:
- **API:** every FastAPI route the app serves (`scripts/e2e/inventory.py` reads them from the app object), which
  screens' code calls each one, and which tests name it.
- **Screens:** every menu entry the running app shows, read from the sidebar in both states.
- **Command line:** every `python -m` module with a `main`, the three start scripts, the Dockerfile and docker-compose.yml.

Statuses:
- **PASS:** tested on the real app and it behaved as expected.
- **FAIL:** a defect was found (see the register).
- **BLOCKED:** cannot be tested in this environment, with the reason given.
- **NOT EXERCISED:** testable, but not tested in these runs. This is a gap, and it is not counted as PASS.

## Summary

| Entry point | Scope | Status | Notes |
|---|---|---|---|
| Web app: menu screens | 26 (+ account, shown with QC's own sign-in) | PASS on 9b4d0a4's code (pass 3) | D-10 open (P3); D-01, D-07 fixed in #156 |
| Web app: site tabs and deep links | 4 tabs, 14 deep links | PASS (pass 3) | FRONTEND_ROUTE_COVERAGE.md |
| Web app: invalid addresses | 14 addresses × 2 states × 2 widths | PASS (pass 3); main FAIL ×10 (D-01) |  |
| Web app: navigation, back/forward | 53 checks | PASS |  |
| REST API | 174 operations | 74 success seen, 78 refusals only, 22 not exercised | Refusals-only and not-exercised are not PASS: API_INTEGRATION_TEST_REPORT.md |
| Server-sent events `/api/v2/stream` | Live screen | PASS on b8048fb and 9b4d0a4; FAIL on main (D-05) |  |
| `python -m qc6.launcher` | every pass | PASS on 9b4d0a4 (P-I2, P-I3 ×2); main FAIL P-I2 (D-05/D-06); b8048fb FAIL P-I3 (D-11) |  |
| `./start.sh` (Linux) | C-9 | PASS | fresh checkout and reuse |
| `./start.command` (macOS) | C-10 | BLOCKED | no macOS machine |
| `start.bat` (Windows) | C-11 | BLOCKED | no Windows machine |
| `docker compose up --build` | C-12 | PASS ×2 on 9b4d0a4; FAIL on main (D-12) |  |
| Docker `https` profile (Caddy) | — | BLOCKED | needs a public domain name and ports 80/443 reachable from the internet; not allowed here |
| `python -m qc6.workers.runner` | P-I1 | PASS (killed mid-check, the check resumed and completed once) |  |
| `python -m qc6.db.migrate` | C-1 | PASS |  |
| `python -m qc6.admin` | C-2 | PASS |  |
| `python -m qc6.cli` | C-3, C-4 | PASS |  |
| `python -m qc6.mcp_server` | C-5 | PASS |  |
| `python -m qc6.import_v5` | C-6 | PASS |  |
| `python -m qc6.xlsx_check` | C-7 | PASS |  |
| `python -m qc6.db.find_server` | C-8 | PASS |  |
| E-mail (SMTP) | P-H1–P-H4 | PASS | local SMTP sink |
| Server settings | P-H5 | PASS |  |
| Search Console, issue trackers, AI providers, Looker connector | growth/*, tickets/sync, ai, briefs rewrite, integrations | BLOCKED | external accounts and public services are not available here; only their refusals were exercised |
| Scheduled checks | schedules screen; POST /api/v2/schedules | Screen PASS; creating a schedule NOT EXERCISED | gap |
| Microsoft Excel | — | BLOCKED | not installed; LibreOffice and structural checks recorded separately |

## Screens in the menu

`#/today`, `#/sites`, `#/start`, `#/live`, `#/queue`, `#/schedules`, `#/site?id=3&tab=history`, `#/insights`, `#/performance`, `#/seo`, `#/pages`, `#/sitemaps`, `#/links`, `#/links?d=images`, `#/fixes`, `#/tickets`, `#/reports`, `#/email`, `#/growth`, `#/logs`, `#/journeys`, `#/data`, `#/custom`, `#/settings`, `#/connections`, `#/design`.

## API operations

All 174 operations, with what each pass logged, are in API_INTEGRATION_TEST_REPORT.md and in the workbook
(`E2E_RESULTS.xlsx`, sheet "API operations").


---

Tested trees: main **9ba9f33** (pass 2), **b8048fb** (pass 3: #156 before D-11 and D-12), **9b4d0a4** (pass 4: #156 as it stands). Every figure here comes from `evidence/` (see README.md).
