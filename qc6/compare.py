"""Two checks side by side, beyond pages added / gone (qc6.inventory.compare):

  measures   ~20 site-wide numbers for each check (status codes, indexability, titles, speed, weight, issues), with the
             change and whether it went the right way
  changes    pages in both checks whose title, description, H1, canonical, noindex, page type, words, depth, links in,
             weight or speed changed, and pages with new or fixed issues: a count for each, and the pages themselves
             (paged, searchable, CSV)
  rules      pages with each issue, before and after

Older checks may not have every fact (description text, H1 text, speed, weight were added later): a change is only
counted when both checks have the fact, and a measure one check lacks is shown as "—".
Both checks are finished, so the numbers can't change: they are cached.
"""
from __future__ import annotations

import asyncio
import csv
import io
from collections import OrderedDict
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from qc6.inventory import _cell

_OK = "BETWEEN 200 AND 299"


def _num(f: str, a: str) -> str:
    return f"({a}.facts->>'{f}')::float"


def _has(f: str) -> str:
    return f"o.facts ? '{f}' AND n.facts ? '{f}'"


def _noindex(a: str) -> str:
    return f"(coalesce({a}.facts->>'noindex', '0') IN ('1', 'true'))"


def _issues(run: str, a: str) -> str:
    return f"(SELECT count(DISTINCT f.fix_id) FROM findings f WHERE f.run_id = {run} AND f.page_url = {a}.url)"


# set difference (hashed) rather than a lookup per page: ~4x faster at 300K pages
_NEW_ISSUE = """n.url IN (SELECT page_url FROM (SELECT page_url, fix_id FROM findings WHERE run_id = $2
                                       EXCEPT SELECT page_url, fix_id FROM findings WHERE run_id = $1) d)"""
_FIXED_ISSUE = """n.url IN (SELECT page_url FROM (SELECT page_url, fix_id FROM findings WHERE run_id = $1
                                         EXCEPT SELECT page_url, fix_id FROM findings WHERE run_id = $2) d)"""

