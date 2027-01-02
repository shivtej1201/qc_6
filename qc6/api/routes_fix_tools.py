"""Fix tools: the per-fix helpers (suggested text, redirects, exports).

Moved out of qc6/api/app.py (B6) with no change to the code. qc6/api/app.py imports this module at the
place the code used to be, so every route is registered in the same order, and re-exports its names.
"""
from __future__ import annotations

from fastapi import Depends
from fastapi import HTTPException
from fastapi import Query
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
import httpx
import io
import re

from qc6.api.app import (  # noqa: E402  (app.py imports this module part-way, once these exist)
    _refuse_superseded,
    _start_problem,
    app,
    can_edit,
    current_member,
    problem,
    site_for,
)


# ------------------------------------------------------------------ fix tools: check now, impact
class RecheckBody(BaseModel):
    whole_site: bool = False


@app.post("/api/v2/fixes/{fix_id}/recheck", status_code=201)
async def recheck_fix(fix_id: int, body: Optional[RecheckBody] = None, me=Depends(current_member)):
    """Check this fix now. A problem on its own pages: a spot check of those pages, which confirms the fix when every
    page is clean. A problem judged over the whole site (sitemap files, links between pages, duplicates): a spot check
    can't confirm it, so this answers 409 (needs: site_check) unless whole_site is true; then it starts a whole-site
    check, or joins the whole-site check of the site already under way."""
    from qc6 import fix_tools
    can_edit(me)
    pool = await get_pool()
    f = await repo.get_fixes_for_create_ticket(pool, fix_id, me["workspace_id"])
    if f is None:
        raise problem(404, "Fix not found")
    await _refuse_superseded(pool, f)                   # before a check is created or the site is asked anything
    try:
        return await fix_tools.recheck(pool, dict(f), me["id"], whole_site=bool(body and body.whole_site))
    except services.Busy as e:
        raise _start_problem(e)
    except fix_tools.NeedsSiteCheck as e:
        raise HTTPException(409, {"title": "This fix needs a whole-site check", "detail": str(e), "needs": "site_check"})
    except services.NotAllowed as e:
        raise problem(409, "This fix can't be checked on its own", str(e))


@app.get("/api/v2/fixes/{fix_id}/impact")
async def fix_impact(fix_id: int, me=Depends(current_member)):
    from qc6 import fix_tools
    pool = await get_pool()
    f = await repo.get_fixes_for_create_ticket(pool, fix_id, me["workspace_id"])
    if f is None:
        raise problem(404, "Fix not found")
    return await fix_tools.impact(pool, dict(f))


@app.get("/api/v2/sites/{site_id}/growth/search")
async def search_insights(site_id: int, striking_min: Optional[int] = Query(None, ge=1), cannibal_min: Optional[int] = Query(None, ge=1),
                          me=Depends(current_member)):
    from qc6 import search_console as sc
    s = await site_for(site_id, me)
    st = s["settings"] or {}
    striking_min = striking_min or int(st.get("striking_min_impressions") or 2500)
    cannibal_min = cannibal_min or int(st.get("cannibal_min_impressions") or 1000)
    pool = await get_pool()
    return {**await sc.status(pool, s), "striking": await sc.striking_distance(pool, site_id, striking_min),
            "cannibalisation": await sc.cannibalisation(pool, site_id, cannibal_min),
            "thresholds": {"striking_min_impressions": striking_min, "cannibal_min_impressions": cannibal_min}}


@app.post("/api/v2/sites/{site_id}/growth/sync")
async def search_sync(site_id: int, me=Depends(current_member)):
    from qc6 import search_console as sc
    can_edit(me)
    s = await site_for(site_id, me)
    pool = await get_pool()
    try:
        out = await sc.sync(pool, s)
    except (RuntimeError, ValueError) as e:
        await sc.record_error(pool, site_id, str(e))
        raise problem(400, "Search Console sync didn't work", str(e))
    except httpx.HTTPError as e:
        await sc.record_error(pool, site_id, f"Google didn't answer ({type(e).__name__}).")
        raise problem(502, "Google didn't answer", type(e).__name__)
    await services.log(pool, me["workspace_id"], me["id"], "search.sync", f"site:{site_id}", {"rows": out["rows"]})
    return out


async def _search_scope(site_id: int, me) -> Dict[str, Any]:
    """The site, the latest completed check and the synced Search Console range, for the per-URL report."""
    from qc6 import search_console as sc
    s = await site_for(site_id, me)
    pool = await get_pool()
    st = await sc.status(pool, s)
    run = await repo.get_last_completed_run(pool, site_id)
    ls = st["last_sync"] or {}
    return {"site": s, "pool": pool, "status": st, "run_id": run["id"] if run else None,
            "run_at": run["finished_at"] if run else None, "start": ls.get("start_date"), "end": ls.get("end_date")}


