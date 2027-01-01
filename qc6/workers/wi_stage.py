"""Website Intelligence components stage (WI-2): after the crawl of a coverage or full check, for a site with component
definitions (qc6.wi.components):

1. a sample of pages is opened in a headless browser (owner decision D2): the first `wi_per_template` pages of each
   page type (default 3, by address, so the same pages each time) plus the site's own list `wi_urls` (pages of this
   check only). Each sampled page is read twice, read-only: right after the document is parsed (dom) and after load
   plus a bounded wait for the network to go quiet (hydrated, with visibility);
2. every page's status per component is derived (qc6.wi.status) from its server HTML (read during the crawl, every
   page) and, on sampled pages, the browser views;
3. the observations are stored in wi_observations for this check.

Missing evidence is never a pass: a page that was not sampled, or whose browser view failed, keeps NOT_VERIFIED for a
component its server HTML doesn't show; when no browser can be started, every such page says so.

Polite like the rest of QC: requests take tokens from the same per-host budget, images / media / fonts aren't
downloaded, the same SSRF route guard as the visits applies, a page gets 20 s. A paused check resumes: sampled pages
that already have their browser views are not opened again. No findings or score changes in this step.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from collections import defaultdict
from typing import Any, Dict, List, Optional

from qc6.crawl.budget import HostBudget
from qc6.settings import settings
from qc6.wi import capture, evidence, findings as WF, interact, observe, redact
from qc6.workers.analysis import VERIFIABLE_STATES, Item, apply, close_run, page_outcomes, spot_pages

log = logging.getLogger("qc6.wi")
TABS = int(os.environ.get("QC6_WI_TABS", "3"))
PER_TEMPLATE = 3
MAX_PER_TEMPLATE = 50
MAX_URLS = 200
MAX_SAMPLE = 2_000
SKIP = {"image", "media", "font"}
LOAD_MS = 20_000
CHUNK = 5_000
SETTLE_MS = 3_000


def wanted(site: Dict[str, Any]) -> bool:
    return bool(observe.enabled(site.get("settings")))


def sample(rows: List[Dict[str, Any]], per_template: int, urls: List[str]) -> List[str]:
    """Reproducible: the first per_template addresses of each template (sorted), then the site's own list."""
    by_tpl: Dict[Any, List[str]] = defaultdict(list)
    for r in rows:
        by_tpl[r["template_id"]].append(r["url"])
    chosen: List[str] = []
    seen = set()
    for tpl in sorted(by_tpl, key=lambda t: (t is None, t if t is not None else 0)):
        for u in sorted(by_tpl[tpl])[:per_template]:
            if u not in seen:
                seen.add(u)
                chosen.append(u)
    have = {r["url"] for r in rows}
    for u in urls:
        if u in have and u not in seen:
            seen.add(u)
            chosen.append(u)
    return chosen[:MAX_SAMPLE]


