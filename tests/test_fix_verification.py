"""Phase 3.1: a check verifies a fix only from pages it got a conclusive answer from (PostgreSQL).

Before: a fix a complete check didn't find became 'verified' even when the page it was found on timed out, answered
5xx / 429 or was blocked in that check, and came back as 'regressed' in the next healthy one. Now such a page verifies
nothing (the fix keeps its status, one 'unverified' event per check); 404 / 410 verify as a page removal.
"""
import asyncio
import os

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import httpx  # noqa: E402
import pytest  # noqa: E402

from qc6 import insights, services  # noqa: E402
from qc6.workers import analysis  # noqa: E402
from qc6.workers.analysis import REMOVED, Item, close_run, page_outcome, page_outcomes, visit_outcomes  # noqa: E402
from qc6.workers.visit import VisitResult  # noqa: E402

BASE = "https://www.example.com"
A, B, C = f"{BASE}/a/one", f"{BASE}/a/two", f"{BASE}/b/three"

# (http_status, crawlability, indexability_reason) as coverage writes them to `pages`
OK = (200, "crawled", "INDEXABLE")
GONE404 = (404, "crawled", "NON_200_STATUS")
GONE410 = (410, "crawled", "NON_200_STATUS")
SERVER = (503, "crawled", "NON_200_STATUS")
RATE = (429, "fetch_failed", "CRAWL_FAILED")
TIMEOUT = (None, "fetch_failed", "CRAWL_FAILED")           # timeout, DNS, TLS, reset: no answer at all
ROBOTS = (None, "robots_blocked", "ROBOTS_BLOCKED")
PENDING = (None, "pending", "UNKNOWN")
NOT_PARSED = (200, "crawled", "UNKNOWN")
DENIED = (403, "crawled", "NON_200_STATUS")
LOOP = (301, "crawled", "REDIRECT")                         # redirect still 3xx at the end (loop / too many hops)
REDIRECT_OK = (200, "crawled", "REDIRECT")                  # requested URL redirected, destination answered 200
REDIRECT_GONE = (404, "crawled", "REDIRECT")


# ------------------------------------------------------------------ the eligibility table itself
@pytest.mark.parametrize("row, want", [
    (OK, None), (REDIRECT_OK, None), (GONE404, REMOVED), (GONE410, REMOVED), (REDIRECT_GONE, REMOVED),
    (SERVER, "http_5xx"), ((500, "crawled", "NON_200_STATUS"), "http_5xx"), (RATE, "fetch_failed"),
    ((429, "crawled", "NON_200_STATUS"), "rate_limited"), (TIMEOUT, "fetch_failed"), (ROBOTS, "robots_blocked"),
    (PENDING, "not_fetched"), (NOT_PARSED, "not_parsed"), (DENIED, "access_denied"),
    ((401, "crawled", "NON_200_STATUS"), "access_denied"), (LOOP, "redirect_unresolved"),
    ((400, "crawled", "NON_200_STATUS"), "http_4xx"), ((200, None, "INDEXABLE"), "unknown"),
    ((None, "crawled", "UNKNOWN"), "unknown"), ((204, "crawled", "NON_200_STATUS"), None),
])
def test_page_outcome_table(row, want):
    assert page_outcome(*row) == want


def test_visit_outcomes():
    v = lambda url, status="ok", code=200, device="desktop": VisitResult(url, device, 1, status=status, http_status=code)
    out = visit_outcomes([v(A), v(B, code=503), v(C, "failed", None), v(f"{BASE}/x", code=None),
                          v(f"{BASE}/g", code=410), v(f"{BASE}/m"), v(f"{BASE}/m", "challenged", None, "mobile"),
                          v(f"{BASE}/s", "skipped", None)])
    assert A not in out                                                  # loaded with 2xx: inspected
    assert out[f"{BASE}/x"] == "visit_no_response"                       # the browser ran, but no HTTP answer: nothing inspected
    assert out[B] == "http_5xx" and out[C] == "visit_failed" and out[f"{BASE}/s"] == "visit_skipped"
    assert out[f"{BASE}/g"] == REMOVED
    assert out[f"{BASE}/m"] == "visit_challenged"                        # one device failed: the page is inconclusive


# ------------------------------------------------------------------ helpers
def _go(pg_pool, fn):
    async def main():
        pool = await pg_pool()
        try:
            return await fn(pool)
        finally:
            await pool.close()
    return asyncio.run(main())


async def _site(pool, name):
    ws = await services.create_workspace(pool, name, f"{name.lower()}@verify.test", name)
    sid = await services.create_site(pool, ws["workspace_id"], name, BASE, {})
    tid = await pool.fetchval("INSERT INTO templates (site_id, fingerprint, name, path_pattern) VALUES ($1,0,'Articles','/a/*') "
                              "RETURNING id", sid)
    return sid, tid, ws["member_id"]


async def _run(pool, sid, spot=None):
    opts = {"spot": True, "urls": spot} if spot else {}
    return await pool.fetchval("INSERT INTO runs (site_id, kind, status, started_at, finished_at, options) "
                               "VALUES ($1,'coverage','completed',now(),now(),$2) RETURNING id", sid, opts)


async def _pages(pool, rid, rows):
    await pool.executemany("INSERT INTO pages (run_id, url, path, http_status, crawlability, indexability_reason) "
                           "VALUES ($1,$2,'/',$3,$4,$5)", [(rid, u, *r) for u, r in rows.items()])


async def _check(pool, sid, items, pages, spot=None, again=False):
    """One coverage check the way run_coverage does it: pages written, fixes applied, lifecycle closed."""
    rid = await _run(pool, sid, spot)
    await _pages(pool, rid, pages)
    await analysis.apply(pool, rid, sid, items, spot=spot is not None)
    # whole-site check: only the pages it has a record of (import_coverage's inspected_pages), cross-page rules judged
    sp = set(spot) if spot else await covered_pages(pool, rid)
    out = await close_run(pool, rid, sid, ["coverage"], complete=True, pages=sp, outcomes=await page_outcomes(pool, rid),
                          judge_cross_page=not spot)
    if again:                                              # the same check closed twice (retry / resume)
        out = {"first": out, "second": await close_run(pool, rid, sid, ["coverage"], complete=True, pages=sp,
                                                       outcomes=await page_outcomes(pool, rid), judge_cross_page=not spot)}
    return rid, out


def page_item(url):                                         # page-scoped: one fix per page
    return Item("TITLE_OVER_PIXELS", url, "coverage", fields={"value": "600 px"})


def tpl_item(url, tid):                                     # template-scoped: one fix for every page of the template
    return Item("TITLE_MISSING", url, "coverage", template_id=tid)


async def _fix(pool, sid, rule, url=None):
    if url is None:
        return await pool.fetchrow("SELECT * FROM fixes WHERE site_id = $1 AND rule = $2", sid, rule)
    return await pool.fetchrow("SELECT f.* FROM fixes f WHERE f.site_id = $1 AND f.rule = $2 AND f.example_url = $3", sid, rule, url)


async def _events(pool, fid):
    return [(r["kind"], r["detail"]) for r in await pool.fetch("SELECT kind, detail FROM fix_events WHERE fix_id = $1 ORDER BY id", fid)]


async def _after_outage(pool, name, outcome):
    """Check 1 finds a page-scoped problem on A; check 2 (complete) gets `outcome` from A and doesn't find it."""
    sid, tid, _ = await _site(pool, name)
    await _check(pool, sid, [page_item(A)], {A: OK})
    rid, out = await _check(pool, sid, [], {A: outcome})
    f = await _fix(pool, sid, "TITLE_OVER_PIXELS", A)
    return sid, f, await _events(pool, f["id"]), out


# ------------------------------------------------------------------ 1-9: one page, each outcome
def test_2xx_page_verifies(pg_pool):
    async def body(pool):
        _, f, ev, out = await _after_outage(pool, "Ok", OK)
        assert f["status"] == "verified" and ev[-1][0] == "verified" and "basis" not in ev[-1][1]
        assert out.get("verified") == 1 and "unverified" not in out
    _go(pg_pool, body)


@pytest.mark.parametrize("row", [GONE404, GONE410, REDIRECT_GONE], ids=["404", "410", "redirect-to-404"])
def test_removed_page_verifies_as_removal(pg_pool, row):
    async def body(pool):
        _, f, ev, out = await _after_outage(pool, f"Gone{row[0]}{row[2]}", row)
        assert f["status"] == "verified"
        assert ev[-1] == ("verified", {"from": "open", "to": "verified", "basis": "page_removed"})
        assert out["verified"] == 1 and out["verified_page_removed"] == 1
    _go(pg_pool, body)


def test_redirect_resolved_to_200_verifies(pg_pool):
    async def body(pool):
        _, f, ev, _ = await _after_outage(pool, "Redir", REDIRECT_OK)
        assert f["status"] == "verified" and "basis" not in ev[-1][1]
    _go(pg_pool, body)


@pytest.mark.parametrize("row, why", [
    (SERVER, "http_5xx"), (RATE, "fetch_failed"), ((429, "crawled", "NON_200_STATUS"), "rate_limited"),
    (TIMEOUT, "fetch_failed"), ((None, "fetch_failed", "CRAWL_FAILED"), "fetch_failed"),   # DNS / network: same record
    (ROBOTS, "robots_blocked"), (PENDING, "not_fetched"), (NOT_PARSED, "not_parsed"), (DENIED, "access_denied"),
    ((401, "crawled", "NON_200_STATUS"), "access_denied"), (LOOP, "redirect_unresolved"),
    ((200, None, "INDEXABLE"), "unknown"),
], ids=["5xx", "429-fetch-failed", "429-crawled", "timeout", "dns-network", "robots", "pending", "not-parsed", "403",
        "401", "redirect-loop", "no-crawl-record"])
def test_inconclusive_page_does_not_verify(pg_pool, row, why):
    async def body(pool):
        _, f, ev, out = await _after_outage(pool, f"Bad{why}{row[0]}", row)
        assert f["status"] == "open" and not f["regressed"]
        assert [k for k, _ in ev] == ["found", "unverified"]
        assert ev[-1][1] == {"pages": 1, "example": A, "why": why}
        assert out == {"unverified": 1, "unverified_events": 1}
    _go(pg_pool, body)


# ------------------------------------------------------------------ 10-11: mixed checks, isolation
def test_mixed_check_and_one_failed_page_never_affects_another(pg_pool):
    async def body(pool):
        sid, tid, _ = await _site(pool, "Mixed")
        await _check(pool, sid, [page_item(A), page_item(B), page_item(C)], {A: OK, B: OK, C: OK})
        # check 2: A down, B fine without the problem, C removed
        _, out = await _check(pool, sid, [], {A: SERVER, B: OK, C: GONE404})
        fa, fb, fc = [await _fix(pool, sid, "TITLE_OVER_PIXELS", u) for u in (A, B, C)]
        assert (fa["status"], fb["status"], fc["status"]) == ("open", "verified", "verified")
        assert out == {"unverified": 1, "unverified_events": 1, "verified": 2, "verified_page_removed": 1}
    _go(pg_pool, body)


def test_template_fix_waits_while_any_of_its_pages_is_inconclusive(pg_pool):
    async def body(pool):
        sid, tid, _ = await _site(pool, "Tpl")
        await _check(pool, sid, [tpl_item(A, tid), tpl_item(B, tid)], {A: OK, B: OK})
        _, out = await _check(pool, sid, [], {A: OK, B: TIMEOUT})        # gone from A, unknown on B
        f = await _fix(pool, sid, "TITLE_MISSING")
        assert f["status"] == "open" and out["unverified"] == 1
        _, out = await _check(pool, sid, [], {A: OK, B: OK})             # both answer: now it is fixed
        f = await _fix(pool, sid, "TITLE_MISSING")
        assert f["status"] == "verified" and not f["regressed"]
    _go(pg_pool, body)


def test_pages_outside_the_check_are_not_verified(pg_pool):
    """Final policy: a page this check has no record of (not discovered, not reached) says nothing. Before: verified."""
    async def body(pool):
        sid, tid, _ = await _site(pool, "Outside")
        await _check(pool, sid, [page_item(A)], {A: OK})
        f0 = await _fix(pool, sid, "TITLE_OVER_PIXELS", A)
        _, out = await _check(pool, sid, [], {B: SERVER}, again=True)      # A isn't in this check at all
        f = await _fix(pool, sid, "TITLE_OVER_PIXELS", A)
        assert (f["status"], f["regressed"], f["updated_at"]) == ("open", False, f0["updated_at"])
        assert [k for k, _ in await _events(pool, f["id"])] == ["found"]  # no verified / unverified / regressed event
        assert out["first"] == {} and out["second"] == {}
    _go(pg_pool, body)


# ------------------------------------------------------------------ 12-14: spot checks, no false regression, idempotence
def test_spot_check_uses_the_same_policy(pg_pool):
    async def body(pool):
        sid, tid, _ = await _site(pool, "Spot")
        await _check(pool, sid, [page_item(A), page_item(B)], {A: OK, B: OK})
        _, out = await _check(pool, sid, [], {A: SERVER, B: OK}, spot=[A, B])
        assert (await _fix(pool, sid, "TITLE_OVER_PIXELS", A))["status"] == "open"
        assert (await _fix(pool, sid, "TITLE_OVER_PIXELS", B))["status"] == "verified"
        _, out = await _check(pool, sid, [], {A: GONE410}, spot=[A])
        fa = await _fix(pool, sid, "TITLE_OVER_PIXELS", A)
        assert fa["status"] == "verified" and (await _events(pool, fa["id"]))[-1][1]["basis"] == "page_removed"
    _go(pg_pool, body)


def test_no_false_regression_after_an_inconclusive_check(pg_pool):
    async def body(pool):
        sid, tid, _ = await _site(pool, "Regress")
        await _check(pool, sid, [page_item(A)], {A: OK})
        await _check(pool, sid, [], {A: SERVER})                          # outage: kept open (was: verified)
        await _check(pool, sid, [page_item(A)], {A: OK})                  # still there: open, NOT "regressed"
        f = await _fix(pool, sid, "TITLE_OVER_PIXELS", A)
        assert f["status"] == "open" and not f["regressed"]
        assert [k for k, _ in await _events(pool, f["id"])] == ["found", "unverified"]
    _go(pg_pool, body)


def test_repeated_completion_is_idempotent(pg_pool):
    async def body(pool):
        sid, tid, _ = await _site(pool, "Again")
        await _check(pool, sid, [page_item(A), page_item(B)], {A: OK, B: OK})
        _, out = await _check(pool, sid, [], {A: SERVER, B: OK}, again=True)
        assert out["first"]["unverified_events"] == 1 and out["second"]["unverified_events"] == 0
        assert out["second"].get("verified") is None                      # B was verified once, not twice
        for u in (A, B):
            ev = [k for k, _ in await _events(pool, (await _fix(pool, sid, "TITLE_OVER_PIXELS", u))["id"])]
            assert ev.count("unverified") + ev.count("verified") == 1
    _go(pg_pool, body)


def test_status_owner_ticket_and_comments_are_kept(pg_pool):
    async def body(pool):
        sid, tid, mid = await _site(pool, "Keep")
        await _check(pool, sid, [page_item(A)], {A: OK})
        f = await _fix(pool, sid, "TITLE_OVER_PIXELS", A)
        await services.update_fix(pool, f["id"], mid, "in_progress", mid, False, "on it", "https://jira.test/X-1")
        await _check(pool, sid, [], {A: TIMEOUT})
        g = await _fix(pool, sid, "TITLE_OVER_PIXELS", A)
        assert (g["status"], g["owner_id"], g["ticket_url"], g["fix_key"]) == ("in_progress", mid, "https://jira.test/X-1", f["fix_key"])
    _go(pg_pool, body)


# ------------------------------------------------------------------ 15: Insights
def test_insights_counts_exclude_inconclusive_checks(pg_pool):
    async def body(pool):
        sid, tid, _ = await _site(pool, "Ins")
        r1, _ = await _check(pool, sid, [page_item(A), page_item(B), page_item(C)], {A: OK, B: OK, C: OK})
        r2, _ = await _check(pool, sid, [], {A: SERVER, B: OK, C: GONE404})
        r3, _ = await _check(pool, sid, [page_item(A)], {A: OK})
        flow = await insights._fix_flow(pool, sid, await pool.fetch("SELECT id, started_at, finished_at FROM runs WHERE id = ANY($1::bigint[]) "
                                                                    "ORDER BY id", [r1, r2, r3]))
        by = {r["run_id"]: r for r in flow["runs"]}
        assert (by[r2]["verified"], by[r2]["verified_removed"], by[r2]["unverified"], by[r2]["regressed"]) == (2, 1, 1, 0)
        assert (by[r3]["verified"], by[r3]["regressed"]) == (0, 0)        # before 3.1: A verified in r2, regressed in r3
        assert flow["totals_after_first"] == {"new": 0, "verified": 2, "regressed": 0}
    _go(pg_pool, body)


# ------------------------------------------------------------------ 16: Phase 2 remap / superseded untouched
def test_superseded_and_closed_fixes_are_never_held_or_moved(pg_pool):
    async def body(pool):
        sid, tid, mid = await _site(pool, "Closed")
        await _check(pool, sid, [page_item(A), page_item(B), page_item(C)], {A: OK, B: OK, C: OK})
        ids = {u: (await _fix(pool, sid, "TITLE_OVER_PIXELS", u))["id"] for u in (A, B, C)}
        await pool.execute("UPDATE fixes SET status = 'superseded' WHERE id = $1", ids[A])
        await services.update_fix(pool, ids[B], mid, "wont_fix")
        await pool.execute("UPDATE fixes SET status = 'verified' WHERE id = $1", ids[C])
        _, out = await _check(pool, sid, [], {A: SERVER, B: SERVER, C: SERVER})
        st = {u: (await pool.fetchrow("SELECT status FROM fixes WHERE id = $1", i))["status"] for u, i in ids.items()}
        assert st == {A: "superseded", B: "wont_fix", C: "verified"} and out == {}
        assert not await pool.fetchval("SELECT count(*) FROM fix_events WHERE kind = 'unverified' AND fix_id = ANY($1::bigint[])",
                                       list(ids.values()))
    _go(pg_pool, body)


