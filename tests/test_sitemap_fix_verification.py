"""Confirming fixes that only a whole-site check can judge (sitemap files, links between pages, duplicates).

"Check this fix now" used to start a spot check of the fix's pages for every fix. A spot check never judges a sitemap
fix (analysis.judged_site_wide), so the fix stayed open while the screen said it was being checked. Now:

* a site-wide fix asked for a spot check is refused (409, needs: site_check) and nothing is started;
* asked for a whole-site check, it starts one, or joins the whole-site check of the site already under way: never two;
* the fix detail says where confirming it stands: not started, running, verified, still open (found again, or the
  check couldn't judge it) or failed, from the fix's events and the check they name;
* a fix is verified only by a whole-site check that read every sitemap file; a failed or cancelled check decides nothing;
* page-level fixes keep their spot check.

Real checks (execute_run) of a local test site, on PostgreSQL.
"""
import asyncio
import os

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from test_sitemap_audit import _index, _urlset  # noqa: E402  (shared sitemap builders)

H = {"X-QC-Requested-With": "qc6"}
NOT_HERE = (404, {"Content-Type": "text/html"}, "Not here")


def _go(pg_pool, fn):
    async def main():
        pool = await pg_pool()
        try:
            return await fn(pool)
        finally:
            await pool.close()
    return asyncio.run(main())


async def _execute(pool, rid, worker="w-sfv"):
    from qc6.workers.runner import CLAIM_SQL, execute_run
    assert await pool.fetchval(CLAIM_SQL, worker) == rid
    await execute_run(pool, rid)
    return await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid)


async def _whole_check(pool, sid):
    from qc6 import services
    rid = await services.start_run(pool, sid, "coverage", {})
    assert await _execute(pool, rid) == "completed"
    return rid


async def _fix(pool, sid, rule="SITEMAP_UNAVAILABLE"):
    return dict(await pool.fetchrow("SELECT * FROM fixes WHERE site_id = $1 AND rule = $2", sid, rule))


async def _setup(pool, s, name):
    """A site whose sitemap index lists a child that answers 404: one SITEMAP_UNAVAILABLE fix, open."""
    from qc6 import services
    b = s.base
    s.pages.update({"/sitemap.xml": _index(b, ["/sm-pages.xml", "/sm-gone.xml"]), "/sm-pages.xml": _urlset(b),
                    "/sm-gone.xml": NOT_HERE})
    ws = await services.create_workspace(pool, name, f"{name.lower()}@example.test", name)
    sid = await services.create_site(pool, ws["workspace_id"], name, b, {"rate_rps": 50})
    first = await _whole_check(pool, sid)
    f = await _fix(pool, sid)
    assert f["status"] == "open" and f["last_seen_run"] == first
    return ws, sid, f


def _repair(s):
    s.pages["/sitemap.xml"] = _index(s.base, ["/sm-pages.xml"])          # the 404 child is no longer listed


async def _runs(pool, sid):
    return await pool.fetchval("SELECT count(*) FROM runs WHERE site_id = $1", sid)


@pytest.fixture()
def world(pg_pool, tmp_path, monkeypatch):
    from spider_site import SpiderSite
    from qc6.settings import settings
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    with SpiderSite(sitemap=True) as s:
        yield s

    async def tidy(pool):                # a check these tests left waiting must not be claimed by the next test
        await pool.execute("UPDATE runs SET status = 'cancelled', finished_at = now() "
                           "WHERE status IN ('queued', 'running', 'pausing', 'paused', 'cancelling')")
    _go(pg_pool, tidy)


# --------------------------------------------------------------------------------------------- scope, unit level
@pytest.mark.parametrize("rule,subject,source,want", [
    ("SITEMAP_UNAVAILABLE", "https://example.com/sm.xml", "coverage", "site"),
    ("SITEMAP_FORMAT_INVALID", "https://example.com/sm.xml", "coverage", "site"),
    ("NOT_IN_SITEMAP", "", "coverage", "site"),
    ("TITLE_DUPLICATE", "", "coverage", "site"),
    ("CANONICAL_TO_BROKEN", "", "coverage", "site"),         # depends on another address's answer
    ("TITLE_MISSING", "", "coverage", "pages"),
    ("IMG_BROKEN", "", "visit", "pages"),
    ("JOURNEY_STEP_FAILED", "", "journey", "journey"),
])
def test_scope_follows_the_existing_site_wide_rule_lists(rule, subject, source, want):
    from qc6 import fix_tools
    assert fix_tools.scope({"rule": rule, "subject": subject, "source": source}) == want


def test_a_browser_found_fix_needs_the_browser_check():
    from qc6 import fix_tools
    assert fix_tools.site_kind({"source": "visit"}) == "full"
    assert fix_tools.site_kind({"source": "coverage"}) == "coverage"


