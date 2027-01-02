"""SEO, GEO and AEO scorecard (qc6.search_scorecard): three separate, informational scores, as the owner's ruleset asks.

Pass, partly, fail, not applicable and not tested stay apart; not applicable and not tested never count as a pass and
are left out of the score (and counted); critical and high failures are listed whatever the score; the health score
is unchanged."""
import asyncio
import io
import os
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import search_scorecard as SC  # noqa: E402
from qc6 import seo_status as S  # noqa: E402
from qc6.domain.rules import RULES  # noqa: E402
from wi_fixture_shop import FixtureShop  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}


def record(**kw):
    base = {"version": S.JUDGED_VERSION, "rules": S.RULES_VERSION, "checker_errors": {}, "modes": {}, "listed_by_rule": {},
            "outcomes": {}, "applicable": {"pages": 10, "rules": {}}, "pages": 10}
    base.update(kw)
    return base


# ------------------------------------------------------------------ one rule
def test_no_record_is_not_tested_unless_something_was_found():
    assert SC.rule_result("TITLE_MISSING", None, 10, 0)["result"] == SC.NOT_TESTED
    r = SC.rule_result("TITLE_MISSING", None, 10, 3)
    assert r["result"] == SC.FAIL and r["value"] == 0.0


def test_a_page_rule_scores_by_the_share_of_judged_pages_that_pass():
    r = SC.rule_result("TITLE_MISSING", record(), 10, 2)
    assert (r["result"], r["value"], r["judged"]) == (SC.PARTIAL, 0.8, 10)
    assert SC.rule_result("TITLE_MISSING", record(), 10, 0)["result"] == SC.PASS
    assert SC.rule_result("TITLE_MISSING", record(), 10, 10)["result"] == SC.FAIL


def test_only_the_pages_the_checker_judged_count():
    rec = record(modes={"TITLE_MISSING": "only"}, listed_by_rule={"TITLE_MISSING": {"a", "b", "c", "d"}})
    assert SC.rule_result("TITLE_MISSING", rec, 10, 1)["value"] == 0.75
    rec = record(modes={"TITLE_MISSING": "except"}, listed_by_rule={"TITLE_MISSING": {"a", "b"}})
    assert SC.rule_result("TITLE_MISSING", rec, 10, 2)["value"] == 0.75
    rec = record(modes={"TITLE_MISSING": "none"})
    assert SC.rule_result("TITLE_MISSING", rec, 10, 0)["result"] == SC.NOT_TESTED


def test_a_failed_checker_is_not_tested_never_pass():
    r = SC.rule_result("TITLE_MISSING", record(checker_errors={"v5_page": "boom"}), 10, 0)
    assert r["result"] == SC.NOT_TESTED and r["value"] is None


def test_a_rule_newer_than_the_check_is_not_tested():
    old = record(rules=1)
    assert SC.rule_result("QUESTION_HEADING_NO_ANSWER", old, 10, 0)["result"] == SC.NOT_TESTED
    older = record()
    del older["applicable"]                          # before the ruleset work: its rules weren't judged
    for rule in ("SEARCH_ENGINE_BLOCKED", "MAIN_LANDMARK_MISSING"):
        r = SC.rule_result(rule, older, 10, 0)
        assert r["result"] == SC.NOT_TESTED and "before this rule" in r["why"]


def test_not_applicable_where_no_page_had_anything_to_check():
    r = SC.rule_result("FAQ_SCHEMA_NOT_VISIBLE", record(), 10, 0)
    assert (r["result"], r["value"]) == (SC.NOT_APPLICABLE, None)
    rec = record(applicable={"pages": 10, "rules": {"QUESTION_HEADING_NO_ANSWER": 4}})
    r = SC.rule_result("QUESTION_HEADING_NO_ANSWER", rec, 10, 1)
    assert (r["result"], r["value"], r["judged"]) == (SC.PARTIAL, 0.75, 4)       # out of the 4 pages it applied to


def test_a_host_rule_is_pass_or_fail():
    assert SC.rule_result("ROBOTS_TXT_BLOCKS_SITE", record(), 500, 1)["value"] == 0.0
    assert SC.rule_result("ROBOTS_TXT_BLOCKS_SITE", record(), 500, 0)["value"] == 1.0
    assert SC.rule_result("SITEMAP_UNAVAILABLE", record(), 500, 1)["result"] == SC.FAIL


# ------------------------------------------------------------------ the scorecard
def all_rules(result=SC.PASS, value=1.0, **over):
    out = {}
    for r in SC.SCORED_RULES:
        out[r] = {"rule": r, "title": RULES[r].title, "severity": RULES[r].severity, "weight": SC.weight(r), "failing": 0, "judged": 10,
                  "value": value, "result": result, "why": ""}
    for r, v in over.items():
        out[r].update(v)
    return out