async def _browse(pool, browser, run_id: int, site: Dict[str, Any], opts: Dict[str, Any], comps, todo: List[str],
                  stop: asyncio.Event, device: str = "desktop", ids: Optional[Dict[str, int]] = None,
                  shots: Optional[evidence.Budget] = None) -> Dict[str, int]:
    """Open the sample pages in the browser and keep what each component shows (pages.facts.wi_browser). On a phone
    (device "mobile", WI-8) only the page's views are read, into pages.facts.wi_phone: the page API calls, the
    analytics data layer and the clicks are read once, on the computer screen."""
    from qc6.presets import engine_options
    from qc6.robots_delay import paced_rate
    from qc6.workers.visit import DEVICES, default_user_agent, make_route_guard
    phone = device == "mobile"
    fact = "wi_phone" if phone else "wi_browser"
    st = site.get("settings") or {}
    rate = paced_rate(engine_options(st, opts)["target_rps"], opts.get("_crawl_delay"))
    await HostBudget.ensure(pool, site["primary_host"], rate_rps=rate, burst=max(1.0, min(2.0, rate)))
    budget = HostBudget(pool, site["primary_host"], share=max(settings.visit_share, 0.5))
    guard = make_route_guard(site, budget)
    ua = await default_user_agent(browser)
    screen = DEVICES["mobile"] if phone else {}       # the computer screen keeps the browser's default size
    ctx = await browser.new_context(user_agent=ua, locale=st.get("locale", "en-IN"), java_script_enabled=True,
                                    accept_downloads=False, service_workers="block", **screen)

    interacting: set = set()                            # pages whose clicks run now: no navigation away allowed

    async def route(r):
        if r.request.resource_type in SKIP:
            return await r.abort()
        if interacting and r.request.is_navigation_request():
            try:
                if r.request.frame.page in interacting:
                    return await r.abort()
            except Exception:                            # noqa: BLE001  a detached frame: let the guard decide
                pass
        await guard(r)
    await ctx.route("**/*", route)
    args = observe.browser_args(comps)
    watch = [] if phone else capture.watched(comps)
    dl_signals = capture.datalayer_signals(comps)
    clicks = [] if phone else [c for c in comps if c.get("interaction")]
    q: asyncio.Queue = asyncio.Queue()
    for u in todo:
        q.put_nowait(u)
    done = {"n": 0, "failed": 0}

    async def read(resp, key: str, fields: List[str]) -> Dict[str, Any]:
        """One watched response: status, time, allowlisted redacted fields; never header values or cookies."""
        req = resp.request
        try:
            await asyncio.wait_for(resp.finished(), timeout=SETTLE_MS / 1000)
        except Exception:                                # noqa: BLE001
            pass
        ms = None
        try:
            end = (req.timing or {}).get("responseEnd", -1)
            ms = int(end) if end is not None and end >= 0 else None
        except Exception:                                # noqa: BLE001
            pass
        status = resp.status
        headers = resp.headers or {}
        body = None
        try:
            size = int(headers.get("content-length") or 0)
        except ValueError:
            size = 0
        if status < 400:
            if size > capture.MAX_BODY:
                body = b"x" * (capture.MAX_BODY + 1)    # not read: too large to keep anything from
            else:
                try:
                    body = await asyncio.wait_for(resp.body(), timeout=SETTLE_MS / 1000)
                except Exception:                        # noqa: BLE001  e.g. a redirect or an aborted body
                    body = None
        out, kept, missing = capture.outcome(status, ms, body, headers.get("content-type") or "", fields)
        return {"component_key": key, "method": req.method, "endpoint": capture.endpoint(req.url), "status": status,
                "ms": ms, "outcome": out, "fields": {**kept, **({"_missing": missing} if missing else {})},
                "header_names": redact.header_names(headers)}

    async def tab():
        page = await ctx.new_page()
        cur: Dict[str, Any] = {"pending": [], "calls": []}

        def on_response(resp):
            m = capture.match(watch, resp.url) if watch else None
            if m and len(cur["pending"]) + len(cur["calls"]) < capture.MAX_CALLS_PER_PAGE:
                cur["pending"].append(asyncio.ensure_future(read(resp, *m)))

        def on_failed(req):
            m = capture.match(watch, req.url) if watch else None
            if m and len(cur["pending"]) + len(cur["calls"]) < capture.MAX_CALLS_PER_PAGE:
                why = str(req.failure or "")[:150]
                cur["calls"].append({"component_key": m[0], "method": req.method, "endpoint": capture.endpoint(req.url),
                                     "status": None, "ms": None, "outcome": "failed",
                                     "fields": {"_failure": why} if why else {}, "header_names": []})
        page.on("response", on_response)
        page.on("requestfailed", on_failed)
        try:
            while not q.empty() and not stop.is_set():
                url = q.get_nowait()
                cur["pending"], cur["calls"] = [], []
                out: Dict[str, Any]
                try:
                    await page.goto(url, wait_until="domcontentloaded", timeout=LOAD_MS)
                    dom = observe.clean_browser(await page.evaluate(observe.BROWSER_JS, args), comps)
                    try:
                        await page.wait_for_load_state("load", timeout=LOAD_MS)
                        await page.wait_for_load_state("networkidle", timeout=SETTLE_MS)
                    except Exception:                    # noqa: BLE001  a page that never goes quiet: read it as it is
                        pass
                    hyd = observe.clean_browser(await page.evaluate(observe.BROWSER_JS, args), comps)
                    out = {"dom": dom, "hydrated": hyd}
                    if not phone:
                        out["datalayer"] = capture.clean_datalayer(await page.evaluate(capture.DATALAYER_JS, dl_signals))
                    if shots is not None and ids and url in ids:   # before any click: the page as it loaded
                        out.update(await shots.take(page, ids[url], device))
                    if clicks:                           # after every view was read: clicks can't change them
                        interacting.add(page)
                        try:
                            res = {}
                            for c in clicks:
                                if (hyd.get(c["key"]) or {}).get("found"):
                                    res[c["key"]] = await interact.run(page, c)
                            out["interactions"] = res
                        finally:
                            interacting.discard(page)
                except Exception as e:                   # noqa: BLE001  a page that won't load keeps its reason
                    done["failed"] += 1
                    out = {"error": f"Page did not load in the browser: {str(e).splitlines()[0][:150]}"}
                calls = list(cur["calls"])
                if cur["pending"]:
                    fin, _ = await asyncio.wait(cur["pending"], timeout=SETTLE_MS / 1000 + 1)
                    for f in fin:
                        if not f.cancelled() and f.exception() is None:
                            calls.append(f.result())
                    for f in cur["pending"]:
                        if not f.done():
                            f.cancel()
                async with pool.acquire() as conn:
                    async with conn.transaction():
                        await conn.execute("UPDATE pages SET facts = facts || jsonb_build_object($4::text, $3::jsonb) "
                                           "WHERE run_id = $1 AND url = $2", run_id, url, out, fact)
                        if phone:
                            done["n"] += 1
                            continue
                        await conn.execute("DELETE FROM wi_api_calls WHERE run_id = $1 AND page_url = $2", run_id, url)
                        for c in calls:
                            await conn.execute(
                                """INSERT INTO wi_api_calls (run_id, page_url, component_key, method, endpoint, status, ms,
                                                             outcome, fields, header_names)
                                   VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)""",
                                run_id, url, c["component_key"], c["method"], c["endpoint"], c["status"], c["ms"],
                                c["outcome"], c["fields"], c["header_names"])
                done["n"] += 1
                done["calls"] = done.get("calls", 0) + len(calls)
        finally:
            await page.close()
    try:
        await asyncio.gather(*(tab() for _ in range(max(1, min(TABS, 8)))))
    finally:
        await ctx.close()
    return done


