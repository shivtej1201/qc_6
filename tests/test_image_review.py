"""Image QC part 4: one summary of a check's image problems (confirmed by QC and needs manual review counted apart), a
person's review decision per image kept across checks, and the same figures in the workbooks, PDFs and API
(qc6.image_review, migration 037)."""
import asyncio
import io
import os

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import image_review as IRV, services  # noqa: E402
from qc6.workers.analysis import Item  # noqa: E402
from test_fix_verification import OK, _check as check, _go, _site as site  # noqa: E402

BASE = "https://www.example.com"
A, B, C = f"{BASE}/p/1", f"{BASE}/p/2", f"{BASE}/p/3"
SHA = "ab" * 32


def img(rule, page, image, verdict, conf=0.9, **ev):
    return Item(rule, page, "visit", subject=image, fields={"value": "x"},
                evidence={"qc_verdict": verdict, "confidence": conf, "reason": f"{rule} on {image}", **ev})


# ------------------------------------------------------------------ pure parts
def test_image_key_prefers_content_then_address():
    assert IRV.image_key(f"{BASE}/a.jpg", {"sha256": SHA}) == f"sha256:{SHA}"
    assert IRV.image_key(f"{BASE}/a.jpg", {"sha256": "nothex"}) == f"url:{BASE}/a.jpg"
    assert IRV.image_key(f"{BASE}/a.jpg", None) == f"url:{BASE}/a.jpg"


@pytest.mark.parametrize("decision, status, want", [
    ("false_positive", "open", "wont_fix"), ("intentional", "in_progress", "wont_fix"),
    ("false_positive", "fixed_pending_check", "wont_fix"), ("false_positive", "verified", None),
    ("confirmed", "wont_fix", "open"), ("confirmed", "open", None), ("needs_review", "wont_fix", "open"),
    ("resolved", "open", "fixed_pending_check"), ("resolved", "in_progress", "fixed_pending_check"), ("resolved", "verified", None),
])
def test_decision_moves_only_through_allowed_transitions(decision, status, want):
    from qc6.domain import fixes as fx
    got = IRV._target(decision, status)
    assert got == want
    if got:
        assert fx.can_move(status, got)


def test_filters_and_report_rows():
    items = [{"rule": "IMG_DISTORTED", "verdict": "confirmed", "decision": None},
             {"rule": "IMG_EXCESSIVE_CROP", "verdict": "needs_review", "decision": "false_positive"},
             {"rule": "IMG_EXCESSIVE_CROP", "verdict": "needs_review", "decision": None}]
    assert len(IRV.filter_items(items, rule="IMG_EXCESSIVE_CROP")) == 2
    assert len(IRV.filter_items(items, verdict="confirmed")) == 1
    assert len(IRV.filter_items(items, decision="none")) == 2
    assert len(IRV.filter_items(items, decision="false_positive")) == 1
    assert IRV.headline({"totals": {"images": 0}}) == "No image problems in this check."


def test_every_image_rule_is_reviewed():
    from qc6 import image_placeholders, image_qc, image_rendered, image_vision
    assert set(IRV.RULES) == (set(image_qc.RULES) | set(image_placeholders.RULES) | set(image_rendered.ALL_RULES)
                              | set(image_vision.RULES))
    assert len(IRV.RULES) == len(set(IRV.RULES))


# ------------------------------------------------------------------ PostgreSQL: summary, decisions, sync
async def _story(pool, name):
    sid, _tid, member = await site(pool, name)
    items = [img("IMG_DISTORTED", A, f"{BASE}/a.jpg", "confirmed"), img("IMG_DISTORTED", B, f"{BASE}/a.jpg", "needs_review", 0.6),
             img("IMG_EXCESSIVE_CROP", A, f"{BASE}/c.jpg", "needs_review", 0.6),
             img("IMG_DEFAULT_PLACEHOLDER", A, f"{BASE}/none-1.jpg", "confirmed", sha256=SHA),
             img("IMG_DEFAULT_PLACEHOLDER", B, f"{BASE}/none-2.jpg", "confirmed", sha256=SHA),
             Item("TITLE_OVER_PIXELS", A, "coverage", fields={"value": "600 px"})]          # not an image rule
    rid, _ = await check(pool, sid, items, {A: OK, B: OK, C: OK})
    return sid, member, rid


async def _fix(pool, sid, rule, image):
    return await pool.fetchrow("SELECT * FROM fixes WHERE site_id = $1 AND rule = $2 AND subject = $3", sid, rule, image)


