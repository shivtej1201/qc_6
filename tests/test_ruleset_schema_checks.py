"""The ruleset backlog's commerce, local business, video and audio checks (qc6.ruleset_schema_checks, run in the same
scan record as qc6.answer_checks): offer shipping and return policy, merchant policy fields, local business phone
and hours, readable opening hours, the same entity described twice, video and audio markup.

New rules: never scored. Each applies only where the page has something to check."""
import asyncio
import json
import os
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import answer_checks as A  # noqa: E402
from qc6 import ruleset_schema_checks as X  # noqa: E402
from qc6 import seo_status as S  # noqa: E402
from qc6.components import component  # noqa: E402
from qc6.domain import rule_checkers as RC  # noqa: E402
from qc6.domain.rules import RULES  # noqa: E402
from qc6.domain.score_scope import scored  # noqa: E402
from qc6.ruleset_refs import REFS  # noqa: E402
from wi_fixture_shop import FixtureShop  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}


def page(body="", head=""):
    return (f"<!doctype html><html lang=\"en\"><head><title>Fixture</title>{head}</head>"
            f"<body><main><h1>Fixture page</h1>{body}</main></body></html>")


def ld(*objs):
    return "".join(f'<script type="application/ld+json">{json.dumps({"@context": "https://schema.org", **o})}</script>'
                   for o in objs)


def rules(html, facts=None):
    return {r: (s, v, ex) for r, s, v, ex in A.scan(html, "https://shop.test/a", facts=facts)}


def product(**offer):
    return {"@type": "Product", "name": "Kettle", "sku": "K1", "offers": {"@type": "Offer", "price": "10",
                                                                         "priceCurrency": "INR", **offer}}


SHIP = {"@type": "OfferShippingDetails", "shippingDestination": {"@type": "DefinedRegion", "addressCountry": "IN"},
        "shippingRate": {"@type": "MonetaryAmount", "value": 0, "currency": "INR"}}
RETURN = {"@type": "MerchantReturnPolicy", "applicableCountry": "IN",
          "returnPolicyCategory": "https://schema.org/MerchantReturnFiniteReturnWindow", "merchantReturnDays": 30}


def test_registered_like_every_rule_and_never_scored():
    assert set(X.RULES) <= set(A.RULES) and set(X.APPLIES) <= set(A.APPLIES)
    for r in X.RULES:
        assert r in RULES and RC.RULE_CHECKER[r] == "answer_scan" and not scored(r), r
        assert REFS[r] and all(flag == "N" for _id, flag in REFS[r]), r
        assert S.RULES_SINCE[r] == 4 <= S.RULES_VERSION and S.CATEGORY_OF[r] == "schema", r
    assert component("MERCHANT_POLICY_INCOMPLETE") == component("OFFER_SHIPPING_MISSING") == "Product schema"
    assert component("OPENING_HOURS_INVALID") == component("AUDIO_METADATA_MISSING") == "Structured data (schema)"


# ------------------------------------------------------------------ ECO-016 / ECO-017 / ECO-028
def test_priced_offer_without_shipping_or_returns():
    facts = {}
    got = rules(page(head=ld(product())), facts)
    assert got["OFFER_SHIPPING_MISSING"][1] == "Product 'Kettle': its offer has no shippingDetails"
    assert got["OFFER_RETURN_POLICY_MISSING"][1] == "Product 'Kettle': its offer has no hasMerchantReturnPolicy"
    assert facts["priced_offers"] == 1


def test_offer_or_organisation_level_policies_answer_it():
    got = rules(page(head=ld(product(shippingDetails=SHIP, hasMerchantReturnPolicy=RETURN))))
    assert "OFFER_SHIPPING_MISSING" not in got and "OFFER_RETURN_POLICY_MISSING" not in got
    org = {"@type": "OnlineStore", "name": "Shop", "hasMerchantReturnPolicy": RETURN,
           "hasShippingService": {"@type": "ShippingService", "name": "Standard"}}
    got = rules(page(head=ld(product(), org)))
    assert "OFFER_SHIPPING_MISSING" not in got and "OFFER_RETURN_POLICY_MISSING" not in got


def test_an_offer_without_a_price_is_not_a_listing():
    facts = {}
    got = rules(page(head=ld({"@type": "Product", "name": "K", "offers": {"@type": "Offer", "availability": "InStock"}})),
                facts)
    assert "OFFER_SHIPPING_MISSING" not in got and "OFFER_SHIPPING_MISSING" not in A.applicable(facts)


