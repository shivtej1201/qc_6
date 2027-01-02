"""Per-page SEO status (SEO-1a): PASS / WARNING / FAIL / NOT_TESTED / NOT_APPLICABLE for 12 page elements.

Nothing here decides a problem. The states are read from what a check already stored:
  * its findings (FAIL for critical / high, WARNING for medium / low);
  * a record of what the check's checkers judged, written by the coverage worker into the check's own coverage.db
    just before fix verification (the same rule -> judged pages sets, page outcomes and whole-site flags
    verification uses, plus which checkers raised an exception).
So PASS means the rule's checker ran and covered the page conclusively and found nothing; wherever verification would
keep a fix open as inconclusive, the page shows NOT_TESTED. A check without a record (made before SEO-1a, or imported)
never shows PASS.

Each rule's result also carries the checker outcome it came from (OUTCOMES): evaluated, unverified (ran but couldn't
verify), skipped (never ran for this page), error (raised an exception), incomplete (the page's checks didn't all
finish), not_applicable, not_recorded.
"""
from __future__ import annotations

import json
import os
import sqlite3
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Tuple

from qc6.domain import rule_checkers as RC
from qc6.domain.rules import RULES

PASS, WARNING, FAIL, NOT_TESTED, NOT_APPLICABLE = "PASS", "WARNING", "FAIL", "NOT_TESTED", "NOT_APPLICABLE"
STATES = (FAIL, WARNING, NOT_TESTED, PASS, NOT_APPLICABLE)
JUDGED_VERSION = 1
# rules added after the judged record existed, with the record's "rules" number that first judged them: an older record
# shows them NOT_TESTED (rule_newer), never PASS. SEO-1c rules have their own number (seo_relations.RULE_SINCE).
RULES_SINCE = {"HEAD_VALUE_UNFILLED": 1, "IMAGE_ALT_IS_FILENAME": 1, "OG_IMAGE_SHARED": 1,
               # SEO / GEO / AEO ruleset (qc6.answer_checks)
               "SCHEMA_DATE_INVALID": 2, "SCHEMA_SAMEAS_INVALID": 2, "FAQ_SCHEMA_NOT_VISIBLE": 2,
               "ENTITY_NAME_MISMATCH": 2, "QUESTION_HEADING_NO_ANSWER": 2, "ARTICLE_AUTHOR_MISSING": 2,
               "ARTICLE_DATE_MISSING": 2,
               # the ruleset's backlog (qc6.ruleset_page_checks)
               "SCHEMA_TYPE_UNKNOWN": 3, "SCHEMA_PROPERTY_UNKNOWN": 3, "SCHEMA_IMAGE_URL_INVALID": 3,
               "LOCAL_BUSINESS_ADDRESS_MISSING": 3, "VIDEO_THUMBNAIL_MISSING": 3, "VIDEO_SCHEMA_INCOMPLETE": 3,
               "OFFER_SHIPPING_MISSING": 4, "OFFER_RETURN_POLICY_MISSING": 4, "MERCHANT_POLICY_INCOMPLETE": 4,
               "LOCAL_BUSINESS_PHONE_MISSING": 4, "LOCAL_BUSINESS_HOURS_MISSING": 4, "OPENING_HOURS_INVALID": 4,
               "SCHEMA_DUPLICATE_CONFLICT": 4, "VIDEO_NOT_MARKED_UP": 4, "VIDEO_DESCRIPTION_MISSING": 4,
               "VIDEO_DURATION_INVALID": 4, "VIDEO_CONTENT_URL_MISSING": 4, "AUDIO_METADATA_MISSING": 4,
               "TERM_REPEATED": 5, "IMAGE_FILENAME_UNINFORMATIVE": 5,
               "CONTACT_DETAILS_INCONSISTENT": 6, "BRAND_DETAILS_INCONSISTENT": 6, "ENTITY_ID_UNSTABLE": 6,
               "COOKIE_FLAGS_MISSING": 7, "STATIC_FILES_NOT_CACHED": 7,
               "SITEMAP_IMAGE_ENTRY_INVALID": 8, "SITEMAP_VIDEO_ENTRY_INVALID": 8, "SITEMAP_NEWS_ENTRY_INVALID": 8,
               "SITEMAP_HREFLANG_INVALID": 8, "IMAGE_SITEMAP_MISSING": 8,
               "LLMS_TXT_LINK_BROKEN": 9, "LLMS_TXT_INVALID": 9,
               "IMAGES_EAGER_BELOW_FOLD": 10, "MOBILE_HORIZONTAL_OVERFLOW": 10, "MOBILE_STRUCTURED_DATA_MISSING": 10,
               "THIRD_PARTY_SCRIPTS_MANY": 10, "STATIC_FILE_REQUESTED_TWICE": 10, "PRELOAD_UNUSED": 10}
RULES_VERSION = 10


class Category(NamedTuple):
    key: str
    label: str
    expected: str
    rules: Tuple[str, ...]


