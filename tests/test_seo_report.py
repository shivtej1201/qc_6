"""SEO-1d: the SEO report of a check (qc6.seo_report, qc6.seo_report_render, the /seo/ endpoints) on real checks.

The key property: the site figures are exactly the page screen's per-page states, counted. Missing evidence is never
PASS; unfinished checks have no report; failed / old checks say so; exports escape formulas and stay off the event
loop; the cache only holds finished checks and follows the crawl file."""
import asyncio
import io
import json
import os
import sqlite3
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from qc6 import seo_report as SR  # noqa: E402
from qc6 import seo_report_render as RR  # noqa: E402
from qc6 import seo_status as S  # noqa: E402
from qc6 import services  # noqa: E402
from qc6.settings import settings  # noqa: E402
from test_seo_relations import LOAN, RelSite, html, lang_site_pages  # noqa: E402

H = {"X-QC-User": "lead@seorep.test"}


def site_pages():
    P = lang_site_pages()
    P["/formula"] = html("=HYPERLINK(\"http://evil.test\",\"x\")", "Personal loan", LOAN, "/d/shoe")   # canonical elsewhere
    return P


@pytest.fixture(scope="module")
def world(migrated, tmp_path_factory):
    settings.data_dir = str(tmp_path_factory.mktemp("seorep"))
    srv = RelSite(site_pages())
    import asyncpg
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        ws = await services.create_workspace(pool, "SeoRep Co", "lead@seorep.test", "Lee")
        sid = await services.create_site(pool, ws["workspace_id"], "SEO Report", srv.base, {"rate_rps": 50})
        runs = []
        for _ in range(2):
            rid = await services.start_run(pool, sid, "coverage", {"urls": srv.urls(), "images": False})
            await execute_run(pool, rid)
            runs.append(rid)
        empty = await services.create_site(pool, ws["workspace_id"], "Nothing yet", "http://localhost:9")
        other = await services.create_workspace(pool, "Other Co", "x@other-seorep.test", "X")
        osid = await services.create_site(pool, other["workspace_id"], "Theirs", "https://other.test")
        await pool.close()
        return {"site": sid, "runs": runs, "empty": empty, "other_site": osid, "base": srv.base}
    w = asyncio.run(seed())
    from qc6.api.app import app
    with TestClient(app) as c:
        w["c"] = c
        yield w
    srv.close()


def _pool(migrated):
    import asyncpg
    from qc6.db.pool import _init
    return asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)


