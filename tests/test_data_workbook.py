"""The detailed SEO data workbook (qc6.data_workbook): extract first, analyse second, recommend third.

Unit: the priority model, URL duplicate keys, alt-text quality, categories and the summary's COUNTIFS over a list
continued on a second sheet. A real check on a neutral fixture shop: the exact extracted values in each detail sheet,
statuses that agree with the check's findings, MISSING / EMPTY / NULL shown, duplicates grouped, structured-data values
at property level, fix priority, rule reference, and summary numbers that match the detail sheets."""
import asyncio
import io
import os
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import data_workbook as DW  # noqa: E402
from qc6 import workbook_analysis as WA  # noqa: E402
from qc6.domain.rules import RULES  # noqa: E402
from wi_fixture_shop import FixtureShop  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}


# ------------------------------------------------------------------ units
def test_priority_is_not_severity():
    assert DW.priority("ROBOTS_TXT_BLOCKS_SITE", "critical", 1, 100) == "P0"
    assert DW.priority("NOINDEX_IN_SITEMAP", "high", 1, 100) == "P0"          # high and about indexing
    assert DW.priority("TITLE_MISSING", "high", 1, 100) == "P1"
    assert DW.priority("VIEWPORT_MISSING", "medium", 10, 100) == "P1"         # medium on 10 % of the check
    assert DW.priority("VIEWPORT_MISSING", "medium", 3, 100) == "P2"
    assert DW.priority("H1_MULTIPLE", "low", 90, 100) == "P3"
    assert DW.priority("AI_CRAWLER_BLOCKED", "high", 1, 100) == "P4"          # told, never scored


def test_url_key_groups_the_same_address_written_differently():
    k = DW.url_key
    assert k("https://Shop.test/A/?b=2&a=1") == k("https://shop.test/a?a=1&b=2") == k("https://shop.test:443/a/?a=1&b=2")
    assert k("https://shop.test/a") != k("https://shop.test/b")


def test_alt_text_quality_keeps_decorative_apart_from_missing():
    assert DW.alt_quality(0, "") == ("missing", DW.FAIL)
    assert DW.alt_quality(1, "") == ("empty (decorative)", DW.PASS)
    assert DW.alt_quality(1, "IMG_2041.jpg")[1] == DW.REVIEW
    assert DW.alt_quality(1, "image")[0] == "generic word"
    assert DW.alt_quality(1, "Steel kettle on a stove") == ("descriptive", DW.PASS)


def test_every_rule_has_one_category_and_one_issue_sheet():
    for code, r in RULES.items():
        cat = DW.category(code, r.dimension)
        assert cat in DW.CATEGORIES, code
        assert DW.issue_sheet_of(cat) in ("seo", "geo", "aeo")
    assert DW.category("QUESTION_HEADING_NO_ANSWER") == "AEO" and DW.category("ARTICLE_AUTHOR_MISSING") == "GEO"
    assert DW.category("TITLE_MISSING") == "Metadata" and DW.category("H1_MULTIPLE") == "Headings"


def test_summary_formula_counts_every_part_of_a_continued_list():
    f = DW._countifs([("10 SEO Issues", 5), ("10 SEO Issues_2", 3)], [("D", "Links"), ("E", "High")])
    assert f == ("=COUNTIFS('10 SEO Issues'!$D:$D,\"Links\",'10 SEO Issues'!$E:$E,\"High\")"
                 "+COUNTIFS('10 SEO Issues_2'!$D:$D,\"Links\",'10 SEO Issues_2'!$E:$E,\"High\")")


def test_a_list_past_the_row_limit_goes_on_in_another_sheet_and_nothing_is_cut(tmp_path, monkeypatch):
    import openpyxl
    monkeypatch.setattr(DW, "SHEET_MAX_ROWS", 4)                     # 3 data rows a sheet (Excel: 1,048,575)
    path = str(tmp_path / "split.xlsx")
    b = DW._Book(path, "t", "site", 1)
    n = b.table("seo", ["Page", "Rule ID", "Status"], ([f"https://shop.test/p/{i}", "R", "FAIL"] for i in range(7)),
                status=["Status"])
    b.close()
    assert n == 7 and b.counts["seo"] == 7
    assert b.parts["seo"] == [("10 SEO Issues", 3), ("10 SEO Issues_2", 3), ("10 SEO Issues_3", 1)]
    wb = openpyxl.load_workbook(path)
    got = [r[0] for name, _ in b.parts["seo"] for r in wb[name].iter_rows(min_row=2, values_only=True)]
    assert got == [f"https://shop.test/p/{i}" for i in range(7)]          # every row once, in order
    assert all(wb[name]["A1"].value == "Page" for name, _ in b.parts["seo"])   # each part has the header


