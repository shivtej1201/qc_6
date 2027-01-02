"""The whole report of one check in ONE sheet: CSV, or Excel (.xlsx, one worksheet). Small on purpose:

  1. Summary            site, check, pages, health and its areas, open fixes by severity, changes since the check before,
                        visits, journeys
  2. Problems           one row per problem: severity, what's wrong, pages, status, owner, why it matters, how to fix
  3. Pages and problems one row per page x problem: the page, its answer and type, the problem (by its number in part 2),
                        what was found, and a remark: new in this check, or the earlier dates it was already found

The long texts appear once per problem (part 2), never repeated per page row, which keeps a 3,00,000-page report small.
Text cells that a spreadsheet would run as a formula get a leading apostrophe.
"""
from __future__ import annotations

import csv
import io
import os
import tempfile
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Dict, Iterable, List, Optional, Tuple

from qc6 import xlsx_style
from qc6 import sheet_dates
from qc6.history import remark

SEV_ORDER = "CASE f.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END"
DETAIL_HEADER = ["Page", "Answer", "Page type", "Problem no.", "Severity", "Problem", "Found", "Remarks", "Evidence type",
                 "Evidence source"]
EXCEL_MAX_ROWS = 1_048_576
# Phase 3.4 (D4): "Pages" is the number counted for the score; Pages Checked / Pages Found / Count Method say how.
# Phase 3.1: the fix's status is today's, also in the report of an earlier check, and the header says so.
PROBLEM_HEADER = ["Problem no.", "Severity", "What's wrong", "Pages", "Pages Checked", "Pages Found", "Count Method", "Status now",
                  "Owner", "First found", "Why it matters", "How to fix", "How we'll know", "Evidence type"]
WRAP_COLS = (2, 6, 10, 11, 12)                     # long texts in the problems table


async def run_counts(pool, run_id: int) -> Dict[int, Any]:
    """Phase 3.4: fix id -> this check's count record (qc6.fix_counts), or None for every fix of a check made before
    3.4 ("Count method not recorded"). Raises FixCountsMissing for a 3.4+ check missing a record: no fallback."""
    from qc6 import fix_counts
    ids = [r["fix_id"] for r in await pool.fetch("SELECT DISTINCT fix_id FROM findings WHERE run_id = $1", run_id)]
    got = await fix_counts.lookup(pool, [(run_id, i) for i in ids])
    return {i: got[(run_id, i)] for i in ids}


async def severity_totals(pool, run_id: int, recs: Dict[int, Any]) -> Dict[str, Tuple[int, int, str]]:
    """severity -> (problems, pages, what the pages number is). 3.4+: the sum of pages counted for the score (from
    this check's records). Before 3.4: the distinct example pages, as before, labelled 'Count method not recorded'."""
    from qc6 import fix_counts
    if recs and all(v is None for v in recs.values()):
        return {r["severity"]: (r["n"], r["pages"], f"on {r['pages']:,} pages · {fix_counts.NOT_RECORDED}") for r in await pool.fetch(
            """SELECT f.severity, count(DISTINCT f.id) AS n, count(DISTINCT fd.page_url) AS pages FROM findings fd
               JOIN fixes f ON f.id = fd.fix_id WHERE fd.run_id = $1 GROUP BY f.severity""", run_id)}
    sev = {r["id"]: r["severity"] for r in await pool.fetch("SELECT id, severity FROM fixes WHERE id = ANY($1::bigint[])", list(recs))}
    out: Dict[str, List[Any]] = {}
    for fid, rec in recs.items():
        o = out.setdefault(sev[fid], [0, 0, False])
        o[0] += 1
        o[1] += rec["pages_counted"]
        o[2] = o[2] or rec["count_method"] == "projected"
    return {k: (n, p, f"{p:,} pages counted for the score" + (" (includes projected counts)" if pr else ""))
            for k, (n, p, pr) in out.items()}


def cell(v: Any) -> Any:
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    if isinstance(v, datetime):                  # CSV text dates stay as they were (UTC); workbooks use sheet_dates
        return v.strftime("%d %b %Y %H:%M")
    return "" if v is None else v


