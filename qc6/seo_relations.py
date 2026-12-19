"""SEO-1c: cross-page canonical relationships between the pages of one check (master prompt §6.1 / §6.3).

Runs in the coverage worker's post-crawl link step on data the check already holds: the page rows (status, final
address, canonical, noindex), each page's SEO-1b extraction (title, H1, alternates), its text fingerprint (simhash),
its template and its JSON-LD product identifier. No request is made; nothing here is a second crawler.

Related pages are explicit relationships only: a page and the canonical it declares, and the pages that share one
canonical target. Address similarity never makes two pages related; it only recognises a legitimate variant
(parameters, trailing slash, letter case) of a page that is already related.

Rules (new, not scored: qc6.domain.score_scope):
  CANONICAL_TARGET_MISMATCH  the canonical target is a working, indexable page with clearly other content
  CANONICAL_LOOP             the canonicals go round in a circle
  CANONICAL_SHARED           many pages share one canonical and some of them are clearly not versions of it
Targets that are broken, redirected or noindex are left to the existing CANONICAL_TO_* rules (no second finding).
A verdict needs evidence: a target that wasn't fetched with HTML, or mixed signals, decide nothing (the rule stays
NOT_TESTED on that page; never PASS).
"""
from __future__ import annotations

import re
import urllib.parse
from collections import defaultdict
from typing import Any, Dict, Iterable, List, Optional, Tuple

RULES = ("CANONICAL_TARGET_MISMATCH", "CANONICAL_LOOP", "CANONICAL_SHARED")
# thresholds (documented in docs/implementation/SEO_1C_CROSS_PAGE_DESIGN.md; tuned on the fixtures)
TITLE_SAME, TITLE_DIFF = 0.5, 0.2          # token Jaccard
H1_SAME, H1_DIFF = 0.6, 0.2
TEXT_SAME, TEXT_DIFF = 8, 20               # simhash distance in bits of 64 (8: linkgraph.NEAR_DUP_BITS)
SHARED_MIN = 10                            # CANONICAL_SHARED: pages per canonical target (owner decision D4)
NAMES = {"title": "title", "h1": "H1", "text": "main text"}
METHOD = "stored crawl data of this check (no extra requests)"
_TOK = re.compile(r"[^\W_]+", re.U)


def _tokens(s: str) -> set:
    return {t for t in _TOK.findall((s or "").lower()) if len(t) > 1 or t.isdigit()}


def jaccard(a: str, b: str) -> Optional[float]:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return None
    return round(len(ta & tb) / len(ta | tb), 3)


def hamming(a: Optional[int], b: Optional[int]) -> Optional[int]:
    if a is None or b is None:
        return None
    return bin((int(a) ^ int(b)) & ((1 << 64) - 1)).count("1")


def variant_key(url: str) -> str:
    """The address without parameters, fragment, trailing slash or letter case: two addresses with the same key are
    variants of one page (used only for pages that are already related)."""
    p = urllib.parse.urlsplit(url or "")
    path = (p.path or "/").rstrip("/").lower() or "/"
    return f"{(p.hostname or '').lower()}{path}"


def _h1(el: Optional[Dict[str, Any]]) -> str:
    for h in (el or {}).get("headings") or []:
        if h.get("level") == 1 and h.get("text"):
            return h["text"]
    return ""


def product_id(el: Optional[Dict[str, Any]]) -> Optional[str]:
    """The first JSON-LD Product node's identifier (sku / gtin / mpn), from extraction v2."""
    for n in ((el or {}).get("structured") or {}).get("jsonld") or []:
        if "Product" in (n.get("types") or []) and n.get("product_id"):
            return n["product_id"]
    return None


def _side(url: str, row: Dict[str, Any], el: Optional[Dict[str, Any]], fp: Optional[int], tpl: Optional[int]) -> Dict[str, Any]:
    return {"url": url, "final_url": row.get("final_url") or url, "status": row.get("http_status"),
            "indexable": not row.get("noindex"), "canonical": row.get("canonical_url") or "",
            "title": ((el or {}).get("title") or {}).get("text") or "", "h1": _h1(el), "template": tpl,
            "product_id": product_id(el), "html": el is not None,
            "text_fingerprint": fp is not None}


def _mobile_pair(src_url: str, t_el: Optional[Dict[str, Any]]) -> bool:
    """The target names the source as its alternate with a media query (desktop -> mobile annotation)."""
    for a in (t_el or {}).get("alternates") or []:
        if a.get("media") and a.get("resolved") in (src_url,):
            return True
    return False


