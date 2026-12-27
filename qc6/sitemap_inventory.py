"""Sitemap inventory: every sitemap file a whole-site check read, one row per file, from the per-file record the check
already saved (runs/<id>/sitemap_files.json.gz, qc6.sitemap_audit.file_records) and the check's summary
(options._sitemap_audit). Read-only: no new table, no new model, nothing re-fetched.

Findings per file are the same native sitemap findings the check produced (sitemap_audit.findings on the same record),
each with the fix it belongs to when that fix exists. "Last checked" is the check's own time: the record keeps no time
per file. Records of checks made before this version lack kind, response time, redirects and attempts: those are None.
"""
import os
from typing import Any, Dict, List, Optional

from qc6 import sitemap_audit

ACTIVE = ("queued", "running", "pausing", "paused", "cancelling")
FILTERS = ("all", "problems", "ok", "unread")      # unread: no clear answer from the site (blocked, timeout, 5xx ...)
MAX_LIMIT = 1000


def record_path(data_dir: str, run_id: int) -> str:
    return os.path.join(data_dir, "runs", str(int(run_id)), "sitemap_files.json.gz")


def validation(f: Dict[str, Any]) -> str:
    """valid | issues (read, with format notes) | invalid | too_large | not_found | unread (no clear answer)."""
    o = f.get("outcome")
    if o == "ok":
        return "issues" if f.get("format_issues") else "valid"
    if o in ("invalid", "too_large", "not_found"):
        return o
    return "unread"


def _row(f: Dict[str, Any], found: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {"url": f.get("url") or "", "parent": f.get("parent") or "", "kind": f.get("kind") or None,
            "depth": f.get("depth"), "outcome": f.get("outcome") or "failed", "validation": validation(f),
            "http_status": f.get("http_status") or None, "classification": f.get("classification") or "",
            "urls": f.get("urls"), "size_bytes": f.get("size_bytes"), "duplicates": f.get("duplicates") or 0,
            "response_time_ms": f.get("response_time_ms"), "content_type": f.get("content_type") or None,
            "redirects": f.get("redirects"), "final_url": f.get("final_url") or None,
            "attempts": f.get("attempts") or None, "lastmod": f.get("lastmod"), "attempt_log": f.get("attempt_log") or [],
            "format_issues": f.get("format_issues") or [], "error": f.get("error") or "", "findings": found}


def _matches(row: Dict[str, Any], show: str, q: str) -> bool:
    if q and q not in row["url"].lower():
        return False
    if show == "problems":
        return row["outcome"] != "ok" or bool(row["findings"]) or bool(row["format_issues"])
    if show == "ok":
        return row["outcome"] == "ok"
    if show == "unread":
        return row["validation"] == "unread"
    return True


async def inventory(pool, site_id: int, data_dir: str, run_id: Optional[int] = None, show: str = "all", q: str = "",
                    offset: int = 0, limit: int = 200) -> Optional[Dict[str, Any]]:
    """The inventory of one check of the site (default: the latest check that read the sitemaps). None: no such check
    of this site. state: none (no check read the sitemaps) | not_read (this check didn't) | reading (under way, files
    not saved yet) | no_record (summary only: the file record is missing) | ok."""
    show = show if show in FILTERS else "all"
    limit = max(1, min(MAX_LIMIT, int(limit)))
    offset = max(0, int(offset))
    checks = [dict(r) for r in await pool.fetch(
        "SELECT id, kind, status, created_at, finished_at FROM runs WHERE site_id = $1 AND options ? '_sitemap_audit' "
        "ORDER BY id DESC LIMIT 30", site_id)]
    out: Dict[str, Any] = {"checks": checks, "run": None, "state": "none", "summary": None, "counts": None,
                           "files": [], "total": 0, "offset": offset, "limit": limit}
    if run_id is None:
        if not checks:
            return out
        run_id = checks[0]["id"]
    r = await pool.fetchrow("SELECT id, kind, status, created_at, finished_at, options FROM runs "
                            "WHERE id = $1 AND site_id = $2", run_id, site_id)
    if r is None:
        return None
    opts = r["options"] or {}
    out["run"] = {"id": r["id"], "kind": r["kind"], "status": r["status"], "created_at": r["created_at"],
                  "finished_at": r["finished_at"], "spot": bool(opts.get("spot"))}
    sm = opts.get("_sitemap_audit")
    if not isinstance(sm, dict):
        out["state"] = "reading" if r["status"] in ACTIVE and not opts.get("spot") else "not_read"
        return out
    out["summary"] = {k: sm.get(k) for k in ("complete", "files", "indexes", "outcomes", "urls_listed", "urls_extracted",
                                             "duplicates", "rejected", "format_issue_files") if k in sm}
    rec = sitemap_audit.load_records(record_path(data_dir, r["id"]))
    if rec is None:
        out["state"] = "reading" if r["status"] in ACTIVE else "no_record"
        return out
    out["state"] = "ok"
    out["summary"]["cut"] = bool(rec.get("cut"))
    files = rec.get("files") or []
    per: Dict[str, List[Dict[str, Any]]] = {}
    for rule, url, value, _ev in sitemap_audit.findings(rec):
        per.setdefault(url, []).append({"rule": rule, "value": value, "fix_id": None, "fix_status": None})
    if per:
        fixes = await pool.fetch("SELECT id, rule, subject, status FROM fixes WHERE site_id = $1 AND rule = ANY($2) "
                                 "AND subject = ANY($3)", site_id, list(sitemap_audit.FILE_RULES), list(per))
        by = {(x["rule"], x["subject"]): x for x in fixes}
        for url, items in per.items():
            for it in items:
                x = by.get((it["rule"], url))
                if x:
                    it["fix_id"], it["fix_status"] = x["id"], x["status"]
    rows = [_row(f, per.get(f.get("url") or "", [])) for f in files]
    out["counts"] = {k: sum(1 for x in rows if _matches(x, k, "")) for k in FILTERS}
    q = (q or "").strip().lower()[:500]
    hit = [x for x in rows if _matches(x, show, q)]
    out["total"] = len(hit)
    out["files"] = hit[offset:offset + limit]
    return out
