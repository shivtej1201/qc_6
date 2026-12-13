# SEO spider roadmap

Order follows the brief's phases, with items ranked by how much they change what QC finds or reports. Every item
reuses an existing module; none adds a second crawler, a second issue engine or a new queue. Each lands as its own PR
with tests, and is recorded in `IMPLEMENTATION_STATUS.md`.

## Phase 1 — native spider gaps

**Status: implemented and validated on `feature/qc6-native-spider-phase1`, awaiting review (347 tests pass; benchmarks in `IMPLEMENTATION_STATUS.md`)** (design and results:
`PHASE_1_TECHNICAL_DESIGN.md`; record: `IMPLEMENTATION_STATUS.md`). Items 1–3 below are done as described, with
these decisions: links beyond the max depth still get their one link status check but are never fetched as pages;
with spider on, scope-excluded links are not requested at all; a page already fetched keeps the depth it was fetched
at **was** the first rule; after the design review a page always keeps its minimum known depth (lowered without a
refetch, section 9.4). Spider mode is never switched on automatically: spider off and no sitemap fails with
`NO_SEEDS`. robots.txt-blocked pages are indexability *unknown* with crawlability *robots_blocked*. A redirecting URL is audited at its final address under its own row; the target becomes a separate row only
when a page links to it. Carried to later phases: canonical and hreflang targets are not used as spider seeds; JavaScript-only
links are not discovered (the crawl reads HTML); no per-directory depth limits.

1. **Spider mode (follow internal links).** Reuse `OnPageAuditEngine`: when a page is parsed, internal HTML links in
   scope (`apply_scope`, `UrlRules`, robots.txt) are added to `on_page_source_pages` as new source pages instead of
   only to the destination check, up to the site's page limit and an optional max depth. Start from the home page,
   plus the sitemap when there is one. Keeps the per-host rate, SSRF guard, Crawl-delay and resume (the inventory is
   already idempotent). A site without a sitemap can then be checked.
   *Tests*: fixture site where some pages are only linked (found and audited), depth limit, scope / robots excluded
   pages not fetched, resume mid-spider, no duplicate source pages.
2. **Crawl depth limit** (site setting, Settings screen) using the depth the spider records.
3. **One indexability field per page** (`indexable` + reason: noindex, canonicalised, blocked, non-200, redirect),
   computed once and shared by reports, the URL explorer and comparisons.

## Phase 2 — technical checks

1. **Map the V5 codes that reach V6 as generic fixes** to real V6 rules with the right severity, dimension, scope and
   fix text: `SOFT_404`, `MISSING_CANONICAL`, `MULTIPLE_CANONICALS`, `CANONICAL_CROSS_DOMAIN`, `THIN_CONTENT`,
   `ORPHAN_PAGE`, `DUPLICATE_CONTENT`, `TRAILING_SLASH_DUPLICATE`, `TITLE_TOO_LONG`, `META_DESCRIPTION_TOO_LONG`,
   `MULTIPLE_TITLE_TAGS`, `MULTIPLE_META_DESCRIPTIONS`, `H1_EMPTY`, `HEADING_LEVEL_SKIPPED`, `HTML_LANG_MISSING`,
   `VIEWPORT_MISSING`, `CHARSET_MISSING`, `META_REFRESH`, `OPEN_GRAPH_INCOMPLETE`, `STRUCTURED_DATA_*`, `HREFLANG_*`
   (return link, x-default, invalid code, conflict, missing self), `SITEMAP_*`, `NOT_IN_SITEMAP`,
   `INDEX_SIGNALS_CONFLICT`, `INSECURE_HTTP_LINK`, `LARGE_IMAGE`. Existing fixes keep their identity through a
   one-off migration that moves `PAGE_CHECK` / `LINK_CHECK` fixes with these subjects to the new rule (same site,
   recomputed `fix_key`, history in `fix_events`).
   *Tests*: one fixture page per code → the specific rule with the expected severity and dimension; migration test.
2. **Label measurements**: field (CrUX), lab (PageSpeed / Lighthouse), real-browser sample, crawler estimate, in rule
   evidence and in every report that shows a performance number.

## Phase 3 — issue engine and scoring

1. **Failed pages don't verify fixes**: `close_run` treats a fix as unseen-but-unknown when every page it was last
   found on failed (timeout, network, 5xx, blocked) in this check. *Test*: site goes down for some pages → their fixes
   stay open.
2. **Measured vs projected**: keep `pages_affected` (projection, used by the score as today) and add the measured count
   (pages with a finding) so reports can say "seen on 25 of 25 visited pages; 5,000 pages use this template".
3. **Priority and effort** per fix, derived deterministically (severity × pages affected × rule effort class), shown
   with the reason.
4. **Score explanation**: the snapshot keeps each fix's contribution, so "why is Technical 62" is answerable.

Phase 4 onwards (reports, exports, history, UX, scale) is in `REPORT_OPTIMISATION_PLAN.md`.