def test_summary_counts_confirmed_and_needs_review_apart_and_reconciles(pg_pool):
    async def body(pool):
        sid, _m, rid = await _story(pool, "ImgSum")
        s = await IRV.summary(pool, sid, rid, items=True)
        per = {p["rule"]: p for p in s["rules"]}
        assert set(per) == {"IMG_DISTORTED", "IMG_EXCESSIVE_CROP", "IMG_DEFAULT_PLACEHOLDER"}
        d = per["IMG_DISTORTED"]
        # one image, confirmed on one page and needs review on another: the image is confirmed; findings stay apart
        assert (d["images"], d["confirmed"], d["needs_review"], d["findings_confirmed"], d["findings_needs_review"], d["pages"]) == \
            (1, 1, 0, 1, 1, 2)
        assert (per["IMG_EXCESSIVE_CROP"]["confirmed"], per["IMG_EXCESSIVE_CROP"]["needs_review"]) == (0, 1)
        t = s["totals"]
        assert (t["images"], t["confirmed"], t["needs_review"], t["needs_review_undecided"]) == (4, 3, 1, 1)
        # reconciliation: every finding of an image rule in the check is counted once, in one of the two columns
        n = await pool.fetchval("SELECT count(*) FROM findings fd JOIN fixes f ON f.id = fd.fix_id "
                                "WHERE fd.run_id = $1 AND f.rule = ANY($2::text[])", rid, list(IRV.RULES))
        assert t["findings_confirmed"] + t["findings_needs_review"] == n == 5
        assert s["items_total"] == len(s["items"]) == t["images"]
        keys = {it["image"]: it["image_key"] for it in s["items"]}
        assert keys[f"{BASE}/none-1.jpg"] == keys[f"{BASE}/none-2.jpg"] == f"sha256:{SHA}"
        assert keys[f"{BASE}/c.jpg"] == f"url:{BASE}/c.jpg"
        # the summary rows end with a total that equals the sum
        rows = IRV.summary_rows(s)
        assert rows[-1][0] == "Total" and rows[-1][3] == sum(r[3] for r in rows[:-1]) == 4
        assert len(IRV.item_rows(s)) == 4
    _go(pg_pool, body)


def test_decisions_move_fixes_never_change_qc_verdicts_and_hold_across_checks(pg_pool):
    async def body(pool):
        sid, member, rid = await _story(pool, "ImgDecide")
        crop = await _fix(pool, sid, "IMG_EXCESSIVE_CROP", f"{BASE}/c.jpg")
        out = await IRV.decide(pool, sid, member, crop["id"], "false_positive", "cropped on purpose")
        assert out["fixes_moved"] == [{"fix_id": crop["id"], "from": "open", "to": "wont_fix"}]
        assert (await _fix(pool, sid, "IMG_EXCESSIVE_CROP", f"{BASE}/c.jpg"))["status"] == "wont_fix"
        ev = await pool.fetch("SELECT kind, detail FROM fix_events WHERE fix_id = $1 ORDER BY id", crop["id"])
        assert [e["kind"] for e in ev][-2:] == ["status", "comment"] and "cropped on purpose" in ev[-1]["detail"]["text"]
        # a person confirming a needs-review problem is shown beside QC's verdict, not added to QC's confirmed count
        await IRV.decide(pool, sid, member, crop["id"], "confirmed")
        s = await IRV.summary(pool, sid, rid, items=True)
        assert (s["totals"]["confirmed"], s["totals"]["needs_review"], s["totals"]["decisions"]["confirmed"]) == (3, 1, 1)
        assert (await _fix(pool, sid, "IMG_EXCESSIVE_CROP", f"{BASE}/c.jpg"))["status"] == "open"    # reopened
        # one decision on a picture known by its content moves every address of the same picture
        ph1 = await _fix(pool, sid, "IMG_DEFAULT_PLACEHOLDER", f"{BASE}/none-1.jpg")
        out = await IRV.decide(pool, sid, member, ph1["id"], "intentional")
        assert len(out["fixes_moved"]) == 2 and out["image_key"] == f"sha256:{SHA}"
        # resolved: fixed, pending check (never verified by a person)
        d = await _fix(pool, sid, "IMG_DISTORTED", f"{BASE}/a.jpg")
        await IRV.decide(pool, sid, member, d["id"], "resolved")
        assert (await _fix(pool, sid, "IMG_DISTORTED", f"{BASE}/a.jpg"))["status"] == "fixed_pending_check"
        # a later check finds the placeholders again; someone reopened one meanwhile -> sync puts it back to won't fix
        await services.update_fix(pool, ph1["id"], member, status="open")
        rid2, _ = await check(pool, sid, [img("IMG_DEFAULT_PLACEHOLDER", A, f"{BASE}/none-1.jpg", "confirmed", sha256=SHA)],
                              {A: OK, B: OK, C: OK})
        assert await IRV.sync(pool, sid, rid2) == 1
        assert (await _fix(pool, sid, "IMG_DEFAULT_PLACEHOLDER", f"{BASE}/none-1.jpg"))["status"] == "wont_fix"
        assert await IRV.sync(pool, sid, rid2) == 0                       # nothing left to move: idempotent
        s2 = await IRV.summary(pool, sid, rid2, items=True)
        assert s2["items"][0]["decision"] == "intentional"                # the decision is shown in the later check
        with pytest.raises(IRV.ReviewError):
            await IRV.decide(pool, sid, member, d["id"], "verified")
        other = await pool.fetchval("SELECT id FROM fixes WHERE site_id = $1 AND rule = 'TITLE_OVER_PIXELS'", sid)
        with pytest.raises(KeyError):
            await IRV.decide(pool, sid, member, other, "false_positive")    # not an image rule
    _go(pg_pool, body)


