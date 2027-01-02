"""Visual image QC findings from the decoded image facts (Image QC PR 1).

The crawler's image GET already reads each distinct image once per check; with visual QC on, it reads the body up to
the per-image cap and decodes it (qcv5.audit.image_inspect), storing small facts per image in
on_page_image_validation_cache.image_facts. This module turns those facts into findings per page that uses the image.

Rules (shown, not scored until their severity is approved: owner decision D4):

    IMG_DECODE_FAILED        the file starts as a real image but its pixels can't be decoded (truncated / corrupt)
    IMG_BLANK                the decoded image is fully transparent: visitors see nothing
    IMG_ORIENTATION_INVALID  the EXIF orientation tag rotates or mirrors the stored pixels, or is not a valid value
    IMG_DIMENSION_TOO_SMALL  a social preview image (og:image / twitter:image) is below the size the platforms accept

Every finding says whether it is a **confirmed** defect or **needs manual review** (evidence.qc_verdict), with the
facts it rests on. Uncertain means needs manual review, never confirmed; an image that wasn't decoded (over the size
or pixel cap, a format this build can't decode, not fetched) is "not visually checked": it raises nothing and it is
never reported as correct.

An oversized file is not a new rule: HEAVY_ASSET already reports images over their size budget.
"""
from __future__ import annotations

import json
import sqlite3
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from qc6.sqlite_ro import ro_uri

RULES = ("IMG_DECODE_FAILED", "IMG_BLANK", "IMG_ORIENTATION_INVALID", "IMG_DIMENSION_TOO_SMALL")

# the image states from which each rule can give a verdict (present or absent). Any other state: not judged.
CONCLUSIVE: Dict[str, frozenset] = {
    "IMG_DECODE_FAILED": frozenset({"OK", "DECODE_FAILED"}),
    "IMG_BLANK": frozenset({"OK"}),
    "IMG_ORIENTATION_INVALID": frozenset({"OK"}),
    "IMG_DIMENSION_TOO_SMALL": frozenset({"OK", "TOO_MANY_PIXELS"}),
}

BLANK_SHARE = 0.99          # transparent pixels at or above this share: blank
BLANK_MIN_SIDE = 16         # smaller images are spacers / tracking pixels: never reported as blank
# the smallest social preview image the platforms accept (their published minimums)
SOCIAL_MIN = {"og:image": (200, 200), "twitter:image": (144, 144)}

CONFIRMED, NEEDS_REVIEW = "confirmed", "needs_review"
NOT_CHECKED_REASON = {
    "TOO_LARGE": "over the per-image size cap: not downloaded further",
    "TOO_MANY_PIXELS": "over the pixel cap: header read, pixels not decoded",
    "UNSUPPORTED": "an image format this build can't decode",
    "SVG": "vector image: not rasterised",
    "NOT_IMAGE": "not an image (reported by the broken-image rules)",
}


def _facts(raw: Any) -> Optional[Dict[str, Any]]:
    if not raw:
        return None
    try:
        got = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return got if isinstance(got, dict) and got.get("state") else None


def load(db_path: str, job: str) -> List[Dict[str, Any]]:
    """One row per (page, image placement) whose image is an http(s) image: the placement (attribute, alt, page area)
    and the image's facts (None when it wasn't inspected)."""
    c = sqlite3.connect(ro_uri(db_path), uri=True, timeout=30)
    try:
        have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if not {"on_page_image_relationships", "on_page_image_validation_cache"} <= have:
            return []
        cols = {r[1] for r in c.execute("PRAGMA table_info(on_page_image_validation_cache)")}
        facts_col = "c.image_facts" if "image_facts" in cols else "''"
        rows = c.execute(f"""SELECT r.source_page_url, r.normalized_image_url, r.attribute_source, r.alt_present,
                                    r.alt_text, {facts_col}, c.http_status, r.representative_location
                               FROM on_page_image_relationships r LEFT JOIN on_page_image_validation_cache c
                                 ON c.job_id = r.job_id AND c.normalized_url = r.normalized_image_url
                              WHERE r.job_id = ? AND r.image_type IN ('HTTP_IMAGE', 'HTTPS_IMAGE')""", (job,)).fetchall()
    finally:
        c.close()
    parsed: Dict[Any, Optional[Dict[str, Any]]] = {}    # an image's facts are parsed once, shared by its placements
    out = []                                             # (read-only downstream; at 50K pages 150K rows -> 50K dicts)
    for p, u, src, alt_p, alt, f, st, loc in rows:
        if f not in parsed:
            parsed[f] = _facts(f)
        out.append({"page": p, "image": u, "sources": [a for a in str(src or "").split("|") if a],
                    "alt_present": alt_p, "alt": str(alt or ""), "facts": parsed[f], "status": st, "location": str(loc or "")})
    return out


def _social_kind(sources: Iterable[str]) -> Optional[str]:
    for s in sources:
        if s.lower() in SOCIAL_MIN:
            return s.lower()
    return None


def _content_img_with_alt(row: Dict[str, Any]) -> bool:
    """The page presents this image as meaningful: an <img> source with non-empty alt text."""
    return any(s.startswith("img.") for s in row["sources"]) and row["alt_present"] in (1, True) and bool(row["alt"].strip())


