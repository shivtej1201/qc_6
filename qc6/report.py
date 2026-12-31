"""Executive summary report (CrawlPulse FEAT-18-02): one self-contained HTML page, printed to PDF by the same local
Chromium QC already uses. No external services; no scripts in the page; the browser may not load anything.

Contents: health score with its formula, area scores with their stored weights, problems by severity (problems,
distinct URLs, pages counted for the score), recommendations by rule, the ten fixes that matter most, history and trend
(scores of different formulas never compared), the pages worth working on first, indexability, page types, real-browser
visits and journeys. Every number comes from QC's own data and says what it is based on. The look, fonts, running
header and footer are shared with the SEO reports (qc6.pdf_style, Phase 3.2).
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from qc6 import fix_counts
from qc6 import pdf_style as ST
from qc6.domain import score as SC

SEV_ORDER = ST.SEV_ORDER
SEV_COLOR = ST.SEV_COLOR
_pdf_lock = asyncio.Semaphore(2)               # at most two PDFs rendering at once per API process


def _crawlability_line(ix: Dict[str, Any], n) -> str:
    """Crawlability is reported apart from indexability: robots.txt stops crawling, not indexing."""
    bc = ix.get("by_crawlability") or {}
    if not any(bc.get(k) for k in ("crawled", "robots_blocked", "fetch_failed", "pending")):
        return ""
    return ("<p class='muted'>Crawlability: "
            f"{n(bc.get('crawled', 0))} crawled, {n(bc.get('robots_blocked', 0))} blocked by robots.txt "
            f"(indexability unknown), {n(bc.get('fetch_failed', 0))} fetch failed, {n(bc.get('pending', 0))} not fetched yet.</p>")


e = ST.e
n = ST.n


def _span(ttv: Dict[str, Any]) -> str:
    h = (ttv.get("median_hours") or {}).get("all")
    if h is None:
        h = (ttv.get("median_days") or {}).get("all", 0) * 24
    if h < 1:
        return "under an hour"
    return f"{round(h)} hours" if h < 48 else f"{round(h / 24)} days"


async def gather(pool, site: Dict[str, Any], run_id: Optional[int] = None) -> Dict[str, Any]:
    """Everything the report shows, anchored to one whole-site check (Phase 3.2). run_id None: the latest completed
    check, with the site's fixes as they are now (owners, statuses). run_id given: that check as it was (its score,
    its explanation, the problems seen in it, its pages), so a report for check N still shows check N after check N+1;
    blocks that only exist as current state (owners, time to confirm, page types, journeys) are left out."""
    from qc6.insights import headlines, site_insights
    from qc6.inventory import compare, previous_check
    from qc6.opportunity import explain, page_opportunities
    from qc6 import indexability
    ins = await site_insights(pool, site["id"], 12, upto=run_id)
    anchor = ins["last_run_id"]
    historical = run_id is not None
    if historical and anchor != run_id:
        raise ValueError("not a completed whole-site check of this site")
    cmp = None
    prev = await previous_check(pool, site["id"], anchor) if anchor else None
    if prev:
        cmp = await compare(pool, site["id"], prev, anchor, sample=5)
    has_pages = bool(anchor) and bool(await pool.fetchval("SELECT EXISTS (SELECT 1 FROM pages WHERE run_id = $1)", anchor))
    opps = (await page_opportunities(pool, site["id"], anchor, with_reasons=0)) if has_pages else None
    if opps:
        opps["pages"] = explain(opps, [p for p in opps["pages"] if p["bucket"] != "monitor"][:8])
    if historical:                      # the problems seen in that check, with the pages they were seen on in it
        fixes = await pool.fetch("""SELECT f.id, COALESCE(fc.title, f.title) AS title, f.severity,
                                           count(DISTINCT fd.page_url) AS pages_affected, NULL AS status,
                                           NULL AS owner, COALESCE(fc.texts, f.texts)->>'fix' AS how
                                    FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                                    LEFT JOIN fix_counts fc ON fc.run_id = fd.run_id AND fc.fix_id = f.id   -- that check's wording
                                    WHERE fd.run_id = $1
                                    GROUP BY f.id, fc.title, fc.texts ORDER BY CASE f.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1
                                             WHEN 'medium' THEN 2 ELSE 3 END, 3 DESC, f.id""", anchor)
        # Phase 3.4: this check's own count records; a check before 3.4 keeps the pages it was seen on (not recorded)
        got = await fix_counts.lookup(pool, [(anchor, r["id"]) for r in fixes])
        fixes = [{**dict(r), "counts": fix_counts.public(got[(anchor, r["id"])]),
                  "counts_status": fix_counts.status(got[(anchor, r["id"])])} for r in fixes]
        for r in fixes:
            if r["counts"] is not None:
                r["pages_affected"] = r["counts"]["pages_counted"]
        fixes.sort(key=lambda r: (SEV_ORDER.index(r["severity"]) if r["severity"] in SEV_ORDER else 4, -int(r["pages_affected"] or 0), r["id"]))
        sev = {x: {"open": 0, "pages": 0} for x in ("critical", "high", "medium", "low")}
        for r in fixes:
            if r["severity"] in sev:
                sev[r["severity"]]["open"] += 1
                sev[r["severity"]]["pages"] += int(r["pages_affected"] or 0)
        ins["backlog"] = {"by_severity": [{"severity": k, **v} for k, v in sev.items()], "by_status": {}, "unowned": None,
                          "basis": f"problems seen in check #{anchor}"}
        ins["headlines"] = headlines(ins)
        fixes = fixes[:10]
    else:
        fixes = await pool.fetch("""SELECT f.id, f.last_seen_run, f.title, f.severity, f.pages_affected, f.status, m.name AS owner,
                                           f.texts->>'fix' AS how
                                    FROM fixes f LEFT JOIN members m ON m.id = f.owner_id
                                    WHERE f.site_id = $1 AND f.status IN ('open', 'in_progress', 'fixed_pending_check')
                                    ORDER BY CASE f.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,
                                             f.pages_affected DESC LIMIT 10""", site["id"])
        got = await fix_counts.lookup(pool, [(r["last_seen_run"], r["id"]) for r in fixes])
        fixes = [{**dict(r), "counts": fix_counts.public(got[(r["last_seen_run"], r["id"])]),
                  "counts_status": fix_counts.status(got[(r["last_seen_run"], r["id"])])} for r in fixes]
    run = await pool.fetchrow("SELECT id, kind, started_at, finished_at, summary FROM runs WHERE id = $1", anchor) if anchor else None
    ix = await indexability.summary(pool, anchor) if has_pages else None
    pts = ins["score"]["points"]
    snap = pts[-1] if pts and pts[-1]["run_id"] == anchor else None      # the score shown is this check's, or none
    # Phase 3.2: the check's problems by severity and by rule, with DISTINCT pages (the backlog's "pages" add up per
    # problem: the pages counted for the score); for the latest view, the problems still open
    probs = (await check_problems(pool, anchor, None if historical else OPEN_LIKE)) if has_pages else None
    hist = await _history(pool, site["id"], anchor, prev, snap) if anchor else None
    pages_total = (await pool.fetchval("SELECT count(*) FROM pages WHERE run_id = $1", anchor)) if has_pages else 0
    return {"site": site, "insights": ins, "compare": cmp, "opps": opps, "fixes": [dict(r) for r in fixes],
            "run": dict(run) if run else None, "indexability": ix, "historical": historical, "snapshot": snap,
            "explain": ins["score"].get("explain") if snap else None, "problems": probs, "history": hist,
            "pages_total": pages_total}


OPEN_LIKE = ["open", "in_progress", "fixed_pending_check"]


async def check_problems(pool, run_id: int, statuses: Optional[List[str]] = None,
                         exclude: Optional[List[int]] = None, examples: int = 1) -> Dict[str, Any]:
    """The problems seen in one check (findings of that check), by severity and by rule (Phase 3.2).

    problems = fixes seen; pages = DISTINCT URLs listed with such a problem (a URL can be a crawled page or one the
    check knows of without crawling it, e.g. NOT_IN_SITEMAP on a linked hub). pages_any_crawled: how many of the check's
    own pages have at least one. A fix whose count record says it lists only some of its pages (examples_stored <
    pages_found) makes these numbers lower bounds: `capped`.
    statuses: only fixes in these states (the latest view: still open). exclude: fix ids left out (the SEO report's own
    problems, so the technical report can list the rest). Titles are that check's wording (fix_counts.title, 033)."""
    st, ex = statuses, exclude or []
    fixes = await pool.fetch("""
        WITH seen AS (SELECT fix_id FROM findings WHERE run_id = $1 GROUP BY fix_id)
        SELECT f.id, f.rule, f.severity, f.dimension, COALESCE(c.title, f.title) AS title, COALESCE(c.texts, f.texts)->>'fix' AS how,
               COALESCE(c.pages_counted, f.pages_affected) AS pages, COALESCE(c.examples_stored < c.pages_found, false) AS capped
        FROM seen JOIN fixes f ON f.id = seen.fix_id
        LEFT JOIN fix_counts c ON c.run_id = $1 AND c.fix_id = f.id
        WHERE ($2::text[] IS NULL OR f.status = ANY($2)) AND NOT (f.id = ANY($3::bigint[]))""", run_id, st, ex)
    # distinct URLs by (rule, severity), by severity, overall, and overall among the check's crawled pages: one scan of
    # the check's findings, de-duplicated by hash (count(DISTINCT) over GROUPING SETS sorted 157K rows three times at 10K)
    distinct = await pool.fetch("""
        WITH x AS MATERIALIZED (
            SELECT f.severity, f.rule, fd.page_url FROM findings fd JOIN fixes f ON f.id = fd.fix_id
            WHERE fd.run_id = $1 AND ($2::text[] IS NULL OR f.status = ANY($2)) AND NOT (f.id = ANY($3::bigint[])))
        SELECT 'r' AS k, rule, severity, count(*) AS pages FROM (SELECT DISTINCT rule, severity, page_url FROM x) a GROUP BY rule, severity
        UNION ALL SELECT 's', NULL, severity, count(*) FROM (SELECT DISTINCT severity, page_url FROM x) b GROUP BY severity
        UNION ALL SELECT 'a', NULL, NULL, count(*) FROM (SELECT DISTINCT page_url FROM x) c
        UNION ALL SELECT 'c', NULL, NULL, count(*) FROM (SELECT DISTINCT page_url FROM x) d
                  WHERE EXISTS (SELECT 1 FROM pages p WHERE p.run_id = $1 AND p.url = d.page_url)""", run_id, st, ex)
    sev_pages = {r["severity"]: r["pages"] for r in distinct if r["k"] == "s"}
    rule_pages = {(r["rule"], r["severity"]): r["pages"] for r in distinct if r["k"] == "r"}
    any_pages = next((r["pages"] for r in distinct if r["k"] == "a"), 0)
    crawled = next((r["pages"] for r in distinct if r["k"] == "c"), 0)
    by_sev = {s: {"problems": 0, "pages": sev_pages.get(s, 0), "capped": False, "pages_counted": 0} for s in SEV_ORDER}
    groups: Dict[tuple, Dict[str, Any]] = {}
    for f in fixes:
        x = by_sev.get(f["severity"])
        if x is not None:                       # the four severities; anything else is grouped but not counted here
            x["problems"] += 1
            x["pages_counted"] += int(f["pages"] or 0)
            x["capped"] = x["capped"] or f["capped"]
        g = groups.setdefault((f["rule"], f["severity"]), {"rule": f["rule"], "severity": f["severity"], "dimension": f["dimension"],
                                                           "problems": 0, "pages": rule_pages.get((f["rule"], f["severity"]), 0),
                                                           "capped": False, "top": None})
        g["problems"] += 1
        g["capped"] = g["capped"] or f["capped"]
        if g["top"] is None or (int(f["pages"] or 0), -f["id"]) > (int(g["top"]["pages"] or 0), -g["top"]["id"]):
            g["top"] = f
    out = sorted(groups.values(), key=lambda g: (SEV_ORDER.index(g["severity"]) if g["severity"] in SEV_ORDER else 4,
                                                 -g["pages"], -g["problems"], g["rule"]))
    tops = [g["top"]["id"] for g in out]
    ex_rows = await pool.fetch("""SELECT fix_id, page_url, detail FROM (
                                     SELECT fix_id, page_url, coalesce(evidence->>'detail', evidence->>'explanation', '') AS detail,
                                            row_number() OVER (PARTITION BY fix_id ORDER BY page_url) AS k
                                     FROM findings WHERE run_id = $1 AND fix_id = ANY($2::bigint[])) x
                                  WHERE k <= $3 ORDER BY fix_id, page_url""", run_id, tops, examples) if tops else []
    eg: Dict[int, List[Dict[str, Any]]] = {}
    for r in ex_rows:
        eg.setdefault(r["fix_id"], []).append({"page_url": r["page_url"], "detail": str(r["detail"] or "")[:300]})
    for g in out:
        t = g.pop("top")
        g.update({"title": t["title"], "how": t["how"] or "", "fix_id": t["id"], "examples": eg.get(t["id"], [])})
    return {"by_severity": by_sev, "pages_any": any_pages, "pages_any_crawled": int(crawled or 0), "capped": any(f["capped"] for f in fixes), "groups": out,
            "problems": len(fixes)}