def test_bulk_decision_decides_each_picture_once_in_one_transaction(pg_pool):
    async def body(pool):
        sid, member, rid = await _story(pool, "ImgBulk")
        crop = await _fix(pool, sid, "IMG_EXCESSIVE_CROP", f"{BASE}/c.jpg")
        ph1 = await _fix(pool, sid, "IMG_DEFAULT_PLACEHOLDER", f"{BASE}/none-1.jpg")
        ph2 = await _fix(pool, sid, "IMG_DEFAULT_PLACEHOLDER", f"{BASE}/none-2.jpg")
        other = await pool.fetchval("SELECT id FROM fixes WHERE site_id = $1 AND rule = 'TITLE_OVER_PIXELS'", sid)
        out = await IRV.decide_many(pool, sid, member, [crop["id"], ph1["id"], ph2["id"], ph1["id"], other, 999999],
                                    "intentional", "  shop design  ")
        # the two addresses of one picture (same content) are one decision; the non-image and unknown ids are refused
        assert sorted((i["rule"], tuple(i["fix_ids"])) for i in out["images"]) == sorted(
            [("IMG_EXCESSIVE_CROP", (crop["id"],)), ("IMG_DEFAULT_PLACEHOLDER", (ph1["id"], ph2["id"]))])
        assert [r["fix_id"] for r in out["refused"]] == [other, 999999] and out["note"] == "shop design"
        assert sorted(m["fix_id"] for m in out["fixes_moved"]) == sorted([crop["id"], ph1["id"], ph2["id"]])
        assert {(await _fix(pool, sid, r, u))["status"] for r, u in (("IMG_EXCESSIVE_CROP", f"{BASE}/c.jpg"),
                ("IMG_DEFAULT_PLACEHOLDER", f"{BASE}/none-1.jpg"), ("IMG_DEFAULT_PLACEHOLDER", f"{BASE}/none-2.jpg"))} == {"wont_fix"}
        assert await pool.fetchval("SELECT count(*) FROM image_reviews WHERE site_id = $1", sid) == 2
        s = await IRV.summary(pool, sid, rid, items=True)
        # counted per image problem: the one placeholder picture is two problems (two addresses), so 3 problems
        assert s["totals"]["decisions"]["intentional"] == 3 and (s["totals"]["confirmed"], s["totals"]["needs_review"]) == (3, 1)
        assert (await _fix(pool, sid, "IMG_DISTORTED", f"{BASE}/a.jpg"))["status"] == "open"        # not picked
        # the same as one decision at a time: reopening in bulk moves them back
        out = await IRV.decide_many(pool, sid, member, [crop["id"], ph1["id"]], "needs_review")
        assert len(out["fixes_moved"]) == 3 and all(m["to"] == "open" for m in out["fixes_moved"])
        for bad in ([], list(range(1, IRV.BULK_MAX + 2))):
            with pytest.raises(IRV.ReviewError):
                await IRV.decide_many(pool, sid, member, bad, "confirmed")
        with pytest.raises(IRV.ReviewError):
            await IRV.decide_many(pool, sid, member, [crop["id"]], "verified")
        # all or nothing: a failure part way leaves no decision and no moved fix
        real = IRV._record
        calls = []

        async def boom(conn, *a, **k):
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError("stop")
            return await real(conn, *a, **k)
        IRV._record = boom
        try:
            with pytest.raises(RuntimeError):
                await IRV.decide_many(pool, sid, member, [crop["id"], ph1["id"]], "false_positive")
        finally:
            IRV._record = real
        rows = await pool.fetch("SELECT decision FROM image_reviews WHERE site_id = $1", sid)
        assert {r["decision"] for r in rows} == {"needs_review"}
        assert (await _fix(pool, sid, "IMG_EXCESSIVE_CROP", f"{BASE}/c.jpg"))["status"] == "open"
    _go(pg_pool, body)


