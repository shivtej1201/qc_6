"""SEO-1a: per-page SEO status (PASS / WARNING / FAIL / NOT_TESTED / NOT_APPLICABLE) and the Problems element filter.

The states are read from a check's findings and the record the coverage worker keeps of what verification judged
(qc6.seo_status). The key property: the page view never says PASS where fix verification held or kept a fix, and a
fix that a check verified shows PASS (or not applicable) on its pages in that check.
"""
import asyncio
import json
import os
import sqlite3

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import seo_status as S  # noqa: E402
from qc6.domain import rule_checkers as RC  # noqa: E402
from qc6.domain.rules import RULES  # noqa: E402

URL = "https://www.example.com/p"


# ------------------------------------------------------------------ the catalogue
def test_twelve_elements_cover_known_rules_once():
    assert len(S.CATEGORIES) == 12 and len(set(S.CATEGORY_KEYS)) == 12
    every = [r for c in S.CATEGORIES for r in c.rules]
    assert len(every) == len(set(every)) == len(S.SEO_RULES) == 169     # + HEAD_VALUE_UNFILLED, IMAGE_ALT_IS_FILENAME (WI),
    # + 7 SEO / GEO / AEO rules (qc6.answer_checks: structured data and content), + 6 structured data rules of its
    # backlog (qc6.ruleset_page_checks), + 12 commerce / local / video / audio rules (qc6.ruleset_schema_checks),
    # + TERM_REPEATED (content) and IMAGE_FILENAME_UNINFORMATIVE (images) (qc6.ruleset_trust_checks)
    assert set(every) <= set(RULES) and set(every) <= set(RC.RULE_CHECKER)      # no invented rules
    assert {"TITLE_MISSING", "CANONICAL_MULTIPLE", "IMAGE_ALT_MISSING", "HREFLANG_NO_RETURN_LINK"} <= set(every)
    assert not {"SECURITY_NO_HSTS", "PAGE_WEIGHT_HEAVY", "LAYOUT_SHIFT"} & set(every)   # not SEO elements


def test_category_filter_includes_generic_v5_subjects():
    rules, subjects = S.rules_of_category("images")
    assert "IMAGE_ALT_MISSING" in rules and subjects                                  # e.g. V5 image codes
    assert all(S.RULE_OF_CODE[s] in rules for s in subjects)
    assert S.effective_rule("PAGE_CHECK", subjects[0]) in rules
    assert S.effective_rule("TITLE_MISSING", "anything") == "TITLE_MISSING"


# ------------------------------------------------------------------ one rule's state
REC = {"version": 1, "whole": True, "spot": False, "cut": "", "pages_without_answer": 0, "robots_blocked_pages": 0,
       "images": True, "modes": {}, "listed": set(), "outcome": None}
LOCAL = {"record": REC, "facts": {"hreflang_count": 2, "canonical_href": "https://www.example.com/other"},
         "scan": {"images": 3, "rel_prev": "", "rel_next": "x", "canonical": ""}, "content_type": "text/html"}


def state(rule, found=None, record=REC, local=LOCAL, outcome=None, capped=(), links=False):
    return S.rule_state(rule, URL, found, record, local, outcome, set(capped), links)


@pytest.mark.parametrize("sev, want", [("critical", S.FAIL), ("high", S.FAIL), ("medium", S.WARNING), ("low", S.WARNING)])
def test_a_finding_is_fail_or_warning_by_severity(sev, want):
    assert state("TITLE_MISSING", {"severity": sev}) == (want, None)
    assert state("TITLE_MISSING", {"severity": sev}, record=None, outcome="http_5xx")[0] == want   # findings always win


def test_pass_only_when_judged():
    assert state("TITLE_MISSING") == (S.PASS, None)
    assert state("TITLE_MISSING", record=None) == (S.NOT_TESTED, "not_recorded")              # old checks never PASS


@pytest.mark.parametrize("outcome, want", [("removed", (S.NOT_APPLICABLE, "removed")), ("http_5xx", (S.NOT_TESTED, "unknown")),
                                           ("fetch_failed", (S.NOT_TESTED, "fetch_failed")),
                                           ("robots_blocked", (S.NOT_TESTED, "robots_blocked")),
                                           ("not_parsed", (S.NOT_TESTED, "not_parsed"))])
def test_page_without_a_conclusive_answer(outcome, want):
    assert state("TITLE_MISSING", outcome=outcome) == want


def test_incomplete_scan_recorded_by_the_worker():
    rec = {**REC, "outcome": "checks_incomplete"}
    assert state("H2_MISSING", record=rec) == (S.NOT_TESTED, "checks_incomplete")


def test_not_html_is_not_applicable():
    assert state("TITLE_MISSING", local={**LOCAL, "content_type": "application/pdf"}) == (S.NOT_APPLICABLE, "not_html")


def test_images_off_is_never_pass():
    rec = {**REC, "images": False}
    assert state("IMAGE_ALT_MISSING", record=rec) == (S.NOT_TESTED, "images_off")
    assert state("BROKEN_IMAGE", record=rec) == (S.NOT_TESTED, "images_off")
    assert state("IMAGE_DIMENSIONS_MISSING", record=rec) == (S.PASS, None)          # from the page scan, not the image audit
    no_img = {**LOCAL, "scan": {**LOCAL["scan"], "images": 0}}
    assert state("IMAGE_ALT_MISSING", record=rec, local=no_img) == (S.NOT_APPLICABLE, "no_images")


@pytest.mark.parametrize("rec, why", [({"spot": True, "whole": False}, "spot"), ({"whole": False}, "cut"),
                                      ({"pages_without_answer": 3}, "site_incomplete")])
def test_site_wide_rules_need_a_whole_answered_check(rec, why):
    r = {**REC, **rec}
    assert state("TITLE_DUPLICATE", record=r) == (S.NOT_TESTED, why)
    assert state("CANONICAL_TO_BROKEN", record=r) == (S.NOT_TESTED, why)             # site-dependent too
    assert state("TITLE_MISSING", record=r) == (S.PASS, None)                         # the page's own rules still pass


