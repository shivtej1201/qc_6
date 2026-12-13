"""Phase 2 rule coverage: every V5 code reaches a specific V6 rule, with the key it had as a generic check.

Driven by tests/fixtures/v5_emissions.py (one row per V5 code and emission path), compared with the approved audit
proposal (tests/fixtures/phase2_spec.py) and with the pre-Phase-2 mapping frozen in tests/fixtures/legacy_map_issue.py.
"""
import asyncio
import os
import re
import urllib.parse

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from fixtures import legacy_map_issue as old_map  # noqa: E402
from fixtures.phase2_spec import NEW, proposed  # noqa: E402
from fixtures.v5_emissions import codes, rows  # noqa: E402
from qc6 import services  # noqa: E402
from qc6.domain import fixes as fx  # noqa: E402
from qc6.domain import rules as R  # noqa: E402
from qc6.domain import v5_map  # noqa: E402
from qc6.workers import analysis  # noqa: E402
from qc6.workers.coverage import map_issue  # noqa: E402

TID, HOST = 7, "www.example.com"
GENERIC = {"PAGE_CHECK", "LINK_CHECK"}
ROWS = rows()


def _id(r):
    return f"{r['rule_code']}-{r['category']}-{r['path']}"


def _path(url):
    return urllib.parse.urlsplit(url).path or "/"


def _key(it):
    return fx.fix_key(it.rule, R.RULES[it.rule].scope, it.template_id, it.subject, _path(it.page_url))


def test_fixture_covers_every_code():
    assert len(ROWS) >= 295 and len(codes()) >= 127


@pytest.mark.parametrize("r", ROWS, ids=_id)
def test_row_maps_to_the_approved_rule(r):
    it = map_issue(r, TID, HOST)
    old = old_map.map_issue(r, TID, HOST)
    want = proposed(r) or (old.rule if old else "SKIPPED")
    assert (it.rule if it else "SKIPPED") == want
    if it is None:
        return
    assert it.rule not in GENERIC and not it.evidence.get("unmapped")
    rule = R.RULES[it.rule]
    if it.rule in NEW:                                           # scope / severity / dimension as approved
        assert (rule.scope, rule.severity, rule.dimension) == NEW[it.rule]
    texts = R.render(it.rule, n_pages=3, template="Product", example=it.page_url, **{"subject": it.subject, **it.fields})
    for k in ("title", "why", "fix", "verify"):
        assert not re.search(r"\{\w+\}", texts[k]), (k, texts[k])   # every placeholder filled, nothing invented
    assert it.evidence["v5_rule"] == r["rule_code"]               # V5's own evidence travels unchanged
    assert it.evidence["detail"] == (r["detail"] or "")[:300] and it.evidence["status"] == r["http_status"]


@pytest.mark.parametrize("r", ROWS, ids=_id)
def test_legacy_key_is_the_key_the_row_had_before(r):
    it, old = map_issue(r, TID, HOST), old_map.map_issue(r, TID, HOST)
    if it is None or old is None:
        assert it is None and old is None
        return
    if old.rule not in GENERIC:          # already specific before Phase 2: unchanged, nothing to carry
        assert it.legacy is None and (it.rule, _key(it)) == (old.rule, _key(old))
        return
    assert it.legacy is not None, "a row that was generic must carry its old key"
    assert it.legacy.key == _key(old) and it.legacy.v5_code == r["rule_code"]
    assert it.legacy.kind == ("one_to_one" if _one_to_one(it, old) else "split")


def _one_to_one(it, old):
    """Every finding of the old fix lands on one new fix: same partition of rows, only the key changes."""
    scope = R.RULES[it.rule].scope
    if old.rule == "LINK_CHECK":
        return scope == "subject" and it.subject == old.subject.split("|", 1)[1]
    return scope == "template" and it.template_id == old.template_id and it.subject in ("", "@context", "@type")


def test_unknown_code_stays_generic_and_is_flagged():
    r = dict(ROWS[0], rule_code="SOME_FUTURE_V5_CHECK", category="ON_PAGE_SEO", element_type="", subject_url="",
             found_url="", detail="something new")
    it = map_issue(r, TID, HOST)
    assert it.rule == "PAGE_CHECK" and it.subject == "SOME_FUTURE_V5_CHECK" and it.evidence["unmapped"] is True
    assert it.legacy is None
    link = dict(r, category="LINK", subject_url="https://www.example.com/x")
    it = map_issue(link, TID, HOST)
    assert it.rule == "LINK_CHECK" and it.evidence["unmapped"] is True


