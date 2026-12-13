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


# ================================================================== Phase 3.1 hardening
# ------------------------------------------------------------------ 1. a check that finished but didn't reach every page
from qc6.workers.analysis import covered_pages, truncation  # noqa: E402


@pytest.mark.parametrize("options, stats, want", [
    ({}, {}, None),                                                                      # sitemap check, nothing cut
    ({"_truncated": "max_pages"}, {}, "max_pages"),                                      # list / sitemap cut at discovery
    ({"_truncated": "max_pages_seeds"}, {}, "max_pages_seeds"),
    ({}, {"spider": {"enabled": True, "max_pages": 3, "inventory_rows": 3, "rejected": {"limit": 7}}}, "spider_max_pages"),
    ({}, {"spider": {"enabled": True, "max_pages": 3, "inventory_rows": 3, "rejected": {}}}, "spider_max_pages"),   # resumed: count lost
    ({}, {"spider": {"enabled": True, "max_pages": 300000, "inventory_rows": 40, "rejected": {"depth": 2}}}, None),  # finished below the limit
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


def test_complete_check_keeps_the_full_check_rule(pg_pool):
    async def body(pool):
        sid, tid, _ = await _site(pool, "Whole")
        await _check(pool, sid, [page_item(A), page_item(B)], {A: OK, B: OK})
        _, out = await _check(pool, sid, [], {A: OK})                     # B gone from the sitemap: full check verifies
        assert {u: (await _fix(pool, sid, "TITLE_OVER_PIXELS", u))["status"] for u in (A, B)} == {A: "verified", B: "verified"}
    _go(pg_pool, body)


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