async def summary_rows(pool, site: Dict[str, Any], run_id: int) -> List[List[Any]]:
    from qc6.inventory import changes_since, previous_check
    run = await pool.fetchrow("SELECT * FROM runs WHERE id = $1", run_id)
    summ = run["summary"] or {}
    sc = await pool.fetchrow("SELECT score, dimensions, formula FROM score_snapshots WHERE run_id = $1", run_id)
    sev = await severity_totals(pool, run_id, await run_counts(pool, run_id))
    prev = await previous_check(pool, site["id"], run_id)
    ch = await changes_since(pool, run_id, prev)
    ev = {r["kind"]: r["n"] for r in await pool.fetch(
        """SELECT kind, count(DISTINCT fix_id) AS n FROM fix_events WHERE run_id = $1 AND kind IN ('found', 'verified', 'regressed')
           GROUP BY kind""", run_id)}
    visits = {r["status"]: r["n"] for r in await pool.fetch("SELECT status, count(*) AS n FROM visits WHERE run_id = $1 GROUP BY status", run_id)}
    jr = await pool.fetchrow("SELECT count(*) AS n, count(*) FILTER (WHERE status = 'passed') AS ok FROM journey_runs WHERE run_id = $1", run_id)
    spot = (run["options"] or {}).get("spot")
    rows: List[List[Any]] = [
        ["QC site quality report"],
        ["Site", site["name"]], ["Address", site["base_url"]],
        ["Check", f"#{run_id}" + (f" (spot check: {spot.get('label')})" if spot else "")],
        ["Started", run["started_at"]], ["Finished", run["finished_at"]],
        ["Report made", datetime.now(timezone.utc).replace(tzinfo=None)],
        ["Pages checked", summ.get("pages")],
        # the formula that check was scored with (stored with its score), not a fixed name
        [f"Health score ({sc['formula']})" if sc else "Health score",
         round(sc["score"], 1) if sc else "not scored (spot check)" if spot else ""],
    ]
    for k, v in ((sc["dimensions"] or {}).items() if sc else []):
        rows.append([f"  {k.title()}", v])
    for s in ("critical", "high", "medium", "low"):
        n, p, what = sev.get(s, (0, 0, "on 0 pages"))
        rows.append([f"{s.title()} problems", n, what])
    if prev:
        rows += [["Compared with", f"check #{prev}"], ["New pages", ch.get("new")], ["Pages gone", ch.get("gone")],
                 ["Pages that changed answer", ch.get("status_changed")]]
    rows += [["New problems in this check", ev.get("found", 0)], ["Confirmed fixed by this check", ev.get("verified", 0)],
             ["Came back in this check", ev.get("regressed", 0)]]
    if visits:
        rows.append(["Real-browser visits", sum(visits.values()), f"{visits.get('ok', 0)} loaded fine"])
    if jr and jr["n"]:
        rows.append(["Journeys", jr["n"], f"{jr['ok']} passed"])
    if summ.get("links") is not None:
        rows.append(["Links found", summ.get("links")])
    if summ.get("images") is not None:
        rows.append(["Images found", summ.get("images")])
    if summ.get("trust_gate"):
        rows.append(["Numbers add up (trust gate)", summ.get("trust_gate")])
    return rows