async def _history(pool, site_id: int, anchor: int, prev: Optional[int], snap: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """This check against the previous whole-site check: both scores and their formulas, and the problems seen in each.
    Scores are compared only when both were made with the same formula (Phase 3.2)."""
    if not prev:
        return None
    p = await pool.fetchrow("""SELECT score, formula, dimensions FROM score_snapshots WHERE run_id = $1
                               ORDER BY id DESC LIMIT 1""", prev)
    counts = await pool.fetchrow("""SELECT (SELECT count(DISTINCT fix_id) FROM findings WHERE run_id = $1) AS a,
                                          (SELECT count(DISTINCT fix_id) FROM findings WHERE run_id = $2) AS b""", prev, anchor)
    same = bool(p and snap and p["formula"] == snap.get("formula") and p["score"] is not None and snap.get("score") is not None)
    return {"prev": prev, "prev_score": p["score"] if p else None, "prev_formula": p["formula"] if p else None,
            "prev_dimensions": (p["dimensions"] if p else None) or {},
            "score": snap.get("score") if snap else None, "formula": snap.get("formula") if snap else None,
            "comparable": same, "diff": round(snap["score"] - p["score"], 1) if same else None,
            "problems_before": counts["a"], "problems_now": counts["b"]}


def _method_word(f: Dict[str, Any]) -> str:
    c = fix_counts.of(f)
    return c["count_method"] if isinstance(c, dict) else fix_counts.unrecorded_label(c)


def _pages_note(d: Dict[str, Any]) -> str:
    """What the 'pages' numbers in this report are (Phase 3.4)."""
    fx = d.get("fixes") or []
    labels = sorted({fix_counts.unrecorded_label(f.get("counts_status")) for f in fx if f.get("counts") is None})
    if fx and all(f.get("counts") is None for f in fx):
        base = ("Pages = pages the problem was seen on in this check" if d.get("historical") else "Pages = pages affected")
        return f"{base}. " + "; ".join(labels) + "."
    note = "Pages = pages counted for the score" + (" in this check" if d.get("historical") else "")
    if any((f.get("counts") or {}).get("count_method") == "projected" for f in fx):
        note += "; some are projected from the pages checked to every page of their template"
    for lab in labels:
        note += f"; where marked, {lab[0].lower() + lab[1:]}"
    return note + "."


def _explain_basis(t: Dict[str, Any]) -> str:
    """Phase 3.4: how a named fix's pages were counted, after 'X of Y pages'."""
    if not t.get("fix_id"):
        return ""
    c = fix_counts.of(t)
    if not isinstance(c, dict):
        return f"; {fix_counts.unrecorded_label(c)}"
    if c["count_method"] == "projected":
        chk = c["pages_checked"]
        return f"; projected from {n(c['pages_found'])}" + (f" of {n(chk)} checked" if chk is not None else "")
    return "; measured"


def _explain_html(d: Dict[str, Any]) -> str:
    """Why the score is what it is: per area, the points the costliest fixes cost (stored with the snapshot)."""
    if not d.get("snapshot"):
        return ""
    ex = d.get("explain")
    if not ex or not ex.get("dimensions"):
        return ("<section><h2>What the score is made of</h2><p class='muted'>The breakdown wasn't stored for this check "
                "(made before QC kept it); the next check will have it.</p></section>")
    total = ex.get("pages_total")
    rows = []
    for dim, x in ex["dimensions"].items():
        lost = x["points_lost"]
        rows.append(f"<tr><td style='white-space:nowrap'><b>{e(dim.title())}</b> <span class='muted'>{round(x['weight'] * 100)}%</span></td>"
                    f"<td class='num'><b>{n(x['score'])}</b></td><td class='muted'>"
                    + ("nothing open counts here" if not x["fixes"] else
                       f"{n(round(lost, 1))} points lost to {n(x['fixes'])} open fix{'' if x['fixes'] == 1 else 'es'}"
                       + (" (floored at 0)" if x.get("capped") else "") + ": "
                       + "; ".join(f"{e(t['title'] or t['rule'])} ({e(t['severity'])}, {n(t['pages_affected'])} of {n(total)} pages"
                                   f"{_explain_basis(t)}) "
                                   f"&minus;{n(round(t['points'], 1))}" for t in x["top"])
                       + (f"; {n(x['other']['fixes'])} more &minus;{n(round(x['other']['points'], 1))}" if x["other"]["fixes"] else ""))
                    + "</td></tr>")
    return ("<section><h2>What the score is made of</h2><table class='grid'><tr><th>Area</th><th class='num'>Score</th>"
            "<th>Why</th></tr>" + "".join(rows) + "</table><p class='muted'>Each area starts at 100 and loses 100 &times; "
            "severity weight &times; share of pages for every open fix in it. The health score is the weighted mean of "
            "the areas.</p></section>")


def _trend_html(points: List[Dict[str, Any]]) -> str:
    """Health score over the checks: a line on a fixed 0-100 scale, broken where the formula changes (scores made with
    different weights are never joined), every value labelled, and the same numbers as a table (Phase 3.2)."""
    pts = [p for p in points if p.get("score") is not None]
    if len(pts) < 2:
        return "<p class='muted'>The trend appears after the second scored check.</p>"
    w, h, l, r, t, b = 500, 130, 30, 14, 10, 22
    xs = [l + i * (w - l - r) / (len(pts) - 1) for i in range(len(pts))]
    y = lambda v: t + (100 - float(v)) / 100 * (h - t - b)
    grid = "".join(f"<line x1='{l}' x2='{w - r}' y1='{y(v):.1f}' y2='{y(v):.1f}' stroke='{ST.LINE}'/>"
                   f"<text x='{l - 4}' y='{y(v) + 3:.1f}' font-size='8' fill='{ST.INK_3}' text-anchor='end'>{v}</text>"
                   for v in (0, 50, 100))
    segs, cur, marks = [], [], ""
    for i, p in enumerate(pts):
        if cur and p.get("formula") != pts[i - 1].get("formula"):
            segs.append(cur)
            cur = []
            xm = (xs[i - 1] + xs[i]) / 2
            marks += (f"<line x1='{xm:.1f}' x2='{xm:.1f}' y1='{t}' y2='{h - b}' stroke='{ST.INK_3}' stroke-dasharray='3 3'/>"
                      f"<text x='{xm + 3:.1f}' y='{t + 8}' font-size='7.5' fill='{ST.INK_3}'>formula changed</text>")
        cur.append(i)
    segs.append(cur)
    lines = "".join("<path d='" + " ".join(f"{'M' if k == 0 else 'L'}{xs[i]:.1f} {y(pts[i]['score']):.1f}" for k, i in enumerate(sg))
                    + f"' fill='none' stroke='{ST.BRAND}' stroke-width='2'/>" for sg in segs if len(sg) > 1)
    dots = "".join(f"<circle cx='{xs[i]:.1f}' cy='{y(p['score']):.1f}' r='3' fill='{ST.BRAND}'/>"
                   f"<text x='{xs[i]:.1f}' y='{y(p['score']) - 6:.1f}' font-size='8' text-anchor='middle'>{round(p['score'])}</text>"
                   for i, p in enumerate(pts))
    ends = (f"<text x='{xs[0]:.1f}' y='{h - 6}' font-size='8' fill='{ST.INK_3}' text-anchor='start'>#{e(pts[0]['run_id'])}</text>"
            f"<text x='{xs[-1]:.1f}' y='{h - 6}' font-size='8' fill='{ST.INK_3}' text-anchor='end'>#{e(pts[-1]['run_id'])}</text>")
    svg = (f"<svg viewBox='0 0 {w} {h}' width='100%' role='img' aria-label='Health score of the last {len(pts)} checks, "
           f"0 to 100'>{grid}{marks}{lines}{dots}{ends}</svg>")
    rows = "".join(f"<tr><td>#{e(p['run_id'])}</td><td>{ST.when(p.get('at'))}</td><td class='num'>{n(p['score'])}</td>"
                   f"<td class='code'>{e(p.get('formula'))}</td></tr>" for p in pts)
    note = ("" if len({p.get('formula') for p in pts}) == 1 else
            "<p class='note'>The formula changed between these checks; scores made with different formulas are not joined "
            "or compared.</p>")
    return (svg + note + "<table class='grid' aria-label='Health score by check'><thead><tr><th>Check</th><th>Scored</th>"
            "<th class='num'>Score</th><th>Formula</th></tr></thead><tbody>" + rows + "</tbody></table>")


def _cover(d: Dict[str, Any]) -> str:
    s, run, snap = d["site"], d["run"], d.get("snapshot")
    score = snap["score"] if snap else None
    hist = d.get("historical")
    meta = [("Website", e(s.get("base_url"))),
            ("Check", (f"#{e(run['id'])}, {ST.kind_word(run.get('kind'))}" if run else "—")),
            ("Started", ST.when(run.get("started_at")) if run else "—"), ("Finished", ST.when(run.get("finished_at")) if run else "—"),
            ("Report made", ST.now()),
            ("Score formula", e(snap["formula"]) if snap else "this check has no health score"),
            ("Shows", "the site as it was at that check, not as it is now" if hist else
             "the latest check, with the fixes' owners and states as they are today")]
    return (f"<header class='cover'><div class='who'><p class='kicker'>Site quality report</p><h1>{e(s['name'])}</h1>"
            "<dl class='meta'>" + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in meta) + "</dl>"
            + ("<p class='sub'>This report shows the site as it was at that check, not as it is now.</p>" if hist else "")
            + f"</div><div class='score'><b>{round(score) if score is not None else '—'}</b><span>health out of 100</span>"
            + (f"<small>{e(snap['formula'])}</small>" if snap else "") + "</div></header>")


