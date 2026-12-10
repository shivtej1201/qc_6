"""Google's URL Inspection API for many URLs: is each page indexed, why not, and which canonical Google chose.

Google allows about 2,000 inspections a day per Search Console property (and 600 a minute), so QC inspects in batches,
most important pages first, and keeps a day's count so it never goes over QC6_GSC_INSPECT_PER_DAY (default 2,000):
1. pages with search impressions, most impressions first;
2. then the latest check's pages that answer 200, are indexable and canonical to themselves (shallowest first);
skipping any page inspected in the last QC6_GSC_INSPECT_AGAIN_DAYS days (default 7). Results replace the previous
inspection of the same address (table url_inspections).
"""
from __future__ import annotations

import asyncio
import os
from datetime import datetime
from typing import Any, Dict, List, Optional

import httpx

from qc6 import search_console as sc

INSPECT_API = "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect"
CONCURRENCY = 4


def per_day() -> int:
    return max(0, int(os.environ.get("QC6_GSC_INSPECT_PER_DAY", "2000")))


def again_days() -> int:
    return max(0, int(os.environ.get("QC6_GSC_INSPECT_AGAIN_DAYS", "7")))


async def used_today(pool, site_id: int) -> int:
    return await pool.fetchval("""SELECT count(*) FROM url_inspections WHERE site_id = $1
                                  AND inspected_at >= date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'""", site_id)


async def candidates(pool, site_id: int, run_id: Optional[int], limit: int) -> List[str]:
    """The next addresses to inspect, most important first."""
    rows = await pool.fetch("""
        WITH s AS (SELECT page AS url, sum(impressions) AS n FROM (
                    SELECT page, impressions FROM search_rows WHERE site_id = $1
                    UNION ALL SELECT page, impressions FROM search_page_days WHERE site_id = $1 AND day >= current_date - 90) x
                  GROUP BY page),
             c AS (SELECT url, coalesce((facts->>'depth')::int, 99) AS depth FROM pages
                   WHERE run_id = $2::bigint AND http_status = 200
                     AND coalesce(facts->>'noindex', '0') NOT IN ('1', 'true')
                     AND coalesce(facts->>'canonical_url', '') IN ('', url, coalesce(final_url, url))),
             a AS (SELECT url, 0 AS tier, -n AS ord FROM s WHERE n > 0
                   UNION ALL SELECT url, 1, depth FROM c),
             b AS (SELECT DISTINCT ON (qc_url_key(url)) url, qc_url_key(url) AS k, tier, ord FROM a
                   ORDER BY qc_url_key(url), tier, ord, url)
        SELECT b.url FROM b
        WHERE NOT EXISTS (SELECT 1 FROM url_inspections i WHERE i.site_id = $1 AND qc_url_key(i.url) = b.k
                            AND i.inspected_at >= now() - make_interval(days => $3))
        ORDER BY b.tier, b.ord, b.url LIMIT $4""", site_id, run_id, again_days(), limit)
    return [r["url"] for r in rows]


def _ts(v: Optional[str]) -> Optional[datetime]:
    if not v:
        return None
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse(body: Dict[str, Any]) -> Dict[str, Any]:
    r = ((body or {}).get("inspectionResult") or {}).get("indexStatusResult") or {}
    return {"verdict": r.get("verdict"), "coverage_state": r.get("coverageState"), "indexing_state": r.get("indexingState"),
            "robots_txt_state": r.get("robotsTxtState"), "page_fetch_state": r.get("pageFetchState"),
            "google_canonical": r.get("googleCanonical"), "user_canonical": r.get("userCanonical"),
            "last_crawl_time": _ts(r.get("lastCrawlTime")), "crawled_as": r.get("crawlingUserAgent") or r.get("crawledAs")}


async def _save(pool, site_id: int, url: str, x: Dict[str, Any], error: Optional[str]) -> None:
    await pool.execute("""
        INSERT INTO url_inspections (site_id, url, inspected_at, verdict, coverage_state, indexing_state, robots_txt_state,
                                     page_fetch_state, google_canonical, user_canonical, last_crawl_time, crawled_as, error)
        VALUES ($1, $2, now(), $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
        ON CONFLICT (site_id, url) DO UPDATE SET inspected_at = now(), verdict = $3, coverage_state = $4, indexing_state = $5,
            robots_txt_state = $6, page_fetch_state = $7, google_canonical = $8, user_canonical = $9, last_crawl_time = $10,
            crawled_as = $11, error = $12""",
        site_id, url, x.get("verdict"), x.get("coverage_state"), x.get("indexing_state"), x.get("robots_txt_state"),
        x.get("page_fetch_state"), x.get("google_canonical"), x.get("user_canonical"), x.get("last_crawl_time"),
        x.get("crawled_as"), error)


