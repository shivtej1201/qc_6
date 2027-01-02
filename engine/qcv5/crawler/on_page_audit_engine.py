import asyncio
import collections
import math
import concurrent.futures
import heapq
import itertools
import json
import os
import re
import sqlite3
import sys
import time
import urllib.parse
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import httpx
import psutil

from qcv5.crawler.classifier import Classifier
from qcv5.core.config import settings
from qcv5.crawler.diagnostics_403 import Diagnostics403
from qcv5.crawler.html_parser import Parser
from qcv5.crawler.http_pool import PerHostPoolTransport
from qcv5.crawler.safe_net import tls_verify
from qcv5.audit.seo_audit import SEO_COLUMNS, page_facts as seo_page_facts
from qcv5.crawler.status_classifier import StatusClassifier
from qcv5.crawler.url_normalizer import URLNormalizer
from qcv5.crawler.url_rules import DEFAULT as URL_RULES_DEFAULT, UrlRules
from qcv5.crawler.robots_rules import Robots

NON_HTTP_SCHEMES = {
    "mailto": "MAILTO",
    "tel": "TEL",
    "javascript": "JAVASCRIPT",
    "data": "DATA",
}

TYPE_PRIORITY = {
    "CANONICAL": 1,
    "HREFLANG": 2,
    "ANCHOR": 3,
    "AREA": 4,
    "IFRAME": 5,
    "LINK_META": 6,
    "META_REFRESH": 7,
    "SCRIPT": 8,
    "STYLESHEET": 9,
    "LINK_RESOURCE": 10,
    "CSS_RESOURCE": 11,
    "MEDIA": 12,
    "EMBED": 13,
    "SOCIAL_URL": 14,
    "JSONLD_URL": 15,
    "FORM": 16,
}
# URL categories that are recorded but never requested: a GET on a form endpoint is not a valid check
# (it may have side effects or answer 405 for a working POST target).
NOT_REQUESTED_TYPES = frozenset({"FORM"})
SECURITY_HEADERS = ("strict-transport-security", "content-security-policy", "x-content-type-options", "x-frame-options",
                    "referrer-policy", "permissions-policy")
CACHE_HEADERS = ("cache-control", "expires")
COOKIE_ATTRS = ("secure", "httponly", "samesite")
MAX_COOKIES = 20


def cookie_flags(values: Sequence[str]) -> str:
    """The response's cookies as 'name; Secure; HttpOnly; SameSite=Lax | other; SameSite=None' (at most MAX_COOKIES,
    500 characters): each cookie's name and its security attributes, never its value or other attributes."""
    out = []
    for v in list(values or ())[:MAX_COOKIES]:
        parts = [p.strip() for p in str(v).split(";")]
        name = parts[0].split("=", 1)[0].strip()[:60] if parts else ""
        if not name:
            continue
        flags = []
        for p in parts[1:]:
            k, _eq, val = p.partition("=")
            k = k.strip().lower()
            if k in ("secure", "httponly"):
                flags.append("Secure" if k == "secure" else "HttpOnly")
            elif k == "samesite":
                flags.append(f"SameSite={val.strip()[:10]}")
        out.append("; ".join([name.replace("|", "_")] + flags))
    return " | ".join(out)[:500]
# URL category groups used by reports and the link/resource split
NAVIGATION_TYPES = frozenset({"ANCHOR", "AREA", "IFRAME", "META_REFRESH", "EMBED"})
SEO_SIGNAL_TYPES = frozenset({"CANONICAL", "HREFLANG", "LINK_META", "SOCIAL_URL", "JSONLD_URL"})
RESOURCE_TYPES = frozenset({"SCRIPT", "STYLESHEET", "LINK_RESOURCE", "CSS_RESOURCE", "MEDIA"})
# Not checked at all: QC checks page URLs and image URLs only. Scripts, stylesheets, preloads, fonts and other
# code files found on a page are neither recorded nor requested (they cost requests and say nothing about pages).
SKIPPED_TYPES = frozenset({"SCRIPT", "STYLESHEET", "LINK_RESOURCE", "CSS_RESOURCE"})
ASSET_EXT_RE = re.compile(r"\.(?:css|js|mjs|cjs|jsx|ts|map|woff2?|ttf|otf|eot)$", re.I)


def is_skipped_asset(href: str, url_type: str) -> bool:
    if url_type in SKIPPED_TYPES:
        return True
    path = urllib.parse.urlsplit(href.strip()).path if "://" in href or href.startswith("/") else href.split("?", 1)[0].split("#", 1)[0]
    return bool(ASSET_EXT_RE.search(path or ""))


from qcv5.crawler.retry_policy import (RETRY_AFTER_CAP_SEC, RETRY_BASE_SEC, RETRY_CAP_SEC,  # noqa: E402,F401  (moved; re-exported)
                                       retry_after_seconds, retry_delay)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def registrable_domain(host: str) -> str:
    h = (host or "").lower().split(":")[0].strip(".")
    parts = h.split(".")
    if len(parts) >= 2:
        # Handle common 2-part ccSLDs like .co.in, .co.uk
        if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net", "gov", "edu") and len(parts[-1]) == 2:
            return ".".join(parts[-3:])
        return ".".join(parts[-2:])
    return h


def classify_and_normalize_discovered_url(
    raw_href: str,
    base_url: str,
    source_host: str,
) -> Dict[str, Any]:
    """
    Classify raw href syntax, resolve relative URLs against base_url,
    normalize HTTP(S) URLs per QC V5 URLNormalizer, and classify scope
    (INTERNAL, EXTERNAL, NON_HTTP, FRAGMENT).
    """
    href = (raw_href or "").strip()
    if not href:
        return {
            "valid": False,
            "url_syntax_type": "EMPTY",
            "found_url_scope": "NON_HTTP",
            "normalized_url": "",
            "is_http": False,
        }

    # Pure fragment
    if href.startswith("#"):
        return {
            "valid": True,
            "url_syntax_type": "FRAGMENT",
            "found_url_scope": "FRAGMENT",
            "normalized_url": href,
            "is_http": False,
        }

    # Explicit scheme check (before urljoin)
    scheme_match = re.match(r"^([a-zA-Z][a-zA-Z0-9+.-]*):", href)
    if scheme_match and not href.startswith("//"):
        scheme = scheme_match.group(1).lower()
        if scheme not in ("http", "https"):
            syntax = NON_HTTP_SCHEMES.get(scheme, "NON_HTTP_OTHER")
            return {
                "valid": True,
                "url_syntax_type": syntax,
                "found_url_scope": "NON_HTTP",
                "normalized_url": href[:500],
                "is_http": False,
                "non_http_scheme": scheme,
            }
        syntax_type = "ABSOLUTE"
    elif href.startswith("//"):
        syntax_type = "PROTOCOL_RELATIVE"
    elif href.startswith("/"):
        syntax_type = "ROOT_RELATIVE"
    else:
        syntax_type = "RELATIVE"

    # Resolve against base URL
    resolved = urllib.parse.urljoin(base_url, href)
    parsed = urllib.parse.urlsplit(resolved)
    if parsed.scheme.lower() not in ("http", "https"):
        return {
            "valid": True,
            "url_syntax_type": "NON_HTTP_OTHER",
            "found_url_scope": "NON_HTTP",
            "normalized_url": resolved[:500],
            "is_http": False,
            "non_http_scheme": parsed.scheme.lower() or "unknown",
        }

    norm = URLNormalizer.normalize(resolved)
    if not URLNormalizer.is_valid_http_url(norm):
        # e.g. "http://", "https://exa mple.com", bad port: recorded, never requested
        return {
            "valid": True,
            "url_syntax_type": syntax_type,
            "found_url_scope": "INVALID",
            "normalized_url": norm[:500],
            "is_http": False,
        }
    dest_host = (urllib.parse.urlsplit(norm).hostname or "").lower()
    src_host_clean = (source_host or "").lower()

    if dest_host == src_host_clean or (
        registrable_domain(dest_host) == registrable_domain(src_host_clean)
        and dest_host not in ("", "localhost")
    ):
        scope = "INTERNAL"
    else:
        scope = "EXTERNAL"

    return {
        "valid": True,
        "url_syntax_type": syntax_type,
        "found_url_scope": scope,
        "normalized_url": norm,
        "is_http": True,
    }


def _exclude(bucket: Dict[Tuple[str, str], Dict[str, Any]], raw: str, resolved: str, url_type: str, reason: str,
             loc: str) -> None:
    key = (resolved or raw, reason)
    rec = bucket.get(key)
    if rec is None:
        bucket[key] = {"found_url": raw[:1000], "normalized_url": (resolved or raw)[:1000], "url_type": url_type,
                       "reason": reason, "occurrence_count": 1, "location": loc or ""}
    else:
        rec["occurrence_count"] += 1


def _resolve(base: str, href: str) -> str:
    try:
        return urllib.parse.urljoin(base, href)
    except ValueError:
        return href


def extract_on_page_urls(
    source_page_url: str,
    final_source_url: str,
    html: str,
    rules: Optional[UrlRules] = None,
    listeners: Sequence[Any] = (),
    closers: Sequence[Any] = (),
) -> Tuple[int, List[Dict[str, Any]], Parser]:
    """
    Parse HTML with existing QC V5 Parser and return:
      (raw_occurrences_count, collapsed_per_page_relationships, parser)
    Identical normalized destinations on the same source page are collapsed into
    one relationship with occurrence_count, anchor_texts, link_types, and
    representative_location (Section 14).
    """
    base_url = final_source_url or source_page_url
    parser = Parser(base_url)
    if html and listeners:
        # PERF-1D: one tokenization for the V5 Parser and the caller's other parsers (html_tee.TeeParser); a V5 handler
        # error stops only the V5 Parser, as before. The listeners' own errors are in parser.tee.errors.
        from qcv5.crawler.html_tee import TeeParser
        parser.tee = TeeParser([parser, *listeners]).run(html, closers)
    elif html:
        try:
            parser.feed(html)
        except Exception:
            pass

    rules = rules or URL_RULES_DEFAULT
    all_elements = parser.get_all_on_page_urls()
    resolved_of: Dict[str, str] = {}
    meta_of: Dict[str, Dict[str, Any]] = {}
    excluded: Dict[Tuple[str, str], Dict[str, Any]] = {}
    raw_elements = []
    for el in all_elements:              # every URL found is reported or excluded with a reason: nothing disappears
        href = (el.get("href") or "").strip()
        ut = el.get("url_type", "ANCHOR")
        if href:                         # PERF-1D: urljoin once per distinct href on this page (pure)
            resolved = resolved_of.get(href)
            if resolved is None:
                resolved = resolved_of[href] = _resolve(parser.final_base_href, href)
        else:
            resolved = ""
        reason = rules.classify(href, ut, resolved) if href else "Empty URL"
        if reason:
            _exclude(excluded, href, resolved if resolved.lower().startswith(("http://", "https://")) else "", ut, reason,
                     el.get("component") or "")
        else:
            raw_elements.append(el)
    source_host = (urllib.parse.urlsplit(base_url).hostname or "").lower()

    # Collapse per normalized destination on this source page
    grouped: Dict[str, Dict[str, Any]] = {}
    for el in raw_elements:
        raw_href = (el.get("href") or "").strip()
        if not raw_href:
            continue
        meta = meta_of.get(raw_href)      # PERF-1D: once per distinct href on this page (pure; read-only below)
        if meta is None:
            meta = meta_of[raw_href] = classify_and_normalize_discovered_url(raw_href, parser.final_base_href, source_host)
        if not meta["valid"] or not meta["normalized_url"]:
            _exclude(excluded, raw_href, "", el.get("url_type", "ANCHOR"), "Invalid URL", el.get("component") or "")
            continue

        norm_key = meta["normalized_url"]

        el_type = el.get("url_type", "ANCHOR")
        anchor_text = " ".join((el.get("text") or "").split())[:250]
        rel = (el.get("rel") or "").strip()
        hreflang = (el.get("hreflang") or "").strip()
        loc = el.get("component") or "Content Section"

        if norm_key not in grouped:
            grouped[norm_key] = {
                "found_url": raw_href[:1000],
                "normalized_found_url": norm_key,
                "found_url_type": el_type,
                "url_syntax_type": meta["url_syntax_type"],
                "found_url_scope": meta["found_url_scope"],
                "is_http": meta["is_http"],
                "non_http_scheme": meta.get("non_http_scheme", ""),
                "anchor_text": anchor_text,
                "anchor_texts": [anchor_text] if anchor_text else [],
                "link_types": [el_type],
                "rel": rel,
                "hreflang": hreflang,
                "link_title": el.get("title") or "",
                "link_target": el.get("target") or "",
                "occurrence_count": 1,
                "representative_location": loc,
            }
        else:
            rec = grouped[norm_key]
            rec["occurrence_count"] += 1
            if el_type not in rec["link_types"]:
                rec["link_types"].append(el_type)
            if TYPE_PRIORITY.get(el_type, 99) < TYPE_PRIORITY.get(rec["found_url_type"], 99):
                rec["found_url_type"] = el_type
            if anchor_text and anchor_text not in rec["anchor_texts"] and len(rec["anchor_texts"]) < 10:
                rec["anchor_texts"].append(anchor_text)
            if not rec["anchor_text"] and anchor_text:
                rec["anchor_text"] = anchor_text
            if not rec["rel"] and rel:
                rec["rel"] = rel
            if not rec["hreflang"] and hreflang:
                rec["hreflang"] = hreflang
            for f, k in (("link_title", "title"), ("link_target", "target")):   # first non-empty, as rel
                if not rec[f] and el.get(k):
                    rec[f] = el[k]

    out = list(grouped.values())
    for rec in out:
        # requested unless EVERY occurrence on this page is a not-requested type (e.g. only a form action)
        rec["not_requested"] = bool(rec["is_http"] and set(rec["link_types"]) <= NOT_REQUESTED_TYPES)
    parser.excluded_urls = list(excluded.values())
    parser.discovered_url_count = len(all_elements)
    raw_count = sum(r["occurrence_count"] for r in out)          # = found - excluded (checked in the report)
    return raw_count, out, parser


from qcv5.audit.image_sniff import IMAGE_SNIFF_BYTES, SNIFFABLE_TYPES, describe as describe_image, sniff as sniff_image  # noqa: E402
from qcv5.audit import image_inspect  # noqa: E402

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".avif", ".svg", ".bmp", ".ico", ".tif", ".tiff", ".jfif")


def classify_image_url(raw: str, base_url: str, source_host: str) -> Dict[str, Any]:
    """Image classification reusing the URL normalizer + scope rules:
    image_type: HTTP_IMAGE | HTTPS_IMAGE | NON_HTTP_IMAGE | INVALID_IMAGE
    internal_external: INTERNAL_IMAGE | EXTERNAL_IMAGE ('' when not an HTTP image)."""
    raw = (raw or "").strip()
    scheme_match = re.match(r"^([a-zA-Z][a-zA-Z0-9+.-]*):", raw)
    if scheme_match and not raw.startswith("//") and scheme_match.group(1).lower() not in ("http", "https"):
        return {"image_type": "NON_HTTP_IMAGE", "internal_external": "", "normalized": raw[:300], "is_http": False}
    try:
        resolved = urllib.parse.urljoin(base_url, raw)
    except ValueError:
        return {"image_type": "INVALID_IMAGE", "internal_external": "", "normalized": raw[:300], "is_http": False}
    if not URLNormalizer.is_valid_http_url(resolved):
        return {"image_type": "INVALID_IMAGE", "internal_external": "", "normalized": resolved[:300], "is_http": False}
    norm = URLNormalizer.normalize(resolved)
    host = (urllib.parse.urlsplit(norm).hostname or "").lower()
    src = (source_host or "").lower()
    internal = host == src or (registrable_domain(host) == registrable_domain(src) and host not in ("", "localhost"))
    return {
        "image_type": "HTTPS_IMAGE" if norm.lower().startswith("https:") else "HTTP_IMAGE",
        "internal_external": "INTERNAL_IMAGE" if internal else "EXTERNAL_IMAGE",
        "normalized": norm,
        "is_http": True,
    }


def extract_on_page_images(parser: Parser, source_host: str, rules: Optional[UrlRules] = None) -> Tuple[int, List[Dict[str, Any]]]:
    """
    Collapse the parser's image occurrences per (normalized image URL, alt_present, alt_text):
    the same image with the same alt on one page is ONE relationship with occurrence_count and all
    attribute sources; a different alt text on the same page is a separate SEO relationship.
    Validation is later deduplicated by normalized image URL only (alt is never part of that key).
    """
    rules = rules or URL_RULES_DEFAULT
    raw_list = parser.all_on_page_images
    grouped: Dict[Tuple[str, Any, str], Dict[str, Any]] = {}
    excluded: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for el in raw_list:
        raw = (el.get("src") or "").strip()
        if not raw:
            _exclude(excluded, "", "", "IMAGE", "Empty URL", el.get("component") or "")
            continue
        meta = classify_image_url(raw, parser.final_base_href, source_host)
        reason = rules.classify(raw, "IMAGE", meta["normalized"]) if meta["is_http"] else None
        if reason and reason not in ("JS", "CSS", "Font", "Source map"):     # tracking pixels, analytics beacons
            _exclude(excluded, raw, meta["normalized"], "IMAGE", reason, el.get("component") or "")
            continue
        key = (meta["normalized"], el.get("alt_present"), el.get("alt_text") or "")
        rec = grouped.get(key)
        if rec is None:
            grouped[key] = {
                "image_url": raw[:1000],
                "normalized_image_url": meta["normalized"],
                "image_type": meta["image_type"],
                "internal_external": meta["internal_external"],
                "is_http": meta["is_http"],
                "attribute_sources": [el["attribute_source"]],
                "alt_present": el.get("alt_present"),
                "alt_text": el.get("alt_text") or "",
                "width": el.get("width") or "",
                "height": el.get("height") or "",
                "loading": el.get("loading") or "",
                "title_attr": el.get("title") or "",
                "decoding": el.get("decoding") or "",
                "fetchpriority": el.get("fetchpriority") or "",
                "sizes": el.get("sizes") or "",
                "occurrence_count": 1,
                "representative_location": el.get("component") or "",
            }
        else:
            rec["occurrence_count"] += 1
            if el["attribute_source"] not in rec["attribute_sources"]:
                rec["attribute_sources"].append(el["attribute_source"])
            for f in ("width", "height", "loading", "decoding", "fetchpriority", "sizes"):
                if not rec[f] and el.get(f):
                    rec[f] = el[f]
            if not rec["title_attr"] and el.get("title"):
                rec["title_attr"] = el["title"]
    parser.excluded_images = list(excluded.values())
    parser.discovered_image_count = len(raw_list)
    return sum(r["occurrence_count"] for r in grouped.values()), list(grouped.values())


def classify_http_outcome(
    initial_status: Optional[int],
    final_status: Optional[int],
    redirect_count: int,
    error_type: str,
    error_message: str,
    robots_allowed: bool,
    ssrf_safe: bool,
    waf_diag: Optional[Dict[str, Any]],
) -> Tuple[str, str, str, str, str]:
    """
    Returns (terminal_state, status_bucket, status_classification, remark, waf_status)
      terminal_state in ('VALIDATED', 'FAILED', 'BLOCKED', 'TIMED_OUT')
      status_bucket in ('2xx', '3xx', '4xx', '5xx', 'Timeout', 'DNS/Network', 'SSL',
                        'Robots blocked', 'WAF blocked', 'Other errors')
    """
    if not ssrf_safe:
        return (
            "BLOCKED",
            "Other errors",
            "Blocked (SSRF)",
            "Blocked (SSRF) — Unsafe or Prohibited Destination",
            "NONE",
        )

    if not robots_allowed:
        return (
            "BLOCKED",
            "Robots blocked",
            "ROBOTS_BLOCKED",
            "ROBOTS_BLOCKED — Disallowed by robots.txt",
            "NONE",
        )

    if error_type:
        if error_type == "Timeout":
            return ("TIMED_OUT", "Timeout", "Timeout",
                    f"Timeout — {error_message.split(':')[0][:140]}" if error_message else "Timeout — Request Timed Out", "NONE")
        if error_type in ("DNS Error", "Connection Error", "Network Error"):
            return (
                "FAILED",
                "DNS/Network",
                error_type,
                f"{error_type} — {error_message[:140] if error_message else 'Network failure'}",
                "NONE",
            )
        if error_type == "SSL Error":
            return (
                "FAILED",
                "SSL",
                "SSL Error",
                f"SSL Error — {error_message[:140] if error_message else 'TLS handshake failed'}",
                "NONE",
            )
        if error_type == "Redirect Loop":
            return (
                "FAILED",
                "Other errors",
                "Redirect Loop",
                "Redirect Loop / Excessive Redirects",
                "NONE",
            )
        if error_type in ("Redirect Without Location", "Invalid Redirect Target"):
            return (
                "FAILED",
                "Other errors",
                error_type,
                f"{error_type} — {error_message[:140] if error_message else 'broken redirect'}",
                "NONE",
            )
        return (
            "FAILED",
            "Other errors",
            error_type,
            f"{error_type} — {error_message[:140] if error_message else 'Crawl error'}",
            "NONE",
        )

    cat = StatusClassifier.classify(final_status or 0)
    waf_status = "NONE"

    if waf_diag:
        waf_cls = waf_diag.get("classification", "")
        if waf_cls in ("CDN_WAF_BLOCKED_OR_CHALLENGED", "BOT_DETECTION_CHALLENGE", "RATE_LIMITED"):
            waf_status = waf_cls
            if final_status == 429:
                return (
                    "BLOCKED",
                    "WAF blocked",
                    "Rate Limited",
                    "429 Rate Limited — CDN/WAF or Origin Throttling",
                    waf_status,
                )
            return (
                "BLOCKED",
                "WAF blocked",
                "CDN_WAF_BLOCKED_OR_CHALLENGED",
                f"403 CDN_WAF_BLOCKED_OR_CHALLENGED — {waf_diag.get('what_happened', 'Blocked by CDN/WAF')[:120]}",
                waf_status,
            )
        elif waf_cls:
            waf_status = waf_cls

    if redirect_count > 0 or (initial_status is not None and 300 <= initial_status <= 399):
        init_code = initial_status if initial_status is not None else 301
        if final_status is not None and 200 <= final_status <= 299:
            return (
                "VALIDATED",
                "3xx",
                f"Redirect -> {cat}",
                f"{init_code} Redirect -> {final_status} OK (Redirected but Healthy)",
                waf_status,
            )
        if final_status is not None and 400 <= final_status <= 499:
            return (
                "VALIDATED",
                "3xx",
                f"Redirect -> {cat}",
                f"{init_code} Redirect -> {final_status} {cat} (Redirected to Broken URL)",
                waf_status,
            )
        if final_status is not None and 500 <= final_status <= 599:
            return (
                "VALIDATED",
                "3xx",
                f"Redirect -> {cat}",
                f"{init_code} Redirect -> {final_status} Server Error (Redirected to Server Error)",
                waf_status,
            )
        return ("VALIDATED", "3xx", f"Redirect -> {cat}", f"{init_code} Redirect -> {final_status} {cat}", waf_status)

    if final_status is not None and 200 <= final_status <= 299:
        return ("VALIDATED", "2xx", cat, f"{final_status} OK — Working", waf_status)

    if final_status is not None and 400 <= final_status <= 499:
        if final_status == 404:
            remark = "404 Not Found — Broken URL"
        elif final_status == 410:
            remark = "410 Gone — Permanently Removed"
        elif final_status == 403:
            remark = "403 HTTP_403 — Origin Forbidden"
            return ("VALIDATED", "4xx", "HTTP_403", remark, waf_status or "ORIGIN_FORBIDDEN")
        elif final_status == 429:
            return ("BLOCKED", "WAF blocked", "Rate Limited", "429 Rate Limited — Edge/Origin Rate Limit", "RATE_LIMITED")
        else:
            remark = f"{final_status} {cat} — Client Error"
        return ("VALIDATED", "4xx", cat, remark, waf_status)

    if final_status is not None and 500 <= final_status <= 599:
        return ("VALIDATED", "5xx", cat, f"{final_status} Server Error — Origin Failure", waf_status)

    return ("FAILED", "Other errors", cat or "Unknown", f"Unexpected HTTP Status ({final_status})", waf_status)


from qcv5.core.request_errors import classify_request_exception, describe_request_exception  # noqa: E402
from qcv5.audit.on_page_schema import ON_PAGE_IMAGE_ALTERS, ON_PAGE_IMAGE_SCHEMA_SQL, ensure_on_page_image_schema  # noqa: E402,F401


class AdaptiveLimit:
    """A semaphore whose size can change while requests wait on it. Each host gets one; its size follows the
    host's answer time so that requests in flight = agreed rate x answer time (Little's law). The rate limits
    (pacemaker / host budget) still decide how many requests leave per second, so a slow site is not hit harder,
    it just stops being starved by a fixed number of slots."""

    def __init__(self, limit: int):
        self.limit = max(1, int(limit))
        self.active = 0
        self._waiters: "collections.deque[asyncio.Future]" = collections.deque()

    def set_limit(self, n: int) -> None:
        self.limit = max(1, int(n))
        self._wake()

    def _wake(self) -> None:
        while self._waiters and self.active < self.limit:
            f = self._waiters.popleft()
            if not f.done():
                self.active += 1
                f.set_result(None)

    async def __aenter__(self):
        if self.active < self.limit and not self._waiters:
            self.active += 1
            return self
        f = asyncio.get_running_loop().create_future()
        self._waiters.append(f)
        try:
            await f
        except asyncio.CancelledError:
            if f.done() and not f.cancelled():         # the slot was granted just before the cancel: give it back
                self.active -= 1
                self._wake()
            else:
                try:
                    self._waiters.remove(f)
                except ValueError:
                    pass
            raise
        return self

    async def __aexit__(self, *exc):
        self.active -= 1
        self._wake()
        return False


TRANSIENT_BUCKETS = ("Timeout", "DNS/Network", "SSL")
NET_RETRIES = 2                 # transport failures (DNS, connect, reset, timeout) are retried at least this often
CIRCUIT_FAILS = 8              # transport failures in a row before another host's circuit opens
CIRCUIT_OPEN_SEC = 60.0
# End-of-crawl second check of transient failures (PERF-FU-02). It is waiting, not work: a URL that never answers holds
# its slot for every attempt's long timeout. It used to be 8 at a time over all hosts, so 51 dead URLs took 1,076 s.
# Now each host gets at most the crawl's own minimum in-flight limit for it (the site: source_concurrency; any other
# host: per_host_concurrency), and RECHECK_CONCURRENCY over all hosts. Every request still waits for the site's pace /
# the host's budget and their cooldowns, and the host's in-flight limit, exactly as in the crawl. QC6_RECHECK_CONCURRENCY=8
# with QC6_RECHECK_PER_HOST=8 is the old schedule.
RECHECK_CONCURRENCY = max(1, int(os.environ.get("QC6_RECHECK_CONCURRENCY", "32") or 32))
RECHECK_PER_HOST = max(0, int(os.environ.get("QC6_RECHECK_PER_HOST", "0") or 0))   # 0: the crawl's floor for the host
RECHECKED_MARK = "on a second check"     # in the remark of a URL already checked twice (kept over a restart)


