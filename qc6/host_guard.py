"""Which callers this server answers (SEC-1E).

* Host: a request must name this server by an IP address, by localhost, or by a name listed in QC6_ALLOWED_HOSTS
  (comma-separated, e.g. the domain Caddy serves). Any other name means a page on someone else's domain pointed its
  DNS at this machine (DNS rebinding) - refused. "*" in QC6_ALLOWED_HOSTS turns the check off.
* Origin: a browser request that changes something (POST, PUT, PATCH, DELETE) and says it comes from another website
  is refused, in every sign-in mode. Requests without an Origin header (curl, scripts, tests) are unaffected.
* Dev sign-in (QC6_AUTH=dev: no password, the caller is the workspace owner) only answers this machine: callers on a
  loopback address, plus any listed in QC6_DEV_CLIENTS ("*" = anyone; never on a reachable server).
"""
from __future__ import annotations

import ipaddress
import os
from typing import List, Optional
from urllib.parse import urlsplit

LOCAL_NAMES = ("localhost",)


def _list(name: str) -> List[str]:
    return [x.strip().lower().rstrip(".") for x in os.environ.get(name, "").split(",") if x.strip()]


def _ip(text: str) -> Optional[ipaddress._BaseAddress]:
    try:
        return ipaddress.ip_address(text.strip("[]").split("%", 1)[0])
    except ValueError:
        return None


def _is_loopback(host: str) -> bool:
    h = host.lower().rstrip(".")
    if h in LOCAL_NAMES or h.endswith(".localhost"):
        return True
    ip = _ip(h)
    if ip is None:
        return False
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return ip.is_loopback


def hostname(netloc: str) -> str:
    """'Example.COM:8003' -> 'example.com'; '[::1]:8003' -> '::1'."""
    n = netloc.strip().lower()
    if n.startswith("["):
        return n[1:n.find("]")] if "]" in n else n[1:]
    if n.count(":") == 1:
        n = n.split(":", 1)[0]
    return n.rstrip(".")


def host_allowed(host_header: Optional[str]) -> bool:
    if not host_header:                       # HTTP/1.0 or a test client without Host: nothing to rebind
        return True
    allowed = _list("QC6_ALLOWED_HOSTS")
    if "*" in allowed:
        return True
    h = hostname(host_header)
    if _ip(h) is not None or _is_loopback(h):  # an IP literal can't be someone else's domain
        return True
    return h in allowed


def origin_allowed(origin: Optional[str], host_header: Optional[str]) -> bool:
    if origin is None:                        # not a browser, or a same-origin GET-style request
        return True
    o = origin.strip().lower()
    if o == "null":                           # sandboxed frame, file:// page, privacy redirect: not the QC app
        return False
    parts = urlsplit(o)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return False
    if host_header and parts.netloc == host_header.strip().lower():
        return True                           # same origin (the app itself)
    h = hostname(parts.netloc)
    if _is_loopback(h):                       # the web app's dev server (vite) on this machine
        return True
    allowed = _list("QC6_ALLOWED_HOSTS")
    return h in allowed and h != "*"


def dev_client_allowed(client_host: Optional[str]) -> bool:
    extra = _list("QC6_DEV_CLIENTS")
    if "*" in extra:
        return True
    if not client_host:
        return False
    return _is_loopback(client_host) or client_host.lower() in extra