def test_site_figures_are_the_page_screens_states_counted(world, migrated):
    """Every element's and every rule's page counts equal page_status() over every page of the check."""
    rid = world["runs"][1]
    summ = world["c"].get(f"/api/v2/runs/{rid}/seo/summary?pages=true&issues=true", headers=H).json()
    lean = world["c"].get(f"/api/v2/runs/{rid}/seo/summary", headers=H).json()      # the screen's call: no pages, no issues
    assert "pages" not in lean and "issues" not in lean and lean["issue_count"] == summ["issue_count"]
    assert lean == {k: v for k, v in summ.items() if k not in ("pages", "issues")}
    only_pages = world["c"].get(f"/api/v2/runs/{rid}/seo/summary?pages=true", headers=H).json()
    only_issues = world["c"].get(f"/api/v2/runs/{rid}/seo/summary?issues=true", headers=H).json()
    assert "issues" not in only_pages and only_pages["pages"] == summ["pages"]
    assert "pages" not in only_issues and only_issues["issues"] == summ["issues"]

    async def per_page():
        pool = await _pool(migrated)
        try:
            urls = [r["url"] for r in await pool.fetch("SELECT url FROM pages WHERE run_id = $1", rid)]
            return [await S.page_status(pool, rid, u, SR.db_path(rid)) for u in urls]
        finally:
            await pool.close()
    views = asyncio.run(per_page())
    assert summ["coverage"]["pages"] == len(views) >= 10
    cats = {c["key"]: dict.fromkeys(S.STATES, 0) for c in summ["categories"]}
    rules = {}
    for v in views:
        for c in v["categories"]:
            cats[c["key"]][c["state"]] += 1
            for r in c["rules"]:
                rules.setdefault(r["rule"], dict.fromkeys(S.STATES, 0))[r["state"]] += 1
    assert {c["key"]: c["counts"] for c in summ["categories"]} == cats
    assert {r["rule"]: r["counts"] for c in summ["categories"] for r in c["rules"]} == rules
    assert summ["totals"] == {s: sum(c[s] for c in cats.values()) for s in S.STATES}
    assert len(summ["pages"]) == len(views)
    # the SEO-1c relationships show up as patterns, from the stored record
    assert summ["mobile"] == {"pair_ok": 1, "not_reciprocal": 1, "pair_mismatch": 1}
    assert summ["hreflang"]["pages"] == 3 and summ["hreflang"]["annotations"] == 9 and summ["hreflang"]["mismatched"] == 3
    assert summ["canonical"]["pages"]["self"] >= 6 and summ["canonical"]["pages"]["same_host"] >= 2
    every = {t["rule"]: t for t in summ["issues"]}
    assert every["MOBILE_PAIR_MISMATCH"]["scored"] is False and every["HREFLANG_LANG_MISMATCH"]["pages"] == 3
    assert summ["issue_count"] == len(summ["issues"]) > len(summ["top_issues"]) == SR.TOP_ISSUES
    sev = [SR.SEV_RANK[t["severity"]] for t in summ["issues"]]
    assert sev == sorted(sev) and all(t["recommendation"] for t in summ["issues"])      # worst first; the fixes' own texts
    assert all(len(t["examples"]) <= SR.EXAMPLES and t["examples"] for t in summ["top_issues"])
    assert summ["check"]["id"] == rid and summ["check"]["status"] == "completed" and summ["check"]["finished_at"]


def test_a_check_without_record_never_reads_pass(world, migrated, tmp_path):
    """An old check (no SEO record) and a failed check: no PASS is invented; the report says why."""
    rid = world["runs"][0]
    db = SR.db_path(rid)
    S.drop_judged(db)
    summ = world["c"].get(f"/api/v2/runs/{rid}/seo/summary", headers=H).json()
    assert summ["coverage"]["recorded"] is False and summ["totals"][S.PASS] == 0
    page = world["c"].get(f"/api/v2/runs/{rid}/seo/report.html?audience=technical", headers=H).text
    assert "has no SEO record" in page and "never Pass" in page

    async def fail():
        pool = await _pool(migrated)
        try:
            await pool.execute("UPDATE runs SET status = 'failed' WHERE id = $1", rid)
        finally:
            await pool.close()
    asyncio.run(fail())
    failed = world["c"].get(f"/api/v2/runs/{rid}/seo/summary", headers=H).json()
    assert failed["check"]["status"] == "failed" and failed["totals"][S.PASS] == 0      # status is part of the cache key
    assert "did not finish" in world["c"].get(f"/api/v2/runs/{rid}/seo/report.html", headers=H).text


def test_unfinished_checks_have_no_report_and_other_workspaces_none_at_all(world, migrated):
    c = world["c"]

    async def queued():
        pool = await _pool(migrated)
        try:
            return await services.start_run(pool, world["empty"], "coverage", {"urls": ["http://localhost:9/"]})
        finally:
            await pool.close()
    rid = asyncio.run(queued())
    for path in ("summary", "report.html", "report.pdf", "report.xlsx"):
        r = c.get(f"/api/v2/runs/{rid}/seo/{path}", headers=H)
        assert r.status_code == 409 and "hasn't finished" in r.json()["title"], path
    assert c.get(f"/api/v2/runs/{rid}/seo/page-report.html?url=x", headers=H).status_code == 409
    assert not os.path.exists(SR.cache_path(rid))
    assert c.get(f"/api/v2/sites/{world['empty']}/seo/history", headers=H).json() == {"checks": []}     # empty state
    assert c.get("/api/v2/runs/999999/seo/summary", headers=H).status_code == 404
    assert c.get(f"/api/v2/runs/{world['runs'][1]}/seo/summary", headers={"X-QC-User": "x@other-seorep.test"}).status_code == 404
    assert c.get(f"/api/v2/sites/{world['site']}/seo/history", headers={"X-QC-User": "x@other-seorep.test"}).status_code == 404
    assert c.get(f"/api/v2/runs/{world['runs'][1]}/seo/report.doc", headers=H).status_code == 404


