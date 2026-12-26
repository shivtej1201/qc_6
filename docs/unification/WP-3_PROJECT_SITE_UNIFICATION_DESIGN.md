# WP-3: Unified Projects & Websites (design and audit)

Status: **DESIGN APPROVED by the owner (20 Dec 2026), with the recommended answers to W3-0 to W3-7. Implemented on branch
`feature/qc6-wp3-sites` (not merged); see §6 for what was built and where it differs from this design.**
Original submission: 20 Dec 2026.
Baseline: CrawlPulse `main` = `e0d122a`. QC5 reference `4b28bad`. WP-14 = PR #83 (open, **not merged**).
Evidence tags: **[V]** verified in code at that commit (file:line), **[NV]** assumption or needs data.

Boundary: no application code, no migrations, no QC5 data, no scoring or crawler change, no merge, no deploy.

> **Numbering note (decision W3-0).** In U1 §9, *WP-3* is "access diagnostics for blocked / failed checks" (M3), and
> project/site management is module **M2**, whose sitemap part is **WP-2**. This document covers the scope you set
> for WP-3: one project/site experience. It proposes renaming U1's access-diagnostics package **WP-3b**, keeping its
> content unchanged, and taking WP-2's sitemap picker as a later step on the screen designed here.

---

## 1. Current state: findings

### 1.1 QC6 / CrawlPulse [V `e0d122a`]

| Area | What exists | Evidence |
|---|---|---|
| Identity | `sites (workspace_id, primary_host) UNIQUE`, `name`, `base_url`, `settings JSONB`, `access_token` | `qc6/db/migrations/001_init.sql:19-29` |
| Create (explicit) | `POST /api/v2/sites` `{name, base_url, settings}`. **No UI consumer**: `api.createSite` exists (`web/src/api.ts:315`) but no view calls it. Used by tests (`tests/test_indexability.py:228`) | `qc6/api/app.py:319` |
| Create (implicit) | **The real path.** New check (sitemap / URL / sheet) finds or creates the site from the address's host: `jobs.site_for_host` | `qc6/jobs.py:33-46` |
| List | `GET /api/v2/sites` → `{sites:[…]}` (secrets masked by `public_site`) | `qc6/api/app.py:312`, `:245-265` |
| Read / edit | `GET /api/v2/sites/{id}`; `PATCH /api/v2/sites/{id}` with 32 validated optional fields (speed, preset, scope, staging, login, schedule, alerts, custom search / extraction / JS, segments, GSC/GA4 …) | `qc6/api/app.py:334-509` |
| Edit UI | Site settings live in **Settings** (`web/src/views/Settings.tsx`), plus feature screens that patch their own piece (Extract, Custom search, Snippets, Site login, Pages segments, Growth) | `grep api.patchSite web/src` |
| Delete | `DELETE /api/v2/sites/{id}` (owner, type the name, refused while a check runs). UI: a button **inside a check's card on New check** | `qc6/api/app.py:2000`, `web/src/views/Start.tsx:341-353`, `qc6/deletion.py:107` |
| Which site am I on | **No site list or switcher.** The current site is the site of the check opened last (`"Showing <host>"`), held in local storage | `web/src/main.tsx:117-120,158,181`, `web/src/store.ts:31` |
| Crawl history | `GET /api/v2/sites/{id}/runs` exists; "Your checks" on New check lists URL lists across all sites | `qc6/api/app.py:1174`, `Start.tsx:146` |
| Start a crawl | From New check (list → Start crawling), from Schedules, or `POST /api/v2/sites/{id}/runs` | `Start.tsx:213`, `app.py:1082` |
| Navigation | R1 menu has no Projects entry; U1 §1 reserves "Projects" for a WP | `web/src/main.tsx:59-79` |

**Defects found (all [V]):**

| # | Defect | Effect |
|---|---|---|
| F1 | **Two duplicate rules.** `site_for_host` treats `www.x` and `x` as the same site. `POST /sites` relies only on the exact-host UNIQUE | `POST /sites` with `x` while `www.x` exists creates a **second site** for the same website |
| F2 | `services.create_site` computes a host with the port, then stores `u.hostname` without it (`services.py:82-88`) | Two sites on the same host with different ports collide with a raw 409. Low impact |
| F3 | Unique violation reported by matching the text "unique" in the exception (`app.py:327-329`) | Works, but no pointer to the existing site |
| F4 | Delete sits on a check's card; there is no place to see all sites, their last check or their settings together | Users can't manage sites as a list |
| F5 | `site_for_host` accepts `localhost` and dotless hosts only as `localhost`; `create_site` accepts any hostname | Different validation per path |

