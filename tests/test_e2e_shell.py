"""Revamp R1 in the browser: the application shell and the design system page.

At 320 / 375 / 768 / 1024 / 1366 px, light and dark:
- no sideways page scroll, text >= 12 px and targets >= 24 px in the page, no script errors, axe clean;
- above 900 px the app bar shows where you are (site / area / screen, the last one the current page); at 900 px and
  below the phone top bar does that job and the app bar is hidden.

And once:
- every screen address the old menu had (#/view) is still in the side menu, grouped, with nothing collapsed away;
- the theme picker (UI-1: in the top bar's Display menu) sets light or dark, remembers it across a reload, and "System"
  follows the operating system;
- the retired glass and Corbel themes and their fonts are gone, and the one sans and the mono ship with the app (UI-1);
- the design system page: the drawer is a modal dialog that takes focus, keeps it, closes on Escape and returns focus;
  the tabs work with the keyboard; axe is clean with the drawer open."""
import asyncio
import re
import os

import pytest

from test_e2e_responsive import METRICS_JS
from test_e2e_ui import WEB_DIST, _axe, app_url  # noqa: F401  (shared seeded app fixture)

pytestmark = pytest.mark.skipif(not os.path.isdir(WEB_DIST), reason="web app not built (cd web && npm run build)")
WIDTHS = (320, 375, 768, 1024, 1366)
OLD_SCREENS = {"start", "fixes", "tickets", "links", "data", "custom", "queue", "schedules", "email", "today", "insights", "seo",
               "growth", "pages", "journeys", "live", "logs", "connections", "settings"}     # the menu before R1
NEW_SCREENS = {"sites", "links?d=images", "performance",   # WP-3 adds Sites; UI-1 lists Images (a Links view); UI-3 adds Performance
               "reports", "site?tab=history", "design",      # UI-4: Reports, History (the site page's tab; id removed below), Design system
               "sitemaps",                                   # Sitemap QC: Sitemap files
               "components"}                                 # WI-6: Components (Website Intelligence)


def _errors(page, errors, key):
    page.on("pageerror", lambda e: errors.append((key, str(e))))
    page.on("console", lambda m: m.type == "error" and "fonts.g" not in m.text and errors.append((key, m.text)))


async def _goto(page, url, ready, errors=None):
    await page.goto(url)
    try:
        await page.wait_for_selector(ready)
    except Exception as e:                    # noqa: BLE001 - say what the page showed instead, then fail as before
        body = await page.evaluate("() => (document.body && document.body.innerText || '').slice(0, 800)")
        raise AssertionError(f"{url} at {page.viewport_size}: {ready!r} never appeared ({type(e).__name__}). "
                             f"Script errors so far: {errors or []}. The page showed: {body!r}") from e
    await page.wait_for_timeout(250)


def test_shell_and_design_page_at_every_width_light_and_dark(app_url):  # noqa: F811
    from playwright.async_api import async_playwright

    async def go():
        out, errors = {}, []
        async with async_playwright() as p:
            b = await p.chromium.launch()
            for screen, ready in (("fixes", ".table-wrap tbody tr"), ("design", ".tablist")):
                for w in WIDTHS:
                    for scheme in ("light", "dark"):
                        ctx = await b.new_context(viewport={"width": w, "height": 844 if w < 800 else 900}, has_touch=w < 800, color_scheme=scheme)
                        page = await ctx.new_page()
                        _errors(page, errors, (screen, w, scheme))
                        await _goto(page, f"{app_url}/#/{screen}", ready, errors)
                        out[(screen, w, scheme)] = {
                            "m": await page.evaluate(METRICS_JS), "axe": await _axe(page),
                            "bar": await page.evaluate("""() => { const a = document.querySelector('.appbar'), t = document.querySelector('.topbar');
                                const vis = e => !!e && getComputedStyle(e).display !== 'none';
                                return { appbar: vis(a), topbar: vis(t),
                                         crumbs: [...document.querySelectorAll('.appbar .crumbs li')].map(li => li.textContent.trim()),
                                         current: (document.querySelector('.appbar .crumbs [aria-current=page]') || {}).textContent || null,
                                         links: [...document.querySelectorAll('.appbar .crumbs a')].map(a => a.getAttribute('href')),
                                         title: document.title, sub: (document.querySelector('.topbar-title span') || {}).textContent || '' }; }""")}
                        await ctx.close()
            await b.close()
        return out, errors

    out, errors = asyncio.run(go())
    assert not errors, errors
    assert len(out) == 2 * len(WIDTHS) * 2
    for k, r in out.items():
        assert r["m"]["overflow"] <= 0 and not r["m"]["tinyN"] and not r["m"]["smallN"], (k, r["m"])
        assert r["axe"] == [], (k, r["axe"])
        screen, w, _ = k
        bar = r["bar"]
        if w > 900:
            assert bar["appbar"] and not bar["topbar"], (k, bar)
            want = ["Work", "Problems"] if screen == "fixes" else ["Settings", "Design system"]     # UI-1 menu groups
            assert bar["crumbs"][1:] == want and bar["current"] == want[-1], (k, bar)
            assert len(bar["links"]) == 1 and re.fullmatch(r"#/site\?id=\d+", bar["links"][0]), (k, bar)   # WP-3: the site links
            # to its page; the current page isn't a link
        else:
            assert bar["topbar"] and not bar["appbar"], (k, bar)
        assert bar["title"] == ("Problems" if screen == "fixes" else "Design system") + " · CrawlPulse", (k, bar)


