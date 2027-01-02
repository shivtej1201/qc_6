"""Content quality: the summary, issue lists and Excel report of a check.

Moved out of qc6/api/app.py (B6) with no change to the code. qc6/api/app.py imports this module at the
place the code used to be, so every route is registered in the same order, and re-exports its names.
"""
from __future__ import annotations

from fastapi import Depends
from fastapi import Query
from fastapi.responses import FileResponse
from fastapi.responses import Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from pydantic import Field
from qc6 import repo
from qc6 import services
from qc6 import sheet_safe
from qc6.db.pool import get_pool
from typing import Any
from typing import Dict
from typing import List
from typing import Optional
import asyncio
import io
import os
import re

from qc6.api.app import (  # noqa: E402  (app.py imports this module part-way, once these exist)
    REPORT_CSP,
    _SEO_WORKBOOK_BUILDS,
    _seo_name,
    _seo_run,
    _seo_summary,
    app,
    can_edit,
    current_member,
    problem,
    site_for,
)


# ------------------------------------------------------------------ content quality (qc6.content_quality / content_report)
class ContentReviewIn(BaseModel):
    ids: List[str] = Field(min_length=1, max_length=5000)
    state: str = Field(max_length=20)
    approved_correction: Optional[str] = Field(default=None, max_length=600)
    owner: Optional[str] = Field(default=None, max_length=120)
    note: Optional[str] = Field(default=None, max_length=2000)
    fix_date: Optional[str] = Field(default=None, max_length=10)


async def _content_spill(run: Dict[str, Any]) -> str:
    """The check's content spill (qc6.content_workbook.spill: page types and the previous check)."""
    from qc6 import content_workbook as CW
    spill = await CW.spill(await get_pool(), run)
    if spill is None:
        raise problem(404, "No content analysis for this check",
                      "Content quality is recorded by checks made since it was added (and not turned off in the site's "
                      "settings). Run a new check.")
    return spill


def _content_filters(cat, sev, band, lang, tag, section, prio, rule, url, change) -> Dict[str, str]:
    return {"cat": cat, "sev": sev, "band": band, "lang": lang, "tag": tag, "section": section, "prio": prio,
            "rule": rule, "url": url, "change": change}


@app.get("/api/v2/runs/{run_id}/content-quality")
async def content_quality_summary(run_id: int, me=Depends(current_member)):
    """Content quality of a check: pages and words analysed, spelling / grammar / punctuation / style / language /
    duplicate findings by severity and confidence, languages, top repeated mistakes, most affected pages, duplicate
    groups, spelling conventions, review states, and what changed since the previous check."""
    from qc6 import content_quality as CQ, content_report as CR, content_review as CRV
    run, site = await _seo_run(run_id, me)
    spill = await _content_spill(run)
    reviews = await CRV.for_site(await get_pool(), site["id"])
    out = await asyncio.to_thread(CR.summary, spill, reviews)
    cfg = CQ.config(site.get("settings"))
    return {**out, "run_id": run_id, "site_id": site["id"], "bands": cfg["bands"], "locale": cfg["locale"],
            "states": [{"key": k, "label": CR.STATE_LABEL[k]} for k in CR.STATES],
            "categories": CR.CAT_LABEL, "languages_label": CQ.LANGS, "can_edit": me["role"] in ("owner", "editor")}


@app.get("/api/v2/runs/{run_id}/content-quality/issues")
async def content_quality_issues(run_id: int, cat: str = Query("", max_length=20), sev: str = Query("", max_length=10),
                                 band: str = Query("", max_length=10), lang: str = Query("", max_length=10),
                                 tag: str = Query("", max_length=60), section: str = Query("", max_length=30),
                                 prio: str = Query("", max_length=4), rule: str = Query("", max_length=60),
                                 url: str = Query("", max_length=4000), change: str = Query("", max_length=30),
                                 state: str = Query("", max_length=20), q: str = Query("", max_length=200),
                                 min_conf: int = Query(0, ge=0, le=100), sort: str = Query("prio", max_length=10),
                                 offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=1000),
                                 me=Depends(current_member)):
    """A page of findings (every occurrence), filtered by category, severity, confidence band, language, element,
    section, priority, rule, page, change since the last check and review state; q searches the text."""
    from qc6 import content_report as CR, content_review as CRV
    run, site = await _seo_run(run_id, me)
    if state and state not in CR.STATES:
        raise problem(400, "Unknown review state")
    spill = await _content_spill(run)
    reviews = await CRV.for_site(await get_pool(), site["id"])
    return await asyncio.to_thread(CR.issues, spill, _content_filters(cat, sev, band, lang, tag, section, prio, rule,
                                                                      url, change), offset, limit, sort, q, (), reviews,
                                   state, min_conf)


