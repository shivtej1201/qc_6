"""Website Intelligence foundation (WI-1): the status model, component definitions (validation, YAML / JSON import and
export, page matching, the auto-lead flag), redaction of observed values, the separate WI weights, remediation plan
fields, migration 034 and the API. Neutral fixtures only."""
import asyncio
import os

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6.wi import components as WC, plans as WP, redact as R, status as ST, weights as WW  # noqa: E402

ALL = {k: True for k in ST.VIEWS}
NONE_FOUND = {k: False for k in ST.VIEWS}


# ------------------------------------------------------------------ status model
def test_found_component_states():
    assert ST.derive("required", True, ALL) == ST.PRESENT
    assert ST.derive("optional", True, {"ssr": False, "dom": True}) == ST.PRESENT
    assert ST.derive("required", True, ALL, failed=True) == ST.BROKEN
    assert ST.derive("required", True, ALL, mismatch=True) == ST.DATA_MISMATCH
    assert ST.derive("required", True, ALL, failed=True, mismatch=True) == ST.BROKEN
    assert ST.derive("required", True, ALL, undecided=True) == ST.UNKNOWN


def test_missing_evidence_is_never_a_pass():
    # only the server HTML was seen (no browser): absent there is not "not present", it is not verified
    assert ST.derive("required", True, {"ssr": False}) == ST.NOT_VERIFIED
    assert ST.derive("required", True, {}) == ST.NOT_VERIFIED
    assert ST.derive("required", True, {"ssr": False, "dom": False, "hydrated": None, "visible": False}) == ST.NOT_VERIFIED
    assert ST.derive("required", True, NONE_FOUND) == ST.NOT_PRESENT
    assert ST.derive("optional", True, NONE_FOUND) == ST.NOT_APPLICABLE
    assert ST.derive("optional", True, {"ssr": False}) == ST.NOT_VERIFIED


def test_forbidden_and_out_of_scope():
    assert ST.derive("forbidden", True, {"ssr": True}) == ST.BROKEN
    assert ST.derive("forbidden", True, NONE_FOUND) == ST.NOT_APPLICABLE
    assert ST.derive("forbidden", True, {"ssr": False}) == ST.NOT_VERIFIED
    assert ST.derive("required", False, NONE_FOUND) == ST.NOT_APPLICABLE
    assert ST.derive("required", False, {"ssr": True}) == ST.PRESENT
    with pytest.raises(ValueError):
        ST.derive("must", True, ALL)


def test_fix_states_and_summary():
    assert ST.after_fix(ST.NOT_PRESENT, "fixed_pending_check") == ST.FIXED_PENDING_RETEST
    assert ST.after_fix(ST.NOT_PRESENT, "verified") == ST.VERIFIED_FIXED
    assert ST.after_fix(ST.NOT_PRESENT, "open") == ST.NOT_PRESENT
    s = ST.summary([{"status": ST.PRESENT}, {"status": ST.NOT_VERIFIED}, {"status": ST.UNKNOWN}, {"status": ST.BROKEN}])
    assert s["total"] == 4 and s["decided"] == 2 and s["not_verified"] == 1
    assert set(ST.LABEL) == set(ST.MEANING) == set(ST.STATUSES) and len(ST.STATUSES) == 9
    with pytest.raises(ValueError):
        ST.counts(["PASS"])


# ------------------------------------------------------------------ component definitions
GOOD = [
    {"key": "price_block", "type": "price", "selectors": [".price-box", "[data-role=price]"],
     "expected_on": {"page_types": ["PDP"], "url_patterns": ["^/p/"]}, "expectation": "required", "priority": "P1",
     "owner_team": "Frontend"},
    {"key": "finance_widget", "type": "finance", "selectors": "[data-component=finance]",
     "finance": {"auto_lead_signal": {"kind": "attribute", "name": "data-auto-lead"}},
     "api": {"url_pattern": "/api/finance/", "fields": ["data.plans[].months", "data.plans[].amount"]}},
]


