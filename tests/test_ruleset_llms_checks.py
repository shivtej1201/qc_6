"""The ruleset backlog's llms.txt check (qc6.ruleset_llms_checks, GEO-026): one request per whole-site check, under the
check's robots.txt, pacing and SSRF-safe client; its links matched to the pages the check fetched (never fetched
again). New rules: never scored. A site without llms.txt gets nothing: it is optional."""
import asyncio
import os

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import ruleset_llms_checks as X  # noqa: E402
from qc6 import seo_status as S  # noqa: E402
from qc6.domain import rule_checkers as RC  # noqa: E402
from qc6.domain.rules import RULES  # noqa: E402
from qc6.domain.score_scope import scored  # noqa: E402
from qc6.ruleset_refs import REFS  # noqa: E402
from qc6.workers.analysis import CROSS_PAGE_RULES  # noqa: E402

B = "https://shop.test"
TXT = {"Content-Type": "text/plain; charset=utf-8"}


def test_registered_like_every_rule_and_never_scored():
    for r in X.RULES:
        assert r in RULES and RULES[r].scope == "subject" and not scored(r) and r in CROSS_PAGE_RULES, r
        assert dict(REFS[r]) == {"GEO-026": "P"} and S.RULES_SINCE[r] == 9 <= S.RULES_VERSION, r
        assert RC.RULE_CHECKER[r] == "llms_txt"


# ------------------------------------------------------------------ reading the file
def test_parse_h1_and_links():
    got = X.parse("# Shop\n\n> Kettles and cups.\n\n## Docs\n- [Kettles](/kettles): all kettles\n"
                  "- [Cups](https://shop.test/cups#top \"Cups\")\n- [Same](/kettles)\n- [Mail](mailto:x@shop.test)\n"
                  "Text with [an inline link](<https://other.test/a>).\n", B + "/llms.txt")
    assert got == {"h1": "Shop", "links": [B + "/kettles", B + "/cups", "https://other.test/a"]}
    assert X.parse("## Only sections\n- [A](/a)\n", B)["h1"] is None


def test_links_are_bounded():
    got = X.parse("# S\n" + "".join(f"- [p{i}](/p/{i})\n" for i in range(X.MAX_LINKS + 50)), B + "/")
    assert len(got["links"]) == X.MAX_LINKS


# ------------------------------------------------------------------ judging
def rec(links, h1="Shop", outcome="ok"):
    return {"url": B + "/llms.txt", "outcome": outcome, "h1": h1, "links": links}


PAGES = {B + "/ok": {"http_status": 200, "final_url": B + "/ok"},
         B + "/gone": {"http_status": 404, "final_url": B + "/gone"},
         B + "/moved": {"http_status": 301, "final_url": B + "/new"},
         B + "/hidden": {"http_status": 200, "final_url": B + "/hidden", "noindex": True},
         B + "/dir/": {"http_status": 200, "final_url": B + "/dir/"}}
HOSTS = {"shop.test", "www.shop.test"}


def test_judge_reports_broken_moved_and_noindex_links():
    judged, got = X.judge(rec([B + "/ok", B + "/gone", B + "/moved", B + "/hidden", B + "/dir",
                               "https://other.test/x"]), PAGES, HOSTS)
    assert judged == {r: {B + "/llms.txt"} for r in X.RULES}
    [(rule, value, ev)] = got
    assert rule == "LLMS_TXT_LINK_BROKEN" and value.startswith("3 of 5 links to this site's pages")
    assert ev["examples"] == [B + "/gone (HTTP 404)", B + "/moved (redirects to https://shop.test/new)",
                              B + "/hidden (noindex)"]
    assert ev["not_checked"] == 0                                  # /dir matched /dir/; other.test isn't this site


def test_a_link_the_check_did_not_fetch_holds_the_fix():
    judged, got = X.judge(rec([B + "/ok", B + "/never-crawled"]), PAGES, HOSTS)
    assert got == [] and judged["LLMS_TXT_LINK_BROKEN"] == set() and judged["LLMS_TXT_INVALID"] == {B + "/llms.txt"}
    judged, got = X.judge(rec([B + "/gone", B + "/never-crawled"]), PAGES, HOSTS)   # found broken: reported
    assert got[0][2]["not_checked"] == 1 and judged["LLMS_TXT_LINK_BROKEN"] == {B + "/llms.txt"}


def test_no_title_and_absence():
    _j, got = X.judge(rec([], h1=None), PAGES, HOSTS)
    assert [r for r, _v, _e in got] == ["LLMS_TXT_INVALID"]
    judged, got = X.judge(rec([], outcome="absent"), PAGES, HOSTS)   # optional: no finding, fixes verified
    assert got == [] and judged == {r: {B + "/llms.txt"} for r in X.RULES}
    for o in ("robots_blocked", "error", "redirected_elsewhere"):       # inconclusive: nothing judged
        assert X.judge(rec([], outcome=o), PAGES, HOSTS) == ({r: set() for r in X.RULES}, [])
    assert X.judge(None, PAGES, HOSTS) == ({r: set() for r in X.RULES}, [])


