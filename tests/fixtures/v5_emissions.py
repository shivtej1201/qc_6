"""Every issue row the V5 engine can write to on_page_issues, one representative row per (code, emission path).

Built from the emission sites in engine/qcv5 (audit/on_page_issue_rules.py, audit/seo_audit.py and the cross-page /
sitemap checks in reports/on_page_csv_packager.py): code, V5 category, V5 severity, element_type and the columns the
packager fills on that path. Used by the Phase 2 coverage audit and the parameterised mapping tests, so a new V5 code
that nobody mapped fails a test instead of silently becoming a generic page check.
"""
from __future__ import annotations

from typing import Any, Dict, List

# link / canonical / hreflang / iframe / resource status (on_page_issue_rules._status_issue via link_issues)
LINK_STATUS = {
    "NOT_VALIDATED": "HIGH", "REDIRECT_TO_BROKEN": "HIGH", "REDIRECT_UNRESOLVED": "MEDIUM", "REDIRECT_CHAIN": "MEDIUM",
    "REDIRECTED": "LOW", "NOT_FOUND": "HIGH", "GONE": "HIGH", "ACCESS_DENIED": "MEDIUM", "CLIENT_ERROR": "HIGH",
    "SERVER_ERROR": "HIGH", "TIMEOUT": "MEDIUM", "DNS_FAILURE": "HIGH", "CONNECTION_FAILED": "HIGH",
    "NETWORK_ERROR": "MEDIUM", "SSL_ERROR": "HIGH", "ROBOTS_BLOCKED": "INFO", "RATE_LIMITED": "MEDIUM",
    "WAF_BLOCKED": "MEDIUM", "UNSAFE_DESTINATION": "MEDIUM", "REDIRECT_LOOP": "HIGH", "BROKEN_REDIRECT": "HIGH",
    "VALIDATION_ERROR": "MEDIUM",
}
# element_type -> V5 category (on_page_issue_rules.ELEMENT_CATEGORY; anything else is LINK)
LINK_ELEMENTS = {"ANCHOR": "LINK", "CANONICAL": "CANONICAL", "HREFLANG": "HREFLANG", "IFRAME": "IFRAME",
                 "SCRIPT": "RESOURCE", "STYLESHEET": "RESOURCE", "SOCIAL_URL": "METADATA_URL", "FORM": "FORM"}

IMAGE = {"IMAGE_CONTENT_TYPE_MISMATCH": "HIGH", "IMAGE_NOT_AN_IMAGE": "HIGH", "IMAGE_EMPTY": "HIGH",
         "IMAGE_REDIRECTED": "LOW", "MIXED_CONTENT_IMAGE": "MEDIUM", "LARGE_IMAGE": "LOW", "INVALID_IMAGE_URL": "MEDIUM",
         **{"IMAGE_" + c: s for c, s in LINK_STATUS.items() if c not in ("REDIRECTED", "REDIRECT_CHAIN")}}

SOURCE = {"SOURCE_ROBOTS_BLOCKED": "MEDIUM", "SOURCE_UNSAFE": "MEDIUM", "SOURCE_WAF_BLOCKED": "MEDIUM",
          "SOURCE_TIMEOUT": "HIGH", "SOURCE_BROKEN_REDIRECT": "HIGH", "SOURCE_FETCH_FAILED": "HIGH",
          "SOURCE_NOT_FOUND": "HIGH", "SOURCE_ACCESS_DENIED": "HIGH", "SOURCE_SERVER_ERROR": "HIGH",
          "SOURCE_CLIENT_ERROR": "HIGH", "SITEMAP_URL_REDIRECTS": "MEDIUM", "NON_HTML_SOURCE": "INFO",
          "PAGE_TRUNCATED": "HIGH", "NO_LINKS_EXTRACTED": "MEDIUM", "SOFT_404": "HIGH", "MISSING_TITLE": "LOW",
          "MISSING_CANONICAL": "LOW", "MULTIPLE_CANONICALS": "MEDIUM", "SITEMAP_URL_NOT_CANONICAL": "MEDIUM",
          "SLOW_RESPONSE": "LOW", "CLASSIFICATION_NEEDS_REVIEW": "INFO"}
