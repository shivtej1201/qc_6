# SEO-1: SEO coverage audit and design (phase 1 — audit and design only)

**Baseline.** `main` at `203a37c`, read-only. None of the SEO code (`qc6/domain`, `seo_checks.py`, `schema_check.py`,
`page_checks.py`, `site_checks.py`, `linkgraph.py`, the V5 parser and audit, `report.py`) has changed since the
Phase 4.0 audit baseline `b9612a2`. That audit's findings were re-checked against the code and are corrected below
where needed.

**Labels used throughout.**
- **Implemented** — in the code on `main` today, with a file reference.
- **Planned** — a proposal waiting for approval. Nothing planned has been built.

**Scope guard.** The plan reuses:
- the existing crawler and the V5 `OnPageAuditEngine` parse;
- the V6 rule catalogue and checker map;
- findings → fixes → verification;
- the existing report paths.

It does not add:
- a second crawler or SEO engine;
- extra HTTP requests;
- changes to the score formula or weights;
- changes to the behaviour of existing rules (with one exception, §4.4, which needs your explicit approval).

Companion file: `SEO_RULE_INVENTORY.md` — all 193 rules, generated from the code.

---

## 1. Existing SEO rule inventory (implemented)

| Fact | Value | Source |
|---|---|---|
| Rules in the catalogue | **193** | `qc6/domain/rules.py` `RULES` |
| Checkers (producers that decide a rule) | **27**, and every rule has exactly one (a test enforces this) | `qc6/domain/rule_checkers.py`, `tests/test_fix_verification.py` |
| By dimension | technical 78 · content 49 · links 24 · experience 16 · security 14 · performance 12 | rule fields |
| By severity | critical 5 · high 38 · medium 76 · low 74 | rule fields |
| Rules that absorb V5 issue codes | 61 | `qc6/domain/v5_map.py` → `Rule.source_codes` |
| Rules in the 12 SEO elements (proposed grouping) | **134**; the other 59 are security headers, page weight, real-browser experience, robots.txt, sitemap files, environment URLs, lab tools and journeys | `SEO_RULE_INVENTORY.md` |

**How a rule becomes visible (implemented).**
1. A producer emits an `Item` (rule, page, subject, evidence).
2. `apply()` groups items into **fixes** by `fix_key(rule, scope, template, subject, path)`.
3. It writes **findings** rows: (check, fix, page, subject, evidence), capped at 20,000 example pages per fix per check.
4. It writes **fix_counts** rows: measured or projected page counts per check.
5. `close_run()` verifies fixes the check didn't see. That happens only where the rule's checker gave a conclusive
   answer (`rule_checkers.py`); otherwise the fix is left unchanged or held.

These are the five places SEO-1 must reuse, not duplicate.

**Per-element counts (implemented rules):**

| Element | Rules |
|---|---|
| Response | 8 |
| Indexing and robots | 9 |
| Title | 8 |
| Meta description | 7 |
| Canonical | 14 |
| Address and sitemap | 14 |
| Headings | 8 |
| Links | 27 |
| Images | 5 |
| Language and hreflang | 11 |
| Structured data | 14 |
| Content | 9 |

---

## 2. SEO extraction coverage matrix

**Implemented extraction** happens in one parse per page:
- the V5 `html_parser.py` → `on_page_seo_pages` / `on_page_link_relationships` / `on_page_image_relationships`
  in the check's `coverage.db`;
- the V6 parse hook in `qc6/workers/coverage.py`: `seo_checks.scan`, `schema_check.check`, `page_checks.scan` and
  `site_checks.page_signals`. These write the `qc_schema_checks` and `qc_page_checks` tables and `pages.facts`.

