# CrawlPulse UI/UX revamp — Phase UI-0: audit, screen inventory and redesign plan

| | |
|---|---|
| Status | **UI-0 only. No application code changed.** Awaiting owner approval before UI-1. |
| Baseline | `main` @ `62d94a20b6f11a5fc9c1d6b5f8a3dc5ec4207320` (verified 2026-12-20, nothing newer) |
| Branch | `design/ui-0-revamp` (local, not pushed) — adds this file and `DESIGN.md` only |
| Builds on | R0 audit (`docs/revamp/R0_PRODUCT_ARCHITECTURE_AUDIT.md`), R1 design system (`docs/revamp/DESIGN_SYSTEM.md`) |
| Evidence | The app was run with the repo's own seeded E2E fixture (`tests/test_e2e_ui.py`: one workspace, one fixture site, one completed check with visits and journeys). **31 routes** were captured at **1440 × 900 light, 1440 × 900 dark and 390 × 844 phone** (93 screenshots). Each capture recorded sideways overflow, console errors, page height, control counts, inline-style counts and axe serious/critical violations (desktop). The capture harness and results are local in scratch (`ui0_capture/`); they are not committed. |

---

## 1. Complete screen inventory

**Shell.**
- `web/src/main.tsx`: hash router; every screen is `#/<view>?params`.
- Side rail with 6 groups, a top app bar with breadcrumbs, a phone top bar plus a bottom tab bar.
- Quick-jump palette (Ctrl K and `/`).
- Theme picker (System/Light/Dark), Keep-screen-awake switch, and "Clear all data…" in the rail footer.
- Local sign-in gate (`Root`): SignIn / ResetPassword / VerifySignup.

| # | Route | View file (lines) | Nav label / h1 | What it does (verified in the running app) | API used | Data-table pattern | States seen |
|---|---|---|---|---|---|---|---|
| 1 | `#/sites` | Sites.tsx (116) | Sites / Sites | List of sites, add site | sites, createSite | `DataTable` ✓ | data, empty |
| 2 | `#/site?id=&tab=overview\|history\|settings\|danger` | Site.tsx (123) | — / host | Site overview, check history, site settings, danger zone (delete with confirm) | site, runs, updateSite, deleteSite | `DataTable` ✓ | data |
| 3 | `#/today` | Today.tsx (141) | Command Center / "Hello, Asha" | 5 KPIs, Needs you (assign), Worth doing first, fixes-over-checks chart, What we checked | today, insights, assign | cards | data |
| 4 | `#/insights` | Insights.tsx (398) | Health & trends / "Insights" | Health over time, fix flow, score breakdown by dimension (qcv6-health-2.0), backlog, time to verify, page types, **vitals by page type**, visits, crawl minutes by run, owners; download report | insights | 4 raw tables | data, one-check empty trend |
| 5 | `#/start` (default route) | Start.tsx (559) | New check / "Check a website" | Sitemap / one page / several pages / upload file; URL lists, jobs, results | 18 endpoints | 3 raw tables | data, empty |
| 6 | `#/live?run=` | Live.tsx (241) | Live crawl / "Check of …" | Progress, pause / resume / cancel, visitors | run, stream, pause… | 2 raw tables | completed run |
| 7 | `#/queue?run=` | Queue.tsx (102) | Crawl queue | Jobs by status, retry | lists, job | raw table + pager | data |
| 8 | `#/schedules` | Schedules.tsx (254) | Schedules | Repeat checks, alerts | schedules CRUD | cards | empty |
| 9 | `#/fixes?view=&layout=list\|board&fix=` | Fixes.tsx (403) | Problems | Problems inbox, list/board, filters by SEO element/status, drawer with evidence, history, assign, ticket | fixes, fix, fixEvents… | raw table | data (56 problems) |
| 10 | `#/tickets?view=&t=` | Tickets.tsx (158) | Tickets | Tickets to raise / raised, template | tickets… | list | data |
| 11 | `#/pages?tab=pages\|structure\|segments\|compare` | Pages.tsx (551) + CrawlDiagram, LinkTopology3D (lazy) | All pages | URL explorer with 10 filters, structure diagram / 3D map, segments, compare two checks; CSV, XML sitemap, report | pages, compare… | 6 raw tables | data |
| 12 | `#/page?url=` | Page.tsx (121) + PageSeo (304), PageTools (67), SpotCheck, Snippets, Inspector (252) | — / path | Page detail: 12 SEO elements, vitals, HTML inspector, spot check, snippets | page, pageSeo, inspect | 1 raw table | data |
| 13 | `#/seo?run=` | SeoReport.tsx (163) | SEO report | 12 elements × 5 states, top problems, PDF / technical PDF / Excel | seoReport… | 2 raw tables | data |
| 14 | `#/links?d=links\|images\|anchors&f=` | Links.tsx (138) | Links & images / "Links" or "Images" | Every link placement (All / Broken / Redirects / Other sites / Nofollow), images, anchor text; CSV | links, images, anchors | 3 raw tables + pager | data |
| 15 | `#/journeys?run=` | Journeys.tsx (138) | Journeys | Recorded user journeys, steps, screenshots | journeys… | raw table | empty |
| 16 | `#/logs` | Logs.tsx (162) | Log files | Server log upload, bot hits, crawl budget | logs… | 3 raw tables | empty |
| 17 | `#/growth?tab=` | Growth.tsx (211) + GscOverview (276), GscQueries (132), GscUrls (195) | Search growth / "Growth" | Search Console overview, queries, URLs, opportunities | growth… | 12 raw tables | data (no GSC) |
| 18 | `#/email` | Mail.tsx (128) | Email summary | SMTP settings, send summary | mail… | form | form |
| 19 | `#/data` | Data.tsx (156) | Data explorer | Read-only SQL on the check's SQLite, ready-made views, CSV | dataSchema, dataQuery | raw table | data |
| 20 | `#/custom?tab=search\|extract\|js` | CustomSearch.tsx (100) + Extract (124) | Custom search | Text/regex search, extraction, custom JS | custom… | raw table | form |
| 21 | `#/connections` | Connections.tsx (170) | Connections | AI providers, PageSpeed, feeds, CLI/MCP info | connections… | 2 raw tables | data |
| 22 | `#/settings` | Settings.tsx (205) | Settings | Site, discovery, speed and limits, Search Console, server options | settings, runtimeConfig | form | data |
| 23 | `#/account` (local sign-in only) | Account.tsx (253) | Your account | Password, two-factor, recovery codes, sign out | auth… | form | — (not captured: fixture runs dev mode) |
| 24 | `#/design` | DesignSystem.tsx (103) | Design system | Living component reference | — | `DataTable` ✓ | data |
| 25 | Sign-in, reset, verify | Account.tsx, SiteLogin.tsx (66) | — | Local sign-in gate; staging-site login recorder | auth | form | covered by `test_e2e_signin.py` |