def _search_args(show: str, sort: str, dir: str) -> None:
    if show not in repo.URL_SHOW:
        raise problem(400, "Unknown 'show'", f"Use one of: {', '.join(repo.URL_SHOW)}.")
    if sort not in repo.URL_SORT:
        raise problem(400, "Unknown 'sort'", f"Use one of: {', '.join(repo.URL_SORT)}.")
    if dir not in ("asc", "desc"):
        raise problem(400, "Unknown 'dir'", "Use asc or desc.")


@app.get("/api/v2/sites/{site_id}/growth/urls")
async def search_urls(site_id: int, show: str = "all", q: str = Query("", max_length=300), sort: str = "clicks",
                      dir: str = "desc", limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                      me=Depends(current_member)):
    """Search Console detail for every URL: each page of the latest check and each page Search Console knows,
    with clicks, impressions, CTR, average position, number of queries and the top query."""
    _search_args(show, sort, dir)
    x = await _search_scope(site_id, me)
    pool, q = x["pool"], q.strip()
    rows = await repo.list_search_urls(pool, site_id, x["run_id"], x["start"], x["end"], show, q, sort, dir == "desc", limit, offset)
    c = await repo.count_search_urls(pool, site_id, x["run_id"], x["start"], x["end"], q)
    from qc6 import url_inspection
    return {**x["status"], "run_id": x["run_id"], "run_at": x["run_at"], "counts": dict(c), "rows": [dict(r) for r in rows],
            "inspect": {"per_day": url_inspection.per_day(), "used_today": await url_inspection.used_today(pool, site_id)},
            "show": show, "sort": sort, "dir": dir, "limit": limit, "offset": offset,
            "basis": "Clicks, impressions and position come from Search Console's page totals for the synced days "
                     "(day-by-day data); queries and the top query from the query rows, where Google leaves out rare queries. "
                     "Position is averaged, weighted by impressions. Pages are matched on their exact address."}


