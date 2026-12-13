"""Phase 2 historical identity: V5 checks moving from PAGE_CHECK / LINK_CHECK to specific rules (PostgreSQL).

The destinations here are existing rules standing in for the Phase 2 ones; the mechanism doesn't depend on which rule.
"""
import asyncio
import os
import urllib.parse

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import remap, services  # noqa: E402
from qc6.domain import fixes as fx  # noqa: E402
from qc6.domain import rules as R  # noqa: E402
from qc6.internal_tickets import group_key_sql  # noqa: E402
from qc6.workers import analysis  # noqa: E402
from qc6.workers.analysis import Item, close_run  # noqa: E402

BASE = "https://www.example.com"
P1, P2, P3 = f"{BASE}/a/one", f"{BASE}/a/two", f"{BASE}/a/three"
IMG, IMG2, IMG3 = f"{BASE}/i/x.png", f"{BASE}/i/y.png", f"{BASE}/i/z.png"
T1, T2 = f"{BASE}/gone-1", f"{BASE}/gone-2"


# ------------------------------------------------------------------ helpers
async def _site(pool, name):
    ws = await services.create_workspace(pool, name, f"{name.lower()}@remap.test", name)
    sid = await services.create_site(pool, ws["workspace_id"], name, BASE, {})
    tid = await pool.fetchval("INSERT INTO templates (site_id, fingerprint, name, path_pattern) VALUES ($1,0,'Articles','/a/*') "
                              "RETURNING id", sid)
    return sid, tid, ws["member_id"]


async def _run(pool, sid):
    return await pool.fetchval("INSERT INTO runs (site_id, kind, status, started_at, finished_at) "
                               "VALUES ($1,'coverage','completed',now(),now()) RETURNING id", sid)


def page_old(code, tid, url):
    return Item("PAGE_CHECK", url, "coverage", template_id=tid, subject=code, fields={"value": code})


def link_old(code, target, page=P1):
    return Item("LINK_CHECK", page, "coverage", subject=f"{code}|{target}", fields={"value": code})


def lpk(code, tid, url):
    return fx.legacy_page_key(code, tid, urllib.parse.urlsplit(url).path)


def page_new(rule, code, tid, url, kind="one_to_one"):
    return Item(rule, url, "coverage", template_id=tid, legacy=remap.Legacy(lpk(code, tid, url), kind, code))


def link_new(rule, code, target, page=P1, kind="one_to_one", legacy_target=None):
    return Item(rule, page, "coverage", subject=target,
                legacy=remap.Legacy(fx.legacy_link_key(code, legacy_target or target), kind, code))


async def _cycle(pool, sid, items, complete=True):
    rid = await _run(pool, sid)
    out = await analysis.apply(pool, rid, sid, items)
    out["close"] = await close_run(pool, rid, sid, ["coverage"], complete=complete)
    return rid, out


async def _fix(pool, sid, rule, subject=""):
    return await pool.fetchrow("SELECT * FROM fixes WHERE site_id = $1 AND rule = $2 AND subject = $3", sid, rule, subject)


async def _by_id(pool, fid):
    return await pool.fetchrow("SELECT * FROM fixes WHERE id = $1", fid)


async def _events(pool, fid):
    return [r["kind"] for r in await pool.fetch("SELECT kind FROM fix_events WHERE fix_id = $1 ORDER BY id", fid)]


async def _snapshot(pool, sid):
    q = lambda t, c: pool.fetch(f"SELECT * FROM {t} WHERE {c} = $1 ORDER BY id", sid)  # noqa: E731
    fixes = [dict(r) for r in await q("fixes", "site_id")]
    for f in fixes:
        f.pop("updated_at", None)
    return (fixes, [dict(r) for r in await q("fix_remaps", "site_id")],
            [dict(r) for r in await pool.fetch("SELECT e.* FROM fix_events e JOIN fixes f ON f.id = e.fix_id "
                                               "WHERE f.site_id = $1 ORDER BY e.id", sid)],
            [dict(r) for r in await q("issue_tickets", "site_id")])


