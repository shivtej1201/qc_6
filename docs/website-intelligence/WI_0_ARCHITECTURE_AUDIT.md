# Website Intelligence — WI-0: architecture audit and capability-gap matrix

Status: **audit only, no product code changed.** This document answers section 1 of the Website Intelligence brief
(inspect before building), gives the capability-gap matrix, proposes the data model and a phased plan, and lists the
decisions needed before implementation starts.

Baseline: `main` at 7d22358. All file references are to that tree.

## 0. Inputs

* The brief refers to **two Excel workbooks** as reference examples for report structure and audit coverage. They
  were not attached to this session. The matrix below is built from the brief alone. Once they are shared, WI-1 will
  map every sheet and column to this design, without copying their sample products, URLs, prices, selectors or
  findings into code or fixtures.
* All fixtures and examples in this work use generic test domains (`*.test`, `127.0.0.1`) and neutral product
  names.

## 1. What QC already has

QC V6 is a modular monolith: FastAPI + a job runner + PostgreSQL for state, a per-check SQLite file and Parquet for
bulk crawl data, Playwright Chromium for browser work, and a React app. A check runs stages in order:
coverage crawl → real-visitor visits → journeys (`qc6/workers/runner.py`).

| Area | Where | What it does today | Reusable for WI |
|---|---|---|---|
| Crawler and page storage | `qc6/workers/coverage.py`, `engine/qcv5/*`, `pages.facts` (JSONB), per-check `coverage.db`, Parquet link facts (`qc6/facts.py`) | HTTP crawl of up to 300K pages with robots, retries, host cooldowns and the SSRF guard. Server HTML is parsed once in the parse step. Raw HTML can be archived (`qc6/html_store.py`, opt-in `QC6_KEEP_HTML`). | **SSR view** of every page: the parse step already holds the server HTML, so SSR presence of a component costs no new request. |
| HTML parsing and extraction | `qc6/extraction.py` (CSS / XPath / regex, 20 rules per site, values in `facts.extract`), `qc6/seo_extract.py`, `qc6/inspector.py` (11-tab single-page inspector), `qc6/product.py` (Product JSON-LD / microdata), `qc6/schema_check.py` (structured data **and an EMI check**: JSON-LD keys, visible text, "No Cost EMI", required paths) | Selector-based value capture on every page, product data from structured data, an existing EMI present / invalid / missing / not-applicable status. | Component selectors in SSR, product and price from structured data, EMI patterns. The EMI check is the seed of the Finance audit (it reads SSR only today). |
| Page types | `qc6/domain/templates.py` (SimHash over the tag skeleton), `data-pageType` labels, `qc6/product.py` PDP detection | Groups pages by layout; real-visitor review samples every template. | Page-type coverage (PDP, PLP, category, home, article, landing, service, other) and per-template sampling. |
| Browser rendering | `qc6/workers/visit.py` + `visit_stage.py` (real-visitor review: desktop and mobile profiles, consent banner, scroll, keyboard step, web-vitals, **axe-core** WCAG 2.x A/AA, console errors, screenshot, `render_diff` of server vs rendered H1 / links), `qc6/image_render.py` (per-image browser verdict), `qc6/workers/js_stage.py` + `qc6/custom_js.py` (site snippets run on every page in the browser: value / flag / action modes) | Chromium with the **SSRF route guard on every request** (`make_route_guard`), the shared per-host budget, robots Crawl-delay, bot-challenge stop. | **DOM-at-load and post-hydration views**, screenshots, accessibility, mobile/desktop. Custom JS "action" mode already clicks tabs and opens menus before reading. |
| Interaction | `qc6/workers/journey.py` (YAML journeys: open / click / fill / select / wait / stop_before, expectations such as visible text, LCP, no console errors; **refuses irreversible actions**: submit, pay, apply now, place order …), `qc6/recorder.py` (Playwright codegen → journey) | Multi-step user paths with per-step screenshots and pass/fail. | Interaction tests (CTA, modal, accordion, variant selector, read-more, eligibility, forms) as declarative checks with the same safety guard. |
| API inspection | Journeys count requests (`page.on("request")`). Visits capture console errors. **No response capture, no endpoint inventory, no field extraction.** | — | Gap. The browser contexts and route guard are the place to add observation. |
| Analytics | `qc6/ga4.py` and `qc6/search_console.py` (Google APIs for traffic and queries), custom extraction regex for GTM ids | No `dataLayer` / event validation. | Gap; `custom_js` value mode can read `window.dataLayer` today, unvalidated. |
| Rules, findings, fixes | `qc6/domain/rules.py` (200 rules: code, scope template/subject/page, severity critical/high/medium/low, dimension, why / fix / verify texts), tables `fixes` (lifecycle `open`, `in_progress`, `fixed_pending_check`, `verified`, `wont_fix`; `regressed`; owner; ticket), `findings` (per run, page, subject, `evidence` JSONB), `fix_events` (history), `fix_counts`, `fix_remaps` | Stable fix identity across runs, verification only by a run, regression detection, per-fix history. | Lifecycle, history and retest: `fixed_pending_check` ≈ FIXED_PENDING_RETEST, `verified` ≈ VERIFIED_FIXED. Evidence JSONB holds expected vs actual. |
| Scoring | `qc6/domain/score.py` (`qcv6-health-2.0`: five weighted areas), `qc6/domain/score_scope.py` (rules excluded from the score, shown as "Not scored") | Versioned formula; new rules start unscored. | WI rules are kept **out of the health score** with the existing exclusion mechanism; WI gets its own separate weights module. |
| Reports | `qc6/report_centre.py` (kinds: ZIP package, management, full audit, one-sheet, non-domain, SEO workbook, summary PDF …), `qc6/xlsx_style.py` + `qc6/workbook.py` + `qc6/xlsx_check.py` (shared styling, row and link limits, integrity check), `qc6/report.py` (HTML → PDF in local Chromium with all network blocked), `qc6/report_package.py` (ZIP with CSVs) | Excel, PDF, CSV in one Report Centre with background build and e-mail. Sheets that pass Excel's row limit are split, not cut (FU-01). | New report kind "Website Intelligence" (Excel + PDF + JSON) through the same centre and writers. |
| UI | 40 screens under `web/src/views` (Pages, Page, Inspector, Fixes, Tickets, Journeys, Snippets, Extract, CustomSearch, Reports, Settings, Performance …) | — | WI screens: Components, Finance, APIs, Interactions; reuse the Page and Fixes screens for evidence and lifecycle. |
| Safety | `qc6/host_guard.py`, `qc6/site_access.py`, `qc6/crawl/challenge.py`, `qc6/notify.py` (URL masking), secret handling in `qc6/settings.py` | SSRF guard in crawler and browser, crawl scope, staging access, challenge stop. | Everything WI fetches goes through these. **No generic redaction module exists** — needed before any API response field is stored. |

