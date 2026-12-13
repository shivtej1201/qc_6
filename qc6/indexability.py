"""Unified page indexability: ONE deterministic evaluation shared by the page inventory, the URL explorer, the
technical audit, report data, check comparison and the single-URL inspector. No other module derives indexability.

Result: status (indexable | non_indexable | unknown), a stable reason code and the evidence used.

Precedence (first match wins) -- see docs/implementation/PHASE_1_TECHNICAL_DESIGN.md section 9.6:

  #   condition                                                  crawlability    status         reason
  1   not fetched yet                                            pending         unknown        UNKNOWN
  2   disallowed by robots.txt (no request sent)                 robots_blocked  unknown        ROBOTS_BLOCKED
  3   no answer (timeout, DNS, TLS, reset), WAF/challenge, 429   fetch_failed    unknown        CRAWL_FAILED
  4   3xx: the requested URL redirected (incl. loops)            crawled         non_indexable  REDIRECT
  5   4xx except 429 (401/403 from the origin, 404, 410 ...)     crawled         non_indexable  NON_200_STATUS
  6   5xx after the engine's retries (transient for 500-504)     crawled         non_indexable  NON_200_STATUS
  7   2xx other than 200 (204, 206 ...)                          crawled         non_indexable  NON_200_STATUS
  8   200 HTML that was not parsed                               crawled         unknown        UNKNOWN
  9   X-Robots-Tag noindex / none                                crawled         non_indexable  NOINDEX_HEADER
 10   meta robots noindex / none                                 crawled         non_indexable  NOINDEX_META
 11   canonical present but unusable                             crawled         indexable      CANONICAL_INVALID
 12   valid canonical pointing to another URL                    crawled         non_indexable  CANONICALIZED
 13   otherwise (non-HTML: header signals only)                  crawled         indexable      INDEXABLE

robots.txt stops crawling, not indexing (a disallowed URL can be indexed from links), so a robots-blocked page is
"unknown", never "non-indexable"; crawlability says why. A failed fetch is never a confirmed answer; a 3xx/4xx/5xx is.
Header and meta robots are both read. Search engines ignore an invalid canonical, so the page stays indexable and the
reason says why its canonical was not used.
"""
from __future__ import annotations

import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Optional

INDEXABLE, NON_INDEXABLE, UNKNOWN = "indexable", "non_indexable", "unknown"
STATUSES = (INDEXABLE, NON_INDEXABLE, UNKNOWN)
REASONS = ("INDEXABLE", "NOINDEX_META", "NOINDEX_HEADER", "ROBOTS_BLOCKED", "NON_200_STATUS", "REDIRECT",
           "CANONICALIZED", "CANONICAL_INVALID", "CRAWL_FAILED", "UNKNOWN")
LABELS = {
    "INDEXABLE": "Indexable",
    "NOINDEX_META": "noindex in meta robots",
    "NOINDEX_HEADER": "noindex in the X-Robots-Tag header",
    "ROBOTS_BLOCKED": "Blocked by robots.txt",
    "NON_200_STATUS": "Answers with a status other than 200",
    "REDIRECT": "Redirects to another address",
    "CANONICALIZED": "Canonical points to another page",
    "CANONICAL_INVALID": "Canonical is invalid (ignored by search engines)",
    "CRAWL_FAILED": "Could not be fetched (no answer or a block page)",
    "UNKNOWN": "Not inspected",
}
WAF_STATES = ("NONE", "ORIGIN_FORBIDDEN", "", None)
CRAWLED, ROBOTS_BLOCKED, FETCH_FAILED, PENDING = "crawled", "robots_blocked", "fetch_failed", "pending"
CRAWLABILITY = (CRAWLED, ROBOTS_BLOCKED, FETCH_FAILED, PENDING)
CRAWLABILITY_LABELS = {CRAWLED: "Crawled", ROBOTS_BLOCKED: "Blocked by robots.txt",
                       FETCH_FAILED: "Fetch failed (no answer, block page or 429)", PENDING: "Not fetched yet"}
TRANSIENT_5XX = (500, 502, 503, 504)


@dataclass(frozen=True)
class Indexability:
    status: str
    reason: str
    details: Dict[str, Any] = field(default_factory=dict)
    crawlability: str = CRAWLED

    @property
    def indexable(self) -> Optional[bool]:
        """True / False when confirmed, None when unknown."""
        return None if self.status == UNKNOWN else self.status == INDEXABLE

    def as_dict(self) -> Dict[str, Any]:
        return {"indexable": self.indexable, "status": self.status, "reason": self.reason, "label": LABELS[self.reason],
                "details": self.details, "crawlability": self.crawlability,
                "crawlability_label": CRAWLABILITY_LABELS[self.crawlability]}