def test_validation_fills_defaults_and_keeps_only_known_fields():
    out = WC.validate(GOOD + [{"key": "trust", "selectors": [".badges"], "colour": "red"}])
    p, f, t = out
    assert p["label"] == "Price block" and p["priority"] == "P1" and p["owner_team"] == "Frontend" and p["enabled"]
    assert f["selectors"] == ["[data-component=finance]"] and f["priority"] == WC.DEFAULT_PRIORITY == "P2"
    assert f["expectation"] == "optional"                                  # not required unless the site says so
    assert f["finance"]["auto_lead_signal"] == {"kind": "attribute", "name": "data-auto-lead",
                                                "yes_values": ["true", "yes", "1"], "no_values": ["false", "no", "0"]}
    assert f["api"] == {"url_pattern": "/api/finance/", "fields": ["data.plans[].months", "data.plans[].amount"]}
    assert t["type"] == "custom" and "colour" not in t
    assert WC.validate(None) == [] and WC.validate({"components": GOOD})[0]["key"] == "price_block"


@pytest.mark.parametrize("bad, words", [
    ([{"key": "Price", "selectors": [".a"]}], "lower-case"),
    ([{"key": "p1", "type": "slider", "selectors": [".a"]}], "unknown type"),
    ([{"key": "p1", "selectors": []}], "CSS selectors"),
    ([{"key": "p1", "selectors": ["div[" ]}], "doesn't work"),
    ([{"key": "p1", "selectors": [".a"], "expectation": "must"}], "required, optional or forbidden"),
    ([{"key": "p1", "selectors": [".a"], "priority": "urgent"}], "priority"),
    ([{"key": "p1", "selectors": [".a"], "expected_on": {"url_patterns": ["(["]}}], "address pattern"),
    ([{"key": "p1", "selectors": [".a"]}, {"key": "p1", "selectors": [".b"]}], "used twice"),
    ([{"key": "p1", "type": "price", "selectors": [".a"], "finance": {}}], "type finance"),
    ([{"key": "p1", "type": "finance", "selectors": [".a"], "finance": {"auto_lead_signal": {"kind": "emi_visible", "name": "x"}}}], "signal kind"),
    ([{"key": "p1", "type": "finance", "selectors": [".a"],
       "finance": {"auto_lead_signal": {"kind": "attribute", "name": "x", "yes_values": ["y"], "no_values": ["Y"]}}}], "both yes and no"),
    ([{"key": "p1", "selectors": [".a"], "api": {"url_pattern": "/x", "fields": ["data.user.password"]}}], "credentials"),
    ([{"key": "p1", "selectors": [".a"], "api": {"url_pattern": "/x", "fields": ["data..x"]}}], "field path"),
    ([{"key": "p1", "selectors": [".a"], "api": {"fields": ["data.x"]}}], "address pattern"),
    ("not a list", "list"),
])
def test_validation_errors_in_plain_words(bad, words):
    with pytest.raises(WC.ComponentError) as e:
        WC.validate(bad)
    assert words in str(e.value)


def test_limits():
    with pytest.raises(WC.ComponentError):
        WC.validate([{"key": f"c{i}", "selectors": [".a"]} for i in range(WC.MAX_COMPONENTS + 1)])
    with pytest.raises(WC.ComponentError):
        WC.validate([{"key": "c1", "selectors": [".a"] * (WC.MAX_SELECTORS + 1)}])
    with pytest.raises(WC.ComponentError):
        WC.parse_import("x" * (WC.MAX_IMPORT_BYTES + 1))


def test_yaml_and_json_round_trip():
    comps = WC.validate(GOOD)
    for fmt in ("yaml", "json"):
        assert WC.parse_import(WC.export(comps, fmt)) == comps
    with pytest.raises(WC.ComponentError) as e:
        WC.parse_import("components: [unclosed")
    assert "isn't valid YAML or JSON" in str(e.value)
    with pytest.raises(WC.ComponentError):                     # the safe loader: no Python objects
        WC.parse_import("!!python/object/apply:os.system ['echo hi']")


