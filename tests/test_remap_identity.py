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


def _db(migrated, name):
    u = urllib.parse.urlsplit(migrated)
    return (urllib.parse.urlunsplit((u.scheme, u.netloc, f"/{name}", u.query, "")),
            urllib.parse.urlunsplit((u.scheme, u.netloc, "/postgres", u.query, "")))


def _down_sql():
    sql = open(os.path.join(os.path.dirname(fx.__file__), "..", "db", "migrations", "030_fix_remaps.sql")).read()
    sql = sql.split("-- Rollback of this migration", 1)[1].split("\n\n", 1)[0]
    return "\n".join(line[5:] for line in sql.splitlines() if line.startswith("--   "))


def test_migration_030_fresh_database(migrated):
    import asyncpg
    from qc6.db.migrate import migrate
    dsn, admin = _db(migrated, "qc6_mig030_fresh")

    async def main():
        c = await asyncpg.connect(admin)
        await c.execute("DROP DATABASE IF EXISTS qc6_mig030_fresh")
        await c.close()
        applied = await migrate(dsn)
        assert "030_fix_remaps.sql" in applied and applied == sorted(applied)        # in order (031+ may follow)
        c = await asyncpg.connect(dsn)
        try:
            assert await c.fetchval("SELECT to_regclass('fix_remaps')") == "fix_remaps"
            assert await c.fetchval("SELECT 1 FROM information_schema.columns WHERE table_name='fixes' AND column_name='superseded_by'")
            chk = await c.fetchval("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'fixes_status_check'")
            assert "superseded" in chk and "wont_fix" in chk
            idx = await c.fetchval("SELECT indexdef FROM pg_indexes WHERE indexname = 'fix_remaps_once'")
            assert idx.endswith("WHERE (rolled_back_at IS NULL)")
        finally:
            await c.close()
        assert await migrate(dsn) == []
        c = await asyncpg.connect(admin)
        await c.execute("DROP DATABASE qc6_mig030_fresh")
        await c.close()
    asyncio.run(main())


