"""The ruleset backlog's header checks (qc6.ruleset_header_checks): cookie flags (SEC-009) and the images' cache
lifetime (PERF-012), from the response headers the crawl already received. The crawl keeps each cookie's name and
flags only (qcv5 cookie_flags), never its value.

New rules: never scored."""
import asyncio
import json
import os
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import ruleset_header_checks as X  # noqa: E402
from qc6 import seo_status as S  # noqa: E402
from qc6.components import component  # noqa: E402
from qc6.domain import rule_checkers as RC  # noqa: E402
from qc6.domain.rules import RULES  # noqa: E402
from qc6.domain.score_scope import scored  # noqa: E402
from qc6.ruleset_refs import REFS  # noqa: E402
from qcv5.crawler.on_page_audit_engine import cookie_flags  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}
SECRET = "v" * 6 + "9" * 6          # a cookie value: must never be kept


def test_registered_like_every_rule_and_never_scored():
    assert RC.RULE_CHECKER["COOKIE_FLAGS_MISSING"] == "cookie_flags"
    assert RC.RULE_CHECKER["STATIC_FILES_NOT_CACHED"] == "image_cache"
    for r in X.RULES:
        assert r in RULES and not scored(r) and REFS[r] and S.RULES_SINCE[r] == 7 <= S.RULES_VERSION, r
    assert component("COOKIE_FLAGS_MISSING") == "Security headers"
    assert component("STATIC_FILES_NOT_CACHED") == "Page resources"


# ------------------------------------------------------------------ what the crawl keeps of a cookie
def test_the_crawl_keeps_names_and_flags_never_values():
    got = cookie_flags([f"sid={SECRET}; Path=/; Secure; HttpOnly; SameSite=Lax",
                        f"theme={SECRET}; Expires=Wed, 21 Oct 2026 07:28:00 GMT; samesite=None",
                        f"=nameless{SECRET}", f"a|b={SECRET}"])
    assert got == "sid; Secure; HttpOnly; SameSite=Lax | theme; SameSite=None | a_b"
    assert SECRET not in got and "Path" not in got and "Expires" not in got
    assert cookie_flags([]) == "" and len(cookie_flags([f"c{i}={SECRET}" for i in range(50)]).split(" | ")) == 20


# ------------------------------------------------------------------ SEC-009
def test_cookies_without_their_flags():
    hdr = {"set-cookie": "PHPSESSID; SameSite=Lax | prefs; Secure; SameSite=None | track; SameSite=None | ok; Secure"}
    assert X.cookie_problems("https://shop.test/", hdr) == [
        "PHPSESSID: no Secure, no HttpOnly", "track: SameSite=None without Secure"]


def test_plain_http_pages_need_no_secure_but_session_cookies_need_httponly():
    hdr = {"set-cookie": "auth_token; SameSite=Strict | lang"}
    assert X.cookie_problems("http://shop.test/", hdr) == ["auth_token: no HttpOnly"]


@pytest.mark.parametrize("summary", ["", "connect.sid; Secure; HttpOnly", "lang; Secure; SameSite=Lax",
                                     "csrftoken_x; Secure; HttpOnly; SameSite=Strict"])
def test_cookies_with_their_flags_or_none(summary):
    assert X.cookie_problems("https://shop.test/", {"set-cookie": summary}) == []


def test_records_from_before_the_cookie_summary_are_not_judged():
    assert X.cookie_problems("https://shop.test/", {"content-security-policy": "x"}) is None
    assert X.cookie_problems("https://shop.test/", None) is None


# ------------------------------------------------------------------ PERF-012
def img(n, cache, status=200):
    return {"image": f"https://cdn.shop.test/i/{n}.webp", "status": status,
            "facts": {"state": "DECODED", **({"cache": cache} if cache is not None else {})}}


@pytest.mark.parametrize("cache,why", [({"cache-control": "no-store"}, "Cache-Control: no-store"),
                                       ({"cache-control": "private, no-cache"}, "Cache-Control: no-cache"),
                                       ({"cache-control": "public, max-age=0"}, "Cache-Control: max-age=0"),
                                       ({"cache-control": "max-age=soon"}, "isn't a number"),
                                       ({}, "no Cache-Control max-age and no Expires"),
                                       ({"cache-control": "public"}, "no Cache-Control max-age and no Expires")])
