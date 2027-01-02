"""Which fixes count in the health score (SEO-1c score guard). The formula and its weights (qc6.domain.score) are not
touched: this only decides which open fixes are handed to it.

Not scored:
  * the environment-URL audit (ENV_URL_*): additive, it never counted;
  * Website Intelligence component problems (WI_*): they have their own, separate WI score;
  * new rules, until the owner approves their severity. A new rule is added to SCORE_EXCLUDED_RULES when it is
    introduced and leaves it with a separate, explicit approval.
Excluded fixes are still shown everywhere (Problems, the page screen, reports), marked "Not scored".
"""
from __future__ import annotations

# ENV_URL_: the environment-URL audit; WI_: Website Intelligence component problems, which have their own WI score
# (qc6.wi.weights) and are kept out of the health score (owner decision D4, 2026-12-31)
SCORE_EXCLUDED_PREFIXES = ("ENV_URL_", "WI_")
SCORE_EXCLUDED_RULES = frozenset({
    # SEO-1c (cross-page SEO intelligence)
    "CANONICAL_TARGET_MISMATCH", "CANONICAL_LOOP", "CANONICAL_SHARED",
    # SEO-1c.2 (mobile pairs, hreflang language)
    "MOBILE_ALTERNATE_NOT_RECIPROCAL", "MOBILE_PAIR_MISMATCH", "HREFLANG_LANG_MISMATCH",
    # native sitemap findings: the one new rule. Severity approved as medium (owner, 2026-12-26), kept unscored by the
    # owner's decision; the three existing sitemap-file rules keep their score as before (owner decision, 2026-12-26)
    "SITEMAP_FORMAT_INVALID",
    # Website Intelligence, first rules (WI_0B section 4A): new, so not scored until their severity is approved
    "HEAD_VALUE_UNFILLED", "IMAGE_ALT_IS_FILENAME", "OG_IMAGE_SHARED",
    # visual image QC (decoded images, qc6.image_qc): new, so not scored until their severity is approved (D4)
    "IMG_DECODE_FAILED", "IMG_BLANK", "IMG_ORIENTATION_INVALID", "IMG_DIMENSION_TOO_SMALL",
    "IMG_DEFAULT_PLACEHOLDER", "IMG_REPEATED_PLACEHOLDER",
    "IMG_DISTORTED", "IMG_EXCESSIVE_CROP", "IMG_UPSCALE_BLUR", "IMG_ASPECT_RATIO_MISMATCH",
    "IMG_REPLACED_BY_PLACEHOLDER", "IMG_CONTEXT_MISMATCH", "IMG_WRONG_VARIANT",
    # SEO / GEO / AEO ruleset (docs/implementation/SEO_GEO_AEO_GAP_ANALYSIS.md): new, so not scored (D4)
    "SEARCH_ENGINE_BLOCKED", "AI_CRAWLER_BLOCKED", "QUESTION_HEADING_NO_ANSWER", "FAQ_SCHEMA_NOT_VISIBLE",
    "ARTICLE_AUTHOR_MISSING", "ARTICLE_DATE_MISSING", "SCHEMA_DATE_INVALID", "SCHEMA_SAMEAS_INVALID",
    "ENTITY_NAME_MISMATCH", "MAIN_LANDMARK_MISSING", "FORM_FIELD_NO_LABEL", "BUTTON_NO_NAME",
    "SCHEMA_TYPE_UNKNOWN", "SCHEMA_PROPERTY_UNKNOWN", "SCHEMA_IMAGE_URL_INVALID", "LOCAL_BUSINESS_ADDRESS_MISSING",
    "VIDEO_THUMBNAIL_MISSING", "VIDEO_SCHEMA_INCOMPLETE", "SECRET_IN_PAGE", "PRIVACY_LINK_MISSING",
    "OFFER_SHIPPING_MISSING", "OFFER_RETURN_POLICY_MISSING", "MERCHANT_POLICY_INCOMPLETE",
    "LOCAL_BUSINESS_PHONE_MISSING", "LOCAL_BUSINESS_HOURS_MISSING", "OPENING_HOURS_INVALID",
    "SCHEMA_DUPLICATE_CONFLICT", "VIDEO_NOT_MARKED_UP", "VIDEO_DESCRIPTION_MISSING", "VIDEO_DURATION_INVALID",
    "VIDEO_CONTENT_URL_MISSING", "AUDIO_METADATA_MISSING",
    "COOKIE_FLAGS_MISSING", "STATIC_FILES_NOT_CACHED",
    "SITEMAP_IMAGE_ENTRY_INVALID", "SITEMAP_VIDEO_ENTRY_INVALID", "SITEMAP_NEWS_ENTRY_INVALID", "SITEMAP_HREFLANG_INVALID",
    "IMAGE_SITEMAP_MISSING", "LLMS_TXT_LINK_BROKEN", "LLMS_TXT_INVALID",
    "IMAGES_EAGER_BELOW_FOLD", "MOBILE_HORIZONTAL_OVERFLOW", "MOBILE_STRUCTURED_DATA_MISSING", "THIRD_PARTY_SCRIPTS_MANY",
    "STATIC_FILE_REQUESTED_TWICE", "PRELOAD_UNUSED",
    "CONTACT_DETAILS_INCONSISTENT", "BRAND_DETAILS_INCONSISTENT", "ENTITY_ID_UNSTABLE",
    "ABOUT_LINK_MISSING", "CONTACT_ROUTE_MISSING", "FAVICON_MISSING", "TERMS_LINK_MISSING", "NAV_LANDMARK_MISSING",
    "TABLE_HEADERS_MISSING", "SCRIPT_INTEGRITY_MISSING", "TERM_REPEATED", "IMAGE_FILENAME_UNINFORMATIVE",
})


def scored(rule: str) -> bool:
    return not (rule in SCORE_EXCLUDED_RULES or rule.startswith(SCORE_EXCLUDED_PREFIXES))
