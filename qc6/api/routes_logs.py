"""Log file analysis: upload server logs, parse them, and show who crawled what.

Moved out of qc6/api/app.py (B6) with no change to the code. qc6/api/app.py imports this module at the
place the code used to be, so every route is registered in the same order, and re-exports its names.
"""
from __future__ import annotations

from fastapi import Depends
from fastapi import HTTPException
from fastapi import Query
from fastapi import Request
from fastapi.responses import FileResponse
from fastapi.responses import Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from pydantic import Field
from qc6 import repo
from qc6 import services
from qc6 import sheet_safe
from qc6 import timezones
from qc6.db.pool import get_pool
from qc6.settings import settings
from typing import Any
from typing import Dict
from typing import List
from typing import Optional
from typing import Tuple
import asyncio
import httpx
import json
import os
import re
import urllib.parse
import zipfile

from qc6.api.app import (  # noqa: E402  (app.py imports this module part-way, once these exist)
    _inspect_gate,
    _inventory_run,
    _save_uploads,
    app,
    can_edit,
    current_member,
    problem,
    site_for,
)


# ------------------------------------------------------------------ log file analysis
LOG_VIEWS = ("all", "not_in_check", "not_crawled", "errors", "redirects")


async def _log_analysis(site_id: int, aid: int, pool) -> Dict[str, Any]:
    row = await repo.get_log_analyses_for_log_analysis(pool, aid, site_id)
    if row is None:
        raise problem(404, "No such log analysis")
    return dict(row)


@app.post("/api/v2/sites/{site_id}/logs", status_code=201)
async def upload_logs(site_id: int, request: Request, me=Depends(current_member)):
    """Upload server access logs (Apache / Nginx combined, IIS / W3C; plain, .gz or .zip). Counts what search engine
    bots requested and compares it with the site's latest check. Only the counts are kept, not the log."""
    from qc6 import log_files
    can_edit(me)
    site = await site_for(site_id, me)
    saved = await _save_uploads(request)
    form = await request.form()
    verify = str(form.get("verify") or "").lower() in ("1", "true", "on", "yes")
    pool = await get_pool()
    try:
        try:
            got = await asyncio.to_thread(log_files.analyse, saved, site, verify)
        except log_files.LogError as e:
            raise problem(400, "That log can't be read", str(e))
        except (zipfile.BadZipFile, OSError, EOFError) as e:
            raise problem(400, "That log can't be read", f"The file is damaged or not a log ({type(e).__name__}).")
    finally:
        for p_, _ in saved:
            if os.path.exists(p_):
                os.unlink(p_)
    if not got["rows"]:
        raise problem(400, "No search engine bot requests in that log",
                      f"QC read {got['summary']['lines']:,} lines and found no requests from known bots to {site['primary_host']}.")
    try:
        rid = await _inventory_run(site_id, None, pool)
    except HTTPException:
        rid = None
    async with pool.acquire() as conn:
        async with conn.transaction():
            aid = await repo.insert_log_analyses_for_upload_logs(conn, site_id, rid, [n for _, n in saved], got["summary"], me["id"])
            rows = got["rows"]
            for i in range(0, len(rows), 5000):
                part = rows[i:i + 5000]
                await repo.insert_log_urls_for_upload_logs(conn, aid, [r[0] for r in part], [r[1] for r in part], [r[2] for r in part], [r[3] for r in part], [json.dumps(r[4]) for r in part], [r[5] for r in part])
    await services.log(pool, me["workspace_id"], me["id"], "logs.upload", f"site:{site_id}",
                       {"files": len(saved), "bot_requests": got["summary"]["bot_requests"]})
    return await log_summary(site_id, aid, me)


@app.get("/api/v2/sites/{site_id}/logs")
async def list_logs(site_id: int, me=Depends(current_member)):
    await site_for(site_id, me)
    pool = await get_pool()
    rows = await repo.list_log_analyses_for_list_logs(pool, site_id)
    return {"analyses": [dict(r) for r in rows]}


@app.get("/api/v2/sites/{site_id}/logs/{aid}")
async def log_summary(site_id: int, aid: int, me=Depends(current_member)):
    """An analysis: bots, statuses, requests per day, and how the log compares with the check."""
    await site_for(site_id, me)
    pool = await get_pool()
    a = await _log_analysis(site_id, aid, pool)
    rid = a["run_id"]
    cmp = {"run_id": rid}
    if rid:
        from qc6.log_files import SEARCH_BOTS
        bots = list(SEARCH_BOTS)
        cmp.update(dict(await repo.get_log_urls_for_log_summary(pool, aid, rid, bots)))
    cmp["errors"] = await repo.count_log_urls_for_log_summary(pool, aid)
    cmp["redirects"] = await repo.count_redirected_log_urls(pool, aid)
    return {**{k: a[k] for k in ("id", "run_id", "file_names", "summary", "created_at")}, "compare": cmp}


async def _log_rows(site_id: int, aid: int, view: str, bot: Optional[str], limit: int, offset: int, pool):
    a = await _log_analysis(site_id, aid, pool)
    rid = a["run_id"] or 0
    if view == "not_crawled":
        from qc6.log_files import SEARCH_BOTS
        rows = await repo.list_pages_for_log_rows(pool, rid, aid, list(SEARCH_BOTS), limit, offset)
        total = await repo.count_pages_for_log_rows(pool, rid, aid, list(SEARCH_BOTS))
        return total, [dict(r) for r in rows]
    rows = await repo.list_log_urls(pool, aid, rid, bot, view, limit, offset)
    total = await repo.count_log_urls(pool, aid, rid, bot, view)
    return total, [dict(r) for r in rows]


@app.get("/api/v2/sites/{site_id}/logs/{aid}/urls")
async def log_urls(site_id: int, aid: int, view: str = "all", bot: Optional[str] = None,
                   limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0), me=Depends(current_member)):
    if view not in LOG_VIEWS:
        raise problem(400, "Unknown view", ", ".join(LOG_VIEWS))
    await site_for(site_id, me)
    pool = await get_pool()
    total, rows = await _log_rows(site_id, aid, view, bot or None, limit, offset, pool)
    return {"total": total, "rows": rows}


