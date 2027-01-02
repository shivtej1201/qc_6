"""Which checker decides each rule, on what, and when its silence proves a fix (Phase 3.1 acceptance audit).

rule_code -> producing checker -> inspected scope -> conclusive result condition -> hold condition.

A fix that a check did not see is verified only when the checker that produces its rule ran and gave a conclusive
answer for every page the fix was last found on (or, for site-wide rules, for the whole site). Otherwise:
  * "unchanged" — the fix keeps its status with no event (the checker didn't run there, or the page wasn't covered);
  * "held" — one 'unverified' event per fix and check, status kept (the checker ran but its answer was incomplete).
Every rule in qc6.domain.rules.RULES has exactly one entry here (tests/test_fix_verification.py checks it).
"""
from __future__ import annotations

from typing import Dict, NamedTuple, Tuple


class Checker(NamedTuple):
    rules: Tuple[str, ...]
    scope: str          # what one run of the checker inspects
    conclusive: str     # when the absence of a finding verifies a fix
    hold: str           # what keeps the fix as it is (unchanged) or holds it ('unverified'): checker failed /
                        # skipped / timed out / incomplete
    level: str = ""     # inspection scope: page | page + device | template | host | whole site
    evidence: str = ""  # where the verdict comes from


PAGE_OUTCOME = ("the page's own outcome: failed / timed out / 5xx / challenged / robots-blocked / checks_incomplete "
                "-> held; 404 / 410 -> verified as removed; page not in this check -> unchanged")