**Totals:**
- 24 routed screens (plus 3 sign-in screens), 36 view files, 9.3K lines of TSX, 1,273 lines of CSS.
- 167 API routes are used through `web/src/api.ts` (555 lines).

**Mapping the brief's modules to what exists.** Nothing is removed. Every existing route keeps its address.

| Brief module | Existing screens | Gap (backend), documented, not simulated |
|---|---|---|
| A Command Center | `today` (+ insight summary) | — |
| B Projects & Sites | `sites`, `site` (overview / history / settings / danger) | none; canonical host identity unchanged |
| C Crawl Management | `start`, `live`, `queue`, `schedules` | no sitemap profiles (not implemented; not invented) |
| D Crawl Explorer | `pages` (+ structure, segments) and `page` | — |
| E SEO Intelligence | `insights` (score by dimension) + `seo` | — |
| F Page SEO Explorer | `page` (PageSeo) | — |
| G Link Intelligence | `links` (links, anchors) | — |
| H Image Audit | `links?d=images` + page `images_alt` | no image dimensions in the API → not shown |
| I Issues & Fixes | `fixes`, `tickets` | — |
| J Performance Intelligence | **no dedicated screen.** The data exists: `insights.vitals` (LCP/CLS/INP/TTFB by page type and device, from real visits), `insights.crawl.pages_by_run` (pages and minutes per check), `page` vitals, `url_status.response_time_ms` (Data explorer) | no per-URL performance history endpoint; no resource-usage metrics → not shown |
| K Reports & Exports | per-check downloads (SEO PDF / technical PDF / Excel / ZIP / CSV) spread over `seo`, `insights`, `pages`, `links`, the download menu | **no cross-check report library endpoint.** A library can be built from `runs` + `GET /runs/{id}/reports` (one call per check, existing endpoints) |
| L History & Comparison | `site?tab=history`, `pages?tab=compare`, `/seo/history`, `/seo/compare` | — |
| M Settings & Operations | `settings`, `connections`, `email`, `account`, `design`; worker status via `/api/v2/worker` (shown as a banner today) | no notification API → no bell |
| (not in the brief, kept) | `journeys`, `logs`, `growth`, `data`, `custom` | — |

