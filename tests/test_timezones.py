"""One time zone setting for the whole install (QC6_TIMEZONE, default Asia/Kolkata).

It is what a new site and a new schedule start from, and what is used where a site's or schedule's own zone is
missing or unknown: next scheduled time, the browser's clock during a visit or journey, the times on Ops tickets.
A site's or schedule's own valid zone still wins.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

import pytest

from qc6 import timezones      # reads no settings; the rest is imported inside the tests (other test files set QC6_*
                               # before qc6.settings is first read)

UTC = timezone.utc


@pytest.fixture()
def london(monkeypatch):
    monkeypatch.setenv("QC6_TIMEZONE", "Europe/London")
    return "Europe/London"


def test_the_default_is_asia_kolkata_and_qc6_timezone_replaces_it(monkeypatch):
    monkeypatch.delenv("QC6_TIMEZONE", raising=False)
    assert timezones.install_default() == "Asia/Kolkata"
    monkeypatch.setenv("QC6_TIMEZONE", "  ")
    assert timezones.install_default() == "Asia/Kolkata"
    monkeypatch.setenv("QC6_TIMEZONE", "America/New_York")
    assert timezones.install_default() == "America/New_York"
    monkeypatch.setenv("QC6_TIMEZONE", "UTC")
    assert timezones.install_default() == "UTC"


def test_an_unknown_qc6_timezone_falls_back_and_is_logged_once(monkeypatch, caplog):
    monkeypatch.setenv("QC6_TIMEZONE", "Mars/Olympus_Mons")
    monkeypatch.setattr(timezones, "_warned", set())
    with caplog.at_level(logging.WARNING, logger="qc6.timezones"):
        assert timezones.install_default() == "Asia/Kolkata"
        assert timezones.install_default() == "Asia/Kolkata"
    said = [r for r in caplog.records if "QC6_TIMEZONE" in r.getMessage()]
    assert len(said) == 1 and "Mars/Olympus_Mons" in said[0].getMessage()
    for bad in ("../../etc/passwd", "", None, 5, "x" * 200):
        assert not timezones.valid(bad)


def test_a_sites_own_zone_wins_and_a_missing_or_unknown_one_uses_the_install_default(london):
    assert timezones.of_site({"settings": {"timezone": "Asia/Tokyo"}}) == "Asia/Tokyo"
    assert timezones.of_site({"settings": {"timezone": "Nowhere/Town"}}) == london
    assert timezones.of_site({"settings": {}}) == london
    assert timezones.of_site({"settings": None}) == london
    assert timezones.of_site({}) == london
    assert timezones.of_site(None) == london


def test_schedules_run_at_the_install_zone_when_none_is_given(london):
    from qc6 import scheduler
    last = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)                       # winter: London = UTC
    assert scheduler.next_due(scheduler.parse("daily 06:30"), last) == datetime(2027, 1, 11, 6, 30, tzinfo=UTC)
    summer = datetime(2027, 7, 10, 12, 0, tzinfo=UTC)                     # summer: London = UTC+1
    assert scheduler.next_due(scheduler.parse("daily 06:30"), summer) == datetime(2027, 7, 11, 5, 30, tzinfo=UTC)
    # a schedule's own zone still wins; an unknown stored one no longer stops the schedule
    assert scheduler.next_due(scheduler.parse("daily 06:30"), last, "Asia/Kolkata") == \
        datetime(2027, 1, 11, 1, 0, tzinfo=UTC)
    assert scheduler.next_due(scheduler.parse("daily 06:30"), last, "Nowhere/Town") == \
        datetime(2027, 1, 11, 6, 30, tzinfo=UTC)
    assert scheduler.next_due(scheduler.parse("every 6 hours"), last) == last + timedelta(hours=6)


def test_a_new_schedule_without_a_zone_takes_the_install_zone(london):
    from qc6 import schedules
    assert schedules.validate({"timezone": ""})["timezone"] == london
    assert schedules.validate({"timezone": "Asia/Tokyo"})["timezone"] == "Asia/Tokyo"
    with pytest.raises(schedules.ScheduleError, match="Unknown time zone"):
        schedules.validate({"timezone": "Nowhere/Town"})


def test_ops_tickets_show_times_in_the_sites_zone(london):
    """ticket() writes its times with _when(ts, timezones.of_site(site))."""
    import inspect

    from qc6 import ops_ticket
    assert "tz = timezones.of_site(site)" in inspect.getsource(ops_ticket.ticket)
    at = datetime(2027, 7, 1, 9, 0, tzinfo=UTC)
    assert ops_ticket._when(at, timezones.of_site({"settings": {}})) == "01 Jul 2027 10:00 BST"
    assert ops_ticket._when(at, timezones.of_site({"settings": {"timezone": "Asia/Kolkata"}})) == "01 Jul 2027 14:30 IST"


class _Stop(Exception):
    pass


class _Browser:
    """Records what a visit or journey asks the browser for, then stops it."""
    def __init__(self):
        self.kw = None

    async def new_context(self, **kw):
        self.kw = kw
        raise _Stop()


def test_the_browser_clock_uses_the_sites_zone_or_the_install_zone(london, tmp_path):
    from qc6.workers import journey as J
    from qc6.workers import visit as V

    def visit_zone(site):
        b = _Browser()
        v = V.Visitor(b, site, None, "desktop", 1, str(tmp_path))
        with pytest.raises(_Stop):
            asyncio.run(v._new_context())
        return b.kw["timezone_id"]

    def journey_zone(site):
        b = _Browser()
        r = J.JourneyRunner(b, site, str(tmp_path))
        with pytest.raises(_Stop):
            asyncio.run(r.run({"name": "j", "device": "desktop", "steps": []}))
        return b.kw["timezone_id"]
    for zone in (visit_zone, journey_zone):
        assert zone({"settings": {}}) == london
        assert zone({"settings": {"timezone": "Asia/Tokyo"}}) == "Asia/Tokyo"
        assert zone({"settings": {"timezone": "Nowhere/Town"}}) == london


def test_a_new_site_starts_with_the_install_zone(migrated, monkeypatch):
    import asyncpg
    from qc6 import services
    from qc6.db.pool import _init

    async def go():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=2, init=_init)
        try:
            ws = await services.create_workspace(pool, "Zone Co", "zone-owner@example.test", "Zone Owner")
            monkeypatch.setenv("QC6_TIMEZONE", "Europe/Paris")
            a = await services.create_site(pool, ws["workspace_id"], "Paris", "https://paris-zone.example.test")
            monkeypatch.delenv("QC6_TIMEZONE")
            b = await services.create_site(pool, ws["workspace_id"], "Default", "https://default-zone.example.test")
            c = await services.create_site(pool, ws["workspace_id"], "Own", "https://own-zone.example.test",
                                           {"timezone": "Asia/Tokyo"})
            return [(await pool.fetchval("SELECT settings->>'timezone' FROM sites WHERE id = $1", i)) for i in (a, b, c)]
        finally:
            await pool.close()
    assert asyncio.run(go()) == ["Europe/Paris", "Asia/Kolkata", "Asia/Tokyo"]
