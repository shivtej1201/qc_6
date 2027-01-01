"""Problem history in the Excel reports: each problem of this check and of the previous one, compared (new, still
open from before, came back after a fix, fixed in this check, not found in this check), with its age, the checks it
was found in, its pages before and now, and its type; and a summary by severity, age and type (PostgreSQL)."""
import io
import os

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import problem_history as PH  # noqa: E402
from test_fix_verification import A, B, C, OK, TIMEOUT, page_item, tpl_item  # noqa: E402
from test_fix_verification import _check as check, _go, _site as site  # noqa: E402


async def _age(pool, rid, days):
    await pool.execute("UPDATE runs SET started_at = now() - make_interval(days => $2), "
                       "finished_at = now() - make_interval(days => $2) WHERE id = $1", rid, days)


async def _story(pool):
    """Check 1 (40 days ago): A, B, C too long. Check 2 (10 days ago): A, C. Check 3 (now): A, B again, and a
    template problem on A and B for the first time; C is confirmed fixed."""
    sid, tid, _ = await site(pool, "Hist")
    r1, _ = await check(pool, sid, [page_item(A), page_item(B), page_item(C)], {A: OK, B: OK, C: OK})
    await _age(pool, r1, 40)
    r2, _ = await check(pool, sid, [page_item(A), page_item(C)], {A: OK, B: OK, C: OK})
    await _age(pool, r2, 10)
    r3, _ = await check(pool, sid, [page_item(A), page_item(B), tpl_item(A, tid), tpl_item(B, tid)], {A: OK, B: OK, C: OK})
    return sid, tid, (r1, r2, r3)


async def _rows_by_url(pool, h):
    """Problem no. -> example page, to tell the three page problems apart."""
    ids = [r[0] for r in h["rows"]]
    ex = {r["id"]: r["example_url"] for r in await pool.fetch("SELECT id, example_url FROM fixes WHERE id = ANY($1::bigint[])", ids)}
    out = {}
    for r in h["rows"]:
        d = dict(zip(PH.HEADER, r))
        out[(d["Rule"], ex[d["Problem no."]] if d["Rule"] == "TITLE_OVER_PIXELS" else None)] = d
    return out


def test_compared_with_the_previous_check(pg_pool):
    async def body(pool):
        sid, tid, (r1, r2, r3) = await _story(pool)
        site_row = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
        h = await PH.history(pool, site_row, r3)
        assert h["previous"] == r2
        rows = await _rows_by_url(pool, h)
        a, b, c = rows[("TITLE_OVER_PIXELS", A)], rows[("TITLE_OVER_PIXELS", B)], rows[("TITLE_OVER_PIXELS", C)]
        t = rows[("TITLE_MISSING", None)]
        # A: found in all three checks, still not resolved, 40 days old
        assert (a["Compared with the previous check"], a["Checks found in"], a["Checks in a row"], a["Age (days)"]) == \
            (PH.STILL, 3, 3, 40)
        assert (a["Pages in previous check"], a["Pages now"], a["Change in pages"], a["Trend"]) == (1, 1, 0, "Same")
        # B: fixed in check 2, back in check 3
        assert (b["Compared with the previous check"], b["Checks found in"], b["Checks in a row"], b["Age (days)"]) == \
            (PH.BACK, 2, 1, 40)
        assert (b["Pages in previous check"], b["Pages now"], b["Change in pages"]) == (0, 1, 1)
        # C: confirmed fixed by this check; its age is how long it was open (check 1 to check 2)
        assert (c["Compared with the previous check"], c["Status now"], c["Checks found in"], c["Age (days)"]) == \
            (PH.FIXED, "verified", 2, 30)
        assert (c["Pages in previous check"], c["Pages now"], c["Change in pages"]) == (1, 0, -1)
        # the template problem: new, on two pages, type from the rule's area
        assert (t["Compared with the previous check"], t["Age (days)"], t["Pages now"], t["Pages in previous check"]) == \
            (PH.NEW, 0, 2, 0)
        assert t["Type"] == "Content" and t["Severity"] in ("Critical", "High", "Medium", "Low")
        # order: still open, came back, new, fixed
        assert [r[5] for r in h["rows"]] == [PH.STILL, PH.BACK, PH.NEW, PH.FIXED]
        assert h["counts"] == {PH.STILL: 1, PH.BACK: 1, PH.NEW: 1, PH.FIXED: 1}
        assert PH.headline(h) == (f"Compared with check #{r2}: 1 new, 1 still open from before, 1 came back, 1 fixed, "
                                  "0 not found in this check")
        s = {(x[0], x[1]): dict(zip(PH.SUMMARY_HEADER, x)) for x in h["summary"]}
        lab = f"Compared with check #{r2}"
        assert s[(lab, "All problems open now")]["All problems"] == 3
        assert s[(lab, "All problems open now")]["Page x problem pairs now"] == 4
        assert s[(lab, PH.GONE)]["All problems"] == 0                       # listed, with 0, so nothing is hidden
        assert s[(lab, PH.GONE)]["Page x problem pairs in previous check"] == 0    # 0, not blank: there is a check before
        assert s[("Age of problems open now", "31-90 days")]["All problems"] == 2
        assert s[("Age of problems open now", "0-7 days")]["All problems"] == 1
        assert s[("Open problems by type", "Content")]["All problems"] == 3
        assert s[("Fixed in this check by type", "Content")]["All problems"] == 1
    _go(pg_pool, body)


