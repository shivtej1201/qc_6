"""GEO and AEO checks on one page's server HTML (run in the crawl's parse step next to seo_checks; nothing is fetched).

They follow the "Universal SEO + GEO + AEO Ruleset" (docs/implementation/SEO_GEO_AEO_GAP_ANALYSIS.md) where a rule can
be decided from the page itself without guessing. Each applies only where the page gives it something to check: no
question headings, no FAQ markup or no article means the rule is not applicable there, never a failure. New rules,
so not scored (D4).

Answers (AEO)
  QUESTION_HEADING_NO_ANSWER  a heading ending in "?" with fewer than 3 words of answer before the next heading of
                              the same or a higher level (text under a sub-heading counts as part of the answer)
  FAQ_SCHEMA_NOT_VISIBLE      an FAQPage question or answer in the structured data that the page's text doesn't show
Articles (GEO, trust)
  ARTICLE_AUTHOR_MISSING      an article (Article / BlogPosting / NewsArticle ... or og:type article) with no author
                              anywhere: structured data, meta author, rel=author or itemprop=author
  ARTICLE_DATE_MISSING        an article with no publication date anywhere: structured data, article:published_time,
                              <time datetime> or itemprop=datePublished
Structured data
  SCHEMA_DATE_INVALID         datePublished / dateModified / dateCreated / uploadDate that isn't an ISO 8601 date, is
                              in the future, or a dateModified earlier than the same item's datePublished
  SCHEMA_SAMEAS_INVALID       a sameAs entry that isn't a full http(s) address
  ENTITY_NAME_MISMATCH        the site's name differs between og:site_name, the WebSite name and the page's only
                              Organization (neither name contains the other)
Accessibility and machine readability
  MAIN_LANDMARK_MISSING       no <main> element and no role="main"
  FORM_FIELD_NO_LABEL         a form field with no label, aria-label, aria-labelledby, title or placeholder
  BUTTON_NO_NAME              a <button> with no text, aria-label, aria-labelledby, title, image alt or SVG title

More ruleset checks (structured data vocabulary, images, local business, video, credentials, privacy link) are in
qc6.ruleset_page_checks, which also runs qc6.ruleset_schema_checks (commerce, local business, video, audio), from
scan() in the same record, and qc6.ruleset_trust_checks (trust links, navigation, tables, script integrity,
repeated terms, favicon, image file names); RULES and APPLIES include them.

Server HTML only: content a script adds later isn't seen (CONTENT_ONLY_AFTER_JS reports that separately).
"""
from __future__ import annotations

import datetime as dt
import html as htmlmod
import json
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from qc6 import ruleset_page_checks, ruleset_schema_checks, ruleset_trust_checks

RULES = ("QUESTION_HEADING_NO_ANSWER", "FAQ_SCHEMA_NOT_VISIBLE", "ARTICLE_AUTHOR_MISSING", "ARTICLE_DATE_MISSING",
         "SCHEMA_DATE_INVALID", "SCHEMA_SAMEAS_INVALID", "ENTITY_NAME_MISMATCH", "MAIN_LANDMARK_MISSING",
         "FORM_FIELD_NO_LABEL", "BUTTON_NO_NAME") + ruleset_page_checks.RULES + ruleset_schema_checks.RULES + \
    ruleset_trust_checks.RULES
LIMIT_BYTES = 3_000_000                                # same cap as seo_checks.scan
MAX_EXAMPLES = 5
ANSWER_MIN_WORDS = 3                                   # fewer words before the next heading: no answer
FUTURE_SLACK = dt.timedelta(days=2)                    # time zones and publishing queues
ARTICLE_TYPES = {"Article", "BlogPosting", "NewsArticle", "TechArticle", "ScholarlyArticle", "Report",
                 "LiveBlogPosting", "OpinionNewsArticle", "AnalysisNewsArticle", "ReviewNewsArticle",
                 "BackgroundNewsArticle", "ReportageNewsArticle", "SatiricalArticle", "SocialMediaPosting"}
ORG_TYPES = {"Organization", "Corporation", "LocalBusiness", "OnlineStore", "OnlineBusiness", "NGO",
             "EducationalOrganization", "GovernmentOrganization", "NewsMediaOrganization", "MedicalOrganization",
             "ProfessionalService", "Store", "FinancialService"}
DATE_PROPS = ("datePublished", "dateModified", "dateCreated", "uploadDate")
FIELD_SKIP = {"hidden", "submit", "button", "reset", "image"}