def _legacy_items(tid):
    return [page_old("H1_EMPTY", tid, P1), page_old("H1_EMPTY", tid, P2),              # 1:1 template
            link_old("IMAGE_NOT_FOUND", IMG),                                          # 1:1 subject
            page_old("ACCESS_DENIED", tid, P1), page_old("ACCESS_DENIED", tid, P2),    # 1:N split
            link_old("IMAGE_GONE", IMG2),                                              # collision
            link_old("IMAGE_A", IMG3), link_old("IMAGE_B", IMG3)]                      # N:1 merge


def _new_items(tid):
    return [page_new("H2_MISSING", "H1_EMPTY", tid, P1), page_new("H2_MISSING", "H1_EMPTY", tid, P2),
            link_new("BROKEN_IMAGE", "IMAGE_NOT_FOUND", IMG),
            Item("BROKEN_LINK", P1, "coverage", subject=T1,
                 legacy=remap.Legacy(lpk("ACCESS_DENIED", tid, P1), "split", "ACCESS_DENIED")),
            Item("BROKEN_LINK", P2, "coverage", subject=T2,
                 legacy=remap.Legacy(lpk("ACCESS_DENIED", tid, P2), "split", "ACCESS_DENIED")),
            link_new("BROKEN_IMAGE", "IMAGE_GONE", IMG2),
            link_new("BROKEN_IMAGE", "IMAGE_A", IMG3), link_new("BROKEN_IMAGE", "IMAGE_B", IMG3)]


async def _seeded(pool, name):
    """Run 1 under the old mapping, people act on the fixes, the destination of the collision case already exists."""
    sid, tid, mid = await _site(pool, name)
    await _cycle(pool, sid, _legacy_items(tid) + [Item("BROKEN_IMAGE", P3, "coverage", subject=IMG2)])
    old = {k: await _fix(pool, sid, r, s) for k, (r, s) in {
        "tpl": ("PAGE_CHECK", "H1_EMPTY"), "sub": ("LINK_CHECK", f"IMAGE_NOT_FOUND|{IMG}"),
        "split": ("PAGE_CHECK", "ACCESS_DENIED"), "coll": ("LINK_CHECK", f"IMAGE_GONE|{IMG2}"),
        "m1": ("LINK_CHECK", f"IMAGE_A|{IMG3}"), "m2": ("LINK_CHECK", f"IMAGE_B|{IMG3}"),
        "dest": ("BROKEN_IMAGE", IMG2)}.items()}
    assert all(old.values())
    ids = {k: v["id"] for k, v in old.items()}
    await pool.execute("UPDATE fixes SET status = 'verified', ticket_url = 'https://jira.test/QC-1', ticket_key = 'QC-1', "
                       "owner_id = $2 WHERE id = $1", ids["tpl"], mid)
    await pool.execute("UPDATE fixes SET status = 'wont_fix', ticket_key = 'GH-7' WHERE id = $1", ids["sub"])
    await pool.execute("UPDATE fixes SET status = 'in_progress' WHERE id = $1", ids["split"])
    await pool.execute("UPDATE fixes SET status = 'fixed_pending_check', ticket_url = 'https://jira.test/QC-9', "
                       "ticket_key = 'QC-9', owner_id = $2 WHERE id = $1", ids["coll"], mid)
    await pool.execute("UPDATE fixes SET ticket_key = 'GH-1' WHERE id = $1", ids["dest"])   # surviving fix has its own key
    await pool.execute("INSERT INTO issue_tickets (site_id, group_key, raised_ref) VALUES ($1,'PAGE_CHECK:H1_EMPTY','QC-501')", sid)
    return sid, tid, mid, ids


def _go(pg_pool, fn):
    async def main():
        pool = await pg_pool()
        try:
            return await fn(pool)
        finally:
            await pool.close()
    return asyncio.run(main())