### 1.2 QC5 [V `4b28bad`]

QC5 has **no project entity**. A "project" is the audit's `--primary-domain` (`issue_status.project_id`, `scores.project_id`). What a person manages in QC5:

| QC5 capability | Routes | Preserve? |
|---|---|---|
| Start an on-page audit (sitemap, URL list, upload) with presets and an estimate | `POST /api/on-page/audits`, `/audits/upload`, `GET /api/on-page/presets`, `/estimate` | Already in QC6 (New check, presets, estimate) |
| Sitemap discover / preview / pick | `POST /api/on-page/sitemaps/discover`, `GET …/{import_id}`, `POST …/preview` | **WP-2** (U1 §2), shown on this screen |
| Saved sitemap profiles; run a profile | `GET/POST/PUT/DELETE /api/on-page/sitemap-profiles`, `POST …/{id}/run` | **WP-2**, stored in `sites.settings.sitemap_profiles` (D4) |
| Audit list per domain | `GET /api/on-page/audits` | Crawl history on the site page (this WP) |
| Classic upload jobs | `/api/upload`, `/api/jobs/*` | Out of scope (D7: QC5 classic stays archived) |

No QC5 capability is removed by this design.

---

## 2. Unified workflow

**One identity:** a site = `(workspace, primary host)`, where `www.` and the bare host are the **same site** (F1 rule
applied everywhere). QC5 "projects" map to it via `v5_source.host_key` (already used by WP-14).

**One navigation entry:** **Sites** at the top of the R1 menu (Overview group), replacing the "Showing <host>" text.

```
Sites (list)  ──►  Site page  ──►  Start a check (New check, prefilled)  ──►  Live  ──►  check results
   │  add site       │  Overview: health, last check, open problems, schedule
   │  search, sort   │  History: every check of the site (status, pages, score, report)
   │                 │  Settings: the existing Settings groups for this site (moved, unchanged)
   │                 │  Danger zone: delete (owner, type the name)
   └─ duplicate? ──► "example.com is already set up as www.example.com" + Open it
```

| Flow | Behaviour |
|---|---|
| Create | Sites → Add site: address (required), name (defaults to host). Validates scheme http/https, a real host, the SSRF rules a check would apply; normalises `www.`. Duplicate → **409 with the existing site's id**; the form offers "Open it". New check keeps creating sites implicitly with the **same** function |
| Edit | Site page → Settings: today's Settings groups, same fields, same `PATCH` |
| View / manage | Sites list: host, name, last check (status, date, score), open problems, schedule, created. Search by host/name. Empty state: "Add a site, or start a check from a sitemap" |
| Validate | Same validators as today (`patch_site`), plus address validation on create; errors as `application/problem+json` shown inline (`aria-invalid`, R1 `.field`) |
| Start a crawl | Site page → "Start a check" opens New check with the site's address/sitemap prefilled; the existing start path, no new one |
| History | `GET /sites/{id}/runs` rendered on the site page, newest first, links to each check |
| Duplicates / conflicts | One rule (`same_site(host_a, host_b)`); creating or importing a twin → 409 + pointer. Existing twin pairs (created before the fix) are **listed, never merged automatically** (decision W3-3) |
| Preserve data | No table change; existing sites keep their id, settings and history. QC5 data arrives only through WP-14 into an existing site |
| Errors | Loading, empty, not found (stale local site id → falls back to the list), forbidden (viewer: read-only controls), conflict (twin, check running on delete) |

---

## 3. Data and API assessment

**Tables used:** `sites`, `runs`, `fixes` (open count), `check_schedules` (next run), `reports` (latest package). No new table.

**Schema change: none needed.** The www/bare rule is enforced in code. A functional unique index on the bare host
would also enforce it in the database, but existing twin pairs would make it fail to build; it is listed as
decision W3-3, not proposed.

| Endpoint | Change | Compatibility |
|---|---|---|
| `GET /api/v2/sites` | Add per site: `last_check {id, status, finished_at, score}`, `open_fixes`, `next_check_at`. Optional `q`, `sort` | Additive; existing callers ignore new keys |
| `POST /api/v2/sites` | Same body. Uses the shared `same_site` rule; 409 body adds `existing_site_id`; port handled consistently (F2) | Status codes unchanged (201/400/409) |
| `GET/PATCH /api/v2/sites/{id}` | Unchanged | — |
| `GET /api/v2/sites/{id}/runs` | Unchanged for now (see the limit note in WP-9 §6) | — |
| `DELETE /api/v2/sites/{id}` | Unchanged | — |
| `GET /api/v2/sites/duplicates` (new, read-only, owner) | Lists existing twin pairs so an owner can decide (W3-3) | New |

