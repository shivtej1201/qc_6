# WP-9: Unified API architecture and consolidation (design and audit)

Status: **DESIGN SUBMITTED FOR APPROVAL. Nothing here is implemented.** 20 Dec 2026.
Baseline: CrawlPulse `main` = `e0d122a` (FastAPI, `qc6/api/app.py`, one module, no `APIRouter`). QC5 reference
`4b28bad` (`qcv5/api/server.py`). WP-14 = PR #83 (open, not merged). WP-3 design: `WP-3_PROJECT_SITE_UNIFICATION_DESIGN.md`.
Evidence: **[V]** verified in code (file:line or command), **[NV]** assumption. Appendices A and B list every route.

Boundary: no application code, no schema change, no migration, no endpoint removed, no consumer broken, no crawler or
scoring change, no new infrastructure (no Redis / Celery), no merge, no deploy.

> **Numbering note (decision W9-0).** In U1 §9, *WP-9* is "remediation priority P1–P4 computed at read time" (M10).
> This document covers the scope you set: one API architecture. It proposes renaming the priority package **WP-9b**
> (its content unchanged; it is one of the endpoints designed below, §3.6).

---

## 1. Current API inventory

| | QC5 `4b28bad` | QC6 / CrawlPulse `e0d122a` |
|---|---|---|
| Routes | **78** (Appendix A) | **165** (Appendix B), all under `/api/v2` except `/metrics` |
| Structure | One module `qcv5/api/server.py`, sync + aiosqlite | One module `qc6/api/app.py`; services `qc6/services.py`, queries `qc6/repo/*` |
| Auth | **None**: no dependency, header or key on any route [V `grep Depends\|Authorization qcv5/api/server.py` = 0] | `current_member` on every data route: `auth=local` (cookie + 2FA), proxy header, or dev [V `app.py:199`]; roles owner / editor / viewer (`can_edit`, owner-only deletes) [V `app.py:240`, `:2005`] |
| CSRF | n/a | Unsafe methods need `X-QC-Requested-With: qc6` under cookie auth [V `app.py:71-78`] |
| Errors | FastAPI defaults (`{"detail": …}`) | `application/problem+json` `{title, detail}` via `problem()` [V `app.py:119`, `:159`] |
| Pagination | ad hoc per route | `limit`/`offset` with caps (`le=500`) on fixes, pages, inventory, extract, logs, queue [V `app.py:653,2124,2150,2242,2451,2873`]; some lists fixed-size (runs: `LIMIT 50`, no offset [V `repo/runs.py:8-9`]) |
| Long work | in-process tasks + `STOP` files | Postgres `jobs` queue + workers (heartbeat, `recover_stale`), progress via `LISTEN/NOTIFY qc6` → SSE `/api/v2/stream` [V `app.py:2035-2075`]; report packages queued (`report_package.enqueue/recover/process_one`) |
| Consumers | QC5 dashboard | `web/src/api.ts` (146 of 165 routes matched by path), `qc6/cli.py`, `qc6/mcp_server.py`, feeds (`/feed/{token}`), Prometheus `/metrics`, tests |