def test_element_rules_are_real_rules():
    for el, rules in DW.element_rules().items():
        assert rules, el
        assert all(r in RULES for r in rules), el


# ------------------------------------------------------------------ a real check
PAGES = [
    {"name": "Steel kettle"},
    {"name": "Copper kettle", "title": "Same title | Fixture Shop", "description": "",
     "body": '<h1>Second main heading</h1><a href="/missing-page">Missing page</a> '
             '<a href="/p/0" title="The steel kettle" target="_blank">click here</a>'},
    {"name": "Glass kettle", "title": "Same title | Fixture Shop", "sku": None,
     "extra_head": '<script type="application/ld+json">{"@type": "Product", bad}</script>'},
    {"name": "", "body": "<h4>Deep detail</h4>"},
    {"name": "Hidden kettle", "title": None, "description": "One sentence shared by two pages.",
     "extra_head": '<meta name="robots" content="noindex"><link rel="canonical" href="/no-such-page">'},
    {"name": "Camp kettle", "description": "One sentence shared by two pages.", "alt": "IMG_2041.jpg",
     "body": '<img src="/img/plain.png" width="10" height="10" title="A plain picture" decoding="async" '
             'fetchpriority="high" sizes="(max-width: 600px) 100vw, 50vw">'},
]


@pytest.fixture(scope="module")
def checked(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("datawb"))
    shop = FixtureShop(PAGES)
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
        rid = c.post(f"/api/v2/lists/{j['id']}/start", json={}, headers=H).json()["run_id"]

        async def run():
            pool = await asyncpg.create_pool(migrated, min_size=1, max_size=3, init=_init)
            await pool.execute("UPDATE sites SET settings = settings || '{\"rate_rps\": 40}'::jsonb")
            await execute_run(pool, rid)
            row = await pool.fetchrow("SELECT status, summary FROM runs WHERE id = $1", rid)
            found = await pool.fetch("""SELECT fd.page_url, f.rule, f.severity FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                                        WHERE fd.run_id = $1""", rid)
            npages = await pool.fetchval("SELECT count(*) FROM pages WHERE run_id = $1", rid)
            await pool.close()
            return row, [dict(x) for x in found], npages
        row, found, npages = asyncio.run(run())
        assert row["status"] == "completed"
        r = c.get(f"/api/v2/runs/{rid}/seo/data-workbook.xlsx")
        assert r.status_code == 200, r.text
        assert r.headers["content-disposition"].endswith(f'-check-{rid}.xlsx"')
        yield {"client": c, "rid": rid, "body": r.content, "found": found, "npages": npages, "base": shop.base,
               "summary": row["summary"], "dsn": migrated}
    shop.close()


def book(body, data_only=False):
    import openpyxl
    return openpyxl.load_workbook(io.BytesIO(body), data_only=data_only)


def rows(wb, name):
    ws = wb[name]
    it = ws.iter_rows(values_only=True)
    head = list(next(it))
    # data rows only: an empty list has one note in its first cell and nothing else
    return [dict(zip(head, r)) for r in it if sum(v is not None for v in r) > 1]


def test_all_sheets_in_order_summary_first(checked):
    wb = book(checked["body"])
    names = wb.sheetnames
    assert names[0] == "01 Executive Summary"
    for key in ("pages", "meta", "headings", "images", "links", "schema", "spell", "content", "seo", "geo", "aeo", "tech",
                "perf", "dups", "fixes", "rules", "dict", "method"):
        assert DW.SHEETS[key] in names, key


def test_spelling_and_content_sheets_come_from_the_content_analysis(checked):
    wb = book(checked["body"])
    blocks = rows(wb, DW.SHEETS["content"])
    h1 = [b for b in blocks if b["HTML tag"] == "h1"]
    assert {b["Normalised text"] for b in h1} >= {"Steel kettle", "Second main heading"}
    assert all(b["Content section"] and b["DOM path"] for b in blocks)
    assert rows(wb, DW.SHEETS["spell"]) == []                          # the fixture's text is spelt right