---

## 2. Current UI problems (verified)

Severity: **P1** fix in the revamp core · **P2** important · **P3** polish.

| # | Problem | Evidence | Sev |
|---|---|---|---|
| U1 | **The design system is barely adopted.** Only 3 of 36 view files (Sites, Site, DesignSystem) use `PageHeader` / `Panel` / `DataTable`. The rest use ~50 hand-written `<table>`s and ~400 inline `style={{}}` objects. | Code count. In the DOM: Links 139 inline-styled elements, Settings 80, Page 25, Insights 24. | P1 |
| U2 | **Navigation label ≠ screen title.** Command Center → "Hello, Asha"; Health & trends → "Insights"; Links & images → "Links" / "Images"; Search growth → "Growth"; site detail h1 is the bare host. | Captures | P1 |
| U3 | **Brand inconsistency.** The rail says "QC V6 · Site quality"; the document title says "CrawlPulse QC V6"; the brief's product name is CrawlPulse. | Captures | P2 |
| U4 | **Problems list doesn't scale.** It fetches `limit=100` (board 500) with no pager, so a site with more than 100 open problems silently shows the first 100. The desktop page is 4,815 px tall with 56 problems (15,171 px on a phone). Status shows two stacked pills ("Open" + "Fail"); the owner column is a bare "?" icon. | `Fixes.tsx:21`, captures | P1 |
| U5 | **Every screen loads at start-up.** One JS chunk of 848 KB (255 KB gzip); only the 3D map is lazy. | `web/dist/assets` | P1 |
| U6 | **No shared data cache.** `useLoad` keys every query with `useId()` plus `fn.toString()`, so two components asking for the same data never share a React Query cache entry. React Query is installed but not used as intended. | `ui.tsx:147-161` | P2 |
| U7 | **Settings: the floating "No changes" save bar covers form labels** while scrolling (it hides "…network error"). | `desk_settings` capture | P2 |
| U8 | **Console error on every desktop screen.** The Google Fonts preconnect/fetch is blocked by the app's own CSP (`connect-src 'self'`). The fonts are also an external dependency for a local, privacy-sensitive tool (and fail offline). | Capture console log, `web/index.html:7-9` | P2 |
| U9 | **axe serious:** `nested-interactive` on Data explorer (insert buttons inside interactive tree items). Every other captured route has 0 serious/critical violations in both themes. | axe | P2 |
| U10 | **Phone: site tabs are cut off** ("Danger zon"), with no scroll affordance. | `phone_site` capture | P2 |
| U11 | **Command Center hierarchy is flat.** Five equal KPI tiles; with one check, the "Fixes over the last checks" chart draws a single bar the width of the panel; "Worth doing first" leaves a large empty area. | `desk_today` capture | P2 |
| U12 | **Five different filter layouts:** Pages (10 selects in a 6-column grid), Problems (segmented + 2 selects + search, wrapping to 2 rows), Links (segmented + search), Growth, Logs. | Captures | P2 |
| U13 | **Shell controls in the wrong place.** The theme picker sits at the bottom of the rail; **"Clear all data…" (destructive, global) sits in the rail footer next to it**; there is no site switcher in the top bar (only on the Sites screen); the sidebar can't be collapsed by the user (it auto-collapses only at 901–1200 px). | Captures, `main.tsx` | P2 |
| U14 | **Score breakdown is hard to read.** "Links 25% · score 0 · points lost 150.0 (floored at 0)" with a long list of costliest fixes per row. Correct, but dense, and nothing visually ties a dimension to its weight. | `desk_insights` | P3 |
| U15 | **Two animation libraries declared:** gsap (used by `motion.ts`) and `motion` (declared in `package.json`, never imported). | grep | P3 |
| U16 | **Inconsistent download controls:** buttons, links and a dropdown menu for the same kind of action across SEO report, Pages, Links and Insights. | Captures | P3 |

