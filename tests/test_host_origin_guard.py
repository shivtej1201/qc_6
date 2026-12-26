"""SEC-1E: dev sign-in only on this machine, Host allowlist (DNS rebinding), Origin check on changes (CSRF)."""
import asyncio

import pytest
from fastapi.testclient import TestClient

from qc6 import host_guard, services

LOOPBACK = ("127.0.0.1", 50123)


@pytest.fixture(scope="module")
def app_(migrated):
    import asyncpg
    from qc6.db.pool import _init

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=2, init=_init)
        if not await pool.fetchval("SELECT 1 FROM members WHERE email = 'owner@guard.test'"):
            await services.create_workspace(pool, "Guard Co", "owner@guard.test", "Gia Guard")
        await pool.close()
    asyncio.run(seed())
    from qc6.api.app import app
    return app


@pytest.fixture
def guarded(monkeypatch):
    """The real defaults: no test-only names allowed."""
    monkeypatch.setenv("QC6_AUTH", "dev")
    monkeypatch.delenv("QC6_ENV", raising=False)
    monkeypatch.delenv("QC6_DEV_CLIENTS", raising=False)
    monkeypatch.delenv("QC6_ALLOWED_HOSTS", raising=False)


def local_client(app, base="http://127.0.0.1:8003"):
    return TestClient(app, base_url=base, client=LOOPBACK)


# ------------------------------------------------------------------ dev sign-in: this machine only (SEC-06)
def test_dev_mode_serves_loopback_callers(app_, guarded):
    with local_client(app_) as c:
        r = c.get("/api/v2/me")
        assert r.status_code == 200 and r.json()["member"]["role"] == "owner"
    with TestClient(app_, base_url="http://127.0.0.1:8003", client=("::1", 5)) as c:
        assert c.get("/api/v2/me").status_code == 200


@pytest.mark.parametrize("peer", ["172.17.0.1", "192.168.1.20", "10.0.0.5", "203.0.113.9"])
def test_dev_mode_refuses_network_callers(app_, guarded, peer):
    with TestClient(app_, base_url="http://127.0.0.1:8003", client=(peer, 40000)) as c:
        r = c.get("/api/v2/me")
        assert r.status_code == 403 and "only answers this machine" in r.json()["detail"]
        assert c.post("/api/v2/sites", json={"name": "x", "base_url": "https://x.example"}).status_code == 403


def test_dev_mode_extra_clients_are_explicit(app_, guarded, monkeypatch):
    monkeypatch.setenv("QC6_DEV_CLIENTS", "172.17.0.1")
    with TestClient(app_, base_url="http://127.0.0.1:8003", client=("172.17.0.1", 1)) as c:
        assert c.get("/api/v2/me").status_code == 200
    with TestClient(app_, base_url="http://127.0.0.1:8003", client=("172.17.0.2", 1)) as c:
        assert c.get("/api/v2/me").status_code == 403


def test_production_still_refuses_dev(app_, guarded, monkeypatch):
    monkeypatch.setenv("QC6_ENV", "production")
    with local_client(app_) as c:
        r = c.get("/api/v2/me")
        assert r.status_code == 500 and "QC6_ENV=production" in r.json()["detail"]


def test_other_modes_ignore_dev_clients(app_, guarded, monkeypatch):
    monkeypatch.setenv("QC6_AUTH", "proxy")
    monkeypatch.setenv("QC6_TRUSTED_PROXIES", "10.0.0.5")
    with TestClient(app_, base_url="http://127.0.0.1:8003", client=("10.0.0.5", 1)) as c:
        assert c.get("/api/v2/me", headers={"X-Forwarded-Email": "owner@guard.test"}).status_code == 200


# ------------------------------------------------------------------ Host allowlist (SEC-10)
@pytest.mark.parametrize("base", ["http://127.0.0.1:8003", "http://localhost:8003", "http://[::1]:8003",
                                  "http://192.168.1.5:8003", "http://app.localhost:5173"])
def test_local_and_ip_hosts_served(app_, guarded, base):
    with local_client(app_, base) as c:
        assert c.get("/api/v2/me").status_code == 200


@pytest.mark.parametrize("host", ["rebind.evil.test", "evil.test:8003", "localhost.evil.test", "127.0.0.1.evil.test"])
def test_foreign_host_refused(app_, guarded, host):
    with local_client(app_) as c:
        r = c.get("/api/v2/sites", headers={"Host": host})
        assert r.status_code == 400 and r.json()["title"] == "Unknown host"
        assert "QC6_ALLOWED_HOSTS" in r.json()["detail"]
        assert c.get("/", headers={"Host": host}).status_code == 400          # the web app too
        assert c.post("/api/v2/sites", headers={"Host": host},
                      json={"name": "x", "base_url": "https://x.example"}).status_code == 400


