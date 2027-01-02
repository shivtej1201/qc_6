import asyncio
import os

import pytest

os.environ["QC6_ENV_FILE"] = "none"        # never read a developer's own .env into a test run (qc6/envfile.py)
# Starlette's TestClient calls from "testclient" to Host "testserver": name them, as a deployment names its own
# proxy and domain (qc6/host_guard.py). Tests of the guards themselves set these variables explicitly.
os.environ.setdefault("QC6_DEV_CLIENTS", "testclient")
os.environ.setdefault("QC6_ALLOWED_HOSTS", "testserver")
# no log files from the app and workers that tests start (tests/test_health_and_logs.py turns them on itself)
os.environ.setdefault("QC6_LOG_FILES", "0")
TEST_DSN = os.environ.get("QC6_TEST_DATABASE_URL", "postgresql://postgres@127.0.0.1:5432/qc6_test")
os.environ.setdefault("QC6_DATABASE_URL", TEST_DSN)


@pytest.fixture(scope="session")
def migrated():
    import asyncpg
    from qc6.db.migrate import migrate
    from qc6.settings import clean_dsn  # imported here: test modules set QC6_* before settings are read
    dsn = clean_dsn(TEST_DSN)

    async def reset():
        conn = await asyncpg.connect(dsn)
        await conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
        await conn.close()
        await migrate(dsn)
    try:
        asyncio.run(reset())
    except OSError as e:
        pytest.skip(f"Postgres not reachable: {e}")
    _DB.append(dsn)
    return dsn


# Every test file shares one database. A check a file starts and leaves queued (a site that is never crawled, a check
# started through the API with no worker) would be the one the next file's worker claims: tests that claim "the next
# queued check" (runner.CLAIM_SQL) and assert it is their own then fail only in some file orders. When a file ends,
# the checks it left queued are cancelled. A file's own tests are untouched: this runs after its last test.
_DB: list = []


@pytest.fixture(scope="module", autouse=True)
def _no_queued_check_outlives_its_test_file():
    yield
    if not _DB:
        return
    import asyncpg

    async def tidy():
        conn = await asyncpg.connect(_DB[0])
        try:
            await conn.execute("UPDATE runs SET status = 'cancelled', finished_at = now() WHERE status = 'queued'")
        finally:
            await conn.close()
    asyncio.run(tidy())


@pytest.fixture
def pg_pool(migrated):
    import asyncpg
    from qc6.db.pool import _init

    async def make():
        return await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
    return make


# ---------------------------------------------------------------- Excel structural check on every workbook (Phase H)
# Each workbook any test writes, through XlsxWriter or openpyxl, is read back by qc6.xlsx_check for the faults that make
# Excel offer to repair a file. Problems are collected where the file is written (a writer may run in a thread, or under
# a job that catches errors) and fail the test that wrote it, at teardown. QC6_TEST_XLSX_CHECK=0 turns it off.
# QC6_TEST_XLSX_KEEP=<folder> also copies every workbook there, as a set to open in Excel (docs/implementation/EXCEL_VALIDATION.md).
_XLSX_PROBLEMS: list = []
_XLSX_KEPT = [0]


def _keep(name: str, data: bytes) -> None:
    folder = os.environ.get("QC6_TEST_XLSX_KEEP")
    if not folder:
        return
    import re
    os.makedirs(folder, exist_ok=True)
    _XLSX_KEPT[0] += 1
    test = re.sub(r"[^A-Za-z0-9_.-]+", "_", os.environ.get("PYTEST_CURRENT_TEST", "test").split(" ")[0])[-90:]
    with open(os.path.join(folder, f"{_XLSX_KEPT[0]:04d}_{test}_{os.path.basename(name)[-40:]}"), "wb") as f:
        f.write(data)


def _check_written(target, keep: bool = True) -> None:
    from qc6 import xlsx_check
    try:
        if isinstance(target, (str, os.PathLike)):
            if not os.path.isfile(target):
                return
            name = os.fspath(target)
            with open(name, "rb") as f:
                data = f.read()
        elif hasattr(target, "getvalue"):
            name, data = "an in-memory workbook", target.getvalue()
        else:
            return
        if keep:                      # the files a test plants faults in are not part of the Excel set
            _keep(name if name.endswith(".xlsx") else name + ".xlsx", data)
        found = xlsx_check.check(data)
    except Exception as e:  # noqa: BLE001 - a check that cannot run is itself a finding
        found, name = [f"the check could not run: {e!r}"], str(target)
    if found:
        _XLSX_PROBLEMS.append((name, found))


def _install_xlsx_check() -> None:
    if os.environ.get("QC6_TEST_XLSX_CHECK", "1") == "0":
        return
    import xlsxwriter
    from openpyxl.workbook.workbook import Workbook as OpenpyxlBook
    close = xlsxwriter.Workbook.close

    def checked_close(self, *a, **k):
        out = close(self, *a, **k)
        _check_written(self.filename)
        return out
    xlsxwriter.Workbook.close = checked_close
    save = OpenpyxlBook.save

    def checked_save(self, filename, *a, **k):
        out = save(self, filename, *a, **k)
        _check_written(filename)
        return out
    OpenpyxlBook.save = checked_save


_install_xlsx_check()


@pytest.fixture(autouse=True)
def _workbooks_pass_the_excel_check():
    _XLSX_PROBLEMS.clear()
    yield
    found, _XLSX_PROBLEMS[:] = list(_XLSX_PROBLEMS), []
    assert not found, "a workbook written by this test has Excel faults (qc6.xlsx_check): " + "; ".join(
        f"{name}: {' | '.join(p[:5])}" for name, p in found)