@pytest.mark.parametrize("policy,missing", [
    ({"@type": "MerchantReturnPolicy", "returnPolicyCategory": "MerchantReturnNotPermitted"}, "applicableCountry"),
    ({"@type": "MerchantReturnPolicy", "applicableCountry": "IN"}, "returnPolicyCategory"),
    ({"@type": "MerchantReturnPolicy", "applicableCountry": "IN", "returnPolicyCategory": "ThirtyDays"},
     "a valid returnPolicyCategory (it is 'ThirtyDays')"),
    ({"@type": "MerchantReturnPolicy", "applicableCountry": "IN",
      "returnPolicyCategory": "MerchantReturnFiniteReturnWindow"}, "merchantReturnDays"),
    ({"@type": "OfferShippingDetails", "shippingRate": {"@type": "MonetaryAmount", "value": 50}}, "shippingDestination"),
    ({"@type": "OfferShippingDetails", "shippingDestination": {"@type": "DefinedRegion", "addressCountry": "IN"}},
     "shippingRate")])
def test_merchant_policy_fields(policy, missing):
    _s, value, _ex = rules(page(head=ld(product(hasMerchantReturnPolicy=policy))))["MERCHANT_POLICY_INCOMPLETE"]
    assert missing in value


def test_complete_policies_and_no_ship_are_fine():
    no_ship = {"@type": "OfferShippingDetails", "doesNotShip": True,
               "shippingDestination": {"@type": "DefinedRegion", "addressCountry": "US"}}
    facts = {}
    got = rules(page(head=ld(product(shippingDetails=[SHIP, no_ship], hasMerchantReturnPolicy=RETURN))), facts)
    assert "MERCHANT_POLICY_INCOMPLETE" not in got and facts["merchant_policies"] == 3


# ------------------------------------------------------------------ LOC-003 / LOC-004 / LOC-013
def test_local_business_phone_and_hours():
    got = rules(page(head=ld({"@type": "Dentist", "name": "Smile"})))
    assert got["LOCAL_BUSINESS_PHONE_MISSING"][1] == "Dentist 'Smile' has no telephone"
    assert got["LOCAL_BUSINESS_HOURS_MISSING"][1] == "Dentist 'Smile' has no openingHours or openingHoursSpecification"
    ok = {"@type": "Dentist", "name": "Smile", "contactPoint": {"@type": "ContactPoint", "telephone": "+91 20 1234 5678"},
          "openingHours": "Mo-Fr 09:00-17:00"}
    got = rules(page(head=ld(ok)))
    assert "LOCAL_BUSINESS_PHONE_MISSING" not in got and "LOCAL_BUSINESS_HOURS_MISSING" not in got


@pytest.mark.parametrize("hours", ["Mo-Fr 09:00-17:00", "Tu,Th 16:00-20:00", "Mo-Su", "Mo-Fr 9:00-17:30; Sa 10:00-14:00",
                                   ["Mo-Fr 08:00-12:00", "Sa 09:00-13:00"]])
def test_readable_opening_hours(hours):
    facts = {}
    assert "OPENING_HOURS_INVALID" not in rules(page(head=ld({"@type": "Store", "openingHours": hours})), facts)
    assert facts["opening_hours"] >= 1


@pytest.mark.parametrize("hours", ["Monday to Friday 9am-5pm", "Mo-Fr 9-5", "Mo-Fr 25:00-26:00", "24/7"])
def test_unreadable_opening_hours_text(hours):
    assert "isn't in the form" in rules(page(head=ld({"@type": "Store", "openingHours": hours})))["OPENING_HOURS_INVALID"][1]


@pytest.mark.parametrize("spec,why", [
    ({"dayOfWeek": "Funday", "opens": "09:00", "closes": "17:00"}, "dayOfWeek 'Funday' isn't a day"),
    ({"dayOfWeek": "https://schema.org/Monday", "opens": "9am", "closes": "17:00"}, "opens '9am' isn't a time of day"),
    ({"dayOfWeek": ["Saturday", "Sunday"], "opens": "10:00", "closes": 1700}, "closes '1700' isn't a time of day")])
