# Phase 2 — Technical SEO rule coverage audit

Status: **audit complete, implementation not started** (awaiting review of the identity strategy in section 8).
Branch `feature/qc6-technical-rule-coverage-phase2`, created from the Phase 1 head `3b2fc55`.

## 1. Baseline

| Check | Result |
|---|---|
| Phase 1 head | `3b2fc55` on `feature/qc6-native-spider-phase1`, clean working tree |
| PR #58 | Merged into `main` as `65c6355` before the stacked-PR instruction arrived. `main`'s tree is byte-identical to `3b2fc55` (tree `57a9991`), so this branch's base is the same code either way |
| Migration 029 | Present: `qc6/db/migrations/029_spider_indexability.sql` (latest migration) |
| Files read | `qc6/domain/rules.py`, `qc6/domain/fixes.py`, `qc6/workers/coverage.py`, `qc6/workers/analysis.py`, `qc6/workers/extras.py`, `qc6/workers/visit_stage.py`, `qc6/insights.py`, `qc6/linkgraph.py`, `qc6/site_checks.py`, `qc6/seo_checks.py`, `qc6/schema_check.py`, `qc6/page_weight.py`, `qc6/opportunity.py`, `qc6/internal_tickets.py`, `qc6/smt_report.py`, `engine/qcv5/audit/on_page_issue_rules.py`, `engine/qcv5/audit/seo_audit.py`, `engine/qcv5/audit/issue_store.py`, `engine/qcv5/reports/on_page_csv_packager.py`, migrations 001-029 |

## 2. Method (reproducible, not estimated)

Every V5 issue row reaches V6 through one function, `qc6/workers/coverage.py::map_issue`, which reads
`on_page_issues` from the run's SQLite file. V5 writes that table at nine call sites (`issues.add(...)` in
`on_page_csv_packager.py`): source pages, URL structure, single-page SEO, link relationships, image relationships,
cross-page duplicates / hreflang / orphans, `NOT_IN_SITEMAP`, lastmod, and sitemap files.

`tests/fixtures/v5_emissions.py` (new, part of this branch) holds **one representative row per (code, emission
path)**, with the real V5 category, severity, element type and the columns the packager fills on that path:
**127 distinct codes, 295 rows** (link statuses repeat for each of the 8 element types: anchor, canonical,
hreflang, iframe, script, stylesheet, social URL, form). The inventory below is produced by running the current
`map_issue` over those rows, not by reading code by eye. The same fixture drives the Phase 2 parameterised tests,
so a V5 code added later without a mapping fails a test.

V5 codes found in `ACTIONS` but never emitted as an issue: none. Every `ACTIONS` key is emitted on some path.
Image status codes are built dynamically (`"IMAGE_" + status`) and are enumerated from `_status_issue`.

## 3. Summary

| | Codes |
|---|---|
| V5 codes audited | **127** (295 emission rows) |
| Already mapped to a specific V6 rule on every path | 35 |
| Skipped on purpose (`CLASSIFICATION_NEEDS_REVIEW`, internal bookkeeping) | 1 |
| **Fall back to generic `PAGE_CHECK` / `LINK_CHECK` today** (on at least one path) | **91** |
| — proposed mapping to an **existing** V6 rule | 17 |
| — proposed mapping to a **new** V6 rule | 74 (58 new rules) |
| Known V5 codes still generic after Phase 2 | **0** |

The brief's "about 70" undercounted: 22 image-status codes (`IMAGE_NOT_FOUND` etc.) also fall back to
`LINK_CHECK`, because `map_issue` only recognises un-prefixed status codes.

After Phase 2, `PAGE_CHECK` / `LINK_CHECK` stay in the registry only as the explicit fallback for a code
`map_issue` doesn't know (a future V5 change). Such rows keep V5's own action text, are counted in the run
summary (`unmapped_v5_codes`), and a test fails if any code in the fixture reaches them.

## 4. Defects found by the audit (beyond the generic fallback)

1. **Broken-target address lost for non-anchor link statuses.** Codes not in `LINK_BROKEN` on canonical, hreflang,
   iframe, script/stylesheet, social-URL and form elements (`ACCESS_DENIED`, `RATE_LIMITED`, `WAF_BLOCKED`,
   `NETWORK_ERROR`, `UNSAFE_DESTINATION`, `VALIDATION_ERROR`, `NOT_VALIDATED`, `REDIRECT_UNRESOLVED`,
   `ROBOTS_BLOCKED`, `INVALID_URL`, `INSECURE_HTTP_LINK`) fall to `PAGE_CHECK` keyed only by template + code,
   so the fix never says *which* address is wrong. Only `category in (LINK, ...)` rows keep the target.
2. **V5 broken images never become `BROKEN_IMAGE`.** `map_issue` checks `code in LINK_BROKEN`, and image codes carry
   the `IMAGE_` prefix, so every V5 broken / redirected-to-broken / wrong-content-type image becomes a generic
   `LINK_CHECK` (medium) instead of `BROKEN_IMAGE` (high, content). `BROKEN_IMAGE` is currently unreachable from V5.
3. **Real-browser vitals labelled as lab data.** `qc6/insights.py::_vitals` says "75th percentile of real-browser
   visits in the latest check (lab data, not field data)". These are QC's own browser visits: neither Lighthouse
   lab runs nor CrUX field data. Fixed by the evidence classification (section 9).
4. **Canonical / hreflang target status reported twice (pre-existing, not changed).** V5 statuses of canonical and
   hreflang elements map to `BROKEN_LINK` / `REDIRECTED_LINK` / `REDIRECT_CHAIN`, while V6's `linkgraph` /
   `site_checks` report the same targets as `CANONICAL_TO_BROKEN` / `HREFLANG_TO_*`. These mappings are already
   specific and changing them would re-key existing fixes for every site, so Phase 2 leaves them unchanged and
   records it as a Phase 3 candidate (section 11).

## 5. Complete mapping inventory

Severity: V5 HIGH -> high, MEDIUM -> medium, LOW -> low, INFO -> low (V6 has no "info"; "critical" is never derived
from V5). Where an existing V6 rule is reused, that rule's severity and dimension apply unchanged.