URL_STRUCTURE = {"URL_HAS_UPPERCASE": "LOW", "URL_HAS_UNDERSCORES": "INFO", "URL_DOUBLE_SLASH": "LOW",
                 "SITEMAP_URL_HAS_PARAMETERS": "LOW", "URL_TOO_LONG": "LOW"}
# seo_audit.page_issues: code -> (category, severity)
SEO_PAGE = {
    "MULTIPLE_TITLE_TAGS": ("ON_PAGE_SEO", "MEDIUM"), "TITLE_TOO_SHORT": ("ON_PAGE_SEO", "LOW"),
    "TITLE_TOO_LONG": ("ON_PAGE_SEO", "LOW"), "META_DESCRIPTION_MISSING": ("ON_PAGE_SEO", "MEDIUM"),
    "META_DESCRIPTION_TOO_SHORT": ("ON_PAGE_SEO", "LOW"), "META_DESCRIPTION_TOO_LONG": ("ON_PAGE_SEO", "LOW"),
    "MULTIPLE_META_DESCRIPTIONS": ("ON_PAGE_SEO", "LOW"), "H1_MISSING": ("ON_PAGE_SEO", "MEDIUM"),
    "MULTIPLE_H1": ("ON_PAGE_SEO", "LOW"), "H1_EMPTY": ("ON_PAGE_SEO", "LOW"),
    "HEADING_LEVEL_SKIPPED": ("ON_PAGE_SEO", "INFO"), "OPEN_GRAPH_INCOMPLETE": ("ON_PAGE_SEO", "LOW"),
    "NOINDEX_IN_SITEMAP": ("TECH_SEO", "HIGH"), "PAGE_NOFOLLOW": ("TECH_SEO", "MEDIUM"),
    "CANONICAL_OUTSIDE_HEAD": ("TECH_SEO", "MEDIUM"), "META_REFRESH": ("TECH_SEO", "MEDIUM"),
    "HTML_LANG_MISSING": ("TECH_SEO", "LOW"), "VIEWPORT_MISSING": ("TECH_SEO", "MEDIUM"),
    "MIXED_CONTENT": ("TECH_SEO", "HIGH"), "STRUCTURED_DATA_INVALID": ("TECH_SEO", "MEDIUM"),
    "STRUCTURED_DATA_MISSING": ("TECH_SEO", "INFO"), "INTERNAL_NOFOLLOW_LINKS": ("TECH_SEO", "LOW"),
    "CHARSET_MISSING": ("TECH_SEO", "LOW"), "STRUCTURED_DATA_NO_CONTEXT": ("TECH_SEO", "MEDIUM"),
    "STRUCTURED_DATA_NO_TYPE": ("TECH_SEO", "MEDIUM"), "HTML_EMPTY": ("CONTENT", "HIGH"),
    "HTML_STRUCTURE_INCOMPLETE": ("TECH_SEO", "LOW"), "INDEX_SIGNALS_CONFLICT": ("TECH_SEO", "MEDIUM"),
    "CANONICAL_CROSS_DOMAIN": ("TECH_SEO", "MEDIUM"), "JS_RENDERING_SUSPECTED": ("TECH_SEO", "MEDIUM"),
    "THIN_CONTENT": ("CONTENT", "LOW"), "HREFLANG_INVALID_CODE": ("INTERNATIONAL", "MEDIUM"),
    "HREFLANG_MISSING_SELF_REFERENCE": ("INTERNATIONAL", "LOW"), "HREFLANG_MISSING_X_DEFAULT": ("INTERNATIONAL", "INFO"),
    "HREFLANG_CONFLICT": ("INTERNATIONAL", "MEDIUM"),
}
# packager cross-page checks (element SOURCE_PAGE)
CROSS = {"DUPLICATE_TITLE": ("ON_PAGE_SEO", "MEDIUM"), "DUPLICATE_META_DESCRIPTION": ("ON_PAGE_SEO", "LOW"),
         "DUPLICATE_H1": ("ON_PAGE_SEO", "LOW"), "DUPLICATE_CONTENT": ("CONTENT", "MEDIUM"),
         "HREFLANG_NOT_RECIPROCAL": ("INTERNATIONAL", "MEDIUM"), "TRAILING_SLASH_DUPLICATE": ("URL_STRUCTURE", "MEDIUM"),
         "ORPHAN_PAGE": ("TECH_SEO", "LOW")}