async def problem_rows(pool, run_id: int) -> List[List[Any]]:
    """One row per problem of this check. Phase 3.4: Pages = pages counted for the score, from this check's record;
    before 3.4 the example-row count as before, with 'Count method not recorded'."""
    from qc6 import fix_counts
    recs = await run_counts(pool, run_id)
    rows = await pool.fetch(f"""
        SELECT f.id, f.severity, COALESCE(fc.title, f.title) AS title, f.status, m.name AS owner,
               COALESCE(fc.texts, f.texts) AS texts,                                -- this check's texts (035)
               count(DISTINCT fd.page_url) AS pages,
               (SELECT min(coalesce(r.finished_at, r.started_at)) FROM fix_events e JOIN runs r ON r.id = e.run_id
                 WHERE e.fix_id = f.id AND e.kind = 'found') AS first_found
        FROM findings fd JOIN fixes f ON f.id = fd.fix_id LEFT JOIN members m ON m.id = f.owner_id
        LEFT JOIN fix_counts fc ON fc.run_id = fd.run_id AND fc.fix_id = f.id      -- this check's wording (033)
        WHERE fd.run_id = $1 GROUP BY f.id, m.name, fc.title, fc.texts ORDER BY {SEV_ORDER}, count(DISTINCT fd.page_url) DESC, f.id""", run_id)
    ev = {r["fix_id"]: r["t"] for r in await pool.fetch(
        """SELECT fd.fix_id, string_agg(DISTINCT m->>'type', ', ') AS t FROM findings fd
           CROSS JOIN LATERAL jsonb_array_elements(fd.evidence->'measurements') m
           WHERE fd.run_id = $1 AND jsonb_typeof(fd.evidence->'measurements') = 'array' GROUP BY fd.fix_id""", run_id)}
    out = []
    for r in rows:
        t = r["texts"] or {}
        rec = recs.get(r["id"])
        if rec is None:
            pages, chk, found = r["pages"], fix_counts.NOT_RECORDED, fix_counts.NOT_RECORDED
        else:
            pages, found = rec["pages_counted"], rec["pages_found"]
            chk = rec["pages_checked"] if rec["pages_checked"] is not None else "not applicable"
        out.append([r["id"], r["severity"].title(), r["title"], pages, chk, found, fix_counts.method(rec),
                    r["status"].replace("_", " "), r["owner"] or "",
                    r["first_found"], t.get("why", ""), t.get("fix", ""), t.get("verify", ""), ev.get(r["id"], "")])
    if any(v is not None for v in recs.values()):           # order by the number counted, as the list always was
        sev_rank = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}
        out.sort(key=lambda x: (sev_rank.get(x[1], 4), -x[3], x[0]))
    return out


DETAIL_SQL = f"""
    SELECT fd.page_url, p.http_status, t.name AS page_type, f.id AS fix_id, f.severity, COALESCE(fc.title, f.title) AS title, f.status,
           coalesce(nullif(fd.subject, ''), fd.evidence->>'value', '') AS found,
           h.first_seen, h.n, h.days,
           -- what kind of measurement backs this finding (qc6.evidence); empty when it has none, never guessed
           CASE WHEN jsonb_typeof(fd.evidence->'measurements') = 'array' THEN
             (SELECT string_agg(DISTINCT m->>'type', ', ') FROM jsonb_array_elements(fd.evidence->'measurements') m) END AS ev_type,
           CASE WHEN jsonb_typeof(fd.evidence->'measurements') = 'array' THEN
             (SELECT string_agg(DISTINCT m->>'source', ', ') FROM jsonb_array_elements(fd.evidence->'measurements') m) END AS ev_source
    FROM findings fd
    JOIN fixes f ON f.id = fd.fix_id
    LEFT JOIN fix_counts fc ON fc.run_id = fd.run_id AND fc.fix_id = fd.fix_id     -- this check's wording (033)
    LEFT JOIN pages p ON p.run_id = fd.run_id AND p.url = fd.page_url
    LEFT JOIN templates t ON t.id = p.template_id
    LEFT JOIN LATERAL (
        SELECT min(coalesce(r.finished_at, r.started_at)) AS first_seen, count(DISTINCT e.run_id) AS n,
               array_agg(DISTINCT coalesce(r.finished_at, r.started_at)) AS days
        FROM findings e JOIN runs r ON r.id = e.run_id AND r.status = 'completed'
        WHERE e.fix_id = fd.fix_id AND e.page_url = fd.page_url AND e.run_id < fd.run_id) h ON true
    WHERE fd.run_id = $1
    ORDER BY {SEV_ORDER}, f.id, fd.page_url"""