def test_workbooks_and_pdf_show_the_same_figures(pg_pool, tmp_path):
    """A real crawl of the fixture site, with image problems of that check added: the full audit workbook, the
    management workbook and the technical PDF section give the same figures as the summary."""
    import openpyxl
    from fixture_site import FixtureSite
    from qc6 import export, seo_report_render, smt_report
    from qc6.settings import settings
    from qc6.workers import analysis
    from qc6.workers.runner import execute_run
    settings.data_dir = str(tmp_path)
    srv = FixtureSite()

    async def body(pool):
        ws = await services.create_workspace(pool, "ImgReport", "r@imgreport.test", "Rae")
        sid = await services.create_site(pool, ws["workspace_id"], "ImgReport", srv.base, {"rate_rps": 40})
        pages = [f"{srv.base}/product/{i}" for i in range(3)]
        rid = await services.start_run(pool, sid, "coverage", {"urls": pages, "images": False})
        await execute_run(pool, rid)
        await analysis.apply(pool, rid, sid, [
            img("IMG_DISTORTED", pages[0], f"{srv.base}/a.jpg", "confirmed"),
            img("IMG_DISTORTED", pages[1], f"{srv.base}/a.jpg", "needs_review", 0.6),
            img("IMG_EXCESSIVE_CROP", pages[0], f"{srv.base}/c.jpg", "needs_review", 0.6),
            img("IMG_UPSCALE_BLUR", pages[2], f"{srv.base}/u.jpg", "confirmed")])
        s = await IRV.summary(pool, sid, rid, items=True, items_max=None)
        assert (s["totals"]["images"], s["totals"]["confirmed"], s["totals"]["needs_review"]) == (3, 2, 1)
        site_row = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
        wb = openpyxl.load_workbook(io.BytesIO(await export.workbook_bytes(pool, site_row, rid)), read_only=True)
        assert "Image QC" in wb.sheetnames and "Image QC problems" in wb.sheetnames
        got = [list(r) for r in wb["Image QC"].iter_rows(values_only=True)]
        assert got[0] == IRV.SUMMARY_HEADER and got[-1][0] == "Total" and got[-1][3:6] == [3, 2, 1]
        assert len(list(wb["Image QC problems"].iter_rows(values_only=True))) == 1 + 3
        path = await smt_report.report_file(pool, site_row, rid)
        assert path
        wb2 = None
        try:
            wb2 = openpyxl.load_workbook(path, read_only=True)
            got2 = [list(r) for r in wb2["Image QC"].iter_rows(values_only=True)]
            assert got2[-1][3:6] == [3, 2, 1]
            items = [list(r) for r in wb2["Image QC Problems"].iter_rows(values_only=True)]
            assert items[0] == IRV.ITEMS_HEADER and len(items) == 4
            assert sorted(r[2] for r in items[1:]) == ["Confirmed by QC"] * 2 + ["Needs manual review"]
        finally:
            if wb2 is not None:
                wb2.close()                   # a read-only workbook keeps its file open; Windows can't delete an open file
            os.unlink(path)
        html = seo_report_render._image_qc({"image_qc": s}, technical=True)
        assert "Image QC" in html and "need manual review" in html and "IMG_<wbr>EXCESSIVE_<wbr>CROP" in html
        assert seo_report_render._image_qc({"image_qc": {"rules": [], "totals": {}}}, technical=True) == ""
        assert "What QC measured" not in seo_report_render._image_qc({"image_qc": s}, technical=False)  # executive: summary only
        # a check without image problems adds no management sheet
        rid2 = await services.start_run(pool, sid, "coverage", {"urls": pages[:1], "images": False})
        await execute_run(pool, rid2)
        path = await smt_report.report_file(pool, site_row, rid2)
        wb3 = openpyxl.load_workbook(path, read_only=True)
        try:
            assert "Image QC" not in wb3.sheetnames
        finally:
            wb3.close()
            os.unlink(path)
    try:
        _go(pg_pool, body)
    finally:
        srv.close()