def _areas_html(d: Dict[str, Any]) -> str:
    """The five areas of the stored snapshot, with the weights that snapshot was made with (never recomputed)."""
    snap = d.get("snapshot")
    if not snap:
        return ""
    dims = snap.get("dimensions") or {}
    ex = (d.get("explain") or {}).get("dimensions") or {}
    weights = {k: v.get("weight") for k, v in ex.items()}
    if not weights and snap.get("formula") == SC.FORMULA:          # snapshots before 031: the current formula's weights
        weights = dict(SC.WEIGHTS)
    order = sorted(dims, key=lambda k: (-(weights.get(k) or 0), k))
    rows = "".join(f"<tr><td>{e(k.title())}</td><td class='num'>{(str(round(weights[k] * 100)) + '%') if weights.get(k) is not None else '—'}</td>"
                   f"<td class='num'><b>{n(dims[k])}</b></td><td style='width:45%'>{ST.bar(dims[k])}</td></tr>" for k in order)
    return ("<table class='grid' aria-label='Area scores'><thead><tr><th>Area</th><th class='num'>Weight</th><th class='num'>Score</th>"
            "<th>0 to 100</th></tr></thead><tbody>" + rows + "</tbody></table>")


def _severity_html(d: Dict[str, Any]) -> str:
    """Problems by severity: how many problems, how many DISTINCT pages have one, and the pages counted for the score
    (which add up per problem, so they can exceed the site's page count). Three different numbers, each labelled."""
    ins, run, hist = d["insights"], d["run"], d.get("historical")
    sev = {x["severity"]: x for x in ins["backlog"]["by_severity"]}
    pr = d.get("problems") or {}
    bs = pr.get("by_severity") or {}
    top = max([sev.get(k, {}).get("open", 0) for k in SEV_ORDER] + [1])
    rows = []
    for k in SEV_ORDER:
        x, y = sev.get(k, {}), bs.get(k)
        distinct = "—" if y is None else ST.at_least(y["pages"], y["capped"])
        rows.append(f"<tr><td class='sev' style='color:{SEV_COLOR[k]}'>{k.title()}</td><td class='num'><b>{n(x.get('open', 0))}</b></td>"
                    f"<td style='width:22%'>{ST.bar(x.get('open', 0), top, SEV_COLOR[k])}</td>"
                    f"<td class='num'>{distinct}</td><td class='num muted'>{n(x.get('pages', 0))}</td></tr>")
    head = (f"Problems seen in check #{e(run['id'])}" if hist and run else "Open fixes")
    total = d.get("pages_total") or 0
    any_line = ""
    if pr and run and total:
        extra_urls = int(pr.get("pages_any") or 0) - int(pr.get("pages_any_crawled") or 0)
        any_line = (f"<p class='note'><b>{n(pr.get('pages_any_crawled'))} of {n(total)}</b> pages of check #{e(run['id'])} have at least "
                    f"one {'problem' if hist else 'open problem'}"
                    + (f"; the problems also list {n(extra_urls)} other URL{'' if extra_urls == 1 else 's'} the check knows of "
                       "but didn't crawl as pages" if extra_urls > 0 else "") + ".</p>")
    return (f"<section class='keep'><h2>{head}</h2><table class='grid' aria-label='Problems by severity'><thead><tr><th>Severity</th>"
            "<th class='num'>Problems</th><th></th><th class='num'>Distinct URLs</th><th class='num'>Pages counted for the score</th>"
            "</tr></thead><tbody>" + "".join(rows) + "</tbody></table>" + any_line
            + "<p class='note'>Problems: how many problems (fixes) of that severity. Distinct URLs: URLs listed with at least "
            "one of them, each URL once (\"at least\" where a problem lists only examples of its pages). Pages counted for the "
            "score: each problem's pages added up, so a page counts once per problem and the total can exceed the site's pages. "
            + _pages_note(d) + " "
            + ("" if hist else
               f"{n(ins['backlog']['unowned'])} open fixes have no owner. "
               + (f"Median time to confirm a fix: {_span(ins['time_to_verify'])}." if ins["time_to_verify"]["count"] else ""))
            + "</p></section>")


