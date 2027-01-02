"""SEO / GEO / AEO ruleset backlog: response headers the crawl already received (nothing is fetched again). New rules,
so not scored (D4).

  COOKIE_FLAGS_MISSING        a cookie set by a page without the flags it needs (SEC-009): on an https page, no Secure;
                              SameSite=None without Secure (browsers refuse it); a session or sign-in cookie (its name
                              says so: session, sid, auth, token ...) without HttpOnly, so the page's scripts can read
                              it. The crawl keeps each cookie's name and flags only, never its value.
  STATIC_FILES_NOT_CACHED     images served without a cache lifetime (PERF-012): Cache-Control no-store, no-cache or
                              max-age=0, or neither a max-age nor an Expires date. One finding for the site, with the
                              share and examples. The images are the static files the crawl fetches; scripts and
                              stylesheets aren't fetched, so they aren't judged.
"""
from __future__ import annotations

import re
import urllib.parse
from typing import Any, Dict, Iterable, List, Optional, Tuple

RULES = ("COOKIE_FLAGS_MISSING", "STATIC_FILES_NOT_CACHED")
# a cookie whose name says it holds a session or a sign-in
SESSION_NAME = re.compile(r"sess|^sid$|[._-]sid$|^sid[._-]|auth|token|jwt|login|remember", re.I)
MIN_IMAGES = 5                    # STATIC_FILES_NOT_CACHED: judged with 5 or more images whose headers are known
MAX_LISTED = 10


def cookies(summary: str) -> List[Tuple[str, Dict[str, str]]]:
    """The crawl's cookie summary (qcv5 cookie_flags: 'name; Secure; SameSite=Lax | other') -> [(name, {flag: value})],
    flags lower case."""
    out = []
    for part in (summary or "").split("|"):
        bits = [b.strip() for b in part.split(";") if b.strip()]
        if not bits:
            continue
        flags: Dict[str, str] = {}
        for b in bits[1:]:
            k, _eq, v = b.partition("=")
            flags[k.strip().lower()] = v.strip().lower()
        out.append((bits[0], flags))
    return out


def cookie_problems(url: str, headers: Optional[Dict[str, str]]) -> Optional[List[str]]:
    """What each cookie set by the page lacks ('sid: no Secure, no HttpOnly'). None when the page's record predates
    the cookie summary (not judged), [] when every cookie has its flags or there are none."""
    h = {k.lower(): v for k, v in (headers or {}).items()}
    if "set-cookie" not in h:
        return None
    https = url.lower().startswith("https://")
    out = []
    for name, flags in cookies(h["set-cookie"]):
        lacks = []
        secure = "secure" in flags
        if flags.get("samesite") == "none" and not secure:
            lacks.append("SameSite=None without Secure")
        elif https and not secure:
            lacks.append("no Secure")
        if SESSION_NAME.search(name) and "httponly" not in flags:
            lacks.append("no HttpOnly")
        if lacks:
            out.append(f"{name}: {', '.join(lacks)}")
    return out


def _lifetime(cache: Dict[str, str]) -> Optional[str]:
    """Why an image can't be kept by browsers, or None when it has a lifetime."""
    cc = (cache.get("cache-control") or "").lower()
    directives = {d.split("=", 1)[0].strip(): d.split("=", 1)[1].strip().strip('"') if "=" in d else ""
                  for d in cc.split(",") if d.strip()}
    if "no-store" in directives:
        return "Cache-Control: no-store"
    if "no-cache" in directives:
        return "Cache-Control: no-cache"
    for k in ("s-maxage", "max-age"):
        if k in directives:
            try:
                age = int(directives[k])
            except ValueError:
                return f"Cache-Control {k} {directives[k]!r} isn't a number"
            return None if age > 0 else f"Cache-Control: {k}=0"
    if cache.get("expires"):
        return None
    return "no Cache-Control max-age and no Expires"


def uncached_images(rows: Iterable[Dict[str, Any]]) -> Tuple[int, List[str]]:
    """rows: image rows (qc6.image_qc.load). (images whose caching headers are known, ['<image>: why' for those
    without a lifetime]); each image once, the site's own images only judged like the others."""
    seen: Dict[str, Optional[str]] = {}
    for r in rows:
        img, facts = r.get("image"), r.get("facts") or {}
        if not img or img in seen or not isinstance(facts.get("cache"), dict):
            continue
        st = r.get("status")
        if st is not None and not 200 <= int(st) < 300:
            continue
        seen[img] = _lifetime(facts["cache"])
    bad = [f"{_short(u)}: {why}" for u, why in sorted(seen.items()) if why]
    return len(seen), bad


def _short(u: str) -> str:
    try:
        p = urllib.parse.urlsplit(u)
        return f"{p.netloc}{p.path}"[:150]
    except ValueError:
        return u[:150]


def site_finding(rows: Iterable[Dict[str, Any]]) -> Tuple[bool, Optional[Tuple[str, List[str]]]]:
    """(judged, (value, examples) or None) for STATIC_FILES_NOT_CACHED: judged with MIN_IMAGES or more images whose
    headers are known."""
    n, bad = uncached_images(rows)
    if n < MIN_IMAGES:
        return False, None
    if not bad:
        return True, None
    return True, (f"{len(bad)} of {n} images have no cache lifetime: {bad[0]}", bad[:MAX_LISTED])
