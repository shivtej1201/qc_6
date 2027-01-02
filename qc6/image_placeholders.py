"""Visual image QC, part 2: default placeholders and repeated placeholder pictures (qc6.image_qc facts + the site's
placeholder registry, table image_placeholders, migration 036).

Rules (shown, not scored until their severity is approved: owner decision D4):

    IMG_DEFAULT_PLACEHOLDER   the image is a default / "no image" picture:
        confirmed      it matches a registry entry a person confirmed (same bytes, same address, or near-identical
                       pixels within the entry's dHash threshold)
        needs review   no confirmed entry, but the image says so itself: its file name or alt text is a placeholder
                       word ("no-image", "placeholder", "coming soon" ...), or it is one flat colour in page content
    IMG_REPEATED_PLACEHOLDER  the same picture (near-identical pixels) is the main-content image of many different
                       pages of one template, while not being a site-wide asset. Always needs review: a repeated
                       picture can be intended. Each such picture is also saved as a registry *suggestion*, which a
                       person confirms (then IMG_DEFAULT_PLACEHOLDER, confirmed) or marks as not a placeholder (then
                       never reported again). QC never confirms a suggestion by itself.

Not every repeated image is a problem: logos, icons, header / footer / navigation / sidebar / review images, images
under 64 px, SVGs, pictures used by three or more templates (site-wide assets) and pictures on nearly every page of a
larger template (template decoration) are never reported as repeated placeholders. Nor is a shared banner: one
picture served from a single address on every page that uses it, with one description (owner decision; a real
placeholder usually comes from each product's own address, or names a different product in each alt text).
"""
from __future__ import annotations

import functools
import re
import urllib.parse
from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

RULES = ("IMG_DEFAULT_PLACEHOLDER", "IMG_REPEATED_PLACEHOLDER")
CONCLUSIVE: Dict[str, frozenset] = {"IMG_DEFAULT_PLACEHOLDER": frozenset({"OK"}),
                                    "IMG_REPEATED_PLACEHOLDER": frozenset({"OK"})}
CATEGORIES = ("placeholder", "no_image", "coming_soon", "fallback", "other")
STATUSES = ("confirmed", "suggested", "not_placeholder")

CLUSTER_BITS = 3            # near-identical: dHashes at most this many bits apart are one picture
REPEAT_MIN_PAGES = 5        # pages of one template showing the picture before it is a repeated placeholder
SITE_WIDE_TEMPLATES = 3     # a picture on pages of this many templates is a site-wide asset
DECORATION_SHARE = 0.9      # on this share of a template's pages (templates of 10+ pages): template decoration
MIN_SIDE = 64               # smaller images are icons / thumbnails: never repeated placeholders, never "flat"
VARIED_ALTS = 3             # alt texts naming this many different things: a one-address picture is still reported
# page areas whose repeated images are layout, not content (qcv5 html_parser component labels)
LAYOUT_AREAS = frozenset({"Header", "Footer", "Navigation", "Header/Footer", "Modal / popup", "Sidebar", "Reviews"})
_LAYOUT_WORDS = re.compile(r"logo|icon|sprite|badge|avatar|flag|payment|social|brand|favicon", re.I)
# a placeholder said by the image's own file name or alt text
_PLACEHOLDER_WORDS = re.compile(r"place[-_ ]?holder|no[-_ ]?(image|img|photo|picture|preview)|image[-_ ]?(not|un)[-_ ]?"
                                r"available|coming[-_ ]?soon|default[-_ ]?(image|img|product|photo|thumb)|dummy|"
                                r"missing[-_ ]?(image|img|photo)|fallback", re.I)
CONFIRMED, NEEDS_REVIEW = "confirmed", "needs_review"


DETAIL_BITS = (8, 56)       # a dHash with fewer / more set bits is a low-detail (near-flat) picture: see detailed()


def hamming(a: str, b: str) -> int:
    return (int(a, 16) ^ int(b, 16)).bit_count()


def detailed(dhash: Optional[str]) -> bool:
    """A picture with enough edges for near-identical matching. Plain, near-flat pictures all have nearly the same
    dHash (few or almost all bits set), so "near-identical" says nothing about them: a plain grey box would match every
    white spacer. They match only by exact bytes or exact address, and are grouped only by exact bytes."""
    return bool(dhash) and DETAIL_BITS[0] <= int(dhash, 16).bit_count() <= DETAIL_BITS[1]


