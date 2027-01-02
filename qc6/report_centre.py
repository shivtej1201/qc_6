"""Report Centre (Phase 3.5): the Excel and PDF reports of a check, built in the worker's report loop and kept.

Before this, a report other than the complete report ZIP was made while the browser waited (up to half a minute at
10K pages) and nothing remembered it. Now any of them can be asked for in the background: the request is a row in
the existing `reports` table (kind = the report, status queued -> building -> ready / failed), the worker's report
loop builds it with the same code the download endpoints use, and the file is kept beside the check's report ZIP
(runs/<id>/package/), so it is downloaded as often as needed without being made again. The download endpoints are
unchanged and still make their file on request.

No new table, column or migration: `reports.kind` is free text, `detail` holds who asked, the rows and the seconds.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import time
import traceback
from typing import Any, Callable, Dict, Optional

from qc6 import timezones
from qc6.settings import settings

log = logging.getLogger("qc6.report_centre")

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PDF = "application/pdf"
ZIP = "application/zip"

# kind -> label, file type, extension, file name (host, check), which check can give it (the same rules as the
# Reports screen's "can" flags and the download endpoints)
KINDS: Dict[str, Dict[str, Any]] = {
    "package": {"label": "Complete report (ZIP)", "type": ZIP, "ext": "zip", "needs": "package"},
    "management": {"label": "Management report (Excel)", "type": XLSX, "ext": "xlsx", "needs": "page_reports",
                   "name": "qc-management-report-{host}-check-{run}.xlsx"},
    "full_audit": {"label": "Full audit workbook (Excel)", "type": XLSX, "ext": "xlsx", "needs": "page_reports",
                   "name": "qc-audit-workbook-{host}-check-{run}.xlsx"},
    "one_sheet": {"label": "Excel, one sheet", "type": XLSX, "ext": "xlsx", "needs": "page_reports",
                  "name": "qc-report-{host}-check-{run}.xlsx"},
    "non_domain": {"label": "Non-domain URL audit (Excel)", "type": XLSX, "ext": "xlsx", "needs": "page_reports",
                   "name": "qc-non-domain-urls-{host}-check-{run}.xlsx"},
    "seo_workbook": {"label": "SEO workbook (Excel)", "type": XLSX, "ext": "xlsx", "needs": "seo",
                     "name": "qc-seo-workbook-{host}-check-{run}.xlsx"},
    "seo_data": {"label": "Detailed SEO data workbook (Excel)", "type": XLSX, "ext": "xlsx", "needs": "seo",
                 "name": "qc-seo-data-workbook-{host}-check-{run}.xlsx"},
    "components": {"label": "Component intelligence (Excel)", "type": XLSX, "ext": "xlsx", "needs": "components",
                   "name": "qc-components-{host}-check-{run}.xlsx"},
    "summary_pdf": {"label": "Summary for people (PDF)", "type": PDF, "ext": "pdf", "needs": "summary",
                    "name": "qc-report-{host}-check-{run}.pdf"},
    "content_quality": {"label": "Content quality report (Excel)", "type": XLSX, "ext": "xlsx", "needs": "content",
                        "name": "qc-content-quality-{host}-check-{run}.xlsx"},
}
BUILT_HERE = tuple(k for k in KINDS if k != "package")       # the package keeps its own builder (report_package)
FINISHED = ("completed", "cancelled", "paused", "failed")


def host_part(site: Dict[str, Any]) -> str:
    return re.sub(r"[^a-z0-9.-]+", "-", (site.get("primary_host") or "site").lower())


def file_name(kind: str, site: Dict[str, Any], run_id: int, at: Optional[Any] = None) -> str:
    """'qc-content-quality-shop.example.test-check-12-2027-01-02-2145-IST.xlsx': the report, the site, the check, and
    when the check ran (it ended, or else started) in the site's time zone, with the zone named. Without a time:
    the name as before."""
    name = KINDS[kind]["name"].format(host=host_part(site), run=int(run_id))
    if at is None:
        return name
    t = timezones.local(at, timezones.of_site(site))
    stem, ext = name.rsplit(".", 1)
    return f"{stem}-{t:%Y-%m-%d-%H%M}-{re.sub(r'[^A-Za-z0-9+-]+', '', timezones.abbr(t))}.{ext}"


def file_path(run_id: int, report_id: int, kind: str) -> str:
    """Where a built report is kept: a file (never a folder: retention removes folders there) beside the check's
    report ZIP, named only from numbers and the kind, so no part of it comes from the site or the request."""
    return os.path.join(settings.data_dir, "runs", str(int(run_id)), "package",
                        f"report-{int(report_id)}-{kind}.{KINDS[kind]['ext']}")


def inside_run(path: str, run_id: int) -> bool:
    base = os.path.realpath(os.path.join(settings.data_dir, "runs", str(int(run_id))))
    return os.path.realpath(path).startswith(base + os.sep)


async def why_not(pool, run_id: int, kind: str) -> Optional[str]:
    """None when the check can give this report now; otherwise why not (said to the person asking)."""
    r = await pool.fetchrow("""SELECT status, options ? 'spot' AS is_spot,
                                      EXISTS (SELECT 1 FROM pages p WHERE p.run_id = runs.id) AS has_pages
                               FROM runs WHERE id = $1""", run_id)
    if r is None:
        return "Check not found"
    needs = KINDS[kind]["needs"]
    if needs == "package":
        return None if r["status"] in FINISHED else "The check is still running; the report is made when it finishes."
    if needs == "seo":
        from qc6 import seo_report as SR
        if r["status"] in SR.NOT_FINISHED:
            return "The SEO workbook is made when the check ends."
        return None if r["has_pages"] else "This check has no page list, so it has no SEO workbook."
    if needs == "components":
        if r["status"] not in FINISHED:
            return "The component workbook is made when the check ends."
        has = await pool.fetchval("SELECT EXISTS (SELECT 1 FROM wi_observations WHERE run_id = $1)", run_id)
        return None if has else "This check has no component results: define components in the site's settings."
    if needs == "content":
        if r["status"] not in FINISHED:
            return "The content quality report is made when the check ends."
        from qc6 import content_workbook as CW
        return None if CW.has_analysis(run_id) else CW.NO_ANALYSIS
    if r["status"] != "completed":
        return "This report is made for completed checks only."
    if needs == "summary" and r["is_spot"]:
        return "Spot checks have no summary of their own; their pages are in the Excel files."
    if needs == "page_reports" and not r["has_pages"]:
        return "This check has no page list, so there are no Excel files for it."
    return None


async def enqueue(pool, run_id: int, site: Dict[str, Any], kind: str, member_id: Optional[int] = None) -> int:
    """Queue one report of a check for the worker's report loop. One waiting (queued or building) job per check and
    report: asking again while it waits returns the same job."""
    have = await pool.fetchval("""SELECT id FROM reports WHERE run_id = $1 AND kind = $2 AND status IN ('queued', 'building')
                                  ORDER BY id DESC LIMIT 1""", run_id, kind)
    if have:
        return have
    at = await pool.fetchval("SELECT coalesce(finished_at, started_at, created_at) FROM runs WHERE id = $1", run_id)
    return await pool.fetchval("""INSERT INTO reports (run_id, site_id, kind, file_name, file_type, path, status, compressed, detail)
                                  VALUES ($1, $2, $3, $4, $5, '', 'queued', $6, $7) RETURNING id""",
                               run_id, site["id"], kind, file_name(kind, site, run_id, at), KINDS[kind]["type"],
                               KINDS[kind]["ext"] in ("xlsx", "zip"), {"by": member_id})


# ------------------------------------------------------------------ builders: the download endpoints' own code
async def _management(pool, site, run_id, path) -> None:
    from qc6 import smt_report
    made = await smt_report.report_file(pool, site, run_id, cache=True)
    if made is None:
        raise LookupError("No link data for this check: the management report needs a page check.")
    await asyncio.to_thread(shutil.move, made, path)


async def _full_audit(pool, site, run_id, path) -> None:
    from qc6 import export
    _write(path, await export.workbook_bytes(pool, site, run_id))


async def _one_sheet(pool, site, run_id, path) -> None:
    from qc6 import export
    _write(path, await export.xlsx_bytes(pool, site, run_id))


async def _non_domain(pool, site, run_id, path) -> None:
    from qc6 import host_audit
    templates = {r["url"]: r["name"] for r in await pool.fetch(
        "SELECT p.url, t.name FROM pages p JOIN templates t ON t.id = p.template_id WHERE p.run_id = $1", run_id)}
    await asyncio.to_thread(host_audit.write_report, run_id, site, templates, path)


async def _seo_workbook(pool, site, run_id, path) -> None:
    from qc6 import seo_report as SR, seo_report_render as RR
    from qc6 import search_scorecard as SC
    run = dict(await pool.fetchrow("SELECT * FROM runs WHERE id = $1", run_id))
    full = await SR.summary(pool, run, detail=True)
    try:                                   # the same SEO / GEO / AEO sheets as the endpoint; the workbook goes on without
        full["scorecard"] = await SC.scorecard(pool, run_id, SR.db_path(run_id))
    except Exception:                      # noqa: BLE001
        logging.getLogger("qc6.report_centre").warning("SEO / GEO / AEO scorecard of run %s not made: %s", run_id,
                                                       traceback.format_exc())
    await asyncio.to_thread(RR.write_xlsx, path, site, full, SR.db_path(run_id))


async def _seo_data(pool, site, run_id, path) -> None:
    from qc6 import data_workbook as DW, seo_report as SR
    run = dict(await pool.fetchrow("SELECT * FROM runs WHERE id = $1", run_id))
    inp = await DW.inputs(pool, run, site, SR.db_path(run_id))
    try:
        await asyncio.to_thread(DW.write, path, inp)
    finally:
        DW.cleanup(inp)


async def _components(pool, site, run_id, path) -> None:
    from qc6.wi import workbook
    await workbook.write(pool, site, run_id, path)


async def _content_quality(pool, site, run_id, path) -> None:
    from qc6 import content_workbook as CW
    run = dict(await pool.fetchrow("SELECT * FROM runs WHERE id = $1", run_id))
    await CW.write(pool, run, site, path)


async def _summary_pdf(pool, site, run_id, path) -> None:
    from qc6 import report as rep
    data = await rep.gather(pool, site, run_id=run_id)
    doc = rep.render_html(data)
    try:
        pdf = await rep.to_pdf(doc, rep.running(data))
    except Exception as e:                              # Chromium missing or failed: say so plainly
        raise RuntimeError(f"Chromium isn't available on the server ({type(e).__name__}); the summary can still be "
                           "previewed and printed from the browser.") from e
    _write(path, pdf)


def _write(path: str, body: bytes) -> None:
    with open(path, "wb") as f:
        f.write(body)


BUILDERS: Dict[str, Callable] = {"management": _management, "full_audit": _full_audit, "one_sheet": _one_sheet,
                                 "non_domain": _non_domain, "seo_workbook": _seo_workbook, "seo_data": _seo_data, "summary_pdf": _summary_pdf,
                                 "components": _components, "content_quality": _content_quality}


def _unlink(path: Optional[str], run_id: int) -> None:
    if path and inside_run(path, run_id) and os.path.isfile(path):
        try:
            os.unlink(path)
        except OSError:
            log.warning("could not remove %s", path, exc_info=True)


async def build(pool, report_id: int) -> Dict[str, Any]:
    """Build a claimed (status 'building') report job. The file is written under a temporary name and renamed when
    complete, so a half-written file is never offered; earlier ready builds of the same report are then marked
    'replaced' and their files removed. A failure is recorded on the job (status 'failed', the reason) and raised."""
    job = dict(await pool.fetchrow("SELECT * FROM reports WHERE id = $1", report_id))
    run_id, kind = job["run_id"], job["kind"]
    if kind not in BUILDERS:
        await pool.execute("UPDATE reports SET status = 'failed', error = $2, finished_at = now() WHERE id = $1",
                           report_id, f"Unknown report: {kind}"[:500])
        raise ValueError(f"unknown report kind {kind!r}")
    site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", job["site_id"]))
    path = file_path(run_id, report_id, kind)
    part = path + ".part"
    t0 = time.perf_counter()
    try:
        reason = await why_not(pool, run_id, kind)
        if reason:
            raise LookupError(reason)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with timezones.reporting(site):               # times in the report: the site's time zone
            await BUILDERS[kind](pool, site, run_id, part)
        os.replace(part, path)
        size = os.path.getsize(path)
        detail = {**(job.get("detail") or {}), "seconds": round(time.perf_counter() - t0, 1)}
        await pool.execute("""UPDATE reports SET status = 'ready', path = $2, size_bytes = $3, files = 1, finished_at = now(),
                              error = NULL, detail = $4 WHERE id = $1""", report_id, path, size, detail)
        old = await pool.fetch("""UPDATE reports SET status = 'replaced' WHERE run_id = $1 AND kind = $2 AND id < $3
                                  AND status = 'ready' RETURNING path""", run_id, kind, report_id)
        for r in old:
            if r["path"] != path:
                _unlink(r["path"], run_id)
        log.info("report %s (%s) of check %s ready: %d bytes in %.1f s", report_id, kind, run_id, size, detail["seconds"])
        return {"id": report_id, "kind": kind, "path": path, "size": size, "seconds": detail["seconds"]}
    except Exception as e:
        _unlink(part, run_id)
        from qc6 import connectivity
        if await connectivity.classify(pool, e):            # not the report's fault: queued again once the database is back
            raise connectivity.ConnectionLost(e) from e
        msg = str(e) if isinstance(e, (LookupError, RuntimeError)) and str(e) else f"{type(e).__name__}: {e}"
        await pool.execute("""UPDATE reports SET status = 'failed', error = $2, finished_at = now(),
                              detail = detail || jsonb_build_object('seconds', $3::float) WHERE id = $1""",
                           report_id, msg[:500], round(time.perf_counter() - t0, 1))
        raise
