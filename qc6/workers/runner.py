"""Run orchestration and the job queue (blueprint §2, §5).

`python -m qc6.workers.runner` starts a worker: it claims queued runs with SELECT … FOR UPDATE SKIP LOCKED, runs the
stages the run asks for (coverage -> visits -> journeys), and reports progress over LISTEN/NOTIFY.
One site never has two runs at once (the claim skips sites that already have a running run).
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
import traceback
from typing import Any, Dict, List, Optional

from qc6 import run_seeds
from qc6.db.pool import get_pool
from qc6.settings import settings
from qc6.workers.analysis import Item, apply, close_run, notify, snapshot_score

log = logging.getLogger("qc6.runner")

CLAIM_SQL = """
UPDATE runs SET status = 'running', started_at = COALESCE(started_at, now()), worker_id = $1, heartbeat_at = now(),
                attempts = attempts + 1
WHERE id = (
  SELECT r.id FROM runs r WHERE r.status = 'queued'
    AND NOT EXISTS (SELECT 1 FROM runs x WHERE x.site_id = r.site_id AND x.status IN ('running', 'pausing', 'cancelling'))
  ORDER BY r.id FOR UPDATE SKIP LOCKED LIMIT 1)
RETURNING id"""

# Two workers claiming at the same moment: each CLAIM_SQL reads a snapshot taken before the other's claim commits, so
# both could start a check of the same site. claim_next closes that: after its claim it takes a per-site lock and
# looks again in a fresh statement; the second claimer of a site sees the first one's check and gives its claim back.
CLAIM_RECHECK_SQL = """SELECT EXISTS (SELECT 1 FROM runs WHERE site_id = $1 AND id <> $2
                                       AND status IN ('running', 'pausing', 'cancelling'))"""


class _SiteTaken(Exception):
    pass


async def claim_next(pool, worker_id: str) -> Optional[int]:
    """The next queued check this worker may run (CLAIM_SQL), never one whose site already has a check running, even
    when several workers claim at once. Returns the run id, or None."""
    try:
        async with pool.acquire() as conn:
            async with conn.transaction():
                run_id = await conn.fetchval(CLAIM_SQL, worker_id)
                if run_id is None:
                    return None
                site_id = await conn.fetchval("SELECT site_id FROM runs WHERE id = $1", run_id)
                await conn.execute("SELECT pg_advisory_xact_lock(hashtext('qc6.claim.site'), $1::int)", int(site_id))
                if await conn.fetchval(CLAIM_RECHECK_SQL, site_id, run_id):
                    raise _SiteTaken()           # rolls the claim back: the check stays queued for later
                return run_id
    except _SiteTaken:
        return None


HEARTBEAT_S = 15
STALE_S = 90            # no heartbeat for this long: the worker is gone (crash, kill, power loss)
MAX_ATTEMPTS = 3

# A check whose worker stopped is put back in the queue and resumes where it stopped (finished pages stay finished);
# after MAX_ATTEMPTS starts it is failed with a plain reason instead of looping. A check that was pausing becomes paused.
RECOVER_SQL = """
UPDATE runs SET
  status = CASE WHEN status = 'pausing' THEN 'paused' WHEN status = 'cancelling' THEN 'cancelled'
                WHEN attempts >= $2 THEN 'failed' ELSE 'queued' END,
  error = CASE WHEN status = 'running' AND attempts >= $2
               THEN 'The worker running this check stopped ' || attempts || ' times, so QC stopped retrying. Look at the worker log, then start a new check.'
               ELSE error END,
  finished_at = CASE WHEN (status = 'running' AND attempts >= $2) OR status = 'cancelling' THEN now() ELSE finished_at END,
  worker_id = NULL
WHERE status IN ('running', 'pausing', 'cancelling') AND NOT (id = ANY($4::bigint[])) AND (
  -- no heartbeat for a while (a run claimed before heartbeats existed counts from when it started)
  (heartbeat_at IS NOT NULL AND heartbeat_at < now() - make_interval(secs => $1))
  OR (worker_id IS NOT NULL AND COALESCE(heartbeat_at, started_at, created_at) < now() - make_interval(secs => $1))
  -- or its worker is known and has gone quiet: closed window, crash, reboot. Faster than waiting for the heartbeat
  OR (worker_id IS NOT NULL AND EXISTS (SELECT 1 FROM workers w WHERE w.id = runs.worker_id AND w.last_seen < now() - make_interval(secs => $3)))
  -- or nobody claimed it and it was left 'pausing' with nothing running it (paused straight away is right)
  OR (worker_id IS NULL AND status IN ('pausing', 'cancelling') AND COALESCE(heartbeat_at, started_at, created_at) < now() - make_interval(secs => $1)))