| Requirement | Extracted today (implemented) | Stored where | Gap (planned) |
|---|---|---|---|
| **Title** | text, length, count, pixels, outside-head | `on_page_seo_pages.title/title_length/title_count`; scan record | none |
| **Meta description** | text, length, count, pixels, outside-head | `meta_description*` | none |
| **Meta robots / X-Robots-Tag** | meta robots, X-Robots-Tag header, noindex/nofollow, indexable; per-bot tokens | `meta_robots`, `x_robots_tag`, `noindex`, `nofollow`, `indexable`; `qc6/indexability.py` | directives aren't parsed into a contradiction check (§3) |
| **Canonical** | one canonical href, count, outside-head | `canonical_href`, `canonical_outside_head`; `qc_page_checks.canonical` | **The parser collects every canonical href (`html_parser.py:216`, `self.canonicals`) but only the last one is stored.** With two canonicals, the evidence can't show both |
| **URL structure** | length, normalised URL, redirect chain, dedup key | `url_length`, `on_page_source_pages.normalized_source_url/redirect_chain`, `pages.facts` | invalid percent-encoding isn't checked |
| **H1** | count, first H1 text | `h1_count`, `h1_text` | none |
| **H2–H6** | per-level counts, skipped levels; H2 text inside the scan only | `h2_count`, `heading_skips`; `seo_checks.scan` (H1/H2 regex) | **H3–H6 text and empty headings aren't stored**; no empty-heading count |
| **Internal / external links** | every link: anchor text, rel, nofollow, type, target status, redirect chain | `on_page_link_relationships` + `on_page_validation_cache`; facts Parquet | `sponsored` / `ugc` are stored in `rel` but not reported |
| **Image alt** | per image: `alt_present`, `alt_text`, width/height, loading (only when images are on) | `on_page_image_relationships`; `qc_page_checks.images/images_no_dimensions` | none for extraction. An empty `alt=""` is already treated as decorative (V5 flags only a *missing* attribute: `on_page_issue_rules.py:289`) |
| **Language** | `html_lang` | `on_page_seo_pages.html_lang` | content-language detection (P2, only with a reliable detector) |
| **Hreflang** | every annotation (code, href), count, x-default; link-level hreflang | `hreflang_json`, `hreflang_count`, `hreflang_x_default` | none |
| **Schema** | JSON-LD blocks, invalid blocks, types, no @context/@type; Product/Offer/EMI fields; microdata for Product/EMI only | `jsonld_*`, `schema_types`; `qc_schema_checks` | **RDFa not extracted; generic microdata not extracted; `@id` not kept** |
| **Mobile / desktop alternate** | `<link rel=alternate media=…>` is captured as a generic `LINK_META` URL, without the media query | `on_page_link_relationships` (type only) | **no `media` value stored**, so mobile pairs can't be identified (§4.3) |

---

## 3. Missing and incomplete validation rules (planned)

Every rule below is **planned**. Each proposal:
- uses data that is already extracted, unless the Data column says otherwise;
- gets one entry in `rule_checkers.CHECKERS`, which the existing test enforces;
- goes through the existing fix identity and verification;
- is **excluded from the health score** until you approve its severity (§7).

Severities are proposals for your approval.