**Routes with no UI consumer found** (path search in `web/src`): `/reports/{id}/download` (consumer is PR #72),
`/runs/{id}/package.zip`, `/sites/{id}/export.{fmt}`, `/sites/{id}/report.{fmt}`, `/runs/{id}/seo/page-report.{fmt}`,
`/lists/{id}/urls.{fmt}`, `/feed/{token}/{name}.csv` (external: Looker / Sheets), `/metrics` (Prometheus). **None
is proposed for removal:** each has a test or an external consumer.

---

## 2. QC5 / QC6 mapping

| Area | QC5 API [V] | QC6 API [V] | Unified (proposal) |
|---|---|---|---|
| Projects & sites | none (project = `--primary-domain`) | `GET/POST /sites`, `GET/PATCH/DELETE /sites/{id}`, `/sites/{id}/login-test`, `/access` | QC6 routes; WP-3 additions (summary fields, 409 + `existing_site_id`, `/sites/duplicates`) |
| Crawl management | `POST /on-page/audits`, `/audits/upload`, `/audits/{id}/stop\|pause\|resume\|cancel`, `/progress`, `/health`, presets, estimate | `POST /lists`, `/lists/upload`, `/lists/{id}/start\|cancel\|add`, `POST /sites/{id}/runs`, `/runs/{id}/pause\|resume\|stop\|retry`, `/runs/{id}/queue[/retry-failed]`, `/stream`, `/worker`, `/sites/{id}/presets`, schedules | QC6 routes (one check model: list → run). QC5 routes not ported |
| Sitemap discovery & profiles | `/on-page/sitemaps/discover`, `/{import_id}`, `/preview`, `/on-page/sitemap-profiles` CRUD + `/run` | none (sitemap read inside `/lists`) | **Gap → WP-2**: `POST /sites/{id}/sitemaps/discover`, `GET/PUT /sites/{id}/sitemap-profiles` (stored in `sites.settings`, D4), `POST /sites/{id}/sitemap-profiles/{name}/run` |
| Page explorer | `/audits/{id}/urls`, `/pages`, `/url-detail`, `/seo` | `/sites/{id}/pages`, `/page`, `/inventory[.csv]`, `/templates`, `/structure`, `/crawl-graph`, `/inspect`, `/runs/{id}/html`, `/runs/{id}/explore*` | QC6 routes |
| SEO audit | `/audits/{id}/seo`, `/score`, `/insights` | `/sites/{id}/seo/*`, `/runs/{id}/seo/summary`, `/runs/{id}/seo/report.{fmt}`, `/page-report.{fmt}`, `/sites/{id}/insights`, `/today`, `/compare` | QC6 routes |
| Link audit | `/audits/{id}/links` | `/runs/{id}/facts/links`, `/export/links.csv`, `/anchors`, `/sites/{id}/compare` | QC6 routes |
| Image audit | `/audits/{id}/images` | `/runs/{id}/facts/images`, `/export/images.csv` | QC6 routes |
| Issues & fixes | `/audits/{id}/issues[/overview\|/{key}]`, `PATCH …/issues/{key}/status`; classic `/jobs/{id}/remediations*` | `/sites/{id}/fixes`, `GET/PATCH /fixes/{id}`, `/fixes/{id}/impact\|recheck\|ticket\|ai`, tickets | QC6 routes + **priority** (WP-9b, §3.6). QC5 statuses arrive through WP-14 |
| Reports & exports | `/audits/{id}/package`, `/files/{name}`, `/manifest`; classic `/jobs/{id}/download` | `/runs/{id}/reports` (GET/POST), `/reports/{id}/download`, `/runs/{id}/package.zip`, `/report.zip`, `/non-domain.xlsx`, `/sites/{id}/report.{fmt}`, `/export.{fmt}`, `/runs/{id}/export/{dataset}.csv` | **Catalogue**: `GET /sites/{id}/reports` (PR #72 / WP-10) over the same stored files; direct links kept |
| Integrations | `GET /integrations`, `POST /integrations/{id}/run`, google-updates, schema-templates | `GET /integrations`, `POST /integrations/{iid}/run` (same engine module; no UI caller) | QC6 routes + role check for outbound/submit integrations (WP-6) |
| Settings | env file only | `/server-settings`, `/mail`, `/ai/*`, `/members`, `/me`, `/auth/*`, `/workspace/clear-data`, site `PATCH` | QC6 routes |
| Ops | `/health`, `/debug`, `/db-metrics`, `/admin/cleanup-artifacts`, `/diagnostics/403` | `/metrics`, `/worker`; retention in worker | QC6; 403 diagnostics = U1's access-diagnostics package (WP-3b) |

**Conclusion:** QC6's `/api/v2` already covers every QC5 business capability except **sitemap discovery/profiles**
(WP-2) and **remediation priority** (WP-9b). There is **no duplicate QC5 API to retire inside CrawlPulse**. QC5's
78 routes stay in the QC5 repository (D7). The consolidation work is therefore *within* `/api/v2`: consistency, a few
missing pieces, and documented contracts, not a new API.

---

## 3. Unified API contract

### 3.1 Naming
- Resource paths under `/api/v2`: `sites/{site_id}` → site-scoped data; `runs/{run_id}` → one check's data; `fixes/{fix_id}`; `reports/{report_id}`; `lists/{list_id}`.
- Actions as `POST …/{verb}` (existing style: `/pause`, `/resume`, `/stop`, `/retry`, `/recheck`, `/start`).
- Downloads as `…/{name}.{fmt}` with `fmt ∈ csv|xlsx|pdf|zip|json`.
- New routes follow this; existing paths are not renamed (§5).

### 3.2 Requests and responses
- Pydantic models for every body (already true for writes); response models added progressively (typed OpenAPI) without changing JSON shapes.
- Lists return `{<plural>: [...], total?, offset?, limit?, has_more?}`, the shape already used by explore/queue.
- Timestamps ISO-8601 UTC; ids integers; secrets never returned (masked by `public_site` pattern).

### 3.3 Pagination and filtering
- `limit` (default 50/100, max 500) + `offset`; `q` for text search; named filters as query params. Add `total`/`has_more` where missing.
- **Fix:** `GET /sites/{id}/runs` gains `limit`/`offset` (today fixed at 50 [V]), needed by WP-3's History tab.
- Very large data (links, images, pages > 10K) stays on DuckDB/Parquet facts and Data Explorer, streamed as CSV.

### 3.4 Errors and status codes
- All errors `application/problem+json` `{title, detail}` (+ machine fields where useful: `existing_site_id`, `run_id`, `status`). Keep the current human titles.
- 400 validation (our messages) / 422 schema (FastAPI) · 401 sign in · 403 role or CSRF · 404 not found **or not in your workspace** (no existence leak) · 409 conflict (busy site, duplicate site, list already started) · 413 upload too large · 500 with no internals.

### 3.5 Async jobs, reports, history, integrations
- **Checks:** create → `201 {run}`; progress via SSE `/stream?run=` or `GET /runs/{id}`; `pause|resume|stop|retry` are idempotent; 409 names the blocking run (existing `_start_problem`).
- **Reports:** `POST /runs/{id}/reports` → `202 {report_id, status: queued}`; `GET /runs/{id}/reports`; `GET /reports/{id}/download` when `ready`; catalogue `GET /sites/{id}/reports` (WP-10).
- **History / comparison:** `GET /sites/{id}/runs` (paged) and `GET /sites/{id}/compare?a=&b=` (exists).
- **Integrations:** `GET /integrations` catalogue; `POST /integrations/{iid}/run` with role check (viewer: read-only types only), keys never echoed.

### 3.6 New endpoints proposed (all additive)

| Endpoint | Package | Purpose |
|---|---|---|
| `GET /sites` summary fields, `q`, `sort`; `GET /sites/duplicates` | WP-3 | Sites screen |
| `GET /sites/{id}/runs?limit&offset` | WP-3 | History beyond 50 |
| `POST /sites/{id}/sitemaps/discover`, `GET/PUT /sites/{id}/sitemap-profiles`, `POST …/{name}/run` | WP-2 | QC5 sitemap picker + profiles |
| `GET /sites/{id}/fixes?sort=priority` + `priority`, `effort` fields on fixes | WP-9b | P1–P4 at read time (D6), never in the score |
| `GET /sites/{id}/reports` | WP-10 (PR #72) | Report catalogue |

### 3.7 Versioning and compatibility
- Stay on `/api/v2`; all changes additive. A breaking change would need `/api/v3` (none proposed).
- Deprecation: mark in OpenAPI (`deprecated: true`) + `Deprecation`/`Link` headers; keep at least one release; remove only with owner approval and zero consumers (UI, CLI, MCP, feeds, tests).

---

## 4. Frontend consumer mapping
- `web/src/api.ts` is the single client (fetch wrapper `req`, sends the CSRF header). 146 of 165 routes matched by path; downloads are built in `ui.tsx` / views (`crawl-file`, `report.zip`, `non-domain`, `seo/report`, `explore.csv`, `attachment.xlsx`, `rejected.csv`, `brief.md`, `/html`, `/stream` [V grep]).
- New endpoints get typed methods in `api.ts`; views use the existing `useLoad` hook (`web/src/query.ts`); no new state library.
- CLI (`qc6/cli.py`) and MCP (`qc6/mcp_server.py`) call the same routes; contract tests cover their calls too.

---

## 5. Compatibility and deprecation

| Category | Routes | Action |
|---|---|---|
| Reuse as is | ~150 QC6 routes | none |
| Adapt (additive) | `GET /sites`, `POST /sites` (409 body), `GET /sites/{id}/runs` (paging), `GET /sites/{id}/fixes` (priority) | add fields / params; old callers unaffected |
| Add | §3.6 | new |
| Candidates to deprecate later | direct report links (`/runs/{id}/package.zip`, `/report.zip`, `/sites/{id}/report.{fmt}`) once the catalogue covers them | **not now**; decision W9-4 |
| Retire | none | — |

---

## 6. Performance and reliability [V where cited]

| Topic | Finding | Proposal |
|---|---|---|
| Query efficiency / N+1 | Site list is one query today; WP-3 summary fields would be N+1 if done per site | one LATERAL query (latest run, open fixes, next schedule) |
| Large responses | Links/images/pages served from Parquet with limit/offset; CSV via DuckDB `COPY` | keep; never build large JSON in memory |
| Unbounded lists | `runs` fixed 50, no offset | paging (§3.3) |
| Expensive work | crawls, packages, SEO workbooks already queued or cached (`seo_report` cache) | keep; new heavy endpoints must enqueue, return 202 |
| Cancellation / retry | `pause/resume/stop/retry` on runs, `cancel` on lists, `retry-failed` on queue | document idempotency; tests per state |
| Worker crash | heartbeat + `recover_stale` before a new start; `report_package.recover` | keep; add a contract test that a stale run is recovered before 409 |
| Concurrency | one running check per site (409), per-site advisory lock for fixes | keep |
| Connections | asyncpg pool; SSE holds one connection per open stream [V `app.py:2054`] | cap concurrent streams per member (decision W9-3) |
| Memory | exports stream; package ZIP verified then unzipped copy removed | keep |

---

## 7. Security
- Keep: workspace scoping in every repo query, role checks, owner-only destructive actions with typed confirmation, CSRF header, secrets masked, SSRF guard on every outbound fetch (`safe_transport`), formula-injection guard on CSV/XLSX.
- QC5 API had **no authentication**; nothing from it is exposed in CrawlPulse (D7).
- New: integrations run gets a role check (WP-6); `/sites/duplicates` owner-only; 404 (not 403) across workspaces.

## 8. Test and acceptance strategy
- **Contract tests:** an OpenAPI snapshot test (paths, methods, required fields) so any removal or rename fails CI; one test per new endpoint (happy path, 401, 403, 404 other workspace, 409 where relevant).
- **Consumer tests:** a test that every `api.ts` path exists in the OpenAPI document (catches UI ↔ API drift).
- **Regression:** full suite with PostgreSQL; E2E unchanged; no skipped tests without a reason.
- **Acceptance:** no route removed; all new routes documented; errors uniform; paging on every list that can exceed its cap; digests (score/fixes/findings) unchanged at 10K.

## 9. Implementation sequence (after approval)
1. Contract baseline: OpenAPI snapshot + `api.ts` path test (no behaviour change).
2. WP-3 API additions (site identity, list summary, runs paging, duplicates).
3. WP-9b priority fields + sort (read-time, deterministic).
4. WP-2 sitemap discovery / profiles endpoints.
5. WP-10 report catalogue (PR #72 integration).
6. WP-6 integrations role check.
7. Optional: split `app.py` into `APIRouter` modules by area, **paths unchanged** (decision W9-2).

## 10. Unresolved owner decisions

| # | Decision | Recommendation |
|---|---|---|
| W9-0 | Use "WP-9" for this API scope; rename U1's priority package WP-9b | Yes |
| W9-1 | Stay on `/api/v2`, additive changes only, no `/api/v3` | Yes |
| W9-2 | Split `app.py` (≈3,900 lines) into routers by area with identical paths, as a separate refactor PR | Yes, after steps 1–2 |
| W9-3 | Cap concurrent SSE streams per member | Yes (e.g. 4) |
| W9-4 | Deprecate direct report links after the catalogue ships | Later, separate decision |
| W9-5 | OpenAPI snapshot test becomes a required CI check | Yes |