**What already works and must be kept:**
- No sideways overflow on any of the 93 captures.
- Reduced-motion support.
- Responsive cards on phones (`DataTable` / `.rt`).
- AA contrast in both themes (axe clean except U9).
- Keyboard palette; drawers with a focus trap.
- Status shown with word + shape.
- "Show as table" on charts.
- The E2E guards: 12 px text minimum, 24 px targets, widths 320–1366.

---

## 3. Proposed visual direction

**"Signal".** This is an evolution of R1's "Survey instrument", not a replacement (`DESIGN.md` §1):
- cooler neutral ground;
- one sans (Instrument Sans) plus one mono (JetBrains Mono), both self-hosted;
- teal signal colour and amber marker kept, since both are already contrast-validated;
- tighter radii;
- borders instead of shadows;
- tables as the main surface, with KPI strips instead of card grids;
- 120–200 ms state transitions only.

Rationale:
- It answers the brief (premium, precise, data-dense, no generic-AI look).
- It keeps every validated colour and every E2E guard.
- It avoids a costly re-theme of reports, which share the severity colours.

Before/after references:
- **Before:** the 93 captures (contact sheet attached to the UI-0 report).
- **After:** the shell and two reference screens (Command Center, Problems) will be built first in UI-1 and captured at the same three viewports, for sign-off before the remaining screens move.

---

## 4. Design system specification

See **`DESIGN.md`**. It covers:
- tokens: colour, typography, spacing, radius, elevation, motion, density, focus;
- icon conventions;
- 22 components with contracts (✓ extend R1 / ＋ new);
- shell layout;
- data-visualisation rules;
- accessibility rules;
- performance budgets.

---

## 5. Screen-by-screen redesign plan

Every screen gets: `PageHeader` (h1 = nav label) · `FilterBar` where it filters · `DataTable` for every list · `EmptyState`/`Skeleton`/`ErrorBox` · no inline styles. Below are the screen-specific changes. Nothing below adds an API call that doesn't exist.

| Screen | Plan |
|---|---|
| **Shell** | Collapsible sidebar (240/72, remembered, tooltips); regrouped navigation (DESIGN §4), same addresses; top bar with site switcher, breadcrumbs, search (palette), theme menu, account menu (local mode); "Clear all data" moves to Settings → Danger zone; brand "CrawlPulse"; mobile drawer + existing tab bar. |
| **Command Center** (`today`) | h1 "Command Center" with the greeting as the description. KPI strip with Health 0–100 as the emphasised figure and the five dimension scores beside it, in the fixed weight order. Data: `insights.score` (`explain`), already loaded. Then Needs you, Latest check status (from `runs`), Worth doing first, and the fixes trend: a chart only with ≥ 2 checks, otherwise the sentence. Quick actions: Check the site now / Check pages (existing). |
| **Sites / Site** | Search, sort and filter on the existing table (client-side; sites are few). Health indicator column. Site tabs scroll on phones (U10). Danger zone keeps the typed confirmation. |
| **New check / Live / Queue / Schedules** | New check: one stepper-free form per input type, validation inline; jobs list in `DataTable`. Live: progress header (pages done / total, rate, elapsed), pause/resume/cancel with confirm on cancel, failure state with the reason the API gives. Queue: `DataTable` + pager (exists). Schedules: `DataTable` + drawer form. |
| **All pages** (`pages`) | `FilterBar`: search + Answer / Indexability / Page type inline, the other 7 filters under "More filters", active chips. Server-paged `DataTable` (the API already pages). Structure, Segments and Compare stay as tabs. The 3D map stays lazy. |
| **Page detail** | Two-column on desktop: left the 12 SEO elements as an accordion with status badges, right a sticky summary (status, indexability, canonical, vitals). Inspector, spot check and snippets as tabs. |
| **SEO health** (`insights`) + **SEO report** | Score panel: five dimension rows with weight, score bar (0–100), points lost, top 3 costliest fixes, "+ N more" expanding. Same numbers, no recomputation. SEO report: the element × state matrix as a proper stacked bar per element with a legend; downloads grouped in one "Download" menu (same endpoints). |
| **Links** / **Images** | Separate nav entries pointing at the existing `links` and `links?d=images` addresses. `SegmentedControl` for All/Broken/Redirects/Other sites/Nofollow with counts; status as `HttpStatus`; server pagination (exists: `offset`/`limit`); CSV unchanged. Images: missing/empty alt filters only where the API supports them, otherwise documented. |
| **Problems** (`fixes`) | One combined status badge; owner shown as avatar + name or "Unassigned"; **pagination** (U4): client-side pages of 50 over the fetched set, plus a visible "showing the first 100 — narrow the filter" notice when the API cap is hit (raising the API limit is a backend change → D-UI-6). Board unchanged. Drawer unchanged in content. |
| **Tickets** | `DataTable` + drawer. Template editing unchanged. |
| **Performance** (new screen, `#/performance`) | Built only from existing data: vitals by page type and device (`insights.vitals`, with its evidence badge), crawl pages and minutes per check (`insights.crawl.pages_by_run`), visit outcomes (`insights.visits`), and links to page-level vitals. No resource-usage or per-URL history (gap). |
| **Reports** (new screen, `#/reports`) | Library of checks for the current site: per check (from `runs`) the available downloads (`GET /runs/{id}/reports`, `report.zip`, SEO PDF / Excel). Status, type and date come from the API. Generation is triggered with the existing `POST /runs/{id}/reports`. One request per visible check; paged by 10 checks. |
| **History & comparison** | Nav entry "History" → `site?id=…&tab=history` (existing). Compare stays under All pages → Compare checks, linked from History. |
| **Journeys, Log files, Search growth, Data explorer, Custom search** | Same treatment (header, filter bar, tables). Data explorer fixes the nested-interactive tree (U9). |
| **Settings, Connections, Email, Account** | Forms at 880 px width in sections with an in-page section nav. The save bar stops overlapping content (U7) by becoming a sticky footer inside the form column. Danger zone (Clear all data) moves here. No secret value is ever displayed (the API already returns `*_set` booleans). |
| **Design system** | Rebuilt as the living reference for every component in DESIGN §3. |

