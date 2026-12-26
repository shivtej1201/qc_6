import urllib.parse
import ipaddress
import socket
import threading
import time
from functools import lru_cache
from typing import Optional, Union


class _DNSResolutionError(Exception):
    """Raised inside the cached resolver so DNS failures are NOT memoized by lru_cache
    (a transient resolver hiccup must not mark a host unreachable for the process lifetime)."""


# Short negative cache for DNS failures: avoids hammering the resolver for every URL of a dead
# host in a 125K-URL job, while still re-trying the host after the TTL.
_DNS_FAIL_TTL_SEC = 60.0
_DNS_FAIL_MAX_ENTRIES = 10000
_dns_fail_until = {}
_dns_fail_lock = threading.Lock()

def _ipv4_number(part: str) -> Optional[int]:
    """One part of a numeric IPv4 host, the way browsers read it: 0x.. hex, 0.. octal, else decimal."""
    if part[:2] in ("0x", "0X"):
        digits, base = part[2:], 16
        if digits == "":
            return 0
    elif len(part) > 1 and part[0] == "0":
        digits, base = part[1:], 8
    else:
        digits, base = part, 10
    allowed = {8: "01234567", 10: "0123456789", 16: "0123456789abcdefABCDEF"}[base]
    if not digits or any(c not in allowed for c in digits):
        return None
    return int(digits, base)


def _try_parse_numeric_ip(host: str) -> Optional[ipaddress.IPv4Address]:
    """A host written as a number, in any form a browser (WHATWG URL) or inet_aton accepts, else None.

    "2130706433", "0x7f000001", "0177.0.0.1", "0x7f.0.0.1", and the 2- and 3-part shorthands "127.1", "0x7f.1",
    "127.0.1" (the last part fills the remaining bytes) all mean 127.0.0.1. The shorthands used to be left to the OS
    resolver: glibc reads them as numbers, Windows does not resolve them at all, and Chromium reads them as numbers,
    so the check now parses them itself on every platform.
    """
    host = host.strip("[]")
    parts = host.split(".")
    if len(parts) > 1 and parts[-1] == "":
        parts = parts[:-1]                        # one trailing dot is allowed
    if not 1 <= len(parts) <= 4 or any(p == "" for p in parts):
        return None
    nums = [_ipv4_number(p) for p in parts]
    if any(n is None for n in nums):
        return None                               # a name, not a number
    *head, last = nums
    if any(n > 255 for n in head) or last >= 256 ** (5 - len(nums)):
        return None
    val = last
    for k, n in enumerate(head):
        val += n << (8 * (3 - k))
    return ipaddress.IPv4Address(val)

_SHARED = ipaddress.ip_network("100.64.0.0/10")    # carrier-grade NAT: not public, and Python's is_private says False


def _is_prohibited_ip(ip: Union[ipaddress.IPv4Address, ipaddress.IPv6Address], allow_local: bool = False) -> bool:
    if ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
        return True
    if isinstance(ip, ipaddress.IPv4Address) and ip in _SHARED and not allow_local:
        return True
    if ip.is_loopback or ip.is_private:
        if not allow_local:
            return True
    # Handle IPv4-mapped IPv6: ::ffff:127.0.0.1 or ::ffff:7f00:1
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        mapped = ip.ipv4_mapped
        if mapped.is_link_local or mapped.is_multicast or mapped.is_reserved or mapped.is_unspecified:
            return True
        if mapped.is_loopback or mapped.is_private or mapped in _SHARED:
            if not allow_local:
                return True
    return False