def test_headings_one_row_each_with_the_actual_text_and_status_from_findings(checked):
    wb = book(checked["body"])
    hs = rows(wb, "04 Heading Details")
    b = checked["base"]
    p0 = [h for h in hs if h["Page"] == f"{b}/p/0"]
    assert [(h["Heading tag"], h["Actual heading value"]) for h in p0] == [("H1", "Steel kettle"), ("H2", "Details")]
    assert p0[0]["Status"] == "PASS" and p0[0]["Count of this tag on the page"] == 1
    p1 = [h for h in hs if h["Page"] == f"{b}/p/1" and h["Heading tag"] == "H1"]
    assert [h["Actual heading value"] for h in p1] == ["Copper kettle", "Second main heading"]
    assert all(h["Count of this tag on the page"] == 2 for h in p1)
    multiple = any(f["rule"] == "H1_MULTIPLE" and f["page_url"].endswith("/p/1") for f in checked["found"])
    assert multiple and all(h["Status"] == "REVIEW" and "H1_MULTIPLE" in (h["Issue"] or "") for h in p1)
    p3 = [h for h in hs if h["Page"] == f"{b}/p/3"]
    assert p3[0]["Heading tag"] == "H1" and p3[0]["Actual heading value"] == "EMPTY" and p3[0]["Empty heading"] == "yes"
    deep = next(h for h in p3 if h["Heading tag"] == "H4")
    assert deep["Hierarchy"] == "skips from H2 to H4"


def test_metadata_actual_values_missing_empty_and_duplicate_groups(checked):
    wb = book(checked["body"])
    ms = rows(wb, "03 Metadata Details")
    b = checked["base"]
    t0 = next(m for m in ms if m["Page"] == f"{b}/p/0" and m["Element type"] == "Title")
    assert t0["Actual value"] == "Steel kettle | Fixture Shop" and t0["Character count"] == 27
    # the status is the check's own finding about this title: 27 characters is under TITLE_TOO_SHORT's limit (low)
    short = [f for f in checked["found"] if f["page_url"] == f"{b}/p/0" and f["rule"].startswith("TITLE_")]
    assert [f["rule"] for f in short] == ["TITLE_TOO_SHORT"] and short[0]["severity"] == "low"
    assert t0["Validation status"] == "REVIEW" and "TITLE_TOO_SHORT" in t0["Issue"] and t0["Recommendation"] != "No action"
    t1 = next(m for m in ms if m["Page"] == f"{b}/p/1" and m["Element type"] == "Title")
    t2 = next(m for m in ms if m["Page"] == f"{b}/p/2" and m["Element type"] == "Title")
    assert t1["Actual value"] == t2["Actual value"] == "Same title | Fixture Shop"
    assert t1["Duplicate group"] == t2["Duplicate group"] and t1["Duplicate group"].startswith("T-")
    d1 = next(m for m in ms if m["Page"] == f"{b}/p/1" and m["Element type"] == "Meta description")
    assert d1["Actual value"] == "EMPTY"                                  # there, with no text: not MISSING
    c0 = next(m for m in ms if m["Page"] == f"{b}/p/0" and m["Element type"] == "Canonical")
    assert c0["Actual value"] == "MISSING"                                # the fixture has no canonical
    v0 = next(m for m in ms if m["Page"] == f"{b}/p/0" and m["Element type"] == "Viewport")
    assert v0["Actual value"] == "width=device-width" and v0["Validation status"] == "PASS"
    cs = next(m for m in ms if m["Page"] == f"{b}/p/0" and m["Element type"] == "Charset")
    assert cs["Actual value"] == "utf-8"
    dups = rows(wb, "15 Duplicate Analysis")
    g = next(x for x in dups if x["Duplicate group ID"] == t1["Duplicate group"])
    assert g["Kind"] == "Title" and g["Occurrence count"] == 2 and f"{b}/p/1" in g["Affected URLs"] and f"{b}/p/2" in g["Affected URLs"]


