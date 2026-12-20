"""Responsive guard for the web app (UI-F): at phone, tablet and desktop widths every key screen keeps its content on
the page (no sideways page scroll), no text under 12px, controls at least 24px, Problems and Pages turn into cards
on a phone, and between 901 and 1200px the side menu is a 72px icon rail that opens on keyboard focus."""
import asyncio
import os

import pytest

from test_e2e_ui import WEB_DIST, app_url  # noqa: F401  (shared seeded app fixture)

pytestmark = pytest.mark.skipif(not os.path.isdir(WEB_DIST), reason="web app not built (cd web && npm run build)")

SCREENS = ["today", "start", "insights", "live", "fixes", "pages", "links", "journeys", "tickets", "settings"]
WIDTHS = [1366, 1024, 768, 390, 360]

# Measured in the page. Exempt, as WCAG 2.5.8 allows: a link inside a sentence, an input whose <label> is the target,
# anything hidden or screen-reader-only.
METRICS_JS = """() => {
    const seen = e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
        return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && !e.closest('.sr-only'); };
    const name = e => e.tagName.toLowerCase() + (typeof e.className === 'string' && e.className ? '.' + e.className.trim().split(/\\s+/)[0] : '')
        + ' "' + (e.textContent || e.getAttribute('aria-label') || '').trim().slice(0, 30) + '"';
    const doc = document.documentElement;
    const overflow = Math.max(doc.scrollWidth, document.body.scrollWidth) - window.innerWidth;
    const tiny = [], small = [];
    for (const e of document.querySelectorAll('main *')) {
        if (!e.childNodes.length || ![...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
        if (!seen(e)) continue;
        const fs = parseFloat(getComputedStyle(e).fontSize);
        if (fs < 12) tiny.push(name(e) + ' ' + fs + 'px');
    }
    for (const e of document.querySelectorAll('button, a[href], input, select, [role=button], [role=tab]')) {
        if (!seen(e)) continue;
        if (e.matches('input[type=checkbox], input[type=radio]') && (e.closest('label') || (e.id && document.querySelector('label[for="' + e.id + '"]')))) continue;
        if (e.matches('a[href]') && e.closest('p')) continue;
        const r = e.getBoundingClientRect();
        if (r.height < 23.5 || r.width < 23.5) small.push(name(e) + ' ' + Math.round(r.width) + 'x' + Math.round(r.height));
    }
    return { overflow, tiny: tiny.slice(0, 8), tinyN: tiny.length, small: small.slice(0, 8), smallN: small.length };
}"""

CARDS_JS = """() => {
    const wrap = document.querySelector('.table-wrap.rt'); if (!wrap) return { found: false };
    const rows = [...wrap.querySelectorAll('tbody tr')];
    return { found: true, rows: rows.length,
             grid: rows.filter(r => getComputedStyle(r).display === 'grid').length,
             head: getComputedStyle(wrap.querySelector('thead')).display,
             sideScroll: wrap.scrollWidth - wrap.clientWidth,
             sort: !!document.querySelector('.rt-sort select') && getComputedStyle(document.querySelector('.rt-sort')).display !== 'none' };
}"""


async def _open(page, app_url, view):  # noqa: F811
    await page.goto(f"{app_url}/#/{view}")
    await page.wait_for_selector("h1")
    await page.wait_for_timeout(600)


def test_every_key_screen_fits_reads_and_taps_at_every_width(app_url):  # noqa: F811
    from playwright.async_api import async_playwright

    async def go():
        bad, errors = {}, []
        async with async_playwright() as p:
            b = await p.chromium.launch()
            for w in WIDTHS:
                ctx = await b.new_context(viewport={"width": w, "height": 844 if w < 800 else 900}, has_touch=w < 800)
                page = await ctx.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                for v in SCREENS:
                    await _open(page, app_url, v)
                    m = await page.evaluate(METRICS_JS)
                    if m["overflow"] > 0 or m["tinyN"] or m["smallN"]:
                        bad[f"{v}@{w}"] = m
                await ctx.close()
            await b.close()
        return bad, errors

    bad, errors = asyncio.run(go())
    assert not errors, errors
    assert not bad, bad


