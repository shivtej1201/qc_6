"""WP-3: one rule for site identity on every create path, the Sites list (search, sort, next scheduled check) and the
owner-only listing of twin sites made before the rule applied everywhere."""
import asyncio

import pytest
from fastapi.testclient import TestClient

from qc6 import site_identity as ident

OWNER = {"X-QC-User": "owner@wp3.test"}
EDITOR = {"X-QC-User": "editor@wp3.test"}
VIEWER = {"X-QC-User": "viewer@wp3.test"}


# ------------------------------------------------------------------ the rule (no database)
@pytest.mark.parametrize("a,b,same", [
    ("www.example.com", "example.com", True),
    ("EXAMPLE.com", "www.Example.COM", True),
    ("example.com.", "example.com", True),
    ("shop.example.com", "example.com", False),
    ("www2.example.com", "example.com", False),
    ("wwwexample.com", "example.com", False),
    ("", "", False),
])
def test_same_site(a, b, same):
    assert ident.same_site(a, b) is same


@pytest.mark.parametrize("address,base,host", [
    ("https://www.example.com/some/page?q=1", "https://www.example.com", "www.example.com"),
    ("example.com", "https://example.com", "example.com"),
    ("HTTP://Example.COM:8080/x", "http://Example.COM:8080", "example.com"),
    ("http://127.0.0.1:8931", "http://127.0.0.1:8931", "127.0.0.1"),
    ("http://[::1]:8000/", "http://[::1]:8000", "::1"),
    ("  https://example.com  ", "https://example.com", "example.com"),
])
def test_normalise_address(address, base, host):
    assert ident.normalise_address(address) == (base, host)


@pytest.mark.parametrize("address", ["", "   ", "ftp://example.com", "https://", "javascript:alert(1)", "https://example.com:port"])
def test_normalise_address_refuses(address):
    with pytest.raises(ident.AddressError):
        ident.normalise_address(address)


@pytest.mark.parametrize("address", ["https://exa mple.com", "exa mple.com", "https://example .com/", "https://exam\u00a0ple.com",
                                     "https://exam\x00ple.com"])
def test_normalise_address_refuses_spaces_in_the_host(address):
    """E2E D-03: a host with a space (or another blank or control character) is not a site address."""
    with pytest.raises(ident.AddressError):
        ident.normalise_address(address)


def test_normalise_address_keeps_spaces_outside_the_host():
    assert ident.normalise_address("https://example.com/a page") == ("https://example.com", "example.com")


def test_dotless_hosts_only_for_new_check_rule():
    assert ident.normalise_address("http://intranet/")[1] == "intranet"
    assert ident.normalise_address("http://localhost:9/", allow_dotless=False)[1] == "localhost"
    with pytest.raises(ident.AddressError):
        ident.normalise_address("http://intranet/", allow_dotless=False)


# ------------------------------------------------------------------ with the database
@pytest.fixture(scope="module")
def world(migrated):
    import asyncpg
    from qc6 import services
    from qc6.db.pool import _init

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        ws = await services.create_workspace(pool, "WP3 Co", "owner@wp3.test", "Olu Owner")
        await services.add_member(pool, ws["workspace_id"], "editor@wp3.test", "Eda Editor", "editor")
        await services.add_member(pool, ws["workspace_id"], "viewer@wp3.test", "Vee Viewer", "viewer")
        other = await services.create_workspace(pool, "Other WP3", "x@otherwp3.test", "Xia")
        await pool.close()
        return {"ws": ws["workspace_id"], "other": other["workspace_id"]}
    w = asyncio.run(seed())
    from qc6.api.app import app
    with TestClient(app) as c:
        w["c"] = c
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


def test_create_and_twin_refused_with_pointer(world):
    c = world["c"]
    r = c.post("/api/v2/sites", headers=EDITOR, json={"name": "Shop", "base_url": "https://www.shop-wp3.example/start"})
    assert r.status_code == 201, r.text
    site = r.json()
    assert site["primary_host"] == "www.shop-wp3.example" and site["base_url"] == "https://www.shop-wp3.example"
    assert "access_token" not in site
    for twin in ("https://shop-wp3.example", "SHOP-WP3.example", "http://www.shop-wp3.example:8443/x"):
        r = c.post("/api/v2/sites", headers=EDITOR, json={"name": "Again", "base_url": twin})
        assert r.status_code == 409, (twin, r.text)
        body = r.json()
        assert r.headers["content-type"].startswith("application/problem+json")
        assert body["existing_site_id"] == site["id"] and body["existing_host"] == "www.shop-wp3.example"
        assert "already set up" in body["title"] and "Open it" in body["detail"]
    hosts = [s["primary_host"] for s in c.get("/api/v2/sites", headers=OWNER).json()["sites"]]
    assert hosts.count("www.shop-wp3.example") == 1 and "shop-wp3.example" not in hosts


