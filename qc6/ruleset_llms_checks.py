"""SEO / GEO / AEO ruleset backlog: the site's /llms.txt (GEO-026, "check llms.txt accuracy"). New rules, not scored
(D4). Approved: one extra request per whole-site check.

The request is made once, after the crawl, like one more page of the check: robots.txt decides first (the check's own
robots policy and user agent), it takes a slot on the check's request pacing (so Crawl-delay and a host cooldown
apply), it goes through the SSRF-safe client (qcv5 safe_net: every address checked and pinned), redirects are followed
only on the same site (at most 3), and at most 512 KB is read. A spot check, a URL list or a paused check makes none.

llms.txt is an optional community proposal (llmstxt.org): a site without one gets no finding, and an address that
answers with an HTML page (a site that serves its home page for every address) is taken as no llms.txt.

  LLMS_TXT_LINK_BROKEN   links in llms.txt to this site's pages that the check found broken (4xx / 5xx), redirected
                         or noindex. Links are not fetched again: only links to pages the check fetched are judged;
                         the others are listed as not checked, and then a fix is never verified.
  LLMS_TXT_INVALID       the file has no H1 title, the only part the proposal requires
"""
from __future__ import annotations

import re
import urllib.parse
from typing import Any, Dict, Iterable, List, Optional, Tuple

RULES = ("LLMS_TXT_LINK_BROKEN", "LLMS_TXT_INVALID")
MAX_BYTES = 512_000
MAX_LINKS = 500
MAX_REDIRECTS = 3
EXAMPLES = 5
TIMEOUT_S = 15.0
# outcomes: ok (a text file was read), absent (404 / 410, or an HTML page), and the inconclusive ones
JUDGED = ("ok", "absent")
_LINK = re.compile(r"\[([^\]]{0,300})\]\(\s*<?([^)\s>]{1,2000})>?(?:\s+\"[^\"]*\")?\s*\)")


def parse(text: str, base: str) -> Dict[str, Any]:
    """The parts of an llms.txt the rules use: its H1, and its markdown links as absolute addresses (at most MAX_LINKS)."""
    h1 = None
    links: List[str] = []
    seen = set()
    for line in text.splitlines():
        s = line.strip()
        if h1 is None and s.startswith("# ") and s[2:].strip():
            h1 = s[2:].strip()[:300]
        for _label, href in _LINK.findall(line):
            u = urllib.parse.urljoin(base, href.strip())
            u = u.split("#", 1)[0]
            if urllib.parse.urlsplit(u).scheme in ("http", "https") and u not in seen and len(links) < MAX_LINKS:
                seen.add(u)
                links.append(u)
    return {"h1": h1, "links": links}


def _looks_html(body: bytes, ctype: str) -> bool:
    head = body[:512].lstrip().lower()
    return "html" in ctype or head.startswith((b"<!doctype", b"<html"))