@functools.lru_cache(maxsize=65536)
def _basename(url: str) -> str:
    return urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])


# ------------------------------------------------------------------ registry matching
def match(image: str, facts: Optional[Dict[str, Any]], registry: Sequence[Dict[str, Any]],
          statuses: Iterable[str] = ("confirmed",)) -> Optional[Tuple[Dict[str, Any], str, int]]:
    """The enabled registry entry (of these statuses) this image matches, how ('sha256' | 'url' | 'dhash') and the
    dHash distance (0 for sha256 / url), or None. Exact matches win over near ones; the nearest near match wins.
    An entry's address is used only when it has no fingerprint: an address can later serve another picture (a
    product's own photo uploaded over its placeholder), the fingerprint says what is shown now."""
    want = set(statuses)
    f = facts or {}
    best: Optional[Tuple[Dict[str, Any], str, int]] = None
    for e in registry:
        if not e.get("enabled", True) or e.get("status") not in want:
            continue
        if e.get("sha256") and f.get("sha256") == e["sha256"]:
            return e, "sha256", 0
        if e.get("image_url") and image == e["image_url"] and not (e.get("sha256") or e.get("dhash")):
            return e, "url", 0                                  # an address decides only for an entry without a fingerprint
        if e.get("dhash") and f.get("dhash") and f.get("state") == "OK" and detailed(e["dhash"]) and detailed(f["dhash"]):
            d = hamming(f["dhash"], e["dhash"])
            if d <= int(e.get("threshold", 4)) and (best is None or d < best[2]):
                best = (e, "dhash", d)
    return best


# ------------------------------------------------------------------ clustering near-identical pictures
def near_pairs(hashes: Sequence[str], bits: int = CLUSTER_BITS) -> Dict[str, List[str]]:
    """Each hash -> the other hashes at most `bits` apart. Exact and bounded: two such hashes agree exactly on at least
    one of any bits + 1 disjoint chunks of their bits (pigeonhole), so only hashes sharing a chunk value are compared;
    a large group is split again on its remaining bits the same way, so many similar hashes (near-flat images) never
    make one quadratic bucket."""
    vals = {h: int(h, 16) for h in hashes}
    out: Dict[str, Set[str]] = defaultdict(set)

    def near(group: List[str], positions: List[int]) -> None:
        if len(group) < 2:
            return
        if len(group) <= 48 or len(positions) <= 4 * (bits + 1):
            for i, a in enumerate(group):
                va = vals[a]
                for b in group[i + 1:]:
                    if (va ^ vals[b]).bit_count() <= bits:
                        out[a].add(b)
                        out[b].add(a)
            return
        k = bits + 1
        chunks = [positions[i::k] for i in range(k)]
        for ci, chunk in enumerate(chunks):
            mask = sum(1 << p for p in chunk)
            by: Dict[int, List[str]] = defaultdict(list)
            for h in group:
                by[vals[h] & mask].append(h)
            rest = [p for j, c in enumerate(chunks) if j != ci for p in c]
            for sub in by.values():
                near(sub, rest)
    near(sorted(vals), list(range(64)))
    return {h: sorted(v) for h, v in out.items()}


def clusters(counts: Dict[str, int], bits: int = CLUSTER_BITS) -> Dict[str, str]:
    """dhash -> its cluster's centre. The most used hash not yet taken becomes a centre and takes every untaken hash at
    most `bits` from itself (not from its neighbours: no chaining, so two different pictures are never joined through
    a run of small differences; a cluster spans at most 2 x bits)."""
    nb = near_pairs(list(counts), bits)
    centre: Dict[str, str] = {}
    for h in sorted(counts, key=lambda x: (-counts[x], x)):
        if h in centre:
            continue
        centre[h] = h
        for o in nb.get(h, ()):
            centre.setdefault(o, h)
    return centre


def _layout(row: Dict[str, Any]) -> bool:
    return (row.get("location") or "") in LAYOUT_AREAS or bool(_LAYOUT_WORDS.search(_basename(row["image"]))) \
        or bool(_LAYOUT_WORDS.search(row.get("alt") or ""))


def _content_img(row: Dict[str, Any]) -> bool:
    return any(s.startswith("img.") for s in row["sources"])