def test_executive_and_technical_reports(world):
    c, rid = world["c"], world["runs"][1]
    ex = c.get(f"/api/v2/runs/{rid}/seo/report.html", headers=H)
    assert ex.status_code == 200 and "default-src 'none'" in ex.headers["content-security-policy"]
    t = ex.text
    assert f"check #{rid}" in t and "SEO elements: pages in each state" in t and "Top SEO problems" in t
    assert "What to do first" in t and "Not scored" in t and "Every SEO rule" not in t
    assert "<script" not in t and '"http://evil.test"' not in t and "&quot;http://evil.test&quot;" in t   # escaped
    te = c.get(f"/api/v2/runs/{rid}/seo/report.html?audience=technical", headers=H).text
    assert "Every SEO rule" in te and "Canonical, mobile and language patterns" in te and "pairs that differ 1" in te
    assert "Technical SEO report" in te
    assert c.get(f"/api/v2/runs/{rid}/seo/report.html?audience=board", headers=H).status_code == 422


def test_pdfs_are_made(world):
    c, rid = world["c"], world["runs"][1]
    for aud in ("executive", "technical"):
        r = c.get(f"/api/v2/runs/{rid}/seo/report.pdf?audience={aud}", headers=H)
        assert r.status_code == 200 and r.content[:5] == b"%PDF-" and f"seo-{aud}" in r.headers["content-disposition"]
    p = c.get(f"/api/v2/runs/{rid}/seo/page-report.pdf", params={"url": world["base"] + "/d/hat"}, headers=H)
    assert p.status_code == 200 and p.content[:5] == b"%PDF-"


def test_page_report_shows_states_evidence_and_related_pages(world):
    c, rid, b = world["c"], world["runs"][1], world["base"]
    t = c.get(f"/api/v2/runs/{rid}/seo/page-report.html", params={"url": b + "/d/hat"}, headers=H).text
    assert "Page SEO report" in t and f"check #{rid}" in t and "MOBILE_PAIR_MISMATCH" in t and "Mobile version" in t
    assert "pair_mismatch" in t and "Not scored" in t
    assert c.get(f"/api/v2/runs/{rid}/seo/page-report.html", params={"url": b + "/nope"}, headers=H).status_code == 404


def test_workbook_sheets_escape_formulas(world):
    import openpyxl
    c, rid = world["c"], world["runs"][1]
    r = c.get(f"/api/v2/runs/{rid}/seo/report.xlsx", headers=H)
    assert r.status_code == 200 and "seo-workbook" in r.headers["content-disposition"]
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Summary", "Elements", "SEO GEO AEO scores", "Score rules", "Fix first", "AI crawlers",
                             "Rules", "SEO problems", "Pages", "SEO tags", "Canonical", "Mobile", "Hreflang"]
    probs = list(wb["SEO problems"].iter_rows(min_row=2, values_only=True))
    assert len(probs) == c.get(f"/api/v2/runs/{rid}/seo/summary", headers=H).json()["issue_count"]
    summary = {row[0]: row[1] for row in wb["Summary"].iter_rows(min_row=2, values_only=True)}
    assert summary["Check"] == rid and summary["Status"] == "completed" and summary["SEO record"] == "yes"
    titles = [row[4] for row in wb["Canonical"].iter_rows(min_row=2, values_only=True)]
    assert "'=HYPERLINK(\"http://evil.test\",\"x\")" in titles                      # text, never a formula
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            assert not any(isinstance(v, str) and v[:1] in "=+-@" for v in row), (ws.title, row)
    pages = list(wb["Pages"].iter_rows(min_row=2, values_only=True))
    assert len(pages) == len(c.get(f"/api/v2/runs/{rid}/seo/summary?pages=true", headers=H).json()["pages"])
    assert {row[3] for row in wb["Hreflang"].iter_rows(min_row=2, values_only=True)} == {"lang_ok", "lang_mismatch"}
    assert RR.cell("-1+1") == "'-1+1" and RR.cell("@x") == "'@x" and RR.cell("\tx") == "'\tx" and RR.cell(5) == 5


