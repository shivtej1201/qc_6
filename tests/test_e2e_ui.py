"""End to end through the real web app in Chromium (blueprint §14): Today -> Fixes -> assign -> "I've fixed it" ->
Insights, no setup screens left, a keyboard-only path, and axe on every screen (0 serious/critical on our own UI)."""
import asyncio
import json
import os
import socket
import threading
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from fixture_site import FixtureSite  # noqa: E402
from qc6 import services  # noqa: E402
from qc6.settings import settings  # noqa: E402

WEB_DIST = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "dist")
AXE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "qc6", "assets", "axe.min.js")
pytestmark = pytest.mark.skipif(not os.path.isdir(WEB_DIST), reason="web app not built (cd web && npm run build)")
SCREENS = ["start", "today", "insights", "growth", "live", "fixes", "fixes?layout=board", "pages", "links", "links?d=anchors", "journeys", "tickets"]


@pytest.fixture(scope="module")
def app_url(migrated, tmp_path_factory):
    site = FixtureSite()
    settings.data_dir = str(tmp_path_factory.mktemp("e2e"))
    import asyncpg
    import uvicorn
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        await pool.execute("TRUNCATE workspaces CASCADE")          # this module owns the database from here on
        ws = await services.create_workspace(pool, "E2E Co", "lead@e2e.test", "Asha Rao")
        await services.add_member(pool, ws["workspace_id"], "dev@e2e.test", "Rahul Mehta", "editor")
        sid = await services.create_site(pool, ws["workspace_id"], "Fixture", site.base, {"rate_rps": 40, "visitors": 3})
        rid = await services.start_run(pool, sid, "full", {"urls": site.urls(3), "fast_visits": True, "fast_journeys": True,
                                                          "per_template": 2, "images": False})
        await execute_run(pool, rid, fast_journeys=True)
        await pool.close()
    asyncio.run(seed())
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    from qc6.api.app import app
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    t.join(timeout=10)
    site.close()


async def _until_hash(page, prefix: str, tries: int = 100):
    """Wait for a route change. (wait_for_function evaluates a string, which our CSP rightly forbids.)"""
    for _ in range(tries):
        if (await page.evaluate("location.hash")).startswith(prefix):
            return
        await page.wait_for_timeout(100)
    raise AssertionError(f"never reached {prefix}: {await page.evaluate('location.hash')}")


SETTLE_JS = """async () => {
    // time-based only: a scroll-driven animation (the table edge cue) finishes only when scrolled to its end
    const finite = document.getAnimations().filter(a => a.effect && a.timeline === document.timeline && a.effect.getComputedTiming().endTime !== Infinity);
    // each one, or its own remaining time: Chromium can leave a finished transition's promise pending for ever (PR #72)
    await Promise.all(finite.map(a => Promise.race([a.finished.catch(() => null), new Promise(r => setTimeout(r,
        Math.max(0, a.effect.getComputedTiming().endTime - (a.currentTime || 0)) / Math.max(Math.abs(a.playbackRate || 1), 0.01) + 100))])));
    // GSAP tweens (motion.ts) run on requestAnimationFrame with inline styles, so getAnimations() never sees them:
    // also wait until no element is still part-faded, or a staggered reveal is measured as a blended colour
    const fading = () => Array.from(document.querySelectorAll('[style]')).some(e => {
        const o = e.style.opacity; return (o !== '' && parseFloat(o) < 1) || e.style.visibility === 'hidden';
    });
    for (let i = 0; i < 100 && fading(); i++) await new Promise(r => setTimeout(r, 50));
    await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
}"""


async def _axe(page):
    with open(AXE, encoding="utf-8") as f:
        await page.evaluate(f.read() + "\n;window.axe = axe;")      # evaluate, not a <script>: our CSP blocks inline scripts
    await page.evaluate(SETTLE_JS)                                    # colours mid-transition would be measured wrong
    res = await page.evaluate("""async () => {
        const r = await axe.run(document, { resultTypes: ['violations'] });
        return r.violations.filter(v => ['serious', 'critical'].includes(v.impact))
                 .map(v => ({ id: v.id, impact: v.impact, nodes: v.nodes.slice(0, 3).map(n => n.target.join(' ') + ' ' + JSON.stringify(((n.any||[])[0]||{}).data||{})) }));
    }""")
    return res


def test_ui_end_to_end(app_url):
    from playwright.async_api import async_playwright

    async def go():
        problems, errors = {}, []
        async with async_playwright() as p:
            b = await p.chromium.launch()
            for scheme in ("light", "dark"):
                page = await b.new_page(viewport={"width": 1280, "height": 900}, color_scheme=scheme)
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("console", lambda m: m.type == "error" and errors.append(m.text))
                for v in SCREENS:
                    await page.goto(f"{app_url}/#/{v}")
                    await page.wait_for_selector("h1")
                    await page.wait_for_timeout(700)                     # let the reveal animation finish
                    bad = await _axe(page)
                    if bad:
                        problems[f"{scheme}:{v}"] = bad
                await page.close()

            # the main path: Fixes -> open one -> give it to Rahul -> "I've fixed it"
            page = await b.new_page(viewport={"width": 1280, "height": 900})
            await page.goto(f"{app_url}/#/fixes")
            await page.locator("tr[data-fix]").first.click()
            await page.wait_for_selector("#fix-title")
            await page.select_option("#owner", label="Rahul Mehta")
            await page.wait_for_selector("text=Rahul Mehta now owns this fix.")
            await page.get_by_role("button", name="I've fixed it").click()
            await page.wait_for_selector("text=Marked fixed. The next check will confirm it.")
            drawer_bad = await _axe(page)
            await page.keyboard.press("Escape")
            await page.wait_for_selector("#fix-title", state="detached")

            # Insights shows the check; the old setup screens are gone (they land on New check)
            await page.goto(f"{app_url}/#/insights")
            await page.wait_for_selector("text=Health over time")
            await page.get_by_role("button", name="Show as table").first.click()
            assert await page.locator("table").count() >= 2
            await page.goto(f"{app_url}/#/settings")            # Settings is one screen for site + server options
            await page.wait_for_selector("h1:text('Settings')")
            for gone in ("access", "integrations", "setup"):
                await page.goto(f"{app_url}/#/{gone}")
                await page.wait_for_selector("h1:text('New check')")
            assert await page.locator(".rail a[href='#/access'], .rail a[href='#/integrations']").count() == 0

            # keyboard only: tab to the Fixes link in the rail, open it, open a fix with Enter
            # A fresh load, so Tab starts at the top of the document. After in-app navigation Chromium continues from
            # wherever focus was on the previous screen, and the number of stops before the menu then depends on that
            # screen's content (20 to 30 here), which made this step fail intermittently (UI-3 macOS, UI-4 Linux).
            await page.goto(f"{app_url}/#/today")
            await page.reload()
            await page.wait_for_selector("h1")
            for _ in range(30):
                await page.keyboard.press("Tab")
                if await page.evaluate("document.activeElement && document.activeElement.getAttribute('href') === '#/fixes'"):
                    break
            else:
                raise AssertionError("the Problems link in the menu was not reached with Tab")
            await page.keyboard.press("Enter")
            await page.wait_for_selector("tr[data-fix]")
            await page.locator("tr[data-fix]").first.focus()
            await page.keyboard.press("Enter")
            await page.wait_for_selector("#fix-title")
            focused = await page.evaluate("document.activeElement && document.activeElement.textContent")

            # quick jump: Ctrl+K, type, arrow down to a fix, Enter opens it
            await page.keyboard.press("Escape")                       # close the fix drawer from the keyboard step
            await page.wait_for_selector("#fix-title", state="detached")
            await page.goto(f"{app_url}/#/today")
            await _until_hash(page, "#/today")
            await page.wait_for_selector(".kpi")                     # Today's own content, not the previous screen's heading
            await page.evaluate("""() => { window.__qc = []; const t = (m) => window.__qc.push(Math.round(performance.now()) + ' ' + m);
                window.addEventListener('hashchange', () => t('hash ' + location.hash));
                document.addEventListener('focusin', (e) => t('focus ' + e.target.tagName + '.' + (e.target.className || '') + ' ' + (e.target.getAttribute('href') || '')), true);
                document.addEventListener('keydown', (e) => t('keydown ' + e.key + ' on ' + document.activeElement.tagName), true);
                document.addEventListener('keypress', (e) => t('keypress ' + e.key + ' on ' + document.activeElement.tagName), true); }""")
            await page.mouse.move(640, 300)                           # the pointer rests where the list will appear
            await page.keyboard.press("Control+k")
            await page.wait_for_selector("[role=dialog][aria-label='Quick jump']")
            palette_bad = await _axe(page)
            # type only once the search box has the focus (on a slow machine the dialog can paint first)
            for _ in range(50):
                if await page.evaluate("document.activeElement && document.activeElement.closest('[aria-label=\"Quick jump\"]') !== null && document.activeElement.tagName === 'INPUT'"):
                    break
                await page.wait_for_timeout(100)
            await page.keyboard.type("pages")
            await page.wait_for_selector("[role=option]:has-text('All pages')")
            opts = await page.locator("[role=option]").all_inner_texts()
            await page.keyboard.press("Enter")
            try:
                await _until_hash(page, "#/pages")
            except AssertionError:
                raise AssertionError(f"quick jump didn't open All pages. options={opts} trace={await page.evaluate('window.__qc')}")
            jumped = await page.evaluate("location.hash")

            # phone: menu button opens the slide-in menu with focus inside; every screen fits the width
            await page.set_viewport_size({"width": 390, "height": 844})
            await page.goto(f"{app_url}/#/today")
            await page.wait_for_selector(".kpi")
            await page.click("button[aria-label='Open the menu']")
            await page.wait_for_timeout(350)
            menu_focus = await page.evaluate("document.activeElement && document.activeElement.getAttribute('aria-label')")
            menu_bad = await _axe(page)
            await page.click(".rail a[href='#/links']")
            await _until_hash(page, "#/links")
            menu_closed = False
            for _ in range(30):                                   # the menu closes right after the route changes
                menu_closed = await page.evaluate("!document.querySelector('.app').classList.contains('menu-open')")
                if menu_closed:
                    break
                await page.wait_for_timeout(50)
            phone_overflow = {}
            for v in SCREENS:
                await page.goto(f"{app_url}/#/{v}")
                await page.wait_for_selector("h1")
                await page.wait_for_timeout(300)
                ov = await page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
                if ov > 0:
                    phone_overflow[v] = ov

            # narrow screen: no sideways scrolling
            await page.set_viewport_size({"width": 390, "height": 844})
            await page.goto(f"{app_url}/#/insights")
            await page.wait_for_selector("text=Health over time")
            overflow = await page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            await b.close()
        return problems, drawer_bad, errors, focused, overflow, (palette_bad, jumped, menu_focus, menu_bad, menu_closed, phone_overflow)

    problems, drawer_bad, errors, focused, overflow, nav = asyncio.run(go())
    palette_bad, jumped, menu_focus, menu_bad, menu_closed, phone_overflow = nav
    assert palette_bad == [] and menu_bad == [], (palette_bad, menu_bad)
    assert jumped.startswith("#/pages")
    assert menu_focus == "Close the menu" and menu_closed
    assert phone_overflow == {}, phone_overflow
    assert problems == {}, problems
    assert drawer_bad == [], drawer_bad
    # axe tries to fetch() cross-origin stylesheets to read their rules; our CSP (connect-src 'self') rightly blocks
    # that. The page itself loads the same stylesheet through <link> (style-src) and logs no errors without axe.
    errors = [e for e in errors if not ("fonts.googleapis.com" in e and "connect-src" in e)]
    assert errors == [], errors
    assert focused == "Close"                                   # focus moves into the fix drawer
    assert overflow <= 0, f"page scrolls sideways by {overflow}px at phone width"


