"""SEO, GEO and AEO scorecard of one check: three separate, informational scores, as the owner's SEO + GEO + AEO ruleset
asks (docs/implementation/SEO_GEO_AEO_GAP_ANALYSIS.md section 5). The health score, its weights and its formula are
untouched: nothing here feeds it.

Per rule, from what the check already recorded (no request, no re-scan):
  judged pages     the judged record (qc6.seo_status.store_judged): the pages the rule's checker gave an answer for
  applicable       for the qc6.answer_checks rules, the pages that had something to check (record meta "applicable");
                   0 applicable pages: NOT_APPLICABLE, left out of the score
  failing pages    distinct pages with a finding of the rule in this check
  result           1 - failing / judged (pass = 1, fail = 0, between: partial); a rule about the host (robots.txt,
                   HTTP redirect) or the sitemap files is pass or fail
  NOT_TESTED       the checker didn't run, gave no answer, or the check is older than the rule: left out, and said
Rule weight: the ruleset's severity points (critical 10, high 7, medium 4, low 2). An area's score is the weighted mean
of its tested rules; a dimension's score is the weighted mean of its tested areas (the ruleset's area weights),
re-normalised over the areas that had a tested rule, and the weight it could test is shown as its coverage.
Critical and high failures are listed as blockers whatever the score.

Areas whose rules need a person (answer completeness, question coverage, expertise) have no automated rule here: they
read "not tested", never pass.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional, Tuple

from qc6 import answer_checks, seo_status
from qc6.domain import rule_checkers as RC
from qc6.domain.rules import RULES

VERSION = 1
WEIGHT = {"critical": 10, "high": 7, "medium": 4, "low": 2}
PASS, PARTIAL, FAIL, NOT_APPLICABLE, NOT_TESTED = "PASS", "PARTIAL", "FAIL", "NOT_APPLICABLE", "NOT_TESTED"
RESULT_TEXT = {PASS: "Pass", PARTIAL: "Partly", FAIL: "Fail", NOT_APPLICABLE: "Not applicable", NOT_TESTED: "Not tested"}
# checkers whose findings are about the site, not its pages: pass or fail (the "whole site" checkers that compare
# pages, such as duplicates or orphans, still find pages, so those rules score by page)
BINARY_LEVELS, BINARY_CHECKERS = ("host",), ("sitemap_files",)
# the rules of the ruleset work (SEO_GEO_AEO_GAP_ANALYSIS.md): a record without the "applicable" key is older than them
NEW_RULES = frozenset(answer_checks.RULES) | {"SEARCH_ENGINE_BLOCKED", "AI_CRAWLER_BLOCKED"}

# (dimension, area key, area label, area weight, rules). A rule may count in more than one dimension, never twice in one.
AREAS: Tuple[Tuple[str, str, str, int, Tuple[str, ...]], ...] = (
    ("seo", "technical", "Technical SEO", 30, (
        "PAGE_NOT_FOUND", "PAGE_SERVER_ERROR", "PAGE_CLIENT_ERROR", "PAGE_UNREACHABLE", "SOFT_404", "REDIRECT_CHAIN",
        "REDIRECT_LOOP", "META_REFRESH", "PAGE_NOT_HTTPS", "HTTP_NOT_REDIRECTED", "MIXED_CONTENT", "CANONICAL_MISSING",
        "CANONICAL_INVALID", "CANONICAL_RELATIVE", "CANONICAL_MULTIPLE", "CANONICAL_TO_REDIRECT", "CANONICAL_TO_BROKEN",
        "CANONICAL_TO_NOINDEX", "CANONICAL_CHAIN", "CANONICAL_ELSEWHERE", "INDEX_SIGNALS_CONFLICT", "NOINDEX_IN_SITEMAP",
        "PAGE_NOFOLLOW", "ROBOTS_TXT_UNAVAILABLE", "ROBOTS_TXT_SYNTAX", "ROBOTS_TXT_BLOCKS_SITE",
        "ROBOTS_TXT_BLOCKS_ASSETS", "ROBOTS_TXT_SITEMAP", "SEARCH_ENGINE_BLOCKED", "SITEMAP_UNAVAILABLE",
        "SITEMAP_FORMAT_INVALID", "SITEMAP_URL_REDIRECTS", "SITEMAP_URL_BLOCKED_BY_ROBOTS", "NOT_IN_SITEMAP",
        "PARAMETER_URL_INDEXABLE", "URL_TOO_LONG", "URL_UPPERCASE", "URL_UNDERSCORES", "URL_NON_ASCII", "URL_HAS_SPACE",
        "URL_DOUBLE_SLASH", "VIEWPORT_MISSING", "VIEWPORT_NOT_RESPONSIVE", "CHARSET_MISSING", "HTML_LANG_MISSING",
        "SLOW_SERVER", "JS_SHELL_SUSPECTED", "HREFLANG_INVALID_CODE", "HREFLANG_NO_RETURN_LINK", "HREFLANG_NO_SELF")),
    ("seo", "onpage", "On-page SEO", 25, (
        "TITLE_MISSING", "TITLE_DUPLICATE", "TITLE_MULTIPLE", "TITLE_TOO_LONG", "TITLE_TOO_SHORT", "TITLE_OVER_PIXELS",
        "DESCRIPTION_MISSING", "DESCRIPTION_DUPLICATE", "DESCRIPTION_MULTIPLE", "DESCRIPTION_TOO_LONG",
        "DESCRIPTION_TOO_SHORT", "H1_MISSING", "H1_EMPTY", "H1_MULTIPLE", "H1_DUPLICATE", "HEADING_LEVEL_SKIPPED",
        "IMAGE_ALT_MISSING", "IMAGE_ALT_IS_FILENAME", "IMAGE_DIMENSIONS_MISSING", "OPEN_GRAPH_INCOMPLETE",
        "HEAD_VALUE_UNFILLED")),
    ("seo", "content", "Content quality", 20, (
        "PAGE_EMPTY", "THIN_CONTENT", "CONTENT_DUPLICATE", "NEAR_DUPLICATE", "READABILITY_DIFFICULT", "PLACEHOLDER_TEXT",
        "LOW_RELEVANCE", "CONTENT_ONLY_AFTER_JS")),
    ("seo", "links", "Internal links", 15, (
        "BROKEN_LINK", "REDIRECTED_LINK", "ORPHAN_PAGE", "DEEP_PAGE", "NOT_REACHABLE_FROM_HOME", "PAGE_NO_LINKS",
        "LINK_NO_ANCHOR_TEXT", "ANCHOR_NOT_DESCRIPTIVE", "LINK_TO_NON_CANONICAL", "LINK_TO_NOINDEX", "INTERNAL_NOFOLLOW",
        "BROKEN_IMAGE", "UNSAFE_CROSS_ORIGIN_LINK", "LINKS_ONLY_AFTER_JS")),
    ("seo", "schema", "Structured data", 10, (
        "SCHEMA_MISSING", "SCHEMA_JSON_INVALID", "SCHEMA_FIELD_MISSING", "SCHEMA_VALUE_INVALID",
        "SCHEMA_RECOMMENDED_MISSING", "SCHEMA_DATE_INVALID", "PRODUCT_DATA_MISSING", "PRODUCT_NAME_MISSING",
        "PRODUCT_PRICE_MISSING", "PRODUCT_CURRENCY_MISSING", "PRODUCT_AVAILABILITY_MISSING", "PRODUCT_IMAGE_MISSING",
        "PRODUCT_IDENTIFIER_MISSING")),
    ("geo", "entity", "Entity clarity", 25, (
        "ENTITY_NAME_MISMATCH", "SCHEMA_SAMEAS_INVALID", "SCHEMA_MISSING", "SCHEMA_FIELD_MISSING")),
    ("geo", "evidence", "Information quality and evidence", 25, (
        "THIN_CONTENT", "NEAR_DUPLICATE", "CONTENT_DUPLICATE", "PLACEHOLDER_TEXT", "HEAD_VALUE_UNFILLED",
        "WI_DATA_MISMATCH")),
    ("geo", "access", "Crawl and AI accessibility", 20, (
        "ROBOTS_TXT_BLOCKS_SITE", "SEARCH_ENGINE_BLOCKED", "ROBOTS_TXT_UNAVAILABLE", "CONTENT_ONLY_AFTER_JS",
        "JS_SHELL_SUSPECTED", "ACCESS_CHALLENGED", "PAGE_SERVER_ERROR", "PAGE_NOT_FOUND", "SOFT_404",
        "NOINDEX_IN_SITEMAP")),
    ("geo", "trust", "Source attribution and trust", 15, ("ARTICLE_AUTHOR_MISSING",)),
    ("geo", "freshness", "Content structure and freshness", 15, (
        "ARTICLE_DATE_MISSING", "SCHEMA_DATE_INVALID", "H1_MISSING", "HEADING_LEVEL_SKIPPED",
        "QUESTION_HEADING_NO_ANSWER")),
    ("aeo", "answer", "Direct answer quality", 30, ("QUESTION_HEADING_NO_ANSWER", "READABILITY_DIFFICULT")),
    ("aeo", "questions", "Question coverage", 20, ()),          # a judgement (AEO-003, AEO-012): never automated
    ("aeo", "structure", "Content structure", 20, (
        "H1_MISSING", "HEADING_LEVEL_SKIPPED", "H2_MISSING", "MAIN_LANDMARK_MISSING", "CONTENT_ONLY_AFTER_JS")),
    ("aeo", "evidence", "Supporting evidence", 15, ("ARTICLE_AUTHOR_MISSING", "ARTICLE_DATE_MISSING")),
    ("aeo", "schema", "Relevant structured data", 15, (
        "FAQ_SCHEMA_NOT_VISIBLE", "SCHEMA_JSON_INVALID", "SCHEMA_VALUE_INVALID", "SCHEMA_DATE_INVALID")),
)
DIMENSIONS = (("seo", "SEO", "Search engines: technical, on-page, content, links, structured data"),
              ("geo", "GEO", "AI search and answer engines: entity, evidence, access, attribution, freshness"),
              ("aeo", "AEO", "Direct answers: answer quality, questions, structure, evidence, structured data"))
NOT_AUTOMATED = {("aeo", "questions"): "Whether the page answers the questions people ask is a judgement (AEO-003, "
                                       "AEO-012); no rule scores it."}
SCORED_RULES = tuple(sorted({r for *_x, rules in AREAS for r in rules}))
assert set(SCORED_RULES) <= set(RULES), "unknown rule in the scorecard"
for _d, _a, _l, _w, _rules in AREAS:
    assert len(_rules) == len(set(_rules)), f"a rule twice in {_d}.{_a}"


def weight(rule: str) -> int:
    return WEIGHT.get(RULES[rule].severity, 0)


def rule_result(rule: str, bulk: Optional[Dict[str, Any]], universe: int, failing: int) -> Dict[str, Any]:
    """{"result", "value" (0..1 or None), "judged", "failing", "why"} of one rule in one check."""
    out = {"rule": rule, "title": "", "severity": RULES[rule].severity, "weight": weight(rule), "failing": failing, "judged": None,
           "value": None, "why": "", "site": False}
    if bulk is None:
        return {**out, "result": FAIL if failing else NOT_TESTED, "value": 0.0 if failing else None,
                "why": "" if failing else "the check kept no record of what it judged"}
    if (rule in seo_status.RULES_SINCE and int(bulk.get("rules") or 0) < seo_status.RULES_SINCE[rule]) or \
            (rule in NEW_RULES and "applicable" not in bulk):
        return {**out, "result": NOT_TESTED, "why": "the check ran before this rule existed"}
    checker = RC.RULE_CHECKER.get(rule)
    if checker and checker in (bulk.get("checker_errors") or {}):
        return {**out, "result": NOT_TESTED, "why": "its checker failed in this check"}
    mode = bulk["modes"].get(rule, "all")
    listed = len(bulk["listed_by_rule"].get(rule, ()))
    judged = {"all": universe, "only": listed, "except": max(universe - listed, 0), "none": 0}.get(mode, universe)
    app = bulk.get("applicable") or {}
    applicable = None
    if rule in answer_checks.APPLIES and "pages" in app:   # the check counted where each rule applied (absent: 0)
        applicable = int((app.get("rules") or {}).get(rule, 0))
    if applicable is not None:
        judged = min(judged, int(applicable)) if judged else 0
        if applicable == 0 and not failing and mode != "none":
            return {**out, "result": NOT_APPLICABLE, "judged": 0, "why": "no page had anything to check"}
    elif rule in answer_checks.APPLIES and not failing:
        return {**out, "result": NOT_TESTED, "why": "the check didn't record where the rule applied"}
    if failing and not judged:
        judged = failing                              # found where its record says nothing: count what was found
    if not judged:
        return {**out, "result": NOT_TESTED, "judged": 0, "why": "its checker gave no answer in this check"}
    site = bool(checker and (RC.CHECKERS[checker].level in BINARY_LEVELS or checker in BINARY_CHECKERS))
    if site:
        value = 0.0 if failing else 1.0
    else:
        value = max(0.0, 1.0 - min(failing, judged) / judged)
    result = PASS if value >= 1.0 else FAIL if value <= 0.0 else PARTIAL
    return {**out, "result": result, "judged": judged, "value": round(value, 4), "site": site}


def build(rules: Dict[str, Dict[str, Any]], pages: int) -> Dict[str, Any]:
    """The scorecard from every scored rule's result (rule_result)."""
    dims: List[Dict[str, Any]] = []
    blockers: Dict[str, Dict[str, Any]] = {}
    for key, label, desc in DIMENSIONS:
        areas = []
        for d, akey, alabel, aweight, arules in AREAS:
            if d != key:
                continue
            rows = [rules[r] for r in arules]
            tested = [r for r in rows if r["value"] is not None]
            w = sum(r["weight"] for r in tested)
            score = round(100 * sum(r["weight"] * r["value"] for r in tested) / w, 1) if w else None
            counts = {st: sum(1 for r in rows if r["result"] == st) for st in RESULT_TEXT}
            areas.append({"key": akey, "label": alabel, "weight": aweight, "score": score, "rules": arules,
                          "counts": counts, "note": NOT_AUTOMATED.get((key, akey), "")})
            for r in rows:
                if r["result"] in (FAIL, PARTIAL) and r["severity"] in ("critical", "high"):
                    blockers[r["rule"]] = r
        scored = [a for a in areas if a["score"] is not None]
        sw = sum(a["weight"] for a in scored)
        total = sum(a["weight"] for a in areas)
        score = round(sum(a["weight"] * a["score"] for a in scored) / sw, 1) if sw else None
        dim_rules = {r for a in areas for r in a["rules"]}
        counts = {st: sum(1 for r in dim_rules if rules[r]["result"] == st) for st in RESULT_TEXT}
        cover = round(100 * sw / total) if total else 0
        dims.append({"key": key, "label": label, "description": desc, "score": score, "coverage": cover,
                     "confidence": "high" if cover >= 80 else "medium" if cover >= 50 else "low",
                     "areas": areas, "counts": counts})
    issues = {s: sum(1 for r in rules.values() if r["failing"] and r["severity"] == s) for s in WEIGHT}
    order = {s: i for i, s in enumerate(WEIGHT)}
    return {"version": VERSION, "pages": pages, "dimensions": dims,
            "blockers": sorted(blockers.values(), key=lambda r: (order[r["severity"]], -r["failing"], r["rule"])),
            "rules": [rules[r] for r in SCORED_RULES], "failing_by_severity": issues,
            "method": "Pass = 1, fail = 0, partly = 1 - failing pages / judged pages; rules weighted by severity "
                      "(critical 10, high 7, medium 4, low 2); not applicable and not tested rules are left out and "
                      "counted. Informational: the health score is unchanged."}