def test_page_matching():
    p, f = WC.validate(GOOD)
    assert WC.applies(p, "https://shop.test/p/7", None)
    assert WC.applies(p, "https://shop.test/anything", "pdp")
    assert not WC.applies(p, "https://shop.test/c/kettles", "PLP")
    assert WC.applies(f, "https://shop.test/whatever", None)                # no page types / patterns: every page


def test_auto_lead_comes_only_from_its_signal():
    sig = WC.validate(GOOD)[1]["finance"]["auto_lead_signal"]
    assert WC.auto_lead(sig, "true") == "YES" and WC.auto_lead(sig, " False ") == "NO"
    assert WC.auto_lead(sig, None) == "UNKNOWN" and WC.auto_lead(sig, "maybe") == "UNKNOWN"
    assert WC.auto_lead(None, "true") == "UNKNOWN"                          # no configured signal: never guessed


# ------------------------------------------------------------------ redaction
def test_sensitive_keys_and_values_are_removed():
    payload = {"data": {"plans": [{"months": 6, "amount": 1500}], "token": "abc", "customer": {"email": "a@b.test"},
                        "note": "Call 98765 43210", "ref": "eyJhbGciOi.eyJzdWIiOiIx.c2lnbmF0dXJl",
                        "card": "4111 1111 1111 1111", "id_no": "1234 5678 9012", "msg": "Bearer abcdefghijkl1234",
                        "keyish": "a1" * 20, "plain": "No cost EMI available", "mobile_no": 9876543210}}
    out = R.redact(payload)["data"]
    assert out["plans"] == [{"months": 6, "amount": 1500}] and out["plain"] == "No cost EMI available"
    for k in ("token", "note", "ref", "card", "id_no", "msg", "keyish", "mobile_no"):
        assert out[k] == R.REDACTED, k
    assert out["customer"] == {"email": R.REDACTED}


def test_ordinary_values_are_kept():
    for v in ("Rs 12,999", "6 months", "2026-11-30", "SKU FX-0001", "Kettle 1.7 L, 1500 W", "12345"):
        assert R.redact(v) == v, v
    assert R.redact(1500) == 1500 and R.redact(True) is True and R.redact(None) is None


def test_long_values_are_cut_and_say_so():
    assert R.redact("word " * 200).endswith("…") and len(R.redact("word " * 200)) == R.MAX_TEXT + 1
    lst = R.redact(list(range(R.MAX_ITEMS + 5)))
    assert len(lst) == R.MAX_ITEMS + 1 and lst[-1] == "[5 more not kept]"


def test_pick_keeps_only_allowlisted_paths():
    payload = {"data": {"plans": [{"months": 3, "amount": 900, "user_email": "x@y.test"}, {"months": 6, "amount": 500}],
                        "secret_rate": 1}, "session": "zz"}
    kept, missing = R.pick(payload, ["data.plans[].months", "data.plans[].amount", "data.offer"])
    assert kept == {"data.plans[].months": [3, 6], "data.plans[].amount": [900, 500]} and missing == ["data.offer"]
    assert R.header_names({"Authorization": "Bearer x", "Content-Type": "json"}) == ["authorization", "content-type"]
    with pytest.raises(R.PathError):
        R.validate_paths(["data.cookie"])
    assert R.validate_paths(["a.b", "a.b"]) == ["a.b"]


# ------------------------------------------------------------------ WI weights (apart from the health score)
def test_wi_score_skips_areas_without_evidence():
    s = WW.score({"components": [ST.PRESENT, ST.PRESENT, ST.NOT_PRESENT, ST.NOT_VERIFIED],
                  "pricing_finance": [ST.DATA_MISMATCH, ST.PRESENT], "analytics": [ST.NOT_VERIFIED]})
    assert s["areas"]["components"] == {"score": 66.7, "good": 2, "bad": 1, "undecided": 1}
    assert s["areas"]["analytics"]["score"] is None
    expected = round((66.7 * 0.25 + 50.0 * 0.20) / 0.45, 1)
    assert s["score"] == expected and "analytics" in s["areas_without_evidence"]
    assert WW.score({})["score"] is None                                      # no evidence: no score, not 100
    assert WW.score({"components": [ST.NOT_VERIFIED] * 5})["score"] is None


