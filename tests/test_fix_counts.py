"""Phase 3.4: per-check fix counts, measured vs projected, read the same way by six outputs (C5 + C4).

Scope: docs/implementation/PHASE_3_4_FIX_COUNTS_SCOPE.md (revision 3, sections 2, 5, 6, 8 and 13). Every expected
number below comes from the synthetic input (the visits, pages and links fed in) or an independent query on the
source tables, never from another output.

* T1-T7: one record per fix per check from each producer (visits, integrations, link targets, capped examples,
  crawl rules, spot checks), with the exact score input unchanged.
* T8 historical reproducibility; T9a pre-3.4 compatibility; T9b strict 3.4+ behaviour; T9c the migration boundary at
  -1 microsecond / equal / +1 microsecond, a never-started check and a 3.4+ check without fixes.
* T10 the six outputs agree; T11 resumed stage; T12 remap after a check; T13 score; T14 migration 032.
"""
import asyncio
import csv
import io
import os
import re

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from qc6 import export as ex  # noqa: E402
from qc6 import fix_counts as FC  # noqa: E402
from qc6 import report, services, tech_checks  # noqa: E402
from qc6.domain import score as S  # noqa: E402
from qc6.insights import site_insights  # noqa: E402
from qc6.workers import analysis  # noqa: E402
from qc6.workers.analysis import Item  # noqa: E402
from qc6.workers.extras import _checked_per_template  # noqa: E402
from qc6.workers.visit import VisitResult  # noqa: E402
from qc6.workers.visit_stage import findings_from, visited_pages  # noqa: E402

BASE = "https://www.example.com"
HOST = "www.example.com"
PRODUCT = [f"{BASE}/p/{i}" for i in range(4)]          # template "Product": 5,000 pages, 4 visited
GUIDE = [f"{BASE}/g/{i}" for i in range(3)]            # template "Guide": 3 pages, all visited
STORE = f"{BASE}/s/0"                                  # template "Store": 300 pages, 1 judged by the integrations
TARGET = f"{BASE}/t/noindex"                           # linked to from 250 pages, sample 200
LINKERS = [f"{BASE}/l/{i:03d}" for i in range(250)]

D3 = "Found on 3 of 4 pages checked · counted as 5,000 pages (all pages of the Product template)"


# ------------------------------------------------------------------ fixtures and helpers
@pytest.fixture(scope="module")
def client(migrated):
    from qc6.api.app import app
    with TestClient(app) as c:
        yield c


@pytest.fixture
def db(pg_pool):
    def run(fn):
        async def main():
            pool = await pg_pool()
            try:
                return await fn(pool)
            finally:
                await pool.close()
        return asyncio.run(main())
    return run


async def _site(pool, name):
    email = f"{name.lower()}@counts.test"
    ws = await services.create_workspace(pool, name, email, name)
    sid = await services.create_site(pool, ws["workspace_id"], name, BASE, {})
    tpl = {}
    for tname, pat, n in (("Product", "/p/*", 5000), ("Guide", "/g/*", 3), ("Store", "/s/*", 300)):
        tpl[tname] = await pool.fetchval("INSERT INTO templates (site_id, fingerprint, name, path_pattern, page_count) "
                                         "VALUES ($1,$2,$3,$4,$5) RETURNING id", sid, len(tpl), tname, pat, n)
    return sid, tpl, email


async def _run(pool, sid, spot=None, status="completed", started=True):
    opts = {"spot": True, "urls": spot} if spot else {}
    return await pool.fetchval(
        "INSERT INTO runs (site_id, kind, status, started_at, finished_at, options) VALUES ($1,'coverage',$2,"
        + ("now(), now()" if started else "NULL, NULL") + ",$3) RETURNING id", sid, status, opts)


async def _pages(pool, rid, tpl):
    rows = [(u, tpl["Product"]) for u in PRODUCT] + [(u, tpl["Guide"]) for u in GUIDE] + [(STORE, tpl["Store"])]
    rows += [(u, None) for u in LINKERS + [TARGET]]
    await pool.executemany("INSERT INTO pages (run_id, url, path, http_status, crawlability, indexability_reason, template_id) "
                           "VALUES ($1,$2,'/',200,'crawled','INDEXABLE',$3)", [(rid, u, t) for u, t in rows])


async def _tpl_maps(pool, sid, ids):
    rows = await pool.fetch("SELECT id, name, page_count FROM templates WHERE site_id = $1 AND id = ANY($2::bigint[])", sid, ids)
    return {r["id"]: r["page_count"] for r in rows}, {r["id"]: r["name"] for r in rows}


def visits(tpl, product=PRODUCT, slow=3):
    """Product pages visited on desktop and mobile, slow on the first `slow`; Guide pages all shifting (CLS)."""
    out = []
    for i, u in enumerate(product):
        for dev in ("desktop", "mobile"):
            out.append(VisitResult(u, dev, tpl["Product"], vitals={"LCP": 6000 if i < slow else 900, "CLS": 0.0, "INP": 50}))
    for u in GUIDE:
        for dev in ("desktop", "mobile"):
            out.append(VisitResult(u, dev, tpl["Guide"], vitals={"LCP": 900, "CLS": 0.5, "INP": 50}))
    return out


async def visit_stage(pool, rid, sid, results, spot=False):
    """What visit_stage.run_visit_stage does after the visits: findings_from, then apply with the same arguments."""
    f = findings_from(results, HOST)
    pages, names = await _tpl_maps(pool, sid, list({r.template_id for r in results}))
    return await analysis.apply(pool, rid, sid, f["items"], template_pages=pages, template_names=names,
                                project_templates=not spot, spot=spot, checked_by_template=visited_pages(results))


async def integrations(pool, rid, sid, tpl):
    """What extras.run_integrations does: one page of the Store template judged, projected to the template."""
    rows = [{"template_id": tpl["Store"], "url": STORE}]
    pages, names = await _tpl_maps(pool, sid, [tpl["Store"]])
    items = [Item("LAB_PERFORMANCE", STORE, "integration", tpl["Store"], "", {"value": 42, "subject": "x"}, {})]
    return await analysis.apply(pool, rid, sid, items, template_pages=pages, template_names=names, project_templates=True,
                                checked_by_template=_checked_per_template(rows))


def link_items():
    """The coverage stage's link-target findings: tech_checks keeps a sample of 200 linking pages, pages_total = 250."""
    pages = [{"url": u, "http_status": 200} for u in LINKERS] + [{"url": TARGET, "http_status": 200, "noindex": True}]
    probs = tech_checks.link_target_problems(pages, list(range(250)), [250] * 250, sample=200)
    assert len(probs) == 200 and all(p[3]["pages_total"] == 250 for p in probs)
    return [Item(rule, url, "coverage", None, subject, fields) for url, rule, subject, fields in probs]


async def coverage(pool, rid, sid, tpl, spot=None):
    """What coverage.run_coverage does: crawl findings applied with checked = the pages of the check."""
    n_pages = await pool.fetchval("SELECT count(*) FROM pages WHERE run_id = $1", rid)
    items = [Item("TITLE_OVER_PIXELS", GUIDE[0], "coverage", tpl["Guide"], "", {"value": "600 px"})] + link_items()
    pages, names = await _tpl_maps(pool, sid, list(tpl.values()))
    return await analysis.apply(pool, rid, sid, items, template_names=names, spot=spot is not None, checked=n_pages)