CHECKERS: Dict[str, Checker] = {
    "v5_page": Checker(
        ("PAGE_NOT_FOUND", "PAGE_SERVER_ERROR", "PAGE_CLIENT_ERROR", "PAGE_UNREACHABLE", "SLOW_SERVER", "SOFT_404",
         "TITLE_MISSING", "TITLE_TOO_SHORT", "TITLE_TOO_LONG", "TITLE_MULTIPLE", "DESCRIPTION_MISSING",
         "DESCRIPTION_TOO_SHORT", "DESCRIPTION_TOO_LONG", "DESCRIPTION_MULTIPLE", "H1_MISSING", "H1_MULTIPLE", "H1_EMPTY",
         "HEADING_LEVEL_SKIPPED", "CANONICAL_MISSING", "CANONICAL_MULTIPLE", "CANONICAL_OUTSIDE_HEAD",
         "CANONICAL_CROSS_DOMAIN", "CANONICAL_ELSEWHERE", "CHARSET_MISSING", "HTML_LANG_MISSING",
         "HTML_STRUCTURE_INCOMPLETE", "VIEWPORT_MISSING", "IMAGE_ALT_MISSING", "INDEX_SIGNALS_CONFLICT",
         "INTERNAL_NOFOLLOW", "PAGE_NOFOLLOW", "PAGE_NO_LINKS", "PAGE_EMPTY", "THIN_CONTENT", "JS_SHELL_SUSPECTED",
         "META_REFRESH", "MIXED_CONTENT", "OPEN_GRAPH_INCOMPLETE", "SCHEMA_JSON_INVALID", "SCHEMA_MISSING",
         "HREFLANG_CONFLICT", "HREFLANG_INVALID_CODE", "HREFLANG_NO_SELF", "HREFLANG_NO_X_DEFAULT",
         "PAGE_TOO_LARGE_TO_AUDIT", "URL_DOUBLE_SLASH", "URL_TOO_LONG", "URL_UNDERSCORES", "URL_UPPERCASE",
         "SITEMAP_URL_REDIRECTS", "SITEMAP_URL_PARAMETERS", "SITEMAP_URL_NOT_HTML", "SITEMAP_URL_PRIVATE",
         "SITEMAP_URL_BLOCKED_BY_ROBOTS", "NOINDEX_IN_SITEMAP", "PAGE_CHECK"),
        "every page the check fetched (V5 engine: fetch, parse and its page audit are stored together)",
        "the page was fetched and stored (a parse error leaves it pending: the whole check is incomplete)",
        PAGE_OUTCOME + "; image audit off (run option images=false) -> IMAGE_ALT_MISSING and every fix found by the "
        "image audit unchanged"),
    "v5_links": Checker(
        ("BROKEN_LINK", "REDIRECTED_LINK", "BROKEN_IMAGE", "REDIRECT_CHAIN", "REDIRECT_LOOP", "LINK_CHECK",
         "LINK_NOT_VERIFIED", "LINK_REDIRECT_UNRESOLVED", "LINK_ACCESS_DENIED", "LINK_BLOCKED_BY_ROBOTS",
         "LINK_INSECURE_HTTP", "LINK_MALFORMED", "LINK_TO_PRIVATE_ADDRESS", "SIGNAL_URL_INSECURE_HTTP"),
        "links and images on the fetched pages, each target validated once",
        "the linking pages were fetched and the target got a final answer",
        PAGE_OUTCOME + "; target not validated in this check (not verified, unresolved redirect, access denied, "
        "robots-blocked, network error) -> unchanged; image audit off (images=false) -> BROKEN_IMAGE and image "
        "targets of the other link rules unchanged"),
    "v5_cross_page": Checker(
        ("TITLE_DUPLICATE", "DESCRIPTION_DUPLICATE", "H1_DUPLICATE", "CONTENT_DUPLICATE", "ORPHAN_PAGE",
         "NOT_IN_SITEMAP", "SITEMAP_SLASH_DUPLICATE", "HREFLANG_NO_RETURN_LINK"),
        "every fetched page of a whole-site check",
        "a whole-site check, not cut by limits, in which every page answered; NOT_IN_SITEMAP only when the pages came "
        "from the sitemap and the spider was off; SITEMAP_SLASH_DUPLICATE only when the pages came from the sitemap; "
        "HREFLANG_NO_RETURN_LINK only on pages whose every hreflang target is an audited page with hreflang; "
        "ORPHAN_PAGE only when V5 ran its orphan check (2 or more pages answered 2xx)",
        "spot / cut check or other source of pages -> unchanged; orphan check not run (fewer than 2 pages answered "
        "2xx) -> ORPHAN_PAGE unchanged, also as a generic PAGE_CHECK; a page failed -> held (site_incomplete); "
        "duplicates while any page is robots-blocked -> held (robots_blocked_pages)"),
    "sitemap_files": Checker(
        ("SITEMAP_UNAVAILABLE", "SITEMAP_TOO_LARGE", "SITEMAP_DUPLICATE_URLS", "SITEMAP_FORMAT_INVALID"),
        "every sitemap file the check's discovery read (qc6.sitemap_audit.findings: whole-site checks that read the "
        "sitemap; the per-file list is kept in runs/<id>/sitemap_files.json.gz)",
        "the sitemap file gave the site's own answer (read, 404 / 410, unreadable XML, over the limits); every "
        "sitemap, also one no longer listed, when the reader saw the whole tree and every file answered; "
        "SITEMAP_DUPLICATE_URLS not when the reader stopped at a limit",
        "file refused (403 / 429 / CDN), 5xx, timeout, DNS / TLS / connection error -> unchanged; URL-list, spot or "
        "resumed-without-list check (sitemap not read) -> unchanged; reader stopped at a limit -> unread files and "
        "SITEMAP_DUPLICATE_URLS unchanged; a page failed -> held (site_incomplete, cross-page rule)"),
    "v5_sitemap_files": Checker(
        ("SITEMAP_LASTMOD_INVALID", "SITEMAP_LASTMOD_FUTURE", "SITEMAP_LASTMOD_MISSING"),
        "V5's per-sitemap lastmod tables, which a V6 check never fills (fixes exist only from imported V5 history, also "
        "as a generic PAGE_CHECK whose subject is the V5 code: LEGACY_SITEMAP_FILE_SUBJECTS; invalid dates of a V6 "
        "check are reported per file by SITEMAP_FORMAT_INVALID)",
        "never in V6: the checker doesn't run",
        "always unchanged, in both forms (fetching the sitemap address as a page decides nothing)"),
    "seo_scan": Checker(
        ("ANCHOR_NOT_DESCRIPTIVE", "BROKEN_BOOKMARK", "CANONICAL_HAS_FRAGMENT", "CANONICAL_INVALID", "CANONICAL_RELATIVE",
         "CUSTOM_SEARCH", "DESCRIPTION_OUTSIDE_HEAD", "DESCRIPTION_OVER_PIXELS", "FORM_INSECURE", "H1_TOO_LONG",
         "H2_MISSING", "H2_TOO_LONG", "HEAD_VALUE_UNFILLED", "HIGH_EXTERNAL_OUTLINKS", "HIGH_INTERNAL_OUTLINKS",
         "IMAGE_ALT_IS_FILENAME", "IMAGE_ALT_TOO_LONG",
         "LINK_NO_ANCHOR_TEXT", "LINK_TO_LOCALHOST", "PLACEHOLDER_TEXT", "PROTOCOL_RELATIVE_URL", "READABILITY_DIFFICULT",
         "ROBOTS_OUTSIDE_HEAD", "SNIPPET_BLOCKED", "TITLE_OUTSIDE_HEAD", "TITLE_OVER_PIXELS", "TITLE_SAME_AS_H1",
         "UNSAFE_CROSS_ORIGIN_LINK", "URL_HAS_SPACE", "URL_NON_ASCII", "URL_REPETITIVE_PATH"),
        "each HTML page's scan record (qc6.seo_checks in the parse hook; checkpointed for pause / resume)",
        "the page has a scan record without a 'seo' scan error",
        "scan raised -> held (checks_incomplete); no scan record (e.g. lost before a crash checkpoint) -> unchanged"),
    "page_signals": Checker(
        ("HREFLANG_RELATIVE", "VIEWPORT_BLOCKS_ZOOM", "VIEWPORT_NOT_RESPONSIVE"),
        "each HTML page's scan record (qc6.site_checks.page_signals)",
        "the page has a scan record without a 'signals' scan error",
        "scan raised -> held (checks_incomplete); no scan record -> unchanged"),
    "answer_scan": Checker(
        ("ARTICLE_AUTHOR_MISSING", "ARTICLE_DATE_MISSING", "BUTTON_NO_NAME", "ENTITY_NAME_MISMATCH",
         "FAQ_SCHEMA_NOT_VISIBLE", "FORM_FIELD_NO_LABEL", "MAIN_LANDMARK_MISSING", "QUESTION_HEADING_NO_ANSWER",
         "SCHEMA_DATE_INVALID", "SCHEMA_SAMEAS_INVALID",
         # qc6.ruleset_page_checks, run by qc6.answer_checks.scan
         "LOCAL_BUSINESS_ADDRESS_MISSING", "PRIVACY_LINK_MISSING", "SCHEMA_IMAGE_URL_INVALID", "SCHEMA_PROPERTY_UNKNOWN",
         "SCHEMA_TYPE_UNKNOWN", "SECRET_IN_PAGE", "VIDEO_SCHEMA_INCOMPLETE", "VIDEO_THUMBNAIL_MISSING",
         # qc6.ruleset_schema_checks and qc6.ruleset_trust_checks, run by qc6.ruleset_page_checks.scan
         "ABOUT_LINK_MISSING", "CONTACT_ROUTE_MISSING", "FAVICON_MISSING", "IMAGE_FILENAME_UNINFORMATIVE",
         "NAV_LANDMARK_MISSING", "SCRIPT_INTEGRITY_MISSING", "TABLE_HEADERS_MISSING", "TERMS_LINK_MISSING",
         "TERM_REPEATED",
         "AUDIO_METADATA_MISSING", "LOCAL_BUSINESS_HOURS_MISSING", "LOCAL_BUSINESS_PHONE_MISSING",
         "MERCHANT_POLICY_INCOMPLETE", "OFFER_RETURN_POLICY_MISSING", "OFFER_SHIPPING_MISSING",
         "OPENING_HOURS_INVALID", "SCHEMA_DUPLICATE_CONFLICT", "VIDEO_CONTENT_URL_MISSING",
         "VIDEO_DESCRIPTION_MISSING", "VIDEO_DURATION_INVALID", "VIDEO_NOT_MARKED_UP",),
        "each HTML page's scan record (qc6.answer_checks and qc6.ruleset_page_checks in the parse hook, same record "
        "as qc6.seo_checks)",
        "the page has a scan record without an 'answer' scan error",
        "scan raised -> held (checks_incomplete); no scan record -> unchanged"),
    "page_checks": Checker(
        ("IMAGE_DIMENSIONS_MISSING", "IMAGE_NOT_RESPONSIVE", "PAGINATION_CANONICAL_TO_FIRST", "PAGINATION_NOINDEX",
         "PAGINATION_REL_INVALID", "PAGINATION_REL_NOT_RECIPROCAL"),
        "each HTML page's scan record (qc6.page_checks)",
        "the page has a scan record; PAGINATION_REL_NOT_RECIPROCAL also needs every rel=next/prev target scanned (2xx)",
        "image / pagination step raised -> every page held (checks_incomplete); no scan record or a target not "
        "scanned (robots-blocked, failed, not crawled) -> unchanged"),
    "schema": Checker(
        ("EMI_INVALID", "EMI_MISSING", "SCHEMA_FIELD_MISSING", "SCHEMA_RECOMMENDED_MISSING", "SCHEMA_VALUE_INVALID"),
        "each 2xx HTML page's schema record (qc6.schema_check, same scan record)",
        "the page has a scan record",
        "no scan record -> unchanged"),
    "product": Checker(
        ("PRODUCT_DATA_MISSING", "PRODUCT_NAME_MISSING", "PRODUCT_PRICE_MISSING", "PRODUCT_CURRENCY_MISSING",
         "PRODUCT_AVAILABILITY_MISSING", "PRODUCT_IDENTIFIER_MISSING", "PRODUCT_IMAGE_MISSING"),
        "each page's product extraction (scan record); PRODUCT_DATA_MISSING also compares the template's other pages",
        "field rules: the page has product data now; PRODUCT_DATA_MISSING: the page has product data now, or a "
        "whole-site check in which every page answered and none was robots-blocked",
        "no scan record, or no product data for a field rule -> unchanged; peers unknown -> held"),
    "og_shared": Checker(
        ("OG_IMAGE_SHARED",),
        "each 2xx product page's og:image (qc6.seo_checks.og_image, same scan record) compared across the site's "
        "product pages",
        "a whole-site check, not cut by limits, in which every page answered and every HTML page has a scan record",
        "spot / cut check -> unchanged; a page failed -> held (site_incomplete); pages robots-blocked -> held "
        "(robots_blocked_pages); a page without a scan record -> unchanged"),
    "entity_compare": Checker(
        ("CONTACT_DETAILS_INCONSISTENT", "BRAND_DETAILS_INCONSISTENT", "ENTITY_ID_UNSTABLE"),
        "each 2xx page's organisations (qc6.ruleset_cross_checks.entities, same scan record) compared across the "
        "site's pages",
        "a whole-site check, not cut by limits, in which every page answered and every HTML page has a scan record",
        "spot / cut check -> unchanged; a page failed -> held (site_incomplete); pages robots-blocked -> held "
        "(robots_blocked_pages); a page without a scan record -> unchanged"),
    "llms_txt": Checker(
        ("LLMS_TXT_LINK_BROKEN", "LLMS_TXT_INVALID"),
        "the site's /llms.txt: one request per whole-site check, after the crawl (robots.txt, the check's pacing, the "
        "SSRF-safe client); its links are matched to the pages the check fetched, never fetched again",
        "a whole-site check in which llms.txt answered (or is absent: 404 / 410 / an HTML page); the links rule only "
        "when every link to the site's pages was fetched, or one is broken",
        "spot check, URL list, robots.txt disallows it, an error, 5xx or 429 -> unchanged"),
    "sitemap_extensions": Checker(
        ("SITEMAP_IMAGE_ENTRY_INVALID", "SITEMAP_VIDEO_ENTRY_INVALID", "SITEMAP_NEWS_ENTRY_INVALID",
         "SITEMAP_HREFLANG_INVALID"),
        "each sitemap file's image, video, news and hreflang entries (the reader's extensions record, kept in "
        "runs/<id>/sitemap_files.json.gz)",
        "a whole-site check that read the sitemap: every sitemap when the reader saw the whole tree and every file "
        "answered, else the files it read",
        "spot check, URL list, or a file read before the extensions record -> unchanged"),
    "image_sitemap": Checker(
        ("IMAGE_SITEMAP_MISSING",),
        "the distinct images on the site's pages (image QC) and the image entries of the sitemaps read",
        "a whole-site check in which the reader saw the whole sitemap tree and image QC ran",
        "spot check, image QC off or failed, or the sitemap tree not read whole -> unchanged"),
    "cookie_flags": Checker(
        ("COOKIE_FLAGS_MISSING",),
        "the names and flags of the cookies the page's response set (qcv5 cookie_flags, never their values)",
        "the page's response was recorded with its cookie summary",
        "a page recorded before the cookie summary, or without a scan record -> unchanged"),
    "image_cache": Checker(
        ("STATIC_FILES_NOT_CACHED",),
        "the Cache-Control and Expires headers of each image the check fetched (kept with its image facts)",
        "a whole-site check with 5 or more images whose headers are known",
        "spot check, image QC off or failed, or fewer than 5 images known -> unchanged"),
    "security_headers": Checker(
        ("PAGE_NOT_HTTPS", "SECURITY_NO_HSTS", "SECURITY_NO_CSP", "SECURITY_NO_NOSNIFF", "SECURITY_NO_FRAME_PROTECTION",
         "SECURITY_NO_REFERRER_POLICY"),
        "the response headers recorded for each fetched page",
        "the page's headers were recorded",
        "headers not recorded -> unchanged"),
    "http_redirect": Checker(
        ("HTTP_NOT_REDIRECTED",), "one request to http:// of the home page (whole-site checks only)",
        "the request completed, or the connection was refused (nothing listens on http)",
        "spot check, timeout or other error -> unchanged"),
    "robots_lint": Checker(
        ("ROBOTS_TXT_UNAVAILABLE", "ROBOTS_TXT_TOO_BIG", "ROBOTS_TXT_SYNTAX", "ROBOTS_TXT_SITEMAP", "ROBOTS_TXT_BLOCKS_SITE",
         "ROBOTS_TXT_BLOCKS_ASSETS", "SEARCH_ENGINE_BLOCKED", "AI_CRAWLER_BLOCKED"),
        "the site's robots.txt as fetched by this check; BLOCKS_ASSETS also the CSS / JS the fetched pages load",
        "robots.txt answered (2xx, or 404 / 410: none) and the lint ran; BLOCKS_ASSETS also: the asset list wasn't "
        "capped, and a whole-site check in which every page answered and none was robots-blocked",
        "lint failed or robots.txt not conclusive -> unchanged; asset list capped -> unchanged; a page failed -> held "
        "(site_incomplete); pages robots-blocked -> held (robots_blocked_pages)"),
    "env_audit": Checker(
        ("ENV_URL_DEV", "ENV_URL_QA", "ENV_URL_UAT", "ENV_URL_OTHER_SUBDOMAIN"),
        "the links of the fetched pages (qc6.host_audit)", "the audit ran", "audit failed -> unchanged"),
    "page_weight": Checker(
        ("PAGE_WEIGHT_HEAVY", "PAGE_JS_HEAVY", "HEAVY_ASSET", "ASSET_NOT_COMPRESSED", "PAGE_CO2_HIGH"),
        "pages whose weight was measured (qc6.page_weight)", "the page's weight was measured",
        "weight not measured (off, failed, page not measured) -> unchanged"),
    "image_qc": Checker(
        ("IMG_DECODE_FAILED", "IMG_BLANK", "IMG_ORIENTATION_INVALID", "IMG_DIMENSION_TOO_SMALL"),
        "each distinct image of the fetched pages, read once by the image audit's own GET up to the per-image cap and "
        "decoded with a pixel cap (qcv5.audit.image_inspect, qc6.image_qc)",
        "the image audit ran and the page's images were listed; for a fix whose image is still on the page, that image "
        "was decoded this check (DIMENSION_TOO_SMALL also accepts an image over the pixel cap: its size is in the "
        "header); an image no page uses any more is decided by its pages",
        "image audit off, checker failed -> unchanged; image still used but not decoded (over the size or pixel cap, "
        "format not decodable, not fetched) -> unchanged"),
    "image_placeholders": Checker(
        ("IMG_DEFAULT_PLACEHOLDER", "IMG_REPEATED_PLACEHOLDER"),
        "each decoded image of the fetched pages against the site's placeholder list (image_placeholders) and, for "
        "REPEATED, against the other pages of its template (qc6.image_placeholders)",
        "DEFAULT: the page's images were listed and, for a fix whose image is still on the page, that image was decoded "
        "this check; REPEATED: also a whole-site, uncut check in which every page answered; an image no page uses any "
        "more is decided by its pages",
        "image audit off, checker failed, spot check (REPEATED) -> unchanged; image still used but not decoded -> "
        "unchanged; a page failed -> held (site_incomplete) for REPEATED"),
    "link_graph": Checker(
        ("DEEP_PAGE", "NOT_REACHABLE_FROM_HOME", "CANONICAL_TO_BROKEN", "CANONICAL_TO_REDIRECT", "CANONICAL_TO_NOINDEX",
         "CANONICAL_CHAIN", "LINK_TO_NOINDEX", "LINK_TO_NON_CANONICAL", "NEAR_DUPLICATE", "PARAMETER_URL_INDEXABLE"),
        "the whole-site link graph of the fetched pages (qc6.linkgraph)",
        "DEEP_PAGE / NOT_REACHABLE_FROM_HOME: home page found, the page 2xx indexable and reached from home (a path "
        "seen through fetched pages proves it; unknown links can only shorten it); CANONICAL_*: the page's canonical "
        "target was fetched (NOINDEX / CHAIN need its HTML; BROKEN / REDIRECT also accept a validated link status); "
        "LINK_TO_*: the target page was fetched; NEAR_DUPLICATE: every fetched HTML page has a scan record and none "
        "was robots-blocked; all: whole-site, uncut, every page answered",
        "analysis failed, spot / cut check, home not found, page not reached, target not fetched -> unchanged; a page "
        "failed -> held (site_incomplete); NEAR_DUPLICATE with robots-blocked pages -> held (robots_blocked_pages)"),
    "seo_relations": Checker(
        ("CANONICAL_TARGET_MISMATCH", "CANONICAL_LOOP", "CANONICAL_SHARED",
         "MOBILE_ALTERNATE_NOT_RECIPROCAL", "MOBILE_PAIR_MISMATCH", "HREFLANG_LANG_MISMATCH"),
        "explicit canonical, mobile-alternate and hreflang relationships between the fetched pages (qc6.seo_relations; "
        "stored data only)",
        "CANONICAL_TARGET_MISMATCH: the page's canonical target was fetched with HTML, answered 2xx, is indexable, and "
        "the comparison gave a clear verdict (same page, a known variant, or a clear mismatch; mixed signals decide "
        "nothing); CANONICAL_LOOP: every page on the canonical path was fetched; CANONICAL_SHARED: whole-site, uncut "
        "check in which every page answered; MOBILE_*: every mobile page the desktop page names (rel=alternate media) was "
        "fetched with HTML; HREFLANG_LANG_MISMATCH: every hreflang target (not x-default) was fetched with HTML and "
        "declares a lang",
        "analysis failed, spot / cut check, target not fetched or not HTML, mixed signals -> unchanged; a page failed "
        "-> held (site_incomplete) for CANONICAL_SHARED"),
    "search_console": Checker(
        ("SEARCH_PAGE_NOT_OK", "SITEMAP_PAGE_NO_IMPRESSIONS"), "Search Console data synced for this check",
        "whole-site check with fresh data", "spot check, no fresh data or sync failed -> unchanged"),
    "url_inspection": Checker(
        ("GOOGLE_NOT_INDEXED", "GOOGLE_OTHER_CANONICAL"), "URL Inspection results stored for the site",
        "the page has an inspection result", "no result for the page, spot check or failure -> unchanged"),
    "hreflang_targets": Checker(
        ("HREFLANG_TO_BROKEN", "HREFLANG_TO_REDIRECT", "HREFLANG_TO_NOINDEX", "HREFLANG_TO_NON_CANONICAL"),
        "the hreflang annotations of each scanned page and their targets",
        "the page has a scan record and every hreflang target was fetched (NOINDEX / NON_CANONICAL need its HTML; "
        "BROKEN / REDIRECT also accept a validated link status); whole-site, uncut, every page answered",
        "analysis failed, no scan record or a target not fetched -> unchanged; a page failed -> held"),
    "semantic": Checker(
        ("SEMANTIC_SIMILAR", "LOW_RELEVANCE"), "the topic terms / embeddings of every scanned 2xx page",
        "the same method as before, every fetched HTML page scanned, none robots-blocked; whole-site, uncut, every "
        "page answered",
        "failed, not run (no page gave topic words), another method (embeddings fallback) or pages not scanned "
        "-> unchanged; a page failed -> held; "
        "pages robots-blocked -> held (robots_blocked_pages)"),
    "visits": Checker(
        ("A11Y_SERIOUS", "CONSENT_SHIFTS_PAGE", "CONSOLE_ERRORS", "CONTENT_ONLY_AFTER_JS", "LAYOUT_SHIFT", "LCP_IMAGE_LAZY",
         "LINKS_ONLY_AFTER_JS", "SLOW_MAIN_CONTENT", "SLOW_RESPONSE_TO_TAP"),
        "a random sample of up to 25 pages per template, random device",
        "every page (and device) the fix was last found on had an ok 2xx visit and the problem is gone from it",
        "page not sampled -> unchanged; visit failed / challenged / skipped -> held; still showing below the "
        "template threshold -> held (still_seen); LCP element unknown -> held (lcp_evidence_missing)"),
    "visit_loading": Checker(
        ("IMAGES_EAGER_BELOW_FOLD", "MOBILE_HORIZONTAL_OVERFLOW", "MOBILE_STRUCTURED_DATA_MISSING", "PRELOAD_UNUSED",
         "STATIC_FILE_REQUESTED_TWICE", "THIRD_PARTY_SCRIPTS_MANY"),
        "the visit sample (as the visits checker): the page's loading read before any scroll, its own requests and "
        "console warnings (qc6.visit_page_checks); the two MOBILE_ rules on phone visits only",
        "every page (and device) the fix was last found on had an ok 2xx visit with these facts and the problem is "
        "gone from it",
        "page not sampled, or only on the other device -> unchanged; visit failed / challenged / skipped -> held; "
        "facts not collected or still showing below the template threshold -> held (still_seen)"),
    "image_vision": Checker(
        ("IMG_CONTEXT_MISMATCH", "IMG_WRONG_VARIANT"),
        "an optional vision model through the AI provider setting (qc6.image_vision): the first content picture of up "
        "to QC6_IMAGE_VISION_MAX pages, spread over the templates, with the page's title, H1 and alt text",
        "the model gave a clear yes or no for that rule on the page's picture in this check",
        "vision off, provider unavailable, cap or time budget reached, picture not fetched or not decoded, model unsure "
        "-> unchanged"),
    "image_rendered": Checker(
        ("IMG_DISTORTED", "IMG_EXCESSIVE_CROP", "IMG_UPSCALE_BLUR", "IMG_ASPECT_RATIO_MISMATCH"),
        "each <img> of the sampled visits (up to 25 pages per template, random device, up to 100 images per page) as "
        "the browser drew it: natural size, layout box, object-fit, visibility, width / height attributes "
        "(qc6.image_rendered)",
        "every page and device the fix was last found on had an ok 2xx visit in which the image was measured (drawn, "
        "visible, not SVG, not tiny) without the problem, or the page's complete image list no longer has it",
        "page not visited on that device -> unchanged; visited but the image not measured (not drawn, hidden, too "
        "small, image list cut at 100, older visit record) -> held (image_not_measured)"),
    "image_swap": Checker(
        ("IMG_REPLACED_BY_PLACEHOLDER",),
        "each <img> of the sampled visits whose src a page script changed (the address the HTML gave is kept before the "
        "page's scripts run, qc6.image_render.FIRST_SRC_JS): the address shown and its file name (qc6.image_rendered)",
        "every page and device the fix was last found on had an ok 2xx visit in which an element with the address was "
        "drawn and visible without being replaced by a placeholder, or the page's complete image list no longer has it",
        "page not visited on that device -> unchanged; visited but the image not drawn or hidden, image list cut at "
        "100, older visit record -> held (image_not_measured)"),
    "visit_challenge": Checker(
        ("ACCESS_CHALLENGED",),
        "every request of a check: coverage pages (V5 SOURCE_WAF_BLOCKED) and real-browser visits",
        "coverage: a whole-site, uncut check in which every page answered and the challenged page loaded; visits: no "
        "visit challenged, every visit loaded (ok, 2xx / 404 / 410) and the challenged page had an ok visit",
        "coverage: spot / cut check -> unchanged, a page failed -> held (site_incomplete); visits: the challenged "
        "page not visited -> unchanged, any visit failed / skipped / blocked status -> held (visits_incomplete)"),
    "custom_js": Checker(
        ("CUSTOM_JS_FLAG",), "the pages the custom JavaScript ran on (JavaScript stage or visits)",
        "the script ran on every page (and device) the fix was last found on",
        "script didn't run on the page -> unchanged; page failed -> held"),
    "wi_components": Checker(
        ("WI_COMPONENT_MISSING", "WI_COMPONENT_BROKEN", "WI_DATA_MISMATCH", "WI_DATA_MISSING"),
        "the site's component definitions on every page of the check (server HTML) and on the browser sample "
        "(views, interactions, the page's own API)",
        "the component was decided on every page the fix was last found on: MISSING - found or not expected; BROKEN - "
        "the interaction ran (or a forbidden component is gone); MISMATCH - two or more sources compared and agree, and "
        "every value check on it that could run passed; DATA_MISSING - the component was found and every required "
        "value was read",
        "component not verified on a page (no browser view, interaction not run, fewer than two sources) -> held "
        "(component_not_verified); component no longer defined -> unchanged"),
    "nu": Checker(("HTML_INVALID",), "one page per template, top 10 templates by size",
                  "Nu is configured and returned a complete message list for the page the fix was found on",
                  "not configured or another page -> unchanged; error / non-document-error / no list -> held"),
    "languagetool": Checker(("SPELLING",), "one page per template, top 10 templates by size",
                            "LanguageTool is configured and returned a match list for the page the fix was found on",
                            "not configured or another page -> unchanged; error / no match list -> held"),
    "lighthouse": Checker(("LAB_PERFORMANCE", "LAB_ACCESSIBILITY"), "one page per template, top 10 templates by size",
                          "the category is present with a numeric score for the page the fix was found on",
                          "not configured or another page -> unchanged; run failed, category missing or score null -> "
                          "held (tool_incomplete, no finding)"),
    "pagespeed": Checker(("FIELD_EXPERIENCE_POOR",), "one page per template, top 10 templates by size",
                         "page-level (not origin) real-user data with LCP, INP and CLS each having p75 and a rating",
                         "local Lighthouse (no field data) or another page -> unchanged; origin-only / missing metric -> "
                         "held (tool_incomplete)"),
    "journeys": Checker(("JOURNEY_FAILED",), "the journeys run in this check",
                        "the journey ran and passed", "journey not run or errored -> unchanged"),
}

