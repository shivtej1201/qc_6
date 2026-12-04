"""Scheduled checks: a sitemap or a fixed list repeated on a timetable; the summary and / or an alert e-mailed when
something got worse; failures and a busy site handled; the Schedules API."""
import asyncio
import os
from datetime import datetime, timedelta, timezone

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from fixture_site import FixtureSite  # noqa: E402
from qc6.workers.runner import execute_run  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}


@pytest.fixture(scope="module")
def env(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("sched"))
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
        yield c, site, migrated
    site.srv.shutdown()


def _pool(dsn):
    import asyncpg
    from qc6.db.pool import _init
    return asyncpg.create_pool(dsn, min_size=1, max_size=3, init=_init)


def _later(hours=2):
    return datetime.now(timezone.utc) + timedelta(hours=hours)


async def _tick(pool, now):
    """One worker tick, then wait for any sitemap it started reading (the worker would see it on its next tick)."""
    from qc6 import jobs, schedules
    out = await schedules.tick(pool, now)
    for o in out:
        t = jobs._tasks.get(o.get("list"))
        if t:
            await t
    return out


async def _run_and_report(pool, rid):
    from qc6 import report_package
    await execute_run(pool, rid)
    await report_package.process_queue(pool)


def test_validation_and_describe():
    from qc6 import schedules as S
    assert S.describe("daily 06:30", "Asia/Kolkata") == "Every day at 06:30 (Asia/Kolkata)"
    assert S.describe("weekdays 07:15", "UTC") == "Monday to Friday at 07:15 (UTC)"
    assert S.describe("mondays 09:00", "UTC") == "Every Monday at 09:00 (UTC)"
    assert S.describe("every 6 hours", "UTC") == "Every 6 hours" and S.describe("every 1 hour", "UTC") == "Every hour"
    for bad, word in (({"schedule": "sometimes"}, "daily 06:30"), ({"schedule": "every 10 minutes"}, "once an hour"),
                      ({"timezone": "Mars/Base"}, "time zone"), ({"email": "maybe"}, "E-mail"),
                      ({"recipients": ["nope"]}, "Not an e-mail"), ({"recipients": [f"a{i}@x.test" for i in range(21)]}, "Up to 20"),
                      ({"alerts": {"score_drop": 500}}, "1 to 100"), ({"alerts": {"broken_up": "lots"}}, "whole number"),
                      ({"preset": "warp"}, "speeds")):
        with pytest.raises(S.ScheduleError) as e:
            S.validate(bad)
        assert word in str(e.value), (bad, e.value)
    ok = S.validate({"schedule": "Daily  06:30", "alerts": {"score_drop": 0, "new_problems": False}, "recipients": "a@x.test, b@x.test"})
    assert ok["schedule"] == "daily 06:30" and ok["recipients"] == ["a@x.test", "b@x.test"]
    assert ok["alerts"] == {"score_drop": 0, "new_problems": False, "broken_up": 10, "failed": True}
    # counted from the last firing, or from the last edit (turning it back on doesn't fire the missed ones)
    t0 = datetime(2026, 1, 5, 0, 0, tzinfo=timezone.utc)
    row = {"enabled": True, "schedule": "every 6 hours", "timezone": "UTC", "created_at": t0, "updated_at": t0, "last_fired_at": None}
    assert S.next_at(row) == t0 + timedelta(hours=6)
    assert S.next_at({**row, "last_fired_at": t0 + timedelta(hours=7)}) == t0 + timedelta(hours=13)
    assert S.next_at({**row, "updated_at": t0 + timedelta(days=3)}) == t0 + timedelta(days=3, hours=6)
    assert S.next_at({**row, "enabled": False}) is None