# ------------------------------------------------------------------ the integration stage (tool failures)
def test_integration_tool_failure_does_not_verify(pg_pool, monkeypatch):
    from fixture_site import FixtureSite
    from qc6.workers import extras
    state = {"nu": "ok"}
    real = httpx.AsyncHTTPTransport()

    async def handler(req: httpx.Request):
        if req.url.host == "nu.test":
            if state["nu"] == "down":
                raise httpx.ConnectError("nu down")
            return httpx.Response(200, json={"messages": [{"type": "error", "lastLine": 3, "message": "Stray end tag."}]})
        return await real.handle_async_request(req)
    site_srv = FixtureSite()
    extras.set_transport(httpx.MockTransport(handler))
    monkeypatch.setenv("QC6_NU_URL", "http://nu.test")
    for k in ("QC6_LANGUAGETOOL_URL", "QC6_LIGHTHOUSE_CMD", "QC6_PSI_KEY", "QC6_PAGESPEED_KEY"):
        monkeypatch.delenv(k, raising=False)

    async def body(pool):
        ws = await services.create_workspace(pool, "Tool Co", "t@tool.test", "Tia")
        sid = await services.create_site(pool, ws["workspace_id"], "Tool", site_srv.base, {})
        tid = await pool.fetchval("INSERT INTO templates (site_id, fingerprint, name, page_count) VALUES ($1,1,'Products',5) RETURNING id", sid)
        site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))

        async def one():
            rid = await pool.fetchval("INSERT INTO runs (site_id, kind, status) VALUES ($1,'full','running') RETURNING id", sid)
            await pool.execute("INSERT INTO pages (run_id, url, path, template_id, http_status) VALUES ($1,$2,'/product/1',$3,200)",
                               rid, site_srv.base + "/product/1", tid)
            return await extras.run_extras(pool, rid, site)
        await one()
        assert (await _fix(pool, sid, "HTML_INVALID"))["status"] == "open"
        state["nu"] = "down"
        await one()                                                       # the checker failed: nothing is known
        f = await _fix(pool, sid, "HTML_INVALID")
        ev = await _events(pool, f["id"])
        assert f["status"] == "open" and ev[-1][0] == "unverified" and ev[-1][1]["why"] == "nu_error"
    try:
        _go(pg_pool, body)
    finally:
        extras.set_transport(None)
        site_srv.close()


# ------------------------------------------------------------------ 13: a full check end to end (worker, crawler, PostgreSQL)
def test_full_check_end_to_end_outage_then_recovery(pg_pool, tmp_path, monkeypatch):
    from spider_site import SpiderSite, page
    from qc6.settings import settings
    from qc6.workers.runner import CLAIM_SQL, execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    html = {"Content-Type": "text/html; charset=utf-8"}
    no_title = '<!doctype html><html lang="en"><head><meta charset="utf-8"></head><body><h1>Flaky</h1><p>' + "words " * 60 + "</p></body></html>"

    with SpiderSite(sitemap=False, extra={"/c": (200, html, page("C", [("/flaky", "flaky")])),
                                          "/flaky": (200, html, no_title)}) as site:
        flaky = site.base + "/flaky"

        async def check(pool, sid):
            await pool.execute("UPDATE runs SET status = 'cancelled' WHERE status IN ('queued', 'running', 'pausing')")
            rid = await services.start_run(pool, sid, "coverage", {"images": False})
            assert await pool.fetchval(CLAIM_SQL, "w-verify") == rid
            await execute_run(pool, rid)
            run = await pool.fetchrow("SELECT status, error, summary FROM runs WHERE id = $1", rid)
            assert run["status"] == "completed", run["error"]
            return rid, run["summary"]

        async def body(pool):
            ws = await services.create_workspace(pool, "Flaky Co", "f@flaky.test", "Fay")
            sid = await services.create_site(pool, ws["workspace_id"], "Flaky", site.base,
                                             {"rate_rps": 50, "scope": {"exclude": ["/skip/*"]}, "spider": True})
            r1, _ = await check(pool, sid)
            # the fixes check 1 found on /flaky only (whatever rules they are)
            only = [r["fix_id"] for r in await pool.fetch(
                """SELECT fix_id FROM findings WHERE run_id = $1 GROUP BY fix_id HAVING bool_and(page_url = $2)""", r1, flaky)]
            assert only, "check 1 should find something on the page without a title"
            site.pages["/flaky"] = (503, html, "<h1>down</h1>")
            r2, s2 = await check(pool, sid)
            assert (await pool.fetchrow("SELECT http_status, crawlability FROM pages WHERE run_id = $1 AND url = $2", r2, flaky))["http_status"] == 503
            after_outage = {r["id"]: r["status"] for r in await pool.fetch("SELECT id, status FROM fixes WHERE id = ANY($1::bigint[])", only)}
            held = await pool.fetchval("SELECT count(*) FROM fix_events WHERE run_id = $1 AND kind = 'unverified' AND fix_id = ANY($2::bigint[])", r2, only)
            site.pages["/flaky"] = (200, html, page("Flaky fixed", []))
            r3, _ = await check(pool, sid)
            after_fix = {r["id"]: (r["status"], r["regressed"]) for r in await pool.fetch(
                "SELECT id, status, regressed FROM fixes WHERE id = ANY($1::bigint[])", only)}
            return only, after_outage, held, s2, after_fix
        only, after_outage, held, s2, after_fix = _go(pg_pool, body)

    assert set(after_outage.values()) == {"open"}, after_outage           # before 3.1: all "verified"
    assert held == len(only) and s2["lifecycle"].get("unverified") == len(only)
    assert set(after_fix.values()) == {("verified", False)}               # page answers again without the problem


# ================================================================== Phase 3.1 hardening
# ------------------------------------------------------------------ 1. a check that finished but didn't reach every page
from qc6.workers.analysis import covered_pages, truncation  # noqa: E402


@pytest.mark.parametrize("options, stats, want", [
    ({}, {}, None),                                                                      # sitemap check, nothing cut
    ({"_truncated": "max_pages"}, {}, "max_pages"),                                      # list / sitemap cut at discovery
    ({"_truncated": "max_pages_seeds"}, {}, "max_pages_seeds"),
    ({}, {"spider": {"enabled": True, "max_pages": 3, "inventory_rows": 3, "rejected": {"limit": 7}}}, "spider_max_pages"),
    ({}, {"spider": {"enabled": True, "max_pages": 3, "inventory_rows": 3, "rejected": {}}}, "spider_max_pages"),   # resumed: count lost
    ({}, {"spider": {"enabled": True, "max_pages": 300000, "inventory_rows": 40, "rejected": {"depth": 2}}}, "spider_max_depth"),
    ({}, {"spider": {"enabled": True, "max_pages": 300000, "inventory_rows": 40, "rejected": {"external": 9}}}, None),  # nothing cut
    ({}, {"spider": {"enabled": False, "max_pages": 3, "inventory_rows": 3}}, None),
    (None, None, None),
])
def test_truncation_reads_run_metadata(options, stats, want):
    assert truncation(options, stats) == want


async def _partial_check(pool, sid, items, pages, again=False):
    """A whole-site check the page limit cut short: closed the way import_coverage closes it then."""
    rid = await _run(pool, sid)
    await _pages(pool, rid, pages)
    await analysis.apply(pool, rid, sid, items, spot=False)
    reach = await covered_pages(pool, rid)
    out = await close_run(pool, rid, sid, ["coverage"], complete=True, pages=reach, outcomes=await page_outcomes(pool, rid))
    if again:
        out = {"first": out, "second": await close_run(pool, rid, sid, ["coverage"], complete=True, pages=reach,
                                                       outcomes=await page_outcomes(pool, rid))}
    return rid, out


def test_truncated_check_keeps_fixes_of_unreached_pages(pg_pool):
    async def body(pool):
        sid, tid, _ = await _site(pool, "Cut")
        await _check(pool, sid, [page_item(A), page_item(B), page_item(C), tpl_item(A, tid), tpl_item(B, tid)],
                     {A: OK, B: OK, C: OK})
        await pool.execute("UPDATE fixes SET status = 'in_progress' WHERE site_id = $1 AND example_url = $2", sid, C)
        _, out = await _partial_check(pool, sid, [], {A: OK, C: SERVER}, again=True)    # B never reached
        st = {u: (await _fix(pool, sid, "TITLE_OVER_PIXELS", u))["status"] for u in (A, B, C)}
        assert st == {A: "verified", B: "open", C: "in_progress"}                        # reached+fixed / unreached / failed
        assert (await _fix(pool, sid, "TITLE_MISSING"))["status"] == "open"              # template fix: B unreached
        fb = await _fix(pool, sid, "TITLE_OVER_PIXELS", B)
        assert [k for k, _ in await _events(pool, fb["id"])] == ["found"]                # no event, nothing moved
        assert out["first"] == {"verified": 1, "unverified": 1, "unverified_events": 1}
        assert out["second"] == {"unverified": 1, "unverified_events": 0}                 # idempotent
    _go(pg_pool, body)


def test_page_omitted_from_a_complete_sitemap_check_is_not_verified(pg_pool):
    """A complete, uncut check whose sitemap no longer lists B: A (inspected, fixed) verifies; B stays as it was."""
    async def body(pool):
        sid, tid, _ = await _site(pool, "Whole")
        await _check(pool, sid, [page_item(A), page_item(B)], {A: OK, B: OK})
        _, out = await _check(pool, sid, [], {A: OK})                     # B gone from the sitemap
        assert {u: (await _fix(pool, sid, "TITLE_OVER_PIXELS", u))["status"] for u in (A, B)} == {A: "verified", B: "open"}
        fb = await _fix(pool, sid, "TITLE_OVER_PIXELS", B)
        assert [k for k, _ in await _events(pool, fb["id"])] == ["found"] and out == {"verified": 1}
        _, out = await _check(pool, sid, [], {B: GONE404})                # requested directly later: 404 = removal
        fb = await _fix(pool, sid, "TITLE_OVER_PIXELS", B)
        assert fb["status"] == "verified" and (await _events(pool, fb["id"]))[-1][1]["basis"] == "page_removed"
    _go(pg_pool, body)


def test_template_fix_is_not_closed_because_some_pages_are_absent(pg_pool):
    async def body(pool):
        sid, tid, _ = await _site(pool, "TplAbsent")
        await _check(pool, sid, [tpl_item(A, tid), tpl_item(B, tid), tpl_item(C, tid)], {A: OK, B: OK, C: OK})
        _, out = await _check(pool, sid, [], {A: OK, B: OK}, again=True)  # C not in this check
        f = await _fix(pool, sid, "TITLE_MISSING")
        assert f["status"] == "open" and [k for k, _ in await _events(pool, f["id"])] == ["found"]
        _, out = await _check(pool, sid, [], {A: OK, B: OK, C: OK})       # every page it was found on inspected
        assert (await _fix(pool, sid, "TITLE_MISSING"))["status"] == "verified"
    _go(pg_pool, body)


def test_cross_page_fix_is_judged_only_by_an_uncut_whole_site_check(pg_pool):
    """Orphans, duplicates, sitemap membership need the whole site: an uncut check judges them (from its inspected
    pages), a check the limits cut or a spot check never does."""
    async def body(pool):
        sid, tid, _ = await _site(pool, "Cross")
        item = Item("ORPHAN_PAGE", A, "coverage", fields={"value": "no links"})
        await _check(pool, sid, [item], {A: OK, B: OK})
        _, out = await _partial_check(pool, sid, [], {A: OK, B: OK})      # cut by a limit: says nothing
        assert (await _fix(pool, sid, "ORPHAN_PAGE"))["status"] == "open"
        _, out = await _check(pool, sid, [], {A: OK}, spot=[A])           # spot check: says nothing
        assert (await _fix(pool, sid, "ORPHAN_PAGE"))["status"] == "open"
        _, out = await _check(pool, sid, [], {A: OK, B: OK})              # whole site, uncut, A inspected: verified
        assert (await _fix(pool, sid, "ORPHAN_PAGE"))["status"] == "verified"
    _go(pg_pool, body)


@pytest.mark.parametrize("robots, sitemaps, want", [
    ({"url": f"{BASE}/robots.txt", "status": 200}, [], {A, f"{BASE}/robots.txt"}),
    ({"url": f"{BASE}/robots.txt", "status": 404}, [], {A, f"{BASE}/robots.txt"}),   # answered: there is none
    ({"url": f"{BASE}/robots.txt", "status": 503}, [], {A}),                          # no conclusive answer
    ({"url": f"{BASE}/robots.txt", "status": None, "error": "ConnectError"}, [], {A}),
    (None, [f"{BASE}/sitemap.xml", ""], {A, f"{BASE}/sitemap.xml"}),                  # sitemaps that gave pages
])
def test_inspected_pages_of_a_whole_site_check(pg_pool, robots, sitemaps, want):
    from qc6.workers.coverage import inspected_pages

    async def body(pool):
        sid, tid, _ = await _site(pool, "Reach")
        rid = await _run(pool, sid)
        await _pages(pool, rid, {A: OK})
        return await inspected_pages(pool, rid, robots, {"_sitemaps": sitemaps})
    assert _go(pg_pool, body) == want


def test_robots_txt_fix_verifies_only_when_robots_txt_answered(pg_pool):
    from qc6.workers.coverage import inspected_pages
    robots = f"{BASE}/robots.txt"

    async def body(pool):
        sid, tid, _ = await _site(pool, "Robots")
        await _check(pool, sid, [Item("ROBOTS_TXT_SITEMAP", robots, "coverage", fields={"value": "no Sitemap line"})], {A: OK})
        out = []
        for raw in ({"url": robots, "status": 503}, {"url": robots, "status": 200}):
            rid = await _run(pool, sid)
            await _pages(pool, rid, {A: OK})
            await close_run(pool, rid, sid, ["coverage"], complete=True, judge_cross_page=True,
                            pages=await inspected_pages(pool, rid, raw, {}), outcomes=await page_outcomes(pool, rid))
            out.append((await _fix(pool, sid, "ROBOTS_TXT_SITEMAP"))["status"])
        return out
    assert _go(pg_pool, body) == ["open", "verified"]


def test_discovery_flags_the_page_limit(monkeypatch):
    from qc6.workers.runner import check_seeds, discover_urls
    site = {"base_url": BASE, "primary_host": "www.example.com", "settings": {"max_pages": 3}}
    urls = [f"{BASE}/p/{i}" for i in range(5)]
    opts = {"urls": list(urls)}
    assert asyncio.run(discover_urls(site, opts)) == urls[:3] and opts["_truncated"] == "max_pages"
    opts = {"urls": urls[:3]}
    asyncio.run(discover_urls(site, opts))
    assert "_truncated" not in opts                                       # exactly the limit: nothing was cut
    spider = {**site, "settings": {"max_pages": 3, "spider": True}}
    opts = {"urls": urls[:3]}                                             # 3 seeds + the home page > 3
    seeds = asyncio.run(check_seeds(spider, opts))
    assert len(seeds) == 3 and opts["_truncated"] == "max_pages_seeds"
    opts = {"urls": urls[:2]}
    asyncio.run(check_seeds(spider, opts))
    assert "_truncated" not in opts


def test_spider_page_limit_end_to_end(pg_pool, tmp_path, monkeypatch):
    """Check 1 reaches /flaky (no title). Check 2 stops at max_pages=3 before it: processing is finished (nothing
    pending) but coverage isn't, so /flaky's fixes keep their status (before: verified, then 'regressed' in check 3)."""
    from spider_site import SpiderSite, page
    from qc6.settings import settings
    from qc6.workers.runner import CLAIM_SQL, execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    html = {"Content-Type": "text/html; charset=utf-8"}
    no_title = '<!doctype html><html lang="en"><head><meta charset="utf-8"></head><body><h1>Flaky</h1><p>' + "words " * 60 + "</p></body></html>"

    with SpiderSite(sitemap=False, extra={"/c": (200, html, page("C", [("/flaky", "flaky")])),
                                          "/flaky": (200, html, no_title)}) as site:
        flaky = site.base + "/flaky"

        async def check(pool, sid, opts):
            await pool.execute("UPDATE runs SET status = 'cancelled' WHERE status IN ('queued', 'running', 'pausing')")
            rid = await services.start_run(pool, sid, "coverage", {"images": False, **opts})
            assert await pool.fetchval(CLAIM_SQL, "w-cut") == rid
            await execute_run(pool, rid)
            run = await pool.fetchrow("SELECT status, error, summary FROM runs WHERE id = $1", rid)
            assert run["status"] == "completed", run["error"]
            return rid, run["summary"]

        async def body(pool):
            ws = await services.create_workspace(pool, "Cut Co", "c@cut.test", "Cy")
            sid = await services.create_site(pool, ws["workspace_id"], "Cut", site.base,
                                             {"rate_rps": 50, "scope": {"exclude": ["/skip/*"]}, "spider": True})
            r1, s1 = await check(pool, sid, {})
            only = [r["fix_id"] for r in await pool.fetch(
                "SELECT fix_id FROM findings WHERE run_id = $1 GROUP BY fix_id HAVING bool_and(page_url = $2)", r1, flaky)]
            assert only and "coverage_partial" not in s1["lifecycle"]
            r2, s2 = await check(pool, sid, {"max_pages": 3})
            reached = {r["url"] for r in await pool.fetch("SELECT url FROM pages WHERE run_id = $1", r2)}
            st2 = {r["status"] for r in await pool.fetch("SELECT status FROM fixes WHERE id = ANY($1::bigint[])", only)}
            site.pages["/flaky"] = (200, html, page("Flaky fixed", []))
            r3, s3 = await check(pool, sid, {})
            st3 = {(r["status"], r["regressed"]) for r in await pool.fetch(
                "SELECT status, regressed FROM fixes WHERE id = ANY($1::bigint[])", only)}
            return reached, s2, st2, s3, st3
        reached, s2, st2, s3, st3 = _go(pg_pool, body)

    assert flaky not in reached and len(reached) <= 3
    assert s2["spider"]["rejected"].get("limit") and s2["lifecycle"]["coverage_partial"] == "spider_max_pages"
    assert st2 == {"open"}                                                # before the fix: {"verified"}
    assert "coverage_partial" not in s3["lifecycle"] and st3 == {("verified", False)}


# ------------------------------------------------------------------ 2. VisitResult built field by field
def test_stored_visit_maps_every_field():
    from qc6.workers.visit_stage import _result_of
    row = {"page_url": "U", "device": "mobile", "template_id": 7, "status": "challenged", "http_status": 403,
           "vitals": {"LCP": 1}, "a11y": [{"id": "a11y"}], "render_diff": {"h1": "rd"}, "console": ["console"],
           "consent": {"clicked": "c"}, "screenshot": "shot.jpg", "timeline": [{"step": "open"}], "error": "Cloudflare",
           "duration_ms": 1234}
    v = _result_of(row)
    assert (v.url, v.device, v.template_id, v.status, v.http_status) == ("U", "mobile", 7, "challenged", 403)
    assert (v.vitals, v.a11y, v.render_diff, v.console) == ({"LCP": 1}, [{"id": "a11y"}], {"h1": "rd"}, ["console"])
    assert (v.consent, v.screenshot, v.timeline, v.error, v.duration_ms) == ({"clicked": "c"}, "shot.jpg", [{"step": "open"}], "Cloudflare", 1234)
    assert v.lcp_element == {}                                            # not stored: never filled from another column
    assert visit_outcomes([v]) == {"U": "visit_challenged"}