def test_health_score_weights_are_untouched():
    from qc6.domain import score
    src = open(score.__file__, encoding="utf-8").read()
    assert "qc6.wi" not in src


# ------------------------------------------------------------------ plan fields
def test_plan_fields():
    assert WP.clean({"priority": "P0", "owner_team": "  Frontend  team ", "effort": "easy", "sprint": ""}) == \
        {"priority": "P0", "owner_team": "Frontend team", "effort": "easy", "sprint": None}
    for bad in ({"priority": "P5"}, {"effort": "tiny"}, {}, {"owner_team": "x" * 61}):
        with pytest.raises(WP.PlanError):
            WP.clean(bad)


# ------------------------------------------------------------------ migration 034 + API
H = {"X-QC-User": "lead@wi.test"}


@pytest.fixture(scope="module")
def world(migrated, tmp_path_factory):
    from qc6 import services
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("wi1"))
    import asyncpg
    from qc6.db.pool import _init

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=3, init=_init)
        await pool.execute("TRUNCATE workspaces CASCADE")
        ws = await services.create_workspace(pool, "WI Co", "lead@wi.test", "Lee Lead")
        await services.add_member(pool, ws["workspace_id"], "view@wi.test", "Val Viewer", "viewer")
        sid = await services.create_site(pool, ws["workspace_id"], "WI Shop", "https://shop.test")
        fid = await pool.fetchval(
            """INSERT INTO fixes (site_id, fix_key, rule, severity, dimension, scope, title, source)
               VALUES ($1, 'k1', 'HEAD_VALUE_UNFILLED', 'high', 'content', 'template', 'A fix', 'coverage') RETURNING id""", sid)
        other = await services.create_workspace(pool, "Other", "o@other.test", "Oz")
        osid = await services.create_site(pool, other["workspace_id"], "Theirs", "https://other.test")
        ofid = await pool.fetchval(
            """INSERT INTO fixes (site_id, fix_key, rule, severity, dimension, scope, title, source)
               VALUES ($1, 'k2', 'BROKEN_LINK', 'high', 'links', 'page', 'Theirs', 'coverage') RETURNING id""", osid)
        await pool.close()
        return {"site": sid, "fix": fid, "other_site": osid, "other_fix": ofid}
    w = asyncio.run(seed())
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    with TestClient(app) as c:
        w["c"], w["dsn"] = c, migrated
        yield w


def test_migration_tables_exist_and_cascade(world):
    import asyncpg

    async def go():
        c = await asyncpg.connect(world["dsn"])
        try:
            names = {r["table_name"] for r in await c.fetch(
                "SELECT table_name FROM information_schema.tables WHERE table_name LIKE 'wi_%'")}
            ok = await c.fetchval("SELECT count(*) FROM schema_migrations WHERE version = '034_website_intelligence.sql'")
            with pytest.raises(asyncpg.CheckViolationError):
                await c.execute("INSERT INTO wi_plans (fix_id, priority) VALUES ($1, 'P9')", world["fix"])
            return names, ok
        finally:
            await c.close()
    names, ok = asyncio.run(go())
    assert {"wi_observations", "wi_api_calls", "wi_plans"} <= names and ok == 1


def test_model_endpoint(world):
    m = world["c"].get("/api/v2/wi/model", headers=H).json()
    assert [s["key"] for s in m["statuses"]] == list(ST.STATUSES) and m["default_priority"] == "P2"
    assert m["weights"] == WW.WEIGHTS and "finance" in m["types"]


