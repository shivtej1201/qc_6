"""Image QC, part 4: one summary of a check's image problems for the screen and every report, and a person's review
decision per image, kept across checks (table image_reviews, migration 037).

Counting (the same numbers on the Images screen, in the management and full audit workbooks and in both PDFs):
  * an image problem is one fix of an Image QC rule (RULES) with at least one finding in the check;
  * it is "confirmed by QC" when any of its findings in the check is evidence.qc_verdict == "confirmed", otherwise it
    "needs manual review". A needs-review problem is never counted as a confirmed defect, whatever a person decided;
  * a person's decision is counted beside QC's verdict, never merged into it.

Decisions and the fix lifecycle (through services.update_fix_in, so the usual transitions, events and audit log apply;
a move the lifecycle doesn't allow is skipped, never forced):
  confirmed / needs_review  a won't-fix fix reopens; otherwise unchanged
  false_positive / intentional  -> won't fix; after each check, a fix found again with such a decision is put back to
                                   won't fix (sync), so the decision holds across checks
  resolved                  open / in progress -> fixed, pending check (only a check can verify it)

The image is identified by content where QC decoded it ("sha256:<hex>" from the finding's evidence), else by its
address ("url:<address>").
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, Iterable, List, Optional

from qc6 import image_placeholders, image_qc, image_rendered, image_vision

RULES = image_qc.RULES + image_placeholders.RULES + image_rendered.ALL_RULES + image_vision.RULES
DECISIONS = ("confirmed", "false_positive", "intentional", "needs_review", "resolved")
DISMISS = ("false_positive", "intentional")
DECISION_TEXT = {"confirmed": "Confirmed by a person", "false_positive": "False positive", "intentional": "Intentional",
                 "needs_review": "Needs review", "resolved": "Resolved (waiting for a check)"}
VERDICT_TEXT = {"confirmed": "Confirmed by QC", "needs_review": "Needs manual review"}
ITEMS_MAX = 500


class ReviewError(ValueError):
    pass


def image_key(subject: str, evidence: Optional[Dict[str, Any]]) -> str:
    sha = (evidence or {}).get("sha256")
    if isinstance(sha, str) and len(sha) == 64 and all(c in "0123456789abcdef" for c in sha):
        return f"sha256:{sha}"
    return f"url:{(subject or '').split('|')[-1][:2000]}"


async def _rows(pool, site_id: int, run_id: int):
    """One row per image problem of the check: its findings' verdicts, pages and one example finding."""
    return await pool.fetch(
        """SELECT f.id, f.rule, f.subject, f.status, f.severity, f.title, f.example_url,
                  count(DISTINCT fd.page_url) AS pages,
                  count(*) FILTER (WHERE fd.evidence->>'qc_verdict' = 'confirmed') AS confirmed,
                  count(*) FILTER (WHERE coalesce(fd.evidence->>'qc_verdict', '') <> 'confirmed') AS needs_review,
                  max((fd.evidence->>'confidence')::float) FILTER (WHERE jsonb_typeof(fd.evidence->'confidence') = 'number') AS confidence,
                  (array_agg(fd.evidence ORDER BY (fd.evidence->>'qc_verdict' = 'confirmed') DESC, fd.id))[1] AS evidence,
                  (array_agg(fd.page_url ORDER BY (fd.evidence->>'qc_verdict' = 'confirmed') DESC, fd.id))[1] AS page
           FROM findings fd JOIN fixes f ON f.id = fd.fix_id
           WHERE fd.run_id = $1 AND f.site_id = $2 AND f.rule = ANY($3::text[])
           GROUP BY f.id ORDER BY f.rule, f.id""", run_id, site_id, list(RULES))


async def _decisions(pool, site_id: int) -> Dict[tuple, Dict[str, Any]]:
    return {(r["rule"], r["image_key"]): dict(r) for r in await pool.fetch(
        "SELECT rule, image_key, decision, note, decided_at, decided_by FROM image_reviews WHERE site_id = $1", site_id)}


def _item(r, decisions) -> Dict[str, Any]:
    ev = dict(r["evidence"] or {})
    key = image_key(r["subject"], ev)
    d = decisions.get((r["rule"], key))
    verdict = "confirmed" if r["confirmed"] else "needs_review"
    value = ev.get("reason") or ""
    return {"fix_id": r["id"], "rule": r["rule"], "image": (r["subject"] or "").split("|")[-1], "image_key": key,
            "title": r["title"], "severity": r["severity"], "status": r["status"], "verdict": verdict,
            "confidence": round(r["confidence"], 2) if r["confidence"] is not None else None,
            "pages": int(r["pages"]), "findings_confirmed": int(r["confirmed"]), "findings_needs_review": int(r["needs_review"]),
            "example_page": r["page"], "reason": value, "evidence": ev,
            "decision": d["decision"] if d else None, "decision_note": d["note"] if d else "",
            "decided_at": d["decided_at"].isoformat() if d and d.get("decided_at") else None}