# ------------------------------------------------------------------ tests
def test_remap_cases_statuses_and_tickets(pg_pool):
    async def body(pool):
        sid, tid, mid, ids = await _seeded(pool, "Cases")
        n_find = {k: await pool.fetchval("SELECT count(*) FROM findings WHERE fix_id = $1", v) for k, v in ids.items()}
        first = {k: (await _by_id(pool, v))["first_seen_run"] for k, v in ids.items()}
        rid, out = await _cycle(pool, sid, _new_items(tid))
        assert out["fixes_renamed"] == 2 and out["fixes_superseded"] == 4

        # 1:1 template: same row, new identity, history intact; it was verified and is back -> regressed
        f = await _by_id(pool, ids["tpl"])
        assert (f["rule"], f["subject"], f["scope"], f["severity"]) == ("H2_MISSING", "", "template", R.RULES["H2_MISSING"].severity)
        assert f["fix_key"] == fx.fix_key("H2_MISSING", "template", tid, "", "/a/one")
        assert f["status"] == "open" and f["regressed"] and f["first_seen_run"] == first["tpl"]
        assert (f["ticket_url"], f["ticket_key"], f["owner_id"]) == ("https://jira.test/QC-1", "QC-1", mid)
        assert await pool.fetchval("SELECT count(*) FROM findings WHERE fix_id = $1", f["id"]) == n_find["tpl"] + 2
        assert await _events(pool, f["id"]) == ["found", "remapped", "regressed"]
        # its group ticket followed it (nothing open is left under PAGE_CHECK:H1_EMPTY)
        assert await pool.fetchval("SELECT group_key FROM issue_tickets WHERE site_id = $1 AND raised_ref = 'QC-501'", sid) == "H2_MISSING"

        # 1:1 subject, wont_fix stays wont_fix, ticket key kept
        f = await _by_id(pool, ids["sub"])
        assert (f["rule"], f["subject"], f["status"], f["ticket_key"]) == ("BROKEN_IMAGE", IMG, "wont_fix", "GH-7")
        assert f["first_seen_run"] == first["sub"]

        # 1:N: legacy fix kept as history, one new fix per address, nothing assigned to "the first" address
        f = await _by_id(pool, ids["split"])
        assert (f["rule"], f["status"], f["superseded_by"]) == ("PAGE_CHECK", "superseded", None)
        assert await pool.fetchval("SELECT count(*) FROM findings WHERE fix_id = $1", f["id"]) == n_find["split"]
        new1, new2 = await _fix(pool, sid, "BROKEN_LINK", T1), await _fix(pool, sid, "BROKEN_LINK", T2)
        for n in (new1, new2):
            assert n["status"] == "open" and n["first_seen_run"] == rid
            assert await _events(pool, n["id"]) == ["found", "replaces"]
        led = await pool.fetchrow("SELECT * FROM fix_remaps WHERE fix_id = $1", f["id"])
        assert (led["kind"], led["reason"], led["old_status"]) == ("superseded", "split", "in_progress")
        assert sorted(led["successor_ids"]) == sorted([new1["id"], new2["id"]])

        # collision: the surviving fix keeps its status / first_seen / own ticket key; gets the empty fields
        f, d = await _by_id(pool, ids["coll"]), await _by_id(pool, ids["dest"])
        assert f["status"] == "superseded" and f["superseded_by"] == d["id"]
        assert (f["ticket_url"], f["ticket_key"]) == ("https://jira.test/QC-9", "QC-9")      # history keeps its own
        assert d["first_seen_run"] == first["dest"] and d["status"] == "open"
        assert (d["ticket_key"], d["ticket_url"], d["owner_id"]) == ("GH-1", "https://jira.test/QC-9", mid)
        led = await pool.fetchrow("SELECT * FROM fix_remaps WHERE fix_id = $1", f["id"])
        assert led["reason"] == "collision" and led["carried"]["fields"] == {"ticket_url": "https://jira.test/QC-9", "owner_id": mid}
        assert await pool.fetchval("SELECT count(*) FROM findings WHERE fix_id = $1", f["id"]) == n_find["coll"]   # not merged

        # N:1 merge: both legacy fixes superseded, one fresh destination
        dest = await _fix(pool, sid, "BROKEN_IMAGE", IMG3)
        for k in ("m1", "m2"):
            f = await _by_id(pool, ids[k])
            assert f["status"] == "superseded" and f["superseded_by"] == dest["id"]
            assert await pool.fetchval("SELECT reason FROM fix_remaps WHERE fix_id = $1", f["id"]) == "merge"
        assert await _events(pool, dest["id"]) == ["found", "replaces", "replaces"]

        # superseded fixes are neither open nor verified, aren't counted, and a run doesn't touch them
        assert await pool.fetchval("SELECT count(*) FROM fixes WHERE site_id = $1 AND status = 'superseded'", sid) == 4
        await _cycle(pool, sid, [])                                      # nothing found: everything else verified
        assert await pool.fetchval("SELECT count(*) FROM fixes WHERE site_id = $1 AND status = 'superseded'", sid) == 4
        assert not await pool.fetchval(f"SELECT count(*) FROM fixes f WHERE f.site_id = $1 AND f.status NOT IN "
                                       f"('verified','wont_fix','superseded')", sid)
        sc = await analysis.snapshot_score(pool, rid, sid, 100)
        assert sc["score"] == 100
        # people can't move a superseded fix
        assert not any(fx.can_move("superseded", s) for s in ("open", "in_progress", "fixed_pending_check", "wont_fix", "verified"))
    _go(pg_pool, body)