def test_history_and_comparison(world):
    c = world["c"]
    h = c.get(f"/api/v2/sites/{world['site']}/seo/history", headers=H).json()["checks"]
    assert [x["check"]["id"] for x in h] == sorted(world["runs"], reverse=True)         # newest first, both checks
    assert all(x["check"]["finished_at"] for x in h) and all(len(x["categories"]) == len(S.CATEGORIES) for x in h)
    a, b = world["runs"]
    cmp_ = c.get(f"/api/v2/sites/{world['site']}/seo/compare?a={b}&b={a}", headers=H).json()
    assert cmp_["a"]["id"] == a and cmp_["b"]["id"] == b                              # older one is A
    by = {r["rule"]: r for r in cmp_["rules"]}
    assert by["MOBILE_PAIR_MISMATCH"]["problem_pages_b"] == 1 and by["MOBILE_PAIR_MISMATCH"]["scored"] is False
    assert c.get(f"/api/v2/sites/{world['site']}/seo/compare?a={a}&b={a}", headers=H).status_code == 400
    assert c.get(f"/api/v2/sites/{world['empty']}/seo/compare?a={a}&b={b}", headers=H).status_code == 404   # not that site's


def test_a_check_before_seo1c2_compares_without_inventing_pass(world):
    """A summary whose record predates the mobile / hreflang rules reads them NOT_TESTED, so the comparison doesn't show
    a PASS for rules that didn't exist."""
    rid = world["runs"][1]
    summ = world["c"].get(f"/api/v2/runs/{rid}/seo/summary", headers=H).json()
    db = SR.db_path(rid)
    c = sqlite3.connect(db)
    c.execute("UPDATE qc_seo_judged_meta SET v = '1' WHERE k = 'relations'")
    c.commit()
    c.close()
    try:
        old = world["c"].get(f"/api/v2/runs/{rid}/seo/summary", headers=H).json()          # the file changed: recomputed
        r = {x["rule"]: x["counts"] for k in old["categories"] for x in k["rules"]}
        for rule in ("MOBILE_ALTERNATE_NOT_RECIPROCAL", "HREFLANG_LANG_MISMATCH"):
            assert r[rule][S.PASS] == 0 and r[rule][S.NOT_TESTED] > 0, rule
        cmp_ = SR.compare(old, summ)
        assert {x["rule"]: x for x in cmp_["rules"]}["MOBILE_PAIR_MISMATCH"]["a"][S.PASS] == 0
    finally:
        c = sqlite3.connect(db)
        c.execute("UPDATE qc_seo_judged_meta SET v = '2' WHERE k = 'relations'")
        c.commit()
        c.close()


