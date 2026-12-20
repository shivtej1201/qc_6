# U2 — CrawlPulse Database and Migration Design (QC5 → unified)

Status: **DESIGN SUBMITTED FOR APPROVAL. Nothing here has been implemented.** 20 Dec 2026.
Boundary: no database migrations, imports, schema modifications, destructive operations, dependency upgrades, merges or
deployments. Implementation (U3, WP-14 etc.) starts only after explicit approval.

Evidence tags:
* **[V]**: verified for this document: code read at the cited commit, or a read-only command run (outputs quoted).
* **[V-syn]**: verified on a **synthetic** QC5 database: QC5 `4b28bad` run against a 3-page site generated locally
  (no real data). It proves schema compatibility, not real-data volumes.
* **[NV]**: assumption. It depends on the real QC5 databases (D12), which are **not yet available**. No mapping below
  is presented as verified for data we haven't seen.

Baseline: QC6/CrawlPulse `main` = **`e0d122a`** (`cf9178b` + the D9 removal). QC5 reference `4b28bad` (D2).

---

## 1. Summary

1. **No PostgreSQL schema change is required for the QC5 import** (WP-14) or for WP-1, WP-2, WP-9, WP-10, WP-11. Every
   field maps to an existing column or to an existing JSONB column (`runs.options`, `runs.summary`, `runs.progress`,
   `findings.evidence`, `fix_events.detail`, `sites.settings`) or to `reports.kind` (no CHECK constraint [V]).
2. **Two optional schema changes are proposed** (§13), both additive and both gated on a later phase:
   **SC-1** `visits.network` JSONB for WP-5 (U5), and **SC-2** a conditional index for WP-1's activity feed, only if a
   measurement shows it's needed. Neither is needed for the import.
3. **Four defects in today's importer** were found while designing this. U3 fixes them in code, with no schema change:
   * **I-1 [V]** `python -m qc6.import_v5 list` crashes (`sqlite3.OperationalError: no such table: on_page_issues`) on
     QC5 databases from before `e4a3212`. Two of QC5's three schema generations have no issues table.
   * **I-2 [V]** Imported checks get no per-run working file (`<data>/runs/<run>/coverage.db`). Data Explorer, links
     explorer, report-package rebuild, ops ticket, host audit, mail summary and SEO report read that file, so they show
     nothing for imported checks.
   * **I-3 [V]** QC5 issue lifecycle, remediation notes and QC5 scores are not imported (U0 M2–M4).
   * **I-4 [V]** If an imported check is the site's latest completed check within `QC6_REUSE_HOURS`, `reuse.seed`
     would read `checked_at`, which QC5's validation cache doesn't have. Imported runs must be excluded from reuse.
4. **The importer's existing read path works on a QC5 `4b28bad` database [V-syn].** Pages 3/3, link relationships 6/6,
   images 3/3, 30 issues → 27 fix items, **0 unmapped codes**; the QC5 file's SHA-256 was identical before and after.

---

## 2. QC5 database inventory and schema

### 2.1 Storage locations [V `4b28bad` code]

| Store | Default | Setting | Contents |
|---|---|---|---|
| SQLite database | `audit_cache.db` (QC5 working directory) | `DB_FILE` | everything below (§2.3) |
| On-page data folder | `data/onpage/` | `QC_ONPAGE_DATA_DIR` | per audit `<job>/`: `config.json` (preset, rates), `result.json` (final status, trust gate), `urls.txt`, `sitemap_meta.json`, `events.jsonl`, `STOP`; plus `sitemap_profiles.json` and `imports/<smi_…>.json` (sitemap import snapshots) |
| Reports folder | `reports/onpage/<job>/` | `QC_ONPAGE_REPORTS_DIR` | built ZIP + CSV folder (`QC_V5_ONPAGE_AUDIT…`) |
| Classic artefacts | `uploads/`, `reports/`, `batches/`, `artifacts/` | — | classic bulk jobs, API-response screenshots |

### 2.2 Schema generations [V `git show` of each commit's schema code]

QC5 creates tables at start-up and adds columns with `ALTER TABLE … ADD COLUMN` when they're missing. A database's
shape depends on the newest QC5 version that opened it.

| Generation | QC5 commits | On-page tables present |
|---|---|---|
| **G-A** | `63af5a0`, `27e0987` (and earlier) | audit_jobs, source_pages, validation_cache, link_relationships, image_relationships, image_validation_cache (+ `remediations`). **No issues table, no SEO, no sitemap, no scores, no lifecycle** |
| **G-B** | `753f100` | G-A + `on_page_seo_pages`, `on_page_sitemap_entries`, `on_page_sitemap_sources`. **No issues table** |
| **G-C** | `e4a3212` … `4b28bad` (and `8040e3f`'s schema text, though that commit doesn't run) | G-B + `on_page_issues`, `on_page_issue_status`, `on_page_scores`, `on_page_input_exceptions` |

