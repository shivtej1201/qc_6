"""Scheduled checks with e-mail alerts.

A schedule repeats one source on a timetable:
  * a sitemap: read again every time (new pages are included, removed ones drop out), then crawled;
  * a fixed list of pages (from a sheet or typed addresses): the same pages every time.

When it's due, the worker (scheduler tick, once a minute) makes a fresh URL list, waits until it's read, and starts the
crawl at the schedule's speed. Only one check per site runs at a time: if another check of the site is running, the
schedule waits and starts as soon as the site is free.

After the check (once its report is built), the schedule decides what to e-mail:
  email = "every"   the summary e-mail with the report, after every check; alerts at the top when something got worse
  email = "alerts"  only when something got worse (or the check failed / couldn't start)
  email = "off"     nothing (the checks still run and show up in QC)

Alerts compare the check with the schedule's previous completed check (for a sitemap schedule's first check: the site's
previous full check):
  score_drop     health score fell by at least N points
  new_problems   new critical / high problems, or fixed problems that came back
  broken_up      at least N more broken pages (4xx / 5xx / no answer) or broken links
  failed         the check failed, or the sitemap couldn't be read

E-mail uses the workspace's SMTP settings (Email summary screen). Recipients: the schedule's own, or else the ones in the
e-mail settings.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from qc6 import scheduler, timezones

log = logging.getLogger("qc6.schedules")

MAX_SCHEDULES = 50
EMAIL_MODES = ("every", "alerts", "off")
DEFAULT_ALERTS = {"score_drop": 5, "new_problems": True, "broken_up": 10, "failed": True}
STALE_READING = timedelta(hours=3)          # a sitemap still "reading" after this long is treated as failed
DAY_WORDS = {"daily": "Every day", "weekdays": "Monday to Friday", "weekends": "Saturday and Sunday",
             **{d: f"Every {d[:-1].capitalize()}" for d in scheduler.DAYS}}


class ScheduleError(ValueError):
    pass


# ------------------------------------------------------------------ words and times
def describe(text: str, tz: str) -> str:
    """'daily 06:30' -> 'Every day at 06:30 (Asia/Kolkata)'; 'every 6 hours' -> 'Every 6 hours'."""
    t = (text or "").strip().lower()
    if t.startswith("every "):
        spec = scheduler.parse(t)
        m = spec["minutes"] if spec else 60
        if m % 60:
            return f"Every {m} minutes"
        return "Every hour" if m == 60 else f"Every {m // 60} hours"
    word, _, at = t.partition(" ")
    return f"{DAY_WORDS.get(word, word)} at {at} ({tz})"


def _base(row: Dict[str, Any]) -> datetime:
    """Count from the last time it fired, or from when a person last changed it (so turning a schedule back on, or
    moving it, doesn't fire the missed runs at once)."""
    fired = row.get("last_fired_at")
    edited = row.get("updated_at") or row.get("created_at")
    return max(x for x in (fired, edited) if x is not None)


def next_at(row: Dict[str, Any]) -> Optional[datetime]:
    if not row.get("enabled"):
        return None
    try:
        spec = scheduler.parse(row["schedule"])
    except scheduler.ScheduleError:
        return None
    return scheduler.next_due(spec, _base(row), timezones.pick(row.get("timezone"))) if spec else None


# ------------------------------------------------------------------ create / change
def _alerts(v: Any) -> Dict[str, Any]:
    v = v if isinstance(v, dict) else {}
    out = dict(DEFAULT_ALERTS)
    for k in ("score_drop", "broken_up"):
        if k in v:
            if v[k] in (None, "", 0, False):
                out[k] = 0                                     # 0: off
            else:
                try:
                    n = int(v[k])
                except (TypeError, ValueError):
                    raise ScheduleError(f"{'Health drop' if k == 'score_drop' else 'More broken pages'}: use a whole number.")
                if not 0 <= n <= (100 if k == "score_drop" else 1_000_000):
                    raise ScheduleError("Health drop is 1 to 100 points." if k == "score_drop" else "More broken pages: 1 or more.")
                out[k] = n
    for k in ("new_problems", "failed"):
        if k in v:
            out[k] = bool(v[k])
    return out


def _recipients(v: Any) -> List[str]:
    from qc6.mailer import EMAIL_RE, MAX_RECIPIENTS, split_recipients
    out = split_recipients(v or [])
    bad = [x for x in out if not EMAIL_RE.match(x)]
    if bad:
        raise ScheduleError(f"Not an e-mail address: {bad[0][:80]}")
    if len(out) > MAX_RECIPIENTS:
        raise ScheduleError(f"Up to {MAX_RECIPIENTS} recipients.")
    return out


def validate(body: Dict[str, Any]) -> Dict[str, Any]:
    """The fields a person may set. Raises ScheduleError in plain words."""
    out: Dict[str, Any] = {}
    if "schedule" in body:
        text = " ".join(str(body["schedule"] or "").lower().split())
        try:
            if scheduler.parse(text) is None:
                raise ScheduleError("Pick when the check runs.")
        except scheduler.ScheduleError as e:
            raise ScheduleError(str(e))
        out["schedule"] = text
    if "timezone" in body:
        tz = str(body["timezone"] or timezones.install_default()).strip()
        try:
            ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError):
            raise ScheduleError(f"Unknown time zone: {tz[:60]}")
        out["timezone"] = tz
    if "preset" in body:
        from qc6.presets import PRESETS
        p = body["preset"] or None
        if p is not None and p not in PRESETS:
            raise ScheduleError("Pick one of the speeds offered.")
        out["preset"] = p
    if "email" in body:
        if body["email"] not in EMAIL_MODES:
            raise ScheduleError("E-mail: after every check, only alerts, or off.")
        out["email"] = body["email"]
    if "recipients" in body:
        out["recipients"] = _recipients(body["recipients"])
    if "alerts" in body:
        out["alerts"] = _alerts(body["alerts"])
    if "enabled" in body:
        out["enabled"] = bool(body["enabled"])
    if "label" in body and body["label"]:
        out["label"] = str(body["label"]).strip()[:200]
    return out