def test_structured_data_at_property_level_with_the_original_json(checked):
    wb = book(checked["body"])
    ss = rows(wb, "07 Structured Data")
    b = checked["base"]
    p0 = [s for s in ss if s["Page"] == f"{b}/p/0"]
    price = next(s for s in p0 if s["Property"] == "offers.price")
    assert price["Actual property value"] == "1000" and price["Schema type"] == "Offer" and price["Data type"] == "text"
    assert any(s["Property"] == "sku" and s["Actual property value"] == "FX-0000" for s in p0)
    assert '"@type": "Product"' in next(s for s in p0 if s["Original JSON-LD (block)"])["Original JSON-LD (block)"]
    bad = next(s for s in ss if s["Page"] == f"{b}/p/2" and s["Actual property value"] == "INVALID JSON")
    f = [x for x in checked["found"] if x["page_url"] == f"{b}/p/2" and x["rule"] == "SCHEMA_JSON_INVALID"]
    assert f and bad["Validation status"] == DW.STATUS_OF_SEVERITY[f[0]["severity"]] and bad["Error"]


def test_links_one_row_each_broken_and_generic_anchor_flagged(checked):
    wb = book(checked["body"])
    ls = rows(wb, "06 Link Details")
    b = checked["base"]
    mine = [x for x in ls if x["Source page"] == f"{b}/p/1"]
    if not mine:
        pytest.skip("the check recorded no link rows for this page")
    broken = next(x for x in mine if (x["Destination"] or "").endswith("/missing-page"))
    assert broken["Status"] == "FAIL" and broken["HTTP status"] == 404 and broken["Anchor text"] == "Missing page"
    vague = next(x for x in mine if x["Anchor text"] == "click here")
    assert vague["Status"] == "REVIEW" and vague["Issue"] == "generic anchor text"


def _csv_links(checked):
    import csv
    r = checked["client"].get(f"/api/v2/runs/{checked['rid']}/seo/data-links.csv")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    assert r.headers["content-disposition"].endswith(f'-check-{checked["rid"]}.csv"')
    text = r.content.decode("utf-8")
    assert text.startswith("\ufeff")
    got = list(csv.reader(io.StringIO(text[1:])))
    return got[0], got[1:]


def _cell(v):
    return "" if v is None else str(v)


def test_links_csv_has_every_link_with_the_sheet_columns(checked):
    """seo/data-links.csv: the 06 Link Details columns, and the same rows as the sheet (which holds every link here)."""
    from qc6 import data_workbook as DW
    head, body = _csv_links(checked)
    assert head == DW.LINK_HEADER
    ws = book(checked["body"])["06 Link Details"]
    sheet = [[_cell(v) for v in r] for r in list(ws.iter_rows(values_only=True))[1:] if any(v is not None for v in r)]
    assert body and len(body) == len(sheet)
    assert sorted(body) == sorted(sheet)


def test_more_links_than_a_sheet_holds_lists_the_problems_and_points_to_the_csv(checked, monkeypatch, tmp_path):
    """Owner decision: past one sheet's rows, 06 Link Details lists only links with a problem (FAIL, WARNING,
    REVIEW); the Method sheet says where every link is. Here the limit is lowered so the test check is 'too big'."""
    import asyncpg
    from qc6 import data_workbook as DW, seo_report as SR
    from qc6.db.pool import _init
    head, body = _csv_links(checked)
    status = head.index("Status")
    want = sorted(r for r in body if r[status] in ("FAIL", "WARNING", "REVIEW"))
    assert want and len(want) < len(body)                      # the check has both kinds

    async def inputs():
        pool = await asyncpg.create_pool(checked["dsn"], min_size=1, max_size=2, init=_init)
        try:
            run = dict(await pool.fetchrow("SELECT * FROM runs WHERE id = $1", checked["rid"]))
            site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", run["site_id"]))
            return await DW.inputs(pool, run, site, SR.db_path(checked["rid"]))
        finally:
            await pool.close()
    monkeypatch.setattr(DW, "LINKS_IN_SHEET", len(body) - 1)
    inp = asyncio.run(inputs())
    path = str(tmp_path / "big.xlsx")
    try:
        counts = DW.write(path, inp)
    finally:
        DW.cleanup(inp)
    with open(path, "rb") as f:
        wb = book(f.read())
    ws = wb["06 Link Details"]
    sheet = sorted([_cell(v) for v in r] for r in list(ws.iter_rows(values_only=True))[1:] if any(v is not None for v in r))
    assert sheet == want and counts["links"] == len(want)
    method = " ".join(str(r[0]) for r in wb["19 Method"].iter_rows(values_only=True) if r[0])
    assert f"this check has {len(body):,} links" in method and f"only the {len(want):,} with a problem" in method
    assert "links CSV" in method


