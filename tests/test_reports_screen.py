"""The Reports screen's list (GET /sites/{id}/reports): every check of the site, newest first, with which reports it can
give and the state of its stored report package. The 'can' flags must agree with what the download endpoints answer."""
import asyncio
import io
import os
import time
import zipfile

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from fixture_site import FixtureSite  # noqa: E402
from qc6.workers.runner import execute_run  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}


def _pool(dsn):
    import asyncpg
    from qc6.db.pool import _init
    return asyncpg.create_pool(dsn, min_size=1, max_size=3, init=_init)


def _ready_list(c, lid):
    for _ in range(100):
        j = c.get(f"/api/v2/lists/{lid}").json()
        if j["status"] != "extracting":
            return j
        time.sleep(0.1)
    raise AssertionError("list never finished")


@pytest.fixture(scope="module")
def env(migrated, tmp_path_factory):
    """A site with three checks: a finished whole-site check (with its report package), a finished spot check, and a
    queued one."""
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("reports_screen"))
    site = FixtureSite()
    import asyncpg

    async def wipe():
        c = await asyncpg.connect(migrated)
        await c.execute("TRUNCATE workspaces CASCADE")
        await c.close()
    asyncio.run(wipe())
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    with TestClient(app) as c:
        whole = _ready_list(c, c.post("/api/v2/lists", json={"source": "sitemap", "url": site.base + "/sitemap.xml"}, headers=H).json()["id"])
        full = c.post(f"/api/v2/lists/{whole['id']}/start", json={}, headers=H).json()["run_id"]

        async def run(rid, package=True):
            from qc6 import report_package
            pool = await _pool(migrated)
            await pool.execute("UPDATE sites SET settings = settings || '{\"rate_rps\": 40}'::jsonb")
            await execute_run(pool, rid)
            if package:
                await report_package.process_queue(pool)            # the worker's report loop
            await pool.close()
        asyncio.run(run(full))
        one = c.post("/api/v2/lists", json={"source": "single", "url": site.base + "/product/3"}, headers=H).json()
        spot = c.post(f"/api/v2/lists/{one['id']}/start", json={}, headers=H).json()["run_id"]
        asyncio.run(run(spot))
        two = c.post("/api/v2/lists", json={"source": "single", "url": site.base + "/product/4"}, headers=H).json()
        queued = c.post(f"/api/v2/lists/{two['id']}/start", json={}, headers=H).json()["run_id"]
        yield c, migrated, whole["site_id"], {"full": full, "spot": spot, "queued": queued}
    site.srv.shutdown()


def _checks(c, sid):
    r = c.get(f"/api/v2/sites/{sid}/reports")
    assert r.status_code == 200, r.text
    return {x["id"]: x for x in r.json()["checks"]}, [x["id"] for x in r.json()["checks"]]


def test_every_check_newest_first_with_what_it_can_give(env):
    c, _, sid, ids = env
    by, order = _checks(c, sid)
    assert order == [ids["queued"], ids["spot"], ids["full"]]
    full, spot, queued = by[ids["full"]], by[ids["spot"]], by[ids["queued"]]
    assert full["status"] == "completed" and full["pages"] == 90 and full["spot"] is None and full["score"] is not None
    assert full["can"] == {"summary": True, "page_reports": True, "package": True, "components": False,
                            "content": True}   # content report (#218): the check has its content analysis
    assert spot["spot"] and spot["can"] == {"summary": False, "page_reports": True, "package": True, "components": False,
                                             "content": True}
    assert queued["status"] == "queued" and queued["can"] == {"summary": False, "page_reports": False, "package": False, "components": False,
                                                                "content": False}
    assert queued["package"] is None and queued["package_pending"] is None

    pkg = full["package"]
    assert pkg["status"] == "ready" and pkg["size_bytes"] > 0 and pkg["files"] > 0 and full["package_pending"] is None
    z = c.get(pkg["download"])                                  # the listed link is the stored ZIP itself
    assert z.status_code == 200 and zipfile.ZipFile(io.BytesIO(z.content)).namelist()


def test_can_flags_agree_with_the_download_endpoints(env):
    c, _, sid, ids = env
    by, _ = _checks(c, sid)
    for rid, x in by.items():
        html = c.get(f"/api/v2/sites/{sid}/report.html?run={rid}")
        assert (html.status_code == 200) == x["can"]["summary"], (rid, html.status_code)
        csv = c.get(f"/api/v2/sites/{sid}/export.csv?run={rid}")
        assert (csv.status_code == 200) == x["can"]["page_reports"], (rid, csv.status_code)
    # a package can be (re)built exactly when the list says so: the queued check is refused
    assert c.post(f"/api/v2/runs/{ids['queued']}/reports", headers=H).status_code == 409


def test_rebuild_shows_as_pending_and_a_failed_package_shows_its_error(env):
    c, dsn, sid, ids = env
    assert c.post(f"/api/v2/runs/{ids['full']}/reports", headers=H).status_code == 202
    by, _ = _checks(c, sid)
    assert by[ids["full"]]["package_pending"] == "queued"
    assert by[ids["full"]]["package"]["status"] == "ready"     # the stored one stays downloadable while the new one builds

    async def fail():
        pool = await _pool(dsn)
        await pool.execute("UPDATE reports SET status = 'failed', error = 'Disk full' WHERE run_id = $1", ids["spot"])
        await pool.close()
    asyncio.run(fail())
    by, _ = _checks(c, sid)
    spot = by[ids["spot"]]["package"]
    assert spot["status"] == "failed" and spot["error"] == "Disk full" and spot["download"] is None


