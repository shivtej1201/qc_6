"""Page weight: how many bytes each page makes a visitor download, by type, and the heaviest files.

Sources (nothing is fetched twice):
  HTML        the size of the page's HTML, recorded in the crawl's parse step
  images      sizes from the crawl's own image checks (Content-Length)
  CSS / JS /  files the pages load are kept out of the URL report (exclusion ledger), so they are measured here, after
  fonts       the crawl: each distinct file once, HEAD first and a GET only when the size isn't given. Honest
              User-Agent, robots.txt respected, private addresses refused, at most MAX_ASSETS files (the ones used on
              most pages first), a few at a time per host, the site's Crawl-delay kept on its own hosts.
Sizes are transfer sizes (what goes over the network, compressed when the server compresses).

Rules (site settings `page_weight`: {"max_kb": 3000, "js_max_kb": 1000, "check": true, "measure_assets": true}):
  PAGE_WEIGHT_HEAVY       a page's total is over max_kb                                  (template, medium)
  PAGE_JS_HEAVY           its JavaScript is over js_max_kb                                (template, medium)
  HEAVY_ASSET             one file over its size budget: JS 500 KB, CSS 200 KB, font 200 KB, image 1 MB (subject, low)
  ASSET_NOT_COMPRESSED    a CSS / JS file over 10 KB sent without gzip / br / zstd         (subject, medium)
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import time
import urllib.parse
from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Optional, Tuple

MAX_ASSETS = 3000
PER_HOST = 4
TOTAL_CONCURRENCY = 12
GET_CAP = 15 * 1024 * 1024
BUDGET = {"js": 500 * 1024, "css": 200 * 1024, "font": 200 * 1024, "image": 1024 * 1024}
COMPRESS_MIN = 10 * 1024
DEFAULTS = {"max_kb": 3000, "js_max_kb": 1000, "check": True, "measure_assets": True}
_FONT_EXT = (".woff2", ".woff", ".ttf", ".otf", ".eot")


def cfg(site: Dict[str, Any]) -> Dict[str, Any]:
    return {**DEFAULTS, **(((site.get("settings") or {}).get("page_weight")) or {})}


def _kind(url_type: str, reason: str, url: str) -> Optional[str]:
    path = urllib.parse.urlsplit(url).path.lower()
    if path.endswith(_FONT_EXT) or reason == "Font":
        return "font"
    if url_type == "SCRIPT" or reason == "JS" or path.endswith((".js", ".mjs")):
        return "js"
    if url_type == "STYLESHEET" or (reason == "CSS" and url_type != "CSS_RESOURCE") or path.endswith(".css"):
        return "css"
    return None


def collect(db_path: str, job: str) -> Tuple[Dict[str, List[Tuple[str, str]]], Dict[str, Dict[str, Any]]]:
    """page -> [(url, kind)] for CSS / JS / fonts / images, and the image sizes the crawl already knows."""
    from qc6.sqlite_ro import ro_uri
    per_page: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
    images: Dict[str, Dict[str, Any]] = {}
    c = sqlite3.connect(ro_uri(db_path), uri=True, timeout=10)
    try:
        have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        seen = set()

        def add(page: str, url: str, kind: Optional[str]) -> None:
            if kind and url.startswith(("http://", "https://")) and (page, url) not in seen:
                seen.add((page, url))
                per_page[page].append((url, kind))
        if "on_page_excluded_urls" in have:
            for page, url, ut, reason in c.execute("""SELECT source_page_url, normalized_url, url_type, reason
                                                      FROM on_page_excluded_urls WHERE job_id = ? AND kind = 'url'""", (job,)):
                add(page, url, _kind(ut, reason, url))
        if "on_page_link_relationships" in have:
            for page, url, ut in c.execute("""SELECT source_page_url, normalized_found_url, found_url_type FROM on_page_link_relationships
                                              WHERE job_id = ? AND found_url_type IN ('SCRIPT', 'STYLESHEET', 'LINK_RESOURCE')""", (job,)):
                add(page, url, _kind(ut, "", url))
        if "on_page_image_relationships" in have:
            q = """SELECT r.source_page_url, r.normalized_image_url, c.content_length, c.http_status
                     FROM on_page_image_relationships r LEFT JOIN on_page_image_validation_cache c
                       ON c.job_id = r.job_id AND c.normalized_url = r.normalized_image_url
                    WHERE r.job_id = ?""" if "on_page_image_validation_cache" in have else \
                """SELECT source_page_url, normalized_image_url, NULL, NULL FROM on_page_image_relationships WHERE job_id = ?"""
            for page, url, n, st in c.execute(q, (job,)):
                add(page, url, "image")
                images[url] = {"bytes": n, "status": st}
    finally:
        c.close()
    return dict(per_page), images


async def measure(urls: Iterable[str], site: Dict[str, Any], crawl_delay: float = 0.0,
                  limit: int = MAX_ASSETS, timeout: float = 20.0,
                  url_kind: Optional[Dict[str, str]] = None) -> Dict[str, Dict[str, Any]]:
    """url -> {"bytes", "encoding", "status", "type", "why"}: HEAD first, GET (bytes counted, not kept) when needed."""
    import httpx
    from qcv5.crawler.on_page_audit_engine import RobotsCache
    from qcv5.crawler.url_normalizer import URLNormalizer
    from qc6.settings import settings
    from qc6.site_access import httpx_hook, is_site_host
    from qc6.workers.coverage import identity_headers
    urls = list(dict.fromkeys(urls))[:limit]
    url_kind = url_kind or {}
    out: Dict[str, Dict[str, Any]] = {}
    primary = site.get("primary_host") or ""
    robots = RobotsCache(allow_local=settings.allow_private_targets)
    gate = asyncio.Semaphore(TOTAL_CONCURRENCY)
    hosts: Dict[str, asyncio.Semaphore] = {}
    last: Dict[str, float] = {}
    headers = {**identity_headers(site), "Accept-Encoding": "gzip, deflate, br, zstd"}

    async def one(client, url: str) -> None:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if not URLNormalizer.is_safe_url(url, allow_local=settings.allow_private_targets):
            out[url] = {"bytes": None, "why": "address not allowed"}
            return
        async with gate, hosts.setdefault(host, asyncio.Semaphore(1 if crawl_delay and is_site_host(host, primary) else PER_HOST)):
            ok, why = await robots.check(client, url)
            if not ok:
                out[url] = {"bytes": None, "why": f"robots.txt: {why}"}
                return
            if crawl_delay and is_site_host(host, primary):
                wait = last.get(host, 0) + crawl_delay - time.monotonic()
                if wait > 0:
                    await asyncio.sleep(wait)
                last[host] = time.monotonic()
            try:
                r = await client.head(url, follow_redirects=True)
                enc = r.headers.get("content-encoding", "")
                n = r.headers.get("content-length")
                rec = {"status": r.status_code, "encoding": enc, "type": r.headers.get("content-type", "")}
                text_like = url_kind.get(url) in ("js", "css")
                if r.status_code < 400 and n and n.isdigit() and not (text_like and not enc and int(n) > COMPRESS_MIN):
                    out[url] = {**rec, "bytes": int(n)}
                    return                                            # else: GET to see what really goes over the wire
                async with client.stream("GET", url, follow_redirects=True) as g:
                    got = 0
                    async for chunk in g.aiter_raw():                     # raw: the bytes on the wire
                        got += len(chunk)
                        if got > GET_CAP:
                            break
                    out[url] = {"status": g.status_code, "encoding": g.headers.get("content-encoding", ""),
                                "type": g.headers.get("content-type", ""), "bytes": got if g.status_code < 400 else None}
            except httpx.HTTPError as e:
                out[url] = {"bytes": None, "why": type(e).__name__}

    async with httpx.AsyncClient(headers=headers, timeout=timeout, event_hooks={"request": [httpx_hook(site)]},
                                 limits=httpx.Limits(max_connections=TOTAL_CONCURRENCY)) as client:
        await asyncio.gather(*(one(client, u) for u in urls))
    return out


def analyse(per_page: Dict[str, List[Tuple[str, str]]], images: Dict[str, Dict[str, Any]], assets: Dict[str, Dict[str, Any]],
            html_bytes: Dict[str, int], primary: str) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """(per-page weights, per-file facts)."""
    from qc6.site_access import is_site_host
    uses: Counter = Counter()
    kinds: Dict[str, str] = {}
    for page, items in per_page.items():
        for u, k in items:
            uses[u] += 1
            kinds[u] = k
    files: Dict[str, Dict[str, Any]] = {}
    for u, k in kinds.items():
        a = images.get(u, {}) if k == "image" else assets.get(u, {})
        files[u] = {"kind": k, "bytes": a.get("bytes"), "encoding": a.get("encoding", ""), "status": a.get("status"),
                    "why": a.get("why", "" if k != "image" or a.get("bytes") is not None else "size not given by the server"),
                    "pages": uses[u], "third_party": not is_site_host(urllib.parse.urlsplit(u).hostname or "", primary)}
    pages: Dict[str, Dict[str, Any]] = {}
    for page in set(per_page) | set(html_bytes):
        w = {"html": int(html_bytes.get(page) or 0), "image": 0, "js": 0, "css": 0, "font": 0}
        third, unknown, heavy = 0, 0, []
        for u, k in per_page.get(page, []):
            n = files[u]["bytes"]
            if n is None:
                unknown += 1
                continue
            w[k] += n
            if files[u]["third_party"]:
                third += n
            heavy.append((n, k, u))
        heavy.sort(reverse=True)
        pages[page] = {**w, "total": sum(w.values()), "requests": 1 + len(per_page.get(page, [])), "third_party": third,
                       "unknown": unknown, "heaviest": [{"url": u, "kind": k, "bytes": n} for n, k, u in heavy[:5]]}
    return pages, files


def mb(n: int) -> str:
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{max(1, round(n / 1024))} KB"


def findings(pages: Dict[str, Dict[str, Any]], files: Dict[str, Dict[str, Any]], conf: Dict[str, Any],
             ok_pages: Optional[set] = None) -> List[Tuple[str, str, str, Dict[str, Any]]]:
    """(page, rule, subject, fields)."""
    out: List[Tuple[str, str, str, Dict[str, Any]]] = []
    max_b, js_b = int(conf["max_kb"]) * 1024, int(conf["js_max_kb"]) * 1024
    first_page: Dict[str, str] = {}
    for page, w in pages.items():
        if ok_pages is not None and page not in ok_pages:
            continue
        for u, _k in [(h["url"], h["kind"]) for h in w["heaviest"]]:
            first_page.setdefault(u, page)
        if w["total"] > max_b:
            parts = ", ".join(f"{k} {mb(w[k])}" for k in ("image", "js", "css", "font", "html") if w[k])
            out.append((page, "PAGE_WEIGHT_HEAVY", "", {"value": f"{mb(w['total'])} ({parts})"}))
        if w["js"] > js_b:
            out.append((page, "PAGE_JS_HEAVY", "", {"value": mb(w["js"])}))
    for u, f in files.items():
        n = f["bytes"]
        if n is None:
            continue
        page = first_page.get(u)
        if page is None:
            continue
        if n > BUDGET[f["kind"]]:
            out.append((page, "HEAVY_ASSET", u, {"value": f"{f['kind'].upper() if f['kind'] in ('js', 'css') else f['kind']} {mb(n)}"}))
        if f["kind"] in ("js", "css") and n > COMPRESS_MIN and not f["encoding"] and (f["status"] or 200) < 400:
            out.append((page, "ASSET_NOT_COMPRESSED", u, {"value": mb(n)}))
    return out


def store(db_path: str, job: str, pages: Dict[str, Dict[str, Any]], files: Dict[str, Dict[str, Any]]) -> None:
    c = sqlite3.connect(db_path, timeout=30)
    try:
        c.executescript("""
            CREATE TABLE IF NOT EXISTS qc_page_weight (job_id TEXT, page_url TEXT, total_bytes INTEGER, html_bytes INTEGER,
                image_bytes INTEGER, js_bytes INTEGER, css_bytes INTEGER, font_bytes INTEGER, third_party_bytes INTEGER,
                requests INTEGER, unknown_size INTEGER, heaviest TEXT, PRIMARY KEY (job_id, page_url));
            CREATE TABLE IF NOT EXISTS qc_assets (job_id TEXT, url TEXT, kind TEXT, bytes INTEGER, encoding TEXT, status INTEGER,
                pages INTEGER, third_party INTEGER, note TEXT, PRIMARY KEY (job_id, url));""")
        c.executemany("INSERT OR REPLACE INTO qc_page_weight VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                      [(job, p, w["total"], w["html"], w["image"], w["js"], w["css"], w["font"], w["third_party"], w["requests"],
                        w["unknown"], json.dumps(w["heaviest"])) for p, w in pages.items()])
        c.executemany("INSERT OR REPLACE INTO qc_assets VALUES (?,?,?,?,?,?,?,?,?)",
                      [(job, u, f["kind"], f["bytes"], f["encoding"], f["status"], f["pages"], int(f["third_party"]), f["why"])
                       for u, f in files.items()])
        c.commit()
    finally:
        c.close()


async def run(db_path: str, job: str, site: Dict[str, Any], html_bytes: Dict[str, int], crawl_delay: float = 0.0) -> Dict[str, Any]:
    """Collect, measure, analyse and store. Returns {"pages", "files", "measured", "seconds"}."""
    t0 = time.perf_counter()
    conf = cfg(site)
    per_page, images = await asyncio.to_thread(collect, db_path, job)
    uses = Counter(u for items in per_page.values() for u, k in items if k != "image")
    kinds = {u: k for items in per_page.values() for u, k in items}
    assets = await measure([u for u, _ in uses.most_common()], site, crawl_delay, url_kind=kinds) \
        if conf["measure_assets"] and uses else {}
    pages, files = analyse(per_page, images, assets, html_bytes, site.get("primary_host") or "")
    await asyncio.to_thread(store, db_path, job, pages, files)
    return {"pages": pages, "files": files, "measured": sum(1 for a in assets.values() if a.get("bytes") is not None),
            "assets": len(uses), "seconds": round(time.perf_counter() - t0, 1), "conf": conf}
