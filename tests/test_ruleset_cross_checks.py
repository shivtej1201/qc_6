"""The ruleset backlog's cross-page checks (qc6.ruleset_cross_checks): the site's organisation compared across its
pages after a whole-site check. Contact details (LOC-006, TRST-019, GEO-005 in part), brand details (GEO-018) and
@id stability (SCMA-010).

New rules: never scored. Judged like OG_IMAGE_SHARED: only by a whole-site check in which every page answered."""
import asyncio
import json
import os
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import answer_checks as A  # noqa: E402
from qc6 import ruleset_cross_checks as X  # noqa: E402
from qc6 import seo_status as S  # noqa: E402
from qc6.components import component  # noqa: E402
from qc6.domain import rule_checkers as RC  # noqa: E402
from qc6.domain.rules import RULES  # noqa: E402
from qc6.domain.score_scope import scored  # noqa: E402
from qc6.ruleset_refs import REFS  # noqa: E402
from qc6.workers.analysis import CROSS_PAGE_RULES  # noqa: E402
from wi_fixture_shop import FixtureShop  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}
ORG = {"@type": "Organization", "name": "Fixture Shop", "telephone": "+91 20 1234 5678",
       "address": {"@type": "PostalAddress", "streetAddress": "1 Market Road", "addressLocality": "Pune"},
       "logo": "https://shop.test/logo.png", "url": "https://shop.test/"}


def ld(*objs):
    return "".join(f'<script type="application/ld+json">{json.dumps({"@context": "https://schema.org", **o})}</script>'
                   for o in objs)


def ents(*objs, url="https://shop.test/p"):
    out = []
    A.scan(f"<html><head>{ld(*objs)}</head><body><p>x</p></body></html>", url, entities=out)
    return out


def test_registered_like_every_rule_and_never_scored():
    for r in X.RULES:
        assert r in RULES and RULES[r].scope == "subject" and RC.RULE_CHECKER[r] == "entity_compare", r
        assert r in CROSS_PAGE_RULES and RC.needs_every_page_content(r, "") and not scored(r), r
        assert REFS[r] and S.RULES_SINCE[r] == 6 <= S.RULES_VERSION, r
        assert r not in A.RULES                        # not a page rule: judged by the cross-page handling
    assert component("CONTACT_DETAILS_INCONSISTENT") == "Trust and contact"
    assert dict(REFS["CONTACT_DETAILS_INCONSISTENT"]) == {"GEO-005": "P", "LOC-006": "N", "TRST-019": "N"}


# ------------------------------------------------------------------ one page's record
def test_the_record_keeps_organisations_only():
    got = ents(ORG, {"@type": "Product", "name": "Kettle"}, {"@type": "Person", "name": "A Person"},
               {"@type": "Dentist", "name": "Smile", "contactPoint": {"@type": "ContactPoint", "telephone": "020 1"}})
    assert [(r[0], r[2], r[3]) for r in got] == [("Organization", "Fixture Shop", "+91 20 1234 5678"),
                                                 ("Dentist", "Smile", "020 1")]
    assert got[0][5] == "1 Market Road, Pune" and dict(zip(X.FIELDS, got[0]))["logo"] == "https://shop.test/logo.png"


def test_relative_ids_and_logos_are_read_against_the_page():
    got = ents({**ORG, "@id": "#org", "logo": {"@type": "ImageObject", "url": "/logo.png"}}, url="https://shop.test/a/b")
    rec = dict(zip(X.FIELDS, got[0]))
    assert rec["id"] == "https://shop.test/a/b#org" and rec["logo"] == "https://shop.test/logo.png"


def test_pages_without_organisations_or_scans_without_entities_add_nothing():
    assert ents({"@type": "Product", "name": "K"}) == [] and ents({"@type": "Organization"}) == []
    assert A.scan("<html><body><p>x</p></body></html>", "https://shop.test/") is not None     # entities is optional
    assert X.record_of(None) == X.record_of({"ent": "bad"}) == [] and X.record_of({"ent": [["a"] * 9]}) == [("a",) * 9]


def test_a_page_keeps_at_most_five():
    orgs = [{"@type": "Organization", "name": f"Partner {i}"} for i in range(9)]
    assert len(ents(*orgs)) == X.MAX_PER_PAGE


# ------------------------------------------------------------------ compared across pages
def site(n=5, **changes):
    """n pages giving ORG; changes: page index -> fields to replace on that page."""
    out = {}
    for i in range(n):
        org = {**ORG, **changes.get(f"p{i}", {})}
        out[f"https://shop.test/{i}"] = ents(org, url=f"https://shop.test/{i}")
    return out


def by_rule(found):
    out = {}
    for rule, url, subject, value, fld in found:
        out.setdefault(rule, []).append((url.rsplit("/", 1)[-1], subject, value, fld))
    return out


def test_the_same_details_everywhere_are_fine():
    assert X.compare(site()) == []
    # the same number written differently, the same address with other spacing, the logo with a size parameter
    same = site(p1={"telephone": "020-1234-5678"}, p2={"telephone": "(+91) 2012345678"},
                p3={"address": {"@type": "PostalAddress", "streetAddress": "1  market road", "addressLocality": "PUNE"}},
                p4={"logo": "https://www.shop.test/logo.png?w=200"})
    assert X.compare(same) == []


