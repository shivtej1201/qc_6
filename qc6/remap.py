"""Phase 2: keep issue history when a V5 check moves from a generic rule (PAGE_CHECK / LINK_CHECK) to a specific one.

A remapped finding knows the key its fix had before (`Legacy.key`, computed with the old formula) and whether the
mapping is one-to-one or splits one generic fix into one fix per address / page (`Legacy.kind`, fixed per mapping,
never decided from one run's data). Inside `analysis.apply()`'s transaction, before the normal upsert:

  one_to_one, the destination key doesn't exist, no other legacy fix maps to it  -> RENAME in place
      (same id, status, first_seen_run, owner, ticket fields, findings, events)
  split (kind), or the legacy fix maps to several destinations                    -> SUPERSEDE
  the destination key already exists                                              -> SUPERSEDE (collision)
  several legacy fixes map to one destination                                     -> SUPERSEDE all (merge)

A superseded fix keeps everything it had (findings, events, ticket fields) under status 'superseded' and points at
its successors; nothing of it is moved or merged into another fix, except on a collision, where the surviving fix
receives the legacy fix's ticket link, ticket key and owner only if its own are empty (recorded in `carried`).

Every change writes one `fix_remaps` row (what to restore) and one `fix_events` row (what people see), in the same
transaction as the change. A per-site advisory lock serialises apply() for a site, so two workers can't remap the
same fix twice; a crash rolls the whole apply back and the retry makes the same decisions (sorted, deterministic).
A second run finds nothing to do: renamed fixes no longer have the legacy key and superseded ones are skipped.

Group tickets (issue_tickets, one per issue type) are moved to the new issue type by `reconcile_tickets()` at the
end of close_run, only when nothing open is left under the old type. If the new type has no ticket, the ticket
moves; if it has only an unraised auto number (the ticket list numbers every type on sight) and the old ticket was
raised, the two swap keys; if the new type has a raised ticket of its own, nothing moves and a note is recorded.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

LOCK_NS = 0x5136      # advisory-lock namespace for per-site apply() serialisation ('Q6')
OPENISH = ("open", "in_progress", "fixed_pending_check")
_ADDR = re.compile(r"^(https?://|/)")
SEP = "@@"
CARRY = ("ticket_url", "ticket_key", "owner_id")


@dataclass(frozen=True)
class Legacy:
    key: str              # the fix_key this finding had under the generic rule
    kind: str             # 'one_to_one' | 'split'
    v5_code: str = ""


@dataclass
class Plan:
    renames: List[Tuple[Dict[str, Any], str, Dict[str, Any]]] = field(default_factory=list)   # (legacy row, new key, new values)
    supersede: List[Tuple[Dict[str, Any], str, List[str], Optional[str]]] = field(default_factory=list)  # (row, reason, dest keys, sole successor key)
    codes: Dict[str, str] = field(default_factory=dict)       # legacy key -> V5 code


async def lock_site(conn, site_id: int) -> None:
    await conn.execute("SELECT pg_advisory_xact_lock($1, $2)", LOCK_NS, int(site_id) & 0x7FFFFFFF)


async def plan_and_rename(conn, site_id: int, run_id: int, groups: Dict[str, Dict[str, Any]]) -> Optional[Plan]:
    """groups: apply()'s {new fix_key: {"item": Item, "rule": Rule, ...}}. Renames happen here (so the upsert that
    follows lands on the renamed row); supersessions are finished by finish() once successor ids exist."""
    legacy_of: Dict[str, Set[str]] = {}          # legacy key -> destination keys
    kind_of: Dict[str, str] = {}
    plan = Plan()
    for key in sorted(groups):
        for it in groups[key]["rows"]:
            lg = getattr(it, "legacy", None)
            if lg is None or lg.key == key:
                continue
            legacy_of.setdefault(lg.key, set()).add(key)
            kind_of[lg.key] = "split" if "split" in (kind_of.get(lg.key), lg.kind) else lg.kind
            plan.codes.setdefault(lg.key, lg.v5_code)
    if not legacy_of:
        return None
    rows = {r["fix_key"]: dict(r) for r in await conn.fetch(
        """SELECT id, fix_key, rule, scope, subject, severity, dimension, status, title, ticket_url, ticket_key, owner_id,
                  component, ticket_template
           FROM fixes WHERE site_id = $1 AND fix_key = ANY($2::text[]) AND status <> 'superseded'
           ORDER BY fix_key FOR UPDATE""", site_id, sorted(legacy_of))}
    if not rows:
        return plan
    dests = sorted({d for lk in rows for d in legacy_of[lk]})
    existing = {r["fix_key"] for r in await conn.fetch(
        "SELECT fix_key FROM fixes WHERE site_id = $1 AND fix_key = ANY($2::text[]) FOR UPDATE", site_id, dests)}
    into: Dict[str, List[str]] = {}               # destination -> existing legacy keys
    for lk in rows:
        for d in legacy_of[lk]:
            into.setdefault(d, []).append(lk)
    for lk in sorted(rows):
        row, ds = rows[lk], sorted(legacy_of[lk])
        if kind_of[lk] == "split" or len(ds) > 1:
            plan.supersede.append((row, "split", ds, None))
        elif len(into[ds[0]]) > 1:
            plan.supersede.append((row, "merge", ds, ds[0]))
        elif ds[0] in existing:
            plan.supersede.append((row, "collision", ds, ds[0]))
        else:
            it, rule = groups[ds[0]]["item"], groups[ds[0]]["rule"]
            new = {"rule": it.rule, "scope": rule.scope, "subject": it.subject, "severity": rule.severity,
                   "dimension": rule.dimension}
            await conn.execute("""UPDATE fixes SET fix_key = $2, rule = $3, scope = $4, subject = $5, severity = $6,
                                  dimension = $7, updated_at = now() WHERE id = $1""",
                               row["id"], ds[0], new["rule"], new["scope"], new["subject"], new["severity"], new["dimension"])
            plan.renames.append((row, ds[0], new))
    return plan


async def finish(conn, site_id: int, run_id: int, plan: Optional[Plan], ids: Dict[str, int]) -> Dict[str, int]:
    """Write the ledger and events for renames, and supersede what must be superseded (successor ids known now)."""
    if plan is None:
        return {}
    out = {"renamed": 0, "superseded": 0}
    for row, new_key, new in plan.renames:
        # the group-ticket key of the old issue type also depends on component / page type, which the upsert
        # that follows recomputes for the new rule: keep the old ones so reconcile_tickets can find its ticket
        rid = await _ledger(conn, site_id, run_id, row, "renamed", "one_to_one", plan.codes.get(row["fix_key"], ""),
                            new_key, new["rule"], [], {"old_component": row["component"] or "",
                                                       "old_ticket_template": row["ticket_template"] or ""})
        if rid:
            await conn.execute("INSERT INTO fix_events (fix_id, kind, run_id, detail) VALUES ($1,'remapped',$2,$3)",
                               row["id"], run_id, {"from_rule": row["rule"], "to_rule": new["rule"],
                                                   "v5_code": plan.codes.get(row["fix_key"], ""), "remap": rid})
            out["renamed"] += 1
    for row, reason, dest_keys, sole in plan.supersede:
        succ = [ids[k] for k in dest_keys if k in ids]
        sole_id = ids.get(sole) if sole else (succ[0] if len(succ) == 1 else None)
        carried: Dict[str, Any] = {}
        if reason == "collision" and sole_id:
            carried = await _carry(conn, row, sole_id)
        await conn.execute("UPDATE fixes SET status = 'superseded', superseded_by = $2, updated_at = now() WHERE id = $1",
                           row["id"], sole_id)
        rid = await _ledger(conn, site_id, run_id, row, "superseded", reason, plan.codes.get(row["fix_key"], ""),
                            "", "", succ, carried)
        if rid:
            await conn.execute("INSERT INTO fix_events (fix_id, kind, run_id, detail) VALUES ($1,'superseded',$2,$3)",
                               row["id"], run_id, {"reason": reason, "successors": succ, "from_status": row["status"],
                                                   "v5_code": plan.codes.get(row["fix_key"], ""), "remap": rid})
            for s in succ:          # the successors say where their history is
                await conn.execute("INSERT INTO fix_events (fix_id, kind, run_id, detail) VALUES ($1,'replaces',$2,$3)",
                                   s, run_id, {"fix": row["id"], "reason": reason, "rule": row["rule"],
                                               "status": row["status"], "carried": sorted(carried.get("fields", {}))})
            out["superseded"] += 1
    return out


async def _carry(conn, legacy: Dict[str, Any], dest_id: int) -> Dict[str, Any]:
    d = await conn.fetchrow("SELECT ticket_url, ticket_key, owner_id FROM fixes WHERE id = $1 FOR UPDATE", dest_id)
    fields = {k: legacy[k] for k in CARRY if legacy.get(k) is not None and d[k] is None}
    if fields:
        sets = ", ".join(f"{k} = ${i}" for i, k in enumerate(fields, start=2))
        await conn.execute(f"UPDATE fixes SET {sets} WHERE id = $1", dest_id, *fields.values())
    return {"fix_id": dest_id, "fields": fields} if fields else {"fix_id": dest_id}


async def _ledger(conn, site_id, run_id, row, kind, reason, code, new_key, new_rule, succ, carried) -> Optional[int]:
    return await conn.fetchval(
        """INSERT INTO fix_remaps (site_id, run_id, fix_id, kind, reason, v5_code, old_key, old_rule, old_scope, old_subject,
                                   old_severity, old_dimension, old_status, old_title, new_key, new_rule, successor_ids, carried)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18)
           ON CONFLICT (fix_id, old_key) WHERE rolled_back_at IS NULL DO NOTHING RETURNING id""",
        site_id, run_id, row["id"], kind, reason, code, row["fix_key"], row["rule"], row["scope"], row["subject"],
        row["severity"], row["dimension"], row["status"], row["title"], new_key, new_rule, succ, carried)


# ------------------------------------------------------------------ group tickets
def group_key(rule: str, subject: str, ticket_template: str = "", component: str = "", mode: str = "issue_type") -> str:
    """Python twin of internal_tickets.group_key_sql (kept equal by a test)."""
    base = rule if not subject or _ADDR.match(subject) else f"{rule}:{subject}"
    return f"{base}{SEP}{ticket_template}{SEP}{component}" if mode == "template_component" else base


async def reconcile_tickets(conn, site_id: int) -> List[Dict[str, Any]]:
    """Move a group ticket (QC-<id>, its raised reference) to the new issue type of renamed fixes, once nothing open
    is left under the old type and the new type has no ticket of its own. Idempotent; call at the end of close_run."""
    from qc6.internal_tickets import group_key_sql
    moves = []
    pending = await conn.fetch("""SELECT r.id, r.old_rule, r.old_subject, f.rule, f.subject, f.ticket_template, f.component, r.carried
                                  FROM fix_remaps r JOIN fixes f ON f.id = r.fix_id
                                  WHERE r.site_id = $1 AND r.kind = 'renamed' AND r.rolled_back_at IS NULL
                                    AND NOT (r.carried ? 'tickets_done') ORDER BY r.id""", site_id)
    for p in pending:
        notes, waiting = [], False
        was = p["carried"] or {}
        for mode in ("issue_type", "template_component"):
            old_g = group_key(p["old_rule"], p["old_subject"], was.get("old_ticket_template", p["ticket_template"]),
                              was.get("old_component", p["component"]), mode)
            new_g = group_key(p["rule"], p["subject"], p["ticket_template"], p["component"], mode)
            old_t = await conn.fetchrow("SELECT id, group_key, raised_ref, raised_at FROM issue_tickets WHERE site_id = $1 "
                                        "AND group_key = $2 FOR UPDATE",
                                        site_id, old_g)
            if old_t is None or old_g == new_g:
                continue
            still_open = await conn.fetchval(
                f"SELECT 1 FROM fixes f WHERE f.site_id = $1 AND {group_key_sql('f', mode)} = $2 "
                f"AND f.status = ANY($3::text[]) LIMIT 1", site_id, old_g, list(OPENISH))
            if still_open:
                waiting = True
                continue
            new_t = await conn.fetchrow("SELECT id, raised_ref, raised_at FROM issue_tickets WHERE site_id = $1 AND group_key = $2 "
                                        "FOR UPDATE", site_id, new_g)
            if new_t is None:
                await conn.execute("UPDATE issue_tickets SET group_key = $2 WHERE id = $1", old_t["id"], new_g)
                notes.append({"ticket": old_t["id"], "from": old_g, "to": new_g, "moved": True})
            elif new_t["raised_ref"] is None and new_t["raised_at"] is None and (old_t["raised_ref"] or old_t["raised_at"]):
                # the ticket list numbers every issue type on sight, so the new type usually has an unraised number
                # already: the raised ticket takes the new type and that number takes the old one (nothing deleted)
                await _swap(conn, old_t["id"], new_t["id"], old_g, new_g)
                notes.append({"ticket": old_t["id"], "from": old_g, "to": new_g, "moved": True, "swapped_with": new_t["id"]})
            else:
                notes.append({"ticket": old_t["id"], "from": old_g, "to": new_g, "moved": False,
                              "why": "new issue type already has a ticket" + (" that was raised" if new_t["raised_ref"] or new_t["raised_at"] else "")})
                continue
            moves.append(notes[-1])
        carried = dict(p["carried"] or {})
        if notes:
            carried["tickets"] = carried.get("tickets", []) + notes
        if not waiting:
            carried["tickets_done"] = True
        if carried != dict(p["carried"] or {}):
            await conn.execute("UPDATE fix_remaps SET carried = $2 WHERE id = $1", p["id"], carried)
    return moves


async def _swap(conn, a: int, b: int, a_key: str, b_key: str) -> None:
    """Ticket a (at a_key) and ticket b (at b_key) exchange group keys under UNIQUE (site_id, group_key)."""
    await conn.execute("UPDATE issue_tickets SET group_key = $2 WHERE id = $1", a, f"__swap__{a}")
    await conn.execute("UPDATE issue_tickets SET group_key = $2 WHERE id = $1", b, a_key)
    await conn.execute("UPDATE issue_tickets SET group_key = $2 WHERE id = $1", a, b_key)


# ------------------------------------------------------------------ rollback
async def rollback(pool, site_id: Optional[int] = None, apply: bool = False, skip_incompatible: bool = False) -> Dict[str, Any]:
    """Reverse remaps, newest first. Dry run unless apply=True. A record is refused when reversing it would be wrong:
    the fix changed identity again, another fix now holds the old key (collision), a superseded fix is no longer
    superseded, or a moved group ticket was changed since. With any refusal nothing is changed, unless
    skip_incompatible=True (then the compatible records are reversed and the refused ones reported).
    Activity since the remap (new findings, status changes, comments) is kept and reported, not refused."""
    report: Dict[str, Any] = {"apply": apply, "reversed": [], "refused": [], "site_id": site_id}
    async with pool.acquire() as conn:
        tx = conn.transaction()
        await tx.start()
        try:
            sites = [site_id] if site_id else [r["site_id"] for r in await conn.fetch(
                "SELECT DISTINCT site_id FROM fix_remaps WHERE rolled_back_at IS NULL ORDER BY 1")]
            for sid in sites:
                await lock_site(conn, sid)
                for r in await conn.fetch("SELECT * FROM fix_remaps WHERE site_id = $1 AND rolled_back_at IS NULL "
                                          "ORDER BY id DESC FOR UPDATE", sid):
                    why, after = await _reverse(conn, dict(r))
                    entry = {"remap": r["id"], "fix": r["fix_id"], "kind": r["kind"], "reason": r["reason"],
                             "old_rule": r["old_rule"], "new_rule": r["new_rule"], **after}
                    (report["refused"] if why else report["reversed"]).append({**entry, **({"why": why} if why else {})})
            ok = apply and (skip_incompatible or not report["refused"])
            report["applied"] = bool(ok)
            if ok:
                await tx.commit()
            else:
                await tx.rollback()
        except BaseException:
            await tx.rollback()
            raise
    return report


async def _reverse(conn, r: Dict[str, Any]) -> Tuple[Optional[str], Dict[str, Any]]:
    """Reverse one ledger row inside the caller's transaction (savepoint). Returns (refusal reason or None, facts)."""
    f = await conn.fetchrow("SELECT id, site_id, fix_key, rule, status, superseded_by FROM fixes WHERE id = $1 FOR UPDATE", r["fix_id"])
    if f is None:
        return "the fix no longer exists", {}
    after = {"findings_since": await conn.fetchval(
        "SELECT count(*) FROM findings WHERE fix_id = $1 AND run_id > coalesce($2, 0)", r["fix_id"], r["run_id"]),
             "status_now": f["status"]}
    sp = conn.transaction()
    await sp.start()
    try:
        if r["kind"] == "renamed":
            if f["fix_key"] != r["new_key"] or f["rule"] != r["new_rule"]:
                raise _Refuse("the fix changed identity again after this remap")
            if f["status"] == "superseded":
                raise _Refuse("the fix was superseded after this remap")
            other = await conn.fetchval("SELECT id FROM fixes WHERE site_id = $1 AND fix_key = $2 AND id <> $3",
                                        f["site_id"], r["old_key"], f["id"])
            if other:
                raise _Refuse(f"another fix (#{other}) now has the old key")
            for t in reversed((r["carried"] or {}).get("tickets", [])):
                if not t.get("moved"):
                    continue
                cur = await conn.fetchval("SELECT group_key FROM issue_tickets WHERE id = $1 FOR UPDATE", t["ticket"])
                if cur != t["to"]:
                    raise _Refuse(f"group ticket #{t['ticket']} changed since it was moved")
                holder = await conn.fetchval("SELECT id FROM issue_tickets WHERE site_id = $1 AND group_key = $2 FOR UPDATE",
                                             f["site_id"], t["from"])
                if t.get("swapped_with"):
                    if holder != t["swapped_with"]:
                        raise _Refuse(f"ticket #{t['swapped_with']} changed since it swapped places with ticket #{t['ticket']}")
                    await _swap(conn, t["ticket"], holder, t["to"], t["from"])
                    continue
                if holder:
                    raise _Refuse(f"the old issue type already has another ticket (ticket #{t['ticket']} can't move back)")
                await conn.execute("UPDATE issue_tickets SET group_key = $2 WHERE id = $1", t["ticket"], t["from"])
            await conn.execute("""UPDATE fixes SET fix_key = $2, rule = $3, scope = $4, subject = $5, severity = $6,
                                  dimension = $7, title = $8, updated_at = now() WHERE id = $1""",
                               f["id"], r["old_key"], r["old_rule"], r["old_scope"], r["old_subject"], r["old_severity"],
                               r["old_dimension"], r["old_title"])
        else:
            if f["status"] != "superseded":
                raise _Refuse(f"the fix is no longer superseded (status {f['status']})")
            other = await conn.fetchval("SELECT id FROM fixes WHERE site_id = $1 AND fix_key = $2 AND id <> $3",
                                        f["site_id"], r["old_key"], f["id"])
            if other:
                raise _Refuse(f"another fix (#{other}) now has the old key")
            await conn.execute("UPDATE fixes SET status = $2, superseded_by = NULL, updated_at = now() WHERE id = $1",
                               f["id"], r["old_status"])
            carried = r["carried"] or {}
            kept = {}
            for k, v in (carried.get("fields") or {}).items():          # undo copies only where still untouched
                done = await conn.fetchval(f"UPDATE fixes SET {k} = NULL WHERE id = $1 AND {k} IS NOT DISTINCT FROM $2 RETURNING id",
                                           carried["fix_id"], v)
                if not done:
                    kept[k] = "changed since; left as it is"
            if kept:
                after["kept_on_surviving_fix"] = kept
        await conn.execute("UPDATE fix_remaps SET rolled_back_at = now() WHERE id = $1", r["id"])
        await conn.execute("INSERT INTO fix_events (fix_id, kind, detail) VALUES ($1, 'remap_reversed', $2)",
                           f["id"], {"remap": r["id"], "kind": r["kind"]})
        await sp.commit()
        return None, after
    except _Refuse as e:
        await sp.rollback()
        return str(e), after
    except BaseException:
        await sp.rollback()
        raise


class _Refuse(Exception):
    pass