def _recs_html(d: Dict[str, Any], limit: int = 8) -> str:
    """Recommendations: the problems grouped by rule, worst first; each with the problem's own fix text, how many
    problems and distinct pages, and one example page. Nothing is written that the problems don't say themselves."""
    pr = d.get("problems") or {}
    gs = pr.get("groups") or []
    if not gs:
        return ""
    items = []
    for g in gs[:limit]:
        more = g["problems"] - 1
        ex = g["examples"][0]["page_url"] if g.get("examples") else None
        items.append(f"<li><b>{e(g['how'] or g['title'])}</b><br><span class='muted'>"
                     f"<span class='sev' style='color:{SEV_COLOR.get(g['severity'], ST.INK)}'>{e(g['severity'].title())}</span> · "
                     f"{e(g['title'])}" + (f" and {n(more)} more problem{'' if more == 1 else 's'} of this kind" if more > 0 else "")
                     + f" · {'at least ' if g['capped'] else ''}{n(g['pages'])} URL{'' if g['pages'] == 1 else 's'} · "
                     f"{ST.code(g['rule'])}</span>"
                     + (f"<br><span class='muted'>For example </span><span class='mono'>{e(ex)}</span>" if ex else "") + "</li>")
    rest = len(gs) - limit
    return ("<section><h2>Recommendations</h2><ol class='recs'>" + "".join(items) + "</ol><p class='note'>The problems' own advice, "
            "grouped by rule, most severe and widest first"
            + (f"; {n(rest)} more kinds of problem in the Excel reports" if rest > 0 else "") + ".</p></section>")