def test_resumed_visits_read_back_correctly_and_latest_counts(pg_pool):
    from qc6.workers.visit_stage import _all_results

    async def body(pool):
        sid, tid, _ = await _site(pool, "Resume")
        rid = await _run(pool, sid)
        ins = ("INSERT INTO visits (run_id, page_url, template_id, device, status, http_status, a11y, error, duration_ms) "
               "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)")
        await pool.execute(ins, rid, A, tid, "mobile", "challenged", 403, [], "Akamai", 10)     # retried on resume ...
        await pool.execute(ins, rid, A, tid, "mobile", "ok", 200, [{"id": "color-contrast"}], None, 900)   # ... and loaded
        await pool.execute(ins, rid, B, tid, "desktop", "failed", None, [], "Page did not load: timeout", 20000)
        await pool.execute(ins, rid, C, tid, "desktop", "skipped", None, [], "host challenged; visits stopped", 0)
        res = {(v.url, v.device): v for v in await _all_results(pool, rid)}
        a = res[(A, "mobile")]
        assert (a.status, a.http_status, a.a11y, a.error, a.duration_ms) == ("ok", 200, [{"id": "color-contrast"}], None, 900)
        b = res[(B, "desktop")]
        assert (b.status, b.error, b.duration_ms, b.timeline) == ("failed", "Page did not load: timeout", 20000, [])
        return visit_outcomes(res.values())
    out = _go(pg_pool, body)
    assert out == {B: "visit_failed", C: "visit_skipped"}                 # A loaded on the retry: inspected


def test_failed_browser_visits_hold_visit_fixes(pg_pool):
    async def body(pool):
        sid, tid, _ = await _site(pool, "Browser")
        r1 = await _run(pool, sid)
        await analysis.apply(pool, r1, sid, [Item("A11Y_SERIOUS", u, "visit", tid, "color-contrast") for u in (A, B, C)])
        r2 = await _run(pool, sid)
        vs = [VisitResult(url=A, device="desktop", template_id=tid, status="failed", error="Page did not load"),
              VisitResult(url=B, device="mobile", template_id=tid, status="ok", http_status=None),
              VisitResult(url=C, device="desktop", template_id=tid, status="ok", http_status=200)]
        await close_run(pool, r2, sid, ["visit"], complete=True, outcomes=visit_outcomes(vs))
        return (await _fix(pool, sid, "A11Y_SERIOUS"))["status"], await pool.fetchval(
            "SELECT detail->>'why' FROM fix_events WHERE run_id = $1 AND kind = 'unverified'", r2)
    status, why = _go(pg_pool, body)
    assert status == "open" and why in ("visit_failed", "visit_no_response")      # template fix: A and B gave nothing


# ------------------------------------------------------------------ 3. fetch_page / fetch_html network failures
def _fetch(monkeypatch, handler, url=f"{BASE}/p"):
    from qc6.settings import settings
    from qc6.workers import extras
    monkeypatch.setattr(settings, "allow_private_targets", True)
    extras.set_transport(httpx.MockTransport(handler))
    try:
        site = {"primary_host": "www.example.com", "base_url": BASE, "access_token": "t", "settings": {}}
        return asyncio.run(extras.fetch_page(url, site)), asyncio.run(extras.fetch_html(url, site))
    finally:
        extras.set_transport(None)


def _raise(exc):
    def h(req):
        raise exc
    return h


@pytest.mark.parametrize("exc, name", [
    (httpx.ConnectError("[Errno -2] Name or service not known"), "ConnectError"),     # DNS
    (httpx.ConnectError("Connection refused"), "ConnectError"),
    (httpx.ReadTimeout("timed out"), "ReadTimeout"),
    (httpx.RemoteProtocolError("Server disconnected"), "RemoteProtocolError"),
    (OSError(101, "Network is unreachable"), "OSError"),                              # raw socket error from the pinned transport
])
def test_fetch_page_network_errors_are_inconclusive(monkeypatch, exc, name):
    (html, why), plain = _fetch(monkeypatch, _raise(exc))
    assert html is None and plain is None and why.startswith(f"fetch_error: {name}")
    assert str(exc).split(":")[0][:20] in why or not str(exc)                         # the original reason is kept


def test_fetch_page_ssrf_refusal_is_inconclusive(monkeypatch):
    from qcv5.crawler.safe_net import BlockedAddress
    (html, why), _ = _fetch(monkeypatch, _raise(BlockedAddress("10.0.0.1 is not a public address")))
    assert html is None and why.startswith("fetch_error: BlockedAddress")


@pytest.mark.parametrize("status, ctype, want", [
    (200, "text/html", None), (404, "text/html", REMOVED), (410, "text/html", REMOVED), (503, "text/html", "http_5xx"),
    (429, "text/html", "rate_limited"), (403, "text/html", "access_denied"), (200, "application/pdf", "not_html"),
])
def test_fetch_page_http_answers(monkeypatch, status, ctype, want):
    (html, why), _ = _fetch(monkeypatch, lambda req: httpx.Response(status, headers={"content-type": ctype}, text="<p>x</p>"))
    assert why == want and (html == "<p>x</p>") == (want is None)


def test_fetch_page_off_site_url_is_refused_without_a_request(monkeypatch):
    calls = []
    (html, why), _ = _fetch(monkeypatch, lambda req: calls.append(req) or httpx.Response(200), url="https://other.test/x")
    assert (html, why, calls) == (None, "fetch_refused", [])


def test_fetch_page_programming_errors_are_not_hidden(monkeypatch):
    with pytest.raises(TypeError):
        _fetch(monkeypatch, _raise(TypeError("bug")))


def test_integration_page_fetch_failure_holds_its_fixes(pg_pool, monkeypatch):
    from fixture_site import FixtureSite
    from qc6.workers import extras
    state = {"site": "up"}
    real = httpx.AsyncHTTPTransport()

    async def handler(req: httpx.Request):
        if req.url.host == "nu.test":
            return httpx.Response(200, json={"messages": [{"type": "error", "lastLine": 3, "message": "Stray end tag."}]})
        if state["site"] == "down":
            raise httpx.ConnectError("[Errno -3] Temporary failure in name resolution")
        return await real.handle_async_request(req)
    site_srv = FixtureSite()
    extras.set_transport(httpx.MockTransport(handler))
    monkeypatch.setenv("QC6_NU_URL", "http://nu.test")
    for k in ("QC6_LANGUAGETOOL_URL", "QC6_LIGHTHOUSE_CMD", "QC6_PSI_KEY", "QC6_PAGESPEED_KEY"):
        monkeypatch.delenv(k, raising=False)

    async def body(pool):
        ws = await services.create_workspace(pool, "Net Co", "n@net.test", "Nia")
        sid = await services.create_site(pool, ws["workspace_id"], "Net", site_srv.base, {})
        tid = await pool.fetchval("INSERT INTO templates (site_id, fingerprint, name, page_count) VALUES ($1,1,'Products',5) RETURNING id", sid)
        site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))

        async def one():
            rid = await pool.fetchval("INSERT INTO runs (site_id, kind, status) VALUES ($1,'full','running') RETURNING id", sid)
            await pool.execute("INSERT INTO pages (run_id, url, path, template_id, http_status) VALUES ($1,$2,'/product/1',$3,200)",
                               rid, site_srv.base + "/product/1", tid)
            return await extras.run_extras(pool, rid, site)
        await one()
        state["site"] = "down"
        out = await one()                                                 # before: ConnectError escaped and failed the stage
        f = await _fix(pool, sid, "HTML_INVALID")
        ev = await _events(pool, f["id"])
        return f["status"], ev[-1], out["extras_report"]["pages"][0]
    try:
        status, last, entry = _go(pg_pool, body)
    finally:
        extras.set_transport(None)
        site_srv.close()
    assert status == "open" and last[0] == "unverified" and last[1]["why"] == "fetch_error"
    assert entry["fetch_error"].startswith("fetch_error: ConnectError") and "name resolution" in entry["fetch_error"]


# ------------------------------------------------------------------ 4. journeys
def _journey_item(name):
    return Item("JOURNEY_FAILED", BASE, "journey", None, name, {"value": 2}, {"failure": "button missing"})


def test_journeys_only_verify_their_own_journey(pg_pool, monkeypatch):
    from qc6.workers import journey as J
    from qc6.workers.runner import journey_stage
    plan = {}

    class FakeRunner:
        def __init__(self, *a, **k):
            pass

        async def run(self, spec):
            st = plan[spec["name"]]
            out = J.JourneyOutcome(spec["name"], "desktop", status=st)
            if st == "failed":
                out.failed_step, out.failure_text = 2, "Add to cart: button missing"
                out.steps = [J.StepOutcome(1, "open", "Open /"), J.StepOutcome(2, "click", "Add to cart", "failed"),
                             J.StepOutcome(3, "click", "Checkout", "skipped", "Not reached")]
            return out
    monkeypatch.setattr(J, "JourneyRunner", FakeRunner)

    async def body(pool):
        sid, tid, _ = await _site(pool, "Jour")
        site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
        ids = {}
        for n in ("Buy", "Search", "Login"):
            ids[n] = await pool.fetchval("INSERT INTO journeys (site_id, name, spec, source_yaml) VALUES ($1,$2,$3,'') RETURNING id",
                                         sid, n, {"name": n, "steps": [{"open": "/"}]})
        r0 = await _run(pool, sid)
        await analysis.apply(pool, r0, sid, [_journey_item(n) for n in ids])            # all three failed before
        await _check(pool, sid, [page_item(A)], {A: OK})                                # a page fix journeys must not touch
        await pool.execute("UPDATE journeys SET enabled = false WHERE name = 'Login'")
        plan.update(Buy="failed", Search="passed")
        r1 = await _run(pool, sid)
        out = await journey_stage(pool, None, r1, site, opts={"journey_ids": [ids["Buy"], ids["Search"], ids["Login"]]})
        st = {r["subject"]: r["status"] for r in await pool.fetch("SELECT subject, status FROM fixes WHERE site_id = $1 AND rule = 'JOURNEY_FAILED'", sid)}
        r2 = await _run(pool, sid)
        out2 = await journey_stage(pool, None, r2, site, opts={"journey_ids": [ids["Buy"]]})     # only Buy runs, fails again
        st2 = {r["subject"]: r["status"] for r in await pool.fetch("SELECT subject, status FROM fixes WHERE site_id = $1 AND rule = 'JOURNEY_FAILED'", sid)}
        return out, st, out2, st2, (await _fix(pool, sid, "TITLE_OVER_PIXELS", A))["status"]
    out, st, out2, st2, page_status = _go(pg_pool, body)
    assert st == {"Buy": "open", "Search": "verified", "Login": "open"}    # failed+skipped steps / passed / disabled: not run
    assert out["journey_lifecycle"] == {"verified": 1}
    assert st2 == {"Buy": "open", "Search": "verified", "Login": "open"} and out2["journey_lifecycle"] == {}
    assert page_status == "open"                                          # journeys never touch page fixes


# ================================================================== Phase 3.1 coverage safety
# ------------------------------------------------------------------ 1. URL lists cut before the check starts
def test_list_truncation_reads_new_and_legacy_lists():
    from qc6.jobs import list_truncation
    assert list_truncation({"note": {}, "intake": {"capped": False}}) is None                 # complete list
    assert list_truncation({"note": {"capped": False}, "intake": None}) is None
    assert list_truncation({"note": {"truncated": "max_pages"}, "intake": {}}) == "max_pages"
    assert list_truncation({"note": {"capped": True}, "intake": {}}) == "list_cap"           # lists made before 3.1
    assert list_truncation({"note": {}, "intake": {"capped": True}}) == "list_cap"


async def _wait_list(pool, lid):
    for _ in range(300):
        row = await pool.fetchrow("SELECT * FROM url_lists WHERE id = $1", lid)
        if row["status"] != "extracting":
            return row
        await asyncio.sleep(0.1)
    raise AssertionError("list still extracting")


def test_list_capped_during_creation_marks_the_check_partial(pg_pool, monkeypatch):
    from qc6 import intake, jobs
    monkeypatch.setattr(intake, "MAX_URLS", 3)                         # the intake's own limit (sheets, pasted, sitemaps)

    async def body(pool):
        ws = await services.create_workspace(pool, "Cap Co", "cap@cap.test", "Cal")
        me = {"workspace_id": ws["workspace_id"], "id": ws["member_id"], "role": "owner"}
        whole = await jobs.from_text(pool, me, "\n".join(f"{BASE}/w/{i}" for i in range(3)))
        cut = await jobs.from_text(pool, me, "\n".join(f"{BASE}/c/{i}" for i in range(5)))
        rows = {k: await pool.fetchrow("SELECT * FROM url_lists WHERE id = $1", v) for k, v in (("whole", whole), ("cut", cut))}
        runs = {}
        for k, lid in (("whole", whole), ("cut", cut)):
            await pool.execute("UPDATE runs SET status = 'cancelled' WHERE status IN ('queued','running')")
            rid = await jobs.start_crawl(pool, me, lid)
            runs[k] = await pool.fetchval("SELECT options FROM runs WHERE id = $1", rid)
        return rows, runs
    rows, runs = _go(pg_pool, body)
    assert rows["whole"]["url_count"] == 3 and not rows["whole"]["note"].get("truncated")
    assert rows["cut"]["url_count"] == 3 and rows["cut"]["note"]["truncated"] == "list_cap"
    assert "_truncated" not in runs["whole"] and runs["cut"]["_truncated"] == "list_cap"    # stored with the run


def test_sitemap_list_cut_then_paused_and_resumed_keeps_omitted_fixes(pg_pool, tmp_path, monkeypatch):
    """The sitemap -> list -> crawl flow. The sitemap lists 90 pages; the page limit (20 here) cuts the list when it
    is made. The check of those 20 pages is a whole-site check (a sitemap list) that is paused and resumed: fixes
    on the 70 pages left out keep their status and get no event (before: verified by absence)."""
    from fixture_site import FixtureSite
    from qc6 import jobs
    from qc6.settings import settings
    from qc6.workers.runner import execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    monkeypatch.setattr(jobs, "MAX_URLS", 20)
    srv = FixtureSite()

    async def body(pool):
        ws = await services.create_workspace(pool, "List Co", "l@list.test", "Lu")
        me = {"workspace_id": ws["workspace_id"], "id": ws["member_id"], "role": "owner"}
        lid = await jobs.from_sitemap(pool, me, srv.base + "/sitemap.xml")
        row = await _wait_list(pool, lid)
        assert row["status"] == "ready", row["error"]
        sid = row["site_id"]
        await pool.execute("UPDATE sites SET settings = settings || '{\"rate_rps\": 6}'::jsonb WHERE id = $1", sid)
        listed = set(row["urls"])
        omitted = [u for u in (f"{srv.base}/city/{i}" for i in range(20, 30)) if u not in listed][:3]
        earlier = await _run(pool, sid)
        await analysis.apply(pool, earlier, sid, [page_item(u) for u in omitted])     # found by an earlier check
        rid = await jobs.start_crawl(pool, me, lid)
        task = asyncio.create_task(execute_run(pool, rid))
        for _ in range(150):
            await asyncio.sleep(0.2)
            if 2 <= int((await pool.fetchval("SELECT progress FROM runs WHERE id = $1", rid) or {}).get("pages_done", 0)) < 18:
                break
        await pool.execute("UPDATE runs SET status = 'pausing' WHERE id = $1", rid)
        paused = await asyncio.wait_for(task, 60)
        await pool.execute("UPDATE runs SET status = 'queued' WHERE id = $1", rid)    # resume
        await execute_run(pool, rid)
        run = await pool.fetchrow("SELECT status, error, options, summary FROM runs WHERE id = $1", rid)
        fixes = [await _fix(pool, sid, "TITLE_OVER_PIXELS", u) for u in omitted]
        events = [await _events(pool, f["id"]) for f in fixes]
        again = await close_run(pool, rid, sid, ["coverage"], complete=True, pages=await covered_pages(pool, rid),
                                outcomes=await page_outcomes(pool, rid))          # a repeated close
        return row, paused, run, fixes, events, again
    try:
        row, paused, run, fixes, events, again = _go(pg_pool, body)
    finally:
        srv.close()
    assert row["url_count"] == 20 and row["note"]["truncated"] == "max_pages"
    assert paused.get("paused") and run["status"] == "completed", run["error"]
    assert run["options"]["_truncated"] == "max_pages" and run["options"].get("spot") is None
    assert run["summary"]["lifecycle"]["coverage_partial"] == "max_pages"
    assert {f["status"] for f in fixes} == {"open"} and all([k for k, _ in ev] == ["found"] for ev in events)
    assert again.get("verified") is None and again.get("unverified_events", 0) == 0


# ------------------------------------------------------------------ 2. spider depth
@pytest.mark.parametrize("stats, deepest, want", [
    ({"spider": {"enabled": True, "max_depth": 1, "max_pages": 99, "inventory_rows": 4, "rejected": {"depth": 3}}}, None, "spider_max_depth"),
    ({"spider": {"enabled": True, "max_depth": 1, "max_pages": 99, "inventory_rows": 4,
                 "pages_not_followed": {"page_at_max_depth": 2}}}, None, "spider_max_depth"),
    ({"spider": {"enabled": True, "max_depth": 1, "max_pages": 99, "inventory_rows": 4}}, 1, "spider_max_depth"),   # resumed
    ({"spider": {"enabled": True, "max_depth": 10, "max_pages": 99, "inventory_rows": 4}}, 3, None),                 # within depth
])
def test_truncation_depth_limit(stats, deepest, want):
    assert truncation({}, stats, deepest) == want


