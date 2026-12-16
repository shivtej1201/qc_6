"""Custom JavaScript on every page (site setting custom_js_scope = "all"): after the crawl, each page that answered
2xx with HTML is opened in a headless browser, action snippets run first (click a tab, scroll, open a menu), then
the value and flag snippets. Answers are kept on the page (facts.custom_js); flags become problems.

Polite like the rest of QC: every request to the site takes a token from the same per-host budget (robots.txt
Crawl-delay included), images, media and fonts aren't downloaded, and a page gets 20 s to load. Pages are opened
by a few tabs at once (QC6_JS_TABS, default 4), up to the site's js_max_pages (default 10,000). A paused check
resumes where it stopped: pages that already have answers are skipped.
"""
from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, List, Optional

from qc6 import custom_js
from qc6.crawl.budget import HostBudget
from qc6.settings import settings
from qc6.workers.analysis import Item, apply, close_run, page_outcomes, spot_pages
from qc6.workers.visit import default_user_agent, make_route_guard

TABS = int(os.environ.get("QC6_JS_TABS", "4"))
MAX_PAGES = 10_000
SKIP = {"image", "media", "font"}


def wanted(site: Dict[str, Any]) -> bool:
    st = site.get("settings") or {}
    return bool(st.get("custom_js")) and st.get("custom_js_scope") == "all"


async def run_js_stage(pool, browser, run_id: int, site: Dict[str, Any], opts: Dict[str, Any],
                       control: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    st = site.get("settings") or {}
    rules = st.get("custom_js") or []
    limit = int(st.get("js_max_pages") or MAX_PAGES)
    rows = await pool.fetch("""SELECT url, template_id, (facts ? 'custom_js') AS done FROM pages
                               WHERE run_id = $1 AND http_status BETWEEN 200 AND 299
                                 AND coalesce(facts->>'content_type', 'text/html') ILIKE '%html%'
                               ORDER BY id LIMIT $2""", run_id, limit)
    todo = [r for r in rows if not r["done"]]
    from qc6.presets import engine_options
    from qc6.robots_delay import paced_rate
    rate = paced_rate(engine_options(st, opts)["target_rps"], opts.get("_crawl_delay"))
    await HostBudget.ensure(pool, site["primary_host"], rate_rps=rate, burst=max(1.0, min(2.0, rate)))
    budget = HostBudget(pool, site["primary_host"], share=max(settings.visit_share, 0.5))
    guard = make_route_guard(site, budget)
    ua = await default_user_agent(browser)
    ctx = await browser.new_context(user_agent=ua, locale=st.get("locale", "en-IN"), java_script_enabled=True,
                                    accept_downloads=False, service_workers="block")

    async def route(r):
        if r.request.resource_type in SKIP:
            return await r.abort()
        await guard(r)
    await ctx.route("**/*", route)
    q: asyncio.Queue = asyncio.Queue()
    for r in todo:
        q.put_nowait(r)
    stop = (control or {}).get("stop") or asyncio.Event()
    done = {"n": 0, "failed": 0}

    async def tab():
        page = await ctx.new_page()
        try:
            while not q.empty() and not stop.is_set():
                r = q.get_nowait()
                try:
                    await page.goto(r["url"], wait_until="load", timeout=20_000)
                    try:
                        await page.wait_for_load_state("networkidle", timeout=3_000)
                    except Exception:
                        pass
                    out = await custom_js.run(page, rules)
                except Exception as e:                       # noqa: BLE001  a page that won't load keeps its reason
                    done["failed"] += 1
                    out = {"(page)": {"error": f"Page did not load: {str(e).splitlines()[0][:150]}"}}
                await pool.execute("UPDATE pages SET facts = facts || jsonb_build_object('custom_js', $3::jsonb) "
                                   "WHERE run_id = $1 AND url = $2", run_id, r["url"], out)
                done["n"] += 1
                if done["n"] % 25 == 0:
                    await pool.execute("UPDATE runs SET progress = progress || $2::jsonb WHERE id = $1", run_id,
                                       {"stage": "javascript", "js_done": done["n"], "js_total": len(todo)})
        finally:
            await page.close()
    try:
        await asyncio.gather(*(tab() for _ in range(max(1, min(TABS, 16)))))
    finally:
        await ctx.close()
    if control is not None and control.get("pause"):
        return {"paused": True}

    found = await pool.fetch("""SELECT url, template_id, facts->'custom_js' AS js FROM pages
                                WHERE run_id = $1 AND facts ? 'custom_js'""", run_id)
    items: List[Item] = []
    for r in found:
        for name, v in (r["js"] or {}).items():
            if isinstance(v, dict) and v.get("flag"):
                items.append(Item("CUSTOM_JS_FLAG", r["url"], "visit", r["template_id"], name, {"value": str(v.get("value"))[:110]},
                                  {"device": "crawler", "value": v.get("value")}))
    spot = await spot_pages(pool, run_id)
    applied = await apply(pool, run_id, site["id"], items, spot=spot is not None, checked=len(found))   # pages the JS ran on
    moved = await close_js(pool, run_id, site, found, spot)
    return {"js_pages": len(found), "js_failed": done["failed"], "js_flagged": len({i.page_url for i in items}),
            "js_capped": len(rows) >= limit, **{f"js_{k}": v for k, v in applied.items()}, "js_lifecycle": moved}


async def close_js(pool, run_id: int, site: Dict[str, Any], found, spot) -> Dict[str, int]:
    """Phase 3.1: only the pages your JavaScript actually ran on can verify its fixes. A page left out by the cap says
    nothing; a page that didn't load holds its fixes ('js_page_error')."""
    broken = {r["url"] for r in found if isinstance((r["js"] or {}).get("(page)"), dict)}
    ran = {r["url"] for r in found} - broken
    outcomes = {**await page_outcomes(pool, run_id), **{u: "js_page_error" for u in broken}}
    return await close_run(pool, run_id, site["id"], ["visit"], complete=True,
                           pages=ran if spot is None else ran & spot, rules=["CUSTOM_JS_FLAG"], outcomes=outcomes)
