"""Which part of a page an issue belongs to: the "component" of Template -> Component -> Issue.

Link and image issues take the area of the page the URL was found in (Breadcrumb, Navigation, Header, Footer, Product
listing...; recorded by the parser), except for URLs whose kind says more (a canonical, an hreflang, a JSON-LD URL).
Page-level issues take the component their rule is about (Title, Canonical, Structured data...).
"""
from __future__ import annotations

TYPE_COMPONENT = {
    "CANONICAL": "Canonical", "HREFLANG": "Hreflang", "JSONLD_URL": "Structured data (schema)",
    "SOCIAL_URL": "Open Graph / social meta", "LINK_META": "Head links (prev / next / alternate)",
    "IFRAME": "Embedded frame", "META_REFRESH": "Meta refresh", "FORM": "Form",
}

# rule code prefix -> component (first match wins; longer, more specific prefixes first)
RULE_PREFIX = [
    ("MISSING_TITLE", "Title"), ("MULTIPLE_TITLE", "Title"), ("DUPLICATE_TITLE", "Title"), ("TITLE_", "Title"),
    ("META_DESCRIPTION", "Meta description"), ("MULTIPLE_META_DESCRIPTION", "Meta description"),
    ("DUPLICATE_META_DESCRIPTION", "Meta description"),
    ("DESCRIPTION_", "Meta description"), ("ROBOTS_OUTSIDE_HEAD", "Indexing directives"), ("SNIPPET_BLOCKED", "Indexing directives"),
    ("H2_", "Headings"), ("IMAGE_ALT_", "Images"), ("UNSAFE_CROSS_ORIGIN", "Links"), ("LINK_", "Links"), ("ANCHOR_", "Links"),
    ("BROKEN_BOOKMARK", "Links"), ("HIGH_", "Links"), ("PROTOCOL_RELATIVE", "Page resources"), ("FORM_", "Form"),
    ("PLACEHOLDER_TEXT", "Content"), ("READABILITY_", "Content"), ("CUSTOM_SEARCH", "Custom search"), ("CUSTOM_JS", "Custom JavaScript"), ("SEMANTIC_", "Content"),
    ("SECURITY_", "Security headers"), ("PAGE_NOT_HTTPS", "Security headers"), ("HTTP_NOT_REDIRECTED", "Security headers"),
    ("REDIRECT_CHAIN", "Links"), ("REDIRECT_LOOP", "Links"), ("PAGE_CO2", "Page weight"),
    ("H1_", "Headings"), ("MULTIPLE_H1", "Headings"), ("DUPLICATE_H1", "Headings"), ("HEADING_", "Headings"),
    ("MISSING_CANONICAL", "Canonical"), ("MULTIPLE_CANONICALS", "Canonical"), ("CANONICAL", "Canonical"),
    ("HREFLANG", "Hreflang"), ("OPEN_GRAPH", "Open Graph / social meta"),
    # SEO / GEO / AEO ruleset (qc6.answer_checks, qc6.robots_check)
    ("QUESTION_HEADING", "Answers"), ("FAQ_SCHEMA", "Structured data (schema)"), ("ARTICLE_", "Article"),
    ("SCHEMA_DATE", "Structured data (schema)"), ("SCHEMA_SAMEAS", "Structured data (schema)"),
    ("ENTITY_NAME", "Structured data (schema)"), ("MAIN_LANDMARK", "Page markup"), ("FORM_FIELD", "Form"),
    ("BUTTON_NO_NAME", "Page markup"), ("SEARCH_ENGINE_BLOCKED", "robots.txt"), ("AI_CRAWLER", "robots.txt"),
    ("LOCAL_BUSINESS_", "Structured data (schema)"), ("VIDEO_", "Structured data (schema)"),
    ("SECRET_IN_PAGE", "Page source"), ("PRIVACY_LINK", "Trust and contact"),
    ("MERCHANT_POLICY", "Product schema"), ("OPENING_HOURS", "Structured data (schema)"),
    ("AUDIO_", "Structured data (schema)"),
    ("COOKIE_FLAGS", "Security headers"), ("STATIC_FILES", "Page resources"),
    ("CONTACT_DETAILS", "Trust and contact"), ("BRAND_DETAILS", "Structured data (schema)"),
    ("ENTITY_ID", "Structured data (schema)"),
    ("ABOUT_LINK", "Trust and contact"), ("CONTACT_ROUTE", "Trust and contact"), ("TERMS_LINK", "Trust and contact"),
    ("FAVICON", "Title and meta tags"), ("NAV_LANDMARK", "Page markup"), ("TABLE_HEADERS", "Page markup"),
    ("SCRIPT_INTEGRITY", "Page resources"), ("TERM_REPEATED", "Content"), ("IMAGE_FILENAME", "Images"),
    ("STRUCTURED_DATA", "Structured data (schema)"), ("SCHEMA_", "Structured data (schema)"),
    ("PRODUCT_", "Product schema"), ("OFFER_", "Product schema"), ("EMI_", "EMI"),
    ("ENV_URL_", "Links"), ("BROKEN_LINK", "Links"), ("REDIRECTED_LINK", "Links"), ("BROKEN_IMAGE", "Images"),
    ("NOT_IN_SITEMAP", "Sitemap"), ("NOINDEX_IN_SITEMAP", "Sitemap"), ("SITEMAP_", "Sitemap"),
    ("VIEWPORT", "Page markup"), ("CHARSET", "Page markup"), ("HTML_", "Page markup"),
    ("URL_", "URL format"), ("TRAILING_SLASH", "URL format"), ("PARAMETER_URL", "URL format"),
    ("LCP_IMAGE", "Images"), ("GOOGLE_", "Indexing (Google)"), ("SEARCH_PAGE", "Indexing (Google)"),
    ("SOURCE_", "Page response"), ("SOFT_404", "Page response"), ("SLOW_RESPONSE", "Page response"),
    ("NON_HTML_SOURCE", "Page response"), ("PAGE_TRUNCATED", "Page response"), ("NO_LINKS_EXTRACTED", "Page response"),
    ("THIN_CONTENT", "Content"), ("DUPLICATE_CONTENT", "Content"),
    # Phase 2 rule names that aren't V5 codes (a V5 row's component still comes from its own code)
    ("CONTENT_DUPLICATE", "Content"), ("JS_SHELL_SUSPECTED", "Page response"), ("PAGE_CLIENT_ERROR", "Page response"),
    ("PAGE_UNREACHABLE", "Page response"), ("PAGE_TOO_LARGE_TO_AUDIT", "Page response"), ("PAGE_NO_LINKS", "Page response"),
    ("PAGE_EMPTY", "Page markup"), ("SIGNAL_URL_INSECURE_HTTP", "Links"),
    ("INDEX_SIGNALS", "Indexing directives"), ("PAGE_NOFOLLOW", "Indexing directives"),
    ("INTERNAL_NOFOLLOW", "Indexing directives"), ("MIXED_CONTENT", "Page resources (mixed content)"),
    ("ORPHAN_PAGE", "Internal linking"), ("JS_RENDERING", "Rendering"), ("CLASSIFICATION", "Page classification"),
    ("PAGINATION_", "Pagination"), ("PAGE_WEIGHT", "Page weight"), ("PAGE_JS_HEAVY", "Page weight"),
    ("HEAVY_ASSET", "Page weight"), ("ASSET_NOT_COMPRESSED", "Page weight"), ("ROBOTS_TXT_", "robots.txt"), ("LLMS_TXT_", "llms.txt"), ("IMAGE_DIMENSIONS", "Images"), ("IMAGE_NOT_RESPONSIVE", "Images"),
    ("HEAD_VALUE_UNFILLED", "Title and meta tags"), ("OG_IMAGE", "Open Graph / social meta"),   # Website Intelligence
    ("WI_", "Website components"),                                                    # Website Intelligence
    ("IMG_", "Images"),                                                               # visual image QC
]


def component(rule: str, element_type: str = "", location: str = "", subject: str = "") -> str:
    rule = (rule or "").upper()
    if rule.startswith("SCHEMA_") and subject:                       # "Offer.price" -> "Offer schema"
        return f"{subject.split('.', 1)[0]} schema"
    et = (element_type or "").upper()
    if et in TYPE_COMPONENT:
        return TYPE_COMPONENT[et]
    if et and et not in ("SOURCE_PAGE", "PAGE") and location:          # a link / image: where on the page it was
        return location if et not in ("IMAGE",) else f"Images · {location}"
    for prefix, name in RULE_PREFIX:
        if rule.startswith(prefix):
            return name
    if et == "IMAGE" or rule.startswith(("IMAGE", "MISSING_ALT", "LARGE_IMAGE", "EMPTY_IMAGE", "INVALID_IMAGE")):
        return "Images"
    return location or "Page"
