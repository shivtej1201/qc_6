"""Phase 3.2: the executive report states the stored formula and can be built for one check; the score is explained.

G2: the PDF footer said qcv6-health-1.0 (the formula is 2.0) and always showed the site's current problems, even for an
older check. G3: snapshots kept only the score and areas, so "why is Technical 62" had no answer. The formula and weights
are unchanged: compute() is guarded by a golden test, and explain() must re-add to exactly what compute() gives.
"""
import random

import pytest

from qc6 import report
from qc6.domain import score as S
from qc6.workers import analysis
from qc6.workers.analysis import Item
from test_fix_verification import A, B, C, OK, _go, _pages, _run, _site  # noqa: F401
from conftest import migrated, pg_pool  # noqa: F401

FIXES = [{"severity": "critical", "dimension": "technical", "pages_affected": 40},
         {"severity": "high", "dimension": "links", "pages_affected": 130},
         {"severity": "medium", "dimension": "experience", "pages_affected": 7},
         {"severity": "low", "dimension": "nonsense", "pages_affected": 99},
         {"severity": "weird", "dimension": "content", "pages_affected": 25},
         {"severity": "high", "dimension": "security", "pages_affected": 200}]


def test_compute_is_unchanged():
    """Golden: the same inputs give byte-identical output to before Phase 3.2 (formula and weights untouched)."""
    assert S.compute(100, FIXES) == {
        "formula": "qcv6-health-2.0", "score": 55.2,
        "dimensions": {"technical": 45.1, "links": 30.0, "content": 96.2, "performance": 97.2, "security": 30.0},
        "weights": {"technical": 0.35, "links": 0.25, "content": 0.2, "performance": 0.1, "security": 0.1}}
    assert S.compute(0, FIXES) == {"formula": "qcv6-health-2.0", "score": None, "dimensions": {}}


@pytest.mark.parametrize("seed", range(25))
def test_explain_re_adds_to_compute(seed):
    rnd = random.Random(seed)
    total = rnd.randint(1, 500)
    fixes = [{"id": i, "rule": f"R{i}", "title": f"Fix {i}", "severity": rnd.choice(["critical", "high", "medium", "low"]),
              "dimension": rnd.choice(["technical", "links", "content", "performance", "security", "experience", "x"]),
              "pages_affected": rnd.randint(0, total * 2)} for i in range(rnd.randint(0, 40))]
    sc, ex = S.compute(total, fixes), S.explain(total, fixes, top=3)
    assert ex["formula"] == sc["formula"] and ex["pages_total"] == total and set(ex["dimensions"]) == set(sc["dimensions"])
    assert sum(d["fixes"] for d in ex["dimensions"].values()) == len(fixes)
    for k, d in ex["dimensions"].items():
        assert d["score"] == sc["dimensions"][k]                                  # the same area score
        assert d["weight"] == S.WEIGHTS[k] and len(d["top"]) == min(3, d["fixes"]) and d["other"]["fixes"] == d["fixes"] - len(d["top"])
        assert abs(sum(t["points"] for t in d["top"]) + d["other"]["points"] - d["points_lost"]) < 0.05   # re-adds
        assert d["capped"] == (d["points_lost"] > 100) and (d["score"] == 0.0) >= d["capped"]
        assert [t["points"] for t in d["top"]] == sorted((t["points"] for t in d["top"]), reverse=True)
        assert all(t["points"] >= d["other"]["points"] / max(1, d["other"]["fixes"]) - 0.01 for t in d["top"])


def test_explain_names_fixes_and_folds_experience():
    ex = S.explain(100, [{"id": 7, "rule": "CLS_HIGH", "title": "Layout shifts", "severity": "high", "dimension": "experience",
                          "pages_affected": 50}])
    perf = ex["dimensions"]["performance"]
    assert perf["top"] == [{"fix_id": 7, "rule": "CLS_HIGH", "title": "Layout shifts", "severity": "high", "pages_affected": 50,
                            "points": 35.0}] and perf["score"] == 65.0
    assert S.explain(0, FIXES)["dimensions"] == {}


def test_footer_states_the_stored_formula():
    """No report states a formula other than the one stored with the snapshot it shows."""
    import inspect
    assert "qcv6-health-1.0" not in inspect.getsource(report)
    base = {"site": {"name": "S", "base_url": "https://s.test"}, "compare": None, "opps": None, "fixes": [],
            "indexability": None, "run": {"id": 9, "finished_at": "2026-12-16", "summary": {}}, "explain": None,
            "insights": {"score": {"points": []}, "headlines": [], "page_types": {"items": []}, "journeys": {"items": []},
                         "visits": {}, "time_to_verify": {"count": 0},
                         "backlog": {"by_severity": [], "unowned": 0}}}
    snap = {"run_id": 9, "score": 71.0, "dimensions": {}, "formula": "qcv6-health-9.9"}
    assert "formula qcv6-health-9.9" in report.render_html({**base, "snapshot": snap})
    out = report.render_html({**base, "snapshot": None})
    assert "This check has no health score" in out and "qcv6-health" not in out