# kind -> (label, condition on o (before) / n (after), before value, after value)
KINDS: "OrderedDict[str, Tuple[str, str, str, str]]" = OrderedDict([
    ("status", ("Status code changed", "o.http_status IS DISTINCT FROM n.http_status", "o.http_status::text", "n.http_status::text")),
    ("title", ("Title changed", "coalesce(o.title, '') <> coalesce(n.title, '')", "o.title", "n.title")),
    ("description", ("Description changed", f"{_has('meta_description')} AND o.facts->>'meta_description' <> n.facts->>'meta_description'",
                     "o.facts->>'meta_description'", "n.facts->>'meta_description'")),
    ("h1", ("H1 changed", f"{_has('h1_text')} AND o.facts->>'h1_text' <> n.facts->>'h1_text'", "o.facts->>'h1_text'", "n.facts->>'h1_text'")),
    ("canonical", ("Canonical changed", "coalesce(o.facts->>'canonical_url', '') <> coalesce(n.facts->>'canonical_url', '')",
                   "o.facts->>'canonical_url'", "n.facts->>'canonical_url'")),
    ("noindex", ("Noindex added or removed", f"{_noindex('o')} <> {_noindex('n')}",
                 f"CASE WHEN {_noindex('o')} THEN 'noindex' ELSE 'no noindex tag' END",
                 f"CASE WHEN {_noindex('n')} THEN 'noindex' ELSE 'no noindex tag' END")),
    # the unified result (qc6.indexability); only when both checks recorded it
    ("indexability", ("Indexability changed", "o.indexability IS NOT NULL AND n.indexability IS NOT NULL "
                                             "AND (o.indexability, o.indexability_reason) IS DISTINCT FROM (n.indexability, n.indexability_reason)",
                      "o.indexability || ' (' || o.indexability_reason || ')'", "n.indexability || ' (' || n.indexability_reason || ')'")),
    ("crawlability", ("Crawlability changed", "o.crawlability IS NOT NULL AND n.crawlability IS NOT NULL "
                                             "AND o.crawlability IS DISTINCT FROM n.crawlability",
                      "o.crawlability", "n.crawlability")),
    ("template", ("Page type changed", "o.template_id IS DISTINCT FROM n.template_id",
                  "(SELECT name FROM templates WHERE id = o.template_id)", "(SELECT name FROM templates WHERE id = n.template_id)")),
    ("words", ("Words changed by 20%+", f"{_num('word_count', 'o')} > 0 AND {_num('word_count', 'n')} IS NOT NULL "
                                       f"AND abs({_num('word_count', 'n')} - {_num('word_count', 'o')}) >= greatest(50, 0.2 * {_num('word_count', 'o')})",
               "o.facts->>'word_count'", "n.facts->>'word_count'")),
    ("depth", ("Click depth changed", f"{_has('depth')} AND {_num('depth', 'o')} <> {_num('depth', 'n')}",
               "o.facts->>'depth'", "n.facts->>'depth'")),
    ("inlinks", ("Lost half its links in", f"{_num('inlinks', 'o')} >= 4 AND {_num('inlinks', 'n')} <= {_num('inlinks', 'o')} / 2",
                 "o.facts->>'inlinks'", "n.facts->>'inlinks'")),
    ("weight", ("Page weight changed by 20%+", f"{_has('page_bytes')} AND abs({_num('page_bytes', 'n')} - {_num('page_bytes', 'o')}) "
                                              f">= greatest(100000, 0.2 * {_num('page_bytes', 'o')})",
                "round(" + _num('page_bytes', 'o') + " / 1024)::text || ' KB'", "round(" + _num('page_bytes', 'n') + " / 1024)::text || ' KB'")),
    ("slower", ("Twice as slow (+500 ms)", f"{_has('response_ms')} AND {_num('response_ms', 'n')} >= 2 * {_num('response_ms', 'o')} "
                                          f"AND {_num('response_ms', 'n')} - {_num('response_ms', 'o')} >= 500",
                "(o.facts->>'response_ms') || ' ms'", "(n.facts->>'response_ms') || ' ms'")),
    ("new_issues", ("New issues", _NEW_ISSUE, _issues("$1", "o") + "::text", _issues("$2", "n") + "::text")),
    ("fixed_issues", ("Issues fixed", _FIXED_ISSUE, _issues("$1", "o") + "::text", _issues("$2", "n") + "::text")),
])
ONE_SIDE = OrderedDict([("added", "New pages"), ("removed", "Pages gone")])
LABELS = {**{k: v[0] for k, v in KINDS.items()}, **ONE_SIDE}