@app.get("/api/v2/sites/{site_id}/logs/{aid}/urls.csv")
async def log_urls_csv(site_id: int, aid: int, view: str = "all", bot: Optional[str] = None, me=Depends(current_member)):
    if view not in LOG_VIEWS:
        raise problem(400, "Unknown view", ", ".join(LOG_VIEWS))
    await site_for(site_id, me)
    pool = await get_pool()
    _, rows = await _log_rows(site_id, aid, view, bot or None, 1_000_000, 0, pool)
    import io
    buf = io.StringIO()
    w = sheet_safe.writer(buf)                                    # SEC-1B: URLs from server logs
    w.writerow(["URL", "Bot", "Requests", "Last request", "Last status", "Status in the check"])
    for r in rows:
        w.writerow([r["url"], r["bot"] or "", r["hits"], r["last_at"].isoformat() if r["last_at"] else "", r["last_status"] or "",
                    r["check_status"] or ""])
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="log-{aid}-{view}.csv"'})


@app.delete("/api/v2/sites/{site_id}/logs/{aid}")
async def delete_log(site_id: int, aid: int, me=Depends(current_member)):
    can_edit(me)
    await site_for(site_id, me)
    pool = await get_pool()
    await _log_analysis(site_id, aid, pool)
    await repo.delete_log_analyses_for_delete_log(pool, aid)
    await services.log(pool, me["workspace_id"], me["id"], "logs.delete", f"log:{aid}", {})
    return {"deleted": aid}


@app.get("/api/v2/connections")
async def connections(me=Depends(current_member)):
    """Which optional services this QC machine is set up for (switched on by the person running it, in its settings)."""
    from qc6 import backlinks
    from qc6.workers import extras
    return {"checks": extras.configured(), "backlinks": backlinks.configured(), "backlinks_provider": backlinks.provider()}


class BacklinksIn(BaseModel):
    pages: int = Field(default=100, ge=1, le=5000)


@app.post("/api/v2/sites/{site_id}/backlinks")
async def get_backlinks(site_id: int, body: BacklinksIn, me=Depends(current_member)):
    """Ask the configured backlink service (Moz, Majestic or Ahrefs) about the strongest pages of the latest check and
    keep the numbers on those pages (All pages shows them, sortable)."""
    from qc6 import backlinks
    can_edit(me)
    await site_for(site_id, me)
    pool = await get_pool()
    rid = await _inventory_run(site_id, None, pool)
    urls = [r["url"] for r in await repo.list_pages_for_get_backlinks(pool, rid, body.pages)]
    if not urls:
        raise problem(404, "No pages to ask about", "The latest check has no page that answered 200.")
    try:
        got = await backlinks.fetch(urls)
    except backlinks.BacklinkError as e:
        raise problem(400, "The backlink service didn't answer", str(e))
    except httpx.HTTPError as e:
        raise problem(502, "The backlink service can't be reached", type(e).__name__)
    await repo.update_pages_for_get_backlinks(pool, rid, list(got), [json.dumps(v) for v in got.values()])
    await services.log(pool, me["workspace_id"], me["id"], "backlinks.fetch", f"site:{site_id}",
                       {"pages": len(got), "provider": backlinks.provider()})
    return {"run_id": rid, "pages": len(got), "provider": backlinks.provider()}


@app.get("/api/v2/sites/{site_id}/feed")
async def feed_info(site_id: int, me=Depends(current_member)):
    """Is the Looker Studio / Sheets data feed on? (The secret link is shown only when it is made.)"""
    from qc6 import feed
    site = await site_for(site_id, me)
    return feed.public_meta(site["settings"])


@app.post("/api/v2/sites/{site_id}/feed")
async def feed_create(site_id: int, request: Request, me=Depends(current_member)):
    """Make (or replace) the site's secret feed link. Returned once."""
    from qc6 import feed
    can_edit(me)
    await site_for(site_id, me)
    pool = await get_pool()
    token = await feed.create(pool, site_id)
    await services.log(pool, me["workspace_id"], me["id"], "feed.create", f"site:{site_id}", {})
    base = str(request.base_url).rstrip("/")
    return {"token": token, "urls": {n: f"{base}/api/v2/feed/{token}/{n}.csv" for n in feed.FILES}}


@app.delete("/api/v2/sites/{site_id}/feed")
async def feed_delete(site_id: int, me=Depends(current_member)):
    from qc6 import feed
    can_edit(me)
    await site_for(site_id, me)
    pool = await get_pool()
    await feed.remove(pool, site_id)
    await services.log(pool, me["workspace_id"], me["id"], "feed.remove", f"site:{site_id}", {})
    return {"ok": True}


@app.get("/api/v2/feed/{token}/{name}.csv")
async def feed_csv(token: str, name: str):
    """The feed itself: no sign-in, the secret link is the key (for Looker Studio, Google Sheets IMPORTDATA, Excel)."""
    from qc6 import feed
    if name not in feed.FILES:
        raise problem(404, "No such feed file", "checks.csv, problems.csv or segments.csv")
    pool = await get_pool()
    site = await feed.site_for_token(pool, token)
    if site is None:
        raise problem(404, "This feed link doesn't work", "It was replaced or turned off. Ask an editor for the new link.")

    async def gen():
        async for chunk in feed.rows(pool, site, name):
            yield chunk.encode("utf-8")
    return StreamingResponse(gen(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'inline; filename="{name}.csv"', "Cache-Control": "no-store",
                                      "X-Robots-Tag": "noindex"})