@lru_cache(maxsize=32768)
def _resolve_and_check_hostname(hostname: str, allow_local: bool = False) -> bool:
    if not hostname:
        return False

    # Unquote percent-encoded hostnames up to 2 times
    h_clean = urllib.parse.unquote(hostname).strip()
    if "%" in h_clean:
        h_clean = urllib.parse.unquote(h_clean).strip()
    
    h_lower = h_clean.lower().strip("[]")
    
    # RFC 6761 localhost checks
    if h_lower in ["localhost", "0.0.0.0", "::1", "127.0.0.1", "ip6-localhost", "ip6-loopback"] or h_lower.endswith(".localhost"):
        return True if allow_local else False

    # 1. Try alternative numeric/hex/octal IPv4
    numeric_ip = _try_parse_numeric_ip(h_lower)
    if numeric_ip:
        return not _is_prohibited_ip(numeric_ip, allow_local=allow_local)

    # 2. Try direct standard IP parsing
    try:
        ip = ipaddress.ip_address(h_lower)
        return not _is_prohibited_ip(ip, allow_local=allow_local)
    except ValueError:
        pass
        
    # 3. Resolve DNS and inspect all returned IP addresses
    now = time.monotonic()
    with _dns_fail_lock:
        until = _dns_fail_until.get(h_lower)
    if until is not None and until > now:
        raise _DNSResolutionError(h_clean)
    try:
        addr_info = socket.getaddrinfo(h_clean, None)
    except Exception:
        with _dns_fail_lock:
            now2 = time.monotonic()
            if len(_dns_fail_until) >= _DNS_FAIL_MAX_ENTRIES:
                for k in [k for k, v in _dns_fail_until.items() if v <= now2]:
                    del _dns_fail_until[k]
                if len(_dns_fail_until) >= _DNS_FAIL_MAX_ENTRIES:
                    _dns_fail_until.clear()   # still full of live entries: forget them (costs only re-lookups)
            _dns_fail_until[h_lower] = now2 + _DNS_FAIL_TTL_SEC
        raise _DNSResolutionError(h_clean)
    if not addr_info:
        raise _DNSResolutionError(h_clean)
    try:
        for item in addr_info:
            ip_str = item[4][0]
            ip = ipaddress.ip_address(ip_str)
            if _is_prohibited_ip(ip, allow_local=allow_local):
                return False
        return True
    except Exception:
        return False

class URLNormalizer:
    @staticmethod
    def is_safe_url(url: str, allow_local: bool = False) -> bool:
        try:
            if not url or not isinstance(url, str):
                return False
            parsed = urllib.parse.urlsplit(url.strip())
            if parsed.scheme.lower() not in ["http", "https"]:
                return False
                
            hostname = parsed.hostname
            if not hostname:
                return False
                
            return _resolve_and_check_hostname(hostname, allow_local=allow_local)
        except Exception:
            return False

    @staticmethod
    def is_valid_http_url(url: str) -> bool:
        """Pure syntax check (no network): absolute http(s) URL with a valid host[:port].
        Whitespace is only invalid in the scheme/authority. Spaces in the path or query are common on
        real sites (e.g. AEM '/content/dam/My Image.png'); browsers and httpx percent-encode them, so
        such URLs are validated like any other instead of being skipped as invalid."""
        try:
            if not url or not isinstance(url, str):
                return False
            u = url.strip()
            parsed = urllib.parse.urlsplit(u)
            if any(ch.isspace() for ch in parsed.scheme + parsed.netloc):
                return False
            if parsed.scheme.lower() not in ("http", "https"):
                return False
            if not parsed.hostname:
                return False
            parsed.port  # raises ValueError on a malformed port
            return True
        except Exception:
            return False

    @staticmethod
    def classify_url_safety(url: str, allow_local: bool = False) -> str:
        """
        Explain an is_safe_url() decision instead of collapsing it to a bool:
          'SAFE'          -> may be requested
          'INVALID_URL'   -> not a syntactically valid http(s) URL
          'DNS_ERROR'     -> hostname could not be resolved (validation failure, retryable)
          'BLOCKED_SSRF'  -> resolves to / is a prohibited address (security block)
        Security is unchanged: anything that is not 'SAFE' is never requested.
        """
        if not URLNormalizer.is_valid_http_url(url):
            return "INVALID_URL"
        hostname = urllib.parse.urlsplit(url.strip()).hostname
        try:
            return "SAFE" if _resolve_and_check_hostname(hostname, allow_local=allow_local) else "BLOCKED_SSRF"
        except _DNSResolutionError:
            return "DNS_ERROR"
        except Exception:
            return "BLOCKED_SSRF"

    @staticmethod
    def normalize(href: str) -> str:
        href = href.strip()
        parsed = urllib.parse.urlparse(href)
        normalized = parsed._replace(fragment="").geturl()
        return normalized

    @staticmethod
    def detect_language(url: str) -> str:
        url = url.lower()
        if "/hindi/" in url or "/hi/" in url: return "hi"
        if "/telugu/" in url or "/te/" in url: return "te"
        if "/marathi/" in url or "/mr/" in url: return "mr"
        if "/tamil/" in url or "/ta/" in url: return "ta"
        return "en"