def test_create_validation_and_roles(world):
    c = world["c"]
    r = c.post("/api/v2/sites", headers=EDITOR, json={"name": "Bad", "base_url": "ftp://files.example"})
    assert r.status_code == 400 and r.json()["title"] == "Check the address"
    r = c.post("/api/v2/sites", headers=EDITOR, json={"name": "Bad port", "base_url": "https://example.com:abc"})
    assert r.status_code == 400 and "port" in r.json()["detail"]
    r = c.post("/api/v2/sites", headers=VIEWER, json={"name": "Nope", "base_url": "https://viewer-wp3.example"})
    assert r.status_code == 403


def test_same_host_allowed_in_another_workspace(world):
    from qc6 import services

    async def go(pool):
        await services.create_site(pool, world["ws"], "Mine", "https://shared-wp3.example")
        return await services.create_site(pool, world["other"], "Theirs", "https://www.shared-wp3.example")
    assert _db(world, go) > 0


def test_new_check_path_uses_the_same_rule(world):
    from qc6 import jobs, services

    async def go(pool):
        sid = await services.create_site(pool, world["ws"], "Blog", "https://blog-wp3.example")
        via_www = await jobs.site_for_host(pool, world["ws"], "https://www.blog-wp3.example/sitemap.xml", None)
        new = await jobs.site_for_host(pool, world["ws"], "https://news-wp3.example/sitemap.xml", None)
        again = await jobs.site_for_host(pool, world["ws"], "https://WWW.news-wp3.example/a", None)
        with pytest.raises(services.Duplicate) as d:
            await services.create_site(pool, world["ws"], "Twin", "https://www.news-wp3.example")
        with pytest.raises(jobs.ListError):
            await jobs.site_for_host(pool, world["ws"], "https://intranet/sitemap.xml", None)
        with pytest.raises(jobs.ListError):
            await jobs.site_for_host(pool, world["ws"], "ftp://blog-wp3.example/sitemap.xml", None)
        return sid, via_www, new, again, d.value
    sid, via_www, new, again, dup = _db(world, go)
    assert via_www["id"] == sid
    assert new["primary_host"] == "news-wp3.example" and again["id"] == new["id"] and dup.site_id == new["id"]


def test_concurrent_twins_make_one_site(world):
    from qc6 import services

    async def go(pool):
        async def make(addr):
            try:
                return await services.create_site(pool, world["ws"], addr, addr)
            except services.Duplicate as d:
                return ("dup", d.site_id)
        got = await asyncio.gather(*(make(a) for a in ["https://race-wp3.example", "https://www.race-wp3.example"] * 3))
        n = await pool.fetchval("SELECT count(*) FROM sites WHERE workspace_id = $1 AND primary_host LIKE '%race-wp3.example'",
                                world["ws"])
        return got, n
    got, n = _db(world, go)
    made = [g for g in got if not isinstance(g, tuple)]
    assert n == 1 and len(made) == 1 and all(g[1] == made[0] for g in got if isinstance(g, tuple))


def test_list_search_sort_and_next_check(world):
    c = world["c"]
    a = c.post("/api/v2/sites", headers=EDITOR, json={"name": "Zeta list", "base_url": "https://aaa-list-wp3.example"}).json()
    b = c.post("/api/v2/sites", headers=EDITOR, json={"name": "Alpha list", "base_url": "https://zzz-list-wp3.example"}).json()

    async def sched(pool):
        await pool.execute("INSERT INTO check_schedules (workspace_id, site_id, source, sitemap_url, label, schedule, timezone) "
                           "VALUES ($1,$2,'sitemap','https://aaa-list-wp3.example/sitemap.xml','daily','daily 06:30','Asia/Kolkata')",
                           world["ws"], a["id"])
        await pool.execute("INSERT INTO check_schedules (workspace_id, site_id, source, sitemap_url, label, schedule, enabled) "
                           "VALUES ($1,$2,'sitemap','https://zzz-list-wp3.example/s.xml','off','daily 07:00', false)",
                           world["ws"], b["id"])
    _db(world, sched)
    got = c.get("/api/v2/sites?q=LIST-wp3", headers=VIEWER).json()["sites"]
    assert [s["name"] for s in got] == ["Alpha list", "Zeta list"]                    # default: by name, as before
    by_id = {s["id"]: s for s in got}
    assert by_id[a["id"]]["next_check_at"] and by_id[b["id"]]["next_check_at"] is None  # a paused schedule doesn't count
    for k in ("score", "last_run", "open_fixes", "settings"):
        assert k in by_id[a["id"]]
    got = c.get("/api/v2/sites?q=list-wp3&sort=host", headers=VIEWER).json()["sites"]
    assert [s["primary_host"] for s in got] == ["aaa-list-wp3.example", "zzz-list-wp3.example"]
    got = c.get("/api/v2/sites?q=list-wp3&sort=created", headers=VIEWER).json()["sites"]
    assert [s["id"] for s in got] == [b["id"], a["id"]]
    assert c.get("/api/v2/sites?q=Zeta", headers=VIEWER).json()["sites"][0]["id"] == a["id"]
    assert c.get("/api/v2/sites?q=nothing-matches-this", headers=VIEWER).json()["sites"] == []
    assert c.get("/api/v2/sites?sort=last_check", headers=VIEWER).status_code == 200
    r = c.get("/api/v2/sites?sort=drop", headers=VIEWER)
    assert r.status_code == 400 and r.json()["title"] == "Unknown sort"
    assert all(s["primary_host"] != "shared-wp3.example" or s["name"] == "Mine"
               for s in c.get("/api/v2/sites", headers=OWNER).json()["sites"])     # other workspace never listed