@app.get("/api/v2/sites/{site_id}/segments")
async def segments_summary(site_id: int, run: Optional[int] = None, me=Depends(current_member)):
    """Per segment of the latest (or a given) check: pages, OK / redirect / error pages, noindex pages and open problems."""
    site = await site_for(site_id, me)
    pool = await get_pool()
    rules = (site["settings"] or {}).get("segments") or []
    try:
        rid = await _inventory_run(site_id, run, pool)
    except HTTPException:
        return {"run_id": None, "segments": [], "rules": rules}
    rows = await repo.list_pages_for_segments_summary(pool, rid, site_id)
    by = {r["segment"]: dict(r) for r in rows}
    order = [r["name"] for r in rules] + sorted(k for k in by if k and k not in {r["name"] for r in rules}) + [""]
    out = [{**by[k], "segment": k or None} for k in order if k in by]
    return {"run_id": rid, "segments": out, "rules": rules}


@app.get("/api/v2/sites/{site_id}/structure")
async def site_structure(site_id: int, run: Optional[int] = None, me=Depends(current_member)):
    """The site's shape in the latest (or a given) check: a folder tree three levels deep (pages, OK / redirect / error
    pages and pages with open problems per folder), pages per click depth, and the topics found in the text."""
    await site_for(site_id, me)                       # workspace check: 404 for a site outside it
    pool = await get_pool()
    try:
        rid = await _inventory_run(site_id, run, pool)
    except HTTPException:
        return {"run_id": None, "tree": None, "depth": [], "topics": []}
    rows = await repo.list_folder_counts_for_site_structure(pool, rid, site_id)
    keys = ("pages", "ok", "redirects", "errors", "with_problems")

    def node(name, path, page=False):
        return {"name": name, "path": path, "page": page, **{k: 0 for k in keys}, "children": {}}
    root = node("/", "/")
    for r in rows:
        cur, path = root, "/"
        for k in keys:
            cur[k] += r[k]
        for i, part in enumerate((r["a"], r["b"], r["c"])):
            if not part:
                break
            leaf = i == r["nseg"] - 1 and not r["slash"]          # the page itself, not a folder
            path = path + part + ("" if leaf else "/")
            key = part + ("" if leaf else "/")
            cur = cur["children"].setdefault(key, node(part, path, leaf))
            for k in keys:
                cur[k] += r[k]

    def finish(n, level=0):
        kids = sorted(n["children"].values(), key=lambda x: (x["page"], -x["pages"], x["name"]))   # folders first
        shown = [finish(k, level + 1) for k in kids[:25]]
        rest = kids[25:]
        if rest:
            shown.append({"name": f"{len(rest)} more", "path": None, "page": False, "children": [],
                          **{k: sum(x[k] for x in rest) for k in keys}})
        n["children"] = shown
        return n
    depth = await repo.list_depth_counts_for_site_structure(pool, rid, site_id)
    summ = await repo.value_runs_for_site_structure(pool, rid) or {}
    lg = (summ.get("link_graph") or {}) if isinstance(summ, dict) else {}
    return {"run_id": rid, "tree": finish(root), "depth": [dict(r) for r in depth], "topics": lg.get("topics") or [],
            "semantic_method": lg.get("semantic_method"), "low_relevance": lg.get("low_relevance"),
            "semantic_similar": lg.get("semantic_similar")}


@app.get("/api/v2/sites/{site_id}/crawl-graph")
async def crawl_graph(site_id: int, run: Optional[int] = None, nodes: int = Query(150, ge=10, le=400), me=Depends(current_member)):
    """The pages that matter most in a check (the home page and the strongest by internal links) and the internal links
    between them, for the crawl diagrams. Each page also names its parent in the crawl tree: a page that links to it,
    one step closer to the home page (the first page listed)."""
    from qc6 import facts as facts_mod, linkgraph
    await site_for(site_id, me)
    pool = await get_pool()
    try:
        rid = await _inventory_run(site_id, run, pool)
    except HTTPException:
        return {"run_id": None, "root": None, "nodes": [], "edges": [], "total_pages": 0}
    # PERF-1G: the ranking, the page count and the redirect map come from the database, and only the links that start
    # on a chosen page are read, instead of every page and every link of the check (a million of each at 1M pages).
    chosen = await repo.list_top_pages_for_crawl_graph(pool, rid, site_id, nodes)
    total_pages = await repo.count_pages_for_crawl_graph(pool, rid)
    index = {r["url"]: i for i, r in enumerate(chosen)}
    final_of = await repo.redirects_for_crawl_graph(pool, rid)
    links = os.path.join(facts_mod.facts_dir(rid), "links.parquet")
    src, dst = await asyncio.to_thread(linkgraph.load_edges, links, index, final_of, True)
    edges = [[int(a), int(b)] for a, b in zip(src.tolist(), dst.tolist())]
    # The crawl tree: breadth first from the home page along the links between the pages shown, so each page hangs
    # under a page that links to it, one step closer to the root. Without the home page in the check, the root is the
    # strong page that reaches the most of the others.
    out_links: Dict[int, List[int]] = {}
    for a, b in edges:
        out_links.setdefault(a, []).append(b)

    def bfs(root: int) -> Dict[int, int]:
        par, seen, frontier = {}, {root}, [root]
        while frontier:
            nxt = []
            for a in frontier:
                for b in sorted(out_links.get(a, ())):
                    if b not in seen:
                        seen.add(b)
                        par[b] = a
                        nxt.append(b)
            frontier = nxt
        return par
    root = next((i for i, r in enumerate(chosen) if r["depth"] == 0), None)
    if root is None and chosen:
        root = max(range(min(len(chosen), 25)), key=lambda i: (len(bfs(i)), -i))
    parent: Dict[int, int] = bfs(root) if root is not None else {}
    out = [{"id": i, "url": r["url"], "path": r["path"], "status": r["http_status"], "template": r["template"],
            "depth": r["depth"], "authority": r["authority"], "inlinks": r["inlinks"], "problems": r["problems"],
            "topic": r["topic"], "parent": parent.get(i)} for i, r in enumerate(chosen)]
    return {"run_id": rid, "root": root, "nodes": out, "edges": edges[:4000], "total_pages": total_pages, "total_edges": len(edges)}


