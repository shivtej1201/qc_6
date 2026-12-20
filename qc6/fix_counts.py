"""Phase 3.4: count evidence per fix per check (migration 032, table fix_counts) and the one rule every in-scope output
uses to read it (docs/implementation/PHASE_3_4_FIX_COUNTS_SCOPE.md, sections 2, 5 and 13).

* A check that started before migration 032 was applied (runs.started_at < schema_migrations.applied_at, compared in
  SQL, no rounding) is **pre-3.4**: it has no records. Outputs keep the number they showed before, labelled
  "Count method not recorded", and the API's `counts` is null. That number is never presented as count evidence.
* Every other check is **3.4 onwards**: outputs read only its own record. A missing record for a fix that has findings
  in (or was last seen by) that check is a data-integrity error (FixCountsMissing -> HTTP 500 FIX_COUNTS_MISSING). There
  is no fallback to fixes.pages_affected or to the example-row count. A check with no fixes has no records, and that is
  fine. A check that never started has no fixes.

* A fix whose last check was **deleted** (fixes.last_seen_run set to NULL by the foreign key; its records cascaded) has
  no check left. Whether that check was pre-3.4 or 3.4 onwards can no longer be known, so it is neither: outputs keep
  fixes.pages_affected and label it "Count method unavailable (check deleted)"; the API's `counts` is null and its
  `counts_status` is "check_deleted" (Phase 3.4.1, docs/implementation/PHASE_3_4_1_DELETED_CHECK_LABEL_SCOPE.md).

Outputs that use this module: the Problems screen and fix API, Insights, the current-check and past-check executive
report, and the Excel export of a check (and the CSV / ZIP / workbook that share its problem rows).
"""
from typing import Any, Dict, Iterable, List, Optional, Tuple

NOT_RECORDED = "Count method not recorded"
CHECK_DELETED = "Count method unavailable (check deleted)"
MIGRATION = "032_fix_counts.sql"

LEGACY = None          # lookup() value for a pre-3.4 check: no record, and none expected


class _Deleted:
    """lookup() value for a fix whose last check was deleted (Phase 3.4.1). Not a record: never indexed."""
    __slots__ = ()

    def __repr__(self) -> str:
        return "DELETED"


DELETED = _Deleted()

STATUS_RECORDED, STATUS_NOT_RECORDED, STATUS_CHECK_DELETED = "recorded", "not_recorded", "check_deleted"


def status(rec: Any) -> str:
    """The API's counts_status for a lookup() value."""
    if rec is DELETED:
        return STATUS_CHECK_DELETED
    return STATUS_NOT_RECORDED if rec is None else STATUS_RECORDED


def public(rec: Any) -> Optional[Dict[str, Any]]:
    """The API's counts for a lookup() value: the record, or null (pre-3.4, or check deleted)."""
    return rec if isinstance(rec, dict) else None


def of(d: Dict[str, Any]) -> Any:
    """What the renderers take from an output row that carries `counts` and `counts_status`: the record, or the status."""
    c = d.get("counts")
    return c if isinstance(c, dict) else d.get("counts_status")


def unrecorded_label(rec: Any) -> str:
    """The label for a number that has no record: pre-3.4, or its check was deleted."""
    return CHECK_DELETED if rec is DELETED or rec == STATUS_CHECK_DELETED else NOT_RECORDED

_SQL = """
    SELECT p.run_id, p.fix_id,
           coalesce(r.started_at < (SELECT applied_at FROM schema_migrations WHERE version = $3), false) AS legacy,
           fc.pages_checked, fc.pages_found, fc.pages_counted, fc.count_method, fc.projection_template_id,
           fc.projection_template_name, fc.projection_template_pages, fc.examples_stored, fc.fix_key,
           (fc.run_id IS NOT NULL) AS has_record
    FROM unnest($1::bigint[], $2::bigint[]) AS p(run_id, fix_id)
    LEFT JOIN runs r ON r.id = p.run_id
    LEFT JOIN fix_counts fc ON fc.run_id = p.run_id AND fc.fix_id = p.fix_id"""


class FixCountsMissing(Exception):
    """A check from 3.4 onwards has a fix without its count record: never substitute another number."""

    def __init__(self, run_id: int, fix_ids: List[int]):
        self.run_id = run_id
        self.fix_ids = sorted(fix_ids)
        super().__init__(f"Check #{run_id} has no count record for fix(es) {', '.join(f'#{i}' for i in self.fix_ids)}. "
                         "This is a data-integrity error: no number is shown in place of the stored count.")