def test_shallow_spider_check_keeps_fixes_of_deeper_pages(pg_pool, tmp_path, monkeypatch):
    """/a/deep/deeper/deepest sits at depth 4. A deep check finds a problem there; a check at max_depth=1 never
    reaches it (its status and history stay); a later deep check that inspects it again verifies the fix."""
    from spider_site import SpiderSite, page
    from qc6.settings import settings
    from qc6.workers.runner import CLAIM_SQL, execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    html = {"Content-Type": "text/html; charset=utf-8"}
    bad = '<!doctype html><html lang="en"><head><meta charset="utf-8"></head><body><h1>Deepest</h1><p>' + "words " * 60 + "</p></body></html>"

    with SpiderSite(sitemap=False, extra={"/a/deep/deeper/deepest": (200, html, bad),
                                          "/b": (200, html, '<!doctype html><html lang="en"><head><meta charset="utf-8"></head><body>'
                                                 '<h1>B</h1><p>' + "words " * 60 + '</p><a href="/b/one">one</a></body></html>')}) as site:
        deep_url, b_url = site.base + "/a/deep/deeper/deepest", site.base + "/b"

        async def check(pool, sid, opts):
            await pool.execute("UPDATE runs SET status = 'cancelled' WHERE status IN ('queued', 'running', 'pausing')")
            rid = await services.start_run(pool, sid, "coverage", {"images": False, **opts})
            assert await pool.fetchval(CLAIM_SQL, "w-depth") == rid
            await execute_run(pool, rid)
            run = await pool.fetchrow("SELECT status, error, summary FROM runs WHERE id = $1", rid)
            assert run["status"] == "completed", run["error"]
            return rid, run["summary"]

        async def body(pool):
            ws = await services.create_workspace(pool, "Depth Co", "d@depth.test", "Dee")
            sid = await services.create_site(pool, ws["workspace_id"], "Depth", site.base,
                                             {"rate_rps": 50, "scope": {"exclude": ["/skip/*"]}, "spider": True})

            async def fixes_only_on(rid, url):
                return [r["fix_id"] for r in await pool.fetch(
                    "SELECT fix_id FROM findings WHERE run_id = $1 GROUP BY fix_id HAVING bool_and(page_url = $2)", rid, url)]
            r1, s1 = await check(pool, sid, {})
            deep, shallow_page = await fixes_only_on(r1, deep_url), await fixes_only_on(r1, b_url)
            assert deep and shallow_page and "coverage_partial" not in s1["lifecycle"]
            hist1 = {f: await _events(pool, f) for f in deep}
            site.pages["/b"] = (200, html, page("B fixed", [("/b/one", "one")]))         # in-depth page fixed
            r2, s2 = await check(pool, sid, {"max_depth": 1})
            reached = {r["url"] for r in await pool.fetch("SELECT url FROM pages WHERE run_id = $1", r2)}
            st2 = {r["id"]: r["status"] for r in await pool.fetch("SELECT id, status FROM fixes WHERE id = ANY($1::bigint[])", deep + shallow_page)}
            hist2 = {f: await _events(pool, f) for f in deep}
            site.pages["/a/deep/deeper/deepest"] = (200, html, page("Deepest fixed", []))
            site.pages["/oops"] = (200, html, page("Oops fixed", []))     # every page answers: site-wide verdicts judged
            r3, s3 = await check(pool, sid, {})
            st3 = {(r["status"], r["regressed"]) for r in await pool.fetch(
                "SELECT status, regressed FROM fixes WHERE id = ANY($1::bigint[])", deep)}
            return deep, shallow_page, reached, s2, st2, hist1, hist2, s3, st3
        deep, shallow_page, reached, s2, st2, hist1, hist2, s3, st3 = _go(pg_pool, body)

    assert deep_url not in reached and b_url in reached
    assert s2["lifecycle"]["coverage_partial"] == "spider_max_depth"
    assert {st2[f] for f in deep} == {"open"} and hist2 == hist1          # untouched: same status, no new event
    assert {st2[f] for f in shallow_page} == {"verified"}                 # in-depth pages verify as before
    assert "coverage_partial" not in s3["lifecycle"] and st3 == {("verified", False)}


# ------------------------------------------------------------------ 3. LCP element survives a resume
def test_lcp_element_is_stored_and_read_back():
    from qc6.workers.visit_stage import LCP_KEY, _result_of, stored_diff
    lazy = {"tag": "IMG", "loading": "lazy", "fetchpriority": "", "src": "/hero.jpg"}
    v = VisitResult(url=A, device="mobile", template_id=7, render_diff={"h1_text": "Hi"}, lcp_element=lazy)
    stored = stored_diff(v)
    assert stored == {"h1_text": "Hi", LCP_KEY: lazy} and v.render_diff == {"h1_text": "Hi"}   # the live object unchanged
    # an ok visit with no LCP element stores an empty one (known: none); a failed visit stores none at all
    assert stored_diff(VisitResult(url=A, device="mobile", template_id=7, render_diff={"x": 1})) == {"x": 1, LCP_KEY: {}}
    assert stored_diff(VisitResult(url=A, device="mobile", template_id=7, status="failed", render_diff={"x": 1})) == {"x": 1}
    row = {"page_url": A, "device": "mobile", "template_id": 7, "status": "ok", "http_status": 200, "vitals": {},
           "a11y": [], "render_diff": stored, "console": [], "consent": {}, "screenshot": None, "timeline": [],
           "error": None, "duration_ms": 1}
    back = _result_of(row)
    assert back.lcp_element == lazy and back.render_diff == {"h1_text": "Hi"}


def test_resumed_visit_stage_still_finds_lazy_lcp(pg_pool):
    """Before: visits stored before a pause came back with no LCP element, so LCP_IMAGE_LAZY missed the template's
    majority, the finding vanished and close_run verified the fix. Visits are stored the way on_result stores them."""
    from qc6.workers.visit_stage import _all_results, findings_from, stored_diff
    lazy = {"tag": "IMG", "loading": "lazy", "src": "/hero.jpg"}

    async def body(pool):
        sid, tid, _ = await _site(pool, "Lcp")
        rid = await _run(pool, sid)
        for i in range(3):
            v = VisitResult(url=f"{BASE}/a/{i}", device="mobile", template_id=tid, status="ok", http_status=200,
                            vitals={"LCP": 1800}, lcp_element=lazy)
            await pool.execute("INSERT INTO visits (run_id, page_url, template_id, device, status, http_status, vitals, render_diff) "
                               "VALUES ($1,$2,$3,$4,$5,$6,$7,$8)", rid, v.url, tid, v.device, v.status, v.http_status, v.vitals, stored_diff(v))
        return await _all_results(pool, rid)
    res = _go(pg_pool, body)
    items = findings_from(res, "www.example.com")["items"]
    assert sorted(it.page_url for it in items if it.rule == "LCP_IMAGE_LAZY") == [f"{BASE}/a/{i}" for i in range(3)]


# ------------------------------------------------------------------ 5. every truncation source, at and over the cap
class _FakeExtractor:
    """Stands in for SitemapExtractor: returns `n` URLs, optionally with the outer-loop 'truncated' error."""
    n, error = 0, False

    def __init__(self, allow_local=False, max_urls=0, use_browser_fallback=False):
        self.max_urls = max_urls
        self.client = type("C", (), {"headers": {}, "event_hooks": {"request": []}})()
        self.robots_manager = type("R", (), {"user_agent": ""})()

    async def extract_all(self, sitemaps, progress_callback=None):
        got = min(self.n, self.max_urls)                       # the inner loop stops at max_urls without an error
        errs = [f"Reached configured limit of {self.max_urls} extracted URLs. Extraction truncated."] if self.error else []
        return {"unique_urls": [{"normalized_url": f"{BASE}/s/{i}"} for i in range(got)], "errors": errs}

    async def close(self):
        pass


@pytest.mark.parametrize("n, error, want", [
    (2, False, None),              # below the cap: nothing cut
    (3, False, "max_pages"),       # inner loop stopped exactly at the cap (no error): conservative, may have had more
    (9, False, "max_pages"),       # the inner loop refused the rest silently
    (9, True, "max_pages"),        # the outer loop said so
])
def test_sitemap_reader_cap(monkeypatch, n, error, want):
    from qcv5.crawler import sitemap_extractor
    from qc6.workers.runner import discover_urls
    monkeypatch.setattr(_FakeExtractor, "n", n)
    monkeypatch.setattr(_FakeExtractor, "error", error)
    monkeypatch.setattr(sitemap_extractor, "SitemapExtractor", _FakeExtractor)
    site = {"base_url": BASE, "primary_host": "www.example.com", "access_token": "t", "settings": {"max_pages": 3}}
    opts = {"sitemap": f"{BASE}/sitemap.xml"}
    urls = asyncio.run(discover_urls(site, opts))
    assert len(urls) == min(n, 3) and opts.get("_truncated") == want


def test_spider_limit_classification_survives_pause_and_resume(tmp_path):
    """The engine's own resume test setup: three pauses, then the rest, at max_pages=60. The final stats come from
    the resumed engine (its refused-for-the-limit counter restarted), yet the check is still classified as cut."""
    from spider_site import SpiderSite
    from test_spider_recovery import make_engine, rows, seed, tree
    with SpiderSite(sitemap=False, extra=tree) as site:
        db = str(tmp_path / "c.db")
        eng = make_engine(db, site, max_pages=60)
        seed(eng, site)
        asyncio.run(eng.run(max_source_pages_this_run=12))
        eng.close()
        for _ in range(3):
            eng = make_engine(db, site, max_pages=60)
            asyncio.run(eng.run(max_source_pages_this_run=15))
            eng.close()
        eng = make_engine(db, site, max_pages=60)
        stats = asyncio.run(eng.run())
        eng.close()
        assert len(rows(db)) == 60
    assert truncation({}, stats) == "spider_max_pages"
    assert truncation({}, {"spider": {**stats["spider"], "rejected": {}}}) == "spider_max_pages"   # even with the counter lost


# ================================================================== Phase 3.1 final policy: stages verify only what they inspected
async def _visit_check(pool, sid, site, visits, legacy=()):
    """One visit stage, the way run_visit_stage ends: visits stored as on_result stores them (`legacy` URLs stored
    the way they were before the LCP element was kept), read back, judged, applied and closed."""
    from qc6.workers.visit_stage import _all_results, close_visits, findings_from, stored_diff
    rid = await _run(pool, sid)
    for v in visits:
        diff = v.render_diff if v.url in legacy else stored_diff(v)
        await pool.execute("INSERT INTO visits (run_id, page_url, template_id, device, status, http_status, vitals, render_diff) "
                           "VALUES ($1,$2,$3,$4,$5,$6,$7,$8)", rid, v.url, v.template_id, v.device, v.status, v.http_status,
                           v.vitals, diff)
    results = await _all_results(pool, rid)
    f = findings_from(results, "www.example.com")
    await analysis.apply(pool, rid, sid, f["items"])
    return await close_visits(pool, rid, site, results, f["challenged"] == 0, f["lcp_unknown"], None, f["below"])


def _visit(url, tid, lcp=None, status="ok", http=200, js=None):
    return VisitResult(url=url, device="mobile", template_id=tid, status=status, http_status=http, vitals={"LCP": 1500},
                       lcp_element=lcp or {}, render_diff={"custom_js": js} if js is not None else {})


LAZY = {"tag": "IMG", "loading": "lazy", "src": "/hero.jpg"}
EAGER = {"tag": "IMG", "loading": "eager", "src": "/hero.jpg"}


def test_visit_template_not_sampled_is_not_verified(pg_pool):
    async def body(pool):
        sid, t1, _ = await _site(pool, "VisitTpl")
        t2 = await pool.fetchval("INSERT INTO templates (site_id, fingerprint, name) VALUES ($1,2,'Shop') RETURNING id", sid)
        site = {"id": sid, "settings": {}}
        await _visit_check(pool, sid, site, [_visit(A, t1, LAZY), _visit(B, t1, LAZY), _visit(C, t2, LAZY)])
        await _visit_check(pool, sid, site, [_visit(A, t1, EAGER), _visit(B, t1, EAGER)])   # t2 not sampled this time
        st = {r["template_id"]: (r["status"], r["id"]) for r in await pool.fetch(
            "SELECT id, template_id, status FROM fixes WHERE site_id = $1 AND rule = 'LCP_IMAGE_LAZY'", sid)}
        assert st[t1][0] == "verified" and st[t2][0] == "open"
        assert [k for k, _ in await _events(pool, st[t2][1])] == ["found"]
        await _visit_check(pool, sid, site, [_visit(C, t2, status="failed", http=None)])   # only a failed visit: held
        assert (await pool.fetchrow("SELECT status FROM fixes WHERE id = $1", st[t2][1]))["status"] == "open"
    _go(pg_pool, body)


def test_legacy_paused_visits_without_lcp_cannot_verify(pg_pool):
    """A check paused before the LCP element was stored, resumed after the change: two of its three visits come back
    without the element. The one new visit shows no lazy image, but the two unknown could be the majority: the fix
    is held ('lcp_evidence_missing'), not verified, and no element is invented."""
    async def body(pool):
        sid, tid, _ = await _site(pool, "LcpLegacy")
        site = {"id": sid, "settings": {}}
        a, b, c = (f"{BASE}/a/{i}" for i in range(3))
        await _visit_check(pool, sid, site, [_visit(a, tid, LAZY), _visit(b, tid, LAZY), _visit(c, tid, LAZY)])
        fid = (await _fix(pool, sid, "LCP_IMAGE_LAZY"))["id"]
        out = await _visit_check(pool, sid, site, [_visit(a, tid, LAZY), _visit(b, tid, LAZY), _visit(c, tid, EAGER)],
                                 legacy={a, b})
        f = await _fix(pool, sid, "LCP_IMAGE_LAZY")
        ev = await _events(pool, fid)
        assert f["status"] == "open" and ev[-1][0] == "unverified" and ev[-1][1]["why"] == "lcp_evidence_missing"
        assert out.get("verified") is None
        # enough visits with a known element to decide: 3 known not lazy outweigh 1 unknown -> verified
        d = f"{BASE}/a/3"
        await _visit_check(pool, sid, site, [_visit(a, tid, EAGER), _visit(b, tid, EAGER), _visit(c, tid, EAGER),
                                             _visit(d, tid, LAZY)], legacy={d})
        assert (await _fix(pool, sid, "LCP_IMAGE_LAZY"))["status"] == "verified"
    _go(pg_pool, body)


def test_legacy_visit_rows_alone_never_produce_an_lcp_finding():
    from qc6.workers.visit_stage import _result_of, findings_from
    row = {"page_url": A, "device": "mobile", "template_id": 7, "status": "ok", "http_status": 200, "vitals": {},
           "a11y": [], "render_diff": {"h1_text": "Hi"}, "console": [], "consent": {}, "screenshot": None,
           "timeline": [], "error": None, "duration_ms": 1}
    v = _result_of(row)
    assert v.lcp_known is False and v.lcp_element == {}                  # unknown, not fabricated
    f = findings_from([v], "www.example.com")
    assert not [i for i in f["items"] if i.rule == "LCP_IMAGE_LAZY"] and f["lcp_unknown"] == {7: A}   # held, not judged
    assert _result_of({**row, "status": "failed"}).lcp_known is True     # a failed visit never had one


def test_custom_js_fix_needs_its_own_pages_inspected(pg_pool):
    """Visits: a JavaScript flag (one fix per snippet) is verified only once every page it was found on was visited
    with the snippets run; a page not visited this time says nothing."""
    async def body(pool):
        sid, tid, _ = await _site(pool, "VisitJs")
        site = {"id": sid, "settings": {}}
        flag = {"promo": {"flag": True, "value": 1}}
        await _visit_check(pool, sid, site, [_visit(A, tid, js=flag), _visit(B, tid, js=flag)])
        fid = (await _fix(pool, sid, "CUSTOM_JS_FLAG"))["id"]
        await _visit_check(pool, sid, site, [_visit(A, tid, js={"promo": {"flag": False}})])     # B not visited
        assert (await _fix(pool, sid, "CUSTOM_JS_FLAG"))["status"] == "open"
        assert [k for k, _ in await _events(pool, fid)] == ["found"]
        await _visit_check(pool, sid, site, [_visit(A, tid, js={}), _visit(B, tid, js={})])      # both, no flag
        assert (await _fix(pool, sid, "CUSTOM_JS_FLAG"))["status"] == "verified"
    _go(pg_pool, body)


def test_javascript_stage_verifies_only_pages_it_ran_on(pg_pool):
    from qc6.workers.js_stage import close_js

    async def body(pool):
        sid, tid, _ = await _site(pool, "JsStage")
        site = {"id": sid, "settings": {}}

        async def one(js):                                  # js: url -> facts.custom_js (absent: left out by the cap)
            rid = await _run(pool, sid)
            await _pages(pool, rid, {u: OK for u in (A, B, C)})
            items = [Item("CUSTOM_JS_FLAG", u, "visit", tid, name, {"value": "1"}) for u, v in js.items()
                     for name, r in v.items() if isinstance(r, dict) and r.get("flag")]
            await analysis.apply(pool, rid, sid, items)
            found = [{"url": u, "template_id": tid, "js": v} for u, v in js.items()]
            return await close_js(pool, rid, site, found, None)

        def status(subject):
            return pool.fetchval("SELECT status FROM fixes WHERE site_id = $1 AND rule = 'CUSTOM_JS_FLAG' AND subject = $2",
                                 sid, subject)
        f = {"flag": True, "value": 1}
        await one({A: {"on_a": f}, B: {"on_b": f}, C: {"on_c": f}})        # one snippet flags each page
        out = await one({A: {"on_a": {"flag": False}}, B: {"(page)": {"error": "Page did not load"}}})   # C capped
        assert {s: await status(s) for s in ("on_a", "on_b", "on_c")} == {"on_a": "verified", "on_b": "open", "on_c": "open"}
        assert out["verified"] == 1 and out["unverified"] == 1                # B held with a reason, C silently kept
        fb = (await pool.fetchrow("SELECT id FROM fixes WHERE site_id = $1 AND subject = 'on_b'", sid))["id"]
        fc = (await pool.fetchrow("SELECT id FROM fixes WHERE site_id = $1 AND subject = 'on_c'", sid))["id"]
        assert (await _events(pool, fb))[-1][1]["why"] == "js_page_error" and [k for k, _ in await _events(pool, fc)] == ["found"]
    _go(pg_pool, body)


