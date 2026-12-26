"""The V5 -> V6 mapping as approved in PHASE_2_RULE_COVERAGE_AUDIT.md (section 4), written independently of
qc6/domain/v5_map.py so the tests compare the implementation with the approved proposal, not with itself.
Not used by product code."""
from __future__ import annotations

SEV = {"HIGH": "high", "MEDIUM": "medium", "LOW": "low", "INFO": "low"}
NOT_VERIFIED = {"RATE_LIMITED", "WAF_BLOCKED", "NETWORK_ERROR", "VALIDATION_ERROR", "NOT_VALIDATED"}
IMG_BROKEN = {"NOT_FOUND", "GONE", "CLIENT_ERROR", "SERVER_ERROR", "REDIRECT_TO_BROKEN", "BROKEN_REDIRECT",
              "REDIRECT_LOOP", "CONTENT_TYPE_MISMATCH", "NOT_AN_IMAGE", "EMPTY"}
# image audit accuracy: an image request with no answer (even after the second check) is not proof the image is gone
IMG_NOT_VERIFIED = {"DNS_FAILURE", "CONNECTION_FAILED", "SSL_ERROR", "TIMEOUT"}

# new rule -> (scope, severity, dimension)
NEW = {
    "LINK_ACCESS_DENIED": ("subject", "medium", "links"), "LINK_NOT_VERIFIED": ("subject", "medium", "links"), "LINK_BLOCKED_BY_ROBOTS": ("subject", "low", "links"),
    "LINK_TO_PRIVATE_ADDRESS": ("subject", "medium", "security"), "LINK_REDIRECT_UNRESOLVED": ("subject", "medium", "links"),
    "LINK_MALFORMED": ("subject", "medium", "links"), "LINK_INSECURE_HTTP": ("subject", "low", "security"),
    "SIGNAL_URL_INSECURE_HTTP": ("subject", "medium", "technical"),
    "PAGE_CLIENT_ERROR": ("page", "high", "technical"), "PAGE_UNREACHABLE": ("page", "high", "technical"),
    "SITEMAP_URL_BLOCKED_BY_ROBOTS": ("page", "medium", "technical"), "SITEMAP_URL_PRIVATE": ("page", "medium", "security"),
    "SITEMAP_URL_REDIRECTS": ("page", "medium", "technical"), "SITEMAP_URL_NOT_HTML": ("page", "low", "technical"),
    "PAGE_TOO_LARGE_TO_AUDIT": ("page", "high", "technical"), "PAGE_NO_LINKS": ("template", "medium", "links"),
    "SOFT_404": ("page", "high", "technical"), "CANONICAL_MISSING": ("template", "low", "technical"),
    "CANONICAL_MULTIPLE": ("template", "medium", "technical"), "URL_DOUBLE_SLASH": ("template", "low", "technical"),
    "SITEMAP_URL_PARAMETERS": ("page", "low", "technical"), "TITLE_MULTIPLE": ("template", "medium", "technical"),
    "TITLE_TOO_LONG": ("template", "low", "content"), "DESCRIPTION_TOO_LONG": ("template", "low", "content"),
    "DESCRIPTION_MULTIPLE": ("template", "low", "technical"), "H1_EMPTY": ("template", "low", "content"),
    "HEADING_LEVEL_SKIPPED": ("template", "low", "content"), "OPEN_GRAPH_INCOMPLETE": ("template", "low", "content"),
    "PAGE_NOFOLLOW": ("template", "medium", "links"), "CANONICAL_OUTSIDE_HEAD": ("template", "medium", "technical"),
    "META_REFRESH": ("template", "medium", "technical"), "HTML_LANG_MISSING": ("template", "low", "experience"),
    "VIEWPORT_MISSING": ("template", "medium", "experience"), "SCHEMA_JSON_INVALID": ("template", "medium", "content"),
    "SCHEMA_MISSING": ("template", "low", "content"), "INTERNAL_NOFOLLOW": ("template", "low", "links"),
    "CHARSET_MISSING": ("template", "low", "technical"), "PAGE_EMPTY": ("template", "high", "content"),
    "HTML_STRUCTURE_INCOMPLETE": ("template", "low", "technical"), "INDEX_SIGNALS_CONFLICT": ("page", "medium", "technical"),
    "CANONICAL_CROSS_DOMAIN": ("template", "medium", "technical"), "JS_SHELL_SUSPECTED": ("template", "medium", "experience"),
    "THIN_CONTENT": ("template", "low", "content"), "HREFLANG_INVALID_CODE": ("template", "medium", "technical"),
    "HREFLANG_NO_SELF": ("template", "low", "technical"), "HREFLANG_NO_X_DEFAULT": ("template", "low", "technical"),
    "HREFLANG_CONFLICT": ("template", "medium", "technical"), "CONTENT_DUPLICATE": ("template", "medium", "content"),
    "HREFLANG_NO_RETURN_LINK": ("template", "medium", "technical"), "SITEMAP_SLASH_DUPLICATE": ("template", "medium", "technical"),
    "ORPHAN_PAGE": ("template", "low", "links"), "NOT_IN_SITEMAP": ("template", "low", "technical"),
    "SITEMAP_LASTMOD_INVALID": ("subject", "low", "technical"), "SITEMAP_LASTMOD_FUTURE": ("subject", "low", "technical"),
    "SITEMAP_UNAVAILABLE": ("subject", "high", "technical"), "SITEMAP_TOO_LARGE": ("subject", "high", "technical"),
    "SITEMAP_DUPLICATE_URLS": ("subject", "low", "technical"), "SITEMAP_LASTMOD_MISSING": ("subject", "low", "technical"),
}
SIMPLE = {  # V5 code -> V6 rule, whatever the path
    "SOURCE_ACCESS_DENIED": "PAGE_CLIENT_ERROR", "SOURCE_CLIENT_ERROR": "PAGE_CLIENT_ERROR",
    "SOURCE_TIMEOUT": "PAGE_UNREACHABLE", "SOURCE_FETCH_FAILED": "PAGE_UNREACHABLE", "SOURCE_BROKEN_REDIRECT": "PAGE_UNREACHABLE",
    "SOURCE_ROBOTS_BLOCKED": "SITEMAP_URL_BLOCKED_BY_ROBOTS", "SOURCE_UNSAFE": "SITEMAP_URL_PRIVATE",
    "SITEMAP_URL_REDIRECTS": "SITEMAP_URL_REDIRECTS", "NON_HTML_SOURCE": "SITEMAP_URL_NOT_HTML",
    "PAGE_TRUNCATED": "PAGE_TOO_LARGE_TO_AUDIT", "NO_LINKS_EXTRACTED": "PAGE_NO_LINKS", "SOFT_404": "SOFT_404",
    "MISSING_CANONICAL": "CANONICAL_MISSING", "MULTIPLE_CANONICALS": "CANONICAL_MULTIPLE",
    "URL_DOUBLE_SLASH": "URL_DOUBLE_SLASH", "SITEMAP_URL_HAS_PARAMETERS": "SITEMAP_URL_PARAMETERS",
    "MULTIPLE_TITLE_TAGS": "TITLE_MULTIPLE", "TITLE_TOO_LONG": "TITLE_TOO_LONG", "META_DESCRIPTION_TOO_LONG": "DESCRIPTION_TOO_LONG",
    "MULTIPLE_META_DESCRIPTIONS": "DESCRIPTION_MULTIPLE", "H1_EMPTY": "H1_EMPTY", "HEADING_LEVEL_SKIPPED": "HEADING_LEVEL_SKIPPED",
    "OPEN_GRAPH_INCOMPLETE": "OPEN_GRAPH_INCOMPLETE", "PAGE_NOFOLLOW": "PAGE_NOFOLLOW",
    "CANONICAL_OUTSIDE_HEAD": "CANONICAL_OUTSIDE_HEAD", "META_REFRESH": "META_REFRESH", "HTML_LANG_MISSING": "HTML_LANG_MISSING",
    "VIEWPORT_MISSING": "VIEWPORT_MISSING", "STRUCTURED_DATA_INVALID": "SCHEMA_JSON_INVALID",
    "STRUCTURED_DATA_MISSING": "SCHEMA_MISSING", "STRUCTURED_DATA_NO_CONTEXT": "SCHEMA_FIELD_MISSING",
    "STRUCTURED_DATA_NO_TYPE": "SCHEMA_FIELD_MISSING", "INTERNAL_NOFOLLOW_LINKS": "INTERNAL_NOFOLLOW",
    "CHARSET_MISSING": "CHARSET_MISSING", "HTML_EMPTY": "PAGE_EMPTY", "HTML_STRUCTURE_INCOMPLETE": "HTML_STRUCTURE_INCOMPLETE",
    "INDEX_SIGNALS_CONFLICT": "INDEX_SIGNALS_CONFLICT", "CANONICAL_CROSS_DOMAIN": "CANONICAL_CROSS_DOMAIN",
    "JS_RENDERING_SUSPECTED": "JS_SHELL_SUSPECTED", "THIN_CONTENT": "THIN_CONTENT",
    "HREFLANG_INVALID_CODE": "HREFLANG_INVALID_CODE", "HREFLANG_MISSING_SELF_REFERENCE": "HREFLANG_NO_SELF",
    "HREFLANG_MISSING_X_DEFAULT": "HREFLANG_NO_X_DEFAULT", "HREFLANG_CONFLICT": "HREFLANG_CONFLICT",
    "DUPLICATE_CONTENT": "CONTENT_DUPLICATE", "HREFLANG_NOT_RECIPROCAL": "HREFLANG_NO_RETURN_LINK",
    "TRAILING_SLASH_DUPLICATE": "SITEMAP_SLASH_DUPLICATE", "ORPHAN_PAGE": "ORPHAN_PAGE", "NOT_IN_SITEMAP": "NOT_IN_SITEMAP",
    "SITEMAP_LASTMOD_INVALID": "SITEMAP_LASTMOD_INVALID", "SITEMAP_LASTMOD_FUTURE": "SITEMAP_LASTMOD_FUTURE",
    "SITEMAP_FETCH_FAILED": "SITEMAP_UNAVAILABLE", "SITEMAP_TOO_LARGE": "SITEMAP_TOO_LARGE",
    "SITEMAP_DUPLICATE_URLS": "SITEMAP_DUPLICATE_URLS", "SITEMAP_LASTMOD_MISSING": "SITEMAP_LASTMOD_MISSING",
    "LARGE_IMAGE": "HEAVY_ASSET", "INVALID_IMAGE_URL": "LINK_MALFORMED",
}