def test_everything_passing_scores_100_with_question_coverage_not_tested():
    s = SC.build(all_rules(), 10)
    assert [d["score"] for d in s["dimensions"]] == [100.0, 100.0, 100.0]
    aeo = next(d for d in s["dimensions"] if d["key"] == "aeo")
    q = next(a for a in aeo["areas"] if a["key"] == "questions")
    assert q["score"] is None and q["note"]                                       # a judgement: never Pass
    assert aeo["coverage"] == 80 and aeo["confidence"] == "high"
    assert s["blockers"] == [] and set(s["failing_by_severity"]) == {"critical", "high", "medium", "low"}


def test_not_applicable_and_not_tested_are_left_out_not_counted_as_pass():
    na = {"result": SC.NOT_APPLICABLE, "value": None, "judged": 0}
    fail = {"result": SC.FAIL, "value": 0.0, "failing": 3}
    rules = all_rules(QUESTION_HEADING_NO_ANSWER=fail, READABILITY_DIFFICULT=na)
    s = SC.build(rules, 10)
    aeo = next(d for d in s["dimensions"] if d["key"] == "aeo")
    answer = next(a for a in aeo["areas"] if a["key"] == "answer")
    assert answer["score"] == 0.0                                                 # the N/A rule doesn't lift it
    assert answer["counts"][SC.FAIL] == 1 and answer["counts"][SC.NOT_APPLICABLE] == 1
    assert aeo["score"] < 100


def test_weights_follow_severity_and_the_areas_the_ruleset_names():
    assert SC.WEIGHT == {"critical": 10, "high": 7, "medium": 4, "low": 2}
    for key, _label, _desc in SC.DIMENSIONS:
        assert sum(a[3] for a in SC.AREAS if a[0] == key) == 100
    seo = {a[1]: a[3] for a in SC.AREAS if a[0] == "seo"}
    assert seo == {"technical": 30, "onpage": 25, "content": 20, "links": 15, "schema": 10}
    geo = {a[1]: a[3] for a in SC.AREAS if a[0] == "geo"}
    assert geo == {"entity": 25, "evidence": 25, "access": 20, "trust": 15, "freshness": 15}
    aeo = {a[1]: a[3] for a in SC.AREAS if a[0] == "aeo"}
    assert aeo == {"answer": 30, "questions": 20, "structure": 20, "evidence": 15, "schema": 15}


def test_high_and_critical_failures_are_listed_whatever_the_score():
    rules = all_rules(SEARCH_ENGINE_BLOCKED={"result": SC.FAIL, "value": 0.0, "failing": 1},
                      TITLE_TOO_LONG={"result": SC.FAIL, "value": 0.0, "failing": 9})
    s = SC.build(rules, 10)
    assert [b["rule"] for b in s["blockers"]] == ["SEARCH_ENGINE_BLOCKED"]        # a low one isn't a blocker
    assert s["dimensions"][0]["score"] > 90


def test_every_scored_rule_exists_and_the_ai_crawler_rule_is_never_scored():
    assert set(SC.SCORED_RULES) <= set(RULES)
    assert "AI_CRAWLER_BLOCKED" not in SC.SCORED_RULES                             # told, never judged


def test_report_rows_have_their_headers_width():
    s = SC.build(all_rules(), 10)
    s["ai_crawlers"] = SC.ai_crawlers(record(), {"GPTBot": "Disallow: /"})
    assert all(len(r) == len(SC.SUMMARY_HEADER) for r in SC.summary_rows(s))
    assert all(len(r) == len(SC.RULES_HEADER) for r in SC.rule_rows(s))
    assert all(len(r) == len(SC.CRAWLER_HEADER) for r in SC.crawler_rows(s))
    states = {c["agent"]: c["state"] for c in s["ai_crawlers"]}
    assert states["GPTBot"] == "blocked" and states["OAI-SearchBot"] == "allowed"
    assert {c["state"] for c in SC.ai_crawlers(None, {})} == {"not known"}


# ------------------------------------------------------------------ a real check
ROBOTS = "User-agent: *\nAllow: /\n\nUser-agent: Bingbot\nDisallow: /\n\nUser-agent: GPTBot\nDisallow: /\n"


