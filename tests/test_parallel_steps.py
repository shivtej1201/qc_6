"""Big checks run two slow steps in a child process (qc6/child_process.py): the per-check CSV package after the crawl,
beside the link facts and page weight, and the report ZIP's workbooks, beside the management report.

The helper is tested on its own (result, errors, no process, a child that dies, cancelling). The two real paths are
then forced on for a small check (FROM_PAGES = 0) and compared with the path every check took before: the same
findings, the same CSV package, and a report ZIP with the same files and the same values."""
import asyncio
import csv
import io
import multiprocessing as mp
import os
import shutil
import time
import zipfile

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import openpyxl  # noqa: E402
import pytest  # noqa: E402

from fixture_site import FixtureSite  # noqa: E402
from qc6 import child_process, report_package, services  # noqa: E402
from qc6.workers.runner import execute_run  # noqa: E402


def _die_in_child(parent_pid):
    if os.getpid() != parent_pid:
        os._exit(3)                       # like a child killed by the system (out of memory, task manager)
    return "ran here"


# ------------------------------------------------------------------ the helper
def test_runs_in_another_process_and_returns_the_result():
    assert asyncio.run(child_process.run(os.getpid)) != os.getpid()
    assert asyncio.run(child_process.run(sorted, [3, 1, 2], reverse=True)) == [3, 2, 1]


def test_an_error_of_the_step_is_raised_as_from_a_thread():
    with pytest.raises(ValueError):
        asyncio.run(child_process.run(int, "not a number"))


def test_no_process_available_runs_it_here(monkeypatch):
    def refuse(*a, **k):
        raise OSError("no processes allowed")
    monkeypatch.setattr(child_process.cf, "ProcessPoolExecutor", refuse)
    assert asyncio.run(child_process.run(os.getpid)) == os.getpid()


def test_a_child_that_dies_is_replaced_by_running_it_here():
    assert asyncio.run(child_process.run(_die_in_child, os.getpid())) == "ran here"


def test_cancelling_stops_the_child():
    async def go():
        t = asyncio.create_task(child_process.run(time.sleep, 60))
        for _ in range(100):                      # wait until the child is really running
            await asyncio.sleep(0.1)
            if mp.active_children():
                break
        assert mp.active_children()
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        for _ in range(50):
            if not any(p.is_alive() for p in mp.active_children()):
                return
            await asyncio.sleep(0.1)
        raise AssertionError("the child kept running after the step was cancelled")
    asyncio.run(go())


def test_small_checks_stay_in_process():
    assert not child_process.worth_it(child_process.FROM_PAGES - 1) and child_process.worth_it(child_process.FROM_PAGES)


# ------------------------------------------------------------------ the real paths, forced on for a small check
BUILD_TIME = {"Snapshot Timestamp (UTC)", "Report made", "Report made (UTC)", "Made (UTC)"}   # when each file was made


def _cells(data):
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True)
    try:
        return {ws.title: [r[:1] + ("<build time>",) * (len(r) - 1) if r and r[0] in BUILD_TIME else r
                           for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets}
    finally:
        wb.close()


def _zip_values(path):
    """Every file of a report ZIP as comparable values: workbook cells, CSV rows, text."""
    out = {}
    with zipfile.ZipFile(path) as z:
        for n in sorted(z.namelist()):
            b = z.read(n)
            key = n.split("/", 1)[1]
            if n.endswith(".xlsx"):
                out[key] = _cells(b)
            elif n.endswith(".csv"):
                rows = list(csv.reader(io.StringIO(b.decode("utf-8-sig"))))
                out[key] = rows if not key.endswith(("00_manifest.csv", "01_summary.csv")) else len(rows)
            else:
                out[key] = b
    return out


# columns that differ between any two crawls of the same pages: when it was fetched, how long it took, and issue_key,
# a hash of the page address (the two fixture sites of this test answer on different ports)
VOLATILE = {"issue_key", "checked_at", "response_time_ms", "fetched_at", "crawled_at"}


def _csv_rows(path, base):
    """A CSV's rows with the fixture's address written as BASE. issue_key is left out: it is a hash of the page address,
    and the two fixture sites of this test answer on different ports."""
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))
    drop = {i for i, h in enumerate(rows[0]) if h in VOLATILE} if rows else set()
    return [[c.replace(base, "BASE") for i, c in enumerate(r) if i not in drop] for r in rows]


def _findings(rows, base):
    return sorted((r["rule"], r["severity"], r["page_url"].replace(base, ""), (r["subject"] or "").replace(base, ""))
                  for r in rows)