RETURNING id, status"""
WORKER_QUIET_S = 45      # a worker writes workers.last_seen at least every HEARTBEAT_S; three missed means it's gone


def waiting_checks(data_dir: Optional[str] = None) -> List[int]:
    """Checks whose worker on this computer is alive but waiting for the database (its status file is fresh and says
    paused, reconnecting or resuming). Their heartbeats are old only because the database was away: they are not
    lost, and taking them over would cost the check one of its MAX_ATTEMPTS for nothing."""
    from qc6 import connectivity
    ids = []
    for st in connectivity.read_statuses(data_dir or settings.data_dir):
        op = st.get("operation") or {}
        if st.get("state") in connectivity.WAITING_STATES and op.get("kind") == "check":
            try:
                ids.append(int(op["id"]))
            except (KeyError, TypeError, ValueError):
                continue
    return ids


async def recover_stale(pool, stale_s: float = STALE_S, max_attempts: int = MAX_ATTEMPTS) -> List[Dict[str, Any]]:
    out = [dict(r) for r in await pool.fetch(RECOVER_SQL, float(stale_s), max_attempts, float(WORKER_QUIET_S), waiting_checks())]
    if out:
        from qc6 import events
        for r in out:
            await events.record(pool, r["id"], "worker_lost", {
                "queued": "Its worker stopped answering; the check went back in the queue and resumes where it stopped.",
                "paused": "Its worker stopped answering while pausing; the check is paused.",
                "cancelled": "Its worker stopped answering while cancelling; the check is cancelled.",
                "failed": "Its worker stopped answering again; QC stopped retrying."}.get(r["status"], "Its worker stopped answering."),
                status=r["status"])
    return out


async def worker_seen(pool, run_id: Optional[int] = None, status: Optional[str] = None) -> None:
    import socket
    await pool.execute("INSERT INTO workers (id, last_seen, run_id, hostname, pid, status) VALUES ($1, now(), $2, $3, $4, $5) "
                       "ON CONFLICT (id) DO UPDATE SET last_seen = now(), run_id = EXCLUDED.run_id, hostname = EXCLUDED.hostname, "
                       "pid = EXCLUDED.pid, status = EXCLUDED.status", settings.worker_id, run_id, socket.gethostname()[:120],
                       os.getpid(), status or ("busy" if run_id else "idle"))


KEEP_DAYS = int(os.environ.get("QC6_KEEP_METRICS_DAYS", "90"))


async def prune(pool, days: int = 0) -> Dict[str, int]:
    """Retention (CrawlPulse system architecture §4.3): per-minute figures and timeline lines of finished checks older
    than QC6_KEEP_METRICS_DAYS (default 90) are removed; checks, pages, problems and reports are never touched here."""
    d = float(days or KEEP_DAYS)
    m = await pool.execute("DELETE FROM run_minutes WHERE minute < now() - make_interval(days => $1::int)", int(d))
    e = await pool.execute("DELETE FROM run_events e USING runs r WHERE r.id = e.run_id AND e.created_at < now() - make_interval(days => $1::int) "
                           "AND r.status IN ('completed', 'failed', 'cancelled')", int(d))
    await pool.execute("DELETE FROM workers WHERE last_seen < now() - interval '7 days'")
    from qc6 import retention                 # older checks: working files go, the report ZIP stays
    kept = await retention.apply(pool)
    return {"minutes": int(m.split()[-1]), "events": int(e.split()[-1]), "checks_freed": kept["checks"]}


async def worker_alive(pool) -> bool:
    return bool(await pool.fetchval("SELECT EXISTS (SELECT 1 FROM workers WHERE last_seen > now() - make_interval(secs => $1))",
                                    float(WORKER_QUIET_S)))


async def worker_counts(pool) -> Dict[str, int]:
    """Workers seen in the last WORKER_QUIET_S seconds: total, busy (running a check) and idle. Counts only; the
    registry's host names and process ids are not passed on."""
    r = await pool.fetchrow("SELECT count(*) AS total, count(*) FILTER (WHERE run_id IS NOT NULL) AS busy FROM workers "
                            "WHERE last_seen > now() - make_interval(secs => $1)", float(WORKER_QUIET_S))
    total, busy = int(r["total"]), int(r["busy"])
    return {"total": total, "busy": busy, "idle": total - busy}


# The control of each check this process runs (pause / cancel / stop flags), so the heartbeat can stop a check whose
# claim another worker took over while this one could not reach the database.
_controls: Dict[int, Dict[str, Any]] = {}
# Set while the worker drains (SIGTERM / Ctrl+C): a wait for the database ends and the check is handed on.
_shutdown: Dict[str, Optional[asyncio.Event]] = {"event": None}


def _give_up_claim(run_id: int, why: str) -> None:
    control = _controls.get(run_id)
    if control is None or control.get("lost_claim"):
        return
    log.warning("run %s: %s; this worker stops it without writing more", run_id, why)
    control.update(lost_claim=True, pause=True)
    control["stop"].set()
    if control.get("engine") is not None:
        control["engine"].request_stop()


async def _heartbeat(pool, run_id: int) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_S)
        try:
            done = await pool.execute("UPDATE runs SET heartbeat_at = now() WHERE id = $1 AND worker_id = $2", run_id, settings.worker_id)
            if done == "UPDATE 0":
                r = await pool.fetchrow("SELECT status, worker_id FROM runs WHERE id = $1", run_id)
                if r is not None and r["status"] in ("queued", "running", "pausing", "cancelling") and r["worker_id"] != settings.worker_id:
                    _give_up_claim(run_id, "another worker took the check over after a lost connection")
            await worker_seen(pool, run_id)
        except Exception:                       # a missed beat is fine; three in a row and another worker takes over
            log.warning("heartbeat for run %s failed", run_id)


def home_url(site: Dict[str, Any]) -> str:
    from qcv5.crawler.url_normalizer import URLNormalizer
    return URLNormalizer.normalize((site.get("base_url") or f"https://{site['primary_host']}").rstrip("/") + "/")


NO_SEEDS_MESSAGE = ("No pages found in the sitemap. Add the sitemap address, upload a URL list, or turn on "
                    "Follow internal links (Settings -> Discovery) to crawl from the home page.")


class NoSeeds(RuntimeError):
    """Spider mode is off and discovery found no page: the check stops before any page request."""
    code = "NO_SEEDS"

    def __init__(self, tried: List[str]):
        super().__init__(NO_SEEDS_MESSAGE)
        self.tried = tried


async def check_seeds(site: Dict[str, Any], opts: Dict[str, Any], progress_callback=None) -> List[str]:
    """A check's seed pages (used by execute_run only; URL lists and schedules read sitemaps with discover_urls).
    Spider mode, when configured, adds the home page as seed 0 (sitemap pages and pasted URLs stay seeds too). Spider
    mode is never switched on automatically: with it off and no page found, the check fails with NO_SEEDS."""
    from qc6.presets import spider_options
    from qc6.url_lists import dedup_key
    sp = spider_options(site.get("settings") or {}, opts)
    urls = await discover_urls(site, opts, progress_callback)
    # a URL list read from a sitemap (the sitemap -> list -> start flow) keeps each page's sitemap: those are sitemap seeds
    opts["_seed_source"] = "supplied" if opts.get("urls") and not opts.get("_sitemaps") else "sitemap"
    if not urls and not opts.get("urls") and not sp["enabled"]:
        raise NoSeeds(list(opts.pop("_tried_sitemaps", None) or []))
    opts.pop("_tried_sitemaps", None)
    if sp["enabled"]:
        home = home_url(site)
        rest = [u for u in urls if dedup_key(u) != dedup_key(home)]
        if opts.get("_sm_idx") and len(opts["_sm_idx"]) == len(urls):     # keep each sitemap page's own sitemap number
            keep = {dedup_key(u) for u in rest}
            opts["_sm_idx"] = [i for u, i in zip(urls, opts["_sm_idx"]) if dedup_key(u) in keep]
        if len(rest) > max(0, sp["max_pages"] - 1):   # the page limit cut the seeds: coverage is partial
            opts["_truncated"] = "max_pages_seeds"
        urls = [home] + rest[:max(0, sp["max_pages"] - 1)]
        opts["_home"] = home
    return urls


