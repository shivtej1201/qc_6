"""QC's own sign-in in the real web app (QC6_AUTH=local): sign in, turn two-factor on in "Your account", sign out,
sign in again with a code, and axe on both screens."""
import asyncio
import os
import socket
import threading
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"      # set before qc6.settings is first imported, as the other test files do

import pytest  # noqa: E402

from qc6 import local_auth as A  # noqa: E402
from qc6 import services  # noqa: E402

WEB_DIST = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "dist")
AXE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "qc6", "assets", "axe.min.js")
pytestmark = pytest.mark.skipif(not os.path.isdir(WEB_DIST), reason="web app not built (cd web && npm run build)")
PW = "a long enough password"


@pytest.fixture(scope="module")
def app_url(migrated):
    old = {k: os.environ.get(k) for k in ("QC6_AUTH", "QC6_SECRET_KEY", "QC6_COOKIE_SECURE")}
    os.environ.update({"QC6_AUTH": "local", "QC6_SECRET_KEY": "e2e-key", "QC6_COOKIE_SECURE": "false"})
    A._ip_hits.clear()
    import asyncpg
    import uvicorn
    from qc6.db.pool import _init

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=2, init=_init)
        await pool.execute("TRUNCATE workspaces CASCADE")
        ws = await services.create_workspace(pool, "Sign-in Co", "nia@signin.test", "Nia")
        await services.create_site(pool, ws["workspace_id"], "Example", "https://example.test/", {})
        mid = await pool.fetchval("SELECT id FROM members WHERE email = 'nia@signin.test'")
        await A.set_password(pool, mid, PW)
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
    for k, v in old.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


SETTLE_JS = """async () => {
    // time-based only: a scroll-driven animation (the table edge cue) finishes only when scrolled to its end
    const finite = document.getAnimations().filter(a => a.effect && a.timeline === document.timeline && a.effect.getComputedTiming().endTime !== Infinity);
    // each one, or its own remaining time: Chromium can leave a finished transition's promise pending for ever (PR #72)
    await Promise.all(finite.map(a => Promise.race([a.finished.catch(() => null), new Promise(r => setTimeout(r,
        Math.max(0, a.effect.getComputedTiming().endTime - (a.currentTime || 0)) / Math.max(Math.abs(a.playbackRate || 1), 0.01) + 100))])));
}"""


async def _axe(page):
    with open(AXE, encoding="utf-8") as f:
        await page.evaluate(f.read() + "\n;window.axe = axe;")
    await page.evaluate(SETTLE_JS)                                    # colours mid-transition would be measured wrong
    return await page.evaluate("""async () => (await axe.run(document, { resultTypes: ['violations'] })).violations
        .filter(v => ['serious', 'critical'].includes(v.impact))
        .map(v => v.id + ': ' + v.nodes.slice(0, 5).map(n => n.target.join(' ') + ' (' + (n.any[0] && n.any[0].message || '') + ')').join('; '))""")


