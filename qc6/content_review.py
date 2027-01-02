"""A person's review of content findings (migration 038): state, approved correction, owner, note and fix date,
with every move in content_review_history. Moves follow qc6.content_report.TRANSITIONS; revalidation (fixed ->
revalidated, or -> reopened) is made only from a check's evidence (qc6.content_report.revalidate), never by hand.
Nothing here changes the website."""
from __future__ import annotations

import datetime as _dt
from typing import Any, Dict, Iterable, List, Optional

from qc6 import content_report as CR

FIELDS = ("state", "approved_correction", "owner", "note", "fix_date", "rule", "page_url", "original", "suggestion",
          "found_run", "revalidated_run", "revalidation", "decided_at")
BY_HAND = set(CR.STATES) - {"revalidated"}


class ReviewError(ValueError):
    pass


async def for_site(pool, site_id: int) -> Dict[str, Dict[str, Any]]:
    rows = await pool.fetch("SELECT * FROM content_reviews WHERE site_id = $1", site_id)
    out = {}
    for r in rows:
        d = {k: r[k] for k in FIELDS}
        d["fix_date"] = d["fix_date"].isoformat() if d["fix_date"] else ""
        d["decided_at"] = d["decided_at"].isoformat() if d["decided_at"] else ""
        out[r["issue_key"]] = d
    return out


async def history(pool, site_id: int, issue_key: str) -> List[Dict[str, Any]]:
    rows = await pool.fetch("""SELECT h.from_state, h.to_state, h.run_id, h.note, h.at, m.email AS by
                               FROM content_review_history h JOIN content_reviews r ON r.id = h.review_id
                               LEFT JOIN members m ON m.id = h.by_member
                               WHERE r.site_id = $1 AND r.issue_key = $2 ORDER BY h.at, h.id""", site_id, issue_key)
    return [{**dict(r), "at": r["at"].isoformat()} for r in rows]


def _date(v: Optional[str]) -> Optional[_dt.date]:
    if not v:
        return None
    try:
        return _dt.date.fromisoformat(v[:10])
    except ValueError:
        raise ReviewError("fix_date must be a date (YYYY-MM-DD)")


async def decide(pool, site_id: int, member_id: int, items: Iterable[Dict[str, Any]], state: str,
                 approved_correction: Optional[str] = None, owner: Optional[str] = None, note: Optional[str] = None,
                 fix_date: Optional[str] = None, run_id: Optional[int] = None) -> Dict[str, Any]:
    """Move findings (dicts from the issue list: id, url, rule, orig, sugg) to `state`. A move the lifecycle doesn't
    allow is refused for that finding (listed in 'refused'), the others go ahead; all in one transaction."""
    if state not in BY_HAND:
        raise ReviewError("state must be one of: " + ", ".join(s for s in CR.STATES if s in BY_HAND) +
                          " (revalidated is set only by a later check)")
    fd = _date(fix_date) if fix_date is not None else None
    if state == "fixed" and fix_date is None:
        fd = _dt.date.today()
    done, refused = [], []
    async with pool.acquire() as conn:
        async with conn.transaction():
            for it in items:
                key = it["id"]
                cur = await conn.fetchrow("SELECT id, state FROM content_reviews WHERE site_id = $1 AND issue_key = $2",
                                          site_id, key)
                frm = cur["state"] if cur else "detected"
                if state != frm and state not in CR.TRANSITIONS.get(frm, set()):
                    refused.append({"id": key, "from": frm, "to": state,
                                    "why": f"{CR.STATE_LABEL[frm]} can't move to {CR.STATE_LABEL[state]}"})
                    continue
                rid = await conn.fetchval(
                    """INSERT INTO content_reviews (site_id, issue_key, state, rule, page_url, original, suggestion,
                                                    approved_correction, owner, note, fix_date, found_run, decided_by)
                       VALUES ($1, $2, $3, $4, $5, $6, $7, coalesce($8, ''), coalesce($9, ''), coalesce($10, ''), $11, $12, $13)
                       ON CONFLICT (site_id, issue_key) DO UPDATE SET state = EXCLUDED.state,
                           approved_correction = coalesce($8, content_reviews.approved_correction),
                           owner = coalesce($9, content_reviews.owner), note = coalesce($10, content_reviews.note),
                           fix_date = CASE WHEN $14 THEN EXCLUDED.fix_date ELSE content_reviews.fix_date END,
                           decided_by = EXCLUDED.decided_by, decided_at = now()
                       RETURNING id""",
                    site_id, key, state, (it.get("rule") or "")[:60], (it.get("url") or "")[:2100],
                    (it.get("orig") or "")[:600], (it.get("sugg") or "")[:600],
                    None if approved_correction is None else approved_correction[:600],
                    None if owner is None else owner[:120], None if note is None else note[:2000], fd, run_id,
                    member_id, fix_date is not None or state == "fixed")
                if state != frm or note:
                    await conn.execute("""INSERT INTO content_review_history (review_id, from_state, to_state, run_id,
                                                                              note, by_member)
                                          VALUES ($1, $2, $3, $4, $5, $6)""", rid, frm, state, run_id,
                                       (note or "")[:2000], member_id)
                done.append(key)
    return {"state": state, "changed": done, "refused": refused}


async def apply_revalidation(pool, site_id: int, run_id: int, results: Dict[str, tuple]) -> Dict[str, int]:
    """Record a check's revalidation: the result text on every reviewed finding it speaks about, and the moves its
    evidence supports (fixed -> revalidated, fixed / revalidated -> reopened)."""
    moved = {"revalidated": 0, "reopened": 0, "noted": 0}
    async with pool.acquire() as conn:
        async with conn.transaction():
            for key, (text, to) in results.items():
                cur = await conn.fetchrow("SELECT id, state FROM content_reviews WHERE site_id = $1 AND issue_key = $2",
                                          site_id, key)
                if cur is None:
                    continue
                frm = cur["state"]
                ok = to is not None and to != frm and to in CR.TRANSITIONS.get(frm, set()) | (
                    {"revalidated"} if frm in ("fixed", "approved", "reopened") else set())
                if ok:
                    await conn.execute("""UPDATE content_reviews SET state = $2, revalidation = $3, revalidated_run = $4,
                                          decided_at = now() WHERE id = $1""", cur["id"], to, text[:300], run_id)
                    await conn.execute("""INSERT INTO content_review_history (review_id, from_state, to_state, run_id, note)
                                          VALUES ($1, $2, $3, $4, $5)""", cur["id"], frm, to, run_id, text[:2000])
                    moved[to] += 1
                else:
                    await conn.execute("UPDATE content_reviews SET revalidation = $2, revalidated_run = $3 WHERE id = $1",
                                       cur["id"], text[:300], run_id)
                    moved["noted"] += 1
    return moved
