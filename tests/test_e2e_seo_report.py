"""SEO-1d in the browser: the SEO report screen (#/seo) at 320 / 375 / 768 / 1024 / 1366 px, light and dark, with axe:
the counts shown are the API's, nothing overflows, text and targets keep their minimum sizes."""
import asyncio
import os

import pytest

from test_e2e_responsive import METRICS_JS
from test_e2e_ui import WEB_DIST, _axe, app_url  # noqa: F401  (shared seeded app fixture)

pytestmark = pytest.mark.skipif(not os.path.isdir(WEB_DIST), reason="web app not built (cd web && npm run build)")
WIDTHS = (320, 375, 768, 1024, 1366)
REPORT_METRICS_JS = METRICS_JS.replace("'main *'", "'.seo-report *'").replace(
    "document.querySelectorAll('button, a[href], input, select, [role=button], [role=tab]')",
    "document.querySelectorAll('.seo-report :is(button, a[href], input, select, summary, [role=button])')")
assert REPORT_METRICS_JS != METRICS_JS


def test_seo_report_screen(app_url):  # noqa: F811
    from playwright.async_api import async_playwright
    shots = os.environ.get("QC6_SHOTS")

    async def go():
        out, errors = {}, []
        async with async_playwright() as p:
            b = await p.chromium.launch()
            for w in WIDTHS:
                for scheme in ("light", "dark") if w in (375, 1366) else ("light",):
                    ctx = await b.new_context(viewport={"width": w, "height": 844 if w < 800 else 900}, has_touch=w < 800, color_scheme=scheme)
                    page = await ctx.new_page()
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.on("console", lambda m: m.type == "error" and "fonts.googleapis.com" not in m.text and errors.append(m.text))
                    async with page.expect_response(lambda r: "/seo/summary" in r.url) as resp:
                        await page.goto(f"{app_url}/#/seo")
                    api = await (await resp.value).json()
                    await page.wait_for_selector(".seo-dist tbody tr")
                    await page.wait_for_timeout(300)
                    shown = await page.evaluate("""() => [...document.querySelectorAll('.seo-dist')[0].querySelectorAll('tbody tr')].map(r =>
                        [r.querySelector('th').textContent.trim(), ...[...r.querySelectorAll('td.num')].map(td => td.textContent.trim())])""")
                    await page.get_by_role("button", name="Download").click()        # the files sit in one menu
                    await page.wait_for_selector(".seo-files a")
                    links = await page.evaluate("() => [...document.querySelectorAll('.seo-files a')].map(a => a.getAttribute('href'))")
                    out[(w, scheme)] = {"api": api, "shown": shown, "links": links, "m": await page.evaluate(REPORT_METRICS_JS),
                                        "axe": await _axe(page), "top": await page.locator(".seo-top:not(.sga-list) li").count()}
                    if shots:
                        await page.screenshot(path=os.path.join(shots, f"seo-report-{w}-{scheme}.png"), full_page=True)
                    await ctx.close()
            await b.close()
        return out, errors
    out, errors = asyncio.run(go())
    assert not errors, errors
    order = ("FAIL", "WARNING", "NOT_TESTED", "PASS", "NOT_APPLICABLE")
    for k, r in out.items():
        api = r["api"]
        want = [[c["label"], *[f"{c['counts'][s]:,}" for s in order]] for c in api["categories"]]
        assert r["shown"] == want, (k, r["shown"], want)
        rid = api["check"]["id"]
        assert r["links"] == [f"/api/v2/runs/{rid}/seo/report.pdf", f"/api/v2/runs/{rid}/seo/report.pdf?audience=technical",
                              f"/api/v2/runs/{rid}/seo/report.xlsx", f"/api/v2/runs/{rid}/seo/data-workbook.xlsx",
                              f"/api/v2/runs/{rid}/seo/data-links.csv", f"/api/v2/runs/{rid}/content-quality.xlsx"]
        assert r["top"] == len(api["top_issues"]) > 0
        assert r["m"]["overflow"] <= 0 and not r["m"]["tinyN"] and not r["m"]["smallN"], (k, r["m"])
        assert r["axe"] == [], (k, r["axe"])
