"""A TCP relay between QC and PostgreSQL that a test can cut and restore: real connection loss, no mocks.

    proxy = DbProxy("127.0.0.1", 5432)        # listens on a free local port
    dsn = proxy.dsn(original_dsn)              # the same DSN pointed at the relay
    proxy.cut()                                # every open connection is dropped; new ones are refused
    proxy.restore()                            # connections are accepted again

cut(refuse=False) keeps accepting but closes each new connection at once (a server that accepts and hangs up), the
other common shape of an outage. Threads only, so it works beside any event loop, on Windows, macOS and Linux.
"""
from __future__ import annotations

import socket
import threading
import time
from urllib.parse import urlsplit, urlunsplit


class DbProxy:
    def __init__(self, upstream_host: str, upstream_port: int):
        self.upstream = (upstream_host, upstream_port)
        self._lock = threading.Lock()
        self._conns: list = []
        self._mode = "open"                    # open | refuse | hangup
        self._stop = threading.Event()
        self.accepted = 0
        self.cuts = 0
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        self.port = probe.getsockname()[1]
        probe.close()
        self._listener = None
        self._listen()
        self._thread = threading.Thread(target=self._serve, name="db-proxy", daemon=True)
        self._thread.start()

    @classmethod
    def for_dsn(cls, dsn: str) -> "DbProxy":
        u = urlsplit(dsn)
        return cls(u.hostname or "127.0.0.1", u.port or 5432)

    def dsn(self, dsn: str) -> str:
        u = urlsplit(dsn)
        auth = u.netloc.rsplit("@", 1)[0] + "@" if "@" in u.netloc else ""
        return urlunsplit((u.scheme, f"{auth}127.0.0.1:{self.port}", u.path, u.query, u.fragment))

    def _listen(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", self.port))
        s.listen(64)
        s.settimeout(0.2)
        self._listener = s

    def _serve(self):
        while not self._stop.is_set():
            lst = self._listener
            if lst is None:
                time.sleep(0.05)
                continue
            try:
                client, _ = lst.accept()
            except (socket.timeout, OSError):
                continue
            if self._mode != "open":
                _close(client)
                continue
            try:
                up = socket.create_connection(self.upstream, timeout=5)
            except OSError:
                _close(client)
                continue
            self.accepted += 1
            with self._lock:
                self._conns.append((client, up))
            for a, b in ((client, up), (up, client)):
                threading.Thread(target=self._pump, args=(a, b), daemon=True).start()

    def _pump(self, src, dst):
        try:
            src.settimeout(None)
            while True:
                data = src.recv(65536)
                if not data:
                    break
                dst.sendall(data)
        except OSError:
            pass
        finally:                               # shutdown first: close() alone sends no FIN while the other pump
            for s in (src, dst):               # thread is still blocked in recv() on the same socket
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                _close(s)

    def cut(self, refuse: bool = True) -> None:
        """Drop every open connection; refuse (or accept and hang up on) new ones until restore()."""
        self.cuts += 1
        self._mode = "refuse" if refuse else "hangup"
        if refuse and self._listener is not None:
            _close(self._listener)
            self._listener = None
        with self._lock:
            conns, self._conns = self._conns, []
        for a, b in conns:
            for s in (a, b):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                _close(s)

    def restore(self) -> None:
        if self._listener is None:
            for _ in range(50):
                try:
                    self._listen()
                    break
                except OSError:
                    time.sleep(0.1)
        self._mode = "open"

    @property
    def is_cut(self) -> bool:
        return self._mode != "open"

    def close(self) -> None:
        self._stop.set()
        self.cut()
        self._thread.join(timeout=2)


def _close(s) -> None:
    try:
        s.close()
    except OSError:
        pass
