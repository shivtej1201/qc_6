"""Visit plan -> real-visitor review -> findings (blueprint §5 steps 5-7, §6.3)."""
from __future__ import annotations

import logging
import os
import random
from collections import defaultdict
from typing import Any, Dict, List, Optional

from qc6 import evidence as E
from qc6 import image_render, image_rendered
from qc6.crawl.budget import HostBudget
from qc6.settings import settings
from qc6.workers.analysis import spot_pages
from qc6.workers.analysis import REMOVED, VERIFIABLE_STATES, Item, apply, close_run, notify, visit_outcomes
from qc6.workers.visit import VisitResult, VisitTarget, run_visits

log = logging.getLogger("qc6.visit_stage")

LCP_POOR_MS, CLS_POOR, INP_POOR_MS = 2500, 0.1, 200
SERIOUS = {"serious", "critical"}
VITAL_OF = {"LAYOUT_SHIFT": "CLS", "SLOW_MAIN_CONTENT": "LCP", "SLOW_RESPONSE_TO_TAP": "INP"}


async def plan(pool, run_id: int, per_template: int = 25, mobile_share: float = 0.6, seed: int = 11,
               max_visits: int = 10_000, traffic: Optional[Dict[str, int]] = None) -> List[VisitTarget]:
    """Every template gets up to `per_template` pages (random but reproducible), plus every page the server HTML
    marks as a likely JavaScript shell. Device per visit follows the mobile share (from GA4 when connected)."""
    rng = random.Random(seed)
    rows = await pool.fetch("SELECT url, template_id, facts FROM pages WHERE run_id = $1 AND http_status BETWEEN 200 AND 299",
                            run_id)
    by_tpl: Dict[Optional[int], List] = defaultdict(list)
    for r in rows:
        by_tpl[r["template_id"]].append(r)
    chosen, seen = [], set()
    import urllib.parse as _up
    traffic = traffic or {}
    for tpl, rs in sorted(by_tpl.items(), key=lambda kv: -len(kv[1])):
        # pages people actually land on first (GA4), the rest of the sample at random, so rare pages still get seen
        busy = sorted((r for r in rs if traffic.get(_up.urlsplit(r["url"]).path, 0) > 0),
                      key=lambda r: -traffic[_up.urlsplit(r["url"]).path])
        top = busy[: (per_template + 1) // 2]
        rest = [r for r in rs if r not in top]
        for r in top + rng.sample(rest, min(per_template - len(top), len(rest))):
            chosen.append(r)
            seen.add(r["url"])
    # Pages whose HTML looks like a JavaScript shell are rendered in the browser too (CrawlPulse crawling engine §3:
    # Playwright only where hydration is needed), up to QC6_RENDER_MAX of them, and they go FIRST so the visit limit
    # never squeezes them out; the rendered page is compared with the raw HTML (content / links only after JS).
    js = [r for r in rows if r["url"] not in seen and (r["facts"] or {}).get("js_rendering_suspected")][:RENDER_MAX]
    chosen = (js + chosen)[:max(max_visits, len(js))]
    return [VisitTarget(r["url"], "mobile" if rng.random() < mobile_share else "desktop", r["template_id"], dict(r["facts"] or {}))
            for r in chosen]


RENDER_MAX = int(os.environ.get("QC6_RENDER_MAX", "50"))


def _short(u: str) -> str:
    """An image address short enough for a fix title: its file name."""
    p = u.split("?", 1)[0].rstrip("/")
    return (p.rsplit("/", 1)[-1] or p)[:80]


def visited_pages(results: List[VisitResult]) -> Dict[Optional[int], int]:
    """Phase 3.4: pages checked per template = distinct pages with a successful visit (a page visited on desktop and
    mobile is one page; the 'at least half of the visits' threshold in findings_from is unchanged)."""
    out: Dict[Optional[int], set] = defaultdict(set)
    for r in results:
        if r.status == "ok":
            out[r.template_id].add(r.url)
    return {t: len(u) for t, u in out.items()}


def findings_from(results: List[VisitResult], host: str) -> Dict[str, Any]:
    """Per template: a problem counts when it shows up on at least half of that template's successful visits, so one
    flaky visit doesn't create a fix, and a confirmed one is projected to every page of the template."""
    by_tpl: Dict[Optional[int], List[VisitResult]] = defaultdict(list)
    for r in results:
        if r.status == "ok":
            by_tpl[r.template_id].append(r)
    items: List[Item] = []
    lcp_unknown: Dict[Optional[int], str] = {}      # template -> a visit whose LCP element wasn't stored (legacy rows)
    below: set = set()                               # (rule, subject, url, device) still showing a problem that fell
                                                     # under the template threshold: inspected, and not fixed
    measured_at = E.now_iso()
    for tpl, vs in by_tpl.items():
        n = len(vs)
        need = max(1, (n + 1) // 2)

        def hits(pred):
            return [v for v in vs if pred(v)]

        def add(rule, pred, value_fn, subject=""):
            h = hits(pred)
            if len(h) < need:
                below.update((rule, subject, v.url, v.device) for v in h)
            if len(h) >= need:
                for v in h:
                    ev = {"device": v.device, "vitals": v.vitals, "screenshot": v.screenshot}
                    if rule in VITAL_OF:                   # QC's own browser visit: real browser, not field data
                        ev["measurements"] = E.visit(v.vitals, v.device, measured_at, (VITAL_OF[rule],))
                    items.append(Item(rule, v.url, "visit", tpl, subject, {"value": value_fn(h)}, ev))

        p75 = lambda key: (lambda h: _p75([v.vitals.get(key) for v in h if v.vitals.get(key) is not None]))
        add("LAYOUT_SHIFT", lambda v: (v.vitals.get("CLS") or 0) > CLS_POOR, lambda h: f"{p75('CLS')(h):.2f}")
        add("SLOW_MAIN_CONTENT", lambda v: (v.vitals.get("LCP") or 0) > LCP_POOR_MS, lambda h: f"{p75('LCP')(h) / 1000:.1f} s")
        add("SLOW_RESPONSE_TO_TAP", lambda v: (v.vitals.get("INP") or 0) > INP_POOR_MS, lambda h: f"{int(p75('INP')(h))} ms")
        lazy = lambda v: v.lcp_element.get("tag") == "IMG" and v.lcp_element.get("loading") == "lazy"
        if len(hits(lambda v: v.lcp_known and lazy(v))) < need <= len(hits(lambda v: not v.lcp_known or lazy(v))):
            lcp_unknown[tpl] = next(v.url for v in vs if not v.lcp_known)   # visits without the element could tip it
            below.update(("LCP_IMAGE_LAZY", "", v.url, v.device) for v in vs if v.lcp_known and lazy(v))
        else:
            add("LCP_IMAGE_LAZY", lambda v: v.lcp_known and lazy(v),
                lambda h: _short(h[0].lcp_element.get("src") or "the main image"))
        add("CONTENT_ONLY_AFTER_JS", lambda v: v.render_diff.get("h1_only_after_js"), lambda h: "")
        add("LINKS_ONLY_AFTER_JS", lambda v: (v.render_diff.get("links_only_after_js") or 0) >= 5,
            lambda h: str(sorted(v.render_diff["links_only_after_js"] for v in h)[len(h) // 2]))
        add("CONSOLE_ERRORS", lambda v: bool(v.console), lambda h: h[0].console[0][:120])
        add("CONSENT_SHIFTS_PAGE", lambda v: (v.consent.get("cls_added") or 0) > 0.05, lambda h: "")
        viol = defaultdict(list)
        for v in vs:
            for a in v.a11y:
                if a.get("impact") in SERIOUS:
                    viol[a["id"]].append((v, a))
        for vid, pairs in viol.items():
            if len(pairs) < need:
                below.update(("A11Y_SERIOUS", vid, v.url, v.device) for v, _ in pairs)
            if len(pairs) >= need:
                for v, a in pairs:
                    items.append(Item("A11Y_SERIOUS", v.url, "visit", tpl, vid, {"value": a["help"][:110]},
                                      {"target": a.get("target"), "count": a.get("count"), "impact": a.get("impact")}))
        for v in vs:                                       # your own JavaScript snippets that flag a page
            for name, r in (v.render_diff.get("custom_js") or {}).items():
                if r.get("flag"):
                    items.append(Item("CUSTOM_JS_FLAG", v.url, "visit", tpl, name, {"value": str(r.get("value"))[:110]},
                                      {"device": v.device, "value": r.get("value")}))
    from qc6 import visit_page_checks as vpc                                # the page's loading (ruleset backlog)
    pp_items, pp_below = vpc.findings(by_tpl, lambda rule, v, tpl, value, ev: Item(rule, v.url, "visit", tpl, "",
                                                                                   {"value": value}, ev))
    items.extend(pp_items)
    below |= pp_below
    images = image_rendered.findings(results, image_render.MAX_IMAGES)     # Image QC part 3: each image as drawn
    items.extend(images["items"])
    challenged = [r for r in results if r.status == "challenged"]
    if challenged:
        items.append(Item("ACCESS_CHALLENGED", challenged[0].url, "visit", None, host, {}, {"vendor": challenged[0].error}))
    return {"items": items, "visited": sum(len(v) for v in by_tpl.values()), "templates": len(by_tpl),
            "challenged": len(challenged), "failed": sum(1 for r in results if r.status == "failed"),
            "lcp_unknown": lcp_unknown, "below": below, "images": images["summary"], "images_found": images}


async def visual_changes(pool, run_id: int, site_id: int, threshold: float = 0.15) -> List[Dict[str, Any]]:
    """Compare each visit's screenshot with the same page and device from the site's previous check. Store the
    changed share per visit; report page types where the median page changed by more than `threshold`."""
    import os
    from qc6.domain.visual import changed_ratio
    rows = await pool.fetch("""
        SELECT v.id, v.template_id, v.screenshot, prev.screenshot AS prev_shot
          FROM visits v
          JOIN LATERAL (SELECT p.screenshot FROM visits p JOIN runs r ON r.id = p.run_id
                         WHERE r.site_id = $2 AND p.run_id < $1 AND p.page_url = v.page_url AND p.device = v.device
                           AND p.status = 'ok' AND p.screenshot IS NOT NULL ORDER BY p.id DESC LIMIT 1) prev ON true
         WHERE v.run_id = $1 AND v.status = 'ok' AND v.screenshot IS NOT NULL""", run_id, site_id)
    by_tpl: Dict[Optional[int], List[float]] = defaultdict(list)
    for r in rows:
        a, b = (os.path.join(settings.objects_dir, x) for x in (r["prev_shot"], r["screenshot"]))
        if not (os.path.exists(a) and os.path.exists(b)):
            continue
        try:
            ratio = round(changed_ratio(a, b), 4)
        except Exception:
            continue
        await pool.execute("UPDATE visits SET visual_change = $2 WHERE id = $1", r["id"], ratio)
        by_tpl[r["template_id"]].append(ratio)
    out = []
    names = {t["id"]: t["name"] for t in await pool.fetch("SELECT id, name FROM templates WHERE site_id = $1", site_id)}
    for tpl, vals in by_tpl.items():
        med = sorted(vals)[len(vals) // 2]
        if med > threshold:
            out.append({"template_id": tpl, "template": names.get(tpl, "Pages"), "changed": med, "pages_compared": len(vals)})
    return sorted(out, key=lambda x: -x["changed"])


VISIT_RULES = ("LAYOUT_SHIFT", "SLOW_MAIN_CONTENT", "SLOW_RESPONSE_TO_TAP", "LCP_IMAGE_LAZY", "CONTENT_ONLY_AFTER_JS",
               "LINKS_ONLY_AFTER_JS", "CONSOLE_ERRORS", "CONSENT_SHIFTS_PAGE", "A11Y_SERIOUS", "CUSTOM_JS_FLAG",
               "ACCESS_CHALLENGED") + image_rendered.ALL_RULES + (   # every rule findings_from can raise (all source 'visit')
               "IMAGES_EAGER_BELOW_FOLD", "MOBILE_HORIZONTAL_OVERFLOW", "MOBILE_STRUCTURED_DATA_MISSING",
               "THIRD_PARTY_SCRIPTS_MANY", "STATIC_FILE_REQUESTED_TWICE", "PRELOAD_UNUSED")   # qc6.visit_page_checks
LCP_KEY = "_lcp_element"           # the LCP element, kept inside render_diff (the visits table has no column for it)


def stored_diff(v: VisitResult) -> Dict[str, Any]:
    """render_diff as stored: plus the LCP element (empty when the page reported none), so a resumed check still judges
    LCP_IMAGE_LAZY on every visit. A successful visit stored without the key predates this: its element is unknown."""
    return {**v.render_diff, LCP_KEY: v.lcp_element or {}} if v.status == "ok" else v.render_diff


def _result_of(r) -> VisitResult:
    """A stored visit back as a VisitResult, field by field (the LCP element comes back out of render_diff)."""
    diff = dict(r["render_diff"] or {})
    known = LCP_KEY in diff or r["status"] != "ok"
    lcp = diff.pop(LCP_KEY, None) or {}
    return VisitResult(url=r["page_url"], device=r["device"], template_id=r["template_id"], status=r["status"],
                       http_status=r["http_status"], vitals=dict(r["vitals"] or {}), lcp_element=dict(lcp),
                       a11y=list(r["a11y"] or []), render_diff=diff, console=list(r["console"] or []),
                       consent=dict(r["consent"] or {}), screenshot=r["screenshot"], timeline=list(r["timeline"] or []),
                       error=r["error"], duration_ms=r["duration_ms"] or 0, lcp_known=known)


async def _lcp_holds(pool, site_id: int, unknown: Dict[Optional[int], str]) -> Dict[int, Dict[str, Any]]:
    """Open LCP_IMAGE_LAZY fixes of templates whose verdict depends on visits stored without their LCP element
    (paused before this was kept): they stay as they are rather than verify on missing evidence."""
    if not unknown:
        return {}
    rows = await pool.fetch("SELECT id, template_id FROM fixes WHERE site_id = $1 AND rule = 'LCP_IMAGE_LAZY' "
                            "AND template_id = ANY($2::bigint[])", site_id, [t for t in unknown if t is not None])
    return {r["id"]: {"pages": 1, "example": unknown[r["template_id"]], "why": "lcp_evidence_missing"} for r in rows}


async def _all_results(pool, run_id: int) -> List[VisitResult]:
    """Every visit of this run after a resume. A challenged or skipped visit is tried again on resume, so the latest
    row of each page and device is the one that counts."""
    rows = await pool.fetch("SELECT DISTINCT ON (page_url, device) * FROM visits WHERE run_id = $1 "
                            "ORDER BY page_url, device, id DESC", run_id)
    return [_result_of(r) for r in rows]


def _p75(vals: List[float]) -> float:
    vals = sorted(v for v in vals if v is not None)
    return vals[min(len(vals) - 1, int(0.75 * len(vals)))] if vals else 0.0


async def run_visit_stage(pool, browser, run_id: int, site: Dict[str, Any], opts: Dict[str, Any],
                          control: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    ga = None
    try:
        from qc6 import ga4
        ga = await ga4.traffic(site)
    except Exception:
        ga = None                                  # GA4 is optional; the plan falls back to random sampling
    mobile_share = (ga or {}).get("mobile_share") or float(site["settings"].get("mobile_share", 0.6))
    targets = await plan(pool, run_id, per_template=int(opts.get("per_template", 25)), mobile_share=mobile_share,
                         traffic=(ga or {}).get("paths"))
    already = {(r["page_url"], r["device"]) for r in await pool.fetch(
        "SELECT page_url, device FROM visits WHERE run_id = $1 AND status IN ('ok','failed')", run_id)}
    targets = [t for t in targets if (t.url, t.device) not in already]      # resume: skip pages already visited
    from qc6.presets import engine_options
    from qc6.robots_delay import paced_rate
    rate = paced_rate(engine_options(site.get("settings") or {}, opts)["target_rps"], opts.get("_crawl_delay"))
    await HostBudget.ensure(pool, site["primary_host"], rate_rps=rate, burst=max(1.0, min(2.0, rate)))
    budget = HostBudget(pool, site["primary_host"], share=settings.visit_share)
    done = {"n": 0}

    async def on_result(r: VisitResult, lane: int):
        done["n"] += 1
        async with pool.acquire() as conn:
            await conn.execute(
                """INSERT INTO visits (run_id, page_url, template_id, device, status, http_status, vitals, a11y, render_diff,
                                       console, consent, screenshot, timeline, error, duration_ms)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15)""",
                run_id, r.url, r.template_id, r.device, r.status, r.http_status, r.vitals, r.a11y, stored_diff(r),
                r.console, r.consent, r.screenshot, r.timeline, r.error, r.duration_ms)
            prog = {"stage": "visits", "visits_done": done["n"], "visits_total": len(targets)}
            await conn.execute("UPDATE runs SET progress = progress || $2::jsonb WHERE id = $1", run_id, prog)
            await notify(conn, run_id, "visit", lane=lane, url=r.url, device=r.device, status=r.status,
                         steps=[s["step"] for s in r.timeline], **prog)

    async def on_step(url: str, device: str, step: str, lane: int):
        if step in ("settled", "done"):
            return                       # keep the stream light: the lane shows what the visitor is doing now
        try:
            async with pool.acquire() as conn:
                await notify(conn, run_id, "visit", lane=lane, url=url, device=device, status="running", steps=[step])
        except Exception:
            pass

    visitors = int(opts.get("visitors", site["settings"].get("visitors", settings.visitors_per_host)))
    persona = None
    if opts.get("fast_visits"):          # tests and demos only: shorter pauses, same steps
        from qc6.crawl.pacing import Persona
        persona = Persona(think_median_s=0.2, think_min_s=0.05, think_max_s=0.4, scroll_pause_min_s=0.05, scroll_pause_max_s=0.1)
    results = await run_visits(browser, site, targets, budget, visitors, on_result=on_result,
                               consent=site["settings"].get("consent", "accept"), persona=persona, on_step=on_step,
                               stop=(control or {}).get("stop"))
    if control is not None and control.get("pause"):
        return {"paused": True}
    if already:                                          # resumed: judge templates on every visit of this run
        results = await _all_results(pool, run_id)
    changed = await visual_changes(pool, run_id, site["id"])
    f = findings_from(results, site["primary_host"])
    tpl_rows = await pool.fetch("SELECT id, name, page_count FROM templates WHERE site_id = $1 AND id = ANY($2::bigint[])",
                                site["id"], [t for t in {r.template_id for r in results} if t is not None])
    spot = await spot_pages(pool, run_id)
    applied = await apply(pool, run_id, site["id"], f["items"],
                          template_pages={r["id"]: r["page_count"] for r in tpl_rows},
                          template_names={r["id"]: r["name"] for r in tpl_rows}, project_templates=spot is None, spot=spot is not None,
                          checked_by_template=visited_pages(results))
    moved = await close_visits(pool, run_id, site, results, f["challenged"] == 0, f["lcp_unknown"], spot, f["below"],
                               images=f["images_found"])
    try:
        browser_checked = await annotate_image_findings(pool, run_id, results)
    except Exception:                                    # noqa: BLE001 - evidence only: never fails the check
        log.warning("browser image cross-check failed for run %s", run_id, exc_info=True)
        browser_checked = 0
    return {"templates_changed": changed, "visits_planned": len(targets), "visited": f["visited"], "templates_visited": f["templates"],
            "challenged": f["challenged"], "visits_failed": f["failed"], **{f"visit_{k}": v for k, v in applied.items()},
            "visit_lifecycle": moved, "images_browser_checked": browser_checked, "images_rendered": f["images"]}


IMAGE_FINDING_RULES = ("BROKEN_IMAGE", "LINK_NOT_VERIFIED", "REDIRECTED_LINK", "REDIRECT_CHAIN")


async def annotate_image_findings(pool, run_id: int, results: List[VisitResult]) -> int:
    """The browser's view (qc6.image_render.cross_check) added to this check's image findings on the pages it visited
    (a full check: the crawler's findings and the visits share the run). Evidence only: rule, fix and status unchanged.
    A visit-only check has no crawler findings of its own, and an earlier check's findings are never rewritten."""
    from qc6 import image_render
    renders: Dict[str, List[Dict[str, Any]]] = {}
    for r in results:
        imgs = (r.render_diff or {}).get("images_render")
        if r.status == "ok" and isinstance(imgs, list) and r.url not in renders:      # first ok visit of the page
            renders[r.url] = imgs
    if not renders:
        return 0
    rows = await pool.fetch("""SELECT fd.id, fd.page_url, f.subject FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                               WHERE fd.run_id = $1 AND fd.source = 'coverage' AND f.rule = ANY($2::text[])
                                 AND fd.page_url = ANY($3::text[]) AND fd.evidence ? 'image_status'""",
                            run_id, list(IMAGE_FINDING_RULES), list(renders))
    n = 0
    for r in rows:
        target = (r["subject"] or "").split("|")[-1]
        # The browser's view never reclassifies the finding: a page can show an image the crawler could not fetch (or
        # the reverse) for reasons neither side can prove (cookies, the user agent, a CDN). Shown next to the
        # crawler's verdict; the rule, fix, status and score are unchanged.
        view = {**image_render.cross_check(target, r["page_url"], renders[r["page_url"]]), "overrides_finding": False}
        await pool.execute("UPDATE findings SET evidence = evidence || $2::jsonb WHERE id = $1", r["id"], {"browser": view})
        n += 1
    return n


async def _affected(pool, site_id: int, rules: List[str]):
    """Open visit fixes of these rules: id -> [(page, device, subject)] of the check that last found them."""
    rows = await pool.fetch("""SELECT f.id, fd.page_url, coalesce(fd.evidence->>'device', '') AS device, f.subject
                               FROM fixes f JOIN findings fd ON fd.fix_id = f.id AND fd.run_id = f.last_seen_run
                               WHERE f.site_id = $1 AND f.source = 'visit' AND f.rule = ANY($2::text[])
                                 AND f.status = ANY($3::text[])""", site_id, rules, list(VERIFIABLE_STATES))
    out: Dict[int, list] = defaultdict(list)
    for r in rows:
        out[r["id"]].append((r["page_url"], r["device"], r["subject"] or ""))
    return out


def _uninspected(affected: Dict[int, list], ok: set) -> set:
    """Fixes with a page (and device, when the finding names one) that had no successful visit in this check."""
    urls = {u for u, _ in ok}
    return {fid for fid, xs in affected.items()
            if any(((u, d) not in ok) if d else (u not in urls) for u, d, _ in xs)}


async def close_visits(pool, run_id: int, site: Dict[str, Any], results: List[VisitResult], complete: bool,
                       lcp_unknown: Dict[Optional[int], str], spot: Optional[set],
                       below: Optional[set] = None, images: Optional[Dict[str, Any]] = None) -> Dict[str, int]:
    """Phase 3.1: verify only what this check inspected. A visit fix is judged only when every page (and device) it
    was last found on had a successful visit in this check; one good visit of another page of the template says
    nothing (the sample is random). A page that still shows the problem, below the template threshold, holds the fix
    ('still_seen'). Failed visits hold the fixes of their pages; templates judged on visits stored without their LCP
    element hold LCP_IMAGE_LAZY. ACCESS_CHALLENGED (the host): see below."""
    ok = [r for r in results if r.status == "ok" and r.http_status is not None and 200 <= r.http_status < 300]
    seen_tpl = {r.template_id for r in ok} | ({None} if ok else set())
    outcomes = visit_outcomes(results)
    tpl_rules = [r for r in VISIT_RULES if r not in ("CUSTOM_JS_FLAG", "ACCESS_CHALLENGED") + image_rendered.ALL_RULES]
    affected = await _affected(pool, site["id"], tpl_rules)
    keep = _uninspected(affected, {(r.url, r.device) for r in ok})
    hold = await _lcp_holds(pool, site["id"], lcp_unknown)
    rule_of = {r["id"]: r["rule"] for r in await pool.fetch("SELECT id, rule FROM fixes WHERE id = ANY($1::bigint[])", list(affected))}
    for fid, xs in affected.items():
        hit = next(((u, d) for u, d, sub in xs for (ru, su, vu, vd) in (below or ())
                    if ru == rule_of.get(fid) and su == sub and vu == u and (not d or vd == d)), None)
        if hit and fid not in keep:
            hold.setdefault(fid, {"pages": 1, "example": hit[0], "why": "still_seen"})
    moved = await close_run(pool, run_id, site["id"], ["visit"], complete=complete, pages=spot, rules=tpl_rules,
                            outcomes=outcomes, templates=seen_tpl, hold=hold, keep=keep)
    # ACCESS_CHALLENGED (host): resolved only when no visit was challenged, every visit of the stage loaded (a failed,
    # skipped or blocked-status visit may be the challenge in another form: held), and the page that was challenged
    # had an ok visit (a WAF can challenge one section only; another page says nothing: unchanged). Acceptance audit.
    ac = await _affected(pool, site["id"], ["ACCESS_CHALLENGED"])
    ac_keep = _uninspected(ac, {(r.url, r.device) for r in ok})
    unsure = sorted(u for u, o in outcomes.items() if o != REMOVED)
    ac_hold = {fid: {"pages": len(unsure), "example": unsure[0], "why": "visits_incomplete"}
               for fid in ac if fid not in ac_keep} if unsure else None
    for k, v in (await close_run(pool, run_id, site["id"], ["visit"], complete=complete, pages=spot,
                                 rules=["ACCESS_CHALLENGED"], outcomes=outcomes, templates=seen_tpl,
                                 keep=ac_keep, hold=ac_hold)).items():
        moved[k] = moved.get(k, 0) + v
    # Image QC part 3 (qc6.image_rendered): judged per image on the pages and devices the fix was last found on;
    # not visited there -> unchanged, visited but the image not measured -> held (image_not_measured)
    found = images if images is not None else image_rendered.findings(results, image_render.MAX_IMAGES)
    img = await _affected(pool, site["id"], list(image_rendered.RULES))
    img_keep = _uninspected(img, {(r.url, r.device) for r in ok})
    img_hold = image_rendered.holds({k: v for k, v in img.items() if k not in img_keep}, found,
                                    {(r.url, r.device) for r in ok})
    for k, v in (await close_run(pool, run_id, site["id"], ["visit"], complete=complete, pages=spot,
                                 rules=list(image_rendered.RULES), outcomes=outcomes, keep=img_keep,
                                 hold=img_hold)).items():
        moved[k] = moved.get(k, 0) + v
    # ... and the image a script replaced with a placeholder: answered when an element with the address was drawn
    swp = await _affected(pool, site["id"], list(image_rendered.SWAP_RULES))
    swp_keep = _uninspected(swp, {(r.url, r.device) for r in ok})
    swp_hold = image_rendered.holds({k: v for k, v in swp.items() if k not in swp_keep}, found,
                                    {(r.url, r.device) for r in ok}, answered="seen")
    for k, v in (await close_run(pool, run_id, site["id"], ["visit"], complete=complete, pages=spot,
                                 rules=list(image_rendered.SWAP_RULES), outcomes=outcomes, keep=swp_keep,
                                 hold=swp_hold)).items():
        moved[k] = moved.get(k, 0) + v
    if (site.get("settings") or {}).get("custom_js_scope") != "all":       # else the JavaScript stage judges them
        ran = [r for r in ok if "custom_js" in r.render_diff]
        js_keep = _uninspected(await _affected(pool, site["id"], ["CUSTOM_JS_FLAG"]), {(r.url, r.device) for r in ran})
        js_moved = await close_run(pool, run_id, site["id"], ["visit"], complete=complete,
                                   pages={r.url for r in ran} if spot is None else {r.url for r in ran} & spot,
                                   rules=["CUSTOM_JS_FLAG"], outcomes=outcomes, keep=js_keep)
        for k, v in js_moved.items():
            moved[k] = moved.get(k, 0) + v
    return moved
