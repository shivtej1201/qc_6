"""Sitemap results agree across every place they appear (P2): Problems (fixes), the check's findings, the Sitemap files
inventory, the check summary, the workbook's QC Problems sheet (and its problem rows, which the CSV and ZIP also use),
and the problem figures of the summary and technical PDFs (report.check_problems).

Four real checks of one local site, on PostgreSQL:
 1. a tree with a nested index, repeats, a 404, invalid XML, a redirect and a server that keeps failing;
 2. the same tree again: same fixes, one finding per rule and file, nothing doubled;
 3. the invalid file repaired and the 404 child removed while the server still fails: the repaired file's fix is
    verified, the removed child's fix stays open (the tree wasn't read whole, so "no longer listed" proves nothing);
 4. the server answers too: the removed child's fix is verified.
"""
import asyncio
import os

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import openpyxl  # noqa: E402
import pytest  # noqa: E402

from test_sitemap_audit import _index, _urlset  # noqa: E402
from test_sitemap_fix_verification import _execute, _go  # noqa: E402
from test_sitemap_inventory import _site, _tree  # noqa: E402

FILE_RULES = ("SITEMAP_UNAVAILABLE", "SITEMAP_TOO_LARGE", "SITEMAP_DUPLICATE_URLS", "SITEMAP_FORMAT_INVALID")


@pytest.fixture()
def world(pg_pool, tmp_path, monkeypatch):
    from spider_site import SpiderSite
    from qc6.settings import settings
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    with SpiderSite(sitemap=True) as s:
        yield s, tmp_path

    async def tidy(pool):
        await pool.execute("UPDATE runs SET status = 'cancelled', finished_at = now() "
                           "WHERE status IN ('queued', 'running', 'pausing', 'paused', 'cancelling')")
    _go(pg_pool, tidy)


async def _check(pool, sid):
    from qc6 import services
    rid = await services.start_run(pool, sid, "coverage", {})
    assert await _execute(pool, rid, "w-cons") == "completed"
    return rid


async def _surfaces(pool, sid, rid, data_dir):
    """The sitemap-file problems of check rid as each place shows them: sets of (rule, sitemap address) or fix ids."""
    from qc6 import export as ex, report, sitemap_inventory
    site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
    fixes = {r["id"]: (r["rule"], r["subject"], r["status"]) for r in await pool.fetch(
        "SELECT id, rule, subject, status FROM fixes WHERE site_id = $1 AND rule = ANY($2)", sid, list(FILE_RULES))}
    found = await pool.fetch("SELECT f.id, f.rule, f.subject, count(*) AS n FROM findings fd JOIN fixes f ON f.id = fd.fix_id "
                             "WHERE fd.run_id = $1 AND f.rule = ANY($2) GROUP BY f.id, f.rule, f.subject", rid, list(FILE_RULES))
    inv = await sitemap_inventory.inventory(pool, sid, str(data_dir), rid, limit=1000)
    rows = await ex.problem_rows(pool, rid)
    path = await ex.workbook_file(pool, site, rid)
    try:
        wb = openpyxl.load_workbook(path, read_only=True)
        sheet = [r for r in wb["QC Problems"].iter_rows(values_only=True)]
        wb.close()
    finally:
        os.remove(path)
    head = sheet[0]
    probs = await report.check_problems(pool, rid)
    run_opts = await pool.fetchval("SELECT options FROM runs WHERE id = $1", rid)
    return {
        "fixes": fixes,
        "findings": {(r["rule"], r["subject"]) for r in found},
        "findings_per_fix": [r["n"] for r in found],
        "finding_ids": {r["id"] for r in found},
        "inventory": {(x["rule"], f["url"]) for f in inv["files"] for x in f["findings"]},
        "inventory_fix_ids": {x["fix_id"] for f in inv["files"] for x in f["findings"]},
        "inventory_outcomes": {o: sum(1 for f in inv["files"] if f["outcome"] == o) for o in {f["outcome"] for f in inv["files"]}},
        "summary_outcomes": run_opts["_sitemap_audit"]["outcomes"],
        "problem_rows": {r[0] for r in rows if r[0] in fixes},
        "sheet": {r[head.index("Problem no.")] for r in sheet[1:] if r and r[head.index("Problem no.")] in fixes},
        "pdf_rules": {g["rule"]: g["problems"] for g in probs["groups"] if g["rule"] in FILE_RULES},
        "inv": inv,
    }