def proposed(r):
    code, cat = r["rule_code"], r["category"]
    if code == "CLASSIFICATION_NEEDS_REVIEW":
        return "SKIPPED"
    if code in SIMPLE:
        return SIMPLE[code]
    base = code[6:] if code.startswith("IMAGE_") and cat == "IMAGE" else code
    if code.startswith("IMAGE_") and cat == "IMAGE":
        if base in IMG_BROKEN:
            return "BROKEN_IMAGE"
        if base in IMG_NOT_VERIFIED:
            return "LINK_NOT_VERIFIED"
        if base == "REDIRECTED":
            return "REDIRECTED_LINK"
    if base in NOT_VERIFIED:
        return "LINK_NOT_VERIFIED"
    return {"ROBOTS_BLOCKED": "LINK_BLOCKED_BY_ROBOTS", "ACCESS_DENIED": "LINK_ACCESS_DENIED", "UNSAFE_DESTINATION": "LINK_TO_PRIVATE_ADDRESS",
            "REDIRECT_UNRESOLVED": "LINK_REDIRECT_UNRESOLVED", "INVALID_URL": "LINK_MALFORMED",
            "INSECURE_HTTP_LINK": "SIGNAL_URL_INSECURE_HTTP" if cat in ("CANONICAL", "HREFLANG") else "LINK_INSECURE_HTTP",
            }.get(base, None)


