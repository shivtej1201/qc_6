"""The SEO / GEO / AEO ruleset's backlog checks on the page's server HTML (qc6.ruleset_page_checks, run by
qc6.answer_checks.scan): schema.org types and property names, image addresses in structured data, local business
address, video thumbnail and fields, credentials in the page, the privacy link next to a personal-data form.

New rules: never scored. Each applies only where the page has something to check (no structured data, no video, no
form: not applicable, never a pass). Credentials are reported by kind and line only: the value is never kept."""
import asyncio
import datetime as dt
import json
import os
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import answer_checks as A  # noqa: E402
from qc6 import ruleset_page_checks as P  # noqa: E402
from qc6 import schemaorg_vocab as V  # noqa: E402
from qc6 import seo_status as S  # noqa: E402
from qc6.components import component  # noqa: E402
from qc6.domain import rule_checkers as RC  # noqa: E402
from qc6.domain.rules import RULES  # noqa: E402
from qc6.domain.score_scope import scored  # noqa: E402
from qc6.ruleset_refs import REFS  # noqa: E402
from wi_fixture_shop import FixtureShop  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}
NOW = dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc)
CTX = "https://schema.org"


def page(body="", head=""):
    return (f"<!doctype html><html lang=\"en\"><head><title>Fixture</title>{head}</head>"
            f"<body><main><h1>Fixture page</h1>{body}</main><footer><a href=\"/about\">About</a></footer></body></html>")


def ld(obj, ctx=CTX):
    if ctx is not None and isinstance(obj, dict):
        obj = {"@context": ctx, **obj}
    return f'<script type="application/ld+json">{json.dumps(obj)}</script>'


def rules(html, facts=None):
    return {r: (s, v, ex) for r, s, v, ex in A.scan(html, "https://shop.test/a", now=NOW, facts=facts)}


def fake(prefix, body):
    """A string in a credential's format, built here so no credential-shaped text sits in the source."""
    return prefix + body


# ------------------------------------------------------------------ the catalogue
def test_registered_like_every_rule_and_never_scored():
    assert set(P.RULES) <= set(A.RULES) and set(P.APPLIES) <= set(A.APPLIES)
    for r in P.RULES:
        assert r in RULES and RC.RULE_CHECKER[r] == "answer_scan", r
        assert not scored(r), r
        assert REFS[r] and all(flag == "N" for _id, flag in REFS[r]), r
    assert {c.key for c in S.CATEGORIES if "SCHEMA_TYPE_UNKNOWN" in c.rules} == {"schema"}
    assert S.RULES_SINCE["SCHEMA_TYPE_UNKNOWN"] == S.RULES_VERSION == 3
    assert component("LOCAL_BUSINESS_ADDRESS_MISSING") == component("VIDEO_THUMBNAIL_MISSING") == "Structured data (schema)"
    assert component("SECRET_IN_PAGE") == "Page source" and component("PRIVACY_LINK_MISSING") == "Trust and contact"


def test_vocabulary_is_the_schema_org_release():
    assert V.RELEASE and {"Product", "Offer", "LocalBusiness", "VideoObject", "FAQPage", "Thing"} <= V.TYPES
    assert {"name", "priceCurrency", "thumbnailUrl", "openingHoursSpecification", "sameAs"} <= V.PROPERTIES
    assert {"Restaurant", "Dentist", "Store", "LocalBusiness"} <= V.LOCAL_BUSINESS_TYPES
    assert "Organization" not in V.LOCAL_BUSINESS_TYPES and "InStock" not in V.TYPES     # a value, not a type


# ------------------------------------------------------------------ SCMA-003 / SCMA-004
def test_unknown_type_is_reported_once_with_the_likely_name():
    got = rules(page(head=ld({"@type": "product", "name": "Kettle", "offers": {"@type": "Ofer", "price": "10"}})))
    reported = [v for r, s, v, ex in A.scan(page(head=ld({"@type": "product", "offers": {"@type": "Ofer"}})), now=NOW)
                if r == "SCHEMA_TYPE_UNKNOWN"]
    assert len(reported) == 2
    assert "SCHEMA_TYPE_UNKNOWN" in got
    assert any("'product'" in v and "did you mean Product?" in v for v in reported)
    assert any("'Ofer'" in v and "did you mean Offer?" in v for v in reported)


@pytest.mark.parametrize("typ", ["Product", "https://schema.org/Product", "schema:Product", ["Product", "Thing"],
                                 "gs1:Product", "https://example.test/vocab/Kettle"])
def test_schema_org_and_extension_types_are_not_reported(typ):
    assert "SCHEMA_TYPE_UNKNOWN" not in rules(page(head=ld({"@type": typ, "name": "Kettle"})))