def check_notes(run_summary: Optional[Dict[str, Any]]) -> Dict[str, Optional[str]]:
    """Plain words on part 5's optional steps for one check (the run summary's image_qc.ocr / .vision): whether the
    text inside plain pictures was read and whether a vision model was asked. None where the check has no record."""
    iq = (run_summary or {}).get("image_qc") or {}
    ocr, vis = iq.get("ocr"), iq.get("vision")
    o = None
    if isinstance(ocr, dict):
        if not ocr:
            o = "No plain picture needed reading."
        elif ocr.get("NOT_INSTALLED"):
            o = f"Text inside {ocr['NOT_INSTALLED']} plain pictures was not read: Tesseract isn't installed on the server."
        else:
            read = sum(v for k, v in ocr.items() if k in ("PHRASE", "READ", "NO_TEXT"))
            o = f"Text read inside {read} plain pictures; {ocr.get('PHRASE', 0)} say an image is missing."
            left = sum(v for k, v in ocr.items() if k in ("CAP", "FAILED"))
            if left:
                o += f" {left} not read (cap or error)."
    v = None
    if isinstance(vis, dict):
        if not vis.get("enabled"):
            v = "Vision model: not used (" + str(vis.get("reason") or "off") + ")."
        else:
            v = (f"Vision model {vis.get('model')} ({vis.get('provider')}): {vis.get('answered', 0)} of "
                 f"{vis.get('candidates', 0)} pictures answered, {vis.get('not_checked', 0)} not checked. Its findings "
                 "always need a person's review.")
            if vis.get("stopped"):
                v += f" Stopped: {vis['stopped']}"
    return {"ocr": o, "vision": v}


async def summary(pool, site_id: int, run_id: int, items: bool = False, items_max: Optional[int] = ITEMS_MAX) -> Dict[str, Any]:
    """The check's Image QC figures (see the module text); with items, the image problems too (at most items_max; None:
    every one, for the workbooks)."""
    rows = await _rows(pool, site_id, run_id)
    decisions = await _decisions(pool, site_id)
    out_items = [_item(r, decisions) for r in rows]
    per: Dict[str, Dict[str, Any]] = {}
    for it in out_items:
        p = per.setdefault(it["rule"], {"rule": it["rule"], "images": 0, "pages": 0, "confirmed": 0, "needs_review": 0,
                                        "findings_confirmed": 0, "findings_needs_review": 0,
                                        "decisions": {k: 0 for k in DECISIONS}})
        p["images"] += 1
        p["pages"] += it["pages"]
        p[it["verdict"]] += 1
        p["findings_confirmed"] += it["findings_confirmed"]
        p["findings_needs_review"] += it["findings_needs_review"]
        if it["decision"]:
            p["decisions"][it["decision"]] += 1
    from qc6.domain.rules import RULES as R
    rules = []
    for code in RULES:
        if code in per:
            p = per[code]
            p["severity"] = R[code].severity
            p["title"] = R[code].title
            rules.append(p)
    tot = {k: sum(p[k] for p in rules) for k in ("images", "confirmed", "needs_review", "findings_confirmed",
                                                 "findings_needs_review")}
    tot["decisions"] = {k: sum(p["decisions"][k] for p in rules) for k in DECISIONS}
    tot["needs_review_undecided"] = sum(1 for it in out_items if it["verdict"] == "needs_review" and not it["decision"])
    res: Dict[str, Any] = {"run_id": run_id, "rules": rules, "totals": tot}
    if items:
        res["items"] = out_items if items_max is None else out_items[:items_max]
        res["items_total"] = len(out_items)
    return res


def filter_items(items: Iterable[Dict[str, Any]], rule: str = "", verdict: str = "", decision: str = "") -> List[Dict[str, Any]]:
    out = []
    for it in items:
        if rule and it["rule"] != rule:
            continue
        if verdict and it["verdict"] != verdict:
            continue
        if decision == "none" and it["decision"]:
            continue
        if decision and decision != "none" and it["decision"] != decision:
            continue
        out.append(it)
    return out


