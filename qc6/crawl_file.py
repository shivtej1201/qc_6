"""Save & open crawls: one check in a single .qccrawl file (a ZIP of JSON lines), to keep after QC's retention has pruned
it, to hand to someone, or to open on another QC machine.

    manifest.json    format, version, the site (name, address) and the check (kind, dates, summary)
    pages.jsonl      every page: address, status, final address, title, facts, page type
    findings.jsonl   every problem on every page: rule, severity, area, title and texts, subject, evidence

Opening a file adds the check to the site with that address (made if it's new) as its own result, like a spot check:
it doesn't change the site's health score. Problems QC already tracks are linked to it; problems it doesn't yet
track are added as open. Nothing in the file is run or fetched.
"""
from __future__ import annotations

import json
import os
import tempfile
import urllib.parse
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional

from qc6.indexability import CRAWLABILITY

FORMAT, VERSION = "qc6-crawl", 1
EXT = ".qccrawl"
MAX_UNPACKED = 4 << 30          # refuse files that unpack to more than 4 GB
BATCH = 2_000
SEV = ("critical", "high", "medium", "low")
SOURCES = ("coverage", "visit", "journey", "integration")
SCOPES = ("template", "subject", "page")


class CrawlFileError(ValueError):
    pass


def _iso(v):
    return v.isoformat() if hasattr(v, "isoformat") else v


async def save(pool, site: Dict[str, Any], run_id: int, path: Optional[str] = None) -> str:
    run = await pool.fetchrow("SELECT * FROM runs WHERE id = $1 AND site_id = $2", run_id, site["id"])
    if run is None:
        raise CrawlFileError("No such check for this site.")
    if path is None:
        fd, path = tempfile.mkstemp(suffix=EXT)
        os.close(fd)
    opts = {k: v for k, v in dict(run["options"] or {}).items() if not k.startswith("_") and k != "urls"}
    manifest = {"format": FORMAT, "version": VERSION, "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "site": {"name": site["name"], "base_url": site["base_url"], "primary_host": site["primary_host"]},
                "run": {"id": run["id"], "kind": run["kind"], "status": run["status"], "created_at": _iso(run["created_at"]),
                        "started_at": _iso(run["started_at"]), "finished_at": _iso(run["finished_at"]),
                        "summary": dict(run["summary"] or {}), "options": opts}}
    counts = {"pages": 0, "findings": 0}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        async with pool.acquire() as conn:
            async with conn.transaction():
                with z.open("pages.jsonl", "w", force_zip64=True) as f:
                    async for r in conn.cursor("""SELECT p.url, p.path, p.http_status, p.final_url, p.title, p.facts, p.fetched_at,
                                                         p.crawl_depth, p.discovery_source, p.indexability,
                                                         p.indexability_reason, p.crawlability, p.discovered_from,
                                                         t.name AS template
                                                  FROM pages p LEFT JOIN templates t ON t.id = p.template_id
                                                  WHERE p.run_id = $1 ORDER BY p.id""", run_id, prefetch=BATCH):
                        d = dict(r)
                        d["fetched_at"] = _iso(d["fetched_at"])
                        f.write((json.dumps(d, ensure_ascii=False, default=str) + "\n").encode("utf-8"))
                        counts["pages"] += 1
                with z.open("findings.jsonl", "w", force_zip64=True) as f:
                    async for r in conn.cursor("""SELECT x.fix_key, x.rule, x.severity, x.dimension, x.scope, x.subject AS fix_subject,
                                                         x.title, x.texts, x.component, t.name AS template, fd.page_url,
                                                         fd.subject, fd.evidence, fd.source
                                                  FROM findings fd JOIN fixes x ON x.id = fd.fix_id
                                                  LEFT JOIN templates t ON t.id = x.template_id
                                                  WHERE fd.run_id = $1 ORDER BY fd.id""", run_id, prefetch=BATCH):
                        f.write((json.dumps(dict(r), ensure_ascii=False, default=str) + "\n").encode("utf-8"))
                        counts["findings"] += 1
        manifest["counts"] = counts
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1, default=str))
    return path


def _lines(z: zipfile.ZipFile, name: str) -> Iterator[Dict[str, Any]]:
    if name not in z.namelist():
        return
    with z.open(name) as f:
        for raw in f:
            raw = raw.strip()
            if raw:
                yield json.loads(raw)