async def is_legacy_check(db, run_id: Optional[int]) -> bool:
    """True when the check started before migration 032 was applied (database timestamps, compared in SQL)."""
    if run_id is None:
        return False
    return bool(await db.fetchval(
        """SELECT coalesce(r.started_at < (SELECT applied_at FROM schema_migrations WHERE version = $2), false)
           FROM runs r WHERE r.id = $1""", run_id, MIGRATION))


async def lookup(db, pairs: Iterable[Tuple[Optional[int], int]]) -> Dict[Tuple[Optional[int], int], Any]:
    """(check id, fix id) -> the record (a dict), LEGACY (None) for a pre-3.4 check, or DELETED for a pair whose check id
    is None (the fix's check was deleted: fixes.last_seen_run is set to NULL and the record cascaded with it; there is
    no check left, so it is neither pre-3.4 nor a missing record). Raises FixCountsMissing when an existing check from
    3.4 onwards has no record for one of these fixes."""
    pairs = list(dict.fromkeys(pairs))
    out: Dict[Tuple[Optional[int], int], Any] = {p: DELETED for p in pairs if p[0] is None}
    pairs = [p for p in pairs if p[0] is not None]
    if not pairs:
        return out
    rows = await db.fetch(_SQL, [r for r, _ in pairs], [f for _, f in pairs], MIGRATION)
    missing: Dict[int, List[int]] = {}
    for r in rows:
        key = (r["run_id"], r["fix_id"])
        if r["has_record"] and not r["legacy"]:
            out[key] = record(r)
        elif r["legacy"]:
            out[key] = LEGACY                     # pre-3.4 (a partial record from a check that straddled the upgrade
                                                  # is ignored: that check is pre-3.4 by the approved rule)
        else:
            missing.setdefault(r["run_id"], []).append(r["fix_id"])
    if missing:
        run_id = min(missing)
        raise FixCountsMissing(run_id, missing[run_id])
    return out


def record(r) -> Dict[str, Any]:
    """The API shape of one record: the complete count evidence (owner condition 1)."""
    proj = None
    if r["count_method"] == "projected":
        proj = {"template_id": r["projection_template_id"], "template_name": r["projection_template_name"],
                "template_pages": r["projection_template_pages"]}
    return {"run_id": r["run_id"], "pages_checked": r["pages_checked"], "pages_found": r["pages_found"],
            "pages_counted": r["pages_counted"], "count_method": r["count_method"], "projection": proj,
            "examples_stored": r["examples_stored"]}


def _n(v: Any) -> str:
    return f"{int(v):,}"


def text(rec: Any, legacy_value: Any = None) -> str:
    """The full wording (D3). rec None = pre-3.4: the legacy number with 'Count method not recorded'; rec DELETED (or
    the status "check_deleted"): the number with 'Count method unavailable (check deleted)'."""
    if not isinstance(rec, dict):
        return f"{_n(legacy_value or 0)} page{'' if legacy_value == 1 else 's'} · {unrecorded_label(rec)}"
    found, checked, counted = rec["pages_found"], rec["pages_checked"], rec["pages_counted"]
    of = f" of {_n(checked)} page{'' if checked == 1 else 's'} checked" if checked is not None and found <= checked else \
        f" page{'' if found == 1 else 's'}"
    out = f"Found on {_n(found)}{of}"
    if rec["count_method"] == "projected":
        p = rec["projection"] or {}
        out += (f" · counted as {_n(counted)} pages (all pages of the {p.get('template_name') or 'matching'} template)")
    elif counted != found:
        out += f" · counted as {_n(counted)} page{'' if counted == 1 else 's'}"
    if rec["examples_stored"] < found:
        out += f" · {_n(rec['examples_stored'])} example page{'' if rec['examples_stored'] == 1 else 's'} listed"
    return out


def short(rec: Any, legacy_value: Any = None) -> str:
    """The table form: '5,000 · projected from 3 of 4' / '1,240 · measured' / '1,240 · Count method not recorded' /
    '1,240 · Count method unavailable (check deleted)'."""
    if not isinstance(rec, dict):
        return f"{_n(legacy_value or 0)} · {unrecorded_label(rec)}"
    if rec["count_method"] == "projected":
        chk = rec["pages_checked"]
        return f"{_n(rec['pages_counted'])} · projected from {_n(rec['pages_found'])}" + (f" of {_n(chk)}" if chk is not None else "")
    return f"{_n(rec['pages_counted'])} · measured"


def method(rec: Any) -> str:
    """The Excel 'Count Method' cell (and the method word under a number)."""
    if not isinstance(rec, dict):
        return unrecorded_label(rec)
    if rec["count_method"] == "projected":
        p = rec["projection"] or {}
        return f"Projected (all pages of the {p.get('template_name') or 'matching'} template)"
    return "Measured"