async def _check(pool, sid, tpl, product=PRODUCT):
    """One whole-site check: crawl, visits, integrations, lifecycle closed, score snapshot taken."""
    rid = await _run(pool, sid)
    await _pages(pool, rid, tpl)
    await coverage(pool, rid, sid, tpl)
    await visit_stage(pool, rid, sid, visits(tpl, product))
    await integrations(pool, rid, sid, tpl)
    n = await pool.fetchval("SELECT count(*) FROM pages WHERE run_id = $1", rid)
    await analysis.snapshot_score(pool, rid, sid, n)
    return rid


async def _fid(pool, sid, rule):
    return await pool.fetchval("SELECT id FROM fixes WHERE site_id = $1 AND rule = $2", sid, rule)


async def _rec(pool, rid, fid):
    r = await pool.fetchrow("SELECT * FROM fix_counts WHERE run_id = $1 AND fix_id = $2", rid, fid)
    return dict(r) if r else None


async def _world(pool, name):
    sid, tpl, email = await _site(pool, name)
    rid = await _check(pool, sid, tpl)
    f = {k: await _fid(pool, sid, k) for k in ("SLOW_MAIN_CONTENT", "LAYOUT_SHIFT", "LAB_PERFORMANCE", "TITLE_OVER_PIXELS",
                                                 "LINK_TO_NOINDEX")}
    assert all(f.values()), f
    return {"sid": sid, "tpl": tpl, "email": email, "rid": rid, "f": f, "H": {"X-QC-User": email}}


def _expected(tpl, n_pages):
    """The count evidence each fix must carry, worked out from the synthetic input alone."""
    return {
        "SLOW_MAIN_CONTENT": dict(pages_checked=4, pages_found=3, pages_counted=5000, count_method="projected",
                                  projection_template_id=tpl["Product"], projection_template_name="Product",
                                  projection_template_pages=5000, examples_stored=3),
        "LAYOUT_SHIFT": dict(pages_checked=3, pages_found=3, pages_counted=3, count_method="measured",
                             projection_template_id=None, projection_template_name=None, projection_template_pages=None,
                             examples_stored=3),
        "LAB_PERFORMANCE": dict(pages_checked=1, pages_found=1, pages_counted=300, count_method="projected",
                                projection_template_id=tpl["Store"], projection_template_name="Store",
                                projection_template_pages=300, examples_stored=1),
        "TITLE_OVER_PIXELS": dict(pages_checked=n_pages, pages_found=1, pages_counted=1, count_method="measured",
                                  projection_template_id=None, projection_template_name=None,
                                  projection_template_pages=None, examples_stored=1),
        "LINK_TO_NOINDEX": dict(pages_checked=n_pages, pages_found=250, pages_counted=250, count_method="measured",
                                projection_template_id=None, projection_template_name=None,
                                projection_template_pages=None, examples_stored=200),
    }


def _api_shape(e):
    proj = None
    if e["count_method"] == "projected":
        proj = {"template_id": e["projection_template_id"], "template_name": e["projection_template_name"],
                "template_pages": e["projection_template_pages"]}
    return {"pages_checked": e["pages_checked"], "pages_found": e["pages_found"], "pages_counted": e["pages_counted"],
            "count_method": e["count_method"], "projection": proj, "examples_stored": e["examples_stored"]}


async def _set_start(pool, rid, micros):
    """started_at = migration 032's applied_at + micros microseconds (database timestamps, no rounding)."""
    await pool.execute("UPDATE runs SET started_at = (SELECT applied_at FROM schema_migrations WHERE version = $2) "
                       "+ $3::int * interval '1 microsecond' WHERE id = $1", rid, FC.MIGRATION, micros)


def _problem_table(rows):
    i = rows.index(ex.PROBLEM_HEADER)
    out = []
    for r in rows[i + 1:]:
        if not r or not r[0]:
            break
        out.append(dict(zip(ex.PROBLEM_HEADER, r)))
    return out


# ------------------------------------------------------------------ T1-T6, T13: records from every producer
def test_each_producer_records_its_counts(db):
    """T1 sampled template, T2 fully visited, T3 integration, T4 link target, T6 crawl rule; pages_counted is exactly
    the pages_affected written by the same apply (R-1), and the score uses it (T13)."""
    async def body(pool):
        w = await _world(pool, "Producers")
        n_pages = await pool.fetchval("SELECT count(*) FROM pages WHERE run_id = $1", w["rid"])
        recs = {k: await _rec(pool, w["rid"], v) for k, v in w["f"].items()}
        fixes = {k: dict(await pool.fetchrow("SELECT * FROM fixes WHERE id = $1", v)) for k, v in w["f"].items()}
        n_rec = await pool.fetchval("SELECT count(*) FROM fix_counts WHERE run_id = $1", w["rid"])
        n_fix = await pool.fetchval("SELECT count(DISTINCT fix_id) FROM findings WHERE run_id = $1", w["rid"])
        snap = await pool.fetchrow("SELECT score, dimensions FROM score_snapshots WHERE run_id = $1", w["rid"])
        open_fx = [dict(r) for r in await pool.fetch(
            "SELECT f.id, f.rule, f.title, f.severity, f.dimension, c.pages_counted AS pages_affected FROM fixes f "
            "JOIN fix_counts c ON c.fix_id = f.id AND c.run_id = $2 WHERE f.site_id = $1 AND f.status = 'open'",
            w["sid"], w["rid"])]
        return w, n_pages, recs, fixes, n_rec, n_fix, snap, open_fx
    w, n_pages, recs, fixes, n_rec, n_fix, snap, open_fx = db(body)
    exp = _expected(w["tpl"], n_pages)
    assert n_rec == n_fix                                            # one record per fix with findings in the check
    for k, e in exp.items():
        r = recs[k]
        assert {c: r[c] for c in e} == e, (k, r)
        assert r["fix_key"] == fixes[k]["fix_key"]
        assert r["pages_counted"] == fixes[k]["pages_affected"]     # R-1: exactly the score input of this apply
        assert r["pages_found"] <= r["pages_counted"] and (r["pages_checked"] is None or r["pages_found"] <= r["pages_checked"])
    assert snap["score"] == S.compute(n_pages, open_fx)["score"]   # T13 / M9: the score is computed on pages_counted
    assert S.compute(n_pages, open_fx)["dimensions"] == snap["dimensions"]


def test_capped_examples_keep_the_true_count(db, monkeypatch):
    """T5: above QC6_MAX_PAGES_PER_FIX, examples stop at the cap; found and counted stay the true count."""
    monkeypatch.setattr(analysis, "MAX_PAGES_PER_FIX", 4)

    async def body(pool):
        sid, tpl, _ = await _site(pool, "Capped")
        rid = await _run(pool, sid)
        urls = [f"{BASE}/g/x{i}" for i in range(11)]
        await analysis.apply(pool, rid, sid, [Item("TITLE_MISSING", u, "coverage", tpl["Guide"]) for u in urls], checked=40)
        fid = await _fid(pool, sid, "TITLE_MISSING")
        return await _rec(pool, rid, fid), await pool.fetchval("SELECT count(*) FROM findings WHERE fix_id = $1", fid)
    r, stored = db(body)
    assert stored == 4
    assert (r["pages_checked"], r["pages_found"], r["pages_counted"], r["count_method"], r["examples_stored"]) == \
        (40, 11, 11, "measured", 4)
    assert FC.text(FC.record({**r, "run_id": 1})) == "Found on 11 of 40 pages checked · 4 example pages listed"