| # | V5 code | V5 severity | Emitted by (path / category) | Today in V6 | Proposed V6 rule | V6 scope / severity / dimension | Change |
|---|---|---|---|---|---|---|---|
| 1 | `ACCESS_DENIED` | MEDIUM | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | LINK_CHECK, PAGE_CHECK | `LINK_ACCESS_DENIED` (new) | subject / medium / links | **generic -> new rule** |
| 2 | `BROKEN_REDIRECT` | HIGH | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | BROKEN_LINK | `BROKEN_LINK` | subject / high / links | unchanged |
| 3 | `CANONICAL_CROSS_DOMAIN` | MEDIUM | seo / TECH_SEO | PAGE_CHECK | `CANONICAL_CROSS_DOMAIN` (new) | template / medium / technical | **generic -> new rule** |
| 4 | `CANONICAL_OUTSIDE_HEAD` | MEDIUM | seo / TECH_SEO | PAGE_CHECK | `CANONICAL_OUTSIDE_HEAD` (new) | template / medium / technical | **generic -> new rule** |
| 5 | `CHARSET_MISSING` | LOW | seo / TECH_SEO | PAGE_CHECK | `CHARSET_MISSING` (new) | template / low / technical | **generic -> new rule** |
| 6 | `CLASSIFICATION_NEEDS_REVIEW` | INFO | source / SOURCE_PAGE | SKIPPED | `SKIPPED` | - | skipped (internal) |
| 7 | `CLIENT_ERROR` | HIGH | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | BROKEN_LINK | `BROKEN_LINK` | subject / high / links | unchanged |
| 8 | `CONNECTION_FAILED` | HIGH | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | BROKEN_LINK | `BROKEN_LINK` | subject / high / links | unchanged |
| 9 | `DNS_FAILURE` | HIGH | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | BROKEN_LINK | `BROKEN_LINK` | subject / high / links | unchanged |
| 10 | `DUPLICATE_CONTENT` | MEDIUM | cross / CONTENT | PAGE_CHECK | `CONTENT_DUPLICATE` (new) | template / medium / content | **generic -> new rule** |
| 11 | `DUPLICATE_H1` | LOW | cross / ON_PAGE_SEO | H1_DUPLICATE | `H1_DUPLICATE` | subject / low / content | unchanged |
| 12 | `DUPLICATE_META_DESCRIPTION` | LOW | cross / ON_PAGE_SEO | DESCRIPTION_DUPLICATE | `DESCRIPTION_DUPLICATE` | subject / low / content | unchanged |
| 13 | `DUPLICATE_TITLE` | MEDIUM | cross / ON_PAGE_SEO | TITLE_DUPLICATE | `TITLE_DUPLICATE` | page / low / content | unchanged |
| 14 | `GONE` | HIGH | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | BROKEN_LINK | `BROKEN_LINK` | subject / high / links | unchanged |
| 15 | `H1_EMPTY` | LOW | seo / ON_PAGE_SEO | PAGE_CHECK | `H1_EMPTY` (new) | template / low / content | **generic -> new rule** |
| 16 | `H1_MISSING` | MEDIUM | seo / ON_PAGE_SEO | H1_MISSING | `H1_MISSING` | template / medium / content | unchanged |
| 17 | `HEADING_LEVEL_SKIPPED` | INFO | seo / ON_PAGE_SEO | PAGE_CHECK | `HEADING_LEVEL_SKIPPED` (new) | template / low / content | **generic -> new rule** |
| 18 | `HREFLANG_CONFLICT` | MEDIUM | seo / INTERNATIONAL | PAGE_CHECK | `HREFLANG_CONFLICT` (new) | template / medium / technical | **generic -> new rule** |
| 19 | `HREFLANG_INVALID_CODE` | MEDIUM | seo / INTERNATIONAL | PAGE_CHECK | `HREFLANG_INVALID_CODE` (new) | template / medium / technical | **generic -> new rule** |
| 20 | `HREFLANG_MISSING_SELF_REFERENCE` | LOW | seo / INTERNATIONAL | PAGE_CHECK | `HREFLANG_NO_SELF` (new) | template / low / technical | **generic -> new rule** |
| 21 | `HREFLANG_MISSING_X_DEFAULT` | INFO | seo / INTERNATIONAL | PAGE_CHECK | `HREFLANG_NO_X_DEFAULT` (new) | template / low / technical | **generic -> new rule** |
| 22 | `HREFLANG_NOT_RECIPROCAL` | MEDIUM | cross / INTERNATIONAL | PAGE_CHECK | `HREFLANG_NO_RETURN_LINK` (new) | template / medium / technical | **generic -> new rule** |
| 23 | `HTML_EMPTY` | HIGH | seo / CONTENT | PAGE_CHECK | `PAGE_EMPTY` (new) | template / high / content | **generic -> new rule** |
| 24 | `HTML_LANG_MISSING` | LOW | seo / TECH_SEO | PAGE_CHECK | `HTML_LANG_MISSING` (new) | template / low / experience | **generic -> new rule** |
| 25 | `HTML_STRUCTURE_INCOMPLETE` | LOW | seo / TECH_SEO | PAGE_CHECK | `HTML_STRUCTURE_INCOMPLETE` (new) | template / low / technical | **generic -> new rule** |
| 26 | `IMAGE_ACCESS_DENIED` | MEDIUM | image / IMAGE | LINK_CHECK | `LINK_ACCESS_DENIED` (new) | subject / medium / links | **generic -> new rule** |
| 27 | `IMAGE_BROKEN_REDIRECT` | HIGH | image / IMAGE | LINK_CHECK | `BROKEN_IMAGE` | subject / high / content | **generic -> existing rule** |
| 28 | `IMAGE_CLIENT_ERROR` | HIGH | image / IMAGE | LINK_CHECK | `BROKEN_IMAGE` | subject / high / content | **generic -> existing rule** |
| 29 | `IMAGE_CONNECTION_FAILED` | HIGH | image / IMAGE | LINK_CHECK | `BROKEN_IMAGE` | subject / high / content | **generic -> existing rule** |
| 30 | `IMAGE_CONTENT_TYPE_MISMATCH` | HIGH | image / IMAGE | LINK_CHECK | `BROKEN_IMAGE` | subject / high / content | **generic -> existing rule** |
| 31 | `IMAGE_DNS_FAILURE` | HIGH | image / IMAGE | LINK_CHECK | `BROKEN_IMAGE` | subject / high / content | **generic -> existing rule** |
| 32 | `IMAGE_EMPTY` | HIGH | image / IMAGE | LINK_CHECK | `BROKEN_IMAGE` | subject / high / content | **generic -> existing rule** |
| 33 | `IMAGE_GONE` | HIGH | image / IMAGE | LINK_CHECK | `BROKEN_IMAGE` | subject / high / content | **generic -> existing rule** |
| 34 | `IMAGE_NETWORK_ERROR` | MEDIUM | image / IMAGE | LINK_CHECK | `LINK_NOT_VERIFIED` (new) | subject / medium / links | **generic -> new rule** |
| 35 | `IMAGE_NOT_AN_IMAGE` | HIGH | image / IMAGE | LINK_CHECK | `BROKEN_IMAGE` | subject / high / content | **generic -> existing rule** |
| 36 | `IMAGE_NOT_FOUND` | HIGH | image / IMAGE | LINK_CHECK | `BROKEN_IMAGE` | subject / high / content | **generic -> existing rule** |
| 37 | `IMAGE_NOT_VALIDATED` | HIGH | image / IMAGE | LINK_CHECK | `LINK_NOT_VERIFIED` (new) | subject / medium / links | **generic -> new rule** |
| 38 | `IMAGE_RATE_LIMITED` | MEDIUM | image / IMAGE | LINK_CHECK | `LINK_NOT_VERIFIED` (new) | subject / medium / links | **generic -> new rule** |
| 39 | `IMAGE_REDIRECTED` | LOW | image / IMAGE | REDIRECTED_LINK | `REDIRECTED_LINK` | subject / low / links | unchanged |
| 40 | `IMAGE_REDIRECT_LOOP` | HIGH | image / IMAGE | LINK_CHECK | `BROKEN_IMAGE` | subject / high / content | **generic -> existing rule** |
| 41 | `IMAGE_REDIRECT_TO_BROKEN` | HIGH | image / IMAGE | LINK_CHECK | `BROKEN_IMAGE` | subject / high / content | **generic -> existing rule** |
| 42 | `IMAGE_REDIRECT_UNRESOLVED` | MEDIUM | image / IMAGE | LINK_CHECK | `LINK_REDIRECT_UNRESOLVED` (new) | subject / medium / links | **generic -> new rule** |
| 43 | `IMAGE_ROBOTS_BLOCKED` | INFO | image / IMAGE | LINK_CHECK | `LINK_BLOCKED_BY_ROBOTS` (new) | subject / low / links | **generic -> new rule** |
| 44 | `IMAGE_SERVER_ERROR` | HIGH | image / IMAGE | LINK_CHECK | `BROKEN_IMAGE` | subject / high / content | **generic -> existing rule** |
| 45 | `IMAGE_SSL_ERROR` | HIGH | image / IMAGE | LINK_CHECK | `BROKEN_IMAGE` | subject / high / content | **generic -> existing rule** |
| 46 | `IMAGE_TIMEOUT` | MEDIUM | image / IMAGE | LINK_CHECK | `BROKEN_IMAGE` | subject / high / content | **generic -> existing rule** |
| 47 | `IMAGE_UNSAFE_DESTINATION` | MEDIUM | image / IMAGE | LINK_CHECK | `LINK_TO_PRIVATE_ADDRESS` (new) | subject / medium / security | **generic -> new rule** |
| 48 | `IMAGE_VALIDATION_ERROR` | MEDIUM | image / IMAGE | LINK_CHECK | `LINK_NOT_VERIFIED` (new) | subject / medium / links | **generic -> new rule** |
| 49 | `IMAGE_WAF_BLOCKED` | MEDIUM | image / IMAGE | LINK_CHECK | `LINK_NOT_VERIFIED` (new) | subject / medium / links | **generic -> new rule** |
| 50 | `INDEX_SIGNALS_CONFLICT` | MEDIUM | seo / TECH_SEO | PAGE_CHECK | `INDEX_SIGNALS_CONFLICT` (new) | page / medium / technical | **generic -> new rule** |
| 51 | `INSECURE_HTTP_LINK` | LOW/MEDIUM | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | LINK_CHECK, PAGE_CHECK | `LINK_INSECURE_HTTP` (new), `SIGNAL_URL_INSECURE_HTTP` (new) | subject / low / security; subject / medium / technical | **generic -> new rule** |
| 52 | `INTERNAL_NOFOLLOW_LINKS` | LOW | seo / TECH_SEO | PAGE_CHECK | `INTERNAL_NOFOLLOW` (new) | template / low / links | **generic -> new rule** |
| 53 | `INVALID_IMAGE_URL` | MEDIUM | image / IMAGE | LINK_CHECK | `LINK_MALFORMED` (new) | subject / medium / links | **generic -> new rule** |
| 54 | `INVALID_URL` | MEDIUM | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | LINK_CHECK, PAGE_CHECK | `LINK_MALFORMED` (new) | subject / medium / links | **generic -> new rule** |
| 55 | `JS_RENDERING_SUSPECTED` | MEDIUM | seo / TECH_SEO | PAGE_CHECK | `JS_SHELL_SUSPECTED` (new) | template / medium / experience | **generic -> new rule** |
| 56 | `LARGE_IMAGE` | LOW | image / IMAGE | LINK_CHECK | `HEAVY_ASSET` | subject / low / performance | **generic -> existing rule** |
| 57 | `META_DESCRIPTION_MISSING` | MEDIUM | seo / ON_PAGE_SEO | DESCRIPTION_MISSING | `DESCRIPTION_MISSING` | template / low / content | unchanged |
| 58 | `META_DESCRIPTION_TOO_LONG` | LOW | seo / ON_PAGE_SEO | PAGE_CHECK | `DESCRIPTION_TOO_LONG` (new) | template / low / content | **generic -> new rule** |
| 59 | `META_DESCRIPTION_TOO_SHORT` | LOW | seo / ON_PAGE_SEO | DESCRIPTION_TOO_SHORT | `DESCRIPTION_TOO_SHORT` | template / low / content | unchanged |
| 60 | `META_REFRESH` | MEDIUM | seo / TECH_SEO | PAGE_CHECK | `META_REFRESH` (new) | template / medium / technical | **generic -> new rule** |
| 61 | `MISSING_ALT` | MEDIUM | image / IMAGE_SEO | IMAGE_ALT_MISSING | `IMAGE_ALT_MISSING` | template / medium / experience | unchanged |
| 62 | `MISSING_CANONICAL` | LOW | source / SOURCE_PAGE | PAGE_CHECK | `CANONICAL_MISSING` (new) | template / low / technical | **generic -> new rule** |
| 63 | `MISSING_TITLE` | LOW | source / SOURCE_PAGE | TITLE_MISSING | `TITLE_MISSING` | template / high / content | unchanged |
| 64 | `MIXED_CONTENT` | HIGH | seo / TECH_SEO | MIXED_CONTENT | `MIXED_CONTENT` | template / medium / security | unchanged |
| 65 | `MIXED_CONTENT_IMAGE` | MEDIUM | image / IMAGE | MIXED_CONTENT | `MIXED_CONTENT` | template / medium / security | unchanged |
| 66 | `MULTIPLE_CANONICALS` | MEDIUM | source / SOURCE_PAGE | PAGE_CHECK | `CANONICAL_MULTIPLE` (new) | template / medium / technical | **generic -> new rule** |
| 67 | `MULTIPLE_H1` | LOW | seo / ON_PAGE_SEO | H1_MULTIPLE | `H1_MULTIPLE` | template / low / content | unchanged |
| 68 | `MULTIPLE_META_DESCRIPTIONS` | LOW | seo / ON_PAGE_SEO | PAGE_CHECK | `DESCRIPTION_MULTIPLE` (new) | template / low / technical | **generic -> new rule** |
| 69 | `MULTIPLE_TITLE_TAGS` | MEDIUM | seo / ON_PAGE_SEO | PAGE_CHECK | `TITLE_MULTIPLE` (new) | template / medium / technical | **generic -> new rule** |
| 70 | `NETWORK_ERROR` | MEDIUM | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | LINK_CHECK, PAGE_CHECK | `LINK_NOT_VERIFIED` (new) | subject / medium / links | **generic -> new rule** |
| 71 | `NOINDEX_IN_SITEMAP` | HIGH | seo / TECH_SEO | NOINDEX_IN_SITEMAP | `NOINDEX_IN_SITEMAP` | page / high / technical | unchanged |
| 72 | `NON_HTML_SOURCE` | INFO | source / SOURCE_PAGE | PAGE_CHECK | `SITEMAP_URL_NOT_HTML` (new) | page / low / technical | **generic -> new rule** |
| 73 | `NOT_FOUND` | HIGH | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | BROKEN_LINK | `BROKEN_LINK` | subject / high / links | unchanged |
| 74 | `NOT_IN_SITEMAP` | INFO | sitemap / SITEMAP | PAGE_CHECK | `NOT_IN_SITEMAP` (new) | template / low / technical | **generic -> new rule** |
| 75 | `NOT_VALIDATED` | HIGH | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | LINK_CHECK, PAGE_CHECK | `LINK_NOT_VERIFIED` (new) | subject / medium / links | **generic -> new rule** |
| 76 | `NO_LINKS_EXTRACTED` | MEDIUM | source / SOURCE_PAGE | PAGE_CHECK | `PAGE_NO_LINKS` (new) | template / medium / links | **generic -> new rule** |
| 77 | `OPEN_GRAPH_INCOMPLETE` | LOW | seo / ON_PAGE_SEO | PAGE_CHECK | `OPEN_GRAPH_INCOMPLETE` (new) | template / low / content | **generic -> new rule** |
| 78 | `ORPHAN_PAGE` | LOW | cross / TECH_SEO | PAGE_CHECK | `ORPHAN_PAGE` (new) | template / low / links | **generic -> new rule** |
| 79 | `PAGE_NOFOLLOW` | MEDIUM | seo / TECH_SEO | PAGE_CHECK | `PAGE_NOFOLLOW` (new) | template / medium / links | **generic -> new rule** |
| 80 | `PAGE_TRUNCATED` | HIGH | source / SOURCE_PAGE | PAGE_CHECK | `PAGE_TOO_LARGE_TO_AUDIT` (new) | page / high / technical | **generic -> new rule** |
| 81 | `RATE_LIMITED` | MEDIUM | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | LINK_CHECK, PAGE_CHECK | `LINK_NOT_VERIFIED` (new) | subject / medium / links | **generic -> new rule** |
| 82 | `REDIRECTED` | LOW | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | REDIRECTED_LINK | `REDIRECTED_LINK` | subject / low / links | unchanged |
| 83 | `REDIRECT_CHAIN` | MEDIUM | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | REDIRECT_CHAIN | `REDIRECT_CHAIN` | subject / medium / links | unchanged |
| 84 | `REDIRECT_LOOP` | HIGH | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | REDIRECT_LOOP | `REDIRECT_LOOP` | subject / high / links | unchanged |
| 85 | `REDIRECT_TO_BROKEN` | HIGH | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | BROKEN_LINK | `BROKEN_LINK` | subject / high / links | unchanged |
| 86 | `REDIRECT_UNRESOLVED` | MEDIUM | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | LINK_CHECK, PAGE_CHECK | `LINK_REDIRECT_UNRESOLVED` (new) | subject / medium / links | **generic -> new rule** |
| 87 | `ROBOTS_BLOCKED` | INFO | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | LINK_CHECK, PAGE_CHECK | `LINK_BLOCKED_BY_ROBOTS` (new) | subject / low / links | **generic -> new rule** |
| 88 | `SERVER_ERROR` | HIGH | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | BROKEN_LINK | `BROKEN_LINK` | subject / high / links | unchanged |
| 89 | `SITEMAP_DUPLICATE_URLS` | LOW | sitemap / SITEMAP | PAGE_CHECK | `SITEMAP_DUPLICATE_URLS` (new) | subject / low / technical | **generic -> new rule** |
| 90 | `SITEMAP_FETCH_FAILED` | HIGH | sitemap / SITEMAP | PAGE_CHECK | `SITEMAP_UNAVAILABLE` (new) | subject / high / technical | **generic -> new rule** |
| 91 | `SITEMAP_LASTMOD_FUTURE` | LOW | sitemap / SITEMAP | PAGE_CHECK | `SITEMAP_LASTMOD_FUTURE` (new) | subject / low / technical | **generic -> new rule** |
| 92 | `SITEMAP_LASTMOD_INVALID` | LOW | sitemap / SITEMAP | PAGE_CHECK | `SITEMAP_LASTMOD_INVALID` (new) | subject / low / technical | **generic -> new rule** |
| 93 | `SITEMAP_LASTMOD_MISSING` | INFO | sitemap / SITEMAP | PAGE_CHECK | `SITEMAP_LASTMOD_MISSING` (new) | subject / low / technical | **generic -> new rule** |
| 94 | `SITEMAP_TOO_LARGE` | HIGH | sitemap / SITEMAP | PAGE_CHECK | `SITEMAP_TOO_LARGE` (new) | subject / high / technical | **generic -> new rule** |
| 95 | `SITEMAP_URL_HAS_PARAMETERS` | LOW | url / URL_STRUCTURE | PAGE_CHECK | `SITEMAP_URL_PARAMETERS` (new) | page / low / technical | **generic -> new rule** |
| 96 | `SITEMAP_URL_NOT_CANONICAL` | MEDIUM | source / SOURCE_PAGE | CANONICAL_ELSEWHERE | `CANONICAL_ELSEWHERE` | page / medium / technical | unchanged |
| 97 | `SITEMAP_URL_REDIRECTS` | MEDIUM | source / SOURCE_PAGE | PAGE_CHECK | `SITEMAP_URL_REDIRECTS` (new) | page / medium / technical | **generic -> new rule** |
| 98 | `SLOW_RESPONSE` | LOW | source / SOURCE_PAGE | SLOW_SERVER | `SLOW_SERVER` | template / medium / performance | unchanged |
| 99 | `SOFT_404` | HIGH | source / SOURCE_PAGE | PAGE_CHECK | `SOFT_404` (new) | page / high / technical | **generic -> new rule** |
| 100 | `SOURCE_ACCESS_DENIED` | HIGH | source / SOURCE_PAGE | PAGE_CHECK | `PAGE_CLIENT_ERROR` (new) | page / high / technical | **generic -> new rule** |
| 101 | `SOURCE_BROKEN_REDIRECT` | HIGH | source / SOURCE_PAGE | PAGE_CHECK | `PAGE_UNREACHABLE` (new) | page / high / technical | **generic -> new rule** |
| 102 | `SOURCE_CLIENT_ERROR` | HIGH | source / SOURCE_PAGE | PAGE_CHECK | `PAGE_CLIENT_ERROR` (new) | page / high / technical | **generic -> new rule** |
| 103 | `SOURCE_FETCH_FAILED` | HIGH | source / SOURCE_PAGE | PAGE_CHECK | `PAGE_UNREACHABLE` (new) | page / high / technical | **generic -> new rule** |
| 104 | `SOURCE_NOT_FOUND` | HIGH | source / SOURCE_PAGE | PAGE_NOT_FOUND | `PAGE_NOT_FOUND` | page / critical / technical | unchanged |
| 105 | `SOURCE_ROBOTS_BLOCKED` | MEDIUM | source / SOURCE_PAGE | PAGE_CHECK | `SITEMAP_URL_BLOCKED_BY_ROBOTS` (new) | page / medium / technical | **generic -> new rule** |
| 106 | `SOURCE_SERVER_ERROR` | HIGH | source / SOURCE_PAGE | PAGE_SERVER_ERROR | `PAGE_SERVER_ERROR` | page / critical / technical | unchanged |
| 107 | `SOURCE_TIMEOUT` | HIGH | source / SOURCE_PAGE | PAGE_CHECK | `PAGE_UNREACHABLE` (new) | page / high / technical | **generic -> new rule** |
| 108 | `SOURCE_UNSAFE` | MEDIUM | source / SOURCE_PAGE | PAGE_CHECK | `SITEMAP_URL_PRIVATE` (new) | page / medium / security | **generic -> new rule** |
| 109 | `SOURCE_WAF_BLOCKED` | MEDIUM | source / SOURCE_PAGE | ACCESS_CHALLENGED | `ACCESS_CHALLENGED` | subject / high / technical | unchanged |
| 110 | `SSL_ERROR` | HIGH | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | BROKEN_LINK | `BROKEN_LINK` | subject / high / links | unchanged |
| 111 | `STRUCTURED_DATA_INVALID` | MEDIUM | seo / TECH_SEO | PAGE_CHECK | `SCHEMA_JSON_INVALID` (new) | template / medium / content | **generic -> new rule** |
| 112 | `STRUCTURED_DATA_MISSING` | INFO | seo / TECH_SEO | PAGE_CHECK | `SCHEMA_MISSING` (new) | template / low / content | **generic -> new rule** |
| 113 | `STRUCTURED_DATA_NO_CONTEXT` | MEDIUM | seo / TECH_SEO | PAGE_CHECK | `SCHEMA_FIELD_MISSING` | template / medium / content | **generic -> existing rule** |
| 114 | `STRUCTURED_DATA_NO_TYPE` | MEDIUM | seo / TECH_SEO | PAGE_CHECK | `SCHEMA_FIELD_MISSING` | template / medium / content | **generic -> existing rule** |
| 115 | `THIN_CONTENT` | LOW | seo / CONTENT | PAGE_CHECK | `THIN_CONTENT` (new) | template / low / content | **generic -> new rule** |
| 116 | `TIMEOUT` | MEDIUM | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | BROKEN_LINK | `BROKEN_LINK` | subject / high / links | unchanged |
| 117 | `TITLE_TOO_LONG` | LOW | seo / ON_PAGE_SEO | PAGE_CHECK | `TITLE_TOO_LONG` (new) | template / low / content | **generic -> new rule** |
| 118 | `TITLE_TOO_SHORT` | LOW | seo / ON_PAGE_SEO | TITLE_TOO_SHORT | `TITLE_TOO_SHORT` | template / low / content | unchanged |
| 119 | `TRAILING_SLASH_DUPLICATE` | MEDIUM | cross / URL_STRUCTURE | PAGE_CHECK | `SITEMAP_SLASH_DUPLICATE` (new) | template / medium / technical | **generic -> new rule** |
| 120 | `UNSAFE_DESTINATION` | MEDIUM | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | LINK_CHECK, PAGE_CHECK | `LINK_TO_PRIVATE_ADDRESS` (new) | subject / medium / security | **generic -> new rule** |
| 121 | `URL_DOUBLE_SLASH` | LOW | url / URL_STRUCTURE | PAGE_CHECK | `URL_DOUBLE_SLASH` (new) | template / low / technical | **generic -> new rule** |
| 122 | `URL_HAS_UNDERSCORES` | INFO | url / URL_STRUCTURE | URL_UNDERSCORES | `URL_UNDERSCORES` | template / low / technical | unchanged |
| 123 | `URL_HAS_UPPERCASE` | LOW | url / URL_STRUCTURE | URL_UPPERCASE | `URL_UPPERCASE` | template / low / technical | unchanged |
| 124 | `URL_TOO_LONG` | LOW | url / URL_STRUCTURE | URL_TOO_LONG | `URL_TOO_LONG` | template / low / technical | unchanged |
| 125 | `VALIDATION_ERROR` | MEDIUM | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | LINK_CHECK, PAGE_CHECK | `LINK_NOT_VERIFIED` (new) | subject / medium / links | **generic -> new rule** |
| 126 | `VIEWPORT_MISSING` | MEDIUM | seo / TECH_SEO | PAGE_CHECK | `VIEWPORT_MISSING` (new) | template / medium / experience | **generic -> new rule** |
| 127 | `WAF_BLOCKED` | MEDIUM | link / CANONICAL, FORM, HREFLANG, IFRAME, LINK, METADATA_URL, RESOURCE | LINK_CHECK, PAGE_CHECK | `LINK_NOT_VERIFIED` (new) | subject / medium / links | **generic -> new rule** |