# ------------------------------------------------------------------- the whole flow: refuse, start, join, verify
def test_sitemap_fix_is_confirmed_only_by_a_whole_site_check(pg_pool, world):
    from qc6 import fix_tools

    async def body(pool):
        ws, sid, f = await _setup(pool, world, "Verify")
        v = await fix_tools.verification(pool, f)
        assert (v["scope"], v["state"], v["run"]) == ("site", "not_started", None) and "whole site" in v["why"]

        # a spot check is refused, nothing is started or recorded
        n = await _runs(pool, sid)
        with pytest.raises(fix_tools.NeedsSiteCheck):
            await fix_tools.recheck(pool, f, ws["member_id"])
        assert await _runs(pool, sid) == n
        assert await pool.fetchval("SELECT count(*) FROM fix_events WHERE fix_id = $1 AND kind = 'recheck'", f["id"]) == 0

        # a whole-site check is started ...
        r = await fix_tools.recheck(pool, f, ws["member_id"], whole_site=True)
        assert (r["scope"], r["kind"], r["joined"]) == ("site", "coverage", False)
        run = await pool.fetchrow("SELECT kind, status, options FROM runs WHERE id = $1", r["run_id"])
        assert run["kind"] == "coverage" and run["status"] == "queued" and fix_tools.whole_site(run["options"])
        assert (await fix_tools.verification(pool, f))["state"] == "running"

        # ... and asking again joins it instead of starting a second
        again = await fix_tools.recheck(pool, f, ws["member_id"], whole_site=True)
        assert again["run_id"] == r["run_id"] and again["joined"] is True
        assert await _runs(pool, sid) == n + 1
        ev = await pool.fetch("SELECT run_id, detail FROM fix_events WHERE fix_id = $1 AND kind = 'recheck' ORDER BY id", f["id"])
        assert [(e["run_id"], e["detail"]["scope"], e["detail"]["joined"]) for e in ev] == \
            [(r["run_id"], "site", False), (r["run_id"], "site", True)]

        # the site is repaired; the check runs and verifies the fix, with the check as its evidence
        _repair(world)
        assert await _execute(pool, r["run_id"]) == "completed"
        f2 = await _fix(pool, sid)
        assert f2["status"] == "verified"
        assert await pool.fetchval("SELECT run_id FROM fix_events WHERE fix_id = $1 AND kind = 'verified'", f["id"]) == r["run_id"]
        v = await fix_tools.verification(pool, f2)
        assert v["state"] == "verified" and v["run"]["id"] == r["run_id"] and v["run"]["whole_site"]
        assert v["run"]["sitemap_complete"] is True
    _go(pg_pool, body)


def test_found_again_and_unjudged_checks_leave_the_fix_open(pg_pool, world):
    from qc6 import fix_tools

    async def body(pool):
        ws, sid, f = await _setup(pool, world, "StillOpen")
        # not repaired: the check finds it again
        r = await fix_tools.recheck(pool, f, ws["member_id"], whole_site=True)
        assert await _execute(pool, r["run_id"]) == "completed"
        f = await _fix(pool, sid)
        v = await fix_tools.verification(pool, f)
        assert f["status"] == "open" and v["state"] == "still_open" and "found the problem again" in v["reason"]

        # the 404 child is gone from the index, but a new child is refused by the site: no verdict on any sitemap
        world.pages["/sitemap.xml"] = _index(world.base, ["/sm-pages.xml", "/sm-blocked.xml"])
        world.pages["/sm-blocked.xml"] = (403, {"Content-Type": "text/html"}, "Access Denied")
        r = await fix_tools.recheck(pool, f, ws["member_id"], whole_site=True)
        assert await _execute(pool, r["run_id"]) == "completed"
        f = await _fix(pool, sid)
        v = await fix_tools.verification(pool, f)
        assert f["status"] == "open", "a refused sitemap file must not verify anything"
        assert v["state"] == "still_open" and v["run"]["sitemap_complete"] is False
        assert "no clear answer" in v["reason"] and "stays open" in v["reason"]
        assert await pool.fetchval("SELECT count(*) FROM fix_events WHERE fix_id = $1 AND kind = 'verified'", f["id"]) == 0
    _go(pg_pool, body)


def test_failed_cancelled_and_interrupted_checks_decide_nothing(pg_pool, world):
    from qc6 import fix_tools, services

    async def body(pool):
        ws, sid, f = await _setup(pool, world, "Failed")
        r = await fix_tools.recheck(pool, f, ws["member_id"], whole_site=True)
        # its worker went away mid-check: back in the queue (still running from the fix's point of view)
        await pool.execute("UPDATE runs SET status = 'paused' WHERE id = $1", r["run_id"])
        assert (await fix_tools.verification(pool, f))["state"] == "running"
        # QC gave up on it
        await pool.execute("UPDATE runs SET status = 'failed', error = 'Its worker stopped answering again; QC stopped "
                           "retrying.', finished_at = now() WHERE id = $1", r["run_id"])
        f = await _fix(pool, sid)
        v = await fix_tools.verification(pool, f)
        assert f["status"] == "open" and v["state"] == "failed" and "decided nothing" in v["reason"]
        assert v["run"]["error"].startswith("Its worker stopped answering")

        # asking again starts a new check (the failed one is finished, so it is not joined); cancelled -> failed
        r2 = await fix_tools.recheck(pool, f, ws["member_id"], whole_site=True)
        assert r2["run_id"] != r["run_id"] and r2["joined"] is False
        await pool.execute("UPDATE runs SET status = 'cancelled', finished_at = now() WHERE id = $1", r2["run_id"])
        v = await fix_tools.verification(pool, await _fix(pool, sid))
        assert v["state"] == "failed" and "cancelled" in v["reason"]

        # a later whole-site check started elsewhere (Check the site now) takes over and verifies it
        _repair(world)
        r3 = await services.start_run(pool, sid, "coverage", {})
        assert (await fix_tools.verification(pool, await _fix(pool, sid)))["run"]["id"] == r3
        assert await _execute(pool, r3) == "completed"
        v = await fix_tools.verification(pool, await _fix(pool, sid))
        assert v["state"] == "verified" and v["run"]["id"] == r3
    _go(pg_pool, body)


