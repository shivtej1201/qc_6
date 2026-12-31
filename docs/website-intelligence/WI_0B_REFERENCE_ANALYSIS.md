# Website Intelligence — WI-0b: what the reference reports track, and what QC is missing

Inputs, supplied by the owner on 31 Dec 2026:

* a **component workbook**: 11 sheets on two product pages (an appliance and a smartphone) of one shop;
* an **engineering and SEO remediation workbook**: the same 11 sheets plus an executive summary, remediation plan,
  sprint roadmap and DOM verification sheet;
* an **SEO audit roadmap** (5-page PDF guide): a desktop crawler's Issues tab turned into a plain-language audit for
  a business owner.

Product names, prices, URLs and site selectors from these files are **not** reproduced here or in any code or
fixture. They are described by role ("the finance component", "the price and EMI wrapper").

Status key for every item:

* **Tracked**: QC reports it today (rule code given).
* **Partly**: QC has the data or a near rule, but not this exact check or view.
* **Not tracked**: a gap, mapped to a WI phase (see `WI_0_ARCHITECTURE_AUDIT.md`, section 5).

## 1. Report structure of the reference workbook

| Reference sheet | What it holds | QC today | Gap → phase |
|---|---|---|---|
| Executive summary | KPI tiles (issues logged, P0 blockers, components audited, selectors to verify), crawl metrics against targets per page, backlog by priority with sprint and owner teams | Management report and summary PDF: health score, problems by severity, pages, links | **Partly.** No metric-vs-target table, no priority / sprint / owner-team summary → WI-6 |
| Remediation plan | Priority (P0 / P1 / P2 / Hygiene), scope, defect with evidence, remediation, owner team, sprint, status, source sheet | Fixes: severity, why / fix texts, owner (a person), status, ticket, example pages | **Partly.** No priority separate from severity, no owner team, no sprint, no "hygiene" class, no link back to the evidence sheet → WI-1 (fields) + WI-6 (sheet) |
| Sprint roadmap | Sprint, priority, workstream, action, **verification gate**, status | Each rule has a "verify" text; the next run verifies fixes automatically | **Partly.** No sprint grouping or workstream → WI-6 |
| DOM verification | Selector or component, type (key class / inferred UI), scope, current status, the check to run, QA status ("To verify") | — | **Not tracked** → WI-2 (observations with NOT_VERIFIED until a browser check runs) |
| Key components | Three site-given selectors: a finance component (EMI plans and an auto-lead flag), a price and EMI wrapper, a store-offers component (store found or not) | — | **Not tracked** → WI-2, WI-4, WI-5 |
| Components | 21 inferred components; presence per product; static or dynamic; behaviour (display, click, expand, popup, lazy); basis and confidence | — (QC names page areas only for link and image problems) | **Not tracked** → WI-2 (inventory with confidence and the basis for it) |
| Page data | Per product: URL, name, category, MRP, EMI, EMI in title, colours, capacity, key specs | Product structured-data checks; custom extraction can capture any field | **Partly.** No per-SKU business data sheet comparing views → WI-4 |
| SEO tags | Per page: title, description, keywords, canonical, robots, viewport, og:* (7), custom meta tags, tag-manager id, schema types, lengths, H1 / H2 / word / internal link / script / hreflang counts | Most values per page in the CSV package (15 SEO page audit) and the Inspector | **Partly.** Missing: meta keywords, og:locale / og:site_name, custom meta tags, tag-manager id, script count, H2 count as columns → WI-6 (a "SEO tags" sheet) |
| FAQs | Question topics and answers per page | — | **Not tracked** → WI-2 (FAQ accordion component) |
| Images | Image URL and alt text per page | Image audit and image workbook | **Tracked** |
| Body links | Links grouped by the block heading they sit under (brand, budget, features, variant, type, screen size …) | Every link with its page area (navigation, breadcrumb, product listing …) | **Partly.** Not grouped by the heading of the link block → WI-2 |
| SEO issues | 8 issues with priority and fix | 200 rules | See section 2 |

## 2. Every issue in the reference reports, against QC