def test_scheduled_sitemap_summary_then_alert(env, monkeypatch):
    """Every check e-mails the summary; when the next check is worse, the e-mail leads with what got worse. The global
    'send after every check' switch is off: the schedule's own rule decides."""
    from smtp_sink import SmtpSink
    c, site, dsn = env
    monkeypatch.setenv("QC6_SECRET_KEY", "test-secret-key-for-mail")
    sink = SmtpSink()
    try:
        g = c.get("/api/v2/schedules").json()
        assert g["schedules"] == [] and g["mail"]["ready"] is False and g["can_edit"] and g["defaults"]["score_drop"] == 5
        form = {"enabled": False, "host": "127.0.0.1", "port": sink.port, "security": "none", "username": "qc-bot",
                "password": "s3cret!", "sender": "qc@example.test", "recipients": ["lead@example.test"], "attach_report": False}
        assert c.put("/api/v2/mail", json=form, headers=H).status_code == 200
        assert c.get("/api/v2/schedules").json()["mail"] == {"ready": True, "recipients": 1}

        bad = c.post("/api/v2/schedules", json={"sitemap_url": site.base + "/sitemap.xml", "schedule": "hourly"}, headers=H)
        assert bad.status_code == 400 and "daily 06:30" in bad.json()["detail"]
        assert c.post("/api/v2/schedules", json={"schedule": "daily 06:30"}, headers=H).status_code == 400
        r = c.post("/api/v2/schedules", json={"sitemap_url": site.base + "/sitemap.xml", "schedule": "every 6 hours",
                                              "timezone": "UTC", "email": "every", "recipients": ["qa@example.test"],
                                              "alerts": {"score_drop": 3, "broken_up": 5}}, headers=H)
        assert r.status_code == 200, r.text
        sid = r.json()["id"]
        s = c.get("/api/v2/schedules").json()["schedules"][0]
        assert s["when"] == "Every 6 hours" and s["host"] == "127.0.0.1" and s["source"] == "sitemap" and s["enabled"]
        assert s["next_at"] and s["last_run"] is None and s["alerts"]["broken_up"] == 5

        async def first():
            pool = await _pool(dsn)
            await pool.execute("UPDATE sites SET settings = settings || '{\"rate_rps\": 40}'::jsonb")
            assert await _tick(pool, datetime.now(timezone.utc)) == []            # not due yet
            t = _later(7)
            out = await _tick(pool, t)
            assert out[0]["schedule"] == sid and out[0]["started"] is False and out[0]["list"]
            assert await pool.fetchval("SELECT last_status FROM check_schedules WHERE id = $1", sid) == "reading"
            out = await _tick(pool, t + timedelta(minutes=1))                    # read: now it starts
            assert out[0]["started"] is True
            rid = out[0]["run_id"]
            opts = await pool.fetchval("SELECT options FROM runs WHERE id = $1", rid)
            assert opts["schedule_id"] == sid and opts["scheduled"] is True and "spot" not in opts
            assert await _tick(pool, t + timedelta(minutes=2)) == []             # fired once, not again
            await _run_and_report(pool, rid)
            await pool.close()
            return rid
        r1 = asyncio.run(first())
        assert len(sink.messages) == 1
        m = sink.messages[0]
        assert m["to"] == ["qa@example.test"]                                 # the schedule's own recipients
        assert m["msg"]["Subject"].startswith(f"[QC] 127.0.0.1 - check {r1}")
        text = m["msg"].get_body(preferencelist=("plain",)).get_content()
        assert "Scheduled check: " in text and "What got worse" not in text
        s = c.get("/api/v2/schedules").json()["schedules"][0]
        assert s["last_status"] == "completed" and "first check" in s["last_note"] and s["last_run"]["id"] == r1
        assert s["history"][0]["kind"] == "summary" and s["history"][0]["sent"] is True

        # the next check is worse: lower score, more broken pages
        async def second():
            pool = await _pool(dsn)
            out = await _tick(pool, _later(14))
            out = await _tick(pool, _later(14) + timedelta(minutes=1))
            rid = out[0]["run_id"]
            await execute_run(pool, rid)
            await pool.execute("UPDATE pages SET http_status = 404 WHERE run_id = $1 AND url IN "
                               "(SELECT url FROM pages WHERE run_id = $1 ORDER BY url LIMIT 8)", rid)
            await pool.execute("UPDATE score_snapshots SET score = (SELECT score FROM score_snapshots WHERE run_id = $2 LIMIT 1) - 7 "
                               "WHERE run_id = $1", rid, r1)
            from qc6 import report_package
            await report_package.process_queue(pool)
            await pool.close()
            return rid
        r2 = asyncio.run(second())
        assert len(sink.messages) == 2
        msg = sink.messages[1]["msg"]
        assert msg["Subject"].startswith("[QC alert] 127.0.0.1 - Health score fell from") and "more)" in msg["Subject"]
        text = msg.get_body(preferencelist=("plain",)).get_content()
        assert "What got worse since the previous check:" in text and "Broken pages went up" in text
        assert "What got worse" in msg.get_body(preferencelist=("html",)).get_content()
        s = c.get("/api/v2/schedules").json()["schedules"][0]
        assert s["last_status"] == "alerted" and "Health score fell" in s["last_note"] and s["last_run"]["id"] == r2
        assert s["history"][0]["kind"] == "alert" and len(s["history"][0]["reasons"]) >= 2

        # "only alerts": a check where nothing got worse sends nothing
        assert c.patch(f"/api/v2/schedules/{sid}", json={"email": "alerts"}, headers=H).status_code == 200

        async def third():
            pool = await _pool(dsn)
            await _tick(pool, _later(30))
            out = await _tick(pool, _later(30) + timedelta(minutes=1))
            rid = [o for o in out if o.get("run_id")][0]["run_id"]
            await execute_run(pool, rid)
            await pool.execute("UPDATE pages SET http_status = 200 WHERE run_id = $1", rid)
            await pool.execute("UPDATE score_snapshots SET score = 99 WHERE run_id = $1", rid)
            from qc6 import report_package
            await report_package.process_queue(pool)
            await pool.close()
        asyncio.run(third())
        assert len(sink.messages) == 2
        s = c.get("/api/v2/schedules").json()["schedules"][0]
        assert s["last_status"] == "completed" and "Nothing got worse since check" in s["last_note"]
    finally:
        sink.close()