def test_not_found_is_never_called_fixed(pg_pool):
    async def body(pool):
        sid, tid, (r1, r2, r3) = await _story(pool)
        # check 4: page A times out, so its problem isn't found but can't be confirmed fixed
        r4, _ = await check(pool, sid, [page_item(B), tpl_item(A, tid), tpl_item(B, tid)], {A: TIMEOUT, B: OK, C: OK})
        h = await PH.history(pool, dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid)), r4)
        rows = await _rows_by_url(pool, h)
        a = rows[("TITLE_OVER_PIXELS", A)]
        assert a["Compared with the previous check"] == PH.GONE and a["Status now"] == "open"
        assert rows[("TITLE_OVER_PIXELS", B)]["Compared with the previous check"] == PH.STILL
        assert rows[("TITLE_MISSING", None)]["Trend"] == "Same"
        assert ("TITLE_OVER_PIXELS", C) not in rows                            # in neither check: not listed
    _go(pg_pool, body)


def test_spot_check_and_first_check(pg_pool):
    async def body(pool):
        sid, tid, _ = await site(pool, "First")
        r1, _ = await check(pool, sid, [page_item(A)], {A: OK, B: OK})
        s = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
        h = await PH.history(pool, s, r1)
        assert h["previous"] is None and [r[5] for r in h["rows"]] == [PH.ONLY]
        assert PH.headline(h) == "No earlier check to compare with: 1 problems found in this check"
        assert dict(zip(PH.HEADER, h["rows"][0]))["Pages in previous check"] == ""
        spot, _ = await check(pool, sid, [page_item(A)], {A: OK}, spot=[A])
        hs = await PH.history(pool, s, spot)
        assert hs["previous"] is None and [r[5] for r in hs["rows"]] == [PH.ONLY]
        assert dict(zip(PH.HEADER, hs["rows"][0]))["Checks found in"] == 2
        empty_site, _, _ = await site(pool, "Clean")
        r0, _ = await check(pool, empty_site, [], {A: OK})
        he = await PH.history(pool, dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", empty_site)), r0)
        assert he["rows"] == [] and he["summary"][0][1] == PH.ONLY
    _go(pg_pool, body)


def test_in_the_full_audit_workbook(pg_pool, tmp_path):
    async def body(pool):
        import openpyxl
        from qc6 import export
        from qc6.settings import settings
        settings.data_dir = str(tmp_path)
        sid, tid, (r1, r2, r3) = await _story(pool)
        s = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
        wb = openpyxl.load_workbook(io.BytesIO(await export.workbook_bytes(pool, s, r3)), read_only=True)
        assert "History Summary" in wb.sheetnames and "Problem History" in wb.sheetnames
        assert wb.sheetnames.index("QC Problems") < wb.sheetnames.index("History Summary") < wb.sheetnames.index("Problem History")
        hist = list(wb["Problem History"].iter_rows(values_only=True))
        assert list(hist[0]) == PH.HEADER and len(hist) == 5
        assert [r[5] for r in hist[1:]] == [PH.STILL, PH.BACK, PH.NEW, PH.FIXED]
        first = dict(zip(PH.HEADER, hist[1]))
        assert first["Age (days)"] == 40 and first["First found"].__class__.__name__ == "datetime"   # a real date cell
        summ = list(wb["History Summary"].iter_rows(values_only=True))
        assert list(summ[0]) == PH.SUMMARY_HEADER
        exec_rows = [r for r in wb["Executive Summary"].iter_rows(values_only=True) if r and r[0] == "Compared with earlier checks"]
        assert exec_rows and exec_rows[0][1].startswith(f"Compared with check #{r2}: 1 new, 1 still open from before")
    _go(pg_pool, body)


@pytest.mark.parametrize("days, band", [(0, "0-7 days"), (7, "0-7 days"), (8, "8-30 days"), (90, "31-90 days"),
                                        (180, "91-180 days"), (181, "Over 180 days"), (None, None)])
def test_age_bands(days, band):
    assert PH._band(days) == band


def test_real_checks_in_the_management_report(pg_pool, tmp_path, monkeypatch):
    """Two real crawls of the fixture site (3 product pages, then 6): check 2's management report lists each problem
    still open from check 1 with its pages then and now."""
    import openpyxl
    from fixture_site import FixtureSite
    from qc6 import services, smt_report
    from qc6.settings import settings
    from qc6.workers.runner import execute_run
    settings.data_dir = str(tmp_path)
    srv = FixtureSite()

    async def body(pool):
        ws = await services.create_workspace(pool, "Real", "r@hist.test", "Rae")
        sid = await services.create_site(pool, ws["workspace_id"], "Real", srv.base, {"rate_rps": 40})

        async def crawl(n):
            rid = await services.start_run(pool, sid, "coverage", {"urls": [f"{srv.base}/product/{i}" for i in range(n)],
                                                                   "images": False})
            await execute_run(pool, rid)
            return rid
        r1 = await crawl(3)
        r2 = await crawl(6)
        s = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
        h = await PH.history(pool, s, r2)
        assert h["previous"] == r1 and h["rows"]
        page_scoped = {r["id"] for r in await pool.fetch("SELECT id FROM fixes WHERE site_id = $1 AND scope = 'page'", sid)}
        for r in h["rows"]:
            d = dict(zip(PH.HEADER, r))
            in1 = await pool.fetchval("SELECT count(DISTINCT page_url) FROM findings WHERE run_id = $1 AND fix_id = $2", r1, r[0])
            in2 = await pool.fetchval("SELECT count(DISTINCT page_url) FROM findings WHERE run_id = $1 AND fix_id = $2", r2, r[0])
            want = {PH.STILL} if in1 and in2 else {PH.NEW} if in2 else {PH.FIXED, PH.GONE}
            assert d["Compared with the previous check"] in want, (d, in1, in2)
            assert d["Checks found in"] == (1 if not in1 or not in2 else 2)
            if r[0] in page_scoped or not await pool.fetchval("SELECT EXISTS (SELECT 1 FROM fix_counts WHERE run_id = $1)", r2):
                assert (d["Pages in previous check"], d["Pages now"]) == (in1, in2)
        assert any(dict(zip(PH.HEADER, r))["Trend"] == "Growing" for r in h["rows"])      # 3 product pages -> 6
        path = await smt_report.report_file(pool, s, r2)
        try:
            wb = openpyxl.load_workbook(path, read_only=True)
            assert wb.sheetnames.index("Tickets") < wb.sheetnames.index("History Summary") < wb.sheetnames.index("Problem History")
            got = [list(x) for x in wb["Problem History"].iter_rows(values_only=True)]
            assert got[0] == PH.HEADER and len(got) == len(h["rows"]) + 1
            assert [g[0] for g in got[1:]] == [r[0] for r in h["rows"]]
            dash = [c for row in wb["Dashboard"].iter_rows(values_only=True) for c in row if isinstance(c, str)]
            assert any(c.startswith(f"•  Compared with check #{r1}: ") and c.endswith("(sheet Problem History).") for c in dash)
            wb.close()
        finally:
            os.unlink(path)
        # more problems than the management report lists: the first ones, and a note with the total (never cut silently)
        monkeypatch.setattr(smt_report, "HISTORY_ROWS_MAX", 3)
        path = await smt_report.report_file(pool, s, r2)
        try:
            wb = openpyxl.load_workbook(path, read_only=True)
            got = [list(x) for x in wb["Problem History"].iter_rows(values_only=True)]
            assert [g[0] for g in got[1:4]] == [r[0] for r in h["rows"][:3]]
            assert any(isinstance(c, str) and c.startswith(f"Showing 3 of {len(h['rows']):,} problems") for g in got[4:] for c in g)
            summ = {(x[0], x[1]): x for x in wb["History Summary"].iter_rows(values_only=True)}
            assert summ[(f"Compared with check #{r1}", "All problems open now")][6] == len(h["rows"])   # counts them all
            wb.close()
        finally:
            os.unlink(path)
    try:
        _go(pg_pool, body)
    finally:
        srv.close()
