"""SEO-1d: the SEO report as HTML (printed to PDF by qc6.report.to_pdf) and as an Excel workbook.

Everything shown comes from seo_report.summary() or seo_status.page_status(): stored states, counts, the fixes' own
texts and stored evidence. Text is HTML-escaped; spreadsheet cells that a spreadsheet would run as a formula are
prefixed with an apostrophe (as in qc6.export).
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from qc6 import pdf_style as ST
from qc6 import seo_status as S
from qc6 import sheet_dates
from qc6 import timezones

# The workbook is written by XlsxWriter, pure Python, in a worker thread of the API process. Its many small file writes
# keep re-taking the interpreter lock, so the event loop can wait hundreds of ms for it (measured at 10K pages). Every
# YIELD_ROWS rows the writer sleeps briefly, which hands the lock to the waiting event loop.
YIELD_ROWS = 200                     # measured at 10K pages: no loop delay over 50 ms, build about 8 % slower
YIELD_S = 0.001
XLSX_VERSION = 3                     # 2: the "SEO tags" sheet (Website Intelligence); 3: the SEO / GEO / AEO scores
                                     # sheets; part of the workbook's cache key
SHEET_MAX_ROWS = 1_048_576           # Excel's rows a sheet, the header row included (FU-01: longer lists go on over _2, _3 ...)
STATE_LABEL = {S.FAIL: "Fail", S.WARNING: "Warning", S.NOT_TESTED: "Not tested", S.PASS: "Pass", S.NOT_APPLICABLE: "Not applicable"}
STATE_COLOR = {S.FAIL: "#B42318", S.WARNING: "#B54708", S.NOT_TESTED: "#8A969C", S.PASS: "#067647", S.NOT_APPLICABLE: "#C9D2D0"}
SEV_COLOR = ST.SEV_COLOR
STATUS_TEXT = {"completed": "", "failed": "This check did not finish (it failed). Pages it didn't answer for read Not tested.",
               "cancelled": "This check was cancelled before it finished. Pages it didn't answer for read Not tested."}


e = ST.e
n = ST.n


def _when(iso: Optional[str]) -> str:
    return ST.when(iso)


# the SEO reports' own pieces on top of the shared PDF look (qc6.pdf_style)
CSS = """
.bar { display: flex; gap: 2px; height: 7pt; min-width: 90pt; }
.bar i { display: block; height: 7pt; border-radius: 2px; }
.key { display: flex; flex-wrap: wrap; gap: 3pt 12pt; font-size: 7.8pt; color: #45545E; margin: 0 0 5pt; }
.key i { display: inline-block; width: 7pt; height: 7pt; border-radius: 2px; margin-right: 4pt; vertical-align: -0.5pt; }
.issue { border-top: 1px solid #DCE2E6; padding: 5pt 0 6pt; break-inside: avoid; page-break-inside: avoid; }
.issue .top { display: flex; justify-content: space-between; gap: 10pt; }
.issue .top b { font-size: 9.5pt; }
.issue .nums { white-space: nowrap; text-align: right; font-variant-numeric: tabular-nums; font-size: 8.5pt; }
.issue p { margin: 2pt 0 0; font-size: 8.5pt; }
.passed { font-size: 7.8pt; color: #45545E; }
.passed b { color: #121C24; font-weight: 600; }
"""


def _bar(counts: Dict[str, int]) -> str:
    total = sum(counts.values()) or 1
    return "<div class='bar' aria-hidden='true'>" + "".join(
        f"<i style='width:{counts[s] * 100 / total:.2f}%;background:{STATE_COLOR[s]}'></i>" for s in S.STATES if counts.get(s)) + "</div>"


def _key() -> str:
    return "<p class='key'>" + "".join(f"<span><i style='background:{STATE_COLOR[s]}'></i>{STATE_LABEL[s]}</span>" for s in S.STATES) + "</p>"


def _counts_cells(c: Dict[str, int]) -> str:
    return "".join(f"<td class='num'>{n(c.get(s, 0))}</td>" for s in S.STATES)


def _state_heads() -> str:
    return "".join(f"<th class='num'>{STATE_LABEL[s]}</th>" for s in S.STATES)


def _sev(sev: str) -> str:
    return f"<span class='sev' style='color:{SEV_COLOR.get(sev, ST.INK)}'>{e(sev.title())}</span>"


def _head(site: Dict[str, Any], summ: Dict[str, Any], audience: str, extra: Optional[Dict[str, Any]] = None) -> str:
    ch = summ["check"]
    rec = ch.get("record") or {}
    sc = (extra or {}).get("score")
    score = sc["score"] if sc else ch.get("score")
    title = "SEO report" if audience == "executive" else "Technical SEO report"
    meta = [("Website", e(site.get("base_url"))),
            ("Check", f"#{e(ch['id'])}, {ST.kind_word(ch.get('kind'), bool(ch.get('spot')))}, {e(ch['status'])}"),
            ("Started", _when(ch.get("started_at"))), ("Finished", _when(ch.get("finished_at"))),
            ("Report made", f"{ST.now()}, from that check's stored data"),
            ("Score formula", e(sc["formula"]) if sc else ("not stored with this check" if score is not None else "this check has no health score")),
            ("Shows", "the site as it was at that check")]
    out = [f"""<header class="cover"><div class="who"><p class="kicker">{title}</p><h1>{e(site['name'])}</h1>
      <dl class="meta">{''.join(f'<dt>{k}</dt><dd>{v}</dd>' for k, v in meta)}</dl>
      <p class="sub">Made from check #{e(ch['id'])}; it shows the site as it was at that check.</p></div>
      <div class="score"><b>{round(score) if isinstance(score, (int, float)) else '—'}</b><span>health score of the check</span>
      {f"<small>{e(sc['formula'])}</small>" if sc else ''}</div></header>"""]
    notes = []
    if STATUS_TEXT.get(ch["status"]):
        notes.append(STATUS_TEXT[ch["status"]])
    if ch.get("spot") or rec.get("spot"):
        notes.append("A spot check of some pages: site-wide rules read Not tested.")
    elif rec and not rec.get("whole"):
        notes.append(f"A partial check ({e(rec.get('cut') or 'not every page')}): site-wide rules read Not tested.")
    if not summ["coverage"]["recorded"]:
        notes.append("This check has no SEO record (it ran before SEO status existed, or its analysis didn't finish): "
                     "rules without a finding read Not tested, never Pass.")
    if rec.get("checker_errors"):
        notes.append("Some checks failed in this check and read Not tested: " + e(", ".join(rec["checker_errors"])) + ".")
    out += [f"<p class='banner'>{x}</p>" for x in notes]
    return "".join(out)


def _areas(extra: Optional[Dict[str, Any]]) -> str:
    sc = (extra or {}).get("score")
    if not sc or not sc.get("dimensions"):
        return ""
    dims, w = sc["dimensions"], sc.get("weights") or {}
    order = sorted(dims, key=lambda k: (-(w.get(k) or 0), k))
    rows = "".join(f"<tr><td>{e(k.title())}</td><td class='num'>{(str(round(w[k] * 100)) + '%') if w.get(k) is not None else '—'}</td>"
                   f"<td class='num'><b>{n(dims[k])}</b></td><td style='width:45%'>{ST.bar(dims[k])}</td></tr>" for k in order)
    return ("<section class='keep'><h2>Health score by area</h2><table class='grid' aria-label='Area scores'><thead><tr><th>Area</th>"
            "<th class='num'>Weight</th><th class='num'>Score</th><th>0 to 100</th></tr></thead><tbody>" + rows + "</tbody></table>"
            f"<p class='note'>The check's health score {n(sc['score'])} is the areas' weighted mean, as stored with the check "
            f"(formula {e(sc['formula'])}). It covers every problem of the check, not only the SEO elements below.</p></section>")


def _scorecard(extra: Optional[Dict[str, Any]], technical: bool) -> str:
    """SEO, GEO and AEO scores (qc6.search_scorecard): three separate, informational scores, each with its coverage;
    the critical and high problems to fix first; in the technical report each area and the AI crawler registry too."""
    sc = (extra or {}).get("scorecard")
    if not sc:
        return ""
    from qc6 import search_scorecard as SC

    def score(v: Optional[float]) -> str:
        return "—" if v is None else n(round(v))
    tiles = "".join(f"<div><b>{score(d['score'])}</b><span>{e(d['label'])} score · {d['coverage']}% of its weight tested "
                    f"({e(d['confidence'])} confidence)</span></div>" for d in sc["dimensions"])
    nb = len(sc["blockers"])
    tiles += f"<div><b>{n(nb)}</b><span>critical or high problems to fix first</span></div>"
    out = ["<section class='keep'><h2>SEO, GEO and AEO scores</h2><div class='facts'>" + tiles + "</div>"]
    if sc["blockers"]:
        rows = "".join(f"<tr><td>{_sev(r[0])}</td><td>{ST.code(r[1])}</td><td>{e(r[2])}</td><td class='num'>{n(r[3])}</td>"
                       f"<td class='num'>{'—' if r[4] == '' else e(r[4]) if isinstance(r[4], str) else n(r[4])}</td></tr>" for r in SC.blocker_rows(sc))
        out.append("<table class='grid' aria-label='Problems to fix first'><thead><tr><th>Severity</th><th>Rule</th><th>Problem</th>"
                   "<th class='num'>Pages failing</th><th class='num'>Pages judged</th></tr></thead><tbody>" + rows + "</tbody></table>")
    if technical:
        rows = "".join(f"<tr><td>{e(r[0])}</td><td>{e(r[1])}</td><td class='num'>{n(r[2])}</td><td class='num'>"
                       f"{'—' if r[3] == '' else n(round(r[3]))}</td>" + "".join(f"<td class='num'>{n(x)}</td>" for x in r[4:]) + "</tr>"
                       for r in SC.summary_rows(sc))
        out.append("<table class='grid' aria-label='Scores by area'><thead><tr><th>Score</th><th>Area</th><th class='num'>Weight</th>"
                   "<th class='num'>Score</th><th class='num'>Passed</th><th class='num'>Partly</th><th class='num'>Failed</th>"
                   "<th class='num'>Not applicable</th><th class='num'>Not tested</th></tr></thead><tbody>" + rows + "</tbody></table>")
        rows = "".join(f"<tr><td>{e(r[0])}</td><td>{e(r[1])}</td><td>{e(r[2])}</td><td>{e(r[3])}</td></tr>" for r in SC.crawler_rows(sc))
        out.append("<h3>AI crawlers</h3><table class='grid' aria-label='AI crawlers'><thead><tr><th>Crawler</th><th>What its group "
                   "controls</th><th>In this check</th><th>robots.txt</th></tr></thead><tbody>" + rows + "</tbody></table>"
                   "<p class='note'>Told, never scored: the site owner decides which AI crawlers may read the site.</p>")
    out.append(f"<p class='note'>{e(sc['method'])} Areas that need a person's judgement read Not tested, never Pass. Each rule's "
               "result is on the workbook's sheet Score rules.</p></section>")
    return "".join(out)


def _coverage(summ: Dict[str, Any], technical: bool = False) -> str:
    cv, t = summ["coverage"], summ["totals"]
    out = ("<section class='keep'><h2>" + ("Crawl overview" if technical else "Coverage") + "</h2><div class='facts'>"
           f"<div><b>{n(cv['pages'])}</b><span>pages in the check</span></div>"
           f"<div><b>{n(cv['pages_with_answer'])}</b><span>pages read with a conclusive answer</span></div>"
           f"<div><b>{n(cv['pages_extracted'])}</b><span>HTML pages with SEO elements extracted</span></div>"
           f"<div><b>{n(summ['issue_count'])}</b><span>SEO problems found (each problem: one rule on one subject)</span></div></div>"
           "<p class='note'>Pages without a conclusive answer: "
           + (", ".join(f"{e(k.replace('_', ' '))} {n(v)}" for k, v in cv["outcomes"].items() if k != "inspected") or "none")
           + f". Element results over all pages: {', '.join(f'{STATE_LABEL[s]} {n(t[s])}' for s in S.STATES)}.</p>")
    if technical and summ.get("pages"):
        st: Dict[Any, int] = {}
        for p in summ["pages"]:
            st[p[1]] = st.get(p[1], 0) + 1
        top = max(st.values())
        rows = "".join(f"<tr><td>{e(k) if k not in (None, '') else 'no answer'}</td><td class='num'>{n(v)}</td>"
                       f"<td style='width:55%'>{ST.bar(v, top)}</td></tr>"
                       for k, v in sorted(st.items(), key=lambda kv: (-kv[1], str(kv[0]))))
        out += ("<h3>HTTP status of the pages</h3><table class='grid' aria-label='HTTP status distribution'><thead><tr><th>Status</th>"
                "<th class='num'>Pages</th><th></th></tr></thead><tbody>" + rows + "</tbody></table>")
    return out + "</section>"


def _indexability(extra: Optional[Dict[str, Any]]) -> str:
    ix = (extra or {}).get("indexability")
    if not ix or not ix["total"] or ix["by_status"].get("not_recorded", 0) >= ix["total"]:
        return ""
    bs, bc = ix["by_status"], ix.get("by_crawlability") or {}
    why = [r for r in ix["reasons"] if r["reason"] != "INDEXABLE"]
    return ("<section class='keep'><h2>Indexability and crawlability</h2><div class='facts'>"
            f"<div><b>{n(bs.get('indexable', 0))}</b><span>indexable pages</span></div>"
            f"<div><b>{n(bs.get('non_indexable', 0))}</b><span>non-indexable</span></div>"
            f"<div><b>{n(bs.get('unknown', 0))}</b><span>unknown (not fetched or no answer)</span></div>"
            f"<div><b>{n(bc.get('robots_blocked', 0))}</b><span>blocked by robots.txt (indexability unknown)</span></div></div>"
            + ("<table class='grid'><thead><tr><th>Why not indexable or unknown</th><th class='num'>Pages</th></tr></thead><tbody>"
               + "".join(f"<tr><td>{e(r['label'])}</td><td class='num'>{n(r['pages'])}</td></tr>" for r in why) + "</tbody></table>"
               if why else "<p class='note'>Every page with an answer is indexable.</p>")
            + f"<p class='note'>Crawlability: {n(bc.get('crawled', 0))} crawled, {n(bc.get('fetch_failed', 0))} fetch failed, "
            f"{n(bc.get('pending', 0))} not fetched yet.</p></section>")


IMAGE_QC_ITEMS_PDF = 25          # image problems listed in the technical PDF (all of them are in the workbooks)


def _image_qc(extra: Optional[Dict[str, Any]], technical: bool) -> str:
    """Image QC (qc6.image_review): per rule, confirmed by QC and needs manual review counted apart; a person's
    decisions beside them. The technical report lists the first image problems too."""
    q = (extra or {}).get("image_qc")
    if not q or not q["rules"]:
        return ""
    from qc6 import image_review as IRV
    t = q["totals"]
    rows = "".join(f"<tr><td>{ST.code(r[0])}</td><td>{e(r[1])}</td><td class='num'>{n(r[3])}</td><td class='num'>{n(r[4])}</td>"
                   f"<td class='num'>{n(r[5])}</td><td class='num'>{n(r[7])}</td><td class='num'>{n(r[8] + r[9])}</td></tr>"
                   for r in IRV.summary_rows(q))
    out = ("<section class='keep'><h2>Image QC</h2><div class='facts'>"
           f"<div><b>{n(t['images'])}</b><span>image problems</span></div>"
           f"<div><b>{n(t['confirmed'])}</b><span>confirmed by QC</span></div>"
           f"<div><b>{n(t['needs_review'])}</b><span>need manual review (never counted as confirmed)</span></div>"
           f"<div><b>{n(t['needs_review_undecided'])}</b><span>not reviewed yet</span></div></div>"
           "<table class='grid' aria-label='Image problems per rule'><thead><tr><th>Rule</th><th>Problem</th>"
           "<th class='num'>Images</th><th class='num'>Confirmed by QC</th><th class='num'>Needs review</th>"
           "<th class='num'>Confirmed by a person</th><th class='num'>Dismissed</th></tr></thead><tbody>" + rows + "</tbody></table>"
           "<p class='note'>Dismissed: a person marked it a false positive or intentional. Image rules are shown but not "
           "scored.</p>")
    items = q.get("items") or []
    if technical and items:
        lst = "".join(f"<tr><td>{ST.code(it['rule'])}</td><td>{e(it['image']).replace('/', '/<wbr>')}</td><td>{e(IRV.VERDICT_TEXT[it['verdict']])}</td>"
                      f"<td class='num'>{n(it['pages'])}</td><td>{e(str(it['reason'] or it['evidence'].get('value') or '')[:160])}</td></tr>"
                      for it in items[:IMAGE_QC_ITEMS_PDF])
        more = q.get("items_total", len(items)) - min(len(items), IMAGE_QC_ITEMS_PDF)
        out += ("<table class='grid' aria-label='Image problems'><thead><tr><th>Rule</th><th>Image</th><th>QC verdict</th>"
                "<th class='num'>Pages</th><th>What QC measured</th></tr></thead><tbody>" + lst + "</tbody></table>"
                + (f"<p class='note'>{n(more)} more image problem(s) are in the workbooks (sheet Image QC).</p>" if more > 0 else ""))
    return out + "</section>"


def _elements(summ: Dict[str, Any]) -> str:
    rows = "".join(f"<tr><td>{e(c['label'])}</td><td>{_bar(c['counts'])}</td>{_counts_cells(c['counts'])}</tr>" for c in summ["categories"])
    return ("<section class='keep'><h2>SEO elements: pages in each state</h2>" + _key()
            + "<table class='grid' aria-label='Pages in each state per SEO element'><thead><tr><th>Element</th><th>Spread</th>"
            + _state_heads() + "</tr></thead><tbody>" + rows + "</tbody></table><p class='note'>Each page's element takes its "
            "worst rule's state; the page screen shows the same.</p></section>")


def _groups(summ: Dict[str, Any], extra: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    from qc6 import seo_report as SR
    gs = (extra or {}).get("groups") or SR.by_rule(summ)
    more = (extra or {}).get("examples") or {}
    for g in gs:
        if not g["examples"]:
            g["examples"] = more.get(g["fix_id"], [])
    return gs


def _top(summ: Dict[str, Any], technical: bool, extra: Optional[Dict[str, Any]] = None) -> str:
    """Executive: every SEO rule with a problem, one row each (problems and distinct pages). Technical: the same as an
    issue register with the evidence (examples), the explanation and the fix."""
    gs = _groups(summ, extra)
    if not gs:
        return "<section><h2>" + ("Prioritised issue register" if technical else "Top SEO problems") + \
               "</h2><p class='muted'>No SEO problem was found in this check.</p></section>"
    basis = summ.get("issues") is not None
    urls = bool((extra or {}).get("urls"))
    unit = "URLs" if urls else "Pages"
    tail = ("<p class='note'>" + ("URLs: distinct URLs listed with a problem of the rule, each URL once (a URL can be a page "
                                  "the check knows of without crawling it). " if urls else
                                  "Pages: distinct pages whose state for the rule is Fail or Warning, each page once (as on "
                                  "the page screen). ")
            + "Problems: how many problems of that rule (one per subject, e.g. one per broken target). "
            + (f"All {n(summ['issue_count'])} problems are grouped here." if basis else
               f"Grouped from the top {n(len(summ['top_issues']))} problems.")
            + " Every problem and every page is in the SEO workbook (Excel).</p>")
    if not technical:
        rows = []
        for g in gs:
            more = g["problems"] - 1
            rows.append(f"<tr><td>{_sev(g['severity'])}</td><td><b>{e(g['title'])}</b>"
                        + (f" <span class='muted'>and {n(more)} more of this kind</span>" if more > 0 else "")
                        + ("" if g["scored"] else " <span class='tag'>Not scored</span>")
                        + f"<br><span class='muted'>{e((g['recommendation'] or '')[:240])}</span></td>"
                        f"<td class='num'>{n(g['problems'])}</td><td class='num'>{n(g['pages'])}</td><td>{ST.code(g['rule'])}</td></tr>")
        return ("<section><h2>Top SEO problems</h2><table class='grid fixed' aria-label='SEO problems by rule'><thead><tr>"
                "<th style='width:10%'>Severity</th><th>Problem and fix</th><th class='num' style='width:12%'>Problems</th>"
                f"<th class='num' style='width:9%'>{unit}</th><th style='width:25%'>Rule</th></tr></thead><tbody>" + "".join(rows)
                + "</tbody></table>" + tail + "</section>")
    blocks = []
    for k, g in enumerate(gs, 1):
        more = g["problems"] - 1
        ex = "".join(f"<li><span class='mono'>{e(x['page_url'])}</span>" + (f" <span class='muted'>{e(x['detail'])}</span>" if x.get("detail") else "")
                     + "</li>" for x in g["examples"])
        blocks.append(f"<div class='issue'><div class='top'><div>{k}. {_sev(g['severity'])} · {ST.code(g['rule'])} · "
                      f"<span class='muted'>{e(g['category'])}</span>" + ("" if g["scored"] else " <span class='tag'>Not scored</span>")
                      + f"<br><b>{e(g['title'])}</b>" + (f" <span class='muted'>and {n(more)} more of this kind</span>" if more > 0 else "")
                      + f"</div><div class='nums'><b>{n(g['pages'])}</b> {('URL' if urls else 'page') + ('' if g['pages'] == 1 else 's')}<br>"
                      f"{n(g['problems'])} problem{'' if g['problems'] == 1 else 's'}</div></div>"
                      + (f"<p><b>Why it matters.</b> {e(g['why'])}</p>" if g.get("why") else "")
                      + (f"<p><b>Fix.</b> {e(g['recommendation'])}</p>" if g.get("recommendation") else "")
                      + (f"<p><b>Examples</b> (up to {len(g['examples'])} of {n(g['pages'])}):</p><ul class='ex'>{ex}</ul>" if ex else "")
                      + "</div>")
    return ("<section><h2>Prioritised issue register</h2><p class='note'>Every SEO rule with a problem in this check, most "
            "severe and widest first. Examples: up to 3 per rule, from the rule's first problem.</p>" + "".join(blocks) + tail + "</section>")


def _recs(summ: Dict[str, Any], extra: Optional[Dict[str, Any]] = None) -> str:
    urls = bool((extra or {}).get("urls"))
    recs: List[Dict[str, Any]] = []
    for g in _groups(summ, extra):                    # the problems' own texts, worst first; never new text
        if g["recommendation"] and all(g["recommendation"] != r["recommendation"] for r in recs):
            recs.append(g)
        if len(recs) == 5:
            break
    if not recs:
        return ""
    return ("<section class='keep'><h2>What to do first</h2><ol class='recs'>"
            + "".join(f"<li><b>{e(r['recommendation'])}</b><br><span class='muted'>{e(r['why'])} "
                      f"({n(r['pages'])} {'URL' if urls else 'page'}{'' if r['pages'] == 1 else 's'}, {n(r['problems'])} problem{'' if r['problems'] == 1 else 's'}, "
                      f"rule {e(r['rule'])})</span></li>" for r in recs)
            + "</ol><p class='note'>The problems' own advice, one per rule, most severe first.</p></section>")


def _other(extra: Optional[Dict[str, Any]]) -> str:
    """The check's problems outside the 12 SEO elements (security headers, HTTPS, performance, ...), by rule."""
    o = (extra or {}).get("other")
    if o is None:
        return ""
    gs = o["groups"]
    if not gs:
        return ("<section><h2>Other problems in this check</h2><p class='muted'>Every problem of this check is an SEO element "
                "problem (above).</p></section>")
    rows = []
    for g in gs:
        more = g["problems"] - 1
        ex = g["examples"][0]["page_url"] if g["examples"] else None
        rows.append(f"<tr><td>{_sev(g['severity'])}</td><td><b>{e(g['title'])}</b>"
                    + (f" <span class='muted'>and {n(more)} more of this kind</span>" if more > 0 else "")
                    + (f"<br><span class='muted'>{e(g['how'][:240])}</span>" if g["how"] else "")
                    + (f"<br><span class='mono'>{e(ex)}</span>" if ex else "") + f"</td><td>{e((g['dimension'] or '').title())}</td>"
                    f"<td class='num'>{n(g['problems'])}</td><td class='num'>{ST.at_least(g['pages'], g['capped'])}</td>"
                    f"<td>{ST.code(g['rule'])}</td></tr>")
    return ("<section><h2>Other problems in this check</h2><p class='note'>Problems outside the 12 SEO elements, such as "
            "performance, security and HTTPS, grouped by rule. They count in the health score.</p>"
            "<table class='grid fixed' aria-label='Other problems by rule'><thead><tr><th style='width:10%'>Severity</th><th>Problem</th>"
            "<th style='width:12%'>Area</th><th class='num' style='width:11%'>Problems</th><th class='num' style='width:9%'>URLs</th>"
            "<th style='width:22%'>Rule</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table><p class='note'>URLs: distinct "
            "URLs listed with the problem (\"at least\" where a problem lists only examples of its pages).</p></section>")


def _patterns(summ: Dict[str, Any]) -> str:
    c, m, h = summ["canonical"], summ["mobile"], summ["hreflang"]
    cp = c["pages"]
    rel = c["relations"]
    return ("<section class='keep'><h2>Canonical, mobile and language patterns</h2><table class='grid fixed'><tbody>"
            f"<tr><td style='width:24%'>Canonical tags</td><td>none {n(cp['none'])} · names itself {n(cp['self'])} · another page on this host {n(cp['same_host'])} · another host {n(cp['other_host'])}</td></tr>"
            f"<tr><td>Canonical targets compared</td><td>same {n(rel.get('same', 0))} · variant {n(rel.get('variant', 0))} · clearly different {n(rel.get('mismatch', 0))} · "
            f"mixed signals {n(rel.get('review', 0))} · target not checked {n(rel.get('not_tested', 0))} · target unusable {n(rel.get('target_unusable', 0))} · mobile pair {n(rel.get('mobile_pair', 0))}</td></tr>"
            f"<tr><td>Loops and shared canonicals</td><td>{n(c['loop_pages'])} pages in canonical loops · {n(c['shared_groups'])} canonicals shared by many unrelated pages</td></tr>"
            f"<tr><td>Mobile versions</td><td>pairs confirmed {n(m.get('pair_ok', 0))} · pairs that differ {n(m.get('pair_mismatch', 0))} · "
            f"canonical doesn't point back {n(m.get('not_reciprocal', 0))} · mobile page not checked {n(m.get('not_tested', 0))}</td></tr>"
            f"<tr><td>Language versions (hreflang)</td><td>{n(h['pages'])} pages name {n(h['annotations'])} versions · {n(h['mismatched'])} declare another language · "
            f"{n(h['not_tested'])} not checked</td></tr></tbody></table></section>")


def _rules(summ: Dict[str, Any]) -> str:
    """Every SEO rule: those with a Fail, Warning or Not tested page in full; the rules that passed or don't apply on
    every page as one list per element (nothing is left out)."""
    rows, quiet = [], []
    for c in summ["categories"]:
        ok = []
        for r in c["rules"]:
            cnt = r["counts"]
            if not (cnt.get(S.FAIL) or cnt.get(S.WARNING) or cnt.get(S.NOT_TESTED)):
                ok.append(e(r["rule"]) + ("" if r["scored"] else " (not scored)"))
                continue
            nt = r["not_tested_reasons"]
            why = ", ".join(f"{e(S.REASONS.get(k, k))[:60]} ({n(v)})" for k, v in sorted(nt.items(), key=lambda kv: -kv[1])[:2])
            rows.append(f"<tr><td>{e(c['label'])}</td><td>{ST.code(r['rule'])}{'' if r['scored'] else ' <span class=tag>Not scored</span>'}</td>"
                        f"{_counts_cells(cnt)}<td class='muted'>{why}</td></tr>")
        if ok:
            quiet.append(f"<p class='passed'><b>{e(c['label'])}:</b> {', '.join(ok)}.</p>")
    table = ("<table class='grid fixed' aria-label='SEO rules with a problem or without evidence'><thead><tr><th style='width:13%'>Element</th>"
             "<th style='width:22%'>Rule</th>" + _state_heads() + "<th style='width:24%'>Main reasons for Not tested</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table>"
             if rows else "<p class='muted'>Every rule passed or doesn't apply on every page.</p>")
    return ("<section><h2>Every SEO rule</h2><p class='note'>Rules with a page in Fail, Warning or Not tested, with their page "
            "counts.</p>" + table + ("<h3>Rules that passed or don't apply on every page</h3>" + "".join(quiet) if quiet else "")
            + "</section>")


def render_site_html(site: Dict[str, Any], summ: Dict[str, Any], audience: str = "executive",
                     extra: Optional[Dict[str, Any]] = None) -> str:
    """The SEO executive or technical report. extra: seo_report.report_extra() (score snapshot, indexability, examples,
    groups, other problems); without it, the report is made from the summary alone."""
    technical = audience == "technical"
    parts = [_head(site, summ, audience, extra), _coverage(summ, technical), _areas(extra), _scorecard(extra, technical)]
    if technical:
        parts.append(_indexability(extra))
    parts += [_elements(summ), _top(summ, technical, extra), _recs(summ, extra), _image_qc(extra, technical)]
    if technical:
        parts += [_other(extra), _patterns(summ), _rules(summ)]
    parts.append("<p class='end'>Made by CrawlPulse QC from the check's own stored data; no page was fetched again. Rules marked "
                 "Not scored are shown but don't change the health score. Not tested means the check had no conclusive evidence. "
                 "Every problem and every page is in the SEO workbook (Excel).</p>")
    return ST.document(f"{site['name']} SEO report, check {summ['check']['id']}", "".join(p for p in parts if p), CSS)


def running(site: Dict[str, Any], check_id: Any, what: str) -> tuple:
    return ST.page_templates(f"{site['name']} · {what} · check #{check_id}", f"Made {ST.now()}",
                             f"{site.get('base_url') or ''} · CrawlPulse QC")


def render_page_html(site: Dict[str, Any], ps: Dict[str, Any], check: Dict[str, Any]) -> str:
    """One page's SEO report: its 12 elements, rules, findings with the fixes' advice, and its related pages."""
    parts = [f"""<header class="cover"><div class="who"><p class="kicker">Page SEO report</p><h1 class="mono" style="font-size:12pt;font-weight:400">{e(ps['url'])}</h1>
      <dl class="meta"><dt>Website</dt><dd>{e(site['name'])} · {e(site.get('base_url'))}</dd><dt>Check</dt><dd>#{e(check['id'])} ({e(check['status'])}),
      finished {_when(check.get('finished_at'))}</dd><dt>Report made</dt><dd>{ST.now()}</dd></dl>
      <p class="sub">{e(site['name'])} · check #{e(check['id'])}</p></div></header>"""]
    if STATUS_TEXT.get(check["status"]):
        parts.append(f"<p class='banner'>{STATUS_TEXT[check['status']]}</p>")
    if not ps.get("recorded"):
        parts.append("<p class='banner'>This check has no SEO record for this page: rules without a finding read Not tested.</p>")
    parts.append("<section><h2>Elements</h2>" + _key() + "<table class='grid fixed'><thead><tr><th style='width:22%'>Element</th>"
                 "<th style='width:14%'>State</th><th>What the page has</th></tr></thead><tbody>"
                 + "".join(f"<tr><td>{e(c['label'])}</td><td><b style='color:{STATE_COLOR[c['state']]}'>{STATE_LABEL[c['state']]}</b></td>"
                           f"<td class='muted'>{'; '.join(e(a['label']) + ': ' + e(a['value']) for a in c['actual'])}</td></tr>" for c in ps["categories"])
                 + "</tbody></table></section>")
    rows = []
    for c in ps["categories"]:
        for r in c["rules"]:
            if r["state"] == S.PASS or r["state"] == S.NOT_APPLICABLE and not r["findings"]:
                continue
            fx = "".join(f"<br><b>{e(f['title'])}</b> <span class='muted'>{e(f['detail'])}</span><br><span class='muted'>{e(f['recommendation'])}</span>"
                         for f in r["findings"])
            rows.append(f"<tr><td>{e(c['label'])}</td><td>{ST.code(r['rule'], wrap=False)}{'' if r['scored'] else ' <span class=tag>Not scored</span>'}</td>"
                        f"<td><b style='color:{STATE_COLOR[r['state']]}'>{STATE_LABEL[r['state']]}</b>"
                        f"{(' — ' + e(r['reason_text'])) if r['reason_text'] else ''}{fx}</td></tr>")
    parts.append("<section><h2>Rules that didn't pass</h2>" + ("<table class='grid'><thead><tr><th>Element</th><th>Rule</th><th>State and evidence</th></tr></thead><tbody>"
                                                               + "".join(rows) + "</tbody></table>"
                                                               if rows else "<p class='muted'>Every rule passed or doesn't apply to this page.</p>") + "</section>")
    rel = ps.get("relations") or {}
    rl = []
    if rel.get("canonical"):
        c = rel["canonical"]
        rl.append(f"<tr><td>Canonical target</td><td class='mono'>{e(c['target_url'])}</td><td>{e(c['verdict'])}: {e(c.get('explanation'))}</td></tr>")
    for m in rel.get("mobile") or []:
        rl.append(f"<tr><td>Mobile version</td><td class='mono'>{e(m['desktop_url'])} to {e(m['mobile_url'])}</td><td>{e(m['verdict'])}: {e(m.get('explanation'))}</td></tr>")
    for h in rel.get("hreflang") or []:
        rl.append(f"<tr><td>hreflang {e(h['lang'])}</td><td class='mono'>{e(h['target_url'])}</td><td>{e(h['verdict'])}: {e(h.get('explanation'))} (page says lang={e(h.get('target_lang') or '—')})</td></tr>")
    if rel.get("named_by_count"):
        rl.append(f"<tr><td>Named as canonical by</td><td colspan='2'>{n(rel['named_by_count'])} pages</td></tr>")
    parts.append("<section><h2>Related pages</h2>" + ("<table class='grid fixed'><thead><tr><th style='width:20%'>Relation</th><th style='width:40%'>Page</th>"
                                                      "<th>Verdict</th></tr></thead><tbody>" + "".join(rl) + "</tbody></table>"
                                                      if rl else "<p class='muted'>None recorded.</p>") + "</section>")
    parts.append("<p class='end'>From the check's stored data. Not tested means the check had no conclusive evidence for that rule on this page.</p>")
    return ST.document("Page SEO report", "".join(parts), CSS)


# ------------------------------------------------------------------ Excel

def cell(v: Any) -> Any:
    if v is None:
        return ""
    if isinstance(v, (dict, list)):
        v = json.dumps(v, ensure_ascii=False, default=str)
    if isinstance(v, str):
        v = v[:32000]
        if v[:1] in ("=", "+", "-", "@", "\t", "\r"):     # never let a cell run as a formula
            return "'" + v
    return v


def _relation_rows(db_path: str, kind: str) -> Iterable[List[Any]]:
    from qc6.sqlite_ro import ro_uri
    if not os.path.exists(db_path):
        return
    c = sqlite3.connect(ro_uri(db_path), uri=True, timeout=5)
    try:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name = 'qc_seo_relations'").fetchone():
            return
        for s_, t, v, d in c.execute("SELECT source_url, target_url, verdict, data FROM qc_seo_relations WHERE kind = ? ORDER BY source_url, target_url", (kind,)):
            x = json.loads(d or "{}")
            if kind == "canonical":
                yield [s_, t, v, x.get("explanation"), (x.get("source") or {}).get("title"), (x.get("target") or {}).get("title"),
                       x.get("title_similarity"), x.get("h1_similarity"), x.get("text_distance_bits"), x.get("group_size")]
            elif kind == "mobile":
                yield [s_, t, v, x.get("explanation"), x.get("media"), x.get("cross_host"), "; ".join(x.get("differences") or [])]
            else:
                for i in x.get("items") or []:
                    yield [s_, i.get("lang"), i.get("target_url"), i.get("verdict"), i.get("target_lang"), x.get("total")]
    finally:
        c.close()


SEO_TAG_HEADER = ["Page", "Title", "Title length", "Meta description", "Description length", "Meta keywords",
                  "Canonical", "Meta robots", "Viewport", "og:title", "og:description", "og:image", "og:url", "og:type",
                  "og:locale", "og:site_name", "twitter:card", "Other meta tags", "Empty meta tags",
                  "Tag manager IDs", "Schema types", "H1", "H2", "Hreflang", "Scripts", "External scripts", "Recorded"]
SEO_TAG_WIDTHS = [60, 50, 8, 60, 8, 30, 50, 20, 24, 40, 50, 50, 50, 12, 10, 20, 14, 40, 30, 18, 30, 6, 6, 8, 8, 8, 30]
NOT_RECORDED_TAGS = "not recorded: this page was read before QC kept its meta tags"


def _seo_tag_rows(db_path: str) -> Iterable[List[Any]]:
    """One row per HTML page from its stored SEO elements (qc6.seo_extract), in page order. Meta tags other than the
    title / description / robots / social ones are listed by name only, never their values; columns a page's elements
    don't have (read before version 4) say so instead of looking empty."""
    from qc6.sqlite_ro import ro_uri
    if not os.path.exists(db_path):
        return
    c = sqlite3.connect(ro_uri(db_path), uri=True, timeout=5)
    try:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name = 'qc_seo_elements'").fetchone():
            return
        for url, data in c.execute("SELECT page_url, data FROM qc_seo_elements ORDER BY page_url"):
            if data is None:
                yield [url] + [None] * (len(SEO_TAG_HEADER) - 2) + ["extraction failed on this page"]
                continue
            e = json.loads(data)
            t, d = e.get("title") or {}, e.get("description") or {}
            robots = "; ".join(f"{r.get('name')}: {', '.join(r.get('directives') or [])}" for r in e.get("robots_meta") or [])
            canon = next((x.get("resolved") or x.get("href") for x in e.get("canonicals") or []), None)
            hs = e.get("headings") or []
            types = sorted({ty for n in (e.get("structured") or {}).get("jsonld") or [] for ty in n.get("types") or []})
            row = [url, t.get("text") or None, len(t.get("text") or ""), d.get("text") or None, len(d.get("text") or ""),
                   None, canon, robots or None, None, None, None, None, None, None, None, None, None, None, None, None,
                   ", ".join(types) or None, sum(1 for h in hs if h.get("level") == 1),
                   sum(1 for h in hs if h.get("level") == 2), len(e.get("hreflang") or []), None, None]
            m = e.get("meta")
            if not isinstance(m, dict):
                row[5] = row[8] = NOT_RECORDED_TAGS
                yield row + [f"version {e.get('v')}: meta, social tags and scripts not recorded"]
                continue
            og, tw = m.get("og") or {}, m.get("twitter") or {}
            other = m.get("other") or []
            row[5], row[8] = m.get("keywords"), m.get("viewport")
            row[9:16] = [og.get(k) for k in ("og:title", "og:description", "og:image", "og:url", "og:type", "og:locale",
                                             "og:site_name")]
            row[16] = tw.get("twitter:card")
            row[17] = ", ".join(x.get("name") or "" for x in other) or None
            row[18] = ", ".join(x.get("name") or "" for x in other if x.get("empty")) or None
            row[19] = ", ".join(m.get("tag_manager_ids") or []) or None
            row[24], row[25] = m.get("scripts"), m.get("scripts_external")
            cut = sorted(set(e.get("truncated") or []) & {"meta_other", "tag_ids"})
            yield row + ["yes" + (f" (lists cut: {', '.join(cut)})" if cut else "")]
    finally:
        c.close()


def _relations_recorded(db_path: str) -> bool:
    """Whether this check stored canonical / mobile / hreflang relationships at all (qc_seo_relations exists)."""
    from qc6.sqlite_ro import ro_uri
    if not os.path.exists(db_path):
        return False
    c = sqlite3.connect(ro_uri(db_path), uri=True, timeout=5)
    try:
        return bool(c.execute("SELECT 1 FROM sqlite_master WHERE name = 'qc_seo_relations'").fetchone())
    finally:
        c.close()


NOT_RECORDED = ("Not tested: this check has no relationship data (its crawl file is missing, or the check was made "
                "before canonical, mobile and hreflang comparison existed).")
EMPTY_RELATION = {
    "canonical": "No page in this check names another page as its canonical (each is self-canonical or has none), so there "
                 "is nothing to compare.",
    "mobile": "No page in this check names a separate mobile version (rel=alternate with a media query), so there is "
              "nothing to compare.",
    "hreflang": "No page in this check has hreflang annotations, so there is nothing to compare.",
}


CHART_STATE_COLOURS = {S.FAIL: "#B3261E", S.WARNING: "#C98A00", S.NOT_TESTED: "#55626C", S.PASS: "#1B6650",
                       S.NOT_APPLICABLE: "#B8C2C8"}


def _state_chart(wb: Any, ws: Any, categories: List[Dict[str, Any]]) -> bool:
    """D4: one stacked bar per element from the Elements sheet's own cells (results by state). Drawn only when there is
    something to show: at least one element and at least one counted result. Placed right of the table."""
    n = len(categories)
    if not n or not any(c["counts"][s] for c in categories for s in S.STATES):
        return False
    ch = wb.add_chart({"type": "bar", "subtype": "stacked"})
    for i, s in enumerate(S.STATES, start=1):
        ch.add_series({"name": ["Elements", 0, i], "categories": ["Elements", 1, 0, n, 0], "values": ["Elements", 1, i, n, i],
                       "fill": {"color": CHART_STATE_COLOURS[s]}, "border": {"none": True}, "gap": 60})
    ch.set_title({"name": "Results by element (rule checks per page)", "name_font": {"size": 11, "bold": True}})
    ch.set_x_axis({"name": "Rule results", "num_format": "#,##0", "major_gridlines": {"visible": True, "line": {"color": "#D3DCE1"}}})
    ch.set_y_axis({"reverse": True})
    ch.set_legend({"position": "bottom"})
    ch.set_size({"width": 640, "height": max(260, 26 * n + 120)})
    ws.insert_chart(1, 7, ch, {"x_offset": 12, "y_offset": 4, "object_position": 3})
    return True


def write_xlsx(path: str, site: Dict[str, Any], summ: Dict[str, Any], db_path: str) -> None:
    import itertools
    from qc6 import sheet_safe
    from qc6 import xlsx_style as X
    wb = sheet_safe.xlsx_workbook(path, {"constant_memory": True, "strings_to_urls": False, "strings_to_formulas": False,
                                    "strings_to_numbers": False})
    st = X.XwStyle(wb)                                   # Phase 3.3: the shared look (qc6.xlsx_style)
    date_fmt = st.date                                   # D4 (Phase 3.1): date cells, one format
    sheets: Dict[str, Any] = {}
    split: List[Any] = []                                # FU-01: (list, rows, its sheets) for lists over several sheets
    summary_rows = 0

    def sheet(name: str, header: List[str], rows: Iterable[List[Any]], widths: Optional[List[int]] = None,
              empty: str = "", palettes: Optional[Dict[int, Dict[str, Any]]] = None) -> int:
        """Writes every row. Past Excel's row limit the list goes on over a new sheet with the same header (name_2,
        name_3 ..., as the report package does; FU-01: xlsxwriter used to drop those rows without a word)."""
        kv = name == "Summary"
        lc = X.link_column(header)
        first: List[List[Any]] = []
        rest: Iterable[List[Any]] = rows
        small = False
        if lc is not None:                               # D5: links only on sheets with at most LINK_MAX_ROWS rows
            first, rest, small = X.peek(rows)
        write = st.row_writer(header, lc if small else None, kv=kv)
        parts: List[List[Any]] = []                      # [worksheet, data rows on it]

        def new_part():
            k = len(parts) + 1
            w = wb.add_worksheet((name if k == 1 else f"{name[:27]}_{k}")[:31])
            if k == 1:
                sheets[name] = w
            st.list_sheet(w, header, widths)
            parts.append([w, 0])
            return w
        ws = new_part()
        r = total = 0
        for row in itertools.chain(first, rest):
            if r >= SHEET_MAX_ROWS - 1:
                ws, r = new_part(), 0
            r += 1
            total += 1
            parts[-1][1] = r
            dt = sheet_dates.to_excel(row[1]) if kv and len(row) > 1 else None   # ISO text dates of the check
            if dt is not None:
                ws.write(r, 0, cell(row[0]))
                ws.write_datetime(r, 1, dt, date_fmt)
            else:
                write(ws, r, [cell(v) for v in row])
            if not total % YIELD_ROWS:
                time.sleep(YIELD_S)
        for w, k in parts:
            if k and not kv:
                st.autofilter(w, 0, k, len(header))
            for col, palette in (palettes or {}).items():
                st.rules(w, 1, k, col, palette)
        if not total and empty:
            st.empty_state(parts[0][0], 1, empty)
        if len(parts) > 1:
            split.append((name, total, [w.name for w, _ in parts]))
        return total

    ch, cv = summ["check"], summ["coverage"]
    info = [("Site", site["name"]), ("Address", site.get("base_url")), ("Check", ch["id"]), ("Kind", ch["kind"]), ("Status", ch["status"]),
            (f"Started ({timezones.label()})", ch.get("started_at")), (f"Finished ({timezones.label()})", ch.get("finished_at")),
            (f"Report made ({timezones.label()})", datetime.now(timezone.utc)),
            ("Health score of the check", ch.get("score")), ("Spot check", ch.get("spot")),
            ("SEO record", "yes" if cv["recorded"] else "no: rules without a finding read Not tested"),
            ("Whole site", (ch.get("record") or {}).get("whole")), ("Pages", cv["pages"]),
            ("Pages with a conclusive answer", cv["pages_with_answer"]), ("HTML pages extracted", cv["pages_extracted"]),
            ("SEO problems found", summ["issue_count"])] + [(f"Element results: {STATE_LABEL[s]}", summ["totals"][s]) for s in S.STATES]
    for d in (summ.get("scorecard") or {}).get("dimensions", ()):
        info.append((f"{d['label']} score (informational)",
                     "not tested" if d["score"] is None else f"{round(d['score'])} of 100, {d['coverage']}% of its weight tested"))
    st.set_properties(X.properties(f"SEO workbook - {site.get('name') or ''} - check #{ch['id']}", str(site.get("name") or ""),
                                   ch["id"], "SEO workbook"))
    recorded = _relations_recorded(db_path)
    summary_rows = sheet("Summary", ["Item", "Value"], [list(x) for x in info], [34, 60])
    sheet("Elements", ["Element", *[STATE_LABEL[s] for s in S.STATES]],
          ([c["label"], *[c["counts"][s] for s in S.STATES]] for c in summ["categories"]), [22] + [14] * 5)
    _state_chart(wb, sheets["Elements"], summ["categories"])
    sc = summ.get("scorecard")
    if sc:                                               # SEO / GEO / AEO scores (qc6.search_scorecard), informational
        from qc6 import search_scorecard as SC
        sheet("SEO GEO AEO scores", SC.SUMMARY_HEADER, SC.summary_rows(sc), SC.SUMMARY_WIDTHS)
        sheet("Score rules", SC.RULES_HEADER, SC.rule_rows(sc), SC.RULES_WIDTHS, palettes={3: X.SEVERITY})
        sheet("Fix first", SC.BLOCKER_HEADER, SC.blocker_rows(sc), SC.BLOCKER_WIDTHS,
              empty="No critical or high problem fails in this check.", palettes={0: X.SEVERITY})
        sheet("AI crawlers", SC.CRAWLER_HEADER, SC.crawler_rows(sc), SC.CRAWLER_WIDTHS)
    sheet("Rules", ["Element", "Rule", "Scored", *[STATE_LABEL[s] for s in S.STATES], "Not tested: reasons"],
          ([c["label"], r["rule"], "yes" if r["scored"] else "no", *[r["counts"][s] for s in S.STATES],
            "; ".join(f"{k} {v}" for k, v in sorted(r["not_tested_reasons"].items(), key=lambda kv: -kv[1]))]
           for c in summ["categories"] for r in c["rules"]), [18, 34, 8] + [12] * 5 + [50])
    examples = {t["fix_id"]: " | ".join(x["page_url"] for x in t["examples"]) for t in summ["top_issues"]}
    sheet("SEO problems", ["Severity", "Problem", "Rule", "Element", "Pages", "Scored", "Fix", "Why", "Example pages"],
          ([t["severity"], t["title"], t["rule"], t["category"], t["pages"], "yes" if t["scored"] else "no", t["recommendation"], t["why"],
            examples.get(t["fix_id"], "")] for t in summ["issues"]), [10, 50, 30, 14, 8, 8, 60, 60, 60],
          empty="No SEO problems were found in this check.", palettes={0: X.SEVERITY})
    labels = [c["label"] for c in summ["categories"]]
    sheet("Pages", ["Page", "HTTP status", *labels],
          ([p[0], p[1], *[STATE_LABEL[s] for s in p[2:]]] for p in summ["pages"]), [70, 10] + [14] * len(labels),
          empty="No pages in this check.", palettes={2 + i: X.SEO_STATE for i in range(len(labels))})
    sheet("SEO tags", SEO_TAG_HEADER, _seo_tag_rows(db_path), SEO_TAG_WIDTHS,
          empty="No HTML page's SEO elements were recorded in this check (its crawl file is missing, or the check was "
                "made before QC kept them).")
    sheet("Canonical", ["Page", "Canonical target", "Verdict", "Why", "Page title", "Target title", "Title similarity",
                        "H1 similarity", "Text distance (bits)", "Pages sharing it"], _relation_rows(db_path, "canonical"), [60, 60, 12, 60],
          empty=EMPTY_RELATION["canonical"] if recorded else NOT_RECORDED)
    sheet("Mobile", ["Desktop page", "Mobile page", "Verdict", "Why", "Media", "Other host", "Differences"],
          _relation_rows(db_path, "mobile"), [60, 60, 14, 60, 30, 10, 40],
          empty=EMPTY_RELATION["mobile"] if recorded else NOT_RECORDED)
    sheet("Hreflang", ["Page", "hreflang", "Target", "Verdict", "Target's lang", "Versions named"],
          _relation_rows(db_path, "hreflang"), [60, 10, 60, 14, 12, 14],
          empty=EMPTY_RELATION["hreflang"] if recorded else NOT_RECORDED)
    if split:                                            # FU-01: say on the Summary which lists go on over more sheets
        r = summary_rows + 1
        for name, total, names in split:
            r += 1
            sheets["Summary"].write(r, 0, f"{name}: sheets")
            sheets["Summary"].write(r, 1, f"{total:,} rows over {len(names)} sheets ({', '.join(names)}): Excel holds "
                                          f"{SHEET_MAX_ROWS - 1:,} rows a sheet; nothing is left out")
    wb.close()
    X.compact(path, "seo")                               # Phase 3.4: only when the setting enables this kind
