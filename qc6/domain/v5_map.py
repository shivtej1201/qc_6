"""Phase 2: which V6 rule each V5 issue code becomes, for the codes that used to fall back to the generic PAGE_CHECK /
LINK_CHECK (docs/implementation/PHASE_2_RULE_COVERAGE_AUDIT.md, section 5).

The table is data. `resolve(code, category)` turns it into a `Mapping` once per (code, V5 category) and caches it, so
mapping a row is a dict lookup. Each Mapping also says:
  * where the finding's subject and page come from (the target address, the sitemap file, nothing ...);
  * the generic form the same row had before Phase 2 (`legacy`: 'link' -> LINK_CHECK subject "code|target",
    'page' -> PAGE_CHECK per template), from which qc6.workers.coverage computes the legacy fix key;
  * whether one legacy fix becomes exactly one new fix (`kind` 'one_to_one': renamed in place, history kept) or
    several ('split': the legacy fix is kept as a superseded record, see qc6.remap). The kind is fixed per
    (code, category), never decided from what one run saw.
Codes handled by the specific branches of map_issue (broken links, redirects, the DIRECT table) never reach here.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, Optional

# V5 categories whose generic form was LINK_CHECK (one fix per code + target); every other category was PAGE_CHECK
LINK_CATEGORIES = frozenset({"LINK", "INTERNAL", "EXTERNAL", "IMAGE", "BROKEN_LINK", "REDIRECT"})
SIGNAL_CATEGORIES = frozenset({"CANONICAL", "HREFLANG"})

# link / resource / image status (the V5 code without its IMAGE_ prefix) -> rule
LINK_STATUS: Dict[str, str] = {
    "ACCESS_DENIED": "LINK_ACCESS_DENIED",
    "NOT_VALIDATED": "LINK_NOT_VERIFIED", "RATE_LIMITED": "LINK_NOT_VERIFIED", "WAF_BLOCKED": "LINK_NOT_VERIFIED",
    "NETWORK_ERROR": "LINK_NOT_VERIFIED", "VALIDATION_ERROR": "LINK_NOT_VERIFIED",
    "ROBOTS_BLOCKED": "LINK_BLOCKED_BY_ROBOTS",
    "UNSAFE_DESTINATION": "LINK_TO_PRIVATE_ADDRESS",
    "REDIRECT_UNRESOLVED": "LINK_REDIRECT_UNRESOLVED",
    "INVALID_URL": "LINK_MALFORMED",
    "INSECURE_HTTP_LINK": "LINK_INSECURE_HTTP",          # SIGNAL_URL_INSECURE_HTTP on canonical / hreflang
}
# image statuses that mean the image doesn't load (V5 writes them with an IMAGE_ prefix, category IMAGE)
IMAGE_BROKEN = frozenset({"NOT_FOUND", "GONE", "CLIENT_ERROR", "SERVER_ERROR", "REDIRECT_TO_BROKEN", "BROKEN_REDIRECT",
                          "REDIRECT_LOOP", "CONTENT_TYPE_MISMATCH", "NOT_AN_IMAGE", "EMPTY"})
# image requests that got no answer (timeout, DNS, connection, TLS - even after the calm second check): QC could not
# verify the image, which is not proof that it is missing, so never "restore the image" (LINK_NOT_VERIFIED, like links
# that were blocked or rate-limited). Links with these statuses are unchanged (BROKEN_LINK).
IMAGE_UNVERIFIED = frozenset({"TIMEOUT", "DNS_FAILURE", "CONNECTION_FAILED", "SSL_ERROR"})
# the image status model (evidence only): what each rule says about the image itself
IMAGE_STATUS = {"BROKEN_IMAGE": "BROKEN", "REDIRECTED_LINK": "REDIRECTED", "REDIRECT_CHAIN": "REDIRECTED",
                "REDIRECT_LOOP": "BROKEN", "LINK_NOT_VERIFIED": "BLOCKED_OR_UNVERIFIED",
                "LINK_ACCESS_DENIED": "BLOCKED_OR_UNVERIFIED", "LINK_BLOCKED_BY_ROBOTS": "BLOCKED_OR_UNVERIFIED",
                "LINK_TO_PRIVATE_ADDRESS": "BLOCKED_OR_UNVERIFIED", "LINK_REDIRECT_UNRESOLVED": "BLOCKED_OR_UNVERIFIED"}

# code -> rule, whatever the category
CODES: Dict[str, str] = {
    # pages QC was asked to check
    "SOURCE_ACCESS_DENIED": "PAGE_CLIENT_ERROR", "SOURCE_CLIENT_ERROR": "PAGE_CLIENT_ERROR",
    "SOURCE_TIMEOUT": "PAGE_UNREACHABLE", "SOURCE_FETCH_FAILED": "PAGE_UNREACHABLE",
    "SOURCE_BROKEN_REDIRECT": "PAGE_UNREACHABLE",
    "SOURCE_ROBOTS_BLOCKED": "SITEMAP_URL_BLOCKED_BY_ROBOTS", "SOURCE_UNSAFE": "SITEMAP_URL_PRIVATE",
    "SITEMAP_URL_REDIRECTS": "SITEMAP_URL_REDIRECTS", "NON_HTML_SOURCE": "SITEMAP_URL_NOT_HTML",
    "PAGE_TRUNCATED": "PAGE_TOO_LARGE_TO_AUDIT", "NO_LINKS_EXTRACTED": "PAGE_NO_LINKS", "SOFT_404": "SOFT_404",
    # head tags, indexing signals
    "MISSING_CANONICAL": "CANONICAL_MISSING", "MULTIPLE_CANONICALS": "CANONICAL_MULTIPLE",
    "CANONICAL_OUTSIDE_HEAD": "CANONICAL_OUTSIDE_HEAD", "CANONICAL_CROSS_DOMAIN": "CANONICAL_CROSS_DOMAIN",
    "INDEX_SIGNALS_CONFLICT": "INDEX_SIGNALS_CONFLICT", "PAGE_NOFOLLOW": "PAGE_NOFOLLOW",
    "INTERNAL_NOFOLLOW_LINKS": "INTERNAL_NOFOLLOW", "META_REFRESH": "META_REFRESH",
    "MULTIPLE_TITLE_TAGS": "TITLE_MULTIPLE", "TITLE_TOO_LONG": "TITLE_TOO_LONG",
    "META_DESCRIPTION_TOO_LONG": "DESCRIPTION_TOO_LONG", "MULTIPLE_META_DESCRIPTIONS": "DESCRIPTION_MULTIPLE",
    "H1_EMPTY": "H1_EMPTY", "HEADING_LEVEL_SKIPPED": "HEADING_LEVEL_SKIPPED",
    "OPEN_GRAPH_INCOMPLETE": "OPEN_GRAPH_INCOMPLETE", "HTML_LANG_MISSING": "HTML_LANG_MISSING",
    "VIEWPORT_MISSING": "VIEWPORT_MISSING", "CHARSET_MISSING": "CHARSET_MISSING",
    "HTML_STRUCTURE_INCOMPLETE": "HTML_STRUCTURE_INCOMPLETE", "HTML_EMPTY": "PAGE_EMPTY",
    "JS_RENDERING_SUSPECTED": "JS_SHELL_SUSPECTED", "THIN_CONTENT": "THIN_CONTENT",
    "DUPLICATE_CONTENT": "CONTENT_DUPLICATE", "URL_DOUBLE_SLASH": "URL_DOUBLE_SLASH",
    "SITEMAP_URL_HAS_PARAMETERS": "SITEMAP_URL_PARAMETERS",
    # structured data
    "STRUCTURED_DATA_INVALID": "SCHEMA_JSON_INVALID", "STRUCTURED_DATA_MISSING": "SCHEMA_MISSING",
    "STRUCTURED_DATA_NO_CONTEXT": "SCHEMA_FIELD_MISSING", "STRUCTURED_DATA_NO_TYPE": "SCHEMA_FIELD_MISSING",
    # international
    "HREFLANG_INVALID_CODE": "HREFLANG_INVALID_CODE", "HREFLANG_MISSING_SELF_REFERENCE": "HREFLANG_NO_SELF",
    "HREFLANG_MISSING_X_DEFAULT": "HREFLANG_NO_X_DEFAULT", "HREFLANG_CONFLICT": "HREFLANG_CONFLICT",
    "HREFLANG_NOT_RECIPROCAL": "HREFLANG_NO_RETURN_LINK",
    # structure and sitemaps
    "TRAILING_SLASH_DUPLICATE": "SITEMAP_SLASH_DUPLICATE", "ORPHAN_PAGE": "ORPHAN_PAGE",
    "NOT_IN_SITEMAP": "NOT_IN_SITEMAP",
    "SITEMAP_LASTMOD_INVALID": "SITEMAP_LASTMOD_INVALID", "SITEMAP_LASTMOD_FUTURE": "SITEMAP_LASTMOD_FUTURE",
    "SITEMAP_LASTMOD_MISSING": "SITEMAP_LASTMOD_MISSING", "SITEMAP_FETCH_FAILED": "SITEMAP_UNAVAILABLE",
    "SITEMAP_TOO_LARGE": "SITEMAP_TOO_LARGE", "SITEMAP_DUPLICATE_URLS": "SITEMAP_DUPLICATE_URLS",
    # images
    "LARGE_IMAGE": "HEAVY_ASSET", "INVALID_IMAGE_URL": "LINK_MALFORMED",
}
# fixed subjects (template rules that keep one fix per template and field)
FIXED_SUBJECT = {"STRUCTURED_DATA_NO_CONTEXT": "@context", "STRUCTURED_DATA_NO_TYPE": "@type"}
# rules reported once per sitemap file (subject = the sitemap address); the lastmod ones list the URLs as pages
PER_SITEMAP = frozenset({"SITEMAP_LASTMOD_INVALID", "SITEMAP_LASTMOD_FUTURE", "SITEMAP_LASTMOD_MISSING",
                         "SITEMAP_UNAVAILABLE", "SITEMAP_TOO_LARGE", "SITEMAP_DUPLICATE_URLS"})
URL_AS_PAGE = frozenset({"SITEMAP_LASTMOD_INVALID", "SITEMAP_LASTMOD_FUTURE", "NOT_IN_SITEMAP"})


@dataclass(frozen=True)
class Mapping:
    rule: str
    subject: str        # 'target' (the address the row is about) | 'sitemap' (the row's page = the sitemap) | '' | a fixed text
    page: str           # 'page' (the row's page_url) | 'target' (the listed / linked URL)
    template: bool      # pass the page's template (False: group by address pattern)
    legacy: str         # 'link' (LINK_CHECK "code|target") | 'page' (PAGE_CHECK per template)
    kind: str           # 'one_to_one' | 'split'


def _rule_for(code: str, category: str) -> Optional[str]:
    if code in CODES:
        return CODES[code]
    base = code[6:] if code.startswith("IMAGE_") and category == "IMAGE" else code
    if base != code and base in IMAGE_BROKEN:
        return "BROKEN_IMAGE"
    if base != code and base in IMAGE_UNVERIFIED:
        return "LINK_NOT_VERIFIED"
    rule = LINK_STATUS.get(base)
    if rule == "LINK_INSECURE_HTTP" and category in SIGNAL_CATEGORIES:
        return "SIGNAL_URL_INSECURE_HTTP"
    return rule


@lru_cache(maxsize=4096)
def resolve(code: str, category: str) -> Optional[Mapping]:
    """The mapping for a V5 code in a V5 category, or None when the code has no Phase 2 mapping (it then stays a
    generic check and is counted as unmapped)."""
    from qc6.domain.rules import RULES          # here, not at import: rules.py reads source_codes() from this module
    rule = _rule_for(code, category or "")
    if rule is None:
        return None
    scope = RULES[rule].scope
    legacy = "link" if (category or "") in LINK_CATEGORIES else "page"
    if rule in PER_SITEMAP:
        subject = "sitemap"
    elif code in FIXED_SUBJECT:
        subject = FIXED_SUBJECT[code]
    elif scope == "subject":
        subject = "target"
    else:
        subject = ""
    page = "target" if rule in URL_AS_PAGE else "page"
    template = scope == "template" and page == "page"
    if legacy == "link":                 # one fix per (code, target) before -> one per target now
        one = scope == "subject" and subject == "target"
    else:                                # one fix per (template, code) before -> one per template now
        one = scope == "template" and template and subject in ("", FIXED_SUBJECT.get(code, ""))
    return Mapping(rule, subject, page, template, legacy, "one_to_one" if one else "split")


def source_codes() -> Dict[str, tuple]:
    """rule -> the V5 codes this table maps to it (Rule.source_codes). Image statuses appear with their IMAGE_ prefix."""
    out: Dict[str, set] = {}
    for code, rule in CODES.items():
        out.setdefault(rule, set()).add(code)
    for base, rule in LINK_STATUS.items():          # V5 writes the image form of every status but these two
        out.setdefault(rule, set()).update({base} if base in ("INVALID_URL", "INSECURE_HTTP_LINK") else {base, f"IMAGE_{base}"})
    out.setdefault("SIGNAL_URL_INSECURE_HTTP", set()).add("INSECURE_HTTP_LINK")
    out.setdefault("BROKEN_IMAGE", set()).update(f"IMAGE_{b}" for b in IMAGE_BROKEN)
    out.setdefault("LINK_NOT_VERIFIED", set()).update(f"IMAGE_{b}" for b in IMAGE_UNVERIFIED)
    return {rule: tuple(sorted(codes)) for rule, codes in out.items()}


def mapped_rules() -> set:
    """Every rule the table can produce (for tests and the coverage report)."""
    return set(source_codes())