# packager sitemap checks: NOT_IN_SITEMAP has element ANCHOR; lastmod rows are per URL; the others per sitemap file
SITEMAP = {"NOT_IN_SITEMAP": "INFO", "SITEMAP_LASTMOD_INVALID": "LOW", "SITEMAP_LASTMOD_FUTURE": "LOW",
           "SITEMAP_FETCH_FAILED": "HIGH", "SITEMAP_TOO_LARGE": "HIGH", "SITEMAP_DUPLICATE_URLS": "LOW",
           "SITEMAP_LASTMOD_MISSING": "INFO"}

PAGE = "https://www.example.com/products/widget"
TARGET = "https://www.example.com/old-page"
DETAIL = {  # the detail text each path writes (shortened), so evidence tests see realistic values
    "TITLE_TOO_LONG": "72 characters (> 60); may be truncated in results",
    "META_DESCRIPTION_TOO_LONG": "171 characters (> 160)", "MULTIPLE_TITLE_TAGS": "2 <title> elements",
    "MULTIPLE_CANONICALS": "2 different canonical URLs", "CANONICAL_CROSS_DOMAIN": "Canonical points to another domain: https://other.example/x",
    "THIN_CONTENT": "41 words of visible text (< 200)", "SOFT_404": "200 OK but title is 'Page not found'",
    "HEADING_LEVEL_SKIPPED": "Heading order skips levels: h2>h4", "OPEN_GRAPH_INCOMPLETE": "Missing og:image",
    "HREFLANG_INVALID_CODE": "Invalid hreflang value(s): en-UK", "HREFLANG_CONFLICT": "Same hreflang points to different URLs: en",
    "HREFLANG_NOT_RECIPROCAL": "hreflang=fr -> https://www.example.com/fr/ has no return link",
    "TRAILING_SLASH_DUPLICATE": "Listed with and without trailing slash: https://www.example.com/products/widget/",
    "DUPLICATE_CONTENT": "identical visible text shared by 3 pages, e.g. https://www.example.com/products/other",
    "SITEMAP_LASTMOD_INVALID": "<lastmod>13/12/2026</lastmod>", "SITEMAP_LASTMOD_FUTURE": "<lastmod>2031-01-01</lastmod>",
    "SITEMAP_DUPLICATE_URLS": "4 duplicate URL entr(y/ies)", "SITEMAP_URL_REDIRECTS": "301 -> https://www.example.com/products/widget/",
    "SLOW_RESPONSE": "4120 ms", "STRUCTURED_DATA_INVALID": "1 of 2 JSON-LD block(s) do not parse: Expecting ',' delimiter",
}


def _row(code: str, category: str, severity: str, element: str, **kw: Any) -> Dict[str, Any]:
    r = {"rule_code": code, "category": category, "severity": severity, "dimension": "", "page_url": PAGE,
         "element_type": element, "found_url": "", "subject_url": "", "anchor_or_alt_text": "", "location": "",
         "http_status": 200, "initial_status": None, "final_url": "", "hop_count": None,
         "detail": DETAIL.get(code, f"{code} detail"), "validation_source": ""}
    r.update(kw)
    return r