def test_robots_blocked_pages_hold_content_comparisons_only():
    r = {**REC, "robots_blocked_pages": 2}
    assert state("TITLE_DUPLICATE", record=r) == (S.NOT_TESTED, "robots_blocked_pages")
    assert state("ORPHAN_PAGE", record=r) == (S.PASS, None)


def test_recorded_rule_coverage():
    assert state("ORPHAN_PAGE", record={**REC, "modes": {"ORPHAN_PAGE": "none"}}) == (S.NOT_TESTED, "checker_not_run")
    only = {**REC, "modes": {"H2_MISSING": "only"}}
    assert state("H2_MISSING", record=only) == (S.NOT_TESTED, "page_not_covered")
    assert state("H2_MISSING", record={**only, "listed": {"H2_MISSING"}}) == (S.PASS, None)
    exc = {**REC, "modes": {"H2_MISSING": "except"}}
    assert state("H2_MISSING", record=exc) == (S.PASS, None)
    assert state("H2_MISSING", record={**exc, "listed": {"H2_MISSING"}}) == (S.NOT_TESTED, "page_not_covered")
    assert state("LINK_TO_NOINDEX", record={**REC, "modes": {"LINK_TO_NOINDEX": "only"}}) == (S.NOT_TESTED, "link_targets_not_fetched")
    assert state("GOOGLE_NOT_INDEXED", record={**REC, "modes": {"GOOGLE_NOT_INDEXED": "none"}}) == (S.NOT_TESTED, "integration_off")


def test_product_fields_without_product_data_are_not_applicable():
    r = {**REC, "modes": {"PRODUCT_PRICE_MISSING": "only"}}
    assert state("PRODUCT_PRICE_MISSING", record=r) == (S.NOT_APPLICABLE, "no_product")
    assert state("PRODUCT_PRICE_MISSING", record=r, local={**LOCAL, "scan": None}) == (S.NOT_TESTED, "page_not_covered")


def test_absent_elements_are_not_applicable():
    assert state("HREFLANG_NO_X_DEFAULT", local={**LOCAL, "facts": {**LOCAL["facts"], "hreflang_count": 0}}) == (S.NOT_APPLICABLE, "no_hreflang")
    assert state("PAGINATION_REL_INVALID", local={**LOCAL, "scan": {**LOCAL["scan"], "rel_next": ""}}) == (S.NOT_APPLICABLE, "no_pagination")
    self_canon = {**LOCAL, "facts": {**LOCAL["facts"], "canonical_href": URL + "/"}}
    assert state("CANONICAL_TO_BROKEN", local=self_canon) == (S.NOT_APPLICABLE, "no_canonical_target")
    assert state("CANONICAL_TO_BROKEN") == (S.PASS, None)
    assert state("HTML_LANG_MISSING", local={**LOCAL, "facts": {"hreflang_count": 0}}) == (S.PASS, None)


def test_unverified_link_targets_and_capped_examples():
    assert state("BROKEN_LINK", links=True) == (S.NOT_TESTED, "link_targets_unverified")
    assert state("LINK_NO_ANCHOR_TEXT", links=True) == (S.PASS, None)
    assert state("TITLE_DUPLICATE", capped={"TITLE_DUPLICATE"}) == (S.NOT_TESTED, "too_many_pages")


# ------------------------------------------------------------------ one element's state
def rows(*states, rule="X"):
    return [{"rule": rule, "state": s} for s in states]


@pytest.mark.parametrize("states, want", [
    ((S.PASS, S.FAIL, S.WARNING), S.FAIL), ((S.PASS, S.WARNING, S.NOT_TESTED), S.WARNING), ((S.PASS, S.NOT_TESTED), S.NOT_TESTED),
    ((S.PASS, S.NOT_APPLICABLE), S.PASS), ((S.NOT_APPLICABLE,), S.NOT_APPLICABLE),
])
def test_element_state(states, want):
    assert S.category_state(rows(*states)) == want


def test_optional_integration_does_not_hold_the_element():
    assert S.category_state([{"rule": "TITLE_MISSING", "state": S.PASS}, {"rule": "GOOGLE_NOT_INDEXED", "state": S.NOT_TESTED}]) == S.PASS
    assert S.category_state([{"rule": "GOOGLE_NOT_INDEXED", "state": S.NOT_TESTED}]) == S.NOT_TESTED


def test_derive_maps_generic_findings_and_lists_them():
    code = next(c for c, r in S.RULE_OF_CODE.items() if r == "IMAGE_ALT_MISSING")
    f = {"fix_id": 7, "rule": "PAGE_CHECK", "fix_subject": code, "severity": "medium", "status": "open", "title": "Alt",
         "subject": "", "evidence": {"detail": "img.png"}, "texts": {}}
    cards = {c["key"]: c for c in S.derive(URL, {"http_status": 200}, [f], LOCAL, set(), None)}
    img = cards["images"]
    assert img["state"] == S.WARNING and len(cards) == 12
    r = next(x for x in img["rules"] if x["rule"] == "IMAGE_ALT_MISSING")
    assert r["findings"][0]["fix_id"] == 7 and r["findings"][0]["detail"] == "img.png"
    assert img["finding_count"] == 1 and img["severity"] == "medium" and r["outcome"] == "evaluated"
    assert img["recommendations"] == [{"fix_id": 7, "severity": "medium", "text": RULES["IMAGE_ALT_MISSING"].fix,
                                       "why": RULES["IMAGE_ALT_MISSING"].why}]     # the rule's own text, no fixes.texts
    assert cards["title"]["state"] == S.PASS and cards["title"]["counts"][S.PASS] == 8
    assert [a["label"] for a in cards["response"]["actual"]] == ["HTTP status", "Final address"]


# ------------------------------------------------------------------ the record
def _read(db, url):
    return S._read_local(str(db), url)["record"]


