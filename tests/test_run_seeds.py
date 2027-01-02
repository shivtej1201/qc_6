"""B8: a check's seed list lives in its run folder (runs/<id>/seed_urls.json.gz), not in runs.options.

The options keep only the list's length ("_seeds"); a resume and a spot check's page set read the file. A check made
before the move (list in options["_urls"]) still resumes from that list.
"""
import asyncio
import gzip
import json
import os
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}


@pytest.fixture()
def data_dir(tmp_path):
    from qc6.settings import settings
    old = settings.data_dir
    settings.data_dir = str(tmp_path)
    yield tmp_path
    settings.data_dir = old


def test_the_list_is_saved_in_the_run_folder_and_read_back(data_dir):
    from qc6 import run_seeds
    opts = {"max_pages": 5}
    urls = [f"https://shop.example.test/p/{i}" for i in range(2500)]
    run_seeds.save(7, urls, opts)
    assert opts == {"max_pages": 5, "_seeds": 2500}                  # no per-page list left in the options
    p = data_dir / "runs" / "7" / "seed_urls.json.gz"
    assert json.loads(gzip.decompress(p.read_bytes())) == urls
    assert run_seeds.load(7, opts) == urls
    assert not (data_dir / "runs" / "7" / "seed_urls.json.gz.tmp").exists()


def test_nothing_saved_yet_means_work_the_list_out():
    from qc6 import run_seeds
    assert run_seeds.load(8, {}) is None


def test_a_check_from_before_the_move_resumes_from_its_options():
    from qc6 import run_seeds
    assert run_seeds.load(9, {"_urls": ["https://shop.example.test/a"]}) == ["https://shop.example.test/a"]


def test_a_missing_or_damaged_file_means_work_the_list_out_again(data_dir):
    from qc6 import run_seeds
    assert run_seeds.load(10, {"_seeds": 3}) is None                 # the file is gone
    p = data_dir / "runs" / "10"
    p.mkdir(parents=True)
    (p / "seed_urls.json.gz").write_bytes(b"not gzip")
    assert run_seeds.load(10, {"_seeds": 3}) is None


def test_a_resume_reads_the_saved_list_and_does_not_look_for_pages_again():
    import inspect

    from qc6.workers import runner
    src = inspect.getsource(runner)
    assert "saved = run_seeds.load(run_id, opts)" in src and "urls = saved or await check_seeds(site, opts)" in src
    assert 'opts["_urls"] = urls' not in src


# ------------------------------------------------------------------ a real check
PAGES = [{"name": f"Fixture kettle {i}"} for i in range(4)]


def test_a_real_check_keeps_its_list_in_the_run_folder(migrated, data_dir):
    import asyncpg
    from fastapi.testclient import TestClient
    from wi_fixture_shop import FixtureShop

    from qc6 import run_seeds
    from qc6.api.app import app
    from qc6.db.pool import _init
    from qc6.workers.analysis import spot_pages
    from qc6.workers.runner import execute_run
    shop = FixtureShop([dict(p) for p in PAGES])
    try:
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
                try:
                    await pool.execute("UPDATE sites SET settings = settings || '{\"rate_rps\": 40}'::jsonb")
                    await execute_run(pool, rid)
                    row = await pool.fetchrow("SELECT status, options FROM runs WHERE id = $1", rid)
                    return row["status"], row["options"], await spot_pages(pool, rid)
                finally:
                    await pool.close()
            status, opts, _ = asyncio.run(run())
            assert status == "completed"
            assert "_urls" not in opts
            saved = run_seeds.load(rid, opts)
            assert saved and opts["_seeds"] == len(saved) == len(PAGES)
            assert os.path.exists(run_seeds.path(rid))
            r = c.get(f"/api/v2/runs/{rid}")
            assert r.status_code == 200 and "_urls" not in r.json().get("options", {})
    finally:
        shop.close()
