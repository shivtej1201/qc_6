"""Backlink numbers per page from a link index you have an account with: Moz, Majestic or Ahrefs. QC doesn't crawl the
web for links; it asks the service about the pages of your latest check (the strongest first) and keeps, per page:

  ref_domains   other websites linking to the page
  backlinks     links from other websites
  page_score    the service's page score: Moz Page Authority, Majestic Trust Flow (Ahrefs: not asked)
  domain_score  Moz Domain Authority (Moz only)

Switch it on in the QC machine's settings with ONE service's key (if several are set, QC6_BACKLINKS picks one):
  Moz       QC6_MOZ_ACCESS_ID and QC6_MOZ_SECRET_KEY   (Links API v2, url_metrics, 50 pages a request)
  Majestic  QC6_MAJESTIC_API_KEY                       (GetIndexItemInfo, fresh index, 100 pages a request)
  Ahrefs    QC6_AHREFS_API_KEY                         (API v3 site-explorer/backlinks-stats, one page a request)
Each service bills its own way (rows or units per request): QC asks for at most the number of pages you choose.
Only page addresses are sent to the service.
"""
from __future__ import annotations

import asyncio
import base64
import os
from datetime import date
from typing import Any, Dict, List, Optional

import httpx

_transport: Optional[httpx.AsyncBaseTransport] = None
PROVIDERS = ("moz", "majestic", "ahrefs")


class BacklinkError(RuntimeError):
    pass


def set_transport(t) -> None:
    global _transport
    _transport = t


def configured() -> Dict[str, bool]:
    e = os.environ
    return {"moz": bool(e.get("QC6_MOZ_ACCESS_ID") and e.get("QC6_MOZ_SECRET_KEY")),
            "majestic": bool(e.get("QC6_MAJESTIC_API_KEY")), "ahrefs": bool(e.get("QC6_AHREFS_API_KEY"))}


def provider() -> Optional[str]:
    have = configured()
    want = os.environ.get("QC6_BACKLINKS", "").strip().lower()
    if want in have and have[want]:
        return want
    return next((p for p in PROVIDERS if have[p]), None)


def _client() -> httpx.AsyncClient:
    kw: Dict[str, Any] = {"timeout": 60}
    if _transport is not None:
        kw["transport"] = _transport
    return httpx.AsyncClient(**kw)


def _num(v) -> Optional[float]:
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None


async def _moz(c: httpx.AsyncClient, urls: List[str]) -> Dict[str, Dict[str, Any]]:
    auth = base64.b64encode(f"{os.environ['QC6_MOZ_ACCESS_ID']}:{os.environ['QC6_MOZ_SECRET_KEY']}".encode()).decode()
    out: Dict[str, Dict[str, Any]] = {}
    for i in range(0, len(urls), 50):
        part = urls[i:i + 50]
        r = await c.post("https://lsapi.seomoz.com/v2/url_metrics", json={"targets": part},
                         headers={"Authorization": f"Basic {auth}"})
        _raise(r, "Moz")
        for u, res in zip(part, r.json().get("results") or []):
            out[u] = {"ref_domains": _num(res.get("root_domains_to_page")), "backlinks": _num(res.get("external_pages_to_page")),
                      "page_score": _num(res.get("page_authority")), "domain_score": _num(res.get("domain_authority"))}
    return out


async def _majestic(c: httpx.AsyncClient, urls: List[str]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for i in range(0, len(urls), 100):
        part = urls[i:i + 100]
        params = {"app_api_key": os.environ["QC6_MAJESTIC_API_KEY"], "cmd": "GetIndexItemInfo", "items": str(len(part)),
                  "datasource": "fresh", **{f"item{j}": u for j, u in enumerate(part)}}
        r = await c.get("https://api.majestic.com/api/json", params=params)
        _raise(r, "Majestic")
        body = r.json()
        if body.get("Code") not in (None, "OK"):
            raise BacklinkError(f"Majestic said: {body.get('ErrorMessage') or body.get('Code')}")
        rows = (((body.get("DataTables") or {}).get("Results") or {}).get("Data")) or []
        for j, row in enumerate(rows):
            u = row.get("Item") if row.get("Item") in part else part[min(j, len(part) - 1)]
            out[u] = {"ref_domains": _num(row.get("RefDomains")), "backlinks": _num(row.get("ExtBackLinks")),
                      "page_score": _num(row.get("TrustFlow")), "domain_score": None}
    return out


async def _ahrefs(c: httpx.AsyncClient, urls: List[str]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    sem = asyncio.Semaphore(4)
    headers = {"Authorization": f"Bearer {os.environ['QC6_AHREFS_API_KEY']}", "Accept": "application/json"}

    async def one(u: str):
        async with sem:
            r = await c.get("https://api.ahrefs.com/v3/site-explorer/backlinks-stats",
                            params={"target": u, "mode": "exact", "date": date.today().isoformat()}, headers=headers)
            _raise(r, "Ahrefs")
            m = r.json().get("metrics") or {}
            out[u] = {"ref_domains": _num(m.get("live_refdomains")), "backlinks": _num(m.get("live")),
                      "page_score": None, "domain_score": None}
    await asyncio.gather(*(one(u) for u in urls))
    return out


def _raise(r: httpx.Response, name: str) -> None:
    if r.status_code in (401, 403):
        raise BacklinkError(f"{name} refused the key ({r.status_code}). Check it in the QC machine's settings.")
    if r.status_code == 429:
        raise BacklinkError(f"{name} says the plan's limit is reached (429). Try fewer pages or later.")
    if r.status_code >= 400:
        raise BacklinkError(f"{name} answered {r.status_code}: {r.text[:200]}")


async def fetch(urls: List[str], which: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    p = which or provider()
    if not p:
        raise BacklinkError("No backlink service is set up: add a Moz, Majestic or Ahrefs key in the QC machine's settings.")
    async with _client() as c:
        got = await {"moz": _moz, "majestic": _majestic, "ahrefs": _ahrefs}[p](c, urls)
    for v in got.values():
        v["provider"] = p
    return got
