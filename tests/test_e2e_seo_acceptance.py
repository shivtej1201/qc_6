"""SEO-1e acceptance in the browser: every SEO screen (the Page screen's SEO panel, Problems filtered by SEO element and
status, the SEO report) at exactly 320 / 375 / 768 / 1024 / 1366 px, light and dark, with axe. Nothing overflows the
page, text stays >= 12px and targets >= 24px within the SEO parts, no script errors, and the SEO controls can be reached
with the keyboard."""
import asyncio
import os

import pytest

from test_e2e_responsive import METRICS_JS
from test_e2e_ui import WEB_DIST, _axe, app_url  # noqa: F401  (shared seeded app fixture)

pytestmark = pytest.mark.skipif(not os.path.isdir(WEB_DIST), reason="web app not built (cd web && npm run build)")
WIDTHS = (320, 375, 768, 1024, 1366)
TARGETS = "button, a[href], input, select, [role=button], [role=tab]"


def scoped(sel):
    js = METRICS_JS.replace("'main *'", f"'{sel} *'").replace(
        f"document.querySelectorAll('{TARGETS}')", f"document.querySelectorAll('{sel} :is(button, a[href], input, select, summary, [role=button])')")
    assert js != METRICS_JS
    return js


async def _page_seo(page, app_url):  # noqa: F811
    await page.goto(f"{app_url}/#/page")
    await page.locator("tr.click").first.click()
    await page.wait_for_selector(".seo-card")
    await page.locator(".seo-card details summary").first.click()
    return ".seo-panel", "#seo-h ~ * select, .seo-panel select"


async def _problems(page, app_url):  # noqa: F811
    await page.goto(f"{app_url}/#/fixes?view=all&category=title")
    await page.wait_for_selector("#fix-cat option:nth-child(2)", state="attached")
    await page.wait_for_selector(".table-wrap tbody tr")
    return "main", "#fix-cat"


async def _report(page, app_url):  # noqa: F811
    await page.goto(f"{app_url}/#/seo")
    await page.wait_for_selector(".seo-dist tbody tr")
    return ".seo-report", ".seo-files a"


SCREENS = {"page_seo": _page_seo, "problems": _problems, "seo_report": _report}


def test_every_seo_screen_at_every_required_width_light_and_dark(app_url):  # noqa: F811
    from playwright.async_api import async_playwright

    async def go():
        out, errors = {}, []
        async with async_playwright() as p:
            b = await p.chromium.launch()
            for name, open_ in SCREENS.items():
                for w in WIDTHS:
                    for scheme in ("light", "dark"):
                        ctx = await b.new_context(viewport={"width": w, "height": 844 if w < 800 else 900}, has_touch=w < 800,
                                                  color_scheme=scheme)
                        page = await ctx.new_page()
                        page.on("pageerror", lambda e, k=(name, w, scheme): errors.append((k, str(e))))
                        page.on("console", lambda m, k=(name, w, scheme): m.type == "error" and "fonts.googleapis.com" not in m.text
                                and "connect-src" not in m.text and errors.append((k, m.text)))
                        sel, control = await open_(page, app_url)
                        await page.wait_for_timeout(300)
                        reached = False                      # Tab from the top of the page until an SEO control has focus
                        await page.locator("body").focus()
                        for _ in range(80):
                            await page.keyboard.press("Tab")
                            if await page.evaluate("s => !!document.activeElement && document.activeElement.matches(s)", control):
                                reached = True
                                break
                        out[(name, w, scheme)] = {"m": await page.evaluate(scoped(sel)), "axe": await _axe(page), "keyboard": reached}
                        await ctx.close()
            await b.close()
        return out, errors

    out, errors = asyncio.run(go())
    assert not errors, errors
    assert len(out) == len(SCREENS) * len(WIDTHS) * 2
    for k, r in out.items():
        assert r["m"]["overflow"] <= 0 and not r["m"]["tinyN"] and not r["m"]["smallN"], (k, r["m"])
        assert r["axe"] == [], (k, r["axe"])
        assert r["keyboard"], k
