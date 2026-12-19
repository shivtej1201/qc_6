"""SEO-1a/1b in the browser: the Page screen's SEO cards (with what was found on the page) and the Problems screen's SEO element and SEO status filters, at
phone, tablet and desktop widths, light and dark, with axe."""
import asyncio
import os

import pytest

from test_e2e_responsive import METRICS_JS
from test_e2e_ui import WEB_DIST, _axe, app_url  # noqa: F401  (shared seeded app fixture)

pytestmark = pytest.mark.skipif(not os.path.isdir(WEB_DIST), reason="web app not built (cd web && npm run build)")
WIDTHS = (320, 390, 768, 1024, 1366)
STATES = {"FAIL", "WARNING", "PASS", "NOT_TESTED", "NOT_APPLICABLE"}
# The Page screen's other panels are covered by test_e2e_ui / test_e2e_responsive (its pre-existing "Fixes on this page"
# links are smaller than 24px): the size guard here measures the SEO panel only.
SEO_METRICS_JS = METRICS_JS.replace("'main *'", "'.seo-panel *'").replace(
    "document.querySelectorAll('button, a[href], input, select, [role=button], [role=tab]')",
    "document.querySelectorAll('.seo-panel :is(button, a[href], input, select, summary, [role=button])')")
assert SEO_METRICS_JS != METRICS_JS


def _console(errors):
    def on(m):
        if m.type == "error" and "fonts.googleapis.com" not in m.text and "connect-src" not in m.text:
            errors.append(m.text)
    return on


async def _open_page(page, app_url):  # noqa: F811
    await page.goto(f"{app_url}/#/page")
    await page.locator("tr.click").first.click()
    await page.wait_for_selector(".seo-card")
    await page.wait_for_timeout(400)


def test_page_seo_cards(app_url):  # noqa: F811
    from playwright.async_api import async_playwright
    shots = os.environ.get("QC6_SHOTS")

    async def go():
        out, errors = {}, []
        async with async_playwright() as p:
            b = await p.chromium.launch()
            for w in WIDTHS:
                for scheme in ("light", "dark") if w in (390, 1366) else ("light",):
                    ctx = await b.new_context(viewport={"width": w, "height": 844 if w < 800 else 900}, has_touch=w < 800,
                                              color_scheme=scheme)
                    page = await ctx.new_page()
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.on("console", _console(errors))
                    await _open_page(page, app_url)
                    cards = await page.evaluate("""() => [...document.querySelectorAll('.seo-card')].map(c => ({
                        key: c.dataset.key, state: c.dataset.state, chip: c.querySelector('h3 + .seo-chip, .seo-chip')?.dataset.state,
                        expected: !!c.querySelector('p'), rules: c.querySelectorAll('li[data-rule]').length }))""")
                    await page.locator(".seo-card details summary").first.click()
                    await page.wait_for_timeout(200)
                    m = await page.evaluate(SEO_METRICS_JS)
                    recs = await page.locator(".seo-card .seo-recs li").count()
                    found = await page.evaluate("""() => [...document.querySelectorAll('.seo-card')].filter(c =>
                        c.dataset.state === 'FAIL' || c.dataset.state === 'WARNING').map(c => !!c.querySelector('.seo-recs li'))""")
                    outcomes = await page.locator(".seo-card details li[data-rule] .sub").count()
                    evidence = await page.evaluate("""() => [...document.querySelectorAll('.seo-card .seo-evidence')].map(e => ({
                        key: e.dataset.ev, card: e.closest('.seo-card').dataset.key, text: e.innerText.trim().length }))""")
                    out[(w, scheme)] = {"cards": cards, "metrics": m, "axe": await _axe(page),
                                        "select": await page.locator("#seo-h ~ * select, .seo-panel select").count(),
                                        "recs": recs, "found": found, "outcomes": outcomes, "evidence": evidence}
                    if shots and scheme == "light":
                        await page.locator(".seo-panel").screenshot(path=os.path.join(shots, f"seo-page-{w}.png"))
                    if shots and w == 1366 and scheme == "dark":
                        await page.locator(".seo-panel").screenshot(path=os.path.join(shots, "seo-page-1366-dark.png"))
                    await ctx.close()
            await b.close()
        return out, errors

    out, errors = asyncio.run(go())
    assert not errors, errors
    for k, r in out.items():
        cards = r["cards"]
        assert len(cards) == 12, (k, cards)
        assert all(c["state"] in STATES and c["chip"] == c["state"] and c["expected"] and c["rules"] > 0 for c in cards), (k, cards)
        assert r["metrics"]["overflow"] <= 0 and not r["metrics"]["tinyN"] and not r["metrics"]["smallN"], (k, r["metrics"])
        assert r["axe"] == [], (k, r["axe"])
        assert r["select"] == 1, k                                   # the check picker
        assert r["found"] and all(r["found"]), (k, r["found"])     # every card with problems says what to do
        assert r["outcomes"] > 0, k                                  # each rule says what happened to it
        ev = {e["key"] for e in r["evidence"]}                       # SEO-1b: what was found on the page, per card
        assert {"title", "description", "indexing", "canonical", "url", "headings", "schema"} <= ev, (k, r["evidence"])
        assert all(e["key"] == e["card"] and e["text"] > 0 for e in r["evidence"]), (k, r["evidence"])
    states = {c["state"] for c in out[(1366, "light")]["cards"]}
    assert "PASS" in states and states & {"FAIL", "WARNING"}, states   # a real check: some pass, some problems