async def inspect(pool, site: Dict[str, Any], run_id: Optional[int], limit: int = 100) -> Dict[str, Any]:
    """Inspect up to `limit` addresses (never past today's allowance). Returns counts and what is left today."""
    from qcv5.integrations.google_search_console import load_service_account, make_jwt
    cfg = sc.configured(site)
    if not cfg["ready"]:
        raise RuntimeError("Search Console isn't set up: enter the property on the Growth screen and set GOOGLE_SERVICE_ACCOUNT_FILE on the server.")
    left = per_day() - await used_today(pool, site["id"])
    if left <= 0:
        return {"inspected": 0, "indexed": 0, "errors": 0, "left_today": 0, "queued": 0,
                "note": "Today's allowance is used up; Google allows about 2,000 inspections a day per property."}
    urls = await candidates(pool, site["id"], run_id, min(limit, left))
    if not urls:
        return {"inspected": 0, "indexed": 0, "errors": 0, "left_today": left, "queued": 0,
                "note": "Every page has been inspected recently."}
    sa = load_service_account()
    kw: Dict[str, Any] = {"timeout": 60}
    if sc._transport is not None:
        kw["transport"] = sc._transport
    done = {"inspected": 0, "indexed": 0, "errors": 0}
    stop: Dict[str, str] = {}
    async with httpx.AsyncClient(**kw) as c:
        tr = await c.post(sa.get("token_uri") or sc.TOKEN_URL, data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                                                     "assertion": make_jwt(sa)})
        if tr.status_code != 200:
            raise RuntimeError(f"Google didn't accept the service account (HTTP {tr.status_code}).")
        auth = {"Authorization": f"Bearer {tr.json()['access_token']}"}
        sem = asyncio.Semaphore(CONCURRENCY)

        async def one(u: str) -> None:
            if stop:
                return
            async with sem:
                if stop:
                    return
                try:
                    r = await c.post(INSPECT_API, headers=auth, json={"inspectionUrl": u, "siteUrl": cfg["gsc_property"]})
                except httpx.HTTPError as e:
                    done["errors"] += 1
                    await _save(pool, site["id"], u, {}, f"Google didn't answer ({type(e).__name__}).")
                    return
                if r.status_code == 429:
                    stop["why"] = "Google's limit was reached; try again later."
                    return
                if r.status_code == 403:
                    stop["why"] = "Search Console said no: add the service account's e-mail as a user of the property."
                    return
                if r.status_code != 200:
                    done["errors"] += 1
                    msg = ""
                    try:
                        msg = (r.json().get("error") or {}).get("message", "")
                    except ValueError:
                        pass
                    await _save(pool, site["id"], u, {}, f"HTTP {r.status_code}{': ' + msg[:200] if msg else ''}")
                    return
                x = parse(r.json())
                await _save(pool, site["id"], u, x, None)
                done["inspected"] += 1
                done["indexed"] += x["verdict"] == "PASS"
        await asyncio.gather(*(one(u) for u in urls))
    if stop and done["inspected"] == 0 and done["errors"] == 0:
        raise RuntimeError(stop["why"])
    return {**done, "left_today": max(0, per_day() - await used_today(pool, site["id"])), "queued": len(urls),
            "note": stop.get("why")}


def auto_per_day() -> int:
    """How many inspections the worker makes on its own each day per site (the rest of the allowance stays for the
    "Ask Google" button). 0 turns it off."""
    return max(0, int(os.environ.get("QC6_GSC_INSPECT_AUTO", "1000")))


async def daily(pool) -> List[Dict[str, Any]]:
    """Once a day per site with Search Console set up: inspect the next pages, most important first. Several workers
    can call this; the schedule_state row decides which one does each site's day."""
    import logging
    log = logging.getLogger("qc6.url_inspection")
    out: List[Dict[str, Any]] = []
    if auto_per_day() == 0:
        return out
    for s in await pool.fetch("SELECT * FROM sites ORDER BY id"):
        site = dict(s)
        if (site.get("settings") or {}).get("auto_inspect") is False or not sc.configured(site)["ready"]:
            continue
        key = f"site:{site['id']}:inspect"
        won = await pool.fetchval("""INSERT INTO schedule_state (key, last_fired_at) VALUES ($1, now())
                                     ON CONFLICT (key) DO UPDATE SET last_fired_at = now()
                                     WHERE schedule_state.last_fired_at < date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'
                                     RETURNING 1""", key)
        if not won:
            continue                                       # done today (here or by another worker)
        run_id = await pool.fetchval("""SELECT id FROM runs WHERE site_id = $1 AND status = 'completed' AND NOT (options ? 'spot')
                                        ORDER BY id DESC LIMIT 1""", site["id"])
        try:
            lim = (site.get("settings") or {}).get("auto_inspect_limit")
            r = await inspect(pool, site, run_id, int(lim) if lim else auto_per_day())
            out.append({"site_id": site["id"], **r})
        except Exception as e:                             # noqa: BLE001  one site's trouble never stops the others
            log.warning("daily URL inspection failed for site %s: %s", site["id"], e)
            out.append({"site_id": site["id"], "error": str(e)})
    return out