def _target(decision: str, status: str) -> Optional[str]:
    if decision in DISMISS:
        return "wont_fix" if status in ("open", "in_progress", "fixed_pending_check") else None
    if decision in ("confirmed", "needs_review"):
        return "open" if status == "wont_fix" else None
    if decision == "resolved":
        return "fixed_pending_check" if status in ("open", "in_progress") else None
    return None


BULK_MAX = 200


def _checked(decision: str, note: str) -> str:
    if decision not in DECISIONS:
        raise ReviewError(f"decision must be one of {', '.join(DECISIONS)}")
    note = (note or "").strip()
    if len(note) > 2000:
        raise ReviewError("note is longer than 2000 characters")
    return note


async def _image_of(conn, site_id: int, fix_id: int) -> Optional[Dict[str, Any]]:
    """(rule, image key, address) of an image problem of this site, or None."""
    f = await conn.fetchrow("SELECT id, rule, subject, last_seen_run FROM fixes WHERE id = $1 AND site_id = $2", fix_id, site_id)
    if f is None or f["rule"] not in RULES:
        return None
    ev = await conn.fetchval("SELECT evidence FROM findings WHERE fix_id = $1 AND run_id = $2 ORDER BY id LIMIT 1",
                             fix_id, f["last_seen_run"])
    return {"rule": f["rule"], "image_key": image_key(f["subject"], ev), "image": (f["subject"] or "").split("|")[-1]}


async def _record(conn, site_id: int, member_id: Optional[int], img: Dict[str, Any], decision: str, note: str) -> List[Dict[str, Any]]:
    """Keep the decision for this rule and image, and move the fixes of the same rule and image (inside `conn`'s
    transaction)."""
    from qc6 import services
    await conn.execute(
        """INSERT INTO image_reviews (site_id, rule, image_key, decision, note, image_url, decided_by)
           VALUES ($1,$2,$3,$4,$5,$6,$7)
           ON CONFLICT (site_id, rule, image_key) DO UPDATE SET decision = EXCLUDED.decision, note = EXCLUDED.note,
             image_url = EXCLUDED.image_url, decided_by = EXCLUDED.decided_by, decided_at = now()""",
        site_id, img["rule"], img["image_key"], decision, note, img["image"][:2000], member_id)
    moved = []
    for g in await _same_image(conn, site_id, img["rule"], img["image_key"]):
        to = _target(decision, g["status"])
        if to:
            await services.update_fix_in(conn, g["id"], member_id, status=to,
                                         comment=f"Image review: {DECISION_TEXT[decision]}" + (f" - {note}" if note else ""))
            moved.append({"fix_id": g["id"], "from": g["status"], "to": to})
    return moved


async def decide(pool, site_id: int, member_id: Optional[int], fix_id: int, decision: str, note: str = "") -> Dict[str, Any]:
    """Record a person's decision for the image of fix `fix_id` and move the fixes of the same rule and image."""
    note = _checked(decision, note)
    async with pool.acquire() as conn:
        img = await _image_of(conn, site_id, fix_id)
        if img is None:
            raise KeyError(fix_id)
        async with conn.transaction():
            moved = await _record(conn, site_id, member_id, img, decision, note)
    return {"rule": img["rule"], "image_key": img["image_key"], "decision": decision, "note": note, "fixes_moved": moved}


async def decide_many(pool, site_id: int, member_id: Optional[int], fix_ids: Iterable[int], decision: str,
                      note: str = "") -> Dict[str, Any]:
    """The same decision (and note) for the images of many problems at once, in one transaction: all of them or none.
    Each picture (rule and image key) is decided once, whichever of its problems were picked; an id that isn't an
    image problem of this site is refused and the rest go ahead. At most BULK_MAX ids."""
    note = _checked(decision, note)
    ids = list(dict.fromkeys(int(i) for i in fix_ids))
    if not ids:
        raise ReviewError("pick at least one image problem")
    if len(ids) > BULK_MAX:
        raise ReviewError(f"at most {BULK_MAX} image problems at once")
    decided: List[Dict[str, Any]] = []
    refused: List[Dict[str, Any]] = []
    moved: List[Dict[str, Any]] = []
    async with pool.acquire() as conn:
        async with conn.transaction():
            images: Dict[tuple, Dict[str, Any]] = {}
            for fid in ids:
                img = await _image_of(conn, site_id, fid)
                if img is None:
                    refused.append({"fix_id": fid, "why": "not an image problem of this site"})
                    continue
                images.setdefault((img["rule"], img["image_key"]), {**img, "fix_ids": []})["fix_ids"].append(fid)
            for img in images.values():
                moved.extend(await _record(conn, site_id, member_id, img, decision, note))
                decided.append({"rule": img["rule"], "image_key": img["image_key"], "fix_ids": img["fix_ids"]})
    return {"decision": decision, "note": note, "images": decided, "refused": refused, "fixes_moved": moved}


