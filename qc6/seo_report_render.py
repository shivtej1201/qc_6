"""SEO-1d: the SEO report as HTML (printed to PDF by qc6.report.to_pdf) and as an Excel workbook.

Everything shown comes from seo_report.summary() or seo_status.page_status(): stored states, counts, the fixes' own
texts and stored evidence. Text is HTML-escaped; spreadsheet cells that a spreadsheet would run as a formula are
prefixed with an apostrophe (as in qc6.export).
"""
from __future__ import annotations

import html
import json
import os
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from qc6 import seo_status as S
from qc6 import sheet_dates

# The workbook is written by XlsxWriter, pure Python, in a worker thread of the API process. Its many small file writes
# keep re-taking the interpreter lock, so the event loop can wait hundreds of ms for it (measured at 10K pages). Every
# YIELD_ROWS rows the writer sleeps briefly, which hands the lock to the waiting event loop.
YIELD_ROWS = 200                     # measured at 10K pages: no loop delay over 50 ms, build about 8 % slower
YIELD_S = 0.001
STATE_LABEL = {S.FAIL: "Fail", S.WARNING: "Warning", S.NOT_TESTED: "Not tested", S.PASS: "Pass", S.NOT_APPLICABLE: "Not applicable"}
STATE_COLOR = {S.FAIL: "#B42318", S.WARNING: "#B54708", S.NOT_TESTED: "#8A969C", S.PASS: "#067647", S.NOT_APPLICABLE: "#C9D2D0"}
SEV_COLOR = {"critical": "#B42318", "high": "#C4320A", "medium": "#B54708", "low": "#3E6A8A"}
STATUS_TEXT = {"completed": "", "failed": "This check did not finish (it failed). Pages it didn't answer for read Not tested.",
               "cancelled": "This check was cancelled before it finished. Pages it didn't answer for read Not tested."}


def e(v: Any) -> str:
    return html.escape("" if v is None else str(v), quote=True)


def n(v: Any) -> str:
    if v is None:
        return "—"
    try:
        return f"{int(v):,}"
    except (TypeError, ValueError):
        return e(v)


def _when(iso: Optional[str]) -> str:
    if not iso:
        return "—"
    try:
        return datetime.fromisoformat(iso).astimezone(timezone.utc).strftime("%d %b %Y, %H:%M UTC")
    except ValueError:
        return e(iso)


CSS = """
@page { size: A4; margin: 16mm 14mm; }
* { box-sizing: border-box; }
body { font: 10.5pt/1.45 "Segoe UI", system-ui, -apple-system, "Helvetica Neue", Arial, sans-serif; color: #14212B; margin: 0; background: #fff; }
header { display: flex; justify-content: space-between; align-items: flex-end; gap: 16px; border-bottom: 2px solid #008C83; padding-bottom: 10px; margin-bottom: 14px; }
h1 { font-size: 20pt; margin: 0; line-height: 1.1; } h2 { font-size: 12.5pt; margin: 0 0 8px; } h3 { font-size: 10.5pt; margin: 10px 0 4px; }
.kicker { text-transform: uppercase; letter-spacing: .08em; font-size: 8pt; color: #5E6D74; margin: 0 0 4px; }
.sub, .muted { color: #4A5A63; font-size: 9pt; margin: 4px 0 0; }
.banner { border: 1px solid #B54708; background: #FFFAEB; padding: 8px 10px; border-radius: 6px; margin: 0 0 12px; font-size: 9.5pt; }
.score { text-align: right; } .score b { display: block; font-size: 30pt; line-height: 1; color: #008C83; } .score span { font-size: 8.5pt; color: #4A5A63; }
section { margin: 0 0 16px; }
table { border-collapse: collapse; width: 100%; }
.grid th { text-align: left; font-size: 8pt; text-transform: uppercase; letter-spacing: .05em; color: #5E6D74; border-bottom: 1px solid #D8E0DE; padding: 4px 6px; }
.grid td { border-bottom: 1px solid #EEF2F1; padding: 4px 6px; vertical-align: top; }
.grid tr { page-break-inside: avoid; }
.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.mono { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 8.5pt; word-break: break-all; }
.bar { display: flex; gap: 2px; height: 8px; min-width: 120px; }
.bar i { display: block; height: 8px; border-radius: 2px; }
.key { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 8.5pt; color: #4A5A63; margin: 0 0 6px; }
.key i { display: inline-block; width: 8px; height: 8px; border-radius: 2px; margin-right: 5px; }
.tag { font-size: 8pt; border: 1px solid #C9D2D0; border-radius: 10px; padding: 0 6px; color: #4A5A63; white-space: nowrap; }
.facts { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }
.facts div { border: 1px solid #D8E0DE; border-radius: 6px; padding: 8px; } .facts b { display: block; font-size: 14pt; } .facts span { font-size: 8.5pt; color: #4A5A63; }
footer { border-top: 1px solid #D8E0DE; padding-top: 8px; color: #5E6D74; font-size: 8pt; }
"""


