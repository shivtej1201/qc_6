"""Phase 3.5 Report Centre: the Excel and PDF reports of a check built in the worker's report loop, recorded in the
existing `reports` table and kept beside the report ZIP. The package and every download endpoint keep working."""
import asyncio
import re
import io
import os
import time
import zipfile

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from fixture_site import FixtureSite  # noqa: E402
from qc6.workers.runner import execute_run  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}
EXCEL = ("management", "full_audit", "one_sheet", "non_domain", "seo_workbook")


def _pool(dsn):
    import asyncpg
    from qc6.db.pool import _init
    return asyncpg.create_pool(dsn, min_size=1, max_size=3, init=_init)


def _sql(dsn, q, *args, fetch=False):
    async def go():
        pool = await _pool(dsn)
        try:
            return await (pool.fetch(q, *args) if fetch else pool.execute(q, *args))
        finally:
            await pool.close()
    return asyncio.run(go())


def _work(dsn):
    """The worker's report loop, run inline until the queue is empty."""
    async def go():
        from qc6 import report_package
        pool = await _pool(dsn)
        try:
            return await report_package.process_queue(pool)
        finally:
            await pool.close()
    return asyncio.run(go())


def _ready_list(c, lid):
    for _ in range(100):
        j = c.get(f"/api/v2/lists/{lid}").json()
        if j["status"] != "extracting":
            return j
        time.sleep(0.1)
    raise AssertionError("list never finished")


@pytest.fixture(scope="module")
def env(migrated, tmp_path_factory):
    """A site with a finished whole-site check (with its package), a finished spot check and a queued check."""
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("report_centre"))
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

        async def run(rid):
            from qc6 import report_package
            pool = await _pool(migrated)
            await pool.execute("UPDATE sites SET settings = settings || '{\"rate_rps\": 40}'::jsonb")
            await execute_run(pool, rid)
            await report_package.process_queue(pool)
            await pool.close()
        asyncio.run(run(full))
        one = c.post("/api/v2/lists", json={"source": "single", "url": site.base + "/product/3"}, headers=H).json()
        spot = c.post(f"/api/v2/lists/{one['id']}/start", json={}, headers=H).json()["run_id"]
        asyncio.run(run(spot))
        two = c.post("/api/v2/lists", json={"source": "single", "url": site.base + "/product/4"}, headers=H).json()
        queued = c.post(f"/api/v2/lists/{two['id']}/start", json={}, headers=H).json()["run_id"]
        yield c, migrated, whole["site_id"], {"full": full, "spot": spot, "queued": queued}
    site.srv.shutdown()


def _jobs(c, rid, kind=None):
    r = c.get(f"/api/v2/runs/{rid}/reports")
    assert r.status_code == 200, r.text
    return [x for x in r.json()["reports"] if kind is None or x["kind"] == kind]


def _build(c, rid, kind):
    r = c.post(f"/api/v2/runs/{rid}/reports", json={"kind": kind}, headers=H)
    assert r.status_code == 202, r.text
    return r.json()


def test_every_excel_report_is_built_in_the_background_and_kept(env):
    import openpyxl
    c, dsn, sid, ids = env
    rid = ids["full"]
    asked = {k: _build(c, rid, k) for k in EXCEL}
    for k, j in asked.items():
        assert j == {"building": True, "id": j["id"], "kind": k}
        # asking again while it waits gives the same job, not a second one
        assert _build(c, rid, k)["id"] == j["id"]
        (job,) = _jobs(c, rid, k)
        assert job["status"] == "queued" and job["download"] is None and job["label"]
    assert _work(dsn) == len(EXCEL)
    for k in EXCEL:
        (job,) = _jobs(c, rid, k)
        assert job["status"] == "ready", job
        assert job["size_bytes"] > 0 and job["files"] == 1 and job["seconds"] is not None and job["error"] is None
        # the report, the site, the check and when it ran, in the site's time zone (qc6.report_centre.file_name)
        assert re.fullmatch(rf"qc-[a-z-]+-127\.0\.0\.1-check-{rid}-\d{{4}}-\d\d-\d\d-\d{{4}}-[A-Z]{{2,5}}\.xlsx",
                            job["file_name"]), job["file_name"]
        d = c.get(job["download"])
        assert d.status_code == 200
        assert d.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        assert d.headers["x-content-type-options"] == "nosniff" and "no-store" in d.headers["cache-control"]
        assert job["file_name"] in d.headers["content-disposition"]
        wb = openpyxl.load_workbook(io.BytesIO(d.content), read_only=True)
        assert wb.sheetnames
        # the same report as the endpoint that makes it on request: same sheets in the same order
        direct = {"management": f"/api/v2/sites/{sid}/export.report.xlsx?run={rid}",
                  "full_audit": f"/api/v2/sites/{sid}/export.workbook.xlsx?run={rid}",
                  "one_sheet": f"/api/v2/sites/{sid}/export.xlsx?run={rid}",
                  "non_domain": f"/api/v2/runs/{rid}/non-domain.xlsx",
                  "seo_workbook": f"/api/v2/runs/{rid}/seo/report.xlsx"}[k]
        r = c.get(direct)
        assert r.status_code == 200
        assert openpyxl.load_workbook(io.BytesIO(r.content), read_only=True).sheetnames == wb.sheetnames
    # the download counter and the audit log
    (rows,) = [_sql(dsn, "SELECT downloads FROM reports WHERE id = $1", asked["management"]["id"], fetch=True)]
    assert rows[0]["downloads"] == 1
    logged = _sql(dsn, "SELECT detail FROM audit_log WHERE action = 'report.build' AND target = $1", f"run:{rid}", fetch=True)
    assert {r["detail"].get("kind") for r in logged} >= set(EXCEL)