def _history_html(d: Dict[str, Any]) -> str:
    c, hs = d.get("compare"), d.get("history")
    if not c and not hs:
        return ""
    out = ["<section class='keep'><h2>" + (f"Since check #{e(c['a']['id'])}" if c else "History") + "</h2>"]
    if hs and hs.get("prev_score") is not None and hs.get("score") is not None:
        if hs["comparable"]:
            diff = hs["diff"]
            word = "up" if diff > 0 else "down" if diff < 0 else "unchanged"
            out.append(f"<p>Health score {n(hs['prev_score'])} then <b>{n(hs['score'])}</b> ({word}"
                       + (f" {n(abs(diff))} points" if diff else "") + f"), both with formula <span class='code'>{e(hs['formula'])}</span>.</p>")
        else:
            out.append(f"<p>Health score {n(hs['prev_score'])} (formula <span class='code'>{e(hs['prev_formula'])}</span>) then "
                       f"<b>{n(hs['score'])}</b> (formula <span class='code'>{e(hs['formula'])}</span>). They were made with "
                       "different formulas, so they are not compared.</p>")
    if hs:
        out.append(f"<p class='muted'>Problems seen: {n(hs['problems_before'])} in check #{e(hs['prev'])}, "
                   f"{n(hs['problems_now'])} in this check.</p>")
    if c:
        fx = c["fixes"]
        out.append(f"""<div class="facts six">
          <div><b>{n(c['pages']['after'])}</b><span>pages now ({n(c['pages']['before'])} before)</span></div>
          <div><b>{n(c['pages']['added'])}</b><span>new pages</span></div><div><b>{n(c['pages']['removed'])}</b><span>pages gone</span></div>
          <div><b>{n(fx['new']['count'])}</b><span>new problems</span></div><div><b>{n(fx['confirmed']['count'])}</b><span>confirmed fixed</span></div>
          <div><b>{n(fx['back']['count'])}</b><span>came back</span></div></div>""")
    out.append("</section>")
    return "".join(out)


