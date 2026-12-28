"""Fix tools from the CrawlPulse 3 gap check:

* recheck(): "Check this fix now" — a spot check of just the pages the fix was last found on. It confirms the fix only
  when every one of those pages was re-checked and the problem is gone (the spot-check rules in workers/analysis.py).
  A problem judged over the whole site (the sitemap files, links between pages, duplicates: analysis.judged_site_wide)
  is never confirmed by a spot check, so for those recheck() starts a whole-site check instead, or joins the one that
  is already running, and never starts a second.
* verification(): the state of the latest verification asked for a fix: not started, running, verified, still open
  or failed, from the fix's events and the check they name.
* impact(): the Search Console figures of the fix's pages before and after it was verified, over 14, 28 and 60 days.
  Correlation, not proof: other changes, seasons and Google updates move the same numbers.
"""
from __future__ import annotations

from datetime import date, timedelta, timezone
from typing import Any, Dict, List, Optional

from qc6 import services

MAX_RECHECK_PAGES = 1000
WINDOWS = (14, 28, 60)
GSC_LAG_DAYS = 3                       # Search Console figures settle about 2-3 days after the day


async def fix_pages(pool, fix_id: int, limit: int = MAX_RECHECK_PAGES) -> List[str]:
    """Pages the fix was found on in its last_seen_run: the check whose pages the lifecycle judges it on (a spot check
    doesn't move last_seen_run, so the newest check with a finding may have looked at only some of them, and checking
    those alone could never verify the fix). The newest check with a finding when last_seen_run has none."""
    rid = await pool.fetchval("SELECT f.last_seen_run FROM fixes f WHERE f.id = $1 AND EXISTS "
                              "(SELECT 1 FROM findings fd WHERE fd.fix_id = f.id AND fd.run_id = f.last_seen_run)", fix_id) \
        or await pool.fetchval("SELECT max(run_id) FROM findings WHERE fix_id = $1", fix_id)
    if rid is None:
        return []
    return [r["page_url"] for r in await pool.fetch(
        "SELECT DISTINCT page_url FROM findings WHERE fix_id = $1 AND run_id = $2 ORDER BY page_url LIMIT $3", fix_id, rid, limit)]


class NeedsSiteCheck(services.NotAllowed):
    """recheck() of a problem only a whole-site check can confirm, asked as a spot check (an older screen or script)."""


SITE_CHECK_WHY = ("This problem depends on the whole site (its sitemap files, the links between pages or pages that "
                  "repeat each other), so checking its pages alone can't confirm it. Only a check of the whole site "
                  "that reads every sitemap file and isn't cut short by its limits can.")
ACTIVE = ("queued", "running", "pausing", "paused", "cancelling")


def scope(fix: Dict[str, Any]) -> str:
    """How a fix is verified: 'journey' (run the journey again), 'site' (a whole-site check) or 'pages' (its pages)."""
    from qc6.workers.analysis import judged_site_wide
    if fix["source"] == "journey":
        return "journey"
    return "site" if judged_site_wide(fix["rule"], fix.get("subject") or "") else "pages"


def site_kind(fix: Dict[str, Any]) -> str:
    return "full" if fix["source"] == "visit" else "coverage"            # browser-found problems need the browser


async def recheck(pool, fix: Dict[str, Any], actor_id: Optional[int], whole_site: bool = False) -> Dict[str, Any]:
    if scope(fix) == "site":
        if not whole_site:
            raise NeedsSiteCheck(SITE_CHECK_WHY + " Start a whole-site check to confirm it.")
        return await _recheck_site(pool, fix, actor_id)
    pages = await fix_pages(pool, fix["id"])
    if not pages:
        raise services.NotAllowed("This fix has no pages to check.")
    if fix["source"] == "journey":
        raise services.NotAllowed("Journey problems are checked by running the journey again (Journeys, Run now).")
    kind = "full" if fix["source"] == "visit" else "coverage"            # browser-found problems need the browser
    n = len(pages)
    opts: Dict[str, Any] = {"urls": pages, "images": kind == "full",
                            "spot": {"label": f"Fix #{fix['id']}: {n} page{'s' if n != 1 else ''}", "source": "fix",
                                     "fix_id": fix["id"], "count": n}}
    rid = await services.start_run(pool, fix["site_id"], kind, opts, actor_id)
    await pool.execute("INSERT INTO fix_events (fix_id, run_id, kind, actor_id, detail) VALUES ($1, $2, 'recheck', $3, $4)",
                       fix["id"], rid, actor_id, {"pages": n})
    return {"run_id": rid, "pages": n, "kind": kind, "scope": "pages"}