def test_record_round_trip_keeps_the_smaller_list(tmp_path):
    db = tmp_path / "coverage.db"
    pages = [f"{URL}/{i}" for i in range(10)]
    S.store_judged(str(db), pages=pages, rule_pages={"A": set(pages[:2]), "B": set(pages[:9]), "C": set(), "D": set(pages),
                                                     "E": {"https://elsewhere/robots.txt"}},
                   outcomes={pages[5]: "checks_incomplete"}, whole=True, spot=False, cut=None, images=False)
    c = sqlite3.connect(db)
    n = dict(c.execute("SELECT rule, count(*) FROM qc_seo_judged_rules WHERE page_url <> '' GROUP BY rule").fetchall())
    c.close()
    assert n == {"A": 2, "B": 1}                                       # 'only 2' and 'all except 1', never 10 rows
    r0, r1, r5, r9 = (_read(db, p) for p in (pages[0], pages[1], pages[5], pages[9]))
    assert r0["modes"] == {"A": "only", "B": "except", "C": "none", "D": "all", "E": "none"}
    assert "A" in r0["listed"] and "B" not in r0["listed"] and "B" in r9["listed"]
    assert r5["outcome"] == "checks_incomplete" and r1["outcome"] is None and r0["images"] is False
    S.store_judged(str(db), pages=pages, rule_pages={}, outcomes={}, whole=False, spot=True, cut=None, images=True)
    again = _read(db, pages[0])
    assert again["modes"] == {} and again["spot"] is True and again["outcome"] is None      # rewritten, not appended


def test_failed_write_leaves_no_partial_record(tmp_path):
    db = tmp_path / "coverage.db"
    S.store_judged(str(db), pages=[URL], rule_pages={"A": set()}, outcomes={}, whole=True, spot=False, cut=None, images=True)
    with pytest.raises(sqlite3.ProgrammingError):
        S.store_judged(str(db), pages=[URL], rule_pages={"A": {URL}}, outcomes={URL: object()}, whole=True, spot=False,
                       cut=None, images=True)
    assert _read(db, URL)["modes"] == {"A": "none"}                    # the earlier record, intact
    S.drop_judged(str(db))
    assert _read(db, URL) is None


def test_record_of_another_version_is_ignored(tmp_path):
    db = tmp_path / "coverage.db"
    S.store_judged(str(db), pages=[URL], rule_pages={}, outcomes={}, whole=True, spot=False, cut=None, images=True)
    c = sqlite3.connect(db)
    c.execute("UPDATE qc_seo_judged_meta SET v = '99' WHERE k = 'version'")
    c.commit()
    c.close()
    assert _read(db, URL) is None


def test_pages_linking_unfetched(tmp_path):
    import duckdb
    p = str(tmp_path / "links.parquet")
    con = duckdb.connect()
    con.execute(f"""COPY (SELECT * FROM (VALUES ('/a', '/b', NULL, 'anchor', 'internal'), ('/a', '/x', '/b', 'anchor', 'internal'),
                       ('/c', '/missing', NULL, 'anchor', 'internal'), ('/d', '/missing', NULL, 'image', 'internal'),
                       ('/e', 'https://out', NULL, 'anchor', 'external'))
                     AS t(source_page_url, url, final_url, kind, scope)) TO '{p}' (FORMAT PARQUET)""")
    con.close()
    assert S.pages_linking_unfetched(p, {"/a", "/b", "/c"}) == {"/c"}     # a redirect that lands on a fetched page is fine
    assert S.pages_linking_unfetched(str(tmp_path / "none.parquet"), set()) is None


def _own_db(tmp_path, monkeypatch, run_id=1):
    """The check's own coverage.db under data_dir/runs/<id>/ (the only database the worker writes the record into)."""
    from qc6.settings import settings
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    d = tmp_path / "runs" / str(run_id)
    d.mkdir(parents=True, exist_ok=True)
    return str(d / "coverage.db")


def _record(db, rule_pages, outcomes=None, fetched=None, errors=None, run_id=1, pages=(URL,)):
    from qc6.workers import coverage
    coverage._record_judged(run_id, db, pages=list(pages), rule_pages=rule_pages, outcomes=outcomes or {}, whole=True,
                            spot=False, cut=None, images=True, fetched=fetched, checker_errors=errors or {})


def test_worker_record_works_on_a_copy(tmp_path, monkeypatch):
    db = _own_db(tmp_path, monkeypatch)
    rule_pages = {"H2_MISSING": {URL}}
    before = json.dumps({k: sorted(v) for k, v in rule_pages.items()})
    _record(db, rule_pages)
    assert json.dumps({k: sorted(v) for k, v in rule_pages.items()}) == before          # verification's sets untouched
    rec = _read(db, URL)
    assert rec["modes"]["LINK_TO_NOINDEX"] == "none" and rec["modes"]["H2_MISSING"] == "all"