def test_allowed_hosts_listed_names(app_, guarded, monkeypatch):
    monkeypatch.setenv("QC6_ALLOWED_HOSTS", "qc.example.com, other.example.org.")
    with local_client(app_) as c:
        assert c.get("/api/v2/me", headers={"Host": "QC.Example.com"}).status_code == 200
        assert c.get("/api/v2/me", headers={"Host": "other.example.org:443"}).status_code == 200
        assert c.get("/api/v2/me", headers={"Host": "evil.example.com"}).status_code == 400
    monkeypatch.setenv("QC6_ALLOWED_HOSTS", "*")
    with local_client(app_) as c:
        assert c.get("/api/v2/me", headers={"Host": "anything.test"}).status_code == 200


# ------------------------------------------------------------------ Origin on changes (SEC-09)
def _site(c):
    r = c.post("/api/v2/sites", json={"name": "Guarded", "base_url": "https://guarded-origin.example"})
    if r.status_code == 409:
        return r.json().get("site_id") or r.json().get("existing", {}).get("id") or next(
            s["id"] for s in c.get("/api/v2/sites").json()["sites"] if "guarded-origin" in s["base_url"])
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_cross_site_form_post_refused(app_, guarded):
    """The SEC-09 reproduction: a form on another website POSTing to a body-less endpoint."""
    with local_client(app_) as c:
        sid = _site(c)
        before = c.get(f"/api/v2/sites/{sid}").json()
        r = c.post(f"/api/v2/sites/{sid}/feed", headers={"Origin": "https://evil.test",
                                                         "Content-Type": "application/x-www-form-urlencoded"})
        assert r.status_code == 403 and r.json()["title"] == "Refused"
        assert c.get(f"/api/v2/sites/{sid}").json() == before                  # nothing changed
        for method in ("PATCH", "PUT", "DELETE"):
            assert c.request(method, f"/api/v2/sites/{sid}", headers={"Origin": "http://evil.test"}).status_code == 403
        assert c.post(f"/api/v2/sites/{sid}/feed", headers={"Origin": "null"}).status_code == 403


def test_same_origin_and_no_origin_changes_allowed(app_, guarded):
    with local_client(app_) as c:
        sid = _site(c)
        assert c.post(f"/api/v2/sites/{sid}/feed", headers={"Origin": "http://127.0.0.1:8003"}).status_code == 200
        assert c.post(f"/api/v2/sites/{sid}/feed").status_code == 200          # curl / scripts: no Origin
        assert c.post(f"/api/v2/sites/{sid}/feed", headers={"Origin": "http://localhost:5173"}).status_code == 200  # vite
        assert c.get(f"/api/v2/sites/{sid}", headers={"Origin": "https://evil.test"}).status_code == 200  # reads unaffected


def test_origin_of_listed_domain_allowed(app_, guarded, monkeypatch):
    monkeypatch.setenv("QC6_ALLOWED_HOSTS", "qc.example.com")
    with local_client(app_) as c:
        sid = _site(c)
        h = {"Host": "qc.example.com", "Origin": "https://qc.example.com"}
        assert c.post(f"/api/v2/sites/{sid}/feed", headers=h).status_code == 200
        h["Origin"] = "https://qc.example.com.evil.test"
        assert c.post(f"/api/v2/sites/{sid}/feed", headers=h).status_code == 403


def test_origin_check_applies_in_local_mode_too(app_, guarded, monkeypatch):
    monkeypatch.setenv("QC6_AUTH", "local")
    with local_client(app_) as c:
        r = c.post("/api/v2/auth/login", headers={"Origin": "https://evil.test", "X-QC-Requested-With": "qc6"},
                   json={"email": "owner@guard.test", "password": "whatever-password"})
        assert r.status_code == 403
        r = c.post("/api/v2/auth/login", headers={"X-QC-Requested-With": "qc6"},
                   json={"email": "owner@guard.test", "password": "whatever-password"})
        assert r.status_code != 403 or r.json().get("title") != "Refused"


# ------------------------------------------------------------------ the helpers
@pytest.mark.parametrize("netloc,name", [("Example.COM:8003", "example.com"), ("[::1]:8003", "::1"), ("[::1]", "::1"),
                                         ("host.", "host"), ("::1", "::1")])
def test_hostname(netloc, name):
    assert host_guard.hostname(netloc) == name


def test_dev_client_helper(monkeypatch):
    monkeypatch.delenv("QC6_DEV_CLIENTS", raising=False)
    assert host_guard.dev_client_allowed("127.0.0.1") and host_guard.dev_client_allowed("127.8.0.1")
    assert host_guard.dev_client_allowed("::1") and host_guard.dev_client_allowed("::ffff:127.0.0.1")
    assert not host_guard.dev_client_allowed(None) and not host_guard.dev_client_allowed("")
    assert not host_guard.dev_client_allowed("::ffff:10.0.0.1") and not host_guard.dev_client_allowed("testclient")
    monkeypatch.setenv("QC6_DEV_CLIENTS", "*")
    assert host_guard.dev_client_allowed("203.0.113.9")