def test_blocks_in_another_vocabulary_are_not_judged():
    other = ld({"@type": "Kettle", "boilTime": 3}, ctx="https://example.test/vocab")
    facts = {}
    got = rules(page(head=other), facts)
    assert "SCHEMA_TYPE_UNKNOWN" not in got and "SCHEMA_PROPERTY_UNKNOWN" not in got
    assert facts["schema_org"] == 0 and "SCHEMA_TYPE_UNKNOWN" not in A.applicable(facts)


def test_graph_items_share_the_block_context():
    g = ld({"@graph": [{"@type": "WebSite", "name": "Shop"}, {"@type": "Prodct", "name": "Kettle"}]})
    assert "SCHEMA_TYPE_UNKNOWN" in rules(page(head=g))


def test_unknown_property_names_are_listed_with_their_type():
    got = rules(page(head=ld({"@type": "Product", "name": "Kettle", "Name": "x", "offers": {
        "@type": "Offer", "price": "10", "pricecurrency": "INR", "gs1:gtin": "1", "https://example.test/p": 1}})))
    _s, value, ex = got["SCHEMA_PROPERTY_UNKNOWN"]
    assert value.startswith("2 property name(s)")
    assert ex == ["Name on Product (did you mean name?)", "pricecurrency on Offer (did you mean priceCurrency?)"]


def test_known_properties_and_keywords_are_not_reported():
    ok = ld({"@type": "Product", "@id": "#p", "name": "Kettle", "sku": "K1", "image": "/k.webp",
             "offers": {"@type": "Offer", "price": "10", "priceCurrency": "INR", "availability": "InStock"}})
    facts = {}
    assert "SCHEMA_PROPERTY_UNKNOWN" not in rules(page(head=ok), facts)
    assert facts["schema_org"] == 1 and "SCHEMA_PROPERTY_UNKNOWN" in A.applicable(facts)


# ------------------------------------------------------------------ SCMA-014
@pytest.mark.parametrize("image,why", [
    ("", "is empty"), ("data:image/png;base64,AAAA", "data: address"), ("javascript:void(0)", "javascript: address"),
    ("{{ product.image }}", "unfilled template value"), ({"@type": "ImageObject", "url": "  "}, "is empty"),
    ({"@type": "ImageObject"}, "is empty"), (42, "not an address")])
def test_image_addresses_that_cant_be_fetched(image, why):
    _s, value, ex = rules(page(head=ld({"@type": "Product", "name": "K", "image": image})))["SCHEMA_IMAGE_URL_INVALID"]
    assert why in value and ex[0].startswith("Product.image")


@pytest.mark.parametrize("image", ["https://cdn.shop.test/k.webp", "/img/k.webp", "k.webp", "//cdn.shop.test/k.webp",
                                   ["https://cdn.shop.test/a.webp", {"@type": "ImageObject", "contentUrl": "/b.webp"}],
                                   {"@id": "#primary-image"}])
def test_web_and_relative_addresses_are_fine(image):
    facts = {}
    assert "SCHEMA_IMAGE_URL_INVALID" not in rules(page(head=ld({"@type": "Product", "name": "K", "image": image})), facts)
    # a bare @id points at an image described elsewhere: nothing to check here, so not applicable
    assert ("SCHEMA_IMAGE_URL_INVALID" in A.applicable(facts)) is (image != {"@id": "#primary-image"})


def test_logo_and_thumbnail_are_checked_too():
    got = rules(page(head=ld({"@type": "Organization", "name": "Shop", "logo": "data:image/svg+xml,<svg/>"})))
    assert "Organization.logo" in got["SCHEMA_IMAGE_URL_INVALID"][1]


# ------------------------------------------------------------------ LOC-002
def test_local_business_without_a_street_address():
    got = rules(page(head=ld({"@type": "Restaurant", "name": "Cafe", "address": {"@type": "PostalAddress",
                                                                                "addressLocality": "Pune"}})))
    assert got["LOCAL_BUSINESS_ADDRESS_MISSING"][1] == "Restaurant 'Cafe': the address has no streetAddress"
    got = rules(page(head=ld({"@type": "LocalBusiness", "name": "Shop"})))
    assert got["LOCAL_BUSINESS_ADDRESS_MISSING"][1] == "LocalBusiness 'Shop' has no address"


def test_full_address_and_other_organisations_are_fine():
    full = {"@type": "PostalAddress", "streetAddress": "1 Main Road", "addressLocality": "Pune", "postalCode": "411001"}
    facts = {}
    assert "LOCAL_BUSINESS_ADDRESS_MISSING" not in rules(page(head=ld({"@type": "Dentist", "address": full})), facts)
    assert facts["local_business"] == 1
    facts = {}
    assert "LOCAL_BUSINESS_ADDRESS_MISSING" not in rules(page(head=ld({"@type": "Organization", "name": "X"})), facts)
    assert "LOCAL_BUSINESS_ADDRESS_MISSING" not in A.applicable(facts)            # not a local business: N/A