| Priority | Proposed rule | Element | What it catches | Proposed severity | Data | Checker (conclusive when) |
|---|---|---|---|---|---|---|
| P0 | `CANONICAL_TARGET_MISMATCH` | Canonical | Canonical points to a page with different content or a different product (§4.1) | high (FAIL) / medium "review" (WARNING) | stored | link_graph: target fetched with HTML; whole-site, uncut |
| P0 | `CANONICAL_SHARED` | Canonical | Many unrelated pages → one canonical (§4.2) | low (informational) | stored | link_graph |
| P0 | `CANONICAL_LOOP` | Canonical | A → B → A; today it's folded into `CANONICAL_CHAIN` | medium | stored | link_graph |
| P0 | `CANONICAL_MULTIPLE` evidence | Canonical | Existing rule; evidence shows every href | — (no new rule) | **store all hrefs** | unchanged |
| P0 | `ROBOTS_DIRECTIVES_CONFLICT` | Indexing | `index` + `noindex`, or `googlebot` vs `robots` contradicting, in meta and/or header | medium | stored | v5_page / seo_scan |
| P0 | `HEADING_EMPTY` | Headings | An empty H2–H6 | low | **empty-heading count** | seo_scan |
| P0 | `IMAGE_ALT_FILENAME` | Images | alt looks like a file name (`IMG_1234.jpg`) | low | stored | v5_page image audit (off → NOT_TESTED) |
| P0 | `IMAGE_ALT_DUPLICATE` | Images | The same alt on many images of one page | low (informational) | stored | same |
| P0 | `IMAGE_ALT_EMPTY_LINKED` | Images | `alt=""` on an image that is the only content of a link (no accessible name) | medium | stored | same |
| P0 | `URL_CASE_DUPLICATE` | Address | `/A` and `/a` both answer 200 | medium | stored (`dedup_key`) | v5_cross_page (site-wide) |
| P0 | `URL_BAD_ENCODING` | Address | Invalid percent-encoding | low | stored | v5_page |
| P1 | `MOBILE_ALTERNATE_NOT_RECIPROCAL` | Canonical | One-sided mobile ↔ desktop annotation (§4.3) | medium | **`media` of `rel=alternate`** | link_graph |
| P1 | `TITLE_VARIANT_MISMATCH` | Title | Mobile and desktop pair with different titles / H1s / product IDs (§4.3) | low | as above | link_graph |
| P1 | `DESCRIPTION_NEAR_DUPLICATE` | Description | Near-identical descriptions (reuses the `NEAR_DUPLICATE` simhash) | low | stored | v5_cross_page |
| P1 | `HEADING_REPEATED` | Headings | The same heading text repeated on a page | low (informational) | **H2–H6 text** | seo_scan |
| P1 | `SCHEMA_DUPLICATE_ENTITY`, `SCHEMA_ID_CONFLICT` | Structured data | Duplicate entities on a page; one `@id` with different types across pages | low / medium | **`@id`, generic microdata** | schema / cross-page |
| P2 | `LANG_CONTENT_MISMATCH` | Language | Declared lang ≠ text language. Only with a reliable detector and enough text; otherwise NOT_TESTED | low | detector | seo_scan |
| P2 | RDFa extraction | Structured data | `typeof` / `property` items | — | **new extraction** | schema |

**Already covered (implemented), so no new rule:**
- canonical to 4xx / 5xx / redirect / noindex: `CANONICAL_TO_*`;
- canonical chain;
- cross-domain canonical;
- hreflang return links, targets, codes and x-default;
- duplicate title / description / H1;
- broken, redirected and non-canonical internal links;
- orphan and unreachable pages;
- missing alt and alt too long;
- JSON-LD syntax and required fields.

---

## 4. Cross-page SEO relationship design (planned)

All cross-page work runs in the **existing post-crawl step** (`qc6/linkgraph.py` / `_link_intelligence`). It:
- uses stored data only (`on_page_seo_pages`, `on_page_source_pages`, link relationships, validation cache, scan
  records);
- makes no new HTTP requests;
- uses one lookup dict built once and single-pass queries;
- is judged like today's link-graph rules: a spot check, a cut check or failed pages give **NOT_TESTED**, never PASS.

### 4.1 Canonical target mismatch (`CANONICAL_TARGET_MISMATCH`)

**For each page with a non-self canonical whose target this check fetched**, the planned rule compares the source page
with the target:

- **URL relationship:**
  - query-only difference;
  - trailing-slash or case-only difference;
  - a known mobile pattern (§4.3).
- **Title:** token similarity (Jaccard).
- **H1:** equality.
- **Content:** similarity from the existing text simhash.
- **Product identifiers:** SKU / GTIN / name, read from `qc_schema_checks`.
- **Page type:** the template (for example a `mobile` template against a `laptop` template).

