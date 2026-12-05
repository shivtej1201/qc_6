"""Checking pages behind a login form: before a check starts, QC opens the site's login page in a headless browser,
fills in the user name and password, submits, and keeps the session cookie the site sets. Every request QC then sends
to the site's own hosts carries that cookie (never to other sites), so the crawl, the browser visits and the
JavaScript stage all see the pages as that user.

Settings (site setting "login", saved encrypted like the staging login; the password is never returned):
  url            the login page (one of the site's own addresses)
  username, password
  user_field     CSS selector of the user-name box (default: the first email / text box before the password box)
  password_field CSS selector of the password box (default: input[type=password])
  submit         CSS selector of the button to press (default: press Enter in the password box)
  success_text   text that appears only when signed in (optional; by default: the password box has gone)

Safety: requests to addresses that look like signing out (logout, log-out, signout, sign-out, logoff) are sent without
the session cookie, so following a "Sign out" link can't end the session. Use a test account with read-only rights:
a crawl follows links and will click nothing, but links that change data on a GET request would still be requested.
"""
from __future__ import annotations

import re
import urllib.parse
from typing import Any, Dict, Optional

LOGOUT = re.compile(r"log[-_]?out|sign[-_]?out|log[-_]?off|sign[-_]?off|end[-_]?session", re.I)
USER_GUESS = ("input[type=email]", "input[autocomplete=username]", "input[name*=user i]", "input[name*=email i]",
              "input[name*=login i]", "input[type=text]")


class LoginError(ValueError):
    pass


def is_logout(url: str) -> bool:
    u = urllib.parse.urlsplit(url)
    return bool(LOGOUT.search(u.path) or LOGOUT.search(u.query))


def clean(given: Dict[str, Any], current: Optional[Dict[str, Any]], site: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Validate what the screen sent; returns the value to store under settings['login'] (None = removed).
    An empty password keeps the stored one."""
    from qc6.site_access import is_site_url, seal, unseal
    if given.get("clear"):
        return None
    old = unseal(current["sealed"]) if current and current.get("sealed") else {}
    new = dict(old)
    for k, n in (("url", 2000), ("username", 300), ("user_field", 300), ("password_field", 300), ("submit", 300),
                 ("success_text", 200)):
        if given.get(k) is not None:
            new[k] = str(given[k]).strip()[:n]
    if given.get("password"):
        new["password"] = str(given["password"])[:500]
    if not new.get("url") or not is_site_url(new["url"], site["primary_host"]):
        raise LoginError(f"The login page must be an address on {site['primary_host']} (or its subdomains).")
    if is_logout(new["url"]):
        raise LoginError("That looks like a sign-out address. Give the page with the login form.")
    if not new.get("username") or not new.get("password"):
        raise LoginError("Give the user name and the password of a test account.")
    return {"sealed": seal(new), "url": new["url"], "username": new["username"],
            "fields": {k: new.get(k, "") for k in ("user_field", "password_field", "submit", "success_text")}}


def public(cfg: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not cfg:
        return None
    return {"url": cfg.get("url"), "username": cfg.get("username"), "has_password": True, **(cfg.get("fields") or {})}


async def sign_in(site: Dict[str, Any], browser=None, timeout_s: float = 30) -> str:
    """Sign in and return the Cookie header value for the site's own hosts. Raises LoginError with plain words."""
    from qc6.site_access import is_site_host, unseal
    from qc6.workers.visit import default_user_agent, make_route_guard
    cfg = (site.get("settings") or {}).get("login")
    if not cfg or not cfg.get("sealed"):
        raise LoginError("No login is set for this site.")
    c = unseal(cfg["sealed"])
    own_pw = None
    if browser is None:
        from playwright.async_api import async_playwright
        own_pw = await async_playwright().start()
        browser = await own_pw.chromium.launch()
    ctx = None
    try:
        ctx = await browser.new_context(user_agent=await default_user_agent(browser), service_workers="block")
        await ctx.route("**/*", make_route_guard({**site, "_session_cookie": None}, None))
        page = await ctx.new_page()
        ms = int(timeout_s * 1000)
        try:
            await page.goto(c["url"], wait_until="load", timeout=ms)
        except Exception as e:                         # noqa: BLE001
            raise LoginError(f"The login page didn't load: {str(e).splitlines()[0][:150]}")
        pw_sel = c.get("password_field") or "input[type=password]"
        pw = page.locator(pw_sel).first
        try:
            await pw.wait_for(state="visible", timeout=10_000)
        except Exception:                              # noqa: BLE001
            raise LoginError(f"No password box ({pw_sel}) on the login page.")
        user = None
        for sel in ([c["user_field"]] if c.get("user_field") else list(USER_GUESS)):
            loc = page.locator(sel).first
            if await loc.count() and await loc.is_visible():
                user = loc
                break
        if user is None:
            raise LoginError("No user-name box on the login page. Give its CSS selector.")
        await user.fill(c["username"])
        await pw.fill(c["password"])
        try:
            if c.get("submit"):
                await page.locator(c["submit"]).first.click(timeout=10_000)
            else:
                await pw.press("Enter")
            await page.wait_for_load_state("load", timeout=ms)
            try:
                await page.wait_for_load_state("networkidle", timeout=5_000)
            except Exception:                          # noqa: BLE001
                pass
        except Exception as e:                         # noqa: BLE001
            raise LoginError(f"Submitting the form failed: {str(e).splitlines()[0][:150]}")
        if c.get("success_text"):
            if c["success_text"].lower() not in (await page.content()).lower():
                raise LoginError(f"Signed-in text '{c['success_text'][:60]}' isn't on the page after submitting: "
                                 "check the user name and password.")
        elif await page.locator(pw_sel).count() and await page.locator(pw_sel).first.is_visible():
            raise LoginError("The password box is still there after submitting: check the user name and password.")
        cookies = [k for k in await ctx.cookies() if is_site_host((k.get("domain") or "").lstrip("."), site["primary_host"])]
        if not cookies:
            raise LoginError("The site set no cookie after signing in, so QC can't stay signed in.")
        return "; ".join(f"{k['name']}={k['value']}" for k in cookies)
    finally:
        if ctx is not None:
            await ctx.close()
        if own_pw is not None:
            await browser.close()
            await own_pw.stop()
