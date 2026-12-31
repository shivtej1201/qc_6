"""Website Intelligence weights and score: separate from the health score (qc6.domain.score), which is not touched.

The WI score is shown only in Website Intelligence views and reports. It is computed from component statuses on the
pages that were checked, per area, with these weights (owner decision D4: unscored in the health score, own weights):
"""
from __future__ import annotations

from typing import Any, Dict, Iterable

from qc6.wi import status as ST

VERSION = "wi-1.0"
WEIGHTS: Dict[str, float] = {
    "components": 0.25,          # component presence where expected
    "business_data": 0.15,       # product / page data consistent across views
    "pricing_finance": 0.20,     # prices, EMI, finance plans
    "integrations": 0.15,        # API calls the components depend on
    "interactions": 0.15,        # CTAs, modals, accordions, variants, forms
    "analytics": 0.10,           # tag manager and expected events
}
assert abs(sum(WEIGHTS.values()) - 1.0) < 1e-9
GOOD = {ST.PRESENT, ST.VERIFIED_FIXED}
BAD = {ST.NOT_PRESENT, ST.BROKEN, ST.DATA_MISMATCH}
# not counted either way: NOT_VERIFIED / UNKNOWN (no evidence), NOT_APPLICABLE, FIXED_PENDING_RETEST (not yet retested)


def area_score(statuses: Iterable[str]) -> Dict[str, Any]:
    """Share of decided results that are good, 0-100; None when nothing was decided (never 100 for no evidence)."""
    good = bad = undecided = 0
    for s in statuses:
        if s in GOOD:
            good += 1
        elif s in BAD:
            bad += 1
        elif s in (ST.NOT_VERIFIED, ST.UNKNOWN):
            undecided += 1
    decided = good + bad
    return {"score": round(100 * good / decided, 1) if decided else None, "good": good, "bad": bad,
            "undecided": undecided}


def score(by_area: Dict[str, Iterable[str]]) -> Dict[str, Any]:
    """The WI score: the weighted mean over areas that have decided results, weights re-normalised over those areas.
    None when no area has a decided result."""
    areas = {a: area_score(by_area.get(a) or []) for a in WEIGHTS}
    used = {a: WEIGHTS[a] for a, r in areas.items() if r["score"] is not None}
    total = sum(used.values())
    value = round(sum(areas[a]["score"] * w for a, w in used.items()) / total, 1) if total else None
    return {"version": VERSION, "score": value, "areas": areas, "weights": dict(WEIGHTS),
            "areas_without_evidence": [a for a in WEIGHTS if a not in used]}