def ai_crawlers(bulk: Optional[Dict[str, Any]], blocked: Dict[str, str]) -> List[Dict[str, Any]]:
    """The AI crawler registry with each crawler's state in this check: blocked (its own group keeps it out of the
    home page), allowed, or not known (robots.txt wasn't judged). Told, never scored."""
    from qc6 import robots_check
    known = bulk is not None and bulk["modes"].get("AI_CRAWLER_BLOCKED", "all") != "none" and \
        "robots_lint" not in (bulk.get("checker_errors") or {})
    out = []
    for agent, purpose in robots_check.AI_CRAWLERS.items():
        state = "blocked" if agent in blocked else "allowed" if known else "not known"
        out.append({"agent": agent, "purpose": purpose, "state": state, "detail": blocked.get(agent, "")})
    return out


async def scorecard(pool, run_id: int, db: str) -> Dict[str, Any]:
    """The check's scorecard, read-only. db: the check's coverage.db (seo_report.db_path)."""
    # distinct failing pages per rule (a page with two broken links counts once); the generic V5 rules split by code
    rows = await pool.fetch("""SELECT f.rule, CASE WHEN f.rule = ANY($2::text[]) THEN f.subject ELSE '' END AS code,
                                      count(DISTINCT fd.page_url) AS pages
                               FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                               WHERE fd.run_id = $1 GROUP BY 1, 2""", run_id, sorted(seo_status.GENERIC_RULES))
    universe = int(await pool.fetchval("SELECT count(*) FROM pages WHERE run_id = $1", run_id) or 0)
    failing: Dict[str, int] = {}
    for r in rows:
        rule = seo_status.effective_rule(r["rule"], r["code"])
        failing[rule] = failing.get(rule, 0) + int(r["pages"])
    blocked_ai = {r["subject"]: r["value"] or "" for r in await pool.fetch(
        """SELECT f.subject, min(coalesce(fd.evidence->>'value', fd.evidence->>'detail', '')) AS value
           FROM findings fd JOIN fixes f ON f.id = fd.fix_id
           WHERE fd.run_id = $1 AND f.rule = 'AI_CRAWLER_BLOCKED' GROUP BY f.subject""", run_id)}
    bulk = await asyncio.to_thread(seo_status._read_record_bulk, db, SCORED_RULES + ("AI_CRAWLER_BLOCKED",))
    if bulk is not None and bulk.get("pages") is not None:
        universe = int(bulk["pages"])                 # the universe the record judged against
    results = {r: rule_result(r, bulk, universe, failing.get(r, 0)) for r in SCORED_RULES}
    out = build(results, universe)
    if out["blockers"]:                               # the problems' own titles, as this check wrote them
        # fix_counts.title is the title in this check ("3 pages ..."); fixes.title is the latest check's, so a past
        # check's report would change after a later check. Checks from before fix_counts keep fixes.title.
        titles = {r["rule"]: r["title"] for r in await pool.fetch(
            """SELECT DISTINCT ON (f.rule) f.rule, coalesce(fc.title, f.title) AS title
               FROM fixes f JOIN findings fd ON fd.fix_id = f.id
               LEFT JOIN fix_counts fc ON fc.run_id = fd.run_id AND fc.fix_id = f.id
               WHERE fd.run_id = $1 AND f.rule = ANY($2::text[])
               ORDER BY f.rule, coalesce(fc.pages_counted, f.pages_affected) DESC, f.id""",
            run_id, [b["rule"] for b in out["blockers"]])}
        for b in out["blockers"]:
            b["title"] = titles.get(b["rule"], "")
    out["run_id"] = run_id
    out["recorded"] = bulk is not None
    out["ai_crawlers"] = ai_crawlers(bulk, blocked_ai)
    return out