def test_components_api(world):
    c, sid = world["c"], world["site"]
    assert c.get(f"/api/v2/sites/{sid}/wi/components", headers=H).json() == {"components": []}
    r = c.put(f"/api/v2/sites/{sid}/wi/components", json={"components": GOOD}, headers=H)
    assert r.status_code == 200, r.text
    assert [x["key"] for x in r.json()["components"]] == ["price_block", "finance_widget"]
    y = c.get(f"/api/v2/sites/{sid}/wi/components?format=yaml", headers=H)
    assert y.status_code == 200 and "price_block" in y.text and "attachment" in y.headers["content-disposition"]
    # import the exported YAML back: same definitions
    r2 = c.put(f"/api/v2/sites/{sid}/wi/components", json={"text": y.text}, headers=H)
    assert r2.json()["components"] == r.json()["components"]
    j = c.get(f"/api/v2/sites/{sid}/wi/components?format=json", headers=H)
    assert j.headers["content-type"].startswith("application/json") and '"finance_widget"' in j.text
    # an error keeps what was saved
    bad = c.put(f"/api/v2/sites/{sid}/wi/components", json={"components": [{"key": "x1", "selectors": ["a["]}]}, headers=H)
    assert bad.status_code == 400 and "doesn't work" in bad.json()["detail"]
    assert len(c.get(f"/api/v2/sites/{sid}/wi/components", headers=H).json()["components"]) == 2
    assert c.put(f"/api/v2/sites/{sid}/wi/components", json={}, headers=H).status_code == 400
    # other site settings survive, and the site PATCH keeps the components
    assert c.patch(f"/api/v2/sites/{sid}", json={"max_pages": 50}, headers=H).status_code == 200
    assert len(c.get(f"/api/v2/sites/{sid}/wi/components", headers=H).json()["components"]) == 2
    # viewers can read but not change; another workspace's site is not found
    v = {"X-QC-User": "view@wi.test"}
    assert c.get(f"/api/v2/sites/{sid}/wi/components", headers=v).status_code == 200
    assert c.put(f"/api/v2/sites/{sid}/wi/components", json={"components": []}, headers=v).status_code == 403
    assert c.get(f"/api/v2/sites/{world['other_site']}/wi/components", headers=H).status_code == 404


def test_plan_api(world):
    c, fid = world["c"], world["fix"]
    empty = c.get(f"/api/v2/fixes/{fid}/plan", headers=H).json()
    assert empty["priority"] is None and empty["updated_at"] is None
    before = c.get(f"/api/v2/fixes/{fid}", headers=H).json()["fix"]
    r = c.put(f"/api/v2/fixes/{fid}/plan", json={"priority": "P1", "owner_team": "Content", "effort": "medium"}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["priority"] == "P1" and r.json()["owner_team"] == "Content" and r.json()["updated_by"] is not None
    r = c.put(f"/api/v2/fixes/{fid}/plan", json={"sprint": "Sprint 2", "owner_team": ""}, headers=H)
    assert r.json()["priority"] == "P1" and r.json()["sprint"] == "Sprint 2" and r.json()["owner_team"] is None
    after = c.get(f"/api/v2/fixes/{fid}", headers=H).json()["fix"]
    assert {k: after[k] for k in ("status", "severity", "rule", "title")} == \
        {k: before[k] for k in ("status", "severity", "rule", "title")}               # the fix itself is untouched
    assert c.put(f"/api/v2/fixes/{fid}/plan", json={"priority": "P9"}, headers=H).status_code == 400
    assert c.put(f"/api/v2/fixes/{fid}/plan", json={}, headers=H).status_code == 400
    assert c.put(f"/api/v2/fixes/{fid}/plan", json={"priority": "P2"}, headers={"X-QC-User": "view@wi.test"}).status_code == 403
    assert c.get(f"/api/v2/fixes/{world['other_fix']}/plan", headers=H).status_code == 404
    assert c.put(f"/api/v2/fixes/{world['other_fix']}/plan", json={"priority": "P2"}, headers=H).status_code == 404