def test_repeated_runs_change_nothing(pg_pool):
    async def body(pool):
        sid, tid, _, _ = await _seeded(pool, "Repeat")
        await _cycle(pool, sid, _new_items(tid))
        before = await _snapshot(pool, sid)
        n_events = len(before[2])
        for _ in range(2):
            _, out = await _cycle(pool, sid, _new_items(tid))
            assert "fixes_renamed" not in out or (out["fixes_renamed"], out["fixes_superseded"]) == (0, 0)
        after = await _snapshot(pool, sid)
        assert after[1] == before[1]                                     # ledger identical
        kinds = [e["kind"] for e in after[2][n_events:]]
        assert not {"remapped", "superseded", "replaces"} & set(kinds)
        assert [(f["id"], f["fix_key"], f["status"]) for f in after[0]] == [(f["id"], f["fix_key"], f["status"]) for f in before[0]]
    _go(pg_pool, body)


def test_split_kind_is_static_even_with_one_address(pg_pool):
    """A split mapping supersedes even when a run sees one address only: never 'the first address inherits it'."""
    async def body(pool):
        sid, tid, _ = await _site(pool, "SplitOne")
        await _cycle(pool, sid, [page_old("ACCESS_DENIED", tid, P1)])
        old = await _fix(pool, sid, "PAGE_CHECK", "ACCESS_DENIED")
        await _cycle(pool, sid, [Item("BROKEN_LINK", P1, "coverage", subject=T1,
                                      legacy=remap.Legacy(lpk("ACCESS_DENIED", tid, P1), "split", "ACCESS_DENIED"))])
        o, n = await _by_id(pool, old["id"]), await _fix(pool, sid, "BROKEN_LINK", T1)
        assert o["status"] == "superseded" and o["superseded_by"] == n["id"] and n["id"] != o["id"]
    _go(pg_pool, body)