def test_opening_hours_specification(spec, why):
    node = {"@type": "Bakery", "openingHoursSpecification": {"@type": "OpeningHoursSpecification", **spec}}
    assert why in rules(page(head=ld(node)))["OPENING_HOURS_INVALID"][1]


def test_valid_opening_hours_specification():
    spec = [{"@type": "OpeningHoursSpecification", "dayOfWeek": ["Monday", "Tuesday"], "opens": "09:00:00",
             "closes": "17:30"}, {"@type": "OpeningHoursSpecification", "dayOfWeek": "Sunday", "opens": "00:00",
                                  "closes": "24:00"}]
    assert "OPENING_HOURS_INVALID" not in rules(page(head=ld({"@type": "Bakery", "openingHoursSpecification": spec})))


# ------------------------------------------------------------------ SCMA-017
def test_the_same_id_with_different_values():
    a = {"@type": "Organization", "@id": "https://shop.test/#org", "name": "Fixture Shop"}
    b = {"@type": "Organization", "@id": "https://shop.test/#org", "name": "Fixture Store Ltd"}
    _s, value, _ex = rules(page(head=ld(a, b)))["SCHEMA_DUPLICATE_CONFLICT"]
    assert "'https://shop.test/#org' is described twice with different name" in value


def test_two_products_with_one_sku_and_two_prices():
    a, b = product(), product()
    b["offers"] = {**b["offers"], "price": "12"}
    assert "different price: '10' and '12'" in rules(page(head=ld(a, b)))["SCHEMA_DUPLICATE_CONFLICT"][1]


def test_identical_repeats_references_and_other_products_are_fine():
    ref = {"@type": "WebPage", "publisher": {"@id": "https://shop.test/#org"}}
    org = {"@type": "Organization", "@id": "https://shop.test/#org", "name": "Fixture Shop"}
    other = {**product(), "sku": "K2", "name": "Other kettle"}
    facts = {}
    got = rules(page(head=ld(product(), product(), ref, org, org, other)), facts)
    assert "SCHEMA_DUPLICATE_CONFLICT" not in got and facts["schema_entities"] == 3


# ------------------------------------------------------------------ MEDIA-001 / 002 / 005 / 008
@pytest.mark.parametrize("video", ['<video controls src="/v.mp4"></video>', '<video src="/v.mp4"></video>',
                                   '<iframe src="https://www.youtube-nocookie.com/embed/abc"></iframe>',
                                   '<iframe src="//player.vimeo.com/video/1"></iframe>'])
def test_a_video_without_video_markup(video):
    facts = {}
    got = rules(page(body=video), facts)
    assert got["VIDEO_NOT_MARKED_UP"][1] == "1 video(s) on the page and no VideoObject in its structured data"
    assert facts["page_video"] == 1


@pytest.mark.parametrize("html", [
    page(body='<video autoplay muted loop playsinline src="/hero.mp4"></video>'),             # background
    page(body='<iframe src="https://maps.test/embed"></iframe>'),                             # not a video host
    page(body='<video controls src="/v.mp4"></video>', head=ld({"@type": "VideoObject", "name": "V"})),
    page(body='<div itemscope itemtype="https://schema.org/VideoObject"><video controls src="/v.mp4"></video></div>')])
def test_background_videos_other_frames_and_marked_up_videos_are_fine(html):
    assert "VIDEO_NOT_MARKED_UP" not in rules(html)


def test_video_description_duration_and_address():
    v = {"@type": "VideoObject", "name": "Descaling", "duration": "1:30"}
    got = rules(page(head=ld(v)))
    assert got["VIDEO_DESCRIPTION_MISSING"][1] == "VideoObject 'Descaling' has no description"
    assert "duration '1:30' isn't an ISO 8601 duration" in got["VIDEO_DURATION_INVALID"][1]
    assert got["VIDEO_CONTENT_URL_MISSING"][1] == "VideoObject 'Descaling' has neither contentUrl nor embedUrl"
    assert "is zero" in rules(page(head=ld({**v, "duration": "PT0S"})))["VIDEO_DURATION_INVALID"][1]


@pytest.mark.parametrize("duration", ["PT1M30S", "PT2H", "P1DT2H", "PT45.5S"])
def test_complete_video(duration):
    v = {"@type": "VideoObject", "name": "D", "description": "How to descale", "duration": duration,
         "embedUrl": "https://player.test/1"}
    facts = {}
    got = rules(page(head=ld(v)), facts)
    assert not {"VIDEO_DESCRIPTION_MISSING", "VIDEO_DURATION_INVALID", "VIDEO_CONTENT_URL_MISSING"} & set(got)
    assert facts["video_duration"] == 1