def render_html(d: Dict[str, Any]) -> str:
    """The summary (executive) report. Phase 3.2: the shared PDF look (qc6.pdf_style), a cover block, area scores with
    their weights, problems and distinct pages by severity, recommendations by rule, history only between scores of
    the same formula. Every number comes from the data gathered above."""
    s, ins = d["site"], d["insights"]
    pts = ins["score"]["points"]
    snap = d.get("snapshot")
    hist = d.get("historical")
    parts: List[str] = [_cover(d)]
    if ins["headlines"]:
        parts.append("<section class='keep'><h2>In short</h2><ul>" + "".join(f"<li>{e(h)}</li>" for h in ins["headlines"]) + "</ul></section>")
    if snap:
        parts.append("<section class='keep'><h2>Health score by area</h2>" + _areas_html(d)
                     + "<p class='note'>Each area starts at 100; the health score is the areas' weighted mean, with the weights "
                     "stored with this check's score.</p></section>")
    parts.append(_severity_html(d))
    parts.append(_explain_html(d))
    parts.append(_recs_html(d))
    if d["fixes"]:
        parts.append("<section><h2>The fixes that matter most</h2><table class='grid fixed'><thead><tr><th style='width:11%'>Severity</th>"
                     "<th>What's wrong</th><th class='num' style='width:14%'>Pages</th>"
                     + ("" if hist else "<th style='width:13%'>Owner</th><th style='width:14%'>Status</th>") + "</tr></thead><tbody>"
                     + "".join(f"<tr><td class='sev' style='color:{SEV_COLOR[f['severity']]}'>{e(f['severity'].title())}</td>"
                               f"<td><b>{e(f['title'])}</b><br><span class='muted'>{e((f['how'] or '')[:220])}</span>"
                               f"<br><span class='muted count'>{e(fix_counts.text(fix_counts.of(f), f['pages_affected']))}</span></td>"
                               f"<td class='num'>{n(f['pages_affected'])}<br><span class='muted'>{e(_method_word(f))}</span></td>"
                               + ("" if hist else f"<td>{e(f['owner'] or 'Nobody')}</td>"
                                  f"<td>{e(f['status'].replace('_', ' ').replace('fixed pending check', 'waiting for the next check'))}</td>")
                               + "</tr>" for f in d["fixes"]) + "</tbody></table></section>")
    parts.append(_history_html(d))
    if len([p for p in pts if p.get("score") is not None]) >= 2:
        parts.append("<section class='keep'><h2>Health over time</h2>" + _trend_html(pts) + "</section>")
    o = d["opps"]
    if o and o["pages"]:
        top = [p for p in o["pages"] if p["bucket"] != "monitor"][:8]
        if top:
            label = {b["id"]: b["label"] for b in o["buckets"]}
            parts.append("<section><h2>Worth doing first</h2><table class='grid fixed'><thead><tr><th class='num' style='width:8%'>Score</th>"
                         "<th style='width:34%'>Page</th><th style='width:18%'>What to do</th><th>Why</th></tr></thead><tbody>"
                         + "".join(f"<tr><td class='num'><b>{round(p['score'])}</b></td><td class='mono'>{e(p['url'])}</td><td>{e(label.get(p['bucket']))}</td>"
                                   f"<td>{e(' '.join(p['reasons'])[:300])}</td></tr>" for p in top)
                         + f"</tbody></table><p class='note'>{e(o['basis'])} Based on {round(o['confidence'] * 100)}% of the model.</p></section>")
    ix = d.get("indexability")
    if ix and ix["total"] and ix["by_status"].get("not_recorded", 0) < ix["total"]:
        bs = ix["by_status"]
        why = [r for r in ix["reasons"] if r["reason"] != "INDEXABLE"]
        parts.append("<section class='keep'><h2>Indexability</h2><div class='facts'>"
                     f"<div><b>{n(bs.get('indexable', 0))}</b><span>indexable pages</span></div>"
                     f"<div><b>{n(bs.get('non_indexable', 0))}</b><span>non-indexable</span></div>"
                     f"<div><b>{n(bs.get('unknown', 0))}</b><span>unknown (not fetched or no answer)</span></div>"
                     f"<div><b>{n(ix['total'])}</b><span>pages in the check</span></div></div>"
                     + ("<table class='grid'><thead><tr><th>Why not indexable or unknown</th><th class='num'>Pages</th></tr></thead><tbody>"
                        + "".join(f"<tr><td>{e(r['label'])}</td><td class='num'>{n(r['pages'])}</td></tr>" for r in why)
                        + "</tbody></table>" if why else "<p class='note'>Every page with an answer is indexable.</p>")
                     + _crawlability_line(ix, n) + "</section>")
    pt = [] if hist else ins["page_types"]["items"][:10]          # open fixes per page type exist only as of now
    if pt:
        parts.append("<section class='keep'><h2>Page types</h2><table class='grid'><thead><tr><th>Page type</th><th class='num'>Pages</th>"
                     "<th class='num'>Open fixes</th><th>Worst</th><th class='num'>Visited</th></tr></thead><tbody>"
                     + "".join(f"<tr><td>{e(t['name'])}</td><td class='num'>{n(t['pages'])}</td><td class='num'>{n(t['open_fixes'])}</td>"
                               f"<td>{e((t['worst'] or 'none').title())}</td><td class='num'>{n(t['visited'])}</td></tr>" for t in pt)
                     + "</tbody></table></section>")
    v, j = ins["visits"], ([] if hist else ins["journeys"]["items"])
    if v.get("total") or j:
        parts.append("<section class='keep'><h2>Real-browser visits</h2>"
                     + (f"<p>{n(v['by_status'].get('ok', 0))} of {n(v['total'])} loaded fine. "
                        + ", ".join(f"{n(r['visits'])} {e(r['reason'])}" for r in v["reasons"]) + "</p>" if v.get("total") else "<p class='muted'>No visits in the latest check.</p>")
                     + "<h3>Journeys</h3>"
                     + ("<table class='grid'><tbody>" + "".join(f"<tr><td>{e(x['name'])}</td><td class='num'>{n(x['passed'])} of {n(x['runs'])} passed</td></tr>" for x in j)
                        + "</tbody></table>" if j else "<p class='muted'>" + ("Journeys aren't part of a check." if hist else "No journeys yet.")
                        + "</p>") + "</section>")
    parts.append("<p class='end'>QC V6 · every number comes from QC's own checks of this site"
                 + (" and the site's own Search Console / GA4 data" if o and (o["data"]["search_console"] or o["data"]["ga4"]) else "")
                 + (f". The health score uses formula {e(snap['formula'])}" if snap else ". This check has no health score")
                 + "; the opportunity score is QC's prioritisation, not a Google ranking score. Every problem and page is in the "
                 "Excel reports of the check.</p>")
    return ST.document(f"{s['name']}: site quality report", "".join(p for p in parts if p))