# The 12 elements and their rules: docs/implementation/SEO_RULE_INVENTORY.md (134 of the 193 rules; the rest stay
# outside the SEO view). No rule is added or changed here.
CATEGORIES: Tuple[Category, ...] = (
    Category("response", "Response", "The page answers 200 quickly, without a meta refresh",
             ("META_REFRESH", "PAGE_CLIENT_ERROR", "PAGE_NOT_FOUND", "PAGE_SERVER_ERROR", "PAGE_TOO_LARGE_TO_AUDIT",
              "PAGE_UNREACHABLE", "SLOW_SERVER", "SOFT_404")),
    Category("indexing", "Indexing and robots", "Index signals agree with each other and with the sitemap",
             ("GOOGLE_NOT_INDEXED", "INDEX_SIGNALS_CONFLICT", "NOINDEX_IN_SITEMAP", "PAGE_NOFOLLOW", "PAGINATION_NOINDEX",
              "PARAMETER_URL_INDEXABLE", "ROBOTS_OUTSIDE_HEAD", "SITEMAP_URL_BLOCKED_BY_ROBOTS", "SNIPPET_BLOCKED")),
    Category("title", "Title", "One title in the head, a sensible length, unique on the site",
             ("TITLE_DUPLICATE", "TITLE_MISSING", "TITLE_MULTIPLE", "TITLE_OUTSIDE_HEAD", "TITLE_OVER_PIXELS",
              "TITLE_SAME_AS_H1", "TITLE_TOO_LONG", "TITLE_TOO_SHORT")),
    Category("description", "Meta description", "One description in the head, a sensible length, unique on the site",
             ("DESCRIPTION_DUPLICATE", "DESCRIPTION_MISSING", "DESCRIPTION_MULTIPLE", "DESCRIPTION_OUTSIDE_HEAD",
              "DESCRIPTION_OVER_PIXELS", "DESCRIPTION_TOO_LONG", "DESCRIPTION_TOO_SHORT")),
    Category("canonical", "Canonical", "One valid, absolute canonical in the head, pointing at a live, indexable page",
             ("CANONICAL_CHAIN", "CANONICAL_CROSS_DOMAIN", "CANONICAL_ELSEWHERE", "CANONICAL_HAS_FRAGMENT",
              "CANONICAL_INVALID", "CANONICAL_MISSING", "CANONICAL_MULTIPLE", "CANONICAL_OUTSIDE_HEAD",
              "CANONICAL_RELATIVE", "CANONICAL_TO_BROKEN", "CANONICAL_TO_NOINDEX", "CANONICAL_TO_REDIRECT",
              "GOOGLE_OTHER_CANONICAL", "PAGINATION_CANONICAL_TO_FIRST",
              "CANONICAL_TARGET_MISMATCH", "CANONICAL_LOOP", "CANONICAL_SHARED",   # SEO-1c
              "MOBILE_ALTERNATE_NOT_RECIPROCAL", "MOBILE_PAIR_MISMATCH")),          # SEO-1c.2
    Category("url", "Address and sitemap", "A short, clean address that the sitemap lists as it is",
             ("DEEP_PAGE", "NOT_IN_SITEMAP", "SITEMAP_SLASH_DUPLICATE", "SITEMAP_URL_NOT_HTML", "SITEMAP_URL_PARAMETERS",
              "SITEMAP_URL_PRIVATE", "SITEMAP_URL_REDIRECTS", "URL_DOUBLE_SLASH", "URL_HAS_SPACE", "URL_NON_ASCII",
              "URL_REPETITIVE_PATH", "URL_TOO_LONG", "URL_UNDERSCORES", "URL_UPPERCASE")),
    Category("headings", "Headings", "One non-empty H1, unique on the site; H2s present; no skipped levels",
             ("H1_DUPLICATE", "H1_EMPTY", "H1_MISSING", "H1_MULTIPLE", "H1_TOO_LONG", "H2_MISSING", "H2_TOO_LONG",
              "HEADING_LEVEL_SKIPPED")),
    Category("links", "Links", "Every link works without redirects, has anchor text, and the page is linked from the site",
             ("ANCHOR_NOT_DESCRIPTIVE", "BROKEN_BOOKMARK", "BROKEN_LINK", "HIGH_EXTERNAL_OUTLINKS", "HIGH_INTERNAL_OUTLINKS",
              "INTERNAL_NOFOLLOW", "LINK_ACCESS_DENIED", "LINK_BLOCKED_BY_ROBOTS", "LINK_INSECURE_HTTP", "LINK_MALFORMED",
              "LINK_NOT_VERIFIED", "LINK_NO_ANCHOR_TEXT", "LINK_REDIRECT_UNRESOLVED", "LINK_TO_LOCALHOST", "LINK_TO_NOINDEX",
              "LINK_TO_NON_CANONICAL", "LINK_TO_PRIVATE_ADDRESS", "NOT_REACHABLE_FROM_HOME", "ORPHAN_PAGE", "PAGE_NO_LINKS",
              "PAGINATION_REL_INVALID", "PAGINATION_REL_NOT_RECIPROCAL", "PROTOCOL_RELATIVE_URL", "REDIRECTED_LINK",
              "REDIRECT_CHAIN", "REDIRECT_LOOP", "UNSAFE_CROSS_ORIGIN_LINK")),
    Category("images", "Images", "Every image loads, has alt text and set dimensions",
             ("BROKEN_IMAGE", "IMAGE_ALT_MISSING", "IMAGE_ALT_TOO_LONG", "IMAGE_DIMENSIONS_MISSING", "IMAGE_NOT_RESPONSIVE",
              "IMAGE_ALT_IS_FILENAME",                                             # Website Intelligence
              "IMAGE_FILENAME_UNINFORMATIVE")),                                    # SEO / GEO / AEO backlog
    Category("language", "Language and hreflang", "A valid lang attribute; hreflang complete, valid and returned",
             ("HREFLANG_CONFLICT", "HREFLANG_INVALID_CODE", "HREFLANG_NO_RETURN_LINK", "HREFLANG_NO_SELF",
              "HREFLANG_NO_X_DEFAULT", "HREFLANG_RELATIVE", "HREFLANG_TO_BROKEN", "HREFLANG_TO_NOINDEX",
              "HREFLANG_TO_NON_CANONICAL", "HREFLANG_TO_REDIRECT", "HTML_LANG_MISSING",
              "HREFLANG_LANG_MISMATCH")),                                          # SEO-1c.2
    Category("schema", "Structured data", "Valid JSON-LD with the required fields for its type",
             ("EMI_INVALID", "EMI_MISSING", "PRODUCT_AVAILABILITY_MISSING", "PRODUCT_CURRENCY_MISSING", "PRODUCT_DATA_MISSING",
              "PRODUCT_IDENTIFIER_MISSING", "PRODUCT_IMAGE_MISSING", "PRODUCT_NAME_MISSING", "PRODUCT_PRICE_MISSING",
              "SCHEMA_FIELD_MISSING", "SCHEMA_JSON_INVALID", "SCHEMA_MISSING", "SCHEMA_RECOMMENDED_MISSING",
              "SCHEMA_VALUE_INVALID",
              "SCHEMA_DATE_INVALID", "SCHEMA_SAMEAS_INVALID", "FAQ_SCHEMA_NOT_VISIBLE",    # SEO / GEO / AEO ruleset
              "ENTITY_NAME_MISMATCH",
              "SCHEMA_TYPE_UNKNOWN", "SCHEMA_PROPERTY_UNKNOWN", "SCHEMA_IMAGE_URL_INVALID",   # its backlog
              "LOCAL_BUSINESS_ADDRESS_MISSING", "VIDEO_THUMBNAIL_MISSING", "VIDEO_SCHEMA_INCOMPLETE",
              "OFFER_SHIPPING_MISSING", "OFFER_RETURN_POLICY_MISSING", "MERCHANT_POLICY_INCOMPLETE",
              "LOCAL_BUSINESS_PHONE_MISSING", "LOCAL_BUSINESS_HOURS_MISSING", "OPENING_HOURS_INVALID",
              "SCHEMA_DUPLICATE_CONFLICT", "VIDEO_NOT_MARKED_UP", "VIDEO_DESCRIPTION_MISSING",
              "VIDEO_DURATION_INVALID", "VIDEO_CONTENT_URL_MISSING", "AUDIO_METADATA_MISSING")),
    Category("content", "Content", "Enough unique, readable text in the server HTML",
             ("CONTENT_DUPLICATE", "JS_SHELL_SUSPECTED", "LOW_RELEVANCE", "NEAR_DUPLICATE", "PAGE_EMPTY", "PLACEHOLDER_TEXT",
              "READABILITY_DIFFICULT", "SEMANTIC_SIMILAR", "THIN_CONTENT",
              "HEAD_VALUE_UNFILLED",                                               # Website Intelligence
              "QUESTION_HEADING_NO_ANSWER", "ARTICLE_AUTHOR_MISSING", "ARTICLE_DATE_MISSING",  # SEO / GEO / AEO
              "TERM_REPEATED")),                                                   # its backlog
)
CATEGORY_OF: Dict[str, str] = {r: c.key for c in CATEGORIES for r in c.rules}
CATEGORY_KEYS = tuple(c.key for c in CATEGORIES)
SEO_RULES = tuple(CATEGORY_OF)
assert len(SEO_RULES) == sum(len(c.rules) for c in CATEGORIES), "a rule is in two elements"
assert set(SEO_RULES) <= set(RULES) and set(SEO_RULES) <= set(RC.RULE_CHECKER), "unknown rule in an element"
# V5 codes kept in their generic form (fixes with rule PAGE_CHECK / LINK_CHECK, subject = the V5 code): the rule each
# code maps to, as fix verification maps them (qc6.workers.coverage.GENERIC_CODE_RULE)
GENERIC_RULES = ("PAGE_CHECK", "LINK_CHECK")


