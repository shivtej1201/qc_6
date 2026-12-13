"""Phase 2 performance evidence: FIELD / LAB / REAL_BROWSER / CRAWLER_ESTIMATE from each producer to the API,
the UI's data and the CSV / XLSX exports. Nothing unknown is filled in."""
import asyncio
import csv
import io
import os
import sys

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import evidence as E  # noqa: E402

PSI = {"scores": {"performance": 42, "accessibility": 97, "seo": 100}, "lcp_ms": 4100.4, "source": "pagespeed",
       "measured_at": "2026-12-13T08:00:00Z", "field_scope": "page",
       "field": {"main content (LCP)": {"p75": 4100, "rating": "slow"}, "layout shift (CLS)": {"p75": 18, "rating": "average"},
                 "response to taps (INP)": {"p75": None, "rating": ""}}}


# ------------------------------------------------------------------ producers' helpers
def test_lab_from_pagespeed_and_local_lighthouse():
    ms = E.lab(PSI)
    assert {m["type"] for m in ms} == {"LAB"} and {m["source"] for m in ms} == {E.SRC_PSI_LAB}
    lcp = next(m for m in ms if m["metric"] == "LCP")
    assert lcp == {"metric": "LCP", "value": 4100, "unit": "ms", "type": "LAB", "source": E.SRC_PSI_LAB,
                   "measured_at": "2026-12-13T08:00:00Z", "device": "mobile", "limitations": E.LIMIT_LAB}
    assert E.lab({"scores": {"performance": 80}})[0]["source"] == E.SRC_LIGHTHOUSE
    assert "measured_at" not in E.lab({"scores": {"performance": 80}})[0]            # unknown: absent, not invented


def test_field_keeps_p75_scope_and_says_what_psi_leaves_out():
    ms = {m["metric"]: m for m in E.field(PSI)}
    assert set(ms) == {"LCP", "CLS"}                                                 # INP had no value: no entry
    assert ms["CLS"]["value"] == 0.18 and ms["CLS"]["unit"] == "score" and ms["LCP"]["value"] == 4100
    for m in ms.values():
        assert m["type"] == "FIELD" and m["percentile"] == 75 and m["scope"] == "page" and m["source"] == E.SRC_PSI_FIELD
        assert "sample" not in m and m["limitations"] == E.LIMIT_PSI_FIELD
    assert E.field({**PSI, "field_scope": "site"})[0]["scope"] == "site"


def test_visit_is_real_browser_not_field():
    ms = {m["metric"]: m for m in E.visit({"LCP": 5200, "CLS": 0.3, "INP": 640, "TTFB": 90}, "mobile", "2026-12-13T09:00:00Z")}
    assert set(ms) == {"LCP", "CLS", "INP"}
    assert all(m["type"] == "REAL_BROWSER" and m["sample"] == 1 and m["device"] == "mobile" for m in ms.values())
    assert ms["INP"]["limitations"] == E.LIMIT_INP_VISIT and ms["LCP"]["limitations"] == E.LIMIT_VISIT


def test_crawler_numbers_are_estimates_never_web_vitals():
    rt = E.response_time("4120 ms")[0]
    assert (rt["metric"], rt["value"], rt["type"]) == ("server response time", 4120, "CRAWLER_ESTIMATE")
    assert rt["metric"] not in ("LCP", "TTFB", "INP", "CLS") and "not a Core Web Vital" in rt["limitations"]
    assert E.response_time("over 3 s")[0]["value"] == 3000 and E.response_time("slow") == []
    assert E.transfer("file size", 640 * 1024)[0]["unit"] == "bytes" and E.transfer("x", None) == []
    assert E.co2(0.81)[0]["type"] == "CRAWLER_ESTIMATE" and E.bytes_from_text("640 KB") == 640 * 1024
    with pytest.raises(ValueError):
        E.measurement("LCP", 1, "ms", "GUESS", "x")