def test_problems_and_pages_become_cards_on_a_phone_and_stay_tables_on_desktop(app_url):  # noqa: F811
    from playwright.async_api import async_playwright

    async def go():
        out = {}
        async with async_playwright() as p:
            b = await p.chromium.launch()
            for w in (390, 1366):
                ctx = await b.new_context(viewport={"width": w, "height": 844 if w < 800 else 900}, has_touch=w < 800)
                page = await ctx.new_page()
                for v in ("fixes", "pages"):
                    await _open(page, app_url, v)
                    out[(v, w)] = await page.evaluate(CARDS_JS)
                await ctx.close()
            await b.close()
        return out

    out = asyncio.run(go())
    for v in ("fixes", "pages"):
        phone, desk = out[(v, 390)], out[(v, 1366)]
        assert phone["found"] and phone["rows"] > 0, (v, phone)
        assert phone["grid"] == phone["rows"], (v, phone)          # every row is a card
        assert phone["head"] == "none" and phone["sideScroll"] <= 1, (v, phone)
        assert desk["grid"] == 0 and desk["head"] != "none", (v, desk)
    assert out[("pages", 390)]["sort"] and not out[("pages", 1366)]["sort"]   # sorting still reachable without the header


def test_side_menu_is_an_icon_rail_between_901_and_1200_and_opens_on_keyboard_focus(app_url):  # noqa: F811
    from playwright.async_api import async_playwright

    async def go():
        out = {}
        async with async_playwright() as p:
            b = await p.chromium.launch()
            for w in (1024, 1200, 1201, 1366):
                page = await b.new_page(viewport={"width": w, "height": 900})
                await _open(page, app_url, "fixes")
                # the pointer rests on the content: Playwright starts it at (0, 0), on the rail since the rail sits flush
                # with the window edge (revamp R1), and a hovered rail is open by design (checked below)
                await page.mouse.move(w - 10, 450)
                await page.wait_for_timeout(600)
                out[w] = await page.evaluate("""() => ({ rail: Math.round(document.querySelector('.rail').getBoundingClientRect().width),
                    main: Math.round(document.querySelector('main').getBoundingClientRect().left) })""")
                if w == 1024:
                    await page.mouse.move(20, 450)                       # over the rail: it opens ...
                    await page.wait_for_timeout(600)
                    out["hover"] = await page.evaluate("Math.round(document.querySelector('.rail').getBoundingClientRect().width)")
                    await page.mouse.move(w - 10, 450)
                    await page.locator(".rail .jump").focus()
                    await page.wait_for_timeout(600)                     # the rail widens with a short transition
                    out["focus"] = await page.evaluate("Math.round(document.querySelector('.rail').getBoundingClientRect().width)")
                    out["main_after"] = await page.evaluate("Math.round(document.querySelector('main').getBoundingClientRect().left)")
                await page.close()
            await b.close()
        return out

    out = asyncio.run(go())
    assert out[1024]["rail"] == 72 and out[1200]["rail"] == 72, out
    assert out[1024]["main"] < 140, out                             # content starts right after the rail
    assert out[1201]["rail"] > 200 and out[1366]["rail"] > 200, out
    assert out["hover"] > 200, out                                  # opened by the pointer
    assert out["focus"] > 200, out                                  # opened over the content ...
    assert out["main_after"] == out[1024]["main"], out             # ... without pushing it


def test_collapsed_rail_keeps_every_control_named_for_screen_readers(app_url):  # noqa: F811
    from playwright.async_api import async_playwright
    from test_e2e_ui import _axe

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await b.new_page(viewport={"width": 1024, "height": 900})
            await _open(page, app_url, "fixes")
            await page.mouse.move(1000, 450)                                 # keep the rail collapsed
            names = await page.evaluate("""() => [...document.querySelectorAll('.rail a[href], .rail button')]
                .filter(e => e.getBoundingClientRect().width > 0).map(e => e.innerText.trim() || e.textContent.trim())""")
            bad = await _axe(page)
            await b.close()
        return names, bad

    names, bad = asyncio.run(go())
    assert names and all(names), names
    assert any(n.startswith("Jump to") for n in names), names
    assert bad == [], bad
