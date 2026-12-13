"""Security headers and HTTPS, per page, from the response headers the crawl already received (nothing is fetched again),
plus one request to see whether the http:// home page moves visitors to https://.

  PAGE_NOT_HTTPS                 the page is served over plain http://
  SECURITY_NO_HSTS               https page without Strict-Transport-Security (or max-age under 180 days)
  SECURITY_NO_CSP                no Content-Security-Policy (a report-only policy doesn't protect)
  SECURITY_NO_NOSNIFF            no X-Content-Type-Options: nosniff
  SECURITY_NO_FRAME_PROTECTION   no X-Frame-Options and no CSP frame-ancestors: another site can frame the page
  SECURITY_NO_REFERRER_POLICY    no Referrer-Policy (or an unsafe one: unsafe-url, no-referrer-when-downgrade)
  HTTP_NOT_REDIRECTED            http:// of the home page answers without moving to https:// (site-wide)

Security headers are a trust and safety matter more than a ranking signal; HTTPS is a light ranking signal. The checks
only run on pages that answered 2xx with HTML.
"""
from __future__ import annotations

import re
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

HSTS_MIN = 15_552_000                    # 180 days, the shortest max-age security scanners accept
UNSAFE_REFERRER = {"unsafe-url", "no-referrer-when-downgrade"}


def page_findings(url: str, headers: Optional[Dict[str, str]]) -> List[Tuple[str, str]]:
    """[(rule, value)] for one page. headers: lower-case names (only the security ones are kept by the crawl)."""
    h = {k.lower(): v for k, v in (headers or {}).items()}
    out: List[Tuple[str, str]] = []
    if not url.lower().startswith("https://"):
        out.append(("PAGE_NOT_HTTPS", url[:200]))
    else:
        hsts = h.get("strict-transport-security")
        m = re.search(r"max-age\s*=\s*\"?(\d+)", hsts or "", re.I)
        if not hsts or not m:
            out.append(("SECURITY_NO_HSTS", "No Strict-Transport-Security header"))
        elif int(m.group(1)) < HSTS_MIN:
            out.append(("SECURITY_NO_HSTS", f"Strict-Transport-Security max-age is {int(m.group(1)):,} s (under 180 days)"))
    csp = h.get("content-security-policy") or ""
    if not csp.strip():
        out.append(("SECURITY_NO_CSP", "No Content-Security-Policy header"))
    if (h.get("x-content-type-options") or "").strip().lower() != "nosniff":
        out.append(("SECURITY_NO_NOSNIFF", "X-Content-Type-Options is not 'nosniff'"))
    xfo = (h.get("x-frame-options") or "").strip().lower()
    if xfo not in ("deny", "sameorigin") and "frame-ancestors" not in csp.lower():
        out.append(("SECURITY_NO_FRAME_PROTECTION", "No X-Frame-Options and no frame-ancestors in the Content-Security-Policy"))
    rp = [p.strip().lower() for p in (h.get("referrer-policy") or "").split(",") if p.strip()]
    if not rp:
        out.append(("SECURITY_NO_REFERRER_POLICY", "No Referrer-Policy header"))
    elif rp[-1] in UNSAFE_REFERRER:                # browsers use the last policy they understand
        out.append(("SECURITY_NO_REFERRER_POLICY", f"Referrer-Policy is {rp[-1]}: full addresses go to other sites"))
    return out


async def http_redirect(site: Dict[str, Any], allow_private: bool = False) -> Optional[Tuple[str, str]]:
    """Does http:// of the home page end on https://? (rule, value) when it doesn't, None when it does or when the site
    isn't on https at all (then every page is PAGE_NOT_HTTPS already) or the http:// address can't be reached."""
    import httpx
    from qc6.site_access import httpx_hook
    from qc6.workers.coverage import identity_headers
    from qcv5.crawler.safe_net import safe_transport
    base = site.get("base_url") or f"https://{site['primary_host']}/"
    if not base.lower().startswith("https://"):
        return None
    http_url = "http://" + base.split("://", 1)[1]
    try:
        async with httpx.AsyncClient(headers=identity_headers(site), timeout=15, follow_redirects=True, max_redirects=5,
                                     transport=safe_transport(allow_private),
                                     event_hooks={"request": [httpx_hook(site)]}) as c:
            r = await c.get(http_url)
    except httpx.ConnectError:                         # port 80 closed or refused: nothing answers over http
        return None                                    # (a timeout or any other error raises: no answer, Phase 3.1)
    final = str(r.url)
    if urllib.parse.urlsplit(final).scheme == "https":
        return None
    return ("HTTP_NOT_REDIRECTED", f"{http_url} answered {r.status_code} without moving to https://")
