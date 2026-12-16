"""The operations the command line (qc6.cli) and the MCP server (qc6.mcp_server) share.

Both run on the QC machine itself with the database address in QC6_DATABASE_URL: the same trust as the launcher and
the worker, so there is no API token to issue. Everything is scoped to one member's workspace and recorded in the
audit log under that member, exactly as if they had done it in the browser.
"""
from __future__ import annotations

import asyncio
import os
import shutil
from typing import Any, Dict, List, Optional

from qc6 import jobs, services
from qc6.inventory import OPEN

FINAL = ("completed", "failed", "cancelled", "paused")
SEV = ("critical", "high", "medium", "low")


class AutomationError(Exception):
    """Something the person can fix: shown as is. detail carries machine-readable fields (e.g. code, fix_id)."""
    def __init__(self, message: str = "", **detail: Any):
        super().__init__(message)
        self.detail = detail


async def member(pool, email: Optional[str] = None) -> Dict[str, Any]:
    """The member to act as: the given e-mail, else QC6_AS, else the owner when there is only one workspace."""
    email = email or os.environ.get("QC6_AS") or None
    if email:
        m = await pool.fetchrow("SELECT * FROM members WHERE lower(email) = lower($1) ORDER BY id LIMIT 1", email)
        if m is None:
            raise AutomationError(f"No member with e-mail {email}. See them with: python -m qc6.admin list")
    else:
        if await pool.fetchval("SELECT count(*) FROM workspaces") > 1:
            raise AutomationError("There's more than one workspace: say who you are with --as you@example.com (or QC6_AS).")
        m = await pool.fetchrow("SELECT * FROM members WHERE role = 'owner' ORDER BY id LIMIT 1")
        if m is None:
            raise AutomationError("There's no workspace yet. Create one with: python -m qc6.admin create-workspace ...")
    if m["role"] == "viewer":
        m = dict(m)
        m["_read_only"] = True
    return dict(m)


def _can_edit(me: Dict[str, Any], doing: str = "starting a check") -> None:
    if me.get("_read_only") or me.get("role") == "viewer":
        raise AutomationError(f"{me['email']} can only view; {doing} needs an editor or owner.")


async def _site(pool, me: Dict[str, Any], site: Any) -> Dict[str, Any]:
    """A site by number or by host name (www. or not)."""
    s = str(site).strip()
    if s.isdigit():
        row = await pool.fetchrow("SELECT * FROM sites WHERE id = $1 AND workspace_id = $2", int(s), me["workspace_id"])
    else:
        import urllib.parse
        host = (urllib.parse.urlsplit(s if "://" in s else "//" + s).hostname or "").lower()
        bare = host[4:] if host.startswith("www.") else host
        row = await pool.fetchrow("""SELECT * FROM sites WHERE workspace_id = $1 AND primary_host IN ($2, $3) ORDER BY id LIMIT 1""",
                                  me["workspace_id"], bare, "www." + bare)
    if row is None:
        raise AutomationError(f"No site {s} in this workspace. See them with: python -m qc6.cli sites")
    return dict(row)


async def _latest_run(pool, site_id: int) -> Optional[int]:
    return await pool.fetchval("""SELECT max(id) FROM runs WHERE site_id = $1 AND status = 'completed'
                                  AND EXISTS (SELECT 1 FROM pages p WHERE p.run_id = runs.id)""", site_id)