# ------------------------------------------------------------------ MEDIA-003 / MEDIA-004
def test_video_without_thumbnail_name_or_date():
    got = rules(page(head=ld({"@type": "VideoObject", "name": "Descaling", "description": "How to descale"})))
    assert got["VIDEO_THUMBNAIL_MISSING"][1] == "VideoObject 'Descaling' has no thumbnailUrl"
    assert got["VIDEO_SCHEMA_INCOMPLETE"][1] == "VideoObject 'Descaling' has no uploadDate"
    got = rules(page(head=ld({"@type": "VideoObject", "thumbnailUrl": "/t.jpg"})))
    assert "VIDEO_THUMBNAIL_MISSING" not in got
    assert got["VIDEO_SCHEMA_INCOMPLETE"][1] == "a VideoObject has no name or uploadDate"


def test_complete_video_and_pages_without_video():
    ok = {"@type": "VideoObject", "name": "Descaling", "thumbnail": {"@type": "ImageObject", "url": "/t.jpg"},
          "uploadDate": "2026-05-01"}
    facts = {}
    got = rules(page(head=ld(ok)), facts)
    assert "VIDEO_THUMBNAIL_MISSING" not in got and "VIDEO_SCHEMA_INCOMPLETE" not in got and facts["video"] == 1
    facts = {}
    rules(page(), facts)
    assert not {"VIDEO_THUMBNAIL_MISSING", "VIDEO_SCHEMA_INCOMPLETE"} & set(A.applicable(facts))


# ------------------------------------------------------------------ SEC-008
KEYS = [
    ("cloud access key ID", fake("AKIA", "Q" * 8 + "7" * 8)),
    ("private key block", fake("-----BEGIN RSA ", "PRIVATE KEY-----") + "\nMIIB\n"),
    ("live payment secret key", fake("sk_" + "live_", "a1" * 12)),
    ("source-hosting access token", fake("gh" + "p_", "A1b2" * 9)),
    ("chat app token", fake("xo" + "xb-", "1234567890-abcdef")),
    ("chat webhook address", fake("https://hooks.slack.com/services/", "T0000/B0000/abcdefabcdef")),
    ("OAuth client secret", fake("GOC" + "SPX-", "a" * 28)),
    ("database address with a password", fake("postgres://app:", "s3cr3tValue@db.internal.test:5432/shop")),
]


@pytest.mark.parametrize("kind,value", KEYS)
def test_a_credential_is_reported_by_kind_and_line_without_its_value(kind, value):
    html = page(body="<p>Hello</p>").replace("</body>", f"\n<script>\nvar cfg = '{value}';\n</script></body>")
    _s, msg, ex = rules(html)["SECRET_IN_PAGE"]
    assert ex == [f"{kind} on line {html[:html.index(value)].count(chr(10)) + 1}"]
    assert "the value isn't shown" in msg
    assert value.strip() not in msg and all(value.strip() not in e for e in ex)
    assert value.strip()[-6:] not in msg + " ".join(ex)                           # not even a tail of it


@pytest.mark.parametrize("value", [
    fake("pk_" + "live_", "a1" * 12),                           # publishable: public by design
    fake("AIza", "Sy" + "A" * 33),                               # browser map key: public by design
    "postgres://user:password@localhost/db", "mysql://app:${DB_PASSWORD}@db/shop", "redis://:****@cache:6379",
    "AKIA is a prefix", "sk_test_abc"])
def test_public_keys_and_placeholders_are_not_reported(value):
    facts = {}
    assert "SECRET_IN_PAGE" not in rules(page(body=f"<code>{value}</code>"), facts)
    assert "SECRET_IN_PAGE" in A.applicable(facts)                                 # judged on every HTML page


def test_the_same_credential_twice_is_listed_once():
    key = fake("AKIA", "Z" * 16)
    got = rules(page(body=f"<p>{key}</p><!-- {key} -->"))
    assert got["SECRET_IN_PAGE"][2] == ["cloud access key ID on line 1"]


# ------------------------------------------------------------------ TRST-004
@pytest.mark.parametrize("field", ['<input type="email" name="e">', '<input name="phone">', '<input type="password">',
                                   '<input name="first_name">', '<input autocomplete="street-address">',
                                   '<textarea name="address"></textarea>'])
def test_personal_data_form_without_a_privacy_link(field):
    facts = {}
    got = rules(page(body=f'<form action="/signup">{field}<button>Send</button></form>'), facts)
    assert "PRIVACY_LINK_MISSING" in got and facts["personal_form"] == 1


@pytest.mark.parametrize("link", ['<a href="/privacy-policy">Privacy</a>', '<a href="/legal/datenschutz">Legal</a>',
                                  '<a href="/p/42">Our privacy notice</a>', '<a href="/legal" title="Privacy policy">i</a>'])