async def _report_world(pool):
    """Check 1: a high title problem on A and B. Check 2: A fixed, a critical problem on C. Snapshots as the worker
    takes them (analysis.snapshot_score), so check 1's snapshot holds check 1's open fixes."""
    sid, tid, _ = await _site(pool, "Report32")
    site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
    pages = {A: OK, B: OK, C: OK}
    r1 = await _run(pool, sid)
    await _pages(pool, r1, pages)
    await analysis.apply(pool, r1, sid, [Item("TITLE_OVER_PIXELS", u, "coverage", fields={"value": "600 px"}) for u in (A, B)])
    await analysis.close_run(pool, r1, sid, ["coverage"], complete=True, pages=set(pages), outcomes={}, judge_cross_page=True)
    s1 = await analysis.snapshot_score(pool, r1, sid, 3)
    r2 = await _run(pool, sid)
    await _pages(pool, r2, pages)
    await analysis.apply(pool, r2, sid, [Item("TITLE_OVER_PIXELS", B, "coverage", fields={"value": "600 px"}),
                                         Item("CANONICAL_MISSING", C, "coverage")])
    await analysis.close_run(pool, r2, sid, ["coverage"], complete=True, pages=set(pages), outcomes={}, judge_cross_page=True)
    s2 = await analysis.snapshot_score(pool, r2, sid, 3)
    return sid, site, r1, r2, s1, s2


def test_snapshot_stores_the_explanation(pg_pool):
    async def body(pool):
        sid, site, r1, r2, s1, s2 = await _report_world(pool)
        rows = {r["run_id"]: r for r in await pool.fetch("SELECT run_id, score, dimensions, explain FROM score_snapshots "
                                                         "WHERE site_id = $1", sid)}
        return r1, r2, s1, s2, rows
    r1, r2, s1, s2, rows = _go(pg_pool, body)
    assert s1["score"] != s2["score"]
    for rid, sc in ((r1, s1), (r2, s2)):
        ex = rows[rid]["explain"]
        assert rows[rid]["score"] == sc["score"] and ex["formula"] == sc["formula"] and ex["pages_total"] == 3
        assert {k: v["score"] for k, v in ex["dimensions"].items()} == sc["dimensions"] == rows[rid]["dimensions"]
    names = lambda rid: {t["rule"] for d in rows[rid]["explain"]["dimensions"].values() for t in d["top"]}
    assert "CANONICAL_MISSING" not in names(r1) and "CANONICAL_MISSING" in names(r2)


def test_report_for_an_older_check_shows_that_check(pg_pool):
    """A report for check 1 built after check 2 exists shows check 1's score, explanation and problems; the default
    report shows check 2 with today's fixes."""
    async def body(pool):
        sid, site, r1, r2, s1, s2 = await _report_world(pool)
        old = await report.gather(pool, site, run_id=r1)
        now = await report.gather(pool, site)
        with pytest.raises(ValueError):
            await report.gather(pool, site, run_id=r2 + 1000)
        other, _, _ = await _site(pool, "Report32Other")
        orun = await _run(pool, other)
        with pytest.raises(ValueError):                                          # another site's check
            await report.gather(pool, site, run_id=orun)
        spot = await _run(pool, sid, spot=[A])
        with pytest.raises(ValueError):                                          # a spot check isn't a whole-site check
            await report.gather(pool, site, run_id=spot)
        return r1, r2, s1, s2, old, now, report.render_html(old), report.render_html(now)
    r1, r2, s1, s2, old, now, h_old, h_now = _go(pg_pool, body)
    assert old["run"]["id"] == r1 and old["snapshot"]["run_id"] == r1 and old["snapshot"]["score"] == s1["score"]
    assert {k: v["score"] for k, v in old["explain"]["dimensions"].items()} == s1["dimensions"]
    assert [p["run_id"] for p in old["insights"]["score"]["points"]] == [r1]                 # no later check in its trend
    assert sorted(f["pages_affected"] for f in old["fixes"]) == [1, 1]          # one page-scoped fix each on A and B
    assert all(f["owner"] is None and f["status"] is None for f in old["fixes"])
    sev_old = {x["severity"]: x for x in old["insights"]["backlog"]["by_severity"]}
    assert sev_old["critical"]["open"] == 0 and sum(x["open"] for x in sev_old.values()) == 2    # check 2's critical not in it
    assert old["compare"] is None and old["historical"] is True
    assert now["run"]["id"] == r2 and now["snapshot"]["score"] == s2["score"] and now["compare"]["a"]["id"] == r1
    assert f"check #{r1}" in h_old and f"Problems seen in check #{r1}" in h_old and f"check #{r2}" not in h_old
    assert f"<b>{round(s1['score'])}</b><span>health out of 100" in h_old
    assert f"<b>{round(s2['score'])}</b><span>health out of 100" in h_now and "Open fixes" in h_now
    for h in (h_old, h_now):
        assert "What the score is made of" in h and f"formula {S.FORMULA}" in h and "qcv6-health-1.0" not in h
    assert "Owner" not in h_old and "Owner" in h_now


