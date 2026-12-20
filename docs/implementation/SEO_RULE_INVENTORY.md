# SEO rule inventory (generated from the code)

Generated from `qc6/domain/rules.py` (`RULES`), `qc6/domain/rule_checkers.py` (`CHECKERS`) and `qc6/workers/analysis.py` (`judged_site_wide`) on `main` `203a37c`.

- **Every rule row is implemented behaviour.**
- The *Element* column is the **proposed** grouping for the per-page status (planned, not implemented).

**193 rules, 27 checkers.** 134 rules fall into the 12 proposed SEO elements; the other 59 (security headers, page weight, real-browser experience, robots.txt file, sitemap files, environment URLs, lab tools, journeys) stay outside the SEO view and are unchanged.

| Element (proposed) | Rules |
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
| — not an SEO element | 59 |

Columns:

- **Severity, Dimension, Scope:** as stored on the rule.
- **Checker:** the producer that decides the rule (used by fix verification).
- **Level:** what one run of that checker inspects.
- **Judged:** `page` means any check that inspected the page; `site-wide` means only a whole-site, uncut check in which every page answered.
- **V5 codes absorbed:** the V5 issue codes the rule absorbs (Phase 2 mapping).

| Element (proposed) | Rule | Severity | Dimension | Scope | Checker | Level | Judged | V5 codes absorbed |
|---|---|---|---|---|---|---|---|---|
| Response | `META_REFRESH` | medium | technical | template | v5_page | page | page | META_REFRESH |
| Response | `PAGE_CLIENT_ERROR` | high | technical | page | v5_page | page | page | SOURCE_ACCESS_DENIED, SOURCE_CLIENT_ERROR |
| Response | `PAGE_NOT_FOUND` | critical | technical | page | v5_page | page | page |  |
| Response | `PAGE_SERVER_ERROR` | critical | technical | page | v5_page | page | page |  |
| Response | `PAGE_TOO_LARGE_TO_AUDIT` | high | technical | page | v5_page | page | page | PAGE_TRUNCATED |
| Response | `PAGE_UNREACHABLE` | high | technical | page | v5_page | page | page | SOURCE_BROKEN_REDIRECT, SOURCE_FETCH_FAILED, SOURCE_TIMEOUT |
| Response | `SLOW_SERVER` | medium | performance | template | v5_page | page | page |  |
| Response | `SOFT_404` | high | technical | page | v5_page | page | page | SOFT_404 |
| Indexing and robots | `GOOGLE_NOT_INDEXED` | high | technical | page | url_inspection | page | page |  |
| Indexing and robots | `INDEX_SIGNALS_CONFLICT` | medium | technical | page | v5_page | page | page | INDEX_SIGNALS_CONFLICT |
| Indexing and robots | `NOINDEX_IN_SITEMAP` | high | technical | page | v5_page | page | site-wide |  |
| Indexing and robots | `PAGE_NOFOLLOW` | medium | links | template | v5_page | page | page | PAGE_NOFOLLOW |
| Indexing and robots | `PAGINATION_NOINDEX` | medium | technical | template | page_checks | page | page |  |
| Indexing and robots | `PARAMETER_URL_INDEXABLE` | medium | technical | template | link_graph | whole site | page |  |
| Indexing and robots | `ROBOTS_OUTSIDE_HEAD` | high | technical | template | seo_scan | page | page |  |
| Indexing and robots | `SITEMAP_URL_BLOCKED_BY_ROBOTS` | medium | technical | page | v5_page | page | page | SOURCE_ROBOTS_BLOCKED |
| Indexing and robots | `SNIPPET_BLOCKED` | medium | content | template | seo_scan | page | page |  |
| Title | `TITLE_DUPLICATE` | low | content | page | v5_cross_page | whole site | site-wide |  |
| Title | `TITLE_MISSING` | high | content | template | v5_page | page | page |  |
| Title | `TITLE_MULTIPLE` | medium | technical | template | v5_page | page | page | MULTIPLE_TITLE_TAGS |
| Title | `TITLE_OUTSIDE_HEAD` | high | technical | template | seo_scan | page | page |  |
| Title | `TITLE_OVER_PIXELS` | low | content | page | seo_scan | page | page |  |
| Title | `TITLE_SAME_AS_H1` | low | content | page | seo_scan | page | page |  |
| Title | `TITLE_TOO_LONG` | low | content | template | v5_page | page | page | TITLE_TOO_LONG |
| Title | `TITLE_TOO_SHORT` | low | content | template | v5_page | page | page |  |
| Meta description | `DESCRIPTION_DUPLICATE` | low | content | subject | v5_cross_page | whole site | site-wide |  |
| Meta description | `DESCRIPTION_MISSING` | low | content | template | v5_page | page | page |  |
| Meta description | `DESCRIPTION_MULTIPLE` | low | technical | template | v5_page | page | page | MULTIPLE_META_DESCRIPTIONS |
| Meta description | `DESCRIPTION_OUTSIDE_HEAD` | medium | technical | template | seo_scan | page | page |  |
| Meta description | `DESCRIPTION_OVER_PIXELS` | low | content | page | seo_scan | page | page |  |
| Meta description | `DESCRIPTION_TOO_LONG` | low | content | template | v5_page | page | page | META_DESCRIPTION_TOO_LONG |
| Meta description | `DESCRIPTION_TOO_SHORT` | low | content | template | v5_page | page | page |  |
| Canonical | `CANONICAL_CHAIN` | medium | technical | template | link_graph | whole site | site-wide |  |
| Canonical | `CANONICAL_CROSS_DOMAIN` | medium | technical | template | v5_page | page | page | CANONICAL_CROSS_DOMAIN |
| Canonical | `CANONICAL_ELSEWHERE` | medium | technical | page | v5_page | page | site-wide |  |
| Canonical | `CANONICAL_HAS_FRAGMENT` | medium | technical | template | seo_scan | page | page |  |
| Canonical | `CANONICAL_INVALID` | high | technical | template | seo_scan | page | page |  |
| Canonical | `CANONICAL_MISSING` | low | technical | template | v5_page | page | page | MISSING_CANONICAL |
| Canonical | `CANONICAL_MULTIPLE` | medium | technical | template | v5_page | page | page | MULTIPLE_CANONICALS |
| Canonical | `CANONICAL_OUTSIDE_HEAD` | medium | technical | template | v5_page | page | page | CANONICAL_OUTSIDE_HEAD |
| Canonical | `CANONICAL_RELATIVE` | medium | technical | template | seo_scan | page | page |  |
| Canonical | `CANONICAL_TO_BROKEN` | high | technical | template | link_graph | whole site | site-wide |  |
| Canonical | `CANONICAL_TO_NOINDEX` | high | technical | template | link_graph | whole site | site-wide |  |
| Canonical | `CANONICAL_TO_REDIRECT` | medium | technical | template | link_graph | whole site | site-wide |  |
| Canonical | `GOOGLE_OTHER_CANONICAL` | medium | technical | page | url_inspection | page | page |  |
| Canonical | `PAGINATION_CANONICAL_TO_FIRST` | high | technical | template | page_checks | page | page |  |
| Address and sitemap | `DEEP_PAGE` | low | links | template | link_graph | whole site | site-wide |  |
| Address and sitemap | `NOT_IN_SITEMAP` | low | technical | template | v5_cross_page | whole site | site-wide | NOT_IN_SITEMAP |
| Address and sitemap | `SITEMAP_SLASH_DUPLICATE` | medium | technical | template | v5_cross_page | whole site | site-wide | TRAILING_SLASH_DUPLICATE |
| Address and sitemap | `SITEMAP_URL_NOT_HTML` | low | technical | page | v5_page | page | page | NON_HTML_SOURCE |
| Address and sitemap | `SITEMAP_URL_PARAMETERS` | low | technical | page | v5_page | page | site-wide | SITEMAP_URL_HAS_PARAMETERS |
| Address and sitemap | `SITEMAP_URL_PRIVATE` | medium | security | page | v5_page | page | page | SOURCE_UNSAFE |
| Address and sitemap | `SITEMAP_URL_REDIRECTS` | medium | technical | page | v5_page | page | site-wide | SITEMAP_URL_REDIRECTS |
| Address and sitemap | `URL_DOUBLE_SLASH` | low | technical | template | v5_page | page | page | URL_DOUBLE_SLASH |
| Address and sitemap | `URL_HAS_SPACE` | medium | technical | page | seo_scan | page | page |  |
| Address and sitemap | `URL_NON_ASCII` | low | technical | page | seo_scan | page | page |  |
| Address and sitemap | `URL_REPETITIVE_PATH` | medium | technical | page | seo_scan | page | page |  |
| Address and sitemap | `URL_TOO_LONG` | low | technical | template | v5_page | page | page |  |
| Address and sitemap | `URL_UNDERSCORES` | low | technical | template | v5_page | page | page |  |
| Address and sitemap | `URL_UPPERCASE` | low | technical | template | v5_page | page | page |  |
| Headings | `H1_DUPLICATE` | low | content | subject | v5_cross_page | whole site | site-wide |  |
| Headings | `H1_EMPTY` | low | content | template | v5_page | page | page | H1_EMPTY |
| Headings | `H1_MISSING` | medium | content | template | v5_page | page | page |  |
| Headings | `H1_MULTIPLE` | low | content | template | v5_page | page | page |  |
| Headings | `H1_TOO_LONG` | low | content | page | seo_scan | page | page |  |
| Headings | `H2_MISSING` | low | content | template | seo_scan | page | page |  |
| Headings | `H2_TOO_LONG` | low | content | page | seo_scan | page | page |  |
| Headings | `HEADING_LEVEL_SKIPPED` | low | content | template | v5_page | page | page | HEADING_LEVEL_SKIPPED |
| Links | `ANCHOR_NOT_DESCRIPTIVE` | low | links | template | seo_scan | page | page |  |
| Links | `BROKEN_BOOKMARK` | low | links | page | seo_scan | page | page |  |
| Links | `BROKEN_LINK` | high | links | subject | v5_links | page | page |  |
| Links | `HIGH_EXTERNAL_OUTLINKS` | low | links | template | seo_scan | page | page |  |
| Links | `HIGH_INTERNAL_OUTLINKS` | low | links | template | seo_scan | page | page |  |
| Links | `INTERNAL_NOFOLLOW` | low | links | template | v5_page | page | page | INTERNAL_NOFOLLOW_LINKS |
| Links | `LINK_ACCESS_DENIED` | medium | links | subject | v5_links | page | page | ACCESS_DENIED, IMAGE_ACCESS_DENIED |
| Links | `LINK_BLOCKED_BY_ROBOTS` | low | links | subject | v5_links | page | page | IMAGE_ROBOTS_BLOCKED, ROBOTS_BLOCKED |
| Links | `LINK_INSECURE_HTTP` | low | security | subject | v5_links | page | page | INSECURE_HTTP_LINK |
| Links | `LINK_MALFORMED` | medium | links | subject | v5_links | page | page | INVALID_IMAGE_URL, INVALID_URL |
| Links | `LINK_NOT_VERIFIED` | medium | links | subject | v5_links | page | page | IMAGE_NETWORK_ERROR, IMAGE_NOT_VALIDATED, IMAGE_RATE_LIMITED, IMAGE_VALIDATION_ERROR … |
| Links | `LINK_NO_ANCHOR_TEXT` | medium | links | template | seo_scan | page | page |  |
| Links | `LINK_REDIRECT_UNRESOLVED` | medium | links | subject | v5_links | page | page | IMAGE_REDIRECT_UNRESOLVED, REDIRECT_UNRESOLVED |
| Links | `LINK_TO_LOCALHOST` | high | links | template | seo_scan | page | page |  |
| Links | `LINK_TO_NOINDEX` | low | links | subject | link_graph | whole site | site-wide |  |
| Links | `LINK_TO_NON_CANONICAL` | medium | links | subject | link_graph | whole site | site-wide |  |
| Links | `LINK_TO_PRIVATE_ADDRESS` | medium | security | subject | v5_links | page | page | IMAGE_UNSAFE_DESTINATION, UNSAFE_DESTINATION |
| Links | `NOT_REACHABLE_FROM_HOME` | medium | links | template | link_graph | whole site | site-wide |  |
| Links | `ORPHAN_PAGE` | low | links | template | v5_cross_page | whole site | site-wide | ORPHAN_PAGE |
| Links | `PAGE_NO_LINKS` | medium | links | template | v5_page | page | page | NO_LINKS_EXTRACTED |
| Links | `PAGINATION_REL_INVALID` | low | technical | template | page_checks | page | page |  |
| Links | `PAGINATION_REL_NOT_RECIPROCAL` | low | technical | template | page_checks | page | page |  |
| Links | `PROTOCOL_RELATIVE_URL` | low | security | template | seo_scan | page | page |  |
| Links | `REDIRECTED_LINK` | low | links | subject | v5_links | page | page |  |
| Links | `REDIRECT_CHAIN` | medium | links | subject | v5_links | page | page |  |
| Links | `REDIRECT_LOOP` | high | links | subject | v5_links | page | page |  |
| Links | `UNSAFE_CROSS_ORIGIN_LINK` | low | security | template | seo_scan | page | page |  |
| Images | `BROKEN_IMAGE` | high | content | subject | v5_links | page | page | IMAGE_BROKEN_REDIRECT, IMAGE_CLIENT_ERROR, IMAGE_CONNECTION_FAILED, IMAGE_CONTENT_TYPE_MISMATCH … |
| Images | `IMAGE_ALT_MISSING` | medium | experience | template | v5_page | page | page |  |
| Images | `IMAGE_ALT_TOO_LONG` | low | experience | page | seo_scan | page | page |  |
| Images | `IMAGE_DIMENSIONS_MISSING` | medium | performance | template | page_checks | page | page |  |
| Images | `IMAGE_NOT_RESPONSIVE` | low | performance | template | page_checks | page | page |  |
| Language and hreflang | `HREFLANG_CONFLICT` | medium | technical | template | v5_page | page | page | HREFLANG_CONFLICT |
| Language and hreflang | `HREFLANG_INVALID_CODE` | medium | technical | template | v5_page | page | page | HREFLANG_INVALID_CODE |
| Language and hreflang | `HREFLANG_NO_RETURN_LINK` | medium | technical | template | v5_cross_page | whole site | site-wide | HREFLANG_NOT_RECIPROCAL |
| Language and hreflang | `HREFLANG_NO_SELF` | low | technical | template | v5_page | page | page | HREFLANG_MISSING_SELF_REFERENCE |
| Language and hreflang | `HREFLANG_NO_X_DEFAULT` | low | technical | template | v5_page | page | page | HREFLANG_MISSING_X_DEFAULT |
| Language and hreflang | `HREFLANG_RELATIVE` | medium | technical | template | page_signals | page | page |  |
| Language and hreflang | `HREFLANG_TO_BROKEN` | high | technical | template | hreflang_targets | page | site-wide |  |
| Language and hreflang | `HREFLANG_TO_NOINDEX` | high | technical | template | hreflang_targets | page | site-wide |  |
| Language and hreflang | `HREFLANG_TO_NON_CANONICAL` | medium | technical | template | hreflang_targets | page | site-wide |  |
| Language and hreflang | `HREFLANG_TO_REDIRECT` | medium | technical | template | hreflang_targets | page | site-wide |  |
| Language and hreflang | `HTML_LANG_MISSING` | low | experience | template | v5_page | page | page | HTML_LANG_MISSING |
| Structured data | `EMI_INVALID` | medium | content | template | schema | page | page |  |
| Structured data | `EMI_MISSING` | medium | content | template | schema | page | page |  |
| Structured data | `PRODUCT_AVAILABILITY_MISSING` | medium | content | template | product | template | page |  |
| Structured data | `PRODUCT_CURRENCY_MISSING` | medium | content | template | product | template | page |  |
| Structured data | `PRODUCT_DATA_MISSING` | medium | content | template | product | template | site-wide |  |
| Structured data | `PRODUCT_IDENTIFIER_MISSING` | low | content | template | product | template | page |  |
| Structured data | `PRODUCT_IMAGE_MISSING` | low | content | template | product | template | page |  |
| Structured data | `PRODUCT_NAME_MISSING` | medium | content | template | product | template | page |  |
| Structured data | `PRODUCT_PRICE_MISSING` | high | content | template | product | template | page |  |
| Structured data | `SCHEMA_FIELD_MISSING` | medium | content | template | schema | page | page | STRUCTURED_DATA_NO_CONTEXT, STRUCTURED_DATA_NO_TYPE |
| Structured data | `SCHEMA_JSON_INVALID` | medium | content | template | v5_page | page | page | STRUCTURED_DATA_INVALID |
| Structured data | `SCHEMA_MISSING` | low | content | template | v5_page | page | page | STRUCTURED_DATA_MISSING |
| Structured data | `SCHEMA_RECOMMENDED_MISSING` | low | content | template | schema | page | page |  |
| Structured data | `SCHEMA_VALUE_INVALID` | medium | content | template | schema | page | page |  |
| Content | `CONTENT_DUPLICATE` | medium | content | template | v5_cross_page | whole site | site-wide | DUPLICATE_CONTENT |
| Content | `JS_SHELL_SUSPECTED` | medium | experience | template | v5_page | page | page | JS_RENDERING_SUSPECTED |
| Content | `LOW_RELEVANCE` | low | content | template | semantic | whole site | site-wide |  |
| Content | `NEAR_DUPLICATE` | medium | content | subject | link_graph | whole site | site-wide |  |
| Content | `PAGE_EMPTY` | high | content | template | v5_page | page | page | HTML_EMPTY |
| Content | `PLACEHOLDER_TEXT` | high | content | page | seo_scan | page | page |  |
| Content | `READABILITY_DIFFICULT` | low | content | page | seo_scan | page | page |  |
| Content | `SEMANTIC_SIMILAR` | low | content | template | semantic | whole site | site-wide |  |
| Content | `THIN_CONTENT` | low | content | template | v5_page | page | page | THIN_CONTENT |
| — not an SEO element | `A11Y_SERIOUS` | high | experience | template | visits | page + device | page |  |
| — not an SEO element | `ACCESS_CHALLENGED` | high | technical | subject | visit_challenge | host | site-wide |  |
| — not an SEO element | `ASSET_NOT_COMPRESSED` | medium | performance | subject | page_weight | page | page |  |
| — not an SEO element | `CHARSET_MISSING` | low | technical | template | v5_page | page | page | CHARSET_MISSING |
| — not an SEO element | `CONSENT_SHIFTS_PAGE` | medium | experience | template | visits | page + device | page |  |
| — not an SEO element | `CONSOLE_ERRORS` | low | experience | template | visits | page + device | page |  |
| — not an SEO element | `CONTENT_ONLY_AFTER_JS` | medium | experience | template | visits | page + device | page |  |
| — not an SEO element | `CUSTOM_JS_FLAG` | medium | content | subject | custom_js | page + device | page |  |
| — not an SEO element | `CUSTOM_SEARCH` | medium | content | subject | seo_scan | page | page |  |
| — not an SEO element | `ENV_URL_DEV` | high | technical | subject | env_audit | page | page |  |
| — not an SEO element | `ENV_URL_OTHER_SUBDOMAIN` | low | technical | subject | env_audit | page | page |  |
| — not an SEO element | `ENV_URL_QA` | high | technical | subject | env_audit | page | page |  |
| — not an SEO element | `ENV_URL_UAT` | high | technical | subject | env_audit | page | page |  |
| — not an SEO element | `FIELD_EXPERIENCE_POOR` | high | performance | template | pagespeed | template | page |  |
| — not an SEO element | `FORM_INSECURE` | high | security | template | seo_scan | page | page |  |
| — not an SEO element | `HEAVY_ASSET` | low | performance | subject | page_weight | page | page | LARGE_IMAGE |
| — not an SEO element | `HTML_INVALID` | low | technical | template | nu | template | page |  |
| — not an SEO element | `HTML_STRUCTURE_INCOMPLETE` | low | technical | template | v5_page | page | page | HTML_STRUCTURE_INCOMPLETE |
| — not an SEO element | `HTTP_NOT_REDIRECTED` | high | security | subject | http_redirect | host | site-wide |  |
| — not an SEO element | `JOURNEY_FAILED` | critical | experience | subject | journeys | whole site | page |  |
| — not an SEO element | `LAB_ACCESSIBILITY` | medium | experience | template | lighthouse | template | page |  |
| — not an SEO element | `LAB_PERFORMANCE` | medium | performance | template | lighthouse | template | page |  |
| — not an SEO element | `LAYOUT_SHIFT` | medium | experience | template | visits | page + device | page |  |
| — not an SEO element | `LCP_IMAGE_LAZY` | high | performance | template | visits | page + device | page |  |
| — not an SEO element | `LINKS_ONLY_AFTER_JS` | low | experience | template | visits | page + device | page |  |
| — not an SEO element | `LINK_CHECK` | medium | links | subject | v5_links | page | page |  |
| — not an SEO element | `MIXED_CONTENT` | medium | security | template | v5_page | page | page |  |
| — not an SEO element | `OPEN_GRAPH_INCOMPLETE` | low | content | template | v5_page | page | page | OPEN_GRAPH_INCOMPLETE |
| — not an SEO element | `PAGE_CHECK` | medium | content | template | v5_page | page | page |  |
| — not an SEO element | `PAGE_CO2_HIGH` | low | performance | template | page_weight | page | page |  |
| — not an SEO element | `PAGE_JS_HEAVY` | medium | performance | template | page_weight | page | page |  |
| — not an SEO element | `PAGE_NOT_HTTPS` | high | security | template | security_headers | page | page |  |
| — not an SEO element | `PAGE_WEIGHT_HEAVY` | medium | performance | template | page_weight | page | page |  |
| — not an SEO element | `ROBOTS_TXT_BLOCKS_ASSETS` | high | technical | subject | robots_lint | host | site-wide |  |
| — not an SEO element | `ROBOTS_TXT_BLOCKS_SITE` | critical | technical | subject | robots_lint | host | page |  |
| — not an SEO element | `ROBOTS_TXT_SITEMAP` | low | technical | subject | robots_lint | host | page |  |
| — not an SEO element | `ROBOTS_TXT_SYNTAX` | medium | technical | subject | robots_lint | host | page |  |
| — not an SEO element | `ROBOTS_TXT_TOO_BIG` | high | technical | subject | robots_lint | host | page |  |
| — not an SEO element | `ROBOTS_TXT_UNAVAILABLE` | critical | technical | subject | robots_lint | host | page |  |
| — not an SEO element | `SEARCH_PAGE_NOT_OK` | high | technical | page | search_console | whole site | page |  |
| — not an SEO element | `SECURITY_NO_CSP` | low | security | template | security_headers | page | page |  |
| — not an SEO element | `SECURITY_NO_FRAME_PROTECTION` | medium | security | template | security_headers | page | page |  |
| — not an SEO element | `SECURITY_NO_HSTS` | medium | security | template | security_headers | page | page |  |
| — not an SEO element | `SECURITY_NO_NOSNIFF` | low | security | template | security_headers | page | page |  |
| — not an SEO element | `SECURITY_NO_REFERRER_POLICY` | low | security | template | security_headers | page | page |  |
| — not an SEO element | `SIGNAL_URL_INSECURE_HTTP` | medium | technical | subject | v5_links | page | page | INSECURE_HTTP_LINK |
| — not an SEO element | `SITEMAP_DUPLICATE_URLS` | low | technical | subject | v5_sitemap_files | whole site | site-wide | SITEMAP_DUPLICATE_URLS |
| — not an SEO element | `SITEMAP_LASTMOD_FUTURE` | low | technical | subject | v5_sitemap_files | whole site | site-wide | SITEMAP_LASTMOD_FUTURE |
| — not an SEO element | `SITEMAP_LASTMOD_INVALID` | low | technical | subject | v5_sitemap_files | whole site | site-wide | SITEMAP_LASTMOD_INVALID |
| — not an SEO element | `SITEMAP_LASTMOD_MISSING` | low | technical | subject | v5_sitemap_files | whole site | site-wide | SITEMAP_LASTMOD_MISSING |
| — not an SEO element | `SITEMAP_PAGE_NO_IMPRESSIONS` | low | content | template | search_console | whole site | page |  |
| — not an SEO element | `SITEMAP_TOO_LARGE` | high | technical | subject | v5_sitemap_files | whole site | site-wide | SITEMAP_TOO_LARGE |
| — not an SEO element | `SITEMAP_UNAVAILABLE` | high | technical | subject | v5_sitemap_files | whole site | site-wide | SITEMAP_FETCH_FAILED |
| — not an SEO element | `SLOW_MAIN_CONTENT` | medium | performance | template | visits | page + device | page |  |
| — not an SEO element | `SLOW_RESPONSE_TO_TAP` | medium | experience | template | visits | page + device | page |  |
| — not an SEO element | `SPELLING` | low | content | template | languagetool | template | page |  |
| — not an SEO element | `VIEWPORT_BLOCKS_ZOOM` | medium | experience | template | page_signals | page | page |  |
| — not an SEO element | `VIEWPORT_MISSING` | medium | experience | template | v5_page | page | page | VIEWPORT_MISSING |
| — not an SEO element | `VIEWPORT_NOT_RESPONSIVE` | high | experience | template | page_signals | page | page |  |