@app.get("/api/v2/sites/{site_id}/sitemap.xml")
async def generate_sitemap(site_id: int, run: Optional[int] = None, images: bool = False, me=Depends(current_member)):
    """An XML sitemap made from a check: pages that answered 200 without a redirect, are indexable and canonical to
    themselves. Over 50,000 addresses: a ZIP of sitemap files plus a sitemap index."""
    from qc6 import site_checks
    site = await site_for(site_id, me)
    pool = await get_pool()
    rid = await _inventory_run(site_id, run, pool)
    rows = await repo.list_pages_for_generate_sitemap(pool, rid)
    urls = site_checks.sitemap_urls([dict(r) for r in rows])
    if not urls:
        raise problem(404, "No pages for a sitemap", "The check found no page that answered 200, is indexable and canonical to itself.")
    fin = await repo.value_runs_for_generate_sitemap(pool, rid)
    lastmod = fin.date().isoformat() if fin else None
    imgs = None
    if images:
        from qc6 import facts
        path = os.path.join(facts.facts_dir(rid), "images.parquet")
        if os.path.exists(path):
            def load():
                import duckdb
                con = duckdb.connect()
                try:
                    return repo.run_read_parquet_for_generate_sitemap(con, path=path).fetchall()
                finally:
                    con.close()
            want = set(urls)
            imgs = {u: list(v)[:1000] for u, v in await asyncio.to_thread(load) if u in want}
    host = re.sub(r"[^a-z0-9.-]+", "-", (site["primary_host"] or "site").lower())
    if len(urls) <= site_checks.SITEMAP_MAX:
        return Response(site_checks.sitemap_xml(urls, lastmod, imgs), media_type="application/xml",
                        headers={"Content-Disposition": f'attachment; filename="sitemap-{host}-check{rid}.xml"'})
    import io
    import zipfile
    buf = io.BytesIO()
    base = site["base_url"].rstrip("/")
    names = []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for i in range(0, len(urls), site_checks.SITEMAP_MAX):
            name = f"sitemap-{i // site_checks.SITEMAP_MAX + 1}.xml"
            names.append(name)
            z.writestr(name, site_checks.sitemap_xml(urls[i:i + site_checks.SITEMAP_MAX], lastmod, imgs))
        z.writestr("sitemap_index.xml", site_checks.sitemap_index([f"{base}/{n}" for n in names], lastmod))
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="sitemaps-{host}-check{rid}.zip"'})


@app.get("/api/v2/sites/{site_id}/inspect")
async def inspect_page(site_id: int, url: str, live: bool = False, run_id: Optional[int] = None, me=Depends(current_member)):
    """The 11-tab HTML inspector for one page (qc6.inspector). Uses the HTML saved by a check when there is one;
    otherwise, only when asked (live=true), fetches the page once, from the site's own hosts."""
    import gzip
    import hashlib
    from qc6 import inspector
    site = await site_for(site_id, me)
    pool = await get_pool()
    row = await repo.get_pages_for_inspect_page(pool, site_id, url, run_id)
    rid = row["run_id"] if row else None
    run_dir = os.path.join(settings.data_dir, "runs", str(rid)) if rid else ""
    saved = os.path.join(run_dir, "html", hashlib.sha256(url.encode()).hexdigest()[:40] + ".html.gz") if rid else ""
    crawl = await asyncio.to_thread(inspector.crawl_facts, os.path.join(run_dir, "coverage.db"), url) if rid else {}
    if not live and saved and os.path.exists(saved):
        def read() -> str:
            with gzip.open(saved, "rb") as f:
                return f.read(inspector.MAX_HTML).decode("utf-8", "replace")
        html = await asyncio.to_thread(read)
        res = await asyncio.to_thread(inspector.analyse, html, url, status=row["http_status"], final_url=row["final_url"] or url,
                                      primary_host=site["primary_host"], crawl=crawl, source=f"saved in check {rid}")
        return {**res, "run_id": rid}
    if not live:
        raise problem(409, "No saved HTML for this page",
                      "Fetch the page now to inspect it (one request to your site, made the way QC always identifies itself).")
    if _inspect_gate.locked():
        raise problem(429, "Other pages are being inspected", "Try again in a few seconds.")
    async with _inspect_gate:
        try:
            got = await inspector.fetch(site, url)
        except ValueError as e:
            raise problem(400, "Can't inspect that address", str(e))
        except Exception as e:                                         # network trouble: say what happened
            from qcv5.core.request_errors import describe_request_exception
            raise problem(502, "The page couldn't be fetched", describe_request_exception(e))
    res = await asyncio.to_thread(inspector.analyse, got["html"], url, status=got["status"], final_url=got["final_url"],
                                  headers=got["headers"], redirects=got["redirects"], ms=got["ms"],
                                  primary_host=site["primary_host"], robots_text=got["robots_text"], crawl=crawl,
                                  source="fetched now")
    return {**res, "run_id": rid}


@app.get("/api/v2/runs/{run_id}/html")
async def run_html(run_id: int, url: str, download: bool = False, me=Depends(current_member)):
    """The HTML QC received for one page in this check (kept only when QC6_KEEP_HTML=true). Sent as plain text,
    never as a page, so nothing in it runs in QC's own window."""
    import gzip
    import hashlib
    from fastapi import Response
    pool = await get_pool()
    if not await repo.value_runs_for_run_html(pool, run_id, me["workspace_id"]):
        raise problem(404, "Check not found")
    hdir = os.path.join(settings.data_dir, "runs", str(run_id), "html")
    path = os.path.join(hdir, hashlib.sha256(url.encode()).hexdigest()[:40] + ".html.gz")
    if not os.path.exists(path):
        from qc6 import html_store
        raise problem(404, "No saved HTML for this page",
                      "QC keeps page HTML only when QC6_KEEP_HTML=true is set on the server; checks made after that have it."
                      if not html_store.enabled() else "This page wasn't fetched in this check, or the check was made before HTML was kept.")
    def read() -> bytes:
        with gzip.open(path, "rb") as f:
            return f.read(8 * 1024 * 1024 + 1)
    data = await asyncio.to_thread(read)
    truncated = len(data) > 8 * 1024 * 1024
    headers = {"X-Truncated": "1" if truncated else "0", "Content-Security-Policy": "default-src 'none'; sandbox"}
    if download:
        host = re.sub(r"[^a-z0-9.-]+", "-", urllib.parse.urlsplit(url).netloc.lower())
        headers["Content-Disposition"] = f'attachment; filename="{host}-check-{run_id}.html.txt"'
    return Response(data[:8 * 1024 * 1024], media_type="text/plain; charset=utf-8", headers=headers)