def test_integration_template_not_checked_is_not_verified(pg_pool, monkeypatch):
    """The free checks look at one page per template (top 10 by size): a template outside that set keeps its fixes."""
    from fixture_site import FixtureSite
    from qc6.workers import extras
    real = httpx.AsyncHTTPTransport()

    async def handler(req: httpx.Request):
        if req.url.host == "nu.test":
            return httpx.Response(200, json={"messages": [{"type": "error", "lastLine": 3, "message": "Stray end tag."}]})
        return await real.handle_async_request(req)
    site_srv = FixtureSite()
    extras.set_transport(httpx.MockTransport(handler))
    monkeypatch.setenv("QC6_NU_URL", "http://nu.test")
    for k in ("QC6_LANGUAGETOOL_URL", "QC6_LIGHTHOUSE_CMD", "QC6_PSI_KEY", "QC6_PAGESPEED_KEY"):
        monkeypatch.delenv(k, raising=False)

    async def body(pool):
        ws = await services.create_workspace(pool, "Tpl Co", "t@tplint.test", "Tom")
        sid = await services.create_site(pool, ws["workspace_id"], "TplInt", site_srv.base, {})
        t1 = await pool.fetchval("INSERT INTO templates (site_id, fingerprint, name, page_count) VALUES ($1,1,'Products',9) RETURNING id", sid)
        t2 = await pool.fetchval("INSERT INTO templates (site_id, fingerprint, name, page_count) VALUES ($1,2,'Other',1) RETURNING id", sid)
        site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))

        async def one(max_templates):
            rid = await pool.fetchval("INSERT INTO runs (site_id, kind, status) VALUES ($1,'full','running') RETURNING id", sid)
            for t, path in ((t1, "/product/1"), (t2, "/")):
                await pool.execute("INSERT INTO pages (run_id, url, path, template_id, http_status) VALUES ($1,$2,$3,$4,200)",
                                   rid, site_srv.base + path, path, t)
            return await extras.run_extras(pool, rid, site, max_templates=max_templates)
        await one(10)
        fixes = {r["template_id"]: r["id"] for r in await pool.fetch(
            "SELECT id, template_id FROM fixes WHERE site_id = $1 AND rule = 'HTML_INVALID'", sid)}
        assert set(fixes) == {t1, t2}

        async def clean(req: httpx.Request):
            if req.url.host == "nu.test":
                return httpx.Response(200, json={"messages": []})
            return await real.handle_async_request(req)
        extras.set_transport(httpx.MockTransport(clean))
        await one(1)                                                      # only the biggest template is checked
        st = {t: await pool.fetchval("SELECT status FROM fixes WHERE id = $1", i) for t, i in fixes.items()}
        assert st == {t1: "verified", t2: "open"}
        assert [k for k, _ in await _events(pool, fixes[t2])] == ["found"]
    try:
        _go(pg_pool, body)
    finally:
        extras.set_transport(None)
        site_srv.close()


def test_spider_page_no_longer_linked_is_not_verified(pg_pool, tmp_path, monkeypatch):
    """A complete, uncut spider check: /flaky was found through a link from /c. The link is removed, so the next
    check never discovers it. Its fixes keep their status, get no event, and their history and times are unchanged."""
    from spider_site import SpiderSite, page
    from qc6.settings import settings
    from qc6.workers.runner import CLAIM_SQL, execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    html = {"Content-Type": "text/html; charset=utf-8"}
    no_title = '<!doctype html><html lang="en"><head><meta charset="utf-8"></head><body><h1>Flaky</h1><p>' + "words " * 60 + "</p></body></html>"

    with SpiderSite(sitemap=False, extra={"/c": (200, html, page("C", [("/flaky", "flaky")])),
                                          "/flaky": (200, html, no_title)}) as site:
        flaky = site.base + "/flaky"

        async def check(pool, sid):
            await pool.execute("UPDATE runs SET status = 'cancelled' WHERE status IN ('queued', 'running', 'pausing')")
            rid = await services.start_run(pool, sid, "coverage", {"images": False})
            assert await pool.fetchval(CLAIM_SQL, "w-unlinked") == rid
            await execute_run(pool, rid)
            run = await pool.fetchrow("SELECT status, error, summary FROM runs WHERE id = $1", rid)
            assert run["status"] == "completed", run["error"]
            return rid, run["summary"]

        async def body(pool):
            ws = await services.create_workspace(pool, "Unlinked Co", "u@unlinked.test", "Una")
            sid = await services.create_site(pool, ws["workspace_id"], "Unlinked", site.base,
                                             {"rate_rps": 50, "scope": {"exclude": ["/skip/*"]}, "spider": True})
            r1, _ = await check(pool, sid)
            only = [r["fix_id"] for r in await pool.fetch(
                "SELECT fix_id FROM findings WHERE run_id = $1 GROUP BY fix_id HAVING bool_and(page_url = $2)", r1, flaky)]
            before = {r["id"]: (r["status"], r["updated_at"]) for r in await pool.fetch(
                "SELECT id, status, updated_at FROM fixes WHERE id = ANY($1::bigint[])", only)}
            ev1 = {f: await _events(pool, f) for f in only}
            site.pages["/c"] = (200, html, page("C", []))                  # the only link to /flaky is gone
            r2, s2 = await check(pool, sid)
            discovered = await pool.fetchval("SELECT count(*) FROM pages WHERE run_id = $1 AND url = $2", r2, flaky)
            after = {r["id"]: (r["status"], r["updated_at"]) for r in await pool.fetch(
                "SELECT id, status, updated_at FROM fixes WHERE id = ANY($1::bigint[])", only)}
            ev2 = {f: await _events(pool, f) for f in only}
            return only, before, after, ev1, ev2, discovered, s2
        only, before, after, ev1, ev2, discovered, s2 = _go(pg_pool, body)

    assert only and discovered == 0 and "coverage_partial" not in s2["lifecycle"]   # complete, uncut check
    assert after == before and set(s for s, _ in after.values()) == {"open"}        # before the final policy: verified
    assert ev2 == ev1


# ================================================================== Phase 3.1 verification-scope audit
def test_one_good_visit_of_another_page_does_not_close_a_template_fix(pg_pool):
    """The sample is random: a template fix found on A and B is judged only once A and B themselves had a good visit
    (on the device it was found on). Another page of the template, or the other device, says nothing."""
    async def body(pool):
        sid, tid, _ = await _site(pool, "VisitScope")
        site = {"id": sid, "settings": {}}
        a, b, d = (f"{BASE}/a/{x}" for x in ("a", "b", "d"))
        await _visit_check(pool, sid, site, [_visit(a, tid, LAZY), _visit(b, tid, LAZY), _visit(d, tid, EAGER)])
        fid = (await _fix(pool, sid, "LCP_IMAGE_LAZY"))["id"]
        out = await _visit_check(pool, sid, site, [_visit(d, tid, EAGER)])            # only an unaffected page
        assert (await _fix(pool, sid, "LCP_IMAGE_LAZY"))["status"] == "open" and out.get("verified") is None
        assert [k for k, _ in await _events(pool, fid)] == ["found"]                    # kept, no event
        desk = [VisitResult(url=u, device="desktop", template_id=tid, status="ok", http_status=200, lcp_element=EAGER)
                for u in (a, b)]
        await _visit_check(pool, sid, site, desk)                                       # A and B, other device
        assert (await _fix(pool, sid, "LCP_IMAGE_LAZY"))["status"] == "open"
        await _visit_check(pool, sid, site, [_visit(a, tid, EAGER), _visit(b, tid, EAGER), _visit(d, tid, EAGER)])
        assert (await _fix(pool, sid, "LCP_IMAGE_LAZY"))["status"] == "verified"
    _go(pg_pool, body)


def test_problem_still_seen_below_the_threshold_holds_the_fix(pg_pool):
    """A was found lazy; now A is still lazy but three clean pages push it under half the sample: the finding is gone,
    yet A was inspected and isn't fixed. Held ('still_seen'), not verified."""
    async def body(pool):
        sid, tid, _ = await _site(pool, "Below")
        site = {"id": sid, "settings": {}}
        a, b, c, d = (f"{BASE}/a/{x}" for x in "abcd")
        await _visit_check(pool, sid, site, [_visit(a, tid, LAZY)])
        fid = (await _fix(pool, sid, "LCP_IMAGE_LAZY"))["id"]
        await _visit_check(pool, sid, site, [_visit(a, tid, LAZY), _visit(b, tid, EAGER), _visit(c, tid, EAGER),
                                             _visit(d, tid, EAGER)])
        ev = await _events(pool, fid)
        assert (await _fix(pool, sid, "LCP_IMAGE_LAZY"))["status"] == "open"
        assert ev[-1][0] == "unverified" and ev[-1][1]["why"] == "still_seen" and ev[-1][1]["example"] == a
    _go(pg_pool, body)


def test_access_challenge_needs_the_challenged_page_and_a_clean_stage(pg_pool):
    """Host-level challenge (acceptance audit): a good visit of another page says nothing (a WAF may guard one section);
    with the challenged page loaded but another visit failed or skipped, the fix is held; only a stage in which no
    visit was challenged, every visit loaded and the challenged page was among them verifies it."""
    async def body(pool):
        sid, tid, _ = await _site(pool, "Challenge")
        site = {"id": sid, "settings": {}}
        await _visit_check(pool, sid, site, [VisitResult(url=A, device="mobile", template_id=tid, status="challenged",
                                                         error="cloudflare")])
        fid = (await _fix(pool, sid, "ACCESS_CHALLENGED"))["id"]
        await _visit_check(pool, sid, site, [_visit(B, tid, EAGER)])                   # another page only
        assert (await _fix(pool, sid, "ACCESS_CHALLENGED"))["status"] == "open"
        assert [k for k, _ in await _events(pool, fid)] == ["found"]
        await _visit_check(pool, sid, site, [_visit(A, tid, EAGER), _visit(B, tid, status="failed", http=None)])
        ev = await _events(pool, fid)
        assert (await _fix(pool, sid, "ACCESS_CHALLENGED"))["status"] == "open"
        assert ev[-1][0] == "unverified" and ev[-1][1]["why"] == "visits_incomplete"
        await _visit_check(pool, sid, site, [_visit(A, tid, EAGER), _visit(C, tid, status="skipped", http=None)])
        assert (await _fix(pool, sid, "ACCESS_CHALLENGED"))["status"] == "open"
        await _visit_check(pool, sid, site, [_visit(A, tid, EAGER), _visit(B, tid, http=None)])     # no HTTP answer
        assert (await _fix(pool, sid, "ACCESS_CHALLENGED"))["status"] == "open"
        assert (await _events(pool, fid))[-1][1]["why"] == "visits_incomplete"
        await _visit_check(pool, sid, site, [_visit(A, tid, EAGER), _visit(B, tid, http=503)])      # blocked status
        assert (await _fix(pool, sid, "ACCESS_CHALLENGED"))["status"] == "open"
        await _visit_check(pool, sid, site, [_visit(A, tid, status="challenged", http=None),        # still challenged
                                             _visit(B, tid, EAGER)])
        assert (await _fix(pool, sid, "ACCESS_CHALLENGED"))["status"] == "open"
        assert (await _events(pool, fid))[-1][0] != "verified"
        await _visit_check(pool, sid, site, [_visit(A, tid, EAGER), _visit(B, tid, EAGER)])
        assert (await _fix(pool, sid, "ACCESS_CHALLENGED"))["status"] == "verified"
    _go(pg_pool, body)


@pytest.mark.parametrize("lh, rule, want", [
    ({"scores": {"performance": 50, "accessibility": 95}}, "LAB_PERFORMANCE", True),
    ({"scores": {"accessibility": 95}}, "LAB_PERFORMANCE", False),                   # category missing
    ({"scores": {"performance": 50}}, "LAB_ACCESSIBILITY", False),
    ({"scores": {}, "field": {}, "field_scope": None}, "FIELD_EXPERIENCE_POOR", False),   # local Lighthouse: no field
    ({"field_scope": "site", "field": {k: {"p75": 1, "rating": "fast"} for k in "abc"}}, "FIELD_EXPERIENCE_POOR", False),
    ({"field_scope": "page", "field": {k: {"p75": 1, "rating": "fast"} for k in "ab"}}, "FIELD_EXPERIENCE_POOR", False),
    ({"field_scope": "page", "field": {"a": {"p75": None, "rating": "fast"}, "b": {"p75": 1, "rating": "fast"},
                                       "c": {"p75": 1, "rating": "fast"}}}, "FIELD_EXPERIENCE_POOR", False),
    ({"field_scope": "page", "field": {k: {"p75": 1, "rating": "fast"} for k in "abc"}}, "FIELD_EXPERIENCE_POOR", True),
])
def test_lighthouse_answer_must_be_complete(lh, rule, want):
    from qc6.workers.extras import lab_complete
    assert lab_complete(rule, lh) is want


@pytest.mark.parametrize("tool, body", [
    ("nu", {}), ("nu", {"messages": [{"type": "non-document-error", "message": "IO error"}]}), ("nu", []),
    ("languagetool", {}), ("languagetool", {"matches": None}),
])
def test_incomplete_tool_answers_are_errors(monkeypatch, tool, body):
    from qc6.workers import extras
    extras.set_transport(httpx.MockTransport(lambda req: httpx.Response(200, json=body)))
    monkeypatch.setenv("QC6_NU_URL", "http://nu.test")
    monkeypatch.setenv("QC6_LANGUAGETOOL_URL", "http://lt.test")
    try:
        with pytest.raises(ValueError):
            asyncio.run(extras.nu_check("<p>x</p>") if tool == "nu" else extras.language_check("x", "en-US"))
    finally:
        extras.set_transport(None)


def _integration_env(monkeypatch, handler, nu=True, lt=False, psi=False):
    from qc6.workers import extras
    extras.set_transport(httpx.MockTransport(handler))
    for k, on, v in (("QC6_NU_URL", nu, "http://nu.test"), ("QC6_LANGUAGETOOL_URL", lt, "http://lt.test")):
        monkeypatch.setenv(k, v) if on else monkeypatch.delenv(k, raising=False)
    monkeypatch.delenv("QC6_LIGHTHOUSE_CMD", raising=False)
    monkeypatch.delenv("QC6_PSI_API_KEY", raising=False)
    monkeypatch.setenv("QC6_PSI", "1") if psi else monkeypatch.delenv("QC6_PSI", raising=False)


def test_integration_fix_needs_its_own_page_and_its_own_tool(pg_pool, monkeypatch):
    """SPELLING found on /product/2 is not closed by checking /product/1 of the same template, nor by a check where
    LanguageTool isn't set up, nor by an answer without its result list; only by /product/2 checked cleanly."""
    from fixture_site import FixtureSite
    from qc6.workers import extras
    real = httpx.AsyncHTTPTransport()
    state = {"lt": "typo"}

    async def handler(req: httpx.Request):
        if req.url.host == "lt.test":
            if state["lt"] == "typo":
                return httpx.Response(200, json={"matches": [{"rule": {"category": {"id": "TYPOS"}},
                                                              "context": {"text": "teh", "offset": 0, "length": 3}}]})
            return httpx.Response(200, json={"matches": []} if state["lt"] == "clean" else {"software": {}})
        return await real.handle_async_request(req)
    site_srv = FixtureSite()

    async def body(pool):
        ws = await services.create_workspace(pool, "Int Co", "i@intscope.test", "Ivy")
        sid = await services.create_site(pool, ws["workspace_id"], "IntScope", site_srv.base, {})
        tid = await pool.fetchval("INSERT INTO templates (site_id, fingerprint, name, page_count) VALUES ($1,1,'Products',9) RETURNING id", sid)
        site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))

        async def one(path):
            rid = await pool.fetchval("INSERT INTO runs (site_id, kind, status) VALUES ($1,'full','running') RETURNING id", sid)
            await pool.execute("INSERT INTO pages (run_id, url, path, template_id, http_status) VALUES ($1,$2,$3,$4,200)",
                               rid, site_srv.base + path, path, tid)
            await extras.run_extras(pool, rid, site)
            f = await _fix(pool, sid, "SPELLING")
            return f["status"], [k for k, _ in await _events(pool, f["id"])]
        _integration_env(monkeypatch, handler, nu=False, lt=True)
        assert (await one("/product/2"))[0] == "open"
        state["lt"] = "clean"
        assert await one("/product/1") == ("open", ["found"])               # another page of the template
        _integration_env(monkeypatch, handler, nu=True, lt=False)
        assert (await one("/product/2"))[0] == "open"                        # LanguageTool not set up this time
        _integration_env(monkeypatch, handler, nu=False, lt=True)
        state["lt"] = "broken"
        st, ev = await one("/product/2")
        assert st == "open" and ev[-1] == "unverified"                       # no result list: a tool error
        state["lt"] = "clean"
        assert (await one("/product/2"))[0] == "verified"
    try:
        _go(pg_pool, body)
    finally:
        extras.set_transport(None)
        site_srv.close()


def test_site_dependent_fixes_need_an_uncut_check_where_every_page_answered(pg_pool):
    """A canonical pointing at a broken page is judged from the target's answer: a cut check, a spot check, or a
    check where another page failed can't judge it; an uncut check where every page answered can."""
    async def body(pool):
        sid, tid, _ = await _site(pool, "SiteDep")
        item = Item("CANONICAL_TO_BROKEN", A, "coverage", subject=B, fields={"value": B})
        await _check(pool, sid, [item], {A: OK, B: GONE404})
        _, out = await _partial_check(pool, sid, [], {A: OK})
        assert (await _fix(pool, sid, "CANONICAL_TO_BROKEN"))["status"] == "open"
        await _check(pool, sid, [], {A: OK}, spot=[A])
        assert (await _fix(pool, sid, "CANONICAL_TO_BROKEN"))["status"] == "open"
        rid = await _run(pool, sid)
        await _pages(pool, rid, {A: OK, C: SERVER})
        reach, outs = await covered_pages(pool, rid), await page_outcomes(pool, rid)
        await close_run(pool, rid, sid, ["coverage"], pages=reach, outcomes=outs, judge_cross_page=False,
                        cross_page_hold={"pages": 1, "example": C, "why": "site_incomplete"})
        f = await _fix(pool, sid, "CANONICAL_TO_BROKEN")
        assert f["status"] == "open" and (await _events(pool, f["id"]))[-1][1]["why"] == "site_incomplete"
        await _check(pool, sid, [], {A: OK, B: OK})
        assert (await _fix(pool, sid, "CANONICAL_TO_BROKEN"))["status"] == "verified"
    _go(pg_pool, body)


