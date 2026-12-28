"""E2E D-05: the Live view's event stream (/api/v2/stream) gives its database connection back when the browser goes
away. Starlette cancels the stream when the client disconnects, and the cleanup ran inside that cancellation, so the
connection was never released: after ten closed Live pages (the pool's size) every API request waited for good.
Real server (uvicorn), real client disconnects, real database."""
import asyncio
import os
import socket
import threading
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import httpx  # noqa: E402
import pytest  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}


@pytest.fixture(scope="module")
def server(migrated):
    import asyncpg
    import uvicorn
    from qc6.db.pool import _init

    async def clean():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=2, init=_init)
        await pool.execute("TRUNCATE workspaces CASCADE")          # this module owns the database from here on
        await pool.close()
    asyncio.run(clean())
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    from qc6.api.app import app as asgi
    srv = uvicorn.Server(uvicorn.Config(asgi, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.1)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    t.join(timeout=30)


def _held(migrated) -> int:
    """Connections to the test database still checked out after a stream: their last statement is the UNLISTEN of the
    stream's own cleanup, where a connection given back to the pool shows the pool's reset."""
    import asyncpg

    async def go():
        c = await asyncpg.connect(migrated)
        try:
            return await c.fetchval("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                                    "AND pid <> pg_backend_pid() AND state = 'idle' AND query LIKE 'UNLISTEN%'")
        finally:
            await c.close()
    return asyncio.run(go())


def test_closed_live_streams_give_their_connections_back(server, migrated):
    c = httpx.Client(base_url=server, headers=H, timeout=30)
    r = c.post("/api/v2/sites", json={"name": "Stream site", "base_url": server})
    assert r.status_code in (200, 201), r.text
    sid = (r.json().get("site") or r.json())["id"]
    r = c.post(f"/api/v2/sites/{sid}/checks/urls", json={"text": f"{server}/", "kind": "coverage"})
    assert r.status_code in (200, 201, 202), r.text
    rid = r.json().get("run_id") or r.json()["id"]

    for i in range(12):                                   # more than the pool's ten connections
        with httpx.Client(base_url=server, headers=H, timeout=10) as s:
            with s.stream("GET", f"/api/v2/stream?run={rid}") as resp:
                assert resp.status_code == 200
                next(resp.iter_raw())                     # open and listening
        deadline = time.monotonic() + 10                  # the server notices the client has gone, then cleans up
        while _held(migrated) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert _held(migrated) == 0, f"stream {i + 1}: its database connection was not given back"

    t = time.monotonic()
    assert c.get("/api/v2/sites", timeout=10).status_code == 200
    assert time.monotonic() - t < 5