def _agree(s):
    """Every place lists the same sitemap problems of the check."""
    assert s["inventory"] == s["findings"], (s["inventory"], s["findings"])
    assert s["inventory_fix_ids"] == s["finding_ids"]
    assert s["problem_rows"] == s["sheet"] == s["finding_ids"]
    pdf = {}
    for rule, _subject in s["findings"]:
        pdf[rule] = pdf.get(rule, 0) + 1
    assert s["pdf_rules"] == pdf
    assert all(n == 1 for n in s["findings_per_fix"])                      # one finding per rule and file per check
    assert s["inventory_outcomes"] == s["summary_outcomes"]


def test_sitemap_results_agree_everywhere_across_repeated_checks(pg_pool, world):
    s, data_dir = world
    b = s.base
    _tree(s)
    ws, sid = _go(pg_pool, lambda pool: _site(pool, s, "Consistent"))

    r1 = _go(pg_pool, lambda pool: _check(pool, sid))
    one = _go(pg_pool, lambda pool: _surfaces(pool, sid, r1, data_dir))
    _agree(one)
    assert ("SITEMAP_UNAVAILABLE", b + "/sm-gone.xml") in one["findings"]
    assert ("SITEMAP_FORMAT_INVALID", b + "/sm-broken.xml") in one["findings"]
    assert ("SITEMAP_DUPLICATE_URLS", b + "/sm-pages.xml") in one["findings"]
    assert not any(u.endswith("/sm-busy.xml") for _r, u in one["findings"])  # no clear answer: no finding
    assert all(st == "open" for _r, _u, st in one["fixes"].values())

    r2 = _go(pg_pool, lambda pool: _check(pool, sid))                       # the same tree again
    two = _go(pg_pool, lambda pool: _surfaces(pool, sid, r2, data_dir))
    _agree(two)
    assert two["findings"] == one["findings"] and set(two["fixes"]) == set(one["fixes"])   # same fixes, none added

    s.pages["/sm-broken.xml"] = _urlset(b)                                  # repaired (repeats the same pages)
    s.pages["/sitemap.xml"] = _index(b, ["/sm-pages.xml", "/sm-nested.xml", "/sm-broken.xml", "/sm-old.xml", "/sm-busy.xml"])
    r3 = _go(pg_pool, lambda pool: _check(pool, sid))
    three = _go(pg_pool, lambda pool: _surfaces(pool, sid, r3, data_dir))
    _agree(three)
    by = {(r, u): st for r, u, st in three["fixes"].values()}
    assert by[("SITEMAP_FORMAT_INVALID", b + "/sm-broken.xml")] == "verified"          # read with a clear answer
    assert by[("SITEMAP_UNAVAILABLE", b + "/sm-gone.xml")] == "open"                   # tree not whole: not judged
    assert three["inv"]["summary"]["complete"] == "PARTIAL"
    assert not any(f["url"].endswith("/sm-gone.xml") for f in three["inv"]["files"])  # no longer listed

    s.pages["/sm-busy.xml"] = _urlset(b)                                    # the server answers again
    r4 = _go(pg_pool, lambda pool: _check(pool, sid))
    four = _go(pg_pool, lambda pool: _surfaces(pool, sid, r4, data_dir))
    _agree(four)
    by = {(r, u): st for r, u, st in four["fixes"].values()}
    assert by[("SITEMAP_UNAVAILABLE", b + "/sm-gone.xml")] == "verified"
    assert four["inv"]["summary"]["complete"] == "COMPLETE"
    # each check keeps its own inventory: the first still shows the 404 and the failing server
    first = _go(pg_pool, lambda pool: _surfaces(pool, sid, r1, data_dir))
    assert {f["url"] for f in first["inv"]["files"] if f["outcome"] != "ok"} == {b + "/sm-gone.xml", b + "/sm-broken.xml",
                                                                                b + "/sm-busy.xml"}