def test_migration_030_upgrade_downgrade_reupgrade_with_data(migrated):
    """A database at 029 holding fixes, findings, events and group tickets: upgrade to 030, use it (remap), roll the
    remaps back, downgrade, re-upgrade. Data intact at every step; migrate is a no-op when up to date."""
    import asyncpg
    from qc6.db.migrate import migrate
    from qc6.db.pool import _init
    dsn, admin = _db(migrated, "qc6_mig030_data")

    async def counts(c):
        return {t: await c.fetchval(f"SELECT count(*) FROM {t}") for t in ("fixes", "findings", "fix_events", "issue_tickets")}

    async def main():
        c = await asyncpg.connect(admin)
        await c.execute("DROP DATABASE IF EXISTS qc6_mig030_data")
        await c.close()
        await migrate(dsn)
        c = await asyncpg.connect(dsn)
        await c.execute(_down_sql())                                    # now exactly at 029
        await c.close()
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=2, init=_init)
        try:
            # 029 has no fix_remaps / 'superseded': write data through plain SQL the way 029-era code did
            ws = await pool.fetchval("INSERT INTO workspaces (name) VALUES ('M') RETURNING id")
            sid = await pool.fetchval("INSERT INTO sites (workspace_id, name, base_url, primary_host, access_token) "
                                      "VALUES ($1,'M',$2,'www.example.com','tok') RETURNING id", ws, BASE)
            tid = await pool.fetchval("INSERT INTO templates (site_id, fingerprint, name) VALUES ($1,0,'Articles') RETURNING id", sid)
            rid = await pool.fetchval("INSERT INTO runs (site_id, kind, status) VALUES ($1,'coverage','completed') RETURNING id", sid)
            for st, code in (("open", "H1_EMPTY"), ("verified", "TITLE_X"), ("wont_fix", "META_X")):
                fid = await pool.fetchval(
                    "INSERT INTO fixes (site_id, fix_key, rule, severity, dimension, scope, template_id, subject, title, source, "
                    "status, first_seen_run, last_seen_run) VALUES ($1,$2,'PAGE_CHECK','medium','content','template',$3,$4,'t',"
                    "'coverage',$5,$6,$6) RETURNING id", sid, lpk(code, tid, P1), tid, code, st, rid)
                await pool.execute("INSERT INTO findings (run_id, fix_id, page_url, subject, evidence, source) "
                                   "VALUES ($1,$2,$3,$4,'{}','coverage')", rid, fid, P1, code)
                await pool.execute("INSERT INTO fix_events (fix_id, kind, run_id, detail) VALUES ($1,'found',$2,'{}')", fid, rid)
            await pool.execute("INSERT INTO issue_tickets (site_id, group_key, raised_ref) VALUES ($1,'PAGE_CHECK:H1_EMPTY','QC-1')", sid)
        finally:
            await pool.close()
        c = await asyncpg.connect(dsn)
        at029 = await counts(c)
        await c.close()

        assert await migrate(dsn) == ["030_fix_remaps.sql"]             # upgrade
        assert await migrate(dsn) == []
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=2, init=_init)
        try:
            assert {k: v for k, v in (await counts(pool)).items()} == at029
            assert sorted(r["status"] for r in await pool.fetch("SELECT status FROM fixes")) == ["open", "verified", "wont_fix"]
            # use 030: remap the open one, then roll it back (the documented precondition for the downgrade)
            rid2 = await pool.fetchval("INSERT INTO runs (site_id, kind, status) VALUES ($1,'coverage','completed') RETURNING id", sid)
            out = await analysis.apply(pool, rid2, sid, [page_new("H2_MISSING", "H1_EMPTY", tid, P1)])
            assert out["fixes_renamed"] == 1
            rep = await remap.rollback(pool, site_id=sid, apply=True)
            assert rep["applied"] and len(rep["reversed"]) == 1
            assert not await pool.fetchval("SELECT count(*) FROM fixes WHERE status = 'superseded'")
            after_use = await counts(pool)
        finally:
            await pool.close()

        c = await asyncpg.connect(dsn)                                  # downgrade
        try:
            await c.execute(_down_sql())
            assert not await c.fetchval("SELECT to_regclass('fix_remaps')")
            assert not await c.fetchval("SELECT 1 FROM information_schema.columns WHERE table_name='fixes' AND column_name='superseded_by'")
            assert await counts(c) == after_use
            assert await c.fetchval("SELECT rule FROM fixes WHERE subject = 'H1_EMPTY'") == "PAGE_CHECK"
        finally:
            await c.close()
        assert await migrate(dsn) == ["030_fix_remaps.sql"]             # re-upgrade
        assert await migrate(dsn) == []
        c = await asyncpg.connect(dsn)
        try:
            assert await counts(c) == after_use
            assert await c.fetchval("SELECT count(*) FROM fix_remaps") == 0
        finally:
            await c.close()
        c = await asyncpg.connect(admin)
        await c.execute("DROP DATABASE qc6_mig030_data")
        await c.close()
    asyncio.run(main())


def test_downgrade_refused_while_superseded_rows_exist(migrated):
    """The downgrade's CHECK can't be restored while a fix is superseded: it fails loudly instead of losing data."""
    import asyncpg
    from qc6.db.migrate import migrate
    dsn, admin = _db(migrated, "qc6_mig030_guard")

    async def main():
        c = await asyncpg.connect(admin)
        await c.execute("DROP DATABASE IF EXISTS qc6_mig030_guard")
        await c.close()
        await migrate(dsn)
        c = await asyncpg.connect(dsn)
        try:
            ws = await c.fetchval("INSERT INTO workspaces (name) VALUES ('G') RETURNING id")
            sid = await c.fetchval("INSERT INTO sites (workspace_id, name, base_url, primary_host, access_token) "
                                   "VALUES ($1,'G','https://g.test','g.test','tok') RETURNING id", ws)
            await c.execute("INSERT INTO fixes (site_id, fix_key, rule, severity, dimension, scope, subject, title, source, status) "
                            "VALUES ($1,'k','PAGE_CHECK','medium','content','template','X','t','coverage','superseded')", sid)
            with pytest.raises(asyncpg.CheckViolationError):
                async with c.transaction():
                    await c.execute(_down_sql())
            assert await c.fetchval("SELECT to_regclass('fix_remaps')") == "fix_remaps"   # nothing half-done
        finally:
            await c.close()
        c = await asyncpg.connect(admin)
        await c.execute("DROP DATABASE qc6_mig030_guard")
        await c.close()
    asyncio.run(main())