def test_duplicates_listing_owner_only_and_read_only(world):
    c = world["c"]

    async def twins(pool):                         # a pair made before WP-3 (straight into the table, as the old path could)
        for host in ("legacy-wp3.example", "www.legacy-wp3.example"):
            await pool.execute("INSERT INTO sites (workspace_id, name, base_url, primary_host, settings, access_token) "
                               "VALUES ($1,$2,$3,$2,'{}','t')", world["ws"], host, f"https://{host}")
        await pool.execute("INSERT INTO sites (workspace_id, name, base_url, primary_host, settings, access_token) "
                           "VALUES ($1,'x','https://legacy-wp3.example','legacy-wp3.example','{}','t')", world["other"])
    _db(world, twins)
    assert c.get("/api/v2/sites/duplicates", headers=EDITOR).status_code == 403
    assert c.get("/api/v2/sites/duplicates", headers=VIEWER).status_code == 403
    groups = c.get("/api/v2/sites/duplicates", headers=OWNER).json()["groups"]
    legacy = [g for g in groups if g["host"] == "legacy-wp3.example"]
    assert len(legacy) == 1 and sorted(s["primary_host"] for s in legacy[0]["sites"]) == ["legacy-wp3.example", "www.legacy-wp3.example"]
    assert all("access_token" not in s for g in groups for s in g["sites"])
    assert len(c.get("/api/v2/sites?q=legacy-wp3", headers=OWNER).json()["sites"]) == 2     # listed, never merged

    # an existing twin pair: the exact host wins, so New check for either address keeps its own history
    from qc6 import jobs

    async def pick(pool):
        a = await jobs.site_for_host(pool, world["ws"], "https://legacy-wp3.example/s.xml", None)
        b = await jobs.site_for_host(pool, world["ws"], "https://www.legacy-wp3.example/s.xml", None)
        return a["primary_host"], b["primary_host"]
    assert _db(world, pick) == ("legacy-wp3.example", "www.legacy-wp3.example")
    r = c.post("/api/v2/sites", headers=EDITOR, json={"name": "third", "base_url": "https://legacy-wp3.example"})
    assert r.status_code == 409 and r.json()["existing_host"] == "legacy-wp3.example"


def test_site_routes_unchanged(world):
    c = world["c"]
    s = c.post("/api/v2/sites", headers=EDITOR, json={"name": "Keep", "base_url": "https://keep-wp3.example"}).json()
    assert c.get(f"/api/v2/sites/{s['id']}", headers=VIEWER).json()["name"] == "Keep"
    assert c.patch(f"/api/v2/sites/{s['id']}", headers=EDITOR, json={"name": "Kept"}).json()["name"] == "Kept"
    assert c.get(f"/api/v2/sites/{s['id']}/runs", headers=VIEWER).status_code == 200
    assert c.get("/api/v2/sites/999999999", headers=VIEWER).status_code == 404


# ------------------------------------------------------------------ SEC-1F (SEC-07): a trailing dot on a stored host
def _legacy(world, host, ws=None):
    """A site row as an old path could store it (straight into the table, host not normalised)."""
    async def go(pool):
        return await pool.fetchval("INSERT INTO sites (workspace_id, name, base_url, primary_host, settings, access_token) "
                                   "VALUES ($1,$2,$3,$2,'{}','t') RETURNING id", ws or world["ws"], host,
                                   f"https://{host.strip().rstrip('.')}")
    return _db(world, go)