---

## 6. Component reuse strategy

1. **Extend, don't fork.** R1 components keep their class names (`.btn`, `.panel`, `.table-wrap`, `.pill`), so un-migrated screens keep looking right while others move.
2. **Token aliases.** New semantic names with R1 names aliased. Old aliases are removed only in UI-5, after a grep shows no users.
3. **Migration order per screen:**
   - `PageHeader`;
   - `DataTable` replaces hand tables (≈50 → 0);
   - `FilterBar` / `SegmentedControl`;
   - inline styles → props/utilities (≈400 → 0, enforced by a lint-style test that fails on new `style={{` in `views/`, with an allowlist for computed geometry such as chart bars);
   - state components.
4. **Data hook.** `useLoad` gets a stable key (endpoint name + arguments) instead of `useId()`, keeping its signature, so screens don't change and identical requests share the React Query cache. This is a frontend-only change.
5. **Lazy routes.** Each view becomes `React.lazy`, with the shell, Start and Command Center in the first chunk.

---

## 7. Technical impact

| Area | Impact |
|---|---|
| Backend / API / DB / crawler / scoring / fix identity | **None.** No API contract change. Two backend gaps are documented (report-library endpoint, raising the Problems limit) and are not implemented without approval. |
| Frontend files | `main.tsx` (shell), `styles/*.css`, `components/ui/*` (+ ~10 new components), every `views/*.tsx` (presentation only), `ui.tsx` (`useLoad` key, Icon map), two new views (`Performance.tsx`, `Reports.tsx`) |
| Static assets | Self-hosted fonts (≈150 KB woff2, 2 families × 3–4 weights), `web/index.html` (drop Google Fonts links), CSP `font-src` and `style-src` become `'self'` only (a header change in `qc6/api/app.py`; done in UI-1) |
| Dependencies | **None added.** Optional removal of the unused `motion` package (D-UI-4). |
| `web/dist` | Rebuilt and committed at the end of each phase (as the repo does today) |
| Routes | All existing `#/view` addresses kept. Two added (`#/performance`, `#/reports`). Nav labels change. |

---

## 8. Test and acceptance plan

**Kept green on every phase PR:**
- vitest (26 today);
- `tsc`;
- `vite build`;
- the full backend suite;
- the browser E2E suite (`test_e2e_*`: shell, responsive 320–1366, axe light and dark, signin, sites, fix counts, SEO acceptance/status/report, spider UI).