def test_checker_that_did_not_run_keeps_its_fixes(pg_pool):
    """Page weight not measured, a robots.txt lint that failed, the http -> https request not made (spot check) or
    timed out: their rules are not judged, so their fixes keep their status with no event."""
    from qc6.workers.analysis import not_inspected
    home = f"{BASE}/"

    async def body(pool):
        sid, tid, _ = await _site(pool, "NotRun")
        items = [Item("PAGE_WEIGHT_HEAVY", A, "coverage", tid, "", {"value": "3 MB"}),
                 Item("ROBOTS_TXT_SITEMAP", f"{BASE}/robots.txt", "coverage", None, "none", {"value": "no Sitemap"}),
                 Item("HTTP_NOT_REDIRECTED", home, "coverage", None, "www.example.com", {"value": "200"})]
        await _check(pool, sid, items, {A: OK, home: OK, f"{BASE}/robots.txt": OK})
        rid = await _run(pool, sid)
        await _pages(pool, rid, {A: OK, home: OK, f"{BASE}/robots.txt": OK})
        rule_pages = {"PAGE_WEIGHT_HEAVY": set(), "ROBOTS_TXT_SITEMAP": set(), "HTTP_NOT_REDIRECTED": set()}
        keep = await not_inspected(pool, sid, ["coverage"], rule_pages)
        out = await close_run(pool, rid, sid, ["coverage"], pages=await covered_pages(pool, rid), judge_cross_page=True,
                              outcomes=await page_outcomes(pool, rid), keep=keep)
        st = {r["rule"]: r["status"] for r in await pool.fetch("SELECT rule, status FROM fixes WHERE site_id = $1", sid)}
        assert set(st.values()) == {"open"} and out == {}
        keep = await not_inspected(pool, sid, ["coverage"], {"PAGE_WEIGHT_HEAVY": {A}, "ROBOTS_TXT_SITEMAP": {f"{BASE}/robots.txt"},
                                                            "HTTP_NOT_REDIRECTED": {home}})
        assert keep == set()                                                    # each ran on its page: judged
    _go(pg_pool, body)


def test_http_redirect_timeout_is_not_an_answer(monkeypatch):
    from qc6 import security_checks
    import qcv5.crawler.safe_net as sn

    def transport(exc):
        return httpx.MockTransport(lambda req: (_ for _ in ()).throw(exc))
    site = {"base_url": "https://www.example.com/", "primary_host": "www.example.com", "access_token": "t", "settings": {}}
    monkeypatch.setattr(sn, "safe_transport", lambda allow: transport(httpx.ConnectError("refused")))
    assert asyncio.run(security_checks.http_redirect(site)) is None          # nothing listens on http: no problem
    monkeypatch.setattr(sn, "safe_transport", lambda allow: transport(httpx.ReadTimeout("slow")))
    with pytest.raises(httpx.ReadTimeout):
        asyncio.run(security_checks.http_redirect(site))                      # no answer: the rule isn't judged


def test_link_target_that_could_not_be_validated_keeps_its_fixes(pg_pool):
    from qc6.workers.coverage import _link_targets_unsure
    t = f"{BASE}/target"

    async def body(pool):
        sid, tid, _ = await _site(pool, "LinkUnsure")
        await _check(pool, sid, [Item("BROKEN_LINK", A, "coverage", tid, t, {"value": 404}),
                                 Item("LINK_CHECK", A, "coverage", tid, f"SOME_CODE|{t}", {"value": "x"})], {A: OK})
        ids = {r["id"] for r in await pool.fetch("SELECT id FROM fixes WHERE site_id = $1", sid)}
        assert await _link_targets_unsure(pool, sid, [Item("LINK_NOT_VERIFIED", A, "coverage", tid, t, {})]) == ids
        assert await _link_targets_unsure(pool, sid, [Item("LINK_CHECK", A, "coverage", tid, f"NETWORK_ERROR|{t}", {})]) == ids
        assert await _link_targets_unsure(pool, sid, [Item("LINK_NOT_VERIFIED", A, "coverage", tid, f"{BASE}/other", {})]) == set()
    _go(pg_pool, body)


def test_url_variant_outside_the_inspected_set_is_kept(pg_pool):
    """NOT_IN_SITEMAP is recorded on the linked URL (here a tracking-parameter variant), which no check fetches."""
    variant = f"{BASE}/a/one?utm_source=x"

    async def body(pool):
        sid, tid, _ = await _site(pool, "Variant")
        await _check(pool, sid, [Item("NOT_IN_SITEMAP", variant, "coverage", fields={"value": "linked"})], {A: OK})
        f0 = await _fix(pool, sid, "NOT_IN_SITEMAP")
        await _check(pool, sid, [], {A: OK, B: OK}, again=True)              # complete, uncut, every page answered
        f = await _fix(pool, sid, "NOT_IN_SITEMAP")
        assert (f["status"], f["updated_at"]) == ("open", f0["updated_at"])
        assert [k for k, _ in await _events(pool, f["id"])] == ["found"]
    _go(pg_pool, body)


def test_failed_checkers_in_a_real_check_keep_their_fixes(pg_pool, tmp_path, monkeypatch):
    """End to end through the worker: check 1 finds robots.txt without a Sitemap line and problems on /c. Check 2 has
    the robots.txt lint and /c's SEO scan fail: those fixes stay open (robots: no event; /c: 'checks_incomplete').
    Check 3 runs everything again after the fixes: verified."""
    from spider_site import SpiderSite, page
    from qc6 import robots_check, seo_checks
    from qc6.settings import settings
    from qc6.workers.runner import CLAIM_SQL, execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    html = {"Content-Type": "text/html; charset=utf-8"}
    with SpiderSite(sitemap=False) as site:
        c_url = site.base + "/c"

        async def check(pool, sid):
            await pool.execute("UPDATE runs SET status = 'cancelled' WHERE status IN ('queued', 'running', 'pausing')")
            rid = await services.start_run(pool, sid, "coverage", {"images": False})
            assert await pool.fetchval(CLAIM_SQL, "w-scope") == rid
            await execute_run(pool, rid)
            run = await pool.fetchrow("SELECT status, error FROM runs WHERE id = $1", rid)
            assert run["status"] == "completed", run["error"]
            return rid

        async def body(pool):
            ws = await services.create_workspace(pool, "Scope Co", "s@scope.test", "Sam")
            sid = await services.create_site(pool, ws["workspace_id"], "Scope", site.base,
                                             {"rate_rps": 50, "scope": {"exclude": ["/skip/*"]}, "spider": True})
            r1 = await check(pool, sid)
            robots = (await _fix(pool, sid, "ROBOTS_TXT_SITEMAP"))["id"]
            on_c = [r["fix_id"] for r in await pool.fetch(
                "SELECT fix_id FROM findings WHERE run_id = $1 GROUP BY fix_id HAVING bool_and(page_url = $2)", r1, c_url)]
            real_lint, real_scan = robots_check.lint, seo_checks.scan

            def scan(html_, url, **kw):
                if url.rstrip("/") == c_url:
                    raise RuntimeError("scanner bug")
                return real_scan(html_, url, **kw)
            monkeypatch.setattr(robots_check, "lint", lambda raw, assets: (_ for _ in ()).throw(RuntimeError("lint bug")))
            monkeypatch.setattr(seo_checks, "scan", scan)
            site.pages["/robots.txt"] = (200, {"Content-Type": "text/plain"},
                                         f"User-agent: *\nDisallow: /private/\nSitemap: {site.base}/sitemap.xml\n")
            site.pages["/c"] = (200, html, page("C fixed", []))
            await check(pool, sid)
            st2 = await pool.fetchval("SELECT status FROM fixes WHERE id = $1", robots)
            ev_robots = [k for k, _ in await _events(pool, robots)]
            c_after = {r["id"]: r["status"] for r in await pool.fetch("SELECT id, status FROM fixes WHERE id = ANY($1::bigint[])", on_c)}
            c_why = {d["why"] for k, d in [e for f in on_c for e in await _events(pool, f)] if k == "unverified"}
            monkeypatch.setattr(robots_check, "lint", real_lint)
            monkeypatch.setattr(seo_checks, "scan", real_scan)
            site.pages["/oops"] = (200, html, page("Oops fixed", []))   # every page answers: cross-page rules judged too
            r3 = await check(pool, sid)
            st3 = await pool.fetchval("SELECT status FROM fixes WHERE id = $1", robots)
            again = {r["fix_id"] for r in await pool.fetch(
                "SELECT fix_id FROM findings WHERE run_id = $1 AND fix_id = ANY($2::bigint[])", r3, on_c)}
            gone = [f for f in on_c if f not in again]                     # problems the edit to /c really removed
            assert gone
            rows3 = await pool.fetch("SELECT id, rule, status FROM fixes WHERE id = ANY($1::bigint[])", gone)
            c3 = {r["rule"]: (r["status"], (await _events(pool, r["id"]))[-1]) for r in rows3}
            # /private/x is still robots-blocked: its title can't be read, so the duplicate-title verdict is held; once
            # robots.txt lets the crawler read it, the duplicate is judged and verified
            site.pages["/robots.txt"] = (200, {"Content-Type": "text/plain"}, f"User-agent: *\nSitemap: {site.base}/sitemap.xml\n")
            site.pages["/private/x"] = (200, html, page("Private page", []))
            await check(pool, sid)
            c4 = {r["rule"]: r["status"] for r in await pool.fetch("SELECT rule, status FROM fixes WHERE id = ANY($1::bigint[])", gone)}
            return on_c, st2, ev_robots, c_after, c_why, st3, c3, c4
        on_c, st2, ev_robots, c_after, c_why, st3, c3, c4 = _go(pg_pool, body)

    assert on_c and st2 == "open" and ev_robots == ["found"]                 # lint failed: not judged, no event
    assert set(c_after.values()) == {"open"} and c_why == {"checks_incomplete"}
    assert st3 == "verified"
    dup = c3.pop("TITLE_DUPLICATE")
    assert dup[0] == "open" and dup[1][0] == "unverified" and dup[1][1]["why"] == "robots_blocked_pages"
    assert all(st == "verified" for st, _ in c3.values())                   # the rest decided by /c itself
    assert set(c4.values()) == {"verified"}


# ================================================================== Phase 3.1 acceptance audit
X = f"{BASE}/private/x"                                    # a robots-blocked page


async def _cov(pool, sid, items, pages, rule_pages=None, products=None, whole=True, fetched=None, images=True,
               image_qc=None):
    """One coverage check closed by the production close (coverage.close_coverage)."""
    from qc6.workers.coverage import close_coverage
    rid = await _run(pool, sid)
    await _pages(pool, rid, pages)
    await analysis.apply(pool, rid, sid, items)
    return await close_coverage(pool, rid, sid, reach=await covered_pages(pool, rid), outcomes=await page_outcomes(pool, rid),
                                complete=True, whole=whole, rule_pages=rule_pages or {}, items=items, fetched=fetched,
                                products=products, images=images, image_qc=image_qc)


def test_every_rule_has_one_checker():
    from qc6.domain.rule_checkers import CHECKERS, LEVELS, RULE_CHECKER
    from qc6.domain.rules import RULES
    from qc6.workers import coverage
    listed = [r for c in CHECKERS.values() for r in c.rules]
    assert sorted(listed) == sorted(set(listed)) and set(listed) == set(RULES) == set(RULE_CHECKER)
    assert all(c.scope and c.conclusive and c.hold and c.evidence and c.level in LEVELS for c in CHECKERS.values())
    assert "ASSET_NOT_COMPRESSED" in coverage.WEIGHT_RULES                    # was missing: verified unmeasured


def test_visual_image_qc_fix_needs_its_image_decoded_again(pg_pool):
    """A visual image QC fix (subject: the image) is verified only when this check decoded that image again and found
    nothing, or no page uses the image any more. An image still on the page but not decoded this time (over the size
    or pixel cap, not fetched) keeps the fix as it is: "not visually checked" is never "fixed"."""
    from qc6 import image_qc
    img, other = f"{BASE}/img/blank.png", f"{BASE}/img/ok.png"
    judged = {r: {A} for r in image_qc.RULES}

    def rec(conclusive, referenced):
        return {"conclusive": {r: set(conclusive) for r in image_qc.RULES}, "referenced": set(referenced)}

    async def body(pool):
        sid, tid, _ = await _site(pool, "ImageQc")
        blank = Item("IMG_BLANK", A, "coverage", tid, img, {"value": "300x200, 100% transparent"},
                     {"qc_verdict": "confirmed", "confidence": 0.9})
        await _cov(pool, sid, [blank], {A: OK}, rule_pages=judged, image_qc=rec({img}, {img}))
        assert (await _fix(pool, sid, "IMG_BLANK"))["status"] == "open"
        await _cov(pool, sid, [], {A: OK}, rule_pages=judged, image_qc=rec({other}, {img, other}))   # not decoded
        assert (await _fix(pool, sid, "IMG_BLANK"))["status"] == "open"
        await _cov(pool, sid, [], {A: OK}, rule_pages=judged, image_qc=rec({img, other}, {img, other}))   # decoded: fine
        assert (await _fix(pool, sid, "IMG_BLANK"))["status"] == "verified"
        # found again, then the page stops using the image: decided by the page (verified)
        await _cov(pool, sid, [blank], {A: OK}, rule_pages=judged, image_qc=rec({img}, {img}))
        assert (await _fix(pool, sid, "IMG_BLANK"))["status"] != "verified"
        await _cov(pool, sid, [], {A: OK}, rule_pages=judged, image_qc=rec({other}, {other}))
        assert (await _fix(pool, sid, "IMG_BLANK"))["status"] == "verified"
        # the image audit off or the checker failed (no judged pages): unchanged
        await _cov(pool, sid, [blank], {A: OK}, rule_pages=judged, image_qc=rec({img}, {img}))
        before = (await _fix(pool, sid, "IMG_BLANK"))["status"]
        await _cov(pool, sid, [], {A: OK}, rule_pages={r: set() for r in image_qc.RULES}, image_qc=None)
        assert (await _fix(pool, sid, "IMG_BLANK"))["status"] == before != "verified"
    _go(pg_pool, body)


def test_repeated_placeholder_is_verified_only_by_a_whole_site_check(pg_pool):
    """IMG_REPEATED_PLACEHOLDER compares a template's pages: a cut / spot check (not whole) leaves it as it is; a
    whole-site check that decoded the picture and no longer finds it repeated verifies it."""
    img = f"{BASE}/img/none.jpg"
    rules = ("IMG_REPEATED_PLACEHOLDER",)

    def rec(conclusive):
        return {"conclusive": {r: set(conclusive) for r in rules}, "referenced": {img}}

    async def body(pool):
        sid, tid, _ = await _site(pool, "Repeated")
        rep = [Item("IMG_REPEATED_PLACEHOLDER", u, "coverage", tid, img, {"value": "same picture on 2 pages"},
                    {"qc_verdict": "needs_review"}) for u in (A, B)]
        judged = {"IMG_REPEATED_PLACEHOLDER": {A, B}}
        await _cov(pool, sid, rep, {A: OK, B: OK}, rule_pages=judged, image_qc=rec({img}))
        assert (await _fix(pool, sid, "IMG_REPEATED_PLACEHOLDER"))["status"] == "open"
        await _cov(pool, sid, [], {A: OK, B: OK}, rule_pages=judged, image_qc=rec({img}), whole=False)
        assert (await _fix(pool, sid, "IMG_REPEATED_PLACEHOLDER"))["status"] == "open"
        await _cov(pool, sid, [], {A: OK, B: OK}, rule_pages=judged, image_qc=rec({img}))
        assert (await _fix(pool, sid, "IMG_REPEATED_PLACEHOLDER"))["status"] == "verified"
    _go(pg_pool, body)


def test_rule_checker_doc_is_generated_from_the_registry():
    """docs/implementation/RULE_CHECKER_MAP.md can't drift from the registry: it must equal the generated text, which
    lists every rule once and names unmapped rules (none) and rules without a live V6 producer."""
    import pathlib
    from qc6.domain.rule_checkers import CHECKERS, render_markdown
    from qc6.domain.rules import RULES
    text = render_markdown()
    doc = pathlib.Path(__file__).resolve().parents[1] / "docs" / "implementation" / "RULE_CHECKER_MAP.md"
    assert doc.read_text() == text, "regenerate: python -m qc6.domain.rule_checkers > " + str(doc)
    rows = [ln.split("|")[1].strip().strip("`") for ln in text.split("## Rules")[1].splitlines() if ln.startswith("| `")]
    assert sorted(rows) == sorted(RULES) and len(rows) == len(set(rows)) == len(RULES)
    assert "Unmapped rules: none." in text
    assert all(f"`{r}`" in text.split("no live V6 producer")[1] for r in CHECKERS["v5_sitemap_files"].rules)


def test_robots_blocked_page_holds_duplicate_rules_only(pg_pool):
    """A robots-blocked page's title / text can't be read: duplicate verdicts are held while one exists. Rules decided
    from the links seen (orphan: a link found proves the page is linked) and from the fix's own page go on."""
    async def body(pool):
        sid, tid, _ = await _site(pool, "Blocked")
        dup = [Item("TITLE_DUPLICATE", u, "coverage", tid, "Same title", {"value": "Same title"}) for u in (A, B)]
        orphan = Item("ORPHAN_PAGE", C, "coverage", tid, "", {"value": "no links"})
        own = Item("TITLE_OVER_PIXELS", A, "coverage", fields={"value": "600 px"})
        await _cov(pool, sid, dup + [orphan, own], {A: OK, B: OK, C: OK})
        await _cov(pool, sid, [], {A: OK, B: OK, C: OK, X: ROBOTS})
        f = await _fix(pool, sid, "TITLE_DUPLICATE")
        ev = await _events(pool, f["id"])
        assert f["status"] == "open" and ev[-1][1]["why"] == "robots_blocked_pages" and ev[-1][1]["example"] == X
        assert (await _fix(pool, sid, "ORPHAN_PAGE"))["status"] == "verified"
        assert (await _fix(pool, sid, "TITLE_OVER_PIXELS"))["status"] == "verified"
        await _cov(pool, sid, [], {A: OK, B: OK, C: OK, X: OK})               # readable again: judged
        assert (await _fix(pool, sid, "TITLE_DUPLICATE"))["status"] == "verified"
    _go(pg_pool, body)


def test_robots_blocked_page_and_product_data(pg_pool):
    """PRODUCT_DATA_MISSING compares the template's pages: held while pages are unread, unless the fix's own page now
    has product data (its own evidence)."""
    async def body(pool):
        sid, tid, _ = await _site(pool, "Product")
        await _cov(pool, sid, [Item("PRODUCT_DATA_MISSING", u, "coverage", tid, "", {}) for u in (A, B)], {A: OK, B: OK})
        await _cov(pool, sid, [], {A: OK, B: OK, X: ROBOTS}, products={A: {"name": "x"}})
        f = await _fix(pool, sid, "PRODUCT_DATA_MISSING")
        assert f["status"] == "open" and (await _events(pool, f["id"]))[-1][1]["why"] == "robots_blocked_pages"
        await _cov(pool, sid, [], {A: OK, B: OK, X: ROBOTS}, products={A: {"name": "x"}, B: {"name": "y"}})
        assert (await _fix(pool, sid, "PRODUCT_DATA_MISSING"))["status"] == "verified"
    _go(pg_pool, body)