def compare(s: Dict[str, Any], t: Dict[str, Any], s_fp: Optional[int], t_fp: Optional[int],
            mobile_pair: bool = False) -> Tuple[str, Dict[str, Any], str]:
    """(verdict, signals, explanation) for a page and its working, indexable canonical target.
    verdict: same | variant | mismatch | review (review: mixed or too little evidence; decides nothing)."""
    sig: Dict[str, Any] = {}
    tj = jaccard(s["title"], t["title"])
    hj = 1.0 if s["h1"] and s["h1"].strip().lower() == t["h1"].strip().lower() else jaccard(s["h1"], t["h1"])
    td = hamming(s_fp, t_fp)
    sig["title_similarity"], sig["h1_similarity"], sig["text_distance_bits"] = tj, hj, td
    verdicts = {"title": None if tj is None else ("same" if tj >= TITLE_SAME else "different" if tj <= TITLE_DIFF else "mixed"),
                "h1": None if hj is None else ("same" if hj >= H1_SAME else "different" if hj <= H1_DIFF else "mixed"),
                "text": None if td is None else ("same" if td <= TEXT_SAME else "different" if td >= TEXT_DIFF else "mixed")}
    sig["signals"] = verdicts
    sig["same_template"] = None if s["template"] is None or t["template"] is None else s["template"] == t["template"]
    pid = (s["product_id"], t["product_id"])
    sig["product_ids"] = list(pid)
    sig["url_variant"] = variant_key(s["url"]) == variant_key(t["url"])
    sig["mobile_pair"] = mobile_pair
    same = sum(1 for v in verdicts.values() if v == "same")
    diff = sum(1 for v in verdicts.values() if v == "different")
    if pid[0] and pid[1] and pid[0] != pid[1]:
        return "mismatch", sig, f"both pages have product data with different identifiers ({pid[0]} vs {pid[1]})"
    if (sig["url_variant"] or mobile_pair) and diff == 0:
        kind = "a mobile version named by the target" if mobile_pair else "a parameter, slash or letter-case variant"
        return "variant", sig, f"the page is {kind} of its canonical target"
    if diff >= 2 and same == 0:
        what = [NAMES[k] for k, v in verdicts.items() if v == "different"]
        what = " and ".join([", ".join(what[:-1]), what[-1]] if len(what) > 2 else what)
        return "mismatch", sig, f"the {what} of the two pages are clearly different"
    if diff == 1 and same == 0 and sig["same_template"] is False:
        what = next(NAMES[k] for k, v in verdicts.items() if v == "different")
        return "mismatch", sig, f"the target is another kind of page (template) with a different {what}"
    if same >= 1 and diff == 0:
        return "same", sig, "the canonical target has the same content"
    if same >= 2 and diff == 1:
        return "same", sig, "the canonical target has the same content (one signal differs)"
    return "review", sig, "mixed or too few signals to decide (no finding)"