**Added:**

| Test | What it checks |
|---|---|
| Route audit (extends this UI-0 harness) | Every route at 1440 / 1024 / 768 / 390 / 360 in light and dark: renders an h1 equal to its nav label; no overflow; no console errors; axe 0 serious/critical; screenshot stored as an artefact |
| Dead-control check | Every visible `button` / `[role=button]` / `a[href]` in `main` either has a handler or a real href (scripted click on each in a sandboxed run, asserting a navigation, dialog, network request or state change) |
| Interaction tests (vitest + Testing Library) | Sidebar collapse persists; site switcher; theme persists (`qc6-theme`); `FilterBar` URL sync and clear; `SegmentedControl` / `Tabs` keyboard; `DataTable` sort, paging and density; `Dialog` focus trap; `Problems` pagination and cap notice |
| No-inline-style test | `views/` contains no new `style={{` outside the allowlist |
| Bundle budget | Initial JS gzip ≤ 150 KB (fails the build check above it) |
| Visual regression | Captures of the reference screens compared against approved baselines (pixel diff threshold) |
| Performance | Problems and Pages with 10,000 rows (benchmark cap) render the first page in < 200 ms in the E2E fixture |

Acceptance follows the brief §14: no removed tests, and every screen inspected visually at desktop and phone sizes.

---

## 9. Estimated implementation phases

| Phase | Scope | Size | Depends on |
|---|---|---|---|
| UI-1 | Tokens (aliases), self-hosted fonts, new components, shell (sidebar, top bar, mobile), `useLoad` key, lazy routes, route-audit harness. Reference screens Command Center + Problems for sign-off. | L | approval of this plan |
| UI-2 | Command Center (final), Sites/Site, New check, Live, Queue, Schedules, All pages, Page detail, SEO health, SEO report | L | UI-1 sign-off |
| UI-3 | Links, Images, Problems (final), Tickets, Performance (new) | M | UI-2 |
| UI-4 | Reports (new), History, Compare, Settings, Connections, Email, Account, Journeys, Log files, Search growth, Data explorer, Custom search, Design system | L | UI-3 |
| UI-5 | Full route audit, interaction and dead-control tests, responsive, axe, visual baselines, bundle and table performance, alias removal, dist rebuild | M | UI-4 |

Each phase is one branch and PR, merged only with approval. The SEC-1 units stay separate PRs; SEC-1E touches no frontend file.

---

## 10. Risks and owner decisions

**Risks:**

| Risk | Mitigation |
|---|---|
| A large diff across every view hides a behaviour change | Presentation-only rule; E2E suite unchanged; one phase per PR; screens migrate one by one behind the alias tokens |
| E2E selectors depend on current class names and texts | R1 class names kept; where labels change (h1 = nav label), the E2E assertions are updated in the same PR and the change is listed in the PR description. No test is deleted. |
| Report colours drift from the app | Severity tokens are unchanged |
| Performance screen read as "complete" performance monitoring | It shows only crawl-visit vitals with their evidence badge and states what is not measured |
| Problems over 100 | Cap notice now; backend paging needs approval (D-UI-6) |

**Owner decisions:**

| ID | Decision | Recommendation |
|---|---|---|
| D-UI-1 | Evolve R1 ("Signal", keep teal and amber and validated colours) vs a new colour identity | Evolve |
| D-UI-2 | Retire the Bricolage Grotesque display face; one sans + one mono | Yes |
| D-UI-3 | Self-host fonts (static files; removes the Google Fonts request and the CSP console error) | Yes |
| D-UI-4 | Remove the unused `motion` npm dependency (a dependency change) | Yes, in UI-1 |
| D-UI-5 | New navigation grouping and labels (addresses unchanged), including separate Links / Images entries and two new screens: Performance, Reports | Yes |
| D-UI-6 | Problems: keep the API cap at 100 with a visible notice (frontend only), or approve a backend `offset` parameter | Notice now; backend paging as a separate approved change |
| D-UI-7 | Move "Clear all data…" from the global sidebar to Settings → Danger zone | Yes |
| D-UI-8 | Order relative to SEC-1: run UI-1 in parallel with SEC-1C/1A/1D (no shared files), or after SEC-1 completes | Parallel. SEC-1 touches only backend files. |