# ------------------------------------------------------------------ report rows (workbooks, PDFs)
SUMMARY_HEADER = ["Score", "Area", "Area weight", "Area score", "Passed", "Partly", "Failed", "Not applicable",
                  "Not tested"]
SUMMARY_WIDTHS = [10, 34, 12, 12, 9, 9, 9, 15, 12]
RULES_HEADER = ["Score", "Area", "Rule", "Severity", "Rule weight", "Result", "Pages judged", "Pages failing",
                "Rule score", "Why not tested"]
RULES_WIDTHS = [8, 34, 30, 10, 11, 14, 13, 13, 11, 44]


def _num(v: Optional[float]) -> Any:
    return "" if v is None else v


def summary_rows(s: Dict[str, Any]) -> List[List[Any]]:
    out: List[List[Any]] = []
    for d in s["dimensions"]:
        c = d["counts"]
        out.append([d["label"], f"{d['label']} score (coverage {d['coverage']}%, confidence {d['confidence']})", 100,
                    _num(d["score"]), c[PASS], c[PARTIAL], c[FAIL], c[NOT_APPLICABLE], c[NOT_TESTED]])
        for a in d["areas"]:
            c = a["counts"]
            out.append([d["label"], a["label"] + (f" ({a['note']})" if a["note"] else ""), a["weight"],
                        _num(a["score"]), c[PASS], c[PARTIAL], c[FAIL], c[NOT_APPLICABLE], c[NOT_TESTED]])
    return out