@pytest.mark.parametrize("stored,typed", [
    ("dotted-wp3.example.", "https://dotted-wp3.example"),            # the reported case
    ("dotted2-wp3.example.", "https://www.dotted2-wp3.example."),      # www. and a dot on the typed side
    ("www.dotted3-wp3.example.", "https://dotted3-wp3.example"),       # www. and a dot on the stored side
    ("DOTTED4-wp3.Example..", "https://dotted4-wp3.example/x"),         # case, more than one dot
    (" dotted5-wp3.example. ", "https://dotted5-wp3.example"),         # stray spaces around a legacy value
])
def test_stored_trailing_dot_is_the_same_site(world, stored, typed):
    c = world["c"]
    sid = _legacy(world, stored)
    r = c.post("/api/v2/sites", headers=EDITOR, json={"name": "Again", "base_url": typed})
    assert r.status_code == 409, (stored, typed, r.text)
    assert r.json()["existing_site_id"] == sid
    from qc6 import jobs
    host = typed.split("//")[1].split("/")[0]

    async def via_new_check(pool):
        return (await jobs.site_for_host(pool, world["ws"], f"https://{host}/sitemap.xml", None))["id"]
    assert _db(world, via_new_check) == sid                           # New check reuses it: no second site, one history


def test_trailing_dot_rule_keeps_distinct_sites_and_workspaces_apart(world):
    c = world["c"]
    _legacy(world, "keep-wp3.example.")
    for other in ("https://shop.keep-wp3.example", "https://keep-wp3.example.org", "https://keep-wp3.exampl"):
        r = c.post("/api/v2/sites", headers=EDITOR, json={"name": "Different", "base_url": other})
        assert r.status_code == 201, (other, r.text)
    _legacy(world, "theirs-wp3.example.", ws=world["other"])          # another workspace's dotted row is not ours
    r = c.post("/api/v2/sites", headers=EDITOR, json={"name": "Mine", "base_url": "https://theirs-wp3.example"})
    assert r.status_code == 201, r.text
    r = c.post("/api/v2/sites", headers=VIEWER, json={"name": "Nope", "base_url": "https://keep-wp3.example"})
    assert r.status_code == 403                                       # roles unchanged: a viewer still can't create


def test_existing_dotted_twins_are_listed_not_merged_and_keep_their_history(world):
    c = world["c"]
    old = _legacy(world, "pair-wp3.example.")
    new = _legacy(world, "pair-wp3.example")                          # the duplicate the bug used to create
    groups = c.get("/api/v2/sites/duplicates", headers=OWNER).json()["groups"]
    pair = [g for g in groups if g["host"] == "pair-wp3.example"]
    assert len(pair) == 1 and sorted(s["id"] for s in pair[0]["sites"]) == [old, new]
    from qc6 import jobs

    async def pick(pool):
        return (await jobs.site_for_host(pool, world["ws"], "https://pair-wp3.example/s.xml", None))["id"]
    assert _db(world, pick) == new                                    # the exact host still wins over its dotted twin
    r = c.post("/api/v2/sites", headers=EDITOR, json={"name": "third", "base_url": "https://www.pair-wp3.example"})
    assert r.status_code == 409 and r.json()["existing_site_id"] == old   # no exact match: the oldest, as before
    n = len([s for s in c.get("/api/v2/sites?q=pair-wp3", headers=OWNER).json()["sites"]])
    assert n == 2                                                     # nothing merged or deleted


def test_concurrent_creates_beside_a_dotted_row_make_no_new_site(world):
    from qc6 import services
    sid = _legacy(world, "race-dot-wp3.example.")

    async def go(pool):
        async def make(addr):
            try:
                return await services.create_site(pool, world["ws"], addr, addr)
            except services.Duplicate as d:
                return ("dup", d.site_id)
        got = await asyncio.gather(*(make(a) for a in ["https://race-dot-wp3.example", "https://www.race-dot-wp3.example"] * 3))
        n = await pool.fetchval("SELECT count(*) FROM sites WHERE workspace_id = $1 AND primary_host LIKE '%race-dot-wp3.example%'",
                                world["ws"])
        return got, n
    got, n = _db(world, go)
    assert n == 1 and all(g == ("dup", sid) for g in got), got


def test_dotted_exact_host_wins_over_an_older_www_twin(world):
    """Between legacy twins, the same host (only the dot differs) is preferred over a www. twin, even an older one,
    exactly as an undotted exact host is."""
    c = world["c"]
    _legacy(world, "www.pref-wp3.example")                             # older
    dotted = _legacy(world, "pref-wp3.example.")
    r = c.post("/api/v2/sites", headers=EDITOR, json={"name": "Again", "base_url": "https://pref-wp3.example"})
    assert r.status_code == 409 and r.json()["existing_site_id"] == dotted, r.text

    async def direct(pool):                                            # find_site itself, given a dotted host
        return (await ident.find_site(pool, world["ws"], "PREF-wp3.example.."))["id"]
    assert _db(world, direct) == dotted