| Situation | Result |
|---|---|
| Target not fetched, or fetched without HTML | **NOT_TESTED** (never a failure) |
| Target 4xx / 5xx / redirect / noindex | Left to the existing `CANONICAL_TO_*` rules: no duplicate finding |
| Known-legitimate pattern **and** high similarity: parameters → clean URL, mobile → desktop, slash/case variant, pagination to itself | **PASS** |
| Both pages have product data with **different identifiers**, **or** title, H1 and content similarity are all below thresholds, **or** different page types with low similarity | **FAIL** (high) |
| Mixed signals | **WARNING** (medium, "review"), with the evidence |

Thresholds are configurable, and the defaults are tuned on fixtures before release.

**Evidence row:**
- source URL;
- declared canonical (raw and resolved);
- target final URL and status;
- target title, H1 and indexability;
- similarity scores;
- product identifiers on both sides;
- page types;
- verdict and recommended fix.

### 4.2 Duplicate canonicals

"Duplicate canonical" covers two different problems, kept apart:

1. **Several canonical tags on one page.**
   - Implemented: `CANONICAL_MULTIPLE`.
   - Planned:
     - store every href (the parser already collects them), so the evidence lists all values;
     - identical repeats stay WARNING (low);
     - conflicting values stay as today.
2. **Many pages → one canonical** (`CANONICAL_SHARED`, planned).
   - A `GROUP BY` on the canonical target over the check's pages.
   - Measured 6 ms at 10K in the Phase 4.0 prototype.
   - It does **not** fire for groups that are all legitimate variants: parameter or sort/filter URLs of the target,
     slash/case variants, mobile pairs.
   - It reports the group with its member count, above a configurable threshold. Informational, low.

### 4.3 Mobile / desktop relationships (no false positives)

| Set-up | Detection | Result |
|---|---|---|
| Responsive (same URL) | nothing to pair | never flagged; mobile pair checks are **NOT_APPLICABLE** |
| Dynamic serving (same URL, `Vary: User-Agent`) | same URL | never flagged |
| Separate URLs (`m.` host, `/mobile/` path) | any of: (a) desktop `rel=alternate media="only screen and (max-width…)"` (**new: store `media`**); (b) the mobile page's canonical → desktop; (c) a configurable host/path pattern | pair validated: canonical m → desktop **and** alternate desktop → m, both 200, matching title/H1/product IDs |

- A valid pair is **PASS**.
- A one-sided annotation is `MOBILE_ALTERNATE_NOT_RECIPROCAL` (WARNING).
- Clearly different content is `TITLE_VARIANT_MISMATCH` (WARNING).
- With no pair evidence, the pair checks are NOT_APPLICABLE.

### 4.4 Existing false positive found during this audit (implemented behaviour — needs your decision)

`CANONICAL_CROSS_DOMAIN` (`engine/qcv5/audit/seo_audit.py:303–306`, medium, *technical*, counted in the score)
compares hosts with only `www.` removed. A **valid** separate-mobile page `m.example.com/p` with
`rel=canonical` → `www.example.com/p` is therefore reported today as "points its canonical at another domain". On a
sitemap page it is also reported as `CANONICAL_ELSEWHERE` (via V5 `SITEMAP_URL_NOT_CANONICAL`).

- **Proposal (planned; it changes existing rule behaviour, so it needs explicit approval):** when §4.3 confirms the
  pair (reciprocal alternate, or the configured mobile host pattern), do not raise `CANONICAL_CROSS_DOMAIN` or
  `CANONICAL_ELSEWHERE` for the mobile page. Unconfirmed cross-host canonicals stay exactly as today.
- **Consequences:**
  - existing open fixes of those rules on confirmed mobile pages would be **verified** by the next whole-site check;
  - the score would rise accordingly.
- **The alternative** is to leave the behaviour as it is and only add an explanation in the report. That is your
  call; nothing changes until you decide.

### 4.5 Other relationships

| Check | Status |
|---|---|
| Canonical vs sitemap | implemented: `CANONICAL_ELSEWHERE`. Planned: shown as a relationship row |
| Canonical ↔ hreflang | implemented: `HREFLANG_TO_NON_CANONICAL` |
| Hreflang return links | implemented: `HREFLANG_NO_RETURN_LINK` |
| Duplicate title / description / H1 | implemented |
| Internal links to redirects / non-canonical / noindex | implemented |
| URL case duplicates, schema `@id` conflicts | planned (§3) |

