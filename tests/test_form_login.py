"""Crawling behind a login form: sign in with a real form, test the sign-in, a check sees members-only pages, and
"Sign out" links never end the session."""
import asyncio
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"
os.environ.setdefault("QC6_SECRET_KEY", "test-secret-key-for-sealing-logins")

import pytest  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}


class LoginSite(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    sessions = {"ok": False}
    seen: list = []

    def _send(self, code, body, extra=None):
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def _signed_in(self):
        return "sid=s3cret" in (self.headers.get("Cookie") or "") and LoginSite.sessions["ok"]

    def do_GET(self):
        p = self.path.split("?")[0]
        LoginSite.seen.append((p, self.headers.get("Cookie") or ""))
        if p == "/robots.txt":
            return self._send(200, "User-agent: *\nAllow: /\n")
        if p == "/login":
            return self._send(200, """<html><head><title>Sign in to the members area</title></head><body><h1>Sign in</h1>
                <form method="post" action="/login"><input type="email" name="email"><input type="password" name="pw">
                <button type="submit">Sign in</button></form></body></html>""")
        if p == "/logout":
            if "sid=s3cret" in (self.headers.get("Cookie") or ""):
                LoginSite.sessions["ok"] = False
            return self._send(302, "", {"Location": "/login"})
        if p.startswith("/members/"):
            if not self._signed_in():
                return self._send(302, "", {"Location": "/login"})
            return self._send(200, f"""<html><head><title>Members page {p} for signed in people</title>
                <meta name="description" content="A members-only page with enough words to be a normal description here."></head>
                <body><h1>Welcome back, member</h1><p>Your account.</p><a href="/logout">Sign out</a>
                <a href="/members/2">Next</a></body></html>""")
        return self._send(404, "<html><title>Not found</title></html>")

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n).decode()
        if "email=qa%40example.com" in body and "pw=right" in body:
            LoginSite.sessions["ok"] = True
            return self._send(302, "", {"Location": "/members/1", "Set-Cookie": "sid=s3cret; Path=/; HttpOnly"})
        return self._send(200, "<html><body><p>Wrong password</p><form><input type=password></form></body></html>")

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def env(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("login"))
    login = ThreadingHTTPServer(("127.0.0.1", 0), LoginSite)
    threading.Thread(target=login.serve_forever, daemon=True).start()
    import asyncpg

    async def wipe():
        c = await asyncpg.connect(migrated)
        await c.execute("TRUNCATE workspaces CASCADE")
        await c.close()
    asyncio.run(wipe())
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    with TestClient(app) as c:
        yield c, None, migrated, f"http://127.0.0.1:{login.server_address[1]}"
    login.shutdown()


def test_crawl_behind_a_login_form(env):
    import asyncpg
    from qc6 import services
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run
    c, _, dsn, base = env

    ws = c.get("/api/v2/me").json()["workspace"]["id"]

    async def make_site():
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=3, init=_init)
        sid = await services.create_site(pool, ws, "Members", base, {"rate_rps": 40})
        await pool.close()
        return sid
    sid = asyncio.run(make_site())
    bad = c.patch(f"/api/v2/sites/{sid}", json={"login": {"url": "https://elsewhere.test/login", "username": "a", "password": "b"}},
                  headers=H)
    assert bad.status_code == 400 and "address on" in bad.json()["detail"]
    r = c.patch(f"/api/v2/sites/{sid}", json={"login": {"url": base + "/login", "username": "qa@example.com", "password": "wrong"}},
                headers=H)
    assert r.status_code == 200 and r.json()["settings"]["login"] == {"url": base + "/login", "username": "qa@example.com",
                                                                     "has_password": True, "user_field": "", "password_field": "",
                                                                     "submit": "", "success_text": ""}
    assert "wrong" not in json.dumps(r.json())
    t = c.post(f"/api/v2/sites/{sid}/login-test", headers=H)
    assert t.status_code == 400 and "password box is still there" in t.json()["detail"]
    assert c.patch(f"/api/v2/sites/{sid}", json={"login": {"password": "right"}}, headers=H).status_code == 200
    t = c.post(f"/api/v2/sites/{sid}/login-test", headers=H)
    assert t.status_code == 200 and t.json()["ok"], t.text

    async def check():
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=3, init=_init)
        rid = await services.start_run(pool, sid, "coverage", {"urls": [base + "/members/1", base + "/members/2"]})
        LoginSite.seen.clear()
        await execute_run(pool, rid)
        pages = {r["url"]: r["http_status"] for r in await pool.fetch("SELECT url, http_status FROM pages WHERE run_id = $1", rid)}
        st = await pool.fetchrow("SELECT status, error FROM runs WHERE id = $1", rid)
        await pool.close()
        return pages, st
    pages, st = asyncio.run(check())
    assert st["status"] == "completed", st
    assert pages == {base + "/members/1": 200, base + "/members/2": 200}     # seen as the signed-in member
    assert LoginSite.sessions["ok"] is True                                   # following "Sign out" didn't end it
    logout = [ck for p, ck in LoginSite.seen if p == "/logout"]
    assert all("sid=" not in ck for ck in logout)
    # removed: the next check sees the login page instead
    assert "login" not in c.patch(f"/api/v2/sites/{sid}", json={"login": {"clear": True}}, headers=H).json()["settings"]