async def discover_urls(site: Dict[str, Any], opts: Dict[str, Any], progress_callback=None) -> List[str]:
    from qc6.presets import max_pages
    from qc6.site_access import apply_scope, httpx_hook
    limit = max_pages(site.get("settings") or {}, opts)
    scope = (site.get("settings") or {}).get("scope")
    if opts.get("urls"):
        kept, opts["_scope_excluded"] = apply_scope(dict.fromkeys(opts["urls"]), scope)
        if len(kept) > limit:                          # the page limit cut the list: the check can't speak for the rest
            opts["_truncated"] = "max_pages"
        return kept[:limit]
    from qcv5.crawler.sitemap_extractor import SitemapExtractor
    sitemaps = [x for x in (opts.get("sitemap"), (site.get("settings") or {}).get("sitemap")) if x]
    from qc6.workers.coverage import identity_headers
    headers = identity_headers(site)
    if not sitemaps:                     # like a crawler would: robots.txt Sitemap lines, else /sitemap.xml
        import httpx
        try:
            from qcv5.crawler.safe_net import safe_transport
            async with httpx.AsyncClient(timeout=15, headers=headers, event_hooks={"request": [httpx_hook(site)]},
                                         transport=safe_transport(settings.allow_private_targets)) as c:
                r = await c.get(site["base_url"] + "/robots.txt")
                if r.status_code == 200:
                    sitemaps = [l.split(":", 1)[1].strip() for l in r.text.splitlines() if l.lower().startswith("sitemap:")]
        except httpx.HTTPError:
            pass
        sitemaps = sitemaps or [site["base_url"] + "/sitemap.xml"]
    opts["_tried_sitemaps"] = list(sitemaps)[:20]
    # Honest identity on every sitemap request, and no "retry in a disguised browser" when the CDN says no (blueprint §1.1)
    ex = SitemapExtractor(allow_local=settings.allow_private_targets, max_urls=limit,
                          use_browser_fallback=False)
    ex.client.headers.update(headers)
    ex.client.event_hooks["request"].append(httpx_hook(site))     # token / staging login: the site's hosts only
    ex.robots_manager.user_agent = headers["User-Agent"]
    try:
        res = await ex.extract_all(sitemaps, progress_callback=progress_callback)
    finally:
        await ex.close()
    from qc6.sitemap_audit import file_records, summarise     # the sitemap files themselves
    opts["_sitemap_audit"] = summarise(res)
    opts["_sitemap_files"] = file_records(res)     # every file, for the native findings (saved next to the check)
    if not res.get("unique_urls"):
        if (res.get("hierarchy_summary") or {}).get("blocked_by_waf_or_403"):
            raise RuntimeError(
                f"{site['primary_host']} refused to show QC its sitemap (HTTP 403 from the CDN). QC doesn't try to get round a "
                "block. Two ways forward: (1) open the sitemap in your own browser, save it (Ctrl+S) and use Upload a file; "
                "(2) for the crawl itself, use Show the allow rule below and ask your "
                "CDN team to add it, since the pages are usually behind the same protection.")
    from qc6.url_lists import dedupe                 # same page with tracking tags / reordered parameters: once
    entries = res.get("unique_urls", [])
    unique, opts["_repeats"] = dedupe(u["normalized_url"] for u in entries)
    kept, opts["_scope_excluded"] = apply_scope(unique, scope)
    if len(kept) > limit or len(entries) >= limit or any("truncated" in str(e).lower() for e in res.get("errors") or []):
        opts["_truncated"] = "max_pages"               # the sitemap reached the page limit: maybe more pages (Phase 3.1)
    kept = kept[:limit]
    # which sitemap each page came from (the report's Sitemap Progress) and the sitemap's hreflang alternates
    by_url = {u["normalized_url"]: u for u in entries}
    sitemaps: List[str] = []
    index: Dict[str, int] = {}
    idx: List[int] = []
    alternates: List[List[str]] = []
    for u in kept:
        e = by_url.get(u) or {}
        sm = e.get("source_sitemap_url") or ""
        if sm not in index:
            index[sm] = len(sitemaps)
            sitemaps.append(sm)
        idx.append(index[sm])
        for a in e.get("alternates") or []:
            alternates.append([u, a.get("hreflang", ""), a.get("href", "")])
    opts["_sitemaps"], opts["_sm_idx"], opts["_alternates"] = sitemaps, idx, alternates
    return kept


def save_alternates(opts: Dict[str, Any], path: str) -> None:
    """Sitemap hreflang pairs can be many (pages x languages): kept in a gzip file next to the check, not in its row."""
    alt = opts.pop("_alternates", None) or []
    opts["_alternates_count"] = len(alt)
    if not alt:
        return
    import gzip
    import json
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(alt, f)
    opts["_alternates_file"] = path


def save_sitemap_files(opts: Dict[str, Any], path: str) -> None:
    """The per-file sitemap list (can be thousands of files) goes in a gzip file next to the check, not in its row;
    coverage reads it for the native sitemap findings (qc6.sitemap_audit.findings)."""
    from qc6.sitemap_audit import save_records
    rec = opts.pop("_sitemap_files", None)
    if rec is not None:
        opts["_sitemap_files_file"] = save_records(rec, path)


