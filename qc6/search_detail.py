"""Search Console in detail: what `search_console.sync` fetches beyond the query x page rows.

For the synced period ("cur") and the same number of days just before it ("prev"):
* site totals by day (one call covering both periods): the trend line and the period totals;
* totals by device, country and search type (web, image, video, news);
* totals by query and by page, so every query and page can show its change against the previous period.
Plus the sitemaps submitted in Search Console, with Google's warning and error counts.

Totals by day and by dimension are Google's own aggregates, so they match the Search Console screens (the query x page
rows leave out rare queries, so their sums come out lower). If any of these calls fails, the main sync still counts and
the failure is kept in `search_syncs.detail_error`."""
from __future__ import annotations

import urllib.parse
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import httpx

SEARCH_TYPES = ("web", "image", "video", "news")
SITEMAPS_API = "https://www.googleapis.com/webmasters/v3/sites/{site}/sitemaps"
MAX_DIM_ROWS = 200_000
DAYS_MIN, DAYS_MAX, DAYS_DEFAULT = 7, 480, 28


def window_days(site: Dict[str, Any]) -> int:
    """How many days a sync covers for this site (site setting `gsc_days`, 7 to 480, default 28)."""
    try:
        d = int((site.get("settings") or {}).get("gsc_days") or DAYS_DEFAULT)
    except (TypeError, ValueError):
        d = DAYS_DEFAULT
    return max(DAYS_MIN, min(DAYS_MAX, d))


def previous(start: date, end: date) -> Tuple[date, date]:
    n = (end - start).days + 1
    return start - timedelta(days=n), start - timedelta(days=1)


async def _query(c: httpx.AsyncClient, url: str, auth: Dict[str, str], body: Dict[str, Any]) -> List[Dict[str, Any]]:
    r = await c.post(url, headers=auth, json={"dataState": "final", **body})
    if r.status_code != 200:
        raise RuntimeError(f"Search Console answered HTTP {r.status_code} for {','.join(body.get('dimensions') or [body.get('type', 'web')])}.")
    return r.json().get("rows", [])


async def _paged(c, url, auth, body, page_size: int) -> Tuple[List[Dict[str, Any]], bool]:
    out: List[Dict[str, Any]] = []
    while True:
        batch = await _query(c, url, auth, {**body, "rowLimit": page_size, "startRow": len(out)})
        out += batch
        if len(batch) < page_size:
            return out, False
        if len(out) >= MAX_DIM_ROWS:
            return out, True


def _num(x: Any) -> Optional[int]:
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


def _ts(x: Any) -> Optional[datetime]:
    if not x:
        return None
    try:
        return datetime.fromisoformat(str(x).replace("Z", "+00:00"))
    except ValueError:
        return None


def _row(period: str, dim: str, x: Dict[str, Any], key: Optional[str] = None) -> tuple:
    k = key if key is not None else x["keys"][0]
    return (period, dim, k[:2000], int(x.get("clicks", 0)), int(x.get("impressions", 0)),
            float(x.get("ctr", 0)), float(x.get("position", 0)))


async def fetch(c: httpx.AsyncClient, auth: Dict[str, str], prop: str, start: date, end: date,
                page_size: int) -> Dict[str, Any]:
    """Everything above for one property. Raises RuntimeError on the first call Google refuses."""
    url = f"https://searchconsole.googleapis.com/webmasters/v3/sites/{urllib.parse.quote(prop, safe='')}/searchAnalytics/query"
    pstart, pend = previous(start, end)
    periods = {"cur": (start, end), "prev": (pstart, pend)}
    days = [(date.fromisoformat(x["keys"][0]), int(x.get("clicks", 0)), int(x.get("impressions", 0)),
             float(x.get("ctr", 0)), float(x.get("position", 0)))
            for x in await _query(c, url, auth, {"startDate": pstart.isoformat(), "endDate": end.isoformat(),
                                                 "dimensions": ["date"], "rowLimit": 1000})]
    dims: List[tuple] = []
    truncated = False
    for period, (a, b) in periods.items():
        rng = {"startDate": a.isoformat(), "endDate": b.isoformat()}
        for dim, limit in (("device", 10), ("country", 300)):
            dims += [_row(period, dim, x) for x in await _query(c, url, auth, {**rng, "dimensions": [dim], "rowLimit": limit})]
        for t in SEARCH_TYPES:
            for x in await _query(c, url, auth, {**rng, "type": t, "rowLimit": 1}):
                dims.append(_row(period, "type", x, key=t))
        for dim in ("query", "page"):
            rows, cut = await _paged(c, url, auth, {**rng, "dimensions": [dim]}, page_size)
            truncated = truncated or cut
            dims += [_row(period, dim, x) for x in rows]
    sitemaps: List[tuple] = []
    r = await c.get(SITEMAPS_API.format(site=urllib.parse.quote(prop, safe="")), headers=auth)
    if r.status_code == 200:
        for s in r.json().get("sitemap", []) or []:
            cont = s.get("contents") or []
            sitemaps.append((str(s.get("path", ""))[:2000], s.get("type"), bool(s.get("isSitemapsIndex")), bool(s.get("isPending")),
                             _ts(s.get("lastSubmitted")), _ts(s.get("lastDownloaded")), _num(s.get("warnings")), _num(s.get("errors")),
                             sum(_num(x.get("submitted")) or 0 for x in cont) if cont else None,
                             sum(_num(x.get("indexed")) or 0 for x in cont) if cont else None))
    return {"days": days, "dims": dims, "sitemaps": sitemaps, "prev_start": pstart, "prev_end": pend,
            "sitemaps_ok": r.status_code == 200, "truncated": truncated}


async def save(conn, site_id: int, d: Dict[str, Any]) -> None:
    """Replace the site's detail snapshot (inside the sync's transaction)."""
    await conn.execute("DELETE FROM search_site_days WHERE site_id = $1", site_id)
    await conn.copy_records_to_table("search_site_days", records=[(site_id, *r) for r in d["days"]],
                                     columns=["site_id", "day", "clicks", "impressions", "ctr", "position"])
    await conn.execute("DELETE FROM search_dims WHERE site_id = $1", site_id)
    await conn.copy_records_to_table("search_dims", records=[(site_id, *r) for r in d["dims"]],
                                     columns=["site_id", "period", "dim", "key", "clicks", "impressions", "ctr", "position"])
    if d["sitemaps_ok"]:
        await conn.execute("DELETE FROM search_sitemaps WHERE site_id = $1", site_id)
        await conn.copy_records_to_table("search_sitemaps", records=[(site_id, *r) for r in d["sitemaps"]],
                                         columns=["site_id", "path", "type", "is_index", "is_pending", "last_submitted",
                                                  "last_downloaded", "warnings", "errors", "submitted", "indexed"])