def test_summary_is_cached_per_finished_check_and_follows_the_crawl_file(world, migrated, monkeypatch):
    rid = world["runs"][1]
    calls = []
    real = SR.build
    monkeypatch.setattr(SR, "build", lambda *a, **k: calls.append(1) or real(*a, **k))

    async def go():
        pool = await _pool(migrated)
        try:
            run = dict(await pool.fetchrow("SELECT * FROM runs WHERE id = $1", rid))
            if os.path.exists(SR.cache_path(rid)):
                os.unlink(SR.cache_path(rid))
            first = await asyncio.gather(*[SR.summary(pool, run) for _ in range(4)])      # concurrent: one computation
            n1 = len(calls)
            again = await SR.summary(pool, run)
            n2 = len(calls)
            c = sqlite3.connect(SR.db_path(rid))                  # any write to the crawl file changes the key
            c.execute("CREATE TABLE IF NOT EXISTS t_touch (x)")
            c.execute("DROP TABLE t_touch")
            c.commit()
            c.close()
            time.sleep(0.01)
            await SR.summary(pool, run)
            return first, again, n1, n2, len(calls)
        finally:
            await pool.close()
    first, again, n1, n2, n3 = asyncio.run(go())
    assert n1 == 1 and n2 == 1 and n3 == 2
    assert all(json.dumps(f, sort_keys=True, default=str) == json.dumps(first[0], sort_keys=True, default=str) for f in first)
    assert json.loads(json.dumps(first[0], default=str)) == again


def test_concurrent_exports_do_not_block_the_api(world):
    """Four workbook and PDF exports at once on one process while a cheap endpoint keeps answering."""
    import threading
    c, rid = world["c"], world["runs"][1]
    out, lat = [], []

    def get(path):
        out.append(c.get(path, headers=H).status_code)
    ts = [threading.Thread(target=get, args=(f"/api/v2/runs/{rid}/seo/report.{x}",)) for x in ("xlsx", "xlsx", "pdf", "pdf")]
    for t in ts:
        t.start()
    for _ in range(5):
        t0 = time.perf_counter()
        assert c.get("/api/v2/sites", headers=H).status_code == 200
        lat.append(time.perf_counter() - t0)
    for t in ts:
        t.join(120)
    assert out == [200] * 4 and max(lat) < 5, lat


def test_partial_checks_never_pass_site_wide_rules_and_say_so(world, migrated):
    """A real spot check, then the same check's record marked cut (stopped at a limit): site-wide rules read NOT_TESTED
    with the reason, never PASS, and the report names the kind of check."""
    from qc6.workers.runner import execute_run

    async def spot():                     # on the module's site; kept last so the history test sees only the two checks
        pool = await _pool(migrated)
        try:
            urls = [world["base"] + p for p in sorted(site_pages())[:2]]
            rid = await services.start_run(pool, world["site"], "coverage", {"urls": urls, "images": False,
                                           "spot": {"label": "two pages", "source": "test", "count": 2}})
            await execute_run(pool, rid)
            return rid, await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid)
        finally:
            await pool.close()
    rid, status = asyncio.run(spot())
    assert status == "completed"
    c = world["c"]
    site_wide = ("TITLE_DUPLICATE", "CANONICAL_SHARED", "MOBILE_ALTERNATE_NOT_RECIPROCAL")

    def check(reason, banner):
        summ = c.get(f"/api/v2/runs/{rid}/seo/summary", headers=H).json()
        rules = {r["rule"]: r for k in summ["categories"] for r in k["rules"]}
        for rule in site_wide:                # Not applicable stays allowed (e.g. a page without a canonical); Pass never
            n = rules[rule]["counts"]
            assert n[S.PASS] == n[S.FAIL] == n[S.WARNING] == 0 and n[S.NOT_TESTED] + n[S.NOT_APPLICABLE] == summ["coverage"]["pages"], rule
            assert rules[rule]["not_tested_reasons"].get(reason, 0) == n[S.NOT_TESTED], (rule, rules[rule])
        assert rules["TITLE_DUPLICATE"]["counts"][S.NOT_TESTED] == summ["coverage"]["pages"]
        assert banner in c.get(f"/api/v2/runs/{rid}/seo/report.html", headers=H).text
        return summ
    summ = check("spot", "A spot check of some pages")
    assert summ["check"]["spot"] is True and summ["check"]["record"]["spot"] is True and summ["coverage"]["pages"] == 2
    db = SR.db_path(rid)
    con = sqlite3.connect(db)
    con.executemany("UPDATE qc_seo_judged_meta SET v = ? WHERE k = ?",
                    [("false", "spot"), ("false", "whole"), (json.dumps("max_pages"), "cut")])
    con.commit()
    con.close()

    async def not_spot():                                      # now as a whole-site check that stopped at a page limit
        pool = await _pool(migrated)
        try:
            await pool.execute("UPDATE runs SET options = options - 'spot' WHERE id = $1", rid)
        finally:
            await pool.close()
    asyncio.run(not_spot())
    summ = check("cut", "A partial check (max_pages)")
    assert summ["check"]["spot"] is False and summ["check"]["record"]["whole"] is False
    assert summ["check"]["record"]["cut"] == "max_pages"