### 5.1 Severity decisions

New deviations introduced by the proposal (everything else follows the V5 severity exactly):

| V5 code | V5 | V6 rule | V6 | Reason |
|---|---|---|---|---|
| `NOT_VALIDATED`, `IMAGE_NOT_VALIDATED` | HIGH | `LINK_NOT_VERIFIED` | medium | V5 uses HIGH because its *audit* is incomplete, not because the site is broken; the target's status is unknown. Same rule as the other "QC couldn't verify" codes, which V5 rates MEDIUM |
| `IMAGE_TIMEOUT` | MEDIUM | `BROKEN_IMAGE` | high | Consistent with today's `TIMEOUT` -> `BROKEN_LINK` (high) for links; an image that doesn't load in time is a visibly broken image |

Pre-existing deviations in mappings Phase 2 does **not** change (kept so existing fixes keep their severity):

| V5 code | V5 | V6 rule | V6 |
|---|---|---|---|
| `TIMEOUT` | MEDIUM | `BROKEN_LINK` | high |
| `SOURCE_WAF_BLOCKED` | MEDIUM | `ACCESS_CHALLENGED` | high |
| `SOURCE_NOT_FOUND` | HIGH | `PAGE_NOT_FOUND` | critical |
| `SOURCE_SERVER_ERROR` | HIGH | `PAGE_SERVER_ERROR` | critical |
| `MISSING_TITLE` | LOW | `TITLE_MISSING` | high |
| `SLOW_RESPONSE` | LOW | `SLOW_SERVER` | medium |
| `META_DESCRIPTION_MISSING` | MEDIUM | `DESCRIPTION_MISSING` | low |
| `MIXED_CONTENT` | HIGH | `MIXED_CONTENT` | medium |
| `DUPLICATE_TITLE` | MEDIUM | `TITLE_DUPLICATE` | low |

