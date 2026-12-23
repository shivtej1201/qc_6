"""The check screen and Today, as the browser gets them.

P2: a check's options reach the browser without the worker's two per-page lists (_urls, the seed list, and _sm_idx,
each seed's sitemap number: ~360 KB on a 10K check), and with everything else exactly as stored, the small "_" keys
included; the database keeps it all for the worker.

P3: the check screen's "found" list (the 12 problems a check found most recently, with how many pages each is on)
counts pages for those 12 only. The rows must be exactly what the old query gave: it is kept here as the oracle and
both run on the same seeded checks (repeated pages, other checks' findings, fewer than 12 problems, none)."""
import asyncio
import random

import pytest
from fastapi.testclient import TestClient

from qc6 import repo

OWNER = {"X-QC-User": "owner@p3found.test"}

OLD = """SELECT f.id, f.title, f.severity, COUNT(DISTINCT fd.page_url) AS pages FROM findings fd
    JOIN fixes f ON f.id = fd.fix_id WHERE fd.run_id = $1 GROUP BY f.id ORDER BY MAX(fd.id) DESC LIMIT 12"""
SEV = ("critical", "high", "medium", "low")


@pytest.fixture(scope="module")
def world(migrated):
    import asyncpg
    from qc6 import services
    from qc6.db.pool import _init

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        ws = await services.create_workspace(pool, "P3 Co", "owner@p3found.test", "Pat Owner")
        site = await services.create_site(pool, ws["workspace_id"], "P3", "https://p3found.example")
        rnd = random.Random(7)
        fixes = []
        for i in range(40):
            fixes.append(await pool.fetchval(
                "INSERT INTO fixes (site_id, fix_key, rule, severity, dimension, scope, title, source) "
                "VALUES ($1, $2, $3, $4, 'technical', 'page', $5, 'coverage') RETURNING id",
                site, f"p3-{i}", f"RULE_{i % 7}", SEV[i % 4], f"Problem {i}"))
        runs = {}
        for name in ("big", "other", "few", "empty"):
            runs[name] = await pool.fetchval("INSERT INTO runs (site_id, kind, status) VALUES ($1, 'coverage', 'completed') "
                                             "RETURNING id", site)
        rows = []
        for fx in fixes:                                   # "big": 40 problems, 1-60 pages, some pages twice (subjects)
            for p in range(rnd.randint(1, 60)):
                rows.append((runs["big"], fx, f"https://p3found.example/p/{p}", ""))
                if p % 5 == 0:
                    rows.append((runs["big"], fx, f"https://p3found.example/p/{p}", f"subject {p}"))
        for fx in fixes[:25]:                              # "other": the same problems on more pages, another check
            for p in range(80):
                rows.append((runs["other"], fx, f"https://p3found.example/o/{p}", ""))
        for fx in fixes[30:35]:                            # "few": 5 problems only
            for p in range(3):
                rows.append((runs["few"], fx, f"https://p3found.example/f/{p}", ""))
        rnd.shuffle(rows)                                  # newest finding per problem in a random order
        await pool.executemany("INSERT INTO findings (run_id, fix_id, page_url, subject, evidence, source) "
                               "VALUES ($1, $2, $3, $4, '{}'::jsonb, 'coverage')", rows)
        # interleave a late second batch for some problems in "big", so their newest finding moves to the front
        late = [(runs["big"], fx, "https://p3found.example/late", "") for fx in fixes[3::4]]
        await pool.executemany("INSERT INTO findings (run_id, fix_id, page_url, subject, evidence, source) "
                               "VALUES ($1, $2, $3, $4, '{}'::jsonb, 'coverage')", late)
        urls = [f"https://p3found.example/s/{i}" for i in range(10000)]
        stored = {"pages": 10000, "spider": True, "max_depth": 3, "imported_from": "QC V5", "v5_job": "job-7",
                  "spot": {"label": "Ten", "source": "list", "file": None, "count": 10},
                  "_urls": urls, "_sm_idx": [i % 3 for i in range(10000)], "_sitemaps": ["https://p3found.example/sm.xml"],
                  "_crawl_delay": 0.5, "_truncated": "max_pages"}
        runs["opts"] = await pool.fetchval("INSERT INTO runs (site_id, kind, status, options) VALUES ($1, 'coverage', "
                                           "'running', $2) RETURNING id", site, stored)
        await pool.close()
        return {"site": site, "runs": runs, "fixes": fixes, "stored": stored}
    w = asyncio.run(seed())
    w["dsn"] = migrated
    yield w


def _db(world, fn):
    import asyncpg
    from qc6.db.pool import _init

    async def go():
        pool = await asyncpg.create_pool(world["dsn"], min_size=1, max_size=4, init=_init)
        try:
            return await fn(pool)
        finally:
            await pool.close()
    return asyncio.run(go())