async def _run_site(run_id: int, me) -> Dict[str, Any]:
    pool = await get_pool()
    r = await repo.get_runs_for_run_site(pool, run_id, me["workspace_id"])
    if r is None:
        raise problem(404, "Check not found")
    timezones.use_site(dict(r))               # reports made in this request show the site's time zone
    return dict(r)


def _report_out(r: Dict[str, Any]) -> Dict[str, Any]:
    from qc6.report_centre import KINDS
    d = r.get("detail") or {}
    kind = r.get("kind") or "package"
    return {"id": r["id"], "run_id": r["run_id"], "kind": kind, "label": KINDS.get(kind, {}).get("label", kind),
            "file_name": r["file_name"], "status": r["status"], "size_bytes": r["size_bytes"],
            "files": r["files"], "rows": d.get("rows") or {}, "seconds": d.get("seconds"), "error": r["error"],
            "downloads": r["downloads"], "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            "finished_at": r["finished_at"].isoformat() if r["finished_at"] else None,
            "download": f"/api/v2/reports/{r['id']}/download" if r["status"] == "ready" else None}


@app.get("/api/v2/runs/{run_id}/reports")
async def run_reports(run_id: int, me=Depends(current_member)):
    """The stored reports of a check (newest first) with their files, size and status: report packages and, since
    Phase 3.5, the Excel and PDF reports built in the Report Centre (each has `kind`; packages are kind 'package')."""
    await _run_site(run_id, me)
    rows = await repo.list_reports_for_run_reports(await get_pool(), run_id)
    return {"reports": [_report_out(dict(r)) for r in rows]}


class BuildReportBody(BaseModel):
    kind: str = Field("package", max_length=40)


@app.post("/api/v2/runs/{run_id}/reports", status_code=202)
async def build_run_report(run_id: int, body: Optional[BuildReportBody] = None, me=Depends(current_member)):
    """(Re)build a report of a check, queued for the worker's report loop. Without a body: the complete report package
    (as before). {"kind": ...} (Phase 3.5, Report Centre): one of the Excel or PDF reports; asking again while one
    waits returns the same job."""
    from qc6 import report_centre
    can_edit(me)
    site = await _run_site(run_id, me)
    pool = await get_pool()
    kind = body.kind if body else "package"
    if kind not in report_centre.KINDS:
        raise problem(400, "Unknown report", f"Use one of: {', '.join(report_centre.KINDS)}.")
    if kind == "package":
        st = await repo.value_runs_for_build_run_report(pool, run_id)
        if st not in ("completed", "cancelled", "paused", "failed"):
            raise problem(409, "The check is still running", "The report package is made when it finishes.")
        from qc6 import report_package
        await report_package.enqueue(pool, run_id, site)          # built by the worker's report loop
        await services.log(pool, me["workspace_id"], me["id"], "report.build", f"run:{run_id}", {})
        return {"building": True}
    why = await report_centre.why_not(pool, run_id, kind)
    if why:
        raise problem(409, "This check can't give that report", why)
    rid = await report_centre.enqueue(pool, run_id, site, kind, me["id"])
    await services.log(pool, me["workspace_id"], me["id"], "report.build", f"run:{run_id}", {"kind": kind, "report": rid})
    return {"building": True, "id": rid, "kind": kind}


@app.get("/api/v2/sites/{site_id}/reports")
async def site_reports(site_id: int, me=Depends(current_member)):
    """The Reports screen: the site's checks, newest first (50), each with which reports it can give and the state of
    its stored report package. Read-only: nothing is built here."""
    from qc6 import content_workbook as CW
    await site_for(site_id, me)
    pool = await get_pool()
    runs = [dict(r) for r in await repo.list_runs_for_site_reports(pool, site_id)]
    stored: Dict[int, Dict[str, Any]] = {}
    pending: Dict[int, str] = {}
    for r in await repo.list_reports_for_site_reports(pool, site_id, [r["id"] for r in runs]):
        if r["status"] == "ready":
            stored.setdefault(r["run_id"], dict(r))
        elif r["status"] in ("queued", "building"):
            pending.setdefault(r["run_id"], r["status"])
        elif r["status"] == "failed" and r["run_id"] not in stored:
            stored.setdefault(r["run_id"], dict(r))
    out = []
    for r in runs:
        done = r["status"] == "completed"
        pkg = stored.get(r["id"])
        out.append({
            "id": r["id"], "kind": r["kind"], "status": r["status"], "spot": r["spot"], "pages": r["pages"], "score": r["score"],
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            "finished_at": r["finished_at"].isoformat() if r["finished_at"] else None,
            # what this check can give (the same rules the download endpoints apply)
            "can": {"summary": done and not r["is_spot"],           # report.html / report.pdf ?run= : completed whole-site checks
                    "page_reports": done and r["has_pages"],        # export.* / non-domain / crawl file: a finished page list
                    "package": r["status"] in ("completed", "cancelled", "paused", "failed"),
                    # the component workbook (WI-6): a finished check with component results
                    "components": r["status"] in ("completed", "cancelled", "paused", "failed") and r["has_components"],
                    # the content quality workbook: a finished check with a content analysis (content.db)
                    "content": r["status"] in ("completed", "cancelled", "paused", "failed") and CW.has_analysis(r["id"])},
            "package": None if pkg is None else _report_out({**pkg, "detail": {}}),
            "package_pending": pending.get(r["id"]),
        })
    return {"checks": out}