def _phone_records(run_id: int, site_id: int, c: Dict[str, Any], r: Dict[str, Any], ssr: Optional[Dict[str, Any]],
                   browser_note: Optional[str]) -> List[tuple]:
    """One component on one sample page as read on a phone: device "mobile" rows of the browser views, each with the
    status the page would have from that screen (qc6.wi.observe.page_status, as for the computer screen). The
    "hydrated" row is always kept, so a page not read on a phone says why. Evidence only: problems and the WI score
    come from the computer screen, as before."""
    ph = r.get("ph") if isinstance(r.get("ph"), dict) else None
    dom = ph.get("dom", {}).get(c["key"]) if ph and "dom" in ph else None
    hyd = ph.get("hydrated", {}).get(c["key"]) if ph and "hydrated" in ph else None
    res = observe.page_status(c, r["url"], r["ptype"], ssr, dom, hyd)
    ev: Dict[str, Any] = {"client_only": res["client_only"], "hidden": res["hidden"],
                          **{k: ph[k] for k in ("screenshot", "screenshot_skipped") if ph and k in ph}}
    if res["status"] == "NOT_VERIFIED":
        why = browser_note or (ph or {}).get("error") or (None if ph else "Not read on a phone in this check")
        if ssr is None:
            why = why or "The server HTML of this page was not read for components"
        if why:
            ev["reason"] = why
    out = []
    for view, src in (("dom", dom), ("hydrated", hyd), ("visible", hyd)):
        found = res["views"][view]
        if found is None and view != "hydrated":
            continue
        value = {"text": src["text"]} if src and src.get("found") and src.get("text") else {}
        evid = {**ev, **({"selector": src["selector"], "count": src.get("count")} if src and src.get("selector") else {})}
        out.append((run_id, site_id, c["key"], r["url"], "mobile", view, found, res["status"], value, evid))
    return out