# ------------------------------------------------------------------ reading
async def sites(pool, me: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = await pool.fetch(f"""
        SELECT s.id, s.name, s.primary_host, s.base_url,
               (SELECT max(r.finished_at) FROM runs r WHERE r.site_id = s.id AND r.status = 'completed') AS last_check,
               (SELECT count(*) FROM fixes f WHERE f.site_id = s.id AND f.status IN {OPEN}) AS open_problems
        FROM sites s WHERE s.workspace_id = $1 ORDER BY s.id""", me["workspace_id"])
    return [{**dict(r), "last_check": r["last_check"].isoformat(timespec="seconds") if r["last_check"] else None} for r in rows]


async def status(pool, me: Dict[str, Any], run_id: int) -> Dict[str, Any]:
    r = await pool.fetchrow("""SELECT r.id, r.site_id, r.kind, r.status, r.progress, r.summary, r.error, r.created_at, r.started_at,
                                      r.finished_at, s.primary_host
                               FROM runs r JOIN sites s ON s.id = r.site_id WHERE r.id = $1 AND s.workspace_id = $2""",
                            run_id, me["workspace_id"])
    if r is None:
        raise AutomationError(f"No check {run_id} in this workspace.")
    out = {"check": r["id"], "site_id": r["site_id"], "site": r["primary_host"], "kind": r["kind"], "status": r["status"],
           "error": r["error"]}
    for k in ("created_at", "started_at", "finished_at"):
        out[k] = r[k].isoformat(timespec="seconds") if r[k] else None
    prog = r["progress"] or {}
    out["progress"] = {k: prog[k] for k in ("stage", "done", "total", "pages_done", "pages_total") if k in prog}
    pages = await pool.fetchrow("""SELECT count(*) AS pages,
                                          count(*) FILTER (WHERE http_status BETWEEN 200 AND 299) AS ok,
                                          count(*) FILTER (WHERE http_status BETWEEN 300 AND 399) AS redirects,
                                          count(*) FILTER (WHERE http_status >= 400 OR http_status IS NULL) AS errors
                                   FROM pages WHERE run_id = $1""", run_id)
    out["pages"] = dict(pages)
    sev = await pool.fetch("""SELECT f.severity, count(DISTINCT f.id) AS n FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                              WHERE fd.run_id = $1 GROUP BY 1""", run_id)
    found = {x["severity"]: x["n"] for x in sev}
    out["problems_found"] = {k: found.get(k, 0) for k in SEV}
    score = await pool.fetchval("SELECT score FROM score_snapshots WHERE run_id = $1 ORDER BY id DESC LIMIT 1", run_id)
    out["health_score"] = round(score, 1) if score is not None else None
    return out


async def problems(pool, me: Dict[str, Any], site: Any, severity: Optional[str] = None, limit: int = 50) -> Dict[str, Any]:
    s = await _site(pool, me, site)
    if severity and severity not in SEV:
        raise AutomationError("Severity is critical, high, medium or low.")
    rows = await pool.fetch(f"""
        SELECT f.id, f.title, f.rule, f.severity, f.dimension AS area, t.name AS page_type, f.pages_affected, f.status,
               f.example_url, f.regressed, f.texts->>'fix' AS how_to_fix
        FROM fixes f LEFT JOIN templates t ON t.id = f.template_id
        WHERE f.site_id = $1 AND f.status IN {OPEN} AND ($2::text IS NULL OR f.severity = $2)
        ORDER BY array_position(ARRAY['critical','high','medium','low'], f.severity), f.pages_affected DESC, f.id
        LIMIT {max(1, min(int(limit), 500))}""", s["id"], severity)
    total = await pool.fetchval(f"SELECT count(*) FROM fixes WHERE site_id = $1 AND status IN {OPEN} AND ($2::text IS NULL OR severity = $2)",
                                s["id"], severity)
    return {"site": s["primary_host"], "total": total, "problems": [dict(r) for r in rows]}


PROBLEM_STATES = ("open", "in_progress", "fixed_pending_check", "wont_fix")


async def update_problem(pool, me: Dict[str, Any], problem: int, *, status: Optional[str] = None,
                         owner: Optional[str] = None, comment: Optional[str] = None,
                         ticket_url: Optional[str] = None) -> Dict[str, Any]:
    """Move a problem along (open, in progress, fixed - waiting for a check, won't fix), assign it, comment on it or
    link a ticket. The same rules as the Fixes screen: only a check can mark a problem verified, and nothing is deleted.
    owner is a member's e-mail, or "" / "nobody" to unassign."""
    from qc6 import services
    _can_edit(me, "changing a problem")
    row = await pool.fetchrow("SELECT f.id FROM fixes f JOIN sites s ON s.id = f.site_id WHERE f.id = $1 AND s.workspace_id = $2",
                              int(problem), me["workspace_id"])
    if row is None:
        raise AutomationError(f"No problem {problem} in this workspace. See them with list_problems.")
    if status is not None and status not in PROBLEM_STATES:
        raise AutomationError("Status is open, in_progress, fixed_pending_check or wont_fix. Only a check can mark a problem verified.")
    if ticket_url and not str(ticket_url).lower().startswith(("https://", "http://")):
        raise AutomationError("The ticket link starts with https://.")
    owner_id, unassign = None, False
    if owner is not None:
        if owner.strip().lower() in ("", "nobody", "none"):
            unassign = True
        else:
            owner_id = await pool.fetchval("SELECT id FROM members WHERE workspace_id = $1 AND lower(email) = lower($2)",
                                           me["workspace_id"], owner.strip())
            if owner_id is None:
                raise AutomationError(f"No member with e-mail {owner} in this workspace.")
    if status is None and owner is None and not comment and not ticket_url:
        raise AutomationError("Say what to change: status, owner, comment or ticket_url.")
    try:
        f = await services.update_fix(pool, int(problem), me["id"], status=status, owner_id=owner_id, unassign=unassign,
                                      comment=(comment or None), ticket_url=(ticket_url or None))
    except services.Superseded as e:
        raise AutomationError(str(e), code="FIX_SUPERSEDED", fix_id=e.fix_id, successor_ids=e.successor_ids)
    except services.NotAllowed as e:
        raise AutomationError(str(e))
    who = await pool.fetchval("SELECT email FROM members WHERE id = $1", f["owner_id"]) if f.get("owner_id") else None
    return {"problem": f["id"], "title": f["title"], "status": f["status"], "owner": who, "ticket_url": f.get("ticket_url")}


async def page(pool, me: Dict[str, Any], url: str, site: Any = None) -> Dict[str, Any]:
    """What the latest check saw on one page, and the open problems found on it."""
    s = await _site(pool, me, site or url)
    rid = await _latest_run(pool, s["id"])
    if rid is None:
        raise AutomationError(f"{s['primary_host']} hasn't been checked yet.")
    variants = [url, url.rstrip("/"), url.rstrip("/") + "/"]
    p = await pool.fetchrow("SELECT * FROM pages WHERE run_id = $1 AND url = ANY($2::text[]) LIMIT 1", rid, variants)
    if p is None:
        raise AutomationError(f"{url} wasn't in the latest check of {s['primary_host']} (check {rid}).")
    facts = p["facts"] or {}
    keep = ("canonical", "canonical_url", "meta_description", "h1", "noindex", "word_count", "segment", "lang", "depth",
            "inlinks", "response_ms", "content_type", "size")
    found = await pool.fetch(f"""
        SELECT f.title, f.rule, f.severity, f.dimension AS area, fd.subject, f.texts->>'fix' AS how_to_fix
        FROM findings fd JOIN fixes f ON f.id = fd.fix_id
        WHERE fd.run_id = $1 AND fd.page_url = $2 AND f.status IN {OPEN}
        ORDER BY array_position(ARRAY['critical','high','medium','low'], f.severity), f.title""", rid, p["url"])
    return {"check": rid, "url": p["url"], "status": p["http_status"], "final_url": p["final_url"], "title": p["title"],
            "facts": {k: facts[k] for k in keep if k in facts}, "problems": [dict(r) for r in found]}


# ------------------------------------------------------------------ starting a check
async def start(pool, me: Dict[str, Any], *, sitemap: Optional[str] = None, urls: Optional[List[str]] = None,
                label: str = "", browser: bool = False, preset: Optional[str] = None, timeout: float = 900) -> Dict[str, Any]:
    """A new URL list from a sitemap or addresses, then a check of it (queued for the worker)."""
    from qc6.url_lists import ListError
    _can_edit(me)
    if bool(sitemap) == bool(urls):
        raise AutomationError("Give a sitemap address or some page addresses (not both).")
    try:
        if sitemap:
            lid = await jobs.from_sitemap(pool, me, sitemap)
        else:
            lid = await jobs.from_text(pool, me, "\n".join(urls), "list", label or (urls[0] if len(urls) == 1 else "command line"))
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while True:
            row = await pool.fetchrow("SELECT status, error, url_count FROM url_lists WHERE id = $1", lid)
            if row["status"] != "extracting":
                break
            if loop.time() > end:
                raise AutomationError(f"Reading the sitemap took longer than {int(timeout)} s; list {lid} is still being read.")
            await asyncio.sleep(0.3)
        if row["status"] != "ready":
            raise AutomationError(row["error"] or "The URL list couldn't be read.")
        rid = await jobs.start_crawl(pool, me, lid, browser=browser, preset=preset, extra={"started_from": "automation"})
    except (ListError, services.NotAllowed) as e:
        raise AutomationError(str(e))
    await services.log(pool, me["workspace_id"], me["id"], "run.start_automation", f"run:{rid}",
                       {"list": lid, "sitemap": sitemap, "urls": len(urls or [])})
    return {"list": lid, "check": rid, "pages": row["url_count"]}


async def run_here(pool, run_id: int) -> bool:
    """Run a queued check in this process instead of waiting for a worker. False if a worker already took it."""
    from qc6.workers.runner import execute_run
    got = await pool.fetchval("""UPDATE runs SET status = 'running', started_at = COALESCE(started_at, now()), heartbeat_at = now(),
                                     worker_id = 'cli', attempts = attempts + 1
                                 WHERE id = $1 AND status = 'queued' RETURNING id""", run_id)
    if got is None:
        return False
    import contextlib
    import sys
    with contextlib.redirect_stdout(sys.stderr):        # the crawl engine's progress lines; stdout stays the result
        await execute_run(pool, run_id)
    return True


async def wait(pool, me: Dict[str, Any], run_id: int, timeout: float = 0, on_progress=None) -> Dict[str, Any]:
    """Wait for a check to finish (timeout 0 = no limit)."""
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout if timeout else None
    last = None
    while True:
        st = await status(pool, me, run_id)
        if st["status"] in FINAL:
            return st
        if on_progress and st["progress"] != last:
            on_progress(st)
            last = st["progress"]
        if end and loop.time() > end:
            return st
        await asyncio.sleep(2)


# ------------------------------------------------------------------ files
EXPORTS = ("report", "csv", "xlsx", "workbook", "crawl")


async def export(pool, me: Dict[str, Any], run_id: int, kind: str, out: str) -> str:
    """Phase 3.4: the CSV / Excel / workbook files are the same as the web export, so they read the same count
    records; a missing record for a check from 3.4 onwards is reported (code FIX_COUNTS_MISSING), never filled in."""
    from qc6 import fix_counts
    try:
        return await _export(pool, me, run_id, kind, out)
    except fix_counts.FixCountsMissing as e:
        raise AutomationError(str(e), code="FIX_COUNTS_MISSING", run_id=e.run_id, fix_ids=e.fix_ids)


async def _export(pool, me: Dict[str, Any], run_id: int, kind: str, out: str) -> str:
    """Save a check's report package (ZIP), page CSV, XLSX or full workbook to `out` (a file or a folder)."""
    from qc6 import export as ex
    if kind not in EXPORTS:
        raise AutomationError("Export one of: " + ", ".join(EXPORTS))
    st = await status(pool, me, run_id)
    if st["status"] not in ("completed", "cancelled", "paused"):
        raise AutomationError(f"Check {run_id} is {st['status']}; export it once it has finished.")
    site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", st["site_id"]))
    ext = {"report": "zip", "csv": "csv", "xlsx": "xlsx", "workbook": "xlsx", "crawl": "qccrawl"}[kind]
    name = f"{site['primary_host']}-check{run_id}" + ("-workbook" if kind == "workbook" else "-report" if kind == "report" else "")
    path = os.path.join(out, f"{name}.{ext}") if os.path.isdir(out) or out.endswith(os.sep) else out
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if kind == "csv":
        with open(path, "wb") as f:
            async for chunk in ex.csv_stream(pool, site, run_id):
                f.write(chunk)
    else:
        if kind == "crawl":
            from qc6 import crawl_file
            src, keep = await crawl_file.save(pool, site, run_id), False
        elif kind == "report":
            from qc6 import report_package
            src, keep = (await report_package.build_for_run(pool, run_id, site))["path"], True
        else:
            src, keep = await (ex.xlsx_file if kind == "xlsx" else ex.workbook_file)(pool, site, run_id), False
        (shutil.copyfile if keep else shutil.move)(src, path)
    await services.log(pool, me["workspace_id"], me["id"], "run.export_automation", f"run:{run_id}", {"kind": kind})
    return os.path.abspath(path)


async def open_crawl(pool, me: Dict[str, Any], path: str) -> Dict[str, Any]:
    """Open a saved .qccrawl file as a check of its site."""
    from qc6 import crawl_file
    _can_edit(me)
    try:
        return await crawl_file.open_file(pool, me, path, os.path.basename(path))
    except crawl_file.CrawlFileError as e:
        raise AutomationError(str(e))