@pytest.fixture(scope="module")
def checked(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("score"))
    pages = [{"body": "<h2>Is it safe?</h2>"},
             {"body": "<h2>Is it safe?</h2><p>Yes, it switches off when dry.</p>"},
             {"body": '<form><input name="q"></form>'}]
    shop = FixtureShop(pages, robots=ROBOTS)
    import asyncpg

    async def wipe():
        c = await asyncpg.connect(migrated)
        await c.execute("TRUNCATE workspaces CASCADE")
        await c.close()
    asyncio.run(wipe())
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run
    with TestClient(app) as c:
        j = c.post("/api/v2/lists", json={"source": "sitemap", "url": shop.base + "/sitemap.xml"}, headers=H).json()
        for _ in range(100):
            j = c.get(f"/api/v2/lists/{j['id']}").json()
            if j["status"] != "extracting":
                break
            time.sleep(0.1)
        sid = j["site_id"]
        rid = c.post(f"/api/v2/lists/{j['id']}/start", json={}, headers=H).json()["run_id"]

        async def run():
            pool = await asyncpg.create_pool(migrated, min_size=1, max_size=3, init=_init)
            await pool.execute("UPDATE sites SET settings = settings || '{\"rate_rps\": 40}'::jsonb")
            await execute_run(pool, rid)
            row = await pool.fetchrow("SELECT status, summary FROM runs WHERE id = $1", rid)
            await pool.close()
            return row
        row = asyncio.run(run())
        assert row["status"] == "completed"
        yield c, sid, rid, row["summary"], migrated
    shop.close()


def test_the_api_gives_three_separate_scores(checked):
    c, _sid, rid, _summary, _dsn = checked
    r = c.get(f"/api/v2/runs/{rid}/seo/scorecard")
    assert r.status_code == 200, r.text
    s = r.json()
    assert [d["key"] for d in s["dimensions"]] == ["seo", "geo", "aeo"] and s["recorded"] and s["pages"] == 3
    assert all(d["score"] is not None and 0 <= d["score"] <= 100 for d in s["dimensions"])
    by = {x["rule"]: x for x in s["rules"]}
    q = by["QUESTION_HEADING_NO_ANSWER"]
    assert (q["result"], q["judged"], q["failing"]) == (SC.PARTIAL, 2, 1)        # 2 pages had a question, 1 unanswered
    assert by["FAQ_SCHEMA_NOT_VISIBLE"]["result"] == SC.NOT_APPLICABLE            # no page has FAQ markup
    assert by["SEARCH_ENGINE_BLOCKED"]["result"] == SC.FAIL
    blocker = next(b for b in s["blockers"] if b["rule"] == "SEARCH_ENGINE_BLOCKED")
    assert blocker["site"] and blocker["title"] and "{" not in blocker["title"]      # the problem's own title
    crawlers = {x["agent"]: x["state"] for x in s["ai_crawlers"]}
    assert crawlers["GPTBot"] == "blocked" and crawlers["ClaudeBot"] == "allowed"


def test_the_health_score_is_unchanged(checked):
    c, _sid, rid, summary, dsn = checked
    c.get(f"/api/v2/runs/{rid}/seo/scorecard")
    c.get(f"/api/v2/runs/{rid}/seo/report.html")
    import asyncpg

    async def read():
        con = await asyncpg.connect(dsn)
        try:
            return await con.fetchval("SELECT summary FROM runs WHERE id = $1", rid)
        finally:
            await con.close()
    import json

    def parsed(v):
        return json.loads(v) if isinstance(v, str) else v
    after = parsed(asyncio.run(read()))
    assert after == parsed(summary) and after["score"] is not None                # read-only: nothing stored


def sheets_of(body: bytes):
    import openpyxl
    return openpyxl.load_workbook(io.BytesIO(body), read_only=True)


def test_every_workbook_has_the_scores(checked):
    c, sid, rid, _, _dsn = checked
    r = c.get(f"/api/v2/runs/{rid}/seo/report.xlsx")
    assert r.status_code == 200
    wb = sheets_of(r.content)
    assert {"SEO GEO AEO scores", "Score rules", "Fix first", "AI crawlers"} <= set(wb.sheetnames)
    rows = list(wb["Score rules"].iter_rows(values_only=True))
    assert list(rows[0]) == SC.RULES_HEADER and len(rows) - 1 == sum(len(a[4]) for a in SC.AREAS)
    summary = {row[0]: row[1] for row in wb["Summary"].iter_rows(values_only=True)}
    assert "SEO score (informational)" in summary
    r = c.get(f"/api/v2/sites/{sid}/export.workbook.xlsx", params={"run": rid})
    assert r.status_code == 200
    assert {"SEO GEO AEO scores", "Score rules", "Fix first", "AI crawlers"} <= set(sheets_of(r.content).sheetnames)
    r = c.get(f"/api/v2/sites/{sid}/export.report.xlsx", params={"run": rid})
    assert r.status_code == 200
    assert {"SEO GEO AEO Scores", "Fix First"} <= set(sheets_of(r.content).sheetnames)


def test_both_seo_reports_show_the_scores(checked):
    c, _sid, rid, _, _dsn = checked
    ex = c.get(f"/api/v2/runs/{rid}/seo/report.html").text
    assert "SEO, GEO and AEO scores" in ex and "Problems to fix first" in ex and "AI crawlers" not in ex
    tech = c.get(f"/api/v2/runs/{rid}/seo/report.html", params={"audience": "technical"}).text
    assert "Scores by area" in tech and "GPTBot" in tech and "Told, never scored" in tech
