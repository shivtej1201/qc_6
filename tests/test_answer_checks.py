"""SEO / GEO / AEO ruleset checks (docs/implementation/SEO_GEO_AEO_GAP_ANALYSIS.md): qc6.answer_checks on the page's
server HTML, and the crawler access rules in qc6.robots_check. New rules: never scored (qc6.domain.score_scope).

Each rule applies only where the page has something to check: no question headings, no FAQ markup, no article means
"not applicable", which the check records (judged record meta "applicable") so a report never counts it as a pass."""
import asyncio
import datetime as dt
import os
import sqlite3
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import answer_checks as A  # noqa: E402
from qc6 import robots_check  # noqa: E402
from qc6 import seo_status as S  # noqa: E402
from qc6.components import component  # noqa: E402
from qc6.domain import rule_checkers as RC  # noqa: E402
from qc6.domain.rules import RULES  # noqa: E402
from qc6.domain.score_scope import scored  # noqa: E402
from wi_fixture_shop import FixtureShop  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}
ROBOTS_NEW = ("SEARCH_ENGINE_BLOCKED", "AI_CRAWLER_BLOCKED")
NOW = dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc)


def page(body="", head=""):
    return (f"<!doctype html><html lang=\"en\"><head><title>Fixture</title>{head}</head>"
            f"<body><main><h1>Fixture page</h1>{body}</main></body></html>")


def ld(obj):
    import json
    return f'<script type="application/ld+json">{json.dumps(obj)}</script>'


def rules(html, facts=None):
    return {r: (s, v, ex) for r, s, v, ex in A.scan(html, "https://shop.test/a", now=NOW, facts=facts)}


# ------------------------------------------------------------------ questions and answers
def test_a_question_heading_needs_words_before_the_next_heading_of_its_level():
    got = rules(page("<h2>What is a kettle?</h2><h2>How does it boil?</h2><p>It heats water with a coil.</p>"
                     "<h2>Is it safe?</h2><h3>Electrical</h3><p>Yes, it switches off when dry.</p>"))
    assert got["QUESTION_HEADING_NO_ANSWER"][2] == ["What is a kettle?"]      # the sub-heading's text answers the third


def test_labels_and_answered_questions_are_not_reported():
    assert "QUESTION_HEADING_NO_ANSWER" not in rules(page("<h2>How it works</h2><h2>Pricing</h2><p>Plain text.</p>"
                                                          "<h2>Why buy?</h2><p>It lasts for years.</p>"))


@pytest.mark.parametrize("text,want", [("What is it?", True), ("Why?", False), ("How it works", False),
                                       ("Frequently asked questions", False), ("Can I return it ?", True)])
def test_a_question_is_a_heading_ending_in_a_question_mark(text, want):
    assert A.is_question(text) is want


def test_faq_markup_is_compared_with_the_page_text():
    faq = ld({"@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": "Is delivery free?", "acceptedAnswer": {"@type": "Answer", "text": "Yes, above 500."}},
        {"@type": "Question", "name": "Can I pay later?", "acceptedAnswer": {"@type": "Answer", "text": "<p>Yes, in <b>three</b> parts.</p>"}},
        {"@type": "Question", "name": "Where is it made?", "acceptedAnswer": {"@type": "Answer", "text": "In the fixture lab."}}]})
    body = ("<h2>Is delivery free?</h2><p>Only sometimes.</p>"                 # answer differs
            "<h2>Can I pay later?</h2><p>Yes, in three parts.</p>")             # HTML in the answer: same words
    s, v, ex = rules(page(body, faq))["FAQ_SCHEMA_NOT_VISIBLE"]
    assert ex == ["Where is it made?", "Is delivery free?"] and "1 question(s) not on the page, 1 answer(s)" in v


def test_faq_markup_the_page_shows_is_not_reported():
    faq = ld({"@type": "FAQPage", "mainEntity": {"@type": "Question", "name": "Is delivery free?",
                                                 "acceptedAnswer": {"@type": "Answer", "text": "Yes, above 500."}}})
    assert "FAQ_SCHEMA_NOT_VISIBLE" not in rules(page("<h3>Is delivery free?</h3><p>Yes, above 500.</p>", faq))


# ------------------------------------------------------------------ articles
def test_an_article_without_author_or_date_is_reported():
    got = rules(page("<p>Text.</p>", ld({"@type": "BlogPosting", "headline": "H"})))
    assert "ARTICLE_AUTHOR_MISSING" in got and "ARTICLE_DATE_MISSING" in got