def _record(**kw):
    rec = {"whole": True, "spot": False, "cut": "", "pages_without_answer": 0, "robots_blocked_pages": 0, "images": True,
           "checker_errors": {}, "relations": 2, "modes": {}, "listed_by_rule": {}, "outcomes": {}}
    return {**rec, **kw}


def _counts(summ):
    return {r["rule"]: r["counts"] for c in summ["categories"] for r in c["rules"]}


def test_build_keeps_the_worst_severity_the_page_outcome_and_capped_rules():
    """build() on its own: a rule found twice on a page counts at its worst severity (in either order); a removed page
    reads Not applicable, never Pass; a capped rule reads Not tested on pages not listed, never Pass."""
    run = {"id": 1, "kind": "coverage", "status": "completed", "options": {}, "summary": {}}
    local = SR.read_local_bulk("")
    page = {"http_status": 200, "crawlability": "crawled", "indexability_reason": ""}
    clean = SR.build(run, [{"url": "http://a.test/c", **page}], [], [], [], _record(), local)
    rule = next(r for r, n in _counts(clean).items() if n[S.PASS] == 1)
    for order in (("high", "low"), ("low", "high")):
        found = [{"page_url": "http://a.test/c", "rule": rule, "fix_subject": "", "severity": s, "subject": ""} for s in order]
        n = _counts(SR.build(run, [{"url": "http://a.test/c", **page}], found, [], [], _record(), local))[rule]
        assert n[S.FAIL] == 1 and n[S.WARNING] == 0, order
    gone = SR.build(run, [{"url": "http://a.test/c", **page, "http_status": 404}], [], [], [], _record(), local)
    assert _counts(gone)[rule] == {**dict.fromkeys(S.STATES, 0), S.NOT_APPLICABLE: 1}
    assert gone["coverage"]["outcomes"] == {"removed": 1}
    capped = SR.build(run, [{"url": "http://a.test/c", **page}], [], [rule], [], _record(), local)
    assert _counts(capped)[rule][S.PASS] == 0 and _counts(capped)[rule][S.NOT_TESTED] == 1
    assert capped["categories"] and {k: v for c in capped["categories"] for r in c["rules"] if r["rule"] == rule
                                     for k, v in r["not_tested_reasons"].items()} == {"too_many_pages": 1}


def test_compare_with_a_summary_missing_a_rule_invents_no_figure():
    """compare(): a rule absent from the older summary has no problem count and no change there, not 0."""
    run = {"id": 1, "kind": "coverage", "status": "completed", "options": {}, "summary": {}}
    page = [{"url": "http://a.test/c", "http_status": 200, "crawlability": "crawled", "indexability_reason": ""}]
    b = SR.build(run, page, [], [], [], _record(), SR.read_local_bulk(""))
    a = json.loads(json.dumps(b))
    gone = a["categories"][0]["rules"].pop(0)["rule"]
    row = {r["rule"]: r for r in SR.compare(a, b)["rules"]}[gone]
    assert row["a"] is None and row["problem_pages_a"] is None and row["change"] is None