---

## 5. Five statuses and the page-level / site-wide reporting design (planned)

### 5.1 Definitions

| Status | Meaning (per rule, per page, per check) |
|---|---|
| **FAIL** | The check stored a finding of this rule on the page, with severity critical or high |
| **WARNING** | A finding with severity medium or low |
| **PASS** | No finding, **and** the rule's checker gave a conclusive answer for this page in this check |
| **NOT_TESTED** | No finding, and no conclusive answer. Causes: the page failed, timed out, was blocked or not parsed; spot or cut check for site-wide rules; images off; the checker didn't run; the target wasn't fetched; the integration isn't connected; more pages than are listed one by one (the 20,000 example cap) |
| **NOT_APPLICABLE** | The element is absent by design: no images, no hreflang, no rel=next/prev, no product data, no canonical pointing elsewhere; the page was removed (404/410) or isn't HTML |

**Per element (12 cards):**
1. any FAIL → FAIL;
2. else any WARNING → WARNING;
3. else any core rule NOT_TESTED → NOT_TESTED;
4. else any PASS → PASS;
5. else NOT_APPLICABLE.

Optional-integration rules (URL Inspection) are shown, but they don't hold the element back when they aren't
connected. Each card shows:
- the actual values (from stored columns);
- the expected condition;
- each rule's state with its reason;
- links to the fixes.

### 5.2 How the states are derived (key design point)

- **Finding from this audit:** the information that separates PASS from NOT_TESTED exists today **only while the
  worker runs**. That includes the rule → judged-pages sets, page outcomes, scan errors and the whole-site and
  every-page-answered flags (`coverage.py` ≈ lines 1030–1150, `close_coverage`). It is used for verification and then
  discarded. So a pure read-time derivation would have to guess, and would claim PASS where verification held a fix.
- **Proposal:**
  1. At the end of post-crawl, the coverage worker writes a small **record of what each checker judged** into the
     check's own `coverage.db`. It is the *same* sets and flags verification used, each rule stored as the smaller of
     "only these pages" or "all except these". There is no Postgres migration and no new findings table. Status is
     never stored.
  2. A read function derives the five states from that record, the stored findings and fix_counts.

  The page view then agrees with fix verification by construction.
- **Historical checks:**
  - a check reads only its own findings and record, so history never shows later values;
  - checks made **before** the record existed show their findings (FAIL / WARNING) and **NOT_TESTED — "not recorded"**
    for the rest. They never claim PASS.

### 5.3 Where it appears

| View | Status | Content |
|---|---|---|
| **Page detail** (`#/page?url=`) | planned | "SEO" card grid, 12 elements: status chip, actual value, expected condition, rule list with reasons, links to fixes. A `?run=` selector for history |
| **Problems** (`#/fixes`) | planned | "SEO element" filter (`?category=`); severity, status, search and pagination already exist (implemented) |
| **Insights** | planned | "SEO checks": for each element, pages pass / warn / fail / not tested (a stacked bar with a table view); top issues with page counts. One aggregate per check, cached |
| **All pages** | planned | an "SEO status" column / filter (worst element) |
| **Links & images** | planned | "Canonicals" and "Hreflang" relationship tabs (§4) |
| **Fix drawer** | implemented + planned | Implemented: evidence, pages, history. Planned: source and destination evidence for relationship rules |

---

## 6. PDF, Excel and historical report integration (planned)

Every finding row in every export carries:
- rule code, source URL, element, severity;
- actual, expected, evidence, recommendation;
- related URL;
- first-seen and last-seen checks.

All of it comes from the existing fix history.