@pytest.mark.parametrize("head,body", [
    (ld({"@type": "NewsArticle", "author": {"@type": "Person", "name": "A. Writer"}}), ""),
    (ld({"@type": "Article"}) + '<meta name="author" content="A. Writer">', ""),
    (ld({"@type": "Article"}), '<a rel="author" href="/team/a">A. Writer</a>'),
    (ld({"@type": "Article"}), '<span itemprop="author">A. Writer</span>'),
])
def test_any_author_signal_is_enough(head, body):
    assert "ARTICLE_AUTHOR_MISSING" not in rules(page(body, head))


@pytest.mark.parametrize("head,body", [
    (ld({"@type": "Article", "datePublished": "2026-05-01"}), ""),
    ('<meta property="og:type" content="article"><meta property="article:published_time" content="2026-05-01">', ""),
    ('<meta property="og:type" content="article">', '<time datetime="2026-05-01">1 May</time>'),
])
def test_any_date_signal_is_enough(head, body):
    assert "ARTICLE_DATE_MISSING" not in rules(page(body, head))


def test_a_page_that_is_not_an_article_is_not_applicable():
    facts = {}
    got = rules(page("<p>Product text.</p>", ld({"@type": "Product", "name": "Kettle"})), facts)
    assert not {"ARTICLE_AUTHOR_MISSING", "ARTICLE_DATE_MISSING"} & set(got)
    assert facts["article"] == 0 and "ARTICLE_AUTHOR_MISSING" not in A.applicable(facts)


# ------------------------------------------------------------------ structured data
@pytest.mark.parametrize("value,ok", [("2026-05-01", True), ("2026-05-01T09:30:00+05:30", True),
                                      ("2026-05-01T09:30Z", True), ("2026-05-01 09:30:00+0530", True),
                                      ("01/05/2026", False), ("2026-13-01", False), ("May 2026", False)])
def test_dates_must_be_iso_8601(value, ok):
    got = rules(page(head=ld({"@type": "Article", "author": "A", "datePublished": value})))
    assert ("SCHEMA_DATE_INVALID" in got) is (not ok), value


def test_future_and_inverted_dates_are_reported_once_per_type_and_property():
    nodes = [{"@type": "Article", "datePublished": "2027-03-01"},
             {"@type": "Article", "datePublished": "2027-04-01"},
             {"@type": "BlogPosting", "datePublished": "2026-05-02", "dateModified": "2026-05-01"},
             {"@type": "VideoObject", "uploadDate": "2026-12-31T23:00:00Z"}]         # inside the slack: fine
    got = A.bad_dates(nodes, NOW)
    assert [k for k, _w in got] == ["Article.datePublished", "BlogPosting.dateModified"]
    assert "future" in got[0][1] and "before datePublished" in got[1][1]


def test_same_as_must_be_full_addresses():
    got = A.bad_same_as([{"@type": "Organization", "sameAs": ["https://social.example.org/fx", "fx-handle", "//x.example"]}])
    assert got == [("Organization.sameAs", "fx-handle"), ("Organization.sameAs", "//x.example")]


def test_the_site_name_must_agree_where_the_page_states_it():
    head = '<meta property="og:site_name" content="Fixture Shop">'
    assert "ENTITY_NAME_MISMATCH" in rules(page(head=head + ld({"@type": "Organization", "name": "Other Works Ltd"})))
    assert "ENTITY_NAME_MISMATCH" not in rules(page(head=head + ld({"@type": "Organization", "name": "Fixture Shop Pvt Ltd"})))
    two = ld({"@graph": [{"@type": "Organization", "name": "Partner One"}, {"@type": "Organization", "name": "Partner Two"}]})
    assert "ENTITY_NAME_MISMATCH" not in rules(page(head=head + two))      # several organisations: no claim about the site


# ------------------------------------------------------------------ accessibility and machine readability
def test_main_landmark():
    assert "MAIN_LANDMARK_MISSING" in rules("<html><body><div><p>Text</p></div></body></html>")
    assert "MAIN_LANDMARK_MISSING" not in rules('<html><body><div role="main"><p>Text</p></div></body></html>')
    assert "MAIN_LANDMARK_MISSING" not in rules("<html><body></body></html>")               # nothing shown


def test_form_fields_need_a_label_of_some_kind():
    body = ('<form><input name="q"><label for="e">Email</label><input id="e" type="email"><input type="hidden" name="t">'
            '<label>Phone <input name="p"></label><input name="z" placeholder="Zip"><input aria-label="City" name="c">'
            '<select name="s"></select><textarea title="Notes"></textarea><input type="submit" value="Go"></form>')
    facts = {}
    s, v, ex = rules(page(body), facts)["FORM_FIELD_NO_LABEL"]
    assert ex == ["<input name='q'>", "<select name='s'>"] and facts["fields"] == 7