async def _recheck_site(pool, fix: Dict[str, Any], actor_id: Optional[int]) -> Dict[str, Any]:
    """Start the whole-site check that can confirm this fix, or join the whole-site check of the site that is already
    under way. Any other check in progress (a spot check, a check of another kind) refuses with services.Busy."""
    kind = site_kind(fix)
    joined = await _site_run_in_progress(pool, fix["site_id"], kind)
    if joined is None:
        try:
            rid = await services.start_run(pool, fix["site_id"], kind, {}, actor_id)
        except services.Busy as e:       # another request started one a moment ago: join it if it can judge this fix
            joined = await _site_run_in_progress(pool, fix["site_id"], kind)
            if joined != e.run_id:
                raise
            rid = joined
    else:
        rid = joined
    await pool.execute("INSERT INTO fix_events (fix_id, run_id, kind, actor_id, detail) VALUES ($1, $2, 'recheck', $3, $4)",
                       fix["id"], rid, actor_id, {"scope": "site", "joined": joined is not None, "kind": kind})
    return {"run_id": rid, "kind": kind, "scope": "site", "joined": joined is not None, "pages": None}


async def _site_run_in_progress(pool, site_id: int, kind: str) -> Optional[int]:
    """A whole-site check of the site under way that can judge a fix needing `kind` ('full' covers coverage too)."""
    from qc6.workers.runner import recover_stale
    await recover_stale(pool)
    r = await pool.fetchrow("SELECT id, kind, options FROM runs WHERE site_id = $1 AND status = ANY($2::text[]) "
                            "ORDER BY id DESC LIMIT 1", site_id, list(ACTIVE))
    if r is None or not whole_site(r["options"]):
        return None
    return r["id"] if r["kind"] == kind or r["kind"] == "full" else None


def whole_site(options: Optional[Dict[str, Any]]) -> bool:
    """A check of the whole site: no `spot` option, the same test as analysis.spot_pages() and the coverage lifecycle
    (`_urls` is the address list every check stores, so it says nothing about the kind of check)."""
    return not (options or {}).get("spot")


async def verification(pool, fix: Dict[str, Any]) -> Dict[str, Any]:
    """The latest verification asked for this fix ("Check this fix now") and where it stands:
    not_started: none asked, or (whole-site fixes) only spot checks, which can't confirm it;
    running: its check is queued, running, paused or stopping (a check whose worker stopped goes back in the queue);
    verified: the fix is verified (by a check: a person can't mark it verified);
    still_open: its check finished and the problem was found again, or the check couldn't judge it;
    failed: its check failed or was cancelled, so nothing was decided.
    For a whole-site fix, a later whole-site check of the site (started from anywhere) takes over from the one asked."""
    sc = scope(fix)
    out: Dict[str, Any] = {"scope": sc, "why": SITE_CHECK_WHY if sc == "site" else None, "state": "not_started",
                           "run": None, "reason": None}
    if fix["status"] == "verified":
        ev = await pool.fetchrow("SELECT run_id, created_at FROM fix_events WHERE fix_id = $1 AND kind = 'verified' "
                                 "ORDER BY id DESC LIMIT 1", fix["id"])
        out.update(state="verified", run=await _run(pool, ev["run_id"]) if ev and ev["run_id"] else None)
        return out
    asks = await pool.fetch("""SELECT e.run_id, e.detail, r.options FROM fix_events e LEFT JOIN runs r ON r.id = e.run_id
                               WHERE e.fix_id = $1 AND e.kind = 'recheck' AND e.run_id IS NOT NULL ORDER BY e.id DESC""", fix["id"])
    if sc == "site":
        asks = [a for a in asks if whole_site(a["options"])]
    if not asks:
        return out
    rid = asks[0]["run_id"]
    if sc == "site":                     # a later whole-site check of the site decides instead
        later = await pool.fetch("SELECT id, options FROM runs WHERE site_id = $1 AND id > $2 ORDER BY id DESC",
                                 fix["site_id"], rid)
        rid = next((r["id"] for r in later if whole_site(r["options"])), rid)
    run = await _run(pool, rid)
    out["run"] = run
    if run is None:
        out.update(state="failed", reason="The check that was asked for no longer exists.")
    elif run["status"] in ACTIVE:
        out["state"] = "running"
    elif run["status"] in ("failed", "cancelled"):
        out.update(state="failed", reason=("The check was cancelled" if run["status"] == "cancelled" else "The check failed")
                   + ", so it decided nothing. The problem stays as it was; start the check again.")
    elif fix["last_seen_run"] == rid:
        out.update(state="still_open", reason="The check found the problem again.")
    else:
        out.update(state="still_open", reason=_not_judged(fix, run))
    return out


def _not_judged(fix: Dict[str, Any], run: Dict[str, Any]) -> str:
    if str(fix["rule"]).startswith("SITEMAP_") and run.get("sitemap_complete") is False:
        return ("The check didn't find the problem, but some sitemap files gave no clear answer (refused by the site or "
                "by the safety check, rate-limited, a server error or no answer) or the sitemap tree was cut at a limit, so QC can't tell whether it is "
                "gone. It stays open until a check reads every sitemap file.")
    return ("The check didn't find the problem but couldn't judge it: it was cut short by its limits or some pages gave "
            "no clear answer. It stays open until a whole-site check can judge it.")