def test_spot_check_records_its_own_counts_only(db):
    """T7 / R-4 / M8: a spot check records its own measured counts; the site-wide pages_affected, the last-seen check
    and every output reading the latest whole-site check are unchanged."""
    async def body(pool):
        w = await _world(pool, "Spot")
        f = w["f"]["SLOW_MAIN_CONTENT"]
        before = dict(await pool.fetchrow("SELECT pages_affected, last_seen_run FROM fixes WHERE id = $1", f))
        spot = await _run(pool, w["sid"], spot=[PRODUCT[0]])
        res = [VisitResult(PRODUCT[0], d, w["tpl"]["Product"], vitals={"LCP": 6000}) for d in ("desktop", "mobile")]
        await visit_stage(pool, spot, w["sid"], res, spot=True)
        after = dict(await pool.fetchrow("SELECT pages_affected, last_seen_run FROM fixes WHERE id = $1", f))
        ins = await site_insights(pool, w["sid"], 12)
        return w, before, after, await _rec(pool, spot, f), ins
    w, before, after, r, ins = db(body)
    assert before == after == {"pages_affected": 5000, "last_seen_run": w["rid"]}
    assert (r["pages_checked"], r["pages_found"], r["pages_counted"], r["count_method"]) == (1, 1, 1, "measured")
    top = [t for d in ins["score"]["explain"]["dimensions"].values() for t in d["top"] if t["fix_id"] == w["f"]["SLOW_MAIN_CONTENT"]]
    assert top and top[0]["counts"]["run_id"] == w["rid"] and top[0]["counts"]["pages_counted"] == 5000


# ------------------------------------------------------------------ T8: reproducibility
def test_past_check_keeps_its_own_counts(db):
    """Check 1 projected to 5,000 Product pages; the template is renamed and grows to 8,000 before check 2. Every
    output for check 1 still says 5,000 and "Product"; check 2 says 8,000."""
    async def body(pool):
        w = await _world(pool, "History")
        await pool.execute("UPDATE templates SET page_count = 8000, name = 'Product detail' WHERE id = $1", w["tpl"]["Product"])
        r2 = await _check(pool, w["sid"], w["tpl"])
        site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", w["sid"]))
        old, now = await report.gather(pool, site, run_id=w["rid"]), await report.gather(pool, site)
        rows1, rows2 = await ex.problem_rows(pool, w["rid"]), await ex.problem_rows(pool, r2)
        ins1 = await site_insights(pool, w["sid"], 12, upto=w["rid"])
        return w, r2, old, now, report.render_html(old), rows1, rows2, ins1
    w, r2, old, now, h_old, rows1, rows2, ins1 = db(body)
    f = w["f"]["SLOW_MAIN_CONTENT"]
    o = next(x for x in old["fixes"] if x["id"] == f)
    assert o["pages_affected"] == 5000 and o["counts"]["pages_counted"] == 5000 and o["counts"]["run_id"] == w["rid"]
    assert o["counts"]["projection"] == {"template_id": w["tpl"]["Product"], "template_name": "Product", "template_pages": 5000}
    assert D3 in h_old
    c = next(x for x in now["fixes"] if x["id"] == f)
    assert c["pages_affected"] == 8000 and c["counts"]["run_id"] == r2 and c["counts"]["projection"]["template_name"] == "Product detail"
    p1 = {r[0]: r for r in rows1}[f]
    p2 = {r[0]: r for r in rows2}[f]
    H = ex.PROBLEM_HEADER
    assert (p1[H.index("Pages")], p1[H.index("Count Method")]) == (5000, "Projected (all pages of the Product template)")
    assert (p2[H.index("Pages")], p2[H.index("Count Method")]) == (8000, "Projected (all pages of the Product detail template)")
    top = [t for d in ins1["score"]["explain"]["dimensions"].values() for t in d["top"] if t["fix_id"] == f]
    n1 = 4 + 3 + 1 + 250 + 1                                         # pages of check 1: the score caps at pages_total
    assert top[0]["counts"]["run_id"] == w["rid"] and top[0]["counts"]["pages_counted"] == 5000 and top[0]["pages_affected"] == n1


# ------------------------------------------------------------------ T10: the six outputs agree
def test_six_outputs_agree_with_the_source(client, db):
    """O1-O6 for one 3.4+ check report the same checked / found / counted / method per fix, each checked against the
    expectation from the synthetic input (not against another output)."""
    w = db(lambda pool: _world(pool, "Agree"))
    sid, rid, H = w["sid"], w["rid"], w["H"]

    async def src(pool):
        return (await pool.fetchval("SELECT count(*) FROM pages WHERE run_id = $1", rid),
                dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid)),
                {r["id"]: r["severity"] for r in await pool.fetch("SELECT id, severity FROM fixes WHERE site_id = $1", sid)})
    n_pages, site, sev = db(src)
    exp = {w["f"][k]: _api_shape(e) for k, e in _expected(w["tpl"], n_pages).items()}

    # O6 API (and O1's data): the complete evidence; pages_affected unchanged
    got = {f["id"]: f for f in client.get(f"/api/v2/sites/{sid}/fixes", params={"view": "all"}, headers=H).json()["fixes"]}
    for fid, e in exp.items():
        assert {k: got[fid]["counts"][k] for k in e} == e and got[fid]["counts"]["run_id"] == rid
        assert got[fid]["pages_affected"] == e["pages_counted"]
        one = client.get(f"/api/v2/fixes/{fid}", headers=H).json()["fix"]
        assert one["counts"] == got[fid]["counts"]
        assert got[fid]["counts_status"] == one["counts_status"] == "recorded"                          # 3.4.1

    # O5 Excel: the problems table of the check, through the export endpoint, read back with openpyxl
    import openpyxl
    r = client.get(f"/api/v2/sites/{sid}/export.xlsx", params={"run": rid}, headers=H)
    assert r.status_code == 200, r.text
    ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
    table = _problem_table([[c if c is not None else "" for c in row] for row in ws.iter_rows(values_only=True)])
    by_id = {int(t["Problem no."]): t for t in table}
    for fid, e in exp.items():
        t = by_id[fid]
        assert (t["Pages"], t["Pages Found"]) == (e["pages_counted"], e["pages_found"])
        assert t["Pages Checked"] == e["pages_checked"]
        assert t["Count Method"] == ("Measured" if e["count_method"] == "measured" else
                                     f"Projected (all pages of the {e['projection']['template_name']} template)")
    rows = list(csv.reader(io.StringIO(client.get(f"/api/v2/sites/{sid}/export.csv", params={"run": rid}, headers=H)
                                       .content.decode("utf-8-sig"))))
    assert {int(t["Problem no."]): int(t["Pages"]) for t in _problem_table(rows)} == {f: e["pages_counted"] for f, e in exp.items()}
    want_sev = {}
    for fid, e in exp.items():
        want_sev[sev[fid]] = want_sev.get(sev[fid], 0) + e["pages_counted"]
    summ = {row[0]: row for row in rows[:rows.index(ex.PROBLEM_HEADER)] if row}
    for s, p in want_sev.items():
        assert summ[f"{s.title()} problems"][2].startswith(f"{p:,} pages counted for the score")

    # O3 / O4 PDF data and HTML: current and ?run=N
    async def rep(pool):
        return await report.gather(pool, site), await report.gather(pool, site, run_id=rid)
    cur, past = db(rep)
    for d in (cur, past):
        fx = {x["id"]: x for x in d["fixes"]}
        for fid, e in exp.items():
            if fid in fx:
                assert {k: fx[fid]["counts"][k] for k in e} == e and fx[fid]["pages_affected"] == e["pages_counted"]
    assert set(exp) <= {x["id"] for x in past["fixes"]}
    by_sev = {x["severity"]: x["pages"] for x in past["insights"]["backlog"]["by_severity"]}
    assert all(by_sev[s] == p for s, p in want_sev.items())
    for q in ("", f"?run={rid}"):
        h = client.get(f"/api/v2/sites/{sid}/report.html{q}", headers=H).text
        assert D3 in h and "Found on 3 of 3 pages checked" in h and "Pages = pages counted for the score" in h

    # O2 Insights: backlog pages = sum of pages counted; explanation names the same evidence
    ins = client.get(f"/api/v2/sites/{sid}/insights", headers=H).json()
    bs = {x["severity"]: x for x in ins["backlog"]["by_severity"]}
    for s, p in want_sev.items():
        assert bs[s]["pages"] == p and bs[s]["pages_not_recorded"] == bs[s]["pages_check_deleted"] == 0
    assert bs[sev[w["f"]["SLOW_MAIN_CONTENT"]]]["pages_projected"] >= 5000
    named = [t for d in ins["score"]["explain"]["dimensions"].values() for t in d["top"] if t["fix_id"] in exp]
    assert named
    for t in named:
        assert {k: t["counts"][k] for k in exp[t["fix_id"]]} == exp[t["fix_id"]]
        assert t["counts_status"] == "recorded"
        assert t["pages_affected"] == min(exp[t["fix_id"]]["pages_counted"], n_pages)   # the score's own cap (unchanged)