def test_run_query_is_limited_to_the_members_workspace(world, migrated):
    """The repo query itself refuses another workspace's check (the endpoint also checks the site)."""
    from qc6 import repo

    async def go():
        pool = await _pool(migrated)
        try:
            mine = await pool.fetchval("SELECT workspace_id FROM sites WHERE id = $1", world["site"])
            theirs = await pool.fetchval("SELECT workspace_id FROM sites WHERE id = $1", world["other_site"])
            rid = world["runs"][1]
            return (await repo.get_run_for_seo_report(pool, rid, mine), await repo.get_run_for_seo_report(pool, rid, theirs))
        finally:
            await pool.close()
    mine, theirs = asyncio.run(go())
    assert mine is not None and mine["id"] == world["runs"][1] and theirs is None


def test_cached_summary_follows_later_changes_to_the_fix_rows(world, migrated):
    """Fix rows are shared by a site's checks: a later check (or a remap) rewrites a fix's texts and severity. A finished
    check's cached summary must then match a fresh computation, never the texts from when it was cached.

    Since migration 035 a check keeps its own texts (fix_counts.texts) and its report shows those, so a later rewrite
    of the fix row doesn't reach it (asserted first). A check recorded before 035 has none and reads the fix row's:
    that is the case where the cached summary must follow the rewrite, so the rest runs on such a check."""
    c, rid = world["c"], world["runs"][1]
    before = c.get(f"/api/v2/runs/{rid}/seo/summary?issues=true", headers=H).json()
    fix = before["top_issues"][0]["fix_id"]
    assert c.get(f"/api/v2/runs/{rid}/seo/report.xlsx", headers=H).status_code == 200        # cached before the change

    async def edit(text, legacy):
        pool = await _pool(migrated)
        try:
            old = await pool.fetchval("SELECT texts FROM fixes WHERE id = $1", fix)
            own = await pool.fetchval("SELECT texts FROM fix_counts WHERE fix_id = $1 AND run_id = $2", fix, rid)
            await pool.execute("UPDATE fixes SET texts = jsonb_set(texts, '{fix}', to_jsonb($2::text)) WHERE id = $1", fix, text)
            if legacy:                                   # as a check recorded before migration 035: no texts of its own
                await pool.execute("UPDATE fix_counts SET texts = NULL WHERE fix_id = $1 AND run_id = $2", fix, rid)
            return old, own
        finally:
            await pool.close()
    old, own = asyncio.run(edit("Rewritten by a later check", legacy=False))
    assert own is not None                               # the check recorded its own texts
    kept = c.get(f"/api/v2/runs/{rid}/seo/summary?issues=true", headers=H).json()
    assert {t["fix_id"]: t["recommendation"] for t in kept["top_issues"]}[fix] != "Rewritten by a later check"
    asyncio.run(edit("Rewritten by a later check", legacy=True))
    try:
        after = c.get(f"/api/v2/runs/{rid}/seo/summary?issues=true", headers=H).json()
        assert {t["fix_id"]: t["recommendation"] for t in after["top_issues"]}[fix] == "Rewritten by a later check"
        assert after["inputs"] != before["inputs"]
        import openpyxl                                    # the cached workbook follows too
        wb = openpyxl.load_workbook(io.BytesIO(c.get(f"/api/v2/runs/{rid}/seo/report.xlsx", headers=H).content), read_only=True)
        assert any("Rewritten by a later check" in str(v) for row in wb["SEO problems"].iter_rows(values_only=True) for v in row)
    finally:
        async def restore():
            pool = await _pool(migrated)
            try:
                await pool.execute("UPDATE fixes SET texts = $2 WHERE id = $1", fix, old)
                await pool.execute("UPDATE fix_counts SET texts = $3 WHERE fix_id = $1 AND run_id = $2", fix, rid, own)
            finally:
                await pool.close()
        asyncio.run(restore())