def test_buttons_need_a_name():
    body = ('<button class="icon"><svg><path d="M0"/></svg></button><button aria-label="Close">x</button>'
            '<button>Go</button><button><svg><title>Search</title></svg></button>'
            '<button><img src="/i.png" alt="Cart"></button><button title="Menu"></button>')
    facts = {}
    assert rules(page(body), facts)["BUTTON_NO_NAME"][2] == ["<button class='icon'>"] and facts["buttons"] == 6


def test_a_clean_page_has_nothing_to_report_and_says_what_applied():
    facts = {}
    assert rules(page("<h2>What is it?</h2><p>A kettle for the test suite.</p>"), facts) == {}
    # + SECRET_IN_PAGE (qc6.ruleset_page_checks), which is judged on every HTML page
    assert set(A.applicable(facts)) == {"QUESTION_HEADING_NO_ANSWER", "MAIN_LANDMARK_MISSING", "SECRET_IN_PAGE"}


def test_scripts_and_comments_are_not_page_text():
    html = page("<h2>What is it?</h2><!-- <p>hidden words here</p> --><script>var a = 'some words here';</script>")
    assert "QUESTION_HEADING_NO_ANSWER" in rules(html)


def test_odd_input_never_raises():
    for html in ("", "<html", ld("not json"), "<script type='application/ld+json'>{bad</script>", "<h2>?</h2>" * 3):
        A.scan(html, "https://shop.test/", facts={})


# ------------------------------------------------------------------ crawler access (robots.txt)
def _lint(text):
    return [(r, s) for r, s, _f in robots_check.lint({"url": "https://shop.test/robots.txt", "status": 200, "text": text,
                                                       "bytes": len(text)}) if r in ROBOTS_NEW]


def test_a_search_engine_group_that_blocks_the_site_is_reported():
    assert _lint("User-agent: *\nAllow: /\n\nUser-agent: Bingbot\nDisallow: /\nSitemap: https://shop.test/s.xml\n") == \
        [("SEARCH_ENGINE_BLOCKED", "Bingbot")]


def test_ai_crawlers_blocked_by_their_own_group_are_told_one_by_one():
    got = _lint("User-agent: *\nAllow: /\n\nUser-agent: GPTBot\nUser-agent: ClaudeBot\nDisallow: /\n\n"
                "User-agent: OAI-SearchBot\nAllow: /\n")
    assert got == [("AI_CRAWLER_BLOCKED", "GPTBot"), ("AI_CRAWLER_BLOCKED", "ClaudeBot")]


def test_a_partial_block_or_the_star_group_is_not_crawler_access():
    assert _lint("User-agent: GPTBot\nDisallow: /private/\n") == []
    star = robots_check.lint({"url": "https://shop.test/robots.txt", "status": 200, "text": "User-agent: *\nDisallow: /\n",
                              "bytes": 24})
    assert "ROBOTS_TXT_BLOCKS_SITE" in {r for r, _s, _f in star} and not {r for r, _s, _f in star} & set(ROBOTS_NEW)


def test_no_robots_file_blocks_nobody():
    assert robots_check.lint({"url": "https://shop.test/robots.txt", "status": 404, "text": ""}) == []


# ------------------------------------------------------------------ registration
def test_the_rules_are_registered_unscored_with_a_checker_component_and_seo_element():
    for r in A.RULES + ROBOTS_NEW:
        assert r in RULES and r in RC.RULE_CHECKER and not scored(r), r
        assert component(r) != "Other", r
    assert {RC.RULE_CHECKER[r] for r in A.RULES} == {"answer_scan"}
    assert {RC.RULE_CHECKER[r] for r in ROBOTS_NEW} == {"robots_lint"}
    assert set(A.APPLIES) == set(A.RULES)
    assert {S.CATEGORY_OF.get(r) for r in ("SCHEMA_DATE_INVALID", "FAQ_SCHEMA_NOT_VISIBLE", "ENTITY_NAME_MISMATCH")} == {"schema"}
    assert {S.CATEGORY_OF.get(r) for r in ("QUESTION_HEADING_NO_ANSWER", "ARTICLE_AUTHOR_MISSING")} == {"content"}
    assert RULES["SEARCH_ENGINE_BLOCKED"].severity == "high" and RULES["AI_CRAWLER_BLOCKED"].severity == "low"