def test_a_spot_check_under_way_is_not_joined_and_spot_checks_never_verify(pg_pool, world):
    from qc6 import fix_tools, services

    async def body(pool):
        ws, sid, f = await _setup(pool, world, "SpotBusy")
        spot = await services.start_run(pool, sid, "coverage", {"urls": [world.base + "/a"],
                                                               "spot": {"label": "one page", "source": "url"}})
        with pytest.raises(services.Busy) as e:
            await fix_tools.recheck(pool, f, ws["member_id"], whole_site=True)
        assert e.value.run_id == spot
        # an old-style spot recheck event of a sitemap fix is history, not a verification
        await pool.execute("INSERT INTO fix_events (fix_id, run_id, kind, detail) VALUES ($1, $2, 'recheck', '{\"pages\": 1}')",
                           f["id"], spot)
        _repair(world)
        assert await _execute(pool, spot) == "completed"
        f = await _fix(pool, sid)
        assert f["status"] == "open"                                       # a spot check never judges a sitemap fix
        assert (await fix_tools.verification(pool, f))["state"] == "not_started"
    _go(pg_pool, body)


def test_two_requests_at_once_start_one_check(pg_pool, world):
    from qc6 import fix_tools, services

    async def body(pool):
        ws, sid, f = await _setup(pool, world, "Race")
        n = await _runs(pool, sid)
        a, b = await asyncio.gather(fix_tools.recheck(pool, f, ws["member_id"], whole_site=True),
                                    fix_tools.recheck(pool, f, ws["member_id"], whole_site=True))
        assert a["run_id"] == b["run_id"] and sorted([a["joined"], b["joined"]]) == [False, True]
        assert await _runs(pool, sid) == n + 1
        # the same for two plain starts: one check, the other refused
        await pool.execute("UPDATE runs SET status = 'cancelled' WHERE id = $1", a["run_id"])
        res = await asyncio.gather(*(services.start_run(pool, sid, "coverage", {}) for _ in range(4)), return_exceptions=True)
        assert sum(isinstance(x, int) for x in res) == 1 and sum(isinstance(x, services.Busy) for x in res) == 3
    _go(pg_pool, body)


# ------------------------------------------------------------------------------------------------ over the API
def test_the_api_refuses_a_spot_check_and_reports_the_state(pg_pool, world):
    from fastapi.testclient import TestClient
    from qc6.api.app import app

    ws, sid, f = _go(pg_pool, lambda pool: _setup(pool, world, "ApiVerify"))
    hh = {**H, "X-QC-User": "apiverify@example.test"}
    with TestClient(app) as c:
        n = _go(pg_pool, lambda pool: _runs(pool, sid))
        r = c.post(f"/api/v2/fixes/{f['id']}/recheck", headers=hh)
        assert r.status_code == 409, r.text
        assert r.json()["needs"] == "site_check" and "whole site" in r.json()["detail"]
        assert _go(pg_pool, lambda pool: _runs(pool, sid)) == n

        d = c.get(f"/api/v2/fixes/{f['id']}", headers=hh).json()
        assert d["verification"]["scope"] == "site" and d["verification"]["state"] == "not_started"

        r = c.post(f"/api/v2/fixes/{f['id']}/recheck", json={"whole_site": True}, headers=hh)
        assert r.status_code == 201, r.text
        j = r.json()
        assert j["scope"] == "site" and j["joined"] is False and j["pages"] is None
        r2 = c.post(f"/api/v2/fixes/{f['id']}/recheck", json={"whole_site": True}, headers=hh).json()
        assert r2["run_id"] == j["run_id"] and r2["joined"] is True

        d = c.get(f"/api/v2/fixes/{f['id']}", headers=hh).json()
        assert d["verification"]["state"] == "running" and d["verification"]["run"]["id"] == j["run_id"]
        rech = [e for e in d["events"] if e["kind"] == "recheck"]
        assert len(rech) == 2 and all(e["run_id"] == j["run_id"] for e in rech)

        _repair(world)
        assert _go(pg_pool, lambda pool: _execute(pool, j["run_id"])) == "completed"
        d = c.get(f"/api/v2/fixes/{f['id']}", headers=hh).json()
        assert d["fix"]["status"] == "verified" and d["verification"]["state"] == "verified"