async def _run(pool, run_id: Optional[int]) -> Optional[Dict[str, Any]]:
    if run_id is None:
        return None
    r = await pool.fetchrow("SELECT id, kind, status, options, error, created_at, finished_at FROM runs WHERE id = $1", run_id)
    if r is None:
        return None
    o = r["options"] or {}
    audit = o.get("_sitemap_audit") or {}
    return {"id": r["id"], "kind": r["kind"], "status": r["status"], "whole_site": whole_site(o),
            "created_at": r["created_at"], "finished_at": r["finished_at"],
            "error": (r["error"] or "")[:300] or None,
            "sitemap_complete": _sitemap_judged(audit) if audit else None}


def _sitemap_judged(audit: Dict[str, Any]) -> bool:
    """The check's sitemap summary allows a verdict: the tree wasn't cut and every file had a conclusive outcome (the
    same condition as sitemap_audit.judged())."""
    from qc6.sitemap_audit import CONCLUSIVE
    return audit.get("complete") == "COMPLETE" and all(k in CONCLUSIVE for k, n in (audit.get("outcomes") or {}).items() if n)


async def impact(pool, fix: Dict[str, Any], today: Optional[date] = None) -> Dict[str, Any]:
    """Before / after figures per window for the fix's pages, around the day the fix was verified."""
    verified = await pool.fetchval("SELECT max(created_at) FROM fix_events WHERE fix_id = $1 AND kind = 'verified'", fix["id"])
    if verified is None:
        return {"state": "not_verified", "windows": [],
                "text": "Impact is measured from the day a check confirms the fix. This fix isn't confirmed yet."}
    pages = await fix_pages(pool, fix["id"], 5000)
    has_data = await pool.fetchval("SELECT EXISTS (SELECT 1 FROM search_page_days WHERE site_id = $1)", fix["site_id"])
    if not has_data:
        return {"state": "no_search_console", "verified_at": verified.isoformat(), "windows": [],
                "text": "Connect Search Console on the Growth screen and sync; impact needs day-by-day figures."}
    pivot = verified.astimezone(timezone.utc).date()
    latest = await pool.fetchval("SELECT max(day) FROM search_page_days WHERE site_id = $1", fix["site_id"])
    usable_until = min(latest, (today or date.today()) - timedelta(days=GSC_LAG_DAYS))
    out = []
    for w in WINDOWS:
        before = await _window(pool, fix["site_id"], pages, pivot - timedelta(days=w), pivot - timedelta(days=1))
        after_end = pivot + timedelta(days=w - 1)
        have_days = max(0, (min(after_end, usable_until) - pivot).days + 1)
        if have_days < w:
            out.append({"days": w, "ready": False, "days_so_far": have_days, "before": before,
                        "text": f"{have_days} of {w} days after the fix have settled figures so far."})
            continue
        after = await _window(pool, fix["site_id"], pages, pivot, after_end)
        out.append({"days": w, "ready": True, "before": before, "after": after, "change": _change(before, after)})
    return {"state": "ok", "verified_at": verified.isoformat(), "pages": len(pages), "windows": out,
            "text": "Same pages, same number of days before and after the fix was confirmed. Other changes, seasons and "
                    "Google updates move these numbers too: read it as a signal, not proof."}


async def _window(pool, site_id: int, pages: List[str], start: date, end: date) -> Dict[str, Any]:
    r = await pool.fetchrow("""SELECT COALESCE(sum(clicks), 0) AS clicks, COALESCE(sum(impressions), 0) AS impressions,
                                      CASE WHEN sum(impressions) > 0 THEN sum(position * impressions) / sum(impressions) END AS position
                               FROM search_page_days WHERE site_id = $1 AND page = ANY($2::text[]) AND day BETWEEN $3 AND $4""",
                            site_id, pages, start, end)
    clicks, imps = int(r["clicks"]), int(r["impressions"])
    return {"from": start.isoformat(), "to": end.isoformat(), "clicks": clicks, "impressions": imps,
            "ctr": round(clicks / imps, 4) if imps else None,
            "position": round(float(r["position"]), 1) if r["position"] is not None else None}


def _change(b: Dict[str, Any], a: Dict[str, Any]) -> Dict[str, Any]:
    def pct(x, y):
        return None if not x else round(100.0 * (y - x) / x, 1)            # no "infinite %" from a zero before
    return {"clicks": a["clicks"] - b["clicks"], "clicks_pct": pct(b["clicks"], a["clicks"]),
            "impressions": a["impressions"] - b["impressions"], "impressions_pct": pct(b["impressions"], a["impressions"]),
            "position": None if a["position"] is None or b["position"] is None else round(a["position"] - b["position"], 1)}