def test_busy_site_failures_and_api(env, monkeypatch):
    from smtp_sink import SmtpSink
    c, site, dsn = env
    monkeypatch.setenv("QC6_SECRET_KEY", "test-secret-key-for-mail")
    sink = SmtpSink()
    try:
        form = {"enabled": False, "host": "127.0.0.1", "port": sink.port, "security": "none", "username": "qc-bot",
                "password": "s3cret!", "sender": "qc@example.test", "recipients": ["lead@example.test"], "attach_report": False}
        assert c.put("/api/v2/mail", json=form, headers=H).status_code == 200
        # a fixed list of pages, made from an earlier list
        lid = c.post("/api/v2/lists", json={"source": "single", "url": site.base + "/product/1"}, headers=H).json()["id"]
        r = c.post("/api/v2/schedules", json={"list_id": lid, "schedule": "daily 06:30", "timezone": "Asia/Kolkata"}, headers=H)
        assert r.status_code == 200, r.text
        fixed = r.json()["id"]
        assert c.post("/api/v2/schedules", json={"list_id": 999999, "schedule": "daily 06:30"}, headers=H).status_code == 404
        s = [x for x in c.get("/api/v2/schedules").json()["schedules"] if x["id"] == fixed][0]
        assert s["source"] == "list" and s["url_count"] == 1 and s["email"] == "alerts"
        assert s["when"] == "Every day at 06:30 (Asia/Kolkata)"

        async def busy():
            pool = await _pool(dsn)
            await pool.execute("UPDATE check_schedules SET enabled = false WHERE id <> $1", fixed)   # only this one now
            site_id = await pool.fetchval("SELECT site_id FROM check_schedules WHERE id = $1", fixed)
            other = await pool.fetchval("INSERT INTO runs (site_id, kind, status) VALUES ($1, 'coverage', 'queued') RETURNING id", site_id)
            out = await _tick(pool, _later(30))
            o = [x for x in out if x["schedule"] == fixed][0]
            assert o["started"] is False and o["note"] == "busy"
            row = await pool.fetchrow("SELECT * FROM check_schedules WHERE id = $1", fixed)
            assert row["last_status"] == "waiting" and str(other) in row["last_note"] and row["pending_list"]
            await pool.execute("UPDATE runs SET status = 'cancelled' WHERE id = $1", other)
            out = await _tick(pool, _later(30) + timedelta(minutes=1))           # the site is free: it starts
            o = [x for x in out if x["schedule"] == fixed][0]
            assert o["started"] is True
            opts = await pool.fetchval("SELECT options FROM runs WHERE id = $1", o["run_id"])
            assert opts["spot"]["count"] == 1 and opts["schedule_id"] == fixed     # a few pages: the site score isn't changed
            # the check stops with an error -> a failure alert
            from qc6 import schedules
            await pool.execute("UPDATE runs SET status = 'failed', error = 'boom' WHERE id = $1", o["run_id"])
            await schedules.on_failed(pool, o["run_id"], "RuntimeError: boom")
            await pool.close()
        asyncio.run(busy())
        assert len(sink.messages) == 1
        msg = sink.messages[0]["msg"]
        assert msg["Subject"].startswith("[QC alert] 127.0.0.1 - The scheduled check stopped with an error")
        assert sink.messages[0]["to"] == ["lead@example.test"]                  # no own recipients: the e-mail settings'
        s = [x for x in c.get("/api/v2/schedules").json()["schedules"] if x["id"] == fixed][0]
        assert s["last_status"] == "failed" and "boom" in s["last_note"] and s["history"][0]["kind"] == "failed"

        # a sitemap that can't be read -> failed, alert, tries again next time
        r = c.post("/api/v2/schedules", json={"sitemap_url": site.base + "/no-such-sitemap.xml", "schedule": "every 2 hours"}, headers=H)
        gone = r.json()["id"]

        async def broken():
            pool = await _pool(dsn)
            await pool.execute("UPDATE check_schedules SET enabled = false WHERE id <> $1", gone)
            await _tick(pool, _later(50))
            out = await _tick(pool, _later(50) + timedelta(minutes=1))
            o = [x for x in out if x["schedule"] == gone][0]
            assert o["started"] is False
            row = await pool.fetchrow("SELECT * FROM check_schedules WHERE id = $1", gone)
            assert row["last_status"] == "failed" and row["pending_list"] is None
            await pool.close()
        asyncio.run(broken())
        assert len(sink.messages) == 2 and "didn't start" in sink.messages[1]["msg"]["Subject"]

        # e-mail off: nothing, even for a failure
        assert c.patch(f"/api/v2/schedules/{gone}", json={"email": "off", "enabled": False}, headers=H).status_code == 200
        g = [x for x in c.get("/api/v2/schedules").json()["schedules"] if x["id"] == gone][0]
        assert g["enabled"] is False and g["next_at"] is None and g["email"] == "off"
        bad = c.patch(f"/api/v2/schedules/{gone}", json={"schedule": "never"}, headers=H)
        assert bad.status_code == 400
        assert c.patch("/api/v2/schedules/999999", json={"enabled": True}, headers=H).status_code == 404

        # Run now: a fixed list starts at once; a second Run now while it's on its way is refused
        rn = c.post(f"/api/v2/schedules/{fixed}/run", headers=H)
        assert rn.status_code == 200 and rn.json()["started"] is True, rn.text

        # viewers can look but not change
        async def viewer():
            pool = await _pool(dsn)
            ws = await pool.fetchval("SELECT workspace_id FROM check_schedules LIMIT 1")
            await pool.execute("INSERT INTO members (workspace_id, name, email, role) VALUES ($1, 'V', 'viewer@example.test', 'viewer') "
                               "ON CONFLICT DO NOTHING", ws)
            await pool.close()
        asyncio.run(viewer())
        V = {**H, "X-QC-User": "viewer@example.test"}
        assert c.get("/api/v2/schedules", headers=V).json()["can_edit"] is False
        assert c.post(f"/api/v2/schedules/{fixed}/run", headers=V).status_code == 403
        assert c.delete(f"/api/v2/schedules/{fixed}", headers=V).status_code == 403

        assert c.delete(f"/api/v2/schedules/{gone}", headers=H).status_code == 200
        assert c.delete(f"/api/v2/schedules/{gone}", headers=H).status_code == 404
        assert gone not in [x["id"] for x in c.get("/api/v2/schedules").json()["schedules"]]
    finally:
        sink.close()