def _bar(counts: Dict[str, int]) -> str:
    total = sum(counts.values()) or 1
    return "<div class='bar' aria-hidden='true'>" + "".join(
        f"<i style='width:{counts[s] * 100 / total:.2f}%;background:{STATE_COLOR[s]}'></i>" for s in S.STATES if counts.get(s)) + "</div>"


def _key() -> str:
    return "<p class='key'>" + "".join(f"<span><i style='background:{STATE_COLOR[s]}'></i>{STATE_LABEL[s]}</span>" for s in S.STATES) + "</p>"


def _counts_cells(c: Dict[str, int]) -> str:
    return "".join(f"<td class='num'>{n(c.get(s, 0))}</td>" for s in S.STATES)


def _head(site: Dict[str, Any], summ: Dict[str, Any], audience: str) -> str:
    ch, now = summ["check"], datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M UTC")
    rec = ch.get("record") or {}
    score = ch.get("score")
    title = "SEO report" if audience == "executive" else "Technical SEO report"
    out = [f"""<header><div><p class="kicker">{title}</p><h1>{e(site['name'])}</h1>
      <p class="sub">{e(site.get('base_url'))} · check #{e(ch['id'])} ({e(ch['kind'])}, {e(ch['status'])}),
      started {_when(ch.get('started_at'))}, finished {_when(ch.get('finished_at'))}</p>
      <p class="sub">Report made {e(now)} from that check's stored data. It shows the site as it was at that check.</p></div>
      <div class="score"><b>{round(score) if isinstance(score, (int, float)) else '—'}</b><span>health score of the check</span></div></header>"""]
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


def _coverage(summ: Dict[str, Any]) -> str:
    cv, t = summ["coverage"], summ["totals"]
    return ("<section><h2>Coverage</h2><div class='facts'>"
            f"<div><b>{n(cv['pages'])}</b><span>pages in the check</span></div>"
            f"<div><b>{n(cv['pages_with_answer'])}</b><span>pages read with a conclusive answer</span></div>"
            f"<div><b>{n(cv['pages_extracted'])}</b><span>HTML pages with SEO elements extracted</span></div>"
            f"<div><b>{n(summ['issue_count'])}</b><span>SEO problems found</span></div></div>"
            "<p class='muted'>Pages without a conclusive answer: "
            + (", ".join(f"{e(k.replace('_', ' '))} {n(v)}" for k, v in cv["outcomes"].items() if k != "inspected") or "none")
            + f". Element results over all pages: {', '.join(f'{STATE_LABEL[s]} {n(t[s])}' for s in S.STATES)}.</p></section>")


def _elements(summ: Dict[str, Any]) -> str:
    rows = "".join(f"<tr><td>{e(c['label'])}</td><td>{_bar(c['counts'])}</td>{_counts_cells(c['counts'])}</tr>" for c in summ["categories"])
    return ("<section><h2>SEO elements: pages in each state</h2>" + _key()
            + "<table class='grid'><tr><th>Element</th><th>Spread</th>" + "".join(f"<th class='num'>{STATE_LABEL[s]}</th>" for s in S.STATES)
            + "</tr>" + rows + "</table><p class='muted'>Each page's element takes its worst rule's state; the page screen shows the same.</p></section>")


def _top(summ: Dict[str, Any], technical: bool) -> str:
    if not summ["top_issues"]:
        return "<section><h2>Top SEO problems</h2><p class='muted'>No SEO problem was found in this check.</p></section>"
    rows = []
    for t in summ["top_issues"]:
        ex = ""
        if technical and t["examples"]:
            ex = "<br>" + "".join(f"<span class='mono'>{e(x['page_url'])}</span>" + (f" <span class='muted'>{e(x['detail'])}</span>" if x["detail"] else "") + "<br>"
                                  for x in t["examples"])
        rows.append(f"<tr><td><b style='color:{SEV_COLOR.get(t['severity'], '#14212B')}'>{e(t['severity'].title())}</b></td>"
                    f"<td><b>{e(t['title'])}</b>{'' if t['scored'] else ' <span class=tag>Not scored</span>'}"
                    f"<br><span class='muted'>{e(t['recommendation'][:240])}</span>{ex}</td>"
                    f"<td class='num'>{n(t['pages'])}</td><td class='mono'>{e(t['rule'])}</td></tr>")
    more = summ["issue_count"] - len(summ["top_issues"])
    return ("<section><h2>Top SEO problems</h2><table class='grid'><tr><th>Severity</th><th>Problem and fix</th><th class='num'>Pages</th><th>Rule</th></tr>"
            + "".join(rows) + "</table>" + (f"<p class='muted'>{n(more)} more in the workbook.</p>" if more > 0 else "") + "</section>")