def test_a_page_with_another_telephone():
    got = by_rule(X.compare(site(p3={"telephone": "+91 20 9999 0000"})))
    assert list(got) == ["CONTACT_DETAILS_INCONSISTENT"]
    (page, subject, value, fld), = got["CONTACT_DETAILS_INCONSISTENT"]
    assert page == "3" and subject == "Organization 'Fixture Shop'" and fld == "telephone"
    assert value == ("Organization 'Fixture Shop': telephone '+91 20 9999 0000' here, '+91 20 1234 5678' on 4 other "
                     "page(s)")


def test_addresses_and_emails():
    got = by_rule(X.compare(site(p0={"email": "help@shop.test"}, p1={"email": "mailto:HELP@shop.test"},
                                 p2={"email": "sales@shop.test"}, p4={"address": "2 Other Street, Mumbai"})))
    assert sorted((p, f) for p, _s, _v, f in got["CONTACT_DETAILS_INCONSISTENT"]) == [("2", "email"), ("4", "address")]


def test_brand_details():
    got = by_rule(X.compare(site(p1={"logo": "https://shop.test/old-logo.png"}, p2={"description": "We sell kettles."},
                                 p3={"description": "We sell kettles"}, p4={"description": "Kettles, pans and more"})))
    assert sorted((p, f) for p, _s, _v, f in got["BRAND_DETAILS_INCONSISTENT"]) == [("1", "logo"), ("4", "description")]


def test_a_tie_reports_every_page():
    got = by_rule(X.compare(site(2, p1={"telephone": "+91 20 9999 0000"})))
    assert sorted(p for p, *_ in got["CONTACT_DETAILS_INCONSISTENT"]) == ["0", "1"]


def test_the_stores_of_a_chain_are_different_organisations():
    pages = {f"https://shop.test/store/{c}": ents({"@type": "Store", "name": f"Fixture Shop {c}", "telephone": t})
             for c, t in (("Pune", "020 1111 2222"), ("Mumbai", "022 3333 4444"), ("Delhi", "011 5555 6666"))}
    assert X.compare(pages) == []


def test_one_id_with_two_names():
    pages = {f"https://shop.test/{i}": ents({**ORG, "@id": "https://shop.test/#org",
                                             "name": "Fixture Shop" if i else "Fixture Store Ltd"}) for i in range(3)}
    got = by_rule(X.compare(pages))
    assert [(p, f) for p, _s, _v, f in got["BRAND_DETAILS_INCONSISTENT"]] == [("0", "name")]


def test_a_relative_id_makes_one_per_page():
    pages = {f"https://shop.test/{i}": ents({**ORG, "@id": "#org"}, url=f"https://shop.test/{i}") for i in range(3)}
    got = by_rule(X.compare(pages))
    assert sorted(p for p, *_ in got["ENTITY_ID_UNSTABLE"]) == ["0", "1", "2"]
    assert "@id 'https://shop.test/0#org' here" in got["ENTITY_ID_UNSTABLE"][0][2]
    stable = {f"https://shop.test/{i}": ents({**ORG, "@id": "https://shop.test/#org"}) for i in range(3)}
    assert X.compare(stable) == []


def test_odd_records_never_raise():
    assert X.compare({"a": [("x",)], "b": [], "c": None, "d": [("Organization", "", "", "", "", "", "", "", "")]}) == []


# ------------------------------------------------------------------ a real check
@pytest.fixture(scope="module")
def env(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("rxc"))
    pages = [{"extra_head": ld({**ORG, "@id": "https://shop.test/#org"})} for _ in range(5)]
    pages[2]["extra_head"] = ld({**ORG, "@id": "https://shop.test/#org", "telephone": "+91 20 9999 0000"})
    pages[3]["extra_head"] = ld({**ORG, "@id": "https://shop.test/#org", "logo": "https://shop.test/old-logo.png"})
    shop = FixtureShop(pages)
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


def test_a_whole_site_check_reports_them_unscored(env):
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
        rows = await pool.fetch("""SELECT f.rule, f.subject, fd.page_url FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                                   WHERE f.site_id = $1 AND fd.run_id = $2 AND f.rule = ANY($3::text[])""",
                                sid, rid, list(X.RULES))
        await pool.close()
        return st, rows
    status, rows = asyncio.run(run())
    assert status == "completed"
    got = {(r["rule"], r["subject"], r["page_url"].rsplit("/", 1)[-1]) for r in rows}
    assert got == {("CONTACT_DETAILS_INCONSISTENT", "Organization 'Fixture Shop'", "2"),
                   ("BRAND_DETAILS_INCONSISTENT", "Organization 'Fixture Shop'", "3")}
    listed = c.get(f"/api/v2/sites/{sid}/fixes?view=all").json()
    mine = [r for r in listed.get("fixes", listed.get("items", [])) if r.get("rule") in X.RULES]
    assert len(mine) == 2 and all(r["scored"] is False for r in mine)
