"""qcv6-health-2.0. Weights are versioned (the formula name goes into every score snapshot); history is never recomputed.

2.0 uses the agreed weights: Technical 35, Links 25, Content 20, Performance 10, Security 10. There is no separate
Experience area any more: page-experience problems (layout shifts, slow taps, console errors, content only after
JavaScript...) count under Performance. 1.0 was 30/20/15/20(experience)/10/5."""
from __future__ import annotations

from typing import Dict, Iterable, Mapping

FORMULA = "qcv6-health-2.0"
WEIGHTS = {"technical": 0.35, "links": 0.25, "content": 0.20, "performance": 0.10, "security": 0.10}
FOLD = {"experience": "performance"}           # rule dimension -> score area
SEV_W = {"critical": 1.0, "high": 0.7, "medium": 0.4, "low": 0.15}


def compute(pages_total: int, fixes: Iterable[Mapping]) -> Dict:
    """fixes: open fixes with severity, dimension, pages_affected (template fixes already projected to all pages of
    their template). Each dimension = 100 * (1 - weighted share of pages affected), floored at 0."""
    if pages_total <= 0:
        return {"formula": FORMULA, "score": None, "dimensions": {}}
    load = {d: 0.0 for d in WEIGHTS}
    for f in fixes:
        d = FOLD.get(f["dimension"], f["dimension"])
        d = d if d in WEIGHTS else "technical"
        load[d] += SEV_W.get(f["severity"], 0.15) * min(int(f["pages_affected"]), pages_total) / pages_total
    dims = {d: round(max(0.0, 100.0 * (1.0 - min(1.0, load[d]))), 1) for d in WEIGHTS}
    score = round(sum(dims[d] * w for d, w in WEIGHTS.items()), 1)
    return {"formula": FORMULA, "score": score, "dimensions": dims, "weights": WEIGHTS}


def explain(pages_total: int, fixes: Iterable[Mapping], top: int = 5) -> Dict:
    """Why each area has its score (Phase 3.2): the same inputs and arithmetic as compute(), which is unchanged, broken
    down per fix. A fix's `points` are the area points it costs (100 x severity weight x pages share); an area's
    points add up to 100 x its load, and the area score is 100 minus that, floored at 0 (`capped` when the floor hit).
    The `top` costliest fixes per area are listed; the rest are summed in `other`. Fixes may carry id, rule, title."""
    if pages_total <= 0:
        return {"formula": FORMULA, "pages_total": pages_total, "dimensions": {}}
    per: Dict[str, list] = {d: [] for d in WEIGHTS}
    for f in fixes:
        d = FOLD.get(f["dimension"], f["dimension"])
        d = d if d in WEIGHTS else "technical"
        pages = min(int(f["pages_affected"]), pages_total)
        pts = 100.0 * SEV_W.get(f["severity"], 0.15) * pages / pages_total
        per[d].append({"fix_id": f.get("id"), "rule": f.get("rule"), "title": f.get("title"), "severity": f["severity"],
                       "pages_affected": pages, "points": pts})
    out: Dict[str, Dict] = {}
    for d, items in per.items():
        items.sort(key=lambda x: (-x["points"], x["fix_id"] or 0))
        lost = sum(x["points"] for x in items)
        rest = items[top:]
        out[d] = {"score": round(max(0.0, 100.0 - min(100.0, lost)), 1), "points_lost": round(lost, 2),
                  "capped": lost > 100.0, "fixes": len(items), "weight": WEIGHTS[d],
                  "top": [{**x, "points": round(x["points"], 2)} for x in items[:top]],
                  "other": {"fixes": len(rest), "points": round(sum(x["points"] for x in rest), 2)}}
    return {"formula": FORMULA, "pages_total": pages_total, "dimensions": out}