def test_keyboard_focus_after_changing_screens_without_reload(app_url):
    """After a client-side screen change (no page reload) the focus is on the new screen's <main>, so the next Tab goes
    to the new screen's first control rather than continuing from where the previous screen's content was. Covers an
    in-content link, a menu link, the skip link (which must not be taken for a route) and the phone menu."""
    from playwright.async_api import async_playwright
    ACTIVE = """() => { const a = document.activeElement; if (!a || a === document.body) return 'body';
        return (a.id ? '#' + a.id : a.tagName) + (a.closest('main') ? ' in-main' : '') + (a.closest('.rail') ? ' in-rail' : ''); }"""

    FOCUSABLE = "a[href], button:not([disabled]), input, select, textarea, summary"

    async def mark(page):                      # remember this screen's <main>, to know when the next one has replaced it
        await page.evaluate("() => { window.__qcMain = document.getElementById('main'); }")

    async def new_screen(page, what):
        """Wait until a new <main> has replaced the marked one and shows its heading and a control (not the previous
        screen's, which stay on the page until React commits the new one), then until the focus has settled."""
        js = (f"(m => !!m && m !== window.__qcMain && !!m.querySelector('h1') && "
              f"!!m.querySelector({json.dumps(FOCUSABLE)}))(document.getElementById('main'))")
        await _until_true(page, js)
        for _ in range(30):                    # the focus moves in an effect after the commit: give it a moment
            if await page.evaluate("document.activeElement === document.getElementById('main')"):
                break
            await page.wait_for_timeout(50)

    async def tab_lands_in_main(page):
        await page.keyboard.press("Tab")
        return await page.evaluate("document.activeElement && document.activeElement.closest('main#main') !== null")

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await (await b.new_context(viewport={"width": 1440, "height": 900})).new_page()
            await page.goto(f"{app_url}/#/today")
            await page.wait_for_selector(".kpi")
            out = {}

            # 1. a link inside the screen's content, followed with Enter: the old <main> (and the link) is gone
            link = page.locator("main#main a[href^='#/page?']").first
            await link.wait_for()
            target = (await link.get_attribute("href")).split("?")[0]
            await link.focus()
            out["focused_before"] = await page.evaluate(ACTIVE)
            await mark(page)
            await page.keyboard.press("Enter")
            await _until_hash(page, target)
            await new_screen(page, target)
            out["content_link"] = (target, await page.evaluate(ACTIVE), await tab_lands_in_main(page))

            # 2. a menu link, with the keyboard
            await page.locator(".rail a[href='#/pages']").focus()
            await mark(page)
            await page.keyboard.press("Enter")
            await _until_hash(page, "#/pages")
            await new_screen(page, "#/pages")
            out["main_label"] = await page.locator("main#main").get_attribute("aria-label")
            out["menu_link"] = (await page.evaluate(ACTIVE), await tab_lands_in_main(page))
            out["scrolled_top"] = await page.evaluate("window.scrollY")

            # 3. the skip link moves the focus to <main> and leaves the address alone
            await page.goto(f"{app_url}/#/links")
            await page.reload()
            await page.wait_for_selector("main#main h1")
            out["first_load"] = await page.evaluate(ACTIVE)      # a fresh load leaves the focus alone
            await page.keyboard.press("Tab")
            skip = await page.evaluate("document.activeElement && document.activeElement.className")
            await page.keyboard.press("Enter")
            await page.wait_for_timeout(150)
            out["skip"] = (skip, await page.evaluate("location.hash"), await page.evaluate(ACTIVE),
                           await page.locator("main#main h1").inner_text())

            # 4. another view of the same screen (Links: Every link -> Anchor text, a new address on the same screen and
            #    the same <main>) keeps the focus on the control that was used: no jump back to <main>
            await page.wait_for_selector("main#main [role=group][aria-label='Show'] button")
            anchors = page.locator("main#main [role=group][aria-label='Show'] button", has_text="Anchor text")
            await anchors.focus()
            before = await page.evaluate(ACTIVE)
            await page.keyboard.press("Enter")
            await _until_hash(page, "#/links?d=anchors")
            await page.wait_for_timeout(400)
            out["same_screen"] = (before, await page.evaluate(ACTIVE), await page.evaluate("location.hash"),
                                  await page.evaluate("document.activeElement && document.activeElement.textContent"))

            # 5. phone: picking a screen in the slide-in menu leaves the focus on the new screen, not the menu button
            await page.set_viewport_size({"width": 390, "height": 844})
            await page.goto(f"{app_url}/#/today")
            await page.wait_for_selector(".kpi")
            await page.click("button[aria-label='Open the menu']")
            await page.wait_for_timeout(350)
            await page.locator(".rail a[href='#/pages']").focus()
            await mark(page)
            await page.keyboard.press("Enter")
            await _until_hash(page, "#/pages")
            await new_screen(page, "#/pages")
            await page.wait_for_timeout(400)                    # the menu's close transition
            out["phone"] = (await page.evaluate(ACTIVE), await page.locator("main#main").get_attribute("inert"))
            out["axe"] = await _axe(page)
            await b.close()
            return out

    out = asyncio.run(go())
    target, active, tabbed = out["content_link"]
    assert active == "#main in-main" and tabbed, out
    assert out["menu_link"] == ("#main in-main", True), out
    assert out["main_label"] is None, out      # no name of its own: "Site" would clash with the site switcher's label
    assert out["scrolled_top"] == 0, out
    assert out["first_load"] == "body", out
    skip, hash_, active, h1 = out["skip"]
    assert skip == "skip" and hash_ == "#/links" and active == "#main in-main" and h1, out
    before, after, hash_, label = out["same_screen"]
    assert before == "BUTTON in-main" and hash_ == "#/links?d=anchors", out
    assert after == "BUTTON in-main" and label == "Anchor text", out   # still on the control that was used
    assert out["phone"] == ("#main in-main", None), out
    assert out["axe"] == [], out["axe"]


def test_keep_screen_awake_toggle(app_url):
    """The toggle takes a screen wake lock, takes it again after the tab comes back, remembers the choice, and lets go."""
    from playwright.async_api import async_playwright
    fake = """window.__wl = { requests: 0, releases: 0, live: null };
      Object.defineProperty(navigator, 'wakeLock', { configurable: true, value: { request: async (type) => {
        window.__wl.requests++;
        const listeners = [];
        const s = { type, released: false, addEventListener: (t, f) => listeners.push(f),
          release: async () => { if (!s.released) { s.released = true; window.__wl.releases++; listeners.forEach((f) => f()); } } };
        window.__wl.live = s; return s; } } });"""

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            ctx = await b.new_context(viewport={"width": 1280, "height": 900})
            await ctx.add_init_script(fake)
            page = await ctx.new_page()
            await page.goto(f"{app_url}/#/start")
            await page.get_by_role("button", name="Display").click()          # UI-1: the switch lives in the Display menu
            sw = page.get_by_role("switch", name="Keep screen awake")
            await sw.wait_for()
            assert await sw.get_attribute("aria-checked") == "false"
            await sw.click()
            await page.wait_for_selector("text=Screen stays on")
            assert await sw.get_attribute("aria-checked") == "true"
            assert await page.evaluate("window.__wl.requests") == 1
            # the browser drops the lock when the tab is hidden; back in front, QC takes it again
            await page.evaluate("window.__wl.live.release()")
            await page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
            await page.wait_for_function("window.__wl.requests === 2")
            # remembered on this computer
            await page.reload()
            await page.get_by_role("button", name="Display").click()
            await page.get_by_role("switch", name="Keep screen awake").wait_for()
            await page.wait_for_selector("text=Screen stays on")
            assert await page.evaluate("window.__wl.requests") >= 1
            sw = page.get_by_role("switch", name="Keep screen awake")
            await sw.click()
            await page.wait_for_selector("text=Screen may sleep")
            assert await page.evaluate("window.__wl.live.released") is True
            await b.close()
    asyncio.run(go())