def _code_map() -> Dict[str, str]:
    from qc6.workers.coverage import GENERIC_CODE_RULE
    return dict(GENERIC_CODE_RULE)


RULE_OF_CODE: Dict[str, str] = _code_map()
OPTIONAL_RULES = frozenset(RC.CHECKERS["url_inspection"].rules)    # an integration: shown, never holds an element back
IMAGE_RULES = frozenset(next(c for c in CATEGORIES if c.key == "images").rules)
HREFLANG_RULES = frozenset(r for r in CATEGORY_OF if r.startswith("HREFLANG_"))
PAGINATION_RULES = frozenset(r for r in CATEGORY_OF if r.startswith("PAGINATION_"))
CANONICAL_TARGET_RULES = frozenset({"CANONICAL_TO_BROKEN", "CANONICAL_TO_REDIRECT", "CANONICAL_TO_NOINDEX",
                                    "CANONICAL_CHAIN"})
PRODUCT_FIELD_RULES = frozenset(r for r in RC.CHECKERS["product"].rules if r != "PRODUCT_DATA_MISSING")
# a link whose target this check couldn't validate: the page's link-target rules can't be answered from it
LINK_INCONCLUSIVE = frozenset({"LINK_NOT_VERIFIED", "LINK_REDIRECT_UNRESOLVED", "LINK_ACCESS_DENIED",
                               "LINK_BLOCKED_BY_ROBOTS"})
LINK_TARGET_RULES = frozenset({"BROKEN_LINK", "REDIRECTED_LINK", "REDIRECT_CHAIN", "REDIRECT_LOOP"})
# rules judged per linking page only where every internal link target was fetched (recorded by the worker)
FETCHED_TARGET_RULES = ("LINK_TO_NOINDEX", "LINK_TO_NON_CANONICAL")
UNCOVERED_REASON = {r: "link_targets_not_fetched" for r in FETCHED_TARGET_RULES}

from qc6.domain.score_scope import scored  # noqa: E402

RELATION_RULES = frozenset(RC.CHECKERS["seo_relations"].rules)     # SEO-1c
def _since(rule: str) -> int:
    from qc6.seo_relations import RULE_SINCE
    return RULE_SINCE[rule]


def _record_version() -> int:
    from qc6.seo_relations import RECORD_VERSION
    return RECORD_VERSION


CANONICAL_RELATION_RULES = frozenset({"CANONICAL_TARGET_MISMATCH", "CANONICAL_LOOP", "CANONICAL_SHARED"})
MOBILE_RELATION_RULES = frozenset({"MOBILE_ALTERNATE_NOT_RECIPROCAL", "MOBILE_PAIR_MISMATCH"})

REASONS = {
    "rule_newer": "This check ran before this rule existed. Run a new check.",
    "no_mobile_alternate": "The page names no separate mobile version.",
    "not_recorded": "This check was made before QC recorded which pages each check covered. Run a new check.",
    "removed": "The page answered 404 / 410: it was removed.",
    "not_html": "The page isn't HTML.",
    "robots_blocked": "robots.txt blocks the page, so its HTML wasn't read.",
    "fetch_failed": "The page couldn't be fetched in this check.",
    "not_fetched": "The page wasn't fetched in this check.",
    "not_parsed": "The page's HTML couldn't be read.",
    "redirect_unresolved": "The page's redirect didn't end on a page.",
    "rate_limited": "The server answered 429 (too many requests).",
    "access_denied": "The server refused access (401 / 403).",
    "checks_incomplete": "Some of this page's checks didn't finish.",
    "unknown": "This check has no usable answer from the page.",
    "spot": "A spot check doesn't compare pages with the rest of the site.",
    "cut": "The check stopped at a page or depth limit, so the rest of the site wasn't compared.",
    "site_incomplete": "Some pages of the site didn't answer, so site-wide comparisons weren't made.",
    "robots_blocked_pages": "Some pages are blocked by robots.txt, so their content couldn't be compared.",
    "images_off": "The image audit was switched off for this check.",
    "checker_not_run": "QC's check for this didn't run in this check.",
    "checker_error": "QC's check for this failed with an error in this check, so nothing is known.",
    "page_not_covered": "QC's check for this didn't cover this page in this check.",
    "link_targets_unverified": "Some link targets on this page couldn't be verified in this check.",
    "link_targets_not_fetched": "This page links to pages this check didn't fetch, so their indexing is unknown.",
    "not_in_check": "The page wasn't part of this check.",
    "too_many_pages": "This problem was found on more pages than QC lists one by one, so this page can't be cleared.",
    "integration_off": "Needs Google URL Inspection results for this page.",
    "no_images": "The page has no images.",
    "no_hreflang": "The page has no hreflang annotations.",
    "no_pagination": "The page has no rel=next / rel=prev links.",
    "no_canonical_target": "The page has no canonical pointing at another address.",
    "no_product": "The page has no product data.",
}


