"""Report times in the site's time zone (qc6.timezones), named beside them.

PDF and e-mail text: '22 Dec 2026, 21:45 IST'. Excel: date cells in that zone, the zone's name in the cell format
and in the titles ('Check started (Asia/Tokyo)'). Where no site zone was set, everything stays in UTC as before, so a
time and the zone named beside it always agree. The zone follows the work into the report cache's thread and into
a child process. CSV files keep UTC text.
"""
import asyncio
import io
import os
import time
from datetime import datetime, timezone

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import timezones  # noqa: E402

UTC = timezone.utc
H = {"X-QC-Requested-With": "qc6"}
ZONE = "Asia/Tokyo"                                  # UTC+9 all year: no summer time to think about


def test_without_a_site_zone_reports_stay_in_utc():
    from qc6 import pdf_style, sheet_dates
    assert timezones.report_zone() == "UTC"
    assert pdf_style.when("2026-12-16T09:05:00+00:00") == "16 Dec 2026, 09:05 UTC"
    assert sheet_dates.to_excel("2026-12-16T09:05:00Z") == datetime(2026, 12, 16, 9, 5)
    assert sheet_dates.date_format() == sheet_dates.DATE_FORMAT


def test_in_a_site_zone_times_are_converted_and_the_zone_is_named():
    from qc6 import pdf_style, sheet_dates
    with timezones.reporting({"settings": {"timezone": "Asia/Kolkata"}}):
        assert pdf_style.when("2026-12-16T09:05:00+00:00") == "16 Dec 2026, 14:35 IST"
        assert pdf_style.when(datetime(2026, 12, 16, 9, 5)) == "16 Dec 2026, 14:35 IST"    # naive = UTC
        assert sheet_dates.to_excel("2026-12-16T09:05:00Z") == datetime(2026, 12, 16, 14, 35)
        assert sheet_dates.date_format() == 'dd mmm yyyy hh:mm "Asia/Kolkata"'
    with timezones.reporting("Europe/London"):
        assert pdf_style.when("2026-07-16T09:05:00+00:00") == "16 Jul 2026, 10:05 BST"
        assert pdf_style.when("2026-12-16T09:05:00+00:00") == "16 Dec 2026, 09:05 GMT"
    with timezones.reporting("Asia/Dubai"):                   # no letters for this zone: its offset
        assert pdf_style.when("2026-07-16T09:05:00+00:00") == "16 Jul 2026, 13:05 UTC+04:00"
    with timezones.reporting("America/St_Johns"):
        assert pdf_style.when("2026-12-16T09:05:00+00:00") == "16 Dec 2026, 05:35 NST"
    assert timezones.report_zone() == "UTC"                    # the block ends: back to UTC


def test_a_site_without_a_zone_of_its_own_reports_in_the_install_zone(monkeypatch):
    monkeypatch.setenv("QC6_TIMEZONE", "Europe/Paris")
    with timezones.reporting({"settings": {}}):
        assert timezones.report_zone() == "Europe/Paris"


def test_the_report_cache_keeps_one_copy_per_zone_and_builds_it_in_that_zone(tmp_path):
    from qc6 import report_cache
    f = tmp_path / "crawl.sqlite"
    f.write_bytes(b"x" * 10)
    calls = []

    def compute():
        calls.append(timezones.report_zone())
        return timezones.report_zone()

    async def get():
        return await report_cache.cached("tz-test", [str(f)], ["same"], compute)
    report_cache.clear()
    with timezones.reporting(ZONE):
        assert asyncio.run(get()) == ZONE                     # built in the cache's thread, in the site's zone
        assert asyncio.run(get()) == ZONE                     # and kept
    assert asyncio.run(get()) == "UTC"                        # another zone: another copy, not the Tokyo one
    assert calls == [ZONE, "UTC"]


def test_the_zone_follows_the_work_into_a_child_process():
    from qc6 import child_process
    with timezones.reporting(ZONE):
        assert asyncio.run(child_process.run(timezones.report_zone)) == ZONE
    assert asyncio.run(child_process.run(timezones.report_zone)) == "UTC"


