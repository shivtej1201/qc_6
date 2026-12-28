# API integration test report

## How the API was exercised

- **Through the UI.** Every route check, workflow and download went through the real app, the real API and a real
  PostgreSQL. Nothing was mocked.
- **Directly.** The workflows call the API where the UI doesn't offer the action, or to check the stored result
  against what the screen shows (`W-*`, `P-*` in USER_WORKFLOW_TEST_REPORT.md).
- **A sweep (P-API1).** Every GET in `/openapi.json`, and every POST/PUT/PATCH/DELETE that names an object, was called
  with an unknown id and an empty body: 147 calls per pass. The expectation: no 5xx, no dropped connection, and
  unknown objects answered 404/422. 20 whole-workspace actions were not called by the sweep; the workflows cover them.
- **Origin and Host (P-API2).** POST and DELETE from another website must be refused (403), and a request with
  another Host header must be refused (400), with no site created.

What counts as exercised comes only from the app's own access log (uvicorn lines in the launcher and container logs,
matched to the route templates, most specific first). Nothing is inferred from the test code.

## Results

| | Pass 2, main | Pass 3, b8048fb | Pass 4, 9b4d0a4 |
|---|---|---|---|
| Requests logged by the app | 3541 | 2364 | 328 |
| Server errors (5xx other than 502) | 0 | 0 | 0 |
| 502 (an upstream refused: the mail test against a closed port, by design) | 3 | 1 | 0 |
| Sweep calls (P-API1) | 147 | 147 | 147 |
| Requests to no route | 60 × `GET /api/v2/health` (404): the harness's start-up wait asked for a route QC doesn't have; fixed in the harness | 0 | 0 |

Sweep answers on b8048fb: 200 × 14, 400 × 1, 404 × 106, 422 × 26 (the same on main and on 9b4d0a4).

**Operation coverage (174 operations: every route the app serves, 167 of them under
`/api/`):**

| Class | Operations | Share |
|---|---|---|
| Exercised, a success answer seen | 74 | 42.5% |
| Exercised, refusals only (unknown id, validation) | 78 | 44.8% |
| Not exercised | 22 | 12.6% |
| **Exercised at all** | **152** | **87.4%** |

"Refusals only" means the operation answered correctly for unknown or invalid input, but its successful path was not
run end to end. Most of these need data or services the fixtures don't provide: Search Console data (growth),
log-file uploads, AI briefs and rewrites, issue-tracker sync, product feeds, journeys with a recorded script, custom
extraction rules. They are **not** counted as passed. The successful path is a known gap (RELEASE_READINESS_ASSESSMENT.md).

**Not exercised:** the interactive API docs (`/docs`, `/redoc`, the OAuth redirect page), `/metrics`, and the SPA
fallback and assets mount. Also not exercised: the sign-in flows of QC's own sign-in (2FA setup, enable and disable;
password change; forgot, reset and verify; signup; logout). Login itself was used in the Docker run. And these
actions: create a schedule, upload a URL list, upload a crawl file, clear the workspace's data, and the two formatted
report routes `sites/{id}/report.{fmt}` and `runs/{id}/seo/page-report.{fmt}`.

## UI and API matrix

`UI views` is how many screens' code calls the operation (from `web/src`). `Tests` is how many backend test modules
name its address. The per-pass cells are the HTTP statuses the app logged.

