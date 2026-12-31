"""Website Intelligence problems with fix tracking (WI-7). Not scored (owner decision D4: the WI_ prefix is excluded
from the health score, qc6.domain.score_scope); shown in Problems with the usual lifecycle.

    WI_COMPONENT_MISSING   a required component was not found on a page where it is expected (server HTML and, where
                           sampled, the browser): decided only where the status is decided (never from NOT_VERIFIED)
    WI_COMPONENT_BROKEN    found, but its interaction failed, or a forbidden component is on the page
    WI_DATA_MISMATCH       a price / EMI amount differs between the sources that show it

One fix per rule and component (subject = the component key). A fix is confirmed fixed only from evidence about that
component on the pages it was last found on (decided()); otherwise it is held ('component_not_verified').
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from qc6.wi import status as ST

RULE_OF_STATUS = {ST.NOT_PRESENT: "WI_COMPONENT_MISSING", ST.BROKEN: "WI_COMPONENT_BROKEN",
                  ST.DATA_MISMATCH: "WI_DATA_MISMATCH"}
RULES = tuple(RULE_OF_STATUS.values())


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
        return (evidence.get("prices") or {}).get("consistent") is not None
    return False


def value(rule: str, comp: Dict[str, Any], evidence: Dict[str, Any]) -> str:
    """The short text a finding shows (no page content beyond the evidence WI already keeps)."""
    if rule == "WI_DATA_MISMATCH":
        a = (evidence.get("prices") or {}).get("amounts") or {}
        return " vs ".join(f"{k} {v}" for k, v in a.items())[:110]
    if rule == "WI_COMPONENT_BROKEN":
        if comp.get("expectation") == "forbidden":
            return "a component that should not be here was found"
        return ((evidence.get("interaction") or {}).get("why") or "broken")[:110]
    return f"expected {comp.get('expectation', 'required')}, not found"