def test_a_privacy_link_anywhere_on_the_page_answers_it(link):
    html = page(body='<form><input type="email" name="e"></form>').replace("</footer>", link + "</footer>")
    assert "PRIVACY_LINK_MISSING" not in rules(html)


@pytest.mark.parametrize("form", ['<form role="search"><input name="q"></form>', '<form><input type="search" name="q"></form>',
                                  '<form><input name="q"><input type="hidden" name="email"></form>',
                                  '<form><input type="checkbox" name="newsletter_email"></form>'])
def test_search_and_non_personal_forms_are_not_applicable(form):
    facts = {}
    assert "PRIVACY_LINK_MISSING" not in rules(page(body=form), facts)
    assert "PRIVACY_LINK_MISSING" not in A.applicable(facts)


# ------------------------------------------------------------------ a real check
@pytest.fixture(scope="module")
def env(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("rpc"))
    key = fake("AKIA", "W" * 16)
    pages = [{"extra_head": ld({"@type": "Prodcut", "name": "K", "colour": "red"})},                    # 0 type, property
             {"extra_head": ld({"@type": "Organization", "name": "Shop", "logo": "data:image/png;base64,AA"})},  # 1 image
             {"extra_head": ld({"@type": "Bakery", "name": "Fixture Bakery"})},                         # 2 address
             {"extra_head": ld({"@type": "VideoObject", "name": "Descaling"})},                         # 3 video
             {"body": f"<script>var k = '{key}';</script>"},                                             # 4 credential
             {"body": '<form action="/join"><input type="email" name="email" aria-label="E-mail"></form>'},  # 5 privacy
             {"body": '<form action="/join"><input type="email" name="email" aria-label="E-mail"></form>'
                      '<a href="/privacy">Privacy</a>'}]                                                  # 6 clean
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
        yield c, shop, migrated, key
    shop.close()


def test_a_check_reports_them_unscored_and_keeps_no_credential(env):
    import sqlite3
    import asyncpg
    from qc6.db.pool import _init
    from qc6.settings import settings
    from qc6.workers.runner import execute_run
    c, shop, dsn, key = env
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
        rows = await pool.fetch("""SELECT f.rule, f.subject, fd.page_url
                                   FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                                   WHERE f.site_id = $1 AND fd.run_id = $2""", sid, rid)
        dump = await pool.fetchval("""SELECT string_agg(row_to_json(x)::text, ' ') FROM
                                      (SELECT * FROM findings WHERE run_id = $1) x""", rid)
        fixes = await pool.fetchval("SELECT string_agg(row_to_json(x)::text, ' ') FROM (SELECT * FROM fixes) x")
        await pool.close()
        return st, rows, dump or "", fixes or ""
    status, rows, dump, fixes = asyncio.run(run())
    assert status == "completed"
    pages_of = {}
    for r in rows:
        pages_of.setdefault(r["rule"], set()).add(r["page_url"].rsplit("/", 1)[-1])
    assert pages_of["SCHEMA_TYPE_UNKNOWN"] == pages_of["SCHEMA_PROPERTY_UNKNOWN"] == {"0"}
    assert pages_of["SCHEMA_IMAGE_URL_INVALID"] == {"1"}
    assert pages_of["LOCAL_BUSINESS_ADDRESS_MISSING"] == {"2"}
    assert pages_of["VIDEO_THUMBNAIL_MISSING"] == pages_of["VIDEO_SCHEMA_INCOMPLETE"] == {"3"}
    assert pages_of["SECRET_IN_PAGE"] == {"4"}
    assert pages_of["PRIVACY_LINK_MISSING"] == {"5"}
    assert key not in dump and key not in fixes                                    # never stored

    listed = c.get(f"/api/v2/sites/{sid}/fixes?view=all").json()
    mine = [r for r in listed.get("fixes", listed.get("items", [])) if r.get("rule") in P.RULES]
    assert {r["rule"] for r in mine} == set(P.RULES) and all(r["scored"] is False for r in mine)

    db = os.path.join(settings.data_dir, "runs", str(rid), "coverage.db")
    con = sqlite3.connect(db)
    meta = {k: json.loads(v) for k, v in con.execute("SELECT k, v FROM qc_seo_judged_meta")}
    con.close()
    app_ = meta["applicable"]["rules"]
    assert meta["rules"] == S.RULES_VERSION
    assert app_["SECRET_IN_PAGE"] == meta["applicable"]["pages"] == 7
    assert app_["PRIVACY_LINK_MISSING"] == 2 and app_["VIDEO_THUMBNAIL_MISSING"] == 1
    assert app_["LOCAL_BUSINESS_ADDRESS_MISSING"] == 1
    assert app_["SCHEMA_TYPE_UNKNOWN"] == 7                                        # every fixture page has Product data