**QC5 → QC6 mapping:** QC5 project id (primary domain) → `sites` row by `host_key` (WP-14, U2 §4). QC5 sitemap
profiles → `sites.settings.sitemap_profiles` (D4, WP-2). No other QC5 project fields exist.

**Migration / rollback risk:** none for data (no migration). Code rollback = revert the commit; the API changes are additive.

---

## 4. Implementation plan (for approval; not started)

### 4.1 Backend

| File | Change |
|---|---|
| `qc6/site_identity.py` (new) | `normalise_address(url) -> (base_url, host)`, `same_site(a, b)`, `find_site(pool, ws, host)`: the one rule, used by both create paths |
| `qc6/services.py` | `create_site` uses `normalise_address` + `find_site`; raises `Duplicate(existing_id)` |
| `qc6/jobs.py` | `site_for_host` calls `find_site` / `create_site` (behaviour unchanged for www/bare) |
| `qc6/api/app.py` | `POST /sites`: 409 with `existing_site_id`; `GET /sites`: summary fields + `q`/`sort`; new `GET /sites/duplicates` |
| `qc6/repo/*` | One query for the list summary (LATERAL join on latest run / open fixes / schedule): no N+1 |

### 4.2 Frontend (R1 design system, responsive)

| File | Change |
|---|---|
| `web/src/views/Sites.tsx` (new) | List + add-site form + empty state; table on desktop, cards ≤ 640 px |
| `web/src/views/Site.tsx` (new) | Tabs Overview · History · Settings · Danger zone; Settings tab **reuses** the existing Settings group component |
| `web/src/views/Settings.tsx` | Split site groups (moved under Site) from server/workspace groups (stay in Settings) |
| `web/src/views/Start.tsx` | Remove the "Delete <host>…" button from the check card (moves to Danger zone); accept `?site=` prefill |
| `web/src/main.tsx` | `["sites", …, "Sites", …]` first in Overview; route `site`; crumbs `Sites › <host> › tab`; "Showing <host>" becomes a link to the site |
| `web/src/api.ts` | `sites({q, sort})`, typed summary fields, `siteDuplicates()` |
| `web/dist` | Rebuilt |

### 4.3 Tests

| Kind | Tests |
|---|---|
| Unit | `same_site` / `normalise_address` table: www/bare, ports, case, IDN, trailing paths, bad schemes, IPs |
| API | create → 201; twin (`x` vs `www.x`) → 409 + `existing_site_id`; New check with a twin reuses the site; list summary fields and `q`; viewer can't create/delete; duplicates listing |
| Regression | existing `test_api`, `test_jobs`, `test_indexability`, `test_site_checks`, delete tests unchanged and passing |
| E2E (Playwright, existing harness) | Sites → add → duplicate message → open site → settings save → start check prefilled → history shows the run; axe clean light/dark at 375 and 1280 px; keyboard path |
| Cross-platform | No path or OS code touched; CI Linux + macOS |

### 4.4 Dependency order

WP-14 merged (not required for code, required for QC5 project mapping) → backend identity + API → frontend Sites/Site → move delete + settings → E2E → WP-2 sitemap picker on the Site page.

### 4.5 Acceptance criteria

1. One Sites entry in the menu; no other screen creates, lists or deletes sites except New check's implicit create, which uses the same rule.
2. `www.x` and `x` can't become two sites through any path (API, New check, WP-14 import).
3. All existing sites, settings and checks appear unchanged; ids unchanged.
4. Starting a check from a site page uses the existing start path; schedules unchanged.
5. Full suite passes with PostgreSQL; no skipped tests without a stated reason; E2E + axe clean.
6. No schema change, no scoring or crawler change.

### 4.6 Regression risks

| Risk | Mitigation |
|---|---|
| Moving Settings groups breaks feature screens that patch the site | Same `PATCH`, same component; E2E on each settings group |
| Users rely on "the last opened check's site" | Kept as the default site; Sites adds explicit choice |
| Stricter create rule refuses a request that worked before (`x` beside `www.x`) | Intended (F1); 409 names the site to open |
| List summary query slow with many sites | One LATERAL query, existing indexes `runs_site_created`; measured in tests with 200 sites |

---

## 5. Decisions requiring owner approval

