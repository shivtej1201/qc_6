"""scripts/excel_validation_pack.py: the pack it writes passes its own verify, and verify catches a cut file
(docs/engineering-quality/EXCEL_COMPATIBILITY_VALIDATION.md)."""
import importlib.util
import json
import os

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def pack(monkeypatch):
    spec = importlib.util.spec_from_file_location("excel_validation_pack",
                                                  os.path.join(ROOT, "scripts", "excel_validation_pack.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "SIZES", {"small": 5, "medium": 40})      # the figures, not the volume, are under test
    return mod


def test_pack_verifies_and_records_each_file(pack, tmp_path, capsys):
    manifest = pack.make(str(tmp_path))
    assert [f["file"] for f in manifest["files"]] == ["url-list-small.xlsx", "audit-table-small.xlsx",
                                                      "url-list-medium.xlsx", "audit-table-medium.xlsx"]
    assert json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8")) == manifest
    assert pack.verify(str(tmp_path)) == 0
    assert capsys.readouterr().out.count("PASS") == 4


def test_verify_catches_a_file_that_lost_rows(pack, tmp_path, capsys):
    pack.make(str(tmp_path))
    from qc6 import jobs
    short = jobs.urls_xlsx(list(pack._rows(39)), "cut")                 # one row short of the manifest
    os.replace(short, tmp_path / "url-list-medium.xlsx")
    assert pack.verify(str(tmp_path)) == 1
    out = capsys.readouterr().out
    assert "FAIL  url-list-medium.xlsx: 39 of 40 rows" in out and out.count("PASS") == 3