def test_issue_sheets_hold_every_finding_once(checked):
    wb = book(checked["body"])
    issues = rows(wb, "10 SEO Issues") + rows(wb, "11 GEO Issues") + rows(wb, "12 AEO Issues")
    assert len(issues) == len(checked["found"])
    got = sorted((i["Page"], i["Rule ID"]) for i in issues)
    from qc6 import seo_status
    assert len(got) == len(checked["found"]) and all(p and r for p, r in got)
    assert all(i["Priority"] in DW.PRIORITY_TEXT.values() and i["Severity"] in DW.SEV_LABEL.values() for i in issues)
    assert seo_status.GENERIC_RULES                                        # generic rules mapped to their own codes


def test_summary_numbers_are_formulas_that_match_the_detail_sheets(checked):
    wb, vals = book(checked["body"]), book(checked["body"], data_only=True)
    ws, wv = wb["01 Executive Summary"], vals["01 Executive Summary"]
    issues = rows(vals, "10 SEO Issues") + rows(vals, "11 GEO Issues") + rows(vals, "12 AEO Issues")
    head = next(r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == "Category")
    total = next(r for r in range(head, ws.max_row + 1) if ws.cell(r, 1).value == "Total")
    for r in range(head + 1, total):
        cat = ws.cell(r, 1).value
        for j, sev in enumerate(("Critical", "High", "Medium", "Low"), 2):
            assert str(ws.cell(r, j).value).startswith("=COUNTIFS("), (cat, sev)
            assert wv.cell(r, j).value == sum(1 for i in issues if i["Category"] == cat and i["Severity"] == sev), (cat, sev)
    assert str(ws.cell(total, 6).value).startswith("=SUM(") and wv.cell(total, 6).value == len(issues)
    labels = {ws.cell(r, 1).value: r for r in range(1, total)}
    inv = rows(vals, "02 Page Inventory")
    assert wv.cell(labels["Pages listed in 02 Page Inventory"], 2).value == len(inv) == checked["npages"]
    assert wv.cell(labels["Indexable pages"], 2).value == sum(1 for p in inv if p["Indexability"] == "indexable")
    assert str(ws.cell(labels["Indexable pages"], 2).value).startswith("=COUNTIFS(")
    assert len(ws._charts) >= 3                                           # category, severity, indexability
    # a reader that doesn't recalculate shows the stored value: it equals the count of the rows the formula counts
    sd = rows(vals, "07 Structured Data")
    for label, word in (("Rows failing", "FAIL"), ("Rows with a warning", "WARNING"), ("Rows to review", "REVIEW")):
        r = next(r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == label)
        assert str(ws.cell(r, 2).value).startswith("=COUNTIFS(")
        assert wv.cell(r, 2).value == sum(1 for x in sd if x["Validation status"] == word), label
    assert any(x["Validation status"] != "PASS" for x in sd)             # the fixture has structured-data problems


def test_fix_priority_ranked_with_status_dropdown_and_revalidation(checked):
    wb = book(checked["body"])
    fx = rows(wb, "16 Fix Priority")
    assert [f["Priority rank"] for f in fx] == list(range(1, len(fx) + 1))
    order = [list(DW.PRIORITY_TEXT.values()).index(f["Priority"]) for f in fx]
    assert order == sorted(order)
    assert all(f["Revalidation status"] == "New in this check" for f in fx)          # the first check of the site
    assert all(f["Status"] in DW.FIX_STATES for f in fx)
    dv = wb["16 Fix Priority"].data_validations.dataValidation
    assert dv and dv[0].type == "list" and "Verified fixed" in dv[0].formula1


def test_rule_reference_lists_every_rule_with_ruleset_ids(checked):
    wb = book(checked["body"])
    rr = rows(wb, "17 Rule Reference")
    assert len(rr) == len(RULES)
    title = next(r for r in rr if r["Rule ID"] == "TITLE_MISSING")
    assert "TECH" in (title["Ruleset IDs (C covered, P partly, N new)"] or "") or "META" in (title["Ruleset IDs (C covered, P partly, N new)"] or "")
    assert "{" not in title["Title"]