| # | Decision | Recommendation |
|---|---|---|
| W3-0 | Use "WP-3" for this scope; rename U1's access diagnostics to WP-3b | Yes |
| W3-1 | Name and place of the entry: **Sites**, first in Overview | Yes |
| W3-2 | `www.` and bare host are one site on every path (also for `POST /sites`) | Yes |
| W3-3 | Existing twin pairs: list them for owners, never merge automatically; a database-level unique rule only after they're resolved (separate approval) | Yes |
| W3-4 | Move site deletion from the check card to the site's Danger zone | Yes |
| W3-5 | Split Settings into Site settings (on the site page) and Server/workspace settings (stay in Settings) | Yes |
| W3-6 | Do WP-2's sitemap picker and profiles on the Site page after this WP | Yes |
| W3-7 | Implementation starts only after WP-14 (#83) is merged | Your call; code doesn't depend on it |

---

## 6. Implementation record (branch `feature/qc6-wp3-sites`, base `main` = `ca1e7d8`)

Commits: `143429e` (backend: one rule for site identity, list, duplicates), `1c598e0` (frontend: Sites, Site page,
menu, delete moved, `web/dist`) and `0b5b9c5` (frontend unit tests; one "Sites" heading while loading). Branch head
`0b5b9c5`, pushed, not merged. No schema change, no migration, no scoring or crawler change.

Verification on `0b5b9c5` (clean tree, PostgreSQL 16): full suite **1,821 passed, 0 failed, 0 skipped** in 21:37;
Vitest 26 passed (8 new); `tsc --noEmit` + `vite build` clean. An earlier full run on `1c598e0` had 1 failure (two
"Sites" headings for a moment while the list loaded), fixed in `0b5b9c5`.

| Design item | Built | Evidence |
|---|---|---|
| One identity rule (W3-2) | `qc6/site_identity.py`: `bare`, `same_site`, `normalise_address`, `find_site`, a per-workspace advisory lock, `duplicates` | `tests/test_sites_wp3.py` (unit tables + API) |
| Both create paths use it | `services.create_site` raises `Duplicate(existing site)`; `jobs.site_for_host` uses `find_site` then `create_site` | `test_new_check_path_uses_the_same_rule`, `test_concurrent_twins_make_one_site` (6 concurrent twins → 1 site) |
| 409 with a pointer (F3) | `POST /sites` twin → 409 `existing_site_id`, `existing_host`; bad port → 400 (was a 500) | `test_create_and_twin_refused_with_pointer`, `test_create_validation_and_roles` |
| List summary, `q`, `sort` | `GET /sites?q=&sort=name|host|last_check|created`, `next_check_at`; one statement (LATERAL) | `test_list_search_sort_and_next_check` |
| Twins listed, never merged (W3-3) | `GET /sites/duplicates`, owners only, read only; notice on Sites | `test_duplicates_listing_owner_only_and_read_only`, E2E |
| Sites entry first in Overview (W3-1) | `web/src/views/Sites.tsx`, `main.tsx` | `test_e2e_sites.py`, `test_e2e_shell.py` |
| Site page (Overview, History, Settings, Danger zone) | `web/src/views/Site.tsx`; Settings tab = the same `SiteSettings` component and PATCH | E2E: keyboard through tabs, settings save, axe light/dark, 375 px |
| Delete moved (W3-4) | check card now links "Manage or delete <host>…" to the Danger zone | E2E delete path |
| Start a check prefilled | `#/start?sitemap=` | E2E |

**Differences from the design (for review):**

1. **List fields already existed.** `GET /sites` already returned `score`, `last_run` and `open_fixes` (§3 said "add"); only
   `next_check_at`, `q` and `sort` were added. Default order (by name) is unchanged.
2. **No SSRF check when a site is added.** Adding a site fetches nothing; every check still applies the SSRF guard before
   it fetches. A DNS lookup at create time would refuse offline and local sites that work today. Owner may decide otherwise.
3. **W3-5 done in part.** The site settings are on the Site page's Settings tab *and* still on Settings (one component,
   one PATCH), so existing paths, saved links and tests keep working. Removing them from Settings is a later, separate step.
4. **Existing twin pairs:** `find_site` prefers the exact host, then the oldest. Before WP-3, New check took the oldest twin
   whatever was typed. This only matters for twin pairs made before WP-3 (listed for owners).
5. **History** still shows the 50 most recent checks (`GET /sites/{id}/runs` unchanged; paging is in WP-9 §3.3). The page says so.
6. **Accessibility fix found by the E2E test:** replaying the page animation on a tab change hid the view for a moment
   and dropped keyboard focus; the animation now runs once per site load.
7. **Existing test changed (new behaviour, not weaker):** `test_e2e_shell` now expects the Sites entry in the menu and the
   site breadcrumb to link to `#/site?id=…` instead of `#/today`.