def test_a_check_recorded_before_the_rules_shows_them_not_tested():
    base = {"modes": {}, "listed": set(), "relations": 2, "whole": True, "spot": False, "rules": 1}
    args = dict(url="https://shop.test/p/1", found=None, local={}, page_outcome=None, capped=set(), inconclusive_links=False)
    assert S.rule_state("QUESTION_HEADING_NO_ANSWER", record=base, **args) == (S.NOT_TESTED, "rule_newer")
    assert S.rule_state("QUESTION_HEADING_NO_ANSWER", record={**base, "rules": S.RULES_VERSION}, **args) == (S.PASS, None)
    assert S.rule_state("HEAD_VALUE_UNFILLED", record=base, **args) == (S.PASS, None)     # earlier rules: as before


# ------------------------------------------------------------------ a real check
ROBOTS = ("User-agent: *\nAllow: /\n\nUser-agent: Bingbot\nDisallow: /\n\nUser-agent: GPTBot\nDisallow: /\n\n"
          "Sitemap: /sitemap.xml\n")


@pytest.fixture(scope="module")
def env(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("ans"))
    faq = ld({"@type": "FAQPage", "mainEntity": {"@type": "Question", "name": "Does it whistle?",
                                                 "acceptedAnswer": {"@type": "Answer", "text": "Yes, loudly."}}})
    pages = [{"body": "<h2>Is it safe?</h2>"},                                           # 0 unanswered question
             {"extra_head": faq},                                                         # 1 FAQ not on the page
             {"extra_head": ld({"@type": "BlogPosting", "headline": "Kettles"})},         # 2 article: no author, date
             {"extra_head": ld({"@type": "Article", "author": "A", "datePublished": "01/05/2026"})},   # 3 bad date
             {"body": '<form><input name="q"></form><button class="x"></button>'},        # 4 field, button
             {"body": "<h2>Is it safe?</h2><p>Yes, it switches off when dry.</p>"}]      # 5 clean
    shop = FixtureShop(pages, robots=ROBOTS)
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


def test_a_check_reports_them_unscored_with_what_applied(env):
    import asyncpg
    from qc6.db.pool import _init
    from qc6.settings import settings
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
        rows = await pool.fetch("""SELECT f.rule, f.subject, fd.page_url FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                                   WHERE f.site_id = $1 AND fd.run_id = $2""", sid, rid)
        await pool.close()
        return st, rows
    status, rows = asyncio.run(run())
    assert status == "completed"
    pages_of = {}
    for r in rows:
        pages_of.setdefault(r["rule"], set()).add(r["page_url"].rsplit("/", 1)[-1])
    assert pages_of["QUESTION_HEADING_NO_ANSWER"] == {"0"}
    assert pages_of["FAQ_SCHEMA_NOT_VISIBLE"] == {"1"}
    assert pages_of["ARTICLE_AUTHOR_MISSING"] == pages_of["ARTICLE_DATE_MISSING"] == {"2"}
    assert pages_of["SCHEMA_DATE_INVALID"] == {"3"}
    assert pages_of["FORM_FIELD_NO_LABEL"] == pages_of["BUTTON_NO_NAME"] == {"4"}
    assert "MAIN_LANDMARK_MISSING" not in pages_of                                    # every page has <main>
    robots = {(r["rule"], r["subject"]) for r in rows if r["rule"] in ROBOTS_NEW}
    assert robots == {("SEARCH_ENGINE_BLOCKED", "Bingbot"), ("AI_CRAWLER_BLOCKED", "GPTBot")}

    listed = c.get(f"/api/v2/sites/{sid}/fixes?view=all").json()
    mine = [r for r in listed.get("fixes", listed.get("items", [])) if r.get("rule") in A.RULES + ROBOTS_NEW]
    assert mine and all(r["scored"] is False for r in mine)

    db = os.path.join(settings.data_dir, "runs", str(rid), "coverage.db")
    con = sqlite3.connect(db)
    import json
    meta = {k: json.loads(v) for k, v in con.execute("SELECT k, v FROM qc_seo_judged_meta")}
    con.close()
    app_ = meta["applicable"]
    assert meta["rules"] == S.RULES_VERSION and app_["pages"] == 6
    assert app_["rules"]["QUESTION_HEADING_NO_ANSWER"] == 2 and app_["rules"]["FAQ_SCHEMA_NOT_VISIBLE"] == 1
    assert app_["rules"]["ARTICLE_AUTHOR_MISSING"] == 2 and app_["rules"]["FORM_FIELD_NO_LABEL"] == 1
    assert app_["rules"]["MAIN_LANDMARK_MISSING"] == 6 and app_["rules"]["ENTITY_NAME_MISMATCH"] == 0