For G-A/G-B audits, the issues exist only as `12_issues.csv` inside that audit's reports folder (if it was built).
QC6's importer reads issues from the table only. See §8.4 for how those generations are handled.

### 2.3 Tables (G-C, `4b28bad`) [V schema code; V-syn presence and row counts]

| Table | Columns (key in bold) | Synthetic rows |
|---|---|---|
| `on_page_audit_jobs` | **job_id**, name, status, source_pages_total/pending/completed/failed/blocked/timed_out/explicitly_excluded, url_occurrences_extracted, url_relationships_discovered/persisted, explicitly_excluded_relationships, new/reused_http_validations, cache_freshness_hours, created_at, updated_at; ALTER: input_urls_total, image_occurrences_extracted, image_relationships_persisted, unique_image_urls, unique_images_validated/failed/blocked/timed_out/pending, new/reused_image_validations, live_metrics | 1 |
| `on_page_source_pages` | **(job_id, source_page_url)**, source_page_id, source_sitemap, source_sitemap_number, normalized_source_url, crawl_state, initial_http_status, http_status, final_url, redirect_count, redirect_chain, content_type, response_time_ms, error_type, error_message, robots_status, waf_status, business, language, page_type, classification_method, raw_occurrences_count, relationships_count, remark; ALTER: raw_image_occurrences_count, image_relationships_count, page_title, html_bytes, html_truncated, attempts | 3 |
| `on_page_validation_cache` | **(job_id, normalized_url)**, url_scope, validation_state, initial_http_status, http_status, final_url, redirect_count, redirect_chain, response_time_ms, content_type, status_bucket, status_classification, remark, error_type, error_message, robots_status, waf_status, first_seen_source_url, reuse_count, referenced; ALTER: seeded_by. **No `checked_at`** | 5 |
| `on_page_link_relationships` | id, **(job_id, source_page_url, normalized_found_url)**, source_page_status, source_page_final_url, found_url, found_url_type, url_syntax_type, found_url_scope, anchor_text, anchor_texts, link_types, rel, hreflang, occurrence_count, representative_location, business, language, page_type, validation_source, remark, extracted_at; ALTER: validation_detail | 6 |
| `on_page_image_relationships` | id, **(job_id, source_page_url, normalized_image_url, alt_present, alt_text)**, source_page_status, source_page_final_url, image_url, image_type, internal_external, attribute_source, width, height, loading, occurrence_count, representative_location, business, language, page_type, validation_source, validation_detail, remark, extracted_at | 3 |
| `on_page_image_validation_cache` | **(job_id, normalized_url)**, image_type, internal_external, validation_state, initial_http_status, http_status, final_url, redirect_count, redirect_chain, response_time_ms, content_type, content_length, status_bucket, status_classification, remark, image_issue, error_type, error_message, robots_status, waf_status, first_seen_source_url, reuse_count | 2 |
| `on_page_seo_pages` | **(job_id, source_page_url)**, final_url, title, title_length, title_count, meta_description(+_length, _count), h1_count, h1_text, h2_count, heading_skips, meta_robots, x_robots_tag, indexable, noindex, nofollow, html_lang, has_viewport, has_charset, meta_refresh, canonical_outside_head, jsonld_blocks, jsonld_invalid, schema_types, og_title, og_description, og_image, twitter_card, word_count, content_hash, hreflang_count, hreflang_json, hreflang_x_default, insecure_resources, insecure_examples, internal_links, external_links, internal_nofollow_links, url_length, script_count, js_rendering_suspected | 3 |
| `on_page_sitemap_entries` | **(job_id, normalized_url)**, sitemap_url, lastmod, changefreq, priority | 0 (URL list input) |
| `on_page_sitemap_sources` | **(job_id, sitemap_url)**, parent_sitemap_url, depth, kind, status, http_status, classification, urls_listed, duplicates, rejected, size_bytes, selected, error_message; ALTER: content_type, response_time_ms, child_sitemap_count | 0 |
| `on_page_input_exceptions` | **(job_id, line_no)**, input_url, normalized_url, reason, duplicate_of | 2 |
| `on_page_issues` | id, **(job_id, issue_key)**, rule_code, category, severity, dimension, page_url, element_type, found_url, subject_url, anchor_or_alt_text, location, http_status, initial_status, final_url, hop_count, detail, validation_source | 30 |
| `on_page_issue_status` | **(project_id, issue_key)**, status ∈ {OPEN, IN_PROGRESS, VERIFIED, RESOLVED, DISMISSED}, page_url, rule_code, note, last_job_id, updated_at | 0 |
| `on_page_scores` | **job_id**, project_id, score, technical, links, content, performance, security, pages_scored, formula_version (`qcv5-health-1.0`), weights, calculated_at | 1 |
| `remediations` (API-created) | id, job_id, **remediation_id**, category, severity, priority (P1–P4), priority_score, confidence, status ∈ {OPEN, IN_PROGRESS, RESOLVED, DISMISSED, NEEDS_REVIEW}, review_notes, target_url, source_urls, source_count, title, description, impact, recommended_action, priority_rationale, technical_details, created_at, updated_at | not created by the worker CLI |
| Classic (API-created) | `uploads`, `jobs`, `batches`, `url_results`, `image_results`, `extracted_links`, `source_classifications`, `page_audit_results`, `page_api_responses`, `job_destinations`, `remediation_explanations_cache`, `sitemap_imports`, `sitemap_sources`, `sitemap_extracted_urls`, `request_diagnostics`, `job_url_items` | partly (worker creates `uploads`, `jobs`, `url_results`, `source_classifications`) |