def test_summary_is_empty_without_measurements():
    assert E.summary({}) == {"evidence_type": "", "evidence_source": ""}
    s = E.summary({"measurements": E.visit({"LCP": 1}, "desktop") + E.response_time("900 ms")})
    assert s["evidence_type"] == "REAL_BROWSER, CRAWLER_ESTIMATE"


# ------------------------------------------------------------------ the producers themselves
def test_visit_stage_attaches_real_browser_measurements():
    from qc6.workers.visit import VisitResult
    from qc6.workers.visit_stage import findings_from
    vs = [VisitResult(f"https://x.test/p/{i}", "mobile", 1, vitals={"LCP": 6000, "CLS": 0.02, "INP": 80}) for i in range(2)]
    items = findings_from(vs, "x.test")["items"]
    slow = [it for it in items if it.rule == "SLOW_MAIN_CONTENT"]
    assert len(slow) == 2
    ms = slow[0].evidence["measurements"]
    assert [m["metric"] for m in ms] == ["LCP"] and ms[0]["type"] == "REAL_BROWSER" and ms[0]["value"] == 6000
    assert slow[0].evidence["vitals"]["LCP"] == 6000                                 # the old key stays


def test_v5_slow_response_and_large_image_are_crawler_estimates():
    sys.path.insert(0, os.path.join(os.path.dirname(__file__)))
    from fixtures.v5_emissions import rows
    from qc6.workers.coverage import map_issue
    base = {r["rule_code"]: r for r in rows()}
    slow = map_issue(base["SLOW_RESPONSE"], 7, "www.example.com")
    assert slow.rule == "SLOW_SERVER" and slow.evidence["measurements"][0]["type"] == "CRAWLER_ESTIMATE"
    img = map_issue(dict(base["LARGE_IMAGE"], detail="640 KB"), 7, "www.example.com")
    assert img.rule == "HEAVY_ASSET" and img.evidence["measurements"][0]["value"] == 640 * 1024
    assert "measurements" not in map_issue(base["LARGE_IMAGE"], 7, "www.example.com").evidence   # no size: nothing


# ------------------------------------------------------------------ stored -> API -> CSV / XLSX
@pytest.fixture(scope="module")
def world(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("ev"))
    import asyncpg
    from qc6 import services
    from qc6.db.pool import _init
    from qc6.workers import analysis
    from qc6.workers.analysis import Item
    base = "https://ev.test"

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        ws = await services.create_workspace(pool, "Ev Co", "lead@ev.test", "Eva")
        sid = await services.create_site(pool, ws["workspace_id"], "Ev", base, {})
        rid = await pool.fetchval("INSERT INTO runs (site_id, kind, status, started_at, finished_at) "
                                  "VALUES ($1,'full','completed',now(),now()) RETURNING id", sid)
        for p in ("/a", "/b", "/c", "/d", "/e"):
            await pool.execute("INSERT INTO pages (run_id, url, path, http_status) VALUES ($1,$2,$3,200)", rid, base + p, p)
        items = [
            Item("FIELD_EXPERIENCE_POOR", base + "/a", "integration", None, "", {"value": "LCP poor"},
                 {"pagespeed_field": PSI["field"], "measurements": E.field(PSI)}),
            Item("LAB_PERFORMANCE", base + "/b", "integration", None, "", {"value": 42, "subject": "x"},
                 {"lighthouse": PSI["scores"], "measurements": E.lab(PSI)}),
            Item("SLOW_MAIN_CONTENT", base + "/c", "visit", None, "", {"value": "6.0 s"},
                 {"device": "mobile", "vitals": {"LCP": 6000}, "measurements": E.visit({"LCP": 6000}, "mobile", None, ("LCP",))}),
            Item("SLOW_SERVER", base + "/d", "coverage", None, "", {"value": "4120 ms"},
                 {"v5_rule": "SLOW_RESPONSE", "measurements": E.response_time("4120 ms")}),
            Item("H2_MISSING", base + "/e", "coverage", None, "", {}, {}),           # no measurement at all
        ]
        await analysis.apply(pool, rid, sid, items)
        await analysis.close_run(pool, rid, sid, ["coverage", "visit", "integration"], complete=True)
        fixes = {r["rule"]: r["id"] for r in await pool.fetch("SELECT id, rule FROM fixes WHERE site_id = $1", sid)}
        site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
        await pool.close()
        return {"site": site, "run": rid, "fixes": fixes}
    w = asyncio.run(seed())
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    with TestClient(app) as c:
        w["c"] = c
        w["dsn"] = migrated
        yield w