@app.get("/api/v2/reports/{report_id}/download")
async def download_report(report_id: int, me=Depends(current_member)):
    pool = await get_pool()
    r = await repo.get_reports_for_download_report(pool, report_id, me["workspace_id"])
    if r is None or r["status"] != "ready":
        raise problem(404, "Report not found", "It may still be building, or it was replaced by a newer one.")
    base = os.path.realpath(os.path.join(settings.data_dir, "runs", str(r["run_id"])))
    if not os.path.realpath(r["path"]).startswith(base + os.sep) or not os.path.exists(r["path"]):
        raise problem(404, "The report file is missing", "Build it again from the check.")
    from qc6.report_centre import KINDS
    await repo.update_reports_for_download_report(pool, report_id)
    await services.log(pool, me["workspace_id"], me["id"], "report.download", f"report:{report_id}", {})
    # the type comes from the kind (a fixed list), never from the stored row; the name was made from the host only
    media = KINDS.get(r["kind"], {}).get("type", "application/octet-stream")
    return FileResponse(r["path"], filename=r["file_name"], media_type=media,
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@app.get("/api/v2/runs/{run_id}/report.zip")
async def run_report_zip(run_id: int, me=Depends(current_member)):
    """The latest complete report package of a check (Download complete report ZIP)."""
    await _run_site(run_id, me)
    rid = await repo.value_reports_for_run_report_zip(await get_pool(), run_id)
    if rid is None:
        raise problem(404, "No report package yet", "It is made when the check finishes; or build it now from the check.")
    return await download_report(rid, me)


@app.get("/api/v2/sites/{site_id}/sitemap-files")
async def sitemap_files(site_id: int, run: Optional[int] = None, show: str = "all", q: str = Query("", max_length=300),
                        offset: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=1000), me=Depends(current_member)):
    """The sitemap inventory of a check (default: the latest one that read the sitemaps): every sitemap file with its
    answer, size, addresses, time, redirects, attempts, validation and findings (qc6.sitemap_inventory). Read-only."""
    await site_for(site_id, me)
    from qc6 import sitemap_inventory
    if show not in sitemap_inventory.FILTERS:
        raise problem(400, "Unknown filter", f"Use one of: {', '.join(sitemap_inventory.FILTERS)}.")
    out = await sitemap_inventory.inventory(await get_pool(), site_id, settings.data_dir, run, show, q, offset, limit)
    if out is None:
        raise problem(404, "Check not found", "This site has no check with that number.")
    return out


@app.get("/api/v2/runs/{run_id}/queue")
async def run_queue(run_id: int, state: str = "all", q: str = Query("", max_length=300), offset: int = Query(0, ge=0),
                    limit: int = Query(100, ge=1, le=500), me=Depends(current_member)):
    """The check's crawl queue: every page with its state, attempts, status, time taken and error; counts by state."""
    await _run_site(run_id, me)
    if state not in repo.QUEUE_STATES:
        raise problem(400, "Unknown state")
    from qc6.sqlite_ro import ro_uri
    import sqlite3
    path = os.path.join(settings.data_dir, "runs", str(run_id), "coverage.db")
    if not os.path.exists(path):
        raise problem(404, "No crawl queue for this check")
    pool = await get_pool()
    run = await repo.get_runs_for_run_queue(pool, run_id)
    srcs = {}
    lid = await repo.value_url_lists_for_run_queue(pool, run_id)

    def read():
        c = sqlite3.connect(ro_uri(path), uri=True, timeout=5)
        try:
            job = f"RUN{run_id}"
            counts = repo.queue_counts(c, job)
            total, rows = repo.queue_page(c, job, state, q, limit, offset)
            return counts, total, rows
        finally:
            c.close()
    counts, total, rows = await asyncio.to_thread(read)
    if lid and rows:
        srcs = {r["url"]: list(r["sources"]) for r in await repo.list_list_urls_for_run_queue(pool, lid, [r[1] for r in rows])}
    st = {"QUEUED": counts.get("PENDING", 0), "COMPLETED": counts.get("COMPLETED", 0),
          "FAILED": sum(counts.get(k, 0) for k in ("FAILED", "BLOCKED", "TIMED_OUT")), "EXCLUDED": counts.get("EXPLICITLY_EXCLUDED", 0)}
    st["TOTAL"] = sum(counts.values())
    names = {"PENDING": "QUEUED", "EXPLICITLY_EXCLUDED": "EXCLUDED"}
    return {"run_status": run["status"], "started_at": run["started_at"].isoformat() if run["started_at"] else None,
            "finished_at": run["finished_at"].isoformat() if run["finished_at"] else None, "counts": st, "by_state": counts,
            "total": total, "offset": offset, "limit": limit,
            "rows": [{"id": i, "url": u, "state": names.get(s_, s_), "attempts": a, "status": h, "ms": ms, "done_at": at,
                      "error": e, "sitemap": sm, "links": lk, "sources": srcs.get(u) or ([sm] if sm else [])}
                     for i, u, s_, a, h, ms, at, e, sm, lk in rows]}


@app.post("/api/v2/runs/{run_id}/queue/retry-failed", status_code=201)
async def retry_failed(run_id: int, me=Depends(current_member)):
    """A new URL list of this check's failed / blocked / timed-out pages (through the common intake), ready to start."""
    can_edit(me)
    await _run_site(run_id, me)
    from qc6.sqlite_ro import ro_uri
    import sqlite3
    path = os.path.join(settings.data_dir, "runs", str(run_id), "coverage.db")
    if not os.path.exists(path):
        raise problem(404, "No crawl queue for this check")

    def failed():
        c = sqlite3.connect(ro_uri(path), uri=True, timeout=5)
        try:
            return repo.failed_queue_urls(c, f"RUN{run_id}")
        finally:
            c.close()
    urls = await asyncio.to_thread(failed)
    if not urls:
        raise problem(409, "Nothing failed in this check")
    from qc6 import jobs
    pool = await get_pool()
    lid = await jobs.from_text(pool, me, "\n".join(urls), "list", f"{len(urls):,} failed pages of check {run_id}")
    await services.log(pool, me["workspace_id"], me["id"], "queue.retry_failed", f"run:{run_id}", {"urls": len(urls), "list": lid})
    return {"list_id": lid, "urls": len(urls)}


