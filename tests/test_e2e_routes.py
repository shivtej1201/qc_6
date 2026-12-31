"""UI-1 route audit: every screen the side menu offers, plus the screens reached from inside the app (a page, the site,
your account, the design system), at a desk (1366 px) and on a phone (390 px), in light and dark:

- exactly one h1, and the page title names the screen;
- no sideways page scroll;
- no script or console errors;
- axe clean (WCAG 2.x A/AA rules as configured in test_e2e_ui._axe).

And at 1366 px: every screen carries the menu's own name as its h1 (UI-2 closed the last two gaps, New check and Live
crawl). H1_GAPS stays as the place to pin a deliberate exception, with the heading it has, so none slips in unnoticed."""
import asyncio
import os
from urllib.parse import quote

import pytest

from test_e2e_ui import WEB_DIST, _axe, app_url  # noqa: F401  (shared seeded app fixture)

pytestmark = pytest.mark.skipif(not os.path.isdir(WEB_DIST), reason="web app not built (cd web && npm run build)")

VIEWPORTS = ((1366, 900), (390, 844))
EXTRA = ("account", "design")   # site?id= and page?url= are added at run time from the switcher and the page list
# menu label -> the h1 a screen deliberately shows instead of the menu label (None: it varies). Empty in UI-2 and UI-3.
H1_GAPS: dict = {"History": None}     # UI-4: History is the History tab of the site's own page, whose h1 is the site address
MIGRATED = {"Command Center", "Sites", "New check", "Live crawl", "Crawl queue", "Schedules", "Health & trends", "Performance", "SEO report", "All pages", "Sitemap files", "Components", "Links", "Images",
            "Problems", "Tickets", "Email summary", "Search growth", "Log files", "Journeys", "Data explorer", "Custom search",
            "Settings", "Connections", "Reports", "Design system"}     # h1 == menu label (UI-4 adds Reports, Design system; Sitemap QC adds Sitemap files; WI-6 Components)

COLLECT_JS = """() => ({
    h1: [...document.querySelectorAll('main h1')].map(h => h.textContent.trim()),
    title: document.title,
    overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth })"""


def test_every_route_at_desk_and_phone_light_and_dark(app_url):  # noqa: F811
    from playwright.async_api import async_playwright

    async def go():
        out, errors = {}, []
        async with async_playwright() as p:
            b = await p.chromium.launch()
            # the menu itself is the list of routes
            page = await b.new_page(viewport={"width": 1366, "height": 900})
            await page.goto(f"{app_url}/#/today")
            await page.wait_for_selector(".rail nav a.nav")
            nav = await page.evaluate("""() => [...document.querySelectorAll('.rail nav a.nav')].map(a =>
                [a.getAttribute('href').replace('#/', ''), (a.querySelector('.nav-text') || a).textContent.trim()])""")
            # the switcher fills in once the site list has loaded, which can come after the menu on a slow machine
            await page.wait_for_function("() => (document.querySelector('.site-switch select') || {}).value")
            site_id = await page.evaluate("(document.querySelector('.site-switch select') || {}).value || ''")
            first_url = await page.evaluate("""async (sid) => (await (await fetch(`/api/v2/sites/${sid}/pages?q=`)).json()).pages[0].url""", site_id)
            first_page = "#/page?url=" + quote(first_url, safe="")
            await page.close()
            routes = [(h, label) for h, label in nav] + [(h, None) for h in EXTRA] + [(f"site?id={site_id}", None), (first_page[2:], None)]
            for w, h in VIEWPORTS:
                for scheme in ("light", "dark"):
                    ctx = await b.new_context(viewport={"width": w, "height": h}, has_touch=w < 800, color_scheme=scheme)
                    page = await ctx.new_page()
                    key = {"k": None}
                    page.on("pageerror", lambda e: errors.append((key["k"], str(e))))
                    page.on("console", lambda m: m.type == "error" and errors.append((key["k"], m.text)))
                    for route, label in routes:
                        key["k"] = (route, w, scheme)
                        await page.goto(f"{app_url}/#/{route}")
                        try:
                            await page.wait_for_selector("main h1", timeout=20000)
                        except Exception:                                # recorded below as "h1 x0" with the route
                            pass
                        await page.wait_for_load_state("networkidle")
                        await page.wait_for_timeout(300)
                        r = await page.evaluate(COLLECT_JS)
                        r["label"] = label
                        r["axe"] = await _axe(page)
                        out[key["k"]] = r
                    await ctx.close()
            await b.close()
        return nav, out, errors

    nav, out, errors = asyncio.run(go())
    assert not errors, errors
    labels = [label for _, label in nav]
    assert set(labels) == set(H1_GAPS) | MIGRATED, labels       # a new menu entry must be listed here deliberately
    bad = {}
    for k, r in out.items():
        route, w, _ = k
        problems = []
        if len(r["h1"]) != 1:
            problems.append(f"h1 x{len(r['h1'])}")
        if r["overflow"] > 0:
            problems.append(f"overflow {r['overflow']}px")
        if r["axe"]:
            problems.append(f"axe {r['axe']}")
        if not r["title"].endswith(" · CrawlPulse"):
            problems.append(f"title {r['title']!r}")
        if route == "account" and (r["title"] != "New check · CrawlPulse" or r["h1"] != ["New check"]):   # no local sign-in here:
            problems.append(f"account title {r['title']!r} h1 {r['h1']}")                                 # the address shows New check
        label = r["label"]
        if w == 1366 and label in MIGRATED and r["h1"] != [label]:
            problems.append(f"h1 {r['h1']} != menu {label!r}")
        if w == 1366 and label in H1_GAPS and H1_GAPS[label] is not None and r["h1"] != [H1_GAPS[label]]:
            problems.append(f"h1 {r['h1']} changed from the recorded gap {H1_GAPS[label]!r}: update H1_GAPS or MIGRATED")
        if problems:
            bad[k] = problems
    if os.environ.get("QC6_ROUTE_AUDIT_OUT"):                  # optional full report for a person to read
        import json
        with open(os.environ["QC6_ROUTE_AUDIT_OUT"], "w") as f:
            json.dump({"bad": {" ".join(map(str, k)): v for k, v in bad.items()},
                       "routes": {" ".join(map(str, k)): {"h1": r["h1"], "title": r["title"]} for k, r in out.items()}}, f, indent=1)
    assert not bad, bad