def test_concurrent_applies_remap_once(pg_pool):
    async def body(pool):
        sid, tid, _, ids = await _seeded(pool, "Race")
        r1, r2 = await _run(pool, sid), await _run(pool, sid)
        a, b = await asyncio.gather(analysis.apply(pool, r1, sid, _new_items(tid)),
                                    analysis.apply(pool, r2, sid, _new_items(tid)))
        assert a.get("fixes_renamed", 0) + b.get("fixes_renamed", 0) == 2
        assert a.get("fixes_superseded", 0) + b.get("fixes_superseded", 0) == 4
        assert await pool.fetchval("SELECT count(*) FROM fix_remaps WHERE site_id = $1", sid) == 6
        assert await pool.fetchval("SELECT count(*) FROM fix_events e JOIN fixes f ON f.id = e.fix_id "
                                   "WHERE f.site_id = $1 AND e.kind IN ('remapped','superseded')", sid) == 6
        dup = await pool.fetchval("SELECT count(*) FROM (SELECT fix_key FROM fixes WHERE site_id = $1 GROUP BY 1 HAVING count(*) > 1) d", sid)
        assert dup == 0
        assert (await _by_id(pool, ids["tpl"]))["rule"] == "H2_MISSING"
    _go(pg_pool, body)


def test_crash_rolls_back_and_retry_succeeds(pg_pool, monkeypatch):
    async def body(pool):
        sid, tid, _, ids = await _seeded(pool, "Crash")
        before = await _snapshot(pool, sid)
        rid = await _run(pool, sid)

        async def boom(*a, **k):
            raise RuntimeError("worker died")
        real = remap.finish
        monkeypatch.setattr(remap, "finish", boom)
        with pytest.raises(RuntimeError):
            await analysis.apply(pool, rid, sid, _new_items(tid))
        assert await _snapshot(pool, sid) == before                      # the rename was rolled back with everything else
        monkeypatch.setattr(remap, "finish", real)
        out = await analysis.apply(pool, rid, sid, _new_items(tid))      # the same run retried
        assert (out["fixes_renamed"], out["fixes_superseded"]) == (2, 4)
        assert (await _by_id(pool, ids["tpl"]))["rule"] == "H2_MISSING"
    _go(pg_pool, body)


def test_spot_check_remaps_without_touching_site_figures(pg_pool):
    async def body(pool):
        sid, tid, _, ids = await _seeded(pool, "Spot")
        before = await _by_id(pool, ids["tpl"])
        rid = await _run(pool, sid)
        out = await analysis.apply(pool, rid, sid, [page_new("H2_MISSING", "H1_EMPTY", tid, P1)], spot=True)
        f = await _by_id(pool, ids["tpl"])
        assert out["fixes_renamed"] == 1 and f["rule"] == "H2_MISSING"
        assert (f["pages_affected"], f["last_seen_run"]) == (before["pages_affected"], before["last_seen_run"])
    _go(pg_pool, body)


