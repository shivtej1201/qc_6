"""Log file analysis: which pages search engine bots really request, how often, and what they got back, from the
site's own server access logs (the part of a crawl audit a crawler can't see by itself).

Accepted: Apache / Nginx "combined" and "common" logs, IIS / W3C logs (with a #Fields: line), and the same gzipped
(.gz) or zipped (.zip, every file inside). Lines for other hosts' addresses, non-GET requests, files (images, scripts,
styles, fonts) and visitors that aren't bots are left out; only request counts per address are kept, not IPs.

Bots are named from the User-Agent: Googlebot (smartphone and desktop), Google's other crawlers, Bingbot, and other
well-known crawlers including AI ones. A User-Agent can be faked: with verify=True, QC looks up each Googlebot /
Bingbot IP (reverse DNS, then forward DNS must give the same IP) and drops those that aren't really Google / Microsoft.

Compared with the site's latest check:
  * crawled by bots but not in the check   (old addresses, parameters, pages missing from the sitemap)
  * in the check but never crawled by Googlebot in the log's period
  * bot requests that got an error (4xx / 5xx) or a redirect
"""
from __future__ import annotations

import gzip
import io
import ipaddress
import re
import socket
import urllib.parse
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

MAX_LINES = 50_000_000
COMBINED = re.compile(r'^(\S+) \S+ \S+ \[([^\]]+)\] "([A-Z]+) (\S+)[^"]*" (\d{3}) \S+(?: "[^"]*" "([^"]*)")?')
BOTS: List[Tuple[str, re.Pattern]] = [
    ("Googlebot smartphone", re.compile(r"Googlebot/|Googlebot\b", re.I)),     # refined below by 'Mobile'
    ("Google other", re.compile(r"Google-InspectionTool|GoogleOther|Googlebot-Image|Googlebot-Video|Googlebot-News|"
                                r"AdsBot-Google|Mediapartners-Google|Storebot-Google|Google-Extended", re.I)),
    ("Bingbot", re.compile(r"bingbot|BingPreview|msnbot", re.I)),
    ("AI crawlers", re.compile(r"GPTBot|ChatGPT-User|OAI-SearchBot|ClaudeBot|Claude-User|Claude-SearchBot|anthropic-ai|"
                               r"PerplexityBot|Perplexity-User|CCBot|Bytespider|Amazonbot|Applebot-Extended|meta-externalagent",
                               re.I)),
    ("Other search engines", re.compile(r"YandexBot|Baiduspider|DuckDuckBot|Applebot|Yeti|SeznamBot|Sogou|PetalBot", re.I)),
    ("SEO tools", re.compile(r"AhrefsBot|SemrushBot|MJ12bot|DotBot|rogerbot|Screaming Frog|SiteAuditBot|DataForSeoBot", re.I)),
]
VERIFY_DOMAINS = {"Googlebot smartphone": (".googlebot.com", ".google.com", ".googleusercontent.com"),
                  "Googlebot desktop": (".googlebot.com", ".google.com", ".googleusercontent.com"),
                  "Google other": (".googlebot.com", ".google.com", ".googleusercontent.com"),
                  "Bingbot": (".search.msn.com",)}
SEARCH_BOTS = ("Googlebot smartphone", "Googlebot desktop")
FILE_EXT = re.compile(r"\.(?:png|jpe?g|gif|webp|avif|svg|ico|css|js|mjs|map|woff2?|ttf|otf|eot|mp4|webm|mp3|pdf|zip|json|xml|txt)$",
                      re.I)


class LogError(ValueError):
    pass


def bot_of(ua: str) -> Optional[str]:
    if not ua:
        return None
    for name, rx in BOTS:
        if rx.search(ua):
            if name == "Googlebot smartphone":
                if re.search(r"Googlebot-(Image|Video|News)", ua, re.I):
                    return "Google other"
                return "Googlebot smartphone" if "Mobile" in ua else "Googlebot desktop"
            return name
    return None


def _when(s: str) -> Optional[datetime]:
    for fmt in ("%d/%b/%Y:%H:%M:%S %z", "%Y-%m-%d %H:%M:%S"):
        try:
            d = datetime.strptime(s, fmt)
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def lines_of(path: str, name: str) -> Iterator[str]:
    """Text lines from a plain, .gz or .zip upload."""
    with open(path, "rb") as f:
        head = f.read(4)
    if head[:2] == b"\x1f\x8b":
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
            yield from f
    elif head == b"PK\x03\x04":
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                if info.is_dir():
                    continue
                if info.file_size > 20 * 1024 ** 3:
                    raise LogError(f"{info.filename} is over 20 GB unpacked.")
                with z.open(info) as raw:
                    inner = gzip.GzipFile(fileobj=raw) if info.filename.endswith(".gz") else raw
                    yield from io.TextIOWrapper(inner, encoding="utf-8", errors="replace")
    else:
        with open(path, encoding="utf-8", errors="replace") as f:
            yield from f