# The checker outcome behind each NOT_TESTED / NOT_APPLICABLE reason (requirement A of SEO-1a):
#   evaluated   the checker ran on the page and decided (PASS, WARNING, FAIL, or NOT_APPLICABLE for an absent element)
#   unverified  the checker ran but couldn't verify the page (a target unknown, too many pages to list, ...)
#   skipped     the checker never ran for this page (not part of this check, switched off, the page didn't answer)
#   error       the checker raised an exception in this check
#   incomplete  the page's own checks didn't all finish
#   not_applicable / not_recorded  the page itself is out of scope / the check kept no record
OUTCOMES = ("evaluated", "unverified", "skipped", "error", "incomplete", "not_applicable", "not_recorded")
REASON_OUTCOME = {
    None: "evaluated", "no_images": "evaluated", "no_hreflang": "evaluated", "no_pagination": "evaluated",
    "no_canonical_target": "evaluated", "no_product": "evaluated", "no_mobile_alternate": "evaluated",
    "removed": "not_applicable", "not_html": "not_applicable",
    "not_recorded": "not_recorded", "rule_newer": "not_recorded",
    "checker_error": "error",
    "checks_incomplete": "incomplete", "not_parsed": "incomplete",
    "link_targets_unverified": "unverified", "link_targets_not_fetched": "unverified", "too_many_pages": "unverified",
    "site_incomplete": "unverified", "robots_blocked_pages": "unverified",
}                                                      # every other reason: skipped
assert set(REASON_OUTCOME.values()) <= set(OUTCOMES)


def outcome_of(reason: Optional[str]) -> str:
    return REASON_OUTCOME.get(reason, "skipped")


# ------------------------------------------------------------------ record (written by the coverage worker)

