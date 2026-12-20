# U1 — CrawlPulse Unified Architecture and Feature Mapping

Status: **DRAFT FOR APPROVAL.** Design only: no code, schema or dependency changes.
Inputs: the approved U0 audit (`QC5_QC6_UNIFICATION_AUDIT.md`) and decisions D1–D12 (approved 20 Dec 2026).
Baseline: QC6 after the SEO stack (#78–#81) and R1 merges (D11).

Evidence tags: **[V]** verified while writing this document · **[P]** reported earlier · **[NV]** not verified.

---

## 1. Principles (from the brief and the approved decisions)

1. **One application.** CrawlPulse = the QC6 code base (D1): one FastAPI app (`qc6.api.app`), one worker set, one React
   SPA, one `/api/v2` contract, PostgreSQL + per-run SQLite working files.
2. **One engine.** The QC5-derived engine already inside QC6 (`engine/qcv5`) is the only crawler, parser, rule and
   sitemap implementation. No QC5 module is imported at run time. QC5 code is *read* and re-implemented where needed.
3. **One issue model.** QC6 `fixes` / `findings` / `fix_events`. QC5 issues reach it only through the importer.
4. **Score unchanged.** `qcv6-health-2.0` and its weights stay as they are. Nothing in U3–U6 feeds a new input into the
   score. Priority/effort (D6) is display and sort only.
5. **Nothing is deleted before U8.** QC5 stays as it is (D2: no repair commit on QC5 `main`) until acceptance, then is
   archived read-only (D7).
6. **Package names stay** (`qc6`, `engine/qcv5`) (D10). "CrawlPulse" is the product name in the UI, docs and startup
   banner.

---

## 2. Module map: 14 product modules → code

For each module: what already exists in QC6 [V: route list and views read on `2386281`], what QC5 contributes, and the
work package (WP) that closes the gap. WPs are scheduled in §5.

### M1 Command Center
* Exists: view `Today` (R1 label "Command Center"), `Insights`; API `GET /sites/{id}/today`, `GET /sites/{id}/insights`.
* QC5: in-run insights (projection vs target, WAF events, budget share).
* Gaps: the dashboard metrics in the R2 brief (six dimension scores, crawl accounting, previous-crawl comparison,
  recent activity). They are the R2 plan, folded in here as **WP-1**.

### M2 Projects & Websites
* Exists: `sites` (UNIQUE `workspace_id, primary_host`), `GET/POST/PATCH/DELETE /sites`, `Start`, `Settings`,
  `GET /sites/{id}/access`, `presets`.
* QC5: sitemap tree with per-file health, choose sitemaps, include/exclude, page cap, preview, saved profiles (D4: stored
  in site settings).
* Gaps: **WP-2** sitemap picker + profiles; project list with health / last and previous check (R2).

### M3 Crawl Management
* Exists: `POST /sites/{id}/runs`, `checks/urls`, `checks/upload`, `runs/{id}/pause|resume|stop|retry`, `queue`,
  schedules, `Live`, `Queue`, `Schedules`, `SiteLogin`, `presets.estimate` (pre-launch duration) [V].
* QC5: 403 diagnostics (code in `engine/qcv5/crawler/diagnostics_403.py`, **no caller in `qc6/`** [V]); bulk status-only
  check at 125K (QC6 URL lists cover the intake; whether the scale matches is [NV]).
* Gaps: **WP-3** access diagnostics on a failed or blocked check; **WP-4** verify URL lists at 10K (benchmark cap) and
  document the 125K QC5 figure as [P] only.

### M4 Crawl Explorer
* Exists: `Pages`, `Page`, `Inspector`, `CrawlDiagram`; `GET /sites/{id}/pages|page|inspect|inventory|structure|crawl-graph`,
  `runs/{id}/explore`.
* QC5: Page & API response capture (D5: fold into journeys/visits).
* Gaps: **WP-5** (optional, after D5 detail): record failed XHR/fetch responses during visits and show them on the page
  detail. Uses the existing visit pipeline; no new browser engine.

### M5 SEO Intelligence
* Exists: `Growth`, GSC views, SEO report (`/runs/{id}/seo/*`, `/sites/{id}/seo/history|compare`), briefs,
  opportunities.
* QC5: integrations catalogue. **API exists** (`GET /integrations`, `POST /integrations/{id}/run`) and the client has
  `api.integrations()` / `api.runIntegration()`, but **no screen calls them** [V].
* Gaps: **WP-6** an "SEO toolkit" panel (AI-crawler access, security headers, structured data, PageSpeed, Wayback,
  Google update timeline, IndexNow, Bing) with R1 primitives, on an existing route (no new backend).

### M6 Technical SEO Audit
* Exists: `Fixes` filtered by dimension, `Insights` dimensions; 135 rules + 6 SEO-1 rules.
* Gaps: a per-dimension view (QC6 gap matrix: "category-wise analysis screen missing" [P]). **WP-7**, built on existing
  `insights` and `fixes` filters.

### M7 Page SEO Explorer
* Exists: `PageSeo` (SEO-1b), `GET /sites/{id}/page/seo`. No gap.

### M8 Link Intelligence
* Exists: `Links` (links dataset), `LinkTopology3D`, anchors, facts. No gap.

### M9 Image Audit
* Exists: `Links` (`?d=images`; filters broken / missing alt / external [V]).
* QC5: an "empty alt" filter (shown in QC6's table, not filterable).
* Gaps: **WP-8** empty-alt filter (facts query + one option).

### M10 Issues & Fixes
* Exists: `Fixes`, `Tickets`; `GET /sites/{id}/fixes`, `GET/PATCH /fixes/{id}`, AI drafts, recheck, impact, tickets.
* QC5: P1–P4 priority (severity + pages affected + confidence + business multiplier).
* Gaps: **WP-9** priority and effort computed at read time (D6), shown and sortable, documented formula, **never** in the
  score.

### M11 Performance Intelligence
* Exists: Insights performance dimension, journeys, visits, web-vitals, PageSpeed. No QC5 gap.

### M12 Reports & Exports
* Exists: executive report (`/sites/{id}/report.{fmt}`), package ZIP with the V5 layout and trust gate, workbook,
  one-sheet export, management workbook, SEO report, CSV feeds.
* Gaps (from QC6's own gap matrix [P]): one Reports screen instead of links scattered across screens (**WP-10**);
  technical PDF and a stored, reproducible executive report per check (U6, **WP-11**); the `qcv6-health-1.0` label in
  `export.py` and `report.py` while the formula is `2.0` (**WP-12**, a label fix with no change to the score).

### M13 Crawl History & Comparison
* Exists: `compare`, `compare/pages`, `seo/compare`, runs list, timeline. No QC5 gap.
* Imported QC5 checks: show the V5 `qcv5-health-1.0` value as read-only evidence next to the V6 score (D3).

### M14 Settings & Local Operations
* Exists: `Settings`, `Connections`, `Account`, `Mail`, `Data`; `/metrics`, retention, server settings, workers.
* Gaps: **WP-13** `dev.sh` / `dev.ps1` with checks, migrations, start, health and stop (U7); a storage / diagnostics
  panel reading what `/metrics` already computes.

---

## 3. Authoritative implementation per overlapping capability

| Capability | Authoritative | Retired source (kept until U8) |
|---|---|---|
| Crawl, parse, validate, dedup, rate control | `engine/qcv5/crawler/*` in QC6 | QC5 `on_page_audit_engine.py`, `checker.py`, `daemon.py`, `link_validator.py` |
| Sitemap discovery | `engine/qcv5/crawler/sitemap_extractor.py` + `qc6/workers/runner.discover_urls` | QC5 `sitemap_config.py` (UX only is ported, WP-2) |
| URL normalisation | QC6 engine (fragment-only) | QC5 main normaliser |
| Rules | `qc6/domain/rules.py` + `v5_map.py` | QC5 `on_page_issue_rules.py`, `seo_audit.py` (as emitters inside the engine only) |
| Issue lifecycle | `qc6/domain/fixes.py` | QC5 `issue_store.py` lifecycle, `remediation_engine.py` |
| Score | `qc6/domain/score.py` `qcv6-health-2.0` | QC5 `qcv5-health-1.0` (historic value only, D3) |
| Reports | `qc6/report*.py`, `workbook.py`, `export.py`, `smt_report.py`, `report_package.py` | QC5 `report_generator.py`, classic console exports |
| AI | `qc6/ai.py` | QC5 `ai_provider.py` (its sanitising helpers are compared in WP-9) |
| API | `/api/v2` | QC5 `/api/*`, `/api/on-page/*` (D8: no compatibility layer unless you name an external consumer) |
| UI | React SPA + R1 | QC5 Command Center + classic console |
| Auth | `qc6/auth.py`, `local_auth.py` | QC5 reverse-proxy middleware |

---

## 4. Data flows (unchanged core, new edges marked ★)

```
Start / schedule / list ─▶ runs (Postgres) ─▶ worker ─▶ engine (per-run coverage.db) ─▶ analysis
                                                                     │
          sitemap profile ★ (site.settings.sitemap_profiles) ───────┘ (selected sitemaps, include/exclude, cap)

analysis ─▶ findings / fixes / fix_events / score_snapshots / reports ─▶ /api/v2 ─▶ SPA
                                    │
                    priority ★ computed at read (severity, pages, template reach) ─▶ Fixes list sort

QC5 audit_cache.db ─read-only─▶ import_v5 (extended ★: lifecycle, remediation notes, V5 score evidence,
                                 host match, schema pre-flight, rule aliases) ─▶ runs / fixes / fix_events
```

---

## 5. Work packages, phases and gates

| WP | Phase | Module | Change | Migration? | Gate |
|---|---|---|---|---|---|
| WP-0 | U3 prep | — | Baseline freeze after D11 merges: full suite, E2E, 10K four-round digests | no | report |
| WP-1 | U4 | M1, M2 | R2 dashboard + project list (real data; see R2 plan) | **[NV]**, expected no (U2 confirms) | U2 |
| WP-2 | U4 | M2 | Sitemap picker + profiles (site settings JSON) | no (D4) | — |
| WP-3 | U3 | M3 | Access diagnostics for blocked / failed checks (existing module) | no | — |
| WP-4 | U7 | M3 | URL lists measured at 10K | no | — |
| WP-5 | U5 | M4 | Failed XHR/fetch on visits (D5) | possibly (a column on `step_results` or JSON in an existing column) | U2 |
| WP-6 | U4 | M5 | SEO toolkit panel over the existing integrations API | no | — |
| WP-7 | U4 | M6 | Per-dimension audit view | no | — |
| WP-8 | U5 | M9 | Empty-alt filter | no | — |
| WP-9 | U3/U4 | M10 | Priority/effort computed at read (D6) | no | formula review |
| WP-10 | U6 | M12 | One Reports screen | no | — |
| WP-11 | U6 | M12 | Technical PDF; stored executive report per check | **likely** (a stored report row per run already exists in `reports`; U2 confirms) | U2 |
| WP-12 | U6 | M12 | `qcv6-health-1.0` → `2.0` label in exports | no | — |
| WP-13 | U7 | M14 | `dev.sh` / `dev.ps1`, health, stop, diagnostics | no | — |
| WP-14 | U2/U3 | import | Importer: host match + dry run (M5), schema pre-flight (M9), lifecycle + notes (M2/M3), V5 score evidence (D3, in `runs.summary`), rule aliases (M8), optional incomplete audits flagged (M1) | no (all in existing tables/JSON), **U2 verifies** | U2 |
| WP-15 | U7 | bench | WAF-edge simulator ported as a robustness scenario (tooling only) | no | — |

Order: U2 (database and migration design; it confirms that WP-1, WP-5, WP-11 and WP-14 need no migration, or proposes
one and stops) → U3 (backend: WP-3, WP-9, WP-14) → U4 (frontend: WP-1, 2, 6, 7, 9 UI) → U5 (WP-5, WP-8) → U6 (WP-10–12)
→ U7 (WP-4, 13, 15, performance) → U8 (acceptance).

---

## 6. Risks carried into U2

1. **No real QC5 database available** (D12 approved; awaiting copies or `python -m qc6.import_v5 list` output). U2 can
   design against fixtures, but migration acceptance needs real data.
2. **QC5 schema versions** differ by `ALTER`s at start. The importer pre-flight must report the version it sees.
3. **Windows**: neither repository has a Windows CI job. `dev.ps1` must be run on Windows by you or by an added CI job
   (adding a job is a CI change, not a dependency change).
4. **Spreadsheet in QC6's repo root (D9)**: approved as "confirm whether it may stay public". It is still in the
   repository. Removing it from history would need a force-push, which is not allowed, so the only option is deleting
   it going forward. Your answer is still needed.

---

## 7. Acceptance criteria for U1 itself

* Every QC5 capability in U0 §3 maps to exactly one module and either "keep", a WP, or "retire" (§2, §3). ✔
* No module has two implementations (§3). ✔
* Every WP states whether it may need a migration (§5). ✔
* The score is untouched by every WP (§1.4, WP-9). ✔