def test_wording_is_the_approved_wording():
    """D3, word for word, and the short / method forms."""
    proj = {"pages_checked": 4, "pages_found": 3, "pages_counted": 5000, "count_method": "projected",
            "projection": {"template_id": 1, "template_name": "Product", "template_pages": 5000}, "examples_stored": 3}
    meas = {**proj, "pages_checked": 1240, "pages_found": 1240, "pages_counted": 1240, "count_method": "measured",
            "projection": None, "examples_stored": 1240}
    assert FC.text(proj) == D3 and FC.short(proj) == "5,000 · projected from 3 of 4"
    assert FC.text(meas) == "Found on 1,240 of 1,240 pages checked" and FC.short(meas) == "1,240 · measured"
    assert FC.method(proj) == "Projected (all pages of the Product template)" and FC.method(meas) == "Measured"
    assert FC.text(None, 1240) == "1,240 pages · Count method not recorded"
    assert FC.short(None, 1240) == "1,240 · Count method not recorded" and FC.method(None) == FC.NOT_RECORDED
    for t in (FC.text(None, 7), FC.short(None, 7), FC.method(None)):
        assert "measured" not in t.lower().replace("count method not recorded", "")


# ------------------------------------------------------------------ T9a: pre-3.4 checks
def test_pre_34_check_keeps_todays_numbers_labelled(client, db):
    """A check that started before 032 was applied: every output shows the number it showed before 3.4, labelled
    'Count method not recorded'; the API's counts is null. Its records are ignored even where some exist (a check
    that was running during the upgrade), and none are needed."""
    async def body(pool):
        w = await _world(pool, "Legacy")
        await _set_start(pool, w["rid"], -1)
        await pool.execute("DELETE FROM fix_counts WHERE run_id = $1 AND fix_id <> $2", w["rid"], w["f"]["SLOW_MAIN_CONTENT"])
        fixes = {r["id"]: dict(r) for r in await pool.fetch("SELECT id, severity, pages_affected, status FROM fixes WHERE site_id = $1", w["sid"])}
        ex_rows = {r["fix_id"]: r["n"] for r in await pool.fetch(
            "SELECT fix_id, count(DISTINCT page_url) AS n FROM findings WHERE run_id = $1 GROUP BY fix_id", w["rid"])}
        old_sev = {r["severity"]: (r["n"], r["pages"]) for r in await pool.fetch(
            """SELECT f.severity, count(DISTINCT f.id) AS n, count(DISTINCT fd.page_url) AS pages FROM findings fd
               JOIN fixes f ON f.id = fd.fix_id WHERE fd.run_id = $1 GROUP BY f.severity""", w["rid"])}
        site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", w["sid"]))
        return w, fixes, ex_rows, old_sev, await report.gather(pool, site), await report.gather(pool, site, run_id=w["rid"])
    w, fixes, ex_rows, old_sev, cur, past = db(body)
    sid, rid, H = w["sid"], w["rid"], w["H"]
    assert ex_rows[w["f"]["LINK_TO_NOINDEX"]] == 200 and fixes[w["f"]["LINK_TO_NOINDEX"]]["pages_affected"] == 250

    # O6 / O1 API: counts null, pages_affected as before
    got = {f["id"]: f for f in client.get(f"/api/v2/sites/{sid}/fixes", params={"view": "all"}, headers=H).json()["fixes"]}
    for fid in ex_rows:
        assert got[fid]["counts"] is None and got[fid]["pages_affected"] == fixes[fid]["pages_affected"]
        one = client.get(f"/api/v2/fixes/{fid}", headers=H).json()["fix"]
        assert one["counts"] is None and got[fid]["counts_status"] == one["counts_status"] == "not_recorded"   # 3.4.1
    # O5 Excel: Pages = the example-row count as before; Checked / Found / Method say not recorded
    rows = list(csv.reader(io.StringIO(client.get(f"/api/v2/sites/{sid}/export.csv", params={"run": rid}, headers=H)
                                       .content.decode("utf-8-sig"))))
    for t in _problem_table(rows):
        fid = int(t["Problem no."])
        assert int(t["Pages"]) == ex_rows[fid]
        assert t["Pages Checked"] == t["Pages Found"] == t["Count Method"] == FC.NOT_RECORDED
    summ = {row[0]: row for row in rows[:rows.index(ex.PROBLEM_HEADER)] if row}
    for s, (n, p) in old_sev.items():
        assert int(summ[f"{s.title()} problems"][1]) == n and summ[f"{s.title()} problems"][2] == f"on {p:,} pages · {FC.NOT_RECORDED}"
    # O4 past-check PDF: pages = the pages it was seen on in that check, as before; O3 current: pages_affected
    for x in past["fixes"]:
        assert x["counts"] is None and x["pages_affected"] == ex_rows[x["id"]]
    for x in cur["fixes"]:
        assert x["counts"] is None and x["pages_affected"] == fixes[x["id"]]["pages_affected"]
    assert {x["counts_status"] for x in past["fixes"] + cur["fixes"]} == {"not_recorded"}
    for q in ("", f"?run={rid}"):
        h = client.get(f"/api/v2/sites/{sid}/report.html{q}", headers=H).text
        assert FC.CHECK_DELETED not in h
        assert FC.NOT_RECORDED in h and "projected from" not in h and "; measured" not in h and "Found on" not in h
    # O2 Insights: pages_affected, reported as not recorded; explanation entries carry counts null
    ins = client.get(f"/api/v2/sites/{sid}/insights", headers=H).json()
    for s in ("critical", "high", "medium", "low"):
        b = next(x for x in ins["backlog"]["by_severity"] if x["severity"] == s)
        want = sum(f["pages_affected"] for f in fixes.values() if f["severity"] == s and f["status"] == "open")
        assert b["pages"] == b["pages_not_recorded"] == want and b["pages_projected"] == b["pages_check_deleted"] == 0
    tops = [t for d in ins["score"]["explain"]["dimensions"].values() for t in d["top"] if t.get("fix_id")]
    assert tops and all(t["counts"] is None and t["counts_status"] == "not_recorded" for t in tops)


