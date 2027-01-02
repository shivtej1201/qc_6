"""Sitemap file audit summary (Sitemap Audit & Image Validation): what the sitemap extractor found about the sitemap
FILES of a check - how many were read, which failed and why, which break the sitemaps.org format or limits - kept with
the check (runs.options["_sitemap_audit"], small and bounded). The summary is
evidence only (it doesn't change which pages are checked); findings come from the per-file records below. A file QC couldn't read because the site blocked it, or the network gave no
answer, is "blocked" / "unreachable", never "not found".

Native findings (file_records / findings / judged): the per-file list of a whole-site check, kept next to the check
(runs/<id>/sitemap_files.json.gz), becomes findings about the sitemap FILES (subject = the sitemap's address) in the
existing finding / fix lifecycle. Only answers that are the site's own (404, unreadable XML, over the limits, repeats,
format problems) raise a finding; a refusal, a 5xx, a timeout or a network error raises nothing and its fixes are held."""
from typing import Any, Dict, List, Optional

MAX_DETAILS = 20                    # problem files kept with their details (the counts cover every file)
_OUTCOME = {"SITEMAP_HTTP_404": "not_found", "SITEMAP_HTTP_410": "not_found", "SITEMAP_XML_INVALID": "invalid", "SITEMAP_INVALID_XML": "invalid",
            "SITEMAP_EMPTY": "invalid", "SITEMAP_TOO_LARGE": "too_large", "SITEMAP_HTTP_5XX": "server_error",
            "BLOCKED_BY_TARGET_OR_WAF": "blocked", "SITEMAP_HTTP_403": "blocked", "SITEMAP_HTTP_429": "blocked",
            "SITEMAP_TIMEOUT": "unreachable", "SITEMAP_DNS_ERROR": "unreachable", "SITEMAP_SSL_ERROR": "unreachable",
            "SITEMAP_CONNECTION_ERROR": "unreachable",
            "SITEMAP_REJECTED": "rejected"}        # a child address the reader refused to fetch (never read)


def outcome(src: Dict[str, Any]) -> str:
    """ok | not_found (404 / 410) | invalid | too_large | server_error | blocked | unreachable | rejected (a child
    address that failed the safety check, not fetched) | failed (another HTTP status)."""
    if src.get("status") in ("PARSED", "INDEX_PARSED"):
        return "ok"
    return _OUTCOME.get(str(src.get("classification") or ""), "failed")


def summarise(res: Dict[str, Any]) -> Dict[str, Any]:
    files: List[Dict[str, Any]] = list(res.get("sitemap_sources") or [])
    counts: Dict[str, int] = {}
    for s in files:
        counts[outcome(s)] = counts.get(outcome(s), 0) + 1
    problems = [s for s in files if outcome(s) != "ok" or s.get("format_issues")]
    return {
        "files": len(files),
        "indexes": sum(1 for s in files if s.get("kind") == "INDEX" or s.get("status") == "INDEX_PARSED"),
        "outcomes": counts,
        "urls_listed": sum(int(s.get("urls_found") or 0) for s in files if s.get("status") == "PARSED"),
        "urls_extracted": int(res.get("total_urls_extracted") or 0),
        "duplicates": int(res.get("duplicate_count") or 0),
        "rejected": int(res.get("rejected_count") or 0),
        "format_issue_files": sum(1 for s in files if s.get("format_issues")),
        "complete": res.get("extraction_completeness") or ("COMPLETE" if res.get("complete") else "PARTIAL"),
        "details": [{"url": str(s.get("sitemap_url") or "")[:300], "parent": str(s.get("parent_sitemap_url") or "")[:300],
                     "depth": s.get("depth", 0), "outcome": outcome(s), "http_status": s.get("http_status"),
                     "urls": int(s.get("urls_found") or 0), "size_bytes": int(s.get("size_bytes") or 0),
                     "format_issues": [str(x)[:200] for x in list(s.get("format_issues") or [])[:8]],
                     "error": str(s.get("error_message") or "")[:200]}
                    for s in problems[:MAX_DETAILS]],
        "details_omitted": max(0, len(problems) - MAX_DETAILS),
    }


# ---- native findings (whole-site checks that read the sitemap) ------------------------------------------------------
SITEMAP_MAX_URLS = 50_000
SITEMAP_MAX_BYTES = 50 * 1024 * 1024
FILE_RULES = ("SITEMAP_UNAVAILABLE", "SITEMAP_TOO_LARGE", "SITEMAP_DUPLICATE_URLS", "SITEMAP_FORMAT_INVALID")
CONCLUSIVE = ("ok", "not_found", "invalid", "too_large")      # the site's own answer about the file
_CUT = ("Reached configured limit", "Exceeded maximum sitemap nesting depth")    # the reader stopped early


def _ext(v: Any) -> Optional[Dict[str, Any]]:
    from qc6 import ruleset_sitemap_checks
    return ruleset_sitemap_checks.compact(v)