def test_group_ticket_waits_while_old_type_is_open(pg_pool):
    async def body(pool):
        sid, tid, _ = await _site(pool, "Wait")
        tid2 = await pool.fetchval("INSERT INTO templates (site_id, fingerprint, name, path_pattern) VALUES ($1,1,'Docs','/d/*') "
                                   "RETURNING id", sid)
        d1 = f"{BASE}/d/one"
        await _cycle(pool, sid, [page_old("H1_EMPTY", tid, P1), page_old("H1_EMPTY", tid2, d1)])
        await pool.execute("INSERT INTO issue_tickets (site_id, group_key, raised_ref) VALUES ($1,'PAGE_CHECK:H1_EMPTY','QC-7')", sid)
        # an incomplete run sees only the first template: the other legacy fix is still open under the old type
        await _cycle(pool, sid, [page_new("H2_MISSING", "H1_EMPTY", tid, P1)], complete=False)
        assert await pool.fetchval("SELECT group_key FROM issue_tickets WHERE site_id = $1", sid) == "PAGE_CHECK:H1_EMPTY"
        led = await pool.fetchrow("SELECT carried FROM fix_remaps WHERE site_id = $1", sid)
        assert "tickets_done" not in led["carried"]
        await _cycle(pool, sid, [page_new("H2_MISSING", "H1_EMPTY", tid, P1), page_new("H2_MISSING", "H1_EMPTY", tid2, d1)])
        assert await pool.fetchval("SELECT group_key FROM issue_tickets WHERE site_id = $1", sid) == "H2_MISSING"
        assert await pool.fetchval("SELECT count(*) FROM fix_remaps WHERE site_id = $1 AND carried ? 'tickets_done'", sid) == 2
        # when the new type already has its own ticket, the old one stays where it is (recorded, not merged)
        sid2, tidb, _ = await _site(pool, "Wait2")
        await _cycle(pool, sid2, [page_old("H1_EMPTY", tidb, P1)])
        await pool.execute("INSERT INTO issue_tickets (site_id, group_key, raised_ref) VALUES ($1,'PAGE_CHECK:H1_EMPTY','QC-8'), "
                           "($1,'H2_MISSING','QC-9')", sid2)
        await _cycle(pool, sid2, [page_new("H2_MISSING", "H1_EMPTY", tidb, P1)])
        assert sorted(r["group_key"] for r in await pool.fetch("SELECT group_key FROM issue_tickets WHERE site_id = $1", sid2)) \
            == ["H2_MISSING", "PAGE_CHECK:H1_EMPTY"]
        note = (await pool.fetchval("SELECT carried FROM fix_remaps WHERE site_id = $1", sid2))["tickets"][0]
        assert note["moved"] is False and "already has a ticket" in note["why"]
    _go(pg_pool, body)


def test_rollback_dry_run_then_apply_keeps_later_activity(pg_pool):
    async def body(pool):
        sid, tid, mid, ids = await _seeded(pool, "Undo")
        await _cycle(pool, sid, _new_items(tid))
        await _cycle(pool, sid, _new_items(tid) + [page_new("H2_MISSING", "H1_EMPTY", tid, P3)])   # activity after the remap
        await pool.execute("UPDATE fixes SET status = 'in_progress' WHERE id = $1", ids["tpl"])
        before = await _snapshot(pool, sid)

        dry = await remap.rollback(pool, site_id=sid)
        assert dry["applied"] is False and len(dry["reversed"]) == 6 and not dry["refused"]
        assert await _snapshot(pool, sid) == before                      # dry run changes nothing
        tpl = next(e for e in dry["reversed"] if e["fix"] == ids["tpl"])
        assert tpl["findings_since"] == 3 and tpl["status_now"] == "in_progress"

        rep = await remap.rollback(pool, site_id=sid, apply=True)
        assert rep["applied"] and len(rep["reversed"]) == 6
        f = await _by_id(pool, ids["tpl"])
        assert (f["rule"], f["subject"], f["fix_key"]) == ("PAGE_CHECK", "H1_EMPTY", lpk("H1_EMPTY", tid, P1))
        assert f["status"] == "in_progress"                              # later status change kept
        assert await pool.fetchval("SELECT count(*) FROM findings WHERE fix_id = $1", f["id"]) == 2 + 2 + 3       # runs 1, 2 and 3 all kept
        assert (await _events(pool, f["id"]))[-1] == "remap_reversed"
        assert await pool.fetchval("SELECT group_key FROM issue_tickets WHERE site_id = $1 AND raised_ref = 'QC-501'", sid) == "PAGE_CHECK:H1_EMPTY"
        assert (await _by_id(pool, ids["split"]))["status"] == "in_progress"
        assert (await _by_id(pool, ids["coll"]))["status"] == "fixed_pending_check"
        d = await _by_id(pool, ids["dest"])
        assert (d["ticket_key"], d["ticket_url"], d["owner_id"]) == ("GH-1", None, None)   # copies undone, own key kept
        for k in ("m1", "m2"):
            assert (await _by_id(pool, ids[k]))["status"] == "open"
        assert not await pool.fetchval("SELECT count(*) FROM fix_remaps WHERE site_id = $1 AND rolled_back_at IS NULL", sid)
        again = await remap.rollback(pool, site_id=sid, apply=True)     # nothing left to do
        assert not again["reversed"] and not again["refused"]
        # the mapping can be applied again after a rollback (the ledger allows a new row once the old is rolled back)
        _, out = await _cycle(pool, sid, _new_items(tid))
        assert (out["fixes_renamed"], out["fixes_superseded"]) == (2, 4)
        assert await pool.fetchval("SELECT count(*) FROM fix_remaps WHERE site_id = $1 AND rolled_back_at IS NULL", sid) == 6
    _go(pg_pool, body)