# ------------------------------------------------------------------ T9b: strict from 3.4 onwards
def _assert_missing(r, rid, fid):
    assert r.status_code == 500, (r.status_code, r.text[:300])
    b = r.json()
    assert (b["code"], b["run_id"], b["fix_ids"]) == ("FIX_COUNTS_MISSING", rid, [fid])
    assert b["title"] == "A count record is missing" and b.get("request_id")
    assert r.headers["content-type"].startswith("application/problem+json")


def test_missing_record_on_a_34_check_is_an_error_everywhere(client, db):
    """A 3.4+ check whose record for one fix is gone: each of the six outputs answers FIX_COUNTS_MISSING with the check
    and the fix, and no output (no fallback to pages_affected or to the example rows)."""
    async def body(pool):
        w = await _world(pool, "Strict")
        fid = w["f"]["SLOW_MAIN_CONTENT"]
        await pool.execute("DELETE FROM fix_counts WHERE run_id = $1 AND fix_id = $2", w["rid"], fid)
        return w, fid
    w, fid = db(body)
    sid, rid, H = w["sid"], w["rid"], w["H"]
    _assert_missing(client.get(f"/api/v2/sites/{sid}/fixes", params={"view": "all"}, headers=H), rid, fid)   # O1 / O6
    _assert_missing(client.get(f"/api/v2/fixes/{fid}", headers=H), rid, fid)
    _assert_missing(client.get(f"/api/v2/sites/{sid}/insights", headers=H), rid, fid)                       # O2
    _assert_missing(client.get(f"/api/v2/sites/{sid}/report.html", headers=H), rid, fid)                    # O3
    _assert_missing(client.get(f"/api/v2/sites/{sid}/report.pdf", headers=H), rid, fid)
    _assert_missing(client.get(f"/api/v2/sites/{sid}/report.html", params={"run": rid}, headers=H), rid, fid)   # O4
    for fmt in ("xlsx", "csv", "zip", "workbook.xlsx"):                                                     # O5
        r = client.get(f"/api/v2/sites/{sid}/export.{fmt}", params={"run": rid}, headers=H)
        _assert_missing(r, rid, fid)
        assert not r.content.startswith(b"\xef\xbb\xbf") and b"PK" != r.content[:2]
    # the command line and MCP export (qc6.automation) share the export code: the same error, as an AutomationError
    from qc6 import automation
    with pytest.raises(automation.AutomationError) as e:
        db(lambda pool: _auto(pool, sid, rid))
    assert (e.value.detail["code"], e.value.detail["run_id"], e.value.detail["fix_ids"]) == ("FIX_COUNTS_MISSING", rid, [fid])


async def _auto(pool, sid, rid):
    from qc6 import automation
    ws = await pool.fetchval("SELECT workspace_id FROM sites WHERE id = $1", sid)
    me = dict(await pool.fetchrow("SELECT * FROM members WHERE workspace_id = $1 LIMIT 1", ws))
    import tempfile
    return await automation.export(pool, me, rid, "xlsx", tempfile.mkdtemp())


def test_strict_functions_raise_and_never_substitute(db):
    """The same rule at the function level (M13 / M14): lookup, run_counts, problem_rows, summary rows, gather."""
    async def body(pool):
        w = await _world(pool, "StrictFn")
        fid = w["f"]["LINK_TO_NOINDEX"]
        await pool.execute("DELETE FROM fix_counts WHERE run_id = $1 AND fix_id = $2", w["rid"], fid)
        site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", w["sid"]))
        out = {}
        for name, call in (("lookup", lambda: FC.lookup(pool, [(w["rid"], fid)])),
                           ("run_counts", lambda: ex.run_counts(pool, w["rid"])),
                           ("problem_rows", lambda: ex.problem_rows(pool, w["rid"])),
                           ("summary_rows", lambda: ex.summary_rows(pool, site, w["rid"])),
                           ("gather_past", lambda: report.gather(pool, site, run_id=w["rid"])),
                           ("gather_now", lambda: report.gather(pool, site)),
                           ("insights", lambda: site_insights(pool, w["sid"], 12))):
            try:
                await call()
                out[name] = None
            except FC.FixCountsMissing as e:
                out[name] = (e.run_id, e.fix_ids)
        return w, fid, out
    w, fid, out = db(body)
    assert out == {k: (w["rid"], [fid]) for k in out}, out


def test_missing_record_of_a_closed_fix_fails_the_past_check_outputs(client, db):
    """M14: a fix closed (won't fix) before the score snapshot is listed only by the past-check PDF and the Excel export
    of its check. With its record gone, those two fail on their own lookup; the current report and Insights, which
    don't show that fix, are unaffected."""
    async def body(pool):
        w = await _world(pool, "StrictClosed")
        fid = w["f"]["TITLE_OVER_PIXELS"]
        await pool.execute("UPDATE fixes SET status = 'wont_fix' WHERE id = $1", fid)
        n = await pool.fetchval("SELECT count(*) FROM pages WHERE run_id = $1", w["rid"])
        await analysis.snapshot_score(pool, w["rid"], w["sid"], n)
        await pool.execute("DELETE FROM fix_counts WHERE run_id = $1 AND fix_id = $2", w["rid"], fid)
        site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", w["sid"]))
        out = {}
        for name, call in (("gather_past", lambda: report.gather(pool, site, run_id=w["rid"])),
                           ("problem_rows", lambda: ex.problem_rows(pool, w["rid"]))):
            with pytest.raises(FC.FixCountsMissing) as e:
                await call()
            out[name] = (e.value.run_id, e.value.fix_ids)
        now = await report.gather(pool, site)
        ins = await site_insights(pool, w["sid"], 12)
        shown = {x["id"] for x in now["fixes"]} | {t["fix_id"] for d in ins["score"]["explain"]["dimensions"].values() for t in d["top"]}
        return w, fid, out, shown
    w, fid, out, shown = db(body)
    assert out == {"gather_past": (w["rid"], [fid]), "problem_rows": (w["rid"], [fid])} and fid not in shown
    sid, rid, H = w["sid"], w["rid"], w["H"]
    _assert_missing(client.get(f"/api/v2/sites/{sid}/report.html", params={"run": rid}, headers=H), rid, fid)
    _assert_missing(client.get(f"/api/v2/sites/{sid}/export.xlsx", params={"run": rid}, headers=H), rid, fid)
    assert client.get(f"/api/v2/sites/{sid}/report.html", headers=H).status_code == 200
    assert client.get(f"/api/v2/sites/{sid}/insights", headers=H).status_code == 200