LEVELS = ("page", "page + device", "template", "host", "whole site")

# inspection scope and evidence source of each checker
_PROFILE: Dict[str, Tuple[str, str]] = {
    "v5_page": ("page", "V5 engine: HTTP response and stored page audit (on_page_seo_pages / issues)"),
    "v5_links": ("page", "V5 link validation of each linking page's links / images (one answer per target)"),
    "v5_cross_page": ("whole site", "V5 cross-page audit over every stored page (titles, text, links, sitemap list, "
                                    "hreflang)"),
    "sitemap_files": ("whole site", "runs/<id>/sitemap_files.json.gz: each sitemap file's outcome, size, entries, repeats and format problems"),
    "v5_sitemap_files": ("whole site", "none in V6 (V5 per-sitemap lastmod tables)"),
    "seo_scan": ("page", "parse-hook scan record of the page's HTML"),
    "answer_scan": ("page", "parse-hook scan record of the page's HTML (GEO / AEO checks)"),
    "page_signals": ("page", "parse-hook scan record of the page's HTML"),
    "page_checks": ("page", "parse-hook scan record (pagination: also the rel=next/prev pages' records)"),
    "schema": ("page", "parse-hook schema record (JSON-LD / microdata)"),
    "product": ("template", "parse-hook product extraction of the page and, for PRODUCT_DATA_MISSING, its template"),
    "og_shared": ("whole site", "each product page's og:image from its scan record, compared across the site's product pages"),
    "entity_compare": ("whole site", "each page's organisations from its scan record, compared across the site's pages"),
    "llms_txt": ("whole site", "the /llms.txt answer (status, H1, links) and the pages this check fetched"),
    "sitemap_extensions": ("whole site", "runs/<id>/sitemap_files.json.gz: each file's image / video / news / hreflang entries"),
    "image_sitemap": ("whole site", "the images of the site's pages and the sitemaps' image entries"),
    "visit_loading": ("page + device", "real-browser visit of the page on the device: render_diff.page_perf (eager images, widths, "
                      "JSON-LD types, requests, preload warnings)"),
    "cookie_flags": ("page", "the Set-Cookie headers of the page's fetch: names and flags"),
    "image_cache": ("whole site", "the caching headers of the images' fetches"),
    "security_headers": ("page", "response headers of the page's fetch"),
    "http_redirect": ("host", "one plain-HTTP request to the home page"),
    "robots_lint": ("host", "robots.txt as fetched by this check (BLOCKS_ASSETS: plus the pages' CSS / JS URLs)"),
    "env_audit": ("page", "the fetched pages' link URLs"),
    "page_weight": ("page", "measured transfer sizes of the page and its assets"),
    "image_qc": ("page", "image_facts of each image in the check's crawl database: decode state, size, transparency, "
                         "EXIF orientation, SHA-256 and 64-bit dHash"),
    "image_placeholders": ("whole site", "image_facts of each image, the site's image_placeholders list, and the "
                                         "templates of the pages using each picture"),
    "link_graph": ("whole site", "link graph, canonicals and statuses of every fetched page, plus validated link "
                                 "statuses"),
    "seo_relations": ("whole site", "canonical targets and groups, desktop/mobile pairs and hreflang targets among the "
                                    "fetched pages: status, indexability, title, H1, text fingerprint, template, "
                                    "product identifier, structured-data types and lang of both sides"),
    "search_console": ("whole site", "Google Search Console sync"),
    "url_inspection": ("page", "Google URL Inspection API result for the page"),
    "hreflang_targets": ("page", "the page's hreflang annotations and the fetch / link status of each target"),
    "semantic": ("whole site", "topic terms / embeddings of every scanned page"),
    "visits": ("page + device", "real-browser visit of the page on the device (template threshold for still_seen)"),
    "image_vision": ("page", "the page's first content picture (fetched again, SSRF-guarded, size and pixel caps) and its "
                             "title, H1 and alt text, judged by the configured vision model"),
    "image_rendered": ("page + device", "the visit's per-image record: natural size, layout box less border and "
                                        "padding, object-fit / object-position, visibility, attributes, pixel density"),
    "image_swap": ("page + device", "the visit's per-image record: the src the HTML gave, the address the browser drew, "
                                    "whether it was drawn and visible"),
    "visit_challenge": ("host", "coverage fetch outcomes (V5 SOURCE_WAF_BLOCKED) and every real-browser visit"),
    "custom_js": ("page + device", "the site's custom JavaScript result for the page (and device)"),
    "wi_components": ("page", "wi_observations of the check: each component's status, views and evidence per page"),
    "nu": ("template", "Nu HTML Checker messages for the template's sampled page"),
    "languagetool": ("template", "LanguageTool matches for the template's sampled page"),
    "lighthouse": ("template", "Lighthouse category scores for the template's sampled page"),
    "pagespeed": ("template", "PageSpeed Insights page-level field data (CrUX) for the template's sampled page"),
    "journeys": ("whole site", "the configured journey's scripted run"),
}
CHECKERS = {n: c._replace(level=_PROFILE[n][0], evidence=_PROFILE[n][1]) for n, c in CHECKERS.items()}

