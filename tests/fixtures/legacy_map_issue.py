"""The V5 -> V6 mapping exactly as it was before Phase 2 (qc6/workers/coverage.py at the Phase 1 head 3b2fc55),
frozen so tests can prove that each Phase 2 mapping's legacy key equals the key the old code produced for the same
row. Not used by product code. Do not edit: it is a snapshot."""
from __future__ import annotations

from typing import Optional

from qcv5.audit.on_page_issue_rules import ACTIONS
from qc6.components import component as component_of
from qc6.workers.analysis import Item

# V5 rule code -> V6 rule (+ how to build subject/fields). Anything else becomes PAGE_CHECK / LINK_CHECK with V5's
# own recommended action as the fix text, so nothing V5 finds is lost.
LINK_BROKEN = {"NOT_FOUND", "GONE", "CLIENT_ERROR", "BROKEN_REDIRECT", "REDIRECT_TO_BROKEN", "SERVER_ERROR",
               "DNS_FAILURE", "CONNECTION_FAILED", "SSL_ERROR", "REDIRECT_LOOP", "TIMEOUT"}
DIRECT = {"H1_MISSING": "H1_MISSING", "MISSING_TITLE": "TITLE_MISSING", "META_DESCRIPTION_MISSING": "DESCRIPTION_MISSING",
          "NOINDEX_IN_SITEMAP": "NOINDEX_IN_SITEMAP", "SITEMAP_URL_NOT_CANONICAL": "CANONICAL_ELSEWHERE",
          "SLOW_RESPONSE": "SLOW_SERVER", "MIXED_CONTENT": "MIXED_CONTENT", "MIXED_CONTENT_IMAGE": "MIXED_CONTENT",
          "SOURCE_NOT_FOUND": "PAGE_NOT_FOUND", "SOURCE_SERVER_ERROR": "PAGE_SERVER_ERROR",
          "DUPLICATE_TITLE": "TITLE_DUPLICATE", "SOURCE_WAF_BLOCKED": "ACCESS_CHALLENGED",
          # named problems for checks the V5 engine makes (they used to arrive as generic page checks)
          "MULTIPLE_H1": "H1_MULTIPLE", "TITLE_TOO_SHORT": "TITLE_TOO_SHORT", "META_DESCRIPTION_TOO_SHORT": "DESCRIPTION_TOO_SHORT",
          "MISSING_ALT": "IMAGE_ALT_MISSING", "URL_HAS_UPPERCASE": "URL_UPPERCASE", "URL_TOO_LONG": "URL_TOO_LONG",
          "URL_HAS_UNDERSCORES": "URL_UNDERSCORES", "DUPLICATE_META_DESCRIPTION": "DESCRIPTION_DUPLICATE",
          "DUPLICATE_H1": "H1_DUPLICATE"}
BY_TEXT = {"TITLE_DUPLICATE", "DESCRIPTION_DUPLICATE", "H1_DUPLICATE"}       # one problem per shared text, site-wide
SKIP = {"CLASSIFICATION_NEEDS_REVIEW"}       # internal bookkeeping, not a site problem


def human(code: str) -> str:
    return code.replace("_", " ").capitalize()


def map_issue(r, template_id: Optional[int], host: str) -> Optional[Item]:
    code, el = r["rule_code"], (r["element_type"] or "").upper()
    page = r["page_url"]
    target = r["subject_url"] or r["found_url"] or ""
    if code in SKIP:
        return None
    ev = {"v5_rule": code, "detail": (r["detail"] or "")[:300], "status": r["http_status"],
          "component": component_of(code, el, (r["location"] if "location" in r.keys() else "") or "")}
    if code == "REDIRECT_LOOP" and r["category"] != "SOURCE_PAGE" and target:
        return Item("REDIRECT_LOOP", page, "coverage", template_id, target, {"value": (r["detail"] or "a redirect loop")[:120]}, ev)
    if code in ("REDIRECT_CHAIN", "IMAGE_REDIRECT_CHAIN") and target:
        hops = r["hop_count"] if "hop_count" in r.keys() and r["hop_count"] else None
        return Item("REDIRECT_CHAIN", page, "coverage", template_id, target,
                    {"value": f"{hops} redirects" if hops else (r["detail"] or "2 or more redirects")[:120],
                     "subject": r["final_url"] or "the final address"}, ev)
    if code in LINK_BROKEN and r["category"] != "SOURCE_PAGE":
        rule = "BROKEN_IMAGE" if "IMAGE" in el or r["category"] in ("IMAGE", "BROKEN_IMAGE") else "BROKEN_LINK"
        return Item(rule, page, "coverage", template_id, target, {"value": r["http_status"] or code}, ev)
    if code in ("REDIRECTED", "IMAGE_REDIRECTED"):
        return Item("REDIRECTED_LINK", page, "coverage", template_id, target, {"value": r["final_url"] or "the final address"}, ev)
    if code in DIRECT:
        rule = DIRECT[code]
        subject = (r["anchor_or_alt_text"] or target)[:200] if rule in BY_TEXT else {"ACCESS_CHALLENGED": host}.get(rule, "")
        value = {"PAGE_NOT_FOUND": r["http_status"] or 404, "PAGE_SERVER_ERROR": r["http_status"] or 500,
                 "CANONICAL_ELSEWHERE": target, "SLOW_SERVER": (r["detail"] or "over 3 s")[:40]}.get(rule, "")
        if rule in ("TITLE_TOO_SHORT", "DESCRIPTION_TOO_SHORT", "H1_MULTIPLE", "URL_TOO_LONG"):
            value = (r["detail"] or "")[:120]
        return Item(rule, page, "coverage", template_id if rule not in BY_TEXT else None, subject, {"value": value}, ev)
    action = ACTIONS.get(code) or (r["detail"] or human(code))
    if r["category"] in ("LINK", "INTERNAL", "EXTERNAL", "IMAGE", "BROKEN_LINK", "REDIRECT") and target:
        return Item("LINK_CHECK", page, "coverage", template_id, f"{code}|{target}", {"value": human(code), "subject": action}, ev)
    return Item("PAGE_CHECK", page, "coverage", template_id, code, {"value": human(code).lower(), "subject": action}, ev)