def test_menu_keeps_every_screen_and_hides_none(app_url):  # noqa: F811
    from playwright.async_api import async_playwright

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await b.new_page(viewport={"width": 1366, "height": 900})
            errors = []
            _errors(page, errors, "menu")
            await _goto(page, f"{app_url}/#/today", ".rail nav")
            r = await page.evaluate("""() => ({
                hrefs: [...document.querySelectorAll('.rail nav a.nav')].map(a => a.getAttribute('href').replace('#/', '')),
                groups: [...document.querySelectorAll('.rail nav [role=group]')].map(g => [g.querySelector('.nav-label').textContent,
                         [...g.querySelectorAll('a.nav')].length]),
                collapsed: document.querySelectorAll('.rail details').length,
                hidden: [...document.querySelectorAll('.rail nav a.nav')].filter(a => !a.getBoundingClientRect().height).length })""")
            for v in sorted(OLD_SCREENS):                                   # every old address still opens its screen
                await page.goto(f"{app_url}/#/{v}")
                await page.wait_for_selector("main .view, main .panel, main h1", timeout=15000)
            await b.close()
            return r, errors

    r, errors = asyncio.run(go())
    assert not errors, errors
    hrefs = [re.sub(r"^site\?id=\d+&", "site?", h) for h in r["hrefs"]]       # History links to the current site's page
    assert any(re.match(r"^site\?id=\d+&tab=history$", h) for h in r["hrefs"]), r
    assert set(hrefs) == OLD_SCREENS | NEW_SCREENS and len(hrefs) == len(OLD_SCREENS) + len(NEW_SCREENS), r
    assert r["collapsed"] == 0 and r["hidden"] == 0, r
    assert [g for g, _ in r["groups"]] == ["Overview", "Crawl", "Intelligence", "Work", "Reports", "Data", "Settings"], r   # UI-1 (D-UI-5); UI-4 Reports


def test_theme_picker_remembers_light_dark_and_system(app_url):  # noqa: F811
    from playwright.async_api import async_playwright
    state_js = """() => ({ attr: document.documentElement.dataset.theme || null, stored: localStorage.getItem('qc6-theme'),
                     ground: getComputedStyle(document.documentElement).getPropertyValue('--ground').trim().toUpperCase(),
                     checked: (document.querySelector('.theme-pick [aria-checked=true]') || {}).textContent })"""

    async def display(page):                                                # UI-1: the picker lives in the Display menu
        if not await page.locator(".theme-pick").count():
            await page.get_by_role("button", name="Display").click()
        await page.wait_for_selector(".theme-pick")

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            ctx = await b.new_context(viewport={"width": 1366, "height": 900}, color_scheme="dark")
            page = await ctx.new_page()
            await _goto(page, f"{app_url}/#/today", ".appbar")
            await display(page)
            seen = {"start": await page.evaluate(state_js)}
            await page.get_by_role("radio", name="Light").click()
            seen["light"] = await page.evaluate(state_js)
            await page.reload()
            await page.wait_for_selector(".appbar")
            await display(page)
            seen["light_reload"] = await page.evaluate(state_js)
            await page.get_by_role("radio", name="System").click()
            seen["system"] = await page.evaluate(state_js)
            await page.reload()
            await page.wait_for_selector(".appbar")
            await display(page)
            seen["system_reload"] = await page.evaluate(state_js)
            await page.get_by_role("radio", name="Dark").click()
            await page.emulate_media(color_scheme="light")                   # an explicit choice beats the OS
            seen["dark_on_light_os"] = await page.evaluate(state_js)
            await b.close()
            return seen

    s = asyncio.run(go())     # UI-1 "Signal" grounds: light #F4F6F7, dark #0E1418
    assert s["start"]["checked"] == "System" and s["start"]["ground"] == "#0E1418", s     # OS is dark, nothing chosen
    assert s["light"] == {"attr": "light", "stored": "light", "ground": "#F4F6F7", "checked": "Light"}, s
    assert s["light_reload"] == s["light"], s
    assert s["system"] == {"attr": None, "stored": "system", "ground": "#0E1418", "checked": "System"}, s
    assert s["system_reload"] == s["system"], s
    assert s["dark_on_light_os"] == {"attr": "dark", "stored": "dark", "ground": "#0E1418", "checked": "Dark"}, s