H = {"X-QC-User": "lead@ev.test"}
WANT = {"FIELD_EXPERIENCE_POOR": "FIELD", "LAB_PERFORMANCE": "LAB", "SLOW_MAIN_CONTENT": "REAL_BROWSER",
        "SLOW_SERVER": "CRAWLER_ESTIMATE"}


def test_api_returns_each_measurement_with_its_kind(world):
    c = world["c"]
    for rule, typ in WANT.items():
        d = c.get(f"/api/v2/fixes/{world['fixes'][rule]}", headers=H).json()
        assert d["measurements"] and {m["type"] for m in d["measurements"]} == {typ}, rule
        assert all(m["type_label"] == E.LABELS[typ] and m["source"] and m["unit"] for m in d["measurements"])
    field = c.get(f"/api/v2/fixes/{world['fixes']['FIELD_EXPERIENCE_POOR']}", headers=H).json()["measurements"]
    assert all(m["percentile"] == 75 and m["scope"] == "page" and "sample" not in m for m in field)
    assert c.get(f"/api/v2/fixes/{world['fixes']['H2_MISSING']}", headers=H).json()["measurements"] == []


def _exports(world):
    import asyncpg
    from qc6 import export as ex
    from qc6.db.pool import _init

    async def go():
        pool = await asyncpg.create_pool(world["dsn"], min_size=1, max_size=2, init=_init)
        try:
            text = b"".join([x async for x in ex.csv_stream(pool, world["site"], world["run"])]).decode("utf-8-sig")
            path = await ex.xlsx_file(pool, world["site"], world["run"])
        finally:
            await pool.close()
        return text, path
    return asyncio.run(go())


def test_csv_and_xlsx_carry_the_kind_per_row(world):
    from openpyxl import load_workbook
    from qc6 import export as ex
    text, path = _exports(world)
    for rows in (list(csv.reader(io.StringIO(text))), [[("" if v is None else v) for v in r]
                                                       for r in load_workbook(path, read_only=True).active.iter_rows(values_only=True)]):
        h = next(i for i, r in enumerate(rows) if list(r[:len(ex.DETAIL_HEADER)]) == ex.DETAIL_HEADER)
        page_rows = [r for r in rows[h + 1:] if r and str(r[0]).startswith("https://ev.test")]
        by_page = {str(r[0]).rsplit("/", 1)[-1]: list(r) for r in page_rows}
        assert set(by_page) == {"a", "b", "c", "d", "e"}
        t, s = ex.DETAIL_HEADER.index("Evidence type"), ex.DETAIL_HEADER.index("Evidence source")
        assert by_page["a"][t] == "FIELD" and by_page["a"][s] == E.SRC_PSI_FIELD
        assert by_page["b"][t] == "LAB" and by_page["c"][t] == "REAL_BROWSER" and by_page["d"][t] == "CRAWLER_ESTIMATE"
        assert by_page["d"][s] == E.SRC_CRAWLER
        assert by_page["e"][t] == "" and by_page["e"][s] == ""                       # nothing measured: empty
        ph = next(i for i, r in enumerate(rows) if r[:2] == ["Problem no.", "Severity"])
        probs = {r[2]: list(r) for r in rows[ph + 1:ph + 6] if r and r[0]}
        assert sorted(r[ex.PROBLEM_HEADER.index("Evidence type")] for r in probs.values()) == \
            ["", "CRAWLER_ESTIMATE", "FIELD", "LAB", "REAL_BROWSER"]