# ------------------------------------------------------------------ T9c: the boundary
def test_boundary_is_exact_to_the_microsecond(db):
    """started_at < applied_at -> pre-3.4; equal or later -> 3.4 onwards (compared in SQL, no rounding)."""
    async def body(pool):
        sid, tpl, _ = await _site(pool, "Boundary")
        out = {}
        for micros in (-1, 0, 1):
            rid = await _run(pool, sid)
            await analysis.apply(pool, rid, sid, [Item("TITLE_OVER_PIXELS", f"{BASE}/b/{micros + 1}", "coverage",
                                                       fields={"value": "600 px"})], checked=1)
            fid = await pool.fetchval("SELECT fix_id FROM findings WHERE run_id = $1", rid)
            await _set_start(pool, rid, micros)
            exact = await pool.fetchval("SELECT r.started_at - m.applied_at FROM runs r, schema_migrations m "
                                        "WHERE r.id = $1 AND m.version = $2", rid, FC.MIGRATION)
            legacy = await FC.is_legacy_check(pool, rid)
            with_rec = (await FC.lookup(pool, [(rid, fid)]))[(rid, fid)]
            await pool.execute("DELETE FROM fix_counts WHERE run_id = $1", rid)
            try:
                without = ("ok", (await FC.lookup(pool, [(rid, fid)]))[(rid, fid)])
            except FC.FixCountsMissing as e:
                without = ("missing", e.run_id, e.fix_ids)
            out[micros] = (exact, legacy, with_rec, without, rid, fid)
        return out
    out = db(body)
    import datetime as dt
    for m, (exact, *_rest) in out.items():
        assert exact == dt.timedelta(microseconds=m)                 # the stored values differ by exactly that much
    exact, legacy, with_rec, without, rid, fid = out[-1]
    assert legacy is True and with_rec is None and without == ("ok", None)
    for m in (0, 1):
        exact, legacy, with_rec, without, rid, fid = out[m]
        assert legacy is False and with_rec["pages_counted"] == 1 and with_rec["run_id"] == rid
        assert without == ("missing", rid, [fid])


def test_never_started_check_and_check_without_fixes_are_not_errors(client, db):
    """A queued check (started_at NULL, no fixes) and a completed 3.4+ check that found nothing give normal, empty
    outputs; neither is legacy and neither raises FIX_COUNTS_MISSING."""
    async def body(pool):
        sid, tpl, email = await _site(pool, "Empty")
        done = await _run(pool, sid)
        await pool.execute("INSERT INTO pages (run_id, url, path, http_status, crawlability, indexability_reason) "
                           "VALUES ($1,$2,'/',200,'crawled','INDEXABLE')", done, BASE + "/")
        await analysis.apply(pool, done, sid, [], checked=1)
        await analysis.snapshot_score(pool, done, sid, 1)
        queued = await _run(pool, sid, status="queued", started=False)
        site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
        res = {"legacy": [await FC.is_legacy_check(pool, r) for r in (done, queued)],
               "counts": [await ex.run_counts(pool, r) for r in (done, queued)],
               "rows": [await ex.problem_rows(pool, r) for r in (done, queued)],
               "gather": len((await report.gather(pool, site))["fixes"]),
               "lookup": await FC.lookup(pool, []),
               "records": await pool.fetchval("SELECT count(*) FROM fix_counts fc JOIN runs r ON r.id = fc.run_id WHERE r.site_id = $1", sid)}
        return sid, done, queued, {"X-QC-User": email}, res
    sid, done, queued, H, res = db(body)
    assert res == {"legacy": [False, False], "counts": [{}, {}], "rows": [[], []], "gather": 0, "lookup": {}, "records": 0}
    assert client.get(f"/api/v2/sites/{sid}/fixes", params={"view": "all"}, headers=H).json()["fixes"] == []
    assert client.get(f"/api/v2/sites/{sid}/insights", headers=H).status_code == 200
    assert client.get(f"/api/v2/sites/{sid}/report.html", headers=H).status_code == 200
    assert client.get(f"/api/v2/sites/{sid}/export.csv", params={"run": done}, headers=H).status_code == 200
    assert client.get(f"/api/v2/sites/{sid}/export.csv", params={"run": queued}, headers=H).status_code == 404   # as before: not finished


async def _deleted_world(pool, name, legacy):
    """Two whole-site checks of one site; every fix is seen by both, so it survives deleting check 2 (its findings in
    check 1 remain) with fixes.last_seen_run set to NULL by the foreign key. legacy=True: check 2 started before 032
    was applied (pre-3.4) when it is deleted."""
    w = await _world(pool, name)
    rid2 = await _check(pool, w["sid"], w["tpl"])
    if legacy:
        await _set_start(pool, rid2, -1)
    before = {r["id"]: dict(r) for r in await pool.fetch(
        "SELECT id, severity, status, pages_affected, last_seen_run FROM fixes WHERE site_id = $1", w["sid"])}
    from qc6 import deletion
    await deletion.delete_check(pool, rid2)
    after = {r["id"]: dict(r) for r in await pool.fetch(
        "SELECT id, severity, status, pages_affected, last_seen_run FROM fixes WHERE site_id = $1", w["sid"])}
    site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", w["sid"]))
    return w, rid2, before, after, await report.gather(pool, site)


@pytest.mark.parametrize("legacy", [False, True], ids=["deleted-34-check", "deleted-pre-34-check"])
def test_deleted_check_is_labelled_check_deleted_everywhere(client, db, legacy):
    """Phase 3.4.1 (owner decision on departure 2, option (d)): a fix whose last check was deleted keeps its
    pages_affected (the score input, unchanged) and is labelled 'Count method unavailable (check deleted)' on the
    Problems API (list and detail), Insights (backlog, its own page total) and the current-check report; counts is null
    and counts_status is 'check_deleted'. The same label whether the deleted check was 3.4+ or pre-3.4: once deleted,
    that can't be known."""
    w, rid2, before, after, cur = db(lambda pool: _deleted_world(pool, f"Deleted{int(legacy)}", legacy))
    sid, H = w["sid"], w["H"]
    assert set(after) == set(before) and all(b["last_seen_run"] == rid2 for b in before.values())
    assert all(a["last_seen_run"] is None for a in after.values())
    assert {i: a["pages_affected"] for i, a in after.items()} == {i: b["pages_affected"] for i, b in before.items()}

    got = {f["id"]: f for f in client.get(f"/api/v2/sites/{sid}/fixes", params={"view": "all"}, headers=H).json()["fixes"]}
    assert set(got) == set(after)
    for fid, a in after.items():
        one = client.get(f"/api/v2/fixes/{fid}", headers=H).json()["fix"]
        for x in (got[fid], one):
            assert x["counts"] is None and x["counts_status"] == "check_deleted" and x["pages_affected"] == a["pages_affected"]

    ins = client.get(f"/api/v2/sites/{sid}/insights", headers=H)
    assert ins.status_code == 200
    for s in ("critical", "high", "medium", "low"):
        b = next(x for x in ins.json()["backlog"]["by_severity"] if x["severity"] == s)
        want = sum(a["pages_affected"] for a in after.values()
                   if a["severity"] == s and a["status"] in ("open", "in_progress", "fixed_pending_check"))
        assert b["pages"] == b["pages_check_deleted"] == want and b["pages_not_recorded"] == b["pages_projected"] == 0

    assert cur["fixes"] and all(x["counts"] is None and x["counts_status"] == "check_deleted" and
                                x["pages_affected"] == after[x["id"]]["pages_affected"] for x in cur["fixes"])
    h = client.get(f"/api/v2/sites/{sid}/report.html", headers=H)
    assert h.status_code == 200
    assert FC.CHECK_DELETED in h.text and FC.NOT_RECORDED not in h.text and "Found on" not in h.text
    assert f"Pages = pages affected. {FC.CHECK_DELETED}." in h.text
    x = cur["fixes"][0]
    assert FC.text(FC.of(x), x["pages_affected"]) == f"{x['pages_affected']:,} page{'' if x['pages_affected'] == 1 else 's'} · {FC.CHECK_DELETED}"
    # check 1 still exists and still reads its own records (its past-check report is unaffected)
    past = client.get(f"/api/v2/sites/{sid}/report.html", params={"run": w["rid"]}, headers=H)
    assert past.status_code == 200 and FC.CHECK_DELETED not in past.text and "Found on" in past.text