RULE_CHECKER: Dict[str, str] = {r: name for name, c in CHECKERS.items() for r in c.rules}

# rules whose verdict needs the HTML of every page of the site (other pages are compared with the fix's page): a
# robots-blocked page's title / text / product data / assets can't be read, so while one exists they are held
ALL_PAGE_CONTENT_RULES = frozenset({"TITLE_DUPLICATE", "DESCRIPTION_DUPLICATE", "H1_DUPLICATE", "CONTENT_DUPLICATE",
                                    "NEAR_DUPLICATE", "SEMANTIC_SIMILAR", "LOW_RELEVANCE", "PRODUCT_DATA_MISSING",
                                    "ROBOTS_TXT_BLOCKS_ASSETS", "OG_IMAGE_SHARED",
                                    "CONTACT_DETAILS_INCONSISTENT", "BRAND_DETAILS_INCONSISTENT", "ENTITY_ID_UNSTABLE"})
ALL_PAGE_CONTENT_SUBJECTS = frozenset({"DUPLICATE_TITLE", "DUPLICATE_META_DESCRIPTION", "DUPLICATE_H1",
                                       "DUPLICATE_CONTENT"})          # the same, as a generic V5 PAGE_CHECK


# the same rules as generic PAGE_CHECK fixes from V5 imports made before Phase 2 (subject = the V5 code). The specific
# finding never arrives in V6, so they are never renamed: they are kept, never judged (Phase 3.1 acceptance gate)
LEGACY_SITEMAP_FILE_SUBJECTS = frozenset({"SITEMAP_LASTMOD_INVALID", "SITEMAP_LASTMOD_FUTURE", "SITEMAP_LASTMOD_MISSING",
                                          "SITEMAP_FETCH_FAILED", "SITEMAP_TOO_LARGE", "SITEMAP_DUPLICATE_URLS"})