def test_core_summary_is_read_without_its_detail(world, migrated, monkeypatch):
    """The screen / PDF path reads only the small core file; the per-page states and problems are a separate file read
    for the workbook and ?pages= / ?issues=. A missing detail file makes a detail request recompute, never a partial
    answer."""
    rid = world["runs"][1]
    calls = []
    real = SR.build
    monkeypatch.setattr(SR, "build", lambda *a, **k: calls.append(1) or real(*a, **k))

    async def go():
        pool = await _pool(migrated)
        try:
            run = dict(await pool.fetchrow("SELECT * FROM runs WHERE id = $1", rid))
            full = await SR.summary(pool, run, detail=True)
            n0 = len(calls)
            assert os.path.exists(SR.cache_path(rid)) and os.path.exists(SR.cache_path(rid, detail=True))
            os.unlink(SR.cache_path(rid, detail=True))
            core = await SR.summary(pool, run)                     # still a hit: the core doesn't need the detail
            n1 = len(calls)
            again = await SR.summary(pool, run, detail=True)       # detail gone: recomputed, complete
            return full, core, again, n0, n1, len(calls)
        finally:
            await pool.close()
    full, core, again, n0, n1, n2 = asyncio.run(go())
    assert n1 == n0 and n2 == n1 + 1
    assert set(SR.DETAIL) <= set(full) and not set(SR.DETAIL) & set(core)
    assert core == {k: v for k, v in json.loads(json.dumps(full, default=str)).items() if k not in SR.DETAIL}
    assert json.loads(json.dumps(again, default=str)) == json.loads(json.dumps(full, default=str))


def test_concurrent_workbook_requests_build_it_once(world, monkeypatch):
    """Four workbook requests for one finished check at once: one build (report_cache single flight), four identical
    files; a later request is served from the cache."""
    import threading
    from qc6 import report_cache
    from qc6.api import app as A
    report_cache.clear()
    c, rid = world["c"], world["runs"][1]
    builds, real = [], A._seo_workbook
    monkeypatch.setattr(A, "_seo_workbook", lambda *a, **k: builds.append(1) or (time.sleep(0.3), real(*a, **k))[1])
    out = []
    ts = [threading.Thread(target=lambda: out.append(c.get(f"/api/v2/runs/{rid}/seo/report.xlsx", headers=H))) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(120)
    assert [r.status_code for r in out] == [200] * 4 and len({r.content for r in out}) == 1
    assert out[0].headers["content-disposition"].endswith('.xlsx"') and len(builds) == 1
    assert c.get(f"/api/v2/runs/{rid}/seo/report.xlsx", headers=H).content == out[0].content and len(builds) == 1


def _many_pages(n):
    return [{"url": f"http://a.test/p{i}", "http_status": 200, "crawlability": "crawled", "indexability_reason": ""}
            for i in range(n)]


def test_build_hands_the_interpreter_lock_over_and_counts_the_same(monkeypatch):
    """build() sleeps every YIELD_EVERY_S of counting (YIELD_S each), and the counts don't depend on it."""
    run = {"id": 1, "kind": "coverage", "status": "completed", "options": {}, "summary": {}}
    pages, local = _many_pages(50), SR.read_local_bulk("")
    found = [{"page_url": "http://a.test/p3", "rule": "TITLE_MISSING", "fix_subject": "", "severity": "high", "subject": ""}]
    monkeypatch.setattr(SR, "YIELD_EVERY_S", 1e9)
    plain = SR.build(run, pages, found, [], [], _record(), local)
    slept, real = [], time.sleep
    monkeypatch.setattr(SR.time, "sleep", lambda s: slept.append(s) or real(s))
    monkeypatch.setattr(SR, "YIELD_EVERY_S", 0.0)
    assert SR.build(run, pages, found, [], [], _record(), local) == plain
    assert len(slept) == len(pages) and set(slept) == {SR.YIELD_S}