_LD = re.compile(r"<script[^>]+type\s*=\s*[\"']application/ld\+json[\"'][^>]*>(.*?)</script\s*>", re.S | re.I)
_STRIP = re.compile(r"<(script|style|noscript|template)\b[^>]*>.*?</\1\s*>", re.I | re.S)
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_SVG = re.compile(r"<svg\b.*?</svg\s*>", re.I | re.S)
_TAG = re.compile(r"<[^>]+>")
_ATTR = re.compile(r"""([\w:-]+)\s*(?:=\s*(?:"([^"]*)"|'([^']*)'|([^\s>"']+)))?""")
_HEADING = re.compile(r"<h([1-6])\b[^>]*>(.*?)</h\1\s*>", re.I | re.S)
_META = re.compile(r"<meta\b[^>]*>", re.I)
_LINKTAG = re.compile(r"<(?:link|a)\b[^>]*>", re.I)
_ITEMPROP = re.compile(r"""\bitemprop\s*=\s*["']?([^"'>]*)""", re.I)
_TIME = re.compile(r"<time\b[^>]*\bdatetime\s*=\s*[\"']?[^\"'\s>]+", re.I)
_MAIN = re.compile(r"<main\b|\brole\s*=\s*[\"']?main\b", re.I)
_LABEL = re.compile(r"<label\b([^>]*)>(.*?)</label\s*>", re.I | re.S)
_FIELD = re.compile(r"<(input|select|textarea)\b([^>]*)>", re.I)
_BUTTON = re.compile(r"<button\b([^>]*)>(.*?)</button\s*>", re.I | re.S)
_SVG_TITLE = re.compile(r"<title\b[^>]*>\s*\S", re.I)
_IMG_ALT = re.compile(r"""<img\b[^>]*\balt\s*=\s*["']\s*[^"'\s]""", re.I)
_WORD = re.compile(r"\w+", re.U)
_NORM = re.compile(r"[^\w]+", re.U)


def _attrs(tag: str) -> Dict[str, str]:
    inner = re.sub(r"^<\s*[\w:-]+", "", tag).rstrip(">/")
    return {m.group(1).lower(): htmlmod.unescape(m.group(2) or m.group(3) or m.group(4) or "")
            for m in _ATTR.finditer(inner)}


def _text(fragment: str) -> str:
    return " ".join(htmlmod.unescape(_TAG.sub(" ", fragment or "")).split())


def _norm(s: str) -> str:
    return " ".join(_NORM.sub(" ", (s or "").lower()).split())


def _types(node: Dict[str, Any]) -> List[str]:
    t = node.get("@type")
    return [str(x).rsplit("/", 1)[-1] for x in (t if isinstance(t, list) else [t]) if x]


def _walk(obj: Any, out: List[Dict[str, Any]], depth: int = 0) -> None:
    if depth > 12:
        return
    if isinstance(obj, dict):
        if obj.get("@type"):
            out.append(obj)
        for v in obj.values():
            if isinstance(v, (dict, list)):
                _walk(v, out, depth + 1)
    elif isinstance(obj, list):
        for v in obj[:500]:
            _walk(v, out, depth + 1)


def nodes_of(raw_html: str) -> List[Dict[str, Any]]:
    """Every typed JSON-LD node on the page (invalid blocks are skipped: SCHEMA_JSON_INVALID reports them)."""
    out: List[Dict[str, Any]] = []
    for m in _LD.finditer(raw_html):
        body = m.group(1).strip()
        if not body:
            continue
        try:
            obj = json.loads(body)
        except ValueError:
            try:
                obj = json.loads(re.sub(r",\s*([}\]])", r"\1", body.replace("\n", " ")))
            except ValueError:
                continue
        _walk(obj, out)
    return out


def is_question(heading: str) -> bool:
    """A heading that ends with a question mark, 2 to 30 words. A label such as "How it works" is not a question."""
    return 2 <= len(heading.split()) <= 30 and heading.rstrip().endswith("?")


def unanswered_questions(body: str) -> List[str]:
    """Question headings followed by fewer than ANSWER_MIN_WORDS words before the next heading of the same or a higher
    level (text under a sub-heading counts as part of the answer)."""
    heads = [(m.start(), m.end(), int(m.group(1)), _text(m.group(2))) for m in _HEADING.finditer(body)]
    out: List[str] = []
    for i, (_s, end, level, text) in enumerate(heads):
        if not is_question(text):
            continue
        stop = len(body)
        for s2, _e2, level2, _t2 in heads[i + 1:]:
            if level2 <= level:
                stop = s2
                break
        section = _HEADING.sub(" ", body[end:stop])
        if len(_WORD.findall(_text(section))) < ANSWER_MIN_WORDS:
            out.append(text)
    return out


