"""Image QC part 3: what the browser drew for each <img> of a visited page, measured against the picture itself.

Reads the per-image record the visit stage already keeps (qc6.image_render.IMAGES_JS, schema v 2): the picture's
natural size (the browser's naturalWidth / naturalHeight, in CSS pixels, so a srcset or 2x candidate counts at its
intended density), the element's layout box without transforms and less border and padding (cw x ch), its CSS
object-fit / object-position, whether it is visible, its width / height attributes and the screen's pixel density.
No new request, browser or screenshot.

What is judged (an element is judged only when all of these hold; otherwise it is "not measured" and decides nothing):
  * the browser drew it (complete, naturalWidth > 0) and it is visible (checkVisibility: not display:none,
    visibility:hidden or opacity 0, and a box larger than zero);
  * it is not an SVG (vector pictures scale cleanly and keep their own aspect through preserveAspectRatio);
  * the picture is at least MIN_NATURAL px on its shorter side (1x1 tracking pixels, divider lines and tiny icons are
    left out) and the box at least MIN_BOX px on both sides.

Rules (all source 'visit', one fix per image address, each finding on one page and device):
  IMG_DISTORTED              object-fit fill (the default) and the box's shape differs from the picture's: the
                             browser stretches it. Stretch = larger of box/picture and picture/box aspect. From
                             DISTORT_MIN (8%) it is a finding; confirmed from DISTORT_CONFIRMED (15%), else needs review.
                             cover / contain / scale-down / none never distort.
  IMG_EXCESSIVE_CROP         object-fit cover or none and less than CROP_VISIBLE_MAX (60%) of the picture is inside the
                             box. Cropping is usually intended, so this always needs a person's review.
  IMG_UPSCALE_BLUR           the browser draws the picture at UPSCALE_MIN (1.5x) its natural size or more, on a box of
                             at least UPSCALE_MIN_BOX px: the file has too few pixels and looks soft. Confirmed from
                             UPSCALE_CONFIRMED (2x), else needs review. Drawn scale by object-fit: fill - the larger of
                             the two axes; contain - the smaller; cover - the larger; scale-down - contain but never
                             above 1; none - 1. The scale on the screen's own pixels (x devicePixelRatio) is evidence only.
  IMG_ASPECT_RATIO_MISMATCH  the width and height attributes give a shape that differs from the picture's by
                             ATTR_TOL (5%) or more: the browser reserves the wrong space (the page moves when the picture
                             arrives) or, when CSS keeps the attributes' size, stretches it. Left out when the element is
                             already IMG_DISTORTED (one cause, one fix). Inside <picture> (art direction can change the
                             shape per screen) it needs review; otherwise confirmed.

And one rule on what the page's scripts did to the image (SWAP_RULES, judged with its own evidence, below):
  IMG_REPLACED_BY_PLACEHOLDER the HTML gave the element address X; a script on the page then set its src to another
                             address Y (qc6.image_render.FIRST_SRC_JS keeps X: the browser check's TEMPLATE_MISMATCH),
                             the browser drew Y, and Y's file name says it is a placeholder ("no-image", "placeholder",
                             "coming soon" ..., qc6.image_placeholders). Typically an onerror fallback: visitors see a
                             default picture where the page meant to show X. The crawler never sees Y (it is not in the
                             HTML), so its own placeholder rule can't report this. Always needs a person's review: a
                             swap can be intended. One fix per address X. Not reported: Y a data: address or without a
                             placeholder name (a lazy loader or a responsive swap), X itself a placeholder name (the
                             crawler's rule reports that), the element not drawn or hidden.

Each finding carries evidence.qc_verdict ("confirmed" / "needs_review") and a confidence, like parts 1 and 2; a
needs-review finding is never counted as a confirmed defect.

Verification (qc6.workers.visit_stage.close_visits): a fix is judged only on the pages and devices it was last found
on. A page that was visited on that device, where the image was measured and no longer has the problem (or the page's
image list is complete and the image is gone from it), verifies it; visited but the image not measured (not drawn,
hidden, too small now, list cut at MAX_IMAGES, a visit stored before this record existed) holds it ('unverified',
image_not_measured); not visited on that device leaves it unchanged. IMG_REPLACED_BY_PLACEHOLDER is verified when
an element with address X was drawn and visible there without being replaced by a placeholder; held the same way
otherwise ("seen" in place of "measured").
"""
from __future__ import annotations

import math
import urllib.parse
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