def test_canonical_and_hreflang_targets_that_were_not_fetched_decide_nothing():
    from qc6.linkgraph import canonical_judged
    from qc6.site_checks import hreflang_judged
    pages = [{"url": A, "canonical_url": X}, {"url": B, "canonical_url": C}, {"url": C, "http_status": 200},
             {"url": X, "http_status": None},                               # robots-blocked: no request sent
             {"url": f"{BASE}/self", "canonical_url": f"{BASE}/self"}, {"url": f"{BASE}/ext", "canonical_url": f"{BASE}/gone"},
             {"url": f"{BASE}/lnk", "canonical_url": f"{BASE}/live"}]
    for p in pages:
        p.setdefault("http_status", 200)
    j = canonical_judged(pages, {f"{BASE}/gone": (404, ""), f"{BASE}/live": (200, "")})
    assert all(A not in s for s in j.values())                             # target blocked: nothing decided
    assert all(B in s and f"{BASE}/self" in s and f"{BASE}/ext" in s for s in j.values())
    assert f"{BASE}/lnk" in j["CANONICAL_TO_BROKEN"] and f"{BASE}/lnk" not in j["CANONICAL_TO_NOINDEX"]
    sig = {A: {"hreflang": [("de", X)]}, B: {"hreflang": [("de", C)]}, C: {"hreflang": [("de", f"{BASE}/live")]}}
    h = hreflang_judged(pages, sig, {f"{BASE}/live": (200, "")})
    assert all(A not in s for s in h.values()) and all(B in s for s in h.values())
    assert C in h["HREFLANG_TO_BROKEN"] and C not in h["HREFLANG_TO_NOINDEX"]


def test_canonical_fix_kept_while_its_target_is_robots_blocked(pg_pool):
    """CANONICAL_TO_NOINDEX on A -> X. X becomes robots-blocked: the checker can't read X (no finding), so the fix
    keeps its status; once X is fetched and indexable, it is verified."""
    from qc6.linkgraph import canonical_judged

    async def body(pool):
        sid, tid, _ = await _site(pool, "Canon")
        await _cov(pool, sid, [Item("CANONICAL_TO_NOINDEX", A, "coverage", tid, X, {"value": X})], {A: OK, X: OK})
        pages = [{"url": A, "canonical_url": X, "http_status": 200}, {"url": X, "http_status": None}]
        await _cov(pool, sid, [], {A: OK, X: ROBOTS}, rule_pages=canonical_judged(pages, {}))
        f = await _fix(pool, sid, "CANONICAL_TO_NOINDEX")
        assert f["status"] == "open" and [k for k, _ in await _events(pool, f["id"])] == ["found"]
        pages[1]["http_status"] = 200
        await _cov(pool, sid, [], {A: OK, X: OK}, rule_pages=canonical_judged(pages, {}))
        assert (await _fix(pool, sid, "CANONICAL_TO_NOINDEX"))["status"] == "verified"
    _go(pg_pool, body)


def test_link_to_noindex_needs_the_target_fetched(pg_pool):
    async def body(pool):
        sid, tid, _ = await _site(pool, "LinkTarget")
        await _cov(pool, sid, [Item("LINK_TO_NOINDEX", A, "coverage", tid, X, {"value": X})], {A: OK, X: OK}, fetched={A, X})
        await _cov(pool, sid, [], {A: OK, X: ROBOTS}, fetched={A})
        assert (await _fix(pool, sid, "LINK_TO_NOINDEX"))["status"] == "open"
        await _cov(pool, sid, [], {A: OK, X: OK}, fetched={A, X})
        assert (await _fix(pool, sid, "LINK_TO_NOINDEX"))["status"] == "verified"
    _go(pg_pool, body)


def test_depth_and_reach_need_the_home_page(tmp_path):
    from qc6 import linkgraph
    home = f"{BASE}/"
    pages = [{"url": home, "http_status": 200}, {"url": A, "http_status": 200}]
    j = linkgraph.analyse(pages, BASE, str(tmp_path / "none.parquet"))["judged"]
    assert j["DEEP_PAGE"] == {home} and A not in j["NOT_REACHABLE_FROM_HOME"]   # A not reached: nothing decided
    j = linkgraph.analyse([{"url": A, "http_status": 200}], BASE, str(tmp_path / "none.parquet"))["judged"]
    assert j["DEEP_PAGE"] == set() and j["NOT_REACHABLE_FROM_HOME"] == set()   # no home page: not judged


def test_pagination_reciprocity_needs_the_other_page():
    from qc6.page_checks import pagination_findings, reciprocal_judged
    scans = {A: {"next": B}, B: {"prev": ""}, C: {"next": X}}
    status = {A: 200, B: 200, C: 200}
    assert {u for u, r, *_ in pagination_findings(scans, status) if r == "PAGINATION_REL_NOT_RECIPROCAL"} == {A}
    assert reciprocal_judged(scans, status) == {A, B}                        # C -> X not scanned: can't say


def test_sitemap_membership_only_judged_against_the_sitemap(pg_pool):
    from qc6.workers.coverage import sitemap_membership_unjudged
    assert sitemap_membership_unjudged({"_seed_source": "sitemap"}, False) == {}
    assert sitemap_membership_unjudged({"_seed_source": "sitemap"}, True) == {"NOT_IN_SITEMAP": set()}
    assert sitemap_membership_unjudged({"urls": [A]}, False) == {"NOT_IN_SITEMAP": set(), "SITEMAP_SLASH_DUPLICATE": set()}

    async def body(pool):
        sid, tid, _ = await _site(pool, "Membership")
        await _cov(pool, sid, [Item("NOT_IN_SITEMAP", B, "coverage", fields={"value": "linked"})], {A: OK, B: OK})
        await _cov(pool, sid, [], {A: OK, B: OK}, rule_pages=sitemap_membership_unjudged({"_seed_source": "sitemap"}, True))
        assert (await _fix(pool, sid, "NOT_IN_SITEMAP"))["status"] == "open"   # spider: every crawled page is a source
        await _cov(pool, sid, [], {A: OK, B: OK, X: ROBOTS})                    # sitemap check; a blocked page elsewhere
        assert (await _fix(pool, sid, "NOT_IN_SITEMAP"))["status"] == "verified"
    _go(pg_pool, body)


def test_sitemap_file_rules_have_no_v6_checker(pg_pool):
    """Per-sitemap rules (lastmod, unavailable, duplicates, size) come only from imported V5 history: a V6 check that
    reads the sitemap still never decides them."""
    from qc6.workers.coverage import NO_V6_PRODUCER
    sm = f"{BASE}/sitemap.xml"

    async def body(pool):
        sid, tid, _ = await _site(pool, "SmFiles")
        await _cov(pool, sid, [Item("SITEMAP_LASTMOD_MISSING", sm, "coverage", None, sm, {"value": "3"})], {A: OK, sm: OK})
        await _cov(pool, sid, [], {A: OK, sm: OK}, rule_pages={r: set() for r in NO_V6_PRODUCER})
        f = await _fix(pool, sid, "SITEMAP_LASTMOD_MISSING")
        assert f["status"] == "open" and [k for k, _ in await _events(pool, f["id"])] == ["found"]
    _go(pg_pool, body)


def test_return_link_judged_only_for_targets_with_hreflang(tmp_path):
    import sqlite3
    from qc6.workers.coverage import _v5_html_facts
    c = sqlite3.connect(str(tmp_path / "v5.db"))
    c.execute("CREATE TABLE on_page_seo_pages (job_id, source_page_url, hreflang_json, hreflang_count)")
    c.execute("CREATE TABLE on_page_source_pages (job_id, source_page_url, normalized_source_url, final_url)")
    rows = [(A, f'[["de", "{B}"]]', 1), (B, "[]", 0), (C, f'[["de", "{A}"]]', 1)]
    c.executemany("INSERT INTO on_page_seo_pages VALUES ('J', ?, ?, ?)", rows)
    c.executemany("INSERT INTO on_page_source_pages VALUES ('J', ?, ?, '')", [(u, u) for u, *_ in rows])
    html, judged = _v5_html_facts(c, "J")
    assert html == {A, B, C} and judged == {B, C}        # A -> B: B has no hreflang, V5 skips it: not decided


def test_removed_page_verifies_although_its_checker_skips_it(pg_pool):
    """A checker that only measures live pages (page weight) must not hide a removal: 404 verifies as removed, a
    failed page holds (its own outcome decides), a live page it didn't measure keeps the fix unchanged."""
    from qc6.workers.coverage import WEIGHT_RULES

    async def body(pool):
        sid, tid, _ = await _site(pool, "Removed")
        await _cov(pool, sid, [Item("PAGE_WEIGHT_HEAVY", u, "coverage", None, "", {"value": "3 MB"}) for u in (A,)] +
                   [Item("ASSET_NOT_COMPRESSED", B, "coverage", None, f"{BASE}/app.js", {"value": "50 KB"}),
                    Item("PAGE_JS_HEAVY", C, "coverage", None, "", {"value": "1 MB"})], {A: OK, B: OK, C: OK})
        await _cov(pool, sid, [], {A: GONE404, B: SERVER, C: OK}, rule_pages={r: set() for r in WEIGHT_RULES})
        a = await _fix(pool, sid, "PAGE_WEIGHT_HEAVY")
        assert a["status"] == "verified" and (await _events(pool, a["id"]))[-1][1].get("basis") == "page_removed"
        b = await _fix(pool, sid, "ASSET_NOT_COMPRESSED")
        assert b["status"] == "open" and (await _events(pool, b["id"]))[-1][0] == "unverified"
        c = await _fix(pool, sid, "PAGE_JS_HEAVY")
        assert c["status"] == "open" and [k for k, _ in await _events(pool, c["id"])] == ["found"]
    _go(pg_pool, body)


def test_coverage_access_challenge_needs_the_whole_site(pg_pool):
    async def body(pool):
        sid, tid, _ = await _site(pool, "WafCov")
        await _cov(pool, sid, [Item("ACCESS_CHALLENGED", A, "coverage", None, "www.example.com", {})], {A: OK, B: OK})
        await _cov(pool, sid, [], {A: OK}, whole=False)                         # cut / spot: unchanged
        assert (await _fix(pool, sid, "ACCESS_CHALLENGED"))["status"] == "open"
        await _cov(pool, sid, [], {A: OK, B: SERVER})                           # a page gave no answer: held
        f = await _fix(pool, sid, "ACCESS_CHALLENGED")
        assert f["status"] == "open" and (await _events(pool, f["id"]))[-1][1]["why"] == "site_incomplete"
        await _cov(pool, sid, [], {A: OK, B: OK})
        assert (await _fix(pool, sid, "ACCESS_CHALLENGED"))["status"] == "verified"
    _go(pg_pool, body)


def test_lighthouse_null_score_is_not_measured():
    from qc6.workers.extras import _scores, lab_complete
    s = _scores({"categories": {"performance": {"score": None}, "accessibility": {"score": 0.97}, "seo": {}}})
    assert s == {"performance": None, "accessibility": 97, "seo": None}
    assert not lab_complete("LAB_PERFORMANCE", {"scores": s}) and lab_complete("LAB_ACCESSIBILITY", {"scores": s})
    assert _scores({"categories": {"performance": {"score": 0}}}) == {"performance": 0}    # a real 0 stays 0


def test_pagespeed_null_score_holds_and_raises_nothing(pg_pool, monkeypatch):
    from qc6.workers import extras
    state = {"perf": 0.5}

    def handler(req: httpx.Request):
        return httpx.Response(200, json={"lighthouseResult": {"categories": {"performance": {"score": state["perf"]},
                                                                              "accessibility": {"score": 1}}, "audits": {}}})

    async def body(pool):
        ws = await services.create_workspace(pool, "Psi Co", "p@psi.test", "Pat")
        sid = await services.create_site(pool, ws["workspace_id"], "Psi", BASE, {})
        tid = await pool.fetchval("INSERT INTO templates (site_id, fingerprint, name, page_count) VALUES ($1,1,'Pages',9) RETURNING id", sid)
        site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))

        async def one():
            rid = await pool.fetchval("INSERT INTO runs (site_id, kind, status) VALUES ($1,'full','running') RETURNING id", sid)
            await pool.execute("INSERT INTO pages (run_id, url, path, template_id, http_status) VALUES ($1,$2,'/a',$3,200)", rid, A, tid)
            await extras.run_extras(pool, rid, site)
            f = await _fix(pool, sid, "LAB_PERFORMANCE")
            found = await pool.fetchval("SELECT count(*) FROM findings WHERE run_id = $1", rid)
            return f["status"], (await _events(pool, f["id"]))[-1], found
        _integration_env(monkeypatch, handler, nu=False, lt=False, psi=True)
        assert (await one())[0] == "open"
        state["perf"] = None                                                  # category present, score null
        st, ev, found = await one()
        assert st == "open" and ev[0] == "unverified" and ev[1]["why"] == "tool_incomplete" and found == 0
        state["perf"] = 0.95
        assert (await one())[0] == "verified"
    try:
        _go(pg_pool, body)
    finally:
        extras.set_transport(None)


def test_page_without_scan_record_keeps_scan_fixes(pg_pool, tmp_path, monkeypatch):
    """End to end: a crash between checkpoints loses the parse-hook scan record of a page the crawl finished (V5 still
    has the page). Its seo-scan fixes (TITLE_SAME_AS_H1) can't be judged there: unchanged, no event, and the
    near-duplicate / topic verdicts are not judged either. With the record back, they are judged."""
    from spider_site import SpiderSite, page
    from qc6.settings import settings
    from qc6.workers import coverage
    from qc6.workers.runner import CLAIM_SQL, execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    html = {"Content-Type": "text/html; charset=utf-8"}
    real_import = coverage.import_coverage
    lose = {"url": None}

    async def import_losing(*a, **kw):
        if lose["url"]:
            for k in ("page_scans", "products", "schema"):
                (kw.get(k) or {}).pop(lose["url"], None)
        if lose.get("sem"):                            # no page gave topic words
            for r in (kw.get("page_scans") or {}).values():
                if isinstance(r, dict):
                    r.pop("sem", None)
        return await real_import(*a, **kw)
    monkeypatch.setattr(coverage, "import_coverage", import_losing)
    real_close, seen = coverage.close_coverage, []

    async def close_seeing(*a, **kw):
        seen.append(kw["rule_pages"])
        return await real_close(*a, **kw)
    monkeypatch.setattr(coverage, "close_coverage", close_seeing)
    with SpiderSite(sitemap=False) as site:
        c_url = site.base + "/c"

        async def check(pool, sid):
            await pool.execute("UPDATE runs SET status = 'cancelled' WHERE status IN ('queued', 'running', 'pausing')")
            rid = await services.start_run(pool, sid, "coverage", {"images": False})
            assert await pool.fetchval(CLAIM_SQL, "w-scan") == rid
            await execute_run(pool, rid)
            assert (await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid)) == "completed"

        async def body(pool):
            ws = await services.create_workspace(pool, "Scan Co", "s@scan.test", "Sky")
            sid = await services.create_site(pool, ws["workspace_id"], "Scan", site.base,
                                             {"rate_rps": 50, "scope": {"exclude": ["/skip/*"]}, "spider": True})
            await check(pool, sid)
            f = await _fix(pool, sid, "TITLE_SAME_AS_H1", c_url)
            assert f is not None
            site.pages["/c"] = (200, html, page("C", []).replace("<h1>C</h1>", "<h1>Something else</h1>"))
            lose["url"] = c_url
            await check(pool, sid)
            kept = (await _fix(pool, sid, "TITLE_SAME_AS_H1", c_url))["status"], [k for k, _ in await _events(pool, f["id"])]
            lose["url"] = None
            await check(pool, sid)
            after = (await _fix(pool, sid, "TITLE_SAME_AS_H1", c_url))["status"]
            lose["sem"] = True
            await check(pool, sid)
            return kept, after
        kept, after = _go(pg_pool, body)
    assert kept == ("open", ["found"]) and after == "verified"
    # wiring (acceptance review): every rule whose checker decides only some pages reaches close_coverage with its
    # own judged set, so none of them falls back to the generic page-inspected decision
    from qc6.domain.rule_checkers import rules_of
    from qc6.linkgraph import CANONICAL_RULES
    from qc6.site_checks import HREFLANG_TARGET_RULES
    need = {*coverage.SCAN_RULES, *coverage.PRODUCT_FIELD_RULES, *coverage.NO_V6_PRODUCER, *coverage.WEIGHT_RULES,
            *CANONICAL_RULES, *HREFLANG_TARGET_RULES, *rules_of("security_headers", "search_console", "url_inspection"),
            "PAGINATION_REL_NOT_RECIPROCAL", "HREFLANG_NO_RETURN_LINK", "DEEP_PAGE", "NOT_REACHABLE_FROM_HOME",
            "NOT_IN_SITEMAP", "HTTP_NOT_REDIRECTED"}
    assert need <= set(seen[0]), sorted(need - set(seen[0]))
    assert seen[0]["NOT_IN_SITEMAP"] == set()                          # spider on: membership not judged
    assert seen[-1]["SEMANTIC_SIMILAR"] == seen[-1]["LOW_RELEVANCE"] == set()   # no topic words: didn't run


# ================================================================== Phase 3.1 acceptance gate: F1 / F2

SM = f"{BASE}/sitemap.xml"


def test_legacy_sitemap_subjects_are_the_v5_per_sitemap_codes():
    from qc6.domain import v5_map
    from qc6.domain.rule_checkers import LEGACY_SITEMAP_FILE_SUBJECTS
    assert LEGACY_SITEMAP_FILE_SUBJECTS == {c for c, r in v5_map.CODES.items() if r in v5_map.PER_SITEMAP}
    assert len(LEGACY_SITEMAP_FILE_SUBJECTS) == 6


def test_legacy_generic_sitemap_file_fixes_stay_open(pg_pool):
    """F1: generic PAGE_CHECK fixes for V5 per-sitemap codes (imports made before Phase 2) have no V6 producer. A complete
    whole-site check, even one that fetched the sitemap address as a 2xx page, leaves them as they are (no event).
    Unrelated generic fixes keep their own path: a page-level one and a generic cross-page one verify."""
    from qc6.domain.rule_checkers import LEGACY_SITEMAP_FILE_SUBJECTS

    async def body(pool):
        sid, tid, _ = await _site(pool, "LegacySitemap")
        legacy = [Item("PAGE_CHECK", SM, "coverage", None, code, {"value": "x"}) for code in sorted(LEGACY_SITEMAP_FILE_SUBJECTS)]
        other = [Item("PAGE_CHECK", A, "coverage", tid, "SOME_PAGE_CODE", {"value": "x"})] + \
                [Item("PAGE_CHECK", u, "coverage", tid, "DUPLICATE_TITLE", {"value": "x"}) for u in (A, B)]
        await _cov(pool, sid, legacy + other, {A: OK, B: OK, SM: OK})
        await _cov(pool, sid, [], {A: OK, B: OK})                       # complete check, sitemap address not a page
        await _cov(pool, sid, [], {A: OK, B: OK, SM: OK})               # complete check, /sitemap.xml fetched 2xx
        rows = await pool.fetch("SELECT id, subject, status FROM fixes WHERE site_id = $1 AND rule = 'PAGE_CHECK'", sid)
        return {r["subject"]: (r["status"], [k for k, _ in await _events(pool, r["id"])]) for r in rows}
    got = _go(pg_pool, body)
    for code in LEGACY_SITEMAP_FILE_SUBJECTS:
        assert got[code] == ("open", ["found"]), code
    assert got["SOME_PAGE_CODE"][0] == "verified" and got["DUPLICATE_TITLE"][0] == "verified"