def read_manifest(path: str) -> Dict[str, Any]:
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        raise CrawlFileError("That isn't a QC crawl file (.qccrawl).")
    with z:
        if "manifest.json" not in z.namelist():
            raise CrawlFileError("That isn't a QC crawl file: it has no manifest.json.")
        if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
            raise CrawlFileError("That crawl file unpacks to more than 4 GB.")
        try:
            m = json.loads(z.read("manifest.json"))
        except ValueError:
            raise CrawlFileError("The crawl file's manifest can't be read.")
    if m.get("format") != FORMAT:
        raise CrawlFileError("That isn't a QC crawl file.")
    if not isinstance(m.get("version"), int) or m["version"] > VERSION:
        raise CrawlFileError("This crawl file was saved by a newer QC. Update QC to open it.")
    base = ((m.get("site") or {}).get("base_url") or "")
    if urllib.parse.urlsplit(base).scheme not in ("http", "https"):
        raise CrawlFileError("The crawl file doesn't say which site it is for.")
    return m


async def open_file(pool, me: Dict[str, Any], path: str, filename: str = "") -> Dict[str, Any]:
    from qc6 import jobs, services
    m = read_manifest(path)
    site = await jobs.site_for_host(pool, me["workspace_id"], m["site"]["base_url"], me["id"])
    sid = site["id"]
    orig = m.get("run") or {}
    label = f"Opened from {filename or 'a crawl file'}"
    counts = m.get("counts") or {}
    opts = {"imported": {"file": filename[:200], "original_check": orig.get("id"), "finished_at": orig.get("finished_at"),
                         "saved_at": m.get("saved_at")},
            "spot": {"label": label[:200], "source": "file", "file": filename[:200], "count": counts.get("pages")}}
    summary = {k: v for k, v in (orig.get("summary") or {}).items() if k in ("pages", "templates", "link_graph", "page_weight")}
    summary["imported"] = True
    kind = orig.get("kind") if orig.get("kind") in ("coverage", "full") else "coverage"
    tpl_ids: Dict[str, int] = {r["name"]: r["id"] for r in await pool.fetch("SELECT id, name FROM templates WHERE site_id = $1", sid)}
    stats = {"pages": 0, "findings": 0, "new_problems": 0}
    with zipfile.ZipFile(path) as z:
        async with pool.acquire() as conn:
            async with conn.transaction():
                rid = await conn.fetchval("""INSERT INTO runs (site_id, kind, status, options, summary, created_by, started_at, finished_at)
                                             VALUES ($1, $2, 'completed', $3, $4, $5, now(), now()) RETURNING id""",
                                          sid, kind, opts, summary, me["id"])

                async def tpl(name: Optional[str]) -> Optional[int]:
                    if not name:
                        return None
                    if name not in tpl_ids:
                        tpl_ids[name] = await conn.fetchval("INSERT INTO templates (site_id, fingerprint, name) VALUES ($1, 0, $2) RETURNING id",
                                                            sid, str(name)[:200])
                    return tpl_ids[name]

                batch: List[tuple] = []

                async def flush_pages():
                    if batch:
                        await conn.executemany("""INSERT INTO pages (run_id, url, path, template_id, http_status, final_url, title, facts, fetched_at,
                                                                      crawl_depth, discovery_source, indexability, indexability_reason,
                                                                      crawlability, discovered_from)
                                                  VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9::text::timestamptz,$10,$11,$12,$13,$14,$15)
                                                  ON CONFLICT (run_id, url) DO NOTHING""", batch)
                        batch.clear()
                for p in _lines(z, "pages.jsonl"):
                    url = str(p.get("url") or "")
                    if not url:
                        continue
                    st = p.get("http_status")
                    batch.append((rid, url, str(p.get("path") or urllib.parse.urlsplit(url).path or "/"), await tpl(p.get("template")),
                                  int(st) if isinstance(st, int) else None, p.get("final_url"), p.get("title"),
                                  p.get("facts") if isinstance(p.get("facts"), dict) else {}, p.get("fetched_at"),
                                  p.get("crawl_depth") if isinstance(p.get("crawl_depth"), int) else None,
                                  str(p["discovery_source"])[:20] if p.get("discovery_source") else None,
                                  p.get("indexability") if p.get("indexability") in ("indexable", "non_indexable", "unknown") else None,
                                  str(p["indexability_reason"])[:40] if p.get("indexability_reason") else None,
                                  p.get("crawlability") if p.get("crawlability") in CRAWLABILITY else None,
                                  str(p.get("discovered_from") or "")[:2000] if p.get("discovered_from") is not None else None))
                    stats["pages"] += 1
                    if len(batch) >= BATCH:
                        await flush_pages()
                await flush_pages()

                fixes: Dict[str, int] = {}
                pages_per_fix: Dict[int, int] = {}
                seen_pages: Dict[str, set] = {}     # Phase 3.4: fix key -> distinct pages in the file
                titles: Dict[str, str] = {}         # migration 033: fix key -> its title in the file (fix_counts.title)
                texts_of: Dict[str, dict] = {}      # migration 035: fix key -> its texts in the file (fix_counts.texts)
                rows: List[tuple] = []

                async def flush_findings():
                    if rows:
                        await conn.executemany("""INSERT INTO findings (run_id, fix_id, page_url, subject, evidence, source)
                                                  VALUES ($1,$2,$3,$4,$5,$6) ON CONFLICT DO NOTHING""", rows)
                        rows.clear()
                for f in _lines(z, "findings.jsonl"):
                    key = str(f.get("fix_key") or "")
                    if not key or f.get("severity") not in SEV or f.get("source") not in SOURCES or f.get("scope") not in SCOPES:
                        continue
                    if key not in fixes:
                        fid = await conn.fetchval("SELECT id FROM fixes WHERE site_id = $1 AND fix_key = $2", sid, key)
                        if fid is None:
                            fid = await conn.fetchval(
                                """INSERT INTO fixes (site_id, fix_key, rule, severity, dimension, scope, template_id, subject, title,
                                                      status, first_seen_run, last_seen_run, source, texts, example_url, component)
                                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,'open',$10,$10,$11,$12,$13,$14) RETURNING id""",
                                sid, key, str(f.get("rule") or "")[:100], f["severity"], str(f.get("dimension") or "technical")[:40],
                                f["scope"], await tpl(f.get("template")), str(f.get("fix_subject") or "")[:2000],
                                str(f.get("title") or f.get("rule") or "")[:500], rid, f["source"],
                                f.get("texts") if isinstance(f.get("texts"), dict) else {}, f.get("page_url"),
                                str(f.get("component") or "")[:100])
                            pages_per_fix[fid] = 0
                            stats["new_problems"] += 1
                        fixes[key] = fid
                    fid = fixes[key]
                    if fid in pages_per_fix:
                        pages_per_fix[fid] += 1
                    seen_pages.setdefault(key, set()).add(str(f.get("page_url") or ""))
                    titles.setdefault(key, str(f.get("title") or f.get("rule") or "")[:500])   # the file's wording
                    if isinstance(f.get("texts"), dict):
                        texts_of.setdefault(key, f["texts"])
                    rows.append((rid, fid, str(f.get("page_url") or ""), str(f.get("subject") or "")[:2000],
                                 f.get("evidence") if isinstance(f.get("evidence"), dict) else {}, f["source"]))
                    stats["findings"] += 1
                    if len(rows) >= BATCH:
                        await flush_findings()
                await flush_findings()
                if pages_per_fix:
                    await conn.executemany("UPDATE fixes SET pages_affected = $2 WHERE id = $1", list(pages_per_fix.items()))
                # Phase 3.4: this check's count evidence, measured from the file's rows (the file has no projection
                # data). Pages checked = pages in the file. A fix new to this site is counted as its pages_affected.
                from qc6.workers.analysis import record_counts
                await record_counts(conn, rid, {k: fixes[k] for k in seen_pages},
                                    {k: [stats["pages"], len(u), max(len(u), pages_per_fix.get(fixes[k], 0)), "measured",
                                         None, None, None, titles.get(k), texts_of.get(k)] for k, u in seen_pages.items()})
    await services.log(pool, me["workspace_id"], me["id"], "run.open_file", f"run:{rid}", {"file": filename[:200], **stats})
    return {"run_id": rid, "site_id": sid, "site": site["primary_host"], **stats}