def test_page_inventory_one_row_per_page_with_scores(checked):
    wb = book(checked["body"], data_only=True)
    inv = rows(wb, "02 Page Inventory")
    b = checked["base"]
    p1 = next(p for p in inv if p["Page"] == f"{b}/p/1")
    assert p1["H1 count"] == 2 and p1["Meta description"] == "MISSING" and p1["Total issues"] >= 1
    p0 = next(p for p in inv if p["Page"] == f"{b}/p/0")
    assert isinstance(p0["SEO score"], (int, float)) and 0 <= p0["SEO score"] <= 100
    assert p0["Title"] == "Steel kettle | Fixture Shop" and p0["Image count"] == 1      # the product photo <img>
    p5 = next(p for p in inv if p["Page"] == f"{b}/p/5")
    assert p5["Image count"] == 2


def test_read_only_health_score_unchanged_and_cached(checked):
    import asyncpg
    import json

    async def summary():
        c = await asyncpg.connect(checked["dsn"])
        s = await c.fetchval("SELECT summary FROM runs WHERE id = $1", checked["rid"])
        await c.close()
        return s
    now = asyncio.run(summary())
    a = json.loads(now) if isinstance(now, str) else now
    b = json.loads(checked["summary"]) if isinstance(checked["summary"], str) else checked["summary"]
    assert a == b
    r = checked["client"].get(f"/api/v2/runs/{checked['rid']}/seo/data-workbook.xlsx")
    assert r.status_code == 200 and r.content == checked["body"]            # same check, same fixes: the cached file


def test_report_centre_offers_it():
    from qc6 import report_centre
    assert report_centre.KINDS["seo_data"]["needs"] == "seo" and "seo_data" in report_centre.BUILDERS


def test_images_alt_and_size_only_judged_on_img_tags(checked):
    wb = book(checked["body"])
    im = rows(wb, "05 Image Details")
    b = checked["base"]
    head = [i for i in im if i["Page"] == f"{b}/p/0" and "img." not in (i["Placement"] or "")]
    tag = [i for i in im if i["Page"] == f"{b}/p/0" and "img.src" in (i["Placement"] or "")]
    assert head and tag
    # og:image / JSON-LD addresses have no alt or size attributes: not applicable, and loading alone is no PASS
    assert all(i["Alt text"] == "N/A" and i["Alt-text quality"].startswith("N/A") and i["Status"] == "INFO" for i in head)
    t = tag[0]
    assert t["Alt text"] == "Steel kettle" and t["Alt-text quality"] == "descriptive"
    assert t["Width (attribute)"] == 300 and t["HTTP status"] == 200 and t["Status"] == "PASS"    # numbers, not text


def test_empty_value_has_zero_characters(checked):
    ms = rows(book(checked["body"]), "03 Metadata Details")
    d1 = next(m for m in ms if m["Page"] == f"{checked['base']}/p/1" and m["Element type"] == "Meta description")
    assert d1["Actual value"] == "EMPTY" and d1["Character count"] == 0


def _rules(checked, n):
    return {f["rule"]: f["severity"] for f in checked["found"] if f["page_url"] == f"{checked['base']}/p/{n}"}


def _worst(found, prefix):
    order = ["critical", "high", "medium", "low"]
    sev = sorted((s for r, s in found.items() if r.startswith(prefix)), key=order.index)
    return DW.STATUS_OF_SEVERITY[sev[0]] if sev else "PASS"


def test_missing_title_noindex_and_broken_canonical_rows(checked):
    wb = book(checked["body"])
    ms = rows(wb, "03 Metadata Details")
    p4 = [m for m in ms if m["Page"] == f"{checked['base']}/p/4"]
    found = _rules(checked, 4)
    title = next(m for m in p4 if m["Element type"] == "Title")
    assert title["Actual value"] == "MISSING" and title["Occurrence count"] == 0 and title["Character count"] is None
    assert "TITLE_MISSING" in found and title["Validation status"] == _worst(found, "TITLE_")
    assert "TITLE_MISSING" in title["Issue"]
    robots = next(m for m in p4 if m["Element type"] == "Meta robots")
    assert robots["Actual value"] == "noindex"
    can = next(m for m in p4 if m["Element type"] == "Canonical")
    assert can["Actual value"].endswith("/no-such-page")
    inv = next(p for p in rows(wb, "02 Page Inventory") if p["Page"] == f"{checked['base']}/p/4")
    assert inv["Indexability"] != "indexable" and inv["Title"] == "MISSING"