def test_superseded_consumers(pg_pool):
    """Every reader of fix status treats superseded as neither open nor fixed."""
    from qc6 import internal_tickets as IT
    from qc6 import opportunity
    from qc6.repo import fixes as RF
    from qc6.repo import pages as RP

    async def body(pool):
        sid, tid, mid, ids = await _seeded(pool, "Consumers")
        run1 = (await _by_id(pool, ids["split"]))["first_seen_run"]
        rid, _ = await _cycle(pool, sid, _new_items(tid))
        sup = {ids[k] for k in ("split", "coll", "m1", "m2")}
        # scoring: same as computing over the non-superseded open fixes only
        from qc6.domain import score as S
        sc = await analysis.snapshot_score(pool, rid, sid, 50)
        live = [dict(r) for r in await pool.fetch("SELECT severity, dimension, pages_affected FROM fixes WHERE site_id = $1 "
                                                  "AND status IN ('open','in_progress','fixed_pending_check')", sid)]
        assert sc["score"] == S.compute(50, live)["score"]
        await pool.execute("UPDATE fixes SET status = 'open' WHERE id = ANY($1::bigint[])", list(sup))   # what if counted?
        assert S.compute(50, [dict(r) for r in await pool.fetch(
            "SELECT severity, dimension, pages_affected FROM fixes WHERE site_id = $1 AND status = 'open'", sid)])["score"] < sc["score"]
        await pool.execute("UPDATE fixes SET status = 'superseded' WHERE id = ANY($1::bigint[])", list(sup))
        # page status: run 1's findings on P1 belonged to the legacy split fix; it is not listed as a page issue
        listed = {r["id"] for r in await RP.list_findings_for_page(pool, sid, P1)}
        assert not listed & sup and ids["tpl"] in listed
        # opportunities (run 1, whose findings sit on superseded fixes): superseded severity never counts
        for u in (P1, P2):
            await pool.execute("INSERT INTO pages (run_id, url, path) VALUES ($1,$2,$3)", run1, u, urllib.parse.urlsplit(u).path)
        opp = await opportunity.page_opportunities(pool, sid, run1, min_impressions=0)
        worst = await pool.fetch("""SELECT DISTINCT fd.fix_id FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                                    WHERE fd.run_id = $1 AND f.status IN ('open','in_progress')""", run1)
        assert not {r["fix_id"] for r in worst} & sup and len(opp["pages"]) == 2
        # fix listing: not in "needs" / "verify" / "verified", reachable under "all"
        views = await RF.count_fixes_by_view(pool, sid)
        allf = {r["id"] for r in await RF.list_fixes(pool, sid, "all", "", 500, 0)}
        for v in ("needs", "verify", "verified"):
            assert not {r["id"] for r in await RF.list_fixes(pool, sid, v, "", 500, 0)} & sup
        assert sup <= allf and views["all"] == len(allf)
        # ticket counts: the superseded groups have 0 open fixes and sit under "closed"
        site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
        lst = await IT.list_for_site(pool, site, view="all")
        by = {t["issue_key"] if "issue_key" in t else t.get("group_key", t.get("key")): t for t in lst["tickets"]}
        rows = await pool.fetch(f"{IT.groups_sql('issue_type')} SELECT gkey, open_fixes FROM g", sid)
        g = {r["gkey"]: r["open_fixes"] for r in rows}
        assert g["PAGE_CHECK:ACCESS_DENIED"] == 0 and g[f"LINK_CHECK:IMAGE_GONE|{IMG2}"] == 0
        assert g[f"LINK_CHECK:IMAGE_A|{IMG3}"] == 0 and g["BROKEN_LINK"] == 2
        assert lst["counts"]["all"] == len(lst["tickets"]) and by is not None
        # fix movement: refused for every target status, through the same service the API and MCP tools use
        for st in ("open", "in_progress", "fixed_pending_check", "wont_fix", "verified"):
            with pytest.raises(services.NotAllowed):
                await services.update_fix(pool, ids["split"], mid, status=st)
        assert (await _by_id(pool, ids["split"]))["status"] == "superseded"
        # history: what the fix details API returns for the legacy fix, the successors and the renamed fix
        from qc6.repo import fixes as repo
        k_split = [e["kind"] for e in await repo.list_fix_events_for_get_fix(pool, ids["split"])]
        k_tpl = [e["kind"] for e in await repo.list_fix_events_for_get_fix(pool, ids["tpl"])]
        succ = (await _fix(pool, sid, "BROKEN_LINK", T1))["id"]
        k_succ = [e["kind"] for e in await repo.list_fix_events_for_get_fix(pool, succ)]
        assert "superseded" in k_split and "remapped" in k_tpl and "replaces" in k_succ
    _go(pg_pool, body)