def _big_enough(f: Dict[str, Any]) -> bool:
    return min(f.get("width") or 0, f.get("height") or 0) >= MIN_SIDE


def _ev(row: Dict[str, Any], verdict: str, confidence: float, reason: str, **extra) -> Dict[str, Any]:
    f = row["facts"] or {}
    ev = {"qc_verdict": verdict, "confidence": confidence, "reason": reason, "image_state": f.get("state"),
          "placement": "|".join(row["sources"])[:120], **extra}
    if row.get("alt"):
        ev["alt"] = row["alt"][:200]
    if row.get("location"):
        ev["page_area"] = row["location"]
    for k in ("format", "width", "height", "file_bytes", "sha256", "dhash"):
        if f.get(k) is not None:
            ev[k] = f[k]
    return ev


# ------------------------------------------------------------------ findings
def findings(rows: List[Dict[str, Any]], registry: Sequence[Dict[str, Any]],
             page_template: Dict[str, Optional[int]]) -> Tuple[List[Tuple[str, str, str, Dict[str, Any], Dict[str, Any]]],
                                                                List[Dict[str, Any]]]:
    """(page, rule, image, fields, evidence) findings, and the repeated pictures to save as registry suggestions.
    rows: qc6.image_qc.load rows (with location). page_template: page -> template id (None: no template)."""
    out: Dict[Tuple[str, str, str], Tuple[Dict[str, Any], Dict[str, Any]]] = {}

    def put(page, rule, image, fields, ev):
        key = (page, rule, image)
        old = out.get(key)
        if old is None or (old[1]["qc_verdict"] != CONFIRMED and ev["qc_verdict"] == CONFIRMED) or \
                (old[1]["qc_verdict"] == ev["qc_verdict"] and ev["confidence"] > old[1]["confidence"]):
            out[key] = (fields, ev)

    intended = {id(e) for e in registry if e.get("status") == "not_placeholder" and e.get("enabled", True)}
    defaults: Set[str] = set()
    for row in rows:
        f = row["facts"]
        if not f:
            continue
        hit = match(row["image"], f, registry, ("confirmed", "not_placeholder"))
        if hit and id(hit[0]) in intended:
            continue                                            # a person said this picture is intended
        if hit:
            e, how, d = hit
            defaults.add(row["image"])
            conf = 1.0 if how in ("sha256", "url") else round(max(0.8, 0.95 - 0.03 * d), 2)
            why = {"sha256": "the same file as a confirmed placeholder", "url": "the address of a confirmed placeholder",
                   "dhash": f"near-identical to a confirmed placeholder ({d} of 64 fingerprint bits differ)"}[how]
            put(row["page"], "IMG_DEFAULT_PLACEHOLDER", row["image"],
                {"value": f"{e.get('label') or e.get('category')}: {why}"},
                _ev(row, CONFIRMED, conf, why, registry_id=e.get("id"), registry_label=e.get("label") or "",
                    category=e.get("category"), match=how, distance=d))
            continue
        if f.get("state") != "OK":
            continue
        signals = []
        if _PLACEHOLDER_WORDS.search(_basename(row["image"])):
            signals.append("file name")
        if _PLACEHOLDER_WORDS.search(row.get("alt") or ""):
            signals.append("alt text")
        if f.get("flat") and _content_img(row) and _big_enough(f) and not _layout(row):
            signals.append("one flat colour")
        ocr = f.get("ocr") or {}
        if ocr.get("phrase") and not _layout(row):             # PR 5: the picture itself reads "no image" / "coming soon"
            signals.append(f"text in the picture: \"{ocr['phrase']}\"")
        if signals:
            extra = {"ocr_text": ocr.get("text"), "ocr_phrase": ocr["phrase"]} if ocr.get("phrase") else {}
            put(row["page"], "IMG_DEFAULT_PLACEHOLDER", row["image"],
                {"value": "looks like a placeholder: " + ", ".join(signals)},
                _ev(row, NEEDS_REVIEW, round(min(0.75, 0.45 + 0.15 * len(signals)), 2),
                    "no confirmed placeholder matches; the image itself suggests one (" + ", ".join(signals) + ")",
                    signals=signals, **extra))

    # repeated: near-identical pictures as the main-content image of many different pages of one template
    # (low-detail pictures are grouped by their exact bytes, detailed ones by near-identical pixels)
    cand = [r for r in rows if r["facts"] and r["facts"].get("state") == "OK" and r["facts"].get("dhash")
            and (detailed(r["facts"]["dhash"]) or r["facts"].get("sha256"))
            and _content_img(r) and _big_enough(r["facts"]) and not _layout(r) and r["image"] not in defaults]
    used: Dict[str, Set[str]] = defaultdict(set)
    for r in cand:
        if detailed(r["facts"]["dhash"]):
            used[r["facts"]["dhash"]].add(r["page"])
    rep = clusters({h: len(p) for h, p in used.items()})
    by_cluster: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in cand:
        h = r["facts"]["dhash"]
        by_cluster[rep[h] if detailed(h) else "sha256:" + r["facts"]["sha256"]].append(r)
    tpl_pages: Dict[Optional[int], Set[str]] = defaultdict(set)
    for p, t in page_template.items():
        tpl_pages[t].add(p)
    suggestions: List[Dict[str, Any]] = []
    for key, members in sorted(by_cluster.items()):
        if len(members) < REPEAT_MIN_PAGES:
            continue                                            # too few uses to repeat on enough pages
        if any(match(m["image"], m["facts"], registry, ("not_placeholder",)) for m in members):
            continue                                            # a person said this picture is intended
        per_tpl: Dict[Optional[int], Set[str]] = defaultdict(set)
        for m in members:
            per_tpl[page_template.get(m["page"])].add(m["page"])
        if sum(1 for pages in per_tpl.values() if pages) >= SITE_WIDE_TEMPLATES:
            continue                                            # a site-wide asset
        flagged: Set[str] = set()
        for t, pages in per_tpl.items():
            total = len(tpl_pages.get(t) or ()) or len(pages)
            if len(pages) < REPEAT_MIN_PAGES:
                continue
            if total >= 10 and len(pages) >= DECORATION_SHARE * total:
                continue                                        # on (nearly) every page: template decoration
            flagged |= pages
        if not flagged:
            continue
        per_url = Counter(m["image"] for m in members)
        urls = sorted(per_url)
        main = min(urls, key=lambda u: (-per_url[u], len(u), u))
        alts = {m["alt"].strip().lower() for m in members if m["page"] in flagged and m.get("alt", "").strip()}
        varied = len(alts) >= VARIED_ALTS
        if len(urls) == 1 and not varied:
            continue                                            # a shared banner: one address, one description
        conf = 0.7 if varied else 0.55
        why = (f"the same picture is the main image of {len(flagged)} different pages of one template"
               + (f", while their alt texts name {len(alts)} different things" if varied else ""))
        for m in members:
            if m["page"] in flagged:
                put(m["page"], "IMG_REPEATED_PLACEHOLDER", main, {"value": f"same picture on {len(flagged)} pages"},
                    _ev(m, NEEDS_REVIEW, conf, why, cluster_dhash=key, cluster_urls=urls[:10],
                        cluster_url_count=len(urls), pages_in_cluster=len(flagged)))
        f0 = next(m["facts"] for m in members if m["image"] == main)
        suggestions.append({"picture_key": key if key.startswith("sha256:") else "dhash:" + key,
                            "dhash": f0["dhash"], "sha256": f0.get("sha256"), "example_url": main,
                            "width": f0.get("width"), "height": f0.get("height"), "pages": len(flagged)})
    return [(p, r, u, f, e) for (p, r, u), (f, e) in sorted(out.items())], suggestions