# the V5 image audit (switched off by the run option images=false): its rules, and the V5 codes it writes. With it off,
# no image finding can be raised, so fixes found by it are left unchanged (Phase 3.1 acceptance gate)
IMAGE_AUDIT_RULES = ("BROKEN_IMAGE", "IMAGE_ALT_MISSING")
IMAGE_AUDIT_CODES = frozenset({"MISSING_ALT", "EMPTY_ALT", "LARGE_IMAGE", "INVALID_IMAGE_URL", "MIXED_CONTENT_IMAGE"})


def is_image_audit_code(code: str) -> bool:
    return bool(code) and (code.startswith("IMAGE_") or code in IMAGE_AUDIT_CODES)


def needs_every_page_content(rule: str, subject: str) -> bool:
    return rule in ALL_PAGE_CONTENT_RULES or (subject or "") in ALL_PAGE_CONTENT_SUBJECTS


def rules_of(*checkers: str) -> Tuple[str, ...]:
    return tuple(r for c in checkers for r in CHECKERS[c].rules)


def render_markdown() -> str:
    """docs/implementation/RULE_CHECKER_MAP.md, exactly (a test compares the file with this, so it can't drift)."""
    from qc6.domain.rules import RULES
    out = ["# Rule -> checker map (verification scope)", "",
           "Generated from `qc6/domain/rule_checkers.py` by `python -m qc6.domain.rule_checkers > "
           "docs/implementation/RULE_CHECKER_MAP.md`. `tests/test_fix_verification.py` checks that every rule in "
           "`qc6/domain/rules.py` appears here exactly once and that this file equals the generated text.", "",
           "A fix that a check did not see is verified only when the checker that produces its rule ran and gave a "
           "conclusive answer for every page the fix was last found on (or, for site-wide rules, for the whole site). "
           "Otherwise it is **unchanged** (no event: the checker didn't run there, or the page wasn't covered) or "
           "**held** (one `unverified` event per fix and check: the checker ran but its answer was incomplete). A "
           "checker that failed, was skipped, timed out or returned incomplete data never verifies a fix; no rule "
           "falls back to the generic page-inspected decision when its checker did not run.", "",
           "## Checkers", "",
           "| Checker | Scope | Evidence source | Inspected | Conclusive when | Failed / skipped / incomplete | Rules |",
           "|---|---|---|---|---|---|---|"]
    for name, c in CHECKERS.items():
        out.append(f"| `{name}` | {c.level} | {c.evidence} | {c.scope} | {c.conclusive} | {c.hold} | "
                   + ", ".join(f"`{r}`" for r in c.rules) + " |")
    out += ["", f"## Rules ({len(RULE_CHECKER)})", "", "| Rule | Checker | Inspection scope | Fix scope | Dimension |", "|---|---|---|---|---|"]
    for r in sorted(RULE_CHECKER):
        out.append(f"| `{r}` | `{RULE_CHECKER[r]}` | {CHECKERS[RULE_CHECKER[r]].level} | {RULES[r].scope} | "
                   f"{RULES[r].dimension} |")
    unmapped = sorted(set(RULES) - set(RULE_CHECKER))
    out += ["", "Unmapped rules: " + (", ".join(f"`{r}`" for r in unmapped) if unmapped else "none") + ".",
            "Rules with no live V6 producer: " + ", ".join(f"`{r}`" for r in CHECKERS["v5_sitemap_files"].rules)
            + " (fixes can exist only from imported V5 history; always unchanged). Their generic form from V5 imports "
            "made before Phase 2, `PAGE_CHECK` with subject " + ", ".join(f"`{c}`" for c in sorted(LEGACY_SITEMAP_FILE_SUBJECTS))
            + ", is always unchanged too.",
            "Generic `PAGE_CHECK` fixes from before Phase 2 (subject = a V5 code) are judged with the judged set of the rule "
            "their code maps to, so a restricted rule restricts its generic form too.", ""]
    return "\n".join(out)


if __name__ == "__main__":
    print(render_markdown(), end="")
