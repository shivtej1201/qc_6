"""A failed export leaves nothing in the system temp folder (reliability audit, docs/engineering-quality/RELIABILITY_AUDIT.md).

Each writer creates its file with mkstemp and hands it to the caller, who deletes it after sending. When writing failed
part way (the database went away, a bad row, a full disk), the half-written file stayed behind, and in XlsxWriter's
constant-memory mode each sheet's row file too. The system temp folder is pointed at an empty folder here, so anything
left over is visible."""
import asyncio
import os
import tempfile
import zipfile

import pytest

# The writers are imported inside each test: importing qc6.jobs at collection would read settings before other test
# modules set their environment (for example QC6_ALLOW_PRIVATE_TARGETS), which changes how their fixture sites behave.


@pytest.fixture
def tmpdir_only(tmp_path, monkeypatch):
    d = tmp_path / "temp"
    d.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(d))
    return d


def _rows_then_failure():
    yield ["https://example.test/a"] + [""] * 9
    raise RuntimeError("database went away")


def test_one_sheet_report_failing_part_way_leaves_nothing(tmpdir_only):
    from qc6 import export
    with pytest.raises(RuntimeError, match="database went away"):
        export._write_xlsx(_rows_then_failure(), {"name": "Example"}, 1)
    assert os.listdir(tmpdir_only) == []


def test_one_sheet_report_still_written_whole(tmpdir_only):
    from qc6 import export
    # one row: XlsxWriter 3.2.9 itself leaves the row file of a sheet with no cell at all (recorded in the audit;
    # the report always has rows, so QC never writes such a sheet)
    path = export._write_xlsx(iter([["https://example.test/a"] + [""] * 9]), {"name": "Example"}, 1)
    try:
        assert os.listdir(tmpdir_only) == [os.path.basename(path)]   # the workbook only: no row file left
        with zipfile.ZipFile(path) as z:
            assert z.testzip() is None and "xl/worksheets/sheet1.xml" in z.namelist()
    finally:
        os.unlink(path)


def test_url_list_failing_part_way_leaves_nothing(tmpdir_only):
    from qc6 import jobs
    rows = [[1, "https://example.test/a", "ok", ""], None]          # the second row cannot be written
    with pytest.raises(TypeError):
        jobs.urls_xlsx(rows, "Example list")
    assert os.listdir(tmpdir_only) == []


def test_url_list_still_written_whole(tmpdir_only):
    from qc6 import jobs
    path = jobs.urls_xlsx([[1, "https://example.test/a", "ok", ""]], "Example list")
    try:
        assert os.listdir(tmpdir_only) == [os.path.basename(path)]
        with zipfile.ZipFile(path) as z:
            assert z.testzip() is None
    finally:
        os.unlink(path)


def test_management_report_failing_part_way_leaves_nothing(tmpdir_only):
    from qc6 import smt_report
    run, site = {"id": 7}, {"primary_host": "www.example.test"}
    with pytest.raises(KeyError):
        smt_report.build(run, site, {}, [], None, None, None)       # no figures: fails while writing the sheets
    assert os.listdir(tmpdir_only) == []


def test_csv_zip_failing_part_way_leaves_nothing(tmpdir_only, monkeypatch):
    from qc6 import export
    async def stream(pool, site, run_id):
        yield b"page,problem\n"
        raise RuntimeError("database went away")
    monkeypatch.setattr(export, "csv_stream", stream)
    with pytest.raises(RuntimeError, match="database went away"):
        asyncio.run(export.zip_file(None, {}, 1, "report.csv"))
    assert os.listdir(tmpdir_only) == []


def test_discard_removes_the_row_files_of_an_unclosed_workbook(tmpdir_only):
    import xlsxwriter
    from qc6 import xlsx_style
    path = str(tmpdir_only / "book.xlsx")
    wb = xlsxwriter.Workbook(path, {"constant_memory": True})
    for name in ("One", "Two"):
        wb.add_worksheet(name).write_row(0, 0, ["a", "b"])
    assert len(os.listdir(tmpdir_only)) == 2                        # one row file per sheet; the workbook isn't written yet
    xlsx_style.discard(wb, path)
    assert os.listdir(tmpdir_only) == []
    xlsx_style.discard(wb, path)                                    # twice: nothing left to remove, no error