def test_html_inspector_tabs(app_url):
    """Page -> HTML inspector: nothing saved, so fetch the page once; every tab opens; axe clean; fits a phone."""
    from playwright.async_api import async_playwright
    shots = os.environ.get("QC6_SHOTS")

    async def go():
        errors = []
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await b.new_page(viewport={"width": 1280, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(f"{app_url}/#/page")
            await page.locator("tr.click").first.click()
            await page.wait_for_selector("#insp-h")
            await page.get_by_role("button", name="Inspect").click()
            await page.get_by_role("button", name="Fetch the page now").click()
            await page.wait_for_selector("[role=tablist][aria-label=Inspector]")
            names = await page.locator("[aria-label=Inspector] [role=tab]").all_inner_texts()
            bad = {}
            for i in range(len(names)):
                await page.locator("[aria-label=Inspector] [role=tab]").nth(i).click()
                await page.wait_for_timeout(150)
                assert await page.locator("#insp-panel").inner_text(), names[i]
                if names[i].startswith("Head & meta"):            # the search-result preview with pixel widths
                    await page.wait_for_selector("#insp-panel .serp .serp-title", timeout=5000)
                    assert " px)" in await page.locator("#insp-panel").inner_text()
                v = await _axe(page)
                if v:
                    bad[names[i]] = v
                if shots and i in (0, 4, 8):
                    await page.locator(".inspector").screenshot(path=os.path.join(shots, f"inspector-{i}.png"))
            await page.set_viewport_size({"width": 390, "height": 844})
            await page.locator("[aria-label=Inspector] [role=tab]").nth(4).click()
            await page.wait_for_timeout(300)
            wide = await page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1")
            if shots:
                await page.locator(".inspector").screenshot(path=os.path.join(shots, "inspector-phone.png"))
            await b.close()
            return names, bad, wide, errors
    names, bad, wide, errors = asyncio.run(go())
    assert len(names) == 11 and names[0].startswith("Overview") and names[-1].startswith("Raw HTML")
    assert bad == {}, bad
    assert not wide, "the inspector makes the page scroll sideways on a phone"
    assert errors == [], errors


def test_compare_two_checks(app_url, migrated):
    """Pages -> Compare checks: side by side, a change kind lists its pages, issues by type; axe clean; fits a phone.
    The second check is a copy of the first with a few pages changed (a real second crawl adds nothing here)."""
    import asyncpg
    from playwright.async_api import async_playwright
    shots = os.environ.get("QC6_SHOTS")

    async def second_check():
        c = await asyncpg.connect(migrated)
        old = await c.fetchrow("SELECT * FROM runs WHERE status = 'completed' AND EXISTS (SELECT 1 FROM pages p WHERE p.run_id = runs.id) ORDER BY id DESC LIMIT 1")
        new = await c.fetchval("""INSERT INTO runs (site_id, kind, status, options, summary, started_at, finished_at)
                                  SELECT site_id, kind, status, options, summary, started_at, finished_at + interval '1 day' FROM runs WHERE id = $1
                                  RETURNING id""", old["id"])
        await c.execute("""INSERT INTO pages (run_id, url, path, template_id, http_status, final_url, title, facts, fetched_at)
                           SELECT $2, url, path, template_id, http_status, final_url, title, facts, fetched_at FROM pages WHERE run_id = $1""",
                        old["id"], new)
        await c.execute("""INSERT INTO findings (run_id, fix_id, page_url, subject, evidence, source)
                           SELECT $2, fix_id, page_url, subject, evidence, source FROM findings WHERE run_id = $1""", old["id"], new)
        import shutil
        from qc6 import facts as facts_mod                  # the copy keeps the link facts too, like a real check
        if os.path.isdir(facts_mod.facts_dir(old["id"])):
            shutil.copytree(facts_mod.facts_dir(old["id"]), facts_mod.facts_dir(new), dirs_exist_ok=True)
        urls = [r["url"] for r in await c.fetch("SELECT url FROM pages WHERE run_id = $1 ORDER BY url LIMIT 3", new)]
        await c.execute("UPDATE pages SET title = 'A new title for this page' WHERE run_id = $1 AND url = $2", new, urls[0])
        await c.execute("UPDATE pages SET http_status = 404 WHERE run_id = $1 AND url = $2", new, urls[1])
        with_issues = await c.fetchval("SELECT min(f.page_url) FROM findings f JOIN pages p ON p.run_id = f.run_id AND p.url = f.page_url "
                                       "WHERE f.run_id = $1 AND NOT f.page_url = ANY($2::text[])", new, urls[:2])   # a checked page
        await c.execute("DELETE FROM findings WHERE run_id = $1 AND page_url = $2", new, with_issues)
        await c.close()
        return old["id"], new

    async def go():
        a, b = await second_check()
        errors = []
        async with async_playwright() as p:
            br = await p.chromium.launch()
            page = await br.new_page(viewport={"width": 1280, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(f"{app_url}/#/pages?tab=compare")
            await page.wait_for_selector("#cmp-side")
            side = await page.locator(".cmp-side").inner_text()
            kinds = await page.locator(".cmp-kind").all_inner_texts()
            await page.locator(".cmp-kind", has_text="Title changed").click()
            await page.wait_for_selector("td.cmp-val >> text=A new title for this page")
            await page.locator(".cmp-kind", has_text="Issues fixed").click()
            await page.wait_for_timeout(400)
            fixed_rows = await page.locator("[aria-label^='Pages: Issues fixed'] tbody tr").count()
            csv = await page.locator("a", has_text="These pages as CSV").get_attribute("href")
            bad = await _axe(page)
            if shots:
                await page.screenshot(path=os.path.join(shots, "compare.png"), full_page=True)
            await page.set_viewport_size({"width": 390, "height": 844})
            await page.wait_for_timeout(300)
            wide = await page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1")
            if shots:
                await page.screenshot(path=os.path.join(shots, "compare-phone.png"), full_page=True)
            await br.close()
            return a, b, side, kinds, fixed_rows, csv, bad, wide, errors
    a, b, side, kinds, fixed_rows, csv, bad, wide, errors = asyncio.run(go())
    assert f"#{a}" in side and f"#{b}" in side and "Pages checked" in side and "Not found / 4xx" in side
    k = {x.split("\n")[-1]: x.split("\n")[0] for x in kinds}
    assert k["Title changed"] == "1" and k["Status code changed"] == "1" and k["Issues fixed"] == "1" and k["New pages"] == "0"
    assert fixed_rows == 1 and f"a={a}" in csv and "change=fixed_issues" in csv
    assert bad == [], bad
    assert not wide, "compare makes the page scroll sideways on a phone"
    assert errors == [], errors


AUDIT_JS = r"""(phone) => {
  const W = document.documentElement.clientWidth, out = [];
  const name = (el) => {
    let s = el.tagName.toLowerCase();
    if (el.id) return s + '#' + el.id;
    const c = (el.getAttribute('class') || '').trim().split(/\s+/).filter(Boolean).slice(0, 2).join('.');
    if (c) s += '.' + c;
    const p = el.parentElement;
    return (p && p !== document.body ? name(p).split(' > ').slice(-1)[0] + ' > ' : '') + s;
  };
  const clipped = (el) => {                 // inside something that scrolls or clips on purpose
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const o = getComputedStyle(p).overflowX;
      if (o === 'auto' || o === 'scroll' || o === 'hidden' || o === 'clip') return true;
    }
    return false;
  };
  const closed = (el) => { const d = el.parentElement && el.parentElement.closest('details'); return d && !d.open && el.closest('summary') === null; };
  const visible = (el, r) => r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden'
                             && !el.closest('[inert], [aria-hidden=true], .sr-only, .skip, svg') && !closed(el);
  const seen = new Set();
  for (const el of document.querySelectorAll('main *, .topbar *, .tabbar *')) {
    const r = el.getBoundingClientRect();
    if (!visible(el, r)) continue;
    if ((r.right > W + 1 || r.left < -1) && !clipped(el) && getComputedStyle(el).position !== 'fixed') {
      const n = 'off-screen ' + name(el);
      if (!seen.has(n)) { seen.add(n); out.push(n + ' (' + Math.round(r.left) + '..' + Math.round(r.right) + ' of ' + W + ')'); }
    }
    const cs = getComputedStyle(el);
    if (el.children.length === 0 && el.textContent.trim() && cs.overflowX === 'visible' && cs.textOverflow !== 'ellipsis'
        && el.scrollWidth > el.clientWidth + 2 && el.clientWidth > 0 && cs.display !== 'inline' && !clipped(el)) {
      const n = 'text spills ' + name(el);
      if (!seen.has(n)) { seen.add(n); out.push(n + ' (' + el.scrollWidth + ' > ' + el.clientWidth + ')'); }
    }
    // 24 px less float noise: layout sizes come in 1/64 px steps, so a real size under 24 px is at most 23.984 px; a
    // 24 px button deep in a long page, in the last frame of a reveal (translateY 0.01 px), measures 23.9998 px (P7.1)
    if (phone && el.matches('button, a.btn, select, input:not([type=hidden]):not([type=checkbox]):not([type=radio]), [role=tab]')
        && (r.height < 24 - 1 / 128 || r.width < 24 - 1 / 128)) {
      const n = 'small target ' + name(el);
      if (!seen.has(n)) { seen.add(n); out.push(n + ' (' + Math.round(r.width) + 'x' + Math.round(r.height) + ')'); }
    }
  }
  const sw = document.documentElement.scrollWidth - W;
  if (sw > 0) out.unshift('page scrolls sideways by ' + sw + 'px');
  return out;
}"""
WIDTHS = (320, 360, 390, 768, 1024, 1440)
EXTRA = ["performance", "logs", "fixes?layout=board", "links?d=anchors", "pages?tab=compare", "data", "queue", "email", "schedules", "custom", "custom?tab=extract", "pages?tab=segments", "connections", "pages?tab=structure", "custom?tab=js"]


def test_custom_search_screen(app_url):
    """Custom search: start from the examples, save, the rules are kept; a broken regex is refused in plain words."""
    from playwright.async_api import async_playwright
    shots = os.environ.get("QC6_SHOTS")

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await b.new_page(viewport={"width": 1280, "height": 900})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(f"{app_url}/#/custom")
            await page.wait_for_selector("h1:has-text('Custom search')")
            await page.get_by_role("button", name="Start from examples").click()
            assert await page.locator("fieldset.cs-rule").count() == 3
            await page.locator("fieldset.cs-rule").nth(2).locator("input").nth(1).fill("out of (stock")
            await page.get_by_role("button", name="Save").click()
            await page.wait_for_selector("[role=alert]:has-text('regular expression')")
            await page.locator("fieldset.cs-rule").nth(2).locator("input").nth(1).fill("out of stock|sold out")
            await page.get_by_role("button", name="Save").click()
            await page.wait_for_selector("text=The next check runs these searches")
            assert await _axe(page) == []
            for w in (320, 1024):
                await page.set_viewport_size({"width": w, "height": 900})
                await page.wait_for_timeout(300)
                assert await page.evaluate(AUDIT_JS, w < 600) == [], f"custom search at {w}"
                if shots:
                    await page.screenshot(path=os.path.join(shots, f"custom-{w}.png"), full_page=True)
            await page.reload()
            await page.wait_for_selector("fieldset.cs-rule")
            assert await page.locator("fieldset.cs-rule").count() == 3
            st = await page.evaluate("fetch('/api/v2/sites').then(r => r.json()).then(j => (j.sites || j)[0].settings.custom_search)")
            assert [r["name"] for r in st] == ["Old phone number", "Missing analytics tag", "Out of stock"]
            await page.get_by_role("button", name="Remove search Old phone number").click()
            await page.get_by_role("button", name="Remove search Missing analytics tag").click()
            await page.get_by_role("button", name="Remove search Out of stock").click()
            await page.get_by_role("button", name="Save").click()
            await page.wait_for_selector("text=No custom searches.")
            assert errors == []
            await b.close()
    asyncio.run(go())


def test_extraction_screen(app_url):
    """Custom extraction: the Extract tab, examples, try a rule on a real page, save; axe clean; fits a phone."""
    from playwright.async_api import async_playwright
    shots = os.environ.get("QC6_SHOTS")

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await b.new_page(viewport={"width": 1280, "height": 900})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(f"{app_url}/#/custom")
            await page.get_by_role("tab", name="Extract").click()
            await page.wait_for_selector("section[aria-label='Extracted data']")
            assert "tab=extract" in page.url
            await page.get_by_role("button", name="Start from examples").click()
            assert await page.locator("fieldset.cs-rule").count() == 4
            await page.locator("fieldset.cs-rule").nth(0).locator("input.mono").fill("h1")
            await page.get_by_role("button", name="Try", exact=True).click()
            await page.wait_for_selector("text=Tried on")
            assert await page.locator(".ex-test").count() == 4
            await page.locator("fieldset.cs-rule").nth(1).locator("input.mono").fill("//p[@")
            await page.get_by_role("button", name="Save").click()
            await page.wait_for_selector("[role=alert]:has-text('XPath')")
            await page.locator("fieldset.cs-rule").nth(1).locator("input.mono").fill("//meta[@name='author']/@content")
            await page.get_by_role("button", name="Save").click()
            await page.wait_for_selector("text=The next check extracts these values")
            assert await _axe(page) == []
            for w in (320, 1024):
                await page.set_viewport_size({"width": w, "height": 900})
                await page.wait_for_timeout(300)
                assert await page.evaluate(AUDIT_JS, w < 600) == [], f"extraction at {w}"
                if shots:
                    await page.screenshot(path=os.path.join(shots, f"extract-{w}.png"), full_page=True)
            st = await page.evaluate("fetch('/api/v2/sites').then(r => r.json()).then(j => (j.sites || j)[0].settings.custom_extract)")
            assert [r["name"] for r in st] == ["Price", "Author", "Breadcrumb", "GTM container"] and st[0]["expr"] == "h1"
            for n in ("Price", "Author", "Breadcrumb", "GTM container"):
                await page.get_by_role("button", name=f"Remove extraction {n}").click()
            await page.get_by_role("button", name="Save").click()
            await page.wait_for_selector("text=No extraction.")
            assert errors == []
            await b.close()
    asyncio.run(go())


def test_segments_screen(app_url):
    """Segments: add two, a broken regex is refused, save; the Pages filter offers them; the XML sitemap downloads."""
    from playwright.async_api import async_playwright
    shots = os.environ.get("QC6_SHOTS")

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await b.new_page(viewport={"width": 1280, "height": 900})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(f"{app_url}/#/pages?tab=segments")
            await page.wait_for_selector("form[aria-label=Segments]")
            for name, rule, value in (("Products", "starts", "/product/"), ("Odd", "regex", "((")):
                await page.get_by_role("button", name="Add a segment").click()
                fs = page.locator("fieldset.cs-rule").last
                await fs.get_by_label("Name").fill(name)
                await fs.get_by_label("Rule").select_option(rule)
                await fs.get_by_label("Value").fill(value)
            await page.get_by_role("button", name="Save").click()
            await page.wait_for_selector("[role=alert]:has-text('regular expression')")
            await page.get_by_role("button", name="Remove segment Odd").click()
            await page.get_by_role("button", name="Save").click()
            await page.wait_for_selector("text=The next check puts every page in its segment")
            await page.wait_for_selector("section[aria-label='Pages per segment']")
            assert await _axe(page) == []
            for w in (320, 1024):
                await page.set_viewport_size({"width": w, "height": 900})
                await page.wait_for_timeout(300)
                assert await page.evaluate(AUDIT_JS, w < 600) == [], f"segments at {w}"
                if shots:
                    await page.screenshot(path=os.path.join(shots, f"segments-{w}.png"), full_page=True)
            await page.set_viewport_size({"width": 1280, "height": 900})
            await page.get_by_role("group", name="Show").get_by_role("button", name="Pages", exact=True).click()   # not the Pages column header
            await page.get_by_role("button", name="More filters").click()     # Segment sits under it
            await page.wait_for_selector("#page-filters label:has-text('Segment') select")
            opts = await page.locator("#page-filters label:has-text('Segment') option").all_inner_texts()
            assert opts == ["Any", "Products", "In no segment"]
            href = await page.get_by_role("link", name="XML sitemap").get_attribute("href")
            r = await page.evaluate("u => fetch(u).then(r => [r.status, r.headers.get('content-type')])", href)
            assert r[0] == 200 and r[1].startswith("application/xml")
            await page.get_by_role("group", name="Show").get_by_role("button", name="Segments", exact=True).click()
            await page.get_by_role("button", name="Remove segment Products").click()
            await page.get_by_role("button", name="Save").click()
            await page.wait_for_selector("text=No segments.")
            assert errors == []
            await b.close()
    asyncio.run(go())


def test_schedules_screen(app_url):
    """Schedules: the e-mail warning, a new weekly sitemap schedule made in the form, its card, pause / turn on, change;
    axe clean; the open form and the cards fit a phone."""
    from playwright.async_api import async_playwright
    shots = os.environ.get("QC6_SHOTS")

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await b.new_page(viewport={"width": 1280, "height": 900})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(f"{app_url}/#/schedules")
            await page.wait_for_selector("h1:has-text('Schedules')")
            await page.wait_for_selector(".sched-list .empty:has-text('No schedules yet')", state="visible")   # after the reveal
            assert "E-mail isn't set up" in await page.inner_text("main")
            base = await page.evaluate("fetch('/api/v2/sites').then(r => r.json()).then(j => (j.sites || j)[0].base_url)")
            await page.get_by_role("button", name="New schedule").click()
            await page.get_by_label("Sitemap address").fill(base.rstrip("/") + "/sitemap.xml")
            await page.get_by_label("How often", exact=True).select_option("weekly")
            await page.get_by_label("Day", exact=True).select_option("tuesdays")
            await page.get_by_label("Time", exact=True).fill("07:45")
            await page.get_by_label("Time zone").fill("Asia/Kolkata")
            await page.locator(".seg label", has_text="Summary after every check").click()
            await page.get_by_label("Recipients").fill("seo@e2e.test, lead@e2e.test")
            await page.get_by_label("Points").fill("8")
            for w in (320, 1024):
                await page.set_viewport_size({"width": w, "height": 900})
                await page.wait_for_timeout(300)
                assert await page.evaluate(AUDIT_JS, w < 600) == [], f"form at {w}"
                if shots:
                    await page.screenshot(path=os.path.join(shots, f"schedules-form-{w}.png"), full_page=True)
            assert await _axe(page) == []
            await page.set_viewport_size({"width": 1280, "height": 900})
            await page.get_by_role("button", name="Save schedule").click()
            card = page.locator("article.sched").first
            await card.wait_for()
            text = await card.inner_text()
            assert "Every Tuesday at 07:45 (Asia/Kolkata)" in text and "Summary after every check · 2 recipients" in text
            assert "sitemap, read again each time" in text and "Not run yet" in text
            assert "Tue" in await card.locator("dd").nth(1).inner_text()
            await card.get_by_role("button", name="Pause").click()
            await page.wait_for_selector("article.sched.off")
            assert "Paused" in await card.inner_text()
            await card.get_by_role("button", name="Turn on").click()
            await page.wait_for_selector("article.sched:not(.off)")
            await card.get_by_role("button", name="Change").click()
            assert await page.get_by_label("Day", exact=True).input_value() == "tuesdays"
            assert await page.get_by_label("Points").input_value() == "8"
            await page.get_by_label("How often", exact=True).select_option("hours")
            await page.get_by_label("Every (hours)").fill("12")
            await page.get_by_role("button", name="Save schedule").click()
            await page.wait_for_selector("article.sched:has-text('Every 12 hours')")
            assert await _axe(page) == []
            for w in (320, 390):
                await page.set_viewport_size({"width": w, "height": 900})
                await page.wait_for_timeout(300)
                assert await page.evaluate(AUDIT_JS, w < 600) == [], f"cards at {w}"
                if shots:
                    await page.screenshot(path=os.path.join(shots, f"schedules-{w}.png"), full_page=True)
            if shots:
                await page.set_viewport_size({"width": 1280, "height": 900})
                await page.screenshot(path=os.path.join(shots, "schedules-1280.png"), full_page=True)
            assert errors == []
            await b.close()
    asyncio.run(go())


FRAMES_START_JS = """() => { window.__frames = []; const t0 = performance.now();
    const f = () => { window.__frames.push(document.documentElement.scrollWidth - document.documentElement.clientWidth);
                      if (performance.now() - t0 < 1000) requestAnimationFrame(f); };
    requestAnimationFrame(f); }"""


def test_drawers_never_widen_or_leave_the_page(app_url):
    """P7.1: opening a drawer never makes the page scroll sideways, in any animation frame, on a fast or a slow (6x CPU
    throttled, like a busy CI runner) machine; and a drawer stays put when the page behind it is scrolled. The fix
    drawer used to be positioned against the page: its entrance slide widened the page by up to 24 px for 0.25-0.6 s
    (the intermittent macOS failure of the responsive test) and a wheel scroll over its backdrop moved it off screen.
    The schedule and ticket drawers (the shared Drawer) are held to the same rules. Also: no entrance animation with
    reduced motion, and the fix drawer is inert behind the quick jump like the page."""
    from playwright.async_api import async_playwright
    fix = ("fixes", "tr[data-fix]", lambda p: p.locator("tr[data-fix]").first.click(), "[role=dialog][aria-labelledby=fix-title]")
    sched = ("schedules", "h1:has-text('Schedules')", lambda p: p.get_by_role("button", name="New schedule").click(), ".drawer[role=dialog]")
    ticket = ("tickets", "main table tr.click", lambda p: p.locator("main table tr.click").first.click(), ".drawer[role=dialog]")
    cases = [(fix, w, cpu) for w in (320, 390, 768, 1024, 1440) for cpu in (1, 6)] + [(d, w, 6) for d in (sched, ticket) for w in (390, 1024)]

    async def go():
        bad = {}
        async with async_playwright() as p:
            b = await p.chromium.launch()
            for (route, ready, open_, panel), w, cpu in cases:
                ctx = await b.new_context(viewport={"width": w, "height": 500})
                page = await ctx.new_page()
                cdp = await ctx.new_cdp_session(page)
                await page.goto(f"{app_url}/#/{route}")
                await page.wait_for_selector(ready)
                await page.mouse.move(w - 10, 490)          # off the rail, which opens on hover between 901 and 1200 px
                await page.wait_for_timeout(500)            # GSAP has loaded, as for someone who has been on the screen
                await cdp.send("Emulation.setCPUThrottlingRate", {"rate": cpu})
                await page.evaluate(FRAMES_START_JS)
                await open_(page)
                await page.wait_for_selector(panel)
                await page.wait_for_timeout(1200)
                frames = await page.evaluate("window.__frames")
                key = f"{route} {w}px cpu x{cpu}"
                if len(frames) < 10 or max(frames) > 0:
                    bad[key] = f"sideways overflow per frame: max {max(frames)} px over {len(frames)} frames"
                if not await page.evaluate(f"document.querySelector({panel!r}).contains(document.activeElement)"):
                    bad[key + " focus"] = "focus is not in the drawer"
                await cdp.send("Emulation.setCPUThrottlingRate", {"rate": 1})
                # a page taller than the window, so that a wheel scroll over the backdrop really scrolls it
                await page.evaluate("""() => { if (document.documentElement.scrollHeight <= innerHeight + 600) {
                    const d = document.createElement('div'); d.style.height = '1500px'; document.body.appendChild(d); } }""")
                await page.mouse.move(8, 250)
                await page.mouse.wheel(0, 600)
                await page.wait_for_timeout(300)
                top, scrolled = await page.evaluate(f"[document.querySelector({panel!r}).getBoundingClientRect().top, scrollY]")
                if round(top) != 0:
                    bad[key + " wheel"] = f"drawer moved with the page: top {round(top)} px after the page scrolled {round(scrolled)} px"
                await page.keyboard.press("Escape")
                await page.wait_for_selector(panel, state="detached")
                await ctx.close()

            # reduced motion: no entrance animation, in place at once
            ctx = await b.new_context(viewport={"width": 1024, "height": 700}, reduced_motion="reduce")
            page = await ctx.new_page()
            await page.goto(f"{app_url}/#/fixes")
            await page.wait_for_selector("tr[data-fix]")
            await page.evaluate(FRAMES_START_JS)
            await page.locator("tr[data-fix]").first.click()
            await page.wait_for_selector(fix[3])
            reduced = await page.evaluate(f"""() => {{ const e = document.querySelector({fix[3]!r}); const c = getComputedStyle(e);
                return {{ anim: c.animationName, right: Math.round(innerWidth - e.getBoundingClientRect().right), opacity: c.opacity }}; }}""")
            await page.wait_for_timeout(1100)
            reduced["max_overflow"] = max(await page.evaluate("window.__frames"))

            # the quick jump over an open fix drawer: the drawer goes inert with the page, and back afterwards
            await page.keyboard.press("Control+k")
            await page.wait_for_selector("[role=dialog][aria-label='Quick jump']")
            inert_open = await page.evaluate("(() => { const l = document.querySelector('.drawer-layer'); return l ? l.hasAttribute('inert') : 'no drawer layer'; })()")
            await page.keyboard.press("Escape")
            await page.wait_for_selector("[role=dialog][aria-label='Quick jump']", state="detached")
            inert_after = await page.evaluate("document.querySelectorAll('[inert]').length")
            await b.close()
        return bad, reduced, inert_open, inert_after

    bad, reduced, inert_open, inert_after = asyncio.run(go())
    assert bad == {}, bad
    assert reduced == {"anim": "none", "right": 0, "opacity": "1", "max_overflow": 0}, reduced
    assert inert_open is True and inert_after == 0, (inert_open, inert_after)


def test_every_screen_is_responsive(app_url):
    """Every screen at 320-1440 px: nothing off screen (outside a scroll area), no text spilling out of its box, no
    sideways page scroll; on phones, nothing to tap smaller than 24 px (WCAG 2.2 target size)."""
    from playwright.async_api import async_playwright
    shots = os.environ.get("QC6_SHOTS")

    async def go():
        found = {}
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await b.new_page(viewport={"width": 1280, "height": 900})
            await page.goto(f"{app_url}/#/page")
            await page.wait_for_selector("tr.click")
            await page.locator("tr.click").first.click()
            await page.wait_for_selector("#insp-h")
            page_route = (await page.evaluate("location.hash"))[2:]
            for w in WIDTHS:
                await page.set_viewport_size({"width": w, "height": 900})
                for v in [s for s in SCREENS] + EXTRA + [page_route]:
                    await page.goto(f"{app_url}/#/{v}")
                    await page.wait_for_selector("h1")
                    await page.wait_for_timeout(450)
                    bad = await page.evaluate(AUDIT_JS, w < 600)
                    if bad:                                   # the screen may still be swapping in: look again once settled
                        await page.wait_for_timeout(1200)
                        bad = await page.evaluate(AUDIT_JS, w < 600)
                    if bad and "sideways" in bad[0]:          # name what makes it wide: hide children until it fits
                        bad += await page.evaluate("""() => { const W = document.documentElement.clientWidth;
                          const sw = () => document.documentElement.scrollWidth; const out = [];
                          let el = document.body, path = [];
                          while (true) { let culprit = null;
                            for (const c of el.children) { const d = c.style.display; c.style.display = 'none'; const ok = sw() <= W; c.style.display = d; if (ok) { culprit = c; break; } }
                            if (!culprit) break;
                            const r = culprit.getBoundingClientRect(), cs = getComputedStyle(culprit);
                            path.push(culprit.tagName + '.' + culprit.className + ' [' + Math.round(r.left) + '..' + Math.round(r.right) + ' ox=' + cs.overflowX + ' pos=' + cs.position + ' w=' + cs.width + ']');
                            el = culprit; }
                          return path.length ? ['caused by ' + path[path.length - 1]] : []; }""")
                    for i in range(await page.locator("details.menu").count()):      # drop-downs, opened
                        await page.locator("details.menu > summary").nth(i).click()
                        await page.wait_for_timeout(100)
                        bad += [f"open menu: {x}" for x in await page.evaluate(AUDIT_JS, w < 600)]
                        await page.locator("details.menu > summary").nth(i).click()
                    if bad:
                        found[f"{w}:{v.split('?')[0] if v == page_route else v}"] = sorted(set(bad))
                    if shots and w in (320, 768):
                        await page.screenshot(path=os.path.join(shots, f"resp-{w}-{v.split('?')[0].replace('/', '_')}-{EXTRA.index(v) if v in EXTRA else ''}.png"), full_page=True)
                # the fix drawer
                await page.goto(f"{app_url}/#/fixes")
                await page.wait_for_selector("tr[data-fix]")
                if w >= 768:      # UI-3: the Problems table fits its box from 768 px (cards below), no sideways scroll inside it
                    spill = await page.evaluate("""() => { const t = document.querySelector('main .rt-fixes table');
                      return Math.ceil(t.getBoundingClientRect().width - t.closest('.table-wrap').clientWidth); }""")
                    if spill > 0:
                        found[f"{w}:problems table"] = [f"table wider than its box by {spill}px"]
                await page.locator("tr[data-fix]").first.click()
                await page.wait_for_selector("#fix-title")
                await page.wait_for_timeout(400)
                bad = await page.evaluate(AUDIT_JS.replace("'main *, .topbar *, .tabbar *'", "'[role=dialog] *'"), w < 600)
                if bad:
                    found[f"{w}:fix drawer"] = bad
                await page.keyboard.press("Escape")
                # dialogs: ticket template, quick jump
                dialog_js = AUDIT_JS.replace("'main *, .topbar *, .tabbar *'", "'[role=dialog] *'")
                await page.goto(f"{app_url}/#/tickets")
                await page.get_by_role("button", name="Ticket template").click()
                await page.wait_for_selector("#tpl-h")
                await page.wait_for_timeout(300)
                for d in await page.locator("details.placeholders").all():
                    await d.evaluate("d => d.open = true")
                bad = await page.evaluate(AUDIT_JS, w < 600)
                if bad:
                    found[f"{w}:ticket template"] = bad
                if shots and w == 320:
                    await page.screenshot(path=os.path.join(shots, "resp-320-ticket-template.png"), full_page=True)
                await page.goto(f"{app_url}/#/today")
                await page.wait_for_selector("h1")
                await page.keyboard.press("Control+k")
                await page.wait_for_selector("[role=dialog][aria-label='Quick jump']")
                await page.keyboard.type("p")
                await page.wait_for_timeout(300)
                bad = await page.evaluate(dialog_js, w < 600)
                if bad:
                    found[f"{w}:quick jump"] = bad
                await page.keyboard.press("Escape")
                if w == 1440:     # UI-3: Performance shows the stored pages and minutes per check and nothing derived from them
                    await page.goto(f"{app_url}/#/performance")
                    await page.wait_for_selector("[aria-label='Pages and minutes per check'] thead th")
                    heads = await page.evaluate("""() => [...document.querySelectorAll("[aria-label='Pages and minutes per check'] thead th")]
                      .map((h) => h.textContent.replace(/[^A-Za-z ]/g, '').trim())""")
                    if heads != ["Check", "Date", "Pages", "Minutes"] or await page.locator("main", has_text="a minute").count():
                        found["performance table"] = [f"columns {heads}"]
            await b.close()
        return found
    found = asyncio.run(go())
    if shots:
        import json
        with open(os.path.join(shots, "responsive.json"), "w") as f:
            json.dump(found, f, indent=1)
    assert found == {}, "\n".join(f"{k}: {v[:6]}" for k, v in found.items())


def test_connections_screen(app_url):
    """Connections: AI and extra-check state, make a feed link (shown once, works without sign-in), replace, turn off."""
    from playwright.async_api import async_playwright
    shots = os.environ.get("QC6_SHOTS")

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await b.new_page(viewport={"width": 1280, "height": 900})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("dialog", lambda d: asyncio.ensure_future(d.accept()))
            await page.goto(f"{app_url}/#/connections")
            await page.wait_for_selector("h1:has-text('Connections')")
            await page.wait_for_selector("text=PageSpeed Insights")
            await page.wait_for_selector("text=python -m qc6.mcp_server")
            await page.get_by_role("button", name="Make a feed link").click()
            region = page.get_by_role("region", name="Feed links (shown once)")
            await region.wait_for()
            urls = await region.locator("code").all_inner_texts()
            feed = [u for u in urls if u.startswith("http") and "/api/v2/feed/" in u]
            assert len(feed) == 3 and feed[0].endswith("checks.csv")
            r = await page.evaluate("u => fetch(u, {credentials: 'omit'}).then(async r => [r.status, (await r.text()).split('\\n')[0]])", feed[0])
            assert r[0] == 200 and r[1].startswith("check,date"), r
            await page.wait_for_selector("text=The link ends in")
            assert await _axe(page) == []
            for w in (320, 1024):
                await page.set_viewport_size({"width": w, "height": 900})
                await page.wait_for_timeout(300)
                assert await page.evaluate(AUDIT_JS, w < 600) == [], f"connections at {w}"
                if shots:
                    await page.screenshot(path=os.path.join(shots, f"connections-{w}.png"), full_page=True)
            await page.set_viewport_size({"width": 1280, "height": 900})
            await page.get_by_role("button", name="Replace the link").click()
            await page.wait_for_function("u => ![...document.querySelectorAll('code')].some(c => c.textContent === u)", arg=feed[0])
            old = await page.evaluate("u => fetch(u).then(r => r.status)", feed[0])
            assert old == 404
            await page.get_by_role("button", name="Turn the feed off").click()
            await page.wait_for_selector("[role=status]:has-text('Off.')")
            assert errors == []
            await b.close()
    asyncio.run(go())


def test_structure_and_javascript_screens(app_url, tmp_path):
    """Structure: folder tree, depth, topics (a topic filters Pages); save a crawl file and open it again. JavaScript:
    snippets from the examples, a snippet without return is refused, save, remove."""
    from playwright.async_api import async_playwright
    shots = os.environ.get("QC6_SHOTS")

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await b.new_page(viewport={"width": 1280, "height": 900})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(f"{app_url}/#/pages?tab=structure")
            await page.wait_for_selector("#st-folders")
            assert await page.locator(".st-tree .st-row").count() >= 3
            await page.wait_for_selector("#st-depth")
            # the crawl diagrams: links (force layout) and the crawl tree, dots open their page
            await page.wait_for_selector("#st-diagram")
            dots = page.locator(".cd-svg a.cd-node")
            assert await dots.count() >= 5 and await page.locator(".cd-lines line").count() > 0
            await dots.first.hover()
            assert " · " in await page.locator(".cd-tip").inner_text()
            await page.get_by_role("button", name="Crawl tree").click()
            await page.wait_for_selector(".cd-ring")
            assert await page.get_by_role("button", name="Crawl tree").get_attribute("aria-pressed") == "true"
            if shots:
                await page.locator("section[aria-labelledby=st-diagram]").screenshot(path=os.path.join(shots, "crawl-tree.png"))
            # the 3D map (three.js, loaded on demand): a canvas, and every page also listed as a link
            await page.get_by_role("button", name="3D map").click()
            await page.wait_for_selector("canvas.lt-canvas, .warn-note:has-text('draw 3D')")
            if await page.locator("canvas.lt-canvas").count():
                label = await page.locator("canvas.lt-canvas").get_attribute("aria-label")
                assert label.startswith("3D map of the ") and "listed as links below" in label
                box = await page.locator("canvas.lt-canvas").bounding_box()
                assert box["width"] > 600 and box["height"] >= 320
                if shots:
                    await page.wait_for_timeout(800)
                    await page.locator("section[aria-labelledby=st-diagram]").screenshot(path=os.path.join(shots, "link-map-3d.png"))
            await page.locator(".lt-list summary").click()
            items = page.locator(".lt-list li a")
            assert await items.count() >= 5
            assert (await items.first.get_attribute("href")).startswith("#/page?url=")
            assert await _axe(page) == []
            await page.get_by_role("button", name="Links", exact=True).click()
            assert await page.locator(".cd-ring").count() == 0 and await page.locator("canvas.lt-canvas").count() == 0
            assert await _axe(page) == []
            for w in (320, 1024):
                await page.set_viewport_size({"width": w, "height": 900})
                await page.wait_for_timeout(300)
                bad = await page.evaluate(AUDIT_JS, w < 600)
                assert bad == [], f"structure at {w}: {bad}"
                if shots:
                    await page.screenshot(path=os.path.join(shots, f"structure-{w}.png"), full_page=True)
            await page.set_viewport_size({"width": 1280, "height": 900})
            topics = page.locator(".st-topics button")
            if await topics.count():
                name = await topics.first.inner_text()
                await topics.first.click()
                await page.wait_for_selector(f"#page-filters button[aria-label='Remove filter Topic: {name}']")   # the topic is an active filter chip
                await page.goto(f"{app_url}/#/pages?tab=structure")
                await page.wait_for_selector("#st-folders")
            # a folder's Pages button filters the list by that folder
            await page.locator(".st-tree summary:has-text('/product/')").first.click()      # open the folder
            await page.get_by_role("button", name="Show pages in /product/").click()
            await page.wait_for_function("() => document.querySelector('#page-filters input[type=search]')?.value === '/product/'")
            # save the check as a crawl file (Download report menu), then open it again
            href = await page.locator("a:has-text('Crawl file (.qccrawl)')").get_attribute("href")
            data = await page.evaluate("u => fetch(u).then(r => r.arrayBuffer()).then(b => Array.from(new Uint8Array(b)))", href)
            f = tmp_path / "saved.qccrawl"
            f.write_bytes(bytes(data))
            await page.goto(f"{app_url}/#/pages?tab=structure")
            await page.wait_for_selector("#st-file")
            await page.get_by_label("Crawl file").set_input_files(str(f))
            await page.get_by_role("button", name="Open", exact=True).click()
            await page.wait_for_selector("text=/Opened as check \\d+/")

            await page.goto(f"{app_url}/#/custom?tab=js")
            await page.wait_for_selector("form[aria-label='JavaScript snippets']")
            await page.get_by_role("button", name="Start from examples").click()
            await page.get_by_role("button", name="Add a snippet").click()
            fs = page.locator("fieldset.cs-rule").last
            await fs.get_by_label("Name").fill("Broken")
            await fs.get_by_label("JavaScript").fill("document.title")
            await page.get_by_role("button", name="Save").click()
            await page.wait_for_selector("[role=alert]:has-text('must return')")
            await page.get_by_role("button", name="Remove snippet Broken").click()
            await page.get_by_role("button", name="Save").click()
            await page.wait_for_selector("text=The next full check runs these")
            # every page: the page limit shows, and the act-first example is there
            await page.get_by_label("Run on").select_option("all")
            await page.get_by_label("At most this many pages").fill("500")
            assert await page.locator("fieldset.cs-rule select[aria-label=Answer]").first.input_value() == "action"
            await page.get_by_role("button", name="Save").click()
            await page.wait_for_selector("text=The next check opens every page in a browser")
            assert await _axe(page) == []
            for w in (320, 1024):
                await page.set_viewport_size({"width": w, "height": 900})
                await page.wait_for_timeout(300)
                bad = await page.evaluate(AUDIT_JS, w < 600)
                assert bad == [], f"javascript at {w}: {bad}"
            await page.set_viewport_size({"width": 1280, "height": 900})
            for n in ("Load more", "Data layer events", "Images without alt", "No H1 after JavaScript"):
                await page.get_by_role("button", name=f"Remove snippet {n}").click()
            await page.get_by_label("Run on").select_option("visits")
            await page.get_by_role("button", name="Save").click()
            await page.wait_for_selector("text=Saved. No snippets.")
            assert errors == []
            await b.close()
    asyncio.run(go())


def test_log_files_and_login_screens(app_url, tmp_path):
    """Log files: upload an access log, read the summary, switch views; Connections: the login-form panel refuses an
    address on another site in plain words, and the backlink services are listed."""
    from playwright.async_api import async_playwright
    shots = os.environ.get("QC6_SHOTS")
    os.environ.setdefault("QC6_SECRET_KEY", "e2e-secret-key-for-sealing-logins")

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await b.new_page(viewport={"width": 1280, "height": 900})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(f"{app_url}/#/logs")
            await page.wait_for_selector("h1:has-text('Log files')")
            site = await page.evaluate("fetch('/api/v2/sites').then(r => r.json()).then(j => (j.sites || j)[0])")
            log = tmp_path / "access.log"
            ua = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
            log.write_text("".join(f'66.249.66.1 - - [0{d}/Dec/2026:10:00:01 +0000] "GET {u} HTTP/1.1" {s} 5 "-" "{ua}"\n'
                                   for d, u, s in ((1, "/product/1", 200), (2, "/old", 404), (3, "/product/2", 200), (3, "/moved", 301))))
            await page.locator("input[type=file]").set_input_files(str(log))
            await page.get_by_role("checkbox").uncheck()
            await page.get_by_role("button", name="Read the logs").click()
            await page.wait_for_selector("text=bot requests")
            await page.wait_for_selector("table[aria-label], [aria-label='Addresses from the logs']")
            assert "Googlebot desktop" in await page.locator("[aria-label='Requests per bot']").inner_text()
            st_text = await page.locator("[aria-label='Status codes bots got']").inner_text()
            assert "404" in st_text and "301" in st_text and "NaN" not in st_text
            await page.get_by_role("tab", name="Errors (4xx/5xx)").click()
            await page.wait_for_selector(f"td:has-text('{site['base_url'].rstrip('/')}/old')")
            rows = page.locator("[aria-label='Addresses from the logs'] tbody tr")
            for _ in range(50):                                   # the list reloads after the tab switch
                if await rows.count() == 1:
                    break
                await page.wait_for_timeout(100)
            assert await rows.count() == 1
            assert await _axe(page) == []
            for w in (320, 1024):
                await page.set_viewport_size({"width": w, "height": 900})
                await page.wait_for_timeout(300)
                assert await page.evaluate(AUDIT_JS, w < 600) == [], f"log files at {w}"
                if shots:
                    await page.screenshot(path=os.path.join(shots, f"logs-{w}.png"), full_page=True)
            await page.set_viewport_size({"width": 1280, "height": 900})
            await page.goto(f"{app_url}/#/connections")
            await page.wait_for_selector("h2:has-text('Pages behind a login form')")
            await page.wait_for_selector("text=Majestic (Trust Flow)")
            form = page.get_by_role("form", name="Login form")
            await form.locator("input[type=url]").fill("https://elsewhere.example/login")
            await form.get_by_label("User name or email").fill("qa@example.com")
            await form.get_by_label("Password").fill("pw")
            await form.get_by_role("button", name="Save").click()
            await page.wait_for_selector("[role=alert]:has-text('must be an address on')")
            await form.locator("input[type=url]").fill(site["base_url"].rstrip("/") + "/login")
            await form.get_by_role("button", name="Save").click()
            await page.wait_for_selector("text=Saved. Checks sign in first.")
            st = await page.evaluate("fetch('/api/v2/sites').then(r => r.json()).then(j => (j.sites || j)[0].settings.login)")
            assert st["username"] == "qa@example.com" and st["has_password"] and "password" not in st
            assert await _axe(page) == []
            page.on("dialog", lambda d: asyncio.ensure_future(d.accept()))
            await form.get_by_role("button", name="Remove").click()
            await page.wait_for_selector("text=Login removed.")
            assert errors == []
            await b.close()
    asyncio.run(go())


def test_mail_settings_form(app_url):
    """Email summary (React Hook Form + Zod): a bad recipient and a missing host are caught in the browser before
    anything is sent, picking SSL moves the port to 465, and a valid form saves and comes back filled in."""
    from playwright.async_api import async_playwright

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await b.new_page(viewport={"width": 1280, "height": 900})
            errors, posts = [], []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", lambda r: posts.append(r.url) if r.method == "PUT" and "/mail" in r.url else None)
            await page.goto(f"{app_url}/#/email")
            await page.wait_for_selector("h1:has-text('Email summary')")
            form = page.locator("form.mail-form")
            await form.wait_for()
            await form.get_by_label("Send the summary after every check").check()
            await form.get_by_label("Recipients").fill("seo@e2e.test, not-an-address")
            await form.get_by_role("button", name="Save settings").click()
            alert = form.locator(".error-box[role=alert]").first
            await alert.wait_for()
            text = await alert.inner_text()
            assert "SMTP host is needed" in text and "sender e-mail is needed" in text and "Not an e-mail address: not-an-address" in text
            assert posts == []                                   # nothing reached the server
            await form.get_by_label("SMTP host").fill("smtp.e2e.test")
            await form.get_by_label("Sender e-mail").fill("qc@e2e.test")
            await form.get_by_role("button", name="Save settings").click()
            await page.wait_for_selector("form.mail-form .error-box:has-text('Not an e-mail address: not-an-address')")
            assert posts == []
            await form.get_by_label("Security").select_option("ssl")
            assert await form.get_by_role("spinbutton", name="Port").input_value() == "465"
            await form.get_by_label("Recipients").fill("seo@e2e.test; lead@e2e.test")
            await form.get_by_label("Send the summary after every check").uncheck()
            await form.get_by_role("button", name="Save settings").click()
            await page.wait_for_selector("text=Saved. E-mail is off.")
            assert len(posts) == 1
            await page.reload()
            await page.wait_for_selector("form.mail-form")
            await page.wait_for_function("document.querySelector('form.mail-form textarea').value.includes('lead@e2e.test')")
            assert await form.get_by_label("SMTP host").input_value() == "smtp.e2e.test"
            assert await form.get_by_role("spinbutton", name="Port").input_value() == "465"
            assert await form.get_by_label("Recipients").input_value() == "seo@e2e.test, lead@e2e.test"
            assert await _axe(page) == []
            assert errors == []
            await b.close()
    asyncio.run(go())


async def _until_true(page, js: str, tries: int = 100):
    """Wait until a page expression is true, polling with evaluate (wait_for_function evaluates a string: CSP says no)."""
    for _ in range(tries):
        if await page.evaluate(f"() => !!({js})"):
            return
        await page.wait_for_timeout(100)
    raise AssertionError(f"never true: {js}")


def test_search_console_all_urls_tab(app_url, migrated):
    """Growth > All URLs: every URL with its Search Console figures, filters, sort, a row opened for its queries,
    the CSV link, and no overflow on a phone. Search data is written straight into the database (no Google here)."""
    from datetime import date, timedelta
    from playwright.async_api import async_playwright
    import asyncpg

    async def seed():
        db = await asyncpg.connect(migrated)
        sid, base = await db.fetchrow("SELECT id, base_url FROM sites ORDER BY id LIMIT 1")
        base = base.rstrip("/")
        end = date.today() - timedelta(days=2)
        start = end - timedelta(days=27)
        await db.execute("DELETE FROM search_rows WHERE site_id = $1", sid)
        await db.execute("DELETE FROM search_page_days WHERE site_id = $1", sid)
        await db.executemany("INSERT INTO search_rows (site_id, query, page, clicks, impressions, ctr, position) VALUES ($1, $2, $3, $4, $5, $6, $7)", [
            (sid, "personal loan", f"{base}/product/0", 120, 4000, 0.03, 6.4), (sid, "loan offer", f"{base}/product/0", 30, 2000, 0.015, 9.1),
            (sid, "emi calculator", f"{base}/article/0", 40, 1500, 0.0267, 3.2), (sid, "retired page", f"{base}/retired", 3, 90, 0.0333, 14.0)])
        await db.executemany("INSERT INTO search_page_days (site_id, page, day, clicks, impressions, position) VALUES ($1, $2, $3, $4, $5, $6)",
                             [(sid, f"{base}/product/0", start + timedelta(days=i), 5 + i % 4, 200, 7.0) for i in range(28)])
        await db.execute("DELETE FROM url_inspections WHERE site_id = $1", sid)
        await db.executemany("""INSERT INTO url_inspections (site_id, url, verdict, coverage_state, google_canonical, user_canonical,
                                last_crawl_time, crawled_as) VALUES ($1, $2, $3, $4, $5, $6, now() - interval '3 days', 'MOBILE')""", [
            (sid, f"{base}/product/0", "PASS", "Submitted and indexed", f"{base}/product/1", f"{base}/product/0"),
            (sid, f"{base}/article/0", "NEUTRAL", "Crawled - currently not indexed", None, None)])
        await db.execute("""INSERT INTO search_syncs (site_id, synced_at, start_date, end_date, gsc_rows) VALUES ($1, now(), $2, $3, 4)
                            ON CONFLICT (site_id) DO UPDATE SET synced_at = now(), start_date = $2, end_date = $3, gsc_rows = 4, error = NULL""", sid, start, end)
        await db.close()
        return base
    base = asyncio.run(seed())

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            errors = []
            for scheme in ("light", "dark"):
                page = await b.new_page(viewport={"width": 1280, "height": 900}, color_scheme=scheme)
                page.on("pageerror", lambda e: errors.append(str(e)))
                await page.goto(f"{app_url}/#/growth?tab=urls")
                table = page.locator("table.gsc-urls")
                await table.wait_for()
                await page.get_by_role("button", name="Not in the check · 1").wait_for()
                first = table.locator("tbody tr").first
                assert "/product/0" in await first.inner_text() and "personal loan" in await first.inner_text()
                if scheme == "light":
                    assert "Search Console: " in await page.locator(".gsc-sum").inner_text()
                    href = await page.get_by_role("link", name="Download CSV").get_attribute("href")
                    assert "/growth/urls.csv?" in href and "show=all" in href
                    await first.get_by_role("button", name="show its queries").click()
                    detail = page.locator("tr.gsc-detail")
                    await detail.locator("text=loan offer").wait_for()
                    assert await detail.locator("svg.gsc-bars rect").count() == 28
                    assert "2 queries" in await detail.inner_text()
                    assert "Submitted and indexed" in await detail.inner_text() and "/product/1" in await detail.inner_text()
                    assert "Google's canonical: /product/1" in await first.inner_text()
                    assert await page.get_by_role("button", name="Not indexed (Google) · 1").count() == 1
                    if os.environ.get("QC6_SHOTS"):
                        await page.screenshot(path=os.path.join(os.environ["QC6_SHOTS"], "gsc-urls.png"), full_page=True)
                    await page.get_by_role("button", name="Not in the check · 1").click()
                    await _until_true(page, "document.querySelectorAll('table.gsc-urls tbody tr').length === 1")
                    assert "/retired" in await table.inner_text() and "Not in the check" in await table.inner_text()
                    await page.get_by_role("button", name="All URLs ·").click()
                    await page.get_by_placeholder("Address or title").fill("article")
                    await _until_true(page, "[...document.querySelectorAll('table.gsc-urls tbody tr')].every(r => r.innerText.includes('/article/'))")
                    await page.get_by_placeholder("Address or title").fill("")
                    await page.get_by_role("button", name="Position").click()          # best position first
                    await _until_true(page, "(document.querySelector('table.gsc-urls tbody tr')||{}).innerText?.includes('/article/0')")
                    assert await page.locator("th[aria-sort=ascending]").text_content() == "Position ↑"
                bad = await _axe(page)
                assert bad == [], (scheme, bad)
                await page.close()
            page = await b.new_page(viewport={"width": 390, "height": 844})
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(f"{app_url}/#/growth?tab=urls")
            await page.locator("table.gsc-urls").wait_for()
            assert await page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 1
            if os.environ.get("QC6_SHOTS"):
                await page.screenshot(path=os.path.join(os.environ["QC6_SHOTS"], "gsc-urls-phone.png"), full_page=True)
            assert errors == []
            await b.close()
    asyncio.run(go())
    assert base


def test_search_console_overview_queries_and_settings(app_url, migrated, tmp_path):
    """Growth > Overview (totals against the period before, the trend with hover, devices, movers, sitemaps),
    Growth > All queries (filters, a query opened for its pages), and Settings (a site option and a server option saved
    and reset), in light and dark, with no overflow on a phone. Search data is written straight into the database."""
    from datetime import date, timedelta
    from playwright.async_api import async_playwright
    import asyncpg
    from test_growth import _service_account
    os.environ["GOOGLE_SERVICE_ACCOUNT_FILE"] = _service_account(tmp_path)

    async def seed():
        db = await asyncpg.connect(migrated)
        sid, base = await db.fetchrow("SELECT id, base_url FROM sites ORDER BY id LIMIT 1")
        base = base.rstrip("/")
        end = date.today() - timedelta(days=2)
        start, pend = end - timedelta(days=27), end - timedelta(days=28)
        pstart = pend - timedelta(days=27)
        await db.execute("""UPDATE sites SET settings = settings || '{"gsc_property": "sc-domain:fixture.test", "brand_terms": ["fixture"]}'
                            WHERE id = $1""", sid)
        for t in ("search_site_days", "search_dims", "search_sitemaps", "search_rows"):
            await db.execute(f"DELETE FROM {t} WHERE site_id = $1", sid)
        await db.executemany("INSERT INTO search_site_days (site_id, day, clicks, impressions, ctr, position) VALUES ($1, $2, $3, $4, $5, $6)",
                             [(sid, pstart + timedelta(days=i), (40 if i >= 28 else 25) + (i * 7) % 11, 1000 + (i * 37) % 300,
                               0.04, 8.0 - (i / 28)) for i in range(56)])
        dims = [("cur", "device", "MOBILE", 900, 22000, 7.1), ("cur", "device", "DESKTOP", 300, 8000, 6.2),
                ("prev", "device", "MOBILE", 600, 20000, 8.0), ("prev", "device", "DESKTOP", 260, 7600, 6.9),
                ("cur", "country", "ind", 1100, 27000, 6.8), ("cur", "country", "usa", 100, 3000, 9.5), ("prev", "country", "ind", 800, 25000, 7.7),
                ("cur", "type", "web", 1200, 30000, 7.0), ("cur", "type", "image", 20, 4000, 12.0), ("prev", "type", "web", 860, 27600, 7.9),
                ("cur", "query", "personal loan", 500, 9000, 4.2), ("prev", "query", "personal loan", 300, 8000, 6.0),
                ("cur", "query", "fixture bank", 400, 2000, 1.1), ("prev", "query", "fixture bank", 380, 1900, 1.2),
                ("cur", "query", "emi calculator", 120, 6000, 11.5), ("prev", "query", "old offer", 90, 1200, 8.0),
                ("cur", "page", f"{base}/product/0", 700, 12000, 5.0), ("prev", "page", f"{base}/product/0", 420, 10000, 7.0),
                ("cur", "page", f"{base}/article/0", 120, 6000, 11.5), ("prev", "page", f"{base}/article/0", 200, 6500, 9.0)]
        await db.executemany("INSERT INTO search_dims (site_id, period, dim, key, clicks, impressions, ctr, position) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
                             [(sid, p, d, k, c, i, c / i, pos) for p, d, k, c, i, pos in dims])
        await db.executemany("INSERT INTO search_rows (site_id, query, page, clicks, impressions, ctr, position) VALUES ($1, $2, $3, $4, $5, $6, $7)", [
            (sid, "personal loan", f"{base}/product/0", 450, 8000, 0.056, 4.0), (sid, "personal loan", f"{base}/product/1", 50, 1000, 0.05, 12.0),
            (sid, "fixture bank", f"{base}/", 400, 2000, 0.2, 1.1), (sid, "emi calculator", f"{base}/article/0", 120, 6000, 0.02, 11.5)])
        await db.execute("""INSERT INTO search_sitemaps (site_id, path, type, is_index, is_pending, last_submitted, last_downloaded, warnings, errors, submitted)
                            VALUES ($1, $2, 'sitemap', false, false, now() - interval '20 days', now() - interval '2 days', 3, 1, 1200)""",
                         sid, f"{base}/sitemap.xml")
        await db.execute("""INSERT INTO search_syncs (site_id, synced_at, start_date, end_date, gsc_rows, prev_start, prev_end) VALUES ($1, now(), $2, $3, 4, $4, $5)
                            ON CONFLICT (site_id) DO UPDATE SET synced_at = now(), start_date = $2, end_date = $3, gsc_rows = 4, error = NULL,
                              prev_start = $4, prev_end = $5, detail_error = NULL""", sid, start, end, pstart, pend)
        await db.execute("DELETE FROM app_config")
        await db.close()
        return sid
    sid = asyncio.run(seed())
    shots = os.environ.get("QC6_SHOTS")

    async def go():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            errors = []
            for scheme in ("light", "dark"):
                page = await b.new_page(viewport={"width": 1280, "height": 900}, color_scheme=scheme)
                page.on("pageerror", lambda e: errors.append(str(e)))
                await page.goto(f"{app_url}/#/growth?tab=overview")
                await page.locator(".gsc-kpis").wait_for()
                kpis = await page.locator(".gsc-kpis").inner_text()
                assert "CLICKS" in kpis.upper() and "vs before" in kpis and "1 new, 1 gone" in kpis
                assert "Mobile" in await page.locator("text=Devices").locator("xpath=ancestor::*[contains(concat(' ', @class, ' '), ' panel ')]").inner_text()
                assert "fixture" in (await page.locator("text=Branded and other queries").locator("xpath=ancestor::*[contains(concat(' ', @class, ' '), ' panel ')]").inner_text())
                sm = await page.locator("text=Sitemaps in Search Console").locator("xpath=ancestor::*[contains(concat(' ', @class, ' '), ' panel ')]").inner_text()
                assert "/sitemap.xml" in sm and "1,200" in sm
                if scheme == "light":
                    svg = page.locator(".viz svg").first
                    box = await svg.bounding_box()
                    await page.mouse.move(box["x"] + box["width"] * 0.6, box["y"] + box["height"] * 0.5)
                    await page.locator(".viz-tip").wait_for()
                    assert "–" in await page.locator(".viz-tip").inner_text() or ":" in await page.locator(".viz-tip").inner_text()
                    await page.get_by_role("button", name="Position", exact=True).click()
                    await page.locator("text=Position day by day").wait_for()
                    up = await page.locator("text=Queries gaining clicks").locator("xpath=ancestor::*[contains(concat(' ', @class, ' '), ' panel ')]").inner_text()
                    assert "personal loan" in up and "+200" in up
                    if shots:
                        await page.screenshot(path=os.path.join(shots, "gsc-overview.png"), full_page=True)
                bad = await _axe(page)
                assert bad == [], (scheme, bad)
                # All queries
                await page.goto(f"{app_url}/#/growth?tab=queries")
                table = page.locator("table.gsc-urls")
                await table.wait_for()
                first = table.locator("tbody tr").first
                assert "personal loan" in await first.inner_text() and "+200" in await first.inner_text()
                if scheme == "light":
                    await page.get_by_role("button", name="Gone · 1").click()
                    await _until_true(page, "(document.querySelector('table.gsc-urls tbody tr')||{}).innerText?.includes('old offer')")
                    await page.get_by_role("button", name="All ·").click()
                    await table.locator("tbody tr").first.get_by_role("button", name="show its pages").click()
                    detail = page.locator("tr.gsc-detail")
                    await detail.get_by_text("/product/1", exact=True).wait_for()
                    assert "More than one ranks in the top 20" in await detail.inner_text()
                    href = await page.get_by_role("link", name="Download CSV").get_attribute("href")
                    assert "/growth/queries.csv?" in href
                    if shots:
                        await page.screenshot(path=os.path.join(shots, "gsc-queries.png"), full_page=True)
                bad = await _axe(page)
                assert bad == [], (scheme, bad)
                # Settings
                await page.goto(f"{app_url}/#/settings")
                await page.get_by_role("heading", name="Server").wait_for()
                await page.locator("text=Ask Google about the same URL again after (days)").wait_for()
                if scheme == "light":
                    await page.get_by_label("Days per sync").select_option("90")
                    await page.get_by_label("Brand terms").fill("fixture, fixture bank")
                    await page.get_by_role("button", name="Save 2 changes").click()
                    await page.get_by_text("Site settings saved.").wait_for()
                    await page.get_by_label("URLs QC asks Google about by itself each day").fill("500")
                    await page.get_by_role("button", name="Save 1 server change").click()
                    await page.get_by_text("Server settings saved.").wait_for()
                    await page.get_by_role("button", name="Reset").wait_for()
                    if shots:
                        await page.screenshot(path=os.path.join(shots, "settings.png"), full_page=True)
                else:                                          # the setting saved above has rendered: the page is complete
                    await page.get_by_role("button", name="Reset").wait_for()
                bad = await _axe(page)
                assert bad == [], (scheme, "settings", bad)
                await page.close()
            for view in ("growth?tab=overview", "growth?tab=queries", "settings"):
                page = await b.new_page(viewport={"width": 390, "height": 844})
                page.on("pageerror", lambda e: errors.append(str(e)))
                await page.goto(f"{app_url}/#/{view}")
                await page.locator(".view h1").wait_for()
                await page.wait_for_timeout(400)
                assert await page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 1, view
                if shots:
                    await page.screenshot(path=os.path.join(shots, f"phone-{view.replace('growth?tab=', 'gsc-')}.png"), full_page=True)
                await page.close()
            assert errors == []
            await b.close()
    try:
        asyncio.run(go())

        async def check():
            db = await asyncpg.connect(migrated)
            st = await db.fetchval("SELECT settings FROM sites WHERE id = $1", sid)
            cfg = await db.fetchval("SELECT value FROM app_config WHERE key = 'GSC_INSPECT_AUTO'")
            await db.execute("DELETE FROM app_config")      # the test database is shared: leave no server setting behind
            await db.close()
            return st, cfg
        st, cfg = asyncio.run(check())
        st = json.loads(st) if isinstance(st, str) else st
        assert st["gsc_days"] == 90 and st["brand_terms"] == ["fixture", "fixture bank"] and cfg == "500"
    finally:
        os.environ.pop("GOOGLE_SERVICE_ACCOUNT_FILE", None)
        os.environ.pop("QC6_GSC_INSPECT_AUTO", None)


def test_evidence_badges_and_insights_wording(app_url, migrated):
    """Phase 2: every measured number says which of the four kinds it is; Insights no longer calls QC's browser visits
    'lab data'. Axe on both views."""
    import asyncpg
    from playwright.async_api import async_playwright
    from qc6 import evidence as E
    psi = {"scores": {"performance": 42}, "lcp_ms": 4100, "source": "pagespeed", "field_scope": "page",
           "field": {"main content (LCP)": {"p75": 4100, "rating": "slow"}}}
    kinds = {"field": E.field(psi), "lab": E.lab(psi), "visit": E.visit({"LCP": 6000}, "mobile", None, ("LCP",)),
             "crawler": E.response_time("4120 ms")}

    async def seed():
        c = await asyncpg.connect(migrated)
        run = await c.fetchval("SELECT max(id) FROM runs WHERE status = 'completed'")
        fid = await c.fetchval("SELECT fix_id FROM findings WHERE run_id = $1 ORDER BY fix_id LIMIT 1", run)
        await c.execute("UPDATE fixes SET last_seen_run = $2 WHERE id = $1", fid, run)
        for k, ms in kinds.items():
            await c.execute("INSERT INTO findings (run_id, fix_id, page_url, subject, evidence, source) VALUES ($1,$2,$3,'',$4::jsonb,'coverage')",
                            run, fid, f"https://evidence.test/{k}", json.dumps({"measurements": ms}))
        await c.close()
        return fid

    async def go(fid):
        async with async_playwright() as p:
            br = await p.chromium.launch()
            page = await br.new_page(viewport={"width": 1280, "height": 900})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(f"{app_url}/#/fixes?fix={fid}")
            await page.wait_for_selector(".measured [data-evidence]")
            badges = await page.locator(".measured [data-evidence]").all_inner_texts()
            kinds_seen = await page.eval_on_selector_all(".measured [data-evidence]", "els => els.map(e => e.dataset.evidence)")
            bad_fix = await _axe(page)
            await page.goto(f"{app_url}/#/insights")
            await page.wait_for_selector("text=Speed and stability by page type")
            card = page.locator(".panel").filter(has=page.locator("h2", has_text="Speed and stability by page type"))
            text = await card.inner_text()
            bad_ins = await _axe(page)
            await br.close()
            return badges, kinds_seen, bad_fix, text, bad_ins, errors
    fid = asyncio.run(seed())
    badges, kinds_seen, bad_fix, text, bad_ins, errors = asyncio.run(go(fid))
    assert sorted(kinds_seen) == ["CRAWLER_ESTIMATE", "FIELD", "LAB", "LAB", "REAL_BROWSER"], kinds_seen   # LAB: score + LCP
    assert {"Field data", "Lab test", "Real browser", "Crawler estimate"} <= set(badges)
    assert "lab data" not in text.lower() and "not field data" in text and "Real browser" in text
    assert bad_fix == [] and bad_ins == [], (bad_fix, bad_ins)
    errors = [e for e in errors if not ("fonts.googleapis.com" in e and "connect-src" in e)]
    assert errors == [], errors
