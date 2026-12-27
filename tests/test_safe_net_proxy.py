"""E2E D-09: a proxy on this machine must not open the loopback guard. The pinned backend lets the configured proxy
through by name; it used to compare the host only, so with HTTPS_PROXY=http://127.0.0.1:<p> (a corporate agent, a
debugging proxy) every connection to 127.0.0.1, on any port, skipped the address check, and a check of
http://127.0.0.1:<other port>/ read that service's robots.txt. Real sockets, no mocks."""
import asyncio
import os
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "engine"))
from qcv5.crawler import safe_net  # noqa: E402

PROXY_VARS = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy", "NO_PROXY", "no_proxy")


@pytest.fixture
def local_service():
    hits = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], hits
    srv.shutdown()


@pytest.fixture
def local_proxy(monkeypatch):
    """A listener standing in for a proxy on this machine (only the connection to it matters here)."""
    ls = socket.socket()
    ls.bind(("127.0.0.1", 0))
    ls.listen(4)
    port = ls.getsockname()[1]
    for k in PROXY_VARS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")     # as such setups have it: local addresses go direct
    yield port
    ls.close()


def test_local_proxy_does_not_open_loopback(local_service, local_proxy):
    port, hits = local_service

    async def go():
        async with safe_net.safe_client(allow_local=False, timeout=5) as c:
            with pytest.raises(safe_net.BlockedAddress):
                await c.get(f"http://127.0.0.1:{port}/robots.txt")
    asyncio.run(go())
    assert hits == [], "a service on this machine was reached through the proxy exemption"


def test_the_proxy_itself_is_still_reachable(local_proxy):
    async def go():
        b = safe_net.PinnedBackend(allow_local=False)
        s = await b.connect_tcp("127.0.0.1", local_proxy, timeout=5)
        await s.aclose()
        with pytest.raises(safe_net.BlockedAddress):          # same host, another port: checked like any address
            await b.connect_tcp("127.0.0.1", local_proxy + 1 if local_proxy < 65535 else local_proxy - 1, timeout=5)
    asyncio.run(go())


def test_proxy_port_defaults_by_scheme(monkeypatch):
    for k in PROXY_VARS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HTTP_PROXY", "proxy.internal.test")
    monkeypatch.setenv("HTTPS_PROXY", "https://user:secret@secure-proxy.test")
    assert safe_net._proxy_hosts() == {("proxy.internal.test", 80), ("secure-proxy.test", 443)}


def test_allowed_local_still_connects_with_a_local_proxy(local_service, local_proxy):
    port, hits = local_service

    async def go():
        async with safe_net.safe_client(allow_local=True, timeout=5) as c:
            return (await c.get(f"http://127.0.0.1:{port}/x")).status_code
    assert asyncio.run(go()) == 200 and hits == ["/x"]