def test_rollback_refuses_incompatible_changes(pg_pool):
    async def body(pool):
        sid, tid, mid, ids = await _seeded(pool, "Refuse")
        await _cycle(pool, sid, _new_items(tid))
        # (a) the old key is taken again: an old worker re-created the generic fix
        await _cycle(pool, sid, [link_old("IMAGE_NOT_FOUND", IMG), *_new_items(tid)])
        # (b) someone changed a superseded fix by hand
        await pool.execute("UPDATE fixes SET status = 'open' WHERE id = $1", ids["split"])
        # (c) the moved group ticket was changed since
        await pool.execute("UPDATE issue_tickets SET group_key = 'H2_MISSING@@x@@y' WHERE site_id = $1 AND raised_ref = 'QC-501'", sid)
        before = await _snapshot(pool, sid)

        rep = await remap.rollback(pool, site_id=sid, apply=True)
        assert rep["applied"] is False
        why = {e["fix"]: e["why"] for e in rep["refused"]}
        assert set(why) == {ids["sub"], ids["split"], ids["tpl"]}
        assert "old key" in why[ids["sub"]] and "no longer superseded" in why[ids["split"]] and "group ticket" in why[ids["tpl"]]
        assert await _snapshot(pool, sid) == before                      # one refusal -> nothing changed

        rep = await remap.rollback(pool, site_id=sid, apply=True, skip_incompatible=True)
        assert rep["applied"] and len(rep["reversed"]) == 3 and len(rep["refused"]) == 3
        assert (await _by_id(pool, ids["coll"]))["status"] == "fixed_pending_check"
        assert (await _by_id(pool, ids["tpl"]))["rule"] == "H2_MISSING"  # refused one untouched
        assert await pool.fetchval("SELECT count(*) FROM fix_remaps WHERE site_id = $1 AND rolled_back_at IS NULL", sid) == 3
    _go(pg_pool, body)


def test_rollback_keeps_surviving_fix_fields_changed_since(pg_pool):
    async def body(pool):
        sid, tid, mid, ids = await _seeded(pool, "Carry")
        await _cycle(pool, sid, _new_items(tid))
        await pool.execute("UPDATE fixes SET ticket_url = 'https://jira.test/NEW' WHERE id = $1", ids["dest"])
        rep = await remap.rollback(pool, site_id=sid, apply=True)
        e = next(x for x in rep["reversed"] if x["fix"] == ids["coll"])
        assert e["kept_on_surviving_fix"] == {"ticket_url": "changed since; left as it is"}
        d = await _by_id(pool, ids["dest"])
        assert (d["ticket_url"], d["owner_id"]) == ("https://jira.test/NEW", None)
    _go(pg_pool, body)


def test_group_key_twin_matches_sql(pg_pool):
    async def body(pool):
        sid, tid, _ = await _site(pool, "Twin")
        cases = [("PAGE_CHECK", "H1_EMPTY"), ("BROKEN_LINK", "https://x.test/a"), ("BROKEN_LINK", "/rel"),
                 ("H2_MISSING", ""), ("LINK_CHECK", "IMAGE_A|https://x.test/i.png"), ("SCHEMA_FIELD_MISSING", "@type")]
        for i, (rule, subject) in enumerate(cases):
            await pool.execute("INSERT INTO fixes (site_id, fix_key, rule, severity, dimension, scope, subject, title, "
                               "first_seen_run, last_seen_run, source, ticket_template, component) "
                               "VALUES ($1,$2,$3,'low','links','subject',$4,'t',NULL,NULL,'coverage','Tpl','Header')",
                               sid, f"k{i}", rule, subject)
        for mode in ("issue_type", "template_component"):
            rows = await pool.fetch(f"SELECT rule, subject, ticket_template, component, {group_key_sql('f', mode)} AS g "
                                    f"FROM fixes f WHERE site_id = $1", sid)
            for r in rows:
                assert remap.group_key(r["rule"], r["subject"], r["ticket_template"], r["component"], mode) == r["g"]
    _go(pg_pool, body)