def test_deleted_check_rule_functions(db):
    """The read rule: a NULL check id is DELETED (not LEGACY, not a missing record); status / public / labels follow;
    an existing 3.4+ check that lost a record in the same call still raises (the new branch never swallows it); a
    score explanation naming a fix that no remaining check counted says check_deleted."""
    async def body(pool):
        w = await _world(pool, "DeletedRule")
        fid, other = w["f"]["LAYOUT_SHIFT"], w["f"]["SLOW_MAIN_CONTENT"]
        got = await FC.lookup(pool, [(None, fid), (w["rid"], other)])
        await pool.execute("DELETE FROM fix_counts WHERE run_id = $1 AND fix_id = $2", w["rid"], other)
        try:
            await FC.lookup(pool, [(None, fid), (w["rid"], other)])
            raised = None
        except FC.FixCountsMissing as e:
            raised = (e.run_id, e.fix_ids)
        from qc6.insights import explain_counts
        gone = await pool.fetchval("SELECT max(id) + 1000 FROM fixes")          # a fix no remaining check has findings for
        ex_ = await explain_counts(pool, w["rid"], {"dimensions": {"performance": {"top": [
            {"fix_id": gone, "pages_affected": 7}, {"fix_id": fid, "pages_affected": 3}, {"fix_id": None}]}}})
        return w, fid, other, got, raised, ex_
    w, fid, other, got, raised, ex_ = db(body)
    assert got[(None, fid)] is FC.DELETED and isinstance(got[(w["rid"], other)], dict)
    assert raised == (w["rid"], [other])
    assert (FC.status(FC.DELETED), FC.status(None), FC.status(got[(w["rid"], other)])) == ("check_deleted", "not_recorded", "recorded")
    assert FC.public(FC.DELETED) is None and FC.public(None) is None
    assert FC.short(FC.DELETED, 1240) == f"1,240 · {FC.CHECK_DELETED}" and FC.short(None, 1240) == f"1,240 · {FC.NOT_RECORDED}"
    assert FC.text(FC.DELETED, 1) == f"1 page · {FC.CHECK_DELETED}" and FC.method(FC.DELETED) == FC.CHECK_DELETED
    assert FC.text("check_deleted", 2) == f"2 pages · {FC.CHECK_DELETED}" and FC.text("not_recorded", 2) == f"2 pages · {FC.NOT_RECORDED}"
    top = ex_["dimensions"]["performance"]["top"]
    assert (top[0]["counts"], top[0]["counts_status"]) == (None, "check_deleted")
    assert top[1]["counts_status"] == "recorded" and top[1]["counts"]["pages_counted"] == 3
    assert top[2]["counts"] is None and "counts_status" not in top[2]


# ------------------------------------------------------------------ T11, M10: resumed stage, one transaction
def test_resumed_stage_upserts_one_row(db):
    """R-6: a resumed visit stage calls apply again for the same check: the same row is updated, never duplicated."""
    async def body(pool):
        sid, tpl, _ = await _site(pool, "Resume")
        rid = await _run(pool, sid)
        await visit_stage(pool, rid, sid, visits(tpl, PRODUCT[:3], slow=2))       # first part: 3 pages visited
        fid = await _fid(pool, sid, "SLOW_MAIN_CONTENT")
        first = await _rec(pool, rid, fid)
        await visit_stage(pool, rid, sid, visits(tpl))                             # resumed: judged on every visit
        n = await pool.fetchval("SELECT count(*) FROM fix_counts WHERE run_id = $1 AND fix_id = $2", rid, fid)
        pk = await pool.fetchval("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = 'fix_counts'::regclass "
                                 "AND contype = 'p'")
        return first, await _rec(pool, rid, fid), n, pk
    first, second, n, pk = db(body)
    assert (first["pages_checked"], first["pages_found"]) == (3, 2)
    assert n == 1 and (second["pages_checked"], second["pages_found"], second["pages_counted"]) == (4, 3, 5000)
    assert pk == "PRIMARY KEY (run_id, fix_id)"


def test_counts_are_written_in_the_apply_transaction(db, monkeypatch):
    """M10: if writing the count records fails, the fixes and findings of that apply are rolled back with them."""
    real = analysis.record_counts

    async def broken(conn, run_id, ids, counts):
        await real(conn, run_id, ids, counts)
        raise RuntimeError("disk full")
    monkeypatch.setattr(analysis, "record_counts", broken)

    async def body(pool):
        sid, tpl, _ = await _site(pool, "Atomic")
        rid = await _run(pool, sid)
        with pytest.raises(RuntimeError):
            await analysis.apply(pool, rid, sid, [Item("TITLE_OVER_PIXELS", f"{BASE}/x", "coverage", fields={"value": "1"})], checked=1)
        return [await pool.fetchval(q, sid) for q in (
            "SELECT count(*) FROM fixes WHERE site_id = $1",
            "SELECT count(*) FROM findings fd JOIN runs r ON r.id = fd.run_id WHERE r.site_id = $1",
            "SELECT count(*) FROM fix_counts fc JOIN runs r ON r.id = fc.run_id WHERE r.site_id = $1")]
    assert db(body) == [0, 0, 0]