def _detail(r) -> List[Any]:
    h = {"dates": sorted(d for d in (r["days"] or []) if d), "first_seen": r["first_seen"], "checks": r["n"]} if r["n"] else None
    return [r["page_url"], r["http_status"] if r["http_status"] is not None else "no answer", r["page_type"] or "", r["fix_id"],
            r["severity"].title(), r["title"], r["found"] or "", short_remark(h), r["ev_type"] or "", r["ev_source"] or ""]


def short_remark(h) -> str:
    """'New' or 'Seen before: 20 Nov 2026, 21 Nov 2026 (first 20 Nov 2026, 3 checks)'. Compact: it's on every row."""
    if not h:
        return "New"
    full = remark(h)                                 # "Also found on A, B (first seen C, n earlier checks)"
    return full.replace("Also found on ", "Seen before: ").replace("first seen ", "first ").replace(" earlier check", " check")


async def rows(pool, site: Dict[str, Any], run_id: int, max_rows: Optional[int] = None) -> AsyncIterator[List[Any]]:
    """Every row of the single sheet, in order. Page rows stream from a server-side cursor (constant memory).
    max_rows (Excel's sheet limit): page rows stop there and the summary says so."""
    summ = await summary_rows(pool, site, run_id)
    detail_total = await pool.fetchval("SELECT count(*) FROM findings WHERE run_id = $1", run_id)
    probs = await problem_rows(pool, run_id)
    room = None
    if max_rows is not None:
        fixed = len(summ) + 4 + 4 + 3 + 1                 # summary, its headings, the note, the two section headings
        if fixed + len(probs) > max_rows:                 # even the problem list doesn't fit: keep what does
            keep = max(0, max_rows - fixed - 1)
            dropped = len(probs) - keep
            probs = probs[:keep] + [[f"… and {dropped:,} more problems: the CSV or ZIP download has them all."]]
        room = max(0, max_rows - fixed - len(probs))
        if detail_total > room:
            summ.insert(1, [f"NOTE: this sheet shows the first {room:,} of {detail_total:,} page rows (Excel's limit per sheet). "
                            "The CSV or ZIP download has every row."])
    for r in summ:
        yield r
    yield ["Page rows", detail_total]
    yield []
    yield ["PROBLEMS"]
    yield PROBLEM_HEADER
    for r in probs:
        yield r
    yield []
    yield ["PAGES AND PROBLEMS"]
    yield DETAIL_HEADER
    n = 0
    async with pool.acquire() as conn:
        async with conn.transaction():
            async for r in conn.cursor(DETAIL_SQL, run_id, prefetch=2000):
                if room is not None and n >= room:
                    break
                yield _detail(r)
                n += 1


async def csv_stream(pool, site: Dict[str, Any], run_id: int) -> AsyncIterator[bytes]:
    buf = io.StringIO()
    w = csv.writer(buf)
    yield "﻿".encode()                          # BOM: Excel opens UTF-8 CSV with the right characters
    n = 0
    async for r in rows(pool, site, run_id):
        w.writerow([cell(v) for v in r])
        n += 1
        if n % 2000 == 0:
            yield buf.getvalue().encode()
            buf.seek(0); buf.truncate()
    yield buf.getvalue().encode()


SEV_COLOURS = {k: v for k, v in xlsx_style.SEVERITY.items() if k != "Info"}     # Phase 3.3: the shared tokens
INK, MIST, LINE = xlsx_style.INK, xlsx_style.HEAD_FILL, xlsx_style.LINE