def test_titles_name_the_zone():
    from qc6 import data_workbook, workbook
    with timezones.reporting(ZONE):
        assert "Measured at (Asia/Tokyo)" in data_workbook.perf_header()
        labels = [k for k, _ in workbook._head({"id": 1, "status": "completed", "started_at": None, "finished_at": None})]
        assert labels[0] == "Snapshot Timestamp (Asia/Tokyo)" and "Started (Asia/Tokyo)" in labels
    assert "Measured at (UTC)" in data_workbook.perf_header()


# ------------------------------------------------------------------ a real check, its reports through the API
PAGES = [{"name": f"Fixture kettle {i}", "body": "<p>A plain kettle for the test suite. It boils water.</p>"}
         for i in range(3)]


@pytest.fixture(scope="module")
def tokyo(migrated, tmp_path_factory):
    import asyncpg
    from fastapi.testclient import TestClient
    from wi_fixture_shop import FixtureShop

    from qc6.api.app import app
    from qc6.db.pool import _init
    from qc6.settings import settings
    from qc6.workers.runner import execute_run
    settings.data_dir = str(tmp_path_factory.mktemp("tz-reports"))
    shop = FixtureShop([dict(p) for p in PAGES])
    with TestClient(app) as c:
        j = c.post("/api/v2/lists", json={"source": "sitemap", "url": shop.base + "/sitemap.xml"}, headers=H).json()
        for _ in range(100):
            j = c.get(f"/api/v2/lists/{j['id']}").json()
            if j["status"] != "extracting":
                break
            time.sleep(0.1)
        rid = c.post(f"/api/v2/lists/{j['id']}/start", json={}, headers=H).json()["run_id"]

        async def run():
            pool = await asyncpg.create_pool(migrated, min_size=1, max_size=3, init=_init)
            sid = await pool.fetchval("SELECT site_id FROM runs WHERE id = $1", rid)
            await pool.execute("UPDATE sites SET settings = settings || $2::jsonb WHERE id = $1", sid,
                               {"rate_rps": 40, "timezone": ZONE})
            await execute_run(pool, rid)
            run = dict(await pool.fetchrow("SELECT * FROM runs WHERE id = $1", rid))
            await pool.close()
            return sid, run
        sid, run = asyncio.run(run())
        assert run["status"] == "completed"
        yield {"client": c, "rid": rid, "sid": sid, "run": run, "dsn": migrated}
    shop.close()


def _tokyo(dt: datetime) -> datetime:
    return timezones.local(dt, ZONE).replace(tzinfo=None)


def _kv(ws, label):
    for row in ws.iter_rows():
        for i, cell in enumerate(row[:-1]):
            if cell.value == label:
                return row[i + 1]
    raise AssertionError(f"{label!r} not found in {ws.title}")


def _book(c, url):
    import openpyxl
    r = c.get(url)
    assert r.status_code == 200, r.text[:300]
    return openpyxl.load_workbook(io.BytesIO(r.content))


def test_the_seo_data_workbook_shows_the_check_in_the_sites_zone(tokyo):
    wb = _book(tokyo["client"], f"/api/v2/runs/{tokyo['rid']}/seo/data-workbook.xlsx")
    ws = next(w for w in wb.worksheets if any(c.value == "Check started (Asia/Tokyo)" for r in w.iter_rows() for c in r))
    started = _kv(ws, "Check started (Asia/Tokyo)")
    assert started.value.replace(microsecond=0) == _tokyo(tokyo["run"]["started_at"]).replace(microsecond=0)
    assert started.number_format == 'dd mmm yyyy hh:mm "Asia/Tokyo"'
    assert not any(c.value == "Check started (UTC)" for w in wb.worksheets for r in w.iter_rows() for c in r)


def test_the_content_quality_workbook_shows_the_check_in_the_sites_zone(tokyo):
    wb = _book(tokyo["client"], f"/api/v2/runs/{tokyo['rid']}/content-quality.xlsx")
    ws = next(w for w in wb.worksheets if any(c.value == "Crawl started (Asia/Tokyo)" for r in w.iter_rows() for c in r))
    assert _kv(ws, "Crawl started (Asia/Tokyo)").value == _tokyo(tokyo["run"]["started_at"]).strftime("%Y-%m-%d %H:%M")
    made = [c.value for w in wb.worksheets for r in w.iter_rows() for c in r
            if isinstance(c.value, str) and c.value.startswith("Made ")]
    assert made and all(" JST by QC content quality" in m for m in made)