# ------------------------------------------------------------------ T12: remap after a check
def test_remap_after_a_check_keeps_the_recorded_key(db):
    """Check 1 under the old V5 mapping, check 2 renames one fix and supersedes another (split): check 1's records keep
    their fix_key; the superseded fix's history is readable through its record and its remap."""
    from test_remap_identity import _cycle, _legacy_items, _new_items, _site as rsite

    async def body(pool):
        sid, tid, _ = await rsite(pool, "CountsRemap")
        r1, _ = await _cycle(pool, sid, _legacy_items(tid))
        keys1 = {r["id"]: r["fix_key"] for r in await pool.fetch("SELECT id, fix_key FROM fixes WHERE site_id = $1", sid)}
        before = {r["fix_id"]: dict(r) for r in await pool.fetch("SELECT * FROM fix_counts WHERE run_id = $1", r1)}
        r2, out = await _cycle(pool, sid, _new_items(tid))
        after = {r["fix_id"]: dict(r) for r in await pool.fetch("SELECT * FROM fix_counts WHERE run_id = $1", r1)}
        fixes = {r["id"]: dict(r) for r in await pool.fetch("SELECT * FROM fixes WHERE site_id = $1", sid)}
        r2recs = {r["fix_id"]: dict(r) for r in await pool.fetch("SELECT * FROM fix_counts WHERE run_id = $1", r2)}
        rows1 = await ex.problem_rows(pool, r1)
        return r1, r2, out, before, after, fixes, r2recs, rows1, keys1
    r1, r2, out, before, after, fixes, r2recs, rows1, keys1 = db(body)
    assert out["fixes_renamed"] >= 1 and out["fixes_superseded"] >= 1
    assert before == after                                           # nothing about check 1's evidence moved
    renamed = [f for f in fixes.values() if f["rule"] == "H2_MISSING"][0]
    assert all(before[f]["fix_key"] == keys1[f] for f in before)    # the key each fix had in check 1
    assert before[renamed["id"]]["fix_key"] != renamed["fix_key"]
    assert r2recs[renamed["id"]]["fix_key"] == renamed["fix_key"]
    split = [f for f in fixes.values() if f["status"] == "superseded" and f["subject"] == "ACCESS_DENIED"][0]
    assert split["id"] in before and split["id"] not in r2recs and split["last_seen_run"] == r1
    assert {r[0] for r in rows1} == set(before)                      # check 1's Excel still lists check 1's fixes


# ------------------------------------------------------------------ T14: migration 032
def _rollback_032():
    sql = open(os.path.join(os.path.dirname(FC.__file__), "db", "migrations", FC.MIGRATION)).read()
    head = sql[sql.index("-- Rollback:"):sql.index("CREATE TABLE")]
    return "\n".join(re.sub(r"^--\s*(Rollback:)?\s*", "", ln) for ln in head.strip().splitlines() if ln.strip("- "))


def test_migration_032_is_additive_and_transactional():
    sql = open(os.path.join(os.path.dirname(FC.__file__), "db", "migrations", FC.MIGRATION)).read()
    body = "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--")).upper()
    stmts = [x.strip() for x in body.split(";") if x.strip()]
    assert [x.split("(")[0].split()[:3] for x in stmts] == [["CREATE", "TABLE", "IF"], ["CREATE", "INDEX", "IF"]]
    assert "CONCURRENTLY" not in body
    assert _rollback_032() == ("DROP TABLE IF EXISTS fix_counts;\n"
                               "DELETE FROM schema_migrations WHERE version = '032_fix_counts.sql';")


def test_migration_032_fresh_rollback_reapply_with_data(migrated):
    """Fresh: 032 applied after 031, in order; at 031 with data: the upgrade keeps every row and the checks already
    there are pre-3.4; the header's rollback SQL removes only the new table; re-apply is clean."""
    import asyncpg
    from qc6.db.migrate import migrate
    from test_remap_identity import _db
    dsn, admin = _db(migrated, "qc6_mig032")

    async def dump(c):
        return [tuple(r) for r in await c.fetch("SELECT id, site_id, status, started_at FROM runs ORDER BY id")], \
            [tuple(r) for r in await c.fetch("SELECT id, fix_key, pages_affected FROM fixes ORDER BY id")]

    async def main():
        c = await asyncpg.connect(admin)
        await c.execute("DROP DATABASE IF EXISTS qc6_mig032")
        await c.close()
        applied = await migrate(dsn)
        assert applied.index(FC.MIGRATION) == applied.index("031_score_explain.sql") + 1 and await migrate(dsn) == []
        c = await asyncpg.connect(dsn)
        try:
            cols = {r["column_name"]: (r["data_type"], r["is_nullable"]) for r in await c.fetch(
                "SELECT column_name, data_type, is_nullable FROM information_schema.columns WHERE table_name = 'fix_counts'")}
            assert cols["pages_checked"] == ("integer", "YES") and cols["pages_counted"] == ("integer", "NO")
            assert cols["count_method"] == ("text", "NO") and cols["fix_key"] == ("text", "NO")
            await c.execute(_rollback_032())                                         # now exactly at 031
            assert not await c.fetchval("SELECT to_regclass('fix_counts')")
            ws = await c.fetchval("INSERT INTO workspaces (name) VALUES ('M') RETURNING id")
            sid = await c.fetchval("INSERT INTO sites (workspace_id, name, base_url, primary_host, access_token) "
                                   "VALUES ($1,'M','https://m.test','m.test','tok') RETURNING id", ws)
            rid = await c.fetchval("INSERT INTO runs (site_id, kind, status, started_at) VALUES ($1,'coverage','completed',now()) "
                                   "RETURNING id", sid)
            fid = await c.fetchval("INSERT INTO fixes (site_id, fix_key, rule, severity, dimension, scope, title, pages_affected, "
                                   "last_seen_run, first_seen_run, source) VALUES ($1,'k','TITLE_MISSING','high','content','template',"
                                   "'t',77,$2,$2,'coverage') RETURNING id", sid, rid)
            at031 = await dump(c)
        finally:
            await c.close()
        assert await migrate(dsn) == [FC.MIGRATION] and await migrate(dsn) == []    # upgrade at 031 with data
        c = await asyncpg.connect(dsn)
        try:
            assert await dump(c) == at031
            assert await c.fetchval("SELECT count(*) FROM fix_counts") == 0
            assert await c.fetchval("SELECT r.started_at < m.applied_at FROM runs r, schema_migrations m "
                                    "WHERE r.id = $1 AND m.version = $2", rid, FC.MIGRATION)   # the existing check is pre-3.4
            await c.execute("INSERT INTO fix_counts (run_id, fix_id, fix_key, pages_checked, pages_found, pages_counted, "
                            "count_method, examples_stored) VALUES ($1,$2,'k',10,3,3,'measured',3)", rid, fid)
            for bad in ("(run_id, fix_id, fix_key, pages_found, pages_counted, count_method, examples_stored) "
                        "VALUES ($1,$2,'k',3,2,'measured',0)",                                   # counted < found
                        "(run_id, fix_id, fix_key, pages_found, pages_counted, count_method, examples_stored) "
                        "VALUES ($1,$2,'k',3,9,'projected',0)",                                  # projected without a basis
                        "(run_id, fix_id, fix_key, pages_found, pages_counted, count_method, examples_stored) "
                        "VALUES ($1,$2,'k',3,3,'guessed',0)"):
                with pytest.raises(asyncpg.PostgresError):
                    await c.execute("DELETE FROM fix_counts")
                    await c.execute("INSERT INTO fix_counts " + bad, rid, fid)
            await c.execute(_rollback_032())
            assert await dump(c) == at031 and not await c.fetchval("SELECT to_regclass('fix_counts')")
        finally:
            await c.close()
        assert await migrate(dsn) == [FC.MIGRATION]                                     # re-apply
        c = await asyncpg.connect(dsn)
        try:
            assert await dump(c) == at031 and await c.fetchval("SELECT count(*) FROM fix_counts") == 0
        finally:
            await c.close()
        c = await asyncpg.connect(admin)
        await c.execute("DROP DATABASE qc6_mig032")
        await c.close()
    asyncio.run(main())