class _Stopped(Exception):
    """A request given up because the run is pausing / stopping (the item stays PENDING for resume)."""


class HostRateBudget:
    """
    Independent request budget for a non-primary host (e.g. an image CDN behind its own WAF).
    Same semantics as the primary pacemaker: strict 1/rps spacing (no bursts), lock-free slot
    reservation, cooldown epoch so no herd after a pause; WAF/rate-limit responses from THIS host
    step only THIS budget down 15% and pause it; healthy responses raise it gradually to max_rps.
    """

    def __init__(self, name: str, rps: float, max_rps: Optional[float] = None, min_rps: float = 1.0,
                 cooldown_sec: float = 60.0, waf_threshold: int = 5, step: float = 0.25, window: int = 2000):
        self.name = name
        self.rps = float(rps)
        self.max_rps = float(max_rps or rps)
        self.min_rps = min(float(min_rps), self.rps)
        self.cooldown_sec = cooldown_sec
        self.waf_threshold = max(1, int(waf_threshold))
        self.step, self.window = step, max(1, int(window))
        self._next = 0.0
        self._epoch = 0
        self._gate = asyncio.Event()
        self._gate.set()
        self._consecutive_waf = 0
        self._ok = 0
        self.requests = 0
        self.waf_events = 0
        self.cooldowns = 0
        self._cooldown_task: Optional[asyncio.Task] = None

    async def acquire(self):
        while True:
            await self._gate.wait()
            epoch = self._epoch
            now = time.monotonic()
            interval = 1.0 / max(0.1, self.rps)
            slot = self._next if self._next > now else now
            self._next = slot + interval
            if slot > now:
                await asyncio.sleep(slot - now)
            if self._gate.is_set() and epoch == self._epoch:
                self.requests += 1
                return

    def note_ok(self):
        self._consecutive_waf = 0
        self._ok += 1
        if self._ok >= self.window and self.rps < self.max_rps:
            self.rps = min(self.max_rps, round(self.rps + self.step, 2))
            self._ok = 0

    def note_waf(self):
        self.waf_events += 1
        self._consecutive_waf += 1
        if self._consecutive_waf >= self.waf_threshold and self._gate.is_set():
            self._gate.clear()
            self._epoch += 1
            self.cooldowns += 1
            old = self.rps
            self.rps = max(self.min_rps, round(self.rps * 0.85, 2))
            self._consecutive_waf = 0
            self._ok = 0
            print(f"[HOST COOLDOWN {self.name} #{self.cooldowns}] {old} -> {self.rps} req/s, pausing {self.cooldown_sec:.0f}s", flush=True)
            self._cooldown_task = asyncio.get_running_loop().create_task(self._cooldown())

    async def _cooldown(self):
        try:
            await asyncio.sleep(self.cooldown_sec)
        finally:
            self._next = time.monotonic()
            self._gate.set()

    def snapshot(self) -> Dict[str, Any]:
        return {"rps": self.rps, "max_rps": self.max_rps, "requests": self.requests,
                "waf_events": self.waf_events, "cooldowns": self.cooldowns}


class RobotsCache:
    """Async per-host robots.txt fetcher & cache (RFC 9309 matching, see robots_rules)."""

    AGENT = "QC-Audit"

    def __init__(self, allow_local: bool = False, before_fetch=None):
        self.allow_local = allow_local
        self._cache: Dict[str, Optional[Robots]] = {}
        self._notes: Dict[str, str] = {}
        self.raw: Dict[str, Dict[str, Any]] = {}   # origin -> {"url", "status", "text", "bytes", "error"} (for QC's robots.txt checks)
        self._locks: Dict[str, asyncio.Lock] = {}
        # Optional async hook(url) awaited before the robots.txt GET (used to charge
        # primary-domain robots fetches to the shared primary rate budget).
        self.before_fetch = before_fetch
        self.fetch_count = 0
        self.last_reason = ""

    async def _load(self, client: httpx.AsyncClient, origin: str) -> None:
        robots_url = f"{origin}/robots.txt"
        if not URLNormalizer.is_safe_url(robots_url, allow_local=self.allow_local):
            self._cache[origin], self._notes[origin] = None, "robots.txt not fetched (address not allowed)"
            return
        try:
            if self.before_fetch is not None:
                await self.before_fetch(robots_url)
            self.fetch_count += 1
            url, r = robots_url, None
            for _ in range(5):                      # RFC 9309: follow at least five redirects
                r = await client.get(url, timeout=8.0)
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    nxt = urllib.parse.urljoin(url, r.headers["location"])
                    if not URLNormalizer.is_safe_url(nxt, allow_local=self.allow_local):
                        break
                    url = nxt
                    continue
                break
            if r is not None:
                body = r.content or b""
                self.raw[origin] = {"url": url, "status": r.status_code, "bytes": len(body),
                                    "text": r.text[:600_000] if r.status_code == 200 else "", "error": ""}
            if r is not None and r.status_code == 200 and r.text:
                self._cache[origin], self._notes[origin] = Robots(r.text), url
            else:                                   # 4xx: no rules (RFC 9309); 5xx / other: not treated as a block
                code = r.status_code if r is not None else "?"
                self._cache[origin], self._notes[origin] = None, f"robots.txt answered {code}: no rules applied"
        except Exception as e:
            self.raw[origin] = {"url": robots_url, "status": None, "bytes": 0, "text": "", "error": type(e).__name__}
            self._cache[origin], self._notes[origin] = None, f"robots.txt unreachable ({type(e).__name__}): no rules applied"

    async def check(self, client: httpx.AsyncClient, url: str) -> Tuple[bool, str]:
        """(allowed, why) — why names the deciding rule and the robots.txt when blocked."""
        if not getattr(settings, "RESPECT_ROBOTS", True):
            return True, ""
        parsed = urllib.parse.urlsplit(url)
        origin = f"{parsed.scheme}://{parsed.netloc}".lower()
        if origin not in self._cache:
            # Check-and-create has no await in between, so it is atomic on the event loop:
            # exactly one Lock per origin, and exactly one robots.txt GET per origin.
            if origin not in self._locks:
                self._locks[origin] = asyncio.Lock()
            async with self._locks[origin]:
                if origin not in self._cache:
                    await self._load(client, origin)
        rb = self._cache.get(origin)
        if rb is None:
            return True, ""
        try:
            ok, rule = rb.check(url, self.AGENT)
        except Exception:
            return True, ""
        return ok, ("" if ok else f"'{rule}' in {self._notes.get(origin) or origin + '/robots.txt'}")

    async def can_fetch(self, client: httpx.AsyncClient, url: str) -> bool:
        return (await self.check(client, url))[0]


# One definition of a crawl's figures (docs/implementation/PHASE_1_TECHNICAL_DESIGN.md 9.8), used by the live progress,
# the run summary and the end-of-run invariant. Crawlability of an inventory row:
#   pending         not fetched yet
#   robots_blocked  disallowed by robots.txt, no request sent (robots_status DISALLOWED)
#   fetch_failed    request sent, no usable answer: no HTTP status, a WAF / challenge page, or 429
#   crawled         an HTTP answer was received
CRAWLABILITY_SQL = """CASE
    WHEN crawl_state = 'PENDING' THEN 'pending'
    WHEN COALESCE(robots_status, '') = 'DISALLOWED' THEN 'robots_blocked'
    WHEN COALESCE(error_type, '') = 'Redirect Loop' AND (COALESCE(redirect_count, 0) > 0
         OR COALESCE(initial_http_status, 0) BETWEEN 300 AND 399) THEN 'crawled'
    WHEN initial_http_status IS NULL OR http_status IS NULL OR http_status = 429
         OR COALESCE(waf_status, 'NONE') NOT IN ('NONE', 'ORIGIN_FORBIDDEN', '') THEN 'fetch_failed'
    ELSE 'crawled' END"""


def crawl_figures(conn: sqlite3.Connection, job_id: str) -> Dict[str, Any]:
    """URLs discovered / pending / blocked / fetched / failed / HTTP errors / audited, deepest depth, seeds, and the
    accounting invariant (discovered = pending + blocked + fetched)."""
    has_seo = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'on_page_seo_pages'").fetchone()
    r = conn.execute(f"""
        SELECT COUNT(*),
               COALESCE(SUM(c = 'pending'), 0), COALESCE(SUM(c = 'robots_blocked'), 0),
               COALESCE(SUM(c = 'fetch_failed'), 0), COALESCE(SUM(c = 'crawled'), 0),
               COALESCE(SUM(c = 'crawled' AND http_status >= 400), 0),
               MAX(CASE WHEN c NOT IN ('pending', 'robots_blocked') THEN COALESCE(crawl_depth, 0) END),
               COALESCE(SUM(COALESCE(discovery_source, '') <> 'link'), 0),
               COALESCE(SUM(response_time_ms), 0)
          FROM (SELECT {CRAWLABILITY_SQL} AS c, http_status, crawl_depth, discovery_source, response_time_ms
                  FROM on_page_source_pages WHERE job_id = ?)""", (job_id,)).fetchone()
    total, pending, blocked, failed, crawled, http_err, deepest, seeds, ms = r
    audited = conn.execute("SELECT COUNT(*) FROM on_page_seo_pages WHERE job_id = ?", (job_id,)).fetchone()[0] if has_seo else 0
    fetched = int(failed) + int(crawled)
    return {"urls_discovered": int(total), "pages_pending": int(pending), "pages_blocked": int(blocked),
            "pages_fetched": fetched, "pages_failed": int(failed), "pages_http_error": int(http_err),
            "pages_audited": int(audited), "deepest_depth": None if deepest is None else int(deepest),
            "seeds": int(seeds), "_ms": float(ms or 0),
            "accounting_ok": int(total) == int(pending) + int(blocked) + fetched}


class _ScopedRules:
    """Spider mode: navigation links on the site's own hosts that fall outside the crawl scope are excluded like any
    other excluded URL (on_page_excluded_urls, reason "Outside the crawl scope"): recorded, never requested."""
    REASON = "Outside the crawl scope"

    def __init__(self, base: UrlRules, hosts: Set[str], scope_reason, on_reject=None):
        self.base, self.hosts, self.scope_reason, self.on_reject = base, hosts, scope_reason, on_reject

    def classify(self, href: str, url_type: str, resolved: str = "") -> Optional[str]:
        r = self.base.classify(href, url_type, resolved)
        if r or url_type not in NAVIGATION_TYPES or not resolved.lower().startswith(("http://", "https://")):
            return r
        try:
            host = (urllib.parse.urlsplit(resolved).hostname or "").lower()
            if (not self.hosts or host in self.hosts) and self.scope_reason(URLNormalizer.normalize(resolved)):
                if self.on_reject is not None:
                    self.on_reject()
                return self.REASON
        except Exception:                                  # noqa: BLE001
            return None
        return None