def test_sign_in_and_two_factor_in_browser(app_url):
    from playwright.async_api import async_playwright

    async def go():
        errors = []
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await b.new_page(viewport={"width": 390, "height": 844})
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(f"{app_url}/#/today")
            await page.wait_for_selector("h1:text('Sign in')")
            bad_signin = await _axe(page)
            await page.fill("input[type=email]", "nia@signin.test")
            await page.fill("input[type=password]", "wrong password here")
            await page.get_by_role("button", name="Sign in").click()
            await page.wait_for_selector("text=Wrong e-mail or password")
            await page.fill("input[type=password]", PW)
            await page.get_by_role("button", name="Sign in").click()
            await page.get_by_role("button", name="Account").click()          # UI-1: account and sign-out live in the Account menu,
            await page.get_by_role("link", name="Your account").click()        # on a phone too (top bar); the menu closes

            await page.wait_for_selector("h1:text('Your account')")
            await page.get_by_role("button", name="Set up two-factor").click()
            key = (await page.locator("b.mono").text_content()).replace(" ", "")
            await page.fill("#tf-code", A.totp_at(key, int(time.time() // 30)))
            await page.get_by_role("button", name="Turn on").click()
            await page.wait_for_selector("text=Save these recovery codes")
            codes = (await page.locator("pre").text_content()).split()
            bad_account = await _axe(page)
            await page.get_by_role("button", name="I've saved them").click()
            await page.wait_for_selector("text=10 recovery codes left")

            await page.get_by_role("button", name="Sign out").click()
            await page.wait_for_selector("h1:text('Sign in')")
            await page.fill("input[type=email]", "nia@signin.test")
            await page.fill("input[type=password]", PW)
            await page.get_by_role("button", name="Sign in").click()
            await page.wait_for_selector("h1:text('Two-factor code')")
            await page.fill("input[autocomplete=one-time-code]", "000000")
            await page.get_by_role("button", name="Continue").click()
            await page.wait_for_selector("text=That code isn't right")
            page.on("dialog", lambda d: asyncio.ensure_future(d.accept()))
            await page.fill("input[autocomplete=one-time-code]", codes[0])
            await page.get_by_role("button", name="Continue").click()
            await page.wait_for_selector("h1:not(:text('Two-factor code'))")
            await page.goto(f"{app_url}/#/account")
            await page.wait_for_selector("text=9 recovery codes left")
            wide = await page.evaluate("document.documentElement.scrollWidth > innerWidth + 1")
            await b.close()
        return errors, bad_signin, bad_account, codes, wide

    errors, bad_signin, bad_account, codes, wide = asyncio.run(go())
    assert len(codes) == 10
    assert not bad_signin and not bad_account, (bad_signin, bad_account)
    assert not wide
    assert not errors, errors


def test_self_signup_in_browser(app_url, monkeypatch):
    """With sign-up on: Create an account, the form's own checks (domain, short password, mismatch), the e-mail, the
    link page making the account, then signing in with the chosen password. axe clean on each screen."""
    import urllib.parse
    from playwright.async_api import async_playwright
    sent = []
    monkeypatch.setattr(A, "_mail", lambda to, subject, text: sent.append((to, subject, text)))
    monkeypatch.setenv("QC6_SIGNUP_DOMAINS", "corp.test")
    monkeypatch.setenv("QC6_SMTP_HOST", "smtp.example")
    monkeypatch.setenv("QC6_PUBLIC_URL", app_url)
    A._ip_hits.clear()

    async def go():
        errors = []
        async with async_playwright() as p:
            b = await p.chromium.launch()
            page = await b.new_page(viewport={"width": 390, "height": 844})
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(f"{app_url}/#/today")
            await page.wait_for_selector("h1:text('Sign in')")
            await page.get_by_role("button", name="Create an account").click()
            await page.wait_for_selector("h1:text('Create an account')")
            assert "@corp.test" in await page.inner_text("main")
            await page.get_by_label("Work e-mail").fill("me@gmail.test")
            await page.get_by_label("Password", exact=False).first.fill("short")
            await page.get_by_label("The same password again").fill("different")
            await page.get_by_role("button", name="Create account").click()
            alert = await page.locator(".error-box").inner_text()
            assert "Use your work e-mail (@corp.test)" in alert and "at least 10 characters" in alert and "don't match" in alert
            assert sent == []
            assert await _axe(page) == []
            await page.get_by_label("Work e-mail").fill("me@corp.test")
            await page.get_by_label("Password", exact=False).first.fill("my chosen password")
            await page.get_by_label("The same password again").fill("my chosen password")
            await page.get_by_role("button", name="Create account").click()
            await page.wait_for_selector("text=a link to confirm the address is on its way")
            to, subject, text = sent[-1]
            assert to == "me@corp.test" and subject == "Confirm your QC account"
            link = next(w for w in text.split() if "/#/verify?token=" in w)
            await page.goto(link)
            await page.wait_for_selector("text=the account for me@corp.test is ready")
            assert await _axe(page) == []
            await page.get_by_role("link", name="Go to sign in").click()
            await page.wait_for_selector("h1:text('Sign in')")
            await page.get_by_label("E-mail").fill("me@corp.test")
            await page.get_by_label("Password").fill("my chosen password")
            await page.get_by_role("button", name="Sign in").click()
            await page.wait_for_selector("main#main:not(.signin)")
            # the same link a second time: a clear message, no second account
            await page.goto(link)
            await page.wait_for_selector(".error-box:has-text(\"This link can't be used\")")
            await b.close()
        assert errors == []
    asyncio.run(go())
    A._ip_hits.clear()