RULES = ("IMG_DISTORTED", "IMG_EXCESSIVE_CROP", "IMG_UPSCALE_BLUR", "IMG_ASPECT_RATIO_MISMATCH")
SWAP_RULES = ("IMG_REPLACED_BY_PLACEHOLDER",)
ALL_RULES = RULES + SWAP_RULES
SCHEMA = 2
CONFIRMED, NEEDS_REVIEW = "confirmed", "needs_review"

MIN_NATURAL = 16            # px, shorter side of the picture
MIN_BOX = 48                # px, both sides of the box
DISTORT_MIN, DISTORT_CONFIRMED = 1.08, 1.15
CROP_VISIBLE_MAX = 0.6
UPSCALE_MIN, UPSCALE_CONFIRMED, UPSCALE_MIN_BOX = 1.5, 2.0, 100
ATTR_TOL = 1.05

Key = Tuple[str, str, str]  # (page, device, image address)


def _abs(raw: Optional[str], page_url: str) -> str:
    raw = (raw or "").strip()
    if not raw or raw.startswith("data:"):
        return ""
    p = urllib.parse.urlsplit(urllib.parse.urljoin(page_url, raw))
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path or "/", p.query, ""))


def address(el: Dict[str, Any], page_url: str) -> str:
    """The image address a fix is about: the src the element has (absolute), else the picture the browser drew."""
    for raw in (el.get("src"), el.get("current")):
        a = _abs(raw, page_url)
        if a:
            return a
    return ""


def _drawn(el: Dict[str, Any]) -> bool:
    return el.get("v") == SCHEMA and bool(el.get("complete") and el.get("current") and int(el.get("w") or 0) > 0
                                          and el.get("vis"))


def swap(el: Dict[str, Any], page_url: str) -> Optional[Tuple[str, str]]:
    """(X, Y) when a script replaced the address the HTML gave (X) with a placeholder picture (Y) that the browser
    drew; None otherwise (see IMG_REPLACED_BY_PLACEHOLDER in the module text)."""
    from qc6.image_placeholders import _PLACEHOLDER_WORDS, _basename
    first = _abs(el.get("first_src"), page_url)
    shown = (el.get("current") or "").strip()
    if not first or not _drawn(el) or not shown or shown.startswith("data:"):
        return None
    shown = _abs(shown, page_url)
    if shown == first or _PLACEHOLDER_WORDS.search(_basename(first)) or not _PLACEHOLDER_WORDS.search(_basename(shown)):
        return None
    return first, shown


def _is_svg(el: Dict[str, Any]) -> bool:
    for raw in (el.get("current"), el.get("src")):
        raw = (raw or "").strip().lower()
        if raw.startswith("data:image/svg") or urllib.parse.urlsplit(raw).path.endswith(".svg"):
            return True
    return False


def why_not_measured(el: Dict[str, Any]) -> Optional[str]:
    """None when the element can be judged, else why not."""
    if el.get("v") != SCHEMA:
        return "older_record"
    if not el.get("complete") or not el.get("current") or int(el.get("w") or 0) <= 0:
        return "not_drawn"
    if not el.get("vis"):
        return "hidden"
    if _is_svg(el):
        return "svg"
    if min(int(el.get("w") or 0), int(el.get("h") or 0)) < MIN_NATURAL:
        return "tiny_picture"
    if min(float(el.get("cw") or 0), float(el.get("ch") or 0)) < MIN_BOX:
        return "small_box"
    return None


def geometry(el: Dict[str, Any]) -> Dict[str, Any]:
    """Drawn scale, stretch and visible share of a measurable element (see the module text)."""
    nw, nh = float(el["w"]), float(el["h"])
    cw, ch = float(el["cw"]), float(el["ch"])
    fit = (el.get("fit") or "fill").lower()
    sx, sy = cw / nw, ch / nh
    stretch, visible = 1.0, 1.0
    if fit == "contain":
        scale = min(sx, sy)
    elif fit == "cover":
        scale = max(sx, sy)
        visible = (cw * ch) / (nw * nh * scale * scale)
    elif fit == "none":
        scale = 1.0
        visible = min(1.0, cw / nw) * min(1.0, ch / nh)
    elif fit == "scale-down":
        scale = min(1.0, sx, sy)
    else:                                              # fill (and anything unknown: the browser's default)
        fit = "fill"
        scale = max(sx, sy)
        stretch = max(sx, sy) / min(sx, sy)
    return {"fit": fit, "scale": scale, "stretch": stretch, "visible": min(1.0, visible),
            "device_scale": scale * float(el.get("dpr") or 1)}