@pytest.mark.parametrize("name", ["big", "other", "few", "empty"])
def test_found_list_is_exactly_what_the_old_query_gave(world, name):
    rid = world["runs"][name]

    async def both(pool):
        return [dict(r) for r in await repo.list_findings_for_run(pool, rid)], [dict(r) for r in await pool.fetch(OLD, rid)]
    new, old = _db(world, both)
    assert new == old
    assert len(new) == {"big": 12, "other": 12, "few": 5, "empty": 0}[name]


def test_pages_are_distinct_pages_of_this_check_only(world):
    rid = world["runs"]["big"]

    async def go(pool):
        found = await repo.list_findings_for_run(pool, rid)
        truth = {r["fix_id"]: r["n"] for r in await pool.fetch(
            "SELECT fix_id, count(DISTINCT page_url) AS n FROM findings WHERE run_id = $1 GROUP BY fix_id", rid)}
        newest = [r["fix_id"] for r in await pool.fetch(
            "SELECT fix_id FROM findings WHERE run_id = $1 GROUP BY fix_id ORDER BY max(id) DESC LIMIT 12", rid)]
        return found, truth, newest
    found, truth, newest = _db(world, go)
    assert [r["id"] for r in found] == newest                       # newest first
    assert all(r["pages"] == truth[r["id"]] for r in found)         # repeated pages counted once, other checks not at all
    assert set(world["fixes"][3::4]) <= {r["id"] for r in found}    # the late batch is at the front


def test_check_screen_answers_the_same_found_list(world):
    from qc6.api.app import app
    rid = world["runs"]["big"]
    old = _db(world, lambda pool: pool.fetch(OLD, rid))
    with TestClient(app) as c:
        r = c.get(f"/api/v2/runs/{rid}", headers=OWNER)
    assert r.status_code == 200, r.text
    assert r.json()["found"] == [{"id": x["id"], "title": x["title"], "severity": x["severity"], "pages": x["pages"]} for x in old]


# ------------------------------------------------------------------ P2: options without the per-page seed lists
LEFT_OUT = {"_urls", "_sm_idx"}
SENT = {"pages", "spider", "max_depth", "imported_from", "v5_job", "spot", "_sitemaps", "_crawl_delay", "_truncated"}


def _old_run(world, rid):
    """The check as the endpoints sent it before: the whole row."""
    return _db(world, lambda pool: pool.fetchrow("SELECT * FROM runs WHERE id = $1", rid))


def test_check_screen_options_leave_out_the_seed_lists_only(world):
    from qc6.api.app import app
    rid = world["runs"]["opts"]
    with TestClient(app) as c:
        r = c.get(f"/api/v2/runs/{rid}", headers=OWNER)
    assert r.status_code == 200, r.text
    run = r.json()["run"]
    assert set(run["options"]) == SENT and not LEFT_OUT & set(run["options"])
    assert run["options"] == {k: v for k, v in world["stored"].items() if k not in LEFT_OUT}
    old = _old_run(world, rid)
    assert set(run) == set(dict(old))                                            # every column is still there
    assert len(r.content) < 20_000                                               # was ~300 KB with the seed list


def test_today_last_run_leaves_out_the_seed_lists_only(world):
    from qc6.api.app import app
    rid = world["runs"]["opts"]                                                  # the newest check of the site
    with TestClient(app) as c:
        r = c.get(f"/api/v2/sites/{world['site']}/today", headers=OWNER)
    assert r.status_code == 200, r.text
    last = r.json()["last_run"]
    assert last["id"] == rid and last["status"] == "running"
    assert set(last["options"]) == SENT
    assert last["options"] == {k: v for k, v in world["stored"].items() if k not in LEFT_OUT}
    assert len(r.content) < 20_000


def test_the_database_keeps_the_seed_lists_for_the_worker(world):
    from qc6.api.app import app
    rid = world["runs"]["opts"]
    with TestClient(app) as c:
        assert c.get(f"/api/v2/runs/{rid}", headers=OWNER).status_code == 200
        assert c.get(f"/api/v2/sites/{world['site']}/today", headers=OWNER).status_code == 200
    assert dict(_old_run(world, rid))["options"] == world["stored"]


def test_a_check_without_options_is_unchanged(world):
    from qc6.api.app import app
    rid = world["runs"]["few"]                                                   # options NULL / empty in the row
    old = dict(_old_run(world, rid))
    with TestClient(app) as c:
        run = c.get(f"/api/v2/runs/{rid}", headers=OWNER).json()["run"]
    assert run["options"] == old["options"] and run["id"] == old["id"] and run["status"] == old["status"]