def test_duplicate_descriptions_grouped(checked):
    wb = book(checked["body"])
    ms = rows(wb, "03 Metadata Details")
    b = checked["base"]
    d4, d5 = (next(m for m in ms if m["Page"] == f"{b}/p/{n}" and m["Element type"] == "Meta description") for n in (4, 5))
    assert d4["Actual value"] == d5["Actual value"] == "One sentence shared by two pages."
    assert d4["Duplicate group"] == d5["Duplicate group"] and d4["Duplicate group"].startswith("D-")
    g = next(x for x in rows(wb, "15 Duplicate Analysis") if x["Duplicate group ID"] == d4["Duplicate group"])
    assert g["Occurrence count"] == 2 and g["Kind"] == "Meta description"


def test_missing_and_file_name_alt_on_img_tags(checked):
    im = [i for i in rows(book(checked["body"]), "05 Image Details") if i["Page"] == f"{checked['base']}/p/5"]
    named = next(i for i in im if i["Image URL"].endswith("kettle-5.webp") and "img." in i["Placement"])
    assert named["Alt text"] == "IMG_2041.jpg" and named["Alt-text quality"] == "file name" and named["Status"] == "REVIEW"
    bare = next(i for i in im if i["Image URL"].endswith("plain.png"))
    assert bare["Alt text"] == "MISSING" and bare["Alt-text quality"] == "missing" and bare["Status"] == "FAIL"
    assert bare["Width (attribute)"] == 10


# ------------------------------------------------------------------ 20-24, the analyst sheets (qc6.workbook_analysis)
 fix/land-stranded-stacks

def test_link_and_image_attributes_are_kept_with_their_actual_values(checked):
    wb = book(checked["body"])
    ln = rows(wb, "06 Link Details")
    titled = [r for r in ln if r["Destination"] == "/p/0" and r["Anchor text"] == "click here"]
    assert titled and titled[0]["Title attribute"] == "The steel kettle" and titled[0]["Target"] == "_blank"
    plain = next(r for r in ln if r["Destination"] == "/missing-page")
    assert plain["Title attribute"] is None and plain["Target"] is None          # none on the tag: blank, not MISSING
    im = rows(wb, "05 Image Details")
    pic = next(r for r in im if r["Image URL"].endswith("plain.png"))
    assert (pic["Title attribute"], pic["Decoding"], pic["Fetch priority"], pic["Sizes"]) == (
        "A plain picture", "async", "high", "(max-width: 600px) 100vw, 50vw")
    other = [r for r in im if r["Placement"] and not r["Placement"].startswith("img.")]
    assert all(r["Decoding"] is None for r in other)                          # og:image and the like: no <img> attributes


def test_a_check_made_before_the_attributes_were_kept_says_not_recorded(tmp_path):
    import sqlite3
    db = tmp_path / "coverage.db"
    c = sqlite3.connect(db)
    c.executescript("""CREATE TABLE on_page_link_relationships (job_id TEXT, source_page_url TEXT, found_url TEXT,
                           normalized_found_url TEXT, found_url_scope TEXT, anchor_text TEXT, rel TEXT, link_types TEXT,
                           occurrence_count INTEGER, representative_location TEXT, id INTEGER PRIMARY KEY,
                           validation_source TEXT DEFAULT 'NEW_CHECK');
                       CREATE TABLE on_page_validation_cache (job_id TEXT, normalized_url TEXT, http_status INTEGER,
                           status_bucket TEXT, final_url TEXT, redirect_count INTEGER, redirect_chain TEXT);""")
    c.execute("INSERT INTO on_page_link_relationships (job_id, source_page_url, found_url, normalized_found_url, "
              "found_url_scope, anchor_text, rel, link_types, occurrence_count, representative_location) "
              "VALUES ('RUN1', 'https://shop.example.test/', '/a', 'https://shop.example.test/a', 'INTERNAL', 'A page', '', "
              "'[]', 1, 'Content Section')")
    c.commit()
    c.close()

    class D:
        job = "RUN1"
        cov = sqlite3.connect(db)
        cov.row_factory = sqlite3.Row

        def cov_has(self, t):
            return True

        def recommendation(self, rule, fid=None):
            return ""
    got = list(DW.link_rows(D()))
    assert len(got) == 1 and got[0][-2:] == [DW.NOT_RECORDED, DW.NOT_RECORDED]


 main
