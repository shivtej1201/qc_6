"""Observing a page's own API calls and its analytics dataLayer (Website Intelligence WI-3), on the browser sample.

Observe only (owner decision D3): QC never sends, replays or changes a request; it watches the calls the page makes
by itself while loading. Only calls whose address matches a component definition's `api.url_pattern` are looked at,
and only:
  * method, endpoint (scheme://host/path; the query string is dropped), status, time taken, outcome;
  * the definition's allowlisted fields from a JSON body (qc6.wi.redact.pick, then redact), body at most 1 MB;
  * the names of the response headers, never their values.
Request bodies, cookies and header values are never read or stored.

The dataLayer is read as event names and the names of the keys pushed, never their values.
"""
from __future__ import annotations

import json
import re
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from qc6.wi import redact

MAX_BODY = 1_000_000
SLOW_MS = 3_000
MAX_CALLS_PER_PAGE = 50
OUTCOMES = ("ok", "http_error", "empty", "slow", "failed", "not_json", "too_large")


def endpoint(url: str) -> str:
    p = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit((p.scheme, p.netloc, p.path or "/", "", ""))[:500]


def watched(comps: List[Dict[str, Any]]) -> List[Tuple[str, Any, List[str]]]:
    """(component key, compiled address pattern, allowlisted fields) for definitions with an API setting."""
    out = []
    for c in comps:
        api = c.get("api")
        if api:
            try:
                out.append((c["key"], re.compile(api["url_pattern"]), list(api.get("fields") or [])))
            except re.error:
                continue
    return out


def match(watch: List[Tuple[str, Any, List[str]]], url: str) -> Optional[Tuple[str, List[str]]]:
    """The first definition watching this address (pattern searched in the path, then the whole address without
    the query string)."""
    ep = endpoint(url)
    path = urllib.parse.urlsplit(url).path
    for key, pat, fields in watch:
        if pat.search(path) or pat.search(ep):
            return key, fields
    return None


def outcome(status: Optional[int], ms: Optional[int], body: Optional[bytes], content_type: str,
            fields: List[str]) -> Tuple[str, Dict[str, Any], List[str]]:
    """(outcome, kept fields, missing fields) for one observed response."""
    if status is None:
        return "failed", {}, list(fields)
    if status >= 400:
        return "http_error", {}, list(fields)
    if body is None:
        return ("slow" if ms is not None and ms > SLOW_MS else "ok"), {}, list(fields)
    if len(body) > MAX_BODY:
        return "too_large", {}, list(fields)
    if not body.strip():
        return "empty", {}, list(fields)
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return "not_json", {}, list(fields)
    kept, missing = redact.pick(data, fields)
    if fields and not kept:
        return "empty", kept, missing                  # none of the fields the definition needs came back
    if ms is not None and ms > SLOW_MS:
        return "slow", kept, missing
    return "ok", kept, missing


# Run in the page: event names and pushed key names from window.dataLayer (never values), and whether a tag manager
# container script is on the page.
# signals: the dataLayer keys a finance definition's auto-lead signal names; only those keys' latest values are read
# (as short text), to be compared with the definition's yes / no values.
DATALAYER_JS = """(signals) => {
  const dl = window.dataLayer;
  const out = {present: Array.isArray(dl), events: [], keys: [], length: Array.isArray(dl) ? dl.length : 0, signals: {}};
  if (Array.isArray(dl)) {
    const ev = new Set(), ks = new Set();
    for (const e of dl.slice(0, 500)) {
      if (e && typeof e === 'object' && !Array.isArray(e)) {
        if (typeof e.event === 'string') ev.add(e.event.slice(0, 80));
        for (const k of Object.keys(e).slice(0, 50)) ks.add(String(k).slice(0, 80));
        for (const s of (signals || [])) {
          if (Object.prototype.hasOwnProperty.call(e, s) && (typeof e[s] !== 'object' || e[s] === null)) out.signals[s] = String(e[s]).slice(0, 50);
        }
      }
    }
    out.events = Array.from(ev).slice(0, 50); out.keys = Array.from(ks).slice(0, 100);
  }
  return out;
}"""

_NAME = re.compile(r"^[\w.:\-/ ]{1,80}$")


def clean_datalayer(raw: Any) -> Dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}

    def names(v, n):
        return sorted({str(x) for x in (v or []) if isinstance(x, str) and _NAME.match(x)
                       and not redact.sensitive_text(x)})[:n]
    sig = raw.get("signals") if isinstance(raw.get("signals"), dict) else {}
    out = {"present": bool(raw.get("present")), "length": int(raw.get("length") or 0) if raw.get("present") else 0,
           "events": names(raw.get("events"), 50), "keys": names(raw.get("keys"), 100)}
    kept = {str(k)[:80]: str(v)[:50] for k, v in list(sig.items())[:10]
            if isinstance(v, str) and not redact.sensitive_text(v)}
    if kept:
        out["signals"] = kept
    return out


def datalayer_signals(comps: List[Dict[str, Any]]) -> List[str]:
    out = []
    for c in comps:
        sig = (c.get("finance") or {}).get("auto_lead_signal")
        if sig and sig["kind"] == "datalayer_key" and sig["name"] not in out:
            out.append(sig["name"])
    return out