# (key, label, SQL over p, which way is better: "up", "down" or "")
MEASURES: List[Tuple[str, str, str, str]] = [
    ("pages", "Pages checked", "count(*)", ""),
    ("ok", "Pages answering 2xx", f"count(*) FILTER (WHERE p.http_status {_OK})", "up"),
    ("redirect", "Redirecting (3xx)", "count(*) FILTER (WHERE p.http_status BETWEEN 300 AND 399)", "down"),
    ("client_error", "Not found / 4xx", "count(*) FILTER (WHERE p.http_status BETWEEN 400 AND 499)", "down"),
    ("server_error", "Server errors / no answer", "count(*) FILTER (WHERE p.http_status >= 500 OR p.http_status IS NULL)", "down"),
    ("noindex", "Noindex pages", f"count(*) FILTER (WHERE {_noindex('p')})", ""),
    ("indexable", "Indexable pages", "count(*) FILTER (WHERE p.indexability = 'indexable')", ""),
    ("non_indexable", "Non-indexable pages", "count(*) FILTER (WHERE p.indexability = 'non_indexable')", ""),
    ("indexability_unknown", "Indexability unknown", "count(*) FILTER (WHERE p.indexability = 'unknown')", "down"),
    ("canonical_other", "Canonical points elsewhere",
     "count(*) FILTER (WHERE coalesce(p.facts->>'canonical_url', '') NOT IN ('', p.url, coalesce(p.final_url, p.url)))", ""),
    ("no_title", "Missing title", f"count(*) FILTER (WHERE p.http_status {_OK} AND coalesce(p.title, '') = '')", "down"),
    ("no_description", "Missing description",
     f"count(*) FILTER (WHERE p.http_status {_OK} AND {_num('meta_description_length', 'p')} = 0)", "down"),
    ("no_h1", "Missing H1", f"count(*) FILTER (WHERE p.http_status {_OK} AND {_num('h1_count', 'p')} = 0)", "down"),
    ("thin", "Thin pages (< 300 words)", f"count(*) FILTER (WHERE p.http_status {_OK} AND {_num('word_count', 'p')} < 300)", "down"),
    ("words", "Median words", f"percentile_cont(0.5) WITHIN GROUP (ORDER BY {_num('word_count', 'p')}) FILTER (WHERE p.http_status {_OK})", ""),
    ("deep", "Deeper than 3 clicks", f"count(*) FILTER (WHERE {_num('depth', 'p')} > 3)", "down"),
    ("orphans", "No links in (orphans)", f"count(*) FILTER (WHERE {_num('inlinks', 'p')} = 0)", "down"),
    ("response_ms", "Median response (ms)", f"percentile_cont(0.5) WITHIN GROUP (ORDER BY {_num('response_ms', 'p')})", "down"),
    ("slow", "Slower than 1 second", f"count(*) FILTER (WHERE {_num('response_ms', 'p')} > 1000)", "down"),
    ("page_kb", "Median page weight (KB)", f"percentile_cont(0.5) WITHIN GROUP (ORDER BY {_num('page_bytes', 'p')}) / 1024", "down"),
    ("js_kb", "Median JavaScript (KB)", f"percentile_cont(0.5) WITHIN GROUP (ORDER BY {_num('js_bytes', 'p')}) / 1024", "down"),
]
# measures that need a fact older checks may not have: count(*) FILTER would say 0, which isn't true
NEEDS = {"deep": "depth", "orphans": "inlinks", "response_ms": "response_ms", "slow": "response_ms", "page_kb": "page_bytes",
         "js_kb": "js_bytes", "no_description": "meta_description_length", "no_h1": "h1_count", "thin": "word_count"}

ISSUE_KINDS = ("new_issues", "fixed_issues")
_CACHE: "OrderedDict[Tuple[int, int], Dict[str, Any]]" = OrderedDict()


def _label(rule: str) -> str:
    return rule.replace("_", " ").capitalize()


