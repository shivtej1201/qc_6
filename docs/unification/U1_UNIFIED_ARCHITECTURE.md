# U1 — CrawlPulse Unified Architecture and Feature Mapping

Status: **U1 APPROVED** (final). Revision 2, 20 Dec 2026.
Approval boundary: U0 accepted · U1 approved in principle · **U2 NOT approved** · no schema changes, migrations, imports,
destructive changes, merges or deployments.

Design only. Writing this document changed no code, schema, dependency or data.
Inputs: the accepted U0 audit (`QC5_QC6_UNIFICATION_AUDIT.md`), decisions D1–D12, and the review requirements of
20 Dec 2026 (§1–§9 below answer them point by point).

Evidence tags: **[V]** verified while writing this revision (command run or code read) · **[P]** reported earlier and not
re-run · **[NV]** not verified, an assumption.

---

## 0. Baseline (verified) [V]

| Item | Value |
|---|---|
| `origin/main` | **`cf9178bd877708cdc4b1f2bdb3331578d0ae2439`** (`cf9178b`), "Merge pull request #82" (R1). GitHub's `branches/main` API returns the same SHA |
| How `c397262` and `cf9178b` relate | Both are on `main`'s first-parent line: `addf77d` (#78) → `048bc70` (#79) → `74aed32` (#80) → **`c397262` (#81, the SEO stack complete)** → **`cf9178b` (#82, R1 merged on top)**. `c397262` is the SEO-only baseline; `cf9178b` = `c397262` + R1. After every merge, `main`'s tree was identical to the tree tested on the PR head (`c397262` tree `473de7f0` = #81 head; `cf9178b` tree `e3792da4` = R1 head `7301a90`) |
| CI on `cf9178b` | `wheels` success. `test` and `macos` were still running when this was written. #82's own head (same tree) had test, macos and wheels all **success** |
| Local tests on that tree | Full suite **1,773 passed** on `7301a90` (tree `e3792da4`, identical to `cf9178b`); all 37 E2E tests passed after the R1 form-control fix |
| Working trees | `/home/user/qc_6` and all 8 scratchpad worktrees are clean (0 changes). Branch `docs/crawlpulse-unification` holds only these two documents |
| Known flaky test | `tests/test_e2e_seo_status.py::test_page_seo_evidence_matches_the_api` failed in 1 of 3 macOS runs on #81's exact commit and passed on re-run. It reads `innerText` right after a reload. Follow-up: WP-0 |

---

## 1. One application (review point 1)

**Confirmed. CrawlPulse is one application.** QC5 does not run beside it, is not embedded, and has no menu item.

| Layer | The one implementation | What happens to QC5's |
|---|---|---|
| Frontend | The React SPA in `web/` with the R1 design system (tokens, primitives, one shell) | QC5's Command Center (`frontend/dashboard/`) and classic console (`frontend/index.html`) are **not** carried over. Their unique features are rebuilt as R1 screens (§2) |
| Backend | One FastAPI app, `qc6.api.app`, plus the worker processes from the same code base (`qc6/workers/*`) | QC5's `server.py`, `onpage_service.py`, `daemon.py` and `job_manager.py` are not started |
| Navigation | One R1 menu: Overview · Crawl · Analyze · Act & share · Tools · Settings, with Projects and Reports added by the WPs (§9) | No second menu, no "switch application", no QC5 links |
| Project / site identity | One `sites` row per website: `UNIQUE (workspace_id, primary_host)` | A QC5 "project" (= its primary domain) maps onto the matching `sites` row. The importer refuses to create a second one (§8) |
| User workflow | Add site → configure crawl (sitemaps, scope, spider) → run a check → live progress → findings and fixes → verify in the next check → reports and history | QC5's "new audit → explorers → issues → remediation → ZIP" is the same flow; each step maps to the screen listed in §2 |
| Auth / session | `qc6/auth.py`, `local_auth.py` (local accounts, OIDC, trusted proxy) | QC5's reverse-proxy header middleware is covered by QC6's trusted-proxy mode |
| API | `/api/v2` only | QC5 `/api/*` and `/api/on-page/*` are retired. No compatibility layer unless you name an external consumer (D8) |
| Database | PostgreSQL 16 + one SQLite working file per check (`coverage.db`) + Parquet facts | QC5's `audit_cache.db` becomes a **read-only import source**, never a live database |
| Start | One command (WP-13: `dev.sh` / `dev.ps1` over the existing `start.sh` / `start.bat` / `start.command`) | QC5's `start.sh` / `run.py` are not used |

---

## 2. QC5 capability preservation (review point 2)

Every QC5 capability from U0 §2.1 / §3, mapped to its final module. "Exists" = already in QC6 on `cf9178b` [V route list,
views and modules read]. "WP" = the work package that closes the gap (§9).

| QC5 capability | Final module | Unified implementation | Status |
|---|---|---|---|
| **Link Audit**: every link on every page, typed (nav, SEO signal, resource, form), validated once, every relationship kept; broken / redirected / external | M8 Link Intelligence | Engine link validation + Parquet link facts; `Links` view; `/runs/{id}/facts/links`, anchors; package files 03/04/07/08/10 | Exists |
| Link Audit **Excel** (QC5 classic workbook: Pivot Summary, Non-200 Responses, Link Audit, Remediations, as in the D9 spreadsheet) | M12 Reports | `smt_report.py` management workbook: **Pivot Summary, Non-200 Responses, Problem Links, Images Not OK, Pages Not OK, Tickets, Dashboard** [V sheet names]; full workbook with Business / Page Type summaries | Exists. The "Remediations" sheet's priority column comes with WP-9 |
| **Image Audit**: every image placement (img, srcset, picture, CSS background, poster, JSON-LD), validated once; broken, missing/empty alt, size | M9 Image Audit | Engine image validation + image facts; `Links?d=images` (filters broken / missing alt / external) | Exists; "empty alt" filter = **WP-8** |
| Image Audit Excel / CSV | M12 Reports | `Images Not OK` sheet; package files 05/06/09 | Exists |
| **18-file CSV ZIP + SHA-256 manifest + 35-check trust gate** | M12 Reports | `report_package.py` includes the V5 layout (files 00–18) and carries the trust gate | Exists |
| **PDF reporting** | M12 Reports | QC5 had **no** PDF [V U0]. QC6 executive report HTML/PDF and SEO report PDF exist; technical PDF + stored executive report = **WP-11** | Exists / WP-11 |
| Crawler: sitemap discovery (sitemap, robots, domain), index + gz, shared primary budget, per-host budgets, WAF cooldown, three-level dedup, checkpoint/resume, SSRF on every hop | M3 Crawl Management | The same engine, `engine/qcv5/crawler/*` (newer version: spider, admission, recovery, Postgres token bucket) | Exists |
| **Sitemap picker**: tree with per-file health, choose sitemaps, include/exclude, page cap, preview "what was left out and why" | M2 Projects & Websites | Rebuilt on QC6's discovery code | **WP-2** |
| **Saved sitemap profiles**, re-run a profile | M2 | Stored in `sites.settings` JSON (D4); re-run through schedules / New check | **WP-2** |
| URL list / sheet upload; bulk status-only check | M3 | `intake.py`, `url_lists.py`, `/lists/*` | Exists; measured at 10K = **WP-4** (125K is QC5 [P] only, outside the 10K cap) |
| Pre-launch duration estimate | M3 | `presets.estimate` / `speeds` [V] | Exists |
| In-run insights (projection vs target, WAF, budget share) | M1 / M3 | Live view + run progress | Gaps checked and closed in **WP-1** |
| **403 / access diagnostics** | M3 | `engine/qcv5/crawler/diagnostics_403.py` (present, no caller) | **WP-3** |
| Issue persistence + lifecycle per project | M10 Issues & Fixes | `fixes` / `findings` / `fix_events` | Exists; QC5 history imported by **WP-14** |
| **Remediation priority P1–P4** (+ score, rationale) | M10 | Computed at read time from severity, pages affected and template reach (D6); never in the score | **WP-9** |
| AI explanations (rule-based + cache) | M10 | `qc6/ai.py` drafts (local Ollama). QC5's sanitising helpers are compared in WP-9 | Exists |
| Health score `qcv5-health-1.0` | M13 History | Historic value only, shown as read-only evidence on imported checks (D3); live score stays `qcv6-health-2.0` | **WP-14** |
| SEO single-page + cross-page + sitemap rules (~100 codes) | M6 Technical SEO Audit | `qc6/domain/rules.py` + `v5_map.py` (127 codes mapped) | Exists; 4 legacy aliases = **WP-14** |
| **Integrations**: AI-crawler access, security headers, structured data, PageSpeed/CrUX, Wayback, Google update timeline, IndexNow, Bing Webmaster, Search Console | M5 SEO Intelligence + M14 Settings | `engine/qcv5/integrations/*` + `/api/v2/integrations` (§6) | API exists; UI = **WP-6** |
| Page & API response audit (XHR capture + screenshots) | M4 Crawl Explorer | Folded into visits / journeys (D5) | **WP-5** |
| Business / page-type classification | M4, M12 | `classifier.py` in the engine; Business / Page Type summaries in the workbook | Exists |
| 3D live crawl view | M4 | `LinkTopology3D`, `CrawlDiagram` | Exists |
| System diagnostics / storage health | M14 | `/metrics`, retention, disk | Exists; UI panel in **WP-13** |
| Explorers for huge audits (virtual grid, server-side paging) | M4, M8, M9 | `/runs/{id}/explore`, `facts`, inventory paging | Exists |
| Simulated WAF edge for benchmarks | (tooling) | `scripts/` | **WP-15** |
| Classic console, Playwright-only link/image audits, classic Excel generator | — | Superseded by the rows above | Retired after U8 (D7) |

---

## 3. QC6 capability preservation (review point 3)

**Confirmed: nothing on this list is removed or changed in behaviour by any WP.** Every WP is additive (new screen, new
read path, importer extension). The guards that prove it:

| QC6 capability | Where it lives | Regression guard (must stay green in every phase) |
|---|---|---|
| Crawler + spider + depth + admission + recovery | `engine/qcv5/crawler`, `qc6/workers/runner.py`, `coverage.py` | `test_spider*.py`, `test_recovery.py`, `test_pause_resume.py`, resume suite (10) [P] |
| SSRF / DNS-rebinding guard | `engine/qcv5/crawler/safe_net.py` | `test_safe_net.py`, importer + SSRF set (13) [P]. **No WP touches `safe_net.py`** |
| SEO intelligence (Page SEO, cross-page relations, SEO report) | `qc6/seo_*.py`, `qc6/seo_relations.py` | SEO suite (213 on the SEO-1e tree) [P] |
| Findings, fixes, verification, regressions, remaps | `qc6/domain/fixes.py`, `qc6/remap.py` | `test_fix_verification.py`, `test_v5_map.py`, remap tests |
| Score `qcv6-health-2.0` (35/25/20/10/10) | `qc6/domain/score.py`, `score_scope.py` | 10K four-round digests (findings `e0926b88`, fixes `995dca02`, score `4d98a755`) [P] must stay identical. **No WP touches `score.py` / `score_scope.py`** |
| History and comparison | `qc6/compare.py`, `inventory.py`, `score_snapshots` | `test_inventory.py`, compare tests |
| Reports (executive, package, workbooks, SEO report) | `qc6/report*.py`, `workbook.py`, `export.py`, `smt_report.py`, `seo_report*.py` | `test_jobs.py`, `test_export.py`, SEO report tests |
| Recovery (worker heartbeat, retry, pause/resume) | `qc6/jobs.py`, `workers/*` | `test_recovery.py`, killed-worker tests |
| Auth, roles, audit log | `qc6/auth.py`, `local_auth.py` | `test_api.py`, sign-in E2E |
| UI (R1) | `web/` | vitest 18, tsc, build, 37 E2E (axe light/dark, all widths) |

---

## 4. No duplicate engines: authoritative implementations (review point 4)

| Overlapping capability | **Authoritative (kept)** | Not used at run time (QC5 repo, kept read-only until U8) |
|---|---|---|
| Crawl, fetch, rate control, WAF handling | `engine/qcv5/crawler/on_page_audit_engine.py` (QC6) | QC5 `on_page_audit_engine.py`, `checker.py`, `daemon.py`, `tuner.py` |
| Link validation | same engine | QC5 `link_validator.py`, `extractor.py` (Playwright path) |
| Image validation | same engine | QC5 classic image audit |
| HTML parsing | `engine/qcv5/crawler/html_parser.py` | QC5 `html_parser.py` |
| Sitemap discovery and parsing | `engine/qcv5/crawler/sitemap_extractor.py` + `qc6/workers/runner.discover_urls` | QC5 `sitemap_config.py` (its UX is rebuilt in WP-2, not its code) |
| URL normalisation | engine `url_normalizer.py` (fragment-only) | QC5 main's path-rewriting normaliser |
| SSRF | engine `safe_net.py` | QC5 `url_normalizer` SSRF checks |
| Rules and severities | `qc6/domain/rules.py` + `v5_map.py` (engine emitters `on_page_issue_rules.py` / `seo_audit.py` feed it) | QC5 standalone rule use |
| Issue lifecycle | `qc6/domain/fixes.py` | QC5 `issue_store.py` lifecycle, `remediation_engine.py` |
| Priority | WP-9 read-time function in `qc6/domain` | QC5 `calculate_priority_score` (reference for the formula) |
| Score | `qc6/domain/score.py` | QC5 `qcv5-health-1.0` (historic values only) |
| Reports | `qc6/report.py`, `report_package.py`, `workbook.py`, `export.py`, `smt_report.py`, `seo_report*.py` | QC5 `report_generator.py`, `on_page_report_packager.py` |
| AI | `qc6/ai.py` | QC5 `ai_provider.py` |
| Integrations | `engine/qcv5/integrations/*` via `/api/v2/integrations` | QC5's copy of the same modules |
| Jobs / workers | `qc6/jobs.py` + `qc6/workers/*` (Postgres queue) | QC5 worker-per-audit + PID file |
| UI | React SPA + R1 | QC5 Command Center + classic console |

Exactly one implementation per row. No QC5 module is imported at run time.

---

## 5. One data model (review point 5)

```
workspaces 1─* members
     │
     1
     *
   sites  (one per website: workspace_id + primary_host UNIQUE; settings JSON: speed, scope, spider, schedule,
     │      sitemap profiles ★WP-2)
     │1
     ├────────────* runs  (a "check" = one crawl: kind coverage|visit|journey|full; status; options JSON
     │               │       (incl. v5_job for imports); progress; summary JSON (counts, timings, trust gate,
     │               │       imported V5 score ★WP-14))
     │               │1
     │               ├──* coverage.db   per-run SQLite working file: the engine's page, link, image, SEO, sitemap
     │               │                   tables (pages and their facts for that crawl), plus Parquet link/image facts
     │               ├──* pages         (Postgres: page inventory per run: url, template, status, indexability)
     │               ├──* findings      (run_id, fix_id, page_url, subject, evidence JSON): "seen on this page in this run"
     │               ├──1 score_snapshots (run_id, formula qcv6-health-2.0, score, dimensions, explain)
     │               ├──* reports       (run_id, kind, file, status, detail): stored packages; ★WP-11 adds kinds
     │               ├──* visits / journey_runs → step_results (real-browser evidence)
     │               └──* run_events
     │
     ├────────────* fixes  (site_id + fix_key UNIQUE: one per problem across all runs; rule, severity, dimension,
     │               │       scope template|subject|page, status open|in_progress|fixed_pending_check|verified|
     │               │       wont_fix|superseded, first_seen_run, last_seen_run, regressed, ticket)
     │               ├──* findings (above: the per-run, per-page evidence that links a fix to runs and pages)
     │               └──* fix_events (found | status | regressed | verified | comment | ticket, with run_id, actor)
     └────────────* templates, schedules, journeys, url_lists, search_* (GSC/GA4), log_analyses …
```

How the core objects relate:

* **Project → crawl**: one `sites` row has many `runs`. A QC5 audit becomes one run (`options.v5_job` = the QC5 job id,
  which makes re-import idempotent).
* **Crawl → pages**: a run's pages live in its `coverage.db` (full detail) and in the Postgres `pages` inventory
  (what screens query).
* **Pages → findings → fixes**: a finding records that problem *fix_id* was seen on *page_url* in *run_id*. A fix is
  the problem across runs, so its lifecycle (open → fixed_pending_check → verified, or regressed) is computed from which
  runs have findings for it. Only a complete run can verify.
* **Crawl → reports**: `reports` rows belong to a run, and the files sit on disk under the data directory, never in the
  database.
* **Crawl → score**: one `score_snapshots` row per run (formula-tagged). History = snapshots in time order.

---

## 6. Integration UI (review point 6)

**Today [V]:** `GET /api/v2/integrations` returns the catalogue (id, name, category, cost, required environment keys,
parameters, description, `configured`, `key_set`). `POST /api/v2/integrations/{id}/run` with `{url, params}` runs one
integration through the SSRF-guarded fetcher and logs `integration.run` to the audit log. `web/src/api.ts` already has
`integrations()` and `runIntegration()`. **No screen calls them.**

**Unified design (WP-6):**

1. **Settings → Connections**: an "SEO toolkit" section lists the catalogue. It shows which integrations are free with
   no key, which need a key, and whether that key is set (`key_set`, never the value). Keys stay in server settings /
   environment, as now; the frontend never receives them.
2. **SEO Intelligence → Toolkit** (a tab on the existing Growth / SEO area, not a new app): pick an integration, the
   URL defaults to the site's base URL or the page in context, set parameters, run, and see the result in R1 cards.
   Results are shown as returned. Nothing is saved, so no schema is involved.
3. **In context**: the page detail / Inspector gets "Run toolkit check" for that page URL (AI-crawler access, security
   headers, structured data, PageSpeed).
4. **Boundaries**: the integration runs stay ad hoc. They do **not** create fixes and do **not** feed the score (scoring
   unchanged). Making them part of a check would be a separate decision.
5. **Access**: same `current_member` dependency as now; viewers can run read-only integrations; anything that sends
   data out (IndexNow submit, Bing submit) needs the editor role. That is the only backend change (a role check), with
   a test.

---

## 7. Reports: PR #72 and WP-10 (review point 7)

### 7.1 PR #72 today [V]

| Field | Value |
|---|---|
| Title / branch | "U-Reports: one Reports screen per site", `feature/qc6-u-reports-screen` @ `45abb5b` |
| State | Open, not draft, 1 commit, 17 files, +736 / −30, opened 17 Dec 2026 |
| Base | `main`, branched at `02cca86`; now **59 commits behind** `main` |
| CI (on its own base) | test, wheels and macos **success** |
| Mergeable | **No** (`dirty`). Dry-run merge onto `cf9178b` in a throwaway worktree (removed afterwards) |
| Conflicts | `web/src/main.tsx`: it adds "Reports" to the pre-R1 "URL QC" menu; R1 replaced that menu. The route map differs too (R1 has `design` and `seo`). `web/src/styles/app.css`: both sides append blocks (SEO-1 styles vs the Reports screen); keep both. `tests/test_e2e_ui.py` and `tests/test_e2e_signin.py`: both changed the same "wait for animations" helper (main skips scroll-driven animations; #72 adds a time cap); combine both. `web/dist/*`: rebuild |
| What it adds | `GET /api/v2/sites/{id}/reports` (read-only: last 50 checks + stored packages + `can` flags), `Reports.tsx`, "Preparing… N s" buttons for on-demand files, "All reports" links from other screens, 5 API + 2 E2E tests. Measured 5.5 ms p50 at 10K [P, from the PR] |

### 7.2 How it fits

**PR #72 becomes the base of WP-10.** It is not merged as is, and its work is not discarded or rewritten.

1. **WP-10a (integrate #72):** merge `main` into `feature/qc6-u-reports-screen` (no rebase, no force-push). Resolve:
   put "Reports" in R1's **Act & share** group (R1's nav comment already reserves Reports for this); keep both CSS
   blocks; combine both helper changes; rebuild `dist`. Restyle `Reports.tsx` with R1 primitives (Card, Table,
   Button, Badge, empty/loading/error states). Re-run its 7 tests plus the full suite. The R1 shell test's screen list
   gains `reports`. **The merge itself needs your approval when it comes up.**
2. **WP-10b (complete the catalogue):** the `can` flags gain what arrived after #72 was written: SEO report
   (`/runs/{id}/seo/report.{pdf,xlsx}`, page report), and the management workbook named as the Link / Image Audit
   workbook (the QC5 Excel equivalent). Reports are grouped by audience: **Executive** (executive PDF, SEO report PDF),
   **Technical** (workbook, SEO report Excel, technical PDF from WP-11), **Link & Image Audit** (management workbook,
   links/images CSV), **Complete package** (ZIP, V5 18-file layout, trust gate), **Crawl file / exports** (CSV,
   crawl file, non-domain audit).
3. **WP-11 (U6)** adds the technical PDF and the stored executive report per check, which appear in the same screen.
4. **Formula-injection protection:** every Excel/CSV writer keeps the existing guard. WP-10 adds one test that renders
   each export with a `=`/`+`/`-`/`@` value from the crawl and asserts it lands as text (extends the SEO-1e test to every
   workbook).
5. **Removing the scattered links:** after WP-10 the download menus on other screens keep a single "All reports" link
   (as #72 already does). No report endpoint is removed.

---

## 8. Migration safety (review point 8)

Detailed field mapping, SQL (if any), forward/rollback scripts and tests are **U2 deliverables**. This section fixes
what U2 must cover so the review can confirm the scope.

### 8.1 Source databases (D12 inventory) [V paths from QC5 `4b28bad` code]

For **each** QC5 installation (one per machine or server QC5 runs on), please provide:

| # | Item | Default location | Why |
|---|---|---|---|
| S1 | The SQLite database (+ `-wal` / `-shm` if present) | `audit_cache.db` in QC5's working directory (`DB_FILE` setting / env) | All audits, pages, links, images, issues, lifecycle, scores, remediations, classic jobs |
| S2 | The on-page data folder | `data/onpage/` (or `QC_ONPAGE_DATA_DIR`) | Per audit: `<job>/result.json` (trust gate, final status), `config.json` (preset, rates), `urls.txt`, `sitemap_meta.json`, `events.jsonl`; plus `sitemap_profiles.json` and sitemap import snapshots |
| S3 | The reports folder (optional) | `reports/onpage/<job>/` (or `QC_ONPAGE_REPORTS_DIR`) | Built ZIPs, to check row counts against the import |
| S4 | QC5's `.env` | QC5's root | Page limit, timeout, retries, rate, read by `python -m qc6.admin import-v5-config` |
| S5 | The QC5 commit or version that wrote it (`git rev-parse HEAD` in that folder, or the zip/tag name) | — | Schema drift: QC5 adds columns at start-up, so the column set differs by version |
| S6 | Which QC6/CrawlPulse site each QC5 project (primary domain) belongs to | — | Host matching (§8.3) |

**Inventory without importing:** `python -m qc6.import_v5 list path/to/audit_cache.db` opens the file **read-only**
(`sqlite_ro.ro_uri`) and prints one line per QC5 audit from `on_page_audit_jobs`, with its issue count from
`on_page_issues`: job id, status (COMPLETED / PARTIAL / INTERRUPTED / CANCELLED …), pages, issues, created time and
name. It writes nothing, needs no Postgres, and doesn't change the QC5 file. Running it on each S1 file and sending me
the output (it contains audit names and counts, no page content) answers "which audits exist, how many are complete,
how big". It does **not** list issue lifecycle rows, remediations, sitemap profiles or classic jobs. WP-14 adds a
read-only `inventory` sub-command that reports those counts and the column set (S5) too. **No import will run without
your approval.**

### 8.2 Field mapping scope (U2 will produce `QC5 Source → Unified Destination → Transformation → Validation`)

| QC5 source | Unified destination | Transformation (summary) | Validation (summary) |
|---|---|---|---|
| `on_page_audit_jobs` | `runs` (kind `coverage`, `options.v5_job`, `options.imported_from='QC V5'`, `summary`) | status COMPLETED → `completed`; PARTIAL / INTERRUPTED / STOPPED / CANCELLED → optional, `summary.incomplete=true`, never verifies fixes; timestamps UTC | runs per job = 1; re-run skips (`options.v5_job` lookup) |
| `on_page_source_pages`, `on_page_seo_pages`, link/image relationships + validation caches, sitemap entries/sources, input exceptions | the run's `coverage.db` copy + Parquet facts + `pages` | same engine tables, copied as the engine writes them; templates from URL patterns (no HTML) | row counts per table = source; link/image facts = relationships |
| `on_page_issues` | `findings` + `fixes` (via `v5_map`) | `rule_code` → rule (127 mapped + 4 aliases); severity, dimension from V6 rules; `evidence.v5_rule`, `evidence.v5_issue_key` (new key in JSON, no schema change) | issues in = mapped findings + counted `unmapped_v5_codes` (must be 0 after aliases) + `v5_duplicates_dropped` |
| `on_page_issue_status` (project, issue_key, status, note) | `fixes.status` + `fix_events` (`kind='status'` / `'comment'`, `detail.imported_from`) | OPEN → open; IN_PROGRESS → in_progress; RESOLVED → fixed_pending_check; VERIFIED → verified (QC5 set it after a complete audit); DISMISSED → wont_fix; note → comment | every status row resolves to exactly one fix or is listed as unmatched; no human-made QC6 status is overwritten |
| `remediations` (status, review_notes, priority) | `fix_events` comments on the fixes for the same target | NEEDS_REVIEW → stays open + comment; priority kept as evidence text only (live priority is WP-9's read-time value) | remediation rows = matched + unmatched report |
| `on_page_scores` | `runs.summary.v5_score` (score, five dimensions, `formula_version`, weights) | no conversion; shown as "QC5 score (qcv5-health-1.0)" next to the V6 snapshot | value equals source to 0.01 |
| `sitemap_profiles.json` (S2) | `sites.settings.sitemap_profiles` (D4) | profile fields → WP-2 profile shape | profiles in = profiles out |
| Classic jobs (`uploads`, `jobs`, `batches`, `url_results`, `image_results`, `extracted_links`, `job_url_items`, `page_api_responses`, `request_diagnostics`) | **Not imported** (D7: archived read-only); optional: a `url_lists` entry per classic upload | — | listed in the inventory with counts |

### 8.3 Duplicate handling

* **Sites:** match QC5 project (primary domain) to `sites.primary_host` after normalising (lower case, strip `www.`,
  no port). Exactly one match → use it. None → stop and ask (no automatic creation unless `--create-site`). More than
  one → refuse. A dry run prints the plan first.
* **Runs:** `options.v5_job` makes each QC5 audit importable once (already true [V `import_v5.py`]).
* **Fixes:** `fixes UNIQUE (site_id, fix_key)` plus `v5_map` grouping. The same problem from two QC5 audits lands on
  one fix with two findings, which is how a V6 history would look. `v5_duplicates_dropped` counts merged overlaps.
* **Lifecycle:** applied after all runs of a project are imported, newest QC5 status wins, and only if the fix has no
  later human `fix_events` in QC6.
* **Two QC5 installations** auditing the same domain: jobs are keyed by QC5 job id. A clash (same id from two files)
  is refused and reported.

### 8.4 Validation (per import, written to `runs.summary.import_report` and printed)

Row counts per source table vs destination; checksum of the QC5 file before and after (must be equal: read-only
proof); unmatched status / remediation rows listed; `unmapped_v5_codes` = 0; trust gate carried (or "NOT VERIFIED" when
S2 is missing); and on a test copy, re-running the import changes nothing (idempotency).

### 8.5 Rollback

* Imports only **add** rows tagged `options.imported_from='QC V5'` / `detail.imported_from`. Rollback = delete those
  runs (cascades to findings, snapshots, reports), then the fixes whose every finding came from imported runs, then
  imported `fix_events`. U2 delivers this as a script with a dry run, like `scripts/phase2_identity_rollback.py`.
* Before any import on real data: a `pg_dump` of the CrawlPulse database and a copy of the QC5 file. Restoring the dump
  is the last-resort rollback.
* The QC5 file is never written, so the source can't be damaged.

### 8.6 Is a schema migration needed?

Expected **no** for WP-1, WP-2, WP-9, WP-11 and WP-14: everything above fits existing columns (`runs.options`,
`runs.summary`, `findings.evidence`, `fix_events.detail`, `sites.settings`, `reports.kind`, which has no CHECK
constraint [V]). Possibly yes for WP-5 (failed network responses during visits: `visits.console` JSON may suffice [NV]).
U2 confirms each item and, where a migration is needed, proposes it and stops for approval.

---

## 9. Work packages WP-0 to WP-15 (review point 9)

Phases: U2 data design → U3 backend → U4 frontend → U5 SEO/link/image → U6 reports → U7 performance + local setup → U8
acceptance. **Gate** = an approval needed before the WP runs.

| WP | Phase | Module | Change | Depends on | Acceptance criteria | Migration | Gate |
|---|---|---|---|---|---|---|---|
| **WP-0** | before U3 | all | Baseline freeze on `cf9178b`: full suite, E2E, 10K four-round digests; fix the flaky `test_page_seo_evidence_matches_the_api` (wait for the text, no weaker assertion) | — | digests recorded; suite green on Linux + macOS; flaky test passes 10/10 locally under load | no | — |
| **WP-14** | U2 design → U3 build | import | Importer: `inventory` sub-command, site match + dry run, schema pre-flight, optional incomplete audits, lifecycle + notes, remediation notes, V5 score evidence, `v5_issue_key` in evidence, 4 rule aliases, import report, rollback script | U2 approval, WP-0 | §8.4 checks pass on fixtures from 2 QC5 versions; idempotent; QC5 file checksum unchanged; rollback returns row counts to the pre-import state | expected no (U2 confirms) | **U2**; real-data import needs separate approval |
| **WP-3** | U3 | M3 | Access diagnostics for blocked / failed checks (existing module) | WP-0 | a WAF/403 stand-in site shows the diagnosis on the check; SSRF tests unchanged | no | — |
| **WP-9** | U3 (API) + U4 (UI) | M10 | Priority P1–P4 + effort, computed at read time, documented formula, sortable | WP-0 | deterministic (same data → same priority); score digests unchanged; formula in docs | no | formula review |
| **WP-1** | U4 | M1, M2 | Command Center (R2 plan: six dimension scores, crawl accounting, previous-check comparison, recent activity) + project list | WP-0; WP-14 for imported history | real data only; numbers reconcile with `/insights` and run summaries in tests; axe + responsive E2E | expected no (U2 confirms) | U2 |
| **WP-2** | U4 | M2 | Sitemap picker + profiles in site settings | WP-0 | picker matches discovery output; preview counts = run's admitted pages; profiles survive restart; re-run uses the saved selection | no | — |
| **WP-6** | U4 | M5, M14 | SEO toolkit UI over `/api/v2/integrations`; role check for outbound integrations | WP-0 | every catalogue entry reachable; keys never in responses; viewer can't run submit-type integrations (test) | no | — |
| **WP-7** | U4 | M6 | Per-dimension audit view | WP-9 (shares the list) | dimension counts = Insights dimensions; links to filtered Fixes | no | — |
| **WP-5** | U5 | M4 | Failed XHR/fetch on visits, shown on page detail | U2 decision on storage | captured on a stand-in site; no extra requests to the target beyond the visit | possibly | U2 |
| **WP-8** | U5 | M9 | Empty-alt filter | WP-0 | filter count = facts query count | no | — |
| **WP-10** | U6 | M12 | PR #72 integrated (10a) + report catalogue by audience (10b) + formula-injection test for every export | WP-0; WP-11 for the technical PDF entry | §7.2; #72's 7 tests + full suite green; every listed report downloads for a full check; spot checks offer only what they can | no | merging #72 needs approval |
| **WP-11** | U6 | M12 | Technical PDF; stored executive report per check (`reports.kind`) | WP-10a | an old check's stored report doesn't change when a fix is edited later; PDF builds at 10K within the U7 budget | expected no | U2 |
| **WP-12** | U6 | M12 | `qcv6-health-1.0` → `qcv6-health-2.0` label in `export.py` / `report.py` | — | label matches `score.py`'s formula id; score values unchanged | no | — |
| **WP-4** | U7 | M3 | URL lists measured at 10K | WP-0 | throughput, CPU, RSS recorded; ≤ 10K URLs | no | — |
| **WP-13** | U7 | M14 | `dev.sh` / `dev.ps1`: env and dependency checks, DB readiness, migrations, backend + worker start, health, graceful stop, logs; storage panel | WP-0 | one command starts everything on Linux and macOS (CI) and Windows (manual run or an added CI job: needs your approval as a CI change) | no | Windows CI decision |
| **WP-15** | U7 | tooling | WAF-edge simulator as a robustness scenario | WP-0 | throttling scenario reproducible; part of U7's report, not of CI | no | — |

**Order:** WP-0 → (U2: WP-14 design, migration confirmations) → U3: WP-14 build, WP-3, WP-9 API → U4: WP-1, WP-2, WP-6,
WP-7, WP-9 UI → U5: WP-5, WP-8 → U6: WP-10a, WP-10b, WP-11, WP-12 → U7: WP-4, WP-13, WP-15 + the 10K benchmark set
→ U8: the QC5 / QC6 / Unified acceptance matrix (U0 §3), each row PASS / FAIL with evidence.

---

## 10. D9: the spreadsheet in QC6's repository root [V read-only]

| | |
|---|---|
| File | `URLs-Audit-Report_2026_Nov_16-07_57_AM.xlsx`, 302,407 bytes, committed in `2dc656e` "Add files via upload" (24 Nov 2026, GitHub web upload by the repository owner). On `main` today |
| What it is | A **QC5 classic "Link Auditor" export** (workbook written by openpyxl on 16 Nov 2026 07:57), audit job `cb8cbd53-…` |
| Sheets | **Pivot Summary** (81 rows: status totals, 189 OK / 27 × 404 of 216 unique URLs, 3,011 link placements; breakdowns by page type and business unit; top-20 failed destinations; colour legend) · **Non-200 Responses** (28 rows) · **Link Audit** (3,012 rows: source page, language, component, anchor, destination, status, page type, business, timestamps) · **Remediations** (63 rows: P1–P4 priority, score, severity, status, target, title, action, impact, rationale) |
| Whose data | One third-party website only: **www.bajajfinserv.in** (its "bmall" car and two-wheeler pages, including Hindi/Telugu sections) |
| Personal data | **None found**: no e-mail addresses, no phone numbers (the one phone-like match was the job id), no credentials, no internal hostnames, no formulas |
| Sensitive / proprietary? | The URLs are public, but the file is a **client deliverable**: an audit of a named company's site, with business-unit labels (NCF, TW, NA) and page-type classifications that come from the audit configuration, plus a list of that site's broken pages. The repository is **public**. QC5's public repository also contains reports for the same site (`docs/reports/bajaj_mall_*`, `docs/testing/BAJAJ_MALL_*`) [V file names] |
| Value to us | It is the reference layout for QC5's classic Excel. QC6's management workbook (`smt_report.py`) already reproduces it (Pivot Summary, Non-200 Responses, …), so the file isn't needed at run time or by tests [V: no code references it] |
| **Recommendation** | **Do not keep it public.** With your approval: remove it from `main` in a normal commit (no history rewrite, since force-push is off the table, so it stays in git history), and if a layout reference is needed, add a synthetic copy (fake domain) under `tests/fixtures/`. If the client relationship requires it to be fully gone, the options are making the repository private or a history rewrite, both your decision. The same question applies to the Bajaj reports in the QC5 repository. **Not deleted. Awaiting your decision.** |

---

## 11. Decision log

| # | Decision | Status | Date | Notes |
|---|---|---|---|---|
| D1 | QC6 is the CrawlPulse base; QC5 is a source system | **Approved** | 20 Dec | |
| D2 | QC5 reference = `4b28bad`; no repair commit on QC5 `main` | **Approved** | 20 Dec | |
| D3 | Imported checks show the V5 score as read-only evidence beside the V6 score | **Approved** | 20 Dec | stored in `runs.summary` (no schema) |
| D4 | Sitemap profiles in site settings JSON | **Approved** | 20 Dec | |
| D5 | Page & API response capture folded into visits/journeys | **Approved** | 20 Dec | storage decided in U2 |
| D6 | Priority/effort computed at read time, never in the score | **Approved** | 20 Dec | |
| D7 | Retire QC5 UIs/APIs/classic tools after U8; archive classic job history read-only | **Approved** | 20 Dec | nothing deleted before U8 |
| D8 | `/api/v1` compatibility layer only if an external consumer exists | **Approved** | 20 Dec | **open input:** none named so far, so no layer is planned |
| D9 | Committed spreadsheet | **Approved, done** | 20 Dec 2026 | Removed from `main` by normal commit `e0d122a` (no history rewrite, no force-push). No code, test or packaging referenced it; no synthetic replacement was needed |
| D10 | Keep package names; rename only the product | **Approved** | 20 Dec | |
| D11 | CI fix, merge #78 → #81, then R1 | **Approved and done** | 20 Dec | `c397262` (SEO) → `cf9178b` (R1); CI fix `a75d398` |
| D12 | QC5 databases | **Approved; waiting on you** | — | §8.1: S1–S6 per installation, `import_v5 list` output first |
| D13 | U0 accepted | **Accepted** | 20 Dec | |
| D14 | U1 | **Approved in principle; final review pending** | 20 Dec | this revision |
| D15 | U2 | **Not approved** | — | no U2 work started |
| D16 | PR #72 becomes the base of WP-10 (merge `main` into it, R1 restyle) | **Proposed** | — | §7.2; its merge needs approval later |
| D17 | Integration runs stay ad hoc (no fixes, no score); outbound integrations need the editor role | **Proposed** | — | §6 |
| D18 | Windows CI job for `dev.ps1` | **Proposed** | — | WP-13; a CI change, no dependency change |
| D19 | Flaky E2E test fixed in WP-0 | **Proposed** | — | waits for text; assertion unchanged |