def _recs(summ: Dict[str, Any]) -> str:
    if not summ["recommendations"]:
        return ""
    return ("<section><h2>What to do first</h2><ol>" + "".join(f"<li><b>{e(r['text'])}</b><br><span class='muted'>{e(r['why'])}</span></li>"
                                                               for r in summ["recommendations"]) + "</ol>"
            "<p class='muted'>The fixes' own advice, most severe first.</p></section>")


def _patterns(summ: Dict[str, Any]) -> str:
    c, m, h = summ["canonical"], summ["mobile"], summ["hreflang"]
    cp = c["pages"]
    rel = c["relations"]
    return ("<section><h2>Canonical, mobile and language patterns</h2><table class='grid'>"
            f"<tr><td>Canonical tags</td><td>none {n(cp['none'])} · names itself {n(cp['self'])} · another page on this host {n(cp['same_host'])} · another host {n(cp['other_host'])}</td></tr>"
            f"<tr><td>Canonical targets compared</td><td>same {n(rel.get('same', 0))} · variant {n(rel.get('variant', 0))} · clearly different {n(rel.get('mismatch', 0))} · "
            f"mixed signals {n(rel.get('review', 0))} · target not checked {n(rel.get('not_tested', 0))} · target unusable {n(rel.get('target_unusable', 0))} · mobile pair {n(rel.get('mobile_pair', 0))}</td></tr>"
            f"<tr><td>Loops and shared canonicals</td><td>{n(c['loop_pages'])} pages in canonical loops · {n(c['shared_groups'])} canonicals shared by many unrelated pages</td></tr>"
            f"<tr><td>Mobile versions</td><td>pairs confirmed {n(m.get('pair_ok', 0))} · pairs that differ {n(m.get('pair_mismatch', 0))} · "
            f"canonical doesn't point back {n(m.get('not_reciprocal', 0))} · mobile page not checked {n(m.get('not_tested', 0))}</td></tr>"
            f"<tr><td>Language versions (hreflang)</td><td>{n(h['pages'])} pages name {n(h['annotations'])} versions · {n(h['mismatched'])} declare another language · "
            f"{n(h['not_tested'])} not checked</td></tr></table></section>")


def _rules(summ: Dict[str, Any]) -> str:
    rows = []
    for c in summ["categories"]:
        for r in c["rules"]:
            nt = r["not_tested_reasons"]
            why = ", ".join(f"{e(S.REASONS.get(k, k))[:60]} ({n(v)})" for k, v in sorted(nt.items(), key=lambda kv: -kv[1])[:2])
            rows.append(f"<tr><td>{e(c['label'])}</td><td class='mono'>{e(r['rule'])}{'' if r['scored'] else ' <span class=tag>Not scored</span>'}</td>"
                        f"{_counts_cells(r['counts'])}<td class='muted'>{why}</td></tr>")
    return ("<section><h2>Every SEO rule</h2><table class='grid'><tr><th>Element</th><th>Rule</th>"
            + "".join(f"<th class='num'>{STATE_LABEL[s]}</th>" for s in S.STATES) + "<th>Main reasons for Not tested</th></tr>"
            + "".join(rows) + "</table></section>")


def render_site_html(site: Dict[str, Any], summ: Dict[str, Any], audience: str = "executive") -> str:
    technical = audience == "technical"
    parts = [_head(site, summ, audience), _coverage(summ), _elements(summ), _top(summ, technical), _recs(summ)]
    if technical:
        parts += [_patterns(summ), _rules(summ)]
    parts.append("<footer>Made by CrawlPulse QC from the check's own stored data; no page was fetched again. Rules marked "
                 "Not scored are shown but don't change the health score. Not tested means the check had no conclusive evidence.</footer>")
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>{e(site['name'])} SEO report, check {e(summ['check']['id'])}</title>"
            f"<style>{CSS}</style></head><body>{''.join(parts)}</body></html>")