async def details(pool, site_id: int, a: int, b: int) -> Dict[str, Any]:
    """measures, changes and rules for two finished checks (a older than b; checked by inventory.compare first)."""
    key = (a, b)
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return _CACHE[key]
    has = ", ".join(f"bool_or(p.facts ? '{f}') AS has_{f}" for f in sorted(set(NEEDS.values())))
    joined = [k for k in KINDS if k not in ISSUE_KINDS]
    conds = ", ".join(f"count(*) FILTER (WHERE {KINDS[k][1]}) AS {k}" for k in joined)

    async def q(fn, sql, *args):
        async with pool.acquire() as conn:
            return await getattr(conn, fn)(sql, *args)
    # independent queries side by side: at 300K pages a check, each takes 0.2-2 s
    m_rows, i_rows, i_pages, ch, one, diff, rr = await asyncio.gather(
        q("fetch", f"SELECT p.run_id, {', '.join(f'{sql} AS {k}' for k, _, sql, _ in MEASURES)}, {has} "
                   "FROM pages p WHERE p.run_id = ANY($1::bigint[]) GROUP BY p.run_id", [a, b]),
        q("fetch", """SELECT run_id, count(*) AS findings, count(DISTINCT fix_id) AS issues FROM findings
                      WHERE run_id = ANY($1::bigint[]) GROUP BY run_id""", [a, b]),
        q("fetch", """SELECT run_id, count(*) AS pages_with_issues FROM (SELECT DISTINCT run_id, page_url FROM findings
                      WHERE run_id = ANY($1::bigint[])) x GROUP BY run_id""", [a, b]),
        q("fetchrow", f"SELECT {conds} FROM pages n JOIN pages o ON o.run_id = $1 AND o.url = n.url WHERE n.run_id = $2", a, b),
        q("fetchrow", """SELECT
            (SELECT count(*) FROM pages n WHERE n.run_id = $2 AND NOT EXISTS (SELECT 1 FROM pages o WHERE o.run_id = $1 AND o.url = n.url)) AS added,
            (SELECT count(*) FROM pages o WHERE o.run_id = $1 AND NOT EXISTS (SELECT 1 FROM pages n WHERE n.run_id = $2 AND n.url = o.url)) AS removed""", a, b),
        q("fetchrow", """WITH an AS (SELECT page_url, fix_id FROM findings WHERE run_id = $2 EXCEPT SELECT page_url, fix_id FROM findings WHERE run_id = $1),
                              bo AS (SELECT page_url, fix_id FROM findings WHERE run_id = $1 EXCEPT SELECT page_url, fix_id FROM findings WHERE run_id = $2)
                         -- pages in both checks, the same set the page list shows (a finding can sit on an address that
                         -- isn't a checked page, e.g. a linked page missing from the sitemap)
                         SELECT (SELECT count(DISTINCT an.page_url) FROM an JOIN pages o ON o.run_id = $1 AND o.url = an.page_url
                                   JOIN pages n ON n.run_id = $2 AND n.url = an.page_url) AS new_issues,
                                (SELECT count(DISTINCT bo.page_url) FROM bo JOIN pages n ON n.run_id = $2 AND n.url = bo.page_url
                                   JOIN pages o ON o.run_id = $1 AND o.url = bo.page_url) AS fixed_issues""", a, b),
        q("fetch", """SELECT d.rule, min(d.severity) AS severity, count(*) FILTER (WHERE d.r = $2) AS before, count(*) FILTER (WHERE d.r = $3) AS after
                      FROM (SELECT fd.run_id AS r, x.rule, fd.page_url, min(x.severity) AS severity FROM findings fd JOIN fixes x ON x.id = fd.fix_id
                            WHERE x.site_id = $1 AND fd.run_id IN ($2, $3) GROUP BY 1, 2, 3) d GROUP BY d.rule""", site_id, a, b))
    rows = {r["run_id"]: dict(r) for r in m_rows}
    iss = {r["run_id"]: dict(r) for r in i_rows}
    for r in i_pages:
        iss.setdefault(r["run_id"], {})["pages_with_issues"] = r["pages_with_issues"]

    def val(run: int, k: str) -> Optional[float]:
        r = rows.get(run) or {}
        if k in NEEDS and not r.get("has_" + NEEDS[k]):
            return None
        v = r.get(k) if k in r else (iss.get(run) or {}).get(k, 0 if run in rows else None)
        return None if v is None else round(float(v), 1)
    measures = []
    for k, label, _, better in MEASURES + [("issues", "Different issues", "", "down"),
                                           ("pages_with_issues", "Pages with issues", "", "down"),
                                           ("findings", "Issue rows (page × issue)", "", "down")]:
        before, after = val(a, k), val(b, k)
        change = None if before is None or after is None else round(after - before, 1)
        good = None if not change or not better else (change > 0) == (better == "up")
        measures.append({"key": k, "label": label, "before": before, "after": after, "change": change, "better": better, "good": good})

    changes = [{"kind": k, "label": LABELS[k], "pages": int(one[k])} for k in ONE_SIDE] + \
              [{"kind": k, "label": LABELS[k], "pages": int(diff[k] if k in ISSUE_KINDS else ch[k])} for k in KINDS]

    sev = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    rules = sorted(({"rule": r["rule"], "label": _label(r["rule"]), "severity": r["severity"], "before": r["before"], "after": r["after"],
                     "change": r["after"] - r["before"]} for r in rr),
                   key=lambda r: (-abs(r["change"]), sev.get(r["severity"], 9), r["rule"]))
    out = {"measures": measures, "changes": changes, "rules": rules}
    _CACHE[key] = out
    while len(_CACHE) > 32:
        _CACHE.popitem(last=False)
    return out