def test_a_missing_duration_is_allowed():
    facts = {}
    rules(page(head=ld({"@type": "VideoObject", "name": "D"})), facts)
    assert "VIDEO_DURATION_INVALID" not in A.applicable(facts)


# ------------------------------------------------------------------ MEDIA-011
def test_audio_player_without_audio_markup():
    got = rules(page(body='<audio controls src="/ep1.mp3"></audio>'))
    assert got["AUDIO_METADATA_MISSING"][1] == "1 audio player(s) on the page and no AudioObject in the structured data"
    got = rules(page(body='<audio controls src="/ep1.mp3"></audio>', head=ld({"@type": "AudioObject",
                                                                           "contentUrl": "/ep1.mp3"})))
    assert got["AUDIO_METADATA_MISSING"][1] == "an AudioObject has no name"


def test_described_audio_and_silent_pages_are_fine():
    ok = page(body='<audio controls src="/ep1.mp3"></audio>', head=ld({"@type": "PodcastEpisode", "name": "Ep 1"}))
    assert "AUDIO_METADATA_MISSING" not in rules(ok)
    facts = {}
    rules(page(body='<audio src="/ding.mp3"></audio>'), facts)                  # a sound effect, no player
    assert "AUDIO_METADATA_MISSING" not in A.applicable(facts)


def test_odd_structured_data_never_raises():
    for obj in ({"@type": "Product", "offers": "cheap"}, {"@type": "Product", "offers": [None, 3, {"price": None}]},
                {"@type": "Store", "openingHours": 7, "openingHoursSpecification": "always"},
                {"@type": "VideoObject", "duration": None, "name": ["a"]}, {"@type": ["Product", 5], "sku": ["x"]},
                {"@type": "MerchantReturnPolicy", "returnPolicyCategory": [None]}):
        A.scan(page(head=ld(obj)))


# ------------------------------------------------------------------ a real check
@pytest.fixture(scope="module")
def env(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("rsc"))
    org = {"@type": "OnlineStore", "name": "Fixture Shop", "hasMerchantReturnPolicy": RETURN,
           "hasShippingService": {"@type": "ShippingService", "name": "Standard"}}
    pages = [{"extra_head": ld({"@type": "Bakery", "name": "B", "openingHours": "daily 9 to 5"})},          # 0 local
             {"extra_head": ld(org), "body": '<video controls src="/v.mp4"></video>'},                        # 1 video
             {"extra_head": ld(org, {"@type": "Organization", "@id": "#o", "name": "A"},
                               {"@type": "Organization", "@id": "#o", "name": "B"})},                          # 2 conflict
             {"extra_head": ld(org, {"@type": "MerchantReturnPolicy", "applicableCountry": "IN"})},             # 3 policy
             {"extra_head": ld(org)}]                                                                          # 4 clean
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


def test_a_check_reports_them_unscored(env):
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
                                   WHERE f.site_id = $1 AND fd.run_id = $2""", sid, rid)
        await pool.close()
        return st, rows
    status, rows = asyncio.run(run())
    assert status == "completed"
    pages_of = {}
    for r in rows:
        pages_of.setdefault(r["rule"], set()).add(r["page_url"].rsplit("/", 1)[-1])
    # page 0 has the fixture's own priced Product and no organisation policies
    assert pages_of["OFFER_SHIPPING_MISSING"] == pages_of["OFFER_RETURN_POLICY_MISSING"] == {"0"}
    assert pages_of["OPENING_HOURS_INVALID"] == pages_of["LOCAL_BUSINESS_PHONE_MISSING"] == {"0"}
    assert pages_of["VIDEO_NOT_MARKED_UP"] == {"1"}
    assert pages_of["SCHEMA_DUPLICATE_CONFLICT"] == {"2"}
    assert pages_of["MERCHANT_POLICY_INCOMPLETE"] == {"3"}
    listed = c.get(f"/api/v2/sites/{sid}/fixes?view=all").json()
    mine = [r for r in listed.get("fixes", listed.get("items", [])) if r.get("rule") in X.RULES]
    assert mine and all(r["scored"] is False for r in mine)