@pytest.fixture(scope="module")
def two_ways(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("par"))
    sites = [FixtureSite(), FixtureSite()]
    import asyncpg
    from qc6.db.pool import _init

    async def go():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        out = {}
        for mode, fs in zip(("thread", "process"), sites):        # one workspace each: the same host twice
            child_process.FROM_PAGES = 5_000 if mode == "thread" else 0
            ws = await services.create_workspace(pool, f"Par {mode}", f"{mode}@par.test", "Pat")
            sid = await services.create_site(pool, ws["workspace_id"], f"Par {mode}", fs.base, {"rate_rps": 40})
            rid = await services.start_run(pool, sid, "coverage", {"urls": [f"{fs.base}/product/{i}" for i in range(4)],
                                                                   "images": False})
            await execute_run(pool, rid)
            run = dict(await pool.fetchrow("SELECT status, summary FROM runs WHERE id = $1", rid))
            rows = await pool.fetch("""SELECT f.rule, f.severity, fd.page_url, fd.subject FROM findings fd
                                       JOIN fixes f ON f.id = fd.fix_id WHERE fd.run_id = $1""", rid)
            v5 = report_package.v5_dir(rid)
            csvs = {n: _csv_rows(os.path.join(v5, n), fs.base)
                    for n in sorted(os.listdir(v5)) if n.endswith(".csv") and n not in ("00_manifest.csv", "01_summary.csv")}
            out[mode] = {"rid": rid, "sid": sid, "run": run, "findings": _findings(rows, fs.base), "csv": csvs}
        # the same check's report ZIP, built both ways (the crawl's CSV package is kept aside: a build removes it)
        rid, sid = out["thread"]["rid"], out["thread"]["sid"]
        site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
        v5 = report_package.v5_dir(rid)
        shutil.copytree(v5, v5 + ".keep")
        zips = {}
        for mode, from_pages in (("thread", 5_000), ("process", 0)):
            child_process.FROM_PAGES = from_pages
            if not os.path.isdir(v5):
                shutil.copytree(v5 + ".keep", v5)
            pkg = await report_package.build_for_run(pool, rid, site)
            keep = os.path.join(str(tmp_path_factory.mktemp("zip")), f"{mode}.zip")
            shutil.copyfile(pkg["path"], keep)
            zips[mode] = (pkg, keep)
        out["zips"] = zips
        # the CSV package of one crawl, built again from its database in this process and in the helper
        from qcv5.reports.on_page_csv_packager import build_on_page_csv_package
        db = os.path.join(report_package.run_dir(rid), "coverage.db")
        kw = dict(package_name="QC_V6_COVERAGE", project_id="127.0.0.1", make_zip=False, full_integrity_check=False)
        again = {}
        for mode in ("thread", "process"):
            root = str(tmp_path_factory.mktemp(f"pkg_{mode}"))
            if mode == "thread":
                await asyncio.to_thread(build_on_page_csv_package, db, f"RUN{rid}", root, **kw)
            else:
                await child_process.run(build_on_page_csv_package, db, f"RUN{rid}", root, **kw)
            d = os.path.join(root, "QC_V6_COVERAGE")
            again[mode] = {n: open(os.path.join(d, n), "rb").read() for n in sorted(os.listdir(d)) if n.endswith(".csv")}
        out["again"] = again
        await pool.close()
        return out
    try:
        yield asyncio.run(go())
    finally:
        child_process.FROM_PAGES = 5_000
        for fs in sites:
            fs.close()


def test_the_check_completes_with_the_same_findings(two_ways):
    a, b = two_ways["thread"], two_ways["process"]
    assert a["run"]["status"] == b["run"]["status"] == "completed"
    assert a["findings"] and a["findings"] == b["findings"]
    t = b["run"]["summary"]
    t = t if isinstance(t, dict) else __import__("json").loads(t)
    assert {"report_package", "link_facts"} <= set((t.get("timings") or {}))


def test_both_crawls_write_the_whole_csv_package(two_ways):
    """Two separate crawls: the same files with the same number of rows. Their cells are not compared here: some
    depend on crawl timing (whether a link target was a new check or reused one made for another page a moment
    earlier). The next test compares the cells, from one crawl."""
    a, b = two_ways["thread"]["csv"], two_ways["process"]["csv"]
    assert sorted(a) == sorted(b) and "03_url_audit.csv" in a and "12_issues.csv" in a
    assert {n: len(r) for n, r in a.items()} == {n: len(r) for n, r in b.items()}
    assert len(a["03_url_audit.csv"]) > 1 and len(a["12_issues.csv"]) > 1


def test_the_csv_package_is_byte_for_byte_the_same_from_one_crawl(two_ways):
    a, b = two_ways["again"]["thread"], two_ways["again"]["process"]
    assert sorted(a) == sorted(b) and "03_url_audit.csv" in a and len(a) >= 16
    for name in a:
        if name in ("00_manifest.csv", "01_summary.csv"):
            continue                                   # when it was made, and how long each file took
        assert a[name] == b[name], name


def test_the_report_zip_has_the_same_files_and_values(two_ways):
    (pa, za), (pb, zb) = two_ways["zips"]["thread"], two_ways["zips"]["process"]
    assert pa["files"] == pb["files"] and pa["rows"] == pb["rows"]
    va, vb = _zip_values(za), _zip_values(zb)
    assert sorted(va) == sorted(vb) and "Crawl_Summary.xlsx" in va and "URL_Audit.xlsx" in va
    for name in va:
        assert va[name] == vb[name], name