def parse(lines: Iterable[str]) -> Iterator[Tuple[str, str, int, datetime, str, str]]:
    """(ip, target, status, when, user_agent, method) per request line, any supported format."""
    fields: Optional[List[str]] = None
    for ln in lines:
        if ln.startswith("#"):
            if ln.startswith("#Fields:"):
                fields = ln[8:].split()
            continue
        m = COMBINED.match(ln)
        if m:
            when = _when(m.group(2))
            if when:
                yield m.group(1), m.group(4), int(m.group(5)), when, m.group(6) or "", m.group(3)
            continue
        if fields:                                     # W3C / IIS: space separated, '+' for spaces in the UA
            parts = ln.rstrip("\n").split(" ")
            if len(parts) != len(fields):
                continue
            row = dict(zip(fields, parts))
            try:
                when = _when(f"{row['date']} {row['time']}")
                target = row.get("cs-uri-stem", "/")
                q = row.get("cs-uri-query", "-")
                if q and q != "-":
                    target += "?" + q
                yield (row.get("c-ip", ""), target, int(row.get("sc-status", "0")), when,
                       urllib.parse.unquote_plus(row.get("cs(User-Agent)", "")), row.get("cs-method", "GET"))
            except (KeyError, ValueError, TypeError):
                continue


def _verify(ip: str, bot: str) -> bool:
    try:
        ipaddress.ip_address(ip)
        host = socket.gethostbyaddr(ip)[0].lower()
        if not host.endswith(VERIFY_DOMAINS[bot]):
            return False
        return ip in {a[4][0] for a in socket.getaddrinfo(host, None)}
    except (OSError, ValueError, KeyError):
        return False


def analyse(files: List[Tuple[str, str]], site: Dict[str, Any], verify: bool = False,
            resolver=None) -> Dict[str, Any]:
    """Read the uploads and count bot requests per (address, bot). Returns the summary and the per-address rows."""
    from qc6.site_access import is_site_host
    base = (site.get("base_url") or f"https://{site['primary_host']}").rstrip("/")
    primary = site["primary_host"]
    # counted per (address, bot, ip) first, so requests from fake Googlebots can be dropped after the DNS check
    agg: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    total = parsed = files_skipped = 0
    for path, name in files:
        for ip, target, status, when, ua, method in parse(lines_of(path, name)):
            total += 1
            if total > MAX_LINES:
                raise LogError(f"Over {MAX_LINES:,} lines: split the log and upload part of it.")
            parsed += 1
            bot = bot_of(ua)
            if not bot or method not in ("GET", "HEAD"):
                continue
            if target.startswith(("http://", "https://")):
                if not is_site_host(urllib.parse.urlsplit(target).hostname or "", primary):
                    continue
                url = target
            elif target.startswith("/"):
                url = base + target
            else:
                continue
            if FILE_EXT.search(urllib.parse.urlsplit(url).path):
                files_skipped += 1
                continue
            key = (url, bot, ip if verify and bot in VERIFY_DOMAINS else "")
            c = agg.get(key)
            if c is None:
                c = agg[key] = {"hits": 0, "last_at": when, "statuses": Counter(), "last_status": status, "days": Counter()}
            c["hits"] += 1
            c["statuses"][str(status)] += 1
            c["days"][when.date().isoformat()] += 1
            if when >= c["last_at"]:
                c["last_at"], c["last_status"] = when, status
    if total and not parsed:
        raise LogError("No line looks like an Apache / Nginx (combined) or IIS / W3C access log.")
    unverified = 0
    if verify:                                         # drop requests from IPs that only pretend to be Google / Bing
        check = resolver or _verify
        pairs = sorted({(ip, bot) for (_, bot, ip) in agg if ip})
        with ThreadPoolExecutor(16) as ex:
            ok = dict(zip(pairs, ex.map(lambda p: check(*p), pairs)))
        for key in [k for k in agg if k[2] and not ok.get((k[2], k[1]))]:
            unverified += agg.pop(key)["hits"]
    counts: Dict[Tuple[str, str], Dict[str, Any]] = {}
    by_day: Dict[str, Counter] = defaultdict(Counter)
    status_by_bot: Dict[str, Counter] = defaultdict(Counter)
    first = last = None
    for (url, bot, _ip), c in agg.items():
        m = counts.get((url, bot))
        if m is None:
            m = counts[(url, bot)] = {"hits": 0, "last_at": c["last_at"], "statuses": Counter(), "last_status": c["last_status"]}
        m["hits"] += c["hits"]
        m["statuses"].update(c["statuses"])
        if c["last_at"] >= m["last_at"]:
            m["last_at"], m["last_status"] = c["last_at"], c["last_status"]
        for d, n in c["days"].items():
            by_day[d][bot] += n
        status_by_bot[bot].update(c["statuses"])
        first = c["last_at"] if first is None or c["last_at"] < first else first
        last = c["last_at"] if last is None or c["last_at"] > last else last
    bots = Counter()
    for (url, bot), c in counts.items():
        bots[bot] += c["hits"]
    days = sorted(by_day)
    summary = {"lines": total, "bot_requests": sum(bots.values()), "files_skipped": files_skipped,
               "first_day": days[0] if days else None, "last_day": days[-1] if days else None,
               "bots": dict(bots.most_common()), "statuses": {b: dict(s) for b, s in status_by_bot.items()},
               "by_day": {d: dict(by_day[d]) for d in days[-120:]}, "verified": verify, "unverified_dropped": unverified,
               "addresses": len({u for u, _ in counts})}
    rows = [(u, b, c["hits"], c["last_at"], dict(c["statuses"]), c["last_status"]) for (u, b), c in counts.items()]
    return {"summary": summary, "rows": rows}
