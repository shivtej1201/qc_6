"""SEO-1e acceptance in the browser: every SEO screen at exactly 320 / 375 / 768 / 1024 / 1366 px, light and dark, with axe.

Screens: the SEO overview (#/seo), the report downloads, the report history (comparison with another check), the Page
screen's SEO panel, its Related pages section, and Problems filtered by SEO element.

For each screen, width and theme:
- nothing overflows the page; text stays >= 12px and targets >= 24px within the SEO part; no script errors;
- axe finds nothing;
- an SEO control can be reached with Tab from the top of the page, and the focused control shows a visible focus ring;
- every status chip (Pass, Fail, Warning, Not tested, Not applicable, Not scored, severity) carries its state as text, so
  it never depends on colour alone.

The history screen needs a second finished check. The test makes one by copying the seeded check (its runs row,
findings and per-check directory), like the comparison test in test_e2e_ui.py. Related pages uses the same API
response tamper as test_e2e_seo_status.py, so the section shows a canonical, mobile and hreflang relationship."""
import asyncio
import json
import os
import shutil

import pytest

from test_e2e_responsive import METRICS_JS
from test_e2e_seo_status import REL, _open_page
from test_e2e_ui import WEB_DIST, _axe, app_url  # noqa: F401  (shared seeded app fixture)

pytestmark = pytest.mark.skipif(not os.path.isdir(WEB_DIST), reason="web app not built (cd web && npm run build)")
WIDTHS = (320, 375, 768, 1024, 1366)
TARGETS = "button, a[href], input, select, [role=button], [role=tab]"
HISTORY = ".seo-report .panel:has(select[aria-label='Check to compare with'])"

FOCUS_JS = """() => { const e = document.activeElement; if (!e) return null;
  const s = getComputedStyle(e);
  return { outline: s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) >= 1, shadow: s.boxShadow !== 'none' }; }"""

CHIPS_JS = """sel => [...document.querySelectorAll(`${sel} :is(.seo-chip, .not-scored, .sev)`)]
  .filter(e => e.offsetParent !== null)
  .map(e => ({ text: (e.textContent || '').trim(), label: e.getAttribute('aria-label') || '' }))"""


def scoped(sel):
    js = METRICS_JS.replace("'main *'", json.dumps(f"{sel} *")).replace(       # json: selectors may hold quotes
        f"document.querySelectorAll('{TARGETS}')",
        f"document.querySelectorAll({json.dumps(sel + ' :is(button, a[href], input, select, summary, [role=button])')})")
    assert js != METRICS_JS
    return js


async def _overview(page, app_url):  # noqa: F811
    await page.goto(f"{app_url}/#/seo")
    await page.wait_for_selector(".seo-dist tbody tr")
    return ".seo-report", "select[aria-label='Check to report on']"


async def _reports(page, app_url):  # noqa: F811
    await page.goto(f"{app_url}/#/seo")
    await page.get_by_role("button", name="Download").click()                # the three files sit in one menu
    await page.wait_for_selector(".seo-files a")
    return ".seo-files", ".seo-files a"


async def _history(page, app_url):  # noqa: F811
    await page.goto(f"{app_url}/#/seo")
    await page.wait_for_selector(f"{HISTORY} .seo-dist tbody tr")
    return HISTORY, "select[aria-label='Check to compare with']"


async def _page_seo(page, app_url):  # noqa: F811
    await _open_page(page, app_url)
    await page.locator(".seo-card details.seo-rules summary").first.click()
    return ".seo-panel", "#seo-h ~ * select, .seo-panel select, .seo-panel summary"


async def _related(page, app_url):  # noqa: F811
    async def tamper(route):
        r = await route.fetch()
        d = await r.json()
        d["relations"] = REL
        await route.fulfill(response=r, body=json.dumps(d))
    await page.route("**/page/seo*", tamper)
    await _open_page(page, app_url)
    await page.wait_for_selector(".rel-own")
    return ".seo-related", ".seo-related a"


async def _problems(page, app_url):  # noqa: F811
    await page.goto(f"{app_url}/#/fixes?view=all&category=title")
    await page.wait_for_selector("#fix-cat option:nth-child(2)", state="attached")
    await page.wait_for_selector(".table-wrap tbody tr")
    return "main", "#fix-cat"


SCREENS = {"seo_overview": _overview, "reports": _reports, "report_history": _history, "page_seo": _page_seo,
           "related_pages": _related, "problems": _problems}


async def _second_check(dsn):
    """A copy of the newest finished check, one day later: the history screen then has two checks to compare."""
    import asyncpg
    from qc6 import seo_report as SR
    c = await asyncpg.connect(dsn)
    try:
        n = await c.fetchval("SELECT count(*) FROM runs WHERE status = 'completed'")
        if n >= 2:
            return
        old = await c.fetchval("SELECT max(id) FROM runs WHERE status = 'completed'")
        new = await c.fetchval("""INSERT INTO runs (site_id, kind, status, options, summary, started_at, finished_at)
                                  SELECT site_id, kind, status, options, summary, started_at, finished_at + interval '1 day'
                                  FROM runs WHERE id = $1 RETURNING id""", old)
        await c.execute("""INSERT INTO pages (run_id, url, path, template_id, http_status, final_url, title, facts, fetched_at)
                           SELECT $2, url, path, template_id, http_status, final_url, title, facts, fetched_at FROM pages WHERE run_id = $1""",
                        old, new)
        await c.execute("""INSERT INTO findings (run_id, fix_id, page_url, subject, evidence, source)
                           SELECT $2, fix_id, page_url, subject, evidence, source FROM findings WHERE run_id = $1""", old, new)
        src, dst = os.path.dirname(SR.db_path(old)), os.path.dirname(SR.db_path(new))
        shutil.copytree(src, dst, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("seo_summary*.json", "*-wal", "*-shm"))
    finally:
        await c.close()


def test_every_seo_screen_at_every_required_width_light_and_dark(app_url, migrated):  # noqa: F811
    from playwright.async_api import async_playwright
    asyncio.run(_second_check(migrated))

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
                        reached, focus = False, None          # Tab from the top of the page until an SEO control has focus
                        await page.evaluate("() => { document.activeElement && document.activeElement.blur(); window.scrollTo(0, 0); }")
                        for _ in range(120):
                            await page.keyboard.press("Tab")
                            if await page.evaluate("s => !!document.activeElement && document.activeElement.matches(s)", control):
                                reached, focus = True, await page.evaluate(FOCUS_JS)
                                break
                        out[(name, w, scheme)] = {"m": await page.evaluate(scoped(sel)), "axe": await _axe(page), "keyboard": reached,
                                                  "focus": focus, "chips": await page.evaluate(CHIPS_JS, sel)}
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
        assert r["focus"] and (r["focus"]["outline"] or r["focus"]["shadow"]), (k, r["focus"])
        assert all(c["text"] or c["label"] for c in r["chips"]), (k, r["chips"])
    # Screens that show states show them as chips with text: Related pages and the history comparison at least.
    assert all(out[("report_history", w, s)]["chips"] for w in WIDTHS for s in ("light", "dark"))