def robots_tokens(values: Iterable[str]) -> set:
    """Directive tokens of meta robots values / X-Robots-Tag (which may be 'googlebot: noindex'; 'none' = noindex,
    nofollow). Same reading as the V5 SEO audit."""
    toks: set = set()
    for v in values:
        for part in str(v or "").lower().replace(";", ",").split(","):
            part = part.strip()
            if ":" in part and not part.startswith(("http:", "https:")):
                part = part.split(":", 1)[1].strip()
            if part:
                toks.add(part)
    if "none" in toks:
        toks |= {"noindex", "nofollow"}
    return toks


def _norm(u: str) -> str:
    try:
        from qcv5.crawler.url_normalizer import URLNormalizer
        return URLNormalizer.normalize(u)
    except Exception:                                       # noqa: BLE001
        return (u or "").strip()


def canonical_state(canonical: str, base_url: str, page_urls: Iterable[str], all_canonicals: Iterable[str] = ()) -> Dict[str, Any]:
    """'none' | 'self' | 'other' | 'invalid', with the resolved target. Several different canonicals on one page are
    invalid (search engines ignore them all), as is a non-http(s) or unparseable target."""
    raw = (canonical or "").strip()
    others = {(c or "").strip() for c in all_canonicals if (c or "").strip()}
    if not raw and not others:
        return {"state": "none", "target": ""}
    if not raw:
        raw = sorted(others)[0]
    try:
        target = urllib.parse.urljoin(base_url or "", raw)
        parts = urllib.parse.urlsplit(target)
    except ValueError:
        return {"state": "invalid", "target": raw[:500], "why": "unparseable"}
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return {"state": "invalid", "target": raw[:500], "why": "not an http(s) address"}
    resolved = {_norm(urllib.parse.urljoin(base_url or "", c)) for c in others | {raw}}
    if len(resolved) > 1:
        return {"state": "invalid", "target": target[:500], "why": "several different canonicals"}
    t = _norm(target)
    mine = {_norm(u) for u in page_urls if u}
    return {"state": "self" if t in mine else "other", "target": t[:500]}


def evaluate(*, crawl_state: Optional[str], http_status: Optional[int] = None, initial_http_status: Optional[int] = None,
             redirect_count: int = 0, url: str = "", final_url: str = "", robots_status: str = "", error_type: str = "",
             waf_status: str = "", content_type: str = "", parsed: bool = False, meta_robots: str = "",
             x_robots_tag: str = "", canonical: str = "", canonicals: Iterable[str] = (),
             robots_rule: str = "", redirect_chain: Iterable[Any] = ()) -> Indexability:
    """The one indexability evaluation (see the module docstring for the precedence)."""
    state = (crawl_state or "").upper()
    ev: Dict[str, Any] = {}
    if http_status is not None:
        ev["http_status"] = http_status
    if final_url and final_url != url:
        ev["final_url"] = final_url
    # 1 not fetched
    if state in ("", "PENDING"):
        return Indexability(UNKNOWN, "UNKNOWN", {**ev, "why": "not fetched in this check"}, PENDING)
    # 2 robots.txt: crawling is not allowed, so indexability is not known
    if (robots_status or "").upper() == "DISALLOWED" or (error_type or "").upper() == "ROBOTS_BLOCKED":
        return Indexability(UNKNOWN, "ROBOTS_BLOCKED", {**ev, "why": "not inspected (robots.txt)",
                                                        **({"robots_rule": robots_rule} if robots_rule else {})},
                            ROBOTS_BLOCKED)
    first = initial_http_status if initial_http_status is not None else http_status
    loop = (error_type or "") == "Redirect Loop"
    redirected = int(redirect_count or 0) > 0 or (first is not None and 300 <= first <= 399)
    # 3 no real answer from the page (a redirect loop did answer: row 4)
    waf = (waf_status or "").upper() or None
    if not (loop and redirected) and (http_status is None or http_status == 429 or waf not in WAF_STATES):
        return Indexability(UNKNOWN, "CRAWL_FAILED", {**ev, **({"error": error_type} if error_type else {}),
                                                      **({"rate_limited": True} if http_status == 429 else {}),
                                                      **({"waf": waf_status} if waf not in WAF_STATES else {})},
                            FETCH_FAILED)
    # 4 redirect
    if redirected or loop:
        d = {**ev, "initial_status": first, "final_url": final_url or "", "hops": int(redirect_count or 0)}
        if loop:
            d["loop"] = True
        if redirect_chain:
            d["chain"] = list(redirect_chain)[:10]
        return Indexability(NON_INDEXABLE, "REDIRECT", d, CRAWLED)
    # 5-7 any final status other than 200
    if http_status != 200:
        if 500 <= http_status <= 599:
            ev["transient"] = http_status in TRANSIENT_5XX
        return Indexability(NON_INDEXABLE, "NON_200_STATUS", ev, CRAWLED)
    ctype = (content_type or "").lower()
    html = not ctype or "html" in ctype
    header = robots_tokens([x_robots_tag])
    meta = robots_tokens([meta_robots]) if html else set()
    if x_robots_tag:
        ev["x_robots_tag"] = x_robots_tag[:300]
    if meta_robots:
        ev["meta_robots"] = meta_robots[:300]
    # 6 HTML not parsed (header signals can still be read)
    if html and not parsed and "noindex" not in header:
        return Indexability(UNKNOWN, "UNKNOWN", {**ev, "why": "the page was fetched but not parsed"})
    # 7 / 8 noindex
    if "noindex" in header:
        return Indexability(NON_INDEXABLE, "NOINDEX_HEADER", {**ev, "also_meta_noindex": "noindex" in meta})
    if "noindex" in meta:
        return Indexability(NON_INDEXABLE, "NOINDEX_META", ev)
    if not html:
        return Indexability(INDEXABLE, "INDEXABLE", {**ev, "content_type": content_type,
                                                     "note": "not an HTML page: only header signals were checked"})
    # 9 / 10 canonical
    cs = canonical_state(canonical, final_url or url, [url, final_url], canonicals)
    if cs["state"] == "invalid":
        return Indexability(INDEXABLE, "CANONICAL_INVALID", {**ev, "canonical": cs["target"], "why": cs.get("why")})
    if cs["state"] == "other":
        return Indexability(NON_INDEXABLE, "CANONICALIZED", {**ev, "canonical": cs["target"]})
    if cs["state"] == "self":
        ev["canonical"] = "self"
    return Indexability(INDEXABLE, "INDEXABLE", ev)