async def create(pool, me: Dict[str, Any], body: Dict[str, Any]) -> int:
    from qc6 import jobs
    n = await pool.fetchval("SELECT count(*) FROM check_schedules WHERE workspace_id = $1", me["workspace_id"])
    if n >= MAX_SCHEDULES:
        raise ScheduleError(f"Up to {MAX_SCHEDULES} schedules. Delete one you no longer need.")
    clean = validate({"timezone": timezones.install_default(), "email": "alerts", "alerts": {}, **body})
    if "schedule" not in clean:
        raise ScheduleError("Pick when the check runs.")
    if body.get("list_id"):
        row = await pool.fetchrow("SELECT * FROM url_lists WHERE id = $1 AND workspace_id = $2", int(body["list_id"]), me["workspace_id"])
        if row is None:
            raise LookupError("list")
        if row["status"] != "ready" or not row["urls"]:
            raise ScheduleError("That list has no pages to check.")
        if row["source"] == "sitemap" and not body.get("fixed_pages"):
            source, sitemap_url, urls = "sitemap", row["label"], []          # repeat the sitemap: new pages come in
        else:
            source, sitemap_url, urls = "list", None, list(row["urls"])
        site_id = row["site_id"]
        label = clean.get("label") or row["label"]
    elif body.get("sitemap_url"):
        sitemap_url = str(body["sitemap_url"]).strip()
        try:
            site = await jobs.site_for_host(pool, me["workspace_id"], sitemap_url, me["id"])
        except jobs.ListError as e:
            raise ScheduleError(str(e))
        source, urls, site_id = "sitemap", [], site["id"]
        label = clean.get("label") or sitemap_url
    else:
        raise ScheduleError("Pick a sitemap address or one of your earlier lists.")
    sid = await pool.fetchval(
        """INSERT INTO check_schedules (workspace_id, site_id, source, sitemap_url, urls, label, schedule, timezone, preset,
                                        email, recipients, alerts, enabled, created_by)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14) RETURNING id""",
        me["workspace_id"], site_id, source, sitemap_url, urls, label[:500], clean["schedule"], clean["timezone"],
        clean.get("preset"), clean["email"], clean.get("recipients", []), clean["alerts"], clean.get("enabled", True), me["id"])
    return sid