## 2. Capability-gap matrix

Status key: **Exists** (usable as is), **Partial** (a base exists, the WI part is missing), **Gap** (nothing yet).
"Implemented" is the WI status: everything is **Not started** at WI-0.

| # | Capability | Existing capability | New capability required | Today | Implemented | Test coverage today | Remaining limitations / risks |
|---|---|---|---|---|---|---|---|
| 1 | Component discovery | Template grouping; `components.py` names page areas for issues; custom extraction by selector | Component definitions per site (name, selector or stable id, page types, expected behaviour); inventory per page type with SSR / DOM / hydrated / visible state; static vs dynamic classification | Partial | Not started | Templates, extraction (unit + fixture tests) | Auto-discovery without definitions can only propose candidates (repeated landmarks, ARIA roles, data attributes); a person confirms them |
| 2 | DOM and selector validation | Extraction (SSR only), custom JS (browser), `render_diff` (H1, links) | Three-view presence per selector: SSR HTML, DOM at load, DOM after hydration (wait for selector / network idle, bounded), visibility (box, display, aria-hidden) | Partial | Not started | Extraction, visit render diff | Hydration is timing-dependent: wait conditions and timeouts are recorded with the result, and a timeout is NOT_VERIFIED, never NOT_PRESENT |
| 3 | Business data accuracy | Product JSON-LD fields; extraction values | Field-level comparison across SSR, UI, API, meta, structured data and an optional catalogue file, with a confidence level | Gap | Not started | Product checks | Needs per-site field mapping (where the price lives in each view) |
| 4 | Pricing and finance validation | EMI check in `schema_check.py` (SSR text and JSON-LD) | Finance component audit: EMI amounts, all tenures, rate, fees, down payment, total payable, no-cost EMI, bank/card plans, eligibility CTA, auto-lead flag (YES / NO / UNKNOWN from an explicit signal only), finance API status, SKU mapping, freshness, UI/API/SSR consistency | Partial | Not started | EMI unit tests | Values only as observed; any calculation only from verified inputs with a documented formula, otherwise NOT_VERIFIED. No customer financial data, credentials or tokens stored |
| 5 | API and integration health | Request counting in journeys | Observe the page's own XHR / fetch: endpoint (templated, query values dropped), method, status, timing, retry, allowlisted non-sensitive fields; link each component to the calls it depends on | Gap | Not started | — | Observe-only by default. Auth-only APIs are recorded as observed, never replayed. Response bodies are never stored whole |
| 6 | User interaction validation | Journeys (click / fill / select / expect, irreversible-action guard), custom JS action mode | Declarative interaction checks per component (CTA navigates, modal opens and closes, accordion toggles, variant changes price/SKU, gallery advances, read-more expands, eligibility opens, form validates) on desktop and mobile | Partial | Not started | Journey tests | Browser unavailable or challenged → NOT_VERIFIED, never passed |
| 7 | Product and content data | `product.py`, SEO content checks | Availability, variant mapping, stale data, placeholder detection across SKUs (same value on many unrelated SKUs → **suspected**, not confirmed) | Partial | Not started | Product tests | "Unrelated SKU" needs a grouping key (category / brand / template) |
| 8 | Technical SEO and structured data | 200 rules, SEO workbook, schema checks | Reuse as is; show in the WI report as a section | Exists | — | Extensive | Scoring and rule semantics unchanged |
| 9 | Internal linking and navigation | Link graph, link intelligence, broken links, component of each link | Reuse; add navigation components (menu, breadcrumb) to the inventory | Exists | — | Extensive | — |
| 10 | Image and media | Image checks, browser image verdict, gallery images | Gallery as an interactive component (#6) | Mostly exists | — | Image tests | Video players: presence only at first |
| 11 | Accessibility and UX | axe-core in visits (sample per template), keyboard step | Per-component axe scoping (`axe.run(selector)`), focus trap in modals, keyboard operability of controls | Partial | Not started | Visit tests | Automated a11y finds a subset of WCAG issues; report says so |
| 12 | Analytics and event tracking | GA4 / GSC APIs; regex for tag ids | Read `window.dataLayer` and configured events after load and after interactions; validate configured event names and keys; never store values of keys outside an allowlist | Gap | Not started | — | Consent banners can block tags; recorded as such |
| 13 | Store locator | — | Component present, store API returns data, found / not found, UI matches API, action works | Gap | Not started | — | Location input uses configured test values only (a city or PIN code), never a user's location |
| 14 | Status model | Fix lifecycle (5 states) + run-level finding presence | Observation statuses PRESENT, NOT_PRESENT, BROKEN, DATA_MISMATCH, NOT_VERIFIED, UNKNOWN, NOT_APPLICABLE; lifecycle FIXED_PENDING_RETEST, VERIFIED_FIXED mapped onto existing states | Partial | Not started | Lifecycle tests | See section 3 for the mapping |
| 15 | Finding fields | Rule texts (why / fix / verify), evidence JSONB, severity, history in `fix_events` | Expected vs actual, priority, root-cause **hypothesis** vs **confirmed** root cause, remediation, verification status, retest evidence | Partial | Not started | — | Priority and severity from configurable rules, never "every missing component is P0" |
| 16 | Reports | Report Centre, Excel/PDF/CSV writers, row-limit splitting, integrity check | WI workbook (sheets: executive summary, component inventory, page-type coverage, finance, pricing consistency, API, interactions, SEO, accessibility, analytics, findings, remediation, evidence, retest), PDF, JSON export, before/after and closure | Partial | Not started | Report tests, xlsx integrity | Screenshots referenced by path in Excel; embedded in PDF only for the top items to keep size bounded |
| 17 | Evidence | Visit screenshots, journey step screenshots, opt-in HTML archive | Per-component screenshot crop and HTML snippet, API call record, retained with the check and deleted with it | Partial | Not started | — | Disk budget per check (decision D5) |
| 18 | E2E fixtures | `tests/fixture_site.py` (local HTTP fixture site) | Deterministic fixture shop: PDP/PLP/home/article, SSR-only and hydrated components, delayed hydration, finance API (normal, empty, 500, slow), auto-lead YES/NO/UNKNOWN, store found / not found, broken CTA, modal, accordion, variants changing EMI, desktop and mobile | Partial | Not started | Fixture site exists | All on 127.0.0.1; no external sites in tests |

## 3. Proposed data model (additive; nothing existing changes meaning)

Two layers, kept apart on purpose:

* **Observations**: what a check saw, per page × component. New statuses live here.
* **Findings and fixes**: problems worth fixing, through the existing tables, so lifecycle, history, tickets,
  regression and retest come for free.

New tables (one migration, PostgreSQL; nothing removed):

| Table | Key columns | Notes |
|---|---|---|
| `wi_components` | site_id, key, name, selectors (JSONB: css / xpath / data-attribute / role), page_types, kind (static / dynamic / interactive / finance / store / analytics), expected (JSONB), severity_rules (JSONB), enabled | Per-site definitions; editable in Settings; exported and imported as YAML. |
| `wi_observations` | run_id, page_url, page_type, component_key, device, ssr, dom_load, hydrated, visible (each: present / absent / not_checked), status (the seven observation statuses), confidence, wait_ms, values (JSONB, allowlisted), evidence (screenshot path, HTML snippet path) | One row per page × component × device. Bulk data could move to the per-check SQLite later if volumes need it. |
| `wi_api_calls` | run_id, page_url, endpoint_template, method, status, ms, attempt, fields (JSONB, allowlisted and redacted), component_key | Query strings dropped, path ids templated (`/sku/{id}`). |
| `wi_checks` | run_id, page_url, component_key, device, check (e.g. `modal_opens`), status, expected, actual, screenshot | Interaction results. |

Status mapping:

| Brief status | Where |
|---|---|
| PRESENT, NOT_PRESENT, BROKEN, DATA_MISMATCH, NOT_VERIFIED, UNKNOWN, NOT_APPLICABLE | `wi_observations.status` / `wi_checks.status` |
| FIXED_PENDING_RETEST | the existing fix state `fixed_pending_check` |
| VERIFIED_FIXED | the existing fix state `verified` (only a run can set it, with evidence) |

Findings: new rule codes with prefix `WI_` (for example `WI_COMPONENT_MISSING`, `WI_PRICE_MISMATCH`,
`WI_EMI_BLANK`, `WI_API_FAILING`, `WI_CTA_BROKEN`). Each rule carries why / fix / verify texts like every other rule.
Expected vs actual, confidence, and a hypothesis vs confirmed root cause go into `findings.evidence`. `fixes.source`
gains the value `intelligence` (CHECK constraint widened). All `WI_` rules are excluded from the health score by
prefix in `score_scope.py`. The score formula, weights and the 200 existing rules stay unchanged. WI's own weighting
lives in a separate module (`qc6/wi/weights.py`) and appears only in WI reports.

Severity and priority: per rule default, overridable per component (`severity_rules`, for example
"finance component missing on PDP = high; on article = not applicable"). A component that is not expected on a
page type is NOT_APPLICABLE, not a finding.

## 4. Execution design

* **One new stage, inside the existing runner, after the crawl:** "intelligence". No second crawler.
  * SSR presence and values come from the coverage parse step, which already holds the server HTML. A small hook
    next to `extraction.py` evaluates component selectors there.
  * DOM-at-load, hydrated, visibility, interaction, API and analytics observations use the existing Chromium
    contexts, route guard, host budget, Crawl-delay and challenge stop from `visit.py`.
* **Which pages get the browser:** a sample per template (as visits do today), plus an optional list of URLs or SKUs
  to cover (for example 30 PDPs). Every page still gets the SSR view. A browser pass over all 50K+ pages would take
  hours at a polite rate (decision D2).
* **API capture:** observe the page's own `response` events. Keep endpoint, method, status and timing. Keep body
  fields only from a per-site allowlist (JSON paths). A redaction pass drops anything that looks like a token,
  e-mail, phone number, card or account number, or an Authorization / Cookie value, even if allowlisted. QC never
  replays authenticated calls.
* **Interactions:** declarative checks per component type, run with the journey action vocabulary and the same
  irreversible-action guard. Forms are filled with configured test values; nothing is submitted.
* **Analytics:** read `window.dataLayer` (and configured globals) after load and after each interaction. Event names
  and allowlisted keys are compared with the configured expectations. Other values are never stored.
* **Finance:** values are captured from SSR, UI and API as observed. The auto-lead flag is YES / NO only from an
  explicit configured signal (an attribute, an API field or a dataLayer key), otherwise UNKNOWN. It is never derived
  from EMI visibility. EMI options are listed as found; a missing tenure is reported missing, never filled in. Any
  derived figure (for example total payable) is computed only when every input is observed and the site's
  documented formula is configured; otherwise it is NOT_VERIFIED.
* **Pricing integrity:** the same price on N or more SKUs from different groups is reported as a **suspected**
  placeholder (confidence medium), confirmed only when the API or catalogue disagrees. UI / API / SSR / JSON-LD /
  meta mismatches are DATA_MISMATCH with every observed value as evidence.

## 5. Phased plan (one focused PR each; none merged without approval)

| Phase | Content | Tests |
|---|---|---|
| WI-1 | Migration (4 tables, source value), component definitions (API, Settings, YAML import / export), status model, `WI_` rules unscored, redaction module, weights module; map the two reference workbooks once received | Unit: redaction, status mapping, score unchanged (hash of scores on existing fixtures identical) |
| WI-2 | SSR selector pass in the parse step; browser pass: DOM at load, hydrated (bounded wait), visibility, screenshot crop, HTML snippet; inventory and page-type coverage | Fixture shop: SSR-only, hydrated, delayed, hidden, missing components; desktop and mobile |
| WI-3 | API observation and endpoint inventory; analytics / dataLayer validation | Fixture APIs: 200, empty, 500, slow, retry; dataLayer present / missing / wrong event |
| WI-4 | Business data, pricing and finance audit (EMI tenures, auto-lead tri-state, consistency, placeholder detection) | Fixture SKUs with changing EMI, blank EMI, mismatches, auto-lead YES / NO / UNKNOWN |
| WI-5 | Interaction checks (CTA, modal, accordion, variants, gallery, read-more, eligibility, forms) and store locator | Fixture components: working and broken; store found / not found |
| WI-6 | Reports: Excel workbook (all sheets, split not truncated), PDF, JSON; before/after and retest/closure; UI screens | Workbook integrity and LibreOffice open, row-limit split test, PDF build, JSON schema |
| WI-7 | E2E across every entry point; docs: technical, user guide, SOP, QA report, performance report, Excel template, PDF sample; final gap matrix update | Full suite on all CI platforms; 1K and 10K fixture runs for timing |

## 6. Decisions needed before WI-1

| # | Decision | Recommendation |
|---|---|---|
| D1 | Share the two reference workbooks | Needed to map report sheets and columns; the design does not depend on them otherwise |
| D2 | Browser coverage | Sample per template plus a configurable URL/SKU list; SSR view on every page |
| D3 | API handling | Observe-only (no direct calls by QC); direct GETs to configured public endpoints only if you ask for them |
| D4 | Score | All `WI_` rules unscored in the health score; separate WI weights shown only in WI reports |
| D5 | Evidence size | Screenshot crops + HTML snippets per observation, capped per check (default 500 MB), deleted with the check |
| D6 | Auto-lead signal | Configured per site (attribute / API field / dataLayer key); UNKNOWN when not configured |

## 7. Other notes

* Three older documents under `docs/` still contain a prohibited reference from before the brand-neutral cleanup
  (`docs/unification/U1_UNIFIED_ARCHITECTURE.md`, `docs/implementation/PHASE_3_3_EXCEL_PRESENTATION.md`,
  `docs/implementation/PHASE_3_3_EXCEL_PRESENTATION_IMPLEMENTATION_PLAN.md`). They are not changed here. A small
  cleanup PR can remove it with your approval.
* Nothing in this phase changes code, rates, workers, scoring, rules, Excel writer settings or security behaviour.