def conclusive_images(rows: List[Dict[str, Any]]) -> Dict[str, Set[str]]:
    out: Dict[str, Set[str]] = {r: set() for r in RULES}
    for row in rows:
        st = (row["facts"] or {}).get("state")
        for rule, states in CONCLUSIVE.items():
            if st in states:
                out[rule].add(row["image"])
    return out


# ------------------------------------------------------------------ the registry in PostgreSQL
COLS = ("id", "site_id", "label", "category", "status", "source", "enabled", "image_url", "sha256", "dhash", "threshold",
        "width", "height", "pages_seen", "picture_key", "example_url", "first_seen_run", "last_seen_run", "created_at", "updated_at")


async def load_registry(pool, site_id: int) -> List[Dict[str, Any]]:
    rows = await pool.fetch(f"SELECT {', '.join(COLS)} FROM image_placeholders WHERE site_id = $1 ORDER BY id", site_id)
    return [dict(r) for r in rows]


async def save_suggestions(pool, site_id: int, run_id: int, suggestions: List[Dict[str, Any]]) -> int:
    """Each repeated picture becomes (or refreshes) a 'suggested' entry. A picture a person already decided on
    (confirmed / not_placeholder) keeps its status: only what the check saw is refreshed. Never confirms anything."""
    n = 0
    for s in suggestions:
        await pool.execute(
            """INSERT INTO image_placeholders (site_id, label, category, status, source, example_url, sha256, dhash,
                                               width, height, pages_seen, picture_key, first_seen_run, last_seen_run)
               VALUES ($1, '', 'placeholder', 'suggested', 'suggested', $2, $3, $4, $5, $6, $7, $8, $9, $9)
               ON CONFLICT (site_id, picture_key) WHERE picture_key IS NOT NULL DO UPDATE SET
                   pages_seen = EXCLUDED.pages_seen, last_seen_run = EXCLUDED.last_seen_run,
                   example_url = EXCLUDED.example_url, updated_at = now()""",
            site_id, s["example_url"], s.get("sha256"), s["dhash"], s.get("width"), s.get("height"), s["pages"],
            s["picture_key"], run_id)
        n += 1
    return n