async def record_fixes(pool, run_id: int, site: Dict[str, Any], comps, items: List[Item], judged: Dict[tuple, tuple],
                       observed: set) -> Dict[str, Any]:
    """WI_ problems (qc6.wi.findings) into Problems with the usual lifecycle. A fix not seen in this check is confirmed
    fixed only where this check decided its component on every page it was last found on; otherwise it is held
    ('component_not_verified'). A fix whose component is no longer defined is left as it is."""
    spot = await spot_pages(pool, run_id)
    applied = await apply(pool, run_id, site["id"], items, spot=spot is not None, checked=len(observed))
    by_key = {c["key"]: c for c in comps}
    seen = {r["fix_id"] for r in await pool.fetch("SELECT DISTINCT fix_id FROM findings WHERE run_id = $1", run_id)}
    rows = await pool.fetch("""SELECT f.id, f.rule, f.subject, array_agg(fd.page_url) AS pages FROM fixes f
                               JOIN findings fd ON fd.fix_id = f.id AND fd.run_id = f.last_seen_run
                               WHERE f.site_id = $1 AND f.source = 'visit' AND f.rule = ANY($2::text[])
                                 AND f.status = ANY($3::text[]) GROUP BY f.id, f.rule, f.subject""",
                            site["id"], list(WF.RULES), list(VERIFIABLE_STATES))
    hold: Dict[int, Dict[str, Any]] = {}
    keep: set = set()
    for f in rows:
        if f["id"] in seen:
            continue
        comp = by_key.get(f["subject"])
        if comp is None:
            keep.add(f["id"])
            continue
        undecided = [u for u in f["pages"] if not WF.decided(f["rule"], comp, *(judged.get((u, f["subject"])) or (None, {})))]
        if undecided:
            hold[f["id"]] = {"pages": len(undecided), "example": undecided[0], "why": "component_not_verified"}
    pages = observed if spot is None else observed & spot
    moved = await close_run(pool, run_id, site["id"], ["visit"], complete=True, pages=pages, rules=list(WF.RULES),
                            outcomes=await page_outcomes(pool, run_id), hold=hold, keep=keep)
    return {**{f"wi_{k}": v for k, v in applied.items()}, "wi_lifecycle": moved, "wi_fixes_held": len(hold)}


PRICE_TYPES = ("price", "emi")