def test_worker_record_failure_removes_the_record(tmp_path, monkeypatch):
    db = _own_db(tmp_path, monkeypatch)
    S.store_judged(db, pages=[URL], rule_pages={}, outcomes={}, whole=True, spot=False, cut=None, images=True)
    monkeypatch.setattr(S, "store_judged", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full")))
    _record(db, {}, fetched=set())
    assert _read(db, URL) is None                                       # never an old record standing in for this check


def test_worker_never_writes_into_another_database(tmp_path, monkeypatch):
    """The V5 importer runs the same post-crawl step with the V5 source database: nothing may be written there."""
    import hashlib
    _own_db(tmp_path, monkeypatch, run_id=1)
    other = tmp_path / "v5" / "coverage.db"
    other.parent.mkdir()
    c = sqlite3.connect(other)
    c.execute("CREATE TABLE on_page_seo_pages (source_page_url TEXT)")
    c.commit()
    c.close()
    digest = hashlib.sha256(other.read_bytes()).hexdigest()
    _record(str(other), {"H2_MISSING": {URL}}, errors={"semantic": "exception"})
    assert hashlib.sha256(other.read_bytes()).hexdigest() == digest
    assert _read(other, URL) is None


def test_worker_records_checker_errors(tmp_path, monkeypatch):
    db = _own_db(tmp_path, monkeypatch)
    _record(db, {"SEMANTIC_SIMILAR": set()}, errors={"semantic": "exception"})
    rec = _read(db, URL)
    assert rec["checker_errors"] == {"semantic": "exception"}
    local = {**LOCAL, "record": rec}
    assert S.rule_state("SEMANTIC_SIMILAR", URL, None, rec, local, None, set(), False) == (S.NOT_TESTED, "checker_error")
    assert S.rule_state("TITLE_MISSING", URL, None, rec, local, None, set(), False) == (S.PASS, None)


def test_link_target_rules_judged_only_where_every_target_was_fetched(tmp_path, monkeypatch):
    import duckdb
    from qc6 import facts
    db = _own_db(tmp_path, monkeypatch)
    a, b = URL + "/a", URL + "/b"
    os.makedirs(facts.facts_dir(1), exist_ok=True)
    p = os.path.join(facts.facts_dir(1), "links.parquet")
    con = duckdb.connect()
    con.execute(f"""COPY (SELECT * FROM (VALUES ('{a}', '{b}', NULL, 'anchor', 'internal'),
                                               ('{b}', '{URL}/never', NULL, 'anchor', 'internal'))
                     AS t(source_page_url, url, final_url, kind, scope)) TO '{p}' (FORMAT PARQUET)""")
    con.close()
    _record(db, {}, fetched={a, b}, pages=(a, b))
    ra, rb = _read(db, a), _read(db, b)
    assert ra["modes"]["LINK_TO_NOINDEX"] == "only" and "LINK_TO_NOINDEX" in ra["listed"]
    assert "LINK_TO_NOINDEX" not in rb["listed"]
    assert S.rule_state("LINK_TO_NOINDEX", b, None, rb, {}, None, set(), False) == (S.NOT_TESTED, "link_targets_not_fetched")


# ================================================================== real checks (PostgreSQL)
def _go(pg_pool, fn):
    async def main():
        pool = await pg_pool()
        try:
            return await fn(pool)
        finally:
            await pool.close()
    return asyncio.run(main())


@pytest.fixture(scope="module")
def world(migrated, tmp_path_factory):
    """Four checks of a small site: whole (a page without a title), the page down (503), the page fixed, a spot check."""
    import asyncpg
    from spider_site import SpiderSite, page
    from qc6 import services
    from qc6.db.pool import _init
    from qc6.settings import settings
    from qc6.workers.runner import CLAIM_SQL, execute_run
    old_dir = settings.data_dir
    settings.data_dir = str(tmp_path_factory.mktemp("seo1a"))
    html = {"Content-Type": "text/html; charset=utf-8"}
    no_title = '<!doctype html><html lang="en"><head><meta charset="utf-8"></head><body><h1>Flaky</h1><p>' + "words " * 60 + "</p></body></html>"
    site = SpiderSite(sitemap=False, extra={"/c": (200, html, page("C", [("/flaky", "flaky")])), "/flaky": (200, html, no_title)})
    site.__enter__()

    async def check(pool, sid, opts):
        await pool.execute("UPDATE runs SET status = 'cancelled' WHERE status IN ('queued', 'running', 'pausing')")
        rid = await services.start_run(pool, sid, "coverage", opts)
        assert await pool.fetchval(CLAIM_SQL, "w-seo1a") == rid
        await execute_run(pool, rid)
        st = await pool.fetchrow("SELECT status, error FROM runs WHERE id = $1", rid)
        assert st["status"] == "completed", st["error"]
        return rid

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        ws = await services.create_workspace(pool, "Seo Co", "lead@seo1a.test", "Sam")
        sid = await services.create_site(pool, ws["workspace_id"], "Seo", site.base,
                                         {"rate_rps": 50, "scope": {"exclude": ["/skip/*"]}, "spider": True})
        flaky = site.base + "/flaky"
        r1 = await check(pool, sid, {"images": False})
        site.pages["/flaky"] = (503, html, "<h1>down</h1>")
        r2 = await check(pool, sid, {"images": False})
        site.pages["/flaky"] = (200, html, page("Flaky fixed", []))
        r3 = await check(pool, sid, {"images": False})
        r4 = await check(pool, sid, {"images": False, "urls": [site.base + "/c", flaky],
                                     "spot": {"label": "two pages", "source": "test", "count": 2}})
        urls = [r["url"] for r in await pool.fetch("SELECT url FROM pages WHERE run_id = $1", r1)]
        await pool.close()
        return {"site": sid, "runs": (r1, r2, r3, r4), "flaky": flaky, "base": site.base, "urls": urls}
    w = asyncio.run(seed())
    yield w
    site.__exit__(None, None, None)
    settings.data_dir = old_dir


def _status(pool, run_id, url):
    from qc6.settings import settings
    return S.page_status(pool, run_id, url, os.path.join(settings.data_dir, "runs", str(run_id), "coverage.db"))


def _states(view):
    return {r["rule"]: (r["state"], r["reason"]) for c in view["categories"] for r in c["rules"]}


def test_every_check_writes_its_record(world, pg_pool):
    async def body(pool):
        return [await _status(pool, r, world["base"] + "/c") for r in world["runs"]]
    views = _go(pg_pool, body)
    assert all(v["recorded"] for v in views)
    assert [v["check"]["spot"] for v in views] == [False, False, False, True]


def test_findings_are_fail_or_warning_and_nothing_with_a_finding_passes(world, pg_pool):
    r1 = world["runs"][0]

    async def body(pool):
        out = []
        for u in world["urls"]:
            v = await _status(pool, r1, u)
            found = {S.effective_rule(f["rule"], f["fix_subject"]): f["severity"]
                     for f in await pool.fetch("""SELECT f.rule, f.subject AS fix_subject, f.severity FROM findings fd
                                                  JOIN fixes f ON f.id = fd.fix_id WHERE fd.run_id = $1 AND fd.page_url = $2""", r1, u)}
            out.append((u, v, found))
        return out
    seen_fail = False
    for u, v, found in _go(pg_pool, body):
        st = _states(v)
        for rule, sev in found.items():
            if rule in st:
                assert st[rule][0] == (S.FAIL if sev in ("critical", "high") else S.WARNING), (u, rule)
                seen_fail = True
        for rule in ("IMAGE_ALT_MISSING", "BROKEN_IMAGE"):           # images were off: never a pass
            assert st[rule][0] in (S.NOT_TESTED, S.NOT_APPLICABLE), (u, rule, st[rule])
    assert seen_fail


def test_pages_without_an_answer(world, pg_pool):
    r1 = world["runs"][0]

    async def body(pool):
        return await _status(pool, r1, world["base"] + "/gone"), await _status(pool, r1, world["base"] + "/oops")
    gone, oops = _go(pg_pool, body)
    assert gone is not None and oops is not None
    assert {s for s, why in _states(gone).values() if s not in (S.FAIL, S.WARNING)} == {S.NOT_APPLICABLE}
    assert {why for s, why in _states(gone).values() if s == S.NOT_APPLICABLE} == {"removed"}
    assert S.PASS not in {s for s, _ in _states(oops).values()}
    assert {why for s, why in _states(oops).values() if s == S.NOT_TESTED} == {"unknown"}       # http 5xx


def test_view_agrees_with_fix_verification(world, pg_pool):
    """For each later check: a fix it verified shows PASS / not applicable on every page it was last found on; a fix it
    kept (not found, but not verified) shows NOT_TESTED on at least one of them. Never PASS where verification held."""
    runs = world["runs"][:3]

    async def body(pool):
        cases = []
        for prev, cur in zip(runs, runs[1:]):
            fixes = await pool.fetch("""SELECT f.id, f.rule, f.subject, array_agg(DISTINCT fd.page_url) AS pages FROM fixes f
                                        JOIN findings fd ON fd.fix_id = f.id AND fd.run_id = $1
                                        WHERE NOT EXISTS (SELECT 1 FROM findings x WHERE x.fix_id = f.id AND x.run_id = $2)
                                        GROUP BY f.id""", prev, cur)
            for f in fixes:
                rule = S.effective_rule(f["rule"], f["subject"])
                if rule not in S.CATEGORY_OF:
                    continue
                verified = await pool.fetchval("SELECT count(*) FROM fix_events WHERE fix_id = $1 AND run_id = $2 AND kind = 'verified'",
                                               f["id"], cur)
                states = []
                for p in f["pages"]:
                    v = await _status(pool, cur, p)
                    states.append(_states(v)[rule][0] if v else None)
                cases.append((cur, rule, bool(verified), states))
        return cases
    cases = _go(pg_pool, body)
    assert any(v for _, _, v, _ in cases) and any(not v for _, _, v, _ in cases), cases     # both kinds occur
    for cur, rule, verified, states in cases:
        if verified:
            assert all(s in (S.PASS, S.NOT_APPLICABLE) for s in states), (cur, rule, states)
        else:
            assert S.NOT_TESTED in states and S.PASS not in states, (cur, rule, states)


def test_outage_then_fixed(world, pg_pool):
    r1, r2, r3, _ = world["runs"]

    async def body(pool):
        return [await _status(pool, r, world["flaky"]) for r in (r1, r2, r3)]
    v1, v2, v3 = _go(pg_pool, body)
    assert _states(v1)["TITLE_MISSING"][0] in (S.FAIL, S.WARNING)
    assert _states(v2)["TITLE_MISSING"] == (S.NOT_TESTED, "unknown")         # 503: nothing known about the title
    assert _states(v3)["TITLE_MISSING"] == (S.PASS, None)


def test_spot_check_does_not_pass_site_wide_rules(world, pg_pool):
    r4 = world["runs"][3]

    async def body(pool):
        return await _status(pool, r4, world["base"] + "/c")
    st = _states(_go(pg_pool, body))
    assert st["TITLE_DUPLICATE"] == (S.NOT_TESTED, "spot") and st["ORPHAN_PAGE"][1] in ("spot", "checker_not_run")
    assert st["TITLE_MISSING"][0] in (S.PASS, S.FAIL, S.WARNING)


def test_history_is_stable_and_old_checks_never_pass(world, pg_pool):
    from qc6.settings import settings
    r1 = world["runs"][0]
    db = os.path.join(settings.data_dir, "runs", str(r1), "coverage.db")

    async def body(pool):
        return await _status(pool, r1, world["flaky"])
    first = _go(pg_pool, body)
    assert _go(pg_pool, body) == first                                    # later checks don't change check 1's view
    tmp = db + ".bak"
    import shutil
    shutil.copyfile(db, tmp)
    try:
        S.drop_judged(db)                                                 # a check made before the record existed
        old = _go(pg_pool, body)
    finally:
        shutil.move(tmp, db)
    assert old["recorded"] is False
    states = {s for s, _ in _states(old).values()}
    assert S.PASS not in states and states <= {S.FAIL, S.WARNING, S.NOT_TESTED, S.NOT_APPLICABLE}
    assert _states(old)["TITLE_MISSING"] == _states(first)["TITLE_MISSING"]   # its findings still show


def test_page_view_speed(world, pg_pool):
    import time
    r1 = world["runs"][0]

    async def body(pool):
        await _status(pool, r1, world["flaky"])
        t = time.perf_counter()
        for _ in range(10):
            await _status(pool, r1, world["flaky"])
        return (time.perf_counter() - t) / 10
    assert _go(pg_pool, body) < 0.05


# ------------------------------------------------------------------ API
@pytest.fixture(scope="module")
def client(world):
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    with TestClient(app) as c:
        yield c


H = {"X-QC-User": "lead@seo1a.test"}


def test_page_seo_endpoint(world, client):
    sid, (r1, r2, r3, r4) = world["site"], world["runs"]
    r = client.get(f"/api/v2/sites/{sid}/page/seo", params={"url": world["flaky"]}, headers=H)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["run_id"] == r4 and [c["id"] for c in d["checks"]] == [r4, r3, r2, r1]          # newest first, spot included
    assert len(d["categories"]) == 12 and sum(d["totals"].values()) == 12
    old = client.get(f"/api/v2/sites/{sid}/page/seo", params={"url": world["flaky"], "run": r1}, headers=H).json()
    assert old["run_id"] == r1
    title = next(c for c in old["categories"] if c["key"] == "title")
    assert title["state"] in ("FAIL", "WARNING") and title["actual"][0]["label"] == "Title"
    assert client.get(f"/api/v2/sites/{sid}/page/seo", params={"url": world["base"] + "/nope"}, headers=H).status_code == 404
    assert client.get(f"/api/v2/sites/{sid}/page/seo", params={"url": world["flaky"], "run": 999999}, headers=H).status_code == 404
    assert client.get(f"/api/v2/sites/{sid}/page/seo", params={"url": world["flaky"]},
                      headers={"X-QC-User": "nobody@else.test"}).status_code in (401, 403, 404)


def test_problems_filter_by_element(world, client):
    sid = world["site"]
    every = client.get(f"/api/v2/sites/{sid}/fixes", params={"view": "all", "limit": 500}, headers=H).json()
    assert [c["key"] for c in every["categories"]] == list(S.CATEGORY_KEYS)
    total = 0
    for key in S.CATEGORY_KEYS:
        d = client.get(f"/api/v2/sites/{sid}/fixes", params={"view": "all", "limit": 500, "category": key}, headers=H).json()
        rules, subjects = S.rules_of_category(key)
        assert all(f["rule"] in rules or (f["rule"] in S.GENERIC_RULES and f["subject"] in subjects) for f in d["fixes"]), key
        assert d["counts"]["all"] == len(d["fixes"])
        total += len(d["fixes"])
    in_seo = [f for f in every["fixes"] if S.effective_rule(f["rule"], f["subject"]) in S.CATEGORY_OF]
    assert total == len(in_seo) > 0                                       # each SEO problem in exactly one element
    assert every["counts"]["all"] >= total
    assert client.get(f"/api/v2/sites/{sid}/fixes", params={"category": "nope"}, headers=H).status_code == 400


def test_problems_filter_by_element_includes_generic_v5_problems(world, client, pg_pool):
    """V5 problems imported in their generic PAGE_CHECK form are filed under the element their code belongs to."""
    code = next(c for c, r in S.RULE_OF_CODE.items() if r == "TITLE_MISSING")

    async def body(pool):
        from qc6 import services
        ws = await pool.fetchval("SELECT workspace_id FROM sites WHERE id = $1", world["site"])
        sid = await services.create_site(pool, ws, "Generic", "https://generic.example", {})
        for key, rule, subject, title in (("g1", "PAGE_CHECK", code, "Generic title"), ("g2", "PAGE_CHECK", "SOMETHING_ELSE", "Other"),
                                          ("g3", "TITLE_MISSING", "", "Own title")):
            await pool.execute("""INSERT INTO fixes (site_id, fix_key, rule, severity, dimension, scope, subject, title, source)
                                  VALUES ($1, $2, $3, 'high', 'seo', 'page', $4, $5, 'coverage')""", sid, key, rule, subject, title)
        return sid
    sid = _go(pg_pool, body)
    d = client.get(f"/api/v2/sites/{sid}/fixes", params={"view": "all", "category": "title"}, headers=H).json()
    assert sorted(f["title"] for f in d["fixes"]) == ["Generic title", "Own title"] and d["counts"]["all"] == 2
    # no finished check on this site: every SEO problem is NOT_TESTED (never PASS from no data), others have no status
    every = client.get(f"/api/v2/sites/{sid}/fixes", params={"view": "all"}, headers=H).json()
    got = {f["title"]: f["seo_status"] for f in every["fixes"]}
    assert got == {"Generic title": "NOT_TESTED", "Own title": "NOT_TESTED", "Other": None}
    nt = client.get(f"/api/v2/sites/{sid}/fixes", params={"view": "all", "seo_status": "NOT_TESTED"}, headers=H).json()
    assert sorted(f["title"] for f in nt["fixes"]) == ["Generic title", "Own title"] and nt["counts"]["all"] == 2


# ------------------------------------------------------------------ requirement A: what happened to each rule
@pytest.mark.parametrize("reason, outcome", [
    (None, "evaluated"), ("no_images", "evaluated"), ("no_hreflang", "evaluated"),
    ("link_targets_unverified", "unverified"), ("link_targets_not_fetched", "unverified"), ("too_many_pages", "unverified"),
    ("site_incomplete", "unverified"), ("robots_blocked_pages", "unverified"),
    ("checker_not_run", "skipped"), ("images_off", "skipped"), ("spot", "skipped"), ("page_not_covered", "skipped"),
    ("integration_off", "skipped"), ("http_5xx", "skipped"), ("fetch_failed", "skipped"),
    ("checker_error", "error"), ("checks_incomplete", "incomplete"), ("not_parsed", "incomplete"),
    ("removed", "not_applicable"), ("not_html", "not_applicable"), ("not_recorded", "not_recorded"),
])
def test_outcome_of_each_reason(reason, outcome):
    assert S.outcome_of(reason) == outcome


def test_only_a_rule_the_checker_judged_counts_as_evaluated():
    for reason in S.REASONS:
        assert S.outcome_of(reason) in S.OUTCOMES
        assert (S.outcome_of(reason) == "evaluated") == reason.startswith("no_"), reason


def test_a_checker_exception_is_never_pass():
    rec = {**REC, "checker_errors": {"semantic": "exception", "page_checks": "exception"}}
    assert state("SEMANTIC_SIMILAR", record=rec) == (S.NOT_TESTED, "checker_error")
    assert state("PAGINATION_REL_INVALID", record=rec) == (S.NOT_TESTED, "checker_error")
    assert state("SEMANTIC_SIMILAR", {"severity": "low"}, record=rec) == (S.WARNING, None)       # what it did find stands
    assert state("TITLE_MISSING", record=rec) == (S.PASS, None)                                  # other checkers unaffected


def test_cards_carry_outcome_per_rule():
    rec = {**REC, "checker_errors": {"semantic": "exception"}}
    cards = {c["key"]: c for c in S.derive(URL, {"http_status": 200}, [], {**LOCAL, "record": rec}, set(), None)}
    sem = next(r for r in cards["content"]["rules"] if r["rule"] == "SEMANTIC_SIMILAR")
    assert (sem["state"], sem["reason"], sem["outcome"]) == (S.NOT_TESTED, "checker_error", "error")
    assert cards["content"]["state"] == S.NOT_TESTED and cards["content"]["finding_count"] == 0
    assert cards["content"]["recommendations"] == [] and cards["content"]["severity"] is None
    ok = next(r for r in cards["title"]["rules"] if r["rule"] == "TITLE_MISSING")
    assert (ok["state"], ok["outcome"]) == (S.PASS, "evaluated")


# ------------------------------------------------------------------ requirement B: recommendations from the rules
def test_recommendations_come_from_the_fix_texts_worst_first_without_repeats():
    def f(i, rule, sev, texts):
        return {"fix_id": i, "rule": rule, "fix_subject": "", "severity": sev, "status": "open", "title": rule,
                "subject": "", "evidence": {}, "texts": texts}
    found = [f(1, "TITLE_TOO_LONG", "low", {}), f(2, "TITLE_MISSING", "high", {"fix": "Add a title to /p", "why": "Because"}),
             f(3, "TITLE_MISSING", "high", {"fix": "Add a title to /p", "why": "Because"})]
    title = next(c for c in S.derive(URL, {"http_status": 200}, found, LOCAL, set(), None) if c["key"] == "title")
    assert title["finding_count"] == 3 and title["severity"] == "high" and title["state"] == S.FAIL
    assert title["recommendations"] == [{"fix_id": 2, "severity": "high", "text": "Add a title to /p", "why": "Because"},
                                        {"fix_id": 1, "severity": "low", "text": RULES["TITLE_TOO_LONG"].fix,
                                         "why": RULES["TITLE_TOO_LONG"].why}]
    every = {r.fix for r in RULES.values()} | {"Add a title to /p"}
    assert all(x["text"] in every for x in title["recommendations"])               # nothing invented


# ------------------------------------------------------------------ requirement C: one problem's status (pure)
BULK = {**REC, "modes": {}, "listed_by_rule": {}, "outcomes": {}}


def fstate(rule="TITLE_MISSING", found=None, pages=(URL,), in_check=(URL,), bulk=BULK, outcomes=None, capped=(),
           inconclusive=(), pages_capped=False):
    return S.fix_state(rule, found, pages, set(in_check), bulk, outcomes or {}, set(capped), set(inconclusive), pages_capped)


def test_fix_state():
    assert fstate(rule="SECURITY_NO_HSTS") == (None, None)                                 # not an SEO element
    assert fstate(found="high") == (S.FAIL, None) and fstate(found="medium") == (S.WARNING, None)
    assert fstate() == (S.PASS, None)
    assert fstate(bulk=None) == (S.NOT_TESTED, "not_recorded")                             # old checks: never PASS
    assert fstate(pages=()) == (S.NOT_TESTED, "not_recorded")
    assert fstate(in_check=()) == (S.NOT_TESTED, "not_in_check")
    assert fstate(outcomes={URL: "http_5xx"})[0] == S.NOT_TESTED
    assert fstate(outcomes={URL: "removed"}) == (S.NOT_APPLICABLE, "removed")
    assert fstate(pages=(URL, URL + "/2"), in_check=(URL,)) == (S.NOT_TESTED, "not_in_check")  # one page unknown holds it
    assert fstate(bulk={**BULK, "checker_errors": {"v5_page": "exception"}}) == (S.NOT_TESTED, "checker_error")
    assert fstate(bulk={**BULK, "modes": {"TITLE_MISSING": "only"}}, pages_capped=True) == (S.NOT_TESTED, "too_many_pages")
    assert fstate(rule="TITLE_DUPLICATE", capped={"TITLE_DUPLICATE"}) == (S.NOT_TESTED, "too_many_pages")
    assert fstate(rule="BROKEN_LINK", inconclusive={URL}) == (S.NOT_TESTED, "link_targets_unverified")


def test_python_views_match_the_sql_views():
    from qc6 import repo
    for status in ("open", "in_progress", "fixed_pending_check", "verified", "wont_fix", "superseded"):
        for view, sql in repo.FIX_VIEWS.items():
            want = eval(sql.replace("status IN", "status in").replace("status =", "status =="), {"status": status}) \
                if sql != "true" else True
            assert repo.fix_in_view(view, status) == want, (view, status)


def test_problems_filter_by_seo_status(world, client, pg_pool):
    """The status of each problem in the latest finished check; the filter, alone and with the element filter, the view
    and paging, returns exactly those problems and counts them per view."""
    sid = world["site"]
    every = client.get(f"/api/v2/sites/{sid}/fixes", params={"view": "all", "limit": 500}, headers=H).json()
    assert every["seo_states"] == list(S.STATES) and every["seo_check"] == world["runs"][2]   # the spot check doesn't count
    by_state = {}
    for f in every["fixes"]:
        seo = S.effective_rule(f["rule"], f["subject"]) in S.CATEGORY_OF
        assert (f["seo_status"] is not None) == seo, f
        if seo:
            by_state.setdefault(f["seo_status"], []).append(f)
    assert {S.FAIL, S.PASS} <= set(by_state) or {S.WARNING, S.PASS} <= set(by_state), {k: len(v) for k, v in by_state.items()}
    for st in S.STATES:
        d = client.get(f"/api/v2/sites/{sid}/fixes", params={"view": "all", "limit": 500, "seo_status": st}, headers=H).json()
        assert sorted(f["id"] for f in d["fixes"]) == sorted(f["id"] for f in by_state.get(st, [])), st
        assert all(f["seo_status"] == st for f in d["fixes"]) and d["counts"]["all"] == len(d["fixes"])
        for view in ("needs", "verify", "verified"):
            v = client.get(f"/api/v2/sites/{sid}/fixes", params={"view": view, "limit": 500, "seo_status": st}, headers=H).json()
            assert d["counts"][view] == len(v["fixes"]) == v["counts"][view]
            assert {f["id"] for f in v["fixes"]} <= {f["id"] for f in d["fixes"]}
        for key in S.CATEGORY_KEYS:                                     # both filters together
            c = client.get(f"/api/v2/sites/{sid}/fixes", params={"view": "all", "limit": 500, "seo_status": st, "category": key},
                           headers=H).json()
            want = [f["id"] for f in by_state.get(st, []) if S.CATEGORY_OF[S.effective_rule(f["rule"], f["subject"])] == key]
            assert sorted(f["id"] for f in c["fixes"]) == sorted(want) and c["counts"]["all"] == len(want), (st, key)
    big = max(by_state, key=lambda k: len(by_state[k]))
    full = client.get(f"/api/v2/sites/{sid}/fixes", params={"view": "all", "limit": 500, "seo_status": big}, headers=H).json()
    paged = []
    for off in range(0, len(full["fixes"]), 2):                         # paging keeps the order and the counts
        p = client.get(f"/api/v2/sites/{sid}/fixes", params={"view": "all", "limit": 2, "offset": off, "seo_status": big},
                       headers=H).json()
        assert p["counts"] == full["counts"] and len(p["fixes"]) <= 2
        paged += [f["id"] for f in p["fixes"]]
    assert paged == [f["id"] for f in full["fixes"]]
    q = client.get(f"/api/v2/sites/{sid}/fixes", params={"view": "all", "seo_status": big, "q": "zzz-no-match"}, headers=H).json()
    assert q["fixes"] == [] and q["counts"] == full["counts"]           # text search narrows the list, as before
    assert client.get(f"/api/v2/sites/{sid}/fixes", params={"seo_status": "MAYBE"}, headers=H).status_code == 400


def test_problem_status_agrees_with_verification(world, client, pg_pool):
    """In the latest check: a verified SEO problem is PASS / NOT_APPLICABLE, an open one that check didn't find is
    NOT_TESTED, a problem it found is FAIL / WARNING."""
    sid, r3 = world["site"], world["runs"][2]
    every = client.get(f"/api/v2/sites/{sid}/fixes", params={"view": "all", "limit": 500}, headers=H).json()

    async def body(pool):
        return {r["fix_id"] for r in await pool.fetch("SELECT DISTINCT fix_id FROM findings WHERE run_id = $1", r3)}
    found = _go(pg_pool, body)
    seen = set()
    for f in every["fixes"]:
        if f["seo_status"] is None:
            continue
        if f["id"] in found:
            assert f["seo_status"] in (S.FAIL, S.WARNING), f
            seen.add("found")
        elif f["status"] == "verified":
            assert f["seo_status"] in (S.PASS, S.NOT_APPLICABLE), f
            seen.add("verified")
        elif f["status"] in ("open", "in_progress", "fixed_pending_check"):
            assert f["seo_status"] == S.NOT_TESTED, f
            seen.add("held")
    assert {"found", "verified"} <= seen, seen


def test_page_cards_in_the_api_carry_outcome_and_recommendation(world, client):
    sid, r1 = world["site"], world["runs"][0]
    d = client.get(f"/api/v2/sites/{sid}/page/seo", params={"url": world["flaky"], "run": r1}, headers=H).json()
    title = next(c for c in d["categories"] if c["key"] == "title")
    assert title["finding_count"] >= 1 and title["recommendations"] and title["severity"] in S.SEVERITIES
    assert title["recommendations"][0]["text"]
    for c in d["categories"]:
        for r in c["rules"]:
            assert r["outcome"] in S.OUTCOMES
            assert (r["state"] == S.PASS) <= (r["outcome"] == "evaluated"), r


# ------------------------------------------------------------------ a checker that raises, in a real check
def test_checker_exception_in_a_real_check(migrated, pg_pool, tmp_path, monkeypatch):
    from fixture_site import FixtureSite
    from qc6 import semantic, services
    from qc6.settings import settings
    from qc6.workers.runner import execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    monkeypatch.setattr(semantic, "analyse", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    srv = FixtureSite()
    try:
        async def body(pool):
            ws = await services.create_workspace(pool, "Err Co", "e@err.test", "Eve")
            sid = await services.create_site(pool, ws["workspace_id"], "Err", srv.base, {"rate_rps": 50})
            rid = await services.start_run(pool, sid, "coverage", {"urls": srv.urls(per_template=3), "images": False})
            await execute_run(pool, rid)
            assert await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid) == "completed"
            url = await pool.fetchval("SELECT url FROM pages WHERE run_id = $1 AND http_status = 200 ORDER BY url LIMIT 1", rid)
            return await _status(pool, rid, url)
        v = _go(pg_pool, body)
    finally:
        srv.close()
    assert v["check"]["checker_errors"] == ["semantic"]
    rows = {r["rule"]: r for c in v["categories"] for r in c["rules"]}
    for rule in ("SEMANTIC_SIMILAR", "LOW_RELEVANCE"):
        assert (rows[rule]["state"], rows[rule]["reason"], rows[rule]["outcome"]) == (S.NOT_TESTED, "checker_error", "error")
    assert next(c for c in v["categories"] if c["key"] == "content")["state"] in (S.NOT_TESTED, S.FAIL, S.WARNING)


# ------------------------------------------------------------------ pause / resume
def test_paused_and_resumed_check_records_the_same_as_an_uninterrupted_one(migrated, pg_pool, tmp_path, monkeypatch):
    from fixture_site import FixtureSite
    from qc6 import services
    from qc6.settings import settings
    from qc6.workers.runner import execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    srv = FixtureSite()
    try:
        async def body(pool):
            ws = await services.create_workspace(pool, "Resume Co", "r@resume.test", "Rae")
            sid = await services.create_site(pool, ws["workspace_id"], "Resume", srv.base, {"rate_rps": 6})
            urls = srv.urls(per_template=10)
            plain = await services.start_run(pool, sid, "coverage", {"urls": urls, "images": False})
            await execute_run(pool, plain)
            rid = await services.start_run(pool, sid, "coverage", {"urls": urls, "images": False})
            task = asyncio.create_task(execute_run(pool, rid))
            for _ in range(150):
                await asyncio.sleep(0.2)
                prog = await pool.fetchval("SELECT progress FROM runs WHERE id = $1", rid) or {}
                if 3 <= int(prog.get("pages_done", 0)) < 25:
                    break
            await pool.execute("UPDATE runs SET status = 'pausing' WHERE id = $1", rid)
            await asyncio.wait_for(task, 60)
            paused = await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid)
            mid = S._read_local(os.path.join(settings.data_dir, "runs", str(rid), "coverage.db"), urls[0])["record"]
            await pool.execute("UPDATE runs SET status = 'queued' WHERE id = $1", rid)
            await execute_run(pool, rid)
            done = await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid)
            a = {u: _states(await _status(pool, plain, u)) for u in urls}
            b = {u: _states(await _status(pool, rid, u)) for u in urls}
            return paused, mid, done, a, b
        paused, mid, done, a, b = _go(pg_pool, body)
    finally:
        srv.close()
    assert paused == "paused" and mid is None                      # nothing recorded half-way
    assert done == "completed"
    assert a == b
    assert any(s == S.PASS for v in b.values() for s, _ in v.values())