def test_summary_pdf_is_built_or_says_chromium_is_missing(env):
    c, dsn, _, ids = env
    _build(c, ids["full"], "summary_pdf")
    _work(dsn)
    (job,) = _jobs(c, ids["full"], "summary_pdf")
    if job["status"] == "failed":                       # a server without Chromium: said plainly, nothing offered
        assert "Chromium" in job["error"] and job["download"] is None
        return
    assert job["status"] == "ready"
    d = c.get(job["download"])
    assert d.status_code == 200 and d.headers["content-type"] == "application/pdf" and d.content.startswith(b"%PDF")


def test_rebuild_keeps_the_old_copy_until_the_new_one_is_ready_then_replaces_it(env):
    c, dsn, _, ids = env
    rid = ids["full"]
    first = _jobs(c, rid, "management")
    if not first or first[0]["status"] != "ready":
        _build(c, rid, "management")
        _work(dsn)
        first = _jobs(c, rid, "management")
    old = first[0]
    old_path = _sql(dsn, "SELECT path FROM reports WHERE id = $1", old["id"], fetch=True)[0]["path"]
    assert os.path.isfile(old_path)
    new = _build(c, rid, "management")
    assert new["id"] != old["id"]
    jobs = {j["id"]: j for j in _jobs(c, rid, "management")}
    assert jobs[old["id"]]["status"] == "ready" and c.get(jobs[old["id"]]["download"]).status_code == 200
    _work(dsn)
    jobs = {j["id"]: j for j in _jobs(c, rid, "management")}
    assert jobs[new["id"]]["status"] == "ready"
    assert jobs[old["id"]]["status"] == "replaced" and jobs[old["id"]]["download"] is None
    assert not os.path.exists(old_path)                                    # the replaced file is removed
    assert c.get(f"/api/v2/reports/{old['id']}/download").status_code == 404


def test_a_failed_build_is_recorded_leaves_no_file_and_can_be_retried(env, monkeypatch):
    from qc6 import report_centre
    c, dsn, _, ids = env
    rid = ids["full"]

    async def broken(pool, site, run_id, path):
        with open(path, "wb") as f:
            f.write(b"half a file")
        raise OSError("No space left on device")
    monkeypatch.setitem(report_centre.BUILDERS, "non_domain", broken)
    before = {j["id"] for j in _jobs(c, rid, "non_domain")}
    j = _build(c, rid, "non_domain")
    _work(dsn)
    (job,) = [x for x in _jobs(c, rid, "non_domain") if x["id"] == j["id"]]
    assert job["status"] == "failed" and "No space left on device" in job["error"] and job["download"] is None
    folder = os.path.dirname(report_centre.file_path(rid, j["id"], "non_domain"))
    assert not [f for f in os.listdir(folder) if f.startswith(f"report-{j['id']}-")]      # no partial file left
    # an earlier ready copy (if any) is still there and downloadable
    for x in _jobs(c, rid, "non_domain"):
        if x["id"] in before and x["status"] == "ready":
            assert c.get(x["download"]).status_code == 200
    monkeypatch.undo()
    again = _build(c, rid, "non_domain")                                    # Try again: a new job
    assert again["id"] != j["id"]
    _work(dsn)
    (ok,) = [x for x in _jobs(c, rid, "non_domain") if x["id"] == again["id"]]
    assert ok["status"] == "ready"


def test_what_each_check_can_give_is_enforced(env):
    c, _, _, ids = env
    r = c.post(f"/api/v2/runs/{ids['full']}/reports", json={"kind": "everything"}, headers=H)
    assert r.status_code == 400 and "management" in r.json()["detail"]
    r = c.post(f"/api/v2/runs/{ids['spot']}/reports", json={"kind": "summary_pdf"}, headers=H)
    assert r.status_code == 409 and "Spot checks" in r.json()["detail"]
    assert c.post(f"/api/v2/runs/{ids['spot']}/reports", json={"kind": "one_sheet"}, headers=H).status_code == 202
    for k in ("management", "summary_pdf", "seo_workbook"):
        assert c.post(f"/api/v2/runs/{ids['queued']}/reports", json={"kind": k}, headers=H).status_code == 409
    assert c.post(f"/api/v2/runs/{ids['queued']}/reports", headers=H).status_code == 409        # the package, as before
    assert c.post("/api/v2/runs/999999/reports", json={"kind": "management"}, headers=H).status_code == 404