| # | Issue (described by role) | Ref. priority | QC today | What is pending |
|---|---|---|---|---|
| 1 | Same MRP and EMI shown on two unrelated products: a likely placeholder | P0 | **Not tracked** | Cross-SKU placeholder detection: the same price or EMI on N+ products from different categories is reported as *suspected*, confirmed only when the API or structured data disagrees → WI-4 |
| 2 | EMI value blank in title, meta description, og:title and og:description (template text such as "starting at ." left without its value) | P0 | **Not tracked.** `PLACEHOLDER_TEXT` finds "lorem ipsum" only. `EMI_MISSING` / `EMI_INVALID` read the body and JSON-LD, not the head | New SSR rule: **unfilled template value** in title / meta / OG (a currency sign or "starting at" with no number, `undefined`, `null`, `NaN`, `{{ }}`). Cheap: SSR only, no browser. Candidate for the first implementation PR |
| 3 | No Product / Offer JSON-LD | P1 | **Tracked**: `PRODUCT_DATA_MISSING` and the six `PRODUCT_*_MISSING` rules | — |
| 4 | Title over 60 characters | P1 | **Tracked**: `TITLE_TOO_LONG`, `TITLE_OVER_PIXELS` | — |
| 5 | No hreflang in the HTML | P1 | **Partly.** 11 hreflang rules check correctness. Absence is not a problem for a one-language site, so it is not reported | Site setting "expected languages". When set, a page without those alternates is a finding → WI-1 |
| 6 | og:image is a generic brand graphic, not the product photo | P2 | **Partly.** `OPEN_GRAPH_INCOMPLETE` finds missing tags only | New rule: **one og:image shared by many product pages** (same image on N+ pages of a product template) → WI-4 |
| 7 | Viewport blocks pinch-zoom | P2 | **Tracked**: `VIEWPORT_BLOCKS_ZOOM` | — |
| 8 | Vehicle price labels rendered on non-vehicle product pages | P2 | **Not tracked** (a custom JS flag can approximate it) | Component "expected only on" page types or categories: present where not expected is a finding, absent where not expected is NOT_APPLICABLE → WI-2 |
| 9 | Gallery alt text is the raw file name | Hygiene | **Partly.** `IMAGE_ALT_MISSING`, `IMAGE_ALT_TOO_LONG` | New rule: **alt text equals the file name** (or a SKU / hash-like token) → small SSR rule, can join the first PR |
| 10 | Custom meta tags (site taxonomy tags) empty | Hygiene | **Partly.** Custom extraction can capture them; no "required" check | Site setting "required meta tags": empty or missing is a finding → WI-1 |
| 11 | Shared product id in URLs across a product and its variants | P0 (roadmap) | **Partly.** Canonical rules (`CANONICAL_SHARED`, `CANONICAL_TARGET_MISMATCH`) and duplicate rules catch the effects | Product-id uniqueness across SKUs and variants from URL pattern + structured data → WI-4 |
| 12 | Internal link count asymmetry between similar products (20 vs 67) | Benchmark | **Partly.** Link counts per page exist; only `ORPHAN_PAGE` is a rule | Per page-type comparison: pages far below their template's median internal links → WI-6 (benchmark sheet), rule optional |
| 13 | 42 scripts per page (target 20) | Benchmark | **Partly.** `PAGE_JS_HEAVY` measures bytes, not count | Script count per page in the SEO tags sheet and the benchmark; configurable target → WI-6 |
| 14 | FAQ accordion on one product but not the other; FAQ answers vs FAQPage JSON-LD | P1 (roadmap) | **Not tracked** | FAQ component: present / absent per page type, answers in SSR, parity with FAQPage JSON-LD → WI-2 |
| 15 | Rating badge without a score in the HTML (score loaded later); AggregateRating opportunity | Verify | **Not tracked** | Component SSR vs hydrated presence; "rating shown but no AggregateRating" as an informational finding → WI-2 |
| 16 | Read-more: is the full description in the server HTML? | Verify | **Partly.** `CONTENT_ONLY_AFTER_JS` covers the main heading | Text length behind read-more in SSR vs after expanding → WI-5 |
| 17 | Variant links still crawlable when the variant list is collapsed | Verify | **Partly.** Links are read from SSR; `LINKS_ONLY_AFTER_JS` | Variant selector component: links present as `<a href>` in SSR; changing variant updates price / SKU → WI-5 |
| 18 | Lazy-loaded gallery images expose a real `src` and alt | Verify | **Tracked**: image checks, browser image verdict, `LCP_IMAGE_LAZY` | — |
| 19 | Finance component: DOM presence after hydration; auto-lead flag in the finance API payload | Verify | **Not tracked** (`EMI_*` read SSR only) | Finance audit with the three-state auto-lead flag from an explicit signal → WI-3, WI-4 |
| 20 | Price and EMI wrapper: placeholder text in SSR replaced by a fetch call, or hard-coded? | Verify | **Not tracked** | SSR vs hydrated value comparison plus the API call that changed it → WI-2, WI-3 |
| 21 | Store-offers component: store-locator API response; "store found / not found" state | Verify | **Not tracked** | Store locator check with configured test locations → WI-5 |
| 22 | EMI details modal: MRP, tenure and EMI per SKU | Verify | **Not tracked** | Modal interaction check + finance values per SKU → WI-4, WI-5 |
| 23 | Tag manager present | Info | **Partly.** Regex extraction can capture the id | Tag-manager id column in the SEO tags sheet; dataLayer validation → WI-3 |