def _answer_text(q: Dict[str, Any]) -> str:
    a = q.get("acceptedAnswer")
    if isinstance(a, list):
        a = a[0] if a else None
    if isinstance(a, dict):
        return _text(str(a.get("text") or ""))
    return ""


def faq_not_visible(nodes: List[Dict[str, Any]], visible: str) -> Tuple[List[str], List[str]]:
    """(questions whose text isn't on the page, questions whose answer isn't), compared as lower-case words; the first
    80 characters of each are enough (long answers are often shortened on the page)."""
    missing_q: List[str] = []
    missing_a: List[str] = []
    seen = set()
    for n in nodes:
        if "FAQPage" not in _types(n):
            continue
        ents = n.get("mainEntity")
        for q in (ents if isinstance(ents, list) else [ents]):
            if not isinstance(q, dict) or "Question" not in _types(q):
                continue
            name = _text(str(q.get("name") or ""))
            if not name or name in seen:
                continue
            seen.add(name)
            if _norm(name)[:80] not in visible:
                missing_q.append(name)
                continue
            ans = _norm(_answer_text(q))[:80]
            if ans and ans not in visible:
                missing_a.append(name)
    return missing_q, missing_a


def _has_name(v: Any) -> bool:
    if isinstance(v, str):
        return bool(v.strip())
    if isinstance(v, dict):
        return bool(str(v.get("name") or v.get("@id") or v.get("url") or "").strip())
    if isinstance(v, list):
        return any(_has_name(x) for x in v)
    return False


def parse_date(v: Any) -> Optional[dt.datetime]:
    """An ISO 8601 date or date-time as an aware UTC datetime (a date, or a time without an offset, is taken as UTC);
    None when it isn't one."""
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?", s):
        return None
    s = s.replace("Z", "+00:00")
    if re.search(r"[+-]\d{4}$", s):
        s = s[:-2] + ":" + s[-2:]
    try:
        d = dt.datetime.fromisoformat(s)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def bad_dates(nodes: Iterable[Dict[str, Any]], now: dt.datetime) -> List[Tuple[str, str]]:
    """[(Type.property, why)] for invalid, future or inverted dates."""
    out: List[Tuple[str, str]] = []
    seen = set()
    for n in nodes:
        typ = (_types(n) or ["Thing"])[0]
        got: Dict[str, dt.datetime] = {}
        for p in DATE_PROPS:
            if p not in n or n[p] in (None, ""):
                continue
            raw = n[p][0] if isinstance(n[p], list) and n[p] else n[p]
            d = parse_date(raw)
            key = f"{typ}.{p}"
            if d is None:
                why = f"{key} is {str(raw)[:40]!r}, not an ISO 8601 date (YYYY-MM-DD or YYYY-MM-DDThh:mm+hh:mm)"
            elif d > now + FUTURE_SLACK:
                why = f"{key} is {str(raw)[:40]} (in the future)"
            else:
                got[p] = d
                continue
            if key not in seen:
                seen.add(key)
                out.append((key, why))
        if "datePublished" in got and "dateModified" in got and got["dateModified"] < got["datePublished"]:
            key = f"{typ}.dateModified"
            if key not in seen:
                seen.add(key)
                out.append((key, f"{key} {n['dateModified']} is before datePublished {n['datePublished']}"))
    return out