| Method | Path | UI views | Tests | Pass 2 (main) | Pass 3 (b8048fb) | Pass 4 (9b4d0a4) | Class |
|---|---|---|---|---|---|---|---|
| GET | /openapi.json | 0 | 0 | 200×2 | 200×2 | 200×2 | exercised (success seen) |
| GET | /docs | 0 | 0 |  |  |  | not exercised |
| GET | /docs/oauth2-redirect | 0 | 0 |  |  |  | not exercised |
| GET | /redoc | 0 | 0 |  |  |  | not exercised |
| GET | /api/v2/me | 2 | 6 | 200×48 | 200×32 | 200×6 | exercised (success seen) |
| GET | /api/v2/members | 1 | 0 | 200×45 | 200×24 | 200×2 | exercised (success seen) |
| GET | /api/v2/sites | 1 | 10 | 200×460, 400×1 | 200×269, 400×2 | 200×3, 400×2 | exercised (success seen) |
| GET | /api/v2/sites/duplicates | 9 | 20 | 200×32 | 200×22 | 200×2 | exercised (success seen) |
| POST | /api/v2/sites | 1 | 10 | 201×22, 400×3, 403×1, 409×2 | 201×11, 400×4, 403×2, 409×1 | 201×1, 403×2 | exercised (success seen) |
| GET | /api/v2/sites/{site_id} | 9 | 20 | 200×61, 404×10 | 200×31, 404×8 | 404×2 | exercised (success seen) |
| PATCH | /api/v2/sites/{site_id} | 9 | 20 | 200×3, 404×2 | 200×3, 404×2 | 404×2 | exercised (success seen) |
| POST | /api/v2/sites/{site_id}/login-test | 3 | 2 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| POST | /api/v2/sites/{site_id}/alerts/test | 0 | 0 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| POST | /api/v2/sites/{site_id}/journeys/convert | 1 | 0 | 422×2 | 422×2 | 422×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/today | 3 | 2 | 200×20, 404×2 | 200×9, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/sites/{site_id}/insights | 5 | 1 | 200×46, 404×2 | 200×23, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/sites/{site_id}/presets | 2 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/fixes | 2 | 2 | 200×55, 404×2 | 200×28, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/fixes/{fix_id} | 1 | 10 | 200×14, 404×6 | 200×8, 404×4 | 404×2 | exercised (success seen) |
| PATCH | /api/v2/fixes/{fix_id} | 1 | 10 | 200×8, 404×2 | 200×4, 404×2 | 404×2 | exercised (success seen) |
| POST | /api/v2/fixes/{fix_id}/ticket | 1 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/internal-tickets | 3 | 3 | 200×26, 404×2 | 200×13, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/sites/{site_id}/internal-tickets/{tid}/attachment.xlsx | 1 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/internal-tickets.csv | 3 | 2 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| PUT | /api/v2/sites/{site_id}/ticket-template | 3 | 2 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| PUT | /api/v2/sites/{site_id}/ticket-grouping | 3 | 2 | 422×2 | 422×2 | 422×2 | exercised (refusals only) |
| POST | /api/v2/sites/{site_id}/internal-tickets/{tid}/raised | 1 | 0 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| POST | /api/v2/sites/{site_id}/tickets/sync | 0 | 0 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/mail | 1 | 2 | 200×18 | 200×10 | 200×2 | exercised (success seen) |
| PUT | /api/v2/mail | 1 | 2 | 200×4, 400×4 | 200×2, 400×2 |  | exercised (success seen) |
| POST | /api/v2/mail/test | 1 | 1 | 200×1, 502×3 | 200×1, 502×1 |  | exercised (success seen) |
| POST | /api/v2/runs/{run_id}/send-summary | 1 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/schedules | 1 | 1 | 200×16 | 200×9 | 200×2 | exercised (success seen) |
| POST | /api/v2/schedules | 1 | 1 |  |  |  | not exercised |
| PATCH | /api/v2/schedules/{sid} | 1 | 1 | 200×2 | 200×2 | 200×2 | exercised (success seen) |
| DELETE | /api/v2/schedules/{sid} | 1 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| POST | /api/v2/schedules/{sid}/run | 1 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| POST | /api/v2/sites/{site_id}/runs | 9 | 4 | 201×3, 404×2 | 201×2, 404×2 | 201×1, 404×2 | exercised (success seen) |
| POST | /api/v2/sites/{site_id}/checks/urls | 1 | 1 | 201×12, 422×2 | 201×11, 422×2 | 422×2 | exercised (success seen) |
| POST | /api/v2/sites/{site_id}/checks/upload | 1 | 1 | 400×2 | 400×2 | 400×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/runs | 9 | 4 | 200×170, 404×2 | 200×84, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/runs/{run_id} | 1 | 9 | 200×380, 404×6 | 200×288, 404×4 | 200×3, 404×2 | exercised (success seen) |
| POST | /api/v2/runs/{run_id}/pause | 2 | 1 | 200×1, 404×2 | 200×1, 404×2 | 404×2 | exercised (success seen) |
| POST | /api/v2/runs/{run_id}/resume | 2 | 1 | 200×1, 404×2 | 200×1, 404×2 | 404×2 | exercised (success seen) |
| POST | /api/v2/runs/{run_id}/stop | 2 | 1 | 200×1, 404×2 | 200×1, 404×2 | 404×2 | exercised (success seen) |
| POST | /api/v2/runs/{run_id}/retry | 2 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/runs/{run_id}/timeline | 1 | 1 | 200×58, 404×2 | 200×41, 404×2 | 404×2 | exercised (success seen) |
| POST | /api/v2/lists | 1 | 10 | 201×1 | 201×1 |  | exercised (success seen) |
| POST | /api/v2/lists/upload | 1 | 9 |  |  |  | not exercised |
| POST | /api/v2/lists/{lid}/add | 1 | 0 | 422×2 | 422×2 | 422×2 | exercised (refusals only) |
| POST | /api/v2/lists/{lid}/add-upload | 1 | 0 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/lists/{lid}/rejected.csv | 1 | 0 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/lists | 1 | 10 | 200×268 | 200×246 | 200×4 | exercised (success seen) |
| GET | /api/v2/lists/{lid} | 1 | 9 | 200×17, 404×8 | 200×17, 404×6 | 404×2 | exercised (success seen) |
| POST | /api/v2/lists/{lid}/cancel | 1 | 0 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| DELETE | /api/v2/lists/{lid} | 1 | 9 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| POST | /api/v2/lists/{lid}/start | 1 | 2 | 201×1, 404×2 | 201×1, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/lists/{lid}/urls.{fmt} | 1 | 2 | 200×1, 404×2 | 200×1, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/worker | 1 | 1 | 200×254 | 200×232 | 200×4 | exercised (success seen) |
| GET | /api/v2/auth/mode | 1 | 1 | 200×387 | 200×227 | 200×5 | exercised (success seen) |
| POST | /api/v2/auth/login | 1 | 2 |  |  | 200×1 | exercised (success seen) |
| POST | /api/v2/auth/2fa | 1 | 1 |  |  |  | not exercised |
| POST | /api/v2/auth/logout | 2 | 1 |  |  |  | not exercised |
| GET | /api/v2/auth/account | 1 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| POST | /api/v2/auth/password | 1 | 1 |  |  |  | not exercised |
| POST | /api/v2/auth/forgot | 1 | 1 |  |  |  | not exercised |
| POST | /api/v2/auth/signup | 1 | 1 |  |  |  | not exercised |
| POST | /api/v2/auth/verify | 1 | 1 |  |  |  | not exercised |
| POST | /api/v2/auth/reset | 1 | 1 |  |  |  | not exercised |
| POST | /api/v2/auth/2fa/setup | 1 | 1 |  |  |  | not exercised |
| POST | /api/v2/auth/2fa/enable | 1 | 1 |  |  |  | not exercised |
| POST | /api/v2/auth/2fa/disable | 1 | 1 |  |  |  | not exercised |
| GET | /api/v2/ai/status | 2 | 2 | 200×26 | 200×14 | 200×2 | exercised (success seen) |
| POST | /api/v2/fixes/{fix_id}/ai | 1 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| POST | /api/v2/sites/{site_id}/briefs | 3 | 2 | 422×2 | 422×2 | 422×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/briefs | 3 | 2 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/briefs/{brief_id} | 0 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/briefs/{brief_id}/brief.md | 1 | 0 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| PUT | /api/v2/briefs/{brief_id}/sections/{name} | 1 | 0 | 422×2 | 422×2 | 422×2 | exercised (refusals only) |
| POST | /api/v2/briefs/{brief_id}/sections/{name}/rewrite | 1 | 0 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| DELETE | /api/v2/briefs/{brief_id} | 0 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/fixes/{fix_id}/ai | 1 | 1 | 200×6, 404×2 | 200×4, 404×2 | 404×2 | exercised (success seen) |
| PATCH | /api/v2/ai/{sid} | 2 | 2 | 422×2 | 422×2 | 422×2 | exercised (refusals only) |
| DELETE | /api/v2/runs/{run_id} | 1 | 9 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| DELETE | /api/v2/journeys/{journey_id} | 1 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| DELETE | /api/v2/sites/{site_id} | 9 | 20 | 200×1, 403×1, 422×3 | 200×1, 403×2, 422×2 | 403×2, 422×2 | exercised (success seen) |
| POST | /api/v2/workspace/clear-data | 1 | 1 |  |  |  | not exercised |
| GET | /api/v2/stream | 1 | 0 | 200×8, 404×2 | 200×7, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/sites/{site_id}/templates | 3 | 2 | 200×15, 404×2 | 200×8, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/sites/{site_id}/page | 2 | 2 | 200×12, 404×4, 422×2 | 200×6, 404×2, 422×2 | 422×2 | exercised (success seen) |
| GET | /api/v2/sites/{site_id}/page/seo | 0 | 1 | 200×12, 404×4, 422×2 | 200×6, 404×2, 422×2 | 422×2 | exercised (success seen) |
| GET | /api/v2/sites/{site_id}/pages | 2 | 1 | 200×1, 404×2 | 200×1, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/sites/{site_id}/inventory | 2 | 5 | 200×27, 404×2 | 200×14, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/sites/{site_id}/inventory.csv | 2 | 3 | 200×1, 404×2 | 200×1, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/runs/{run_id}/ops-ticket | 1 | 1 | 200×1, 404×2 | 200×1, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/runs/{run_id}/anchors | 1 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| POST | /api/v2/sites/{site_id}/extract/test | 1 | 1 | 422×2 | 422×2 | 422×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/extract | 2 | 2 | 200×12, 404×2 | 200×6, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/sites/{site_id}/extract.csv | 3 | 2 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/custom-js | 3 | 2 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/custom-js.csv | 3 | 2 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/runs/{run_id}/crawl-file | 2 | 1 | 200×1, 404×2 | 200×1, 404×2 | 404×2 | exercised (success seen) |
| POST | /api/v2/crawl-files | 1 | 1 |  |  |  | not exercised |
| POST | /api/v2/sites/{site_id}/logs | 3 | 2 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/logs | 3 | 2 | 200×14, 404×2 | 200×7, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/sites/{site_id}/logs/{aid} | 1 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/logs/{aid}/urls | 0 | 0 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/logs/{aid}/urls.csv | 0 | 0 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| DELETE | /api/v2/sites/{site_id}/logs/{aid} | 1 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/connections | 1 | 1 | 200×21 | 200×11 | 200×2 | exercised (success seen) |
| POST | /api/v2/sites/{site_id}/backlinks | 3 | 2 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/feed | 3 | 3 | 200×19, 404×2 | 200×9, 404×2 | 404×2 | exercised (success seen) |
| POST | /api/v2/sites/{site_id}/feed | 3 | 3 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| DELETE | /api/v2/sites/{site_id}/feed | 3 | 3 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/feed/{token}/{name}.csv | 0 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/segments | 3 | 2 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/structure | 3 | 2 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/crawl-graph | 3 | 2 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/sitemap.xml | 2 | 2 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/inspect | 2 | 2 | 422×2 | 422×2 | 422×2 | exercised (refusals only) |
| GET | /api/v2/runs/{run_id}/html | 0 | 1 | 422×2 | 422×2 | 422×2 | exercised (refusals only) |
| GET | /api/v2/runs/{run_id}/reports | 2 | 3 | 200×110, 404×2 | 200×73, 404×2 | 200×4, 404×2 | exercised (success seen) |
| POST | /api/v2/runs/{run_id}/reports | 2 | 3 | 202×7, 400×1, 404×2 | 202×7, 400×1, 404×2 | 202×1, 404×2 | exercised (success seen) |
| GET | /api/v2/sites/{site_id}/reports | 2 | 3 | 200×37, 404×2 | 200×22, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/reports/{report_id}/download | 0 | 0 | 200×8, 404×3 | 200×7, 404×3 | 200×3, 404×2 | exercised (success seen) |
| GET | /api/v2/runs/{run_id}/report.zip | 1 | 2 | 404×3 | 404×3 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/sitemap-files | 2 | 2 | 200×46, 404×6 | 200×27, 404×4 | 404×2 | exercised (success seen) |
| GET | /api/v2/runs/{run_id}/queue | 0 | 0 | 200×30, 404×2 | 200×15, 404×2 | 404×2 | exercised (success seen) |
| POST | /api/v2/runs/{run_id}/queue/retry-failed | 1 | 0 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/runs/{run_id}/non-domain.xlsx | 2 | 2 | 200×1, 404×2 | 200×1, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/runs/{run_id}/package.zip | 0 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/export.{fmt} | 22 | 19 | 200×8, 404×6 | 200×8, 404×6 | 404×4 | exercised (success seen) |
| GET | /api/v2/sites/{site_id}/compare | 3 | 2 | 200×12, 422×2 | 200×6, 422×2 | 422×2 | exercised (success seen) |
| GET | /api/v2/sites/{site_id}/compare/pages | 0 | 1 | 200×12, 422×2 | 200×6, 422×2 | 422×2 | exercised (success seen) |
| GET | /api/v2/sites/{site_id}/compare/pages.csv | 0 | 1 | 422×2 | 422×2 | 422×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/growth/opportunities | 0 | 1 | 200×31, 404×3 | 200×15, 404×3 | 404×2 | exercised (success seen) |
| POST | /api/v2/sites/{site_id}/growth/opportunities/review | 1 | 1 | 422×2 | 422×2 | 422×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/growth/opportunities/review | 1 | 1 | 422×2 | 422×2 | 422×2 | exercised (refusals only) |
| POST | /api/v2/fixes/{fix_id}/recheck | 1 | 1 | 201×5, 404×2 | 201×4, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/fixes/{fix_id}/impact | 1 | 0 | 200×2, 404×2 | 200×2, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/sites/{site_id}/growth/search | 1 | 0 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| POST | /api/v2/sites/{site_id}/growth/sync | 2 | 0 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/growth/urls | 0 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/growth/urls.csv | 0 | 0 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/growth/url | 0 | 1 | 422×2 | 422×2 | 422×2 | exercised (refusals only) |
| POST | /api/v2/sites/{site_id}/growth/inspect | 1 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/growth/overview | 1 | 0 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/growth/queries | 0 | 0 | 200×12, 404×2 | 200×6, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/sites/{site_id}/growth/queries.csv | 0 | 0 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/growth/query | 0 | 0 | 422×2 | 422×2 | 422×2 | exercised (refusals only) |
| GET | /api/v2/server-settings | 1 | 1 | 200×28 | 200×14 | 200×2 | exercised (success seen) |
| PUT | /api/v2/server-settings | 1 | 1 | 200×4, 400×4 | 200×2, 400×2 |  | exercised (success seen) |
| GET | /api/v2/sites/{site_id}/report.{fmt} | 22 | 19 |  |  |  | not exercised |
| GET | /api/v2/runs/{run_id}/seo/summary | 1 | 2 | 200×26, 404×6 | 200×13, 404×4 | 404×2 | exercised (success seen) |
| GET | /api/v2/runs/{run_id}/seo/report.{fmt} | 2 | 5 | 404×3, 422×2 | 404×3, 422×2 | 404×2, 422×2 | exercised (refusals only) |
| GET | /api/v2/runs/{run_id}/seo/page-report.{fmt} | 2 | 5 |  |  |  | not exercised |
| GET | /api/v2/sites/{site_id}/seo/history | 1 | 0 | 200×30, 404×2 | 200×15, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/sites/{site_id}/seo/compare | 1 | 0 | 200×26, 422×2 | 200×13, 422×2 | 422×2 | exercised (success seen) |
| GET | /api/v2/runs/{run_id}/facts/{dataset} | 0 | 0 | 200×40, 404×2 | 200×20, 404×2 | 404×2 | exercised (success seen) |
| GET | /api/v2/runs/{run_id}/export/{dataset}.csv | 0 | 0 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/runs/{run_id}/explore/schema | 1 | 1 | 200×20, 404×2 | 200×9, 404×2 | 404×2 | exercised (success seen) |
| POST | /api/v2/runs/{run_id}/explore | 1 | 1 | 422×2 | 422×2 | 422×2 | exercised (refusals only) |
| POST | /api/v2/runs/{run_id}/explore.csv | 1 | 1 | 422×2 | 422×2 | 422×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/journeys | 3 | 2 | 200×28, 404×2 | 200×10, 404×2 | 404×2 | exercised (success seen) |
| POST | /api/v2/sites/{site_id}/journeys | 3 | 2 | 422×2 | 422×2 | 422×2 | exercised (refusals only) |
| GET | /api/v2/journey-runs/{jr_id} | 1 | 1 | 404×12 | 404×4 | 404×2 | exercised (refusals only) |
| GET | /api/v2/sites/{site_id}/access | 4 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| POST | /api/v2/sites/{site_id}/access/test | 0 | 0 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/objects/{name} | 3 | 1 | 404×2 | 404×2 | 404×2 | exercised (refusals only) |
| GET | /api/v2/integrations | 0 | 0 | 200×2 | 200×2 | 200×2 | exercised (success seen) |
| POST | /api/v2/integrations/{iid}/run | 0 | 0 | 422×2 | 422×2 | 422×2 | exercised (refusals only) |
| GET | /metrics | 0 | 0 |  |  |  | not exercised |
| (mount) | /assets | 0 | 0 |  |  |  | not exercised |
| GET | /{path:path} | 0 | 0 |  |  |  | not exercised |


---

Tested trees: main **9ba9f33** (pass 2), **b8048fb** (pass 3: #156 before D-11 and D-12), **9b4d0a4** (pass 4: #156 as it stands). Every figure here comes from `evidence/` (see README.md).