## 3. What the SEO audit roadmap PDF adds

The guide turns a desktop crawler's Issues tab into a short audit for a non-technical owner. Its seven example
issues are all **tracked** by QC:

* mixed content: `MIXED_CONTENT`, `HTTP_NOT_REDIRECTED`;
* images over 100 kB: `HEAVY_ASSET`, the page-check limit is 100,000 bytes;
* titles missing or short: `TITLE_MISSING`, `TITLE_TOO_SHORT`;
* meta description missing: `DESCRIPTION_MISSING`;
* 4xx: `PAGE_NOT_FOUND`, `BROKEN_LINK`;
* missing alt: `IMAGE_ALT_MISSING`;
* low content: `THIN_CONTENT`.

What it adds is **presentation**. QC lacks some of it:

| Idea | QC today | Pending |
|---|---|---|
| Score out of 100 with a one-line verdict | Health score; summary PDF | One-line verdict text → WI-6 (small) |
| "What it costs the owner": each issue in business terms | Every rule has a plain "why" | **Tracked** in spirit; check tone per rule during WI-6 |
| Top 5 problems, most harmful first, with effort (easy / medium / hard) | Problems sorted by severity and pages | Effort per rule (new rule field) and a "top 5" block → WI-1 (field) + WI-6 |
| 3 quick wins fixable within a week | — | "Quick wins": high impact and easy effort → WI-6 |
| A 4-line summary to paste into a message | — | Short shareable summary (plain text, copy button) → WI-6 |
| A one-page PDF | Summary PDF (multi-page) | One-page variant → WI-6 |
| Free tool limits (500 pages) | QC has no page cap below 300,000 | — |

The guide's sales parts (finding businesses, cold-call scripts, pricing) are out of scope for QC and are not
planned.

## 4. Pending, in order of value and cost

**A. Small, SSR-only, no browser.** These can land in one PR right after approval, all unscored as new rules:

1. Unfilled template value in title / meta description / OG tags (issue 2).
2. Alt text equal to a file name or code (issue 9).
3. One og:image shared across many product pages (issue 6).
4. Optional site settings: expected hreflang languages (issue 5), required custom meta tags (issue 10).
5. SEO tags sheet columns: meta keywords, og:locale, og:site_name, custom meta, tag-manager id, script count, H2
   count (issues 13, 23).

**B. Report layer (WI-6).**

* Executive summary with KPI tiles and metric-vs-target per page type.
* Priority (P0–P3 / hygiene) separate from severity, owner team, sprint, verification gate, and a source-sheet link
  on every backlog row.
* Top 5, quick wins, effort, a one-line verdict, a short shareable summary and a one-page PDF.

**C. Component intelligence (WI-2 to WI-5), needs the browser stage.**

* Component inventory with SSR / hydrated / visible presence, confidence and basis; DOM verification sheet with
  NOT_VERIFIED until checked.
* Finance component with EMI options and the three-state auto-lead flag; price / EMI placeholder detection across
  SKUs.
* API observation; store locator; modal, read-more, variant and FAQ checks.

## 5. "This type of detailed report for all"

The reference workbook is hand-made for two pages. QC can produce the same shape for **every page type of every
check**:

* the SEO part from today's crawl;
* the component, finance, API and interaction parts from the browser stage on a sample per template plus any SKU
  list given.

Proposed WI workbook sheets, in the reference order with QC's additions:

1. Executive summary
2. Remediation plan
3. Sprint roadmap
4. DOM / component verification
5. Key components
6. Component inventory
7. Page-type coverage
8. Page data (per SKU)
9. Finance and EMI
10. Pricing consistency
11. API calls
12. Interactions
13. SEO tags
14. SEO issues
15. FAQs
16. Images
17. Body links by block
18. Accessibility
19. Analytics
20. Evidence
21. Retest and closure

Large sheets are split, never cut, as every QC workbook does today.