@app.get("/api/v2/runs/{run_id}/non-domain.xlsx")
async def non_domain_report(run_id: int, me=Depends(current_member)):
    """Non-Domain / environment URL audit of a check, on its own (also inside the report ZIP)."""
    site = await _run_site(run_id, me)
    pool = await get_pool()
    templates = {r["url"]: r["name"] for r in await repo.list_pages_for_non_domain_report(pool, run_id)}
    from qc6 import host_audit, report_cache
    import tempfile

    def make() -> bytes:                     # depends only on the check's crawl file, its templates and the host policy
        fd, tmp = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        try:
            host_audit.write_report(run_id, site, templates, tmp)
            with open(tmp, "rb") as f:
                return f.read()
        finally:
            os.unlink(tmp)
    db = os.path.join(settings.data_dir, "runs", str(int(run_id)), "coverage.db")
    body = await report_cache.cached("non_domain_xlsx", [db], [run_id, templates, host_audit.policy_for(site).describe()], make)
    await services.log(pool, me["workspace_id"], me["id"], "report.non_domain", f"run:{run_id}", {})
    host = re.sub(r"[^a-z0-9.-]+", "-", site["primary_host"].lower())
    return Response(body, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="qc-non-domain-urls-{host}-check{run_id}.xlsx"'})


@app.get("/api/v2/runs/{run_id}/package.zip")
async def run_package(run_id: int, me=Depends(current_member)):
    """Every data file of a check as CSV, in one ZIP (the V5 package: all link relationships, unique URLs, broken,
    redirect and external URLs, images, SEO page audit, sitemap audit, issues, reconciliation)."""
    pool = await get_pool()
    r = await repo.get_runs_for_run_package(pool, run_id, me["workspace_id"])
    if r is None:
        raise problem(404, "Check not found")
    path = (r["summary"] or {}).get("zip")
    base = os.path.realpath(os.path.join(settings.data_dir, "runs", str(run_id)))
    if not path or not os.path.realpath(path).startswith(base + os.sep) or not os.path.exists(path):
        # newer checks: the CSVs are inside the complete report ZIP (data/), made once
        rid = await repo.value_reports_for_run_package(pool, run_id)
        if rid is not None:
            return await download_report(rid, me)
        raise problem(404, "No data package for this check", "It is made when a page check finishes.")
    await services.log(pool, me["workspace_id"], me["id"], "report.package", f"run:{run_id}", {})
    host = re.sub(r"[^a-z0-9.-]+", "-", r["primary_host"].lower())
    return FileResponse(path, filename=f"qc-data-{host}-check-{run_id}.zip", media_type="application/zip")


@app.get("/api/v2/sites/{site_id}/export.{fmt}")
async def export_report(site_id: int, fmt: str, run: Optional[int] = None, me=Depends(current_member)):
    """The whole report of one check in one sheet: summary, problems, every page x problem with 'seen before' remarks."""
    from qc6 import export as ex
    if fmt not in ("csv", "xlsx", "zip", "workbook.xlsx", "report.xlsx"):
        raise problem(404, "Not found")
    s = await site_for(site_id, me)
    pool = await get_pool()
    rid = await _inventory_run(site_id, run, pool)
    name = f"qc-report-{re.sub(r'[^a-z0-9.-]+', '-', s['primary_host'].lower())}-check-{rid}.{fmt}"
    await services.log(pool, me["workspace_id"], me["id"], f"report.{fmt}", f"run:{rid}", {})
    if fmt == "csv":
        await ex.run_counts(pool, rid)   # Phase 3.4: a missing count record fails here, before any byte is streamed
        return StreamingResponse(ex.csv_stream(pool, s, rid), media_type="text/csv; charset=utf-8",
                                 headers={"Content-Disposition": f'attachment; filename="{name}"'})
    from starlette.background import BackgroundTask
    if fmt == "zip":
        path = await ex.zip_file(pool, s, rid, name[:-4] + ".csv")
        return FileResponse(path, filename=name, background=BackgroundTask(os.unlink, path), media_type="application/zip")
    if fmt == "report.xlsx":                    # the management report: dashboard, pivot summary, non-200 links, tickets
        from qc6 import smt_report
        path = await smt_report.report_file(pool, s, rid, cache=True)   # crawl-file figures reused (report_cache)
        if path is None:
            raise problem(404, "No link data for this check", "The management report needs a page check.")
        name = name.replace("qc-report-", "qc-management-report-").replace(".report.xlsx", ".xlsx")
    else:                                       # the full workbook (V5 layout) or the one-sheet report: reused while
        if fmt == "workbook.xlsx":              # every input is the same (R2), written off the event loop (R3)
            body = await ex.workbook_bytes(pool, s, rid)
            name = name.replace("qc-report-", "qc-audit-workbook-").replace(".workbook.xlsx", ".xlsx")
        else:
            body = await ex.xlsx_bytes(pool, s, rid)
        return Response(body, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})
    return FileResponse(path, filename=name, background=BackgroundTask(os.unlink, path),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/api/v2/sites/{site_id}/compare")
async def compare_checks(site_id: int, a: int, b: int, me=Depends(current_member)):
    """Two checks side by side: pages added / gone / changed status, fixes new / confirmed / back again, score."""
    from qc6 import compare as cmp
    from qc6.inventory import compare
    await site_for(site_id, me)
    pool = await get_pool()
    try:
        out = await compare(pool, site_id, a, b)
    except ValueError as e:
        raise problem(400, str(e))
    except LookupError as e:
        raise problem(404, str(e))
    return {**out, **await cmp.details(pool, site_id, out["a"]["id"], out["b"]["id"])}


async def _compare_pair(site_id: int, a: int, b: int, pool) -> Tuple[int, int]:
    if a == b:
        raise problem(400, "Pick two different checks.")
    a, b = min(a, b), max(a, b)
    n = await repo.count_runs_for_compare_pair(pool, site_id, [a, b])
    if n != 2:
        raise problem(404, "Both checks must be finished checks of this site.")
    return a, b


@app.get("/api/v2/sites/{site_id}/compare/pages")
async def compare_pages(site_id: int, a: int, b: int, change: str, q: str = "", limit: int = Query(100, ge=1, le=500),
                        offset: int = Query(0, ge=0), me=Depends(current_member)):
    """The pages behind one change count (title changed, new issues, ...), with the value before and after."""
    from qc6 import compare as cmp
    await site_for(site_id, me)
    pool = await get_pool()
    a, b = await _compare_pair(site_id, a, b, pool)
    if change not in cmp.LABELS:
        raise problem(400, "Unknown change", f"Use one of: {', '.join(cmp.LABELS)}.")
    return await cmp.pages(pool, a, b, change, q, limit, offset)


@app.get("/api/v2/sites/{site_id}/compare/pages.csv")
async def compare_pages_csv(site_id: int, a: int, b: int, change: str, q: str = "", me=Depends(current_member)):
    from qc6 import compare as cmp
    s = await site_for(site_id, me)
    pool = await get_pool()
    a, b = await _compare_pair(site_id, a, b, pool)
    if change not in cmp.LABELS:
        raise problem(400, "Unknown change", f"Use one of: {', '.join(cmp.LABELS)}.")
    name = re.sub(r"[^a-z0-9.-]+", "-", s["primary_host"].lower())
    return StreamingResponse(cmp.csv_rows(pool, a, b, change, q), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="compare-{name}-{a}-vs-{b}-{change}.csv"'})


@app.get("/api/v2/sites/{site_id}/growth/opportunities")
async def opportunities(site_id: int, bucket: str = "", review: str = "", limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                        min_impressions: int = Query(2500, ge=1), me=Depends(current_member)):
    """Pages ranked by QC's opportunity score, with the reasons in words and an action bucket (CrawlPulse FEAT-15)."""
    from qc6.opportunity import explain, page_opportunities
    await site_for(site_id, me)
    pool = await get_pool()
    rid = await _inventory_run(site_id, None, pool)
    d = await page_opportunities(pool, site_id, rid, min_impressions, with_reasons=0)
    reviews = {r["url"]: dict(r) for r in await repo.list_opportunity_reviews_for_opportunities(pool, site_id)}
    rows = [p for p in d["pages"] if (not bucket or p["bucket"] == bucket)
            and (not review or (reviews.get(p["url"], {}).get("status") or "open") == review)]
    page = explain(d, rows[offset:offset + limit])
    for p in page:
        p["review"] = reviews.get(p["url"])
    counts: Dict[str, int] = {}
    for p in d["pages"]:
        k = (reviews.get(p["url"], {}).get("status") or "open")
        counts[k] = counts.get(k, 0) + 1
    return {**{k: v for k, v in d.items() if k not in ("pages", "_explain")}, "total": len(rows), "review_counts": counts,
            "parts_labels": OPP_PARTS, "pages": page}


OPP_PARTS = {"T": "Problems on the page", "P": "Search demand close to page 1", "C": "Clicks below what its position earns",
             "R": "Visits (GA4)", "Q": "Content quality", "L": "Hard to reach by links"}


class ReviewIn(BaseModel):
    url: str = Field(max_length=2000)
    status: str = Field(pattern="^(accepted|dismissed|done|open)$")
    note: str = Field(default="", max_length=2000)
    score: Optional[float] = None


@app.post("/api/v2/sites/{site_id}/growth/opportunities/review", status_code=201)
async def review_opportunity(site_id: int, body: ReviewIn, me=Depends(current_member)):
    """Accept, dismiss or mark done an opportunity; every decision is kept (history), the latest one counts."""
    can_edit(me)
    await site_for(site_id, me)
    pool = await get_pool()
    rid = await repo.insert_opportunity_reviews_for_review_opportunity(pool, site_id, body.url, body.status, body.note.strip(), body.score, me["id"])
    await services.log(pool, me["workspace_id"], me["id"], f"opportunity.{body.status}", f"site:{site_id}", {"url": body.url})
    return {"id": rid, "status": body.status}


@app.get("/api/v2/sites/{site_id}/growth/opportunities/review")
async def opportunity_history(site_id: int, url: str, me=Depends(current_member)):
    await site_for(site_id, me)
    rows = await repo.list_opportunity_reviews_for_opportunity_history(await get_pool(), site_id, url)
    return {"history": [dict(r) for r in rows]}

__all__ = [
    "BacklinksIn",
    "BuildReportBody",
    "LOG_VIEWS",
    "OPP_PARTS",
    "ReviewIn",
    "_compare_pair",
    "_log_analysis",
    "_log_rows",
    "_report_out",
    "_run_site",
    "build_run_report",
    "compare_checks",
    "compare_pages",
    "compare_pages_csv",
    "connections",
    "crawl_graph",
    "delete_log",
    "download_report",
    "export_report",
    "feed_create",
    "feed_csv",
    "feed_delete",
    "feed_info",
    "generate_sitemap",
    "get_backlinks",
    "inspect_page",
    "list_logs",
    "log_summary",
    "log_urls",
    "log_urls_csv",
    "non_domain_report",
    "opportunities",
    "opportunity_history",
    "retry_failed",
    "review_opportunity",
    "run_html",
    "run_package",
    "run_queue",
    "run_report_zip",
    "run_reports",
    "segments_summary",
    "site_reports",
    "site_structure",
    "sitemap_files",
    "upload_logs",
]