def business_values(c: Dict[str, Any], ssr: Optional[Dict[str, Any]], hyd: Optional[Dict[str, Any]],
                    jsonld: Optional[Dict[str, Any]], api: Optional[Dict[str, Any]],
                    datalayer: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """WI-4 evidence for one component on one page: the price / EMI amount per source and whether they agree; for a
    finance component, the auto-lead flag from its configured signal and the plans its API returned. Only values the
    page, its structured data or its API gave; nothing calculated."""
    from qc6.wi import components as WC, pricing
    out: Dict[str, Any] = {}
    if c["type"] in PRICE_TYPES:
        vals: Dict[str, Any] = {}
        if ssr and ssr.get("found"):
            vals["ssr"] = ssr.get("text")
        if hyd and hyd.get("found"):
            vals["hydrated"] = hyd.get("text")
        if c["type"] == "price" and jsonld and jsonld.get("price") is not None:
            vals["jsonld"] = jsonld["price"]
        vf = (c.get("api") or {}).get("value_field")
        if vf and api:
            vals["api"] = pricing.first_value(api, vf)
        if vals:
            out["prices"] = pricing.compare(vals)
    fin = c.get("finance") or {}
    found = bool((ssr and ssr.get("found")) or (hyd and hyd.get("found")))
    if c["type"] == "finance" and found:               # a flag for a component that isn't on the page means nothing
        sig = fin.get("auto_lead_signal")
        observed = None
        if sig:
            if sig["kind"] == "attribute":
                observed = (hyd or {}).get("attr") if hyd and hyd.get("found") else (ssr or {}).get("attr")
            elif sig["kind"] == "datalayer_key":
                observed = ((datalayer or {}).get("signals") or {}).get(sig["name"])
            elif sig["kind"] == "api_field" and api:
                observed = pricing.first_value(api, sig["name"])
        out["auto_lead"] = WC.auto_lead(sig, observed)
        if not sig:
            out["auto_lead_why"] = "No auto-lead signal is configured for this component"
        elif observed is None:
            out["auto_lead_why"] = "The configured signal was not observed on this page"
        p = pricing.plans(api or {}, fin.get("plans_field")) if fin.get("plans_field") else None
        if p is not None:
            out["plans"] = {"count": len(p), "values": p[:20]}
    rf = c.get("results_field")
    if c["type"] == "store_locator" and rf and api is not None and rf in api:
        v = api[rf]
        out["results"] = len(v) if isinstance(v, list) else (0 if v in (None, "") else 1)
    return out


def page_price(comps, pre: Dict[str, Dict[str, Any]]) -> Optional[Any]:
    """The page's price for WI-9's checks: the amount its price blocks agree on. None when there is none, or when
    they disagree (a price mismatch is its own problem; nothing else is checked against a price in doubt)."""
    from decimal import Decimal
    seen = set()
    for c in comps:
        p = (pre.get(c["key"]) or {}).get("prices") if c["type"] == "price" else None
        if not p or not p.get("amounts"):
            continue
        if p.get("consistent") is False:
            return None
        seen |= {Decimal(a).quantize(Decimal("0.01")) for a in p["amounts"].values()}
    return next(iter(seen)) if len(seen) == 1 else None


def data_values(c: Dict[str, Any], ssr: Optional[Dict[str, Any]], hyd: Optional[Dict[str, Any]],
                api: Optional[Dict[str, Any]], price: Optional[Any], extra: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """WI-9: the values inside one component on one page, and the checks on them (qc6.wi.fields)."""
    from qc6.wi import fields as WFD
    spec = c.get("data")
    if not spec:
        return None
    views = {v: (src or {}).get("data") or [] for v, src in (("ssr", ssr), ("hydrated", hyd)) if src and src.get("found")}
    if not views:
        return None
    offered = (extra.get("plans") or {}).get("values")
    return WFD.checks(spec, views, api, price, offered, list(views))


async def run_wi_stage(pool, browser, run_id: int, site: Dict[str, Any], opts: Dict[str, Any],
                       control: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    st = site.get("settings") or {}
    comps = observe.enabled(st)
    if not comps:
        return {"wi_components": 0}
    per_tpl = max(0, min(MAX_PER_TEMPLATE, int(st.get("wi_per_template", PER_TEMPLATE))))
    urls = [str(u) for u in (st.get("wi_urls") or [])][:MAX_URLS]
    rows = [dict(r) for r in await pool.fetch(
        """SELECT id, url, template_id, facts->'wi_ssr' AS ssr, facts->'wi_browser' AS br, facts->'wi_phone' AS ph,
                  facts->>'site_page_type' AS ptype
           FROM pages WHERE run_id = $1 AND http_status BETWEEN 200 AND 299
             AND coalesce(facts->>'content_type', 'text/html') ILIKE '%html%' ORDER BY id""", run_id)]
    chosen = sample(rows, per_tpl, urls) if (per_tpl or urls) else []
    phone = bool(st.get("wi_phone"))                   # WI-8: the sample also on a phone screen
    shots = evidence.Budget(run_id) if st.get("wi_screenshots") else None   # WI-8: screenshots, 500 MB per check
    ids = {r["url"]: r["id"] for r in rows}
    todo = [u for u in chosen if u not in {r["url"] for r in rows if r["br"] is not None}]
    todo_phone = [u for u in chosen if u not in {r["url"] for r in rows if r["ph"] is not None}] if phone else []
    stop = (control or {}).get("stop") or asyncio.Event()
    browser_note = None
    own_pw = None
    browsed = {"n": 0, "failed": 0, "calls": 0}
    phoned = {"n": 0, "failed": 0}
    if todo or todo_phone:
        try:
            if browser is None:
                from playwright.async_api import async_playwright
                own_pw = await async_playwright().start()
                browser = await own_pw.chromium.launch()
            if todo:
                browsed = await _browse(pool, browser, run_id, site, opts, comps, todo, stop, ids=ids, shots=shots)
            if todo_phone and not stop.is_set():
                phoned = await _browse(pool, browser, run_id, site, opts, comps, todo_phone, stop, device="mobile",
                                       ids=ids, shots=shots)
        except Exception as e:                           # noqa: BLE001  no browser: NOT_VERIFIED, never a pass
            browser_note = f"The browser could not be started: {str(e).splitlines()[0][:150]}"
            log.warning("WI browser views skipped for run %s: %s", run_id, browser_note)
        finally:
            if own_pw is not None:
                try:
                    await own_pw.stop()
                except Exception:                        # noqa: BLE001
                    pass
    if control is not None and control.get("pause"):
        return {"paused": True}
    if (todo or todo_phone) and browser_note is None:   # read the browser views back (this run's, resumed ones too)
        got = {r["url"]: r for r in await pool.fetch(
            "SELECT url, facts->'wi_browser' AS br, facts->'wi_phone' AS ph FROM pages WHERE run_id = $1 "
            "AND url = ANY($2::text[])", run_id, chosen)}
        for r in rows:
            if r["url"] in got:
                r["br"], r["ph"] = got[r["url"]]["br"], got[r["url"]]["ph"]
    sampled = set(chosen)
    api_fields: Dict[tuple, Dict[str, Any]] = {}       # (page, component) -> fields of its first good API call
    for a in await pool.fetch("SELECT page_url, component_key, fields FROM wi_api_calls WHERE run_id = $1 "
                              "AND outcome IN ('ok', 'slow') ORDER BY id", run_id):
        api_fields.setdefault((a["page_url"], a["component_key"]), a["fields"] or {})
    records = []
    items: List[Item] = []
    judged: Dict[tuple, tuple] = {}                     # (page, component) -> (status, evidence) of this check
    counts: Dict[str, Dict[str, int]] = {c["key"]: defaultdict(int) for c in comps}
    for r in rows:
        ssr_all = r["ssr"] if isinstance(r["ssr"], dict) else None
        ssr_err = bool(ssr_all and ssr_all.get("_error"))
        br = r["br"] if isinstance(r["br"], dict) else None
        pre: Dict[str, Dict[str, Any]] = {}
        views_of: Dict[str, tuple] = {}
        for c in comps:
            ssr = None if (ssr_all is None or ssr_err) else ssr_all.get(c["key"])
            dom = br.get("dom", {}).get(c["key"]) if br and "dom" in br else None
            hyd = br.get("hydrated", {}).get(c["key"]) if br and "hydrated" in br else None
            views_of[c["key"]] = (ssr, dom, hyd)
            pre[c["key"]] = business_values(c, ssr, hyd, (ssr_all or {}).get("_jsonld"),
                                            api_fields.get((r["url"], c["key"])), (br or {}).get("datalayer"))
        price = page_price(comps, pre)
        for c in comps:
            ssr, dom, hyd = views_of[c["key"]]
            extra = pre[c["key"]]
            data = data_values(c, ssr, hyd, api_fields.get((r["url"], c["key"])), price, extra)
            if data is not None:
                extra["data"] = data
                emi = ((data["plans"] or [{}])[0].get("fields") or {}).get("emi_amount") if data["plans"] else None
                if c["type"] == "emi" and emi:          # the EMI amount, not the first number in the block's text
                    from qc6.wi import pricing
                    extra["prices"] = pricing.compare(emi["sources"])
            mismatch = bool(extra.get("prices") and extra["prices"]["consistent"] is False) or \
                bool(data and data.get("problems"))
            act = ((br or {}).get("interactions") or {}).get(c["key"])
            if act:
                extra["interaction"] = act
            res = observe.page_status(c, r["url"], r["ptype"], ssr, dom, hyd, mismatch=mismatch,
                                      failed=interact.failed(act) or bool(data and data.get("missing")))
            if not res["applies"] and not any(res["views"].values()):
                continue                                 # not expected here and not found: nothing to keep
            reason = None
            if ssr is None:
                reason = "The server HTML of this page was not read for components" if not ssr_err else \
                    "Reading the server HTML for components failed on this page"
            elif r["url"] not in sampled:
                reason = "Not in the browser sample" if per_tpl or urls else "Browser views are off for this site"
            elif browser_note:
                reason = browser_note
            elif br and br.get("error"):
                reason = br["error"]
            ev = {"sampled": r["url"] in sampled, "client_only": res["client_only"], "hidden": res["hidden"], **extra,
                  **({"reason": reason} if reason and res["status"] == "NOT_VERIFIED" else {}),
                  **{k: br[k] for k in ("screenshot", "screenshot_skipped") if br and k in br}}
            for view, found, src in (("ssr", res["views"]["ssr"], ssr), ("dom", res["views"]["dom"], dom),
                                     ("hydrated", res["views"]["hydrated"], hyd), ("visible", res["views"]["visible"], hyd)):
                if view != "ssr" and found is None:
                    continue
                value = {"text": src["text"]} if src and src.get("found") and src.get("text") else {}
                evid = {**({k: v for k, v in ev.items() if k != "data"} if view != "ssr" else ev),   # values once
                        **({"selector": src["selector"], "count": src.get("count")} if src and src.get("selector") else {})}
                records.append((run_id, site["id"], c["key"], r["url"], "desktop", view, found, res["status"], value, evid))
            if phone and r["url"] in sampled:            # WI-8: the same component on a phone (evidence, no problem)
                records.extend(_phone_records(run_id, site["id"], c, r, ssr, browser_note))
            counts[c["key"]][res["status"]] += 1
            judged[(r["url"], c["key"])] = (res["status"], ev)
            for rule in WF.rules_for(res["status"], c, ev, interact.failed(act)):
                items.append(Item(rule, r["url"], "visit", r.get("template_id"), c["key"], {"value": WF.value(rule, c, ev)},
                                  {"component": "Website components", "component_key": c["key"], "type": c["type"],
                                   "priority": c.get("priority"), "owner_team": c.get("owner_team"),
                                   "status": res["status"],
                                   **{k: ev[k] for k in ("prices", "interaction", "reason") if k in ev},
                                   **({"values": {k: ev["data"][k] for k in ("problems", "missing")}} if "data" in ev else {})}))
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("DELETE FROM wi_observations WHERE run_id = $1", run_id)
            for i in range(0, len(records), CHUNK):
                part = records[i:i + CHUNK]
                cols = list(zip(*part))
                await conn.execute(
                    """INSERT INTO wi_observations (run_id, site_id, component_key, page_url, device, view, found, status,
                                                    value, evidence)
                       SELECT * FROM unnest($1::bigint[], $2::bigint[], $3::text[], $4::text[], $5::text[], $6::text[],
                                            $7::boolean[], $8::text[], $9::text[]::jsonb[], $10::text[]::jsonb[])""",
                    list(cols[0]), list(cols[1]), list(cols[2]), list(cols[3]), list(cols[4]), list(cols[5]),
                    list(cols[6]), list(cols[7]), [json.dumps(v) for v in cols[8]], [json.dumps(v) for v in cols[9]])
    fixes = await record_fixes(pool, run_id, site, comps, items, judged, {r["url"] for r in rows})
    return {"wi_components": len(comps), "wi_pages": len(rows), "wi_sampled": len(chosen), **fixes,
            "wi_browsed": browsed["n"], "wi_browser_failed": browsed["failed"], "wi_api_calls": await pool.fetchval("SELECT count(*) FROM wi_api_calls WHERE run_id = $1", run_id),
            "wi_urls_not_in_check": len([u for u in urls if u not in {r['url'] for r in rows}]),
            "wi_browser_unavailable": browser_note is not None, "wi_observations": len(records),
            "wi_phone_browsed": phoned["n"], "wi_phone_failed": phoned["failed"],
            **({"wi_screenshots": shots.kept, "wi_screenshots_skipped": shots.skipped,
                "wi_screenshots_failed": shots.failed, "wi_evidence_bytes": shots.used} if shots is not None else {}),
            "wi_status": {k: dict(v) for k, v in counts.items()}}