class OnPageAuditEngine:
    """
    Production QC V5 Complete On-Page URL Extraction + Status Audit Engine.
    Integrates directly into existing QC V5 SQLite WAL DB, Classifier, Parser,
    StatusClassifier, URLNormalizer, Diagnostics403, robots.txt, and polite
    Akamai throttling/cooldown recovery.
    """

    def __init__(
        self,
        db_path: str = settings.DB_FILE,
        job_id: Optional[str] = None,
        job_name: str = "QC V5 On-Page URL Extraction + Status Audit",
        allow_local: bool = False,
        primary_domain: str = "",                 # the site being checked; always passed by the caller
        target_rps: float = 8.0,
        min_rps: float = 3.0,
        max_rps: float = 10.0,
        source_concurrency: int = 10,
        dest_concurrency: int = 20,
        per_host_concurrency: int = 6,
        akamai_cooldown_sec: float = 120.0,
        max_retries: Optional[int] = None,
        connect_timeout: Optional[float] = None,
        read_timeout: Optional[float] = None,
        batch_size: int = 250,
        progress_json_path: Optional[str] = None,
        max_source_bytes: int = 5 * 1024 * 1024,
        # ---- performance / adaptive-control tunables (defaults are conservative) ----
        parse_workers: int = 2,
        flush_interval_sec: float = 1.0,
        reconcile_interval_sec: float = 900.0,
        progress_interval_sec: float = 2.0,
        rps_increase_step: float = 0.25,
        rps_increase_window: int = 2000,
        waf_cooldown_threshold: int = 5,
        probe_url: Optional[str] = None,
        probe_interval_sec: float = 45.0,
        http2: bool = False,
        keepalive_expiry: float = 30.0,
        discard_body_limit: int = 256 * 1024,
        primary_hosts: Optional[List[str]] = None,
        audit_images: bool = True,
        audit_seo: bool = True,
        image_concurrency: int = 10,
        image_discard_body_limit: int = 64 * 1024,
        max_connections: Optional[int] = None,
        host_budgets: Optional[Dict[str, Any]] = None,
        host_budget_cooldown_sec: float = 60.0,
    ):
        self.db_path = db_path
        self.job_id = job_id or str(uuid.uuid4())
        self.job_name = job_name
        self.allow_local = allow_local
        self.primary_domain = primary_domain.lower()
        self.target_rps = target_rps
        self.min_rps = min_rps
        self.max_rps = max_rps
        self.source_concurrency = max(1, min(source_concurrency, settings.PER_DOMAIN_CONCURRENCY))
        self.dest_concurrency = max(1, min(dest_concurrency, settings.LINK_AUDIT_CONCURRENCY))
        self.per_host_concurrency = max(1, min(per_host_concurrency, settings.LINK_AUDIT_PER_HOST_CONCURRENCY))
        self.akamai_cooldown_sec = akamai_cooldown_sec
        self.max_retries = settings.MAX_RETRIES if max_retries is None else max_retries
        self.connect_timeout = settings.CONNECT_TIMEOUT if connect_timeout is None else connect_timeout
        self.read_timeout = settings.READ_TIMEOUT if read_timeout is None else read_timeout
        self.batch_size = batch_size
        self.progress_json_path = progress_json_path
        self.max_source_bytes = max(64 * 1024, int(max_source_bytes))

        self.parse_workers = max(1, int(parse_workers))
        self.flush_interval_sec = flush_interval_sec
        self.reconcile_interval_sec = reconcile_interval_sec
        self.progress_interval_sec = progress_interval_sec
        self.rps_increase_step = rps_increase_step
        self.rps_increase_window = max(1, int(rps_increase_window))
        self.waf_cooldown_threshold = max(1, int(waf_cooldown_threshold))
        self.probe_url = probe_url
        self.probe_interval_sec = probe_interval_sec
        self.http2 = http2
        self.keepalive_expiry = keepalive_expiry
        self.discard_body_limit = discard_body_limit
        self.primary_hosts = {h.lower().strip() for h in (primary_hosts or []) if h and h.strip()}
        self.audit_images = audit_images
        self.audit_seo = audit_seo
        self.image_concurrency = max(1, int(image_concurrency))
        # requests in flight per host follow the host's answer time (see AdaptiveLimit); caps keep it sane
        self.primary_inflight_cap = 128
        self.other_host_rps = 8.0
        self.other_inflight_cap = 24
        self._host_lat: Dict[str, float] = {}
        self._recheck_items: List[Tuple[str, str, Dict[str, Any]]] = []
        self._breaker: Dict[str, Dict[str, Any]] = {}
        self._rechecking = False
        self.image_discard_body_limit = image_discard_body_limit
        self.max_connections = max_connections
        # Per-host budgets: {"assets.example.com": 10} or {".cdn.example": {"rps": 8, "max_rps": 12}}
        # (a leading '.' matches the domain and all its subdomains). Primary hosts always use the primary budget.
        self.host_budgets: Dict[str, HostRateBudget] = {}
        for key, cfg in (host_budgets or {}).items():
            cfg = cfg if isinstance(cfg, dict) else {"rps": float(cfg)}
            k = key.lower().strip()
            self.host_budgets[k] = HostRateBudget(
                k, cfg["rps"], cfg.get("max_rps"), cfg.get("min_rps", 1.0),
                cfg.get("cooldown_sec", host_budget_cooldown_sec), waf_cooldown_threshold,
                rps_increase_step, rps_increase_window)

        # ---- Image registry (separate cache from page/link validation) ----
        self._img_state: Dict[str, str] = {}
        self._img_inflight: Dict[str, asyncio.Future] = {}
        self._img_seen: Set[str] = set()
        self._img_outstanding = 0
        self._img_q: Optional[asyncio.Queue] = None
        self._img_idle: Optional[asyncio.Event] = None
        self._w_img_cache: Dict[str, str] = {}
        self._img_mirror: Dict[str, Any] = {}
        self._img_rels_discovered = 0
        self._source_seeded: Set[str] = set()

        # ---- Spider mode (off by default: sitemap / URL-list behaviour is unchanged) ----
        # In-scope internal navigation links of a parsed 2xx HTML page become source pages of the same inventory
        # (on_page_source_pages), fetched and audited like any seed. See docs/implementation/PHASE_1_TECHNICAL_DESIGN.md.
        self.spider = False
        self.spider_max_depth: Optional[int] = None      # deepest crawl depth fetched (None: no limit)
        self.spider_max_pages: int = 300_000              # most rows in the inventory, seeds included
        self.spider_hosts: Set[str] = set()               # hosts that may become crawl targets
        self.spider_filter = None                         # optional hook(url) -> rejection reason | None (crawl scope)
        self.spider_key = None                            # optional hook(url) -> duplicate key (default: the URL)
        self._spider_keys: Dict[str, Tuple[int, str]] = {}   # key -> (depth, normalized url) for every inventory row
        self._spider_heap: List[Tuple[int, int, Dict[str, Any]]] = []
        self._spider_unfetched: Dict[str, Dict[str, Any]] = {}
        self._spider_seq = 0
        self._spider_rows = 0
        self._spider_next_id = 0
        self._spider_stats: Counter = Counter()
        self._spider_depth_now = 0
        self._spider_depth_max = 0
        self._spider_fetched: Set[str] = set()            # normalized URLs whose fetch started (this run or before)
        self._spider_uncommitted = 0                      # admitted PENDING rows not yet committed by the writer
        self._spider_extra: List[Dict[str, Any]] = []     # writer: admissions without a parent packet (final pass)
        self._spider_flush_out: Tuple[List[Dict[str, Any]], int] = ([], 0)
        self._spider_lowered_after_fetch = 0              # a fetched page found again closer to a seed
        self._spider_resumed = False                      # this run continues a crawl that already fetched pages
        self._spider_queue_ms: List[float] = []           # commit -> fetch start, bounded reservoir

        self.classifier = Classifier()
        self.robots = RobotsCache(allow_local=allow_local, before_fetch=self._pace_if_primary)
        self.conn: Optional[sqlite3.Connection] = None

        # Primary-domain polite pacemaker & Akamai cooldown gate.
        # ONE authoritative budget: source fetches, destination validations, every redirect hop
        # and robots.txt fetches to primary hosts all reserve slots from the same virtual clock.
        self._next_slot_ts = 0.0
        self._cooldown_epoch = 0
        self._cooldown_lock = asyncio.Lock()
        self._cooldown_gate = asyncio.Event()
        self._cooldown_gate.set()
        self.consecutive_waf = 0
        self.cooldown_count = 0
        self._window_ok = 0
        self._stop_requested = False

        # ---- Destination registry (in-memory front of on_page_validation_cache) ----
        # normalized_url -> terminal validation_state for every URL whose result is known
        self._dest_state: Dict[str, str] = {}
        # normalized_url -> Future owned by the single queued/in-flight validation of that URL
        self._inflight: Dict[str, asyncio.Future] = {}
        # referenced destinations that are also still-pending sitemap sources: the source
        # fetch will satisfy them, so they are NOT sent to the destination queue
        self._awaiting_source: Dict[str, str] = {}
        self._pending_source_norms: Set[str] = set()
        self._dest_outstanding = 0
        self._bg_tasks: Set[asyncio.Task] = set()

        # ---- Writer-owned exact mirror of persisted state (replaces hot-path COUNT/GROUP BY) ----
        self._w_cache: Dict[str, List[Any]] = {}
        self._mirror: Dict[str, Any] = {}
        self._mirror_dirty = False
        self._rels_discovered = 0
        self._run_rel_base = 0
        self._run_sources_done = 0
        self._job_status = "RUNNING"
        self._write_q: Optional[asyncio.Queue] = None
        self._dest_q: Optional[asyncio.Queue] = None
        self._dest_idle: Optional[asyncio.Event] = None

        self.metrics: Dict[str, Any] = self._new_metrics()

        # Per-host semaphores for external & secondary hosts
        self._host_sems: Dict[str, asyncio.Semaphore] = {}
        self._host_sem_lock = asyncio.Lock()

        # In-memory job-scoped validation cache tracking (loaded from DB on resume)
        self._seen_http_dests: Set[str] = set()

    def _connect_db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=15000;")
        conn.execute("PRAGMA cache_size=-131072;")
        conn.execute("PRAGMA temp_store=MEMORY;")
        self._ensure_schema(conn)
        return conn

    def _ensure_schema(self, conn: sqlite3.Connection):
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS uploads (
                id TEXT PRIMARY KEY,
                filename TEXT,
                mode TEXT,
                status TEXT,
                created_at TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                upload_id TEXT,
                sheet_name TEXT,
                total_records INTEGER DEFAULT 0,
                processed_records INTEGER DEFAULT 0,
                status TEXT DEFAULT 'QUEUED',
                worker_id TEXT,
                lease_expires_at TIMESTAMP,
                created_at TIMESTAMP,
                updated_at TIMESTAMP,
                force_recheck BOOLEAN DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS url_results (
                normalized_url TEXT PRIMARY KEY,
                original_url TEXT,
                initial_status_code INTEGER,
                final_status_code INTEGER,
                status TEXT,
                final_url TEXT,
                redirect_count INTEGER,
                redirect_chain TEXT,
                response_time_ms REAL,
                content_type TEXT,
                content_length INTEGER,
                error_type TEXT,
                error_message TEXT,
                check_method TEXT,
                browser_verified TEXT,
                page_type TEXT,
                business TEXT,
                classification_method TEXT,
                checked_at TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS source_classifications (
                source_url TEXT PRIMARY KEY,
                page_type TEXT,
                business TEXT,
                classification_method TEXT,
                tag_1 TEXT,
                tag_2 TEXT,
                diagnostic_notes TEXT,
                classified_at TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS on_page_audit_jobs (
                job_id TEXT PRIMARY KEY,
                name TEXT,
                status TEXT DEFAULT 'QUEUED',
                source_pages_total INTEGER DEFAULT 0,
                source_pages_pending INTEGER DEFAULT 0,
                source_pages_completed INTEGER DEFAULT 0,
                source_pages_failed INTEGER DEFAULT 0,
                source_pages_blocked INTEGER DEFAULT 0,
                source_pages_timed_out INTEGER DEFAULT 0,
                source_pages_explicitly_excluded INTEGER DEFAULT 0,
                url_occurrences_extracted INTEGER DEFAULT 0,
                url_relationships_discovered INTEGER DEFAULT 0,
                url_relationships_persisted INTEGER DEFAULT 0,
                explicitly_excluded_relationships INTEGER DEFAULT 0,
                unique_destination_urls INTEGER DEFAULT 0,
                unique_http_destinations INTEGER DEFAULT 0,
                unique_http_destinations_validated INTEGER DEFAULT 0,
                unique_http_destinations_failed INTEGER DEFAULT 0,
                unique_http_destinations_blocked INTEGER DEFAULT 0,
                unique_http_destinations_timed_out INTEGER DEFAULT 0,
                unique_http_destinations_excluded INTEGER DEFAULT 0,
                new_http_validations INTEGER DEFAULT 0,
                reused_http_validations INTEGER DEFAULT 0,
                cache_freshness_hours REAL DEFAULT 24.0,
                created_at TIMESTAMP,
                updated_at TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS on_page_source_pages (
                job_id TEXT NOT NULL,
                source_page_url TEXT NOT NULL,
                source_page_id TEXT NOT NULL,
                source_sitemap TEXT DEFAULT '',
                source_sitemap_number INTEGER DEFAULT 0,
                normalized_source_url TEXT NOT NULL,
                crawl_state TEXT DEFAULT 'PENDING',
                initial_http_status INTEGER,
                http_status INTEGER,
                final_url TEXT,
                redirect_count INTEGER DEFAULT 0,
                redirect_chain TEXT DEFAULT '[]',
                content_type TEXT DEFAULT '',
                response_time_ms REAL DEFAULT 0.0,
                error_type TEXT DEFAULT '',
                error_message TEXT DEFAULT '',
                robots_status TEXT DEFAULT 'PENDING',
                waf_status TEXT DEFAULT 'NONE',
                business TEXT DEFAULT 'NEEDS_REVIEW',
                language TEXT DEFAULT 'UNKNOWN',
                page_type TEXT DEFAULT 'NEEDS_REVIEW',
                classification_method TEXT DEFAULT '',
                raw_occurrences_count INTEGER DEFAULT 0,
                relationships_count INTEGER DEFAULT 0,
                remark TEXT DEFAULT '',
                checked_at TIMESTAMP,
                PRIMARY KEY (job_id, source_page_url)
            );
            CREATE INDEX IF NOT EXISTS idx_opsp_state ON on_page_source_pages(job_id, crawl_state);
            CREATE INDEX IF NOT EXISTS idx_opsp_id ON on_page_source_pages(job_id, source_page_id);

            CREATE TABLE IF NOT EXISTS on_page_validation_cache (
                job_id TEXT NOT NULL,
                normalized_url TEXT NOT NULL,
                url_scope TEXT NOT NULL,
                validation_state TEXT DEFAULT 'PENDING',
                initial_http_status INTEGER,
                http_status INTEGER,
                final_url TEXT,
                redirect_count INTEGER DEFAULT 0,
                redirect_chain TEXT DEFAULT '[]',
                response_time_ms REAL DEFAULT 0.0,
                content_type TEXT DEFAULT '',
                status_bucket TEXT DEFAULT 'PENDING',
                status_classification TEXT DEFAULT 'Pending',
                remark TEXT DEFAULT 'Pending Validation',
                error_type TEXT DEFAULT '',
                error_message TEXT DEFAULT '',
                robots_status TEXT DEFAULT 'ALLOWED',
                waf_status TEXT DEFAULT 'NONE',
                first_seen_source_url TEXT DEFAULT '',
                reuse_count INTEGER DEFAULT 0,
                referenced INTEGER DEFAULT 1,
                checked_at TIMESTAMP,
                PRIMARY KEY (job_id, normalized_url)
            );
            CREATE INDEX IF NOT EXISTS idx_opvc_state ON on_page_validation_cache(job_id, referenced, validation_state);
            CREATE INDEX IF NOT EXISTS idx_opvc_bucket ON on_page_validation_cache(job_id, status_bucket);

            CREATE TABLE IF NOT EXISTS on_page_link_relationships (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                source_page_url TEXT NOT NULL,
                source_page_status INTEGER,
                source_page_final_url TEXT,
                found_url TEXT NOT NULL,
                normalized_found_url TEXT NOT NULL,
                found_url_type TEXT NOT NULL,
                url_syntax_type TEXT NOT NULL,
                found_url_scope TEXT NOT NULL,
                anchor_text TEXT DEFAULT '',
                anchor_texts TEXT DEFAULT '[]',
                link_types TEXT DEFAULT '[]',
                rel TEXT DEFAULT '',
                hreflang TEXT DEFAULT '',
                occurrence_count INTEGER DEFAULT 1,
                representative_location TEXT DEFAULT '',
                business TEXT DEFAULT 'NEEDS_REVIEW',
                language TEXT DEFAULT 'UNKNOWN',
                page_type TEXT DEFAULT 'NEEDS_REVIEW',
                validation_source TEXT NOT NULL,
                remark TEXT DEFAULT '',
                extracted_at TIMESTAMP,
                UNIQUE (job_id, source_page_url, normalized_found_url)
            );
            -- idx_oplr_job(job_id) dropped: the UNIQUE (job_id, source_page_url, normalized_found_url) index serves it
            DROP INDEX IF EXISTS idx_oplr_job;
            CREATE INDEX IF NOT EXISTS idx_oplr_dest ON on_page_link_relationships(job_id, normalized_found_url);
            CREATE INDEX IF NOT EXISTS idx_oplr_scope ON on_page_link_relationships(job_id, found_url_scope);
            CREATE INDEX IF NOT EXISTS idx_oplr_valsrc ON on_page_link_relationships(job_id, validation_source);
        """)
        conn.commit()
        try:
            conn.execute("ALTER TABLE on_page_validation_cache ADD COLUMN referenced INTEGER DEFAULT 1")
            conn.commit()
        except Exception:
            pass
        # every URL / image found on a page that isn't reported, with the reason (nothing disappears silently)
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS on_page_excluded_urls (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                source_page_url TEXT NOT NULL,
                kind TEXT NOT NULL,              -- url | image
                found_url TEXT NOT NULL,
                normalized_url TEXT NOT NULL,
                url_type TEXT NOT NULL,
                reason TEXT NOT NULL,            -- JS, CSS, Google Tag Manager, Analytics, CleverTap, Invalid URL ...
                occurrence_count INTEGER DEFAULT 1,
                location TEXT DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_opex_page ON on_page_excluded_urls(job_id, source_page_url);
            CREATE INDEX IF NOT EXISTS idx_opex_reason ON on_page_excluded_urls(job_id, reason);
        """)
        for col in ("discovered_url_count", "excluded_url_occurrences", "discovered_image_count", "excluded_image_occurrences"):
            try:
                conn.execute(f"ALTER TABLE on_page_source_pages ADD COLUMN {col} INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass
        # crawl depth (link hops from the nearest seed), how the page was found (homepage | sitemap | supplied | link)
        # and the page whose link found it. Old working files get the columns on open (depth 0, source '').
        for col, decl in (("crawl_depth", "INTEGER DEFAULT 0"), ("discovery_source", "TEXT DEFAULT ''"),
                          ("discovered_from", "TEXT DEFAULT ''")):
            try:
                conn.execute(f"ALTER TABLE on_page_source_pages ADD COLUMN {col} {decl}")
            except sqlite3.OperationalError:
                pass
        # spider admission key (qc6.url_lists.dedup_key): unique per job, so the database itself refuses a second row for
        # the same page whatever the in-memory state; '' = not keyed (rows of crawls without spider mode)
        try:
            conn.execute("ALTER TABLE on_page_source_pages ADD COLUMN dedup_key TEXT DEFAULT ''")
        except sqlite3.OperationalError:
            pass
        conn.execute("CREATE INDEX IF NOT EXISTS idx_opsp_norm ON on_page_source_pages(job_id, normalized_source_url)")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_opsp_dedup ON on_page_source_pages(job_id, dedup_key) "
                     "WHERE dedup_key <> ''")
        conn.commit()
        ensure_on_page_image_schema(conn)

    def initialize_inventory(self, source_entries: List[Dict[str, Any]]) -> str:
        """
        Seed authoritative source-page inventory into SQLite idempotently (safe on resume!).
        Each entry needs at least {'original_url': ..., 'normalized_url': ...}
        and optionally 'source_sitemap', 'source_sitemap_number'.
        """
        if self.conn is None:
            self.conn = self._connect_db()

        now = utc_now_iso()
        total = len(source_entries)

        existing = self.conn.execute(
            "SELECT job_id FROM on_page_audit_jobs WHERE job_id = ?", (self.job_id,)
        ).fetchone()

        if not existing:
            upload_id = str(uuid.uuid4())
            with self.conn:
                self.conn.execute(
                    "INSERT OR IGNORE INTO uploads (id, filename, mode, status, created_at) VALUES (?, ?, ?, ?, ?)",
                    (upload_id, f"{self.job_name}.json", "on_page_audit", "PROCESSING", now),
                )
                self.conn.execute(
                    "INSERT OR IGNORE INTO jobs (id, upload_id, sheet_name, total_records, processed_records, status, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (self.job_id, upload_id, self.job_name, total, 0, "QUEUED", now, now),
                )
                self.conn.execute(
                    "INSERT INTO on_page_audit_jobs (job_id, name, status, source_pages_total, source_pages_pending, created_at, updated_at) "
                    "VALUES (?, ?, 'QUEUED', ?, ?, ?, ?)",
                    (self.job_id, self.job_name, total, total, now, now),
                )

                rows = []
                for idx, entry in enumerate(source_entries, 1):
                    orig = (entry.get("original_url") or entry.get("url") or "").strip()
                    norm = (entry.get("normalized_url") or URLNormalizer.normalize(orig)).strip()
                    rows.append((
                        self.job_id,
                        orig,
                        f"SRC_{idx:06d}",
                        entry.get("source_sitemap", ""),
                        int(entry.get("source_sitemap_number", 0) or 0),
                        norm,
                        URLNormalizer.detect_language(orig).upper() or "UNKNOWN",
                        int(entry.get("crawl_depth", 0) or 0),
                        str(entry.get("discovery_source") or ""),
                    ))
                    if len(rows) >= 5000:
                        self.conn.executemany(
                            """
                            INSERT OR IGNORE INTO on_page_source_pages (
                                job_id, source_page_url, source_page_id, source_sitemap,
                                source_sitemap_number, normalized_source_url, language, crawl_depth, discovery_source
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            rows,
                        )
                        rows.clear()
                if rows:
                    self.conn.executemany(
                        """
                        INSERT OR IGNORE INTO on_page_source_pages (
                            job_id, source_page_url, source_page_id, source_sitemap,
                            source_sitemap_number, normalized_source_url, language, crawl_depth, discovery_source
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        rows,
                    )

        self.sync_job_counters()
        return self.job_id

    @staticmethod
    def _new_metrics() -> Dict[str, Any]:
        return {
            "started_monotonic": time.monotonic(),
            "http_requests": 0,              # every network request incl. redirect hops & retries
            "primary_requests": 0,           # requests charged to the shared primary budget
            "source_fetches": 0,             # source pages fetched (final attempts + WAF requeues)
            "dest_validations": 0,           # destination validations that hit the network
            "dest_validations_skipped_cached": 0,
            "source_seeded_validations": 0,  # destinations satisfied by a source-page fetch
            "status_counts": Counter(),
            "status_403": 0,
            "status_429": 0,
            "waf_events": 0,
            "timeouts": 0,
            "network_errors": 0,
            "latencies_ms": [],              # bounded reservoir
            "db_flushes": 0,
            "db_flush_ms": [],               # bounded reservoir
            "db_rows_written": 0,
            "write_q_peak": 0,
            "dest_q_peak": 0,
            "parse_q_peak": 0,
            "reconciliations": 0,
            "reconciliation_mismatches": 0,
            "rss_peak_mb": 0.0,
            "cpu_samples": [],
            "rps_history": [],
            "requests_by_kind": Counter(),         # network requests: source / url / image / robots / probe
            "primary_requests_by_kind": Counter(),  # of which charged to the primary budget
            "image_validations": 0,
            "image_validations_skipped_cached": 0,
            "robots_blocked": 0,
        }

    @staticmethod
    def _reservoir_add(lst: List[float], v: float, cap: int = 20000):
        if len(lst) < cap:
            lst.append(v)
        else:
            lst[int(time.monotonic() * 1e6) % cap] = v

    def _is_primary_host(self, url: str) -> bool:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if not host:
            return False
        if host in self.primary_hosts:
            return True
        return bool(self.primary_domain) and (
            host == self.primary_domain or host.endswith("." + self.primary_domain)
        )

    def _is_heavy_host(self, host: str) -> bool:
        """Hosts the crawler sends sustained traffic to (primary hosts, hosts with their own rate budget)."""
        host = (host or "").lower().strip("[]")
        if not host:
            return False
        if host in self.primary_hosts or (self.primary_domain and (
                host == self.primary_domain or host.endswith("." + self.primary_domain))):
            return True
        return any(host == k or (k.startswith(".") and (host == k[1:] or host.endswith(k)))
                   for k in self.host_budgets)

    def _budget_for(self, url: str) -> Optional["HostRateBudget"]:
        if not self.host_budgets or self._is_primary_host(url):
            return None
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        b = self.host_budgets.get(host)
        if b is not None:
            return b
        for k, b in self.host_budgets.items():
            if k.startswith(".") and (host == k[1:] or host.endswith(k)):
                return b
        return None

    async def _get_host_sem(self, url: str) -> asyncio.Semaphore:
        host = (urllib.parse.urlsplit(url).hostname or "unknown").lower()
        sem = self._host_sems.get(host)
        if sem is not None:
            return sem
        async with self._host_sem_lock:
            if host not in self._host_sems:
                cap = self.source_concurrency if self._is_primary_host(url) else self.per_host_concurrency
                self._host_sems[host] = AdaptiveLimit(cap)
            return self._host_sems[host]

    def _note_latency(self, url: str, ms: float) -> None:
        """Running answer time per host; resizes that host's in-flight limit to rate x time (x1.3 headroom)."""
        host = (urllib.parse.urlsplit(url).hostname or "unknown").lower()
        old = self._host_lat.get(host)
        lat = ms if old is None else old * 0.8 + ms * 0.2
        self._host_lat[host] = lat
        sem = self._host_sems.get(host)
        if sem is None or not hasattr(sem, "set_limit"):
            return
        if self._is_primary_host(url):
            rate, floor, cap = self.target_rps, self.source_concurrency, self.primary_inflight_cap
        else:
            hb = self._budget_for(url)
            rate, floor, cap = (hb.rps if hb else self.other_host_rps), self.per_host_concurrency, self.other_inflight_cap
        want = int(math.ceil(rate * lat / 1000.0 * 1.3)) + 2
        sem.set_limit(max(floor, min(cap, want)))

    async def _acquire_primary_pace(self):
        """
        Reserve the next slot on the single primary-domain virtual clock (strict spacing of
        1/target_rps, no burst allowance).

        - No lock: the read-modify-write of _next_slot_ts contains no await, so it is atomic
          on the event loop (the old _pace_lock only added an extra scheduling hop per request).
        - No busy waiting: one asyncio.sleep until the reserved slot.
        - No thundering herd after cooldown: a slot reserved before/while a cooldown started is
          void (epoch check); the waiter re-reserves after the gate reopens, and the cooldown
          resets the clock, so released workers leave one interval apart instead of all at once.
        """
        while True:
            await self._cooldown_gate.wait()
            epoch = self._cooldown_epoch
            now = time.monotonic()
            # robots.txt Crawl-delay (set by the caller as crawl_delay seconds) is a floor on the spacing
            interval = max(1.0 / max(0.5, self.target_rps), float(getattr(self, "crawl_delay", 0.0) or 0.0))
            slot = self._next_slot_ts if self._next_slot_ts > now else now
            self._next_slot_ts = slot + interval
            wait_s = slot - now
            if wait_s > 0:
                await asyncio.sleep(wait_s)
            if self._cooldown_gate.is_set() and epoch == self._cooldown_epoch:
                m = self.metrics
                m["primary_requests"] += 1
                sec = int(time.monotonic())            # measured peak: requests released in one wall-clock second
                if sec == m.get("_peak_sec"):
                    m["_peak_cnt"] += 1
                else:
                    m["_peak_sec"], m["_peak_cnt"] = sec, 1
                if m["_peak_cnt"] > m.get("peak_primary_rps_1s", 0):
                    m["peak_primary_rps_1s"] = m["_peak_cnt"]
                return

    async def _pace_if_primary(self, url: str):
        self.metrics["requests_by_kind"]["robots"] += 1
        if self._is_primary_host(url):
            await self._acquire_primary_pace()
            self.metrics["primary_requests_by_kind"]["robots"] += 1

    def _note_primary_ok(self):
        """Adaptive increase (shared by source + destination traffic: same edge, same budget)."""
        self.consecutive_waf = 0
        self._window_ok += 1
        if self._window_ok >= self.rps_increase_window and self.target_rps < self.max_rps:
            old = self.target_rps
            self.target_rps = min(self.max_rps, round(self.target_rps + self.rps_increase_step, 2))
            self._window_ok = 0
            self.metrics["rps_history"].append((round(time.monotonic() - self.metrics["started_monotonic"], 1), old, self.target_rps, "increase"))

    def _note_primary_waf(self) -> bool:
        """Returns True when the existing consecutive-WAF threshold says a cooldown must start."""
        self.consecutive_waf += 1
        self.metrics["waf_events"] += 1
        return self.consecutive_waf >= self.waf_cooldown_threshold

    async def _sleep_unless_stopped(self, seconds: float) -> bool:
        """Sleep, but wake at once when the run is paused / cancelled. True = stop requested."""
        ev = getattr(self, "_stop_ev", None)
        if self._stop_requested:
            return True
        if ev is None:
            await asyncio.sleep(seconds)
            return self._stop_requested
        try:
            await asyncio.wait_for(ev.wait(), timeout=seconds)
            return True
        except asyncio.TimeoutError:
            return self._stop_requested

    async def _wait_for_primary_ready(self, client: httpx.AsyncClient, initial_wait: bool = False):
        if not self.probe_url and (not self.primary_domain or self.primary_domain in ("127.0.0.1", "localhost")):
            return
        if initial_wait and self.akamai_cooldown_sec > 0:
            print(f"[COOLDOWN] Waiting {self.akamai_cooldown_sec:.0f}s for Akamai edge window reset...", flush=True)
            if await self._sleep_unless_stopped(self.akamai_cooldown_sec):
                return
        probe_url = self.probe_url or (f"https://{self.primary_domain}/robots.txt" if self.primary_domain.startswith("www.") else f"https://www.{self.primary_domain}/robots.txt")
        for attempt in range(1, 12):
            if self._stop_requested:                 # pause / cancel: don't keep probing
                return
            try:
                self.metrics["http_requests"] += 1
                self.metrics["requests_by_kind"]["probe"] += 1
                r = await client.get(probe_url, timeout=10.0)
                # The edge is open unless it refuses us (403 / 429 / 503) or the server is failing: a site with no
                # robots.txt answers 404, which still means requests get through (V6 probes the site's own robots.txt).
                if r.status_code < 500 and r.status_code not in (403, 429):
                    print(f"[READY] Primary edge open ({probe_url} -> {r.status_code} on probe #{attempt})", flush=True)
                    return
                print(f"[COOLDOWN] Probe #{attempt}: HTTP {r.status_code}; waiting {self.probe_interval_sec:.0f}s...", flush=True)
            except Exception as e:
                print(f"[COOLDOWN] Probe #{attempt} error: {e}; waiting {self.probe_interval_sec:.0f}s...", flush=True)
            if await self._sleep_unless_stopped(self.probe_interval_sec):
                return

    async def _trigger_primary_cooldown(self, client: httpx.AsyncClient):
        if not self._cooldown_gate.is_set():
            await self._cooldown_gate.wait()
            return
        async with self._cooldown_lock:
            if not self._cooldown_gate.is_set():
                return
            self._cooldown_gate.clear()
            self._cooldown_epoch += 1
            self.cooldown_count += 1
            old_rps = self.target_rps
            self.target_rps = max(self.min_rps, round(self.target_rps * 0.85, 2))
            self.consecutive_waf = 0
            self._window_ok = 0
            self.metrics["rps_history"].append((round(time.monotonic() - self.metrics["started_monotonic"], 1), old_rps, self.target_rps, "cooldown"))
            print(
                f"\n[AKAMAI COOLDOWN #{self.cooldown_count}] Stepping target_rps {old_rps} -> {self.target_rps} req/s...",
                flush=True,
            )
            try:
                await self._wait_for_primary_ready(client, initial_wait=True)
            finally:
                self._next_slot_ts = time.monotonic()
                self._cooldown_gate.set()

    async def _discard_body(self, resp: httpx.Response, limit: Optional[int] = None):
        """
        Destination checks do not need the body. Drain small bodies as raw (still-compressed)
        bytes so the keep-alive connection can be reused without paying gzip decode; for large
        or unbounded bodies (PDFs, media) stop early and let httpx close the connection instead
        of downloading megabytes. The HTTP status is already authoritative at this point.
        """
        limit = self.discard_body_limit if limit is None else limit
        try:
            cl = resp.headers.get("content-length")
            if cl and cl.isdigit() and int(cl) > limit:
                return
            n = 0
            async for chunk in resp.aiter_raw():
                n += len(chunk)
                if n > limit:
                    return
        except Exception:
            return

    async def fetch_url_manual_redirects(
        self,
        client: httpx.AsyncClient,
        url: str,
        need_body: bool = True,
        max_hops: int = 10,
        kind: str = "url",
        timeout: Optional[httpx.Timeout] = None,
        discard_limit: Optional[int] = None,
        sniff_head: Optional[bool] = None,
        inspect_body: bool = False,
    ) -> Dict[str, Any]:
        """
        Fetch URL with:
        - SSRF validation on initial URL and every redirect hop
        - Per-host robots.txt check
        - Polite Akamai pacing on primary domain (every primary hop is charged to the budget)
        - Manual hop-by-hop redirects with loop detection
        - Bounded retries with backoff on transient 429/502/503/504/network errors
        - Diagnostics403 WAF classification
        - need_body=False: body is not downloaded/decoded except for 403/429 diagnostics
        """
        # 1. SSRF validation
        if not URLNormalizer.is_safe_url(url, allow_local=self.allow_local):
            term, bkt, scls, rem, waf_st = classify_http_outcome(
                None, None, 0, "", "", True, False, None
            )
            return {
                "terminal_state": term,
                "initial_http_status": None,
                "http_status": None,
                "final_url": url,
                "redirect_count": 0,
                "redirect_chain": [],
                "response_time_ms": 0.0,
                "content_type": "",
                "status_bucket": bkt,
                "status_classification": scls,
                "remark": rem,
                "error_type": "Blocked (SSRF)",
                "error_message": "Blocked by SSRF policy",
                "robots_status": "ALLOWED",
                "waf_status": waf_st,
                "html": "",
                "is_primary_waf": False,
            }

        # 2. Robots validation
        robots_ok, robots_why = await self.robots.check(client, url)
        if not robots_ok:
            self.metrics["robots_blocked"] += 1
            term, bkt, scls, rem, waf_st = classify_http_outcome(
                None, None, 0, "", "", False, True, None
            )
            return {
                "terminal_state": term,
                "initial_http_status": None,
                "http_status": None,
                "final_url": url,
                "redirect_count": 0,
                "redirect_chain": [],
                "response_time_ms": 0.0,
                "content_type": "",
                "status_bucket": bkt,
                "status_classification": scls,
                "remark": f"{rem}: {robots_why}" if robots_why else rem,
                "error_type": "ROBOTS_BLOCKED",
                "error_message": f"Disallowed by robots.txt {robots_why}".strip(),
                "robots_status": "DISALLOWED",
                "waf_status": waf_st,
                "html": "",
                "is_primary_waf": False,
            }

        is_primary = self._is_primary_host(url)
        host_sem = await self._get_host_sem(url)
        m = self.metrics

        retries = 0
        attempts = 0
        net_ms = 0.0            # network time of the FINAL attempt only (no rate-limit waits / retry sleeps)
        html_bytes = 0
        image_head: Optional[bytes] = None
        image_body: Optional[bytes] = None
        image_cut = False
        html_truncated = False
        initial_status: Optional[int] = None
        final_status: Optional[int] = None
        final_url = url
        redirect_chain: List[Dict[str, Any]] = []
        content_type = ""
        error_type = ""
        error_message = ""
        ssrf_safe = True
        raw_bytes = b""
        resp_headers: Dict[str, str] = {}
        set_cookies: List[str] = []                 # the response's Set-Cookie headers (only names and flags are kept)

        net_limit = max(self.max_retries, NET_RETRIES)
        pool_waits = 0
        # circuit breaker for other hosts: after CIRCUIT_FAILS transport failures in a row, links to that host fail
        # fast for CIRCUIT_OPEN_SEC (no timeouts x retries each); they're all checked again calmly at the end of the
        # crawl (second check), so no result is lost. The site's own host is never cut off (it slows down instead).
        c_host = urllib.parse.urlsplit(url).netloc.lower()
        if not is_primary and kind != "recheck":
            br = self._breaker.get(c_host)
            if br and br["open_until"] > time.monotonic():
                net_limit = -1
                error_type = br["type"]
                error_message = (f"Not tried now: {c_host} failed {CIRCUIT_FAILS} times in a row "
                                 f"({br['msg'][:80]}); checked again at the end of the crawl")
                m["circuit_skips"] = m.get("circuit_skips", 0) + 1
        while retries <= net_limit:
            attempts += 1
            net_ms = 0.0
            t_req = None
            html_bytes = 0
            image_head = None
            image_body = None
            image_cut = False
            html_truncated = False
            current_url = url
            redirect_chain = []
            visited_in_chain = {url}
            final_status = None
            initial_status = None
            content_type = ""
            error_type = ""
            error_message = ""
            ssrf_safe = True
            raw_bytes = b""
            resp_headers = {}
            set_cookies = []

            try:
                # Concurrency slot first, then the rate slot: a request leaves at (about) its
                # reserved time instead of reserving a slot and then queueing on the semaphore,
                # which used to let several requests fire back-to-back when slots freed up.
                async with host_sem:
                    for _hop in range(max_hops + 1):
                        if not URLNormalizer.is_safe_url(current_url, allow_local=self.allow_local):
                            ssrf_safe = False
                            break

                        if (is_primary and _hop == 0) or (_hop > 0 and self._is_primary_host(current_url)):
                            await self._acquire_primary_pace()
                            m["primary_requests_by_kind"][kind] += 1
                        else:
                            hb = self._budget_for(current_url)
                            if hb is not None:
                                await hb.acquire()          # this host's own budget (never the primary one)

                        t_req = time.perf_counter()
                        m["http_requests"] += 1
                        m["requests_by_kind"][kind] += 1
                        async with client.stream("GET", current_url, **({"timeout": timeout} if timeout is not None else {})) as resp:
                            st = resp.status_code
                            m["status_counts"][st] += 1
                            if st in (301, 302, 303, 307, 308):
                                location = resp.headers.get("Location") or resp.headers.get("location")
                                redirect_chain.append({"url": current_url, "status": st})
                                if not location:
                                    # A 3xx without Location is a BROKEN redirect (no browser can follow it)
                                    final_status = st
                                    final_url = current_url
                                    content_type = resp.headers.get("content-type", "")
                                    resp_headers = dict(resp.headers)
                                    set_cookies = resp.headers.get_list("set-cookie")
                                    await self._discard_body(resp, discard_limit)
                                    error_type = "Redirect Without Location"
                                    error_message = f"HTTP {st} without a Location header at {current_url}"
                                    net_ms += (time.perf_counter() - t_req) * 1000.0
                                    break
                                await self._discard_body(resp, discard_limit)
                                net_ms += (time.perf_counter() - t_req) * 1000.0
                                next_url = URLNormalizer.normalize(urllib.parse.urljoin(current_url, location))
                                if urllib.parse.urlsplit(next_url).scheme.lower() not in ("http", "https"):
                                    error_type = "Invalid Redirect Target"
                                    error_message = f"HTTP {st} redirects to a non-HTTP target: {next_url[:200]}"
                                    final_url = next_url
                                    break
                                if next_url in visited_in_chain or len(redirect_chain) >= max_hops:
                                    error_type = "Redirect Loop"
                                    error_message = f"Redirect loop or exceeded {max_hops} hops at {next_url}"
                                    final_url = next_url
                                    break
                                visited_in_chain.add(next_url)
                                current_url = next_url
                                continue
                            else:
                                final_status = st
                                final_url = str(resp.url)
                                content_type = resp.headers.get("content-type", "")
                                resp_headers = dict(resp.headers)
                                set_cookies = resp.headers.get_list("set-cookie")
                                if need_body or st in (403, 429):
                                    # Source pages: read up to max_source_bytes (default 5 MB) and RECORD any
                                    # truncation instead of silently auditing only the first 1 MB of a page.
                                    limit = self.max_source_bytes if need_body else 64 * 1024
                                    buf = bytearray()
                                    async for chunk in resp.aiter_bytes():
                                        buf.extend(chunk)
                                        if len(buf) > limit:
                                            html_truncated = True
                                            break
                                    html_bytes = len(buf)
                                    raw_bytes = bytes(buf[:limit])
                                elif (kind == "image" if sniff_head is None else sniff_head) and 200 <= st <= 299:
                                    # the first bytes say what the image really is (image_sniff): the same 64 KB that
                                    # used to be drained and dropped, decoded, never more; the rest is not downloaded
                                    buf = bytearray()
                                    chunks = resp.aiter_bytes()
                                    done = True
                                    async for chunk in chunks:
                                        buf.extend(chunk)
                                        if len(buf) >= IMAGE_SNIFF_BYTES:
                                            done = False
                                            break
                                    image_head = bytes(buf[:IMAGE_SNIFF_BYTES])
                                    if inspect_body and image_inspect.ENABLED and sniff_image(image_head).get("kind") == "image":
                                        # visual image QC: the rest of the same response, up to the per-image cap (no
                                        # extra request). Over the cap (by Content-Length or by reading): not
                                        # downloaded further, reported as not visually checked.
                                        cap = image_inspect.IMAGE_INSPECT_BYTES
                                        declared = str(resp.headers.get("content-length", ""))
                                        if not done and declared.isdigit() and int(declared) > cap:
                                            image_cut = True
                                        elif not done:
                                            async with image_inspect.read_slot():
                                                async for chunk in chunks:
                                                    buf.extend(chunk)
                                                    if len(buf) > cap:
                                                        image_cut = True
                                                        break
                                        # over the cap: only the first bytes go on (they still say format and size)
                                        image_body = bytes(buf[:IMAGE_SNIFF_BYTES]) if image_cut else bytes(buf)
                                    del buf
                                else:
                                    await self._discard_body(resp, discard_limit)
                                net_ms += (time.perf_counter() - t_req) * 1000.0
                                self._reservoir_add(m["latencies_ms"], (time.perf_counter() - t_req) * 1000.0)
                                self._note_latency(current_url, (time.perf_counter() - t_req) * 1000.0)
                                break

                initial_status = redirect_chain[0]["status"] if redirect_chain else final_status
                if final_status == 403:
                    m["status_403"] += 1
                elif final_status == 429:
                    m["status_429"] += 1

                if not ssrf_safe or error_type in ("Redirect Loop", "Redirect Without Location", "Invalid Redirect Target"):
                    break   # deterministic: a retry cannot change the outcome
                if final_status in (429, 502, 503, 504) and retries < max(self.max_retries, 1):
                    retries += 1
                    m["retries"] = m.get("retries", 0) + 1
                    await asyncio.sleep(retry_delay(retries, resp_headers.get("retry-after")))
                    continue
                break

            except Exception as e:
                if t_req is not None:
                    net_ms += (time.perf_counter() - t_req) * 1000.0
                if isinstance(e, httpx.PoolTimeout) and pool_waits < 20:
                    # QC's own connection pool was full: says nothing about the website, so wait and try again
                    # without using up a retry (it used to be reported as the URL timing out)
                    pool_waits += 1
                    m["pool_waits"] = m.get("pool_waits", 0) + 1
                    await asyncio.sleep(0.5)
                    continue
                # type-based classification (httpx DNS failures never contain the word "dns")
                error_type = classify_request_exception(e)
                if error_type == "Redirect Loop":
                    error_message = str(e)[:200]
                    break
                if error_type == "Timeout":
                    m["timeouts"] += 1
                else:
                    m["network_errors"] += 1
                error_message = f"{describe_request_exception(e)}: {(str(e) or e.__class__.__name__)[:160]}"
                final_status = None
                retries += 1
                if retries <= net_limit:
                    m["retries"] = m.get("retries", 0) + 1
                    await asyncio.sleep(retry_delay(retries) * 2)      # 1 s, 2 s, ... a blip usually clears

        if not is_primary and kind != "recheck" and net_limit >= 0:
            br = self._breaker.setdefault(c_host, {"fails": 0, "open_until": 0.0, "type": "", "msg": ""})
            if error_type and final_status is None and error_type != "Redirect Loop":
                br["fails"] += 1
                br["type"], br["msg"] = error_type, error_message
                if br["fails"] >= CIRCUIT_FAILS:
                    br["fails"], br["open_until"] = 0, time.monotonic() + CIRCUIT_OPEN_SEC
                    m["circuit_opens"] = m.get("circuit_opens", 0) + 1
                    print(f"[PIPELINE] {c_host}: {CIRCUIT_FAILS} failures in a row; its links fail fast for "
                          f"{CIRCUIT_OPEN_SEC:.0f} s and are checked again at the end", flush=True)
            elif final_status is not None:
                br["fails"] = 0
        elapsed_ms = round(net_ms, 2)
        html_text = ""
        if raw_bytes and ("html" in content_type.lower() or not content_type or final_status in (403, 429)):
            cs = re.search(r"charset=([\w\-]+)", content_type, re.IGNORECASE)
            try:
                html_text = raw_bytes.decode(cs.group(1) if cs else "utf-8", errors="replace")
            except LookupError:            # unknown charset label in the header
                html_text = raw_bytes.decode("utf-8", errors="replace")
        raw_bytes = b""

        waf_diag = None
        is_primary_waf = False
        is_budget_waf = False
        if not error_type and final_status in (403, 429):
            waf_diag = Diagnostics403.classify(
                status_code=final_status,
                headers=resp_headers,
                body_snippet=html_text[:4096],
                stage="page_crawl",
                robots_allowed=True,
                redirect_chain=redirect_chain,
                error_type=error_type,
            )
            if is_primary and waf_diag.get("classification") in (
                "CDN_WAF_BLOCKED_OR_CHALLENGED",
                "BOT_DETECTION_CHALLENGE",
                "RATE_LIMITED",
            ):
                is_primary_waf = True
            elif not is_primary and waf_diag.get("classification") in (
                "CDN_WAF_BLOCKED_OR_CHALLENGED", "BOT_DETECTION_CHALLENGE", "RATE_LIMITED",
            ) and self._budget_for(final_url or url) is not None:
                is_budget_waf = True
                self._budget_for(final_url or url).note_waf()

        if not is_budget_waf and final_status is not None and final_status < 500 and final_status != 429:
            hb_ok = self._budget_for(final_url or url)
            if hb_ok is not None:
                hb_ok.note_ok()

        term, bkt, scls, rem, waf_st = classify_http_outcome(
            initial_status=initial_status,
            final_status=final_status,
            redirect_count=len(redirect_chain),
            error_type=error_type,
            error_message=error_message,
            robots_allowed=True,
            ssrf_safe=ssrf_safe,
            waf_diag=waf_diag,
        )

        return {
            "terminal_state": term,
            "initial_http_status": initial_status,
            "http_status": final_status,
            "final_url": final_url,
            "redirect_count": len(redirect_chain),
            "redirect_chain": redirect_chain,
            "response_time_ms": elapsed_ms,
            "content_type": content_type[:120],
            "status_bucket": bkt,
            "status_classification": scls,
            "remark": rem,
            "error_type": error_type if error_type else ("" if (final_status and final_status < 400 and ssrf_safe) else scls),
            "error_message": error_message,
            "robots_status": "ALLOWED",
            "waf_status": waf_st,
            "html": html_text if need_body else "",
            "is_primary_waf": is_primary_waf,
            "is_budget_waf": is_budget_waf,
            "attempts": attempts,
            "html_bytes": html_bytes,
            "html_truncated": html_truncated,
            "content_length": int(resp_headers.get("content-length")) if str(resp_headers.get("content-length", "")).isdigit() else None,
            **({"image_head": image_head} if image_head is not None else {}),
            **({"image_body": image_body} if image_body is not None else {}),
            **({"image_cut": True} if image_cut else {}),
            "x_robots_tag": str(resp_headers.get("x-robots-tag", "") or "")[:300],
            # the response's security headers, for the per-page security checks (names lower-case, values clipped)
            "security_headers": {**{k: str(resp_headers.get(k))[:500] for k in SECURITY_HEADERS if resp_headers.get(k) is not None},
                                 "set-cookie": cookie_flags(set_cookies)},    # names and flags only, never values
            # how long browsers may keep the file (an image's record keeps it, for the caching check)
            "cache_headers": {k: str(resp_headers.get(k))[:200] for k in CACHE_HEADERS if resp_headers.get(k) is not None},
        }

    def _exec_with_retry(self, fn):
        for attempt in range(10):
            try:
                return fn()
            except sqlite3.OperationalError as e:
                if "locked" in str(e).lower() and attempt < 9:
                    time.sleep(0.3 * (attempt + 1))
                    continue
                raise

    def _flush_source_batch_sync(
        self,
        source_updates: List[Dict[str, Any]],
        rel_inserts: List[Dict[str, Any]],
        cache_seed_inserts: List[Dict[str, Any]],
        cache_reuse_increments: Counter,
        source_self_cache_upserts: List[Dict[str, Any]],
    ):
        def _do():
            with self.conn:
                self._write_source_parts(
                    source_updates, rel_inserts, cache_seed_inserts,
                    cache_reuse_increments, source_self_cache_upserts,
                )

        self._exec_with_retry(_do)

    def _write_source_parts(
        self,
        source_updates: List[Dict[str, Any]],
        rel_inserts: List[Dict[str, Any]],
        cache_seed_inserts: List[Dict[str, Any]],
        cache_reuse_increments: Counter,
        source_self_cache_upserts: List[Dict[str, Any]],
        img_rels: Optional[List[Dict[str, Any]]] = None,
        img_seeds: Optional[List[Dict[str, Any]]] = None,
        img_incs: Optional[Counter] = None,
    ) -> Tuple[int, int]:
        """Execute the source-side statements inside the CALLER's transaction.
        Returns the exact numbers of (URL relationship rows, image relationship rows) inserted."""
        rel_rowcount = 0
        img_rowcount = 0
        if source_updates:
            for su in source_updates:
                su.setdefault("raw_image_occurrences_count", 0)
                su.setdefault("image_relationships_count", 0)
                su.setdefault("page_title", "")
                su.setdefault("html_bytes", 0)
                su.setdefault("html_truncated", 0)
                su.setdefault("attempts", 0)
            self.conn.executemany(
                """
                UPDATE on_page_source_pages SET
                    crawl_state = :crawl_state,
                    initial_http_status = :initial_http_status,
                    http_status = :http_status,
                    final_url = :final_url,
                    redirect_count = :redirect_count,
                    redirect_chain = :redirect_chain,
                    content_type = :content_type,
                    response_time_ms = :response_time_ms,
                    error_type = :error_type,
                    error_message = :error_message,
                    robots_status = :robots_status,
                    waf_status = :waf_status,
                    business = :business,
                    language = :language,
                    page_type = :page_type,
                    classification_method = :classification_method,
                    raw_occurrences_count = :raw_occurrences_count,
                    discovered_url_count = :discovered_url_count,
                    excluded_url_occurrences = :excluded_url_occurrences,
                    discovered_image_count = :discovered_image_count,
                    excluded_image_occurrences = :excluded_image_occurrences,
                    relationships_count = :relationships_count,
                    raw_image_occurrences_count = :raw_image_occurrences_count,
                    image_relationships_count = :image_relationships_count,
                    page_title = :page_title,
                    html_bytes = :html_bytes,
                    html_truncated = :html_truncated,
                    attempts = :attempts,
                    remark = :remark,
                    checked_at = :checked_at
                WHERE job_id = :job_id AND source_page_url = :source_page_url
                """,
                source_updates,
            )
            ex_rows = [x for su in source_updates for x in (su.get("_excluded") or [])]
            if ex_rows:
                self.conn.executemany(
                    "INSERT INTO on_page_excluded_urls (job_id, source_page_url, kind, found_url, normalized_url, url_type, "
                    "reason, occurrence_count, location) VALUES (:job_id, :source_page_url, :kind, :found_url, :normalized_url, "
                    ":url_type, :reason, :occurrence_count, :location)", ex_rows)
            seo_rows = [su["_seo"] for su in source_updates if su.get("_seo")]
            if seo_rows:
                self.conn.executemany(
                    f"INSERT OR REPLACE INTO on_page_seo_pages ({', '.join(SEO_COLUMNS)}) "
                    f"VALUES ({', '.join(':' + c for c in SEO_COLUMNS)})",
                    seo_rows,
                )
            # Mirror classifications into QC V5 source_classifications
            self.conn.executemany(
                """
                INSERT OR REPLACE INTO source_classifications (
                    source_url, page_type, business, classification_method,
                    tag_1, tag_2, diagnostic_notes, classified_at
                ) VALUES (
                    :source_page_url, :page_type, :business, :classification_method,
                    :tag_1, :tag_2, :remark, :checked_at
                )
                """,
                source_updates,
            )

        if cache_seed_inserts:
            self.conn.executemany(
                """
                INSERT INTO on_page_validation_cache (
                    job_id, normalized_url, url_scope, validation_state,
                    first_seen_source_url, reuse_count, referenced
                ) VALUES (
                    :job_id, :normalized_url, :url_scope, 'PENDING',
                    :first_seen_source_url, 0, 1
                )
                ON CONFLICT(job_id, normalized_url) DO UPDATE SET
                    referenced = 1
                """,
                cache_seed_inserts,
            )

        # Store live source-page fetch result into validation cache if this URL is also referenced
        # (or pre-seed it with referenced=0 so any later source page linking to it reuses this exact same-job live result!)
        if source_self_cache_upserts:
            self.conn.executemany(
                """
                INSERT INTO on_page_validation_cache (
                    job_id, normalized_url, url_scope, validation_state,
                    initial_http_status, http_status, final_url, redirect_count,
                    redirect_chain, response_time_ms, content_type, status_bucket,
                    status_classification, remark, error_type, error_message,
                    robots_status, waf_status, first_seen_source_url, reuse_count, referenced, checked_at, seeded_by
                ) VALUES (
                    :job_id, :normalized_url, 'INTERNAL', :validation_state,
                    :initial_http_status, :http_status, :final_url, :redirect_count,
                    :redirect_chain, :response_time_ms, :content_type, :status_bucket,
                    :status_classification, :remark, :error_type, :error_message,
                    :robots_status, :waf_status, :first_seen_source_url, 0, 0, :checked_at, 'SOURCE_FETCH'
                )
                ON CONFLICT(job_id, normalized_url) DO UPDATE SET
                    seeded_by = CASE WHEN on_page_validation_cache.validation_state = 'PENDING'
                        THEN 'SOURCE_FETCH' ELSE on_page_validation_cache.seeded_by END,
                    validation_state = CASE WHEN on_page_validation_cache.validation_state = 'PENDING'
                        THEN excluded.validation_state ELSE on_page_validation_cache.validation_state END,
                    initial_http_status = CASE WHEN on_page_validation_cache.validation_state = 'PENDING'
                        THEN excluded.initial_http_status ELSE on_page_validation_cache.initial_http_status END,
                    http_status = CASE WHEN on_page_validation_cache.validation_state = 'PENDING'
                        THEN excluded.http_status ELSE on_page_validation_cache.http_status END,
                    final_url = CASE WHEN on_page_validation_cache.validation_state = 'PENDING'
                        THEN excluded.final_url ELSE on_page_validation_cache.final_url END,
                    redirect_count = CASE WHEN on_page_validation_cache.validation_state = 'PENDING'
                        THEN excluded.redirect_count ELSE on_page_validation_cache.redirect_count END,
                    redirect_chain = CASE WHEN on_page_validation_cache.validation_state = 'PENDING'
                        THEN excluded.redirect_chain ELSE on_page_validation_cache.redirect_chain END,
                    response_time_ms = CASE WHEN on_page_validation_cache.validation_state = 'PENDING'
                        THEN excluded.response_time_ms ELSE on_page_validation_cache.response_time_ms END,
                    content_type = CASE WHEN on_page_validation_cache.validation_state = 'PENDING'
                        THEN excluded.content_type ELSE on_page_validation_cache.content_type END,
                    status_bucket = CASE WHEN on_page_validation_cache.validation_state = 'PENDING'
                        THEN excluded.status_bucket ELSE on_page_validation_cache.status_bucket END,
                    status_classification = CASE WHEN on_page_validation_cache.validation_state = 'PENDING'
                        THEN excluded.status_classification ELSE on_page_validation_cache.status_classification END,
                    remark = CASE WHEN on_page_validation_cache.validation_state = 'PENDING'
                        THEN excluded.remark ELSE on_page_validation_cache.remark END,
                    error_type = CASE WHEN on_page_validation_cache.validation_state = 'PENDING'
                        THEN excluded.error_type ELSE on_page_validation_cache.error_type END,
                    error_message = CASE WHEN on_page_validation_cache.validation_state = 'PENDING'
                        THEN excluded.error_message ELSE on_page_validation_cache.error_message END,
                    robots_status = CASE WHEN on_page_validation_cache.validation_state = 'PENDING'
                        THEN excluded.robots_status ELSE on_page_validation_cache.robots_status END,
                    waf_status = CASE WHEN on_page_validation_cache.validation_state = 'PENDING'
                        THEN excluded.waf_status ELSE on_page_validation_cache.waf_status END,
                    checked_at = CASE WHEN on_page_validation_cache.validation_state = 'PENDING'
                        THEN excluded.checked_at ELSE on_page_validation_cache.checked_at END
                """,
                source_self_cache_upserts,
            )

        if rel_inserts:
            for r in rel_inserts:
                r.setdefault("validation_detail", r.get("validation_source", ""))
                r.setdefault("link_title", "")
                r.setdefault("link_target", "")
            rel_rowcount = self.conn.executemany(
                """
                INSERT OR IGNORE INTO on_page_link_relationships (
                    job_id, source_page_url, source_page_status, source_page_final_url,
                    found_url, normalized_found_url, found_url_type, url_syntax_type,
                    found_url_scope, anchor_text, anchor_texts, link_types, rel, hreflang,
                    occurrence_count, representative_location, business, language, page_type,
                    validation_source, remark, extracted_at, validation_detail, link_title, link_target
                ) VALUES (
                    :job_id, :source_page_url, :source_page_status, :source_page_final_url,
                    :found_url, :normalized_found_url, :found_url_type, :url_syntax_type,
                    :found_url_scope, :anchor_text, :anchor_texts, :link_types, :rel, :hreflang,
                    :occurrence_count, :representative_location, :business, :language, :page_type,
                    :validation_source, :remark, :extracted_at, :validation_detail, :link_title, :link_target
                )
                """,
                rel_inserts,
            ).rowcount

        if cache_reuse_increments:
            self.conn.executemany(
                "UPDATE on_page_validation_cache SET reuse_count = reuse_count + ? WHERE job_id = ? AND normalized_url = ?",
                [(cnt, self.job_id, u) for u, cnt in cache_reuse_increments.items()],
            )

        # ---- images (same transaction as their source page: no orphan/lost image relationships)
        if img_seeds:
            self.conn.executemany(
                """INSERT INTO on_page_image_validation_cache (job_id, normalized_url, image_type, internal_external,
                       validation_state, first_seen_source_url)
                   VALUES (:job_id, :normalized_url, :image_type, :internal_external, 'PENDING', :first_seen_source_url)
                   ON CONFLICT(job_id, normalized_url) DO NOTHING""",
                img_seeds,
            )
        if img_rels:
            img_rowcount = self.conn.executemany(
                """INSERT OR IGNORE INTO on_page_image_relationships (
                       job_id, source_page_url, source_page_status, source_page_final_url, image_url,
                       normalized_image_url, image_type, internal_external, attribute_source, alt_present, alt_text,
                       width, height, loading, occurrence_count, representative_location, business, language,
                       page_type, validation_source, validation_detail, remark, extracted_at,
                       title_attr, decoding, fetchpriority, sizes
                   ) VALUES (
                       :job_id, :source_page_url, :source_page_status, :source_page_final_url, :image_url,
                       :normalized_image_url, :image_type, :internal_external, :attribute_source, :alt_present, :alt_text,
                       :width, :height, :loading, :occurrence_count, :representative_location, :business, :language,
                       :page_type, :validation_source, :validation_detail, :remark, :extracted_at,
                       :title_attr, :decoding, :fetchpriority, :sizes
                   )""",
                [{"title_attr": "", "decoding": "", "fetchpriority": "", "sizes": "", **r} for r in img_rels],
            ).rowcount
        if img_incs:
            self.conn.executemany(
                "UPDATE on_page_image_validation_cache SET reuse_count = reuse_count + ? WHERE job_id = ? AND normalized_url = ?",
                [(cnt, self.job_id, u) for u, cnt in img_incs.items()],
            )
        return rel_rowcount, img_rowcount

    def _write_image_parts(self, img_updates: List[Dict[str, Any]]):
        """Image validation results (UPSERT) inside the CALLER's transaction."""
        self.conn.executemany(
            """
            INSERT INTO on_page_image_validation_cache (
                job_id, normalized_url, image_type, internal_external, validation_state, initial_http_status,
                http_status, final_url, redirect_count, redirect_chain, response_time_ms, content_type,
                content_length, status_bucket, status_classification, remark, image_issue, error_type,
                error_message, robots_status, waf_status, checked_at, image_facts
            ) VALUES (
                :job_id, :normalized_url, :image_type, :internal_external, :validation_state, :initial_http_status,
                :http_status, :final_url, :redirect_count, :redirect_chain, :response_time_ms, :content_type,
                :content_length, :status_bucket, :status_classification, :remark, :image_issue, :error_type,
                :error_message, :robots_status, :waf_status, :checked_at, :image_facts
            )
            ON CONFLICT(job_id, normalized_url) DO UPDATE SET
                validation_state = excluded.validation_state, initial_http_status = excluded.initial_http_status,
                http_status = excluded.http_status, final_url = excluded.final_url,
                redirect_count = excluded.redirect_count, redirect_chain = excluded.redirect_chain,
                response_time_ms = excluded.response_time_ms, content_type = excluded.content_type,
                content_length = excluded.content_length, status_bucket = excluded.status_bucket,
                status_classification = excluded.status_classification, remark = excluded.remark,
                image_issue = excluded.image_issue, error_type = excluded.error_type,
                error_message = excluded.error_message, robots_status = excluded.robots_status,
                waf_status = excluded.waf_status, checked_at = excluded.checked_at,
                image_facts = excluded.image_facts
            """,
            [u if "image_facts" in u else {**u, "image_facts": ""} for u in img_updates],
        )

    def _flush_dest_batch_sync(self, dest_updates: List[Dict[str, Any]]):
        if not dest_updates:
            return

        def _do():
            with self.conn:
                self._write_dest_parts(dest_updates)

        self._exec_with_retry(_do)

    def _write_dest_parts(self, dest_updates: List[Dict[str, Any]]):
        """Destination results inside the CALLER's transaction. UPSERT (not bare UPDATE) so the
        result can never be silently dropped if it is committed in the same batch as its seed."""
        self.conn.executemany(
            """
            INSERT INTO on_page_validation_cache (
                job_id, normalized_url, url_scope, validation_state,
                initial_http_status, http_status, final_url, redirect_count,
                redirect_chain, response_time_ms, content_type, status_bucket,
                status_classification, remark, error_type, error_message,
                robots_status, waf_status, first_seen_source_url, reuse_count, referenced, checked_at, seeded_by
            ) VALUES (
                :job_id, :normalized_url, :url_scope, :validation_state,
                :initial_http_status, :http_status, :final_url, :redirect_count,
                :redirect_chain, :response_time_ms, :content_type, :status_bucket,
                :status_classification, :remark, :error_type, :error_message,
                :robots_status, :waf_status, '', 0, 1, :checked_at, 'DEST_CHECK'
            )
            ON CONFLICT(job_id, normalized_url) DO UPDATE SET
                seeded_by = 'DEST_CHECK',
                validation_state = excluded.validation_state,
                initial_http_status = excluded.initial_http_status,
                http_status = excluded.http_status,
                final_url = excluded.final_url,
                redirect_count = excluded.redirect_count,
                redirect_chain = excluded.redirect_chain,
                response_time_ms = excluded.response_time_ms,
                content_type = excluded.content_type,
                status_bucket = excluded.status_bucket,
                status_classification = excluded.status_classification,
                remark = excluded.remark,
                error_type = excluded.error_type,
                error_message = excluded.error_message,
                robots_status = excluded.robots_status,
                waf_status = excluded.waf_status,
                checked_at = excluded.checked_at
            """,
            dest_updates,
        )
        # Mirror validated destination results into QC V5 url_results
        self.conn.executemany(
            """
            INSERT OR REPLACE INTO url_results (
                normalized_url, original_url, initial_status_code, final_status_code,
                status, final_url, redirect_count, redirect_chain, response_time_ms,
                content_type, content_length, error_type, error_message, check_method,
                browser_verified, checked_at
            ) VALUES (
                :normalized_url, :normalized_url, :initial_http_status, :http_status,
                :status_classification, :final_url, :redirect_count, :redirect_chain,
                :response_time_ms, :content_type, 0, :error_type, :error_message,
                'HTTP', 'NO', :checked_at
            )
            """,
            dest_updates,
        )

    def sync_job_counters(self, status_override: Optional[str] = None) -> Dict[str, Any]:
        """Compute exact authoritative populations directly from SQLite and update on_page_audit_jobs + jobs."""
        def _do():
            now = utc_now_iso()
            # 1. Source page population
            src_counts = dict(
                self.conn.execute(
                    "SELECT crawl_state, COUNT(*) FROM on_page_source_pages WHERE job_id = ? GROUP BY crawl_state",
                    (self.job_id,),
                ).fetchall()
            )
            src_total = sum(src_counts.values())
            src_pending = src_counts.get("PENDING", 0)
            src_completed = src_counts.get("COMPLETED", 0)
            src_failed = src_counts.get("FAILED", 0)
            src_blocked = src_counts.get("BLOCKED", 0)
            src_timed_out = src_counts.get("TIMED_OUT", 0)
            src_excluded = src_counts.get("EXPLICITLY_EXCLUDED", 0)
            src_processed = src_completed + src_failed + src_blocked + src_timed_out + src_excluded

            # 2. Relationships & occurrences
            occ_sum = self.conn.execute(
                "SELECT COALESCE(SUM(raw_occurrences_count), 0) FROM on_page_source_pages WHERE job_id = ?",
                (self.job_id,),
            ).fetchone()[0]
            rel_total = self.conn.execute(
                "SELECT COUNT(*) FROM on_page_link_relationships WHERE job_id = ?",
                (self.job_id,),
            ).fetchone()[0]
            val_src_counts = dict(
                self.conn.execute(
                    "SELECT validation_source, COUNT(*) FROM on_page_link_relationships WHERE job_id = ? GROUP BY validation_source",
                    (self.job_id,),
                ).fetchall()
            )
            new_checks = val_src_counts.get("NEW_CHECK", 0)
            reused_checks = val_src_counts.get("REUSED", 0)

            # 3. Unique HTTP destinations (indexed O(1) lookup via referenced=1!)
            dest_counts = dict(
                self.conn.execute(
                    """
                    SELECT validation_state, COUNT(*)
                    FROM on_page_validation_cache
                    WHERE job_id = ? AND referenced = 1
                    GROUP BY validation_state
                    """,
                    (self.job_id,),
                ).fetchall()
            )
            uniq_http = sum(dest_counts.values())
            uniq_non_http = self.conn.execute(
                """
                SELECT COUNT(DISTINCT normalized_found_url)
                FROM on_page_link_relationships
                WHERE job_id = ? AND found_url_scope IN ('NON_HTTP', 'FRAGMENT', 'INVALID')
                """,
                (self.job_id,),
            ).fetchone()[0]
            uniq_all_dests = uniq_http + uniq_non_http
            dest_validated = dest_counts.get("VALIDATED", 0)
            dest_failed = dest_counts.get("FAILED", 0)
            dest_blocked = dest_counts.get("BLOCKED", 0)
            dest_timed_out = dest_counts.get("TIMED_OUT", 0)
            dest_excluded = dest_counts.get("EXPLICITLY_EXCLUDED", 0)

            cur_status = status_override
            if cur_status is None:
                row = self.conn.execute(
                    "SELECT status FROM on_page_audit_jobs WHERE job_id = ?", (self.job_id,)
                ).fetchone()
                cur_status = row[0] if row else "RUNNING"

            img_stats = self._image_aggregates()
            with self.conn:
                self._write_image_job_cols(img_stats, now)
                self.conn.execute(
                    """
                    UPDATE on_page_audit_jobs SET
                        status = ?,
                        source_pages_total = ?,
                        source_pages_pending = ?,
                        source_pages_completed = ?,
                        source_pages_failed = ?,
                        source_pages_blocked = ?,
                        source_pages_timed_out = ?,
                        source_pages_explicitly_excluded = ?,
                        url_occurrences_extracted = ?,
                        url_relationships_discovered = ?,
                        url_relationships_persisted = ?,
                        explicitly_excluded_relationships = 0,
                        unique_destination_urls = ?,
                        unique_http_destinations = ?,
                        unique_http_destinations_validated = ?,
                        unique_http_destinations_failed = ?,
                        unique_http_destinations_blocked = ?,
                        unique_http_destinations_timed_out = ?,
                        unique_http_destinations_excluded = ?,
                        new_http_validations = ?,
                        reused_http_validations = ?,
                        updated_at = ?
                    WHERE job_id = ?
                    """,
                    (
                        cur_status,
                        src_total,
                        src_pending,
                        src_completed,
                        src_failed,
                        src_blocked,
                        src_timed_out,
                        src_excluded,
                        occ_sum,
                        rel_total,
                        rel_total,
                        uniq_all_dests,
                        uniq_http,
                        dest_validated,
                        dest_failed,
                        dest_blocked,
                        dest_timed_out,
                        dest_excluded,
                        new_checks,
                        reused_checks,
                        now,
                        self.job_id,
                    ),
                )
                self.conn.execute(
                    "UPDATE jobs SET total_records = ?, processed_records = ?, status = ?, updated_at = ? WHERE id = ?",
                    (src_total, src_processed, cur_status, now, self.job_id),
                )

            return {
                "job_id": self.job_id,
                "status": cur_status,
                "source_pages_total": src_total,
                "source_pages_processed": src_processed,
                "source_pages_pending": src_pending,
                "source_pages_completed": src_completed,
                "source_pages_failed": src_failed,
                "source_pages_blocked": src_blocked,
                "source_pages_timed_out": src_timed_out,
                "source_pages_explicitly_excluded": src_excluded,
                "url_occurrences_extracted": occ_sum,
                "url_relationships_discovered": rel_total,
                "url_relationships_persisted": rel_total,
                "unique_destination_urls": uniq_all_dests,
                "unique_http_destinations": uniq_http,
                "unique_http_destinations_validated": dest_validated,
                "unique_http_destinations_failed": dest_failed,
                "unique_http_destinations_blocked": dest_blocked,
                "unique_http_destinations_timed_out": dest_timed_out,
                "unique_http_destinations_excluded": dest_excluded,
                "new_http_validations": new_checks,
                "reused_http_validations": reused_checks,
                **img_stats,
                "updated_at": now,
            }

        stats = self._exec_with_retry(_do)
        if self.progress_json_path:
            tmp = self.progress_json_path + ".tmp"
            os.makedirs(os.path.dirname(self.progress_json_path), exist_ok=True)
            proc = psutil.Process()
            stats_out = dict(stats)
            stats_out["rss_mb"] = round(proc.memory_info().rss / (1024 * 1024), 1)
            stats_out["target_rps"] = self.target_rps
            stats_out["akamai_cooldowns_triggered"] = self.cooldown_count
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(stats_out, f, indent=2)
            os.replace(tmp, self.progress_json_path)
        return stats

    # =====================================================================================
    # Writer-owned exact counter mirror (replaces COUNT(*)/GROUP BY in the hot path)
    # =====================================================================================
    _SRC_STATES = ("PENDING", "COMPLETED", "FAILED", "BLOCKED", "TIMED_OUT", "EXPLICITLY_EXCLUDED")
    _DEST_STATES = ("PENDING", "VALIDATED", "FAILED", "BLOCKED", "TIMED_OUT", "EXPLICITLY_EXCLUDED")
    _IMG_STATES = ("PENDING", "VALIDATED", "FAILED", "BLOCKED", "TIMED_OUT", "EXPLICITLY_EXCLUDED")
    _IMG_KEYS = (
        "image_occurrences_extracted", "image_relationships_persisted", "image_http_relationships",
        "new_image_validations", "reused_image_validations", "unique_image_urls", "unique_images_validated",
        "unique_images_failed", "unique_images_blocked", "unique_images_timed_out", "unique_images_pending",
    )

    def _image_aggregates(self) -> Dict[str, Any]:
        """Authoritative image populations (full aggregation: start, checkpoints, end only)."""
        c = self.conn
        occ = c.execute("SELECT COALESCE(SUM(raw_image_occurrences_count), 0) FROM on_page_source_pages WHERE job_id = ?",
                        (self.job_id,)).fetchone()[0]
        vs = Counter(dict(c.execute(
            "SELECT validation_source, COUNT(*) FROM on_page_image_relationships WHERE job_id = ? GROUP BY validation_source",
            (self.job_id,)).fetchall()))
        st = Counter(dict(c.execute(
            "SELECT validation_state, COUNT(*) FROM on_page_image_validation_cache WHERE job_id = ? GROUP BY validation_state",
            (self.job_id,)).fetchall()))
        return self._img_stats_from_counts(occ, sum(vs.values()), vs, st)

    def _img_stats_from_counts(self, occ: int, rel: int, vs: Counter, st: Counter) -> Dict[str, Any]:
        return {
            "image_occurrences_extracted": occ,
            "image_relationships_persisted": rel,
            "image_http_relationships": vs["NEW_CHECK"] + vs["REUSED"],
            "new_image_validations": vs["NEW_CHECK"],
            "reused_image_validations": vs["REUSED"],
            "unique_image_urls": sum(st[k] for k in self._IMG_STATES),
            "unique_images_validated": st["VALIDATED"],
            "unique_images_failed": st["FAILED"],
            "unique_images_blocked": st["BLOCKED"],
            "unique_images_timed_out": st["TIMED_OUT"],
            "unique_images_pending": st["PENDING"],
            "image_skipped_relationships": rel - vs["NEW_CHECK"] - vs["REUSED"],
        }

    def _write_image_job_cols(self, st: Dict[str, Any], now: str):
        self.conn.execute(
            """UPDATE on_page_audit_jobs SET image_occurrences_extracted = ?, image_relationships_persisted = ?,
                   unique_image_urls = ?, unique_images_validated = ?, unique_images_failed = ?,
                   unique_images_blocked = ?, unique_images_timed_out = ?, unique_images_pending = ?,
                   new_image_validations = ?, reused_image_validations = ?, live_metrics = ?
               WHERE job_id = ?""",
            (st["image_occurrences_extracted"], st["image_relationships_persisted"], st["unique_image_urls"],
             st["unique_images_validated"], st["unique_images_failed"], st["unique_images_blocked"],
             st["unique_images_timed_out"], st["unique_images_pending"], st["new_image_validations"],
             st["reused_image_validations"], json.dumps(self.live_metrics(st), default=str), self.job_id),
        )

    def queue_depths(self) -> Dict[str, Any]:
        """Current depth and capacity of each pipeline queue (worker observability). Read on the event loop; a queue
        that does not exist (crawl not started, or finished) is left out."""
        out: Dict[str, Any] = {}
        for name in ("fetch", "parse", "write", "dest", "img"):
            q = getattr(self, f"_{name}_q", None)
            if q is not None:
                out[name] = {"depth": q.qsize(), "max": q.maxsize}
        return out

    def live_metrics(self, st: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Realtime rates/ETA for the UI. Each progress uses ITS OWN population as denominator."""
        m = self.metrics
        el = max(1e-6, time.monotonic() - m["started_monotonic"])
        st = st or {}
        src_done = self._run_sources_done
        src_left = (self._mirror.get("src") or Counter()).get("PENDING", 0) if self._mirror else 0
        pps = src_done / el
        # recent (current) rate over a ~60 s window of samples taken at each progress write
        now = time.monotonic()
        win = self.__dict__.setdefault("_rate_window", [])
        win.append((now, src_done))
        while len(win) > 2 and now - win[0][0] > 60.0:
            win.pop(0)
        recent = (src_done - win[0][1]) / (now - win[0][0]) if len(win) > 1 and now > win[0][0] else pps
        eta_rate = recent if recent > 0 else pps
        k = m["requests_by_kind"]
        return {
            "elapsed_sec": round(el, 1),
            "source_pages_per_sec": round(pps, 2),
            "source_pages_per_sec_recent": round(recent, 2),
            "eta_recent_sec": round(src_left / eta_rate, 0) if eta_rate > 0 else None,
            "retries": m.get("retries", 0),
            "url_validations_per_sec": round(m["dest_validations"] / el, 2),
            "image_validations_per_sec": round(m["image_validations"] / el, 2),
            "total_requests_per_sec": round(m["http_requests"] / el, 2),
            "source_request_rate": round(k["source"] / el, 2),
            "url_request_rate": round(k["url"] / el, 2),
            "image_request_rate": round(k["image"] / el, 2),
            "primary_requests_per_sec": round(m["primary_requests"] / el, 2),
            "eta_sources_sec": round(src_left / pps, 0) if pps > 0 else None,
            "url_validations_pending": self._dest_outstanding + len(self._awaiting_source),
            "image_validations_pending": self._img_outstanding,
            "current_target_rps": self.target_rps,
            "cooldowns": self.cooldown_count,
            "waf_events": m["waf_events"],
            "robots_blocks": m["robots_blocked"],
            "timeouts": m["timeouts"],
            "network_errors": m["network_errors"],
            "status_403": m["status_403"],
            "status_429": m["status_429"],
            "host_budgets": {k: b.snapshot() for k, b in self.host_budgets.items()},
        }

    _MIRROR_KEYS = (
        "source_pages_total", "source_pages_pending", "source_pages_completed", "source_pages_failed",
        "source_pages_blocked", "source_pages_timed_out", "source_pages_explicitly_excluded",
        "url_occurrences_extracted", "url_relationships_persisted", "unique_destination_urls",
        "unique_http_destinations", "unique_http_destinations_validated", "unique_http_destinations_failed",
        "unique_http_destinations_blocked", "unique_http_destinations_timed_out",
        "unique_http_destinations_excluded", "new_http_validations", "reused_http_validations",
        "image_occurrences_extracted", "image_relationships_persisted", "new_image_validations",
        "reused_image_validations", "unique_image_urls", "unique_images_validated", "unique_images_failed",
        "unique_images_blocked", "unique_images_timed_out", "unique_images_pending",
    )

    def _mirror_from_stats(self, stats: Dict[str, Any]):
        dest_known = (
            stats["unique_http_destinations_validated"] + stats["unique_http_destinations_failed"]
            + stats["unique_http_destinations_blocked"] + stats["unique_http_destinations_timed_out"]
            + stats["unique_http_destinations_excluded"]
        )
        nonhttp = {
            r[0] for r in self.conn.execute(
                "SELECT DISTINCT normalized_found_url FROM on_page_link_relationships "
                "WHERE job_id = ? AND found_url_scope IN ('NON_HTTP', 'FRAGMENT', 'INVALID')",
                (self.job_id,),
            ).fetchall()
        }
        self._mirror = {
            "src": Counter({
                "PENDING": stats["source_pages_pending"],
                "COMPLETED": stats["source_pages_completed"],
                "FAILED": stats["source_pages_failed"],
                "BLOCKED": stats["source_pages_blocked"],
                "TIMED_OUT": stats["source_pages_timed_out"],
                "EXPLICITLY_EXCLUDED": stats["source_pages_explicitly_excluded"],
            }),
            "occ": stats["url_occurrences_extracted"],
            "rel": stats["url_relationships_persisted"],
            "valsrc": Counter({"NEW_CHECK": stats["new_http_validations"], "REUSED": stats["reused_http_validations"]}),
            "dest": Counter({
                "PENDING": stats["unique_http_destinations"] - dest_known,
                "VALIDATED": stats["unique_http_destinations_validated"],
                "FAILED": stats["unique_http_destinations_failed"],
                "BLOCKED": stats["unique_http_destinations_blocked"],
                "TIMED_OUT": stats["unique_http_destinations_timed_out"],
                "EXPLICITLY_EXCLUDED": stats["unique_http_destinations_excluded"],
            }),
            "nonhttp": nonhttp,
        }
        vs = Counter(dict(self.conn.execute(
            "SELECT validation_source, COUNT(*) FROM on_page_image_relationships WHERE job_id = ? GROUP BY validation_source",
            (self.job_id,)).fetchall()))
        self._img_mirror = {
            "occ": stats["image_occurrences_extracted"],
            "rel": stats["image_relationships_persisted"],
            "valsrc": vs,
            "state": Counter({
                "PENDING": stats["unique_images_pending"], "VALIDATED": stats["unique_images_validated"],
                "FAILED": stats["unique_images_failed"], "BLOCKED": stats["unique_images_blocked"],
                "TIMED_OUT": stats["unique_images_timed_out"],
                "EXPLICITLY_EXCLUDED": stats["unique_image_urls"] - stats["unique_images_pending"]
                - stats["unique_images_validated"] - stats["unique_images_failed"]
                - stats["unique_images_blocked"] - stats["unique_images_timed_out"],
            }),
        }
        self._mirror_dirty = False

    def _stats_from_counts(self, src: Counter, occ: int, rel: int, valsrc: Counter, dest: Counter,
                           nonhttp_count: int, status: str) -> Dict[str, Any]:
        src_total = sum(src[s] for s in self._SRC_STATES)
        src_processed = src_total - src["PENDING"]
        uniq_http = sum(dest[s] for s in self._DEST_STATES)
        return {
            "job_id": self.job_id,
            "status": status,
            "source_pages_total": src_total,
            "source_pages_processed": src_processed,
            "source_pages_pending": src["PENDING"],
            "source_pages_completed": src["COMPLETED"],
            "source_pages_failed": src["FAILED"],
            "source_pages_blocked": src["BLOCKED"],
            "source_pages_timed_out": src["TIMED_OUT"],
            "source_pages_explicitly_excluded": src["EXPLICITLY_EXCLUDED"],
            "url_occurrences_extracted": occ,
            "url_relationships_discovered": max(self._rels_discovered, rel),
            "url_relationships_persisted": rel,
            "unique_destination_urls": uniq_http + nonhttp_count,
            "unique_http_destinations": uniq_http,
            "unique_http_destinations_validated": dest["VALIDATED"],
            "unique_http_destinations_failed": dest["FAILED"],
            "unique_http_destinations_blocked": dest["BLOCKED"],
            "unique_http_destinations_timed_out": dest["TIMED_OUT"],
            "unique_http_destinations_excluded": dest["EXPLICITLY_EXCLUDED"],
            "new_http_validations": valsrc["NEW_CHECK"],
            "reused_http_validations": valsrc["REUSED"],
            "updated_at": utc_now_iso(),
        }

    def _mirror_stats(self) -> Dict[str, Any]:
        m = self._mirror
        st = self._stats_from_counts(m["src"], m["occ"], m["rel"], m["valsrc"], m["dest"], len(m["nonhttp"]), self._job_status)
        im = self._img_mirror
        if im:
            st.update(self._img_stats_from_counts(im["occ"], im["rel"], im["valsrc"], im["state"]))
        return st

    def _write_job_row(self, st: Dict[str, Any]):
        """Single-row UPDATEs (O(1)) — what the realtime UI polls. Runs inside caller's txn."""
        if "unique_image_urls" in st:
            self._write_image_job_cols(st, st["updated_at"])
        self.conn.execute(
            """
            UPDATE on_page_audit_jobs SET
                status = ?, source_pages_total = ?, source_pages_pending = ?, source_pages_completed = ?,
                source_pages_failed = ?, source_pages_blocked = ?, source_pages_timed_out = ?,
                source_pages_explicitly_excluded = ?, url_occurrences_extracted = ?,
                url_relationships_discovered = ?, url_relationships_persisted = ?,
                explicitly_excluded_relationships = 0, unique_destination_urls = ?, unique_http_destinations = ?,
                unique_http_destinations_validated = ?, unique_http_destinations_failed = ?,
                unique_http_destinations_blocked = ?, unique_http_destinations_timed_out = ?,
                unique_http_destinations_excluded = ?, new_http_validations = ?, reused_http_validations = ?,
                updated_at = ?
            WHERE job_id = ?
            """,
            (
                st["status"], st["source_pages_total"], st["source_pages_pending"], st["source_pages_completed"],
                st["source_pages_failed"], st["source_pages_blocked"], st["source_pages_timed_out"],
                st["source_pages_explicitly_excluded"], st["url_occurrences_extracted"],
                st["url_relationships_discovered"], st["url_relationships_persisted"],
                st["unique_destination_urls"], st["unique_http_destinations"],
                st["unique_http_destinations_validated"], st["unique_http_destinations_failed"],
                st["unique_http_destinations_blocked"], st["unique_http_destinations_timed_out"],
                st["unique_http_destinations_excluded"], st["new_http_validations"], st["reused_http_validations"],
                st["updated_at"], self.job_id,
            ),
        )
        self.conn.execute(
            "UPDATE jobs SET total_records = ?, processed_records = ?, status = ?, updated_at = ? WHERE id = ?",
            (st["source_pages_total"], st["source_pages_processed"], st["status"], st["updated_at"], self.job_id),
        )

    def _flush_pipeline_sync(
        self,
        src_updates: List[Dict[str, Any]],
        rels: List[Dict[str, Any]],
        seeds: List[Dict[str, Any]],
        incs: Counter,
        self_seeds: List[Dict[str, Any]],
        dest_updates: List[Dict[str, Any]],
        status: str,
        img_rels: Optional[List[Dict[str, Any]]] = None,
        img_seeds: Optional[List[Dict[str, Any]]] = None,
        img_incs: Optional[Counter] = None,
        img_updates: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        One SQLite transaction for everything buffered (source pages + relationships + cache seeds +
        source-seeded results + destination results + the job progress row). Counter deltas are
        derived from exactly what this transaction writes, mirroring the SQL statement order, and
        are only applied to the in-memory mirror after a successful commit.
        """
        def _do():
            overlay: Dict[str, Optional[List[Any]]] = {}

            def cur(u: str) -> Optional[List[Any]]:
                if u not in overlay:
                    e = self._w_cache.get(u)
                    overlay[u] = list(e) if e is not None else None
                return overlay[u]

            d_dest: Counter = Counter()
            # (1) NEW_CHECK cache seeds: INSERT PENDING/referenced=1, or flip referenced 0 -> 1
            for sd in seeds:
                u = sd["normalized_url"]
                e = cur(u)
                if e is None:
                    overlay[u] = ["PENDING", 1]
                    d_dest["PENDING"] += 1
                elif not e[1]:
                    e[1] = 1
                    d_dest[e[0]] += 1
            # (2) source-seeded results: insert (referenced=0) or fill only a PENDING row
            for sc in self_seeds:
                u, st = sc["normalized_url"], sc["validation_state"]
                e = cur(u)
                if e is None:
                    overlay[u] = [st, 0]
                elif e[0] == "PENDING":
                    if e[1]:
                        d_dest["PENDING"] -= 1
                        d_dest[st] += 1
                    e[0] = st
            # (3) destination results: UPSERT
            for dr in dest_updates:
                u, st = dr["normalized_url"], dr["validation_state"]
                e = cur(u)
                if e is None:
                    overlay[u] = [st, 1]
                    d_dest[st] += 1
                else:
                    if e[1]:
                        d_dest[e[0]] -= 1
                        d_dest[st] += 1
                    e[0] = st

            d_src: Counter = Counter()
            occ = 0
            for su in src_updates:
                d_src["PENDING"] -= 1
                d_src[su["crawl_state"]] += 1
                occ += int(su["raw_occurrences_count"] or 0)
            d_val = Counter(r["validation_source"] for r in rels)
            nonhttp_new = {
                r["normalized_found_url"] for r in rels if r["found_url_scope"] in ("NON_HTTP", "FRAGMENT", "INVALID")
            } - self._mirror["nonhttp"]

            m = self._mirror
            src_c = Counter(m["src"]); dest_c = Counter(m["dest"]); val_c = Counter(m["valsrc"])
            for k, v in d_src.items():
                src_c[k] += v
            for k, v in d_dest.items():
                dest_c[k] += v
            for k, v in d_val.items():
                val_c[k] += v

            # ---- image deltas (image cache rows are created only by NEW_CHECK seeds / results)
            img_overlay: Dict[str, Optional[str]] = {}

            def icur(u: str) -> Optional[str]:
                if u not in img_overlay:
                    img_overlay[u] = self._w_img_cache.get(u)
                return img_overlay[u]

            d_img: Counter = Counter()
            for sd in (img_seeds or []):
                u = sd["normalized_url"]
                if icur(u) is None:
                    img_overlay[u] = "PENDING"
                    d_img["PENDING"] += 1
            for r in (img_updates or []):
                u, stt = r["normalized_url"], r["validation_state"]
                prev = icur(u)
                if prev is not None:
                    d_img[prev] -= 1
                d_img[stt] += 1
                img_overlay[u] = stt
            img_occ = sum(int(su.get("raw_image_occurrences_count") or 0) for su in src_updates)
            d_ival = Counter(r["validation_source"] for r in (img_rels or []))
            im = self._img_mirror
            ist_c = Counter(im["state"]); ival_c = Counter(im["valsrc"])
            for k, v in d_img.items():
                ist_c[k] += v
            for k, v in d_ival.items():
                ival_c[k] += v

            with self.conn:
                for k, v in self._write_spider_parts(src_updates).items():   # discovered pages: new PENDING / BLOCKED rows
                    src_c[k] += v
                rc, irc = self._write_source_parts(src_updates, rels, seeds, incs, self_seeds,
                                                   img_rels, img_seeds, img_incs)
                if dest_updates:
                    self._write_dest_parts(dest_updates)
                if img_updates:
                    self._write_image_parts(img_updates)
                stats = self._stats_from_counts(
                    src_c, m["occ"] + occ, m["rel"] + rc, val_c, dest_c, len(m["nonhttp"]) + len(nonhttp_new), status
                )
                stats.update(self._img_stats_from_counts(im["occ"] + img_occ, im["rel"] + irc, ival_c, ist_c))
                self._write_job_row(stats)
            return (overlay, src_c, occ, rc, val_c, dest_c, nonhttp_new, stats,
                    img_overlay, ist_c, ival_c, img_occ, irc)

        (overlay, src_c, occ, rc, val_c, dest_c, nonhttp_new, stats,
         img_overlay, ist_c, ival_c, img_occ, irc) = self._exec_with_retry(_do)
        for u, e in img_overlay.items():
            if e is not None:
                self._w_img_cache[u] = e
        im = self._img_mirror
        im["state"], im["valsrc"] = ist_c, ival_c
        im["occ"] += img_occ
        im["rel"] += irc
        if irc != len(img_rels or []):
            self._mirror_dirty = True
        for u, e in overlay.items():
            if e is not None:
                self._w_cache[u] = e
        m = self._mirror
        m["src"], m["valsrc"], m["dest"] = src_c, val_c, dest_c
        m["occ"] += occ
        m["rel"] += rc
        m["nonhttp"] |= nonhttp_new
        if rc != len(rels):
            # INSERT OR IGNORE skipped rows: per-type deltas are no longer provably exact.
            self._mirror_dirty = True
        return stats

    def _reconcile_mirror_sync(self) -> Dict[str, Any]:
        """Checkpoint reconciliation: authoritative full aggregation vs. the incremental mirror."""
        mirror = self._mirror_stats()
        db_stats = self.sync_job_counters(status_override=self._job_status)
        diffs = {k: (mirror[k], db_stats[k]) for k in self._MIRROR_KEYS if mirror[k] != db_stats[k]}
        self.metrics["reconciliations"] += 1
        if diffs or self._mirror_dirty:
            if diffs:
                self.metrics["reconciliation_mismatches"] += 1
                print(f"[RECONCILE] mirror != DB, adopting DB values: {diffs}", flush=True)
            self._mirror_from_stats(db_stats)
            self._w_img_cache = {r[0]: r[1] for r in self.conn.execute(
                "SELECT normalized_url, validation_state FROM on_page_image_validation_cache WHERE job_id = ?",
                (self.job_id,)).fetchall()}
            self._w_cache = {
                r[0]: [r[1], r[2]] for r in self.conn.execute(
                    "SELECT normalized_url, validation_state, referenced FROM on_page_validation_cache WHERE job_id = ?",
                    (self.job_id,),
                ).fetchall()
            }
        return {"diffs": diffs, "db": db_stats}

    # =====================================================================================
    # Destination registry: O(1) fast path, single-flight validation, source seeding
    # =====================================================================================
    @staticmethod
    def _is_seedable_source_result(res: Dict[str, Any]) -> bool:
        """
        A source-page fetch may satisfy destination validation only when it produced an
        authoritative origin HTTP outcome. WAF blocks/challenges, rate limits, timeouts,
        DNS/network/SSL errors, robots and SSRF outcomes are NOT seeded — the destination
        gets its own validation under the normal policy.
        """
        return (
            res.get("terminal_state") == "VALIDATED"
            and res.get("http_status") is not None
            and not res.get("is_primary_waf")
            and res.get("status_bucket") != "WAF blocked"
            and res.get("waf_status") in ("NONE", "ORIGIN_FORBIDDEN", "", None)
        )

    def _dest_record(self, url: str, scope: str, res: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "job_id": self.job_id,
            "normalized_url": url,
            "url_scope": scope,
            "validation_state": res["terminal_state"],
            "initial_http_status": res["initial_http_status"],
            "http_status": res["http_status"],
            "final_url": res["final_url"],
            "redirect_count": res["redirect_count"],
            "redirect_chain": json.dumps(res["redirect_chain"]),
            "response_time_ms": res["response_time_ms"],
            "content_type": res["content_type"],
            "status_bucket": res["status_bucket"],
            "status_classification": res["status_classification"],
            "remark": res["remark"],
            "error_type": res["error_type"],
            "error_message": res["error_message"],
            "robots_status": res["robots_status"],
            "waf_status": res["waf_status"],
            "checked_at": utc_now_iso(),
        }

    def _note_primary_result(self, res: Dict[str, Any]):
        """Non-WAF primary response: reset the WAF streak (existing semantics); only healthy
        responses (<500, not 429, no transport error) count toward the gradual RPS increase."""
        st = res.get("http_status")
        if st is not None and st < 500 and st != 429 and not res.get("error_type", "").startswith(("Timeout", "DNS", "Connection", "Network", "SSL")):
            self._note_primary_ok()
        else:
            self.consecutive_waf = 0

    def _dest_done(self):
        self._dest_outstanding -= 1
        if self._dest_outstanding <= 0:
            self._dest_outstanding = 0
            if getattr(self, "_dest_idle", None) is not None:
                self._dest_idle.set()

    def _note_recheck(self, kind: str, url: str, rec: Dict[str, Any]) -> None:
        if self._rechecking:
            return
        if rec.get("status_bucket") in TRANSIENT_BUCKETS or rec.get("http_status") in (502, 503, 504):
            self._recheck_items.append((kind, url, rec))

    async def _complete_destination(self, url: str, rec: Dict[str, Any]):
        self._note_recheck("dest", url, rec)
        self._dest_state[url] = rec["validation_state"]
        fut = self._inflight.pop(url, None)
        if fut is not None and not fut.done():
            fut.set_result(rec)
        if getattr(self, "_write_q", None) is not None:
            await self._write_q.put(("dest", rec))

    async def _schedule_destination(self, url: str, scope: str):
        """Called for each newly referenced HTTP destination (NEW_CHECK)."""
        if url in self._dest_state or url in self._inflight:
            return  # already validated, or exactly one validation is already queued/in flight
        if url in self._pending_source_norms:
            self._awaiting_source[url] = scope  # its own source fetch will satisfy it
            return
        self._inflight[url] = asyncio.get_running_loop().create_future()
        self._dest_outstanding += 1
        self._dest_idle.clear()
        q = self._dest_q
        await q.put({"normalized_url": url, "url_scope": scope, "waf_requeues": 0})
        self.metrics["dest_q_peak"] = max(self.metrics["dest_q_peak"], q.qsize())

    async def validate_destination(self, client: httpx.AsyncClient, url: str, scope: str = "INTERNAL") -> Dict[str, Any]:
        """
        Single-flight destination validation (need_body=False). Concurrent callers for the same
        normalized URL share ONE HTTP validation and receive the same result object; callers after
        completion get the cached terminal state without any request. Shares the registry with the
        pipeline's destination workers.
        """
        if url in self._dest_state:
            return {"normalized_url": url, "validation_state": self._dest_state[url], "reused": True}
        fut = self._inflight.get(url)
        if fut is not None:
            return await asyncio.shield(fut)
        fut = asyncio.get_running_loop().create_future()
        self._inflight[url] = fut
        try:
            res = await self.fetch_url_manual_redirects(client, url, need_body=False)
            self.metrics["dest_validations"] += 1
            if self._is_primary_host(url):
                if res["is_primary_waf"]:
                    if self._note_primary_waf():
                        await self._trigger_primary_cooldown(client)
                else:
                    self._note_primary_result(res)
            rec = self._dest_record(url, scope, res)
            await self._complete_destination(url, rec)
            return rec
        except BaseException as e:
            self._inflight.pop(url, None)
            if not fut.done():
                fut.set_exception(e)
                fut.exception()  # mark retrieved
            raise

    # -------------------------------- image registry (separate cache, same single-flight rules)
    @staticmethod
    def _image_issue(url: str, res: Dict[str, Any]) -> str:
        """A 2xx image response that isn't a usable image, or "". The bytes decide when we have them (image_sniff):
        a real JPEG sent as application/octet-stream is an image, an HTML error page sent as image/jpeg is not.
        Without bytes (an older record, a reused result) the Content-Type rules apply as before."""
        st = res.get("http_status")
        if res.get("terminal_state") != "VALIDATED" or st is None or not (200 <= st <= 299):
            return ""
        ct = (res.get("content_type") or "").split(";")[0].strip().lower()
        path = urllib.parse.urlsplit(url).path.lower()
        looks_image = path.endswith(IMAGE_EXTENSIONS)
        head = res.get("image_head")
        if head is not None:
            s = sniff_image(head)
            if s["kind"] == "image":
                return ""                                   # valid image bytes, whatever the header says
            if s["kind"] == "empty":
                return "EMPTY_IMAGE: the response body is empty"
            if s["kind"] == "html":
                return f"NOT_AN_IMAGE_CONTENT_TYPE: HTTP {st} returned an HTML page instead of an image (Content-Type '{ct}')"
            if ct in SNIFFABLE_TYPES:                       # says JPEG / PNG / ... but the bytes are none of them
                return f"NOT_AN_IMAGE_CONTENT_TYPE: Content-Type is '{ct}' but the bytes are not a valid image"
            if ct.startswith("image/"):
                return ""                                   # an image type we can't read (JPEG XL ...): no verdict
        if ct and not ct.startswith("image/"):
            if looks_image:
                return f"CONTENT_TYPE_MISMATCH: URL looks like an image but Content-Type is '{ct}'"
            return f"NOT_AN_IMAGE_CONTENT_TYPE: Content-Type is '{ct}'"
        if res.get("content_length") == 0:
            return "EMPTY_IMAGE: Content-Length is 0"
        return ""

    async def _inspect_image(self, res: Dict[str, Any]) -> Dict[str, Any]:
        """Visual image QC facts from the body the image GET read (image_inspect), decoded off the event loop. The
        bytes are dropped here: only the small facts stay on the result."""
        body = res.pop("image_body", None)
        cut = res.pop("image_cut", False)
        if body is None:
            return res
        try:
            res["image_facts"] = await image_inspect.inspect_async(body, complete=not cut,
                                                                   declared_length=res.get("content_length"))
        except Exception as e:                                  # noqa: BLE001 - never lose the HTTP verdict over it
            res["image_facts"] = {"state": "DECODE_FAILED", "error": f"{type(e).__name__}"}
        self.metrics["image_inspected"] = self.metrics.get("image_inspected", 0) + 1
        return res

    def _image_record(self, url: str, image_type: str, internal_external: str, res: Dict[str, Any]) -> Dict[str, Any]:
        rec = self._dest_record(url, "", res)
        rec.pop("url_scope", None)
        rec.update(image_type=image_type, internal_external=internal_external,
                   content_length=res.get("content_length"), image_issue=self._image_issue(url, res))
        facts = res.get("image_facts")
        if facts and res.get("cache_headers") is not None:   # its caching headers, for the caching check
            facts = {**facts, "cache": res["cache_headers"]}
        rec["image_facts"] = json.dumps(facts, separators=(",", ":"), sort_keys=True) if facts else ""
        if res.get("image_head") is not None:               # evidence: what the bytes are ("JPEG 900x506")
            got = describe_image(sniff_image(res["image_head"]))
            if got and not rec.get("image_issue"):
                rec["remark"] = f"{rec.get('remark') or ''}{'; ' if rec.get('remark') else ''}image bytes: {got}"[:500]
        return rec

    async def _recheck_transient(self, client: httpx.AsyncClient) -> None:
        """Second check of every link / image that failed for a network reason (DNS, connection, timeout, SSL) or a
        temporary server error (502-504): calmly, a few at a time, with longer timeouts. A link that answers now gets
        its real status (remark says it recovered); one that fails again is confirmed. So a blip during a busy crawl
        no longer ends up in the report as 'DNS / network issue'."""
        items: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for kind, url, rec in self._recheck_items:
            items[(kind, url)] = rec
        self._recheck_items = []
        if not items:
            return
        m = self.metrics
        m["rechecked"] = len(items)
        print(f"[PIPELINE] Second check of {len(items):,} links / images that failed for a network reason", flush=True)
        self._rechecking = True
        await asyncio.sleep(3)                       # let a passing blip clear
        tmo = httpx.Timeout(connect=max(15.0, self.connect_timeout * 3), read=max(45.0, self.read_timeout * 3),
                            write=settings.WRITE_TIMEOUT, pool=60.0)
        sem = asyncio.Semaphore(RECHECK_CONCURRENCY)
        host_sems: Dict[str, asyncio.Semaphore] = {}
        t0 = time.monotonic()

        def host_of(url: str) -> str:
            return (urllib.parse.urlsplit(url).hostname or "unknown").lower()

        def host_sem(url: str) -> asyncio.Semaphore:
            h = host_of(url)
            if h not in host_sems:
                if RECHECK_PER_HOST:
                    cap = RECHECK_PER_HOST
                elif hasattr(self, "primary_hosts") and self._is_primary_host(url):
                    cap = getattr(self, "source_concurrency", 8)
                else:
                    cap = getattr(self, "per_host_concurrency", 6)
                host_sems[h] = asyncio.Semaphore(max(1, min(cap, RECHECK_CONCURRENCY)))
            return host_sems[h]

        async def one(kind: str, url: str, old: Dict[str, Any]):
            # the host's slot first, then one of all: a URL waiting for its host holds no slot another host could use
            async with host_sem(url), sem:
                if self._stop_requested:
                    return
                try:
                    # images: keep the first bytes for the verdict; links: the call is exactly as before
                    res = await self.fetch_url_manual_redirects(client, url, need_body=False, kind="recheck", timeout=tmo,
                                                                **({"sniff_head": True, "inspect_body": True}
                                                                   if kind == "image" else {}))
                    if kind == "image":
                        res = await self._inspect_image(res)
                except Exception:
                    return
            still = res["status_bucket"] in TRANSIENT_BUCKETS or res.get("http_status") in (502, 503, 504)
            if kind == "dest":
                rec = self._dest_record(url, old.get("url_scope", ""), res)
            else:
                rec = self._image_record(url, old.get("image_type", ""), old.get("internal_external", ""), res)
            if still:
                rec["remark"] = f"{rec['remark']} (confirmed on a second check)"
                m["recheck_confirmed"] = m.get("recheck_confirmed", 0) + 1
            else:
                rec["remark"] = f"{rec['remark']} (worked on a second check; first try: {str(old.get('remark') or '')[:90]})"
                m["recheck_recovered"] = m.get("recheck_recovered", 0) + 1
            if kind == "dest":
                self._dest_state[url] = rec["validation_state"]
                await self._write_q.put(("dest", rec))
            else:
                self._img_state[url] = rec["validation_state"]
                await self._write_q.put(("image", rec))

        # hosts taken in turn, so one host with many dead URLs does not keep the others waiting
        by_host: Dict[str, List[Tuple[str, str, Dict[str, Any]]]] = defaultdict(list)
        for (k, u), r in items.items():
            by_host[host_of(u)].append((k, u, r))
        order = [x for group in itertools.zip_longest(*by_host.values()) for x in group if x is not None]
        try:
            await asyncio.gather(*(one(k, u, r) for k, u, r in order))
        finally:
            self._rechecking = False
            m["recheck_s"] = round(time.monotonic() - t0, 1)
            m["recheck_hosts"] = len(by_host)
        print(f"[PIPELINE] Second check: {m.get('recheck_recovered', 0):,} worked, {m.get('recheck_confirmed', 0):,} confirmed "
              f"({len(by_host):,} hosts, {m['recheck_s']:,.1f} s)", flush=True)

    def _reload_recheck_items(self) -> None:
        """After a restart: the URLs that failed for a network reason before it and have not had their second check
        yet are listed again (PERF-FU-02: the list was only in memory, so they kept their first answer unchecked).
        A URL whose remark says it was already checked twice is not checked a third time."""
        self._recheck_items = []
        buckets = ",".join("?" * len(TRANSIENT_BUCKETS))
        mark = f"%{RECHECKED_MARK}%"
        for table, kind, cols in (("on_page_validation_cache", "dest", "url_scope, '', ''"),
                                  ("on_page_image_validation_cache", "image", "'', image_type, internal_external")):
            try:
                rows = self.conn.execute(
                    f"SELECT normalized_url, status_bucket, http_status, remark, {cols} FROM {table} "
                    f"WHERE job_id = ? AND validation_state != 'PENDING' "
                    f"AND (status_bucket IN ({buckets}) OR http_status IN (502, 503, 504)) "
                    f"AND COALESCE(remark, '') NOT LIKE ? ORDER BY normalized_url",
                    (self.job_id, *TRANSIENT_BUCKETS, mark)).fetchall()
            except sqlite3.OperationalError:          # an older crawl file without the table
                continue
            for u, bucket, status, remark, scope, itype, ie in rows:
                self._recheck_items.append((kind, u, {"normalized_url": u, "status_bucket": bucket, "http_status": status,
                                                      "remark": remark, "url_scope": scope, "image_type": itype,
                                                      "internal_external": ie}))
        if self._recheck_items:
            print(f"[PIPELINE] Resumed: {len(self._recheck_items):,} links / images that failed for a network reason "
                  "before the restart wait for their second check", flush=True)

    def _img_done(self):
        self._img_outstanding -= 1
        if self._img_outstanding <= 0:
            self._img_outstanding = 0
            if self._img_idle is not None:
                self._img_idle.set()

    async def _complete_image(self, url: str, rec: Dict[str, Any]):
        self._note_recheck("image", url, rec)
        self._img_state[url] = rec["validation_state"]
        fut = self._img_inflight.pop(url, None)
        if fut is not None and not fut.done():
            fut.set_result(rec)
        if getattr(self, "_write_q", None) is not None:
            await self._write_q.put(("image", rec))

    async def _schedule_image(self, url: str, image_type: str, internal_external: str):
        if url in self._img_state or url in self._img_inflight:
            return
        self._img_inflight[url] = asyncio.get_running_loop().create_future()
        self._img_outstanding += 1
        self._img_idle.clear()
        await self._img_q.put({"normalized_url": url, "image_type": image_type,
                               "internal_external": internal_external, "waf_requeues": 0})

    async def validate_image(self, client: httpx.AsyncClient, url: str, image_type: str = "HTTPS_IMAGE",
                             internal_external: str = "INTERNAL_IMAGE") -> Dict[str, Any]:
        """Single-flight image validation (shares the registry with the pipeline's image workers)."""
        if url in self._img_state:
            return {"normalized_url": url, "validation_state": self._img_state[url], "reused": True}
        fut = self._img_inflight.get(url)
        if fut is not None:
            return await asyncio.shield(fut)
        fut = asyncio.get_running_loop().create_future()
        self._img_inflight[url] = fut
        try:
            res = await self._inspect_image(await self.fetch_url_manual_redirects(
                client, url, need_body=False, kind="image", discard_limit=self.image_discard_body_limit, inspect_body=True))
            self.metrics["image_validations"] += 1
            rec = self._image_record(url, image_type, internal_external, res)
            await self._complete_image(url, rec)
            return rec
        except BaseException as e:
            self._img_inflight.pop(url, None)
            if not fut.done():
                fut.set_exception(e)
                fut.exception()
            raise

    def request_stop(self):
        """Graceful interruption: stop feeding sources, finish in-flight work, flush, return.
        Queued-but-unstarted destinations stay PENDING in the DB and are rescheduled on resume."""
        self._stop_requested = True
        ev, loop = getattr(self, "_stop_ev", None), getattr(self, "_stop_loop", None)
        if ev is not None and loop is not None:
            try:
                loop.call_soon_threadsafe(ev.set)
            except RuntimeError:                   # loop already closed
                pass

    async def _unless_stopped(self, coro):
        """Await a request, but give it up as soon as the run is paused / stopped: with many workers queued at the
        site's rate limit, waiting for each of them to get its turn first would make a pause take minutes."""
        ev = getattr(self, "_stop_ev", None)
        if ev is None:
            return await coro
        task = asyncio.ensure_future(coro)
        if not ev.is_set():
            waiter = asyncio.ensure_future(ev.wait())
            try:
                await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                waiter.cancel()
            if task.done():
                return task.result()
        task.cancel()
        try:
            await task
        except BaseException:
            pass
        raise _Stopped()

    def _parse_and_classify(self, src_url: str, final_url: str, html: str, seo_ctx: Optional[Tuple[str, str]] = None,
                            listeners: Sequence[Any] = (), closers: Sequence[Any] = ()):
        """ONE Parser pass per page: links, canonical, hreflang, meta tags, data-pageType, title, images and
        the SEO signals. seo_ctx=(x_robots_tag, checked_at) requests the SEO row (2xx HTML pages only)."""
        rules = getattr(self, "url_rules", None)
        if self.spider and self.spider_filter is not None:
            sr = getattr(self, "_scoped_rules", None)
            if sr is None or sr.base is not (rules or URL_RULES_DEFAULT):
                sr = self._scoped_rules = _ScopedRules(rules or URL_RULES_DEFAULT, self.spider_hosts, self.spider_filter,
                                                       on_reject=lambda: self._spider_stats.update(scope=1))
            rules = sr
        raw_occ, rels, parser = extract_on_page_urls(src_url, final_url, html, rules, listeners, closers)
        raw_img, img_rels = 0, []
        if self.audit_images:
            source_host = (urllib.parse.urlsplit(final_url or src_url).hostname or "").lower()
            raw_img, img_rels = extract_on_page_images(parser, source_host, rules)   # same Parser instance
        excl = {"urls": getattr(parser, "excluded_urls", []), "images": getattr(parser, "excluded_images", []),
                "found_urls": getattr(parser, "discovered_url_count", 0), "found_images": getattr(parser, "discovered_image_count", 0)}
        seo = None
        if seo_ctx is not None:
            seo = seo_page_facts(self.job_id, src_url, final_url, parser, rels, seo_ctx[0], seo_ctx[1],
                                 seo_ctx[2] if len(seo_ctx) > 2 else "")
        t1, t2, _ = self.classifier.extract_meta_tags(html[:32768], parser=None)
        title = " ".join((parser.title or "").split())[:300]
        if t1 and t2:
            return raw_occ, rels, t2, t1, "META_TAG", t1, t2, raw_img, img_rels, title, seo, excl
        clf = self.classifier.classify_from_html(src_url, final_url, html, parser=parser)
        return (raw_occ, rels, clf.business or "NEEDS_REVIEW", clf.page_type or "NEEDS_REVIEW",
                clf.method, clf.tag_1, clf.tag_2, raw_img, img_rels, title, seo, excl)

    def performance_summary(self) -> Dict[str, Any]:
        m = self.metrics
        elapsed = max(1e-6, time.monotonic() - m["started_monotonic"])
        lat = sorted(m["latencies_ms"])
        fl = sorted(m["db_flush_ms"])
        cpu = m["cpu_samples"]
        st = self._mirror_stats() if self._mirror else {}
        return {
            "elapsed_sec": round(elapsed, 1),
            "source_fetches": m["source_fetches"],
            "source_pages_per_sec": round(self._run_sources_done / elapsed, 2) if hasattr(self, "_run_sources_done") else None,
            "dest_validations_http": m["dest_validations"],
            "dest_validations_per_sec": round(m["dest_validations"] / elapsed, 2),
            "source_seeded_validations": m["source_seeded_validations"],
            "dest_skipped_already_validated": m["dest_validations_skipped_cached"],
            "relationships_persisted_this_run": (st.get("url_relationships_persisted", 0) - getattr(self, "_run_rel_base", 0)) if st else 0,
            "http_requests_total": m["http_requests"],
            "primary_requests_paced": m["primary_requests"],
            "robots_fetches": self.robots.fetch_count,
            "achieved_primary_rps": round(m["primary_requests"] / elapsed, 2),
            "peak_primary_rps_1s": m.get("peak_primary_rps_1s", 0),
            "target_rps_final": self.target_rps,
            "akamai_cooldowns": self.cooldown_count,
            "waf_events": m["waf_events"],
            "status_403": m["status_403"],
            "status_429": m["status_429"],
            "timeouts": m["timeouts"],
            "network_errors": m["network_errors"],
            "latency_avg_ms": round(sum(lat) / len(lat), 1) if lat else 0.0,
            "latency_p95_ms": round(lat[int(len(lat) * 0.95) - 1], 1) if lat else 0.0,
            "db_flushes": m["db_flushes"],
            "db_rows_written": m["db_rows_written"],
            "db_writes_per_sec": round(m["db_rows_written"] / elapsed, 1),
            "db_flush_avg_ms": round(sum(fl) / len(fl), 2) if fl else 0.0,
            "db_flush_p95_ms": round(fl[int(len(fl) * 0.95) - 1], 2) if fl else 0.0,
            "write_q_peak": m["write_q_peak"],
            "dest_q_peak": m["dest_q_peak"],
            "parse_q_peak": m["parse_q_peak"],
            "rss_peak_mb": m["rss_peak_mb"],
            "cpu_avg_pct": round(sum(cpu) / len(cpu), 1) if cpu else 0.0,
            "cpu_peak_pct": round(max(cpu), 1) if cpu else 0.0,
            "reconciliations": m["reconciliations"],
            "reconciliation_mismatches": m["reconciliation_mismatches"],
            "rps_history": m["rps_history"][-50:],
            "image_validations_http": m["image_validations"],
            "image_validations_per_sec": round(m["image_validations"] / elapsed, 2),
            "image_skipped_already_validated": m["image_validations_skipped_cached"],
            "requests_by_kind": dict(m["requests_by_kind"]),
            "primary_requests_by_kind": dict(m["primary_requests_by_kind"]),
            "request_rate_by_kind": {k: round(v / elapsed, 2) for k, v in m["requests_by_kind"].items()},
            "robots_blocked": m["robots_blocked"],
            "host_budgets": {k: b.snapshot() for k, b in self.host_budgets.items()},
        }

    def _write_progress_json(self, stats: Dict[str, Any]):
        if not self.progress_json_path:
            return
        tmp = self.progress_json_path + ".tmp"
        d = os.path.dirname(self.progress_json_path)
        if d:
            os.makedirs(d, exist_ok=True)
        out = dict(stats)
        out["rss_mb"] = round(psutil.Process().memory_info().rss / (1024 * 1024), 1)
        out["target_rps"] = self.target_rps
        out["akamai_cooldowns_triggered"] = self.cooldown_count
        out["performance"] = self.performance_summary()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2, default=str)
        os.replace(tmp, self.progress_json_path)

    async def _writer_loop(self, q: asyncio.Queue):
        """The only SQLite writer. Bounded input queue; flushes on size or time; O(1) progress row;
        full aggregation only at reconcile checkpoints."""
        src_u: List[Dict[str, Any]] = []
        rels: List[Dict[str, Any]] = []
        seeds: List[Dict[str, Any]] = []
        incs: Counter = Counter()
        sseeds: List[Dict[str, Any]] = []
        dests: List[Dict[str, Any]] = []
        irels: List[Dict[str, Any]] = []
        iseeds: List[Dict[str, Any]] = []
        iincs: Counter = Counter()
        iupd: List[Dict[str, Any]] = []
        force = False
        barriers: List[asyncio.Event] = []
        last_flush = time.monotonic()
        last_reconcile = time.monotonic()
        last_progress = 0.0
        last_log = time.monotonic()
        proc = psutil.Process()
        proc.cpu_percent(None)
        done = False
        m = self.metrics
        while not done:
            timeout = max(0.05, self.flush_interval_sec - (time.monotonic() - last_flush))
            try:
                pkt = await asyncio.wait_for(q.get(), timeout)
            except asyncio.TimeoutError:
                pkt = ("tick",)
            if pkt is None:
                done = True
            else:
                kind = pkt[0]
                if kind == "source":
                    _, su, rr, sd, ic, ir, isd, iic = pkt
                    src_u.append(su); rels.extend(rr); seeds.extend(sd); incs.update(ic)
                    irels.extend(ir); iseeds.extend(isd); iincs.update(iic)
                elif kind == "image":
                    iupd.append(pkt[1])
                elif kind == "seed":
                    sseeds.append(pkt[1])
                elif kind == "dest":
                    dests.append(pkt[1])
                elif kind == "status":
                    force = True
                elif kind == "barrier":                    # spider: commit now and tell the waiter
                    force = True
                    barriers.append(pkt[1])
            m["write_q_peak"] = max(m["write_q_peak"], q.qsize())
            now = time.monotonic()
            pending = len(src_u) + len(sseeds) + len(dests) + len(iupd)
            due = (
                done or force
                or len(src_u) >= self.batch_size
                or (len(sseeds) + len(dests) + len(iupd)) >= self.batch_size * 4
                or (pending and now - last_flush >= self.flush_interval_sec)
            )
            if due and (pending or force or done):
                t0 = time.perf_counter()
                stats = await asyncio.to_thread(
                    self._flush_pipeline_sync, src_u, rels, seeds, incs, sseeds, dests, self._job_status,
                    irels, iseeds, iincs, iupd,
                )
                self._reservoir_add(m["db_flush_ms"], (time.perf_counter() - t0) * 1000.0)
                if self.spider:                            # committed: feed the rows found, settle admissions
                    self._spider_after_flush()
                for ev in barriers:
                    ev.set()
                barriers = []
                m["db_flushes"] += 1
                m["db_rows_written"] += (len(src_u) * 2 + len(rels) + len(seeds) + len(sseeds) + len(dests) * 2
                                         + len(irels) + len(iseeds) + len(iupd))
                src_u, rels, seeds, sseeds, dests = [], [], [], [], []
                irels, iseeds, iupd = [], [], []
                incs = Counter()
                iincs = Counter()
                force = False
                last_flush = time.monotonic()
                if now - last_progress >= self.progress_interval_sec or done:
                    rss = proc.memory_info().rss / (1024 * 1024)
                    m["rss_peak_mb"] = round(max(m["rss_peak_mb"], rss), 1)
                    m["cpu_samples"].append(proc.cpu_percent(None))
                    await asyncio.to_thread(self._write_progress_json, stats)
                    last_progress = now
                if now - last_log >= 10.0:
                    el = max(0.01, now - m["started_monotonic"])
                    dd = sum(
                        stats[k] for k in ("unique_http_destinations_validated", "unique_http_destinations_failed",
                                           "unique_http_destinations_blocked", "unique_http_destinations_timed_out",
                                           "unique_http_destinations_excluded"))
                    print(
                        f"[PIPELINE] Sources {stats['source_pages_processed']:,}/{stats['source_pages_total']:,} "
                        f"({self._run_sources_done/el:.1f} pg/s) | Rels {stats['url_relationships_persisted']:,} | "
                        f"Dest {dd:,}/{stats['unique_http_destinations']:,} (http {m['dest_validations']:,}) | "
                        f"rps {m['primary_requests']/el:.2f}/{self.target_rps} | cooldowns {self.cooldown_count}",
                        flush=True,
                    )
                    last_log = now
            buffered = len(src_u) + len(sseeds) + len(dests) + len(iupd)
            if not done and self.reconcile_interval_sec and now - last_reconcile >= self.reconcile_interval_sec and not buffered:
                await asyncio.to_thread(self._reconcile_mirror_sync)
                last_reconcile = time.monotonic()

    # =====================================================================================
    # Spider mode: internal links become source pages of the same inventory
    # =====================================================================================
    SPIDER_LINK_TYPES = frozenset({"ANCHOR", "AREA"})
    SPIDER_SKIP_EXT = re.compile(
        r"\.(?:pdf|zip|gz|tgz|rar|7z|tar|exe|dmg|msi|apk|iso|bin|jpe?g|png|gif|webp|avif|svg|bmp|ico|tiff?|heic|"
        r"mp4|m4v|mov|avi|wmv|webm|mkv|mp3|wav|ogg|m4a|flac|css|js|mjs|json|xml|rss|atom|txt|csv|docx?|xlsx?|pptx?|"
        r"odt|ods|odp|rtf|eps|psd|woff2?|ttf|otf|eot)$", re.I)

    def _spider_key_of(self, url: str) -> str:
        fn = self.spider_key
        if fn is None:
            return url
        try:
            return fn(url) or url
        except Exception:                                  # noqa: BLE001  a bad hook never stops the crawl
            return url

    def _spider_load(self) -> None:
        """Resume-aware: every inventory row's key and depth (seeds and discovered pages), the authoritative admitted
        count (COUNT(*) of the inventory), the pages already fetched and the next row id. Rows without a dedup_key
        (seeds, older working files) get theirs here; the first row of a key wins, later duplicates stay unkeyed."""
        self._spider_keys = {}
        self._spider_heap = []
        self._spider_unfetched = {}
        self._spider_fetched = set()
        self._spider_stats = Counter()
        self._spider_uncommitted = 0
        self._spider_extra = []
        self._spider_lowered_after_fetch = 0
        rows = 0
        top = 0
        backfill: List[Tuple[str, str]] = []
        for norm, depth, sid, dkey, state in self.conn.execute(
                "SELECT normalized_source_url, COALESCE(crawl_depth, 0), source_page_id, COALESCE(dedup_key, ''), crawl_state "
                "FROM on_page_source_pages WHERE job_id = ? ORDER BY rowid", (self.job_id,)):
            rows += 1
            d = int(depth or 0)
            k = dkey or self._spider_key_of(norm)
            old = self._spider_keys.get(k)
            if old is None:
                self._spider_keys[k] = (d, norm)
                if not dkey:
                    backfill.append((k, norm))
            elif d < old[0]:
                self._spider_keys[k] = (d, old[1])
            if state != "PENDING":
                self._spider_fetched.add(norm)
            if isinstance(sid, str) and sid.startswith("SRC_") and sid[4:].isdigit():
                top = max(top, int(sid[4:]))
        if backfill:
            with self.conn:
                self.conn.executemany(
                    "UPDATE OR IGNORE on_page_source_pages SET dedup_key = ? WHERE job_id = ? AND normalized_source_url = ? "
                    "AND COALESCE(dedup_key, '') = ''", [(k, self.job_id, n) for k, n in backfill])
        self._spider_rows = rows                            # admitted = inventory rows (seeds included)
        self._spider_next_id = top + 1
        self._spider_resumed = bool(self._spider_fetched)   # pages fetched by an earlier run: exact depths at the end

    def _spider_follows(self, item: Dict[str, Any], res: Dict[str, Any], seo_row: Optional[Dict[str, Any]]) -> bool:
        """May this fetched page's links be followed? 2xx HTML on one of the crawl hosts, not nofollow, not at the
        depth limit. Redirect hops don't add depth: links are resolved against the final URL at parent depth + 1."""
        st = res.get("http_status")
        if st is None or not 200 <= st <= 299:
            return False
        ctype = str(res.get("content_type") or "").lower()
        if ctype and "html" not in ctype:
            return False
        host = (urllib.parse.urlsplit(res.get("final_url") or item["normalized_source_url"]).hostname or "").lower()
        if self.spider_hosts and host not in self.spider_hosts:
            return False
        if seo_row is not None and int(seo_row.get("nofollow") or 0):
            self._spider_stats["page_nofollow"] += 1
            return False
        depth = self._spider_depth_of(item)
        if self.spider_max_depth is not None and depth >= self.spider_max_depth:
            self._spider_stats["page_at_max_depth"] += 1
            return False
        return True

    def _spider_depth_of(self, item: Dict[str, Any]) -> int:
        """The page's current (minimum known) depth: it may have been lowered while the page was in flight."""
        norm = item["normalized_source_url"]
        known = self._spider_keys.get(self._spider_key_of(norm))
        d = int(item.get("crawl_depth") or 0)
        return min(d, known[0]) if known is not None and known[1] == norm else d

    def _spider_link_target(self, url: str, scope: Any, link_types: Any, rel: Any) -> Optional[str]:
        """The candidate rules shared by live discovery and the final depth pass: a followable navigation link to an
        HTML page on one of the crawl hosts. Returns the rejection reason, or None when the link may be followed."""
        types = link_types if isinstance(link_types, (set, frozenset, list, tuple)) else [link_types]
        if not (set(types) & self.SPIDER_LINK_TYPES):
            return "type"
        if not url.startswith(("http://", "https://")):
            return "type"
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").lower()
        if scope != "INTERNAL" or (self.spider_hosts and host not in self.spider_hosts):
            return "external"
        if "nofollow" in str(rel or "").lower().split():
            return "nofollow"
        if self.SPIDER_SKIP_EXT.search(parts.path or ""):
            return "not_a_page"
        if self.spider_filter is not None:
            try:
                if self.spider_filter(url):
                    return "scope"
            except Exception:                              # noqa: BLE001  a bad hook never stops the crawl
                pass
        return None

    def _spider_lower(self, key: str, depth: int, fixes: List[Dict[str, Any]]) -> bool:
        """Keep the minimum known depth of an inventory row, whatever its crawl state (no refetch). Returns True when
        the depth was lowered."""
        known = self._spider_keys.get(key)
        if known is None or depth >= known[0]:
            return False
        norm = known[1]
        self._spider_keys[key] = (depth, norm)
        queued = self._spider_unfetched.get(norm)
        if queued is not None:                             # still waiting: the heap re-sorts it
            queued["crawl_depth"] = depth
        if norm in self._spider_fetched:                   # its links were followed at the old depth: final pass
            self._spider_lowered_after_fetch += 1
            self._spider_stats["depth_corrections"] += 1   # a fetched page's stored depth lowered (no refetch)
        fixes.append({"job_id": self.job_id, "dedup_key": key, "normalized_source_url": norm, "crawl_depth": depth})
        return True

    def _admit(self, key: str, url: str, depth: int, parent: str) -> Optional[Dict[str, Any]]:
        """ATOMIC ADMISSION. Decides in one synchronous step (no await: every parse worker runs on this event loop,
        so no other worker can interleave) whether the URL becomes a new inventory row: not known, within the depth
        limit, within max_pages. Reserves the key, counts the slot and assigns the row id. Whatever happens after
        (robots.txt lookup, the writer) only changes the row's state; the SQLite unique index on dedup_key refuses a
        duplicate row even if this bookkeeping were wrong (see _write_spider_parts)."""
        st = self._spider_stats
        if key in self._spider_keys:
            st["duplicate"] += 1
            return None
        if self.spider_max_depth is not None and depth > self.spider_max_depth:
            st["depth"] += 1
            return None
        if self._spider_rows >= self.spider_max_pages:
            st["limit"] += 1
            return None
        self._spider_keys[key] = (depth, url)
        self._spider_rows += 1
        st["admitted"] += 1
        sid = f"SRC_{self._spider_next_id:06d}"
        self._spider_next_id += 1
        return {"job_id": self.job_id, "source_page_url": url, "source_page_id": sid, "normalized_source_url": url,
                "dedup_key": key, "language": URLNormalizer.detect_language(url).upper() or "UNKNOWN",
                "crawl_depth": depth, "discovery_source": "link", "discovered_from": parent, "crawl_state": "PENDING",
                "robots_status": "PENDING", "error_type": "", "error_message": "", "remark": "", "checked_at": None}

    async def _spider_settle(self, client: httpx.AsyncClient, admitted: List[Dict[str, Any]]):
        """robots.txt for admitted rows (state only; the slot is already counted). Returns (rows, feed items)."""
        rows: List[Dict[str, Any]] = []
        feed: List[Dict[str, Any]] = []
        now = utc_now_iso()
        for row in admitted:
            url = row["normalized_source_url"]
            self._pending_source_norms.add(url)           # a link check of this URL waits for its page fetch
            try:
                ok, why = await self.robots.check(client, url)
            except Exception:                              # noqa: BLE001  unreadable robots.txt: no rules (RFC 9309)
                ok, why = True, ""
            if not ok:                                     # recorded, never requested
                self._pending_source_norms.discard(url)
                self._spider_stats["robots"] += 1
                row.update(crawl_state="BLOCKED", robots_status="DISALLOWED", error_type="ROBOTS_BLOCKED",
                           error_message=f"Disallowed by robots.txt {why}".strip(),
                           remark="Found through a link; disallowed by robots.txt, not requested", checked_at=now)
                rows.append(row)
                continue
            self._spider_stats["enqueued"] += 1
            rows.append(row)
            feed.append({"source_page_url": url, "normalized_source_url": url, "source_page_id": row["source_page_id"],
                         "language": row["language"], "waf_requeues": 0, "crawl_depth": row["crawl_depth"],
                         "discovery_source": "link"})
        self._spider_uncommitted += len(feed)              # fed only once the writer has committed their rows
        return rows, feed

    async def _spider_candidates(self, client: httpx.AsyncClient, item: Dict[str, Any], res: Dict[str, Any],
                                 rels: List[Dict[str, Any]], seo_row: Optional[Dict[str, Any]]):
        """Pick the links of one parsed page that become new source pages. Returns (rows to insert in the page's own
        transaction, depth corrections, items to feed once those rows are committed)."""
        fixes: List[Dict[str, Any]] = []
        if not self._spider_follows(item, res, seo_row):
            return [], fixes, []
        st = self._spider_stats
        depth = self._spider_depth_of(item) + 1
        parent = item["source_page_url"]
        admitted: List[Dict[str, Any]] = []
        for er in rels:
            if not er.get("is_http") or er.get("not_requested"):
                continue
            types = er.get("link_types") or [er.get("found_url_type")]
            if not (set(types) & self.SPIDER_LINK_TYPES):
                continue
            st["links_seen"] += 1
            url = er["normalized_found_url"]
            why = self._spider_link_target(url, er.get("found_url_scope"), types, er.get("rel"))
            if why is not None:
                st[why] += 1
                continue
            key = self._spider_key_of(url)
            if key in self._spider_keys:
                st["duplicate"] += 1
                self._spider_lower(key, depth, fixes)
                continue
            row = self._admit(key, url, depth, parent)
            if row is not None:
                admitted.append(row)
        rows, feed = await self._spider_settle(client, admitted)
        return rows, fixes, feed

    def _spider_push(self, items: List[Dict[str, Any]]) -> None:
        now = time.monotonic()
        for it in items:
            self._spider_seq += 1
            it["_t_push"] = now
            known = self._spider_keys.get(self._spider_key_of(it["normalized_source_url"]))
            if known is not None and known[0] < int(it.get("crawl_depth") or 0):
                it["crawl_depth"] = known[0]               # lowered between admission and commit
            self._spider_unfetched[it["normalized_source_url"]] = it
            heapq.heappush(self._spider_heap, (int(it.get("crawl_depth") or 0), self._spider_seq, it))

    def _spider_take(self, n: Optional[int] = None) -> List[Dict[str, Any]]:
        """Shallowest discovered pages first (re-sorted when a depth was lowered after queueing)."""
        out: List[Dict[str, Any]] = []
        while self._spider_heap and (n is None or len(out) < n):
            d, _, it = heapq.heappop(self._spider_heap)
            if int(it.get("crawl_depth") or 0) < d:       # depth lowered while queued: re-queue at its new place
                self._spider_seq += 1
                heapq.heappush(self._spider_heap, (int(it["crawl_depth"]), self._spider_seq, it))
                continue
            out.append(it)
        return out

    def _write_spider_parts(self, source_updates: List[Dict[str, Any]]) -> Counter:
        """Discovered pages are inserted in the SAME transaction that marks the page that found them done: after a
        crash either the parent is still PENDING (fetched again, finds the same links) or the parent and every page
        it found are on disk. INSERT OR IGNORE against the primary key AND the unique dedup_key: an ignored row is an
        admission conflict (counted; its slot is released after the commit and it is never fed). Records in
        self._spider_flush_out the feed items whose rows were committed. Returns rows inserted per crawl_state."""
        out: Counter = Counter()
        parts = list(source_updates) + list(self._spider_extra)
        rows = [r for su in parts for r in (su.get("_spider") or [])]
        feed = {it["normalized_source_url"]: it for su in parts for it in (su.get("_spider_feed") or [])}
        committed: List[Dict[str, Any]] = []
        conflicts = 0
        for r in rows:
            cur = self.conn.execute(
                """INSERT OR IGNORE INTO on_page_source_pages (
                       job_id, source_page_url, source_page_id, source_sitemap, source_sitemap_number,
                       normalized_source_url, language, crawl_state, crawl_depth, discovery_source, discovered_from,
                       robots_status, error_type, error_message, remark, checked_at, dedup_key)
                   VALUES (:job_id, :source_page_url, :source_page_id, '', 0, :normalized_source_url, :language,
                           :crawl_state, :crawl_depth, :discovery_source, :discovered_from, :robots_status,
                           :error_type, :error_message, :remark, :checked_at, :dedup_key)""", r)
            if cur.rowcount == 1:
                out[r["crawl_state"]] += 1
                it = feed.get(r["normalized_source_url"])
                if it is not None:
                    committed.append(it)
            else:
                conflicts += 1
        fixes = [f for su in parts for f in (su.get("_depth_fix") or [])]
        if fixes:                                          # the minimum known depth, whatever the crawl state
            self.conn.executemany(
                "UPDATE on_page_source_pages SET crawl_depth = :crawl_depth WHERE job_id = :job_id "
                "AND dedup_key = :dedup_key AND dedup_key <> '' AND crawl_depth > :crawl_depth", fixes)
            # "dedup_key <> ''" lets SQLite use the partial unique index idx_opsp_dedup (a bound key can't prove it)
        self._spider_flush_out = (committed, conflicts, len(feed))
        return out

    def _spider_release(self, rows: List[Dict[str, Any]], feed: List[Dict[str, Any]]) -> None:
        """Undo admissions whose rows never reached the writer (the parent's packet was lost to an error): free the
        keys and the slots so the parent, still PENDING, admits them again when it is fetched again."""
        for r in rows:
            k = r.get("dedup_key")
            if k and self._spider_keys.get(k, (0, None))[1] == r["normalized_source_url"]:
                del self._spider_keys[k]
                self._spider_rows -= 1
            self._pending_source_norms.discard(r["normalized_source_url"])
        self._spider_uncommitted = max(0, self._spider_uncommitted - len(feed))

    def _spider_after_flush(self) -> None:
        """On the event loop, after the writer's transaction committed: feed the committed rows, release the slots of
        conflicting rows, settle the uncommitted count."""
        committed, conflicts, fed = self._spider_flush_out
        self._spider_flush_out = ([], 0, 0)
        self._spider_extra = []
        if conflicts:
            self._spider_rows -= conflicts
            self._spider_stats["admission_conflicts"] += conflicts
        self._spider_uncommitted = max(0, self._spider_uncommitted - fed)
        if committed:
            self._spider_push(committed)

    def _spider_bfs_sync(self) -> Tuple[Dict[str, int], List[Tuple[str, str, int, str]]]:
        """FINAL DEPTH PASS (read-only connection; runs in a thread). Breadth-first search from every seed over the
        persisted links of fetched, followable pages (on_page_link_relationships: every link of every parsed page is
        stored, followed or not). Returns (key -> shortest depth for inventory rows whose stored depth is larger,
        [(key, url, depth, parent)] for followable targets not in the inventory that are now within the depth limit)."""
        ro = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=30)
        try:
            by_src: Dict[str, str] = {}        # source_page_url / normalized url -> key
            depth_of: Dict[str, int] = {}      # key -> stored depth
            seeds: List[str] = []
            node_url: Dict[str, Tuple[str, str]] = {}   # key -> (source_page_url, normalized url)
            follow: Set[str] = set()
            nofollow_pages = {r[0] for r in ro.execute(
                "SELECT source_page_url FROM on_page_seo_pages WHERE job_id = ? AND COALESCE(nofollow, 0) <> 0", (self.job_id,))}
            for spu, norm, dkey, depth, src, state, st, ctype, final in ro.execute(
                    "SELECT source_page_url, normalized_source_url, COALESCE(dedup_key, ''), COALESCE(crawl_depth, 0), "
                    "COALESCE(discovery_source, ''), crawl_state, http_status, COALESCE(content_type, ''), "
                    "COALESCE(final_url, '') FROM on_page_source_pages WHERE job_id = ?", (self.job_id,)):
                k = dkey or self._spider_key_of(norm)
                if k in depth_of and depth_of[k] <= int(depth):
                    by_src[spu] = k
                    continue
                by_src[spu] = by_src[norm] = k
                depth_of[k] = int(depth)
                node_url[k] = (spu, norm)
                if src != "link":
                    seeds.append(k)
                host = (urllib.parse.urlsplit(final or norm).hostname or "").lower()
                if (state == "COMPLETED" and st is not None and 200 <= int(st) <= 299
                        and (not ctype or "html" in ctype.lower())
                        and (not self.spider_hosts or host in self.spider_hosts) and spu not in nofollow_pages):
                    follow.add(k)
            edges: Dict[str, List[Tuple[str, str]]] = {}
            for spu, url, ltypes, ftype, scope, rel in ro.execute(
                    "SELECT source_page_url, normalized_found_url, link_types, found_url_type, found_url_scope, rel "
                    "FROM on_page_link_relationships WHERE job_id = ?", (self.job_id,)):
                sk = by_src.get(spu)
                if sk is None or sk not in follow:
                    continue
                try:
                    types = json.loads(ltypes) if ltypes else [ftype]
                except ValueError:
                    types = [ftype]
                if self._spider_link_target(url, scope, types or [ftype], rel) is not None:
                    continue
                edges.setdefault(sk, []).append((self._spider_key_of(url), url))
        finally:
            ro.close()
        best: Dict[str, int] = {k: 0 for k in seeds}
        parent_of: Dict[str, str] = {}
        frontier = list(best)
        d = 0
        limit = self.spider_max_depth
        while frontier:
            nxt: List[str] = []
            for k in frontier:
                if limit is not None and d >= limit:
                    continue
                for ck, url in edges.get(k, ()):
                    if ck in best:
                        continue
                    best[ck] = d + 1
                    parent_of[ck] = k
                    node_url.setdefault(ck, (url, url))
                    nxt.append(ck)
            frontier = nxt
            d += 1
        lower = {k: v for k, v in best.items() if k in depth_of and v < depth_of[k]}
        new = [(k, node_url[k][1], v, node_url[parent_of[k]][0]) for k, v in best.items()
               if k not in depth_of and k in parent_of]
        new.sort(key=lambda t: t[2])
        return lower, new

    async def _spider_final_pass(self, client: httpx.AsyncClient, flush) -> int:
        """Exact minimum depths after the crawl, without refetching: needed only when a fetched page was later found
        closer to a seed (its links were followed at the old depth), or when this run resumed an earlier crawl.
        Lowers stored depths and admits pages that became reachable within the depth limit. Returns how many new
        pages were queued (the producer crawls them, then this runs again until nothing changes)."""
        if not (self._spider_lowered_after_fetch or self._spider_resumed):
            return 0
        self._spider_lowered_after_fetch = 0
        self._spider_resumed = False
        await flush()                                      # every committed link is on disk before reading
        lower, new = await asyncio.to_thread(self._spider_bfs_sync)
        fixes: List[Dict[str, Any]] = []
        for k, dep in lower.items():
            self._spider_lower(k, dep, fixes)
        self._spider_lowered_after_fetch = 0                # those pages' links are in `new` already
        admitted = [r for r in (self._admit(k, url, dep, parent) for k, url, dep, parent in new) if r is not None]
        rows, feed = await self._spider_settle(client, admitted)
        if rows or fixes:
            self._spider_extra.append({"_spider": rows, "_depth_fix": fixes, "_spider_feed": feed})
            await flush()
        self._spider_stats["admitted_by_depth_pass"] += len(admitted)
        return len(feed)

    def spider_memory_bytes(self) -> int:
        """Bytes held by the spider's own structures (key map, heap, unfetched map, fetched set), measured with
        sys.getsizeof over the containers and the objects they hold (strings shared between them counted once)."""
        seen: Set[int] = set()

        def size(o) -> int:
            if id(o) in seen:
                return 0
            seen.add(id(o))
            return sys.getsizeof(o)
        total = size(self._spider_keys) + size(self._spider_heap) + size(self._spider_unfetched) + size(self._spider_fetched)
        for k, v in self._spider_keys.items():
            total += size(k) + size(v) + size(v[1])
        for n in self._spider_fetched:
            total += size(n)
        for t in self._spider_heap:
            total += size(t) + size(t[2])
        return total

    def spider_summary(self) -> Dict[str, Any]:
        st = self._spider_stats
        q = sorted(self._spider_queue_ms)
        mem = self.spider_memory_bytes()
        return {"enabled": bool(self.spider), "max_depth": self.spider_max_depth, "max_pages": self.spider_max_pages,
                "links_seen": st["links_seen"], "admitted": st["admitted"], "enqueued": st["enqueued"],
                "robots_blocked": st["robots"],
                "rejected": {k: st[k] for k in ("external", "nofollow", "not_a_page", "duplicate", "scope", "depth",
                                                "limit") if st[k]},
                "pages_not_followed": {k: st[k] for k in ("page_nofollow", "page_at_max_depth") if st[k]},
                "admission_conflicts": st["admission_conflicts"], "depth_corrections": st["depth_corrections"],
                "admitted_by_depth_pass": st["admitted_by_depth_pass"],
                "inventory_rows": self._spider_rows, "deepest_fetched": self._spider_depth_max,
                "queue_ms_p50": round(q[len(q) // 2], 1) if q else None,
                "queue_ms_p95": round(q[max(0, int(len(q) * 0.95) - 1)], 1) if q else None,
                "memory_bytes": mem, "memory_bytes_per_url": round(mem / max(1, len(self._spider_keys)), 1)}

    def _load_run_state(self) -> List[Tuple[str, str]]:
        """Resume-aware load: one authoritative reconciliation + in-memory registry from the DB cache."""
        stats = self.sync_job_counters(status_override="RUNNING")
        self._job_status = "RUNNING"
        self._mirror_from_stats(stats)
        self._rels_discovered = stats["url_relationships_persisted"]
        self._run_rel_base = stats["url_relationships_persisted"]
        self._w_cache = {}
        self._dest_state = {}
        self._seen_http_dests = set()
        pending_refs: List[Tuple[str, str]] = []
        for u, scope, st, ref in self.conn.execute(
            "SELECT normalized_url, url_scope, validation_state, referenced FROM on_page_validation_cache WHERE job_id = ?",
            (self.job_id,),
        ):
            self._w_cache[u] = [st, ref]
            if st != "PENDING":
                self._dest_state[u] = st
            if ref:
                self._seen_http_dests.add(u)
                if st == "PENDING":
                    pending_refs.append((u, scope))
        self._pending_source_norms = {
            r[0] for r in self.conn.execute(
                "SELECT normalized_source_url FROM on_page_source_pages WHERE job_id = ? AND crawl_state = 'PENDING'",
                (self.job_id,),
            )
        }
        self._inflight = {}
        self._awaiting_source = {}
        self._dest_outstanding = 0
        self._source_seeded = set()
        # images: VALIDATED/terminal -> reuse; PENDING (incl. in flight when a previous process died) -> retry
        self._w_img_cache, self._img_state, self._img_seen = {}, {}, set()
        self._img_pending_refs: List[Tuple[str, str, str]] = []
        for u, st, it, ie in self.conn.execute(
            "SELECT normalized_url, validation_state, image_type, internal_external FROM on_page_image_validation_cache WHERE job_id = ?",
            (self.job_id,),
        ):
            self._w_img_cache[u] = st
            self._img_seen.add(u)
            if st == "PENDING":
                self._img_pending_refs.append((u, it, ie))
            else:
                self._img_state[u] = st
        self._img_inflight = {}
        self._img_outstanding = 0
        self._img_rels_discovered = self._img_mirror.get("rel", 0) if self._img_mirror else 0
        if self.spider:
            self._spider_load()
        self._reload_recheck_items()
        return pending_refs

    async def run(self, max_source_pages_this_run: Optional[int] = None) -> Dict[str, Any]:
        """
        Bounded producer/consumer pipeline (replaces serial Stage A -> Stage B):

          source producer -> [fetch_q] -> source fetch workers (GET + HTML, shared primary budget)
            -> [parse_q] -> parse workers (one Parser pass in a bounded thread pool, HTML dropped)
            -> relationship labeling (NEW_CHECK/REUSED) + registry fast path
            -> [dest_q] -> destination workers (need_body=False, same shared primary budget)
          all results -> [write_q] -> single batched SQLite writer (+ O(1) progress row)

        Destination validation starts as soon as a destination is discovered. A destination that
        is itself a pending sitemap source is NOT validated separately: its source fetch seeds the
        validation cache (only for authoritative non-WAF HTTP outcomes).
        If max_source_pages_this_run is set (checkpoint/interrupt tests), stops after that many
        source pages; destinations discovered so far are validated before returning.
        """
        if self.conn is None:
            self.conn = self._connect_db()
        self.metrics = self._new_metrics()
        self._stop_requested = False
        self._stop_ev = asyncio.Event()
        self._stop_loop = asyncio.get_running_loop()
        self._run_sources_done = 0
        pending_refs = self._load_run_state()

        # shallowest first (all seeds are depth 0, so a sitemap / URL-list check keeps its original order)
        pending_sql = """
            SELECT source_page_url, normalized_source_url, source_page_id, language, COALESCE(crawl_depth, 0),
                   COALESCE(discovery_source, '')
            FROM on_page_source_pages
            WHERE job_id = ? AND crawl_state = 'PENDING'
            ORDER BY COALESCE(crawl_depth, 0) ASC, source_page_id ASC
        """
        if max_source_pages_this_run is not None:
            pending_sql += f" LIMIT {int(max_source_pages_this_run)}"
        pending_sources = [
            {"source_page_url": r[0], "normalized_source_url": r[1], "source_page_id": r[2], "language": r[3], "waf_requeues": 0,
             "crawl_depth": int(r[4] or 0), "discovery_source": r[5]}
            for r in self.conn.execute(pending_sql, (self.job_id,)).fetchall()
        ]
        if self.spider:
            for it in pending_sources:
                self._spider_unfetched[it["normalized_source_url"]] = it
        feed_budget = [None if max_source_pages_this_run is None else int(max_source_pages_this_run)]
        print(f"[PIPELINE] Pending source pages: {len(pending_sources):,} | resumed PENDING destinations: {len(pending_refs):,}", flush=True)

        # workers: enough to fill the adaptive in-flight limits (they wait on the rate limits, not on the network)
        page_workers = max(self.source_concurrency, 64)
        dest_workers = max(self.dest_concurrency, 64)
        img_workers = max(self.image_concurrency, 48)
        max_conn = self.max_connections or max(256, (page_workers + dest_workers + img_workers) * 2)
        limits = httpx.Limits(
            max_connections=max_conn,
            # keep every connection we are allowed to open alive: churning primary keep-alive
            # connections costs a TLS handshake per request against the edge
            max_keepalive_connections=max_conn,
            keepalive_expiry=self.keepalive_expiry,
        )
        timeout = httpx.Timeout(
            connect=self.connect_timeout,
            read=self.read_timeout,
            write=settings.WRITE_TIMEOUT,
            pool=settings.POOL_TIMEOUT,
        )
        loop = asyncio.get_running_loop()
        parse_pool = concurrent.futures.ThreadPoolExecutor(self.parse_workers, thread_name_prefix="onpage-parse")

        # one connection pool per host (see http_pool.py): httpcore re-scans every pooled connection on each
        # request, so a single pool shared by the primary site, CDN and external hosts costs O(all connections)
        transport = PerHostPoolTransport(
            limits=limits, other_host_keepalive=max(self.per_host_concurrency, self.other_inflight_cap),
            is_heavy_host=self._is_heavy_host, allow_local=self.allow_local,
            verify=tls_verify(), http2=self.http2,           # bad certificates are reported as SSL_ERROR, not ignored
        )
        async with httpx.AsyncClient(
            transport=transport,
            timeout=timeout,
            follow_redirects=False,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept-Encoding": "gzip, deflate",
                **(getattr(self, "extra_headers", None) or {}),   # V6: public identity only (honest UA suffix)
            },
            # V6: site-private headers (X-QC-Audit token, staging login) are added per request, only for the site's
            # own hosts, so link checks on other websites never receive them
            event_hooks={"request": [self.site_request_hook]} if getattr(self, "site_request_hook", None) else None,
        ) as client:
            await self._wait_for_primary_ready(client, initial_wait=False)

            fetch_q: asyncio.Queue = asyncio.Queue(maxsize=page_workers * 2)
            parse_q: asyncio.Queue = asyncio.Queue(maxsize=max(4, self.parse_workers * 4))
            self._fetch_q, self._parse_q = fetch_q, parse_q      # read-only, for the progress figures (queue_depths)
            self._dest_q = asyncio.Queue(maxsize=5000)
            self._write_q = asyncio.Queue(maxsize=2000)
            self._dest_idle = asyncio.Event()
            self._dest_idle.set()
            self._img_q = asyncio.Queue(maxsize=20000)
            self._img_idle = asyncio.Event()
            self._img_idle.set()
            img_q = self._img_q
            src_idle = asyncio.Event()
            src_outstanding = 0
            requeue_sources: List[Dict[str, Any]] = []
            write_q = self._write_q
            dest_q = self._dest_q

            def finish_source_item():
                nonlocal src_outstanding
                src_outstanding -= 1
                if src_outstanding <= 0:
                    src_idle.set()

            def take_discovered(n: Optional[int] = None) -> List[Dict[str, Any]]:
                if not self.spider:
                    return []
                if feed_budget[0] is not None:            # checkpoint tests: at most N pages this run, seeds included
                    n = feed_budget[0] if n is None else min(n, feed_budget[0])
                    if n <= 0:
                        return []
                return self._spider_take(n)

            async def feed(it: Dict[str, Any]) -> None:
                nonlocal src_outstanding
                src_outstanding += 1
                if feed_budget[0] is not None:
                    feed_budget[0] -= 1
                d = int(it.get("crawl_depth") or 0)
                self._spider_depth_now = d
                self._spider_depth_max = max(self._spider_depth_max, d)
                await fetch_q.put(it)

            async def writer_barrier() -> None:
                """Spider: make the writer commit what it holds now (and feed the rows found); wait for it."""
                ev = asyncio.Event()
                await write_q.put(("barrier", ev))
                await ev.wait()

            async def wait_discovered(n: Optional[int]) -> List[Dict[str, Any]]:
                """Spider: the next discovered pages, waiting while pages are in flight or found-but-uncommitted."""
                items = take_discovered(n)
                while not items and not self._stop_requested and (src_outstanding > 1 or self._spider_uncommitted > 0):
                    if src_outstanding <= 1:                 # nothing in flight: only the writer holds new pages
                        await writer_barrier()
                    else:
                        await asyncio.sleep(0.02)
                    items = take_discovered(n)
                return items

            async def source_producer():
                nonlocal src_outstanding, requeue_sources
                items = pending_sources
                while True:
                    while items and not self._stop_requested:
                        requeue_sources = []
                        src_idle.clear()
                        src_outstanding += 1  # guard so the pass can't look idle while feeding
                        while not self._stop_requested:
                            for it in items:
                                if self._stop_requested:
                                    break
                                await feed(it)
                            if not self.spider:
                                break
                            # spider: pages found by the pages in flight join this pass, shallowest first, until
                            # nothing is in flight, nothing found is waiting for its commit and nothing new was found
                            items = await wait_discovered(64)
                            if not items:
                                break
                        finish_source_item()
                        await src_idle.wait()
                        items = requeue_sources + (await wait_discovered(None) if self.spider else [])
                    if not self.spider or self._stop_requested or (feed_budget[0] is not None and feed_budget[0] <= 0):
                        break
                    # exact minimum depths; pages that became reachable within the depth limit are crawled too
                    if not await self._spider_final_pass(client, writer_barrier):
                        break
                    items = await wait_discovered(None)
                for _ in range(page_workers):                # one stop signal per page worker
                    await fetch_q.put(None)

            async def on_source_fetched(item: Dict[str, Any], res: Dict[str, Any]):
                norm = item["normalized_source_url"]
                self._pending_source_norms.discard(norm)
                if self._is_seedable_source_result(res) and norm not in self._dest_state:
                    now_iso = utc_now_iso()
                    rec = {
                        "job_id": self.job_id, "normalized_url": norm, "validation_state": res["terminal_state"],
                        "initial_http_status": res["initial_http_status"], "http_status": res["http_status"],
                        "final_url": res["final_url"], "redirect_count": res["redirect_count"],
                        "redirect_chain": json.dumps(res["redirect_chain"]), "response_time_ms": res["response_time_ms"],
                        "content_type": res["content_type"], "status_bucket": res["status_bucket"],
                        "status_classification": res["status_classification"], "remark": res["remark"],
                        "error_type": res["error_type"], "error_message": res["error_message"],
                        "robots_status": res["robots_status"], "waf_status": res["waf_status"],
                        "first_seen_source_url": item["source_page_url"], "checked_at": now_iso,
                    }
                    self._dest_state[norm] = res["terminal_state"]
                    self._source_seeded.add(norm)
                    self.metrics["source_seeded_validations"] += 1
                    self._awaiting_source.pop(norm, None)
                    fut = self._inflight.get(norm)
                    if fut is not None and not fut.done():
                        fut.set_result(rec)  # a queued duplicate (resume edge case) will be skipped
                    await write_q.put(("seed", rec))
                elif norm in self._awaiting_source:
                    # Not an authoritative outcome (WAF/timeout/network...): validate it as a destination.
                    scope = self._awaiting_source.pop(norm)
                    await self._schedule_destination(norm, scope)

            async def fetch_worker():
                while True:
                    item = await fetch_q.get()
                    if item is None:
                        break
                    handed_off = False
                    if self._stop_requested:          # pause / cancel: queued pages aren't fetched; they stay PENDING for resume
                        finish_source_item()
                        continue
                    try:
                        norm_src = item["normalized_source_url"]
                        if self.spider:
                            self._spider_unfetched.pop(norm_src, None)
                            self._spider_fetched.add(norm_src)
                            tp = item.pop("_t_push", None)
                            if tp is not None:
                                self._reservoir_add(self._spider_queue_ms, (time.monotonic() - tp) * 1000.0)
                        try:
                            res = await self._unless_stopped(
                                self.fetch_url_manual_redirects(client, norm_src, need_body=True, kind="source"))
                        except _Stopped:                 # left PENDING; the finally below counts it done
                            continue
                        self.metrics["source_fetches"] += 1
                        if res["is_primary_waf"] or res.get("is_budget_waf"):
                            trigger = self._note_primary_waf() if res["is_primary_waf"] else False
                            if item["waf_requeues"] < 2:
                                item["waf_requeues"] += 1
                                requeue_sources.append(item)
                                if trigger:
                                    await self._trigger_primary_cooldown(client)
                                continue
                            elif trigger:
                                await self._trigger_primary_cooldown(client)
                        elif self._is_primary_host(norm_src):
                            self._note_primary_result(res)
                        await on_source_fetched(item, res)
                        await parse_q.put((item, res))
                        self.metrics["parse_q_peak"] = max(self.metrics["parse_q_peak"], parse_q.qsize())
                        handed_off = True
                    except Exception as e:
                        print(f"[PIPELINE] source fetch error for {item.get('source_page_url')}: {e!r} (left PENDING)", flush=True)
                    finally:
                        if not handed_off:
                            finish_source_item()

            async def parse_worker():
                while True:
                    pkt = await parse_q.get()
                    if pkt is None:
                        break
                    item, fetch_res = pkt
                    sp_handoff = None
                    try:
                        src_url = item["source_page_url"]
                        html = fetch_res.get("html") or ""
                        fetch_res["html"] = ""  # do not retain HTML beyond extraction+classification
                        sink = getattr(self, "html_sink", None)
                        if sink is not None and html:   # opt-in raw HTML archive (V6: QC6_KEEP_HTML); compressed off-loop
                            await loop.run_in_executor(parse_pool, sink, src_url, fetch_res.get("final_url") or src_url,
                                                       fetch_res.get("http_status"), html)
                        final_src_url = fetch_res["final_url"]
                        src_http = fetch_res["http_status"]
                        now_iso = utc_now_iso()
                        raw_occ = 0
                        extracted_rels: List[Dict[str, Any]] = []
                        raw_img, extracted_imgs = 0, []
                        page_title = ""
                        seo_row = None
                        excl = {"urls": [], "images": [], "found_urls": 0, "found_images": 0}
                        hook = getattr(self, "on_source_fetched", None)
                        if hook is not None:
                            try:
                                hook(src_url, fetch_res)
                            except Exception:            # noqa: BLE001  a hook never stops the crawl
                                pass
                        if html:
                            ctype = str(fetch_res.get("content_type") or "").lower()
                            seo_ctx = None
                            if (self.audit_seo and src_http is not None and 200 <= src_http <= 299
                                    and (not ctype or "html" in ctype)):
                                seo_ctx = (fetch_res.get("x_robots_tag") or "", now_iso, str(fetch_res.get("content_type") or ""))
                            (raw_occ, extracted_rels, biz, pt, clf_method, tag_1, tag_2,
                             raw_img, extracted_imgs, page_title, seo_row, excl) = await loop.run_in_executor(
                                parse_pool, self._parse_and_classify, src_url, final_src_url, html, seo_ctx
                            )
                        else:
                            clf_res = self.classifier.classify_from_html(src_url, final_src_url, "")
                            biz = clf_res.business or "NEEDS_REVIEW"
                            pt = clf_res.page_type or "NEEDS_REVIEW"
                            clf_method = clf_res.method
                            tag_1, tag_2 = clf_res.tag_1, clf_res.tag_2
                        del html

                        term = fetch_res["terminal_state"]
                        crawl_state = "COMPLETED" if term == "VALIDATED" else term

                        # NEW_CHECK vs REUSED per unique HTTP destination (no await inside: atomic)
                        rel_rows = []
                        cache_seeds = []
                        new_dests: List[Tuple[str, str]] = []
                        reuse_incs: Counter = Counter()
                        for er in extracted_rels:
                            norm_found = er["normalized_found_url"]
                            scope = er["found_url_scope"]
                            val_detail = None
                            if er.get("not_requested"):
                                val_src = "NOT_REQUESTED"
                                rel_remark = "Form action — recorded, not requested (a GET could have side effects or answer 405)"
                            elif er["is_http"]:
                                if norm_found not in self._seen_http_dests:
                                    self._seen_http_dests.add(norm_found)
                                    val_src = "NEW_CHECK"
                                    rel_remark = ""
                                    cache_seeds.append({
                                        "job_id": self.job_id,
                                        "normalized_url": norm_found,
                                        "url_scope": scope,
                                        "first_seen_source_url": src_url,
                                    })
                                    new_dests.append((norm_found, scope))
                                else:
                                    val_src = "REUSED"
                                    rel_remark = "Already validated; reused existing result"
                                    reuse_incs[norm_found] += 1
                                    if norm_found in self._inflight or norm_found in self._awaiting_source:
                                        # result not known yet: this relationship joins the in-flight validation
                                        rel_remark = "Validation in flight; joined the single in-flight result"
                                        val_detail = "IN_FLIGHT_REUSED"
                            elif scope == "FRAGMENT":
                                val_src = "FRAGMENT_SKIPPED"
                                rel_remark = "Fragment-only URL — excluded from HTTP validation"
                            elif scope == "INVALID":
                                val_src = "INVALID_SKIPPED"
                                rel_remark = "Invalid URL (malformed host/port/whitespace) — not requested"
                            else:
                                val_src = "NON_HTTP_SKIPPED"
                                sch = er.get("non_http_scheme") or er["url_syntax_type"].lower()
                                rel_remark = f"Non-HTTP scheme ({sch}) — excluded from HTTP validation"

                            rel_rows.append({
                                "job_id": self.job_id,
                                "source_page_url": src_url,
                                "source_page_status": src_http,
                                "source_page_final_url": final_src_url,
                                "found_url": er["found_url"],
                                "normalized_found_url": norm_found,
                                "found_url_type": er["found_url_type"],
                                "url_syntax_type": er["url_syntax_type"],
                                "found_url_scope": scope,
                                "anchor_text": er["anchor_text"],
                                "anchor_texts": json.dumps(er["anchor_texts"]),
                                "link_types": json.dumps(er["link_types"]),
                                "rel": er["rel"],
                                "hreflang": er["hreflang"],
                                "link_title": er.get("link_title") or "",
                                "link_target": er.get("link_target") or "",
                                "occurrence_count": er["occurrence_count"],
                                "representative_location": er["representative_location"],
                                "business": biz,
                                "language": item["language"],
                                "page_type": pt,
                                "validation_source": val_src,
                                "validation_detail": val_detail or val_src,
                                "remark": rel_remark,
                                "extracted_at": now_iso,
                            })

                        # ---- images: same three-level dedup, separate cache; alt text never in the key
                        img_rows: List[Dict[str, Any]] = []
                        img_seeds: List[Dict[str, Any]] = []
                        img_incs: Counter = Counter()
                        new_imgs: List[Tuple[str, str, str]] = []
                        for ir in extracted_imgs:
                            n_img = ir["normalized_image_url"]
                            i_detail = None
                            if ir["is_http"]:
                                if n_img not in self._img_seen:
                                    self._img_seen.add(n_img)
                                    i_src, i_remark = "NEW_CHECK", ""
                                    img_seeds.append({"job_id": self.job_id, "normalized_url": n_img,
                                                      "image_type": ir["image_type"],
                                                      "internal_external": ir["internal_external"],
                                                      "first_seen_source_url": src_url})
                                    new_imgs.append((n_img, ir["image_type"], ir["internal_external"]))
                                else:
                                    i_src, i_remark = "REUSED", "Image already validated; reused existing result"
                                    img_incs[n_img] += 1
                                    if n_img in self._img_inflight:
                                        i_detail = "IN_FLIGHT_REUSED"
                                        i_remark = "Image validation in flight; joined the single in-flight result"
                            elif ir["image_type"] == "NON_HTTP_IMAGE":
                                i_src, i_remark = "NON_HTTP_SKIPPED", "Non-HTTP image (e.g. data: URI) — not requested"
                            else:
                                i_src, i_remark = "INVALID_SKIPPED", "Invalid image URL — not requested"
                            ap = ir["alt_present"]
                            img_rows.append({
                                "job_id": self.job_id, "source_page_url": src_url, "source_page_status": src_http,
                                "source_page_final_url": final_src_url, "image_url": ir["image_url"],
                                "normalized_image_url": n_img, "image_type": ir["image_type"],
                                "internal_external": ir["internal_external"],
                                "attribute_source": "|".join(ir["attribute_sources"]),
                                "alt_present": -1 if ap is None else int(bool(ap)), "alt_text": ir["alt_text"],
                                "width": ir["width"], "height": ir["height"], "loading": ir["loading"],
                                "title_attr": ir.get("title_attr") or "", "decoding": ir.get("decoding") or "",
                                "fetchpriority": ir.get("fetchpriority") or "", "sizes": ir.get("sizes") or "",
                                "occurrence_count": ir["occurrence_count"],
                                "representative_location": ir["representative_location"],
                                "business": biz, "language": item["language"], "page_type": pt,
                                "validation_source": i_src, "validation_detail": i_detail or i_src,
                                "remark": i_remark, "extracted_at": now_iso,
                            })

                        src_update = {
                            "job_id": self.job_id,
                            "source_page_url": src_url,
                            "crawl_state": crawl_state,
                            "initial_http_status": fetch_res["initial_http_status"],
                            "http_status": src_http,
                            "final_url": final_src_url,
                            "redirect_count": fetch_res["redirect_count"],
                            "redirect_chain": json.dumps(fetch_res["redirect_chain"]),
                            "content_type": fetch_res["content_type"],
                            "response_time_ms": fetch_res["response_time_ms"],
                            "error_type": fetch_res["error_type"],
                            "error_message": fetch_res["error_message"],
                            "robots_status": fetch_res["robots_status"],
                            "waf_status": fetch_res["waf_status"],
                            "business": biz,
                            "language": item["language"],
                            "page_type": pt,
                            "classification_method": clf_method,
                            "tag_1": tag_1,
                            "tag_2": tag_2,
                            "raw_occurrences_count": raw_occ,
                            "relationships_count": len(rel_rows),
                            "raw_image_occurrences_count": raw_img,
                            "image_relationships_count": len(img_rows),
                            "page_title": page_title,
                            "html_bytes": int(fetch_res.get("html_bytes") or 0),
                            "html_truncated": 1 if fetch_res.get("html_truncated") else 0,
                            "attempts": int(fetch_res.get("attempts") or 0),
                            "remark": fetch_res["remark"],
                            "checked_at": now_iso,
                            "_seo": seo_row,   # written in the same transaction as the page
                            "_excluded": [{"job_id": self.job_id, "source_page_url": src_url, "kind": k, **x}
                                          for k, key in (("url", "urls"), ("image", "images")) for x in excl[key]],
                            "discovered_url_count": int(excl["found_urls"] or 0),
                            "discovered_image_count": int(excl["found_images"] or 0),
                            "excluded_url_occurrences": sum(x["occurrence_count"] for x in excl["urls"]),
                            "excluded_image_occurrences": sum(x["occurrence_count"] for x in excl["images"]),
                        }
                        if self.spider:                     # links that become pages: same transaction as this page
                            sp_rows, sp_fix, sp_feed = await self._spider_candidates(client, item, fetch_res,
                                                                                     extracted_rels, seo_row)
                            if sp_rows:
                                src_update["_spider"] = sp_rows
                            if sp_fix:
                                src_update["_depth_fix"] = sp_fix
                            if sp_feed:                     # fed by the writer once these rows are committed
                                src_update["_spider_feed"] = sp_feed
                            sp_handoff = (sp_rows, sp_feed)
                        self._rels_discovered += len(rel_rows)
                        self._img_rels_discovered += len(img_rows)
                        # Seeds are enqueued to the writer BEFORE any destination/image result can exist.
                        await write_q.put(("source", src_update, rel_rows, cache_seeds, reuse_incs,
                                           img_rows, img_seeds, img_incs))
                        sp_handoff = None                   # the writer owns the admitted rows now
                        self._run_sources_done += 1
                        for u, sc in new_dests:
                            await self._schedule_destination(u, sc)
                        for u, it, ie in new_imgs:
                            await self._schedule_image(u, it, ie)
                    except Exception as e:
                        print(f"[PIPELINE] parse/persist error for {item.get('source_page_url')}: {e!r} (left PENDING)", flush=True)
                        if sp_handoff:
                            self._spider_release(*sp_handoff)   # the page stays PENDING and rediscovers them
                    finally:
                        finish_source_item()

            async def dest_worker():
                while True:
                    item = await dest_q.get()
                    if item is None:
                        break
                    url = item["normalized_url"]
                    try:
                        if url in self._dest_state or self._stop_requested:
                            # satisfied meanwhile (e.g. source-seeded) or graceful stop: no request
                            fut = self._inflight.pop(url, None)
                            if fut is not None and not fut.done():
                                if url in self._dest_state:
                                    fut.set_result({"normalized_url": url, "validation_state": self._dest_state[url], "reused": True})
                                else:
                                    fut.cancel()
                            if url in self._dest_state:
                                self.metrics["dest_validations_skipped_cached"] += 1
                            self._dest_done()
                            continue
                        res = await self._unless_stopped(self.fetch_url_manual_redirects(client, url, need_body=False, kind="url"))
                        self.metrics["dest_validations"] += 1
                        if res["is_primary_waf"] or res.get("is_budget_waf"):
                            trigger = self._note_primary_waf() if res["is_primary_waf"] else False
                            if item["waf_requeues"] < 2:
                                item["waf_requeues"] += 1
                                if trigger:
                                    await self._trigger_primary_cooldown(client)
                                t = asyncio.create_task(dest_q.put(item))
                                self._bg_tasks.add(t)
                                t.add_done_callback(self._bg_tasks.discard)
                                continue
                            elif trigger:
                                await self._trigger_primary_cooldown(client)
                        elif self._is_primary_host(url):
                            self._note_primary_result(res)
                        await self._complete_destination(url, self._dest_record(url, item["url_scope"], res))
                        self._dest_done()
                    except Exception as e:
                        if not isinstance(e, _Stopped):
                            print(f"[PIPELINE] destination error for {url}: {e!r} (left PENDING)", flush=True)
                        fut = self._inflight.pop(url, None)
                        if fut is not None and not fut.done():
                            fut.cancel()
                        self._dest_done()

            async def image_worker():
                while True:
                    item = await img_q.get()
                    if item is None:
                        break
                    url = item["normalized_url"]
                    try:
                        if url in self._img_state or self._stop_requested:
                            fut = self._img_inflight.pop(url, None)
                            if fut is not None and not fut.done():
                                if url in self._img_state:
                                    fut.set_result({"normalized_url": url, "validation_state": self._img_state[url], "reused": True})
                                else:
                                    fut.cancel()
                            if url in self._img_state:
                                self.metrics["image_validations_skipped_cached"] += 1
                            self._img_done()
                            continue
                        res = await self._inspect_image(await self._unless_stopped(self.fetch_url_manual_redirects(
                            client, url, need_body=False, kind="image", discard_limit=self.image_discard_body_limit,
                            inspect_body=True)))
                        self.metrics["image_validations"] += 1
                        if res["is_primary_waf"] or res.get("is_budget_waf"):
                            trigger = self._note_primary_waf() if res["is_primary_waf"] else False
                            if item["waf_requeues"] < 2:
                                item["waf_requeues"] += 1
                                if trigger:
                                    await self._trigger_primary_cooldown(client)
                                t = asyncio.create_task(img_q.put(item))
                                self._bg_tasks.add(t)
                                t.add_done_callback(self._bg_tasks.discard)
                                continue
                            elif trigger:
                                await self._trigger_primary_cooldown(client)
                        elif self._is_primary_host(url):
                            self._note_primary_result(res)
                        await self._complete_image(url, self._image_record(url, item["image_type"], item["internal_external"], res))
                        self._img_done()
                    except Exception as e:
                        if not isinstance(e, _Stopped):
                            print(f"[PIPELINE] image error for {url}: {e!r} (left PENDING)", flush=True)
                        fut = self._img_inflight.pop(url, None)
                        if fut is not None and not fut.done():
                            fut.cancel()
                        self._img_done()

            writer_t = asyncio.create_task(self._writer_loop(write_q))
            run_task = asyncio.current_task()

            def _writer_died(t: asyncio.Task):
                # The writer is the only consumer of the bounded write queue: if it fails, every
                # producer would block forever. Abort the run instead (resume is safe: anything
                # not committed is still PENDING in SQLite).
                if not t.cancelled() and t.exception() is not None and run_task is not None:
                    run_task.cancel()

            writer_t.add_done_callback(_writer_died)
            dest_tasks = [asyncio.create_task(dest_worker()) for _ in range(dest_workers)]
            img_tasks = [asyncio.create_task(image_worker()) for _ in range(img_workers)]
            fetch_tasks: List[asyncio.Task] = []
            parse_tasks: List[asyncio.Task] = []
            try:
                # Resume: re-register referenced destinations that were still PENDING
                for u, sc in pending_refs:
                    await self._schedule_destination(u, sc)
                for u, it, ie in self._img_pending_refs:
                    await self._schedule_image(u, it, ie)

                fetch_tasks = [asyncio.create_task(fetch_worker()) for _ in range(page_workers)]
                parse_tasks = [asyncio.create_task(parse_worker()) for _ in range(self.parse_workers)]
                await source_producer()
                await asyncio.gather(*fetch_tasks)
                for _ in parse_tasks:
                    await parse_q.put(None)
                await asyncio.gather(*parse_tasks)

                limited = max_source_pages_this_run is not None or self._stop_requested
                if not limited and self._awaiting_source:
                    # Safety net: a referenced source URL that was never fetched in this run.
                    for u, sc in list(self._awaiting_source.items()):
                        self._awaiting_source.pop(u, None)
                        self._pending_source_norms.discard(u)
                        await self._schedule_destination(u, sc)

                if self._dest_outstanding or self._img_outstanding:
                    self._job_status = "VALIDATING"
                    await write_q.put(("status",))
                await self._dest_idle.wait()
                await self._img_idle.wait()
                for _ in dest_tasks:
                    await dest_q.put(None)
                for _ in img_tasks:
                    await img_q.put(None)
                await asyncio.gather(*dest_tasks, *img_tasks)
                if self._bg_tasks:
                    await asyncio.gather(*list(self._bg_tasks), return_exceptions=True)
                if not (max_source_pages_this_run is not None or self._stop_requested):
                    await self._recheck_transient(client)
            except asyncio.CancelledError:
                if writer_t.done() and not writer_t.cancelled() and writer_t.exception() is not None:
                    raise RuntimeError("on-page audit DB writer failed; run aborted (resumable)") from writer_t.exception()
                raise
            finally:
                for t in fetch_tasks + parse_tasks + dest_tasks + img_tasks + list(self._bg_tasks):
                    if not t.done():
                        t.cancel()
                if not writer_t.done():
                    try:
                        await write_q.put(None)
                        await writer_t
                    except asyncio.CancelledError:
                        writer_t.cancel()
                        raise
                parse_pool.shutdown(wait=False)
                self._write_q = None
                for hb in self.host_budgets.values():
                    if hb._cooldown_task is not None and not hb._cooldown_task.done():
                        hb._cooldown_task.cancel()
                    hb._gate.set()

        perf = self.performance_summary()
        if max_source_pages_this_run is not None or self._stop_requested:
            stats = self.sync_job_counters(status_override="RUNNING")
            stats["performance"] = perf
            fig = crawl_figures(self.conn, self.job_id)
            fig.pop("_ms", None)
            stats["accounting"] = fig
            if self.spider:
                stats["spider"] = self.spider_summary()
            return stats

        # Final full reconciliation: authoritative aggregation vs incremental mirror
        mirror = self._mirror_stats()
        final_stats = self.sync_job_counters()
        diffs = {k: (mirror[k], final_stats[k]) for k in self._MIRROR_KEYS if mirror[k] != final_stats[k]}
        all_sources_done = final_stats["source_pages_pending"] == 0
        dest_done = (
            final_stats["unique_http_destinations_validated"]
            + final_stats["unique_http_destinations_failed"]
            + final_stats["unique_http_destinations_blocked"]
            + final_stats["unique_http_destinations_timed_out"]
            + final_stats["unique_http_destinations_excluded"]
        )
        all_dests_done = dest_done == final_stats["unique_http_destinations"]
        terminal_job_status = "COMPLETED" if (all_sources_done and all_dests_done) else "PARTIAL"
        self._job_status = terminal_job_status
        # Counters were just written authoritatively; only the status changes (no 2nd full aggregation).
        now = utc_now_iso()
        with self.conn:
            self.conn.execute("UPDATE on_page_audit_jobs SET status = ?, updated_at = ? WHERE job_id = ?",
                              (terminal_job_status, now, self.job_id))
            self.conn.execute("UPDATE jobs SET status = ?, updated_at = ? WHERE id = ?", (terminal_job_status, now, self.job_id))
        final_stats["status"] = terminal_job_status
        final_stats["updated_at"] = now
        final_stats["counter_reconciliation"] = {"passed": not diffs, "diffs": diffs}
        final_stats["performance"] = perf
        fig = crawl_figures(self.conn, self.job_id)
        fig.pop("_ms", None)
        final_stats["accounting"] = fig
        if self.spider:
            final_stats["spider"] = self.spider_summary()
            final_stats["accounting"]["admitted_links_ok"] = \
                fig["urls_discovered"] - fig["seeds"] == self._spider_rows - fig["seeds"] and \
                self._spider_rows == fig["urls_discovered"]
        self._write_progress_json(final_stats)
        return final_stats

    def close(self):
        if self.conn is not None:
            self.conn.close()
            self.conn = None
