# QC5 + QC6 Unification Audit (U0, read-only)

Status: **U0 APPROVED** (20 Dec 2026), with decisions D1–D12 approved as recommended (§14). The audit itself changed
no code, schema, dependency or branch in either repository.

How to read the evidence tags:

* **[V]**: verified in this audit (command run or code read, today).
* **[P]**: reported earlier (by an earlier phase or a repo document) and not re-run here.
* **[NV]**: not verified. Treat it as an assumption.

---

## 0. Headline findings

1. **QC6 is not a separate product next to QC5. It grew out of QC5.** [V] The unmerged QC5 branch
   `claude/crawlpulse-backend-hardening` (`b0b539d`) restructures QC5 into a `qcv5/` package (`879fc94`), then its
   next 14 commits are titled "V6 …" (`530fb4c` blueprint → `b0b539d`). The `qc_6` repository continues that work. QC6
   ships a trimmed copy of the QC5 engine under `engine/qcv5/` (README: "only the modules V6 uses") and already has a QC5
   importer (`qc6/import_v5.py`) plus a V5→V6 rule map (`qc6/domain/v5_map.py`, 127 V5 codes, test `test_v5_map.py`).
2. **QC5 `main` (`8040e3f`) does not run.** [V] Six core modules fail `py_compile`: `html_parser.py:235`,
   `on_page_audit_engine.py:2688`, `on_page_csv_packager.py:437`, `on_page_issue_rules.py:93`, `onpage_service.py:57`
   and `sitemap_extractor.py:583`. They hold leftover merge conflicts. The fix (`e4a3212`, "Repair the main merge: six
   modules did not import") exists only on the unmerged branch. **The last clean, QC5-only commit is `4b28bad`** on
   that branch, just before the first V6 commit. This audit uses `4b28bad` as the QC5 reference. It compiles cleanly
   (all `.py` files): 165 tests pass, 20 fail (Appendix A). Even that commit can't run its integrations from a clean
   checkout, because their data files were never committed.
3. **So "unification" mostly means finishing the move into QC6.** Consolidating two independent codebases is not
   needed. The crawler, parser, SEO rules, sitemap extractor, issue rules and trust gate already exist once, in QC6's
   engine. QC5 still has a small set of capabilities that QC6 lacks (§4). They should be re-implemented in QC6's modules
   and UI. Running QC5's services next to QC6 would create a second engine.
4. **Recommended final architecture:** QC6's backend, database and the R1 front end become **CrawlPulse**. QC5's
   remaining features are ported in. The QC5 repository becomes read-only once migration acceptance (U8) passes. It is
   not deleted.
5. **Prerequisite (from the PR review in this session):** the SEO stack PRs #79–#81 have a red CI. The cause is a
   test-only defect: `test_cross_host_mobile_pair_keeps_the_existing_cross_domain_finding` uses `localhost`, which
   resolves to `::1` on the CI runners, and SSRF protection correctly blocks it. The QC6 baseline should be green and
   merged (SEO-1c.1 → 1e, then R1) before U3 starts, so that unification doesn't build on a moving base.

---

## 1. Repositories, branches, SHAs, working trees [V]

| | QC5 `shivtej1201/qc_v5` | QC6 `shivtej1201/qc_6` |
|---|---|---|
| Local path | `/home/user/qc_v5` (full clone, not shallow) | `/home/user/qc_6` + worktrees in the scratchpad |
| Default branch / SHA | `main` @ `8040e3f` (20 Nov 2026), **does not compile** | `main` @ `fa68b8f` |
| Other branches | `claude/crawlpulse-backend-hardening` @ `b0b539d` (18 commits ahead of main, unmerged; the last 14 are V6 genesis); `claude/onpage-perf-url-image-audit` @ `753f100` (merged) | SEO stack `4daffa9` (#78) → `d8cc656` (#79) → `c94c0c8` (#80) → `a251f8c` (#81); R1 `feature/qc6-product-revamp` @ `e2db5af` |
| QC5 reference for this audit | `4b28bad` (last QC5-only commit; package layout `qcv5/`, v5.1.0) | `main` `fa68b8f`, plus the open SEO/R1 branches where noted |
| Working tree | clean (0 changes) | clean on every worktree |
| History | 23 commits on main | 223 commits |
| Runtime | Python, FastAPI, aiosqlite, pandas/openpyxl, httpx, Playwright; unpinned `requirements.txt` | Python, FastAPI, asyncpg, DuckDB/PyArrow, httpx, Playwright, openpyxl/XlsxWriter; **pinned** `requirements.txt`; React 18 + Vite + TS front end; CI on Ubuntu + macOS + wheels |
| Database | SQLite (WAL) `audit_cache.db`, one file for everything | PostgreSQL 16 (32 migrations, ~50 tables) + a per-run SQLite `coverage.db` + Parquet link/image facts |
| Start | `start.sh` / `start.bat` → `run.py` (port 8002) | `start.sh` / `start.bat` / `start.command`, Dockerfile, docker-compose, `deploy/` |

Note: QC6 has a spreadsheet committed at the repo root (`URLs-Audit-Report_2026_Nov_16-07_57_AM.xlsx`, "Add files via
upload", 24 Nov). It may hold a client's crawl data. **Decision D9** asks whether it should stay in the repository.

---

## 2. Feature inventory

### 2.1 QC5 (`4b28bad`)

| Area | Modules | Notes |
|---|---|---|
| On-page audit engine | `crawler/on_page_audit_engine.py` (bounded queues, shared primary-domain budget, per-host budgets, adaptive WAF cooldown, three-level dedup, checkpoint/resume, single batched writer) | Same lineage as QC6's engine |
| Parser / SEO facts | `html_parser.py`, `audit/seo_audit.py` | Same lineage |
| Issue rules | `audit/on_page_issue_rules.py` (~100 types), `seo_audit` rules, cross-page rules in the packager | Mapped into QC6 by `v5_map.py` |
| Issues + lifecycle + score | `audit/issue_store.py`: `on_page_issues`, `on_page_issue_status` (OPEN/IN_PROGRESS/VERIFIED/RESOLVED/DISMISSED per project), `on_page_scores` (`qcv5-health-1.0`) | Byte-identical file in QC6 `engine/qcv5/audit/` (diff 0 lines) |
| Sitemap discovery + configuration | `crawler/sitemap_extractor.py`; `crawler/sitemap_config.py` (discover from sitemap / robots / domain, tree with per-file health, choose sitemaps, include/exclude patterns, page cap, preview, **saved sitemap profiles**, re-run a profile) | `sitemap_config.py` is **not** in QC6 |
| Audit service | `services/onpage_service.py`: presets, **pre-launch duration estimate**, smart insights, URL detail, explorers, issue browsing | Not in QC6 (QC6 has its own services) |
| Reports | `reports/on_page_csv_packager.py` (18-file ZIP, SHA-256 manifest, 35-check trust gate); `on_page_report_packager.py`; `report_generator.py` (classic Excel with print setup) | Packager in QC6 (V5 layout inside the QC6 report package) |
| Remediation | `audit/remediation_engine.py`: items grouped per destination / page / site-wide; **priority score 0–100 and P1–P4** (severity + number of source pages + confidence + business multiplier); statuses OPEN/IN_PROGRESS/RESOLVED/DISMISSED/NEEDS_REVIEW; export | **Not in QC6.** QC6's own gap matrix lists "Priority, implementation effort: Missing" |
| AI explanations | `core/ai_provider.py`: rule-based provider plus a remediation provider, explanation cache, input sanitising, export cell sanitising | QC6 has `qc6/ai.py` (local Ollama drafts per fix) |
| Classic bulk URL status | `services/job_manager.py`, `daemon.py`, `crawler/checker.py`, `core/db.py`: uploads → jobs → batches, one row per submitted URL (`job_url_items`), tested to 125K URLs [P] | QC6 has URL lists / sheet intake / spot checks (`intake.py`, `url_lists.py`). Whether it fully replaces the 125K status-only mode is **[NV]** |
| Playwright link / image audits | `crawler/link_validator.py`, `extractor.py`, `browser.py` (classic console) | Superseded by the engine path in both products |
| Page & API response audit | `crawler/api_observer.py`: opens pages in Chromium, records XHR/fetch responses and failures, takes screenshots | **Not in QC6** under that name. QC6 journeys/visits record browser steps; equivalence is **[NV]** |
| Free SEO integrations | `integrations/`: Search Console, Bing Webmaster, IndexNow, PageSpeed/CrUX, Wayback, Google update timeline, AI-crawler access (robots/llms.txt), security headers, structured-data (Product/Offer) | **Copied into QC6** `engine/qcv5/integrations/`. QC6 wires PageSpeed, security headers and its own Search Console/GA4 sync. Whether each of the others is reachable from QC6's UI is **[NV]** |
| 403 diagnostics | `crawler/diagnostics_403.py` + `/api/diagnostics/403` | Copied into QC6, but **0 references from `qc6/`**: present but not exposed |
| UI | Command Center `/dashboard/` (vanilla ES modules, Three.js 3D crawl scene, GSAP; routes audits / audit / sitemaps / integrations; audit tabs URLs, Links, Images, Issues, Remediation, Reports; 300K-row virtual grid). Classic console `/` (Overview, Link audit, Image audit, Page & API response audit, Job history, System diagnostics, AI SEO remediation center) | To be retired after parity. Re-implement in R1 instead |
| Security | SSRF on every hop (DNS-aware), robots, WAF never reported as origin status, one crawl per domain, file-name/id validation, CSV/Excel formula guard, reverse-proxy auth middleware | QC6 has all of these and more (§2.2) |
| Bench | `bench/sim_edge.py` (simulated Akamai edge with WAF), `live_edge_matrix.py`, `run_10k.py`, 300K/500K runs [P] | QC6 has `bench_site.py`, `bench_spider.py`, `bench_admission.py`, `bench_mapping.py`, `bench_remap.py`. No WAF-edge simulator found in `scripts/` [V] |

### 2.2 QC6 (`main` `fa68b8f`, plus the open SEO/R1 branches)

[V] counts on main: 82 Python modules in `qc6/`, 32 SQL migrations, 161 route decorators (all under `/api/v2` except
`/metrics` and the SPA fallback), 79 test files, 33 React views.

| Area | What QC6 adds or owns |
|---|---|
| Tenancy and auth | Workspaces, members, roles; local accounts (argon2), sign-up by e-mail, trusted proxy, OIDC bearer; audit log |
| Sites | `sites (workspace_id, primary_host)` UNIQUE; per-site settings (speed, scope, depth, spider, schedule, device mix) |
| Crawl | The QC5 engine plus spider mode, depth, atomic admission, recovery, worker heartbeat, shared token-bucket host budget in Postgres, robots crawl-delay, staging access / form login |
| Analysis | Indexability + crawlability model, templates (layout fingerprints), near-duplicate / semantic similarity, internal PageRank and depth, canonical target validation, custom extraction (CSS/XPath/regex), custom search, schema checks, page weight, carbon, inspector (11 tabs), link graph / 3D topology |
| SEO-1 (open PRs) | Page SEO extraction + explorer (1b), cross-page relations: canonical groups/cycles, hreflang sets, mobile pairs (1c), SEO report (1d), acceptance (1e). The six new rules are **outside the score** |
| Issues | `fixes` (identity `site_id + fix_key`), `findings`, `fix_events`, `fix_remaps`, `fix_counts`; verification only by a complete run; regressions; superseded fixes |
| Score | `qcv6-health-2.0` (weights 35/25/20/10/10), snapshot per run (`score_snapshots`, with dimensions and an explanation) |
| Real browser | Journeys, visits, web-vitals, a11y, visual change, recorder |
| Data sources | Search Console + GA4 sync, striking distance, cannibalisation, opportunities, URL inspection, log-file analysis, backlinks |
| Ops | Schedules, alerts (Slack/Teams/mail), tickets (GitHub/Jira/internal), Prometheus `/metrics`, retention, MCP server, Looker Studio connector |
| Reports | Executive report HTML/PDF, report package ZIP (CSV per topic + V5 package + trust gate), full workbook, one-sheet XLSX/CSV, management workbook (XlsxWriter), SEO report (1d) |
| UI | React 18 SPA; R1 design system (tokens, primitives, nav groups, light/dark/system theme); Playwright E2E with axe |
| Tests | Full suite 1,768 passed on the SEO-1e tree `79ada25` [P]; 1,672 on R1 [P]; R1 E2E 25 passed on `e2db5af` **[V today]**; R1 vitest 18 + tsc + build **[V today]** |

---

## 3. Capability comparison (QC5 vs QC6 vs Unified)

Legend: ● full · ◐ partial · ○ none.

| # | Capability | QC5 | QC6 | Unified source of truth | Action |
|---|---|---|---|---|---|
| 1 | Sitemap discovery (sitemap / robots / domain, index, gz) | ● | ● | QC6 engine (newer: streaming parse) | keep |
| 2 | Choose sitemaps, include/exclude, page cap, preview | ● | ◐ (site scope patterns; no per-sitemap picker or preview) | QC6 + port | **port** UX + API |
| 3 | Saved sitemap profiles, re-run a profile | ● | ○ (schedules re-run the site config) | QC6 site settings + schedules | **decide** (D4) |
| 4 | Spider mode / depth | ○ | ● | QC6 | keep |
| 5 | URL list / sheet upload | ● | ● | QC6 intake | keep |
| 6 | Bulk status-only check, 125K rows | ● | ◐ [NV] | QC6 URL lists | **verify**, port if short |
| 7 | Link, image, iframe, resource validation with dedup | ● | ● | QC6 engine | keep |
| 8 | Image audit explorer | ● | ● (Links view, dataset=images) | QC6 | keep |
| 9 | Page & API response audit (XHR capture + screenshots) | ● | ◐ [NV] | QC6 visits/journeys | **decide** (D5) |
| 10 | SEO single-page rules | ● | ● (135 rules + 6 SEO-1) | QC6 rules + `v5_map` | keep |
| 11 | Cross-page: duplicates, hreflang reciprocity, orphans | ● | ● (+ canonical groups, cycles, mobile pairs) | QC6 | keep |
| 12 | Sitemap health rules, per-sitemap roll-up | ● | ● | QC6 | keep |
| 13 | Indexability model | ◐ | ● | QC6 | keep |
| 14 | Structured data | ● | ● | QC6 | keep |
| 15 | Performance: PSI/CrUX, real-browser vitals | ◐ (PSI integration) | ● | QC6 | keep |
| 16 | Security headers / transport | ● | ● | QC6 | keep |
| 17 | Issue persistence + lifecycle | ● (per project) | ● (fixes, findings, events, remaps) | QC6 | keep; import QC5 statuses (§8) |
| 18 | Priority / effort on issues | ● (remediation P1–P4) | ○ | QC6 fixes + port | **port** as a display/sort attribute, with no score impact (D6) |
| 19 | Health score | ● `qcv5-health-1.0` | ● `qcv6-health-2.0` | QC6 (unchanged) | keep; imported history: D3 |
| 20 | AI explanations | ● rule-based + cache | ● local Ollama drafts | QC6 | keep; evaluate porting the rule-based fallback |
| 21 | CSV ZIP + manifest + trust gate | ● | ● (V5 package inside the QC6 package) | QC6 | keep |
| 22 | Excel workbook | ● classic | ● workbook, export, management report | QC6 | keep |
| 23 | Executive / technical PDF | ○ | ◐ (executive only; technical PDF missing [P, QC6 gap matrix]) | QC6 | U6 |
| 24 | Historical comparison | ◐ (lifecycle across audits) | ● | QC6 | keep |
| 25 | Pause / resume / cancel / crash recovery | ● | ● | QC6 | keep |
| 26 | Pre-launch duration estimate from the rate model | ● | ● (`presets.estimate` / `speeds`, per preset and per site limit [V]) | QC6 | keep |
| 27 | Smart insights during a run (projection vs target, WAF, budget share) | ● | ◐ (Live view) | QC6 | **verify**, port gaps |
| 28 | 403 diagnostics | ● | ◐ (code present, not exposed) | QC6 | **port** exposure |
| 29 | Integrations: Bing, IndexNow, Wayback, Google updates, AI-crawler access | ● | ◐ (code + `/api/v2/integrations` API present; no screen calls it [V in U1]) | QC6 | **port** UI (U1 WP-6) |
| 30 | Auth | ◐ (reverse-proxy header) | ● | QC6 | keep |
| 31 | Multi-site / workspaces | ○ (project = primary domain) | ● | QC6 | keep |
| 32 | System diagnostics / storage health | ● (classic page, `/api/db-metrics`) | ● (`/metrics`, retention, disk) | QC6 | keep; add a UI panel if needed |
| 33 | 3D live crawl view | ● | ● (3D link topology) | QC6 | keep (UX choice) |
| 34 | WAF-edge simulator for benchmarks | ● `bench/sim_edge.py` | ○ [V] | port to `scripts/` | **port** (test tooling only) |

---

## 4. Duplicate functionality

| Function | QC5 implementation | QC6 implementation | Verdict |
|---|---|---|---|
| Crawl engine | `on_page_audit_engine.py` 3,531 lines (main) | `engine/qcv5/crawler/on_page_audit_engine.py` 4,508 lines; 1,317 diff lines vs QC5 main [V] | **QC6 is authoritative.** Same code, extended (spider, admission, recovery) |
| Parser | `html_parser.py` | engine copy; QC5 main adds `title_length`, `word_count`, `structured_data_summary`… from the broken merge [V] | QC6 (the repair kept QC6's side on purpose, `e4a3212`) |
| Sitemap extractor | yes | engine copy + streaming parse [V] | QC6 |
| URL normaliser | yes (main rewrites paths) | fragment-only normalisation [V] | QC6 (main's version changes the URL validated after a redirect, per `e4a3212`) |
| Issue store / lifecycle | `on_page_issues` + `on_page_issue_status` | `fixes` / `findings` / `fix_events` | QC6. The QC5 `issue_store.py` copy in QC6 is used only by the engine path that writes the per-run SQLite |
| Score | `qcv5-health-1.0`: per-page penalty, min(1, Σ severity weight), dimension = 100 × (1 − mean) | `qcv6-health-2.0` | QC6, unchanged. **The two formulas give different numbers on the same data.** Same weights, different formula |
| Remediation vs fixes | `remediations` table, grouped items, priority | fixes grouped by rule + template / subject / page | QC6 fixes; port priority as an attribute (D6) |
| Reports | 18 CSV + ZIP | package with the V5 layout + QC6 topics | QC6 |
| AI | rule-based provider | Ollama drafts | QC6, plus an optional fallback |
| UI | 2 front ends (Command Center + classic console) | 1 React SPA | QC6 R1 |

**Duplicate rules with different names (QC5 `main` only).** [V] The broken merge left a second SEO rule block in
`on_page_issue_rules.py` (lines ~395–430) that repeats checks `seo_audit.py` already makes under other names:
`ROBOTS_NOINDEX`, `MISSING_H1`, `LOW_WORD_COUNT`, `INSECURE_MIXED_CONTENT` (plus a second `TITLE_TOO_SHORT/LONG` and
`META_DESCRIPTION_*` with other thresholds, 30/65 and 70/160). These four codes are **not** in QC6's `v5_map.py`.
Because QC5 main cannot run, no database written by main can exist. A database from the earlier revamp commit
`27e0987`, if one was ever deployed, could hold them. U2 should add them to the map as aliases of the existing rules.
No new rules are needed.

---

## 5. QC5-only capabilities to bring into CrawlPulse

In priority order. Each one becomes part of an existing QC6 module. None needs a second engine.

1. **Sitemap picker and saved profiles** (sitemap tree with per-file health, choose files, include/exclude, page cap,
   preview with "what was left out and why"). Target: Projects & Websites → Crawl configuration. Needs storage for
   profiles: either a site-settings JSON key (no migration) or a table (migration). Decision D4.
2. **Priority (P1–P4) and effort on fixes.** Target: Issues & Fixes. Deterministic, from severity, pages affected and
   template reach. Display and sort only; **not** part of the score. Decision D6.
3. **Run insights** (projection vs target, WAF events, budget share, images on a shared budget). Target: Crawl
   Management / Live. The pre-launch estimate already exists in QC6 (`presets.estimate`) [V]; only the in-run insights
   need checking against the Live view.
4. **403 / access diagnostics exposure.** Target: Crawl Management → access problems. The code is already in QC6.
5. **Integrations reachability** (Bing Webmaster, IndexNow, Wayback, Google update timeline, AI-crawler access).
   Target: Settings → Connections, plus SEO Intelligence. The code is already in QC6. Verify and wire each one.
6. **Bulk status-only mode at 125K**, if QC6's URL lists don't already cover it. Target: Crawl Management.
7. **Page & API response capture**, if still wanted (decision D5). Target: Crawl Explorer → page detail (journeys
   already open pages in Chromium).
8. **WAF-edge simulator** (`bench/sim_edge.py`), as benchmark tooling only.

Proposed for retirement after parity (decision D7): the classic console, the Playwright-only link/image audits, the classic
Excel generator, QC5's `/api/*` and `/api/on-page/*` endpoints, and QC5's SQLite as a live database (it stays as an
import source).

---

## 6. QC6-only capabilities (kept as they are)

Workspaces/auth; spider and depth; indexability; templates; fix identity, verification and history; score snapshots;
journeys/visits/web-vitals/a11y/visual change; Search Console + GA4; opportunities; near-duplicate/semantic; PageRank;
custom extraction/search; inspector; compare; schedules; alerts; tickets; recorder; log files; backlinks; MCP;
Prometheus metrics; retention; executive report; management workbook; Looker connector; SEO-1 page SEO + cross-page
relations + SEO report; the React UI with the R1 design system; CI on Linux/macOS.

---

## 7. Architecture compatibility

| Aspect | QC5 | QC6 | Compatible? |
|---|---|---|---|
| API framework | FastAPI | FastAPI | yes |
| Path space | `/api/*`, `/api/on-page/*`, `/health`, static `/` and `/dashboard/` | `/api/v2/*`, `/metrics`, SPA fallback `/{path}` | **No collisions** under `/api/v2` [V]. QC6's SPA fallback would shadow QC5's static mounts. That doesn't matter, because QC5's UI is not carried over |
| Worker model | one worker process per audit, PID file, stop-file | Postgres job queue (`jobs`, `workers`, heartbeat) running the same engine | QC6 model |
| Concurrency guard | one crawl per primary domain (409) | shared token bucket per host in Postgres | QC6 (stricter, across workers) |
| Storage | one SQLite | Postgres + per-run SQLite (the engine's tables) + Parquet | Per-run SQLite already uses QC5's table layout, which is why the importer can reuse QC6's own import path |
| Auth | reverse-proxy header | proxy / OIDC / local | QC6 |
| Deps | unpinned | pinned | QC6 pins. Porting must not add packages without approval (none needed for items 1–5) |
| OS | Linux/macOS/Windows scripts | Linux/macOS/Windows scripts + CI on Linux/macOS | QC6. Windows has no CI job: **risk** |

---

## 8. Database and data migration risks

QC6 already ships `python -m qc6.import_v5` [V read]. It opens the QC5 SQLite **read-only**. Each COMPLETED QC5 audit
becomes a QC6 check, oldest first. Issues go through QC6's normal fix import, links and images go into the explorer,
and the trust gate comes from `result.json` when `--v5-data` is given. Re-running skips audits already imported. What it
does **not** cover:

| # | Gap | Effect | Proposed handling (U2) |
|---|---|---|---|
| M1 | Only `COMPLETED` audits. PARTIAL, INTERRUPTED, STOPPED and CANCELLED are skipped | Partial history lost | Optional import flagged "incomplete". It must never verify fixes (QC6 rule: only a complete run verifies) |
| M2 | QC5 issue lifecycle (`on_page_issue_status`: IN_PROGRESS, DISMISSED, RESOLVED, notes, per project) is not read | Analysts' triage lost; dismissed issues come back as open | Map to fix status + `fix_events` notes after the import, matched by fix_key. Field mapping in U2 |
| M3 | QC5 `remediations` (status, notes, owner) are not read | Remediation work lost | Same as M2, as fix comments and status |
| M4 | `on_page_scores` are not read; QC6 recomputes with `qcv6-health-2.0` | An imported check shows a **different score** from the one QC5 showed | Decision D3: keep the V5 score as read-only evidence on the imported check, or show only the V6 score |
| M5 | Site chosen by hand (`--site`); QC5 project = primary domain | Duplicate or mismatched site (www vs bare domain) | Match on `primary_host` with a dry-run report; refuse ambiguous matches |
| M6 | Sitemap imports and profiles not imported | Saved configurations lost | Depends on D4 |
| M7 | Classic bulk jobs (`uploads`, `jobs`, `batches`, `url_results`, `job_url_items`, `page_api_responses`) not imported | Classic history lost | Decision D7 (archive read-only, or import as URL lists) |
| M8 | The 4 duplicate rule codes from QC5 main are not in `v5_map` | Would import as generic "unmapped" checks | Add aliases (§4) |
| M9 | Schema drift: QC5 adds columns by `ALTER` at start (`on_page_schema.py`), so real databases differ by version | Import can fail or miss fields on older databases | Importer pre-flight that lists the columns present; tests against fixtures from 2–3 QC5 versions |
| M10 | No real QC5 database is available in this audit | Volumes, versions and duplicates unknown | **[NV]** Needs a copy (or `import_v5 list` output) of every QC5 installation in use |
| M11 | QC5 kept no page HTML | Imported checks use URL-pattern templates and have no inspector HTML or real-browser visits | Already labelled on the check (importer docstring). Accept |

**Is a database migration needed?** None is needed for U0/U1. The likely U2 candidates, all additive: (a) a sitemap
profile store if D4 chooses a table, (b) a priority/effort column on `fixes` if D6 chooses a stored value instead of a
computed one, (c) an `imported_v5_score` field if D3 keeps the V5 score (it could also live in `runs.summary` JSON, with
no migration). Per the approval gates, U2 will come back with the schema, forward/rollback SQL, tests and a
data-compatibility check **before** anything runs.

---

## 9. API conflicts

* No path conflicts [V] (§7).
* QC5's on-page API is documented as "frozen v1.0" (`docs/api/API_CONTRACT.md`, OpenAPI file). If anything outside
  the UI calls it (scripts, Looker, client integrations), removing it breaks them. **Decision D8**: retire it, or keep a
  thin read-only `/api/v1/…` compatibility layer over QC6 data for one release.
* Semantics differ: QC5 issue keys (`hash(page|rule|subject)`) are not QC6 fix keys. QC5 statuses (OPEN, IN_PROGRESS,
  VERIFIED, RESOLVED, DISMISSED) map onto QC6's status set. The exact mapping goes into U2's field mapping.
* Versioning: the unified API keeps `/api/v2` as the single contract. New endpoints for ported features go under
  `/api/v2`.

---

## 10. Frontend consolidation plan

Base: the QC6 React SPA with the **R1 design system** (review result: tokens, primitives, nav groups and theme verified;
CI green; vitest 18, tsc, build and E2E 25 passed today on `e2db5af`). No QC5 screen is carried over as-is. Each
QC5-only feature is rebuilt with R1 primitives.

| Target module (brief §4) | Existing QC6 screens | QC5 features to rebuild there |
|---|---|---|
| 1 Command Center | Today (R1 label "Command Center") | Run insights (projection vs target, WAF events) |
| 2 Projects & Websites | Start, Settings (site) | Sitemap picker + profiles (D4) |
| 3 Crawl Management | Queue, Live, Schedules, SiteLogin | Run insights, 403 diagnostics, bulk status-only (if needed) |
| 4 Crawl Explorer | Pages, Page, Inspector, CrawlDiagram | API-response capture (D5) |
| 5 SEO Intelligence | Growth, GSC views, SEO report (1d) | Integrations: Wayback, Google updates, AI-crawler access |
| 6 Technical SEO Audit | Fixes (filtered by dimension), Insights | — |
| 7 Page SEO Explorer | PageSeo (1b) | — |
| 8 Link Intelligence | Links (links), LinkTopology3D | — |
| 9 Image Audit | Links (images dataset; filters broken / missing alt / external [V]) | "Empty alt" filter (shown in the table today, not filterable) |
| 10 Issues & Fixes | Fixes, Tickets | Priority/effort column and sort (D6) |
| 11 Performance Intelligence | Insights (performance), Journeys | — |
| 12 Reports & Exports | report links across Today/Queue/Mail | One Reports screen (QC6 gap matrix: "scattered") |
| 13 Crawl History & Comparison | Compare, check history | — |
| 14 Settings & Local Operations | Settings, Connections, Account, Mail, Data | Storage/diagnostics panel; Bing/IndexNow keys |

Rules: one shell and one nav (R1), real data only, the shared loading/empty/error states from R1, and the axe +
responsive E2E extended to every new screen.

---

## 11. Performance and scalability risks

| Risk | Note |
|---|---|
| Two benchmark methods | QC5: simulated Akamai edge (`sim_edge.py`), RPS matrix. QC6: `bench_site.py` 10K, four rounds, digests. **Keep QC6's 10K method** as the acceptance benchmark and add QC5's WAF-edge simulator only as a robustness scenario. Cap: 10,000 URLs |
| QC5's 300K/500K numbers | [P] Measured on QC5's engine alone, not on QC6. They don't carry over, and runs above 10K are out of scope unless approved |
| Workbook generation | QC6 gap matrix: one-sheet XLSX / workbook grow with rows (7.8 s / 11.6 s at 5K) [P]. U7 measures them at 10K |
| Importer at volume | Unmeasured on a large QC5 database [NV]. U2 adds a timed import of a 10K-page fixture |
| GIL convoy class of bug | Found and fixed in SEO-1d (`seo_report.build` yields). Ported Python loops over all pages need the same check |
| Windows | No Windows CI job in either repo [V ci.yml]. `dev.ps1` (U7) needs a manual or CI run on Windows |

---

## 12. Test and regression strategy

Measured today:

* QC6 R1 `e2db5af`: vitest **18 passed**, `tsc` pass, `vite build` pass with **no diff to committed `dist`**, E2E
  shell + responsive + UI **25 passed** (303 s) [V].
* QC5 `4b28bad` suite: **165 passed, 20 failed** (3 QC5 defect: integration data never committed; 11 no public DNS;
  5 async tests without a plugin; 1 unclassified). Details in **Appendix A**.
* QC5 `main` `8040e3f`: does not compile [V]. No test can load the six broken modules.

Strategy per phase:

1. **Baseline freeze:** QC6 after the SEO stack + R1 merges. Full suite, E2E, 10K four-round benchmark digests
   (findings / fixes / score) recorded as the reference. Scoring digests must stay identical through U3–U6 unless a
   change is approved.
2. **Ported features:** each one gets unit + API + E2E tests before its screen ships. Ported QC5 tests become QC6 tests
   (`test_seo_sitemap_audit.py` sitemap selection/profiles, `test_platform_pipeline.py` lifecycle cases still
   relevant, `test_security_validation.py` CSV injection cases).
3. **Migration:** fixture QC5 databases from at least two QC5 versions (`753f100`-era schema and `4b28bad`), plus a
   copy of a real one if provided. Assertions: counts per table, no duplicate site, no duplicate check on re-run,
   lifecycle statuses mapped, trust gate carried over, scores recorded per D3, and the QC5 file unchanged (checksum
   before and after).
4. **Security:** SSRF suites from both repos (`test_safe_net.py`, `test_ssrf_adversarial.py`) stay green. No SSRF
   exemption is added for tests. The CI `localhost`/`::1` defect is fixed by using `127.0.0.2`, not by relaxing the guard.
5. **Acceptance (U8):** the QC5 vs QC6 vs Unified feature matrix from §3, with each row PASS/FAIL against evidence.

---

## 13. Recommended final architecture

```
                    ┌──────────────────────── CrawlPulse (one app) ────────────────────────┐
 Browser ──HTTPS──▶ │ React SPA (R1 design system, one nav, light/dark)                    │
                    │      │ /api/v2 (one contract)                                         │
                    │ FastAPI  qc6.api.app ── auth (local / OIDC / proxy) ── audit log      │
                    │      │                                                                │
                    │ Workers (same codebase): crawl ▸ analysis ▸ reports ▸ visits ▸ sync   │
                    │      │            uses ONE engine: engine/qcv5 (crawler, parser,      │
                    │      │            rules, sitemap, packager)                           │
                    │ PostgreSQL 16 (sites, runs, fixes, findings, scores, …)               │
                    │ per-run SQLite coverage.db + Parquet facts (working files)            │
                    └───────────────────────────────────────────────────────────────────────┘
 QC5 audit_cache.db ──read-only──▶ qc6.import_v5 (extended in U2) ──▶ Postgres
```

* One backend (QC6), one engine (the QC5-derived engine already in QC6), one database architecture (Postgres + per-run
  SQLite), one UI (R1), one API (`/api/v2`), one start command (U7: `dev.sh` / `dev.ps1` wrapping the existing start
  scripts).
* QC5 features land as modules in that app (§5). The QC5 repository is kept as is until U8 passes, then archived
  read-only (decision D7). Nothing is deleted before migration is validated.
* Naming: "CrawlPulse" in the UI and docs. Renaming Python packages (`qc6`, `engine/qcv5`) is **not** proposed: it
  would touch every import for no user-visible gain. Decision D10.

---

## 14. Decisions required before U1

| # | Decision | Recommendation |
|---|---|---|
| D1 | Use QC6 as the base of CrawlPulse, with QC5 as a source system to port from | Yes |
| D2 | QC5 reference commit: `4b28bad` (last clean QC5) rather than `main` `8040e3f` (does not compile) | `4b28bad`. Leave QC5 `main` as is (no repair commit, since QC5 is being retired) |
| D3 | Imported QC5 audits: show the V6-recomputed score only, or keep the V5 `qcv5-health-1.0` value as read-only evidence | Keep both, labelled; the V6 score is the one used for trends |
| D4 | Sitemap profiles: site settings JSON (no migration) or a new table (migration) | Site settings first; a table only if several profiles per site are needed |
| D5 | Page & API response capture: rebuild, fold into journeys, or drop | Fold into journeys/visits if still used |
| D6 | Priority/effort on fixes: computed at read time (no migration) or stored | Computed; never in the score |
| D7 | Retire after parity: classic console, Playwright link/image audits, classic Excel, QC5 APIs; archive classic bulk-job history read-only | Yes, after U8 |
| D8 | Keep a temporary read-only `/api/v1` compatibility layer for QC5 API consumers | Only if any external consumer exists. Please confirm |
| D9 | The committed spreadsheet `URLs-Audit-Report_2026_Nov_16-07_57_AM.xlsx` in QC6 | Confirm whether it may stay public |
| D10 | Keep Python package names (`qc6`, `engine/qcv5`); rename only the product | Yes |
| D11 | Finish the QC6 baseline first: approve the test-only CI fix for #79 (use `127.0.0.2`), then merge #78 → #81, then R1 | Yes. U3 starts on that baseline |
| D12 | Provide copies (or `import_v5 list` output) of the QC5 databases in use | Needed for M10 |

---

## Appendix A — QC5 `4b28bad` test run [V]

Run from `git archive 4b28bad` in the scratchpad, with an isolated venv (QC5's own unpinned `requirements.txt` +
pytest; nothing installed into either repository). `ALLOW_LOCAL_TESTING=1`, no public DNS in this sandbox.

**Result: 165 passed, 20 failed in 580 s.**

| Failures | Tests | Cause | Class |
|---|---|---|---|
| 3 | `test_integrations.py`: structured data, Google updates, integrations API | `qcv5/integrations/data/*.json` **is not in the QC5 repository**: QC5's `.gitignore` rule `data/` also matches `qcv5/integrations/data/`. QC6 does have these files | **QC5 defect** (a clean checkout of QC5 can't run those integrations) |
| 11 | `test_phase_10_12.py` (9), `test_phase_10_12_1.py` (2) | Sitemap tests use `example.com` behind a mock transport, but the SSRF check resolves the name first; no public DNS here → 0 URLs extracted | Environment (consistent with QC5's README: "17 pre-existing tests fail without public DNS"); not proven |
| 5 | `test_classification`, `test_data_pagetype`, `test_db_upsert`, `test_partial`, `test_phase_10_7` | `async def` tests with no async plugin; QC5's requirements don't list one | Test harness (scratch tests) |
| 1 | `test_large_upload_streaming.py` | Not classified in this audit | Unknown |

QC5 `main` `8040e3f` was not run: six modules fail to compile (§0).