def test_v5_orphan_check_needs_two_2xx_pages(tmp_path):
    """F2: V5 runs its orphan check only when 2 or more source pages answered 2xx."""
    import sqlite3
    from qc6.workers.coverage import _v5_orphan_ran
    c = sqlite3.connect(str(tmp_path / "v5.db"))
    c.execute("CREATE TABLE on_page_source_pages (job_id, source_page_url, crawl_state, http_status)")
    cases = {"404": [("COMPLETED", 200), ("COMPLETED", 404)],
             "robots": [("COMPLETED", 200), ("BLOCKED", None)],
             "failed": [("COMPLETED", 200), ("FAILED", None), ("COMPLETED", 500)],
             "one": [("COMPLETED", 200)], "none": [],
             "two": [("COMPLETED", 200), ("COMPLETED", 204), ("BLOCKED", None)]}
    for job, rows in cases.items():
        c.executemany("INSERT INTO on_page_source_pages VALUES (?, ?, ?, ?)",
                      [(job, f"{BASE}/{i}", st, code) for i, (st, code) in enumerate(rows)])
    assert {j: _v5_orphan_ran(c, j) for j in cases} == {"404": False, "robots": False, "failed": False, "one": False,
                                                       "none": False, "two": True}
    c.execute("DROP TABLE on_page_source_pages")
    assert _v5_orphan_ran(c, "two") is False                            # unreadable: not run


def test_orphan_fix_kept_when_the_orphan_check_did_not_run(pg_pool):
    """F2 policy: with the orphan check not run, specific and generic orphan fixes stay as they are (no verified event)
    whether the other page was removed, robots-blocked or failed; other whole-site rules keep their behaviour."""
    from qc6.workers.coverage import close_coverage

    async def close(pool, sid, pages, ran):
        rid = await _run(pool, sid)
        await _pages(pool, rid, pages)
        return await close_coverage(pool, rid, sid, reach=await covered_pages(pool, rid),
                                    outcomes=await page_outcomes(pool, rid), complete=True, whole=True,
                                    rule_pages={} if ran else {"ORPHAN_PAGE": set()}, items=[])

    async def body(pool):
        out = {}
        for name, other in (("removed", GONE404), ("blocked", ROBOTS), ("failed", SERVER)):
            sid, tid, _ = await _site(pool, "Orphan" + name)
            await _cov(pool, sid, [Item("ORPHAN_PAGE", A, "coverage", tid, "", {"value": "no links"}),
                                   Item("PAGE_CHECK", A, "coverage", tid, "ORPHAN_PAGE", {"value": "x"})] +
                       [Item("TITLE_DUPLICATE", u, "coverage", tid, "Same", {"value": "Same"}) for u in (A, C)],
                       {A: OK, B: OK, C: OK})
            await close(pool, sid, {A: OK, B: other, C: OK}, ran=False)
            rows = await pool.fetch("SELECT id, rule, status FROM fixes WHERE site_id = $1", sid)
            out[name] = {r["rule"]: (r["status"], [k for k, _ in await _events(pool, r["id"])]) for r in rows}
        sid, tid, _ = await _site(pool, "OrphanRan")                    # the check ran: a resolved orphan verifies
        await _cov(pool, sid, [Item("ORPHAN_PAGE", A, "coverage", tid, "", {"value": "no links"}),
                               Item("PAGE_CHECK", A, "coverage", tid, "ORPHAN_PAGE", {"value": "x"})], {A: OK, B: OK})
        await close(pool, sid, {A: OK, B: OK}, ran=True)
        out["ran"] = {r["rule"]: r["status"] for r in await pool.fetch("SELECT rule, status FROM fixes WHERE site_id = $1", sid)}
        return out
    got = _go(pg_pool, body)
    for name in ("removed", "blocked", "failed"):
        for rule in ("ORPHAN_PAGE", "PAGE_CHECK"):
            assert got[name][rule][0] == "open" and "verified" not in got[name][rule][1], (name, rule)
    assert got["removed"]["ORPHAN_PAGE"][1] == ["found"]                # unchanged: no event at all
    assert got["removed"]["TITLE_DUPLICATE"][0] == "verified"           # other whole-site rules: as before
    assert got["blocked"]["TITLE_DUPLICATE"][1][-1] == "unverified"     # robots-blocked page: duplicates held
    assert got["failed"]["TITLE_DUPLICATE"][1][-1] == "unverified"      # failed page: site_incomplete
    assert got["ran"] == {"ORPHAN_PAGE": "verified", "PAGE_CHECK": "verified"}


def test_orphan_fix_end_to_end_needs_the_orphan_check(pg_pool, tmp_path, monkeypatch):
    """F2 end to end through the worker and the V5 engine: with only the home page answering 2xx (the rest 404 or
    robots-blocked), V5 skips its orphan check, so the home page's orphan fixes stay open. Once the other pages answer
    again (/a links home), the check runs and they verify."""
    from spider_site import SpiderSite, build, page
    from qc6.settings import settings
    from qc6.workers.runner import CLAIM_SQL, execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    html = {"Content-Type": "text/html; charset=utf-8"}
    with SpiderSite(sitemap=False) as site:
        home = site.base + "/"

        async def check(pool, sid):
            await pool.execute("UPDATE runs SET status = 'cancelled' WHERE status IN ('queued', 'running', 'pausing')")
            rid = await services.start_run(pool, sid, "coverage", {"images": False})
            assert await pool.fetchval(CLAIM_SQL, "w-orphan") == rid
            await execute_run(pool, rid)
            run = await pool.fetchrow("SELECT status, error FROM runs WHERE id = $1", rid)
            assert run["status"] == "completed", run["error"]

        async def state(pool, sid):
            rows = await pool.fetch("SELECT id, rule, status FROM fixes WHERE site_id = $1 AND (rule = 'ORPHAN_PAGE' OR "
                                    "(rule = 'PAGE_CHECK' AND subject = 'ORPHAN_PAGE'))", sid)
            return {r["rule"]: (r["status"], [k for k, _ in await _events(pool, r["id"])]) for r in rows}

        async def body(pool):
            ws = await services.create_workspace(pool, "Orphan Co", "o@orphan.test", "Ola")
            sid = await services.create_site(pool, ws["workspace_id"], "Orphan", site.base,
                                             {"rate_rps": 50, "scope": {"exclude": ["/skip/*"]}, "spider": True})
            rid = await _run(pool, sid)                                 # history: home was an orphan (both forms)
            await analysis.apply(pool, rid, sid, [Item("ORPHAN_PAGE", home, "coverage", None, "", {"value": "no links"}),
                                                  Item("PAGE_CHECK", home, "coverage", None, "ORPHAN_PAGE", {"value": "x"})])
            for path in list(site.pages):
                if path not in ("/", "/robots.txt", "/sitemap.xml", "/private/x"):
                    site.pages[path] = (404, html, page("Not found", []))
            await check(pool, sid)
            one = await state(pool, sid)
            site.pages.update(build(site.base))
            site.pages["/oops"] = (200, html, page("Oops fixed", []))   # every page answers
            await check(pool, sid)
            return one, await state(pool, sid)
        one, two = _go(pg_pool, body)
    assert one == {"ORPHAN_PAGE": ("open", ["found"]), "PAGE_CHECK": ("open", ["found"])}
    assert two["ORPHAN_PAGE"][0] == "verified" and two["PAGE_CHECK"][0] == "verified"


def test_generic_forms_follow_their_rules_judged_set(pg_pool):
    """Gate G2: a generic PAGE_CHECK fix (V5 code as subject, from before Phase 2) is judged with the judged set of the
    rule its code maps to: kept with the specific fix while that rule is restricted, verified with it once judged."""
    codes = {"NOT_IN_SITEMAP": "NOT_IN_SITEMAP", "TRAILING_SLASH_DUPLICATE": "SITEMAP_SLASH_DUPLICATE",
             "HREFLANG_NOT_RECIPROCAL": "HREFLANG_NO_RETURN_LINK", "LARGE_IMAGE": "HEAVY_ASSET",
             "STRUCTURED_DATA_NO_TYPE": "SCHEMA_FIELD_MISSING"}

    async def body(pool):
        out = {}
        for judged in (False, True):
            sid, tid, _ = await _site(pool, f"Generic{judged}")
            items = [Item("PAGE_CHECK", A, "coverage", tid, code, {"value": "x"}) for code in codes]
            items += [Item(rule, A, "coverage", tid, "", {"value": "x"}) for rule in codes.values()]
            await _cov(pool, sid, items, {A: OK, B: OK})
            rp = {rule: ({A, B} if judged else {B}) for rule in codes.values()}
            await _cov(pool, sid, [], {A: OK, B: OK}, rule_pages=rp)
            out[judged] = {(r["rule"], r["subject"]): (r["status"], [k for k, _ in await _events(pool, r["id"])])
                           for r in await pool.fetch("SELECT id, rule, subject, status FROM fixes WHERE site_id = $1", sid)}
        return out
    out = _go(pg_pool, body)
    assert len(out[False]) == len(out[True]) == 2 * len(codes)
    assert all(st == "open" and "verified" not in ev for st, ev in out[False].values()), out[False]
    assert all(st == "verified" for st, _ in out[True].values()), out[True]


def test_generic_form_of_an_unrestricted_rule_is_unchanged(pg_pool):
    """Generic forms of rules this check judged everywhere (not in rule_pages) keep their pre-gate behaviour."""
    async def body(pool):
        sid, tid, _ = await _site(pool, "GenericFree")
        await _cov(pool, sid, [Item("PAGE_CHECK", A, "coverage", tid, "MISSING_TITLE", {"value": "x"})], {A: OK, B: OK})
        await _cov(pool, sid, [], {A: OK, B: OK}, rule_pages={"NOT_IN_SITEMAP": set()})
        return await pool.fetchval("SELECT status FROM fixes WHERE site_id = $1", sid)
    assert _go(pg_pool, body) == "verified"


def test_image_audit_codes():
    from qc6.domain.rule_checkers import is_image_audit_code
    assert all(map(is_image_audit_code, ("IMAGE_NOT_FOUND", "IMAGE_REDIRECTED", "IMAGE_404", "MISSING_ALT", "EMPTY_ALT",
                                         "LARGE_IMAGE", "INVALID_IMAGE_URL", "MIXED_CONTENT_IMAGE")))
    assert not any(map(is_image_audit_code, ("", "BROKEN_LINK", "LINK_404", "MISSING_TITLE", "MIXED_CONTENT")))


def test_images_off_keeps_image_audit_fixes(pg_pool):
    """Gate G1: with the image audit off (run option images=false) no image finding can be raised, so fixes it found
    stay unchanged: image rules, image targets of shared link rules, and generic image forms. Non-image link fixes
    and everything with images on are judged as before; a removed page still removes its image fixes."""
    img = "https://img.example.test/a.png"
    img_fixes = [("BROKEN_IMAGE", A, img, {"v5_rule": "IMAGE_NOT_FOUND", "target": img}),
                 ("IMAGE_ALT_MISSING", A, "", {"v5_rule": "MISSING_ALT", "target": img}),
                 ("REDIRECTED_LINK", A, img, {"v5_rule": "IMAGE_REDIRECTED", "target": img}),
                 ("MIXED_CONTENT", A, img, {"v5_rule": "MIXED_CONTENT_IMAGE", "target": img}),
                 ("HEAVY_ASSET", A, img, {"v5_rule": "LARGE_IMAGE", "target": img}),
                 ("REDIRECT_CHAIN", A, img, {"v5_rule": "IMAGE_REDIRECT_CHAIN", "target": img}),
                 ("LINK_MALFORMED", A, "http://[bad.png", {"v5_rule": "INVALID_IMAGE_URL", "target": "http://[bad.png"}),
                 ("LINK_CHECK", A, "IMAGE_EMPTY|" + img, {"value": "x"}),
                 ("PAGE_CHECK", A, "EMPTY_ALT", {"value": "x"}),
                 ("PAGE_CHECK", A, "MISSING_ALT", {"value": "x"})]
    other = [("REDIRECTED_LINK", A, f"{BASE}/moved", {"v5_rule": "REDIRECTED_LINK", "target": f"{BASE}/moved"}),
             ("REDIRECT_CHAIN", A, f"{BASE}/hop", {"v5_rule": "REDIRECT_CHAIN", "target": f"{BASE}/hop"}),
             ("LINK_MALFORMED", A, "http://[bad", {"v5_rule": "INVALID_URL", "target": "http://[bad"}),
             ("LINK_CHECK", A, f"BROKEN_LINK|{BASE}/x", {"value": "x"}),
             ("TITLE_MISSING", A, "", {"value": "x"})]
    gone = [("BROKEN_IMAGE", C, img + "?v=2", {"v5_rule": "IMAGE_NOT_FOUND", "target": img + "?v=2"})]

    async def body(pool):
        out = {}
        for images in (False, True):
            sid, tid, _ = await _site(pool, f"Images{images}")
            await _cov(pool, sid, [Item(r, p, "coverage", tid, s, {"value": "x"}, e) for r, p, s, e in img_fixes + other + gone],
                       {A: OK, B: OK, C: OK})
            await _cov(pool, sid, [], {A: OK, B: OK, C: GONE404}, images=images)
            out[images] = {(r["rule"], r["page"], r["subject"]): (r["status"], [k for k, _ in await _events(pool, r["id"])],
                                                                    (await _events(pool, r["id"]))[-1][1])
                           for r in await pool.fetch("""SELECT f.id, f.rule, f.subject, f.status, min(fd.page_url) AS page
                                                       FROM fixes f JOIN findings fd ON fd.fix_id = f.id
                                                       WHERE f.site_id = $1 GROUP BY f.id""", sid)}
        return out
    out = _go(pg_pool, body)
    assert len(out[False]) == len(img_fixes + other + gone)                      # one fix each, nothing merged
    events = {k: v[1] for k, v in out[False].items()}
    assert all("verified" not in events[(r, p, s)] for r, p, s, _ in img_fixes)  # no false verified event
    assert out[False][tuple(gone[0][:3])][2].get("basis") == "page_removed"
    off, on = ({k: v[0] for k, v in out[b].items()} for b in (False, True))
    assert {k: off[(k[0], k[1], k[2])] for k in [(r, p, s) for r, p, s, _ in img_fixes]} == \
        {(r, p, s): "open" for r, p, s, _ in img_fixes}
    assert {off[(r, p, s)] for r, p, s, _ in other} == {"verified"}
    assert {off[(r, p, s)] for r, p, s, _ in gone} == {"verified"}               # page removed (basis page_removed)
    assert {on[(r, p, s)] for r, p, s, _ in img_fixes + other} == {"verified"}


def test_images_off_end_to_end(pg_pool, tmp_path, monkeypatch):
    """Gate G1 end to end: a real coverage check with images off leaves a still-broken image, its missing alt and a
    redirected image unchanged (they used to be verified); the findings came from a check with images on."""
    from spider_site import SpiderSite, page
    from qc6 import services
    from qc6.settings import settings
    from qc6.workers.runner import CLAIM_SQL, execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    html = {"Content-Type": "text/html; charset=utf-8"}
    img_page = page("C", []).replace("<nav>", '<img src="/missing.png"><img src="/old.png" alt="moved"><nav>')
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
    with SpiderSite(sitemap=False, extra=lambda b: {"/c": (200, html, img_page),
                                                    "/old.png": (301, {"Location": b + "/new.png"}, ""),
                                                    "/new.png": (200, {"Content-Type": "image/png"}, png)}) as site:
        async def check(pool, sid, opts):
            rid = await services.start_run(pool, sid, "coverage", opts)
            assert await pool.fetchval(CLAIM_SQL, "w-img") == rid
            await execute_run(pool, rid)
            assert (await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid)) == "completed"

        async def state(pool, sid):                  # fixes the image audit found: image rules or an image code
            return {(r["rule"], r["subject"]): r["status"] for r in await pool.fetch(
                """SELECT DISTINCT f.rule, f.subject, f.status FROM fixes f JOIN findings fd ON fd.fix_id = f.id
                   WHERE f.site_id = $1 AND (f.rule IN ('BROKEN_IMAGE', 'IMAGE_ALT_MISSING')
                                             OR fd.evidence->>'v5_rule' LIKE 'IMAGE\\_%')""", sid)}

        async def body(pool):
            ws = await services.create_workspace(pool, "Img Co", "i@img.test", "Ivy")
            sid = await services.create_site(pool, ws["workspace_id"], "Img", site.base,
                                             {"rate_rps": 50, "scope": {"exclude": ["/skip/*"]}, "spider": True})
            await check(pool, sid, {})
            before = await state(pool, sid)
            await check(pool, sid, {"images": False})
            verified = await pool.fetchval(
                """SELECT count(*) FROM fix_events e JOIN fixes f ON f.id = e.fix_id WHERE f.site_id = $1
                   AND e.kind = 'verified' AND f.rule IN ('BROKEN_IMAGE', 'IMAGE_ALT_MISSING')""", sid)
            assert verified == 0                                                 # no false verified event
            return before, await state(pool, sid)
        before, after = _go(pg_pool, body)
    # /old.png redirects to /new.png (a PNG): the redirected image's own fix. (Before spider_site served bytes bodies the
    # /new.png request failed and this was LINK_NOT_VERIFIED.) The gate: images off changes nothing.
    assert {r for r, _ in before} == {"BROKEN_IMAGE", "IMAGE_ALT_MISSING", "REDIRECTED_LINK"}, before
    assert {u.rsplit("/", 1)[-1] for r, u in before if r == "BROKEN_IMAGE"} == {"missing.png"}
    assert {u.rsplit("/", 1)[-1] for r, u in before if r == "REDIRECTED_LINK"} == {"old.png"}
    assert set(before.values()) == {"open"} and after == before