def file_records(res: Dict[str, Any]) -> Dict[str, Any]:
    """Every sitemap file of one extraction, compact (no page lists), and whether the reader saw the whole tree."""
    files = []
    for s in res.get("sitemap_sources") or []:
        files.append({"url": str(s.get("sitemap_url") or ""), "parent": str(s.get("parent_sitemap_url") or ""),
                      "outcome": outcome(s), "http_status": s.get("http_status"),
                      "classification": str(s.get("classification") or ""),
                      "urls": int(s.get("urls_found") or 0), "size_bytes": int(s.get("size_bytes") or 0),
                      "duplicates": int(s.get("duplicates") or 0),
                      "format_issues": [str(x)[:300] for x in (s.get("format_issues") or [])],
                      "error": str(s.get("error_message") or "")[:300],
                      # for the inventory (additive: records of older checks don't have them)
                      "kind": {"INDEX": "index", "URLSET": "urlset"}.get(str(s.get("kind") or ""), ""),
                      "depth": int(s.get("depth") or 0),
                      "response_time_ms": s.get("response_time_ms"),
                      "content_type": str(s.get("content_type") or "")[:120],
                      "redirects": int(s.get("redirects") or 0),
                      "final_url": str(s.get("final_url") or "")[:2000],
                      "attempts": int(s.get("attempts") or 0),
                      "lastmod": {k: int((s.get("lastmod") or {}).get(k) or 0) for k in ("missing", "invalid", "future")}
                      if isinstance(s.get("lastmod"), dict) else None,
                      # image / video / news / hreflang entries and the ones that break them (qc6.ruleset_sitemap_checks)
                      "ext": _ext(s.get("extensions")),
                      "attempt_log": [{k: a.get(k) for k in ("attempt", "http_status", "ms", "result", "reason", "wait_s")}
                                      for a in (s.get("attempt_log") or [])[:5]]})
    cut = any(str(e).startswith(_CUT) for e in res.get("errors") or [])
    return {"files": files, "cut": cut}


def findings(rec: Dict[str, Any]) -> List[tuple]:
    """(rule, sitemap address, value, evidence) per problem; one finding per rule and file (no duplicates)."""
    out: List[tuple] = []
    seen = set()
    for f in rec.get("files") or []:
        url, o = f["url"], f["outcome"]
        if not url or o not in CONCLUSIVE:
            continue
        ev = {"component": "Sitemap", "sitemap": url, "parent": f.get("parent") or None, "outcome": o,
              "http_status": f.get("http_status"), "urls": f.get("urls"), "size_bytes": f.get("size_bytes")}
        got: List[tuple] = []
        if o == "not_found":
            got.append(("SITEMAP_UNAVAILABLE", f"HTTP {f.get('http_status') or 404}: the sitemap address doesn't exist"))
        if o == "invalid":
            got.append(("SITEMAP_FORMAT_INVALID", f"not a readable sitemap: {f.get('error') or f.get('classification')}"))
        if o == "too_large" and not f.get("size_bytes"):      # the download stopped at the limit: size unknown
            got.append(("SITEMAP_TOO_LARGE", f"over {SITEMAP_MAX_BYTES:,} bytes: QC stopped downloading at the limit "
                                             f"(limits: {SITEMAP_MAX_URLS:,} addresses, 50 MB)"))
        elif o == "too_large" or f.get("urls", 0) > SITEMAP_MAX_URLS or f.get("size_bytes", 0) > SITEMAP_MAX_BYTES:
            got.append(("SITEMAP_TOO_LARGE", f"{f.get('urls', 0):,} addresses, {f.get('size_bytes', 0):,} bytes "
                                             f"(limits: {SITEMAP_MAX_URLS:,} addresses, 50 MB)"))
        if o == "ok" and f.get("duplicates"):
            got.append(("SITEMAP_DUPLICATE_URLS", f"{f['duplicates']:,} addresses listed again (here or in an earlier "
                                                  "sitemap of this site)"))
        issues = [x for x in f.get("format_issues") or [] if "a sitemap file may list" not in x]   # TOO_LARGE says it
        if o == "ok" and issues:
            got.append(("SITEMAP_FORMAT_INVALID", "; ".join(issues)[:300]))
        for rule, value in got:
            if (rule, url) in seen:
                continue
            seen.add((rule, url))
            out.append((rule, url, value, {**ev, "detail": value,
                                           **({"format_issues": issues} if rule == "SITEMAP_FORMAT_INVALID" else {})}))
    return out


def judged(rec: Optional[Dict[str, Any]]) -> Dict[str, set]:
    """rule -> sitemap addresses this check decided (qc6.workers.coverage rule_pages). A rule left out is judged for every
    sitemap: the reader saw the whole tree and every file gave a conclusive answer, so a sitemap no longer listed is
    gone (its fixes are verified). No record (URL list, spot or resumed check, discovery not run): nothing judged."""
    if not rec or not rec.get("files"):
        return {r: set() for r in FILE_RULES}
    files = rec["files"]
    if not rec.get("cut") and all(f["outcome"] in CONCLUSIVE for f in files):
        return {}
    done = {f["url"] for f in files if f["outcome"] in CONCLUSIVE}
    out = {r: set(done) for r in FILE_RULES}
    if rec.get("cut"):                   # repeats are counted against the addresses read so far: unknown after a cut
        out["SITEMAP_DUPLICATE_URLS"] = set()
    return out


def save_records(rec: Optional[Dict[str, Any]], path: str) -> Optional[str]:
    if rec is None:
        return None
    import gzip
    import json
    import os
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(rec, f)
    return path


def load_records(path: Optional[str]) -> Optional[Dict[str, Any]]:
    if not path:
        return None
    import gzip
    import json
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None