def test_unknown_site_is_not_found(env):
    c, *_ = env
    assert c.get("/api/v2/sites/999999/reports").status_code == 404


def test_after_a_rebuild_the_newest_stored_package_is_listed(env):
    c, dsn, sid, ids = env
    by, _ = _checks(c, sid)
    old = by[ids["full"]]["package"]["id"]
    if not by[ids["full"]]["package_pending"]:
        assert c.post(f"/api/v2/runs/{ids['full']}/reports", headers=H).status_code == 202

    async def build():
        from qc6 import report_package
        pool = await _pool(dsn)
        await report_package.process_queue(pool)
        rows = await pool.fetch("SELECT id, status FROM reports WHERE run_id = $1 ORDER BY id", ids["full"])
        await pool.close()
        return [dict(r) for r in rows]
    rows = asyncio.run(build())
    newest_ready = max(r["id"] for r in rows if r["status"] == "ready")
    assert [r["status"] for r in rows if r["id"] == old] == ["replaced"]   # one stored package per check at a time
    assert newest_ready > old, rows
    by, _ = _checks(c, sid)
    assert by[ids["full"]]["package"]["id"] == newest_ready and by[ids["full"]]["package_pending"] is None
    assert c.get(by[ids["full"]]["package"]["download"]).status_code == 200


@pytest.mark.parametrize("state", ["completed", "cancelled", "paused", "failed", "running", "queued"])
def test_every_end_state_and_unfinished_checks_agree_with_the_endpoints(env, state):
    """The four end states a check can finish in (completed, cancelled, paused, failed) and the unfinished ones: the
    list's flags, the summary and page-report downloads and the package build all give the same answer. Only a
    completed check gives the summary and page reports; any end state can have a package; unfinished ones nothing."""
    c, dsn, sid, ids = env
    rid = ids["full"]

    async def set_status(s):
        pool = await _pool(dsn)
        await pool.execute("UPDATE runs SET status = $2 WHERE id = $1", rid, s)
        await pool.close()
    asyncio.run(set_status(state))
    try:
        by, _ = _checks(c, sid)
        x = by[rid]
        assert x["status"] == state
        assert x["can"] == {"summary": state == "completed", "page_reports": state == "completed",
                            "package": state in ("completed", "cancelled", "paused", "failed"),
                            "components": False,      # no component results in these checks (WI-6)
                            # content report (#218): any end state, once the check has its content analysis
                            "content": state in ("completed", "cancelled", "paused", "failed")}, x
        assert (c.get(f"/api/v2/sites/{sid}/report.html?run={rid}").status_code == 200) == x["can"]["summary"]
        assert (c.get(f"/api/v2/sites/{sid}/export.csv?run={rid}").status_code == 200) == x["can"]["page_reports"]
        assert x["package"] is not None and x["package"]["download"]   # the stored package stays listed and downloadable
        assert c.get(x["package"]["download"]).status_code == 200
        build = c.post(f"/api/v2/runs/{rid}/reports", headers=H).status_code
        assert build == (202 if x["can"]["package"] else 409), (state, build)
    finally:
        asyncio.run(set_status("completed"))
        from qc6 import report_package

        async def settle():                                   # leave one ready package, as the other tests expect
            pool = await _pool(dsn)
            await report_package.process_queue(pool)
            await pool.close()
        asyncio.run(settle())


def test_other_workspaces_cannot_see_the_list_or_download_and_viewers_cannot_build(env):
    """Same boundary as the download endpoints: the site and its packages belong to one workspace; a viewer there can
    read the list and download, but not (re)build."""
    c, dsn, sid, ids = env
    from qc6 import services

    async def seed():
        pool = await _pool(dsn)
        ws = await pool.fetchval("SELECT workspace_id FROM sites WHERE id = $1", sid)
        if not await pool.fetchval("SELECT 1 FROM members WHERE email = 'viewer@reports.test'"):
            await services.add_member(pool, ws, "viewer@reports.test", "Vee", "viewer")
        if not await pool.fetchval("SELECT 1 FROM members WHERE email = 'owner@elsewhere.test'"):
            await services.create_workspace(pool, "Elsewhere", "owner@elsewhere.test", "Else")
        await pool.close()
    asyncio.run(seed())
    by, _ = _checks(c, sid)
    dl = by[ids["full"]]["package"]["download"]
    stranger = {**H, "X-QC-User": "owner@elsewhere.test"}
    assert c.get(f"/api/v2/sites/{sid}/reports", headers=stranger).status_code == 404
    assert c.get(dl, headers=stranger).status_code == 404
    assert c.get(f"/api/v2/runs/{ids['full']}/report.zip", headers=stranger).status_code == 404
    assert c.post(f"/api/v2/runs/{ids['full']}/reports", headers=stranger).status_code == 404
    viewer = {**H, "X-QC-User": "viewer@reports.test"}
    assert c.get(f"/api/v2/sites/{sid}/reports", headers=viewer).status_code == 200
    assert c.get(dl, headers=viewer).status_code == 200
    assert c.post(f"/api/v2/runs/{ids['full']}/reports", headers=viewer).status_code == 403