def test_images_without_a_lifetime(cache, why):
    rows = [img(i, {"cache-control": "public, max-age=31536000"}) for i in range(5)] + [img(9, cache)]
    judged, got = X.site_finding(rows)
    assert judged and got[0].startswith("1 of 6 images have no cache lifetime: cdn.shop.test/i/9.webp") and why in got[0]


@pytest.mark.parametrize("cache", [{"cache-control": "public, max-age=600"}, {"cache-control": "s-maxage=86400"},
                                   {"expires": "Thu, 01 Jan 2030 00:00:00 GMT"}])
def test_images_with_a_lifetime(cache):
    assert X.site_finding([img(i, cache) for i in range(6)]) == (True, None)


def test_few_images_unknown_headers_and_failed_images_are_not_judged():
    assert X.site_finding([img(i, {}) for i in range(4)]) == (False, None)
    assert X.site_finding([img(i, None) for i in range(9)]) == (False, None)          # inspected before this change
    assert X.site_finding([img(i, {}, status=404) for i in range(9)]) == (False, None)
    rows = [img(1, {})] * 10                                                           # one image on ten pages
    assert X.site_finding(rows) == (False, None)


# ------------------------------------------------------------------ a real check
@pytest.fixture(scope="module")
def env(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("rhc"))
    from wi_fixture_shop import FixtureShop
    pages = [{} for _ in range(6)]
    shop = FixtureShop(pages, headers={"Set-Cookie": f"shop_session={SECRET}; Path=/; SameSite=Lax"},
                       image_headers={"Cache-Control": "no-store"})
    import asyncpg

    async def wipe():
        c = await asyncpg.connect(migrated)
        await c.execute("TRUNCATE workspaces CASCADE")
        await c.close()
    asyncio.run(wipe())
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    with TestClient(app) as c:
        yield c, shop, migrated
    shop.close()


def test_a_check_reports_them_unscored_and_keeps_no_cookie_value(env):
    import asyncpg
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run
    c, shop, dsn = env
    j = c.post("/api/v2/lists", json={"source": "sitemap", "url": shop.base + "/sitemap.xml"}, headers=H).json()
    for _ in range(100):
        j = c.get(f"/api/v2/lists/{j['id']}").json()
        if j["status"] != "extracting":
            break
        time.sleep(0.1)
    sid = j["site_id"]
    rid = c.post(f"/api/v2/lists/{j['id']}/start", json={}, headers=H).json()["run_id"]

    async def run():
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=3, init=_init)
        await pool.execute("UPDATE sites SET settings = settings || '{\"rate_rps\": 40}'::jsonb")
        await execute_run(pool, rid)
        st = await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid)
        rows = await pool.fetch("""SELECT f.rule, fd.page_url FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                                   WHERE f.site_id = $1 AND fd.run_id = $2 AND f.rule = ANY($3::text[])""",
                                sid, rid, list(X.RULES))
        dump = await pool.fetchval("""SELECT coalesce(string_agg(fd::text, ' '), '') FROM findings fd
                                      JOIN fixes f ON f.id = fd.fix_id WHERE f.site_id = $1""", sid)
        fixes = await pool.fetchval("SELECT coalesce(string_agg(f::text, ' '), '') FROM fixes f WHERE site_id = $1", sid)
        await pool.close()
        return st, rows, dump + fixes
    status, rows, dump = asyncio.run(run())
    assert status == "completed"
    pages = {r["page_url"].rsplit("/", 1)[-1] for r in rows if r["rule"] == "COOKIE_FLAGS_MISSING"}
    assert pages == {str(n) for n in range(6)}                  # no Secure is fine on http://, no HttpOnly isn't
    assert SECRET not in dump
    assert {r["rule"] for r in rows} == set(X.RULES)             # and the images' cache lifetime, once for the site
    assert sum(1 for r in rows if r["rule"] == "STATIC_FILES_NOT_CACHED") == 1
    from qc6.settings import settings                          # the check's own files keep no value either
    for root, _dirs, files in os.walk(os.path.join(settings.data_dir, "runs", str(rid))):
        for name in files:
            with open(os.path.join(root, name), "rb") as fh:
                assert SECRET.encode() not in fh.read(), name
    listed = c.get(f"/api/v2/sites/{sid}/fixes?view=all").json()
    mine = [r for r in listed.get("fixes", listed.get("items", [])) if r.get("rule") in X.RULES]
    assert mine and all(r["scored"] is False for r in mine)
    assert json.dumps(listed).find(SECRET) < 0