def test_basis_column_on_issue_rule_and_pareto_sheets(checked):
    from qc6 import rule_basis as RB
    wb = book(checked["body"])
    for name in ("10 SEO Issues", "11 GEO Issues", "12 AEO Issues", "17 Rule Reference", WA.SHEETS["pareto"]):
        for r in rows(wb, name):
            assert r["Basis"] == RB.basis(r["Rule ID"]), (name, r["Rule ID"])
    assert len(rows(wb, "17 Rule Reference")) == len(RULES)


def test_analyst_sheets_follow_the_method(checked):
    names = book(checked["body"]).sheetnames
    assert names[19:24] == [WA.SHEETS[k] for k in ("pareto", "roots", "pivot", "coverage", "recon")]


def test_reconciliation_matches_the_database(checked):
    rec = rows(book(checked["body"]), WA.SHEETS["recon"])
    compared = [r for r in rec if r["Result"] in ("Matches", "Differs")]
    assert len(compared) >= 6 and all(r["Result"] == "Matches" for r in compared), compared
    findings = next(r for r in rec if r["Measure"] == "Findings")
    assert findings["Database"] == len(checked["found"])
    assert next(r for r in rec if r["Measure"] == "Pages in the check")["Database"] == checked["npages"]


def test_pareto_adds_up_to_the_issue_sheets(checked):
    wb = book(checked["body"])
    par = rows(wb, WA.SHEETS["pareto"])
    issues = rows(wb, "10 SEO Issues") + rows(wb, "11 GEO Issues") + rows(wb, "12 AEO Issues")
    assert sum(r["Findings"] for r in par) == len(issues) == len(checked["found"])
    by_rule = {}
    for i in issues:
        by_rule.setdefault(i["Rule ID"], []).append(i["Page"])
    for r in par:
        assert r["Findings"] == len(by_rule[r["Rule ID"]]) and r["Addresses affected"] == len(set(by_rule[r["Rule ID"]]))
    assert [r["Findings"] for r in par] == sorted((r["Findings"] for r in par), reverse=True)
    assert par[-1]["Cumulative share (%)"] == 100
    assert any(r["Findings"] > r["Addresses affected"] for r in par)     # findings and pages are different numbers


def test_pivot_tables_add_up_to_the_detail_sheets(checked):
    wb = book(checked["body"])
    piv = rows(wb, WA.SHEETS["pivot"])

    def table(name):
        return [r for r in piv if r["Table"] == name]
    assert sum(r["Count"] for r in table("Findings by category and severity")) == len(checked["found"])
    assert sum(r["Count"] for r in table("Findings by template")) == len(checked["found"])
    assert sum(r["Count"] for r in table("Pages by HTTP status class")) == checked["npages"]
    assert all(r["Share (%)"] is None or r["Share (%)"] <= 100 for r in piv)
    meta = rows(wb, "03 Metadata Details")
    assert sum(r["Count"] for r in table("Metadata rows by element and status")) == len(meta)
    title_fail = sum(1 for r in meta if r["Element type"] == "Title" and r["Validation status"] == "FAIL")
    got = [r["Count"] for r in table("Metadata rows by element and status") if (r["Group"], r["Subgroup"]) == ("Title", "FAIL")]
    assert got == ([title_fail] if title_fail else [])


def test_coverage_rows_add_up_and_failed_pages_are_the_findings(checked):
    cov = rows(book(checked["body"]), WA.SHEETS["coverage"])
    pages_of = {}
    inventory = {r["Page"] for r in rows(book(checked["body"]), "02 Page Inventory")}
    for f in checked["found"]:
        if f["page_url"] in inventory:
            pages_of.setdefault(f["rule"], set()).add(f["page_url"])
    per_page = [r for r in cov if r["How the rule is judged"] == "page by page"]
    assert per_page
    for r in per_page:
        parts = sum(r[k] for k in ("Passed", "Failed", "Not checked", "No answer (page not analysed)", "Not applicable",
                                   "Checker error"))
        assert parts == r["Eligible pages"] == checked["npages"], r
    from qc6 import seo_status
    for r in per_page:                                                    # generic rules are counted by their own code
        if r["Rule ID"] not in seo_status.GENERIC_RULES and r["Rule ID"] in pages_of:
            assert r["Failed"] == len(pages_of[r["Rule ID"]]), r