# ------------------------------------------------------------------ R2/R3: read live rows once, write off the event loop
def _unlink(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def _no_stamp(raw: List[Any]) -> List[Any]:
    """The row as it counts for the cache key: the build-time stamp is not an input."""
    return ["Report made"] if len(raw) == 2 and raw[0] == "Report made" else raw


async def _spill_rows(pool, site: Dict[str, Any], run_id: int) -> Tuple[str, str]:
    """Every row of the single sheet (as rows() gives them, types kept) into a private temporary file, one pickle per
    row, and the sha256 of those rows. The file is ours (mkstemp, read back only by _spilled) and deleted after use."""
    import hashlib
    import pickle
    fd, path = tempfile.mkstemp(suffix=".rows")
    h = hashlib.sha256()
    try:
        with os.fdopen(fd, "wb") as f:
            async for raw in rows(pool, site, run_id, max_rows=EXCEL_MAX_ROWS):
                b = pickle.dumps(raw, protocol=4)
                f.write(b)
                h.update(b if raw is _no_stamp(raw) else pickle.dumps(_no_stamp(raw), protocol=4))
    except BaseException:
        _unlink(path)
        raise
    return path, h.hexdigest()


def _spilled(path: str) -> Iterable[List[Any]]:
    import pickle
    with open(path, "rb") as f:
        while True:
            try:
                yield pickle.load(f)
            except EOFError:
                return


def _read_and_remove(path: str) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read()
    finally:
        _unlink(path)


async def xlsx_file(pool, site: Dict[str, Any], run_id: int) -> str:
    """The one-sheet Excel report as a temporary file (deleted by the caller after sending). Rows are read from the
    database first, then the file is written in a worker thread, so the event loop stays free (R3)."""
    import asyncio
    spill, _ = await _spill_rows(pool, site, run_id)

    def make() -> str:
        try:
            return _write_xlsx(_spilled(spill), site, run_id)
        finally:
            _unlink(spill)
    return await asyncio.to_thread(make)


async def xlsx_bytes(pool, site: Dict[str, Any], run_id: int) -> bytes:
    """The one-sheet Excel report, reused from an earlier request when every row it shows is the same (R2). The rows
    are always read fresh; only writing the file is saved. Concurrent identical requests share one build."""
    from qc6 import report_cache
    spill, digest = await _spill_rows(pool, site, run_id)

    def make() -> bytes:
        try:
            return _read_and_remove(_write_xlsx(_spilled(spill), site, run_id))
        finally:
            _unlink(spill)
    return await report_cache.cached("export_xlsx", [], [run_id, site.get("name"), digest], make, discard=lambda: _unlink(spill))


def _write_xlsx(source: Iterable[List[Any]], site: Dict[str, Any], run_id: int) -> str:
    """One worksheet, styled like a report: a title band, a summary card with a severity chart beside it, section bands,
    table headers with filters, severity colours and wrapped long texts. Written row by row in XlsxWriter's
    constant-memory mode to a temporary file, so 3,00,000 page rows stay cheap. Blocking: run in a thread."""
    from qc6 import sheet_safe
    fd, path = tempfile.mkstemp(suffix=".xlsx")
    os.close(fd)
    wb = sheet_safe.xlsx_workbook(path, {"constant_memory": True, "strings_to_urls": False, "strings_to_formulas": False,
                                    "strings_to_numbers": False})
    try:
        _fill_xlsx(wb, source, site, run_id)
        wb.close()
        xlsx_style.compact(path, "one_sheet")            # Phase 3.4: only when the setting enables this kind
    except BaseException:
        xlsx_style.discard(wb, path)                     # a failed export leaves nothing in the temp folder
        raise
    return path


def _fill_xlsx(wb, source: Iterable[List[Any]], site: Dict[str, Any], run_id: int) -> None:
    """The one-sheet report's content (_write_xlsx), written into wb."""
    wb.set_properties(xlsx_style.properties(f"QC report: {site.get('name') or ''}", str(site.get("name") or ""), run_id,
                                            "One-sheet report"))
    ws = wb.add_worksheet("QC report")
    ncol = 10
    widths = (60, 14, 22, 12, 12, 50, 30, 30, 60, 40)
    for i, w in enumerate(widths):
        ws.set_column(i, i, w)
    ws.hide_gridlines(2)
    ws.freeze_panes(0, 1)       # Phase 3.3: the page / item column stays in view (the tables start far below row 1)
    ws.set_landscape()
    ws.set_paper(9)
    ws.fit_to_pages(1, 0)
    ws.set_margins(left=0.4, right=0.4, top=0.5, bottom=0.5)
    ws.set_footer("&L&8QC V6 site quality report&R&8Page &P of &N")
    base = {"font_name": "Calibri", "font_size": 10, "valign": "top"}

    def F(**k):
        return wb.add_format({**base, **k})
    f_title = F(bold=True, font_size=18, font_color="#FFFFFF", bg_color=INK, valign="vcenter", indent=1)
    f_note = F(bold=True, font_color="#6B4700", bg_color="#FFF4D6", text_wrap=True, valign="vcenter", indent=1)
    f_band = F(bold=True, font_size=12, font_color="#FFFFFF", bg_color=INK, valign="vcenter", indent=1)
    f_head = F(bold=True, font_color=INK, bg_color=MIST, bottom=2, bottom_color=INK, text_wrap=True, valign="vcenter")
    f_key = F(bold=True, font_color="#3F4C56", bg_color="#F4F7F8", bottom=1, bottom_color=LINE, indent=1)
    f_sub = F(font_color="#55626C", bg_color="#F4F7F8", bottom=1, bottom_color=LINE, indent=3)
    f_val = F(bottom=1, bottom_color=LINE, align="left")
    f_val_big = F(bold=True, font_size=14, bottom=1, bottom_color=LINE, align="left")
    f_note_cell = F(font_color="#55626C", bottom=1, bottom_color=LINE)
    f_row = F(bottom=1, bottom_color=LINE)
    f_wrap = F(bottom=1, bottom_color=LINE, text_wrap=True)
    f_num = F(bottom=1, bottom_color=LINE, align="right", num_format="#,##0")
    f_val_date = F(bottom=1, bottom_color=LINE, align="left", num_format=sheet_dates.date_format())   # D4: date cells
    f_row_date = F(bottom=1, bottom_color=LINE, num_format=sheet_dates.date_format())
    f_more = F(italic=True, font_color="#55626C")
    f_sev_key = {k: F(bold=True, font_color=fg, bg_color=bg, bottom=1, bottom_color=LINE, indent=1) for k, (bg, fg) in SEV_COLOURS.items()}
    f_sev_cf = {k: wb.add_format({"bold": True, "font_color": fg, "bg_color": bg}) for k, (bg, fg) in SEV_COLOURS.items()}
    f_new = wb.add_format({"bold": True, "font_color": "#1B6650"})

    heads = {tuple(PROBLEM_HEADER): "problems", tuple(DETAIL_HEADER): "pages"}
    sev_rows: Dict[str, int] = {}
    tables: Dict[str, List[int]] = {}               # name -> [header row, last row]
    section = "summary"
    r = 0
    for raw in source:
        vals = [sheet_dates.to_excel(v) if isinstance(v, datetime) else cell(v) for v in raw]
        vals = [v[:32000] if isinstance(v, str) else v for v in vals]
        one = len(raw) == 1 and isinstance(raw[0], str)
        if r == 0:
            ws.set_row(r, 36)
            ws.merge_range(r, 0, r, ncol - 1, f"{vals[0]}  ·  {site.get('name') or ''}", f_title)
        elif one and raw[0].startswith("NOTE:"):
            ws.set_row(r, 30)
            ws.merge_range(r, 0, r, ncol - 1, vals[0], f_note)
        elif one and raw[0].isupper():
            section = "after"
            ws.set_row(r, 24)
            ws.merge_range(r, 0, r, ncol - 1, vals[0], f_band)
        elif tuple(raw) in heads:
            section = heads[tuple(raw)]
            tables[section] = [r, r]
            ws.set_row(r, 30)
            ws.write_row(r, 0, vals, f_head)
        elif not raw:
            pass
        elif section == "summary":
            label = str(vals[0])
            sev = label.split(" ")[0]
            key = f_sev_key.get(sev) if label.endswith(" problems") and sev in f_sev_key else None
            if key:
                sev_rows[sev] = r
            ws.write(r, 0, label.strip(), key or (f_sub if label.startswith("  ") else f_key))
            if len(vals) > 1:
                v = vals[1]
                ws.write(r, 1, v, f_val_big if label.startswith("Health score") else (
                    f_val_date if isinstance(v, datetime) else f_num if isinstance(v, (int, float)) else f_val))
            if len(vals) > 2:
                ws.write(r, 2, vals[2], f_note_cell)
        elif section == "problems":
            if one:
                ws.merge_range(r, 0, r, ncol - 1, vals[0], f_more)
            else:
                for i, v in enumerate(vals):
                    ws.write(r, i, v, f_row_date if isinstance(v, datetime) else f_num if i and isinstance(v, (int, float))
                             else (f_wrap if i in WRAP_COLS else f_row))
                tables["problems"][1] = r
        else:
            # page rows (most of the sheet): the write_* call XlsxWriter's write() would pick for each value type
            # (XlsxWriter 3.2.9, pinned; strings_to_* off), called directly. Text is always a string (sheet_safe).
            for i, v in enumerate(vals):
                fmt = f_num if i == 3 and isinstance(v, int) else f_row
                t = v.__class__
                if t is str:
                    if v == "":
                        ws.write_blank(r, i, v, fmt)
                    else:
                        ws.write_string(r, i, v, fmt)   # also "{=...}": crawled text, never an array formula
                elif t is int or t is float:
                    ws.write_number(r, i, v, fmt)
                else:
                    ws.write(r, i, v, fmt)
            if section in tables:
                tables[section][1] = r
        r += 1

    for name, sev_col in (("problems", 1), ("pages", 4)):
        if name in tables and tables[name][1] > tables[name][0]:
            h, last = tables[name]
            for k, fmt in f_sev_cf.items():
                ws.conditional_format(h + 1, sev_col, last, sev_col, {"type": "cell", "criteria": "==", "value": f'"{k}"', "format": fmt})
    if "problems" in tables and tables["problems"][1] > tables["problems"][0]:
        h, last = tables["problems"]
        ws.conditional_format(h + 1, 3, last, 3, {"type": "data_bar", "bar_color": "#A9D2F1", "bar_solid": True})
    if "pages" in tables and tables["pages"][1] > tables["pages"][0]:
        h, last = tables["pages"]
        ws.autofilter(h, 0, last, len(DETAIL_HEADER) - 1)
        ws.conditional_format(h + 1, 7, last, 7, {"type": "cell", "criteria": "==", "value": '"New"', "format": f_new})
    if sev_rows:
        first, last = min(sev_rows.values()), max(sev_rows.values())
        ch = wb.add_chart({"type": "bar"})
        ch.add_series({"name": "Problems by severity", "categories": ["QC report", first, 0, last, 0],
                       "values": ["QC report", first, 1, last, 1], "gap": 60,
                       "points": [{"fill": {"color": SEV_COLOURS[k][1]}} for k in ("Critical", "High", "Medium", "Low") if k in sev_rows],
                       "data_labels": {"value": True}})
        ch.set_title({"name": "Problems by severity", "name_font": {"size": 11, "bold": True, "color": INK}})
        ch.set_legend({"none": True})
        ch.set_y_axis({"reverse": True, "major_gridlines": {"visible": False}})
        ch.set_x_axis({"major_gridlines": {"visible": True, "line": {"color": LINE}}, "num_format": "0"})
        ch.set_chartarea({"border": {"color": LINE}})
        ch.set_size({"width": 520, "height": 240})
        ws.insert_chart(2, 5, ch, {"x_offset": 10, "y_offset": 4, "object_position": 3})


async def zip_file(pool, site: Dict[str, Any], run_id: int, csv_name: str) -> str:
    """The same single CSV, deflate-compressed in a .zip (Windows opens it without extra software)."""
    import zipfile
    fd, path = tempfile.mkstemp(suffix=".zip")
    os.close(fd)
    try:
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            with z.open(csv_name, "w", force_zip64=True) as f:
                async for chunk in csv_stream(pool, site, run_id):
                    f.write(chunk)
    except BaseException:
        _unlink(path)                                    # a failed export leaves nothing in the temp folder
        raise
    return path


async def _workbook_inputs(pool, site: Dict[str, Any], run_id: int):
    """Everything the workbook shows that lives in the database, read fresh: (run, extra, page-row CSV path, key parts).
    Page rows go through a temporary CSV so the workbook is written in a worker thread without holding a database
    cursor open across threads; whoever builds the workbook deletes it."""
    import csv
    import hashlib
    from qc6 import internal_tickets
    run = dict(await pool.fetchrow("SELECT * FROM runs WHERE id = $1", run_id))
    templates = {r["url"]: r["name"] for r in await pool.fetch(
        "SELECT p.url, t.name FROM pages p JOIN templates t ON t.id = p.template_id WHERE p.run_id = $1", run_id)}
    sev = await severity_totals(pool, run_id, await run_counts(pool, run_id))
    fd, tmp = tempfile.mkstemp(suffix=".csv")
    try:
        # FU-01: every page row, however many: the workbook goes on over numbered sheets past Excel's row limit (before,
        # the rows past it were cut here and left out with no notice). The rows wait on disk, not in memory.
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            async with pool.acquire() as conn:
                async with conn.transaction():
                    async for r in conn.cursor(DETAIL_SQL, run_id, prefetch=2000):
                        w.writerow([cell(v) for v in _detail(r)])
        h = hashlib.sha256()
        with open(tmp, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)

        def page_rows():
            with open(tmp, encoding="utf-8", newline="") as f:
                for row in csv.reader(f):
                    if len(row) > 3 and row[3].isdigit():
                        row[3] = int(row[3])
                    if len(row) > 1 and row[1].isdigit():  # HTTP status: a number, as in the one-sheet export (D3);
                        row[1] = int(row[1])                # "no answer" stays text
                    yield row
        tickets = (await internal_tickets.list_for_site(pool, site, "all", "", "", run_id=run_id))["tickets"]
        from qc6 import image_review, problem_history
        image_qc = await image_review.summary(pool, site["id"], run_id, items=True, items_max=None)
        extra = {"tickets": tickets, "image_qc": image_qc, "problems": await problem_rows(pool, run_id), "problem_header": PROBLEM_HEADER, "templates": templates,
                 "history": await problem_history.history(pool, site, run_id),
                 "severity": sev, "score": (run.get("summary") or {}).get("score"),
                 "page_rows": page_rows, "page_header": DETAIL_HEADER}
        from qc6 import search_scorecard, workbook       # SEO / GEO / AEO scores, informational
        extra["scorecard"] = await search_scorecard.scorecard(pool, run_id, workbook.db_path(run_id))
    except BaseException:
        _unlink(tmp)
        raise
    # The key: every input above (the whole run and site rows, the site's access token left out) and the page rows' hash.
    key = [run, {k: v for k, v in site.items() if k != "access_token"}, tickets, extra["problems"], extra["history"], templates,
           sev, h.hexdigest(), extra["image_qc"]]
    key.append(extra["scorecard"])
    return run, extra, tmp, key


async def workbook_file(pool, site: Dict[str, Any], run_id: int) -> str:
    """The full multi-sheet workbook (qc6/workbook.py), laid out like the QC V5 audit workbook, plus QC's problems and
    every page x problem row with its 'seen before' remark, as a temporary file (deleted by the caller)."""
    import asyncio
    from qc6 import workbook
    run, extra, tmp, _ = await _workbook_inputs(pool, site, run_id)

    def make() -> str:
        try:
            return workbook.build(run, site, extra)
        finally:
            _unlink(tmp)
    return await asyncio.to_thread(make)


async def workbook_bytes(pool, site: Dict[str, Any], run_id: int) -> bytes:
    """The full workbook, reused from an earlier request when the check's crawl file and every database input it shows
    are the same (R2). Inputs are always read fresh; only the build is saved. Concurrent identical requests share one."""
    from qc6 import report_cache, workbook
    run, extra, tmp, key = await _workbook_inputs(pool, site, run_id)

    def make() -> bytes:
        try:
            return _read_and_remove(workbook.build(run, site, extra))
        finally:
            _unlink(tmp)
    return await report_cache.cached("workbook_xlsx", [workbook.db_path(run_id)], key, make, discard=lambda: _unlink(tmp))