| Report | Implemented today | Planned change | Built |
|---|---|---|---|
| Executive PDF (`qc6/report.py`) | score, breakdown, top fixes, trend, indexability, page types, visits | one "SEO checks" block: elements × pass/warn/fail/not tested, top 5 issues | same renderer, at request |
| **Technical SEO report (new)** | — | HTML → PDF on the same `report.py` / Chromium path. Sections: per-element summary; issue tables (URL, actual, expected, evidence, severity, fix); relationships (canonicals, duplicates, hreflang, mobile pairs) | **in the worker's report loop, stored with the check** (`report_package`), not on request |
| Excel workbook (`qc6/workbook.py`) | issue summary, URL audit, image, schema and page-weight audits | "SEO elements" sheet (URL × element: status, actual, expected, rule, severity) and "Cross-page" sheet | written with the package |
| ZIP package (`report_package.py`) | `Issue_Summary`, `URL_Audit`, `Image_Audit`, `Schema_Audit`, data CSVs | the two sheets above plus `data/SEO_Elements.csv` | same loop |
| Historical | every `?run=` report reads that check only (implemented) | unchanged; the SEO views use that check's own record | — |

**Dependency:** writing Excel in the background worker relies on R2/R3. **#69 was merged into the R1 branch, not into
`main`**, so R2/R3 is not on `main` today. SEO-3's Excel work either waits for R2/R3 on `main` or uses today's
on-request workbook path.

---

## 7. Health score and new rules (confirmed from the code)

**Implemented today:**
- `snapshot_score` (`qc6/workers/analysis.py:437`) scores **every open fix except `ENV_URL_*`**.
- Formula `qcv6-health-2.0` (`qc6/domain/score.py`):
  - weights: technical 0.35 · links 0.25 · content 0.20 · performance 0.10 · security 0.10;
  - severity weights: 1.0 / 0.7 / 0.4 / 0.15.
- **So any new rule would change the score silently as soon as it found something.**
- Observation, no change proposed: `experience` fixes have no weight of their own and count as `technical`
  (`score.py:24`).

**Planned guard (no formula or weight change):**
- One list in the domain layer, `SCORE_EXCLUDED_RULES`. It generalises today's `ENV_URL_*` exclusion and is used by
  `snapshot_score` and `explain`.
- Every new SEO rule is added to it by default. A rule leaves the list only when you approve its severity.
- Excluded fixes still appear in Problems, the Page view and reports, marked **"not scored"**.

**Tests (planned):**
- formula and weights byte-identical;
- a check whose only new findings are new rules gives the **identical** score and explain;
- the list is enforced for every rule added after `203a37c`.

**Counts that will show new findings (intended, not score):** Today's open-by-severity tiles, Problems counts, the
executive "fixes that matter most" and the Issue_Summary sheet. Their PDF and Excel wording will say "not scored"
where it applies.

---

## 8. Performance and regression-test plan

**Baseline (measured in Phase 4.0 on the 10K bench site; the SEO code is unchanged since):**
- parse-hook scans 1.86 ms/page (about 19 s CPU per 10K);
- post-crawl: pages & problems 6.1 s, link intelligence 7.9 s, fixes 11.5 s;
- prototype cross-page queries 2–7 ms;
- peak crawl memory 674 MB.

**Budgets (planned, 10K maximum, no benchmark above 10K):**

| Item | Budget |
|---|---|
| Extra per-page extraction (all canonical hrefs, empty headings, `media`, `@id`) | ≤ 0.5 ms/page, inside the existing parse. No second parse |
| New cross-page rules | ≤ 5 s added to post-crawl |
| Judged record write | ≤ 1 s |
| Page SEO cards (read) | ≤ 50 ms p95 |
| Insights SEO block | ≤ 300 ms |
| Technical SEO PDF | ≤ 30 s in the worker; download ≤ 1 s |
| Extra HTTP requests | **0** |
| Crawl peak memory | ≤ +5% |

**Tests:**
- **Unit tests:** each new rule on minimal HTML, positive and negative. The legitimate patterns must stay PASS:
  - parameter → clean URL;
  - mobile pair (m-dot and `/mobile/`);
  - responsive and dynamic serving;
  - slash/case variants;
  - cross-domain syndication with matching content.