def _sql(kind: str, q: str, args: List[Any]) -> str:
    """Rows: url, before, after. args starts as [a, b]."""
    where = ""
    if q:
        args.append(q[:300])
        where = f" AND {{t}}.url ILIKE '%' || ${len(args)} || '%'"
    if kind == "added":
        return ("SELECT n.url, NULL::text AS before, n.http_status::text AS after FROM pages n WHERE n.run_id = $2 "
                "AND NOT EXISTS (SELECT 1 FROM pages o WHERE o.run_id = $1 AND o.url = n.url)" + where.format(t="n"))
    if kind == "removed":
        return ("SELECT o.url, o.http_status::text AS before, NULL::text AS after FROM pages o WHERE o.run_id = $1 "
                "AND NOT EXISTS (SELECT 1 FROM pages n WHERE n.run_id = $2 AND n.url = o.url)" + where.format(t="o"))
    _, cond, before, after = KINDS[kind]
    return (f"SELECT n.url, {before} AS before, {after} AS after FROM pages n JOIN pages o ON o.run_id = $1 AND o.url = n.url "
            f"WHERE n.run_id = $2 AND {cond}" + where.format(t="n"))


async def pages(pool, a: int, b: int, kind: str, q: str = "", limit: int = 100, offset: int = 0) -> Dict[str, Any]:
    if kind not in LABELS:
        raise ValueError(f"Unknown change: {kind}")
    args: List[Any] = [a, b]
    sql = _sql(kind, q, args)
    total = await pool.fetchval(f"SELECT count(*) FROM ({sql}) x", *args)
    rows = await pool.fetch(f"{sql} ORDER BY 1 LIMIT {int(limit)} OFFSET {int(offset)}", *args)
    items = [dict(r) for r in rows]
    if kind in ("new_issues", "fixed_issues") and items:      # which issues, for the rows on screen
        run_new, run_old = (b, a) if kind == "new_issues" else (a, b)
        names: Dict[str, List[str]] = {}
        for r in await pool.fetch(
                """SELECT f.page_url, x.rule FROM findings f JOIN fixes x ON x.id = f.fix_id
                   WHERE f.run_id = $1 AND f.page_url = ANY($3::text[]) AND NOT EXISTS
                     (SELECT 1 FROM findings g WHERE g.run_id = $2 AND g.page_url = f.page_url AND g.fix_id = f.fix_id)
                   GROUP BY 1, 2 ORDER BY 1, 2""", run_new, run_old, [r["url"] for r in items]):
            names.setdefault(r["page_url"], []).append(_label(r["rule"]))
        for r in items:
            r["detail"] = ", ".join(names.get(r["url"], []))
    return {"kind": kind, "label": LABELS[kind], "total": total, "pages": items}


async def csv_rows(pool, a: int, b: int, kind: str, q: str = "") -> AsyncIterator[str]:
    if kind not in LABELS:
        raise ValueError(f"Unknown change: {kind}")
    args: List[Any] = [a, b]
    sql = _sql(kind, q, args)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["url", "change", f"check {a}", f"check {b}"])
    yield buf.getvalue()
    async with pool.acquire() as conn:
        async with conn.transaction():
            n = 0
            buf.seek(0); buf.truncate()
            async for r in conn.cursor(f"{sql} ORDER BY 1", *args, prefetch=2000):
                w.writerow([_cell(r["url"]), LABELS[kind], _cell(r["before"]), _cell(r["after"])])
                n += 1
                if n % 2000 == 0:
                    yield buf.getvalue()
                    buf.seek(0); buf.truncate()
            yield buf.getvalue()
