"""Sitemap file audit summary (Sitemap Audit & Image Validation): what the sitemap extractor found about the sitemap
FILES of a check - how many were read, which failed and why, which break the sitemaps.org format or limits - kept with
the check (runs.options["_sitemap_audit"], small and bounded). Evidence only: it raises no finding, changes no score and
doesn't change which pages are checked. A file QC couldn't read because the site blocked it, or the network gave no
answer, is "blocked" / "unreachable", never "not found"."""
from typing import Any, Dict, List

MAX_DETAILS = 20                    # problem files kept with their details (the counts cover every file)
_OUTCOME = {"SITEMAP_HTTP_404": "not_found", "SITEMAP_XML_INVALID": "invalid", "SITEMAP_INVALID_XML": "invalid",
            "SITEMAP_EMPTY": "invalid", "SITEMAP_TOO_LARGE": "too_large", "SITEMAP_HTTP_5XX": "server_error",
            "BLOCKED_BY_TARGET_OR_WAF": "blocked", "SITEMAP_HTTP_403": "blocked", "SITEMAP_HTTP_429": "blocked",
            "SITEMAP_TIMEOUT": "unreachable", "SITEMAP_DNS_ERROR": "unreachable", "SITEMAP_SSL_ERROR": "unreachable",
            "SITEMAP_CONNECTION_ERROR": "unreachable"}


def outcome(src: Dict[str, Any]) -> str:
    """ok | not_found | invalid | too_large | server_error | blocked | unreachable | failed (another HTTP status)."""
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