def test_the_pdf_summary_html_names_the_sites_zone(tokyo):
    r = tokyo["client"].get(f"/api/v2/sites/{tokyo['sid']}/report.html", params={"run": tokyo["rid"]})
    assert r.status_code == 200, r.text[:300]
    want = _tokyo(tokyo["run"]["started_at"]).strftime("%d %b %Y, %H:%M") + " JST"
    assert want in r.text and " UTC</" not in r.text


def test_the_one_sheet_workbook_uses_the_sites_zone(tokyo):
    wb = _book(tokyo["client"], f"/api/v2/sites/{tokyo['sid']}/export.xlsx?run={tokyo['rid']}")
    dated = [c for w in wb.worksheets for r in w.iter_rows() for c in r if isinstance(c.value, datetime)]
    assert dated and {c.number_format for c in dated} == {'dd mmm yyyy hh:mm "Asia/Tokyo"'}


def test_reports_made_in_the_background_use_the_sites_zone(tokyo):
    """The Report Centre builds in the worker, with no web request around it."""
    import asyncpg
    import openpyxl

    from qc6 import report_package
    from qc6.db.pool import _init
    c = tokyo["client"]
    r = c.post(f"/api/v2/runs/{tokyo['rid']}/reports", json={"kind": "content_quality"}, headers=H)
    assert r.status_code == 202, r.text

    async def work():
        pool = await asyncpg.create_pool(tokyo["dsn"], min_size=1, max_size=3, init=_init)
        try:
            await report_package.process_queue(pool)
            return await pool.fetchval("SELECT path FROM reports WHERE run_id = $1 AND kind = 'content_quality' "
                                       "AND status = 'ready' ORDER BY id DESC LIMIT 1", tokyo["rid"])
        finally:
            await pool.close()
    path = asyncio.run(work())
    assert path and os.path.exists(path)
    wb = openpyxl.load_workbook(path)
    assert any(c.value == "Crawl started (Asia/Tokyo)" for w in wb.worksheets for r in w.iter_rows() for c in r)
    assert timezones.report_zone() == "UTC"                  # nothing leaks out of the build


def test_the_summary_email_shows_times_in_the_sites_zone(tokyo):
    import asyncpg

    from qc6 import mailer
    from qc6.db.pool import _init

    async def go():
        pool = await asyncpg.create_pool(tokyo["dsn"], min_size=1, max_size=3, init=_init)
        try:
            site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", tokyo["sid"]))
            return await mailer.summary_for_run(pool, tokyo["rid"], site, attach=False)
        finally:
            await pool.close()
    s = asyncio.run(go())
    want = timezones.local(tokyo["run"]["started_at"], ZONE).strftime("%d %b %Y %H:%M:%S") + " JST"
    assert want in s["text"] and want in s["html"]
    assert timezones.report_zone() == "UTC"


def test_report_file_names_carry_the_site_the_check_and_when_it_ran(tokyo):
    """The Report Centre's file: report, site, check number, and the check's date and time in the site's zone."""
    import asyncpg

    from qc6 import report_centre
    from qc6.db.pool import _init
    c = tokyo["client"]
    r = c.post(f"/api/v2/runs/{tokyo['rid']}/reports", json={"kind": "seo_data"}, headers=H)
    assert r.status_code == 202, r.text

    async def name():
        pool = await asyncpg.create_pool(tokyo["dsn"], min_size=1, max_size=2, init=_init)
        try:
            return await pool.fetchval("SELECT file_name FROM reports WHERE run_id = $1 AND kind = 'seo_data' "
                                       "ORDER BY id DESC LIMIT 1", tokyo["rid"])
        finally:
            await pool.close()
    got = asyncio.run(name())
    at = timezones.local(tokyo["run"]["finished_at"], ZONE)
    assert got.startswith(f"qc-seo-data-workbook-127.0.0.1-check-{tokyo['rid']}-")
    assert got.endswith(f"-{at:%Y-%m-%d-%H%M}-JST.xlsx"), got
    site = {"primary_host": "Shop.Example.TEST", "settings": {"timezone": "Asia/Kolkata"}}
    assert report_centre.file_name("one_sheet", site, 7, datetime(2027, 1, 2, 16, 15, tzinfo=UTC)) == \
        "qc-report-shop.example.test-check-7-2027-01-02-2145-IST.xlsx"
    assert report_centre.file_name("one_sheet", site, 7) == "qc-report-shop.example.test-check-7.xlsx"