**Real-data facts not yet known [NV]:** how many installations, which generation each is, row volumes, whether
lifecycle/remediation rows exist, whether two installations audited the same domain. D12 (§15) collects them.

---

## 3. QC6 / CrawlPulse database inventory and schema [V `e0d122a`]

PostgreSQL 16, 32 migrations (`qc6/db/migrations/001…032`, applied by `python -m qc6.db.migrate`, tracked in
`schema_migrations`), ~50 tables. Per-run SQLite working file `<data>/runs/<run>/coverage.db`, which uses the **same
engine table layout as QC5** (§2.3 plus QC6 additions: crawl_depth, discovery_source, dedup_key, SEO-1 extraction
tables), and Parquet link/image facts under `<data>/runs/<run>/facts/`.

| Group | Tables |
|---|---|
| Tenancy / auth | workspaces, members, sessions, signups, password_resets, audit_log, app_config, mail_settings |
| Sites | **sites** (id, workspace_id, name, base_url, primary_host, settings JSONB, access_token; UNIQUE workspace_id+primary_host), templates, host_budget, check_schedules, schedule_state, schedule_alerts, alerts_sent |
| Checks | **runs** (id, site_id, kind coverage/visit/journey/full, status queued…cancelled, options JSONB, progress JSONB, summary JSONB, error, created_by, created/started/finished_at, worker_id, heartbeat_at, attempts), run_events, run_minutes, jobs, workers, **pages**, **score_snapshots** (run_id, formula, score, dimensions JSONB, explain JSONB; UNIQUE run_id+formula), **reports** (run_id, site_id, kind TEXT default `package`, no CHECK, file_name, path, status, size_bytes, files, detail JSONB, …) |
| Problems | **fixes** (site_id, fix_key UNIQUE per site, rule, severity critical/high/medium/low, dimension, scope template/subject/page, template_id, subject, title, status open/in_progress/fixed_pending_check/verified/wont_fix/superseded, owner_id, pages_affected, first_seen_run, last_seen_run, regressed, ticket_*, source, texts JSONB, example_url, superseded_by, component, …), **findings** (run_id, fix_id, page_url, subject, evidence JSONB, source; UNIQUE run_id+fix_id+page_url+subject), **fix_events** (fix_id, kind, actor_id, run_id, detail JSONB, created_at), fix_remaps, fix_counts, issue_tickets, ai_suggestions |
| Real browser | visits (… console JSONB (error strings, ≤20), timeline, vitals, a11y …), journeys, journey_runs, step_results |
| Data sources | search_* (GSC/GA4), url_inspections, ga, log_analyses, log_urls, url_lists, list_urls, list_rejects, content_briefs, opportunity_reviews |

Indexes relevant here [V]: `runs_site_created (site_id, created_at DESC)`, `findings_fix (fix_id, run_id)`,
`findings_run_page (run_id, page_url)`, `findings_fix_page`, `fix_events_fix (fix_id, created_at)`.

---

## 4. Project / site identity reconciliation