def test_migration_030_on_existing_data_and_rerun(migrated):
    """030 applied to a database that has fixes from before it; then running migrate again is a no-op."""
    import asyncpg
    from qc6.db.migrate import migrate
    u = urllib.parse.urlsplit(migrated)
    dsn = urllib.parse.urlunsplit((u.scheme, u.netloc, "/qc6_mig030_test", u.query, ""))
    admin = urllib.parse.urlunsplit((u.scheme, u.netloc, "/postgres", u.query, ""))
    down = open(os.path.join(os.path.dirname(fx.__file__), "..", "db", "migrations", "030_fix_remaps.sql")).read()
    down = down.split("-- Rollback of this migration", 1)[1].split("\n\n", 1)[0]
    down = "\n".join(line[5:] for line in down.splitlines() if line.startswith("--   "))

    async def main():
        c = await asyncpg.connect(admin)
        await c.execute("DROP DATABASE IF EXISTS qc6_mig030_test")
        await c.close()
        await migrate(dsn)
        c = await asyncpg.connect(dsn)
        try:
            await c.execute(down)                                        # the documented down-migration
            assert not await c.fetchval("SELECT to_regclass('fix_remaps')")
            ws = await c.fetchval("INSERT INTO workspaces (name) VALUES ('M') RETURNING id")
            sid = await c.fetchval("INSERT INTO sites (workspace_id, name, base_url, primary_host, access_token) "
                                   "VALUES ($1,'M','https://m.test','m.test','tok') RETURNING id", ws)
            for st in ("open", "verified", "wont_fix"):
                await c.execute("INSERT INTO fixes (site_id, fix_key, rule, severity, dimension, scope, subject, title, source, status) "
                                "VALUES ($1,$2,'PAGE_CHECK','medium','content','template','X','t','coverage',$2)", sid, st)
        finally:
            await c.close()
        assert await migrate(dsn) == ["030_fix_remaps.sql"]
        assert await migrate(dsn) == []
        c = await asyncpg.connect(dsn)
        try:
            assert sorted(r["status"] for r in await c.fetch("SELECT status FROM fixes")) == ["open", "verified", "wont_fix"]
            assert await c.fetchval("SELECT count(*) FROM fixes WHERE superseded_by IS NULL") == 3
            await c.execute("UPDATE fixes SET status = 'superseded' WHERE fix_key = 'open'")
        finally:
            await c.close()
        c = await asyncpg.connect(admin)
        await c.execute("DROP DATABASE IF EXISTS qc6_mig030_test")
        await c.close()
    asyncio.run(main())


def test_rule_source_codes_is_backward_compatible():
    """Rule gains an optional source_codes field at the end: every existing construction and reader keeps working."""
    import dataclasses
    old_fields = ["code", "scope", "severity", "dimension", "title", "why", "fix", "verify"]
    names = [f.name for f in dataclasses.fields(R.Rule)]
    assert names[:8] == old_fields and names[8:] == ["source_codes"]
    r = R.Rule("X", "page", "low", "technical", "t", "w", "f", "v")             # positional, as _r() builds them
    assert r.source_codes == ()
    assert all(isinstance(x.source_codes, tuple) for x in R.RULES.values())
    assert R.render("H2_MISSING", n_pages=3, template="Articles", example=P1)["title"]