def test_retired_themes_are_gone(app_url):  # noqa: F811
    from playwright.async_api import async_playwright

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await b.new_page(viewport={"width": 1366, "height": 900})
            await _goto(page, f"{app_url}/#/today", ".rail nav")
            r = await page.evaluate("""() => { const cs = getComputedStyle(document.documentElement);
                return { glass: cs.getPropertyValue('--g-scene').trim(), corbel: cs.getPropertyValue('--tile-sky').trim(),
                         fonts: [...document.querySelectorAll('link[rel=stylesheet]')].map(l => l.href).join(' '),
                         faces: [...document.fonts].map(f => f.family.replace(/"/g, '')),
                         thirdParty: [...document.querySelectorAll('link[href]')].map(l => l.href).filter(h => !h.startsWith(location.origin)),
                         body: getComputedStyle(document.body).fontFamily, ground: cs.getPropertyValue('--ground').trim() }; }""")
            await b.close()
            return r

    r = asyncio.run(go())
    assert r["glass"] == "" and r["corbel"] == "", r
    assert "Manrope" not in r["fonts"] and "Urbanist" not in r["fonts"], r
    # UI-1 (D-UI-2, D-UI-3): Instrument Sans and JetBrains Mono come from the app's own @font-face rules, nothing from Google
    assert r["thirdParty"] == [] and "fonts.g" not in r["fonts"], r
    assert {"Instrument Sans", "JetBrains Mono"} <= set(r["faces"]) and "Bricolage Grotesque" not in r["faces"], r
    assert r["body"].startswith('"Instrument Sans"'), r


def test_design_page_drawer_and_tabs_with_the_keyboard(app_url):  # noqa: F811
    from playwright.async_api import async_playwright

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await b.new_page(viewport={"width": 1366, "height": 900})
            errors = []
            _errors(page, errors, "design")
            await _goto(page, f"{app_url}/#/design", ".tablist")
            r = {}
            await page.get_by_role("tab", name="Status").focus()
            await page.keyboard.press("ArrowRight")
            r["tab"] = await page.evaluate("document.activeElement.textContent")
            opener = page.get_by_role("button", name="Open a drawer")
            await opener.focus()
            await page.keyboard.press("Enter")
            await page.wait_for_selector("[role=dialog]")
            r["dialog"] = await page.evaluate("""() => { const d = document.querySelector('[role=dialog]');
                return { modal: d.getAttribute('aria-modal'), name: document.getElementById(d.getAttribute('aria-labelledby')).textContent,
                         focusInside: d.contains(document.activeElement),
                         inert: [...document.querySelectorAll('#root > *')].every(e => e.hasAttribute('inert')) }; }""")
            for _ in range(6):
                await page.keyboard.press("Tab")
            r["still_inside"] = await page.evaluate("document.querySelector('[role=dialog]').contains(document.activeElement)")
            r["axe_open"] = await _axe(page)
            await page.keyboard.press("Escape")
            r["closed"] = await page.locator("[role=dialog]").count() == 0
            r["focus_back"] = await page.evaluate("document.activeElement.textContent")
            r["inert_after"] = await page.evaluate("document.querySelectorAll('#root [inert]').length")
            await b.close()
            return r, errors

    r, errors = asyncio.run(go())
    assert not errors, errors
    assert r["tab"] == "Actions", r
    assert r["dialog"] == {"modal": "true", "name": "Sample drawer", "focusInside": True, "inert": True}, r
    assert r["still_inside"] and r["axe_open"] == [], r
    assert r["closed"] and r["focus_back"] == "Open a drawer" and r["inert_after"] == 0, r