| QC5 | Unified | Rule |
|---|---|---|
| Project = primary domain: `on_page_issue_status.project_id`, `on_page_scores.project_id`, the audit's `--primary-domain` (in `config.json`) | `sites` row: `(workspace_id, primary_host)` UNIQUE | `normalise(host)` = lower case, IDNA, strip port and leading `www.` on **both** sides |
| — | — | **Exactly one** site matches → use it. **None** → stop and report (create only with explicit `--create-site`, which uses QC6's normal site creation). **More than one** (e.g. `example.com` and `www.example.com` as two sites) → refuse and ask which |
| Audits with no project id (G-A/G-B) | — | Host of the first source page; if the audit's pages span several hosts, refuse and report |

The dry run (`import_v5 plan`, §12) prints the QC5 project → site mapping before anything is written.

---

## 5. Crawl and page record mapping

### 5.1 `on_page_audit_jobs` → `runs`

| QC5 source | Unified destination | Transformation | Validation |
|---|---|---|---|
| job_id | `runs.options.v5_job` | as is | one run per (site, v5_job): re-import skips [V existing] |
| name | `runs.options.v5_name` | as is | — |
| — | `runs.kind` | `'coverage'` | — |
| status | `runs.status` | COMPLETED → `completed`. PARTIAL, STOPPED, INTERRUPTED, CANCELLED, FAILED → **skipped by default**; with `--include-incomplete` → `completed` + `summary.incomplete = true` and **never verifies fixes** | count per status printed in the plan |
| created_at / updated_at | `started_at`, `created_at` / `finished_at` | ISO → UTC timestamptz; missing → `created_at` | finished ≥ started |
| source_pages_total, _completed, _failed, _blocked, _timed_out, _explicitly_excluded, _pending, input_urls_total | `runs.progress`: pages_total, pages_audited, pages_failed, pages_blocked, pages_http_error (as today), pages_pending, urls_discovered | renamed to QC6's progress keys (the keys the Command Center reads [V b10k run]) | sums: total = audited + failed + blocked + pending (+ excluded) |
| image / link counters, live_metrics | `runs.summary.v5_counters` | copied | — |
| `result.json` → final_qc_status (S2) | `runs.summary.trust_gate` | as is; missing → "NOT VERIFIED (V5 result.json not given)" [V existing] | — |
| `config.json` → preset, rates | `runs.options.v5_preset`, `v5_config` | as is (no secrets in it [V schema of config.json writer]) | — |
| — | `runs.options.imported_from = 'QC V5'`, `options.template_basis = 'url_pattern'` | marks the row as imported (used by rollback and the UI label) | — |
| `on_page_scores` row | `runs.summary.v5_score` = {score, technical, links, content, performance, security, pages_scored, formula_version, weights, calculated_at} | **no conversion** (D3) | equals source to 0.01 |
| — | `score_snapshots` (`qcv6-health-2.0`) | computed by QC6 from the imported findings, as today | — |

### 5.2 Pages, links, images

| QC5 source | Unified destination | Transformation | Validation |
|---|---|---|---|
| All `on_page_*` engine rows **for that job** (source_pages, validation_cache, link/image relationships + caches, seo_pages, sitemap entries/sources, input_exceptions, issues) | **New:** `<data>/runs/<run>/coverage.db` (fixes I-2) | `ATTACH` the QC5 file read-only; for each table present, `CREATE TABLE … AS`/`INSERT INTO … SELECT <common columns> WHERE job_id = ?`. Columns QC6 has and QC5 lacks stay NULL; QC5-only columns are kept. The job id is kept so the engine-format readers work unchanged | per-table row count = source count for that job |
| source_pages ⨝ seo_pages | `pages` (Postgres) | the existing `_pages_sql` read (missing columns read as empty [V]); template = URL pattern (no HTML) [V existing] | pages = source_pages_total [V test_api] |
| link_relationships ⨝ validation_cache | Parquet `facts/links` | existing `facts.export` [V-syn 6/6] | rows = relationships |
| image_relationships ⨝ image_validation_cache | Parquet `facts/images` | existing [V-syn 3/3] | rows = relationships |
| page HTML | — | **not available**: QC5 never stored it. Inspector HTML, real-browser visits and SEO-1 page elements show "not available for imported checks" (SEO-1b already renders "before QC kept the page's elements" [V test]) | — |

---

## 6. Findings and issue mapping

| QC5 source | Unified destination | Transformation | Validation |
|---|---|---|---|
| `on_page_issues` row | one `findings` row + its `fixes` row (created or matched) | existing `map_issues` → `v5_map.py` (127 codes) → rule, scope, subject, template; identity = `fix_key` | issues = findings written + `v5_duplicates_dropped` (same problem, same page) + issues of excluded pages |
| rule_code | `fixes.rule` | via `v5_map`; **add 4 aliases**: `ROBOTS_NOINDEX` → noindex rule, `MISSING_H1` → `H1_MISSING`, `LOW_WORD_COUNT` → `THIN_CONTENT`, `INSECURE_MIXED_CONTENT` → `MIXED_CONTENT` (codes written by QC5 commit `27e0987` only [V]) | `unmapped_v5_codes` must be `{}` [V-syn: `{}`] |
| severity, dimension | `fixes.severity`, `fixes.dimension` | **from the V6 rule**, not from QC5 (one rule = one severity; scoring unchanged) | — |
| issue_key | `findings.evidence.v5_issue_key` (new JSON key) | as is | every imported finding carries it |
| rule_code, detail, http_status, element type, location | `findings.evidence` (`v5_rule`, `detail`, `status`, `component`) | existing [V] | — |
| page_url, subject_url/found_url, anchor_or_alt_text | `findings.page_url`, `findings.subject`, `fixes.subject` | existing | — |

---

## 7. Fix and verification history mapping

Applied **after** all audits of a project are imported (oldest first), so the run-to-run lifecycle (found → fixed
pending check → verified, regressions) is rebuilt by QC6's own rules first. QC5's human decisions are laid on top.

| QC5 source | Unified destination | Transformation | Conflict rule |
|---|---|---|---|
| `on_page_issue_status` (project_id, issue_key, status, note, last_job_id, updated_at) | `fixes.status` + one `fix_events` row (`kind='status'`, `actor_id NULL`, `run_id` = the run of `last_job_id`, `detail = {imported_from:'QC V5', v5_status, v5_issue_key, note}`, `created_at = updated_at`) | issue_key → finding (`evidence.v5_issue_key`) → fix. OPEN → open · IN_PROGRESS → in_progress · RESOLVED → fixed_pending_check · VERIFIED → verified · DISMISSED → wont_fix | Applied only if the fix has **no QC6 human event** (`fix_events` with `actor_id` not null) after its import; otherwise recorded as an `imported_from` comment only. VERIFIED is applied only if the fix has no finding in a **later** imported run (otherwise QC6's regression stands) |
| note | `fix_events` `kind='comment'`, `detail.text` | as is (text, length-capped like other comments) | — |
| `remediations` (status, review_notes, priority, priority_rationale) | `fix_events` `kind='comment'` on the fix(es) whose rule + target match (`category` + `target_url`) | NEEDS_REVIEW / OPEN → comment only; IN_PROGRESS / RESOLVED / DISMISSED → as above for status, same conflict rule; P1–P4 kept as text in the comment (the live priority is WP-9's read-time value) | unmatched remediations listed in the import report |
| Several rows map to one fix (QC5 page-level keys → a template-level fix) | one status | the **most recent** `updated_at` wins; the others become comments | count in the report |

Idempotency without a schema change: each imported event carries `detail.v5_import_key` = `sha256(source file id |
table | key)`. The importer checks for it under the **existing per-site fix lock** before inserting.

---

## 8. Duplicate detection and conflict resolution

| Case | Detection | Resolution |
|---|---|---|
| 8.1 Same QC5 audit imported twice | `runs.options.v5_job` for the site [V existing] | skip, report "already imported as check #N" |
| 8.2 Same job id in two QC5 files | job id + different file checksum | refuse that job and report it. The user chooses with `--job` |
| 8.3 Two QC5 installations auditing the same domain | different job ids, same site | both imported, ordered by `created_at`; the lifecycle builds across them |
| 8.4 G-A / G-B audits (no issues table) | pre-flight sees no `on_page_issues` | **Default: import pages, links, images and scores; issues only from `12_issues.csv`** if its reports folder (S3) is provided. The CSV has the same columns as the table [V packager streams the table to 12] for G-C. For G-A/G-B the CSV column set is **[NV]** until a real file is seen. Without S3, the run is marked `summary.issues_unavailable = true` and does **not** take part in fix verification |
| 8.5 A QC5 problem also found by a later QC6 check | same `fix_key` | one fix, findings from both runs (normal lifecycle) |
| 8.6 Site ambiguity | §4 | refuse |
| 8.7 Imported run would be the "previous check" for link reuse | `runs.options ? 'v5_job'` | **excluded from `reuse.previous_run`** (fixes I-4) |
| 8.8 Imported VERIFIED vs later QC6 finding | finding in a later run | QC6 regression wins (§7) |

---

## 9. Report and export mapping

| QC5 | Unified | How |
|---|---|---|
| Built ZIP in `reports/onpage/<job>/` (18 files + manifest + trust gate) | `reports` row: `kind = 'v5_package'`, `path` = a copy under `<data>/runs/<run>/reports/`, `detail = {imported_from, sha256, files}` | copied, checksum verified. All existing queries filter `kind = 'package'` [V], so this kind doesn't disturb rebuilds or retention. The Reports screen (WP-10) lists it as "QC5 report (original)" |
| — | rebuilt QC6 package for the imported check | possible after I-2 (working file exists): the normal "rebuild" builds a QC6 package with the V5 layout from the copied tables |
| `12_issues.csv` | import source for G-A/G-B (§8.4) | read only |
| `sitemap_profiles.json` | `sites.settings.sitemap_profiles` (D4, WP-2) | fields: name, inputs, selected_sitemaps, include, exclude, max_pages → WP-2's profile shape; `updated_at` kept |
| Sitemap import snapshots `imports/smi_*.json` | not imported | re-discovered on the next run (QC5 does the same) |
| Classic Excel / classic jobs | not imported (D7) | the QC5 file and folders stay as the archive; the inventory reports their counts |
| Exports for the **unified** reports | unchanged QC6 writers | formula-injection guard on every writer; WP-10 adds one test across all exports |

### 9.1 PR #72 → WP-10 (kept as the starting point, **not merged**) [V state, 20 Dec]

* State: open, `feature/qc6-u-reports-screen` @ `45abb5b`, 1 commit, 59 behind `main` (now 60 with `e0d122a`), CI
  green on its old base, `dirty`.
* Conflicts (dry run, throwaway worktree, removed): `web/src/main.tsx` (pre-R1 menu, route map), `web/src/styles/app.css`
  (both append), `tests/test_e2e_ui.py` + `tests/test_e2e_signin.py` (same animation-wait helper), `web/dist/*`.
* Plan (in U6, after approval): merge `main` into the PR branch (no rebase, no force-push); "Reports" goes into R1's
  **Act & share** group; keep both CSS blocks; combine the helper (main's "time-based animations only" filter + #72's
  time cap); rebuild `dist`; restyle `Reports.tsx` with R1 primitives; R1 shell test lists `reports`.
* Data model impact: **none**. Its endpoint reads `runs` + `reports` (`kind = 'package'`). WP-10b extends the `can` flags
  and lists `v5_package`, `executive` and `technical` kinds (WP-11). Still no schema change.

---

## 10. Missing or incompatible fields

| Field / gap | Effect | Handling |
|---|---|---|
| Page HTML (QC5 never stored it) | no inspector HTML, layout templates, SEO-1 elements, render diff | URL-pattern templates [V existing]; screens say "not available for imported checks" |
| `checked_at` in validation cache | `reuse.seed` would fail | imported runs excluded from reuse (§8.7) |
| QC6-only engine columns (crawl_depth, discovery_source, discovered_from, dedup_key, canonical_href …) | NULL in imported working files | readers already treat missing columns as empty [V `_has_col`] |
| Severity scale (QC5 HIGH/MEDIUM/LOW/INFO vs QC6 critical/high/medium/low) | — | severity comes from the V6 rule (§6); QC5's kept in evidence |
| `qcv5-health-1.0` vs `qcv6-health-2.0` | different numbers on the same data | both kept, labelled (D3) |
| Issue identity (page \| rule \| subject hash) vs `fix_key` | not 1:1 (page-level vs template-level) | `v5_issue_key` in evidence; §7 "most recent wins" |
| G-A/G-B issues not in the database | §8.4 | CSV or "issues unavailable" |
| Remediation priority (stored) vs WP-9 (computed) | — | stored value kept as comment text |
| Users / owners | QC5 has no user model | `actor_id NULL`, `detail.imported_from` |
| Timestamps without zone | — | treated as UTC (QC5 writes UTC `Z` strings [V `daemon.py`/`checker.py` `utcnow()`]) |

---

## 11. Data validation and integrity checks

Run by the importer and written to `runs.summary.import_report` (per run) and a run-independent JSON report file.

1. **Source untouched:** SHA-256 of the QC5 file (and `-wal`) before and after. They must be equal. It is opened via
   `sqlite_ro.ro_uri` (read-only, immutable) [V existing]. [V-syn: equal]
2. **Counts per table** for the job: working-file rows = source rows; `pages` = source_pages; link/image facts =
   relationships.
3. **Issues:** issues = findings + duplicates dropped + excluded; `unmapped_v5_codes == {}`.
4. **Lifecycle:** status rows = applied + recorded-as-comment + unmatched (listed); same for remediations.
5. **Score evidence:** `summary.v5_score.score` = source to 0.01.
6. **Trust gate** carried or explicitly "NOT VERIFIED".
7. **Referential:** every finding's fix belongs to the site; every imported run belongs to the matched site; no
   orphan `fix_events`.
8. **Idempotency:** a second import of the same file writes nothing (counts identical, no new events).
9. **Scoring unchanged for live checks:** the 10K digests (findings `e0926b88`, fixes `995dca02`, score `4d98a755`
   [from SEO-1d]) are recomputed on a database **without** imports and must match. Imports never change the score formula.

---

## 12. Migration ordering and dependencies

Per QC5 installation, after approval and with backups (§13):

```
0  inventory   import_v5 inventory <db> [--v5-data] [--reports]   read-only: generation, tables, counts, projects (fixes I-1)
1  plan        import_v5 plan …  --site / --create-site           read-only: project → site, jobs to import / skip, conflicts
2  backup      pg_dump of the CrawlPulse database; copy of the QC5 file + folders (checksums recorded)
3  sites       (only if --create-site) create missing sites through QC6's normal path
4  runs        per site, audits oldest first:
               4a run row → 4b working file (coverage.db copy) → 4c pages → 4d facts → 4e issues → findings/fixes
               (existing lifecycle per run) → 4f score snapshot → 4g v5_package report row
5  lifecycle   QC5 statuses, notes and remediations (§7), newest wins, under the per-site fix lock
6  profiles    sitemap_profiles.json → sites.settings (WP-2 must exist first)
7  validate    §11 checks; report
```

Code dependencies (U3): I-1 inventory/plan → I-2 working file → I-3 lifecycle/remediation/score → I-4 reuse guard →
rollback script → tests. Step 6 depends on WP-2 (U4).

---

## 13. Rollback and recovery

* **Before:** `pg_dump -Fc` of the CrawlPulse database and a checksummed copy of the QC5 inputs. This is the
  last-resort restore.
* **Targeted rollback (script, dry run by default, `--apply` to act), like `scripts/phase2_identity_rollback.py`:**
  1. Runs with `options.imported_from = 'QC V5'` (optionally limited to one site / one QC5 file): delete them, which
     cascades to findings, score_snapshots, reports, run_events [V FKs `ON DELETE CASCADE`], and remove
     `<data>/runs/<id>/`.
  2. Fixes left with **no findings** whose `first_seen_run` was an imported run: delete (cascades fix_events). Fixes
     that also have findings from live QC6 checks stay, and `first_seen_run` becomes NULL (`ON DELETE SET NULL` [V]).
  3. Remaining `fix_events` with `detail.imported_from = 'QC V5'`: delete. A fix whose status was set by an imported
     event and has no later event is returned to the status QC6's own lifecycle gives it (recomputed from findings).
  4. `sites.settings.sitemap_profiles` entries with `imported_from`: remove.
  5. Sites created by `--create-site` and now empty: listed; deleted only with `--delete-created-sites`.
* **Partial failure:** each audit imports in its own transaction for the Postgres part; on error the run is marked
  `failed` with the error [V existing] and its working-file folder removed. Re-running continues with the next audit
  (8.1 skips finished ones).
* **Recovery check:** after rollback, the counts in §11.2–4 return to the pre-import snapshot taken in step 1.

### Proposed schema changes (all optional, none needed for the import)

| # | Change | Why | When | Forward | Rollback | Data compatibility |
|---|---|---|---|---|---|---|
| **SC-1** | `ALTER TABLE visits ADD COLUMN IF NOT EXISTS network JSONB NOT NULL DEFAULT '[]'::jsonb` | WP-5 needs typed failed-request records (method, URL, status, resource type). `visits.console` holds ≤20 error **strings** [V `visit.py`]; packing structured data into it would change that column's meaning | U5, separate approval | migration `033_visit_network.sql` (constant default: no table rewrite on PG 16) | `ALTER TABLE visits DROP COLUMN network` | existing rows get `[]`; no reader changes |
| **SC-2** | `CREATE INDEX CONCURRENTLY fix_events_recent ON fix_events (created_at DESC)` | WP-1 "recent activity" across a site. Only if the measured p95 at 10K × 5 checks exceeds the screen budget; otherwise not added | U4, only if measured | migration with `CREATE INDEX IF NOT EXISTS` | `DROP INDEX fix_events_recent` | index only |

No other schema change is proposed. Specifically **not** changed: `sites`, `runs`, `pages`, `findings`, `fixes`,
`fix_events` columns, `score_snapshots`, `reports`, the score formula.

---

## 14. Data preservation guarantees

1. The QC5 database and folders are **never written** (read-only URI, checksum proof per import).
2. Nothing in CrawlPulse is deleted or overwritten by an import. Imports only add rows, files and events, and change a
   fix's status only under §7's rule. Every imported item is tagged `imported_from = 'QC V5'`.
3. Live QC6 data, scores and lifecycle are unchanged unless a QC5 human decision applies to the same fix and no QC6
   human has touched it since.
4. Every QC5 audit row, page, link, image, issue, status, note, remediation and score in a G-C database is carried or
   explicitly listed as not carried (classic tables, by D7), with counts.
5. The QC5 repository and installations stay as they are until U8 acceptance (D7).

---

## 15. D12: QC5 inventory checklist (awaiting your files or output)

Per installation:

| # | Provide | How |
|---|---|---|
| S1 | `audit_cache.db` (+ `-wal`, `-shm` if present) | copy while QC5 is stopped |
| S2 | `data/onpage/` (or `QC_ONPAGE_DATA_DIR`) | folder copy |
| S3 | `reports/onpage/` (or `QC_ONPAGE_REPORTS_DIR`) | needed for G-A/G-B issues and original ZIPs |
| S4 | QC5 `.env` | for `python -m qc6.admin import-v5-config` (rates, timeouts) |
| S5 | QC5 version: `git rev-parse HEAD` in the QC5 folder | decides the generation |
| S6 | Which CrawlPulse site each QC5 domain belongs to | identity (§4) |

**First step, no files leave your machine:**

```bash
python -m qc6.import_v5 list path/to/audit_cache.db
```

Read-only (it opens the file through `ro_uri`, writes nothing, needs no Postgres) [V]. It prints one line per audit:
job id, status, pages, issues, created, name. Example on the synthetic database [V-syn]:

```
onpage_synth01           COMPLETED         3 pages       30 issues  2026-12-20T07:47  synthetic fixture
```

**If it fails with `no such table: on_page_issues`** (a G-A/G-B database, I-1 [V]), use this read-only fallback
instead. It prints the tables with row counts and the audits:

```bash
python - path/to/audit_cache.db <<'EOF'
import sqlite3, sys
c = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
    print(t, c.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0])
for r in c.execute("SELECT job_id, status, source_pages_total, created_at, name FROM on_page_audit_jobs ORDER BY created_at"):
    print(*r)
EOF
```

Until that output arrives, every mapping in §5–§9 is **verified for QC5 `4b28bad` only** (schema code + the
synthetic run). Real volumes, generations and lifecycle content are **[NV]**. No import will be run without approval.

---

## 16. Expected storage and performance impact

| Item | Basis | Estimate |
|---|---|---|
| Postgres per imported 10K-page audit | measured on a QC6 10K check: findings 73 MB, pages 42 MB, fixes 7.4 MB, fix_events 1.6 MB (156,827 findings, 10,000 pages, 10,197 fixes) [V `b10k_main_1`, synthetic site] | **≈ 125 MB**, scaling with issues per page [NV for real QC5 sites] |
| Working file per imported 10K audit | QC6 10K check: `coverage.db` 280 MB in a 505 MB run folder (which includes HTML archive and QC6-only tables) [V bench data] | **≤ 280 MB** (QC5 rows only, no HTML archive); subject to the existing retention policy, which keeps full data for the last 5 checks per site |
| Original QC5 ZIP copy | size of S3 | as provided |
| Import time | existing post-crawl analysis at 10K ≈ 35 s at 5K / scales ~linearly [P, QC6 gap matrix]; working-file copy is a sequential `INSERT … SELECT` | **≈ 1–2 min per 10K audit** [NV]; measured in U3 on a 10K synthetic QC5 audit (cap 10K) |
| Live checks | imports don't run during crawls; per-site fix lock serialises with that site's checks only [V existing lock] | no effect on crawl throughput; the same site's analysis may wait for an import |
| Screens | imported runs are ordinary runs | no change in query plans; SC-2 only if measured |

---

## 17. What U3 would implement after approval (for reference)

WP-14 (I-1 … I-4, §5–§13, rollback script, tests on synthetic G-A/G-B/G-C fixtures, idempotency and checksum tests),
then WP-3 and the WP-9 API, per U1 §9. **No schema migration in U3.** SC-1 and SC-2 come back for approval in U5 / U4
if needed.

## 18. Decisions requested

| # | Decision | Recommendation |
|---|---|---|
| U2-1 | Approve this design (no schema change for the import) | Yes |
| U2-2 | Import incomplete QC5 audits (PARTIAL/INTERRUPTED…) as non-verifying checks, or skip them | Skip by default, with an opt-in flag |
| U2-3 | G-A/G-B issues from `12_issues.csv` when S3 is provided | Yes; mark "issues unavailable" otherwise |
| U2-4 | Lifecycle conflict rule (§7: QC6 human decisions win; newest QC5 status otherwise) | Yes |
| U2-5 | SC-1 (`visits.network`) in principle, for U5 | Decide in U5 |
| U2-6 | SC-2 index only if measured | Yes |

---

## 19. Changes found while implementing WP-14 (U3)

Found against fixtures written by QC5 itself (`tests/fixtures/v5/regenerate.py`: QC5 `63af5a0`, `753f100`, `4b28bad`
auditing a synthetic site). Each change is narrower or safer than the design above. None changes the schema.

| § | Design said | Implemented | Why (evidence) |
|---|---|---|---|
| 7 | QC5 VERIFIED → `verified` | VERIFIED **never moves a fix**. If QC6 hasn't verified the fix, a note says QC5 did | In QC6 only a check can verify (`fixes.can_move` refuses `verified` from a person). QC5 sets VERIFIED itself (`issue_store.apply_lifecycle`), and QC6 rebuilds that lifecycle from the same audits |
| 7 | A status row applies to its fix | Applied only when the fix covers **that one page** (page or subject scope, or a page-type fix of one page). Otherwise it becomes a note | On the fixture, QC5 DISMISSED on `b.html`'s thin content would have set a page-type fix covering 3 pages to won't-fix |
| 7 | Notes → comments | QC5's **own** lifecycle notes ("Regression: detected again in …", "Not detected in …") are not imported as notes | QC5 writes them over the person's note (seen on the fixture); QC6 rebuilds the same lifecycle |
| 7 | Remediations matched to on-page audits | QC5 remediations belong to **classic Link Auditor jobs** (`POST /api/jobs/{id}/remediations/generate` requires a `jobs` row). They're matched by target URL to the site's fixes about that URL | QC5 `4b28bad` `api/server.py` |
| 8.4 | G-A/G-B: import pages and links; issues from `12_issues.csv` | G-A/G-B audits are **listed and refused** by `import` (no run row, no files). CSV import waits for decision U2-3 | Importing pages without issues would make the check verify every open fix (nothing found = fixed) |
| 11.1 | The source is opened read-only | Opened `immutable` unless it has a non-empty `-wal` | `mode=ro` alone on a WAL-mode database creates empty `-wal`/`-shm` files next to it (seen on the fixture) |
| 13 | Rollback script | **Not in WP-14**: it deletes data, so it comes with its own approval | Approval limits |