@app.get("/api/v2/runs/{run_id}/content-quality/issues.csv")
async def content_quality_issues_csv(run_id: int, cat: str = Query("", max_length=20), sev: str = Query("", max_length=10),
                                     band: str = Query("", max_length=10), lang: str = Query("", max_length=10),
                                     tag: str = Query("", max_length=60), section: str = Query("", max_length=30),
                                     prio: str = Query("", max_length=4), rule: str = Query("", max_length=60),
                                     url: str = Query("", max_length=4000), change: str = Query("", max_length=30),
                                     state: str = Query("", max_length=20), q: str = Query("", max_length=200),
                                     min_conf: int = Query(0, ge=0, le=100), ids: str = Query("", max_length=200_000),
                                     me=Depends(current_member)):
    """The filtered findings, or the selected ones (ids, comma separated), as CSV: every matching row, never cut."""
    from qc6 import content_report as CR, content_review as CRV
    run, site = await _seo_run(run_id, me)
    spill = await _content_spill(run)
    reviews = await CRV.for_site(await get_pool(), site["id"])
    sel = [x for x in ids.split(",") if re.fullmatch(r"[0-9a-f]{20}", x)]
    filters = _content_filters(cat, sev, band, lang, tag, section, prio, rule, url, change)
    head = ["Issue ID", "URL", "Category", "Rule", "Original", "Suggestion", "Sentence", "Suggested sentence", "Element",
            "DOM path", "Section", "Language", "Confidence", "Band", "Severity", "Priority", "Reason", "Recommendation",
            "Occurrences on site", "Pages on site", "Since last check", "Review state", "Approved correction", "Owner"]

    def gen():
        buf = io.StringIO()
        w = sheet_safe.writer(buf)                                # crawled text: never a formula
        buf.write("\ufeff")
        w.writerow(head)
        off = 0
        while True:
            page = CR.issues(spill, filters, off, 1000, "prio", q, sel, reviews, state, min_conf)
            for r in page["items"]:
                rv = r["review"]
                w.writerow([r["id"], r["url"], CR.CAT_LABEL.get(r["cat"], r["cat"]), r["rule"], r["orig"], r["sugg"],
                            r["sentence"], r["sugg_sentence"], r["tag"], r["path"], r["section"], r["lang"], r["conf"],
                            CR.BAND_LABEL.get(r["band"], r["band"]), CR.SEV_LABEL.get(r["sev"], r["sev"]),
                            CR.PRIO_LABEL.get(r["prio"], r["prio"]), r["why"], r["rec"], r["site_occurrences"],
                            r["site_pages"], r["change"], CR.STATE_LABEL.get(rv.get("state") or "detected"),
                            rv.get("approved_correction") or "", rv.get("owner") or ""])
            yield buf.getvalue().encode()
            buf.seek(0)
            buf.truncate()
            off += len(page["items"])
            if not page["items"] or off >= page["total"]:
                break
    await services.log(await get_pool(), me["workspace_id"], me["id"], "content_quality.csv", f"run:{run_id}",
                       {"selected": len(sel)})
    return StreamingResponse(gen(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="content-quality-{run_id}.csv"'})


@app.get("/api/v2/runs/{run_id}/content-quality.xlsx")
async def content_quality_workbook(run_id: int, me=Depends(current_member)):
    """Website_Content_Quality_Intelligence_Report.xlsx: 12 sheets (summary, pages, spelling, grammar, punctuation,
    duplicates, languages, repeated mistakes, every extracted block, content quality, fix tracker, rules)."""
    from qc6 import content_report as CR, content_workbook as CW, report_cache
    run, site = await _seo_run(run_id, me)
    spill = await _content_spill(run)
    pool = await get_pool()
    inp = await CW.inputs(pool, run, site)                   # the same inputs the Report Centre's builder uses

    def make() -> bytes:
        import tempfile
        fd, tmp = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        try:
            with _SEO_WORKBOOK_BUILDS:                 # one XlsxWriter build at a time (see _seo_workbook)
                CR.write(tmp, spill, inp["meta"], inp["reviews"], inp["cfg"])
            with open(tmp, "rb") as f:
                return f.read()
        finally:
            os.unlink(tmp)
    body = await report_cache.cached("content_quality_xlsx", [spill], inp["key"], make)
    await services.log(pool, me["workspace_id"], me["id"], "content_quality.xlsx", f"run:{run_id}", {})
    return Response(body, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{CR.FILENAME}"'})


@app.post("/api/v2/runs/{run_id}/content-reviews")
async def content_review_decide(run_id: int, body: ContentReviewIn, me=Depends(current_member)):
    """Move findings of this check through review: under review, approved (with the approved correction), fixed (with
    the fix date), rejected, false positive, back to detected. Revalidation is a check's, not a person's. The website
    is never changed."""
    from qc6 import content_report as CR, content_review as CRV
    can_edit(me)
    run, site = await _seo_run(run_id, me)
    spill = await _content_spill(run)
    sel = list(dict.fromkeys(x for x in body.ids if re.fullmatch(r"[0-9a-f]{20}", x)))
    found = await asyncio.to_thread(CR.issues, spill, {}, 0, len(sel) or 1, "prio", "", sel or ["-"])
    items = {r["id"]: r for r in found["items"]}
    if not items:
        raise problem(404, "Those findings aren't in this check")
    pool = await get_pool()
    try:
        out = await CRV.decide(pool, site["id"], me["id"], [items[k] for k in sel if k in items], body.state,
                               body.approved_correction, body.owner, body.note, body.fix_date, run_id)
    except CRV.ReviewError as e:
        raise problem(400, "Check the review", str(e))
    out["not_found"] = [k for k in sel if k not in items]
    await services.log(pool, me["workspace_id"], me["id"], "site.content_review", f"site:{site['id']}",
                       {"run_id": run_id, "state": body.state, "changed": len(out["changed"]), "refused": len(out["refused"])})
    return out


@app.post("/api/v2/runs/{run_id}/content-reviews/revalidate")
async def content_review_revalidate(run_id: int, me=Depends(current_member)):
    """Check the site's reviewed findings against this check's evidence: fixed -> revalidated only when the page was
    analysed again, the finding and the original text are gone and the approved correction is there; found again ->
    reopened. Every other reviewed finding gets the result as a note."""
    from qc6 import content_report as CR, content_review as CRV
    can_edit(me)
    run, site = await _seo_run(run_id, me)
    spill = await _content_spill(run)
    pool = await get_pool()
    reviews = await CRV.for_site(pool, site["id"])

    def work():
        c = CR._con(spill)
        try:
            return CR.revalidate(c, reviews)
        finally:
            c.close()
    results = await asyncio.to_thread(work)
    moved = await CRV.apply_revalidation(pool, site["id"], run_id, results)
    await services.log(pool, me["workspace_id"], me["id"], "site.content_revalidate", f"site:{site['id']}",
                       {"run_id": run_id, **moved})
    return {"run_id": run_id, "checked": len(results), **moved}


@app.get("/api/v2/sites/{site_id}/content-reviews/{issue_key}/history")
async def content_review_history(site_id: int, issue_key: str, me=Depends(current_member)):
    from qc6 import content_review as CRV
    await site_for(site_id, me)
    if not re.fullmatch(r"[0-9a-f]{20}", issue_key):
        raise problem(404, "Not found")
    return {"history": await CRV.history(await get_pool(), site_id, issue_key)}


@app.get("/api/v2/runs/{run_id}/seo/page-report.{fmt}")
async def seo_page_report(run_id: int, fmt: str, url: str = Query(..., min_length=1, max_length=4000), me=Depends(current_member)):
    """SEO-1d: one page's SEO report (its elements, rules, evidence and related pages) in one check."""
    from fastapi.responses import HTMLResponse
    from qc6 import report as rep, seo_report as SR, seo_report_render as RR, seo_status as SS
    if fmt not in ("html", "pdf"):
        raise problem(404, "Not found")
    run, site = await _seo_run(run_id, me)
    if run["status"] in SR.NOT_FINISHED:
        raise problem(409, "The check hasn't finished", "The page's SEO report is made when the check ends.")
    ps = await SS.page_status(await get_pool(), run_id, url, SR.db_path(run_id))
    if ps is None:
        raise problem(404, "That check doesn't have this page")
    doc = RR.render_page_html(site, ps, {"id": run_id, "status": run["status"], "finished_at": SR._iso(run.get("finished_at"))})
    if fmt == "html":
        return HTMLResponse(doc, headers={"Content-Security-Policy": REPORT_CSP})
    try:
        pdf = await rep.to_pdf(doc, RR.running(site, run_id, "Page SEO report"))
    except Exception as e:
        raise problem(503, "The PDF couldn't be made", f"Chromium isn't available on the server ({type(e).__name__}).")
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{_seo_name(site, run_id, "page-seo", "pdf")}"'})


@app.get("/api/v2/sites/{site_id}/seo/history")
async def seo_history(site_id: int, limit: int = Query(10, ge=1, le=30), me=Depends(current_member)):
    """SEO-1d: the site's finished page checks, newest first, each with its SEO state totals per element (computed
    once per check and kept next to its crawl file)."""
    from qc6 import seo_report as SR
    await site_for(site_id, me)
    pool = await get_pool()
    out = []
    for r in await repo.list_runs_for_seo_history(pool, site_id, limit):
        s = await SR.summary(pool, dict(r))
        out.append({"check": s["check"], "totals": s["totals"], "issue_count": s["issue_count"],
                    "categories": [{"key": c["key"], "label": c["label"], "counts": c["counts"]} for c in s["categories"]]})
    return {"checks": out}


@app.get("/api/v2/sites/{site_id}/seo/compare")
async def seo_compare(site_id: int, a: int = Query(..., ge=1), b: int = Query(..., ge=1), me=Depends(current_member)):
    """SEO-1d: two finished checks of the site side by side: pages in each state per element and rule, and the change in
    problem pages. The older check is A whichever order they are given in."""
    from qc6 import seo_report as SR
    await site_for(site_id, me)
    if a == b:
        raise problem(400, "Pick two different checks")
    runs = []
    for rid in sorted((a, b)):
        run, site = await _seo_run(rid, me)
        if run["site_id"] != site_id:
            raise problem(404, "Check not found")
        runs.append(run)
    sa, sb = await _seo_summary(runs[0]), await _seo_summary(runs[1])
    return SR.compare(sa, sb)


@app.get("/api/v2/runs/{run_id}/facts/{dataset}")
async def facts_query(run_id: int, dataset: str, filter: str = "", q: str = Query("", max_length=300), page_url: str = "",
                      sort: str = "page", desc: bool = False, offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500),
                      me=Depends(current_member)):
    """Every link / image relationship of a run (Parquet + DuckDB): filter, search, sort, page."""
    pool = await get_pool()
    ok = await repo.value_runs_for_facts_query(pool, run_id, me["workspace_id"])
    if not ok:
        raise problem(404, "Run not found")
    from qc6 import facts
    try:
        return await asyncio.to_thread(facts.query, run_id, dataset, filter, q, page_url, sort, desc, offset, limit)
    except FileNotFoundError:
        raise problem(404, "No link data for this check", "Link data is kept for the latest checks of a site (QC6_KEEP_FULL_DATA); older checks keep their complete report ZIP.")
    except ValueError as e:
        raise problem(400, "Check the filter", str(e))


@app.get("/api/v2/runs/{run_id}/export/{dataset}.csv")
async def facts_csv(run_id: int, dataset: str, filter: str = "", me=Depends(current_member)):
    pool = await get_pool()
    ok = await repo.value_runs_for_facts_query(pool, run_id, me["workspace_id"])
    if not ok or dataset not in ("links", "images"):
        raise problem(404, "Not found")
    from qc6 import facts
    import tempfile
    fd, tmp = tempfile.mkstemp(suffix=".csv")
    os.close(fd)
    try:
        await asyncio.to_thread(facts.export_csv, run_id, dataset, tmp, filter)
    except Exception:
        os.unlink(tmp)
        raise problem(404, "No link data for this check")
    from starlette.background import BackgroundTask
    return FileResponse(tmp, media_type="text/csv", filename=f"run{run_id}_{dataset}{'_' + filter if filter else ''}.csv",
                        background=BackgroundTask(os.unlink, tmp))

__all__ = [
    "ContentReviewIn",
    "_content_filters",
    "_content_spill",
    "content_quality_issues",
    "content_quality_issues_csv",
    "content_quality_summary",
    "content_quality_workbook",
    "content_review_decide",
    "content_review_history",
    "content_review_revalidate",
    "facts_csv",
    "facts_query",
    "seo_compare",
    "seo_history",
    "seo_page_report",
]