def test_report_without_a_stored_breakdown(pg_pool):
    """A snapshot from before migration 031 (explain NULL) says so instead of inventing a breakdown."""
    async def body(pool):
        sid, site, r1, r2, *_ = await _report_world(pool)
        await pool.execute("UPDATE score_snapshots SET explain = NULL WHERE run_id = $1", r1)
        return report.render_html(await report.gather(pool, site, run_id=r1))
    assert "The breakdown wasn't stored for this check" in _go(pg_pool, body)


def _down_031():
    import os
    sql = open(os.path.join(os.path.dirname(S.__file__), "..", "db", "migrations", "031_score_explain.sql")).read()
    sql = sql.split("-- Rollback:", 1)[1].split("\n\n", 1)[0]
    return "\n".join(line.strip().lstrip("-").strip() for line in sql.splitlines())


def test_migration_031_upgrade_downgrade_reupgrade_with_data(migrated):
 feature/qc6-phase3-2-report-score
    """Fresh database: 031 applies last. At 030 with score snapshots: upgrade keeps them (explain NULL), the header's
    """Fresh database: 031 applies (in order; later migrations may follow). At 030 with score snapshots: upgrade keeps them (explain NULL), the header's
 main
    rollback SQL drops only the column, re-upgrade is clean; migrate is a no-op when up to date."""
    import asyncio
    import asyncpg
    from qc6.db.migrate import migrate
    from test_remap_identity import _db
    dsn, admin = _db(migrated, "qc6_mig031")

    async def snaps(c):
        return [tuple(r) for r in await c.fetch("SELECT run_id, formula, score, dimensions::text FROM score_snapshots ORDER BY id")]

    async def main():
        c = await asyncpg.connect(admin)
        await c.execute("DROP DATABASE IF EXISTS qc6_mig031")
        await c.close()
        applied = await migrate(dsn)
 feature/qc6-phase3-2-report-score
        assert applied[-1] == "031_score_explain.sql" and await migrate(dsn) == []

        assert "031_score_explain.sql" in applied and applied == sorted(applied) and await migrate(dsn) == []  # 032+ may follow
 main
        c = await asyncpg.connect(dsn)
        try:
            assert await c.fetchval("SELECT data_type FROM information_schema.columns WHERE table_name = 'score_snapshots' "
                                    "AND column_name = 'explain'") == "jsonb"
            await c.execute(_down_031())                                 # now exactly at 030
            assert not await c.fetchval("SELECT 1 FROM information_schema.columns WHERE table_name = 'score_snapshots' "
                                        "AND column_name = 'explain'")
            ws = await c.fetchval("INSERT INTO workspaces (name) VALUES ('M') RETURNING id")
            sid = await c.fetchval("INSERT INTO sites (workspace_id, name, base_url, primary_host, access_token) "
                                   "VALUES ($1,'M','https://m.test','m.test','tok') RETURNING id", ws)
            rid = await c.fetchval("INSERT INTO runs (site_id, kind, status) VALUES ($1,'coverage','completed') RETURNING id", sid)
            await c.execute("INSERT INTO score_snapshots (site_id, run_id, formula, score, dimensions) "
                            "VALUES ($1,$2,'qcv6-health-2.0',71.5,'{\"technical\": 60}')", sid, rid)
            at030 = await snaps(c)
        finally:
            await c.close()
        assert await migrate(dsn) == ["031_score_explain.sql"] and await migrate(dsn) == []
        c = await asyncpg.connect(dsn)
        try:
            assert await snaps(c) == at030 and await c.fetchval("SELECT explain FROM score_snapshots") is None
            await c.execute(_down_031())
            assert await snaps(c) == at030
        finally:
            await c.close()
        assert await migrate(dsn) == ["031_score_explain.sql"]
        c = await asyncpg.connect(dsn)
        try:
            assert await snaps(c) == at030
        finally:
            await c.close()
        c = await asyncpg.connect(admin)
        await c.execute("DROP DATABASE qc6_mig031")
        await c.close()
    asyncio.run(main())