async def update(pool, me: Dict[str, Any], sid: int, body: Dict[str, Any]) -> None:
    clean = validate(body)
    if not clean:
        return
    sets = ", ".join(f"{k} = ${i + 3}" for i, k in enumerate(clean))
    done = await pool.execute(f"UPDATE check_schedules SET {sets}, updated_at = now() WHERE id = $1 AND workspace_id = $2",
                              sid, me["workspace_id"], *clean.values())
    if done == "UPDATE 0":
        raise LookupError("schedule")


async def delete(pool, me: Dict[str, Any], sid: int) -> None:
    done = await pool.execute("DELETE FROM check_schedules WHERE id = $1 AND workspace_id = $2", sid, me["workspace_id"])
    if done == "DELETE 0":
        raise LookupError("schedule")


async def run_now(pool, me: Dict[str, Any], sid: int) -> Dict[str, Any]:
    row = await pool.fetchrow("SELECT * FROM check_schedules WHERE id = $1 AND workspace_id = $2", sid, me["workspace_id"])
    if row is None:
        raise LookupError("schedule")
    if row["pending_list"]:
        raise ScheduleError("This schedule's next check is already on its way.")
    return await _fire(pool, dict(row), datetime.now(timezone.utc))


# ------------------------------------------------------------------ list
async def listing(pool, workspace_id: int) -> List[Dict[str, Any]]:
    rows = await pool.fetch("""SELECT c.*, s.primary_host, cardinality(c.urls) AS url_count,
                                      r.status AS run_status, r.finished_at AS run_finished, (SELECT score FROM score_snapshots ss WHERE ss.run_id = r.id ORDER BY ss.id DESC LIMIT 1) AS run_score,
                                      (r.summary->>'pages')::int AS run_pages
                               FROM check_schedules c JOIN sites s ON s.id = c.site_id LEFT JOIN runs r ON r.id = c.last_run_id
                               WHERE c.workspace_id = $1 ORDER BY c.id""", workspace_id)
    hist: Dict[int, List[Dict[str, Any]]] = {}
    for h in await pool.fetch("""SELECT * FROM (SELECT a.*, row_number() OVER (PARTITION BY a.schedule_id ORDER BY a.id DESC) AS n
                                                FROM schedule_alerts a JOIN check_schedules c ON c.id = a.schedule_id
                                                WHERE c.workspace_id = $1) x WHERE n <= 5 ORDER BY id DESC""", workspace_id):
        hist.setdefault(h["schedule_id"], []).append({k: h[k] for k in ("run_id", "kind", "subject", "reasons", "sent", "error", "created_at")})
    out = []
    for r in rows:
        d = dict(r)
        out.append({
            "id": d["id"], "label": d["label"], "source": d["source"], "sitemap_url": d["sitemap_url"], "url_count": d["url_count"],
            "host": d["primary_host"], "site_id": d["site_id"], "schedule": d["schedule"], "timezone": d["timezone"],
            "when": describe(d["schedule"], d["timezone"]), "preset": d["preset"], "email": d["email"], "recipients": d["recipients"],
            "alerts": {**DEFAULT_ALERTS, **(d["alerts"] or {})}, "enabled": d["enabled"], "next_at": next_at(d),
            "last_fired_at": d["last_fired_at"], "last_status": d["last_status"], "last_note": d["last_note"],
            "reading": d["pending_list"] is not None,
            "last_run": {"id": d["last_run_id"], "status": d["run_status"], "finished_at": d["run_finished"],
                         "score": d["run_score"], "pages": d["run_pages"]} if d["last_run_id"] else None,
            "history": hist.get(d["id"], [])})
    return out


# ------------------------------------------------------------------ firing (worker, once a minute)
async def _status(pool, sid: int, status: str, note: Optional[str] = None) -> None:
    await pool.execute("UPDATE check_schedules SET last_status = $2, last_note = $3 WHERE id = $1", sid, status, (note or "")[:600])


