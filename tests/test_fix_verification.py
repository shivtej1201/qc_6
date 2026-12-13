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
    assert A not in out and f"{BASE}/x" not in out                       # loaded: inspected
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
    sp = set(spot) if spot else None
    out = await close_run(pool, rid, sid, ["coverage"], complete=True, pages=sp, outcomes=await page_outcomes(pool, rid))
    if again:                                              # the same check closed twice (retry / resume)
        out = {"first": out, "second": await close_run(pool, rid, sid, ["coverage"], complete=True, pages=sp,
                                                       outcomes=await page_outcomes(pool, rid))}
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


def test_pages_outside_the_check_keep_the_earlier_rule(pg_pool):
    async def body(pool):
        sid, tid, _ = await _site(pool, "Outside")
        await _check(pool, sid, [page_item(A)], {A: OK})
        _, out = await _check(pool, sid, [], {B: SERVER})                 # A isn't in this check at all
        assert (await _fix(pool, sid, "TITLE_OVER_PIXELS", A))["status"] == "verified"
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
