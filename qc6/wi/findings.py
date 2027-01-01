"""Website Intelligence problems with fix tracking (WI-7). Not scored (owner decision D4: the WI_ prefix is excluded
from the health score, qc6.domain.score_scope); shown in Problems with the usual lifecycle.

    WI_COMPONENT_MISSING   a required component was not found on a page where it is expected (server HTML and, where
                           sampled, the browser): decided only where the status is decided (never from NOT_VERIFIED)
    WI_COMPONENT_BROKEN    found, but its interaction failed, or a forbidden component is on the page
    WI_DATA_MISMATCH       a price / EMI amount differs between the sources that show it, or the values inside a
                           component don't hold together (WI-9: EMI vs price, tenure and rate; the component's price
                           vs the page's; a tenure the finance API doesn't offer)
    WI_DATA_MISSING        a value the definition marks required (e.g. the EMI amount) is not shown in the component

One fix per rule and component (subject = the component key). A fix is confirmed fixed only from evidence about that
component on the pages it was last found on (decided()); otherwise it is held ('component_not_verified').
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from qc6.wi import status as ST

RULE_OF_STATUS = {ST.NOT_PRESENT: "WI_COMPONENT_MISSING", ST.BROKEN: "WI_COMPONENT_BROKEN",
                  ST.DATA_MISMATCH: "WI_DATA_MISMATCH"}
RULES = tuple(RULE_OF_STATUS.values()) + ("WI_DATA_MISSING",)


def rules_for(status: str, comp: Dict[str, Any], evidence: Dict[str, Any], interaction_failed: bool) -> list:
    """The problems one component on one page has. A status is one word, but a found component can be broken and
    show wrong values at once, so the rules come from the evidence behind the status."""
    if status == ST.NOT_PRESENT:
        return ["WI_COMPONENT_MISSING"]
    if status not in (ST.BROKEN, ST.DATA_MISMATCH):
        return []
    out = []
    forbidden = comp.get("expectation") == "forbidden"
    if status == ST.BROKEN and (forbidden or interaction_failed):
        out.append("WI_COMPONENT_BROKEN")
    if forbidden:
        return out
    data = evidence.get("data") or {}
    if data.get("missing"):
        out.append("WI_DATA_MISSING")
    if (evidence.get("prices") or {}).get("consistent") is False or data.get("problems"):
        out.append("WI_DATA_MISMATCH")
    return out


def decided(rule: str, comp: Dict[str, Any], status: Optional[str], evidence: Dict[str, Any]) -> bool:
    """Can this check say whether the rule's problem is on the page for this component? None status: not observed."""
    if status is None or status in (ST.NOT_VERIFIED, ST.UNKNOWN):
        return False
    if rule == "WI_COMPONENT_MISSING":
        return True
    if rule == "WI_COMPONENT_BROKEN":
        if comp.get("expectation") == "forbidden":
            return True
        if comp.get("interaction"):                 # only a click that ran says whether it works now
            return bool((evidence.get("interaction") or {}).get("ran"))
        return True
    if rule == "WI_DATA_MISMATCH":
        return (evidence.get("prices") or {}).get("consistent") is not None or \
            bool((evidence.get("data") or {}).get("compared"))
    if rule == "WI_DATA_MISSING":
        return "data" in evidence                   # the component was found and its values were read
    return False


def value(rule: str, comp: Dict[str, Any], evidence: Dict[str, Any]) -> str:
    """The short text a finding shows (no page content beyond the evidence WI already keeps)."""
    if rule == "WI_DATA_MISMATCH":
        probs = (evidence.get("data") or {}).get("problems") or []
        if probs:
            return "; ".join(probs)[:110]
        a = (evidence.get("prices") or {}).get("amounts") or {}
        return " vs ".join(f"{k} {v}" for k, v in a.items())[:110]
    if rule == "WI_DATA_MISSING":
        from qc6.wi.fields import label
        return ("not shown: " + ", ".join(label(n) for n in (evidence.get("data") or {}).get("missing") or []))[:110]
    if rule == "WI_COMPONENT_BROKEN":
        if comp.get("expectation") == "forbidden":
            return "a component that should not be here was found"
        return ((evidence.get("interaction") or {}).get("why") or "broken")[:110]
    return f"expected {comp.get('expectation', 'required')}, not found"