async def journey_stage(pool, browser, run_id: int, site: Dict[str, Any], fast: bool = False,
                        opts: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from qc6.workers.journey import JourneyRunner
    ids = (opts or {}).get("journey_ids")
    rows = await pool.fetch("SELECT id, name, spec FROM journeys WHERE site_id = $1 AND enabled AND ($2::bigint[] IS NULL OR id = ANY($2::bigint[])) "
                            "ORDER BY id", site["id"], ids)
    from qc6.crawl.budget import HostBudget
    from qc6.presets import engine_options
    from qc6.robots_delay import paced_rate
    rate = paced_rate(engine_options(site.get("settings") or {}, opts or {})["target_rps"], (opts or {}).get("_crawl_delay"))
    await HostBudget.ensure(pool, site["primary_host"], rate_rps=rate, burst=max(1.0, min(2.0, rate)))
    budget = HostBudget(pool, site["primary_host"], share=0.1)       # journeys take a small share of the site's rate
    runner = JourneyRunner(browser, site, settings.objects_dir, fast=fast, budget=budget)
    items, passed, ran_ok = [], 0, set()
    for j in rows:
        out = await runner.run(j["spec"])
        async with pool.acquire() as conn:
            jr = await conn.fetchval(
                "INSERT INTO journey_runs (journey_id, run_id, device, status, failed_step, failure_text, duration_ms) "
                "VALUES ($1,$2,$3,$4,$5,$6,$7) RETURNING id",
                j["id"], run_id, out.device, out.status, out.failed_step, out.failure_text, out.duration_ms)
            await conn.executemany(
                "INSERT INTO step_results (journey_run_id, idx, action, label, status, detail, screenshot, duration_ms) "
                "VALUES ($1,$2,$3,$4,$5,$6,$7,$8)",
                [(jr, s.idx, s.action, s.label, s.status, s.detail, s.screenshot, s.duration_ms) for s in out.steps])
            await notify(conn, run_id, "journey", name=out.name, status=out.status, failed_step=out.failed_step)
        if out.status == "passed":
            passed += 1
            ran_ok.add(out.name)
        else:
            first = out.failed_step or 0
            url = site["base_url"]
            items.append(Item("JOURNEY_FAILED", url, "journey", None, out.name, {"value": first},
                              {"failure": out.failure_text, "device": out.device}))
    applied = await apply(pool, run_id, site["id"], items) if items else {}
    # a journey fix is verified only by its own journey passing in this check: a journey left out of this run
    # (journey_ids), disabled or deleted says nothing (Phase 3.1). Journeys never touch page, visit or integration fixes.
    moved = await close_run(pool, run_id, site["id"], ["journey"], complete=True, subjects=ran_ok)
    return {"journeys": len(rows), "journeys_passed": passed, "journey_lifecycle": moved, **{f"journey_{k}": v for k, v in applied.items()}}


async def _keep_sitemap_audit(pool, run_id: int, opts: Dict[str, Any]) -> None:
    """Discovery failed (CDN refusal, no pages): the sitemap summary it built is still the check's evidence, so it is
    saved before the error ends the check (a successful discovery saves it with the seed list)."""
    opts.pop("_sitemap_files", None)     # findings need a check that ran: nothing to keep from a failed discovery
    if opts.get("_sitemap_audit") is None:
        return
    try:
        await pool.execute("UPDATE runs SET options = options || $2::jsonb WHERE id = $1", run_id,
                           {"_sitemap_audit": opts["_sitemap_audit"]})
    except Exception:                    # never hide the discovery error behind a bookkeeping one
        log.warning("run %s: could not save the sitemap summary", run_id, exc_info=True)


async def _execute_once(pool, run_id: int, browser=None, fast_journeys: bool = False) -> Dict[str, Any]:
    """Run the stages of one check. Stages already finished (a resumed run) are skipped. Pause: set the run to
    'pausing'; the coverage crawl stops at its checkpoint, visitors finish the page they're on, journeys stop between
    journeys, and the run becomes 'paused'. Resume puts it back in the queue."""
    run = await pool.fetchrow("SELECT * FROM runs WHERE id = $1", run_id)
    site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", run["site_id"]))
    opts: Dict[str, Any] = dict(run["options"] or {})
    kind = run["kind"]
    summary: Dict[str, Any] = dict(run["summary"] or {})
    done_stages = list((run["progress"] or {}).get("stages_done", []))
    control: Dict[str, Any] = {"pause": False, "cancel": False, "engine": None, "stop": asyncio.Event()}
    own_pw = None

    _controls[run_id] = control

    async def watch():
        while True:
            await asyncio.sleep(1.0)
            try:
                st = await pool.fetchval("SELECT status FROM runs WHERE id = $1", run_id)
            except Exception:                    # the database is away for a moment: keep watching (connectivity)
                continue
            if st in ("pausing", "cancelling", "cancelled", None):      # pause, cancel, or the check was deleted
                control["pause"] = True
                control["cancel"] = st != "pausing"
                control["stop"].set()
                if control["engine"] is not None:
                    control["engine"].request_stop()
                return

    from qc6 import events
    STAGE_TEXT = {"coverage": "Every page read and checked", "visits": "Sample pages opened in a real browser",
                  "extras": "Extra checks done", "journeys": "Journeys run", "render": "JavaScript pages rendered and compared",
                  "javascript": "Your JavaScript run on every page",
                  "components": "Your components checked (server HTML, and a browser sample)"}

    async def stage_done(name: str, part: Dict[str, Any]):
        await events.record(pool, run_id, "stage", STAGE_TEXT.get(name, f"{name} finished"), stage=name)
        summary.update(part)
        done_stages.append(name)
        await pool.execute("UPDATE runs SET summary = $2, progress = progress || $3::jsonb WHERE id = $1",
                           run_id, summary, {"stages_done": done_stages})

    async def paused() -> Dict[str, Any]:
        if control.get("lost_claim"):            # another worker carries the check on: write nothing more here
            return {**summary, "handed_over": True}
        if control["cancel"]:                    # cancelled while running: 'cancelling' becomes 'cancelled' once stopped
            await pool.execute("UPDATE runs SET status = CASE WHEN status = 'cancelling' THEN 'cancelled' ELSE status END, "
                               "summary = $2, finished_at = COALESCE(finished_at, now()) WHERE id = $1", run_id, summary)
            await events.record(pool, run_id, "cancelled", "Stopped and cancelled. Pages already checked are kept.")
            async with pool.acquire() as conn:
                await notify(conn, run_id, "cancelled")
            return {**summary, "cancelled": True}
        await pool.execute("UPDATE runs SET status = 'paused', summary = $2 WHERE id = $1 AND status = 'pausing'", run_id, summary)
        await events.record(pool, run_id, "paused", "Paused at a checkpoint. Resume carries on from here.")
        async with pool.acquire() as conn:
            await notify(conn, run_id, "paused", stages_done=done_stages)
        return {**summary, "paused": True}

    watcher = asyncio.create_task(watch())
    try:
        if await pool.fetchval("UPDATE runs SET status = 'running', started_at = COALESCE(started_at, now()) "
                               "WHERE id = $1 AND status NOT IN ('cancelled', 'cancelling', 'pausing', 'paused') RETURNING id", run_id) is None:
            control["cancel"] = control["pause"] = True       # cancelled (or paused) before it got going
            return await paused()
        resumed = bool(done_stages) or (run["attempts"] or 0) > 1 or bool((run["progress"] or {}).get("pages_done"))
        await events.record(pool, run_id, "started", "Resumed where it stopped" if resumed else "Started",
                            kind=kind, stages_done=done_stages)
        async with pool.acquire() as conn:
            await notify(conn, run_id, "started", kind=kind, resumed=bool(done_stages))
        if "_crawl_delay" not in opts:                   # the site's robots.txt Crawl-delay, read once per check
            from qc6 import robots_delay
            d = await robots_delay.fetch(site, settings.allow_private_targets)
            opts["_crawl_delay"] = d or 0.0
            await pool.execute("UPDATE runs SET options = options || $2::jsonb WHERE id = $1", run_id, {"_crawl_delay": opts["_crawl_delay"]})
            if d:
                await events.record(pool, run_id, "crawl_delay",
                                    f"The site's robots.txt asks for {d:g} s between requests; QC waits at least that long "
                                    f"(about {3600 / d:,.0f} pages an hour)", seconds=d)
        if (site.get("settings") or {}).get("login") and kind in ("coverage", "full", "visit", "journey"):
            from qc6 import form_login                   # pages behind a login form: sign in first, keep the cookie
            try:
                site["_session_cookie"] = await form_login.sign_in(site, browser)
            except form_login.LoginError as e:
                raise RuntimeError(f"Signing in to the site failed: {e}")
            await events.record(pool, run_id, "signed_in", f"Signed in as {site['settings']['login'].get('username')}")
        from qc6.workers import js_stage
        js_all = kind in ("coverage", "full") and js_stage.wanted(site)
        need_browser = kind in ("visit", "journey", "full") or js_all
        if need_browser and browser is None:
            from playwright.async_api import async_playwright
            own_pw = await async_playwright().start()
            browser = await own_pw.chromium.launch()
        if kind in ("coverage", "full") and "coverage" not in done_stages:
            from qc6.workers.coverage import run_coverage
            try:
                saved = run_seeds.load(run_id, opts)
                urls = saved or await check_seeds(site, opts)
            except NoSeeds as e:
                await _keep_sitemap_audit(pool, run_id, opts)
                await events.record(pool, run_id, "no_seeds", str(e), sitemaps=e.tried[:20])
                raise
            except Exception:
                await _keep_sitemap_audit(pool, run_id, opts)       # a refused / empty sitemap: its evidence stays
                raise
            if not urls:
                raise RuntimeError("No pages found: the sitemap is empty or could not be read.")
            if not saved:                                # remember the seed list so a resume crawls the same pages
                run_seeds.save(run_id, urls, opts)       # in the run folder; the options keep only its length
                save_alternates(opts, os.path.join(settings.data_dir, "runs", str(run_id), "sitemap_alternates.json.gz"))
                save_sitemap_files(opts, os.path.join(settings.data_dir, "runs", str(run_id), "sitemap_files.json.gz"))
                await pool.execute("UPDATE runs SET options = $2 WHERE id = $1", run_id, opts)
            part = await run_coverage(pool, run_id, site, urls, {**opts, "with_visits": kind == "full"}, control)
            if part.get("paused") or control["pause"]:
                return await paused()
            await stage_done("coverage", {**part, "scope_excluded": int(opts.get("_scope_excluded") or 0)})
        if js_all and "javascript" not in done_stages:     # before the visits: they close the same kind of problems
            if control["pause"]:
                return await paused()
            part = await js_stage.run_js_stage(pool, browser, run_id, site, opts, control)
            if part.get("paused") or control["pause"]:
                return await paused()
            await stage_done("javascript", part)
        from qc6.workers import wi_stage
        if kind in ("coverage", "full") and "components" not in done_stages and wi_stage.wanted(site):
            if control["pause"]:                         # WI-2: the site's components (server HTML + a browser sample)
                return await paused()
            try:
                part = await wi_stage.run_wi_stage(pool, browser, run_id, site, opts, control)
            except Exception as e:                       # noqa: BLE001  observation only: never fails the check
                from qc6.connectivity import is_db_connection_error
                if is_db_connection_error(e):
                    raise                                # a database outage pauses the check as everywhere else
                log.warning("components stage failed for run %s", run_id, exc_info=True)
                await events.record(pool, run_id, "components_failed",
                                    f"Your components could not be checked: {str(e).splitlines()[0][:150] if str(e) else type(e).__name__}")
                part = {"wi_error": True}
            if part.get("paused") or control["pause"]:
                return await paused()
            await stage_done("components", part)
        if kind in ("visit", "full") and "visits" not in done_stages:
            from qc6.workers.visit_stage import run_visit_stage
            if kind == "visit":       # visit the pages of the site's latest coverage run
                pages_run = await pool.fetchval("SELECT id FROM runs WHERE site_id = $1 AND kind IN ('coverage','full') "
                                                "AND status = 'completed' AND NOT (options ? 'spot') ORDER BY id DESC LIMIT 1", site["id"])
                if pages_run is None:
                    raise RuntimeError("Run a coverage check first; real visits sample its pages.")
                await pool.execute("INSERT INTO pages (run_id, url, path, template_id, http_status, final_url, title, facts, fetched_at, "
                                   "crawl_depth, discovery_source, indexability, indexability_reason, crawlability, discovered_from) "
                                   "SELECT $1, url, path, template_id, http_status, final_url, title, facts, fetched_at, "
                                   "crawl_depth, discovery_source, indexability, indexability_reason, crawlability, discovered_from "
                                   "FROM pages "
                                   "WHERE run_id = $2 ON CONFLICT DO NOTHING", run_id, pages_run)
            part = await run_visit_stage(pool, browser, run_id, site, opts, control)
            if part.get("paused") or control["pause"]:
                return await paused()
            await stage_done("visits", part)
        if kind == "full" and "extras" not in done_stages:
            from qc6.workers import extras
            if any(extras.configured().values()):
                if control["pause"]:
                    return await paused()
                await stage_done("extras", await extras.run_extras(pool, run_id, site))
        if kind in ("journey", "full") and "journeys" not in done_stages and not opts.get("spot"):
            if control["pause"]:
                return await paused()
            part = await journey_stage(pool, browser, run_id, site, fast=fast_journeys or opts.get("fast_journeys", False), opts=opts)
            await stage_done("journeys", part)
        try:                                         # Image QC part 4: a person's "false positive / intentional" holds
            from qc6 import image_review
            kept = await image_review.sync(pool, run_id=run_id, site_id=site["id"])
            if kept:
                summary["image_reviews_kept"] = kept
        except Exception:                            # noqa: BLE001 - never fails the check; the fixes stay as found
            log.warning("image review sync failed for run %s", run_id, exc_info=True)
            summary["image_reviews_error"] = True
        pages_total = await pool.fetchval("SELECT COUNT(*) FROM pages WHERE run_id = $1", run_id) or \
            await pool.fetchval("SELECT COUNT(*) FROM pages WHERE run_id = (SELECT MAX(id) FROM runs WHERE site_id = $1 "
                                "AND kind IN ('coverage','full') AND status = 'completed' AND NOT (options ? 'spot'))", site["id"]) or 0
        sc: Dict[str, Any] = {"score": None}
        if not opts.get("spot"):                     # a spot check doesn't speak for the whole site's health
            sc = await snapshot_score(pool, run_id, site["id"], pages_total)
            summary["score"] = sc.get("score")
        if control["pause"]:
            return await paused()
        await pool.execute("UPDATE runs SET status = 'completed', finished_at = now(), summary = $2 WHERE id = $1 AND status = 'running'",
                           run_id, summary)
        await events.record(pool, run_id, "completed", f"Finished: {summary.get('pages', 0)} pages checked", score=sc.get("score"))
        async with pool.acquire() as conn:
            await notify(conn, run_id, "completed", score=sc.get("score"))
        await after_run_hooks(pool, run_id, site, summary)
    except Exception as e:
        from qc6 import connectivity
        if not isinstance(e, connectivity.ConnectionLost) and await connectivity.classify(pool, e):
            raise connectivity.ConnectionLost(e) from e      # pause and wait (execute_run), never "failed"
        if isinstance(e, connectivity.ConnectionLost):
            raise
        log.error("run %s failed: %s", run_id, traceback.format_exc())
        code = getattr(e, "code", None)
        if code:                                     # a known failure: stable code + plain message (API: error_code)
            summary["error_code"] = code
        err = f"{code}: {e}" if code else f"{type(e).__name__}: {e}"
        await pool.execute("UPDATE runs SET status = 'failed', finished_at = now(), error = $2, summary = $3 "
                           "WHERE id = $1 AND status IN ('running', 'pausing', 'queued', 'cancelling')", run_id, err[:500], summary)
        await events.record(pool, run_id, "failed", f"Stopped with an error: {type(e).__name__}: {e}"[:400])
        async with pool.acquire() as conn:
            await notify(conn, run_id, "failed", error=str(e)[:300])
        try:
            from qc6 import schedules
            await schedules.on_failed(pool, run_id, f"{type(e).__name__}: {e}"[:300])
        except Exception:
            log.warning("schedule alert for run %s: %s", run_id, traceback.format_exc())
    finally:
        watcher.cancel()
        _controls.pop(run_id, None)
        if own_pw is not None:
            await browser.close()
            await own_pw.stop()
    return summary


def _local_checkpoint(run_id: int) -> Dict[str, Any]:
    """What is saved for sure, read from the check's own working file on disk (the database may be away)."""
    path = os.path.join(settings.data_dir, "runs", str(run_id), "coverage.db")
    if not os.path.exists(path):
        return {}
    try:
        from qc6.workers.coverage import read_progress
        p = read_progress(path, f"RUN{run_id}")
        return {k: p[k] for k in ("pages_done", "pages_total", "pages_failed", "pages_pending") if k in p}
    except Exception:
        return {}


async def _write_probe(conn) -> None:
    """The write half of "the database is usable": the worker's own registry row (harmless, and needed anyway)."""
    import socket
    await conn.execute("INSERT INTO workers (id, last_seen, hostname, pid, status) VALUES ($1, now(), $2, $3, 'reconnecting') "
                       "ON CONFLICT (id) DO UPDATE SET last_seen = now(), status = 'reconnecting'",
                       settings.worker_id, socket.gethostname()[:120], os.getpid())


async def execute_run(pool, run_id: int, browser=None, fast_journeys: bool = False) -> Dict[str, Any]:
    """Run one check (_execute_once). When the database connection is lost the check is not failed: it is paused
    (PAUSED_CONNECTION_LOST, kept in the local status file while the database can't be written), the worker waits for
    the connection with bounded backoff, then re-asserts its claim and carries on from the last committed checkpoint
    under the same run id. The stages resume as after a pause: finished stages are skipped, pages already crawled stay
    in the working file, and every database write of a stage is idempotent (unique keys, ON CONFLICT), so nothing is
    done twice. If another worker took the check over meanwhile, this one stops and leaves it to that worker."""
    from qc6 import connectivity
    owner: Any = ...                             # read inside the loop: the database may already be away here
    outages = 0
    lost: Optional[connectivity.ConnectionLost] = None
    # Outages not on the check's timeline yet, each with whether the check resumed after it (None: lost again first).
    # One is written whole once the database takes it; until then it is kept, so a connection that drops again
    # while an outage is being written loses no line of it.
    unwritten: List[List[Any]] = []

    async def write_outages() -> None:
        kept = []
        for o, resumed in unwritten:
            if not await connectivity.record_outage(pool, run_id, o, resumed=bool(resumed)):
                kept.append([o, resumed])
        unwritten[:] = kept

    while True:
        try:
            if lost is None:
                if owner is ...:
                    owner = await pool.fetchval("SELECT worker_id FROM runs WHERE id = $1", run_id)
                out = await _execute_once(pool, run_id, browser, fast_journeys)
                if outages:
                    connectivity.clear_status(settings.data_dir, settings.worker_id)
                if unwritten:
                    await write_outages()
                return out
            cl, lost = lost, None
            outages += 1
            checkpoint = _local_checkpoint(run_id)
            log.warning("run %s: the database connection was lost (%s); paused, waiting for it", run_id, type(cl.cause).__name__)
            o = await connectivity.wait_for_db(
                pool, data_dir=settings.data_dir, worker_id=settings.worker_id,
                operation={"kind": "check", "id": run_id, "name": f"Check {run_id}"},
                reason=f"{type(cl.cause).__name__} while the check was running", checkpoint=checkpoint,
                # a connection that keeps dropping waits longer each time: never a rapid retry loop
                backoff=connectivity.Backoff(base=min(connectivity.BACKOFF_CAP_S, connectivity.BACKOFF_BASE_S * 2 ** (outages - 1))),
                write=_write_probe, stop=_shutdown["event"], lost_at=cl.at)
            if o.restored_at is None:            # shutting down: the check stays claimed; the next worker resumes it
                return {"interrupted": True}
            entry: List[Any] = [o, None]
            unwritten.append(entry)
            # From here on a lost connection is one more outage (the except below), never an error of the check.
            if owner is ...:                     # lost before the claim could even be read: read it now
                owner = await pool.fetchval("SELECT worker_id FROM runs WHERE id = $1", run_id)
            mine = await pool.fetchval(
                "UPDATE runs SET heartbeat_at = now() WHERE id = $1 AND worker_id IS NOT DISTINCT FROM $2 "
                "AND status IN ('running', 'pausing', 'cancelling') RETURNING id", run_id, owner)
            entry[1] = mine is not None
            await write_outages()
            if mine is None:                     # requeued or taken by another worker meanwhile: it carries on, not us
                connectivity.event("operation_handed_over", category=connectivity.POSTGRESQL, operation=run_id)
                connectivity.clear_status(settings.data_dir, settings.worker_id)
                return {"handed_over": True}
            connectivity.event("operation_resumed", category=connectivity.POSTGRESQL, operation=run_id,
                               attempts=o.attempts, checkpoint=checkpoint or None)
            connectivity.clear_status(settings.data_dir, settings.worker_id)    # running again: nothing to show
        except Exception as e:
            if isinstance(e, connectivity.ConnectionLost):
                lost = e
            elif await connectivity.classify(pool, e):     # lost while reading the check, recording its end or resuming
                lost = connectivity.ConnectionLost(e)
            else:
                raise


async def after_run_hooks(pool, run_id: int, site: Dict[str, Any], summary: Dict[str, Any]) -> None:
    """Things that happen after a completed check (alerts, IndexNow on verified fixes …). Never fail the run."""
    try:
        from qc6 import notify as alerts
        await alerts.after_run(pool, run_id, site, summary)
    except Exception:
        log.warning("after-run hooks failed for run %s: %s", run_id, traceback.format_exc())
    try:                                    # the report ZIP and then the summary e-mail: queued for the worker's report
        from qc6 import report_package       # loop, so the next check starts now instead of waiting for them
        await report_package.enqueue(pool, run_id, site, send_mail=True)
    except Exception:
        log.warning("queuing the report of run %s failed: %s", run_id, traceback.format_exc())
    try:                                    # fresh Search Console / GA4 numbers for the opportunity score
        from qc6 import search_console as sc
        if sc.configured(site)["ready"] and (summary.get("link_graph") or {}).get("search_sync") != "synced":
            try:                            # (skipped when the check already synced at its start)
                await sc.sync(pool, site)
            except Exception as e:
                await sc.record_error(pool, site["id"], str(e))
    except Exception:
        log.warning("search sync after run %s failed: %s", run_id, traceback.format_exc())


async def _daily_inspections(mod, pool) -> None:
    """In the background, so a long batch never holds up the next check."""
    try:
        for r in await mod.daily(pool):
            log.info("daily URL inspection for site %s: %s", r["site_id"], r.get("error") or f"{r['inspected']} inspected")
    except Exception:
        log.warning("daily URL inspection failed: %s", traceback.format_exc())


async def worker_loop(poll_s: float = 2.0) -> None:
    """Claims queued checks one at a time. Ctrl+C / SIGTERM (docker stop, service stop): the check in hand stops at its
    checkpoint and goes back in the queue, so the next worker carries on where it stopped; then the worker exits."""
    from qc6 import connectivity, scheduler
    _shutdown["event"] = asyncio.Event()
    pool = await _pool_when_reachable()
    log.info("worker %s ready", settings.worker_id)
    last_tick = 0.0
    state: Dict[str, Any] = {"draining": False, "run": None, "db_back_at": None}
    inspecting: Dict[str, Any] = {"task": None}

    def drain() -> None:
        if state["draining"]:
            raise SystemExit(1)                    # asked twice: stop now; the heartbeat timeout hands the check on
        state["draining"] = True
        if _shutdown["event"] is not None:
            _shutdown["event"].set()               # a wait for the database ends; the check stays claimed for the next worker
        asyncio.get_running_loop().create_task(_quiet(worker_seen(pool, state["run"], "draining")))
        log.warning("stopping: finishing the page in hand, then handing check %s back to the queue", state["run"])
        if state["run"] is not None:
            async def pause_for_shutdown(rid: int) -> None:
                done = await pool.execute("UPDATE runs SET status = 'pausing' WHERE id = $1 AND status = 'running'", rid)
                state["handed_back"] = rid if done != "UPDATE 0" else None
            asyncio.get_running_loop().create_task(pause_for_shutdown(state["run"]))
    import signal
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT, getattr(signal, "SIGBREAK", None)):
        if sig is None:
            continue
        try:
            loop.add_signal_handler(sig, drain)
        except (NotImplementedError, RuntimeError, ValueError):
            # Windows: no loop signal handlers; a plain handler hands over to the loop, so Ctrl+C / Ctrl+Break / closing
            # the window drains the same way as on macOS and Linux (the check goes back to the queue)
            try:
                signal.signal(sig, lambda *_: loop.call_soon_threadsafe(drain))
            except (OSError, ValueError, RuntimeError):
                pass
    from qc6 import report_package

    async def report_loop() -> None:
        """Report packages + summary e-mails, beside the checks: a finished check's report is built while the next
        check already crawls."""
        misses, bo = 0, connectivity.Backoff()
        while not state["draining"]:
            try:
                await report_package.recover(pool)
                if await report_package.process_one(pool, settings.worker_id) is None:
                    await asyncio.sleep(3)
                misses = 0
            except asyncio.CancelledError:
                raise
            except Exception as e:
                if connectivity.is_db_connection_error(e) or connectivity.maybe_db_connection_error(e):
                    misses += 1                    # the database is away: back off (the check loop does the reconnecting)
                    await asyncio.sleep(bo.delay(misses))
                    continue
                log.warning("report loop: %s", traceback.format_exc())
                await asyncio.sleep(10)
    reports_task = asyncio.create_task(report_loop())

    async def wait_out(e: BaseException) -> None:
        """The database went away while the worker was between checks: wait for it, then carry on."""
        o = await connectivity.wait_for_db(pool, data_dir=settings.data_dir, worker_id=settings.worker_id,
                                           reason=f"{type(e).__name__} while the worker waited for work", write=_write_probe,
                                           stop=_shutdown["event"])
        if o.restored_at is not None:
            state["db_back_at"] = time.monotonic()
            connectivity.clear_status(settings.data_dir, settings.worker_id)

    async def tick() -> None:
        nonlocal last_tick
        last_tick = time.monotonic()
        from qc6 import runtime_config
        await runtime_config.apply(pool)           # settings changed in the web app, within a minute
        try:
            await prune(pool)
        except Exception:
            log.warning("pruning failed: %s", traceback.format_exc())
        try:
            for st in await scheduler.tick(pool):
                log.info("schedule %s started run %s", st["key"], st["run_id"])
        except Exception:
            log.warning("scheduler tick failed: %s", traceback.format_exc())
        if inspecting.get("task") is None or inspecting["task"].done():   # Google's index status, once a day per site
            from qc6 import url_inspection
            inspecting["task"] = asyncio.create_task(_daily_inspections(url_inspection, pool))
        try:
            from qc6 import schedules
            for st in await schedules.tick(pool):
                if st.get("started"):
                    log.info("scheduled check %s started run %s", st["schedule"], st["run_id"])
        except Exception:
            log.warning("scheduled checks tick failed: %s", traceback.format_exc())

    async def once() -> None:
        if time.monotonic() - last_tick >= 60:
            await tick()
        await worker_seen(pool)
        # Right after an outage every heartbeat is old, including those of workers that are reconnecting at this moment:
        # give them one stale window to beat again before judging anyone gone, so no check is taken from a live worker.
        back = state["db_back_at"]
        if back is None or time.monotonic() - back >= STALE_S:
            try:
                for r in await recover_stale(pool):
                    log.warning("run %s lost its worker; now %s", r["id"], r["status"])
            except Exception as e:
                if connectivity.is_db_connection_error(e):
                    raise
                log.warning("stale-run recovery failed: %s", traceback.format_exc())
        run_id = await claim_next(pool, settings.worker_id)
        if run_id is None:
            await asyncio.sleep(poll_s)
            return
        log.info("claimed run %s", run_id)
        state["run"] = run_id
        import socket
        from qc6 import events
        beat = asyncio.create_task(_heartbeat(pool, run_id))
        try:
            await worker_seen(pool, run_id)
            await events.record(pool, run_id, "worker", f"Picked up by worker {settings.worker_id} on {socket.gethostname()}",
                                worker=settings.worker_id)
            await execute_run(pool, run_id)
        finally:
            beat.cancel()
            state["run"] = None
            if state.get("handed_back") == run_id:   # paused by the shutdown, not by a person: queue it for the next worker
                await _quiet(pool.execute("UPDATE runs SET status = 'queued', worker_id = NULL WHERE id = $1 "
                                          "AND status IN ('paused', 'pausing')", run_id))

    while not state["draining"]:
        try:
            await once()
        except Exception as e:
            if not await connectivity.classify(pool, e):
                raise
            await wait_out(e)
    reports_task.cancel()                  # a report being built goes back in the queue (report_package.recover)
    await _quiet(pool.execute("UPDATE reports SET status = 'queued', claimed_by = NULL WHERE status = 'building' "
                              "AND claimed_by = $1", settings.worker_id))
    await _quiet(pool.execute("DELETE FROM workers WHERE id = $1", settings.worker_id))
    connectivity.clear_status(settings.data_dir, settings.worker_id)
    log.info("worker %s stopped", settings.worker_id)


