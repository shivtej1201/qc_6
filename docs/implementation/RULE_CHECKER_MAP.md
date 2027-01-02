# Rule -> checker map (verification scope)

Generated from `qc6/domain/rule_checkers.py` by `python -m qc6.domain.rule_checkers > docs/implementation/RULE_CHECKER_MAP.md`. `tests/test_fix_verification.py` checks that every rule in `qc6/domain/rules.py` appears here exactly once and that this file equals the generated text.

A fix that a check did not see is verified only when the checker that produces its rule ran and gave a conclusive answer for every page the fix was last found on (or, for site-wide rules, for the whole site). Otherwise it is **unchanged** (no event: the checker didn't run there, or the page wasn't covered) or **held** (one `unverified` event per fix and check: the checker ran but its answer was incomplete). A checker that failed, was skipped, timed out or returned incomplete data never verifies a fix; no rule falls back to the generic page-inspected decision when its checker did not run.

## Checkers

| Checker | Scope | Evidence source | Inspected | Conclusive when | Failed / skipped / incomplete | Rules |
|---|---|---|---|---|---|---|
| `v5_page` | page | V5 engine: HTTP response and stored page audit (on_page_seo_pages / issues) | every page the check fetched (V5 engine: fetch, parse and its page audit are stored together) | the page was fetched and stored (a parse error leaves it pending: the whole check is incomplete) | the page's own outcome: failed / timed out / 5xx / challenged / robots-blocked / checks_incomplete -> held; 404 / 410 -> verified as removed; page not in this check -> unchanged; image audit off (run option images=false) -> IMAGE_ALT_MISSING and every fix found by the image audit unchanged | `PAGE_NOT_FOUND`, `PAGE_SERVER_ERROR`, `PAGE_CLIENT_ERROR`, `PAGE_UNREACHABLE`, `SLOW_SERVER`, `SOFT_404`, `TITLE_MISSING`, `TITLE_TOO_SHORT`, `TITLE_TOO_LONG`, `TITLE_MULTIPLE`, `DESCRIPTION_MISSING`, `DESCRIPTION_TOO_SHORT`, `DESCRIPTION_TOO_LONG`, `DESCRIPTION_MULTIPLE`, `H1_MISSING`, `H1_MULTIPLE`, `H1_EMPTY`, `HEADING_LEVEL_SKIPPED`, `CANONICAL_MISSING`, `CANONICAL_MULTIPLE`, `CANONICAL_OUTSIDE_HEAD`, `CANONICAL_CROSS_DOMAIN`, `CANONICAL_ELSEWHERE`, `CHARSET_MISSING`, `HTML_LANG_MISSING`, `HTML_STRUCTURE_INCOMPLETE`, `VIEWPORT_MISSING`, `IMAGE_ALT_MISSING`, `INDEX_SIGNALS_CONFLICT`, `INTERNAL_NOFOLLOW`, `PAGE_NOFOLLOW`, `PAGE_NO_LINKS`, `PAGE_EMPTY`, `THIN_CONTENT`, `JS_SHELL_SUSPECTED`, `META_REFRESH`, `MIXED_CONTENT`, `OPEN_GRAPH_INCOMPLETE`, `SCHEMA_JSON_INVALID`, `SCHEMA_MISSING`, `HREFLANG_CONFLICT`, `HREFLANG_INVALID_CODE`, `HREFLANG_NO_SELF`, `HREFLANG_NO_X_DEFAULT`, `PAGE_TOO_LARGE_TO_AUDIT`, `URL_DOUBLE_SLASH`, `URL_TOO_LONG`, `URL_UNDERSCORES`, `URL_UPPERCASE`, `SITEMAP_URL_REDIRECTS`, `SITEMAP_URL_PARAMETERS`, `SITEMAP_URL_NOT_HTML`, `SITEMAP_URL_PRIVATE`, `SITEMAP_URL_BLOCKED_BY_ROBOTS`, `NOINDEX_IN_SITEMAP`, `PAGE_CHECK` |
| `v5_links` | page | V5 link validation of each linking page's links / images (one answer per target) | links and images on the fetched pages, each target validated once | the linking pages were fetched and the target got a final answer | the page's own outcome: failed / timed out / 5xx / challenged / robots-blocked / checks_incomplete -> held; 404 / 410 -> verified as removed; page not in this check -> unchanged; target not validated in this check (not verified, unresolved redirect, access denied, robots-blocked, network error) -> unchanged; image audit off (images=false) -> BROKEN_IMAGE and image targets of the other link rules unchanged | `BROKEN_LINK`, `REDIRECTED_LINK`, `BROKEN_IMAGE`, `REDIRECT_CHAIN`, `REDIRECT_LOOP`, `LINK_CHECK`, `LINK_NOT_VERIFIED`, `LINK_REDIRECT_UNRESOLVED`, `LINK_ACCESS_DENIED`, `LINK_BLOCKED_BY_ROBOTS`, `LINK_INSECURE_HTTP`, `LINK_MALFORMED`, `LINK_TO_PRIVATE_ADDRESS`, `SIGNAL_URL_INSECURE_HTTP` |
| `v5_cross_page` | whole site | V5 cross-page audit over every stored page (titles, text, links, sitemap list, hreflang) | every fetched page of a whole-site check | a whole-site check, not cut by limits, in which every page answered; NOT_IN_SITEMAP only when the pages came from the sitemap and the spider was off; SITEMAP_SLASH_DUPLICATE only when the pages came from the sitemap; HREFLANG_NO_RETURN_LINK only on pages whose every hreflang target is an audited page with hreflang; ORPHAN_PAGE only when V5 ran its orphan check (2 or more pages answered 2xx) | spot / cut check or other source of pages -> unchanged; orphan check not run (fewer than 2 pages answered 2xx) -> ORPHAN_PAGE unchanged, also as a generic PAGE_CHECK; a page failed -> held (site_incomplete); duplicates while any page is robots-blocked -> held (robots_blocked_pages) | `TITLE_DUPLICATE`, `DESCRIPTION_DUPLICATE`, `H1_DUPLICATE`, `CONTENT_DUPLICATE`, `ORPHAN_PAGE`, `NOT_IN_SITEMAP`, `SITEMAP_SLASH_DUPLICATE`, `HREFLANG_NO_RETURN_LINK` |
| `sitemap_files` | whole site | runs/<id>/sitemap_files.json.gz: each sitemap file's outcome, size, entries, repeats and format problems | every sitemap file the check's discovery read (qc6.sitemap_audit.findings: whole-site checks that read the sitemap; the per-file list is kept in runs/<id>/sitemap_files.json.gz) | the sitemap file gave the site's own answer (read, 404 / 410, unreadable XML, over the limits); every sitemap, also one no longer listed, when the reader saw the whole tree and every file answered; SITEMAP_DUPLICATE_URLS not when the reader stopped at a limit | file refused (403 / 429 / CDN), 5xx, timeout, DNS / TLS / connection error -> unchanged; URL-list, spot or resumed-without-list check (sitemap not read) -> unchanged; reader stopped at a limit -> unread files and SITEMAP_DUPLICATE_URLS unchanged; a page failed -> held (site_incomplete, cross-page rule) | `SITEMAP_UNAVAILABLE`, `SITEMAP_TOO_LARGE`, `SITEMAP_DUPLICATE_URLS`, `SITEMAP_FORMAT_INVALID` |
| `v5_sitemap_files` | whole site | none in V6 (V5 per-sitemap lastmod tables) | V5's per-sitemap lastmod tables, which a V6 check never fills (fixes exist only from imported V5 history, also as a generic PAGE_CHECK whose subject is the V5 code: LEGACY_SITEMAP_FILE_SUBJECTS; invalid dates of a V6 check are reported per file by SITEMAP_FORMAT_INVALID) | never in V6: the checker doesn't run | always unchanged, in both forms (fetching the sitemap address as a page decides nothing) | `SITEMAP_LASTMOD_INVALID`, `SITEMAP_LASTMOD_FUTURE`, `SITEMAP_LASTMOD_MISSING` |
| `seo_scan` | page | parse-hook scan record of the page's HTML | each HTML page's scan record (qc6.seo_checks in the parse hook; checkpointed for pause / resume) | the page has a scan record without a 'seo' scan error | scan raised -> held (checks_incomplete); no scan record (e.g. lost before a crash checkpoint) -> unchanged | `ANCHOR_NOT_DESCRIPTIVE`, `BROKEN_BOOKMARK`, `CANONICAL_HAS_FRAGMENT`, `CANONICAL_INVALID`, `CANONICAL_RELATIVE`, `CUSTOM_SEARCH`, `DESCRIPTION_OUTSIDE_HEAD`, `DESCRIPTION_OVER_PIXELS`, `FORM_INSECURE`, `H1_TOO_LONG`, `H2_MISSING`, `H2_TOO_LONG`, `HEAD_VALUE_UNFILLED`, `HIGH_EXTERNAL_OUTLINKS`, `HIGH_INTERNAL_OUTLINKS`, `IMAGE_ALT_IS_FILENAME`, `IMAGE_ALT_TOO_LONG`, `LINK_NO_ANCHOR_TEXT`, `LINK_TO_LOCALHOST`, `PLACEHOLDER_TEXT`, `PROTOCOL_RELATIVE_URL`, `READABILITY_DIFFICULT`, `ROBOTS_OUTSIDE_HEAD`, `SNIPPET_BLOCKED`, `TITLE_OUTSIDE_HEAD`, `TITLE_OVER_PIXELS`, `TITLE_SAME_AS_H1`, `UNSAFE_CROSS_ORIGIN_LINK`, `URL_HAS_SPACE`, `URL_NON_ASCII`, `URL_REPETITIVE_PATH` |
| `page_signals` | page | parse-hook scan record of the page's HTML | each HTML page's scan record (qc6.site_checks.page_signals) | the page has a scan record without a 'signals' scan error | scan raised -> held (checks_incomplete); no scan record -> unchanged | `HREFLANG_RELATIVE`, `VIEWPORT_BLOCKS_ZOOM`, `VIEWPORT_NOT_RESPONSIVE` |
| `answer_scan` | page | parse-hook scan record of the page's HTML (GEO / AEO checks) | each HTML page's scan record (qc6.answer_checks and qc6.ruleset_page_checks in the parse hook, same record as qc6.seo_checks) | the page has a scan record without an 'answer' scan error | scan raised -> held (checks_incomplete); no scan record -> unchanged | `ARTICLE_AUTHOR_MISSING`, `ARTICLE_DATE_MISSING`, `BUTTON_NO_NAME`, `ENTITY_NAME_MISMATCH`, `FAQ_SCHEMA_NOT_VISIBLE`, `FORM_FIELD_NO_LABEL`, `MAIN_LANDMARK_MISSING`, `QUESTION_HEADING_NO_ANSWER`, `SCHEMA_DATE_INVALID`, `SCHEMA_SAMEAS_INVALID`, `LOCAL_BUSINESS_ADDRESS_MISSING`, `PRIVACY_LINK_MISSING`, `SCHEMA_IMAGE_URL_INVALID`, `SCHEMA_PROPERTY_UNKNOWN`, `SCHEMA_TYPE_UNKNOWN`, `SECRET_IN_PAGE`, `VIDEO_SCHEMA_INCOMPLETE`, `VIDEO_THUMBNAIL_MISSING`, `ABOUT_LINK_MISSING`, `CONTACT_ROUTE_MISSING`, `FAVICON_MISSING`, `IMAGE_FILENAME_UNINFORMATIVE`, `NAV_LANDMARK_MISSING`, `SCRIPT_INTEGRITY_MISSING`, `TABLE_HEADERS_MISSING`, `TERMS_LINK_MISSING`, `TERM_REPEATED`, `AUDIO_METADATA_MISSING`, `LOCAL_BUSINESS_HOURS_MISSING`, `LOCAL_BUSINESS_PHONE_MISSING`, `MERCHANT_POLICY_INCOMPLETE`, `OFFER_RETURN_POLICY_MISSING`, `OFFER_SHIPPING_MISSING`, `OPENING_HOURS_INVALID`, `SCHEMA_DUPLICATE_CONFLICT`, `VIDEO_CONTENT_URL_MISSING`, `VIDEO_DESCRIPTION_MISSING`, `VIDEO_DURATION_INVALID`, `VIDEO_NOT_MARKED_UP` |
| `page_checks` | page | parse-hook scan record (pagination: also the rel=next/prev pages' records) | each HTML page's scan record (qc6.page_checks) | the page has a scan record; PAGINATION_REL_NOT_RECIPROCAL also needs every rel=next/prev target scanned (2xx) | image / pagination step raised -> every page held (checks_incomplete); no scan record or a target not scanned (robots-blocked, failed, not crawled) -> unchanged | `IMAGE_DIMENSIONS_MISSING`, `IMAGE_NOT_RESPONSIVE`, `PAGINATION_CANONICAL_TO_FIRST`, `PAGINATION_NOINDEX`, `PAGINATION_REL_INVALID`, `PAGINATION_REL_NOT_RECIPROCAL` |
| `schema` | page | parse-hook schema record (JSON-LD / microdata) | each 2xx HTML page's schema record (qc6.schema_check, same scan record) | the page has a scan record | no scan record -> unchanged | `EMI_INVALID`, `EMI_MISSING`, `SCHEMA_FIELD_MISSING`, `SCHEMA_RECOMMENDED_MISSING`, `SCHEMA_VALUE_INVALID` |
| `product` | template | parse-hook product extraction of the page and, for PRODUCT_DATA_MISSING, its template | each page's product extraction (scan record); PRODUCT_DATA_MISSING also compares the template's other pages | field rules: the page has product data now; PRODUCT_DATA_MISSING: the page has product data now, or a whole-site check in which every page answered and none was robots-blocked | no scan record, or no product data for a field rule -> unchanged; peers unknown -> held | `PRODUCT_DATA_MISSING`, `PRODUCT_NAME_MISSING`, `PRODUCT_PRICE_MISSING`, `PRODUCT_CURRENCY_MISSING`, `PRODUCT_AVAILABILITY_MISSING`, `PRODUCT_IDENTIFIER_MISSING`, `PRODUCT_IMAGE_MISSING` |
| `og_shared` | whole site | each product page's og:image from its scan record, compared across the site's product pages | each 2xx product page's og:image (qc6.seo_checks.og_image, same scan record) compared across the site's product pages | a whole-site check, not cut by limits, in which every page answered and every HTML page has a scan record | spot / cut check -> unchanged; a page failed -> held (site_incomplete); pages robots-blocked -> held (robots_blocked_pages); a page without a scan record -> unchanged | `OG_IMAGE_SHARED` |
| `entity_compare` | whole site | each page's organisations from its scan record, compared across the site's pages | each 2xx page's organisations (qc6.ruleset_cross_checks.entities, same scan record) compared across the site's pages | a whole-site check, not cut by limits, in which every page answered and every HTML page has a scan record | spot / cut check -> unchanged; a page failed -> held (site_incomplete); pages robots-blocked -> held (robots_blocked_pages); a page without a scan record -> unchanged | `CONTACT_DETAILS_INCONSISTENT`, `BRAND_DETAILS_INCONSISTENT`, `ENTITY_ID_UNSTABLE` |
| `llms_txt` | whole site | the /llms.txt answer (status, H1, links) and the pages this check fetched | the site's /llms.txt: one request per whole-site check, after the crawl (robots.txt, the check's pacing, the SSRF-safe client); its links are matched to the pages the check fetched, never fetched again | a whole-site check in which llms.txt answered (or is absent: 404 / 410 / an HTML page); the links rule only when every link to the site's pages was fetched, or one is broken | spot check, URL list, robots.txt disallows it, an error, 5xx or 429 -> unchanged | `LLMS_TXT_LINK_BROKEN`, `LLMS_TXT_INVALID` |
| `sitemap_extensions` | whole site | runs/<id>/sitemap_files.json.gz: each file's image / video / news / hreflang entries | each sitemap file's image, video, news and hreflang entries (the reader's extensions record, kept in runs/<id>/sitemap_files.json.gz) | a whole-site check that read the sitemap: every sitemap when the reader saw the whole tree and every file answered, else the files it read | spot check, URL list, or a file read before the extensions record -> unchanged | `SITEMAP_IMAGE_ENTRY_INVALID`, `SITEMAP_VIDEO_ENTRY_INVALID`, `SITEMAP_NEWS_ENTRY_INVALID`, `SITEMAP_HREFLANG_INVALID` |
| `image_sitemap` | whole site | the images of the site's pages and the sitemaps' image entries | the distinct images on the site's pages (image QC) and the image entries of the sitemaps read | a whole-site check in which the reader saw the whole sitemap tree and image QC ran | spot check, image QC off or failed, or the sitemap tree not read whole -> unchanged | `IMAGE_SITEMAP_MISSING` |
| `cookie_flags` | page | the Set-Cookie headers of the page's fetch: names and flags | the names and flags of the cookies the page's response set (qcv5 cookie_flags, never their values) | the page's response was recorded with its cookie summary | a page recorded before the cookie summary, or without a scan record -> unchanged | `COOKIE_FLAGS_MISSING` |
| `image_cache` | whole site | the caching headers of the images' fetches | the Cache-Control and Expires headers of each image the check fetched (kept with its image facts) | a whole-site check with 5 or more images whose headers are known | spot check, image QC off or failed, or fewer than 5 images known -> unchanged | `STATIC_FILES_NOT_CACHED` |
| `security_headers` | page | response headers of the page's fetch | the response headers recorded for each fetched page | the page's headers were recorded | headers not recorded -> unchanged | `PAGE_NOT_HTTPS`, `SECURITY_NO_HSTS`, `SECURITY_NO_CSP`, `SECURITY_NO_NOSNIFF`, `SECURITY_NO_FRAME_PROTECTION`, `SECURITY_NO_REFERRER_POLICY` |
| `http_redirect` | host | one plain-HTTP request to the home page | one request to http:// of the home page (whole-site checks only) | the request completed, or the connection was refused (nothing listens on http) | spot check, timeout or other error -> unchanged | `HTTP_NOT_REDIRECTED` |
| `robots_lint` | host | robots.txt as fetched by this check (BLOCKS_ASSETS: plus the pages' CSS / JS URLs) | the site's robots.txt as fetched by this check; BLOCKS_ASSETS also the CSS / JS the fetched pages load | robots.txt answered (2xx, or 404 / 410: none) and the lint ran; BLOCKS_ASSETS also: the asset list wasn't capped, and a whole-site check in which every page answered and none was robots-blocked | lint failed or robots.txt not conclusive -> unchanged; asset list capped -> unchanged; a page failed -> held (site_incomplete); pages robots-blocked -> held (robots_blocked_pages) | `ROBOTS_TXT_UNAVAILABLE`, `ROBOTS_TXT_TOO_BIG`, `ROBOTS_TXT_SYNTAX`, `ROBOTS_TXT_SITEMAP`, `ROBOTS_TXT_BLOCKS_SITE`, `ROBOTS_TXT_BLOCKS_ASSETS`, `SEARCH_ENGINE_BLOCKED`, `AI_CRAWLER_BLOCKED` |
| `env_audit` | page | the fetched pages' link URLs | the links of the fetched pages (qc6.host_audit) | the audit ran | audit failed -> unchanged | `ENV_URL_DEV`, `ENV_URL_QA`, `ENV_URL_UAT`, `ENV_URL_OTHER_SUBDOMAIN` |
| `page_weight` | page | measured transfer sizes of the page and its assets | pages whose weight was measured (qc6.page_weight) | the page's weight was measured | weight not measured (off, failed, page not measured) -> unchanged | `PAGE_WEIGHT_HEAVY`, `PAGE_JS_HEAVY`, `HEAVY_ASSET`, `ASSET_NOT_COMPRESSED`, `PAGE_CO2_HIGH` |
| `image_qc` | page | image_facts of each image in the check's crawl database: decode state, size, transparency, EXIF orientation, SHA-256 and 64-bit dHash | each distinct image of the fetched pages, read once by the image audit's own GET up to the per-image cap and decoded with a pixel cap (qcv5.audit.image_inspect, qc6.image_qc) | the image audit ran and the page's images were listed; for a fix whose image is still on the page, that image was decoded this check (DIMENSION_TOO_SMALL also accepts an image over the pixel cap: its size is in the header); an image no page uses any more is decided by its pages | image audit off, checker failed -> unchanged; image still used but not decoded (over the size or pixel cap, format not decodable, not fetched) -> unchanged | `IMG_DECODE_FAILED`, `IMG_BLANK`, `IMG_ORIENTATION_INVALID`, `IMG_DIMENSION_TOO_SMALL` |
| `image_placeholders` | whole site | image_facts of each image, the site's image_placeholders list, and the templates of the pages using each picture | each decoded image of the fetched pages against the site's placeholder list (image_placeholders) and, for REPEATED, against the other pages of its template (qc6.image_placeholders) | DEFAULT: the page's images were listed and, for a fix whose image is still on the page, that image was decoded this check; REPEATED: also a whole-site, uncut check in which every page answered; an image no page uses any more is decided by its pages | image audit off, checker failed, spot check (REPEATED) -> unchanged; image still used but not decoded -> unchanged; a page failed -> held (site_incomplete) for REPEATED | `IMG_DEFAULT_PLACEHOLDER`, `IMG_REPEATED_PLACEHOLDER` |
| `link_graph` | whole site | link graph, canonicals and statuses of every fetched page, plus validated link statuses | the whole-site link graph of the fetched pages (qc6.linkgraph) | DEEP_PAGE / NOT_REACHABLE_FROM_HOME: home page found, the page 2xx indexable and reached from home (a path seen through fetched pages proves it; unknown links can only shorten it); CANONICAL_*: the page's canonical target was fetched (NOINDEX / CHAIN need its HTML; BROKEN / REDIRECT also accept a validated link status); LINK_TO_*: the target page was fetched; NEAR_DUPLICATE: every fetched HTML page has a scan record and none was robots-blocked; all: whole-site, uncut, every page answered | analysis failed, spot / cut check, home not found, page not reached, target not fetched -> unchanged; a page failed -> held (site_incomplete); NEAR_DUPLICATE with robots-blocked pages -> held (robots_blocked_pages) | `DEEP_PAGE`, `NOT_REACHABLE_FROM_HOME`, `CANONICAL_TO_BROKEN`, `CANONICAL_TO_REDIRECT`, `CANONICAL_TO_NOINDEX`, `CANONICAL_CHAIN`, `LINK_TO_NOINDEX`, `LINK_TO_NON_CANONICAL`, `NEAR_DUPLICATE`, `PARAMETER_URL_INDEXABLE` |
| `seo_relations` | whole site | canonical targets and groups, desktop/mobile pairs and hreflang targets among the fetched pages: status, indexability, title, H1, text fingerprint, template, product identifier, structured-data types and lang of both sides | explicit canonical, mobile-alternate and hreflang relationships between the fetched pages (qc6.seo_relations; stored data only) | CANONICAL_TARGET_MISMATCH: the page's canonical target was fetched with HTML, answered 2xx, is indexable, and the comparison gave a clear verdict (same page, a known variant, or a clear mismatch; mixed signals decide nothing); CANONICAL_LOOP: every page on the canonical path was fetched; CANONICAL_SHARED: whole-site, uncut check in which every page answered; MOBILE_*: every mobile page the desktop page names (rel=alternate media) was fetched with HTML; HREFLANG_LANG_MISMATCH: every hreflang target (not x-default) was fetched with HTML and declares a lang | analysis failed, spot / cut check, target not fetched or not HTML, mixed signals -> unchanged; a page failed -> held (site_incomplete) for CANONICAL_SHARED | `CANONICAL_TARGET_MISMATCH`, `CANONICAL_LOOP`, `CANONICAL_SHARED`, `MOBILE_ALTERNATE_NOT_RECIPROCAL`, `MOBILE_PAIR_MISMATCH`, `HREFLANG_LANG_MISMATCH` |
| `search_console` | whole site | Google Search Console sync | Search Console data synced for this check | whole-site check with fresh data | spot check, no fresh data or sync failed -> unchanged | `SEARCH_PAGE_NOT_OK`, `SITEMAP_PAGE_NO_IMPRESSIONS` |
| `url_inspection` | page | Google URL Inspection API result for the page | URL Inspection results stored for the site | the page has an inspection result | no result for the page, spot check or failure -> unchanged | `GOOGLE_NOT_INDEXED`, `GOOGLE_OTHER_CANONICAL` |
| `hreflang_targets` | page | the page's hreflang annotations and the fetch / link status of each target | the hreflang annotations of each scanned page and their targets | the page has a scan record and every hreflang target was fetched (NOINDEX / NON_CANONICAL need its HTML; BROKEN / REDIRECT also accept a validated link status); whole-site, uncut, every page answered | analysis failed, no scan record or a target not fetched -> unchanged; a page failed -> held | `HREFLANG_TO_BROKEN`, `HREFLANG_TO_REDIRECT`, `HREFLANG_TO_NOINDEX`, `HREFLANG_TO_NON_CANONICAL` |
| `semantic` | whole site | topic terms / embeddings of every scanned page | the topic terms / embeddings of every scanned 2xx page | the same method as before, every fetched HTML page scanned, none robots-blocked; whole-site, uncut, every page answered | failed, not run (no page gave topic words), another method (embeddings fallback) or pages not scanned -> unchanged; a page failed -> held; pages robots-blocked -> held (robots_blocked_pages) | `SEMANTIC_SIMILAR`, `LOW_RELEVANCE` |
| `visits` | page + device | real-browser visit of the page on the device (template threshold for still_seen) | a random sample of up to 25 pages per template, random device | every page (and device) the fix was last found on had an ok 2xx visit and the problem is gone from it | page not sampled -> unchanged; visit failed / challenged / skipped -> held; still showing below the template threshold -> held (still_seen); LCP element unknown -> held (lcp_evidence_missing) | `A11Y_SERIOUS`, `CONSENT_SHIFTS_PAGE`, `CONSOLE_ERRORS`, `CONTENT_ONLY_AFTER_JS`, `LAYOUT_SHIFT`, `LCP_IMAGE_LAZY`, `LINKS_ONLY_AFTER_JS`, `SLOW_MAIN_CONTENT`, `SLOW_RESPONSE_TO_TAP` |
| `visit_loading` | page + device | real-browser visit of the page on the device: render_diff.page_perf (eager images, widths, JSON-LD types, requests, preload warnings) | the visit sample (as the visits checker): the page's loading read before any scroll, its own requests and console warnings (qc6.visit_page_checks); the two MOBILE_ rules on phone visits only | every page (and device) the fix was last found on had an ok 2xx visit with these facts and the problem is gone from it | page not sampled, or only on the other device -> unchanged; visit failed / challenged / skipped -> held; facts not collected or still showing below the template threshold -> held (still_seen) | `IMAGES_EAGER_BELOW_FOLD`, `MOBILE_HORIZONTAL_OVERFLOW`, `MOBILE_STRUCTURED_DATA_MISSING`, `PRELOAD_UNUSED`, `STATIC_FILE_REQUESTED_TWICE`, `THIRD_PARTY_SCRIPTS_MANY` |
| `image_vision` | page | the page's first content picture (fetched again, SSRF-guarded, size and pixel caps) and its title, H1 and alt text, judged by the configured vision model | an optional vision model through the AI provider setting (qc6.image_vision): the first content picture of up to QC6_IMAGE_VISION_MAX pages, spread over the templates, with the page's title, H1 and alt text | the model gave a clear yes or no for that rule on the page's picture in this check | vision off, provider unavailable, cap or time budget reached, picture not fetched or not decoded, model unsure -> unchanged | `IMG_CONTEXT_MISMATCH`, `IMG_WRONG_VARIANT` |
| `image_rendered` | page + device | the visit's per-image record: natural size, layout box less border and padding, object-fit / object-position, visibility, attributes, pixel density | each <img> of the sampled visits (up to 25 pages per template, random device, up to 100 images per page) as the browser drew it: natural size, layout box, object-fit, visibility, width / height attributes (qc6.image_rendered) | every page and device the fix was last found on had an ok 2xx visit in which the image was measured (drawn, visible, not SVG, not tiny) without the problem, or the page's complete image list no longer has it | page not visited on that device -> unchanged; visited but the image not measured (not drawn, hidden, too small, image list cut at 100, older visit record) -> held (image_not_measured) | `IMG_DISTORTED`, `IMG_EXCESSIVE_CROP`, `IMG_UPSCALE_BLUR`, `IMG_ASPECT_RATIO_MISMATCH` |
| `image_swap` | page + device | the visit's per-image record: the src the HTML gave, the address the browser drew, whether it was drawn and visible | each <img> of the sampled visits whose src a page script changed (the address the HTML gave is kept before the page's scripts run, qc6.image_render.FIRST_SRC_JS): the address shown and its file name (qc6.image_rendered) | every page and device the fix was last found on had an ok 2xx visit in which an element with the address was drawn and visible without being replaced by a placeholder, or the page's complete image list no longer has it | page not visited on that device -> unchanged; visited but the image not drawn or hidden, image list cut at 100, older visit record -> held (image_not_measured) | `IMG_REPLACED_BY_PLACEHOLDER` |
| `visit_challenge` | host | coverage fetch outcomes (V5 SOURCE_WAF_BLOCKED) and every real-browser visit | every request of a check: coverage pages (V5 SOURCE_WAF_BLOCKED) and real-browser visits | coverage: a whole-site, uncut check in which every page answered and the challenged page loaded; visits: no visit challenged, every visit loaded (ok, 2xx / 404 / 410) and the challenged page had an ok visit | coverage: spot / cut check -> unchanged, a page failed -> held (site_incomplete); visits: the challenged page not visited -> unchanged, any visit failed / skipped / blocked status -> held (visits_incomplete) | `ACCESS_CHALLENGED` |
| `custom_js` | page + device | the site's custom JavaScript result for the page (and device) | the pages the custom JavaScript ran on (JavaScript stage or visits) | the script ran on every page (and device) the fix was last found on | script didn't run on the page -> unchanged; page failed -> held | `CUSTOM_JS_FLAG` |
| `wi_components` | page | wi_observations of the check: each component's status, views and evidence per page | the site's component definitions on every page of the check (server HTML) and on the browser sample (views, interactions, the page's own API) | the component was decided on every page the fix was last found on: MISSING - found or not expected; BROKEN - the interaction ran (or a forbidden component is gone); MISMATCH - two or more sources compared and agree, and every value check on it that could run passed; DATA_MISSING - the component was found and every required value was read | component not verified on a page (no browser view, interaction not run, fewer than two sources) -> held (component_not_verified); component no longer defined -> unchanged | `WI_COMPONENT_MISSING`, `WI_COMPONENT_BROKEN`, `WI_DATA_MISMATCH`, `WI_DATA_MISSING` |
| `nu` | template | Nu HTML Checker messages for the template's sampled page | one page per template, top 10 templates by size | Nu is configured and returned a complete message list for the page the fix was found on | not configured or another page -> unchanged; error / non-document-error / no list -> held | `HTML_INVALID` |
| `languagetool` | template | LanguageTool matches for the template's sampled page | one page per template, top 10 templates by size | LanguageTool is configured and returned a match list for the page the fix was found on | not configured or another page -> unchanged; error / no match list -> held | `SPELLING` |
| `lighthouse` | template | Lighthouse category scores for the template's sampled page | one page per template, top 10 templates by size | the category is present with a numeric score for the page the fix was found on | not configured or another page -> unchanged; run failed, category missing or score null -> held (tool_incomplete, no finding) | `LAB_PERFORMANCE`, `LAB_ACCESSIBILITY` |
| `pagespeed` | template | PageSpeed Insights page-level field data (CrUX) for the template's sampled page | one page per template, top 10 templates by size | page-level (not origin) real-user data with LCP, INP and CLS each having p75 and a rating | local Lighthouse (no field data) or another page -> unchanged; origin-only / missing metric -> held (tool_incomplete) | `FIELD_EXPERIENCE_POOR` |
| `journeys` | whole site | the configured journey's scripted run | the journeys run in this check | the journey ran and passed | journey not run or errored -> unchanged | `JOURNEY_FAILED` |

## Rules (279)

| Rule | Checker | Inspection scope | Fix scope | Dimension |
|---|---|---|---|---|
| `A11Y_SERIOUS` | `visits` | page + device | template | experience |
| `ABOUT_LINK_MISSING` | `answer_scan` | page | page | content |
| `ACCESS_CHALLENGED` | `visit_challenge` | host | subject | technical |
| `AI_CRAWLER_BLOCKED` | `robots_lint` | host | subject | technical |
| `ANCHOR_NOT_DESCRIPTIVE` | `seo_scan` | page | template | links |
| `ARTICLE_AUTHOR_MISSING` | `answer_scan` | page | template | content |
| `ARTICLE_DATE_MISSING` | `answer_scan` | page | template | content |
| `ASSET_NOT_COMPRESSED` | `page_weight` | page | subject | performance |
| `AUDIO_METADATA_MISSING` | `answer_scan` | page | template | content |
| `BRAND_DETAILS_INCONSISTENT` | `entity_compare` | whole site | subject | content |
| `BROKEN_BOOKMARK` | `seo_scan` | page | page | links |
| `BROKEN_IMAGE` | `v5_links` | page | subject | content |
| `BROKEN_LINK` | `v5_links` | page | subject | links |
| `BUTTON_NO_NAME` | `answer_scan` | page | template | experience |
| `CANONICAL_CHAIN` | `link_graph` | whole site | template | technical |
| `CANONICAL_CROSS_DOMAIN` | `v5_page` | page | template | technical |
| `CANONICAL_ELSEWHERE` | `v5_page` | page | page | technical |
| `CANONICAL_HAS_FRAGMENT` | `seo_scan` | page | template | technical |
| `CANONICAL_INVALID` | `seo_scan` | page | template | technical |
| `CANONICAL_LOOP` | `seo_relations` | whole site | template | technical |
| `CANONICAL_MISSING` | `v5_page` | page | template | technical |
| `CANONICAL_MULTIPLE` | `v5_page` | page | template | technical |
| `CANONICAL_OUTSIDE_HEAD` | `v5_page` | page | template | technical |
| `CANONICAL_RELATIVE` | `seo_scan` | page | template | technical |
| `CANONICAL_SHARED` | `seo_relations` | whole site | subject | technical |
| `CANONICAL_TARGET_MISMATCH` | `seo_relations` | whole site | template | technical |
| `CANONICAL_TO_BROKEN` | `link_graph` | whole site | template | technical |
| `CANONICAL_TO_NOINDEX` | `link_graph` | whole site | template | technical |
| `CANONICAL_TO_REDIRECT` | `link_graph` | whole site | template | technical |
| `CHARSET_MISSING` | `v5_page` | page | template | technical |
| `CONSENT_SHIFTS_PAGE` | `visits` | page + device | template | experience |
| `CONSOLE_ERRORS` | `visits` | page + device | template | experience |
| `CONTACT_DETAILS_INCONSISTENT` | `entity_compare` | whole site | subject | content |
| `CONTACT_ROUTE_MISSING` | `answer_scan` | page | page | content |
| `CONTENT_DUPLICATE` | `v5_cross_page` | whole site | template | content |
| `CONTENT_ONLY_AFTER_JS` | `visits` | page + device | template | experience |
| `COOKIE_FLAGS_MISSING` | `cookie_flags` | page | template | security |
| `CUSTOM_JS_FLAG` | `custom_js` | page + device | subject | content |
| `CUSTOM_SEARCH` | `seo_scan` | page | subject | content |
| `DEEP_PAGE` | `link_graph` | whole site | template | links |
| `DESCRIPTION_DUPLICATE` | `v5_cross_page` | whole site | subject | content |
| `DESCRIPTION_MISSING` | `v5_page` | page | template | content |
| `DESCRIPTION_MULTIPLE` | `v5_page` | page | template | technical |
| `DESCRIPTION_OUTSIDE_HEAD` | `seo_scan` | page | template | technical |
| `DESCRIPTION_OVER_PIXELS` | `seo_scan` | page | page | content |
| `DESCRIPTION_TOO_LONG` | `v5_page` | page | template | content |
| `DESCRIPTION_TOO_SHORT` | `v5_page` | page | template | content |
| `EMI_INVALID` | `schema` | page | template | content |
| `EMI_MISSING` | `schema` | page | template | content |
| `ENTITY_ID_UNSTABLE` | `entity_compare` | whole site | subject | technical |
| `ENTITY_NAME_MISMATCH` | `answer_scan` | page | template | content |
| `ENV_URL_DEV` | `env_audit` | page | subject | technical |
| `ENV_URL_OTHER_SUBDOMAIN` | `env_audit` | page | subject | technical |
| `ENV_URL_QA` | `env_audit` | page | subject | technical |
| `ENV_URL_UAT` | `env_audit` | page | subject | technical |
| `FAQ_SCHEMA_NOT_VISIBLE` | `answer_scan` | page | page | content |
| `FAVICON_MISSING` | `answer_scan` | page | page | technical |
| `FIELD_EXPERIENCE_POOR` | `pagespeed` | template | template | performance |
| `FORM_FIELD_NO_LABEL` | `answer_scan` | page | template | experience |
| `FORM_INSECURE` | `seo_scan` | page | template | security |
| `GOOGLE_NOT_INDEXED` | `url_inspection` | page | page | technical |
| `GOOGLE_OTHER_CANONICAL` | `url_inspection` | page | page | technical |
| `H1_DUPLICATE` | `v5_cross_page` | whole site | subject | content |
| `H1_EMPTY` | `v5_page` | page | template | content |
| `H1_MISSING` | `v5_page` | page | template | content |
| `H1_MULTIPLE` | `v5_page` | page | template | content |
| `H1_TOO_LONG` | `seo_scan` | page | page | content |
| `H2_MISSING` | `seo_scan` | page | template | content |
| `H2_TOO_LONG` | `seo_scan` | page | page | content |
| `HEADING_LEVEL_SKIPPED` | `v5_page` | page | template | content |
| `HEAD_VALUE_UNFILLED` | `seo_scan` | page | template | content |
| `HEAVY_ASSET` | `page_weight` | page | subject | performance |
| `HIGH_EXTERNAL_OUTLINKS` | `seo_scan` | page | template | links |
| `HIGH_INTERNAL_OUTLINKS` | `seo_scan` | page | template | links |
| `HREFLANG_CONFLICT` | `v5_page` | page | template | technical |
| `HREFLANG_INVALID_CODE` | `v5_page` | page | template | technical |
| `HREFLANG_LANG_MISMATCH` | `seo_relations` | whole site | template | technical |
| `HREFLANG_NO_RETURN_LINK` | `v5_cross_page` | whole site | template | technical |
| `HREFLANG_NO_SELF` | `v5_page` | page | template | technical |
| `HREFLANG_NO_X_DEFAULT` | `v5_page` | page | template | technical |
| `HREFLANG_RELATIVE` | `page_signals` | page | template | technical |
| `HREFLANG_TO_BROKEN` | `hreflang_targets` | page | template | technical |
| `HREFLANG_TO_NOINDEX` | `hreflang_targets` | page | template | technical |
| `HREFLANG_TO_NON_CANONICAL` | `hreflang_targets` | page | template | technical |
| `HREFLANG_TO_REDIRECT` | `hreflang_targets` | page | template | technical |
| `HTML_INVALID` | `nu` | template | template | technical |
| `HTML_LANG_MISSING` | `v5_page` | page | template | experience |
| `HTML_STRUCTURE_INCOMPLETE` | `v5_page` | page | template | technical |
| `HTTP_NOT_REDIRECTED` | `http_redirect` | host | subject | security |
| `IMAGES_EAGER_BELOW_FOLD` | `visit_loading` | page + device | template | performance |
| `IMAGE_ALT_IS_FILENAME` | `seo_scan` | page | page | experience |
| `IMAGE_ALT_MISSING` | `v5_page` | page | template | experience |
| `IMAGE_ALT_TOO_LONG` | `seo_scan` | page | page | experience |
| `IMAGE_DIMENSIONS_MISSING` | `page_checks` | page | template | performance |
| `IMAGE_FILENAME_UNINFORMATIVE` | `answer_scan` | page | template | content |
| `IMAGE_NOT_RESPONSIVE` | `page_checks` | page | template | performance |
| `IMAGE_SITEMAP_MISSING` | `image_sitemap` | whole site | subject | content |
| `IMG_ASPECT_RATIO_MISMATCH` | `image_rendered` | page + device | subject | experience |
| `IMG_BLANK` | `image_qc` | page | subject | content |
| `IMG_CONTEXT_MISMATCH` | `image_vision` | page | subject | content |
| `IMG_DECODE_FAILED` | `image_qc` | page | subject | content |
| `IMG_DEFAULT_PLACEHOLDER` | `image_placeholders` | whole site | subject | content |
| `IMG_DIMENSION_TOO_SMALL` | `image_qc` | page | subject | content |
| `IMG_DISTORTED` | `image_rendered` | page + device | subject | content |
| `IMG_EXCESSIVE_CROP` | `image_rendered` | page + device | subject | content |
| `IMG_ORIENTATION_INVALID` | `image_qc` | page | subject | content |
| `IMG_REPEATED_PLACEHOLDER` | `image_placeholders` | whole site | subject | content |
| `IMG_REPLACED_BY_PLACEHOLDER` | `image_swap` | page + device | subject | content |
| `IMG_UPSCALE_BLUR` | `image_rendered` | page + device | subject | content |
| `IMG_WRONG_VARIANT` | `image_vision` | page | subject | content |
| `INDEX_SIGNALS_CONFLICT` | `v5_page` | page | page | technical |
| `INTERNAL_NOFOLLOW` | `v5_page` | page | template | links |
| `JOURNEY_FAILED` | `journeys` | whole site | subject | experience |
| `JS_SHELL_SUSPECTED` | `v5_page` | page | template | experience |
| `LAB_ACCESSIBILITY` | `lighthouse` | template | template | experience |
| `LAB_PERFORMANCE` | `lighthouse` | template | template | performance |
| `LAYOUT_SHIFT` | `visits` | page + device | template | experience |
| `LCP_IMAGE_LAZY` | `visits` | page + device | template | performance |
| `LINKS_ONLY_AFTER_JS` | `visits` | page + device | template | experience |
| `LINK_ACCESS_DENIED` | `v5_links` | page | subject | links |
| `LINK_BLOCKED_BY_ROBOTS` | `v5_links` | page | subject | links |
| `LINK_CHECK` | `v5_links` | page | subject | links |
| `LINK_INSECURE_HTTP` | `v5_links` | page | subject | security |
| `LINK_MALFORMED` | `v5_links` | page | subject | links |
| `LINK_NOT_VERIFIED` | `v5_links` | page | subject | links |
| `LINK_NO_ANCHOR_TEXT` | `seo_scan` | page | template | links |
| `LINK_REDIRECT_UNRESOLVED` | `v5_links` | page | subject | links |
| `LINK_TO_LOCALHOST` | `seo_scan` | page | template | links |
| `LINK_TO_NOINDEX` | `link_graph` | whole site | subject | links |
| `LINK_TO_NON_CANONICAL` | `link_graph` | whole site | subject | links |
| `LINK_TO_PRIVATE_ADDRESS` | `v5_links` | page | subject | security |
| `LLMS_TXT_INVALID` | `llms_txt` | whole site | subject | content |
| `LLMS_TXT_LINK_BROKEN` | `llms_txt` | whole site | subject | content |
| `LOCAL_BUSINESS_ADDRESS_MISSING` | `answer_scan` | page | template | content |
| `LOCAL_BUSINESS_HOURS_MISSING` | `answer_scan` | page | template | content |
| `LOCAL_BUSINESS_PHONE_MISSING` | `answer_scan` | page | template | content |
| `LOW_RELEVANCE` | `semantic` | whole site | template | content |
| `MAIN_LANDMARK_MISSING` | `answer_scan` | page | template | experience |
| `MERCHANT_POLICY_INCOMPLETE` | `answer_scan` | page | template | content |
| `META_REFRESH` | `v5_page` | page | template | technical |
| `MIXED_CONTENT` | `v5_page` | page | template | security |
| `MOBILE_ALTERNATE_NOT_RECIPROCAL` | `seo_relations` | whole site | template | technical |
| `MOBILE_HORIZONTAL_OVERFLOW` | `visit_loading` | page + device | template | experience |
| `MOBILE_PAIR_MISMATCH` | `seo_relations` | whole site | template | technical |
| `MOBILE_STRUCTURED_DATA_MISSING` | `visit_loading` | page + device | template | technical |
| `NAV_LANDMARK_MISSING` | `answer_scan` | page | template | experience |
| `NEAR_DUPLICATE` | `link_graph` | whole site | subject | content |
| `NOINDEX_IN_SITEMAP` | `v5_page` | page | page | technical |
| `NOT_IN_SITEMAP` | `v5_cross_page` | whole site | template | technical |
| `NOT_REACHABLE_FROM_HOME` | `link_graph` | whole site | template | links |
| `OFFER_RETURN_POLICY_MISSING` | `answer_scan` | page | template | content |
| `OFFER_SHIPPING_MISSING` | `answer_scan` | page | template | content |
| `OG_IMAGE_SHARED` | `og_shared` | whole site | subject | content |
| `OPENING_HOURS_INVALID` | `answer_scan` | page | template | content |
| `OPEN_GRAPH_INCOMPLETE` | `v5_page` | page | template | content |
| `ORPHAN_PAGE` | `v5_cross_page` | whole site | template | links |
| `PAGE_CHECK` | `v5_page` | page | template | content |
| `PAGE_CLIENT_ERROR` | `v5_page` | page | page | technical |
| `PAGE_CO2_HIGH` | `page_weight` | page | template | performance |
| `PAGE_EMPTY` | `v5_page` | page | template | content |
| `PAGE_JS_HEAVY` | `page_weight` | page | template | performance |
| `PAGE_NOFOLLOW` | `v5_page` | page | template | links |
| `PAGE_NOT_FOUND` | `v5_page` | page | page | technical |
| `PAGE_NOT_HTTPS` | `security_headers` | page | template | security |
| `PAGE_NO_LINKS` | `v5_page` | page | template | links |
| `PAGE_SERVER_ERROR` | `v5_page` | page | page | technical |
| `PAGE_TOO_LARGE_TO_AUDIT` | `v5_page` | page | page | technical |
| `PAGE_UNREACHABLE` | `v5_page` | page | page | technical |
| `PAGE_WEIGHT_HEAVY` | `page_weight` | page | template | performance |
| `PAGINATION_CANONICAL_TO_FIRST` | `page_checks` | page | template | technical |
| `PAGINATION_NOINDEX` | `page_checks` | page | template | technical |
| `PAGINATION_REL_INVALID` | `page_checks` | page | template | technical |
| `PAGINATION_REL_NOT_RECIPROCAL` | `page_checks` | page | template | technical |
| `PARAMETER_URL_INDEXABLE` | `link_graph` | whole site | template | technical |
| `PLACEHOLDER_TEXT` | `seo_scan` | page | page | content |
| `PRELOAD_UNUSED` | `visit_loading` | page + device | template | performance |
| `PRIVACY_LINK_MISSING` | `answer_scan` | page | template | content |
| `PRODUCT_AVAILABILITY_MISSING` | `product` | template | template | content |
| `PRODUCT_CURRENCY_MISSING` | `product` | template | template | content |
| `PRODUCT_DATA_MISSING` | `product` | template | template | content |
| `PRODUCT_IDENTIFIER_MISSING` | `product` | template | template | content |
| `PRODUCT_IMAGE_MISSING` | `product` | template | template | content |
| `PRODUCT_NAME_MISSING` | `product` | template | template | content |
| `PRODUCT_PRICE_MISSING` | `product` | template | template | content |
| `PROTOCOL_RELATIVE_URL` | `seo_scan` | page | template | security |
| `QUESTION_HEADING_NO_ANSWER` | `answer_scan` | page | page | content |
| `READABILITY_DIFFICULT` | `seo_scan` | page | page | content |
| `REDIRECTED_LINK` | `v5_links` | page | subject | links |
| `REDIRECT_CHAIN` | `v5_links` | page | subject | links |
| `REDIRECT_LOOP` | `v5_links` | page | subject | links |
| `ROBOTS_OUTSIDE_HEAD` | `seo_scan` | page | template | technical |
| `ROBOTS_TXT_BLOCKS_ASSETS` | `robots_lint` | host | subject | technical |
| `ROBOTS_TXT_BLOCKS_SITE` | `robots_lint` | host | subject | technical |
| `ROBOTS_TXT_SITEMAP` | `robots_lint` | host | subject | technical |
| `ROBOTS_TXT_SYNTAX` | `robots_lint` | host | subject | technical |
| `ROBOTS_TXT_TOO_BIG` | `robots_lint` | host | subject | technical |
| `ROBOTS_TXT_UNAVAILABLE` | `robots_lint` | host | subject | technical |
| `SCHEMA_DATE_INVALID` | `answer_scan` | page | template | content |
| `SCHEMA_DUPLICATE_CONFLICT` | `answer_scan` | page | template | content |
| `SCHEMA_FIELD_MISSING` | `schema` | page | template | content |
| `SCHEMA_IMAGE_URL_INVALID` | `answer_scan` | page | template | content |
| `SCHEMA_JSON_INVALID` | `v5_page` | page | template | content |
| `SCHEMA_MISSING` | `v5_page` | page | template | content |
| `SCHEMA_PROPERTY_UNKNOWN` | `answer_scan` | page | template | content |
| `SCHEMA_RECOMMENDED_MISSING` | `schema` | page | template | content |
| `SCHEMA_SAMEAS_INVALID` | `answer_scan` | page | template | content |
| `SCHEMA_TYPE_UNKNOWN` | `answer_scan` | page | template | content |
| `SCHEMA_VALUE_INVALID` | `schema` | page | template | content |
| `SCRIPT_INTEGRITY_MISSING` | `answer_scan` | page | template | security |
| `SEARCH_ENGINE_BLOCKED` | `robots_lint` | host | subject | technical |
| `SEARCH_PAGE_NOT_OK` | `search_console` | whole site | page | technical |
| `SECRET_IN_PAGE` | `answer_scan` | page | page | security |
| `SECURITY_NO_CSP` | `security_headers` | page | template | security |
| `SECURITY_NO_FRAME_PROTECTION` | `security_headers` | page | template | security |
| `SECURITY_NO_HSTS` | `security_headers` | page | template | security |
| `SECURITY_NO_NOSNIFF` | `security_headers` | page | template | security |
| `SECURITY_NO_REFERRER_POLICY` | `security_headers` | page | template | security |
| `SEMANTIC_SIMILAR` | `semantic` | whole site | template | content |
| `SIGNAL_URL_INSECURE_HTTP` | `v5_links` | page | subject | technical |
| `SITEMAP_DUPLICATE_URLS` | `sitemap_files` | whole site | subject | technical |
| `SITEMAP_FORMAT_INVALID` | `sitemap_files` | whole site | subject | technical |
| `SITEMAP_HREFLANG_INVALID` | `sitemap_extensions` | whole site | subject | technical |
| `SITEMAP_IMAGE_ENTRY_INVALID` | `sitemap_extensions` | whole site | subject | technical |
| `SITEMAP_LASTMOD_FUTURE` | `v5_sitemap_files` | whole site | subject | technical |
| `SITEMAP_LASTMOD_INVALID` | `v5_sitemap_files` | whole site | subject | technical |
| `SITEMAP_LASTMOD_MISSING` | `v5_sitemap_files` | whole site | subject | technical |
| `SITEMAP_NEWS_ENTRY_INVALID` | `sitemap_extensions` | whole site | subject | technical |
| `SITEMAP_PAGE_NO_IMPRESSIONS` | `search_console` | whole site | template | content |
| `SITEMAP_SLASH_DUPLICATE` | `v5_cross_page` | whole site | template | technical |
| `SITEMAP_TOO_LARGE` | `sitemap_files` | whole site | subject | technical |
| `SITEMAP_UNAVAILABLE` | `sitemap_files` | whole site | subject | technical |
| `SITEMAP_URL_BLOCKED_BY_ROBOTS` | `v5_page` | page | page | technical |
| `SITEMAP_URL_NOT_HTML` | `v5_page` | page | page | technical |
| `SITEMAP_URL_PARAMETERS` | `v5_page` | page | page | technical |
| `SITEMAP_URL_PRIVATE` | `v5_page` | page | page | security |
| `SITEMAP_URL_REDIRECTS` | `v5_page` | page | page | technical |
| `SITEMAP_VIDEO_ENTRY_INVALID` | `sitemap_extensions` | whole site | subject | technical |
| `SLOW_MAIN_CONTENT` | `visits` | page + device | template | performance |
| `SLOW_RESPONSE_TO_TAP` | `visits` | page + device | template | experience |
| `SLOW_SERVER` | `v5_page` | page | template | performance |
| `SNIPPET_BLOCKED` | `seo_scan` | page | template | content |
| `SOFT_404` | `v5_page` | page | page | technical |
| `SPELLING` | `languagetool` | template | template | content |
| `STATIC_FILES_NOT_CACHED` | `image_cache` | whole site | subject | performance |
| `STATIC_FILE_REQUESTED_TWICE` | `visit_loading` | page + device | template | performance |
| `TABLE_HEADERS_MISSING` | `answer_scan` | page | template | experience |
| `TERMS_LINK_MISSING` | `answer_scan` | page | template | content |
| `TERM_REPEATED` | `answer_scan` | page | page | content |
| `THIN_CONTENT` | `v5_page` | page | template | content |
| `THIRD_PARTY_SCRIPTS_MANY` | `visit_loading` | page + device | template | performance |
| `TITLE_DUPLICATE` | `v5_cross_page` | whole site | page | content |
| `TITLE_MISSING` | `v5_page` | page | template | content |
| `TITLE_MULTIPLE` | `v5_page` | page | template | technical |
| `TITLE_OUTSIDE_HEAD` | `seo_scan` | page | template | technical |
| `TITLE_OVER_PIXELS` | `seo_scan` | page | page | content |
| `TITLE_SAME_AS_H1` | `seo_scan` | page | page | content |
| `TITLE_TOO_LONG` | `v5_page` | page | template | content |
| `TITLE_TOO_SHORT` | `v5_page` | page | template | content |
| `UNSAFE_CROSS_ORIGIN_LINK` | `seo_scan` | page | template | security |
| `URL_DOUBLE_SLASH` | `v5_page` | page | template | technical |
| `URL_HAS_SPACE` | `seo_scan` | page | page | technical |
| `URL_NON_ASCII` | `seo_scan` | page | page | technical |
| `URL_REPETITIVE_PATH` | `seo_scan` | page | page | technical |
| `URL_TOO_LONG` | `v5_page` | page | template | technical |
| `URL_UNDERSCORES` | `v5_page` | page | template | technical |
| `URL_UPPERCASE` | `v5_page` | page | template | technical |
| `VIDEO_CONTENT_URL_MISSING` | `answer_scan` | page | template | content |
| `VIDEO_DESCRIPTION_MISSING` | `answer_scan` | page | template | content |
| `VIDEO_DURATION_INVALID` | `answer_scan` | page | template | content |
| `VIDEO_NOT_MARKED_UP` | `answer_scan` | page | template | content |
| `VIDEO_SCHEMA_INCOMPLETE` | `answer_scan` | page | template | content |
| `VIDEO_THUMBNAIL_MISSING` | `answer_scan` | page | template | content |
| `VIEWPORT_BLOCKS_ZOOM` | `page_signals` | page | template | experience |
| `VIEWPORT_MISSING` | `v5_page` | page | template | experience |
| `VIEWPORT_NOT_RESPONSIVE` | `page_signals` | page | template | experience |
| `WI_COMPONENT_BROKEN` | `wi_components` | page | subject | experience |
| `WI_COMPONENT_MISSING` | `wi_components` | page | subject | experience |
| `WI_DATA_MISMATCH` | `wi_components` | page | subject | content |
| `WI_DATA_MISSING` | `wi_components` | page | subject | content |

Unmapped rules: none.
Rules with no live V6 producer: `SITEMAP_LASTMOD_INVALID`, `SITEMAP_LASTMOD_FUTURE`, `SITEMAP_LASTMOD_MISSING` (fixes can exist only from imported V5 history; always unchanged). Their generic form from V5 imports made before Phase 2, `PAGE_CHECK` with subject `SITEMAP_DUPLICATE_URLS`, `SITEMAP_FETCH_FAILED`, `SITEMAP_LASTMOD_FUTURE`, `SITEMAP_LASTMOD_INVALID`, `SITEMAP_LASTMOD_MISSING`, `SITEMAP_TOO_LARGE`, is always unchanged too.
Generic `PAGE_CHECK` fixes from before Phase 2 (subject = a V5 code) are judged with the judged set of the rule their code maps to, so a restricted rule restricts its generic form too.
