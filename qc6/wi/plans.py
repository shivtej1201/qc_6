"""Remediation planning fields for a fix (WI_0B: the reference remediation plan and sprint roadmap): priority (P0-P3
or hygiene), owner team, sprint, effort and verification gate. Stored in wi_plans, one row per fix, apart from the
fixes table: a fix's identity, status, severity and score impact are not touched. Set by people; nothing here is
computed from findings, so no missing component becomes P0 by itself.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from qc6.wi.components import PRIORITIES

EFFORTS = ("easy", "medium", "hard")
FIELDS = ("priority", "owner_team", "sprint", "effort", "verification_gate")


class PlanError(ValueError):
    pass


def clean(body: Dict[str, Any]) -> Dict[str, Optional[str]]:
    out: Dict[str, Optional[str]] = {}
    for k in FIELDS:
        if k not in body:
            continue
        v = body[k]
        v = None if v is None else " ".join(str(v).split())
        if v == "":
            v = None
        if k == "priority" and v is not None and v not in PRIORITIES:
            raise PlanError(f"Priority is one of {', '.join(PRIORITIES)}.")
        if k == "effort" and v is not None and v not in EFFORTS:
            raise PlanError("Effort is easy, medium or hard.")
        limit = {"owner_team": 60, "sprint": 40, "verification_gate": 300}.get(k, 20)
        if v is not None and len(v) > limit:
            raise PlanError(f"{k.replace('_', ' ').capitalize()} is up to {limit} characters.")
        out[k] = v
    if not out:
        raise PlanError(f"Send at least one of: {', '.join(FIELDS)}.")
    return out


async def get(pool, fix_id: int) -> Dict[str, Any]:
    row = await pool.fetchrow("SELECT * FROM wi_plans WHERE fix_id = $1", fix_id)
    base = {k: None for k in FIELDS}
    if not row:
        return {**base, "fix_id": fix_id, "updated_at": None, "updated_by": None}
    return {**base, **{k: row[k] for k in FIELDS}, "fix_id": fix_id, "updated_at": row["updated_at"],
            "updated_by": row["updated_by"]}


async def put(pool, fix_id: int, values: Dict[str, Optional[str]], member_id: Optional[int]) -> Dict[str, Any]:
    cols = list(values)
    sets = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols)
    await pool.execute(
        f"""INSERT INTO wi_plans (fix_id, {', '.join(cols)}, updated_by) VALUES ($1, {', '.join(f'${i + 2}' for i in range(len(cols)))}, ${len(cols) + 2})
            ON CONFLICT (fix_id) DO UPDATE SET {sets}, updated_by = EXCLUDED.updated_by, updated_at = now()""",
        fix_id, *[values[c] for c in cols], member_id)
    return await get(pool, fix_id)