def rule_rows(s: Dict[str, Any]) -> List[List[Any]]:
    by = {r["rule"]: r for r in s["rules"]}
    out: List[List[Any]] = []
    for d in s["dimensions"]:
        for a in d["areas"]:
            for rule in a["rules"]:
                r = by[rule]
                out.append([d["label"], a["label"], rule, r["severity"], r["weight"], RESULT_TEXT[r["result"]],
                            _num(r["judged"]), r["failing"], "" if r["value"] is None else round(100 * r["value"], 1),
                            r["why"]])
    return out


BLOCKER_HEADER = ["Severity", "Rule", "Problem", "Pages failing", "Pages judged (site-wide: about the whole site)"]
BLOCKER_WIDTHS = [10, 30, 60, 13, 13]
CRAWLER_HEADER = ["Crawler", "What its robots.txt group controls", "State in this check", "robots.txt evidence"]
CRAWLER_WIDTHS = [16, 40, 18, 60]


def blocker_rows(s: Dict[str, Any]) -> List[List[Any]]:
    return [[r["severity"], r["rule"], r.get("title") or "", r["failing"], "site-wide" if r.get("site") else _num(r["judged"])]
            for r in s["blockers"]]


def crawler_rows(s: Dict[str, Any]) -> List[List[Any]]:
    return [[c["agent"], c["purpose"], c["state"], c["detail"]] for c in s["ai_crawlers"]]


def headline(s: Dict[str, Any]) -> str:
    parts = [f"{d['label']} {'not tested' if d['score'] is None else round(d['score'])}" for d in s["dimensions"]]
    b = len(s["blockers"])
    return " · ".join(parts) + (f" · {b} critical or high problem{'s' if b != 1 else ''} to fix first" if b else "")
