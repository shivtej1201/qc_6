"""Checks of the site's own robots.txt (the copy the crawl already fetched; nothing is downloaded twice).

ROBOTS_TXT_UNAVAILABLE    5xx or unreachable: Google stops crawling the whole site while it can't read robots.txt
ROBOTS_TXT_SYNTAX         lines it can't understand: unknown directive, no ':' , a rule before any User-agent
ROBOTS_TXT_TOO_BIG        over 500 KiB: Google ignores everything after the first 500 KiB
ROBOTS_TXT_BLOCKS_SITE    'Disallow: /' for every crawler (User-agent: *) with no Allow to open it again
ROBOTS_TXT_BLOCKS_ASSETS  CSS or JavaScript the pages use is disallowed: Google can't render the pages as visitors see them
ROBOTS_TXT_SITEMAP        a Sitemap line that isn't an absolute http(s) URL, or none at all (recommended)
A 404 robots.txt is fine (everything allowed) and is not reported.
"""
from __future__ import annotations

import re
import urllib.parse
from typing import Any, Dict, Iterable, List, Tuple

from qcv5.crawler.robots_rules import Robots

KNOWN = {"user-agent", "allow", "disallow", "sitemap", "crawl-delay", "host", "clean-param", "request-rate",
         "visit-time", "noindex", "content-signal"}
MAX_BYTES = 500 * 1024


def lint(raw: Dict[str, Any], asset_urls: Iterable[str] = ()) -> List[Tuple[str, str, Dict[str, Any]]]:
    """raw: {"url", "status", "text", "bytes", "error"} from the crawl's robots cache. asset_urls: CSS / JS the
    crawled pages load (same host). Returns (rule, subject, fields)."""
    out: List[Tuple[str, str, Dict[str, Any]]] = []
    if not raw:
        return out
    status, text, url = raw.get("status"), raw.get("text") or "", raw.get("url") or ""
    if status is None or (isinstance(status, int) and status >= 500):
        why = f"answered {status}" if status else f"could not be fetched ({raw.get('error') or 'no answer'})"
        return [("ROBOTS_TXT_UNAVAILABLE", "", {"value": why, "url": url})]
    if status != 200:
        return out                                          # 4xx: no rules, everything allowed (RFC 9309)
    if (raw.get("bytes") or 0) > MAX_BYTES:
        out.append(("ROBOTS_TXT_TOO_BIG", "", {"value": f"{raw['bytes'] // 1024} KiB", "url": url}))
    bad: List[str] = []
    sitemaps: List[str] = []
    seen_agent = False
    for i, line in enumerate(text.splitlines(), 1):
        body = line.split("#", 1)[0].strip()
        if not body:
            continue
        if ":" not in body:
            bad.append(f"line {i}: no ':' in {body[:60]!r}")
            continue
        key, val = (x.strip() for x in body.split(":", 1))
        k = key.lower()
        if k not in KNOWN:
            bad.append(f"line {i}: unknown directive {key[:40]!r}")
        elif k == "user-agent":
            seen_agent = True
            if not val:
                bad.append(f"line {i}: empty User-agent")
        elif k in ("allow", "disallow") and not seen_agent:
            bad.append(f"line {i}: {key} before any User-agent (ignored by crawlers)")
        elif k in ("allow", "disallow") and val and not val.startswith(("/", "*")):
            bad.append(f"line {i}: {key} path should start with '/' ({val[:60]!r})")
        elif k == "crawl-delay" and not re.fullmatch(r"\d+(\.\d+)?", val):
            bad.append(f"line {i}: Crawl-delay is not a number ({val[:30]!r})")
        elif k == "sitemap":
            sitemaps.append(val)
    if bad:
        out.append(("ROBOTS_TXT_SYNTAX", "", {"value": f"{len(bad)} line(s): " + "; ".join(bad[:5]), "url": url,
                                               "lines": bad[:50]}))
    for sm in sitemaps:
        p = urllib.parse.urlsplit(sm)
        if p.scheme not in ("http", "https") or not p.netloc:
            out.append(("ROBOTS_TXT_SITEMAP", sm[:200], {"value": f"Sitemap {sm[:120]!r} is not a full URL (https://...)", "url": url}))
    if not sitemaps:
        out.append(("ROBOTS_TXT_SITEMAP", "none", {"value": "no Sitemap line (recommended, so every crawler finds the sitemap)",
                                                   "url": url}))
    rb = Robots(text)
    origin = urllib.parse.urlunsplit(urllib.parse.urlsplit(url)[:2] + ("", "", ""))
    star = rb.groups.get("*")
    if star is not None and not rb.check(origin + "/", "*")[0] and not rb.check(origin + "/index.html", "*")[0]:
        out.append(("ROBOTS_TXT_BLOCKS_SITE", "", {"value": rb.check(origin + "/", "*")[1], "url": url}))
    blocked: List[Tuple[str, str]] = []
    for a in asset_urls:
        for agent in ("Googlebot", "*"):
            ok, rule = rb.check(a, agent)
            if not ok:
                blocked.append((a, rule))
                break
        if len(blocked) >= 20:
            break
    if blocked:
        out.append(("ROBOTS_TXT_BLOCKS_ASSETS", "", {"value": f"{blocked[0][0]} ({blocked[0][1]})" +
                                                     (f" and {len(blocked) - 1} more" if len(blocked) > 1 else ""),
                                                     "url": url, "examples": [b[0] for b in blocked[:10]]}))
    return out