def running(d: Dict[str, Any]) -> tuple:
    """The running header and footer of the summary PDF: site, report, check; made; page N of M."""
    run = d.get("run") or {}
    return ST.page_templates(f"{d['site']['name']} · Site quality report · check #{run.get('id', '—')}",
                             f"Made {ST.now()}", f"{d['site'].get('base_url') or ''} · CrawlPulse QC")


async def to_pdf(html_doc: str, page: Optional[tuple] = None) -> bytes:
    """Print with local Chromium. Scripts off, and every request the page tries to make is refused. page: (header,
    footer) templates from qc6.pdf_style.page_templates, printed on every page with the page number (Phase 3.2).
    The PDF is tagged (structure for screen readers) and has bookmarks from the headings."""
    from playwright.async_api import async_playwright
    async with _pdf_lock:
        async with async_playwright() as p:
            b = await p.chromium.launch()
            try:
                ctx = await b.new_context(java_script_enabled=False)
                await ctx.route("**/*", lambda route: route.abort())
                pg = await ctx.new_page()
                await pg.set_content(html_doc, wait_until="load")
                opts: Dict[str, Any] = {"format": "A4", "print_background": True, "margin": dict(ST.MARGIN),
                                        "tagged": True, "outline": True}
                if page:
                    opts.update(display_header_footer=True, header_template=page[0], footer_template=page[1])
                return await pg.pdf(**opts)
            finally:
                await b.close()