def _evidence(row: Dict[str, Any], verdict: str, confidence: float, reason: str) -> Dict[str, Any]:
    f = row["facts"] or {}
    ev: Dict[str, Any] = {"qc_verdict": verdict, "confidence": confidence, "reason": reason,
                          "image_state": f.get("state"), "placement": "|".join(row["sources"])[:120]}
    if row["alt"]:
        ev["alt"] = row["alt"][:200]
    for k in ("format", "width", "height", "file_bytes", "frames", "has_alpha", "transparent_share",
              "exif_orientation", "sha256", "dhash", "error"):
        if f.get(k) is not None:
            ev[k] = f[k]
    return ev


def _judge(row: Dict[str, Any]) -> List[Tuple[str, Dict[str, Any], Dict[str, Any]]]:
    """(rule, fields, evidence) for one placement of one inspected image."""
    f = row["facts"]
    if not f:
        return []
    st = f.get("state")
    out: List[Tuple[str, Dict[str, Any], Dict[str, Any]]] = []
    if st == "DECODE_FAILED":
        out.append(("IMG_DECODE_FAILED", {"value": f"{f.get('format') or 'image'}: {(f.get('error') or 'pixels unreadable')[:100]}"},
                    _evidence(row, CONFIRMED, 0.95, "the bytes start as a valid image but the pixels can't be decoded")))
    if st == "OK":
        w, h = f.get("width") or 0, f.get("height") or 0
        if (f.get("transparent_share") or 0) >= BLANK_SHARE and min(w, h) >= BLANK_MIN_SIDE:
            meaningful = _content_img_with_alt(row)
            out.append(("IMG_BLANK", {"value": f"{w}x{h}, {round((f.get('transparent_share') or 0) * 100)}% transparent"},
                        _evidence(row, CONFIRMED if meaningful else NEEDS_REVIEW, 0.9 if meaningful else 0.6,
                                  "fully transparent, and the page gives it alt text (meant to be seen)" if meaningful
                                  else "fully transparent; it may be a deliberate spacer or overlay")))
        o = f.get("exif_orientation")
        if o is not None and o != 1:
            valid = isinstance(o, int) and 2 <= o <= 8
            out.append(("IMG_ORIENTATION_INVALID",
                        {"value": f"EXIF orientation {o}" + ("" if valid else " (not a valid value)")},
                        _evidence(row, NEEDS_REVIEW, 0.5,
                                  "the stored pixels are rotated or mirrored; browsers turn them upright, some apps, "
                                  "email clients and older software show them as stored" if valid
                                  else "the orientation tag is unreadable or not a valid value (1-8)")))
    if st in ("OK", "TOO_MANY_PIXELS"):
        kind = _social_kind(row["sources"])
        w, h = f.get("width"), f.get("height")
        if kind and w and h:
            mw, mh = SOCIAL_MIN[kind]
            if w < mw or h < mh:
                out.append(("IMG_DIMENSION_TOO_SMALL", {"value": f"{kind} {w}x{h}, under {mw}x{mh}"},
                            _evidence(row, CONFIRMED, 0.95, f"below the {mw}x{mh} minimum for {kind}")))
    return out


def findings(rows: List[Dict[str, Any]]) -> List[Tuple[str, str, str, Dict[str, Any], Dict[str, Any]]]:
    """(page, rule, image, fields, evidence): one per rule, page and image (a page using the same image twice gives one
    finding, the strongest verdict of its placements)."""
    best: Dict[Tuple[str, str, str], Tuple[Dict[str, Any], Dict[str, Any]]] = {}
    for row in rows:
        for rule, fields, ev in _judge(row):
            key = (row["page"], rule, row["image"])
            old = best.get(key)
            if old is None or (old[1]["qc_verdict"] != CONFIRMED and ev["qc_verdict"] == CONFIRMED):
                best[key] = (fields, ev)
    return [(p, r, u, f, e) for (p, r, u), (f, e) in sorted(best.items())]


def conclusive_images(rows: List[Dict[str, Any]]) -> Dict[str, Set[str]]:
    """rule -> the images this check could judge for it (present or absent)."""
    out: Dict[str, Set[str]] = {r: set() for r in RULES}
    for row in rows:
        st = (row["facts"] or {}).get("state")
        for rule, states in CONCLUSIVE.items():
            if st in states:
                out[rule].add(row["image"])
    return out


def summary(rows: List[Dict[str, Any]], found: List[Tuple[str, str, str, Dict[str, Any], Dict[str, Any]]]) -> Dict[str, Any]:
    """Counts for the run: distinct images by inspection state, and findings per rule split confirmed / needs review
    (never added together)."""
    state: Dict[str, str] = {}
    for row in rows:
        state.setdefault(row["image"], (row["facts"] or {}).get("state") or "NOT_INSPECTED")
    by_state = Counter(state.values())
    per_rule: Dict[str, Dict[str, int]] = {r: {CONFIRMED: 0, NEEDS_REVIEW: 0} for r in RULES}
    for _p, rule, _u, _f, ev in found:
        per_rule[rule][ev["qc_verdict"]] += 1
    ocr: Dict[str, str] = {}                        # PR 5: text read inside plain pictures (Tesseract, optional)
    for row in rows:
        o = (row["facts"] or {}).get("ocr")
        if o and row["image"] not in ocr:
            ocr[row["image"]] = "PHRASE" if o.get("phrase") else str(o.get("state") or "")
    return {"images": len(state), "decoded": by_state.get("OK", 0) + by_state.get("DECODE_FAILED", 0),
            "by_state": dict(sorted(by_state.items())), "findings": per_rule,
            "ocr": dict(sorted(Counter(ocr.values()).items())),
            "confirmed": sum(v[CONFIRMED] for v in per_rule.values()),
            "needs_review": sum(v[NEEDS_REVIEW] for v in per_rule.values())}