def test_the_package_and_the_reports_screen_are_unchanged(env):
    c, dsn, sid, ids = env
    rid = ids["full"]
    assert c.post(f"/api/v2/runs/{rid}/reports", headers=H).json() == {"building": True}      # no body: the package
    _work(dsn)
    pk = _jobs(c, rid, "package")
    assert pk[0]["status"] == "ready" and pk[0]["label"] == "Complete report (ZIP)"
    z = c.get(f"/api/v2/runs/{rid}/report.zip")
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
    assert zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    checks = {x["id"]: x for x in c.get(f"/api/v2/sites/{sid}/reports").json()["checks"]}
    assert checks[rid]["package"]["kind"] == "package"          # the screen's package is never an Excel report
    assert checks[rid]["package"]["file_name"].endswith(".zip")


def test_downloads_stay_inside_the_check_and_the_workspace(env):
    from qc6 import services
    c, dsn, sid, ids = env
    rid = ids["full"]
    ready = next(j for j in _jobs(c, rid) if j["kind"] != "package" and j["status"] == "ready")
    keep = _sql(dsn, "SELECT path FROM reports WHERE id = $1", ready["id"], fetch=True)[0]["path"]
    try:
        _sql(dsn, "UPDATE reports SET path = '/etc/hostname' WHERE id = $1", ready["id"])
        assert c.get(ready["download"]).status_code == 404                   # a path outside the check is refused
    finally:
        _sql(dsn, "UPDATE reports SET path = $2 WHERE id = $1", ready["id"], keep)
    assert c.get(ready["download"]).status_code == 200

    async def seed():
        pool = await _pool(dsn)
        ws = await pool.fetchval("SELECT workspace_id FROM sites WHERE id = $1", sid)
        if not await pool.fetchval("SELECT 1 FROM members WHERE email = 'viewer@centre.test'"):
            await services.add_member(pool, ws, "viewer@centre.test", "Vee", "viewer")
        if not await pool.fetchval("SELECT 1 FROM members WHERE email = 'owner@other.test'"):
            await services.create_workspace(pool, "Other", "owner@other.test", "Oth")
        await pool.close()
    asyncio.run(seed())
    stranger = {**H, "X-QC-User": "owner@other.test"}
    assert c.get(ready["download"], headers=stranger).status_code == 404
    assert c.get(f"/api/v2/runs/{rid}/reports", headers=stranger).status_code == 404
    assert c.post(f"/api/v2/runs/{rid}/reports", json={"kind": "management"}, headers=stranger).status_code == 404
    viewer = {**H, "X-QC-User": "viewer@centre.test"}
    assert c.get(ready["download"], headers=viewer).status_code == 200
    assert c.post(f"/api/v2/runs/{rid}/reports", json={"kind": "management"}, headers=viewer).status_code == 403


def test_kept_reports_survive_retention_and_a_stopped_worker_job_is_requeued(env):
    from qc6 import report_centre, report_package, retention
    c, dsn, _, ids = env
    rid = ids["full"]
    ready = next(j for j in _jobs(c, rid) if j["kind"] != "package" and j["status"] == "ready")
    path = _sql(dsn, "SELECT path FROM reports WHERE id = $1", ready["id"], fetch=True)[0]["path"]
    assert report_centre.inside_run(path, rid)
    retention.free_run(rid)                                     # an old check's working data goes; its reports stay
    assert os.path.isfile(path)

    async def stale():
        pool = await _pool(dsn)
        try:
            jid = await report_centre.enqueue(pool, rid, dict(await pool.fetchrow(
                "SELECT * FROM sites WHERE id = (SELECT site_id FROM runs WHERE id = $1)", rid)), "one_sheet")
            await pool.execute("UPDATE reports SET status = 'building', claimed_by = 'gone-worker' WHERE id = $1", jid)
            await report_package.recover(pool)
            return jid, await pool.fetchval("SELECT status FROM reports WHERE id = $1", jid)
        finally:
            await pool.close()
    jid, st = asyncio.run(stale())
    assert st == "queued"
    _work(dsn)
    (job,) = [j for j in _jobs(c, rid, "one_sheet") if j["id"] == jid]
    # the crawl data was removed above, so this check can no longer make the one-sheet report: it says so
    assert job["status"] in ("ready", "failed")
    if job["status"] == "failed":
        assert job["error"]
