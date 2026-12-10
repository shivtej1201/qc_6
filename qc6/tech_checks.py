"""Technical SEO checks made after the crawl, from data the check already has:

* link targets: internal links to a page whose canonical is another address, or to a noindex page
  (one fix per target, like broken links);
* parameter URLs: addresses with a query string that answer 200, are indexable and canonical to themselves
  (pagination parameters such as ?page=2 are left alone);
* Search Console against the crawl: pages Google shows in search that the check found broken, redirected, noindex
  or canonical elsewhere; indexable sitemap pages with no impressions; and, where URL Inspection has run, pages
  Google hasn't indexed or for which it picked another canonical.

Nothing here fetches anything. Problems are (page_url, rule, subject, fields).
"""
from __future__ import annotations

import urllib.parse
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from qc6.site_checks import norm

PAGINATION_PARAMS = {"page", "p", "pg", "paged", "pagenum", "page_no", "pageno"}
NO_IMPRESSIONS_MIN_DAYS = 14          # a page needs this many synced days before "no impressions" means anything
SYNC_FRESH_DAYS = 45                  # older Search Console data says nothing about this check

Problem = Tuple[str, str, str, Dict[str, Any]]


def _ok(p: Dict[str, Any]) -> bool:
    s = p.get("http_status")
    return s is not None and 200 <= s < 300


def _canonical_elsewhere(p: Dict[str, Any]) -> Optional[str]:
    """The canonical address when it names another page, else None."""
    c = (p.get("canonical_url") or "").strip()
    if not c:
        return None
    here = {norm(p["url"])} | ({norm(p["final_url"])} if p.get("final_url") else set())
    return None if norm(c) in here else c


def indexable_self(p: Dict[str, Any]) -> bool:
    return _ok(p) and not p.get("noindex") and _canonical_elsewhere(p) is None


# ------------------------------------------------------------------ link targets
def link_target_problems(pages: List[Dict[str, Any]], src: Iterable[int], dst: Iterable[int]) -> List[Problem]:
    """src/dst: internal anchor links between pages of the check (indexes into `pages`, de-duplicated)."""
    out: List[Problem] = []
    for i, j in zip(src, dst):
        s, t = pages[int(i)], pages[int(j)]
        if not _ok(s) or not _ok(t):
            continue                                   # broken and redirected targets have their own rules
        other = _canonical_elsewhere(t)
        if other:
            out.append((s["url"], "LINK_TO_NON_CANONICAL", t["url"], {"value": other}))
        elif t.get("noindex"):
            out.append((s["url"], "LINK_TO_NOINDEX", t["url"], {}))
    return out


# ------------------------------------------------------------------ parameter URLs
def parameter_problems(pages: List[Dict[str, Any]]) -> List[Problem]:
    known = {norm(p["url"]) for p in pages}
    out: List[Problem] = []
    for p in pages:
        u = urllib.parse.urlsplit(p["url"])
        if not u.query or not indexable_self(p):
            continue
        names = sorted({k.lower() for k, _ in urllib.parse.parse_qsl(u.query, keep_blank_values=True)})
        if not names or set(names) <= PAGINATION_PARAMS:
            continue
        clean = urllib.parse.urlunsplit((u.scheme, u.netloc, u.path or "/", "", ""))
        value = "?" + ", ".join(names[:5]) + (" (the same page without them is in the check too)" if norm(clean) in known else "")
        out.append((p["url"], "PARAMETER_URL_INDEXABLE", "", {"value": value}))
    return out


# ------------------------------------------------------------------ Search Console against the crawl
def _state(p: Dict[str, Any]) -> Optional[str]:
    s = p.get("http_status")
    if s is None:
        return "not answering"
    if s >= 400:
        return f"broken ({s})"
    if 300 <= s < 400 or (p.get("final_url") and norm(p["final_url"]) != norm(p["url"])):
        return f"redirected to {p.get('final_url') or 'another address'}"
    if p.get("noindex"):
        return "noindex"
    other = _canonical_elsewhere(p)
    if other:
        return f"canonical to {other}"
    return None


def search_problems(pages: List[Dict[str, Any]], impressions: Dict[str, int], synced_days: int,
                    inspections: Optional[Dict[str, Dict[str, Any]]] = None) -> List[Problem]:
    """impressions: page address -> impressions over the synced days (only pages with data). synced_days: how many days
    the page data covers (0 = no usable sync). inspections: address -> URL Inspection result."""
    out: List[Problem] = []
    imp = {norm(u): n for u, n in impressions.items()}
    for p in pages:
        n = imp.get(norm(p["url"]), 0)
        if n > 0:
            st = _state(p)
            if st:
                out.append((p["url"], "SEARCH_PAGE_NOT_OK", "", {"value": st, "impressions": n}))
        elif synced_days >= NO_IMPRESSIONS_MIN_DAYS and p.get("in_sitemap") and indexable_self(p):
            out.append((p["url"], "SITEMAP_PAGE_NO_IMPRESSIONS", "", {"value": f"{synced_days} days"}))
    for p in pages:
        i = (inspections or {}).get(p["url"])
        if not i or not indexable_self(p):
            continue
        if i.get("verdict") in ("FAIL", "NEUTRAL"):
            out.append((p["url"], "GOOGLE_NOT_INDEXED", "", {"value": i.get("coverage_state") or i["verdict"]}))
        g = i.get("google_canonical")
        if g and norm(g) != norm(i.get("user_canonical") or p["url"]) and norm(g) != norm(p["url"]):
            out.append((p["url"], "GOOGLE_OTHER_CANONICAL", g, {"value": g}))
    return out


async def search_inputs(pool, site_id: int, urls: Set[str]) -> Tuple[Dict[str, int], int, Dict[str, Dict[str, Any]]]:
    """(impressions by page, synced days, inspections by page) for the pages of a check. Empty when Search Console
    data is missing or older than SYNC_FRESH_DAYS."""
    s = await pool.fetchrow("SELECT start_date, end_date FROM search_syncs WHERE site_id = $1", site_id)
    imp: Dict[str, int] = {}
    days = 0
    if s and s["end_date"] and s["end_date"] >= date.today() - timedelta(days=SYNC_FRESH_DAYS):
        rows = await pool.fetch("""SELECT page, sum(impressions)::bigint AS n, count(DISTINCT day) AS d FROM search_page_days
                                   WHERE site_id = $1 AND day BETWEEN $2 AND $3 GROUP BY page""", site_id, s["start_date"], s["end_date"])
        if rows:
            imp = {r["page"]: int(r["n"]) for r in rows if r["n"]}
            days = (s["end_date"] - s["start_date"]).days + 1
        else:                                          # no day-by-day data: query rows still say which pages had impressions
            imp = {r["page"]: int(r["n"]) for r in await pool.fetch(
                "SELECT page, sum(impressions)::bigint AS n FROM search_rows WHERE site_id = $1 GROUP BY page", site_id) if r["n"]}
    ins = {r["url"]: dict(r) for r in await pool.fetch(
        """SELECT url, verdict, coverage_state, google_canonical, user_canonical FROM url_inspections
           WHERE site_id = $1 AND url = ANY($2::text[]) AND error IS NULL""", site_id, list(urls))}
    return imp, days, ins