def bad_same_as(nodes: Iterable[Dict[str, Any]]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    seen = set()
    for n in nodes:
        v = n.get("sameAs")
        if v is None:
            continue
        typ = (_types(n) or ["Thing"])[0]
        for s in (v if isinstance(v, list) else [v]):
            ok = isinstance(s, str) and re.match(r"https?://[^\s/]+\.[^\s/]+", s.strip(), re.I)
            if not ok and (typ, str(s)) not in seen:
                seen.add((typ, str(s)))
                out.append((f"{typ}.sameAs", str(s)[:120]))
    return out


def _site_names(nodes: List[Dict[str, Any]], og_site_name: str) -> Dict[str, str]:
    names: Dict[str, str] = {}
    if og_site_name:
        names["og:site_name"] = og_site_name
    site = next((n for n in nodes if "WebSite" in _types(n) and isinstance(n.get("name"), str) and n["name"].strip()), None)
    if site:
        names["WebSite name"] = site["name"].strip()
    orgs = {n["name"].strip() for n in nodes if ORG_TYPES & set(_types(n))
            and isinstance(n.get("name"), str) and n["name"].strip()}
    if len(orgs) == 1:                                 # several organisations (partners, publisher + brand): no claim
        names["Organization name"] = orgs.pop()
    return names


def name_mismatch(names: Dict[str, str]) -> Optional[str]:
    keys = list(names)
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            x, y = _norm(names[a]), _norm(names[b])
            if x and y and x not in y and y not in x:
                return f"{a} {names[a][:60]!r} but {b} {names[b][:60]!r}"
    return None


def unlabeled_fields(body: str) -> List[str]:
    labelled_ids = set()
    spans: List[Tuple[int, int]] = []
    for m in _LABEL.finditer(body):
        a = _attrs("<label" + m.group(1) + ">")
        if a.get("for"):
            labelled_ids.add(a["for"])
        if _text(m.group(2)):
            spans.append((m.start(), m.end()))
    out: List[str] = []
    for m in _FIELD.finditer(body):
        a = _attrs(m.group(0))
        if m.group(1).lower() == "input" and (a.get("type") or "text").lower() in FIELD_SKIP:
            continue
        if any((a.get(k) or "").strip() for k in ("aria-label", "aria-labelledby", "title", "placeholder")):
            continue
        if a.get("id") and a["id"] in labelled_ids:
            continue
        if any(s <= m.start() < e for s, e in spans):
            continue
        out.append(f"<{m.group(1).lower()}" + (f" name={a['name']!r}" if a.get("name") else "")
                   + (f" id={a['id']!r}" if a.get("id") else "") + ">")
    return out


def unnamed_buttons(body_with_svg: str) -> List[str]:
    out: List[str] = []
    for m in _BUTTON.finditer(body_with_svg):
        a = _attrs("<button" + m.group(1) + ">")
        inner = m.group(2)
        if any((a.get(k) or "").strip() for k in ("aria-label", "aria-labelledby", "title")):
            continue
        if _text(_SVG.sub(" ", inner)) or _IMG_ALT.search(inner) or _SVG_TITLE.search(inner):
            continue
        out.append("<button" + (f" class={a['class'][:40]!r}" if a.get("class") else "")
                   + (f" id={a['id']!r}" if a.get("id") else "") + ">")
    return out


# which page fact makes each rule applicable (scan's facts): a page without it is "not applicable" for the rule, so
# the SEO / GEO / AEO report leaves it out of the rule's denominator instead of counting a pass
APPLIES = {"QUESTION_HEADING_NO_ANSWER": "questions", "FAQ_SCHEMA_NOT_VISIBLE": "faq",
           "ARTICLE_AUTHOR_MISSING": "article", "ARTICLE_DATE_MISSING": "article", "SCHEMA_DATE_INVALID": "dates",
           "SCHEMA_SAMEAS_INVALID": "same_as", "ENTITY_NAME_MISMATCH": "names", "MAIN_LANDMARK_MISSING": "body",
           "FORM_FIELD_NO_LABEL": "fields", "BUTTON_NO_NAME": "buttons", **ruleset_page_checks.APPLIES,
           **ruleset_schema_checks.APPLIES, **ruleset_trust_checks.APPLIES}


def applicable(facts: Dict[str, int]) -> List[str]:
    """The rules a page's facts make applicable."""
    return [r for r, k in APPLIES.items() if int(facts.get(k) or 0) >= (2 if k == "names" else 1)]


def scan(html: str, page_url: str = "", now: Optional[dt.datetime] = None, limit: int = LIMIT_BYTES,
         facts: Optional[Dict[str, int]] = None, entities: Optional[list] = None) -> List[Tuple[str, str, str, List[str]]]:
    """[(rule, subject, value, examples)] for one page, in seo_checks.scan's shape. facts, when given, is filled with
    what the page has to check (APPLIES): counts of question headings, FAQ questions, form fields ... entities, when
    given, gets the organisations its structured data describes (qc6.ruleset_cross_checks.entities), compared across
    pages after the check."""
    raw = (html or "")[:limit]
    now = now or dt.datetime.now(dt.timezone.utc)
    out: List[Tuple[str, str, str, List[str]]] = []

    def add(rule: str, value: str, ex: Optional[List[str]] = None, subject: str = "") -> None:
        out.append((rule, subject, value[:300], [e[:200] for e in (ex or [])][:MAX_EXAMPLES]))

    nodes = nodes_of(raw)
    with_svg = _STRIP.sub(" ", _COMMENT.sub(" ", raw))
    doc = _SVG.sub(" ", with_svg)
    hm = re.search(r"<body\b", doc, re.I)
    body = doc[hm.start():] if hm else doc
    visible = _norm(_text(body))
    meta: Dict[str, str] = {}
    props = set()
    for t in _META.finditer(doc):
        a = _attrs(t.group(0))
        key = (a.get("property") or a.get("name") or "").strip().lower()
        if key and key not in meta:
            meta[key] = " ".join((a.get("content") or "").split())
    for m in _ITEMPROP.finditer(doc):
        props.update(p.strip().lower() for p in m.group(1).split())

    f = facts if facts is not None else {}
    f["questions"] = sum(1 for m in _HEADING.finditer(body) if is_question(_text(m.group(2))))
    f["faq"] = sum(1 for n in nodes if "FAQPage" in _types(n))
    f["dates"] = sum(1 for n in nodes for p in DATE_PROPS if n.get(p) not in (None, ""))
    f["same_as"] = sum(1 for n in nodes if n.get("sameAs") is not None)
    f["body"] = 1 if hm and visible else 0
    f["fields"] = sum(1 for m in _FIELD.finditer(body) if not (m.group(1).lower() == "input" and (
        _attrs(m.group(0)).get("type") or "text").lower() in FIELD_SKIP))
    f["buttons"] = len(_BUTTON.findall(with_svg))
    questions = unanswered_questions(body)
    if questions:
        add("QUESTION_HEADING_NO_ANSWER", f"{len(questions)} question heading(s) with no answer before the next "
            f"heading: {questions[0][:120]!r}", questions)
    miss_q, miss_a = faq_not_visible(nodes, visible)
    if miss_q or miss_a:
        parts = ([f"{len(miss_q)} question(s) not on the page"] if miss_q else []) + \
                ([f"{len(miss_a)} answer(s) not on the page"] if miss_a else [])
        add("FAQ_SCHEMA_NOT_VISIBLE", "FAQPage structured data: " + ", ".join(parts) + f", e.g. {(miss_q + miss_a)[0][:100]!r}",
            miss_q + miss_a)

    arts = [n for n in nodes if ARTICLE_TYPES & set(_types(n))]
    f["article"] = 1 if arts or meta.get("og:type", "").lower() == "article" else 0
    if f["article"]:
        kind = (_types(arts[0]) or ["Article"])[0] if arts else "og:type article"
        author = (any(_has_name(n.get("author")) for n in arts) or bool(meta.get("author"))
                  or bool(meta.get("article:author")) or "author" in props
                  or any((_attrs(t.group(0)).get("rel") or "").lower().split().count("author")
                         for t in _LINKTAG.finditer(doc)))
        if not author:
            add("ARTICLE_AUTHOR_MISSING", f"{kind} with no author in its structured data, meta tags or page markup")
        dated = (any(n.get("datePublished") for n in arts) or bool(meta.get("article:published_time"))
                 or "datepublished" in props or bool(_TIME.search(body)))
        if not dated:
            add("ARTICLE_DATE_MISSING", f"{kind} with no publication date in its structured data, meta tags or page markup")

    for key, why in bad_dates(nodes, now):
        add("SCHEMA_DATE_INVALID", why, subject=key)
    for key, val in bad_same_as(nodes)[:10]:
        add("SCHEMA_SAMEAS_INVALID", f"{key} {val!r} is not a full http(s) address", subject=key)
    names = _site_names(nodes, meta.get("og:site_name", ""))
    f["names"] = len(names)
    mis = name_mismatch(names)
    if mis:
        add("ENTITY_NAME_MISMATCH", mis)

    if hm and visible and not _MAIN.search(doc):
        add("MAIN_LANDMARK_MISSING", "No <main> element or role=\"main\"")
    fields = unlabeled_fields(body)
    if fields:
        add("FORM_FIELD_NO_LABEL", f"{len(fields)} form field(s) with no label: {fields[0]}", fields)
    bh = re.search(r"<body\b", with_svg, re.I)
    buttons = unnamed_buttons(with_svg[bh.start():] if bh else with_svg)
    if buttons:
        add("BUTTON_NO_NAME", f"{len(buttons)} button(s) with no accessible name: {buttons[0]}", buttons)
    ruleset_page_checks.scan(raw, body, f, add, page_url=page_url, visible=visible, entities=entities)
    return out