def render_page_html(site: Dict[str, Any], ps: Dict[str, Any], check: Dict[str, Any]) -> str:
    """One page's SEO report: its 12 elements, rules, findings with the fixes' advice, and its related pages."""
    now = datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M UTC")
    parts = [f"""<header><div><p class="kicker">Page SEO report</p><h1 class="mono" style="font-size:13pt">{e(ps['url'])}</h1>
      <p class="sub">{e(site['name'])} · check #{e(check['id'])} ({e(check['status'])}), finished {_when(check.get('finished_at'))} · made {e(now)}</p></div></header>"""]
    if STATUS_TEXT.get(check["status"]):
        parts.append(f"<p class='banner'>{STATUS_TEXT[check['status']]}</p>")
    if not ps.get("recorded"):
        parts.append("<p class='banner'>This check has no SEO record for this page: rules without a finding read Not tested.</p>")
    parts.append("<section><h2>Elements</h2>" + _key() + "<table class='grid'><tr><th>Element</th><th>State</th><th>What the page has</th></tr>"
                 + "".join(f"<tr><td>{e(c['label'])}</td><td><b style='color:{STATE_COLOR[c['state']]}'>{STATE_LABEL[c['state']]}</b></td>"
                           f"<td class='muted'>{'; '.join(e(a['label']) + ': ' + e(a['value']) for a in c['actual'])}</td></tr>" for c in ps["categories"])
                 + "</table></section>")
    rows = []
    for c in ps["categories"]:
        for r in c["rules"]:
            if r["state"] == S.PASS or r["state"] == S.NOT_APPLICABLE and not r["findings"]:
                continue
            fx = "".join(f"<br><b>{e(f['title'])}</b> <span class='muted'>{e(f['detail'])}</span><br><span class='muted'>{e(f['recommendation'])}</span>"
                         for f in r["findings"])
            rows.append(f"<tr><td>{e(c['label'])}</td><td class='mono'>{e(r['rule'])}{'' if r['scored'] else ' <span class=tag>Not scored</span>'}</td>"
                        f"<td><b style='color:{STATE_COLOR[r['state']]}'>{STATE_LABEL[r['state']]}</b>"
                        f"{(' — ' + e(r['reason_text'])) if r['reason_text'] else ''}{fx}</td></tr>")
    parts.append("<section><h2>Rules that didn't pass</h2>" + ("<table class='grid'><tr><th>Element</th><th>Rule</th><th>State and evidence</th></tr>" + "".join(rows) + "</table>"
                                                               if rows else "<p class='muted'>Every rule passed or doesn't apply to this page.</p>") + "</section>")
    rel = ps.get("relations") or {}
    rl = []
    if rel.get("canonical"):
        c = rel["canonical"]
        rl.append(f"<tr><td>Canonical target</td><td class='mono'>{e(c['target_url'])}</td><td>{e(c['verdict'])}: {e(c.get('explanation'))}</td></tr>")
    for m in rel.get("mobile") or []:
        rl.append(f"<tr><td>Mobile version</td><td class='mono'>{e(m['desktop_url'])} → {e(m['mobile_url'])}</td><td>{e(m['verdict'])}: {e(m.get('explanation'))}</td></tr>")
    for h in rel.get("hreflang") or []:
        rl.append(f"<tr><td>hreflang {e(h['lang'])}</td><td class='mono'>{e(h['target_url'])}</td><td>{e(h['verdict'])}: {e(h.get('explanation'))} (page says lang={e(h.get('target_lang') or '—')})</td></tr>")
    if rel.get("named_by_count"):
        rl.append(f"<tr><td>Named as canonical by</td><td colspan='2'>{n(rel['named_by_count'])} pages</td></tr>")
    parts.append("<section><h2>Related pages</h2>" + ("<table class='grid'>" + "".join(rl) + "</table>" if rl else "<p class='muted'>None recorded.</p>") + "</section>")
    parts.append("<footer>From the check's stored data. Not tested means the check had no conclusive evidence for that rule on this page.</footer>")
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>Page SEO report</title><style>{CSS}</style></head>"
            f"<body>{''.join(parts)}</body></html>")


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