- **Status-model tests:** NOT_TESTED for images off, spot check, cut check, a failed page, target not fetched,
  integration off, example cap, and old checks without a record. NOT_APPLICABLE cases. PASS only when conclusive.
  The page view must agree with `close_run` on the same fixture: no PASS where verification held or left the fix
  unchanged.
- **Identity and verification:**
  - new rules get stable `fix_key`s;
  - the checker map test covers every rule;
  - a fixed page is verified on re-check;
  - a spot re-check doesn't verify site-wide rules.
- **Score guard** (§7).
- **History:** check N's views and reports are unchanged after check N+1.
- **End-to-end:** a bench-site extension with a mobile/desktop pair, a wrong-product canonical, a shared canonical
  and a case duplicate. Assert findings, evidence, statuses and re-check verification.
- **Mutation tests** for each rule and each state branch, as in Phases 3.3–3.4.
- **Browser:**
  - Page cards and the Problems filter at 390 / 768 / 1366 px;
  - axe 0 serious/critical;
  - the UI-F responsive guard extended to the new view;
  - repeats to rule out flakiness.
- **Full suite** on the exact final tree before each PR; typecheck and production build.

---

## 9. Prioritised implementation roadmap (planned — each step needs approval)

| Step | Content | Depends on | Acceptance criteria |
|---|---|---|---|
| **SEO-1a** | Judged record in `coverage.db`; read-time five-state derivation; Page detail SEO cards; Problems "SEO element" filter. **No new rules** | none | States match the definitions; no PASS where `close_run` held or left a fix; old checks show only NOT_TESTED/findings; Page cards ≤ 50 ms p95 at 10K; existing tests unchanged and green; score unchanged |
| **SEO-1b** | Score guard `SCORE_EXCLUDED_RULES` (generalising `ENV_URL_*`) and the "not scored" label | none | Formula and weights identical; ENV behaviour identical; a fixture with only excluded findings gives an identical score and explain |
| **SEO-2a** | Extraction: all canonical hrefs, empty-heading count, `rel=alternate media`, schema `@id`. Inside the existing parse | none | ≤ 0.5 ms/page; no extra requests; old checks still read |
| **SEO-2b** | P0 rules (§3) + `CANONICAL_TARGET_MISMATCH`, `CANONICAL_SHARED`, `CANONICAL_LOOP` | 1b, 2a | Each rule: positive/negative fixtures, mutation-tested, checker-map entry, excluded from the score; legitimate patterns PASS; ≤ 5 s post-crawl at 10K |
| **SEO-2c** | Mobile/desktop pairs (§4.3) and, **only if you approve**, the §4.4 `CANONICAL_CROSS_DOMAIN` correction | 2a, 2b | No flag on responsive, dynamic or valid m-dot pairs; one-sided pairs WARN; the §4.4 effect on fixes and score documented before/after on fixtures |
| **SEO-3** | Insights SEO block; executive PDF SEO block; Technical SEO PDF in the worker; "SEO elements" + "Cross-page" Excel sheets and CSV | 1a, 2b; Excel in the background: R2/R3 on `main` (#69) | Historical reports unchanged for old checks; PDF ≤ 30 s at 10K in the worker; every export row carries the agreed columns |
| **SEO-4 (P1/P2)** | `DESCRIPTION_NEAR_DUPLICATE`, `HEADING_REPEATED`, schema duplicates / `@id` conflicts, generic microdata, RDFa, `LANG_CONTENT_MISMATCH` | 2a | As for 2b; language rule NOT_TESTED without a reliable detector |

Each step is a separate, small PR against `main`. Severities and score inclusion for new rules stay with you.

**Decisions needed from you:**
1. Approve SEO-1a as the first implementation step.
2. Severities for the P0 rules (§3), and keeping them excluded from the score until then (§7).
3. The §4.4 mobile canonical correction: change it, or only explain it.
