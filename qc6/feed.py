"""A read-only data feed for Looker Studio (Data Studio), Google Sheets or Excel: three CSV files per site behind a
secret link, so a dashboard can refresh by itself without signing in.

* checks.csv    one row per finished check: date, pages, OK / redirect / error pages, health score, problems found
                by severity (the trend over time);
* problems.csv  the open problems now: title, rule, severity, area, page type, pages affected, status, owner, since;
* segments.csv  pages and problems per segment of the latest check.

In Looker Studio: add a Google Sheets data source whose first cell is =IMPORTDATA("<link>"), or use any CSV-by-URL
connector. The link carries a random token; QC keeps only its SHA-256, shows it once, and an editor can replace or
turn it off. The feed holds no page text, only addresses, numbers and rule titles.
"""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import secrets
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Dict, List, Optional

from qc6.inventory import OPEN, _cell

FILES = ("checks", "problems", "segments")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


async def create(pool, site_id: int) -> str:
    """A new token for the site (replaces any old one). Returned once; only its hash is stored."""
    token = "qcf_" + secrets.token_urlsafe(24)
    meta = {"hash": _hash(token), "hint": token[-4:], "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    await pool.execute("UPDATE sites SET settings = jsonb_set(settings, '{feed}', $2::jsonb) WHERE id = $1", site_id, meta)
    return token


async def remove(pool, site_id: int) -> None:
    await pool.execute("UPDATE sites SET settings = settings - 'feed' WHERE id = $1", site_id)


def public_meta(settings: Dict[str, Any]) -> Dict[str, Any]:
    f = (settings or {}).get("feed") or {}
    return {"enabled": bool(f.get("hash")), "hint": f.get("hint"), "created_at": f.get("created_at")}


async def site_for_token(pool, token: str) -> Optional[Dict[str, Any]]:
    if not token or not token.startswith("qcf_") or len(token) > 80:
        return None
    h = _hash(token)
    row = await pool.fetchrow("SELECT * FROM sites WHERE settings->'feed'->>'hash' = $1", h)
    if row is None or not hmac.compare_digest((row["settings"] or {}).get("feed", {}).get("hash", ""), h):
        return None
    return dict(row)


def _csv(rows: List[List[Any]]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    for r in rows:
        w.writerow([_cell(v) for v in r])
    return buf.getvalue()


async def rows(pool, site: Dict[str, Any], name: str) -> AsyncIterator[str]:
    sid = site["id"]
    if name == "checks":
        yield _csv([["check", "date", "kind", "pages", "ok_pages", "redirect_pages", "error_pages", "health_score",
                     "critical_found", "high_found", "medium_found", "low_found"]])
        recs = await pool.fetch("""
            SELECT r.id, r.finished_at, r.kind,
                   (SELECT count(*) FROM pages p WHERE p.run_id = r.id) AS pages,
                   (SELECT count(*) FROM pages p WHERE p.run_id = r.id AND p.http_status BETWEEN 200 AND 299) AS ok,
                   (SELECT count(*) FROM pages p WHERE p.run_id = r.id AND p.http_status BETWEEN 300 AND 399) AS redir,
                   (SELECT count(*) FROM pages p WHERE p.run_id = r.id AND (p.http_status >= 400 OR p.http_status IS NULL)) AS err,
                   (SELECT s.score FROM score_snapshots s WHERE s.run_id = r.id ORDER BY s.id DESC LIMIT 1) AS score,
                   (SELECT jsonb_object_agg(sev, n) FROM (SELECT f.severity AS sev, count(DISTINCT f.id) AS n FROM findings fd
                        JOIN fixes f ON f.id = fd.fix_id WHERE fd.run_id = r.id GROUP BY f.severity) x) AS found
            FROM runs r WHERE r.site_id = $1 AND r.status = 'completed' AND NOT (r.options ? 'spot')
            ORDER BY r.id""", sid)
        for r in recs:
            found = r["found"] or {}
            yield _csv([[r["id"], r["finished_at"].date().isoformat() if r["finished_at"] else "", r["kind"], r["pages"],
                         r["ok"], r["redir"], r["err"], round(r["score"], 1) if r["score"] is not None else "",
                         found.get("critical", 0), found.get("high", 0), found.get("medium", 0), found.get("low", 0)]])
    elif name == "problems":
        yield _csv([["problem", "rule", "severity", "area", "page_type", "pages_affected", "status", "owner", "since",
                     "regressed", "example_url"]])
        recs = await pool.fetch(f"""
            SELECT f.title, f.rule, f.severity, f.dimension, t.name AS tpl, f.pages_affected, f.status, m.name AS owner,
                   r.finished_at AS since, f.regressed, f.example_url
            FROM fixes f LEFT JOIN templates t ON t.id = f.template_id LEFT JOIN members m ON m.id = f.owner_id
            LEFT JOIN runs r ON r.id = f.first_seen_run
            WHERE f.site_id = $1 AND f.status IN {OPEN}
            ORDER BY array_position(ARRAY['critical','high','medium','low'], f.severity), f.pages_affected DESC""", sid)
        for r in recs:
            yield _csv([[r["title"], r["rule"], r["severity"], r["dimension"], r["tpl"] or "", r["pages_affected"], r["status"],
                         r["owner"] or "", r["since"].date().isoformat() if r["since"] else "", "yes" if r["regressed"] else "no",
                         r["example_url"] or ""]])
    elif name == "segments":
        yield _csv([["segment", "pages", "ok_pages", "redirect_pages", "error_pages", "noindex_pages", "pages_with_problems", "check"]])
        rid = await pool.fetchval("""SELECT max(id) FROM runs WHERE site_id = $1 AND status = 'completed' AND NOT (options ? 'spot')
                                     AND EXISTS (SELECT 1 FROM pages p WHERE p.run_id = runs.id)""", sid)
        if rid is None:
            return
        recs = await pool.fetch(f"""
            WITH fc AS (SELECT DISTINCT fd.page_url FROM findings fd JOIN fixes x ON x.id = fd.fix_id
                        WHERE fd.run_id = $1 AND x.site_id = $2 AND x.status IN {OPEN})
            SELECT coalesce(p.facts->>'segment', '(none)') AS seg, count(*) AS pages,
                   count(*) FILTER (WHERE p.http_status BETWEEN 200 AND 299) AS ok,
                   count(*) FILTER (WHERE p.http_status BETWEEN 300 AND 399) AS redir,
                   count(*) FILTER (WHERE p.http_status >= 400 OR p.http_status IS NULL) AS err,
                   count(*) FILTER (WHERE (p.facts->>'noindex') IN ('1', 'true')) AS noindex,
                   count(fc.page_url) AS with_problems
            FROM pages p LEFT JOIN fc ON fc.page_url = p.url WHERE p.run_id = $1 GROUP BY 1 ORDER BY 2 DESC""", rid, sid)
        for r in recs:
            yield _csv([[r["seg"], r["pages"], r["ok"], r["redir"], r["err"], r["noindex"], r["with_problems"], rid]])