def write_xlsx(path: str, site: Dict[str, Any], summ: Dict[str, Any], db_path: str) -> None:
    import xlsxwriter
    wb = xlsxwriter.Workbook(path, {"constant_memory": True, "strings_to_urls": False, "strings_to_formulas": False,
                                    "strings_to_numbers": False})
    bold = wb.add_format({"bold": True})
    date_fmt = wb.add_format({"num_format": sheet_dates.DATE_FORMAT, "align": "left"})     # D4: date cells, one format

    def sheet(name: str, header: List[str], rows: Iterable[List[Any]], widths: Optional[List[int]] = None) -> None:
        ws = wb.add_worksheet(name)
        for i, w in enumerate(widths or []):
            ws.set_column(i, i, w)
        ws.write_row(0, 0, header, bold)
        ws.freeze_panes(1, 0)
        r = 0
        for r, row in enumerate(rows, start=1):
            for i, v in enumerate(row):
                dt = sheet_dates.to_excel(v) if name == "Summary" and i == 1 else None   # ISO text dates of the check
                if dt is not None:
                    ws.write_datetime(r, i, dt, date_fmt)
                else:
                    ws.write(r, i, cell(v))
            if not r % YIELD_ROWS:
                time.sleep(YIELD_S)
        if r:
            ws.autofilter(0, 0, r, len(header) - 1)

    ch, cv = summ["check"], summ["coverage"]
    info = [("Site", site["name"]), ("Address", site.get("base_url")), ("Check", ch["id"]), ("Kind", ch["kind"]), ("Status", ch["status"]),
            ("Started (UTC)", ch.get("started_at")), ("Finished (UTC)", ch.get("finished_at")),
            ("Report made (UTC)", datetime.now(timezone.utc)),
            ("Health score of the check", ch.get("score")), ("Spot check", ch.get("spot")),
            ("SEO record", "yes" if cv["recorded"] else "no: rules without a finding read Not tested"),
            ("Whole site", (ch.get("record") or {}).get("whole")), ("Pages", cv["pages"]),
            ("Pages with a conclusive answer", cv["pages_with_answer"]), ("HTML pages extracted", cv["pages_extracted"]),
            ("SEO problems found", summ["issue_count"])] + [(f"Element results: {STATE_LABEL[s]}", summ["totals"][s]) for s in S.STATES]
    sheet("Summary", ["Item", "Value"], [list(x) for x in info], [34, 60])
    sheet("Elements", ["Element", *[STATE_LABEL[s] for s in S.STATES]],
          ([c["label"], *[c["counts"][s] for s in S.STATES]] for c in summ["categories"]), [22] + [14] * 5)
    sheet("Rules", ["Element", "Rule", "Scored", *[STATE_LABEL[s] for s in S.STATES], "Not tested: reasons"],
          ([c["label"], r["rule"], "yes" if r["scored"] else "no", *[r["counts"][s] for s in S.STATES],
            "; ".join(f"{k} {v}" for k, v in sorted(r["not_tested_reasons"].items(), key=lambda kv: -kv[1]))]
           for c in summ["categories"] for r in c["rules"]), [18, 34, 8] + [12] * 5 + [50])
    examples = {t["fix_id"]: " | ".join(x["page_url"] for x in t["examples"]) for t in summ["top_issues"]}
    sheet("SEO problems", ["Severity", "Problem", "Rule", "Element", "Pages", "Scored", "Fix", "Why", "Example pages"],
          ([t["severity"], t["title"], t["rule"], t["category"], t["pages"], "yes" if t["scored"] else "no", t["recommendation"], t["why"],
            examples.get(t["fix_id"], "")] for t in summ["issues"]), [10, 50, 30, 14, 8, 8, 60, 60, 60])
    labels = [c["label"] for c in summ["categories"]]
    sheet("Pages", ["Page", "HTTP status", *labels],
          ([p[0], p[1], *[STATE_LABEL[s] for s in p[2:]]] for p in summ["pages"]), [70, 10] + [14] * len(labels))
    sheet("Canonical", ["Page", "Canonical target", "Verdict", "Why", "Page title", "Target title", "Title similarity",
                        "H1 similarity", "Text distance (bits)", "Pages sharing it"], _relation_rows(db_path, "canonical"), [60, 60, 12, 60])
    sheet("Mobile", ["Desktop page", "Mobile page", "Verdict", "Why", "Media", "Other host", "Differences"],
          _relation_rows(db_path, "mobile"), [60, 60, 14, 60, 30, 10, 40])
    sheet("Hreflang", ["Page", "hreflang", "Target", "Verdict", "Target's lang", "Versions named"],
          _relation_rows(db_path, "hreflang"), [60, 10, 60, 14, 12, 14])
    wb.close()
