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

import re
import urllib.parse
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from qc6.site_checks import norm

PAGINATION_PARAMS = {"page", "p", "pg", "paged", "pagenum", "page_no", "pageno"}
NO_IMPRESSIONS_MIN_DAYS = 14          # a page needs this many synced days before "no impressions" means anything
SYNC_FRESH_DAYS = 45                  # older Search Console data says nothing about this check

Problem = Tuple[str, str, str, Dict[str, Any]]


def sync_max_age_hours() -> float:
    import os
    return float(os.environ.get("QC6_GSC_SYNC_MAX_AGE_HOURS", "20"))


async def fresh_sync(pool, site: Dict[str, Any], timeout_s: float = 300) -> str:
    """Before the search checks: sync Search Console when the last sync is older than QC6_GSC_SYNC_MAX_AGE_HOURS
    (default 20), so this check's findings use this check's numbers. Never fails the check. Returns what happened."""
    import asyncio
    from qc6 import search_console as sc
    if not sc.configured(site)["ready"]:
        return "not set up"
    age = await pool.fetchval("""SELECT extract(epoch FROM now() - synced_at) / 3600 FROM search_syncs
                                 WHERE site_id = $1 AND error IS NULL AND end_date IS NOT NULL""", site["id"])
    if age is not None and age < sync_max_age_hours():
        return "recent"
    try:
        await asyncio.wait_for(sc.sync(pool, site), timeout_s)
        return "synced"
    except Exception as e:                             # noqa: BLE001  the last good data is still used
        await sc.record_error(pool, site["id"], str(e) or type(e).__name__)
        return f"failed: {str(e)[:120] or type(e).__name__}"


def key(url: str) -> str:
    """Same as the database's qc_url_key(): no trailing slash, lower-case scheme and host, no #fragment."""
    p = urllib.parse.urlsplit((url or "").strip())
    path = re.sub(r"/+$", "", p.path)
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), path, p.query, ""))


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
def link_sample() -> int:
    import os
    return max(1, int(os.environ.get("QC6_LINK_TARGET_SAMPLE", "200")))


def link_target_problems(pages: List[Dict[str, Any]], src: Iterable[int], dst: Iterable[int],
                         sample: Optional[int] = None) -> List[Problem]:
    """src/dst: internal anchor links between pages of the check (indexes into `pages`, de-duplicated). A menu link on
    every page would make one finding per page: each target keeps a sample of `sample` linking pages (default
    QC6_LINK_TARGET_SAMPLE = 200), and `pages_total` carries the true count for the fix."""
    sample = sample or link_sample()
    by_target: Dict[Tuple[int, str], List[int]] = {}
    ok = [_ok(p) for p in pages]                       # per page once, not per link (a 50K-page site has ~2M links)
    rule_of: Dict[int, Optional[str]] = {}
    for i, j in zip(src, dst):
        i, j = int(i), int(j)
        if not ok[i] or not ok[j]:
            continue                                   # broken and redirected targets have their own rules
        rule = rule_of.get(j, "")
        if rule == "":
            t = pages[j]
            rule = rule_of[j] = ("LINK_TO_NON_CANONICAL" if _canonical_elsewhere(t)
                                 else "LINK_TO_NOINDEX" if t.get("noindex") else None)
        if rule is not None:
            by_target.setdefault((j, rule), []).append(i)
    out: List[Problem] = []
    for (j, rule), srcs in by_target.items():
        t = pages[j]
        fields: Dict[str, Any] = {"pages_total": len(srcs)}
        if rule == "LINK_TO_NON_CANONICAL":
            fields["value"] = _canonical_elsewhere(t)
        for i in sorted(srcs, key=lambda x: pages[x]["url"])[:sample]:
            out.append((pages[i]["url"], rule, t["url"], dict(fields)))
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
    imp: Dict[str, int] = {}
    for u, n in impressions.items():
        imp[key(u)] = imp.get(key(u), 0) + n
    for p in pages:
        n = imp.get(key(p["url"]), 0)
        if n > 0:
            st = _state(p)
            if st:
                out.append((p["url"], "SEARCH_PAGE_NOT_OK", "", {"value": st, "impressions": n}))
        elif synced_days >= NO_IMPRESSIONS_MIN_DAYS and p.get("in_sitemap") and indexable_self(p):
            out.append((p["url"], "SITEMAP_PAGE_NO_IMPRESSIONS", "", {"value": f"{synced_days} days"}))
    for p in pages:
        i = (inspections or {}).get(p["url"]) or (inspections or {}).get(key(p["url"]))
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
    ins: Dict[str, Dict[str, Any]] = {}
    for r in await pool.fetch("""SELECT url, verdict, coverage_state, google_canonical, user_canonical FROM url_inspections
                                 WHERE site_id = $1 AND qc_url_key(url) = ANY($2::text[]) AND error IS NULL
                                 ORDER BY inspected_at""", site_id, list({key(u) for u in urls})):
        ins[r["url"]] = dict(r)
        ins[key(r["url"])] = dict(r)                    # the newest wins for the shared key
    return imp, days, ins