# ------------------------------------------------------------------ the API
H = {"X-QC-Requested-With": "qc6"}


@pytest.fixture(scope="module")
def env(migrated):
    import asyncpg
    from qc6.db.pool import _init

    async def seed():
        c = await asyncpg.connect(migrated)
        await c.execute("TRUNCATE workspaces CASCADE")
        await c.close()
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=3, init=_init)
        try:
            ws = await services.create_workspace(pool, "Shop", "owner@review.test", "Owner")
            sid = await services.create_site(pool, ws["workspace_id"], "Shop", BASE, {})
            await services.add_member(pool, ws["workspace_id"], "viewer@review.test", "Vee", "viewer")
            await services.create_workspace(pool, "Other", "owner@other-review.test", "Oth")
            rid, _ = await check(pool, sid, [img("IMG_EXCESSIVE_CROP", A, f"{BASE}/c.jpg", "needs_review", 0.6),
                                             img("IMG_DISTORTED", A, f"{BASE}/a.jpg", "confirmed")], {A: OK})
            fid = await pool.fetchval("SELECT id FROM fixes WHERE site_id = $1 AND rule = 'IMG_EXCESSIVE_CROP'", sid)
            return sid, rid, fid
        finally:
            await pool.close()
    sid, rid, fid = asyncio.run(seed())
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    with TestClient(app) as c:
        yield c, sid, rid, fid


def test_image_qc_api(env):
    c, sid, rid, fid = env
    base = f"/api/v2/sites/{sid}/image-qc"
    r = c.get(base, headers=H)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["run_id"] == rid and d["totals"]["images"] == 2 and d["can_edit"] is True and len(d["items"]) == 2
    assert [i["rule"] for i in c.get(base, params={"verdict": "needs_review"}, headers=H).json()["items"]] == ["IMG_EXCESSIVE_CROP"]
    assert c.get(base, params={"verdict": "bogus"}, headers=H).status_code == 422
    assert c.get(base, params={"run": 999999}, headers=H).status_code == 404
    r = c.post(f"{base}/{fid}/review", json={"decision": "false_positive", "note": "intended crop"}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["fixes_moved"][0]["to"] == "wont_fix"
    d = c.get(base, params={"decision": "false_positive"}, headers=H).json()
    assert [i["fix_id"] for i in d["items"]] == [fid] and d["items"][0]["decision_note"] == "intended crop"
    assert d["totals"]["needs_review"] == 1                              # still needs review by QC's verdict
    assert c.post(f"{base}/{fid}/review", json={"decision": "done"}, headers=H).status_code == 400
    assert c.post(f"{base}/999999/review", json={"decision": "confirmed"}, headers=H).status_code == 404
    viewer = {**H, "X-QC-User": "viewer@review.test"}
    assert c.get(base, headers=viewer).json()["can_edit"] is False
    assert c.post(f"{base}/{fid}/review", json={"decision": "confirmed"}, headers=viewer).status_code == 403
    stranger = {**H, "X-QC-User": "owner@other-review.test"}
    assert c.get(base, headers=stranger).status_code in (403, 404)
    assert c.post(f"{base}/{fid}/review", json={"decision": "confirmed"}, headers=stranger).status_code in (403, 404)
    # many at once
    dist = next(i["fix_id"] for i in c.get(base, headers=H).json()["items"] if i["rule"] == "IMG_DISTORTED")
    r = c.post(f"{base}/reviews", json={"fix_ids": [fid, dist, 999999], "decision": "confirmed"}, headers=H)
    assert r.status_code == 200, r.text
    assert len(r.json()["images"]) == 2 and r.json()["refused"] == [{"fix_id": 999999, "why": "not an image problem of this site"}]
    assert [m["fix_id"] for m in r.json()["fixes_moved"]] == [fid]                 # the won't-fix crop reopens
    assert c.post(f"{base}/reviews", json={"fix_ids": [], "decision": "confirmed"}, headers=H).status_code == 422
    assert c.post(f"{base}/reviews", json={"fix_ids": list(range(1, 202)), "decision": "confirmed"}, headers=H).status_code == 422
    assert c.post(f"{base}/reviews", json={"fix_ids": [fid], "decision": "done"}, headers=H).status_code == 400
    assert c.post(f"{base}/reviews", json={"fix_ids": [fid], "decision": "confirmed"}, headers=viewer).status_code == 403
    assert c.post(f"{base}/reviews", json={"fix_ids": [fid], "decision": "confirmed"}, headers=stranger).status_code in (403, 404)