def store_judged(db_path: str, *, pages: Iterable[str], rule_pages: Dict[str, set], outcomes: Dict[str, str],
                 whole: bool, spot: bool, cut: Optional[str], images: bool,
                 checker_errors: Optional[Dict[str, str]] = None, applicable: Optional[Dict[str, Any]] = None) -> None:
    """Record, in the check's coverage.db, what verification knew about each page: the rule -> judged pages sets (each
    stored as the smaller of 'only these' / 'all except these'), the pages without a conclusive answer and why, and the
    whole-site flags, and for the qc6.answer_checks rules on how many pages each applied (the SEO / GEO / AEO report's
    not-applicable count). Rewritten on every post-crawl run of the check (pause / resume)."""
    universe = set(pages)
    bad = sorted(u for u, o in outcomes.items() if o not in ("removed", "robots_blocked"))
    blocked = sum(1 for o in outcomes.values() if o == "robots_blocked")
    meta = {"version": JUDGED_VERSION, "whole": bool(whole), "spot": bool(spot), "cut": cut or "",
            "pages_without_answer": len(bad), "robots_blocked_pages": blocked, "images": bool(images),
            "checker_errors": dict(checker_errors or {}),
            "relations": _record_version(),            # which SEO-1c rules this record judged (seo_relations.RULE_SINCE)
            "rules": RULES_VERSION,                    # which later rules it judged (RULES_SINCE)
            "applicable": applicable or {},            # qc6.answer_checks rules: on how many pages each applied
            "pages": len(universe)}                    # the judged universe (the scorecard's "all" mode)
    rows: List[Tuple[str, str, str]] = []
    for rule, judged in rule_pages.items():
        inside = set(judged) & universe
        if not inside:
            rows.append((rule, "none", ""))
        elif inside == universe:
            rows.append((rule, "all", ""))
        elif len(inside) <= len(universe) - len(inside):
            rows.append((rule, "only", ""))
            rows.extend((rule, "only", u) for u in inside)
        else:
            rows.append((rule, "except", ""))
            rows.extend((rule, "except", u) for u in universe - inside)
    c = sqlite3.connect(db_path, timeout=30, isolation_level=None)
    try:                                               # one transaction: a failure leaves no half-written record
        c.execute("BEGIN")
        for t in ("qc_seo_judged_meta", "qc_seo_judged_rules", "qc_seo_judged_pages"):
            c.execute(f"DROP TABLE IF EXISTS {t}")
        c.execute("CREATE TABLE qc_seo_judged_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        c.execute("CREATE TABLE qc_seo_judged_rules (rule TEXT NOT NULL, mode TEXT NOT NULL, page_url TEXT NOT NULL)")
        c.execute("CREATE INDEX qc_seo_judged_rules_page ON qc_seo_judged_rules (page_url)")
        c.execute("CREATE TABLE qc_seo_judged_pages (page_url TEXT PRIMARY KEY, outcome TEXT NOT NULL)")
        c.executemany("INSERT INTO qc_seo_judged_meta VALUES (?, ?)", [(k, json.dumps(v)) for k, v in meta.items()])
        c.executemany("INSERT INTO qc_seo_judged_rules VALUES (?, ?, ?)", rows)
        c.executemany("INSERT OR REPLACE INTO qc_seo_judged_pages VALUES (?, ?)", sorted(outcomes.items()))
        c.execute("COMMIT")
    except BaseException:
        c.execute("ROLLBACK")
        raise
    finally:
        c.close()


def drop_judged(db_path: str) -> None:
    """Remove the record (its writing failed): the page view then says 'not recorded' instead of reading an old one."""
    c = sqlite3.connect(db_path, timeout=30)
    try:
        for t in ("qc_seo_judged_meta", "qc_seo_judged_rules", "qc_seo_judged_pages"):
            c.execute(f"DROP TABLE IF EXISTS {t}")
        c.commit()
    finally:
        c.close()


def pages_linking_unfetched(links_parquet: str, fetched: set) -> Optional[set]:
    """Pages with an internal link to an address this check didn't fetch (nor did its redirect end on a fetched page):
    whether that target is noindex / non-canonical is unknown, so LINK_TO_NOINDEX / LINK_TO_NON_CANONICAL can't be
    cleared there (the same reason verification keeps those fixes: _subjects_not_fetched). None: unknown for all."""
    if not links_parquet or not os.path.exists(links_parquet):
        return None
    import duckdb
    import pyarrow as pa
    con = duckdb.connect()
    try:                                           # one Arrow table, not one INSERT per address
        con.register("f", pa.table({"u": pa.array(list(fetched or ()), pa.string())}))
        rows = con.execute(f"""SELECT DISTINCT l.source_page_url FROM read_parquet('{links_parquet.replace("'", "''")}') l
                               WHERE upper(l.kind) = 'ANCHOR' AND upper(l.scope) = 'INTERNAL'
                                 AND l.url NOT IN (SELECT u FROM f)
                                 AND coalesce(l.final_url, '') NOT IN (SELECT u FROM f)""").fetchall()
    finally:
        con.close()
    return {r[0] for r in rows}


def _read_local(db_path: str, url: str) -> Dict[str, Any]:
    """The check's record and stored facts for one page (read-only)."""
    from qc6.sqlite_ro import ro_uri
    out: Dict[str, Any] = {"record": None, "facts": {}, "scan": None, "content_type": None, "elements": None,
                           "relations": None}
    if not db_path or not os.path.exists(db_path):
        return out
    c = sqlite3.connect(ro_uri(db_path), uri=True, timeout=5)
    try:
        have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if {"qc_seo_judged_meta", "qc_seo_judged_rules", "qc_seo_judged_pages"} <= have:
            meta = {k: json.loads(v) for k, v in c.execute("SELECT k, v FROM qc_seo_judged_meta")}
            if meta.get("version") == JUDGED_VERSION:
                modes = {r: m for r, m in c.execute("SELECT rule, mode FROM qc_seo_judged_rules WHERE page_url = ''")}
                listed = {r for (r,) in c.execute("SELECT rule FROM qc_seo_judged_rules WHERE page_url = ?", (url,))}
                oc = c.execute("SELECT outcome FROM qc_seo_judged_pages WHERE page_url = ?", (url,)).fetchone()
                out["record"] = {**meta, "modes": modes, "listed": listed, "outcome": oc[0] if oc else None}
        if "on_page_seo_pages" in have:
            cur = c.execute("SELECT * FROM on_page_seo_pages WHERE source_page_url = ? LIMIT 1", (url,))
            row = cur.fetchone()
            if row:
                out["facts"] = dict(zip([d[0] for d in cur.description], row))
        if "on_page_source_pages" in have:
            row = c.execute("SELECT content_type FROM on_page_source_pages WHERE source_page_url = ? LIMIT 1",
                            (url,)).fetchone()
            out["content_type"] = row[0] if row else None
        if "qc_page_checks" in have:
            cur = c.execute("""SELECT rel_prev, rel_next, canonical, images, images_no_dimensions FROM qc_page_checks
                               WHERE page_url = ? LIMIT 1""", (url,))
            row = cur.fetchone()
            if row:
                out["scan"] = dict(zip(("rel_prev", "rel_next", "canonical", "images", "images_no_dimensions"), row))
        if "qc_seo_elements" in have:                  # SEO-1b extraction (qc6.seo_extract); NULL data: it failed
            row = c.execute("SELECT data FROM qc_seo_elements WHERE page_url = ? LIMIT 1", (url,)).fetchone()
            if row:
                out["elements"] = json.loads(row[0]) if row[0] is not None else "failed"
        if "qc_seo_relations" in have:                 # SEO-1c relationships (qc6.seo_relations)
            out["relations"] = _relations_of(c, url)
    except sqlite3.Error:
        pass
    finally:
        c.close()
    return out


RELATED_CAP = 50                                       # pages shown that name this page as their canonical


_LANG_NOT_TESTED = {"not_fetched": "the target was not fetched with HTML in this check",
                    "no_lang": "the target page declares no language",
                    "before_v3": "the target was read before QC kept the page language"}


def _lang_why(h: Dict[str, Any]) -> str:
    if h.get("verdict") == "lang_ok":
        return "the target's language matches"
    if h.get("verdict") == "lang_mismatch":
        return f"hreflang says {h.get('lang')}, the target page says lang={h.get('target_lang')}"
    return _LANG_NOT_TESTED.get(h.get("why") or "", "not checked")


def _relations_of(c: sqlite3.Connection, url: str) -> Dict[str, Any]:
    """This page's own canonical relationship and the pages that name it as their canonical (capped)."""
    row = c.execute("SELECT target_url, verdict, data FROM qc_seo_relations WHERE source_url = ? AND kind = 'canonical' LIMIT 1",
                    (url,)).fetchone()
    own = {"target_url": row[0], "verdict": row[1], **json.loads(row[2] or "{}")} if row else None
    n = c.execute("SELECT count(*) FROM qc_seo_relations WHERE target_url = ? AND kind = 'canonical' AND source_url <> ?",
                  (url, url)).fetchone()[0]
    inc = [{"source_url": u, "verdict": v, "title": (json.loads(d or "{}").get("source") or {}).get("title") or ""}
           for u, v, d in c.execute("""SELECT source_url, verdict, data FROM qc_seo_relations
                                       WHERE target_url = ? AND kind = 'canonical' AND source_url <> ?
                                       ORDER BY verdict = 'mismatch' DESC, source_url LIMIT ?""", (url, url, RELATED_CAP))]
    mob = [{"desktop_url": s_, "mobile_url": t, "verdict": v, **json.loads(d or "{}")}
           for s_, t, v, d in c.execute("""SELECT source_url, target_url, verdict, data FROM qc_seo_relations
                                           WHERE kind = 'mobile' AND (source_url = ? OR target_url = ?) LIMIT 20""", (url, url))]
    row = c.execute("SELECT data FROM qc_seo_relations WHERE source_url = ? AND kind = 'hreflang' LIMIT 1", (url,)).fetchone()
    hd = json.loads(row[0] or "{}") if row else {}
    hl = [{**h, "explanation": _lang_why(h)} for h in (hd.get("items") or [])[:RELATED_CAP]]
    hn = int(hd.get("total") or 0)
    return {"canonical": own, "named_by": inc, "named_by_count": n, "named_by_capped": n > len(inc),
            "mobile": mob, "hreflang": hl, "hreflang_count": hn, "hreflang_capped": hn > len(hl)}


# ------------------------------------------------------------------ derivation (pure: tested without a database)

def _severity_state(sev: str) -> str:
    return FAIL if sev in ("critical", "high") else WARNING


def effective_rule(rule: str, subject: str) -> str:
    return RULE_OF_CODE.get(subject or "", rule) if rule in GENERIC_RULES else rule


def _site_wide(rule: str) -> bool:
    from qc6.workers.analysis import judged_site_wide
    return judged_site_wide(rule, "")


def _not_applicable(rule: str, local: Dict[str, Any], url: str) -> Optional[str]:
    facts, scan = local.get("facts") or {}, local.get("scan")
    if rule in IMAGE_RULES and scan is not None and not int(scan.get("images") or 0):
        return "no_images"
    if rule in HREFLANG_RULES and facts and not int(facts.get("hreflang_count") or 0):
        return "no_hreflang"
    if rule in PAGINATION_RULES and scan is not None and not (scan.get("rel_prev") or scan.get("rel_next")):
        return "no_pagination"
    if rule in MOBILE_RELATION_RULES and isinstance(local.get("elements"), dict) and "alternates" in local["elements"]:
        from qc6.seo_relations import media_alternates
        if not media_alternates(local["elements"]):
            return "no_mobile_alternate"
    if (rule in CANONICAL_TARGET_RULES or rule in CANONICAL_RELATION_RULES) and facts:
        target = (facts.get("canonical_href") or (scan or {}).get("canonical") or "").strip()
        if not target or target.rstrip("/") == url.rstrip("/"):
            return "no_canonical_target"
    return None


def rule_state(rule: str, url: str, found: Optional[Dict[str, Any]], record: Optional[Dict[str, Any]],
               local: Dict[str, Any], page_outcome: Optional[str], capped: set, inconclusive_links: bool
               ) -> Tuple[str, Optional[str]]:
    """(state, reason) of one rule on one page in one check."""
    if found:
        return _severity_state(found["severity"]), None
    if page_outcome == "removed":
        return NOT_APPLICABLE, "removed"
    ct = (local.get("content_type") or "").lower()
    if ct and "html" not in ct:
        return NOT_APPLICABLE, "not_html"
    if page_outcome:
        return NOT_TESTED, page_outcome if page_outcome in REASONS else "unknown"
    if record is None:
        return NOT_TESTED, "not_recorded"
    if rule in RELATION_RULES and int(record.get("relations") or 0) < _since(rule):
        return NOT_TESTED, "rule_newer"                # the check ran before this SEO-1c rule existed
    if rule in RULES_SINCE and int(record.get("rules") or 0) < RULES_SINCE[rule]:
        return NOT_TESTED, "rule_newer"                # the check ran before this rule existed
    if RC.RULE_CHECKER.get(rule) in (record.get("checker_errors") or {}):
        return NOT_TESTED, "checker_error"
    if record.get("outcome") and record["outcome"] != "removed":
        return NOT_TESTED, record["outcome"] if record["outcome"] in REASONS else "unknown"
    na = _not_applicable(rule, local, url)
    if na:
        return NOT_APPLICABLE, na
    if (rule in RC.IMAGE_AUDIT_RULES) and not record.get("images", True):
        return NOT_TESTED, "images_off"
    if _site_wide(rule):
        if record.get("spot"):
            return NOT_TESTED, "spot"
        if not record.get("whole"):
            return NOT_TESTED, "cut"
        if record.get("pages_without_answer"):
            return NOT_TESTED, "site_incomplete"
    if RC.needs_every_page_content(rule, "") and record.get("robots_blocked_pages"):
        return NOT_TESTED, "robots_blocked_pages"
    mode = record.get("modes", {}).get(rule, "all")
    listed = rule in record.get("listed", ())
    if mode == "none":
        if rule in PRODUCT_FIELD_RULES:
            return NOT_APPLICABLE, "no_product"
        return NOT_TESTED, "integration_off" if rule in OPTIONAL_RULES else "checker_not_run"
    if (mode == "only" and not listed) or (mode == "except" and listed):
        if rule in PRODUCT_FIELD_RULES and local.get("scan") is not None:
            return NOT_APPLICABLE, "no_product"
        if rule in OPTIONAL_RULES:
            return NOT_TESTED, "integration_off"
        return NOT_TESTED, UNCOVERED_REASON.get(rule, "page_not_covered")
    if rule in LINK_TARGET_RULES and inconclusive_links:
        return NOT_TESTED, "link_targets_unverified"
    if rule in capped:
        return NOT_TESTED, "too_many_pages"
    return PASS, None


def category_state(rows: List[Dict[str, Any]]) -> str:
    states = [r["state"] for r in rows]
    if FAIL in states:
        return FAIL
    if WARNING in states:
        return WARNING
    if any(r["state"] == NOT_TESTED and r["rule"] not in OPTIONAL_RULES for r in rows):
        return NOT_TESTED
    if PASS in states:
        return PASS
    if NOT_TESTED in states:                      # only optional results, none of them available
        return NOT_TESTED
    return NOT_APPLICABLE


def _actual(key: str, url: str, page: Dict[str, Any], local: Dict[str, Any]) -> List[Tuple[str, Any]]:
    f, scan = local.get("facts") or {}, local.get("scan") or {}
    if key == "response":
        return [("HTTP status", page.get("http_status")), ("Final address", page.get("final_url") or url)]
    if not f and key not in ("url", "images"):
        return []
    if key == "indexing":
        return [("Meta robots", f.get("meta_robots") or "none"), ("X-Robots-Tag", f.get("x_robots_tag") or "none"),
                ("Indexable", "yes" if f.get("indexable") else "no")]
    if key == "title":
        return [("Title", f.get("title") or ""), ("Length", f.get("title_length")), ("Titles found", f.get("title_count"))]
    if key == "description":
        return [("Description", f.get("meta_description") or ""), ("Length", f.get("meta_description_length")),
                ("Descriptions found", f.get("meta_description_count"))]
    if key == "canonical":
        return [("Canonical", f.get("canonical_href") or scan.get("canonical") or "none")]
    if key == "url":
        return [("Address", url), ("Length", len(url))]
    if key == "headings":
        return [("H1", f.get("h1_text") or ""), ("H1s found", f.get("h1_count")), ("H2s found", f.get("h2_count"))]
    if key == "links":
        return [("Internal links", f.get("internal_links")), ("External links", f.get("external_links"))]
    if key == "images":
        return ([("Images", scan.get("images")), ("Without width / height", scan.get("images_no_dimensions"))]
                if scan else [])
    if key == "language":
        return [("lang", f.get("html_lang") or "none"), ("hreflang annotations", f.get("hreflang_count"))]
    if key == "schema":
        return [("Types", f.get("schema_types") or "none"), ("JSON-LD blocks", f.get("jsonld_blocks"))]
    if key == "content":
        return [("Words", f.get("word_count"))]
    return []


SEVERITIES = ("critical", "high", "medium", "low")


def _advice(rule: str, finding: Dict[str, Any]) -> Dict[str, str]:
    """Why it matters and what to do: the fix's stored texts (rendered from its rule's definition when the fix was made);
    the rule definition itself only if a fix has none. Nothing is written here."""
    t = finding.get("texts") or {}
    r = RULES.get(rule)
    return {"recommendation": str(t.get("fix") or (r.fix if r else "")), "why": str(t.get("why") or (r.why if r else ""))}


def derive(url: str, page: Dict[str, Any], findings: List[Dict[str, Any]], local: Dict[str, Any],
           capped: Iterable[str], page_outcome: Optional[str]) -> List[Dict[str, Any]]:
    """The 12 element cards for one page of one check."""
    by_rule: Dict[str, List[Dict[str, Any]]] = {}
    for f in findings:
        r = effective_rule(f["rule"], f.get("fix_subject") or "")
        if r in CATEGORY_OF:
            by_rule.setdefault(r, []).append(f)
    capped = set(capped)
    inconclusive = any(r in LINK_INCONCLUSIVE for r in by_rule)
    record = local.get("record")
    out = []
    for cat in CATEGORIES:
        rows = []
        for rule in cat.rules:
            fs = by_rule.get(rule) or []
            worst = min(fs, key=lambda x: SEVERITIES.index(x["severity"])) if fs else None
            state, reason = rule_state(rule, url, worst, record, local, page_outcome, capped, inconclusive)
            rows.append({"rule": rule, "state": state, "reason": reason, "reason_text": REASONS.get(reason or "", ""),
                         "outcome": outcome_of(reason) if not fs else "evaluated", "scored": scored(rule),
                         "findings": [{"fix_id": x["fix_id"], "title": x["title"], "severity": x["severity"],
                                       "status": x["status"], "subject": x.get("subject") or "",
                                       "detail": str((x.get("evidence") or {}).get("detail") or "")[:300],
                                       **_advice(rule, x)} for x in fs]})
        state = category_state(rows)
        counts = {s: sum(1 for r in rows if r["state"] == s) for s in STATES}
        found = sorted((f for r in rows for f in r["findings"]), key=lambda f: SEVERITIES.index(f["severity"]))
        recs: List[Dict[str, Any]] = []
        for f in found:                                # the fixes' own texts (existing rule definitions), worst first
            if f["recommendation"] and all(f["recommendation"] != x["text"] for x in recs):
                recs.append({"fix_id": f["fix_id"], "severity": f["severity"], "text": f["recommendation"], "why": f["why"]})
        out.append({"key": cat.key, "label": cat.label, "expected": cat.expected, "state": state, "counts": counts,
                    "finding_count": len(found), "severity": found[0]["severity"] if found else None,
                    "recommendations": recs[:3],
                    "actual": [{"label": k, "value": v} for k, v in _actual(cat.key, url, page, local)],
                    "rules": rows})
    return out


# ------------------------------------------------------------------ read (API)

async def page_status(pool, run_id: int, url: str, db_path: str) -> Optional[Dict[str, Any]]:
    """Cards for one page of one check, or None if the check has no record of that page."""
    import asyncio

    from qc6 import repo
    from qc6.workers.analysis import page_outcome
    page = await repo.get_pages_for_page_seo(pool, run_id, url)
    if page is None:
        return None
    findings = await repo.list_findings_for_page_seo(pool, run_id, url)
    capped = {effective_rule(r["rule"], r["subject"]) for r in await repo.list_fix_counts_capped_for_page_seo(pool, run_id)}
    local = await asyncio.to_thread(_read_local, db_path, url)
    outcome = page_outcome(page["http_status"], page["crawlability"], page["indexability_reason"])
    cards = derive(url, dict(page), [dict(f, evidence=_json(f["evidence"]), texts=_json(f.get("texts"))) for f in findings], local, capped, outcome)
    totals = {s: sum(1 for c in cards if c["state"] == s) for s in STATES}
    rec = local.get("record")
    return {"run_id": run_id, "url": url, "recorded": rec is not None, "totals": totals, "categories": cards,
            "elements": elements_view(url, local),
            "relations": local.get("relations"),     # SEO-1c; None: the check has no relationship record
            "check": {"spot": bool(rec and rec.get("spot")), "whole": bool(rec and rec.get("whole")),
                      "images": bool(rec.get("images", True)) if rec else None,
                      "checker_errors": sorted((rec or {}).get("checker_errors") or {})}}


def elements_view(url: str, local: Dict[str, Any]) -> Dict[str, Any]:
    """SEO-1b evidence for one page: what the extractor found in its HTML (status "extracted"), "failed" (extraction
    raised on this page) or "not_extracted" (a check from before SEO-1b, or an import: never shown as "none found"),
    plus the address parts (derived from the URL) and the X-Robots-Tag header the crawl recorded, kept apart from the
    HTML meta robots."""
    from qc6 import seo_extract as X
    el = local.get("elements")
    facts = local.get("facts") or {}
    status = "extracted" if isinstance(el, dict) else ("failed" if el == "failed" else "not_extracted")
    return {"status": status, "data": el if isinstance(el, dict) else None,
            "headings": X.summary_counts(el) if isinstance(el, dict) else None,
            "url": X.url_parts(url),
            "x_robots_header": X.parse_x_robots(facts.get("x_robots_tag") or "") if facts else None,
            "x_robots_raw": (facts.get("x_robots_tag") or "") if facts else None}


# ------------------------------------------------------------------ one problem's SEO status (Problems filter)

def _read_record_bulk(db_path: str, rules: Iterable[str]) -> Optional[Dict[str, Any]]:
    """The whole record of a check, for many pages at once: meta, rule modes, the listed pages of the rules asked for
    (only those stored as 'only' / 'except') and every page outcome. None: no record."""
    from qc6.sqlite_ro import ro_uri
    if not db_path or not os.path.exists(db_path):
        return None
    c = sqlite3.connect(ro_uri(db_path), uri=True, timeout=5)
    try:
        have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if not {"qc_seo_judged_meta", "qc_seo_judged_rules", "qc_seo_judged_pages"} <= have:
            return None
        meta = {k: json.loads(v) for k, v in c.execute("SELECT k, v FROM qc_seo_judged_meta")}
        if meta.get("version") != JUDGED_VERSION:
            return None
        modes = {r: m for r, m in c.execute("SELECT rule, mode FROM qc_seo_judged_rules WHERE page_url = ''")}
        want = [r for r in set(rules) if modes.get(r) in ("only", "except")]
        listed: Dict[str, set] = {r: set() for r in want}
        for i in range(0, len(want), 500):
            part = want[i:i + 500]
            q = f"SELECT rule, page_url FROM qc_seo_judged_rules WHERE page_url <> '' AND rule IN ({','.join('?' * len(part))})"
            for r, u in c.execute(q, part):
                listed[r].add(u)
        outcomes = dict(c.execute("SELECT page_url, outcome FROM qc_seo_judged_pages"))
        return {**meta, "modes": modes, "listed_by_rule": listed, "outcomes": outcomes}
    except sqlite3.Error:
        return None
    finally:
        c.close()


def fix_state(rule: str, found_severity: Optional[str], pages: Iterable[str], in_check: set, bulk: Optional[Dict[str, Any]],
              page_outcomes: Dict[str, Optional[str]], capped: set, inconclusive_pages: set,
              pages_capped: bool) -> Tuple[Optional[str], Optional[str]]:
    """(state, reason) of one problem in one check: FAIL / WARNING when the check found it; otherwise the worst state of
    its rule over the pages it was last found on (NOT_TESTED wins; PASS only where every page passed; NOT_APPLICABLE
    when every page was removed or isn't HTML). (None, None) for a rule outside the 12 SEO elements."""
    if rule not in CATEGORY_OF:
        return None, None
    if found_severity:
        return _severity_state(found_severity), None
    pages = list(pages)
    if bulk is None:
        return NOT_TESTED, "not_recorded"
    if not pages:
        return NOT_TESTED, "not_recorded"
    mode = bulk["modes"].get(rule, "all")
    if pages_capped and mode != "all":                 # not every page is listed: the rest can't be cleared
        return NOT_TESTED, "too_many_pages"
    states: List[Tuple[str, Optional[str]]] = []
    for u in pages:
        if u not in in_check:
            states.append((NOT_TESTED, "not_in_check"))
            continue
        record = {**bulk, "listed": {rule} if u in bulk["listed_by_rule"].get(rule, ()) else set(),
                  "outcome": bulk["outcomes"].get(u)}
        states.append(rule_state(rule, u, None, record, {}, page_outcomes.get(u), capped, u in inconclusive_pages))
    for st in (NOT_TESTED, PASS, NOT_APPLICABLE):
        hit = next((x for x in states if x[0] == st), None)
        if hit:
            return hit
    return NOT_TESTED, "not_recorded"


async def fix_states(pool, site_id: int, fixes: List[Dict[str, Any]], data_dir: str) -> Dict[str, Any]:
    """The SEO status of each of these problems in the site's latest finished check (the one the Problems screen
    reflects): {"run_id", "states": {fix_id: (state, reason)}}. Read-only."""
    import asyncio

    from qc6 import repo
    from qc6.workers.analysis import page_outcome
    run_id = await repo.get_latest_check_for_seo_status(pool, site_id)
    out: Dict[int, Tuple[Optional[str], Optional[str]]] = {}
    seo = [f for f in fixes if effective_rule(f["rule"], f["subject"]) in CATEGORY_OF]
    for f in fixes:
        out[f["id"]] = (None, None)
    if run_id is None:
        for f in seo:
            out[f["id"]] = (NOT_TESTED, "not_recorded")
        return {"run_id": None, "states": out}
    ids = [f["id"] for f in seo]
    found = {r["fix_id"] for r in await repo.list_fixes_found_in_check(pool, run_id, ids)}
    for f in seo:                                      # found in the check: its severity decides, no page lookups
        if f["id"] in found:
            out[f["id"]] = fix_state(effective_rule(f["rule"], f["subject"]), f["severity"], (), set(), None, {}, set(), set(), False)
    rest = [f for f in seo if f["id"] not in found]
    if not rest:
        return {"run_id": run_id, "states": out}
    last = {r["fix_id"]: r for r in await repo.list_fix_last_pages(pool, run_id, [f["id"] for f in rest])}
    urls = {u for r in last.values() for u in r["pages"]}
    in_check = {r["url"]: r for r in await repo.list_check_pages_for_seo_status(pool, run_id, list(urls))}
    outcomes = {u: page_outcome(r["http_status"], r["crawlability"], r["indexability_reason"]) for u, r in in_check.items()}
    capped = {effective_rule(r["rule"], r["subject"]) for r in await repo.list_fix_counts_capped_for_page_seo(pool, run_id)}
    inconclusive = {r["page_url"] for r in await repo.list_pages_with_rules_in_check(
        pool, run_id, list(LINK_INCONCLUSIVE), [c for c, r in RULE_OF_CODE.items() if r in LINK_INCONCLUSIVE])}
    db_path = os.path.join(data_dir, "runs", str(run_id), "coverage.db")
    rules = {effective_rule(f["rule"], f["subject"]) for f in rest}
    bulk = await asyncio.to_thread(_read_record_bulk, db_path, rules)
    in_check_urls = set(in_check)
    for f in rest:
        rule = effective_rule(f["rule"], f["subject"])
        lp = last.get(f["id"])
        out[f["id"]] = fix_state(rule, None, lp["pages"] if lp else (), in_check_urls, bulk, outcomes, capped, inconclusive,
                                 bool(lp and lp["capped"]))
    return {"run_id": run_id, "states": out}


def _json(v: Any) -> Dict[str, Any]:
    if isinstance(v, dict):
        return v
    try:
        return json.loads(v or "{}")
    except (TypeError, ValueError):
        return {}


def rules_of_category(key: str) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    """(rules, generic V5 subjects) that make up one category: the Problems filter (?category=)."""
    cat = next(c for c in CATEGORIES if c.key == key)
    subjects = tuple(code for code, r in RULE_OF_CODE.items() if r in cat.rules)
    return cat.rules, subjects


def category_list() -> List[Dict[str, str]]:
    return [{"key": c.key, "label": c.label} for c in CATEGORIES]