# ------------------------------------------------------------------ the one request
class _Eng:
    """The engine parts fetch uses: robots (the real cache), pacing (counted), identity headers."""
    def __init__(self):
        from qcv5.crawler.on_page_audit_engine import RobotsCache
        self.robots, self.allow_local, self.paced = RobotsCache(allow_local=True), True, 0
        self.extra_headers = {"User-Agent": "QC-test"}

    async def _acquire_primary_pace(self):
        self.paced += 1


@pytest.mark.parametrize("pages,outcome,hits", [
    ({"/llms.txt": (200, TXT, "# Shop\n- [C](/c)\n")}, "ok", 1),
    ({"/llms.txt": (404, TXT, "no")}, "absent", 1),
    ({"/llms.txt": (200, {"Content-Type": "text/html"}, "<!doctype html><title>Home</title>")}, "absent", 1),
    ({"/llms.txt": (301, {"Location": "/docs/llms.txt"}, ""), "/docs/llms.txt": (200, TXT, "# S\n")}, "ok", 1),
    ({"/llms.txt": (302, {"Location": "https://elsewhere.example/llms.txt"}, "")}, "redirected_elsewhere", 1),
    ({"/llms.txt": (503, TXT, "busy")}, "error", 1),
    ({"/robots.txt": (200, TXT, "User-agent: *\nDisallow: /llms.txt\n")}, "robots_blocked", 0),
])
def test_fetch_one_request_under_robots_and_pacing(pages, outcome, hits):
    from spider_site import SpiderSite
    with SpiderSite(sitemap=False) as s:
        s.pages.update(pages)
        eng = _Eng()
        got = asyncio.run(X.fetch(eng, {"base_url": s.base + "/", "primary_host": "127.0.0.1"}))
        assert got["outcome"] == outcome, got
        assert s.hits("/llms.txt") == hits and got["requests"] == eng.paced >= hits
        if outcome == "ok":
            assert got["h1"] in ("Shop", "S")


def test_fetch_reads_at_most_the_limit():
    from spider_site import SpiderSite
    with SpiderSite(sitemap=False) as s:
        s.pages["/llms.txt"] = (200, TXT, "# Big\n" + "- [x](/c)\n" * 80_000)
        got = asyncio.run(X.fetch(_Eng(), {"base_url": s.base + "/", "primary_host": "127.0.0.1"}))
        assert got["outcome"] == "ok" and got["bytes"] == X.MAX_BYTES and got["h1"] == "Big"


# ------------------------------------------------------------------ a real check: found, held, then verified
def test_real_checks_find_hold_and_verify(pg_pool, tmp_path, monkeypatch):
    from spider_site import SpiderSite
    from test_fix_verification import _go
    from qc6 import services
    from qc6.settings import settings
    from qc6.workers.runner import CLAIM_SQL, execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    with SpiderSite(sitemap=True) as s:
        b = s.base
        s.pages["/sitemap.xml"] = (200, {"Content-Type": "application/xml"},   # the pages a check fetches
                                   '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                                   + "".join(f"<url><loc>{b}{p}</loc></url>"
                                             for p in ("/", "/b", "/c", "/gone", "/moved", "/noindex-meta"))
                                   + "</urlset>")
        s.pages["/llms.txt"] = (200, TXT, f"# Example shop\n\n- [C]({b}/c)\n- [Gone](/gone)\n- [Moved](/moved)\n"
                                          "- [Hidden](/noindex-meta)\n")

        async def body(pool):
            ws = await services.create_workspace(pool, "Example Co", "owner@example.test", "Owner")
            sid = await services.create_site(pool, ws["workspace_id"], "Example", b, {"rate_rps": 50})

            async def check(opts=None):
                rid = await services.start_run(pool, sid, "coverage", opts or {})
                assert await pool.fetchval(CLAIM_SQL, "w-llm") == rid
                await execute_run(pool, rid)
                assert await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid) == "completed"
                return rid

            async def fixes():
                rows = await pool.fetch("SELECT rule, status FROM fixes WHERE site_id = $1 AND rule = ANY($2::text[])",
                                        sid, list(X.RULES))
                return {r["rule"]: r["status"] for r in rows}

            r1 = await check()
            assert s.hits("/llms.txt") == 1                              # one request per check
            assert await fixes() == {"LLMS_TXT_LINK_BROKEN": "open"}
            ev = await pool.fetchval("""SELECT fd.evidence FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                                        WHERE fd.run_id = $1 AND f.rule = 'LLMS_TXT_LINK_BROKEN'""", r1)
            assert ev["llms_txt"].endswith("/llms.txt") and ev["links"] == 4
            assert any("/gone (HTTP 404)" in x for x in ev["examples"])
            assert any("/noindex-meta (noindex)" in x for x in ev["examples"])

            s.pages["/robots.txt"] = (200, TXT, "User-agent: *\nDisallow: /private/\nDisallow: /llms.txt\n")
            await check()                                                # robots.txt says no: no request, held
            assert s.hits("/llms.txt") == 1 and await fixes() == {"LLMS_TXT_LINK_BROKEN": "open"}

            s.pages["/robots.txt"] = (200, TXT, "User-agent: *\nDisallow: /private/\n")
            s.pages["/llms.txt"] = (200, TXT, f"# Example shop\n\n- [C]({b}/c)\n- [B](/b)\n")
            await check()
            assert s.hits("/llms.txt") == 2 and await fixes() == {"LLMS_TXT_LINK_BROKEN": "verified"}
        _go(pg_pool, body)