async def fetch(eng, site: Dict[str, Any]) -> Dict[str, Any]:
    """The check's one request for /llms.txt: {url, outcome, status, requests, bytes, h1, links, why}."""
    from qcv5.crawler.safe_net import safe_client
    import httpx
    p = urllib.parse.urlsplit(site.get("base_url") or f"https://{site['primary_host']}/")
    origin = f"{p.scheme}://{p.netloc}"
    url = origin + "/llms.txt"
    rec: Dict[str, Any] = {"url": url, "outcome": "error", "status": None, "requests": 0, "bytes": 0, "why": ""}
    hook = getattr(eng, "site_request_hook", None)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
               "Accept": "text/plain, text/markdown;q=0.9, */*;q=0.1", **(getattr(eng, "extra_headers", None) or {})}
    try:
        async with safe_client(allow_local=bool(getattr(eng, "allow_local", False)), timeout=httpx.Timeout(TIMEOUT_S),
                               follow_redirects=False, headers=headers,
                               event_hooks={"request": [hook]} if hook else None) as client:
            current = url
            for _hop in range(MAX_REDIRECTS + 1):
                ok, why = await eng.robots.check(client, current)
                if not ok:
                    rec.update(outcome="robots_blocked", why=why[:300])
                    return rec
                await eng._acquire_primary_pace()
                rec["requests"] += 1
                async with client.stream("GET", current) as resp:
                    status = resp.status_code
                    loc = resp.headers.get("location")
                    ctype = (resp.headers.get("content-type") or "").lower()
                    body = bytearray()
                    if status < 300 or status >= 400:
                        async for chunk in resp.aiter_bytes():
                            body.extend(chunk)
                            if len(body) > MAX_BYTES:
                                del body[MAX_BYTES:]
                                break
                rec["status"] = status
                if status in (301, 302, 303, 307, 308) and loc:
                    nxt = urllib.parse.urljoin(current, loc)
                    q = urllib.parse.urlsplit(nxt)
                    if f"{q.scheme}://{q.netloc}".lower() != origin.lower():
                        rec.update(outcome="redirected_elsewhere", why=nxt[:300])
                        return rec
                    current = nxt
                    continue
                break
            else:
                rec.update(outcome="error", why=f"more than {MAX_REDIRECTS} redirects")
                return rec
    except Exception as e:                             # noqa: BLE001  blocked address, timeout, refused: inconclusive
        rec.update(outcome="error", why=f"{type(e).__name__}: {str(e)[:200]}")
        return rec
    rec["bytes"] = len(body)
    if status in (404, 410):
        rec["outcome"] = "absent"
    elif 200 <= status < 300:
        if _looks_html(bytes(body), ctype):
            rec.update(outcome="absent", why="the address answers with an HTML page")
        else:
            rec.update(outcome="ok", **parse(bytes(body).decode("utf-8", errors="replace"), current))
    else:
        rec.update(outcome="error", why=f"HTTP {status}")
    return rec


def _same_site(u: str, hosts: Iterable[str]) -> bool:
    h = (urllib.parse.urlsplit(u).hostname or "").lower()
    return h in hosts


def _variants(u: str) -> Tuple[str, ...]:
    return (u, u[:-1]) if u.endswith("/") and urllib.parse.urlsplit(u).path not in ("", "/") else (u, u + "/")


def judge(rec: Optional[Dict[str, Any]], pages: Dict[str, Dict[str, Any]], hosts: Iterable[str]
          ) -> Tuple[Dict[str, set], List[Tuple[str, str, Dict[str, Any]]]]:
    """(rule -> llms.txt addresses judged, [(rule, value, evidence)]). pages: url -> {http_status, final_url, noindex}
    for the pages this check fetched; hosts: the site's own hosts."""
    if not rec or rec.get("outcome") not in JUDGED:
        return {r: set() for r in RULES}, []
    url = rec["url"]
    if rec["outcome"] == "absent":
        return {r: {url} for r in RULES}, []
    hosts = {h.lower() for h in hosts}
    out: List[Tuple[str, str, Dict[str, Any]]] = []
    judged = {r: {url} for r in RULES}
    if not rec.get("h1"):
        v = "the file has no H1 title (a line starting with '# '), the only part llms.txt requires"
        out.append(("LLMS_TXT_INVALID", v, {"component": "llms.txt", "detail": v, "llms_txt": url}))
    own = [u for u in rec.get("links") or [] if _same_site(u, hosts)]
    bad: List[str] = []
    unchecked: List[str] = []
    for u in own:
        p = next((pages[k] for k in _variants(u) if k in pages), None)
        if p is None:
            unchecked.append(u)
            continue
        st = p.get("http_status")
        fin = p.get("final_url") or ""
        if st is None:
            unchecked.append(u)
        elif st >= 400:
            bad.append(f"{u} (HTTP {st})")
        elif 300 <= st < 400 or (fin and fin not in _variants(u)):
            bad.append(f"{u} (redirects to {fin[:200] or 'another address'})")
        elif p.get("noindex"):
            bad.append(f"{u} (noindex)")
    if bad:
        v = f"{len(bad):,} of {len(own):,} links to this site's pages don't lead to an indexable page: {bad[0]}"
        out.append(("LLMS_TXT_LINK_BROKEN", v[:300], {"component": "llms.txt", "detail": v[:300], "llms_txt": url,
                                                      "examples": bad[:EXAMPLES], "links": len(own),
                                                      "not_checked": len(unchecked),
                                                      "not_checked_examples": unchecked[:EXAMPLES]}))
    elif unchecked:
        judged["LLMS_TXT_LINK_BROKEN"] = set()          # a link the check didn't fetch could still be broken
    return judged, out
