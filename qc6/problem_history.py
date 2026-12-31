"""Problem history across checks, for the Excel reports: which problems are new in this check, which were already
there before and are still not resolved, which came back after being fixed, and which were fixed, with each
problem's age, how many checks it was found in, its pages then and now, and its type.

Facts only, all read from what each check recorded:
- A problem is "found in a check" when that check has findings for it (or its page count record, Phase 3.4).
- The previous check is the one the rest of QC compares with (qc6.inventory.previous_check: the last completed,
  whole-site check of the same site). A spot check is compared with nothing, so everything in it is listed as found
  in this check, without a comparison.
- "Fixed in this check" only when this check recorded the fix as confirmed (lifecycle event 'verified'). A problem of
  the previous check that this check didn't confirm as fixed (it wasn't checked again, someone set it to won't fix,
  it was replaced by more specific problems) is "Not found in this check", with its status now: never called fixed
  without the evidence.
- Age is counted in days from the first check that found it to this check (check times, UTC). Nothing is projected.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

NEW = "New in this check"
STILL = "Still open from before"
BACK = "Came back after a fix"
FIXED = "Fixed in this check"
GONE = "Not found in this check"
ONLY = "Found in this check (no comparison)"
ORDER = (STILL, BACK, NEW, ONLY, FIXED, GONE)
OPEN_KINDS = (STILL, BACK, NEW, ONLY)
SEVERITIES = ("critical", "high", "medium", "low")
AGE_BANDS: Tuple[Tuple[str, int, Optional[int]], ...] = (
    ("0-7 days", 0, 7), ("8-30 days", 8, 30), ("31-90 days", 31, 90), ("91-180 days", 91, 180), ("Over 180 days", 181, None))

HEADER = ["Problem no.", "Severity", "Problem", "Type", "Rule", "Compared with the previous check", "Status now",
          "First found", "Age (days)", "Checks found in", "Checks in a row", "Pages in previous check", "Pages now",
          "Change in pages", "Trend", "Owner", "Ticket"]
WIDTHS = [12, 10, 60, 14, 26, 30, 18, 20, 11, 12, 12, 14, 11, 12, 12, 18, 22]
SUMMARY_HEADER = ["Measure", "Group", "Critical", "High", "Medium", "Low", "All problems", "Page x problem pairs now",
                  "Page x problem pairs in previous check"]
SUMMARY_WIDTHS = [30, 36, 10, 10, 10, 10, 13, 16, 18]


async def _runs(pool, site_id: int, run_id: int) -> List[Tuple[int, Optional[datetime]]]:
    """This check and the completed whole-site checks of the site before it, oldest first, with their times."""
    rows = await pool.fetch(
        """SELECT id, coalesce(finished_at, started_at) AS at FROM runs
           WHERE site_id = $1 AND (id = $2 OR (id < $2 AND status = 'completed' AND NOT (options ? 'spot')))
           ORDER BY id""", site_id, run_id)
    return [(r["id"], r["at"]) for r in rows]


async def _found(pool, run_ids: Sequence[int], fix_ids: Optional[Sequence[int]] = None) -> Dict[Tuple[int, int], int]:
    """(run, fix) -> pages, for each problem found in each of these checks: the check's page count record where it
    has them (Phase 3.4), else its distinct finding pages (older checks)."""
    if not run_ids:
        return {}
    cond, args = ("AND fix_id = ANY($2::bigint[])", [list(fix_ids)]) if fix_ids is not None else ("", [])
    out: Dict[Tuple[int, int], int] = {}
    with_counts = {r["run_id"] for r in await pool.fetch(
        "SELECT DISTINCT run_id FROM fix_counts WHERE run_id = ANY($1::bigint[])", list(run_ids))}
    if with_counts:
        for r in await pool.fetch(f"""SELECT run_id, fix_id, pages_counted FROM fix_counts
                                      WHERE run_id = ANY($1::bigint[]) {cond}""", list(with_counts), *args):
            out[(r["run_id"], r["fix_id"])] = int(r["pages_counted"] or 0)
    rest = [i for i in run_ids if i not in with_counts]
    if rest:
        for r in await pool.fetch(f"""SELECT run_id, fix_id, count(DISTINCT page_url) AS n FROM findings
                                      WHERE run_id = ANY($1::bigint[]) {cond} GROUP BY run_id, fix_id""", rest, *args):
            out[(r["run_id"], r["fix_id"])] = int(r["n"])
    return out


def _trend(before: Optional[int], now: Optional[int]) -> str:
    if before is None or now is None:
        return ""
    return "Growing" if now > before else "Shrinking" if now < before else "Same"


def _band(days: Optional[int]) -> Optional[str]:
    if days is None:
        return None
    for name, lo, hi in AGE_BANDS:
        if days >= lo and (hi is None or days <= hi):
            return name
    return None


async def history(pool, site: Dict[str, Any], run_id: int) -> Dict[str, Any]:
    """{"previous": run id or None, "previous_at", "rows": [HEADER rows], "summary": [SUMMARY_HEADER rows],
    "counts": {kind: problems}}. Rows are ordered: still open from before (oldest first), came back, new, fixed,
    not found; by severity, then age and pages within each."""
    from qc6.inventory import previous_check
    prev = await previous_check(pool, site["id"], run_id)
    runs = await _runs(pool, site["id"], run_id)
    at = dict(runs)
    order = [i for i, _ in runs]
    now_found = await _found(pool, [run_id])
    prev_found = await _found(pool, [prev]) if prev else {}
    ids = sorted({f for _, f in now_found} | {f for _, f in prev_found})
    if not ids:
        return {"previous": prev, "previous_at": at.get(prev), "rows": [], "summary": _summary([], prev), "counts": {}}
    found = await _found(pool, order, ids)                  # every check of the site, for these problems only
    by_fix: Dict[int, List[int]] = {}
    for (r, f), _ in found.items():
        by_fix.setdefault(f, []).append(r)
    meta = {r["id"]: r for r in await pool.fetch(
        """SELECT f.id, f.rule, f.severity, f.dimension, f.status, f.first_seen_run, f.ticket_key, f.ticket_url,
                  coalesce(fc.title, fp.title, f.title) AS title, m.name AS owner, fr.at AS first_seen_at
           FROM fixes f
           LEFT JOIN fix_counts fc ON fc.run_id = $2 AND fc.fix_id = f.id
           LEFT JOIN fix_counts fp ON fp.run_id = $3 AND fp.fix_id = f.id
           LEFT JOIN members m ON m.id = f.owner_id
           LEFT JOIN LATERAL (SELECT coalesce(finished_at, started_at) AS at FROM runs WHERE id = f.first_seen_run) fr ON true
           WHERE f.id = ANY($1::bigint[])""", ids, run_id, prev)}
    verified = {r["fix_id"] for r in await pool.fetch(
        "SELECT DISTINCT fix_id FROM fix_events WHERE run_id = $1 AND kind = 'verified' AND fix_id = ANY($2::bigint[])", run_id, ids)}
    this_at = at.get(run_id)
    rows: List[List[Any]] = []
    for fid in ids:
        m = meta.get(fid)
        if m is None:
            continue
        seen = sorted(by_fix.get(fid, []), key=order.index)
        in_now, in_prev = (run_id, fid) in now_found, prev is not None and (prev, fid) in prev_found
        if prev is None:
            kind = ONLY
        elif in_now and in_prev:
            kind = STILL
        elif in_now:
            kind = BACK if any(order.index(r) < order.index(prev) for r in seen) else NEW
        else:
            kind = FIXED if fid in verified else GONE
        firsts = [at[r] for r in seen if at.get(r)] + ([m["first_seen_at"]] if m["first_seen_at"] else [])
        first = min(firsts) if firsts else None
        last = this_at if in_now else (at.get(seen[-1]) if seen else None)
        age = (last - first).days if first and last else None
        streak = 0
        for r in reversed(order[:order.index(run_id) + 1] if in_now else order[:order.index(prev) + 1]):
            if r in seen:
                streak += 1
            else:
                break
        before = prev_found.get((prev, fid)) if prev else None
        if prev is not None and before is None:
            before = 0
        nowp = now_found.get((run_id, fid), 0)
        change = (nowp - before) if before is not None else None
        rows.append([fid, m["severity"].title(), m["title"], (m["dimension"] or "").title(), m["rule"], kind,
                     (m["status"] or "").replace("_", " "), first, age, len(seen), streak,
                     "" if before is None else before, nowp, "" if change is None else change,
                     _trend(before, nowp) if prev is not None and in_now and in_prev else "",
                     m["owner"] or "", m["ticket_key"] or m["ticket_url"] or ""])
    sev_rank = {s.title(): i for i, s in enumerate(SEVERITIES)}
    rows.sort(key=lambda x: (ORDER.index(x[5]), sev_rank.get(x[1], 9), -(x[8] or 0), -(x[12] or 0), x[0]))
    counts: Dict[str, int] = {}
    for r in rows:
        counts[r[5]] = counts.get(r[5], 0) + 1
    return {"previous": prev, "previous_at": at.get(prev), "rows": rows, "summary": _summary(rows, prev), "counts": counts}


def _summary(rows: List[List[Any]], prev: Optional[int]) -> List[List[Any]]:
    """One pivot: problems per severity, with pages now and in the previous check, by comparison with the previous
    check, by age of the problems still open, and by type."""
    def tally(group_rows: List[List[Any]]) -> List[Any]:
        sev = [sum(1 for r in group_rows if r[1].lower() == s) for s in SEVERITIES]
        before = sum(r[11] for r in group_rows if r[11] != "") if prev else ""     # blank only with nothing to compare
        return sev + [len(group_rows), sum(r[12] or 0 for r in group_rows), before]
    out: List[List[Any]] = []
    label = f"Compared with check #{prev}" if prev else "No earlier check to compare with"
    for kind in ORDER:
        g = [r for r in rows if r[5] == kind]
        if g or (prev and kind != ONLY) or (not prev and kind == ONLY):
            out.append([label, kind] + tally(g))
    open_rows = [r for r in rows if r[5] in OPEN_KINDS]
    out.append([label, "All problems open now"] + tally(open_rows))
    for name, _, _ in AGE_BANDS:
        out.append(["Age of problems open now", name] + tally([r for r in open_rows if _band(r[8]) == name]))
    unknown = [r for r in open_rows if r[8] is None]
    if unknown:
        out.append(["Age of problems open now", "Age not recorded"] + tally(unknown))
    for t in sorted({r[3] for r in rows}):
        g = [r for r in open_rows if r[3] == t]
        if g:
            out.append(["Open problems by type", t or "Other"] + tally(g))
    for t in sorted({r[3] for r in rows}):
        g = [r for r in rows if r[3] == t and r[5] == FIXED]
        if g:
            out.append(["Fixed in this check by type", t or "Other"] + tally(g))
    return out


def headline(h: Dict[str, Any]) -> str:
    """One line for a summary sheet: 'Compared with check #12: 5 new, 40 still open from before, 2 came back,
    9 fixed'."""
    c = h.get("counts") or {}
    if not h.get("previous"):
        return f"No earlier check to compare with: {c.get(ONLY, 0):,} problems found in this check"
    return (f"Compared with check #{h['previous']}: {c.get(NEW, 0):,} new, {c.get(STILL, 0):,} still open from before, "
            f"{c.get(BACK, 0):,} came back, {c.get(FIXED, 0):,} fixed, {c.get(GONE, 0):,} not found in this check")
