"""What Website Intelligence may keep from an observed API payload, a dataLayer event or a page value.

Two steps, always both:
  1. pick(): keep only the fields a site's definition allowlists (JSON paths like "data.emi.tenures[].months").
     Nothing else from a payload is stored.
  2. redact(): even inside the allowlist, remove anything that looks like a credential or personal / financial data:
     keys named like tokens, passwords, cookies, authorisation, card / account / identity numbers, contact details;
     values that look like e-mail addresses, phone numbers, card numbers (Luhn), JWTs, bearer tokens, long secrets, or
     national identity / tax numbers. A removed value is replaced by REDACTED, so the shape stays visible.

QC never replays authenticated calls and never stores request headers or cookies. Headers are reduced to their names.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Tuple

REDACTED = "[redacted]"
MAX_DEPTH = 12
MAX_ITEMS = 200                  # list items kept per list
MAX_TEXT = 500                   # characters kept per string
MAX_PATHS = 50

_KEY = re.compile(
    r"(pass(word|wd|code)?|pwd|secret|token|auth|authori[sz]ation|bearer|cookie|session|sess_?id|csrf|xsrf|api[-_]?key|"
    r"private[-_]?key|otp|pin|cvv|cvc|card[-_]?(no|num|number)|pan(_?no|_?number)?$|account[-_]?(no|num|number)|iban|"
    r"ifsc|aadhaa?r|ssn|national[-_]?id|tax[-_]?id|dob|date[-_]?of[-_]?birth|e[-_]?mail|phone|mobile|msisdn|contact|"
    r"address[-_]?line|street|full[-_]?name|first[-_]?name|last[-_]?name|customer[-_]?name|signature)", re.I)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\b")
_BEARER = re.compile(r"\b(?:bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{8,}", re.I)
_SECRET = re.compile(r"\b(?=[A-Za-z0-9_\-]*\d)(?=[A-Za-z0-9_\-]*[A-Za-z])[A-Za-z0-9_\-]{32,}\b")
_PHONE = re.compile(r"(?<![\w.])(?:\+?\d{1,3}[\s-]?)?(?:\(?\d{2,5}\)?[\s-]?)?\d{3,5}[\s-]?\d{4,5}(?![\w.])")
_DIGITS = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_PAN_LIKE = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")          # a common tax-identity format
_ID12 = re.compile(r"(?<!\d)\d{4}[ -]?\d{4}[ -]?\d{4}(?!\d)")  # 12-digit identity numbers


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def sensitive_key(key: str) -> bool:
    return bool(_KEY.search(str(key or "")))


def sensitive_text(text: str) -> bool:
    """A value that looks like a credential, contact detail or card / identity number."""
    t = str(text or "")
    if _EMAIL.search(t) or _JWT.search(t) or _BEARER.search(t) or _PAN_LIKE.search(t):
        return True
    for m in _DIGITS.finditer(t):
        d = re.sub(r"\D", "", m.group(0))
        if 13 <= len(d) <= 19 and _luhn(d):
            return True
    if _ID12.search(t):
        return True
    if _SECRET.search(t):
        return True
    m = _PHONE.search(t)
    return bool(m and 10 <= len(re.sub(r"\D", "", m.group(0))) <= 15)


def redact(value: Any, depth: int = 0) -> Any:
    """A copy with sensitive keys and values replaced by REDACTED; long strings and lists are cut (and say so)."""
    if depth > MAX_DEPTH:
        return REDACTED
    if isinstance(value, dict):
        return {str(k)[:100]: (REDACTED if sensitive_key(k) else redact(v, depth + 1)) for k, v in list(value.items())[:MAX_ITEMS]}
    if isinstance(value, (list, tuple)):
        out = [redact(v, depth + 1) for v in list(value)[:MAX_ITEMS]]
        if len(value) > MAX_ITEMS:
            out.append(f"[{len(value) - MAX_ITEMS} more not kept]")
        return out
    if isinstance(value, str):
        if sensitive_text(value):
            return REDACTED
        return value if len(value) <= MAX_TEXT else value[:MAX_TEXT] + "…"
    if isinstance(value, (int, float, bool)) or value is None:
        if isinstance(value, int) and not isinstance(value, bool) and len(str(abs(value))) >= 10 and sensitive_text(str(value)):
            return REDACTED                        # a phone / card / identity number sent as a number
        return value
    return redact(str(value), depth)


class PathError(ValueError):
    pass


_SEG = re.compile(r"^[A-Za-z0-9_@$-]{1,80}(\[\])?$")


def validate_paths(paths: Any) -> List[str]:
    """Clean an allowlist of JSON paths ("data.emi.tenures[].months"); raises PathError in plain words."""
    if paths is None:
        return []
    if not isinstance(paths, list) or len(paths) > MAX_PATHS:
        raise PathError(f"Give up to {MAX_PATHS} field paths, e.g. data.price or data.plans[].months.")
    out = []
    for p in paths:
        p = str(p or "").strip()
        segs = p.split(".")
        if not p or len(segs) > 12 or not all(_SEG.match(s) for s in segs):
            raise PathError(f"'{p[:80]}' isn't a field path: use names joined by dots, and [] after a list, e.g. data.plans[].months.")
        if any(sensitive_key(s.rstrip("[]")) for s in segs):
            raise PathError(f"'{p[:80]}' names a field that may hold credentials or personal data; it can't be kept.")
        if p not in out:
            out.append(p)
    return out


def _walk(node: Any, segs: List[str]) -> Any:
    if not segs:
        return node
    seg, rest = segs[0], segs[1:]
    many = seg.endswith("[]")
    name = seg[:-2] if many else seg
    if not isinstance(node, dict) or name not in node:
        return _MISSING
    child = node[name]
    if many:
        if not isinstance(child, list):
            return _MISSING
        got = [_walk(x, rest) for x in child[:MAX_ITEMS]]
        return [g for g in got if g is not _MISSING]
    return _walk(child, rest)


_MISSING = object()


def pick(payload: Any, paths: Iterable[str]) -> Tuple[Dict[str, Any], List[str]]:
    """({path: value}, [paths not found]) for the allowlisted paths only, each value redacted."""
    kept: Dict[str, Any] = {}
    missing: List[str] = []
    for p in paths:
        v = _walk(payload, p.split("."))
        if v is _MISSING:
            missing.append(p)
        else:
            kept[p] = redact(v)
    return kept, missing


def header_names(headers: Dict[str, Any]) -> List[str]:
    """Headers are never stored with their values: only their names, sorted (lower case)."""
    return sorted({str(k).lower()[:100] for k in (headers or {})})