@app.get("/api/v2/sites/{site_id}/growth/urls.csv")
async def search_urls_csv(site_id: int, show: str = "all", q: str = Query("", max_length=300), sort: str = "clicks",
                          dir: str = "desc", me=Depends(current_member)):
    """The same report as a sheet: every matching URL, no paging."""
    _search_args(show, sort, dir)
    x = await _search_scope(site_id, me)
    pool, q = x["pool"], q.strip()

    async def gen():
        yield "\ufeff"
        buf = io.StringIO()
        w = sheet_safe.writer(buf)                                # SEC-1B: crawled titles
        w.writerow(["URL", "Crawled", "HTTP status", "Title", "Noindex", "Clicks", "Impressions", "CTR %", "Average position",
                    "Queries", "Top query", "Google index", "Google's canonical", "Inspected"])
        offset, step = 0, 5000
        while True:
            rows = await repo.list_search_urls(pool, site_id, x["run_id"], x["start"], x["end"], show, q, sort,
                                               dir == "desc", step, offset)
            for r in rows:
                w.writerow([r["url"], "yes" if r["crawled"] else "no", r["http_status"] or "", r["title"] or "",
                            "" if r["noindex"] is None else ("yes" if r["noindex"] else "no"), r["clicks"], r["impressions"],
                            "" if r["ctr"] is None else round(r["ctr"] * 100, 2),
                            "" if r["position"] is None else round(r["position"], 1), r["queries"], r["top_query"] or "",
                            r["coverage_state"] or r["verdict"] or "", r["google_canonical"] or "",
                            r["inspected_at"].date().isoformat() if r["inspected_at"] else ""])
            yield buf.getvalue()
            buf.seek(0)
            buf.truncate()
            if len(rows) < step:
                break
            offset += step
    name = re.sub(r"[^a-z0-9.-]+", "-", x["site"]["primary_host"].lower())
    return StreamingResponse(gen(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="search-console-urls-{name}-{show}.csv"'})


@app.get("/api/v2/sites/{site_id}/growth/url")
async def search_url_queries(site_id: int, url: str = Query(..., min_length=1, max_length=2000),
                             limit: int = Query(100, ge=1, le=1000), me=Depends(current_member)):
    """One URL in detail: the queries it was shown for and its clicks and impressions day by day."""
    x = await _search_scope(site_id, me)
    pool = x["pool"]
    queries = await repo.list_search_url_queries(pool, site_id, url, limit)
    days = await repo.list_search_url_days(pool, site_id, url, x["start"], x["end"]) if x["start"] else []
    ins = await repo.get_search_url_inspection(pool, site_id, url)
    return {"url": url, "queries": [dict(r) for r in queries], "total_queries": await repo.count_search_url_queries(pool, site_id, url),
            "days": [{**dict(r), "day": r["day"].isoformat()} for r in days],
            "inspection": {k: v for k, v in dict(ins).items() if k != "site_id"} if ins else None}


class InspectBody(BaseModel):
    limit: int = Field(default=100, ge=1, le=500)


@app.post("/api/v2/sites/{site_id}/growth/inspect")
async def search_inspect(site_id: int, body: InspectBody, me=Depends(current_member)):
    """Ask Google's URL Inspection API about the next `limit` pages (most impressions first, then the check's indexable
    pages), within the property's daily allowance. Answers how many were inspected and what is left today."""
    from qc6 import url_inspection
    can_edit(me)
    x = await _search_scope(site_id, me)
    try:
        out = await url_inspection.inspect(x["pool"], x["site"], x["run_id"], body.limit)
    except RuntimeError as e:
        raise problem(400, "URL Inspection didn't work", str(e))
    except httpx.HTTPError as e:
        raise problem(502, "Google didn't answer", type(e).__name__)
    await services.log(x["pool"], me["workspace_id"], me["id"], "search.inspect", f"site:{site_id}", {"inspected": out["inspected"]})
    return out


def _brand(site) -> List[str]:
    return [t for t in ((site["settings"] or {}).get("brand_terms") or []) if isinstance(t, str) and t.strip()]


def _pct(cur, prev):
    if cur is None or prev is None:
        return None
    if not prev:
        return None
    return round((cur - prev) / prev * 100, 1)


@app.get("/api/v2/sites/{site_id}/growth/overview")
async def search_overview(site_id: int, me=Depends(current_member)):
    """Search Console in detail for the synced period against the period before it: totals, the trend day by day,
    devices, countries, search types, branded queries, position bands, biggest movers and the sitemaps."""
    x = await _search_scope(site_id, me)
    pool, ls = x["pool"], x["status"]["last_sync"] or {}
    base = {**x["status"], "period": None}
    if not ls.get("start_date"):
        return base
    start, end, ps, pe = ls["start_date"], ls["end_date"], ls.get("prev_start"), ls.get("prev_end")
    cur = dict(await repo.search_period_totals(pool, site_id, start, end))
    prev = dict(await repo.search_period_totals(pool, site_id, ps, pe)) if ps else None
    change = {k: (_pct(cur[k], prev[k]) if k in ("clicks", "impressions") else
                  (None if cur[k] is None or prev[k] is None else round(cur[k] - prev[k], 4)))
              for k in ("clicks", "impressions", "ctr", "position")} if prev and prev["days"] else None
    days = [{**dict(r), "day": r["day"].isoformat()} for r in await repo.list_search_site_days(pool, site_id, start, end)]
    pdays = [{**dict(r), "day": r["day"].isoformat()} for r in await repo.list_search_site_days(pool, site_id, ps, pe)] if ps else []
    brand = _brand(x["site"])
    split = {}
    if brand:
        for r in await repo.search_brand_split(pool, site_id, brand):
            split.setdefault(r["period"], {})["branded" if r["branded"] else "other"] = {k: r[k] for k in ("clicks", "impressions", "queries")}
    bands: Dict[str, Dict[str, Any]] = {}
    for r in await repo.search_position_bands(pool, site_id):
        bands.setdefault(r["band"], {})[r["period"]] = {"queries": r["queries"], "clicks": r["clicks"]}
    churn = await repo.search_query_churn(pool, site_id)
    return {**base, "period": {"start": start, "end": end, "prev_start": ps, "prev_end": pe,
                               "days": (end - start).days + 1},
            "detail": bool(days), "detail_error": ls.get("detail_error"),
            "totals": {"cur": cur, "prev": prev, "change": change}, "days": days, "prev_days": pdays,
            "devices": [dict(r) for r in await repo.list_search_dim(pool, site_id, "device", 10)],
            "countries": [dict(r) for r in await repo.list_search_dim(pool, site_id, "country", 15)],
            "types": [dict(r) for r in await repo.list_search_dim(pool, site_id, "type", 10)],
            "brand_terms": brand, "brand": split or None,
            "bands": [{"band": b, **bands.get(b, {})} for b in ("1-3", "4-10", "11-20", "21-50", "51+")],
            "churn": dict(churn) if churn else None,
            "movers": {"queries_up": [dict(r) for r in await repo.list_search_movers(pool, site_id, "query", True, 10)],
                       "queries_down": [dict(r) for r in await repo.list_search_movers(pool, site_id, "query", False, 10)],
                       "pages_up": [dict(r) for r in await repo.list_search_movers(pool, site_id, "page", True, 10)],
                       "pages_down": [dict(r) for r in await repo.list_search_movers(pool, site_id, "page", False, 10)]},
            "sitemaps": [dict(r) for r in await repo.list_search_sitemaps(pool, site_id)],
            "basis": "Site totals, devices, countries, search types and the change per query or page are Search Console's own "
                     "aggregates for each period, so they match the Search Console screens. The previous period is the same "
                     "number of days just before. Position is averaged, weighted by impressions."}


def _query_args(show: str, sort: str, dir: str) -> None:
    if show not in repo.QUERY_SHOW:
        raise problem(400, "Unknown 'show'", f"Use one of: {', '.join(repo.QUERY_SHOW)}.")
    if sort not in repo.QUERY_SORT:
        raise problem(400, "Unknown 'sort'", f"Use one of: {', '.join(repo.QUERY_SORT)}.")
    if dir not in ("asc", "desc"):
        raise problem(400, "Unknown 'dir'", "Use asc or desc.")


@app.get("/api/v2/sites/{site_id}/growth/queries")
async def search_queries(site_id: int, show: str = "all", q: str = Query("", max_length=300), sort: str = "clicks",
                         dir: str = "desc", limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                         me=Depends(current_member)):
    """Every query Search Console reports, with its change against the previous period and the pages it shows."""
    _query_args(show, sort, dir)
    x = await _search_scope(site_id, me)
    pool, q, brand = x["pool"], q.strip(), _brand(x["site"])
    rows = await repo.list_search_queries(pool, site_id, brand, show, q, sort, dir == "desc", limit, offset)
    c = await repo.count_search_queries(pool, site_id, brand, q)
    ls = x["status"]["last_sync"] or {}
    return {**x["status"], "counts": dict(c), "rows": [dict(r) for r in rows], "brand_terms": brand,
            "detail": bool(ls.get("prev_start")) and not ls.get("detail_error"),
            "show": show, "sort": sort, "dir": dir, "limit": limit, "offset": offset,
            "basis": "Clicks, impressions, CTR and position are Search Console's totals per query for the synced period; "
                     "Change compares clicks with the period before. Pages come from the query x page rows."}


@app.get("/api/v2/sites/{site_id}/growth/queries.csv")
async def search_queries_csv(site_id: int, show: str = "all", q: str = Query("", max_length=300), sort: str = "clicks",
                             dir: str = "desc", me=Depends(current_member)):
    _query_args(show, sort, dir)
    x = await _search_scope(site_id, me)
    pool, q, brand = x["pool"], q.strip(), _brand(x["site"])

    async def gen():
        yield "\ufeff"
        buf = io.StringIO()
        w = sheet_safe.writer(buf)                                # SEC-1B: Search Console queries
        w.writerow(["Query", "Branded", "Clicks", "Impressions", "CTR %", "Average position", "Previous clicks",
                    "Previous impressions", "Previous position", "Change in clicks", "Pages", "Top page"])
        offset, step = 0, 5000
        while True:
            rows = await repo.list_search_queries(pool, site_id, brand, show, q, sort, dir == "desc", step, offset)
            for r in rows:
                w.writerow([r["query"], "yes" if r["branded"] else "no", r["clicks"], r["impressions"],
                            "" if r["ctr"] is None else round(r["ctr"] * 100, 2),
                            "" if r["position"] is None else round(r["position"], 1),
                            "" if r["prev_clicks"] is None else r["prev_clicks"],
                            "" if r["prev_impressions"] is None else r["prev_impressions"],
                            "" if r["prev_position"] is None else round(r["prev_position"], 1),
                            "" if r["change"] is None else r["change"], r["pages"], r["top_page"] or ""])
            yield buf.getvalue()
            buf.seek(0)
            buf.truncate()
            if len(rows) < step:
                break
            offset += step
    name = re.sub(r"[^a-z0-9.-]+", "-", x["site"]["primary_host"].lower())
    return StreamingResponse(gen(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="search-console-queries-{name}-{show}.csv"'})


@app.get("/api/v2/sites/{site_id}/growth/query")
async def search_query_pages(site_id: int, query: str = Query(..., min_length=1, max_length=500),
                             limit: int = Query(50, ge=1, le=500), me=Depends(current_member)):
    """One query in detail: the pages Google showed for it."""
    x = await _search_scope(site_id, me)
    return {"query": query, "pages": [dict(r) for r in await repo.list_search_query_pages(x["pool"], site_id, query, limit)]}

__all__ = [
    "InspectBody",
    "RecheckBody",
    "_brand",
    "_pct",
    "_query_args",
    "_search_args",
    "_search_scope",
    "fix_impact",
    "recheck_fix",
    "search_insights",
    "search_inspect",
    "search_overview",
    "search_queries",
    "search_queries_csv",
    "search_query_pages",
    "search_sync",
    "search_url_queries",
    "search_urls",
    "search_urls_csv",
]