async def _same_image(conn, site_id: int, rule: str, key: str) -> List[Dict[str, Any]]:
    """The site's fixes of this rule whose image has this key (by address, or by the sha256 of their last finding)."""
    rows = await conn.fetch(
        """SELECT f.id, f.status, f.subject,
                  (SELECT fd.evidence FROM findings fd WHERE fd.fix_id = f.id AND fd.run_id = f.last_seen_run ORDER BY fd.id LIMIT 1) AS ev
           FROM fixes f WHERE f.site_id = $1 AND f.rule = $2 AND f.status <> 'superseded'""", site_id, rule)
    return [dict(r) for r in rows if image_key(r["subject"], r["ev"]) == key]


async def sync(pool, site_id: int, run_id: int) -> int:
    """After a check: image problems found again whose picture a person dismissed (false positive / intentional) go
    back to won't fix, with a fix event naming the decision. Returns how many moved."""
    decisions = {k: v for k, v in (await _decisions(pool, site_id)).items() if v["decision"] in DISMISS}
    if not decisions:
        return 0
    from qc6 import services
    rows = await pool.fetch(
        """SELECT f.id, f.rule, f.subject, f.status,
                  (SELECT fd.evidence FROM findings fd WHERE fd.fix_id = f.id AND fd.run_id = $2 ORDER BY fd.id LIMIT 1) AS ev
           FROM fixes f WHERE f.site_id = $1 AND f.rule = ANY($3::text[]) AND f.last_seen_run = $2
             AND f.status IN ('open', 'in_progress', 'fixed_pending_check')""", site_id, run_id, list(RULES))
    n = 0
    async with pool.acquire() as conn:
        for r in rows:
            d = decisions.get((r["rule"], image_key(r["subject"], r["ev"])))
            if d:
                await services.update_fix_in(conn, r["id"], None, status="wont_fix",
                                             comment=f"Image review kept: {DECISION_TEXT[d['decision']]}"
                                                     + (f" - {d['note']}" if d["note"] else ""))
                n += 1
    return n


# ------------------------------------------------------------------ report rows (workbooks, PDFs)
SUMMARY_HEADER = ["Rule", "Problem", "Severity", "Images", "Confirmed by QC", "Needs manual review", "Pages",
                  "Confirmed by a person", "False positive", "Intentional", "Resolved"]
SUMMARY_WIDTHS = [28, 60, 10, 9, 15, 19, 9, 20, 14, 12, 10]
ITEMS_HEADER = ["Rule", "Image", "QC verdict", "Confidence", "Pages", "Example page", "What QC measured", "Review decision",
                "Fix status"]
ITEMS_WIDTHS = [28, 70, 20, 11, 8, 60, 70, 26, 18]


def summary_rows(s: Dict[str, Any]) -> List[List[Any]]:
    out = [[p["rule"], p["title"].replace("{n_pages} ", "").replace(": {subject}", ""), p["severity"], p["images"],
            p["confirmed"], p["needs_review"], p["pages"], p["decisions"]["confirmed"], p["decisions"]["false_positive"],
            p["decisions"]["intentional"], p["decisions"]["resolved"]] for p in s["rules"]]
    t = s["totals"]
    if s["rules"]:
        out.append(["Total", "", "", t["images"], t["confirmed"], t["needs_review"], "",
                    t["decisions"]["confirmed"], t["decisions"]["false_positive"], t["decisions"]["intentional"],
                    t["decisions"]["resolved"]])
    return out


def item_rows(s: Dict[str, Any]) -> List[List[Any]]:
    status = {"open": "Open", "in_progress": "In progress", "fixed_pending_check": "Fixed, pending check",
              "verified": "Verified", "wont_fix": "Won't fix"}
    return [[it["rule"], it["image"], VERDICT_TEXT[it["verdict"]], it["confidence"], it["pages"], it["example_page"],
             it["reason"] or it["evidence"].get("value") or "", DECISION_TEXT.get(it["decision"] or "", ""),
             status.get(it["status"], it["status"])] for it in s.get("items", [])]


def headline(s: Dict[str, Any]) -> str:
    t = s["totals"]
    if not t["images"]:
        return "No image problems in this check."
    return (f"{t['images']} image problem(s): {t['confirmed']} confirmed by QC, {t['needs_review']} need manual review "
            f"({t['needs_review_undecided']} not reviewed yet).")


def by_rule(items: Iterable[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for it in items:
        out[it["rule"]].append(it)
    return dict(out)