### 5.2 Reuse decisions

| V5 code | Reused V6 rule | Why it's equivalent |
|---|---|---|
| `IMAGE_<broken status>` (14 codes) | `BROKEN_IMAGE` | Same meaning; fixes defect 2 |
| `IMAGE_REDIRECTED` | `REDIRECTED_LINK` | Already mapped today |
| `LARGE_IMAGE` | `HEAVY_ASSET` | Same meaning and same subject (the normalised image URL), so it merges with `page_weight`'s finding for the same file. V5's threshold is 300 KB, `page_weight`'s image budget 1 MB; the V5 detail (size in KB) is kept in evidence |
| `STRUCTURED_DATA_NO_CONTEXT`, `STRUCTURED_DATA_NO_TYPE` | `SCHEMA_FIELD_MISSING` with subject `@context` / `@type` | The rule's title is "structured data without {subject}"; the subject keeps the two apart |

Not reused, on purpose (the evidence differs):

* `JS_RENDERING_SUSPECTED` -> new `JS_SHELL_SUSPECTED`, not `CONTENT_ONLY_AFTER_JS`: V5 *suspects* an app shell from
  word / script counts in the raw HTML; `CONTENT_ONLY_AFTER_JS` is *observed* by comparing a real browser render.
* `TITLE_TOO_LONG` (characters) stays separate from `TITLE_OVER_PIXELS` (pixel width); `META_DESCRIPTION_TOO_LONG`
  from `DESCRIPTION_OVER_PIXELS`. Different measurements that can disagree.
