# CrawlPulse QC V6 — Product revamp, Phase R0: product and architecture audit

**Read-only.** No code, branch or database was changed for this audit.

- Inspected: `main` @ `fa68b8f`, and the open SEO stack (#78 @ `4daffa9` → #79 @ `d8cc656` → SEO-1d @ `c99c01c`, unpushed SEO-1e test branch @ `2e66a6c`).
- Builds on the earlier read-only UI audit (Phase A, on `762b5e7`). Where the two differ, this document is newer.

Priority legend: **P0** critical (wrong data, data loss, security), **P1** high, **P2** medium, **P3** improvement.

---

## 1. Repository state (verified 2026-12-19)

| Item | State |
|---|---|
| `main` | `fa68b8f` (merge of #76, SEO-1b). SEO-1a and SEO-1b are merged. |
| Open PRs | **#78** SEO-1c.1 → `main` @ `4daffa9` · **#79** SEO-1c.2 → #78 @ `d8cc656` · **#72** U-Reports → `main` @ `45abb5b` (opened 2026-12-17, **conflicts with main**) |
| SEO-1d | branch `feature/qc6-seo1d-reporting` @ `c99c01c`, pushed, **no PR yet**; final revalidation running |
| SEO-1e | local test branch only (`2e66a6c`); blocked until SEO-1d passes acceptance |
| Open issues | #77 (SEO-1b extraction memory; not to be implemented without approval) |
| Stale remote branches | 70+ `claude/*` and `feature/*` branches already merged or superseded. Housekeeping only, not touched. |

**SEO acceptance status.**

| Phase | Status |
|---|---|
| SEO-1a, SEO-1b | merged and accepted |
| SEO-1c.1 | revalidated on `4daffa9`, all checks pass; awaiting owner approval |
| SEO-1c.2 | revalidation in progress |
| SEO-1d | revalidation in progress, then its final 10K benchmark |
| SEO-1e | not started |

**The SEO roadmap is not fully accepted.** Per the revamp brief, the revamp must not touch the SEO branches and needs its own branch off a verified base (decision D-R1 below).

## 2. Architecture as it is

| Layer | What exists | Size |
|---|---|---|
| API | FastAPI, one module `qc6/api/app.py` | 3,740 lines, 160 routes |
| Domain and services | `qc6/` | 127 Python modules, 29.4K lines; largest are `workers/coverage.py` 1,413, `domain/rules.py` 1,102 |
| Crawler / audit | V5 `OnPageAuditEngine` in `engine/` (11.4K lines), driven by `qc6/workers/*` through the worker registry (`workers` table, supervision, crash-safe resume) | |
| Data | PostgreSQL: 32 migrations, 46 tables (runs, pages, findings, fixes, fix_events, fix_remaps, score_snapshots, reports, schedules, search_*, journeys, log_*, …). Per-check SQLite WAL `coverage.db` (`qc_seo_elements`, `qc_seo_relations` on the SEO stack) | |
| Reports | `report_package.py` (ZIP), `workbook.py` (Excel), `export.py`, `smt_report.py`, PDF via Chromium (`report.to_pdf`), `report_cache.py` (single flight, bounded) | |
| Frontend | React 18.3, TS 5.6, Vite 5.4, react-router 6.28 (hash router), TanStack Query 5, Zustand 5, RHF 7.54, Zod 3.24, Tailwind 4 (theme and utilities layers only), motion, gsap, three.js (lazy), lucide | 33 views, 7.1K lines TSX; 1,364 lines hand-written CSS |
| Tests | 74 backend test files. Full suite **1,710 passed** on `4daffa9`. Browser E2E 25–26 (axe, overflow, 12 px / 24 px guards, light and dark, 320–1366 px). Mutation sets for SEO-1a/1b/1c/1d | |
| Startup | `start.sh` (macOS/Linux), `start.bat` (Windows), `start.command` (Finder); `Dockerfile`, `docker-compose.yml` | |

**Score (unchanged by the revamp):**
- `qcv6-health-2.0` has five dimensions: technical 0.35, links 0.25, content 0.20, performance 0.10, security 0.10 (`qc6/domain/score.py`).
- The Command Center's six scores (overall + 5) **already exist in the data**; no new scoring is needed.

**Multi-workspace.**
- The app already has workspaces, members, sign-up and 2FA (local sign-in mode).
- The brief forbids multi-tenancy, so the revamp keeps this as it is and doesn't extend it.

## 3. UI and route inventory

- 21 routed screens plus `seo` on the SEO stack (Phase A §4 has the full table).
- Navigation has two groups:
  - **URL QC:** New check, Problems, Tickets, Links & images, Data explorer, Custom search, Crawl queue, Schedules, Email summary.
  - **More tools**, collapsed: Today, Insights, Growth, All pages, Journeys, Live run, Log files, Connections, Settings.
- Page detail and Account are reached from inside screens.

**Design language worth keeping:**
- token set in CSS variables, light and dark;
- validated severity and chart colours, also used in reports;
- type pairing: Bricolage Grotesque, Instrument Sans, JetBrains Mono;
- the evidence-vs-verdict separation on Page SEO;
- tables that become lists on phones;
- quick-jump palette (`/`, Ctrl+K).

## 4. Proposed product areas mapped to existing APIs

- **R** = exists, redesign only.
- **U** = exists, needs UX work (merge, split, promote).
- **G** = real API gap (smallest new endpoint described).
- **SEO** = lands with the SEO stack.

| Area (brief §4) | Status | Existing source | Gap |
|---|---|---|---|
| A. Command Center | U | `/sites/{id}/today`, `/insights` (score + 5 dimensions + explain), `/runs/{id}`, `/runs/{id}/timeline`, `/sites/{id}/compare` | none for one site. Fixed / unresolved counts come from `fix_counts` (Phase 3.4). |
| B. Projects / Websites | U | `GET /sites`, `GET/PATCH /sites/{id}`, `/sites/{id}/runs` | **G1:** a site list with each site's latest-check health, page count and open fixes needs one query per site today (N+1). Smallest fix: one `GET /sites?summary=1` aggregate. |
| C. Crawl Explorer | R/U | `live` (`/runs/{id}`, `/timeline`, `/stream`), `queue` (`/runs/{id}/queue`, retry-failed), pause/resume/stop/retry, `/worker`, `/metrics`, run accounting (discovered / fetched / audited / failed / blocked, deepest depth) | **G2:** process memory/CPU per worker exists only in `/metrics` (Prometheus text) and benchmark logs. A JSON view needs a small read endpoint, or is shown as "not available". |
| D. SEO Intelligence | R + SEO | `/sites/{id}/page/seo` (cards, evidence, `relations`), Problems SEO filters, `/runs/{id}/seo/summary` (+ `?pages=` / `?issues=`), `/sites/{id}/seo/compare`, SEO PDFs and workbook | none once the SEO stack merges. Verified / extracted / estimated / missing / truncated evidence classes exist in the data (`EvidenceBadge`, `truncated`, `rule_newer`, NOT_TESTED reasons). |
| E. Issues / Problems | R/U | `/sites/{id}/fixes` (views, search, filters, paginated `limit` ≤ 500 / `offset`), `/fixes/{id}` (+ events, impact, AI, ticket, recheck), fix states incl. superseded and reopened | **G3:** server-side sort by first/last detected and bulk actions. Bulk = loop over the existing PATCH, no new semantics. |
| F. Page Explorer | R | `/sites/{id}/pages` (filters, sort, paging), `/sites/{id}/page`, `/page/seo`, `/compare/pages` | none |
| G. Link Intelligence | R/U | `/runs/{id}/anchors`, `/runs/{id}/facts/{dataset}`, `/sites/{id}/crawl-graph`, `/structure`, link rules in fixes, redirect facts | none: redirect chains / loops and orphans are existing datasets and rules, which need a screen |
| H. Performance Intelligence | U | visit measurements (lab), PSI lab + CrUX field (`qc6/evidence.py` labels FIELD / LAB), performance rules | **G4:** no site-level CWV rollup endpoint. INP exists only where CrUX provides it; QC's own browser can't measure INP (lab), so it must show "field only / not available". |
| I. Reports | U (+ #72) | `/runs/{id}/reports` (stored ZIP, build), `report.{fmt}`, `package.zip`, `report.zip`, workbook, non-domain xlsx, SEO PDFs/xlsx; `report_cache` | PR #72 already builds a Reports screen with history and "Preparing… N s". The revamp should build on it (decision D-R2). |
| J. Fix Management | U | the same fixes model: views needs / open / in-progress / verified / reopened / superseded, `fix_events` history, recheck = verification | none. **No second fix system.** |
| K. Settings | R/U | `PATCH /sites/{id}`, `/server-settings`, `/connections`, `/mail`, `/schedules`, `/sites/{id}/access`, `/worker` | **G5:** storage view (data dir size, per-check `coverage.db` sizes): small read endpoint, or omitted |
| (not in brief) Tickets, Journeys, Log files, Growth (Search Console), Email summary, Schedules, Data explorer, Custom search, Content briefs, AI drafts | must stay | existing routes | none are CRM or outreach. They need a home in the new IA ("Tools" / "Automation"); removing features isn't allowed. |

Every gap above is small and read-only. **None needs a migration.**

## 5. Findings

### P0: critical
None found. Specifically checked:
- auth on all 160 routes: 10 have no member dependency, by design. They are 8 `/auth/*` routes, the token-guarded CSV feed, and `/metrics`, which is local-only or token-protected.
- SSRF guards (`safe_net`; tests pass);
- formula injection in workbooks (escaped; mutation-tested);
- report cache staleness: fixed on SEO-1d with a fix-row digest in the key.

### P1: high

1. **Report export stalls the API (fixed on the SEO-1d branch, not on `main`).**
   - Workbook builds held the interpreter lock and froze other requests for up to 1.46 s at 10K pages.
   - The SEO-1d fix (bounded build, cached, yielding) cut the worst stall to 24 ms.
   - The same pattern exists in older exports on `main` (`workbook.py`, `export.py`, `report_package.py`) and needs the same measurement in R6.
2. **The first PDF in a process imports playwright on the event loop** (`report.to_pdf`), about 0.5–2 s stall once per process. Existing infrastructure; measured in SEO-1d.
3. **No shared component layer** (Phase A §6.1).
   - Buttons, inputs, tabs, tables and drawers are restyled per view (`.btn`, `.chip`, `.panel` class conventions).
   - This is the main source of inconsistency and the first thing R1 must fix.
4. **Navigation mixes daily work and occasional tools**, and hides the dashboard and the crawl monitor under "More tools". There's no project home; New check doubles as one.
5. **Dependency advisories** (separate assessment delivered):
   - vite 5.4.11 (dev server only; production serves the committed build);
   - react-router-dom 6.28 (client-side);
   - zod 3.24;
   - Pillow 12.3 (screenshot diffing only).
   - None is exploitable in the production path as deployed locally. Upgrades need owner approval.
6. **PR #72 conflicts with `main`** and overlaps the revamp's Reports workspace (D-R2).

### P2: medium
1. `app.py` is 3,740 lines with 160 routes. It's hard to review, and route modules would make the revamp's API gaps easier to add. A refactor is allowed only with measurable benefit. Proposal: split by router in R7/R8 behind identical OpenAPI output, or defer.
2. **No frontend component tests** (no vitest or testing-library). Every UI check is a full browser E2E (25+ tests, about 6 min). R1 should add a light component-test runner for primitives: a dev dependency, needs approval.
3. **Large tables aren't virtualized.**
   - Problems and Pages are paged server-side (≤ 500 rows), which is enough at 10K pages.
   - Virtualization only matters for the in-memory lists (link facts, anchors).
   - Measure before adding it.
4. **Overview screens load more than they show.** On SEO-1d the summary returned 4.2 MB of issues by default (fixed: 40 KB core, detail on request). Today/Insights payloads need the same check in R2.
5. **Design debt:**
   - `glass.css` (glassmorphism) and `corbel-theme.css` (a dev-only demo theme) ship in production;
   - the 3D link topology (three.js, lazy) is a feature, so keep it reachable but not prominent;
   - motion/gsap are used for view transitions: keep only where they give feedback.
6. **Theme:** it follows the OS, with `[data-theme]` support, but there's no visible persisted switch (the store has `toggleTheme`; the shell needs the control).
7. **Startup:** `start.sh`, `start.bat` and `start.command` exist, but nothing is called `dev.sh`/`dev.ps1` and there's no dependency doctor. PowerShell parity with bash is missing (`.bat` only).

### P3: improvement
1. Hash router (`#/view?params`): keep the addresses; saved links depend on them.
2. 70+ stale remote branches (housekeeping, owner's call).
3. A Tailwind 4 "theme + utilities only" setup next to hand-written CSS: pick one direction in R1. Proposed: tokens as CSS variables, exposed to `@theme`.
4. Page-level performance history exists in data but has no comparison view.

## 5a. Performance baseline (10K URLs, four alternating rounds, `main` medians)

These come from the SEO-1d benchmark (same machine, same 10K fixture site).

| Metric | `main` median |
|---|---|
| Check duration (whole check) | 936 s |
| Crawl (engine) | 871 s, 10,000/10,000 pages audited, 0 failed |
| Process CPU | 234 s |
| Process peak RSS | 762 MB (engine 351 MB) |
| `coverage.db` | 303.7 MB |
| Findings / fixes / score | 156,827 / 10,197 / 43.4 (identical digests across rounds) |
| Page SEO API p50 / p95 | 13.2 / 16.2 ms |
| Problems API p50 / p95 | 41.2 / 47.3 ms |
| Problems FAIL filter p50 / p95 | 66.9 / 124.2 ms |

The revamp's own baselines (dashboard load, project switch, report history, concurrent downloads) are recorded in R1 before any change, on the chosen base.

## 6. Figma

- The connected Figma account (re-checked today) has a **View** seat on all four of its Starter teams. A View seat can't create or edit design files.
- **Figma deliverables can't be produced** until an Editor seat is available.
- The design system will be delivered as code (tokens, primitives, a living component page) and documented. No Figma deliverable will be claimed.

## 7. Decisions needed before R1 (owner)

**D-R1: base branch for `feature/qc6-product-revamp`.**

- (a) **Recommended:** base on `main` now.
  - R1 (tokens, shell, primitives) and R2 (Command Center, Projects) barely touch the SEO screens.
  - The SEO stack merges into `main` when you approve it, and the revamp then takes `main` in with a merge, never a rebase.
  - R4 (SEO Intelligence) starts only after the SEO stack is on `main`.
- (b) Wait until the SEO stack is accepted and merged, then branch. This is safest, but nothing moves until you approve those merges.
- (c) Stack on the SEO-1e branch. This isn't recommended: it ties the revamp to unaccepted work, which the brief says to keep separate.

**D-R2: PR #72 (U-Reports).**
- It already does a large part of R6 (one Reports screen, history, "Preparing… N s"), but it conflicts with `main`.
- (a) **Recommended:** fold its screen into the revamp's R6. The revamp branch merges #72's head and resolves the conflicts there; #72 stays open for you to close.
- (b) You approve and merge #72 first, and the revamp builds on it.

**D-R3: prominence of the 3D link map and the glass theme.**
- **Recommended:** keep the 3D map reachable from Link Intelligence (not on a default screen).
- Retire `glass.css` and `corbel-theme.css` from production, after a visual diff.
- This removes no feature.

**D-R4: frontend component-test dev dependency (vitest + testing-library).** Recommended yes, dev-only. Without it, primitives are tested through browser E2E only.

Every other choice follows the brief's defaults: no new scoring, rule or fix semantics, no migration, and the 10K benchmark limit.

## 8. Owner decisions (2026-12-19)

| Decision | Choice |
|---|---|
| D-R1 base | `main` now. The SEO stack is merged in once approved; R4 waits for it. |
| D-R2 PR #72 | Fold into R6. The revamp branch merges #72's head; #72 stays open for the owner. |
| D-R3 glass / Corbel / 3D | Retire `glass.css` and `corbel-theme.css` (and the dev-only Corbel demo) from production. The 3D map stays reachable from Link Intelligence. |
| D-R4 component tests | vitest + Testing Library, dev-only. |