def from_row(r: Dict[str, Any]) -> Indexability:
    """Evaluate a coverage page row (on_page_source_pages LEFT JOIN on_page_seo_pages)."""
    def g(k: str, d: Any = None) -> Any:
        try:
            v = r[k]
        except (KeyError, IndexError):
            return d
        return d if v is None else v
    return evaluate(crawl_state=g("crawl_state"), http_status=g("http_status"), initial_http_status=g("initial_http_status"),
                    redirect_count=g("redirect_count", 0), url=g("url", ""), final_url=g("final_url", ""),
                    robots_status=g("robots_status", ""), error_type=g("error_type", ""), waf_status=g("waf_status", ""),
                    content_type=g("content_type", ""), parsed=g("seo_parsed", 0) == 1,
                    meta_robots=g("meta_robots", ""), x_robots_tag=g("x_robots_tag", ""),
                    canonical=g("canonical_href", ""), redirect_chain=_chain(g("redirect_chain", "")))


def _chain(v: Any) -> list:
    """The stored redirect chain (JSON text or a list) as a list of hops; [] when absent or unreadable."""
    if isinstance(v, list):
        return v
    if not v:
        return []
    try:
        import json
        out = json.loads(v)
        return out if isinstance(out, list) else []
    except (ValueError, TypeError):
        return []


SQL_FILTER = {INDEXABLE: "p.indexability = 'indexable'", NON_INDEXABLE: "p.indexability = 'non_indexable'",
              UNKNOWN: "p.indexability = 'unknown'"}
CRAWL_FILTER = {c: f"p.crawlability = '{c}'" for c in CRAWLABILITY}


async def summary(pool, run_id: int) -> Dict[str, Any]:
    """Page counts by indexability status and reason for one check (report data reads this, never its own formula).
    'not_recorded' counts pages of checks made before indexability was stored."""
    rows = await pool.fetch("""SELECT coalesce(indexability, 'not_recorded') AS status, coalesce(indexability_reason, '') AS reason,
                                      count(*) AS pages
                               FROM pages WHERE run_id = $1 GROUP BY 1, 2 ORDER BY 1, 3 DESC""", run_id)
    by_status: Dict[str, int] = {s: 0 for s in (*STATUSES, "not_recorded")}
    reasons = []
    for r in rows:
        by_status[r["status"]] = by_status.get(r["status"], 0) + r["pages"]
        if r["reason"]:
            reasons.append({"status": r["status"], "reason": r["reason"], "label": LABELS.get(r["reason"], r["reason"]),
                            "pages": r["pages"]})
    crawl = await pool.fetch("""SELECT coalesce(crawlability, 'not_recorded') AS c, count(*) AS pages
                                FROM pages WHERE run_id = $1 GROUP BY 1""", run_id)
    by_crawl: Dict[str, int] = {c: 0 for c in (*CRAWLABILITY, "not_recorded")}
    for r in crawl:
        by_crawl[r["c"]] = by_crawl.get(r["c"], 0) + r["pages"]
    return {"run_id": run_id, "total": sum(by_status.values()), "by_status": by_status, "reasons": reasons,
            "by_crawlability": by_crawl}