def rows() -> List[Dict[str, Any]]:
    """One row per (code, emission path); 'path' names the path for test ids."""
    out: List[Dict[str, Any]] = []
    status_of = {"NOT_FOUND": 404, "GONE": 410, "ACCESS_DENIED": 403, "CLIENT_ERROR": 400, "SERVER_ERROR": 503,
                 "REDIRECT_TO_BROKEN": 404, "REDIRECTED": 200, "REDIRECT_CHAIN": 200, "RATE_LIMITED": 429, "WAF_BLOCKED": 403}
    for el, cat in LINK_ELEMENTS.items():
        for code, sev in LINK_STATUS.items():
            hops = 3 if code == "REDIRECT_CHAIN" else (1 if code in ("REDIRECTED", "REDIRECT_TO_BROKEN") else None)
            out.append({**_row(code, cat, sev, el, found_url=TARGET, subject_url=TARGET, anchor_or_alt_text="Old page",
                               http_status=status_of.get(code), hop_count=hops,
                               final_url="https://www.example.com/new-page" if hops else ""), "path": f"link:{el}"})
        out.append({**_row("INSECURE_HTTP_LINK", cat, "MEDIUM" if cat in ("CANONICAL", "HREFLANG") else "LOW", el,
                           found_url="http://www.example.com/x", subject_url="http://www.example.com/x"), "path": f"link:{el}"})
        out.append({**_row("INVALID_URL", cat, "MEDIUM", el, found_url="http://exa mple:99999/", subject_url="http://exa mple:99999/",
                           http_status=None), "path": f"link:{el}"})
    img = "https://www.example.com/img/hero.jpg"
    for code, sev in IMAGE.items():
        out.append({**_row(code, "IMAGE", sev, "img.src", found_url=img, subject_url=img, anchor_or_alt_text="Hero",
                           http_status={"IMAGE_NOT_FOUND": 404, "IMAGE_SERVER_ERROR": 500}.get(code, 200)), "path": "image"})
    out.append({**_row("MISSING_ALT", "IMAGE_SEO", "MEDIUM", "img.src", found_url=img, subject_url=img), "path": "image"})
    for code, sev in SOURCE.items():
        out.append({**_row(code, "SOURCE_PAGE", sev, "SOURCE_PAGE", found_url=PAGE, subject_url=PAGE,
                           http_status={"SOURCE_NOT_FOUND": 404, "SOURCE_SERVER_ERROR": 500, "SOURCE_ACCESS_DENIED": 403,
                                        "SOURCE_CLIENT_ERROR": 400}.get(code, 200)), "path": "source"})
    for code, sev in URL_STRUCTURE.items():
        out.append({**_row(code, "URL_STRUCTURE", sev, "SOURCE_PAGE", found_url=PAGE, subject_url=PAGE), "path": "url"})
    for code, (cat, sev) in SEO_PAGE.items():
        out.append({**_row(code, cat, sev, "SOURCE_PAGE", found_url=PAGE, subject_url=PAGE, anchor_or_alt_text="Widget"),
                    "path": "seo"})
    for code, (cat, sev) in CROSS.items():
        text = "" if code == "DUPLICATE_CONTENT" else "Widgets | Example"
        out.append({**_row(code, cat, sev, "SOURCE_PAGE", found_url=PAGE, subject_url=PAGE, anchor_or_alt_text=text),
                    "path": "cross"})
    sm = "https://www.example.com/sitemap.xml"
    for code, sev in SITEMAP.items():
        if code == "NOT_IN_SITEMAP":
            out.append({**_row(code, "SITEMAP", sev, "ANCHOR", found_url=TARGET, subject_url=TARGET, final_url=TARGET),
                        "path": "sitemap"})
        elif code.startswith("SITEMAP_LASTMOD_") and code != "SITEMAP_LASTMOD_MISSING":
            out.append({**_row(code, "SITEMAP", sev, "SITEMAP", page_url=sm, found_url=PAGE, subject_url=PAGE, http_status=None),
                        "path": "sitemap"})
        else:
            out.append({**_row(code, "SITEMAP", sev, "SITEMAP", page_url=sm, found_url=sm, subject_url=sm), "path": "sitemap"})
    return out


def codes() -> List[str]:
    return sorted({r["rule_code"] for r in rows()})