def test_problems_filter_by_seo_element(app_url):  # noqa: F811
    from playwright.async_api import async_playwright
    shots = os.environ.get("QC6_SHOTS")

    async def go():
        out, errors = {}, []
        async with async_playwright() as p:
            b = await p.chromium.launch()
            for w in (390, 1366):
                ctx = await b.new_context(viewport={"width": w, "height": 844 if w < 800 else 900}, has_touch=w < 800)
                page = await ctx.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                await page.goto(f"{app_url}/#/fixes?view=all")
                await page.wait_for_selector("#fix-cat option:nth-child(2)", state="attached")
                opts = await page.locator("#fix-cat option").all_inner_texts()
                label = await page.evaluate("document.querySelector('label[for=fix-cat]')?.textContent")
                rows_all = await page.locator(".table-wrap tbody tr").count()
                counts = {}
                for key in ("title", "schema"):
                    await page.select_option("#fix-cat", key)
                    await page.wait_for_timeout(700)
                    counts[key] = await page.locator(".table-wrap tbody tr:not(:has(td.empty))").count()
                await page.goto(f"{app_url}/#/fixes?view=all&category=title")      # the card's link lands filtered
                await page.wait_for_selector("#fix-cat option:nth-child(2)", state="attached")
                await page.wait_for_timeout(500)
                linked = await page.locator("#fix-cat").input_value()
                m = await page.evaluate(METRICS_JS)
                out[w] = {"opts": opts, "label": label, "all": rows_all, "counts": counts, "linked": linked, "metrics": m,
                          "axe": await _axe(page)}
                if shots:
                    await page.screenshot(path=os.path.join(shots, f"seo-problems-{w}.png"))
                await ctx.close()
            await b.close()
        return out, errors

    out, errors = asyncio.run(go())
    assert not errors, errors
    for w, r in out.items():
        assert len(r["opts"]) == 13 and r["opts"][0] == "Every SEO element", r["opts"]
        assert r["label"] == "SEO element", r
        assert r["all"] > 0 and 0 < r["counts"]["title"] <= r["all"], r
        assert r["linked"] == "title", r
        assert r["metrics"]["overflow"] <= 0 and not r["metrics"]["tinyN"] and not r["metrics"]["smallN"], (w, r["metrics"])
        assert r["axe"] == [], (w, r["axe"])


def test_problems_filter_by_seo_status(app_url):  # noqa: F811
    """The SEO status filter alone and with the element filter; rows show their status; an empty result says why."""
    from playwright.async_api import async_playwright

    async def go():
        out, errors = {}, []
        async with async_playwright() as p:
            b = await p.chromium.launch()
            for w in (390, 1366):
                ctx = await b.new_context(viewport={"width": w, "height": 844 if w < 800 else 900}, has_touch=w < 800)
                page = await ctx.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("console", _console(errors))
                await page.goto(f"{app_url}/#/fixes?view=all")
                await page.wait_for_selector("#fix-cat option:nth-child(2)", state="attached")
                await page.wait_for_timeout(500)
                opts = await page.locator("#fix-seo option").all_inner_texts()
                label = await page.evaluate("document.querySelector('label[for=fix-seo]')?.textContent")
                rows = {}
                for st in ("FAIL", "WARNING", "NOT_TESTED", "PASS", "NOT_APPLICABLE"):
                    await page.select_option("#fix-seo", st)
                    await page.wait_for_timeout(700)
                    chips = await page.locator(".table-wrap tbody tr .seo-chip").evaluate_all("els => els.map(e => e.dataset.state)")
                    empty = await page.locator(".table-wrap tbody td.empty").all_inner_texts()
                    rows[st] = {"chips": chips, "empty": empty,
                                "count": await page.locator(".table-wrap tbody tr:not(:has(td.empty))").count()}
                await page.select_option("#fix-seo", "FAIL")
                await page.select_option("#fix-cat", "schema")
                await page.wait_for_timeout(700)
                both = await page.locator(".table-wrap tbody tr .seo-chip").evaluate_all("els => els.map(e => e.dataset.state)")
                both_empty = await page.locator(".table-wrap tbody td.empty").all_inner_texts()
                m = await page.evaluate(METRICS_JS)
                axe = await _axe(page)
                await page.locator("text=Clear filters").click()
                await page.wait_for_timeout(700)
                cleared = (await page.locator("#fix-seo").input_value(), await page.locator("#fix-cat").input_value())
                await page.goto(f"{app_url}/#/fixes?view=all&seo_status=FAIL")
                await page.wait_for_timeout(900)
                linked = await page.locator("#fix-seo").input_value()
                out[w] = {"opts": opts, "label": label, "rows": rows, "both": both, "both_empty": both_empty, "metrics": m,
                          "axe": axe, "cleared": cleared, "linked": linked}
                await ctx.close()
            await b.close()
        return out, errors

    out, errors = asyncio.run(go())
    assert not errors, errors
    for w, r in out.items():
        assert r["opts"] == ["Every SEO status", "Fail", "Warning", "Not tested", "Pass", "Not applicable"], r["opts"]
        assert r["label"] == "SEO status"
        assert sum(x["count"] for x in r["rows"].values()) > 0, r["rows"]
        for st, x in r["rows"].items():
            assert x["chips"] == [st] * x["count"], (w, st, x)                 # only problems with that status
            assert (x["count"] == 0) == bool(x["empty"]), (w, st, x)
            if x["empty"]:
                assert "match" in x["empty"][0], x                               # a clear empty state
        assert set(r["both"]) <= {"FAIL"} and (r["both"] or r["both_empty"]), r
        assert r["cleared"] == ("", "") and r["linked"] == "FAIL", r
        assert r["metrics"]["overflow"] <= 0 and not r["metrics"]["tinyN"] and not r["metrics"]["smallN"], (w, r["metrics"])
        assert r["axe"] == [], (w, r["axe"])