async def _quiet(aw) -> None:
    """Worker bookkeeping that may be skipped when the database isn't answering (it is redone or recovered later)."""
    try:
        await aw
    except Exception:
        log.warning("worker bookkeeping skipped (database not answering)")


async def _pool_when_reachable():
    """The connection pool, waiting (bounded backoff, status file) while the database can't be reached at start."""
    from qc6 import connectivity
    attempt, bo, since = 0, connectivity.Backoff(), time.time()
    while True:
        try:
            pool = await get_pool()
            if attempt:
                connectivity.event("connection_restored", category=connectivity.POSTGRESQL, attempts=attempt,
                                   seconds=round(time.time() - since, 1), at_start=True)
                connectivity.clear_status(settings.data_dir, settings.worker_id)
            return pool
        except Exception as e:
            if not (connectivity.is_db_connection_error(e) or connectivity.maybe_db_connection_error(e)):
                raise
            attempt += 1
            wait = bo.delay(attempt) if time.time() - since <= connectivity.RECOVERY_WINDOW_S else connectivity.SLOW_RETRY_S
            connectivity.event("reconnect_attempt", category=connectivity.POSTGRESQL, attempt=attempt, ok=False, at_start=True)
            try:
                connectivity.write_status(settings.data_dir, settings.worker_id, {
                    "state": "RECONNECTING", "connection": connectivity.POSTGRESQL, "operation": None,
                    "reason": "the worker is starting and the database can't be reached", "attempts": attempt,
                    "paused_at": connectivity._now_iso(since), "next_attempt_at": connectivity._now_iso(time.time() + wait),
                    "window_exceeded": time.time() - since > connectivity.RECOVERY_WINDOW_S})
            except OSError:
                pass
            if _shutdown["event"] is not None and _shutdown["event"].is_set():
                raise SystemExit(0)
            await asyncio.sleep(wait)


if __name__ == "__main__":
    logging.basicConfig(level=os.environ.get("QC6_LOG", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")
    from qc6 import logs
    logs.setup_file_logging(f"worker-{settings.worker_id}")     # <data>/logs/worker-<id>.log
    try:
        asyncio.run(worker_loop())
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException:
        log.exception("the worker stopped on an error")        # the crash trace stays in the log file
        raise