def facts_from_check(run_id: int, image_url: str) -> Optional[Dict[str, Any]]:
    """The stored facts of one image in a check's crawl database (read-only; nothing is fetched), or None."""
    import json
    import os
    import sqlite3
    from qc6.settings import settings
    from qc6.sqlite_ro import ro_uri
    path = os.path.join(settings.data_dir, "runs", str(int(run_id)), "coverage.db")
    if not os.path.exists(path):
        return None
    c = sqlite3.connect(ro_uri(path), uri=True, timeout=5)
    try:
        cols = {r[1] for r in c.execute("PRAGMA table_info(on_page_image_validation_cache)")}
        if "image_facts" not in cols:
            return None
        got = c.execute("SELECT image_facts FROM on_page_image_validation_cache WHERE job_id = ? AND normalized_url = ?",
                        (f"RUN{int(run_id)}", image_url)).fetchone()
    finally:
        c.close()
    try:
        f = json.loads(got[0]) if got and got[0] else None
    except ValueError:
        return None
    return f if isinstance(f, dict) else None


class RegistryError(ValueError):
    pass


_HEX64, _HEX16 = re.compile(r"^[0-9a-f]{64}$"), re.compile(r"^[0-9a-f]{16}$")


def clean(body: Dict[str, Any], partial: bool = False) -> Dict[str, Any]:
    """Validated registry fields from an API body (unknown keys refused)."""
    allowed = {"label", "category", "status", "enabled", "image_url", "sha256", "dhash", "threshold", "width", "height"}
    extra = set(body) - allowed
    if extra:
        raise RegistryError(f"Unknown fields: {', '.join(sorted(extra))}")
    out: Dict[str, Any] = {}
    for k, v in body.items():
        if v is None:
            continue
        if k == "label":
            out[k] = str(v).strip()[:120]
        elif k == "category":
            if v not in CATEGORIES:
                raise RegistryError(f"category must be one of {', '.join(CATEGORIES)}")
            out[k] = v
        elif k == "status":
            if v not in STATUSES:
                raise RegistryError(f"status must be one of {', '.join(STATUSES)}")
            out[k] = v
        elif k == "enabled":
            out[k] = bool(v)
        elif k == "image_url":
            u = str(v).strip()
            if urllib.parse.urlsplit(u).scheme not in ("http", "https") or len(u) > 2000:
                raise RegistryError("image_url must be an http(s) address")
            out[k] = u
        elif k in ("sha256", "dhash"):
            h = str(v).strip().lower()
            if not (_HEX64 if k == "sha256" else _HEX16).match(h):
                raise RegistryError(f"{k} must be {64 if k == 'sha256' else 16} hexadecimal digits")
            out[k] = h
        elif k == "threshold":
            t = int(v)
            if not 0 <= t <= 10:
                raise RegistryError("threshold must be 0 to 10 bits")
            out[k] = t
        elif k in ("width", "height"):
            out[k] = max(0, int(v))
    if not partial and not (out.get("sha256") or out.get("dhash") or out.get("image_url")):
        raise RegistryError("Give the image address, its sha256 or its dhash")
    return out