async def _fire(pool, row: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    """Make the fresh URL list. A sitemap is read in the background; a fixed list starts at once."""
    from qc6 import jobs
    claimed = await pool.fetchval("""UPDATE check_schedules SET last_fired_at = $2 WHERE id = $1 AND pending_list IS NULL
                                     AND last_fired_at IS NOT DISTINCT FROM $3 RETURNING id""", row["id"], now, row.get("last_fired_at"))
    if claimed is None:
        return {"schedule": row["id"], "started": False, "note": "already fired"}
    site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", row["site_id"]))
    if row["source"] == "sitemap":
        lid = await jobs._new_list(pool, row["workspace_id"], row["site_id"], "sitemap", row["sitemap_url"], row["created_by"],
                                   status="extracting", note={"schedule_id": row["id"]})
        jobs._tasks[lid] = asyncio.create_task(jobs._extract(pool, lid, site, row["sitemap_url"]))
        await pool.execute("UPDATE check_schedules SET pending_list = $2 WHERE id = $1", row["id"], lid)
        await _status(pool, row["id"], "reading", "Reading the sitemap")
        return {"schedule": row["id"], "list": lid, "started": False}
    lid = await jobs._new_list(pool, row["workspace_id"], row["site_id"], "list", row["label"], row["created_by"],
                               urls=list(row["urls"]), note={"schedule_id": row["id"]})
    await pool.execute("UPDATE check_schedules SET pending_list = $2 WHERE id = $1", row["id"], lid)
    return await _start_pending(pool, {**row, "pending_list": lid})


async def _start_pending(pool, row: Dict[str, Any]) -> Dict[str, Any]:
    from qc6 import jobs, services
    lid = row["pending_list"]
    lst = await pool.fetchrow("SELECT status, error, updated_at FROM url_lists WHERE id = $1", lid)
    if lst is None or lst["status"] in ("failed", "cancelled") or (
            lst["status"] == "extracting" and lst["updated_at"] < datetime.now(timezone.utc) - STALE_READING):
        why = (lst["error"] if lst else None) or "The sitemap couldn't be read."
        await pool.execute("UPDATE check_schedules SET pending_list = NULL WHERE id = $1", row["id"])
        await _status(pool, row["id"], "failed", why)
        await _alert_failed(pool, row, None, f"The scheduled check couldn't start: {why}")
        return {"schedule": row["id"], "started": False, "note": why}
    if lst["status"] != "ready":
        return {"schedule": row["id"], "started": False, "note": "reading"}
    me = {"workspace_id": row["workspace_id"], "id": row["created_by"]}
    try:
        rid = await jobs.start_crawl(pool, me, lid, browser=False, preset=row.get("preset"),
                                     extra={"schedule_id": row["id"], "scheduled": True})
    except services.Busy as e:
        await _status(pool, row["id"], "waiting", f"Waiting for check {e.run_id} of this site to finish")
        return {"schedule": row["id"], "started": False, "note": "busy"}
    except (jobs.ListError, services.NotAllowed, LookupError) as e:
        await pool.execute("UPDATE check_schedules SET pending_list = NULL WHERE id = $1", row["id"])
        await _status(pool, row["id"], "failed", str(e) or "The check couldn't start.")
        await _alert_failed(pool, row, None, f"The scheduled check couldn't start: {e}")
        return {"schedule": row["id"], "started": False, "note": str(e)}
    await pool.execute("UPDATE check_schedules SET pending_list = NULL, last_run_id = $2, last_status = 'started', last_note = $3 "
                       "WHERE id = $1", row["id"], rid, f"Check {rid} started")
    return {"schedule": row["id"], "run_id": rid, "started": True}


async def tick(pool, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """Fire what's due and start what has finished reading. Returns what happened (logs, tests)."""
    now = now or datetime.now(timezone.utc)
    out = []
    for r in await pool.fetch("SELECT * FROM check_schedules WHERE enabled OR pending_list IS NOT NULL ORDER BY id"):
        row = dict(r)
        try:
            if row["pending_list"]:
                out.append(await _start_pending(pool, row))
                continue
            due = next_at(row)
            if due is not None and due <= now:
                out.append(await _fire(pool, row, now))
        except Exception:                              # noqa: BLE001  one schedule's trouble doesn't stop the others
            log.warning("schedule %s: %s", row["id"], "tick failed", exc_info=True)
    return out


# ------------------------------------------------------------------ after the check: what got worse, and the e-mail
async def _previous(pool, row: Dict[str, Any], run_id: int) -> Optional[int]:
    prev = await pool.fetchval("""SELECT max(id) FROM runs WHERE site_id = $1 AND status = 'completed' AND id < $2
                                  AND options->>'schedule_id' = $3""", row["site_id"], run_id, str(row["id"]))
    if prev is None and row["source"] == "sitemap":     # first scheduled check: the site's previous full check
        prev = await pool.fetchval("""SELECT max(id) FROM runs WHERE site_id = $1 AND status = 'completed' AND id < $2
                                      AND NOT (options ? 'spot') AND EXISTS (SELECT 1 FROM pages p WHERE p.run_id = runs.id)""",
                                   row["site_id"], run_id)
    return prev


def _broken_links(run_id: int) -> Optional[int]:
    from qc6.mailer import crawl_numbers
    try:
        n = crawl_numbers(run_id)
    except Exception:                                   # noqa: BLE001
        return None
    return (n["links"]["s4xx"] + n["links"]["s5xx"]) if n else None


async def reasons(pool, row: Dict[str, Any], run_id: int) -> Dict[str, Any]:
    """What got worse since the previous check, in plain words. {"previous": id or None, "items": [...]}"""
    rules = {**DEFAULT_ALERTS, **(row.get("alerts") or {})}
    prev = await _previous(pool, row, run_id)
    items: List[str] = []
    if prev is None:
        return {"previous": None, "items": items}
    if rules.get("score_drop"):
        sc = await pool.fetchrow("""SELECT a.score AS a, b.score AS b FROM score_snapshots b
                                     JOIN score_snapshots a ON a.run_id = $1 AND a.formula = b.formula
                                     WHERE b.run_id = $2 ORDER BY b.id DESC LIMIT 1""", prev, run_id)
        if sc and sc["a"] - sc["b"] >= rules["score_drop"]:
            items.append(f"Health score fell from {round(sc['a'])} to {round(sc['b'])} "
                         f"({round(sc['b'] - sc['a'])} points)")
    if rules.get("new_problems"):
        new = await pool.fetch("""SELECT DISTINCT f.id, f.title, f.severity, f.pages_affected FROM fix_events e JOIN fixes f ON f.id = e.fix_id
                                  WHERE e.run_id = $1 AND e.kind = 'found' AND f.severity IN ('critical', 'high')
                                  ORDER BY f.pages_affected DESC LIMIT 50""", run_id)
        if new:
            top = "; ".join(r["title"] for r in new[:3])
            items.append(f"{len(new)} new critical / high problem{'s' if len(new) != 1 else ''}: {top}"
                         + (" …" if len(new) > 3 else ""))
        back = await pool.fetch("""SELECT DISTINCT f.id, f.title FROM fix_events e JOIN fixes f ON f.id = e.fix_id
                                   WHERE e.run_id = $1 AND e.kind = 'regressed' LIMIT 50""", run_id)
        if back:
            items.append(f"{len(back)} fixed problem{'s' if len(back) != 1 else ''} came back: "
                         + "; ".join(r["title"] for r in back[:3]) + (" …" if len(back) > 3 else ""))
    if rules.get("broken_up"):
        n = rules["broken_up"]
        bp = {r["run_id"]: r["n"] for r in await pool.fetch(
            """SELECT run_id, count(*) FILTER (WHERE http_status IS NULL OR http_status >= 400) AS n FROM pages
               WHERE run_id = ANY($1::bigint[]) GROUP BY run_id""", [prev, run_id])}
        if bp.get(run_id, 0) - bp.get(prev, 0) >= n:
            items.append(f"Broken pages went up from {bp.get(prev, 0):,} to {bp.get(run_id, 0):,}")
        la, lb = await asyncio.gather(asyncio.to_thread(_broken_links, prev), asyncio.to_thread(_broken_links, run_id))
        if la is not None and lb is not None and lb - la >= n:
            items.append(f"Broken links went up from {la:,} to {lb:,}")
    return {"previous": prev, "items": items}


async def _mail_cfg(pool, row: Dict[str, Any]):
    from qc6 import mailer
    cfg = await mailer.load(pool, row["workspace_id"])
    if not cfg or not cfg.get("host") or not cfg.get("sender"):
        return None, [], "E-mail isn't set up (Email summary screen): nothing was sent."
    to = list(row.get("recipients") or []) or list(cfg.get("recipients") or [])
    if not to:
        return None, [], "No recipients: add them to the schedule or the e-mail settings."
    return cfg, to, ""


async def _record(pool, sid: int, run_id: Optional[int], kind: str, subject: str, items: List[str], sent: bool, error: str = "") -> None:
    await pool.execute("INSERT INTO schedule_alerts (schedule_id, run_id, kind, subject, reasons, sent, error) VALUES ($1,$2,$3,$4,$5,$6,$7)",
                       sid, run_id, kind, subject[:300], items, sent, (error or None) and error[:600])


async def after_report(pool, run_id: int, site: Dict[str, Any]) -> bool:
    """Called once the scheduled check's report is built (instead of the general summary e-mail). Never raises.
    Returns True when the run belonged to a schedule (handled here)."""
    try:
        sid = await pool.fetchval("SELECT (options->>'schedule_id')::bigint FROM runs WHERE id = $1", run_id)
        if sid is None:
            return False
        r = await pool.fetchrow("SELECT * FROM check_schedules WHERE id = $1", sid)
        if r is None:                                   # the schedule was deleted meanwhile: the usual summary rules apply
            return False
        row = dict(r)
        why = await reasons(pool, row, run_id)
        items = why["items"]
        status = "alerted" if items else "completed"
        note = ("; ".join(items) if items else
                "Nothing got worse" + (f" since check {why['previous']}" if why["previous"] else " (first check: nothing to compare with)"))
        await _status(pool, sid, status, note)
        await pool.execute("UPDATE check_schedules SET prev_run_id = $2 WHERE id = $1", sid, why["previous"])
        if row["email"] == "off" or (row["email"] == "alerts" and not items):
            return True
        await _send(pool, row, run_id, site, items, "alert" if items else "summary")
        return True
    except Exception:                                   # noqa: BLE001
        log.warning("schedule e-mail after run %s failed", run_id, exc_info=True)
        return True


async def _send(pool, row: Dict[str, Any], run_id: int, site: Dict[str, Any], items: List[str], kind: str) -> None:
    from qc6 import mailer
    cfg, to, why = await _mail_cfg(pool, row)
    if cfg is None:
        await _record(pool, row["id"], run_id, kind, f"[QC] {row['label']}", items, False, why)
        return
    try:
        res = await mailer.send_summary(pool, run_id, site, cfg, to=to, alerts=items, schedule=row["label"])
        await _record(pool, row["id"], run_id, kind, res.get("subject", ""), items, True)
    except mailer.MailError as e:
        await _record(pool, row["id"], run_id, kind, f"[QC] {row['label']}", items, False, str(e))


async def _alert_failed(pool, row: Dict[str, Any], run_id: Optional[int], text: str) -> None:
    rules = {**DEFAULT_ALERTS, **(row.get("alerts") or {})}
    if row.get("email") == "off" or not rules.get("failed"):
        return
    site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", row["site_id"]))
    if run_id is not None:
        await _send(pool, row, run_id, site, [text], "failed")
        return
    from qc6 import mailer
    cfg, to, why = await _mail_cfg(pool, row)
    subject = f"[QC alert] {site['primary_host']} - scheduled check didn't start"
    if cfg is None:
        await _record(pool, row["id"], None, "failed", subject, [text], False, why)
        return
    body = (f"{text}\n\nSchedule: {row['label']} ({describe(row['schedule'], row['timezone'])})\n"
            "QC tries again at the next scheduled time. Open QC, Schedules, to run it now or change it.\n")
    try:
        await asyncio.to_thread(mailer.send_now, cfg, to, subject, body)
        await _record(pool, row["id"], None, "failed", subject, [text], True)
    except mailer.MailError as e:
        await _record(pool, row["id"], None, "failed", subject, [text], False, str(e))


async def on_failed(pool, run_id: int, error: str) -> None:
    """A scheduled check stopped with an error. Never raises."""
    try:
        sid = await pool.fetchval("SELECT (options->>'schedule_id')::bigint FROM runs WHERE id = $1", run_id)
        if sid is None:
            return
        r = await pool.fetchrow("SELECT * FROM check_schedules WHERE id = $1", sid)
        if r is None:
            return
        await _status(pool, sid, "failed", f"Check {run_id} stopped with an error: {error}")
        await _alert_failed(pool, dict(r), run_id, f"The scheduled check stopped with an error: {error}")
    except Exception:                                   # noqa: BLE001
        log.warning("schedule alert for failed run %s", run_id, exc_info=True)