def _ratio(w: float, h: float) -> str:
    g = math.gcd(int(round(w)), int(round(h))) or 1
    a, b = int(round(w)) // g, int(round(h)) // g
    return f"{a}:{b}" if max(a, b) <= 32 else f"{w / h:.2f}:1"


def judge(el: Dict[str, Any]) -> List[Tuple[str, str, float, str, Dict[str, Any]]]:
    """(rule, verdict, confidence, value, extra evidence) for one measurable element."""
    g = geometry(el)
    nw, nh, cw, ch = int(el["w"]), int(el["h"]), round(float(el["cw"])), round(float(el["ch"]))
    size = f"shown {cw}x{ch}, picture {nw}x{nh}"
    out: List[Tuple[str, str, float, str, Dict[str, Any]]] = []
    distorted = g["fit"] == "fill" and g["stretch"] >= DISTORT_MIN
    if distorted:
        pct = round((g["stretch"] - 1) * 100)
        way = "wider" if cw / ch > nw / nh else "taller"
        sure = g["stretch"] >= DISTORT_CONFIRMED
        out.append(("IMG_DISTORTED", CONFIRMED if sure else NEEDS_REVIEW,
                    round(min(0.99, 0.8 + (g["stretch"] - DISTORT_CONFIRMED)), 2) if sure else 0.6,
                    f"stretched {pct}% {way} than the picture ({size})", {"stretch": round(g["stretch"], 3)}))
    if g["fit"] in ("cover", "none") and g["visible"] < CROP_VISIBLE_MAX:
        out.append(("IMG_EXCESSIVE_CROP", NEEDS_REVIEW, 0.7 if g["visible"] < 0.4 else 0.6,
                    f"only {round(g['visible'] * 100)}% of the picture is visible (object-fit: {g['fit']}, "
                    f"position {el.get('pos') or '50% 50%'}; {size})", {"visible_share": round(g["visible"], 3)}))
    if g["scale"] >= UPSCALE_MIN and max(cw, ch) >= UPSCALE_MIN_BOX:
        sure = g["scale"] >= UPSCALE_CONFIRMED
        out.append(("IMG_UPSCALE_BLUR", CONFIRMED if sure else NEEDS_REVIEW,
                    round(min(0.99, 0.8 + 0.1 * (g["scale"] - UPSCALE_CONFIRMED)), 2) if sure else 0.6,
                    f"drawn at {g['scale']:.1f}x its real size ({size})",
                    {"scale": round(g["scale"], 2), "device_scale": round(g["device_scale"], 2)}))
    aw, ah = float(el.get("aw") or 0), float(el.get("ah") or 0)
    if aw > 0 and ah > 0 and not distorted:
        off = max((aw / ah) / (nw / nh), (nw / nh) / (aw / ah))
        if off >= ATTR_TOL:
            pic = bool(el.get("pic"))
            out.append(("IMG_ASPECT_RATIO_MISMATCH", NEEDS_REVIEW if pic else CONFIRMED, 0.6 if pic else 0.9,
                        f"width/height say {int(aw)}x{int(ah)} ({_ratio(aw, ah)}), the picture is {nw}x{nh} "
                        f"({_ratio(nw, nh)})", {"attribute_size": [int(aw), int(ah)], "shape_off": round(off, 3)}))
    return out


def _evidence(el: Dict[str, Any], device: str, screenshot: Optional[str], verdict: str, confidence: float,
              extra: Dict[str, Any]) -> Dict[str, Any]:
    g = geometry(el)
    ev: Dict[str, Any] = {"qc_verdict": verdict, "confidence": confidence, "device": device,
                          "natural": [int(el["w"]), int(el["h"])], "box": [round(float(el["cw"])), round(float(el["ch"]))],
                          "object_fit": g["fit"], "object_position": el.get("pos") or "", "dpr": el.get("dpr") or 1,
                          "current_src": el.get("current") or None, "position": [el.get("x"), el.get("y")],
                          "responsive": bool(el.get("srcset")), **extra}
    if screenshot:
        ev["screenshot"] = screenshot                   # the visit's screenshot: the image is at `position`
    if el.get("alt"):
        ev["alt"] = el["alt"]
    if el.get("area"):
        ev["page_area"] = el["area"]
    return ev


def _elements(v) -> Optional[List[Dict[str, Any]]]:
    imgs = (v.render_diff or {}).get("images_render")
    return imgs if isinstance(imgs, list) else None


