"""The component status model (Website Intelligence brief, section on statuses).

A component on a page is observed in up to four views:
  ssr        the server HTML (every crawled page)
  dom        the DOM right after load in the browser
  hydrated   the DOM after the page's scripts settled (bounded wait)
  visible    on screen: rendered with a size, not hidden by CSS

One status per component and page is derived from what was observed and what the definition expects. Missing evidence
is never a pass: a view that was not observed (no browser, page not sampled, timed out) gives NOT_VERIFIED, not PRESENT.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, Optional

PRESENT = "PRESENT"
NOT_PRESENT = "NOT_PRESENT"
BROKEN = "BROKEN"
DATA_MISMATCH = "DATA_MISMATCH"
NOT_VERIFIED = "NOT_VERIFIED"
UNKNOWN = "UNKNOWN"
NOT_APPLICABLE = "NOT_APPLICABLE"
FIXED_PENDING_RETEST = "FIXED_PENDING_RETEST"
VERIFIED_FIXED = "VERIFIED_FIXED"
STATUSES = (PRESENT, NOT_PRESENT, BROKEN, DATA_MISMATCH, NOT_VERIFIED, UNKNOWN, NOT_APPLICABLE, FIXED_PENDING_RETEST,
            VERIFIED_FIXED)

LABEL = {PRESENT: "Present", NOT_PRESENT: "Not present", BROKEN: "Broken", DATA_MISMATCH: "Data mismatch",
         NOT_VERIFIED: "Not verified", UNKNOWN: "Unknown", NOT_APPLICABLE: "Not applicable",
         FIXED_PENDING_RETEST: "Fixed, waiting for a retest", VERIFIED_FIXED: "Verified fixed"}
MEANING = {
    PRESENT: "Found where it is expected, and every check on it passed.",
    NOT_PRESENT: "Expected on this page but not found in any observed view.",
    BROKEN: "Found, but a check on it failed (an interaction, an API call it depends on, or an error).",
    DATA_MISMATCH: "Found, but its values disagree between views or sources (page, API, structured data, meta tags).",
    NOT_VERIFIED: "Not observed in a view that decides it (no browser, page not sampled, timed out, blocked).",
    UNKNOWN: "Observed, but the evidence cannot decide (for example a flag with no configured signal).",
    NOT_APPLICABLE: "Not expected on this page, and not found.",
    FIXED_PENDING_RETEST: "Marked fixed; the next check will confirm it.",
    VERIFIED_FIXED: "A later check confirmed the fix.",
}
VIEWS = ("ssr", "dom", "hydrated", "visible")
EXPECTATIONS = ("required", "optional", "forbidden")
# a fix's state -> the status shown for the component it is about, once it is no longer open
FIX_STATE = {"fixed_pending_check": FIXED_PENDING_RETEST, "verified": VERIFIED_FIXED}


def derive(expectation: str, applies: bool, views: Dict[str, Optional[bool]], *, failed: bool = False,
           mismatch: bool = False, undecided: bool = False) -> str:
    """One component's status on one page.

    expectation: required / optional / forbidden (components.EXPECTATIONS). applies: the page is one the definition
    covers (page type / address pattern). views: view -> True (found), False (looked, not found), None or missing (not
    observed). failed / mismatch / undecided: results of the checks on a found component.
    """
    if expectation not in EXPECTATIONS:
        raise ValueError(f"unknown expectation {expectation!r}")
    seen = [v for v in (views.get(k) for k in VIEWS) if v is not None]
    found = any(seen)
    complete = all(views.get(k) is not None for k in VIEWS)
    if not applies:
        if expectation == "forbidden" or not found:
            return NOT_APPLICABLE
        return PRESENT if not (failed or mismatch) else (BROKEN if failed else DATA_MISMATCH)
    if expectation == "forbidden":
        if found:
            return BROKEN                          # rendered where it must not be (e.g. a block meant for other pages)
        return NOT_APPLICABLE if complete else NOT_VERIFIED
    if found:
        if failed:
            return BROKEN
        if mismatch:
            return DATA_MISMATCH
        if undecided:
            return UNKNOWN
        return PRESENT
    if not complete:
        return NOT_VERIFIED                        # absent from what was seen, but a deciding view was not observed
    return NOT_PRESENT if expectation == "required" else NOT_APPLICABLE


def after_fix(status: str, fix_state: Optional[str]) -> str:
    """The status to show once the fix about it moved on (fixed, waiting for a retest / verified)."""
    return FIX_STATE.get(fix_state or "", status)


def counts(statuses: Iterable[str]) -> Dict[str, int]:
    out = {s: 0 for s in STATUSES}
    for s in statuses:
        if s not in out:
            raise ValueError(f"unknown status {s!r}")
        out[s] += 1
    return out


def summary(rows: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """rows: {"status": ...}. Counts per status and the share decided (not NOT_VERIFIED / UNKNOWN), never treating
    missing evidence as a pass."""
    c = counts(r["status"] for r in rows)
    total = sum(c.values())
    undecided = c[NOT_VERIFIED] + c[UNKNOWN]
    return {"counts": c, "total": total, "decided": total - undecided, "not_verified": c[NOT_VERIFIED]}