def test_link_mapping_without_a_target_falls_back():
    r = next(x for x in ROWS if x["rule_code"] == "ACCESS_DENIED" and x["category"] == "LINK")
    it = map_issue(dict(r, subject_url="", found_url=""), TID, HOST)
    assert it.rule == "PAGE_CHECK" and it.evidence["unmapped"] is True


def test_source_codes_on_every_mapped_rule():
    mapped = v5_map.mapped_rules()
    assert len(mapped) == 61 and set(NEW) <= mapped
    for rule in mapped:
        assert R.RULES[rule].source_codes, rule
    seen = {c for r in ROWS for c in [r["rule_code"]]
            if (it := map_issue(r, TID, HOST)) is not None and it.legacy is not None}
    listed = {c for rule in mapped for c in R.RULES[rule].source_codes}
    assert seen <= listed                                       # /api/rules names every V5 code a rule absorbs
    assert R.RULES["PAGE_CHECK"].source_codes == () and not R.lint_copy()


def test_cross_page_rules_are_dropped_on_spot_checks():
    for rule in ("ORPHAN_PAGE", "NOT_IN_SITEMAP", "CONTENT_DUPLICATE", "HREFLANG_NO_RETURN_LINK", "SITEMAP_LASTMOD_MISSING"):
        assert analysis.cross_page(rule, "")
    assert not analysis.cross_page("TITLE_TOO_LONG", "")


def test_unmapped_codes_are_counted_for_the_run_summary():
    from qc6.workers.coverage import map_issues
    extra = dict(ROWS[0], rule_code="SOME_FUTURE_V5_CHECK", category="ON_PAGE_SEO", element_type="", subject_url="",
                 found_url="")
    items, unmapped = map_issues(ROWS + [extra, extra], lambda u: TID, HOST)
    assert unmapped == {"SOME_FUTURE_V5_CHECK": 2}
    assert len(items) == sum(1 for r in ROWS if map_issue(r, TID, HOST)) + 2


# ------------------------------------------------------------------ PostgreSQL: a real site moving over
def test_generic_fixes_move_to_specific_rules(pg_pool):
    """Run 1 with the old mapping, run 2 with the new one: no generic fix stays open, 1:1 fixes keep their id."""
    async def main():
        pool = await pg_pool()
        try:
            ws = await services.create_workspace(pool, "MapMove", "mapmove@v5map.test", "MapMove")
            sid = await services.create_site(pool, ws["workspace_id"], "MapMove", "https://www.example.com", {})
            tid = await pool.fetchval("INSERT INTO templates (site_id, fingerprint, name, path_pattern) "
                                      "VALUES ($1,0,'Product','/p/*') RETURNING id", sid)
            olds = [i for r in ROWS if (i := old_map.map_issue(r, tid, HOST))]
            news = [i for r in ROWS if (i := map_issue(r, tid, HOST))]
            for items in (olds, news):
                rid = await pool.fetchval("INSERT INTO runs (site_id, kind, status, started_at, finished_at) "
                                          "VALUES ($1,'coverage','completed',now(),now()) RETURNING id", sid)
                await analysis.apply(pool, rid, sid, items)
                await analysis.close_run(pool, rid, sid, ["coverage"], complete=True)
            generic = await pool.fetch("SELECT id, status FROM fixes WHERE site_id = $1 AND rule = ANY($2)", sid,
                                       sorted(GENERIC))
            assert generic and all(g["status"] == "superseded" for g in generic)
            renamed = await pool.fetchval("SELECT count(*) FROM fix_events e JOIN fixes f ON f.id = e.fix_id "
                                          "WHERE f.site_id = $1 AND e.kind = 'remapped'", sid)
            ledger = await pool.fetchval("SELECT count(*) FROM fix_remaps WHERE site_id = $1", sid)
            one = {i.legacy.key for i in news if i.legacy and i.legacy.kind == "one_to_one"}
            assert renamed > 0 and ledger >= len({i.legacy.key for i in news if i.legacy})
            assert renamed <= len(one)
            open_rules = {r["rule"] for r in await pool.fetch(
                "SELECT DISTINCT rule FROM fixes WHERE site_id = $1 AND status <> 'superseded'", sid)}
            assert not open_rules & GENERIC and open_rules >= {"LINK_NOT_VERIFIED", "SOFT_404", "TITLE_TOO_LONG"}
        finally:
            await pool.close()
    asyncio.run(main())