def findings(results: Iterable[Any], max_images: int) -> Dict[str, Any]:
    """From the ok 2xx visits of a check: items (rule, page, subject, fields, evidence, template), the measured
    (page, device, image) keys, the (page, device) pairs whose image list is complete, and counts."""
    from qc6.workers.analysis import Item
    best: Dict[Tuple[str, str, str, str], Tuple[int, float, Item]] = {}
    measured: Set[Key] = set()
    complete: Set[Tuple[str, str]] = set()
    present: Set[Key] = set()
    not_measured: Dict[str, int] = {}
    seen: Set[Key] = set()           # (page, device, X) drawn and visible, for SWAP_RULES
    elements = 0
    for v in results:
        if v.status != "ok" or v.http_status is None or not 200 <= v.http_status < 300:
            continue
        els = _elements(v)
        if els is None:
            continue
        if len(els) < max_images and all(e.get("v") == SCHEMA for e in els):
            complete.add((v.url, v.device))
        for el in els:
            elements += 1
            sw = swap(el, v.url)
            if sw:
                x, y = sw
                present.add((v.url, v.device, x))
                key = ("IMG_REPLACED_BY_PLACEHOLDER", v.url, v.device, x)
                if key not in best:
                    value = f"the page's script replaced it with {y}"
                    reason = (f"the HTML gives {x}; a script on the page set the image to {y}, whose file name says it "
                              "is a placeholder (often a fallback after the address failed to load)")
                    best[key] = (0, 0.6, Item("IMG_REPLACED_BY_PLACEHOLDER", v.url, "visit", v.template_id, x,
                                              {"value": value},
                                              _evidence(el, v.device, v.screenshot, NEEDS_REVIEW, 0.6,
                                                        {"reason": reason, "first_src": x, "browser_verdict":
                                                         "TEMPLATE_MISMATCH", "signals": ["file name"]})))
            elif _drawn(el):
                for raw in (el.get("first_src"), el.get("src")):
                    if _abs(raw, v.url):
                        seen.add((v.url, v.device, _abs(raw, v.url)))
            subject = address(el, v.url)
            if not subject:
                continue
            present.add((v.url, v.device, subject))
            why = why_not_measured(el)
            if why:
                not_measured[why] = not_measured.get(why, 0) + 1
                continue
            measured.add((v.url, v.device, subject))
            for rule, verdict, conf, value, extra in judge(el):
                key = (rule, v.url, v.device, subject)
                rank = (1 if verdict == CONFIRMED else 0, conf)
                old = best.get(key)
                if old is None or rank > (old[0], old[1]):
                    it = Item(rule, v.url, "visit", v.template_id, subject, {"value": value},
                              _evidence(el, v.device, v.screenshot, verdict, conf, {"reason": value, **extra}))
                    best[key] = (rank[0], rank[1], it)
    items = [b[2] for b in best.values()]
    per: Dict[str, Dict[str, int]] = {r: {CONFIRMED: 0, NEEDS_REVIEW: 0} for r in ALL_RULES}
    for it in items:
        per[it.rule][it.evidence["qc_verdict"]] += 1
    # an element that was measured once on a page and device counts as measured there, even if a copy was not
    unsure = {k for k in present if k not in measured}
    return {"items": items, "measured": measured, "seen": seen, "complete": complete, "unsure": unsure,
            "summary": {"elements": elements, "measured": len(measured), "not_measured": not_measured,
                        "findings": {r: c for r, c in per.items() if c[CONFIRMED] or c[NEEDS_REVIEW]}}}


def holds(affected: Dict[int, list], found: Dict[str, Any], visited: Set[Tuple[str, str]],
          answered: str = "measured") -> Dict[int, Dict[str, Any]]:
    """Open fixes of RULES whose image, on a page and device visited in this check, gave no answer there: the image is
    on the page but was not measured, or the page's image list was cut (or is an older record) and the image isn't in
    it. Held, not verified on missing evidence. affected: fix id -> [(page, device, subject)] where the fix was last
    found (visit_stage._affected); found: the result of findings(); answered: the set that says the image gave an
    answer - "measured" for RULES, "seen" (drawn and visible, not replaced) for SWAP_RULES."""
    out: Dict[int, Dict[str, Any]] = {}
    for fid, xs in affected.items():
        for page, device, subject in xs:
            key = (page, device, subject)
            if (page, device) not in visited or key in found[answered]:
                continue                  # not inspected on that device (kept unchanged elsewhere), or measured
            if key in found["unsure"] or (page, device) not in found["complete"]:
                d = out.setdefault(fid, {"pages": 0, "example": page, "why": "image_not_measured"})
                d["pages"] += 1
    return out