* `UNSAFE_DESTINATION` -> new `LINK_TO_PRIVATE_ADDRESS` (subject: the address), not `LINK_TO_LOCALHOST`
  (template scope, from an HTML scan of localhost literals): a resolved-IP check, keyed by target.
* `SITEMAP_URL_HAS_PARAMETERS` -> new `SITEMAP_URL_PARAMETERS`, not `PARAMETER_URL_INDEXABLE` (which is about
  indexable parameter URLs anywhere, from V6's indexability).

### 5.3 The brief's checklist against what V5 actually produces

| Brief item | V5 evidence | Phase 2 outcome |
|---|---|---|
| Missing / multiple canonical, cross-domain | `MISSING_CANONICAL`, `MULTIPLE_CANONICALS`, `CANONICAL_CROSS_DOMAIN` | new rules |
| Invalid canonical target | none in V5 | already V6-native: `CANONICAL_INVALID`, `CANONICAL_RELATIVE`, `CANONICAL_HAS_FRAGMENT` |
| Canonical target redirects / errors / noindex / chains | V5 status of the canonical element | already specific (`BROKEN_LINK` etc.) + V6-native `CANONICAL_TO_*`; see defect 4 |
| Exact duplicate content / trailing-slash duplicates | `DUPLICATE_CONTENT`, `TRAILING_SLASH_DUPLICATE` | new rules |
| Near-duplicate / semantic similarity | none in V5 | already V6-native: `NEAR_DUPLICATE`, `SEMANTIC_SIMILAR` |
| Duplicate titles / descriptions / H1 | `DUPLICATE_*` | already specific |
| Title too long, multiple titles, description too long / multiple | V5 codes | new rules |
| Empty / multiple / missing / duplicate H1, skipped levels | V5 codes | `H1_EMPTY`, `HEADING_LEVEL_SKIPPED` new; others already specific |
| Invalid heading structure (other than skips) | none in V5 | unsupported: V5 only detects skipped levels |
| Thin content, soft 404, empty content | `THIN_CONTENT`, `SOFT_404`, `HTML_EMPTY` | new rules |
| Open Graph missing / incomplete | `OPEN_GRAPH_INCOMPLETE` (one code for both) | new rule; the missing tags are in evidence |
| Invalid Open Graph image / URL | only the HTTP status of `og:*` URLs (element `SOCIAL_URL`) | broken -> `BROKEN_LINK` (today); other statuses -> new link rules. No URL-format check in V5: unsupported |
| Missing / invalid JSON-LD, no @context / @type | `STRUCTURED_DATA_*` | new / reused rules |
| Invalid schema fields, missing required properties, invalid types | none in V5 | already V6-native: `SCHEMA_FIELD_MISSING`, `SCHEMA_VALUE_INVALID`, `SCHEMA_RECOMMENDED_MISSING` |
| Sitemap URLs redirecting / erroring / duplicate / parameterised / bad lastmod / missing from sitemap | `SITEMAP_*`, `SOURCE_*`, `NOT_IN_SITEMAP` | new rules (errors 404/5xx already specific) |
| Hreflang return links / invalid codes / x-default / conflicts / self-reference | `HREFLANG_*` | new rules |

## 6. Code paths affected

**Issue mapping and identity**
* `qc6/workers/coverage.py::map_issue` (the mapping), the import loop at `run_coverage` (~line 601).
* `qc6/domain/rules.py` (new rules, `source_codes` metadata), `qc6/workers/analysis.py::apply` (legacy identity),
  `close_run` (unchanged: works on the renamed rows).
* `qc6/workers/analysis.py::CROSS_PAGE_SUBJECTS` lists V5 codes as `PAGE_CHECK` subjects (`ORPHAN_PAGE`,
  `NOT_IN_SITEMAP`, `DUPLICATE_CONTENT`, `TRAILING_SLASH_DUPLICATE`, `SITEMAP_*` …) so spot checks skip them; the
  new rules must join `CROSS_PAGE_RULES`, or spot checks would start judging site-wide problems.
* `qc6/opportunity.py::CONTENT_SUBJECTS` reads `PAGE_CHECK` subjects `THIN_CONTENT` / `DUPLICATE_CONTENT`: must
  read the new rules (and the legacy form for older runs).
* `qc6/internal_tickets.py` and `qc6/smt_report.py` special-case `PAGE_CHECK` / `LINK_CHECK` (use stored texts
  instead of the rule's `why`): nothing to change, the new rules use their own texts; ticket group names
  (`internal_tickets.GROUP`) gain entries for the new rules.
* `qc6/components.py` (component per rule) - check defaults for the new rules.

**Reads that need no change** (they use `fixes.rule / title / severity / dimension / texts` generically):
`qc6/repo/fixes.py`, `qc6/repo/dashboard.py`, `qc6/repo/pages.py`, `qc6/export.py`, `qc6/report.py`,
`qc6/report_package.py`, `qc6/feed.py`, `qc6/compare.py`, `qc6/notify.py`, `qc6/metrics.py`, `qc6/inventory.py`,
`qc6/automation.py`, `qc6/crawl_file.py`. They will be covered by the export tests, not edited.

**Performance evidence**
* Producers: `qc6/workers/extras.py` (`pagespeed`, `lighthouse`, `run_extras`), `qc6/workers/visit.py` /
  `visit_stage.py` (browser vitals), `qc6/workers/coverage.py` (`SLOW_SERVER` from V5 `response_time_ms`,
  `PAGE_CO2_HIGH`), `qc6/page_weight.py` (`PAGE_WEIGHT_HEAVY`, `PAGE_JS_HEAVY`, `HEAVY_ASSET`).
* Readers: `qc6/insights.py::_vitals` (+ `web/src/views/Insights.tsx`), `web/src/views/Page.tsx` (per-page
  vitals), issue details (`web/src/views/Fix*` via `/api/fixes/{id}` evidence), CSV/XLSX (`qc6/export.py`,
  `qc6/smt_report.py`), the run summary (`extras_report`).

## 7. Migrations

**No schema migration is required.** The new rules are rows in the Python registry; `fixes.rule` is free text;
`fix_events.kind` has no CHECK constraint (a `remapped` event needs none); evidence lives in `findings.evidence`
JSONB. Historical identity is handled in code at the next run (section 8), so no offline rewrite of production data
is needed. If review prefers an eager data migration, section 8.4 describes one.

## 8. Historical issue identity — proposed strategy (for review)

### 8.1 The problem

`fix_key = sha1(rule | basis)`. A generic finding today is keyed as
`PAGE_CHECK | t:<template>|<V5 code>` (template scope) or `LINK_CHECK | s:<V5 code>|<target>` (subject scope).
Remapping changes the rule, so the key changes. Without care, the next run would:
1. create a brand-new fix under the specific rule (history "first seen" resets to today), and
2. leave the old generic fix unseen, so `close_run` marks it **verified**, a false "fixed" signal.

### 8.2 Proposal: re-key in place on the next run ("legacy alias")

* Each new mapping knows the key the same finding had before (`legacy_key`), computed with the old formula:
  `PAGE_CHECK|t:<tid>|<code>` (or `p:<path pattern>|<code>` with no template) and `LINK_CHECK|s:<code>|<target>`.
* In `apply()`, before the upsert, one bulk query per run finds fixes of this site whose `fix_key` is a legacy key
  of a group in this batch and where no fix with the new key exists yet. Each is **updated in place**: `fix_key`,
  `rule`, `severity`, `dimension`, `scope`, `subject` move to the new rule; `id`, `status`, `first_seen_run`,
  assignee, tickets, notes, all `findings` and all `fix_events` stay. A `fix_events` row `kind = 'remapped'`
  records `{old_rule, old_key, old_subject, v5_code}`.
* The normal upsert then hits `ON CONFLICT (site_id, fix_key)` on the renamed row and updates title, texts, page
  count and `last_seen_run` exactly as for any recurring fix. Lifecycle rules (open / regressed / verified) apply
  unchanged: a `verified` legacy fix that is found again re-opens as **regressed**, as it would have before.
* Cost: one `SELECT ... WHERE site_id = $1 AND fix_key = ANY($2)` plus one `UPDATE ... FROM unnest(...)` per
  run, using the existing unique index. No per-finding queries.

### 8.3 Cases

| Case | Behaviour |
|---|---|
| 1 legacy fix -> 1 new fix (template-scope codes: all `PAGE_CHECK` cases with a template-scope target) | renamed in place; full history kept |
| 1 legacy fix -> N new fixes (defect 1: `PAGE_CHECK` per template that now splits per target address) | the legacy fix is renamed to the new fix of the first target (sorted), its event says `split into N`; the other targets are new fixes |
| `LINK_CHECK` (subject = code + target) -> new subject rule (target) | 1:1, renamed |
| New key already exists (rename ran before, or a reused rule like `BROKEN_IMAGE` / `HEAVY_ASSET` / `SCHEMA_FIELD_MISSING` already has that key) | no rename; the legacy fix is closed by `close_run` as today. Its findings stay attached to it for the runs it covered. Recorded with a `superseded` event pointing at the surviving fix so it isn't read as "fixed" |
| Code not seen in the new run | legacy fix closes normally (`verified`), which is correct: V5 no longer reports it |
| Spot checks (`apply(spot=True)`) | the same rename runs, so a spot check can't create a duplicate either |
| Older runs' reports | unchanged: findings are per run and keep pointing at the same fix id, which now carries the specific rule |
| Fresh database | no legacy rows; the lookup returns nothing |

### 8.4 Alternative (not proposed): eager data migration

A Python migration step could re-key every existing generic fix at deploy time. It needs the old key formula in
Python (PostgreSQL has no built-in SHA-1 without `pgcrypto`), runs over all sites at once, and must re-render
texts without the run context. The lazy alias does the same per site at its next check with full context and no
deploy-time data rewrite, so it is preferred.

### 8.5 Rollback

* Code rollback alone is unsafe after renames: the old code would key the same findings as `PAGE_CHECK` again and
  create duplicates while the renamed fixes get verified.
* `scripts/phase2_identity_rollback.py` (to be written with the change) reverses renames from the `remapped`
  events (`fix_key`, `rule`, `severity`, `dimension`, `scope`, `subject` restored), per site or for all, in one
  transaction, with a dry-run mode. Tested against a database with renamed fixes.

## 9. Performance evidence — audit and proposal

| Measurement | Produced by | Stored | Shown | Label today | Proposed `evidence_type` |
|---|---|---|---|---|---|
| Lighthouse category scores, lab LCP (`lcp_ms`) via PageSpeed Insights | `extras.pagespeed` (strategy `mobile`) | run summary `extras_report`; `LAB_PERFORMANCE` / `LAB_ACCESSIBILITY` evidence `{lighthouse: scores}` | issue details; run summary | "in a lab test" (rule title only) | **LAB**, source `PageSpeed Insights`, device `mobile` |
| Same from local Lighthouse | `extras.lighthouse` | same | same | same | **LAB**, source `Lighthouse (local)` |
| CrUX p75 LCP / CLS / INP / FCP / TTFB + rating, page or origin | `extras.pagespeed` (`loadingExperience`, fallback `originLoadingExperience`) | `FIELD_EXPERIENCE_POOR` evidence `{pagespeed_field}` (page scope only); `extras_report` | issue details | "Real visitors find ... slow" | **FIELD**, source `CrUX via PageSpeed Insights`, `scope` page / origin, p75; PSI gives no sample size or collection period: recorded as a limitation, not invented |
| LCP / CLS / INP / FCP / TTFB of QC's own browser visits | `visit.py` (web-vitals in Playwright), per visit and device | `visits.vitals`; `LAYOUT_SHIFT` / `SLOW_MAIN_CONTENT` / `SLOW_RESPONSE_TO_TAP` evidence `{device, vitals}` | Insights "Speed and stability by page type" (p75 across visits), Page view, issue details | "real-browser visits ... (lab data, not field data)" — contradictory | **REAL_BROWSER**, source `QC browser visit`, device, visits counted (`n`) for p75 |
| Server response time | V5 crawl `response_time_ms` -> `SLOW_RESPONSE` -> `SLOW_SERVER` | evidence detail text only ("4120 ms") | issue details | none | **CRAWLER_ESTIMATE**, source `QC crawler`, single request from QC's server |
| Page weight, JS weight, heavy files | `page_weight.py` (Content-Length sums) | `PAGE_WEIGHT_HEAVY` / `PAGE_JS_HEAVY` / `HEAVY_ASSET` fields | issue details | none | **CRAWLER_ESTIMATE**, limitation "transfer sizes from headers; not a browser load" |
| CO2 per view | coverage (`PAGE_CO2_HIGH`, model on bytes) | fields | issue details | none | **CRAWLER_ESTIMATE**, limitation "model estimate" |

Proposal:
* `qc6/evidence.py`: `EvidenceType` (`FIELD`, `LAB`, `REAL_BROWSER`, `CRAWLER_ESTIMATE`) and `measurement(metric,
  value, unit, type, source, measured_at=None, device=None, sample=None, scope=None, limitations=None)` returning a
  dict with only the fields actually known. Producers add `evidence["measurements"] = [...]`; existing evidence
  keys stay, so old readers keep working.
* Readers show the type next to every value (badge: Field / Lab / Real browser / Crawler estimate). Field and lab
  values are never combined in one figure; the Insights vitals card says "QC browser visits (real browser, not
  field data from real users)".
* Exports: findings / fix CSV and XLSX gain `evidence_type` and `evidence_source` columns, filled from
  `measurements` (empty when a finding has none).

## 10. Benchmarks planned

Mapping cost measured separately from crawl and report time: `map_issue` + rename lookup over the issue rows of
5K and 10K-page runs (the Phase 1 benchmark site), reported as ms total and µs per issue row.

## 11. Out of scope / Phase 3 candidates

* Defect 4 (canonical / hreflang target status reported by two rules).
* Severity of existing rules (section 5.1, second table): unchanged by design.
* Invalid heading structure beyond skipped levels and Open Graph URL-format checks: no V5 evidence.