def test_group_ticket_with_several_fixes_moves_once(pg_pool):
    """One issue type spanning three templates: the ticket moves only when the last of its fixes has been renamed;
    a raised ticket swaps places with the auto-numbered (unraised) ticket the new type got from the ticket list."""
    from qc6 import internal_tickets as IT

    async def body(pool):
        sid, tid, _ = await _site(pool, "Group")
        t2 = await pool.fetchval("INSERT INTO templates (site_id, fingerprint, name) VALUES ($1,2,'Docs') RETURNING id", sid)
        t3 = await pool.fetchval("INSERT INTO templates (site_id, fingerprint, name) VALUES ($1,3,'News') RETURNING id", sid)
        d1, n1 = f"{BASE}/d/one", f"{BASE}/n/one"
        await _cycle(pool, sid, [page_old("H1_EMPTY", tid, P1), page_old("H1_EMPTY", t2, d1), page_old("H1_EMPTY", t3, n1)])
        site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
        await IT.list_for_site(pool, site)                              # numbers every issue type (as the screen does)
        assert await IT.grouping(pool, site) == "template_component"   # the default; the component is part of the key
        old_keys = {r["group_key"] for r in await pool.fetch("SELECT group_key FROM issue_tickets WHERE site_id = $1", sid)}
        assert len(old_keys) == 1                                       # one issue type, "Several templates" page type
        old_key = old_keys.pop()
        assert old_key.startswith("PAGE_CHECK:H1_EMPTY@@")
        await pool.execute("UPDATE issue_tickets SET raised_ref = 'JIRA-42' WHERE site_id = $1", sid)
        raised = await pool.fetchval("SELECT id FROM issue_tickets WHERE site_id = $1", sid)
        # incomplete run: two of the three templates renamed; the third is still open under the old type
        await _cycle(pool, sid, [page_new("H2_MISSING", "H1_EMPTY", tid, P1), page_new("H2_MISSING", "H1_EMPTY", t2, d1)],
                     complete=False)
        await IT.list_for_site(pool, site)                              # the new type gets an auto number meanwhile
        new_keys = [r["group_key"] for r in await pool.fetch("SELECT group_key FROM issue_tickets WHERE site_id = $1 "
                                                             "AND group_key LIKE 'H2_MISSING@@%'", sid)]
        assert len(new_keys) == 1
        new_key = new_keys[0]
        assert new_key.split("@@")[2] != old_key.split("@@")[2]            # the component changed with the rule
        placeholder = await pool.fetchval("SELECT id FROM issue_tickets WHERE site_id = $1 AND group_key = $2", sid, new_key)
        assert await pool.fetchval("SELECT group_key FROM issue_tickets WHERE id = $1", raised) == old_key
        # the last one is renamed: the raised ticket takes the new type, the unraised number takes the old one
        await _cycle(pool, sid, [page_new("H2_MISSING", "H1_EMPTY", t, u) for t, u in ((tid, P1), (t2, d1), (t3, n1))])
        final_key = await pool.fetchval("SELECT group_key FROM issue_tickets WHERE id = $1", raised)
        assert final_key.startswith("H2_MISSING@@")
        assert await pool.fetchval("SELECT group_key FROM issue_tickets WHERE id = $1", placeholder) == old_key
        lst = await IT.list_for_site(pool, site, view="raised")
        assert [t["raised_ref"] for t in lst["tickets"]] == ["JIRA-42"]
        rows = await pool.fetch(f"{IT.groups_sql('template_component')} SELECT gkey, fixes, open_fixes FROM g", sid)
        assert {r["gkey"]: (r["fixes"], r["open_fixes"]) for r in rows} == {final_key: (3, 3)}
        # all three ledger rows done; one records the move
        led = await pool.fetch("SELECT carried FROM fix_remaps WHERE site_id = $1 ORDER BY id", sid)
        assert all("tickets_done" in r["carried"] for r in led)
        moves = [t for r in led for t in r["carried"].get("tickets", []) if t.get("moved")]
        assert len(moves) == 1 and moves[0]["swapped_with"] == placeholder
        # rollback of the three renames swaps the tickets back
        rep = await remap.rollback(pool, site_id=sid, apply=True)
        assert rep["applied"] and len(rep["reversed"]) == 3
        assert await pool.fetchval("SELECT group_key FROM issue_tickets WHERE id = $1", raised) == old_key
        assert await pool.fetchval("SELECT group_key FROM issue_tickets WHERE id = $1", placeholder) == final_key
    _go(pg_pool, body)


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