def analyse(rows: List[Dict[str, Any]], elements: Dict[str, Dict[str, Any]], fps: Dict[str, Any],
            templates: Dict[str, int], spot: bool = False,
            shared_min: int = SHARED_MIN) -> Dict[str, Any]:
    """rows: url, final_url, http_status, canonical_url, noindex (the link step's page rows, canonicals filled in).
    Returns problems [(url, rule, subject, fields, evidence)], judged {rule: pages}, relations [rows]."""
    by_url = {r["url"]: r for r in rows}
    by_final = {(r.get("final_url") or r["url"]): r for r in rows}

    def find(u: str) -> Optional[Dict[str, Any]]:
        return by_url.get(u) or by_final.get(u)

    def fp(u: str) -> Optional[int]:
        v = fps.get(u)
        try:
            return int(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    def side(r: Dict[str, Any]) -> Dict[str, Any]:
        u = r["url"]
        return _side(u, r, elements.get(u), fp(u), templates.get(u))

    problems: List[Tuple[str, str, str, Dict[str, Any], Dict[str, Any]]] = []
    judged: Dict[str, set] = {r: set() for r in RULES}
    relations: List[Dict[str, Any]] = []
    verdict_of: Dict[str, str] = {}
    groups: Dict[str, List[str]] = defaultdict(list)

    def self_canonical(r: Dict[str, Any]) -> bool:
        c = (r.get("canonical_url") or "").strip()
        return not c or c in (r["url"], r.get("final_url"))

    # ---- canonical target, per page
    for r in rows:
        u = r["url"]
        if not (r.get("http_status") and 200 <= r["http_status"] < 300) or u not in elements:
            continue                                       # the page itself wasn't read as a working page: nothing to say
        if self_canonical(r):
            judged["CANONICAL_TARGET_MISMATCH"].add(u)     # no other page named: nothing can mismatch
            continue
        c = r["canonical_url"].strip()
        groups[c].append(u)
        t = find(c)
        s_side = side(r)
        rel = {"source_url": u, "target_url": c, "kind": "canonical"}
        if t is None or t.get("http_status") is None or t["url"] not in elements:
            verdict, sig, why = "not_tested", {}, "the canonical target was not fetched with HTML in this check"
            t_side = side(t) if t is not None else {"url": c}
        else:
            t_side = side(t)
            st = t.get("http_status")
            if st >= 300 or t.get("noindex") or (t.get("final_url") and t["final_url"] != t["url"] and t["url"] == c):
                verdict, sig, why = "target_unusable", {}, "the target is broken, redirected or noindex (see the CANONICAL_TO_* rules)"
            else:
                verdict, sig, why = compare(s_side, t_side, fp(u), fp(t["url"]), _mobile_pair(u, elements.get(t["url"])))
                if verdict in ("same", "variant", "mismatch"):
                    judged["CANONICAL_TARGET_MISMATCH"].add(u)
                if verdict == "mismatch":
                    ev = {"kind": "canonical", "source": u, "target": c, "actual": {"source": s_side, "target": t_side, **sig},
                          "expected": "the canonical names this page or a true duplicate of it", "explanation": why,
                          "method": METHOD}
                    problems.append((u, "CANONICAL_TARGET_MISMATCH", c,
                                     {"value": f"“{s_side['title'][:60]}” vs “{t_side['title'][:60]}”"}, ev))
        verdict_of[u] = verdict
        relations.append({**rel, "verdict": verdict,
                          "data": {"source": s_side, "target": t_side, **sig, "explanation": why, "method": METHOD}})

    # ---- loops: follow canonicals among fetched pages
    nxt: Dict[str, Optional[str]] = {}
    for r in rows:
        if r.get("http_status") is None:
            continue
        if self_canonical(r):
            nxt[r["url"]] = None
        else:
            t = find(r["canonical_url"].strip())
            nxt[r["url"]] = t["url"] if t is not None and t.get("http_status") is not None else "?"
    in_loop: Dict[str, List[str]] = {}
    for start in nxt:
        path, seen, u = [], {}, start
        while u is not None and u != "?" and u not in seen and u not in in_loop:
            seen[u] = len(path)
            path.append(u)
            u = nxt.get(u, "?")
        if u == "?":
            continue                                       # walks into a page this check didn't fetch: undecided
        if u is not None and u in seen:                    # a cycle closed on this walk
            cyc = path[seen[u]:]
            if len(cyc) >= 2:
                for m in cyc:
                    in_loop[m] = cyc
        for m in path:
            judged["CANONICAL_LOOP"].add(m)
    for m, cyc in in_loop.items():
        i = cyc.index(m)
        ring = cyc[i:] + cyc[:i] + [m]
        ev = {"kind": "canonical", "source": m, "target": ring[1], "actual": {"loop": ring},
              "expected": "canonicals end on a page that is canonical to itself",
              "explanation": f"the canonicals go round {len(cyc)} pages and come back to this one", "method": METHOD}
        problems.append((m, "CANONICAL_LOOP", ring[1], {"value": " → ".join(ring)}, ev))
    for rel in relations:
        if rel["source_url"] in in_loop:
            rel["data"]["loop"] = in_loop[rel["source_url"]]

    # ---- many pages, one canonical
    if not spot:
        big = {m for c, ms in groups.items() if len(ms) >= shared_min for m in ms}
        judged["CANONICAL_SHARED"] = {r["url"] for r in rows if r.get("http_status") is not None and r["url"] in elements
                                      and (r["url"] not in big or verdict_of.get(r["url"]) in ("same", "variant", "mismatch"))}
        for c, members in groups.items():
            if len(members) < shared_min:
                continue
            t = find(c)
            unrelated = [m for m in members if verdict_of.get(m) == "mismatch"]
            if not unrelated:
                continue
            variants = [m for m in members if verdict_of.get(m) in ("variant", "same")]
            for m in unrelated:
                ev = {"kind": "canonical_group", "source": m, "target": c,
                      "actual": {"group_size": len(members), "clearly_other_pages": len(unrelated), "variants_or_same": len(variants),
                                 "examples": unrelated[:5], "target_title": side(t)["title"] if t is not None else None},
                      "expected": "pages that share a canonical are versions of that page",
                      "explanation": f"{len(members)} pages name this canonical; {len(unrelated)} of them clearly have other content",
                      "method": METHOD}
                problems.append((m, "CANONICAL_SHARED", c, {"value": str(len(members))}, ev))
        for rel in relations:
            g = groups.get(rel["target_url"])
            if g and len(g) > 1:
                rel["data"]["group_size"] = len(g)
    return {"problems": problems, "judged": judged, "relations": relations,
            "counts": {"relations": len(relations), "loops": len(in_loop),
                       "mismatch": sum(1 for v in verdict_of.values() if v == "mismatch"),
                       "review": sum(1 for v in verdict_of.values() if v == "review"),
                       "not_tested": sum(1 for v in verdict_of.values() if v == "not_tested")}}


def iter_rows(job: str, relations: Iterable[Dict[str, Any]]):
    import json
    for r in relations:
        yield (job, r["source_url"], r["target_url"], r["kind"], r["verdict"], json.dumps(r["data"], default=str))
