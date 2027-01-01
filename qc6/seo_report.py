"""SEO-1d: the SEO report of one check, from stored data only (docs/implementation/SEO_1D_REPORTING_DESIGN.md).

The site figures are the per-page states the page screen shows (seo_status.rule_state / category_state), counted over
every page of the check: nothing is estimated, and a rule or page without evidence counts as NOT_TESTED, never PASS.

summary() is cached for a finished check in runs/<id>/seo_summary.json (the core) and seo_summary_detail.json (the
per-page states and every SEO problem, read only for the workbook and ?pages= / ?issues=). The key holds this module's VERSION, the check's
status, the identity of its own coverage.db (any write, e.g. a reprocessing, changes it) and a digest of the site's fix
rows (`inputs`): those rows are shared by the site's checks, and a later check or a remap rewrites their rule, severity,
title and texts, which the summary shows. A check that hasn't finished is never summarised.
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import tempfile
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from qc6 import seo_status as S
from qc6.domain.score_scope import scored
from qc6.settings import settings

VERSION = 3                                    # 2: keyed on the fix rows too; `inputs`. 3: each check's own titles (033)
FINISHED = ("completed", "failed", "cancelled")
NOT_FINISHED = ("queued", "running", "pausing", "paused", "cancelling")
TOP_ISSUES = 20
EXAMPLES = 3
SEV_RANK = {s: i for i, s in enumerate(S.SEVERITIES)}


class NotFinished(Exception):
    """The check is still queued or running: there is no report yet."""


def db_path(run_id: int) -> str:
    return os.path.join(settings.data_dir, "runs", str(run_id), "coverage.db")


DETAIL = ("pages", "issues")         # only the workbook (and ?pages= / ?issues=) reads these: ~99 % of the size at 10K


def cache_path(run_id: int, detail: bool = False) -> str:
    """The cached summary of a finished check: the core (seo_summary.json, tens of KB) and, separately, its DETAIL
    (seo_summary_detail.json, MB at 10K pages), so the screen, the PDFs, history and comparison never parse the detail."""
    return os.path.join(settings.data_dir, "runs", str(run_id), "seo_summary_detail.json" if detail else "seo_summary.json")


# ------------------------------------------------------------------ bulk reads of the check's crawl file

def _bare_host(u: str) -> str:
    h = (urllib.parse.urlsplit(u).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def read_local_bulk(path: str) -> Dict[str, Any]:
    """Per page, just what rule_state / _not_applicable read (facts, scan, content type, elements' alternates), plus the
    relationship counts. Read-only; tables that don't exist give empty results."""
    from qc6.seo_relations import media_alternates
    from qc6.sqlite_ro import ro_uri
    out: Dict[str, Any] = {"facts": {}, "scan": {}, "ctype": {}, "elements": {}, "ext_versions": {}, "relations": {},
                           "hreflang": {"pages": 0, "annotations": 0, "mismatched": 0, "not_tested": 0}}
    if not path or not os.path.exists(path):
        return out
    c = sqlite3.connect(ro_uri(path), uri=True, timeout=5)
    try:
        have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "on_page_seo_pages" in have:
            cols = {r[1] for r in c.execute("PRAGMA table_info(on_page_seo_pages)")}
            want = [k for k in ("canonical_href", "hreflang_count", "final_url") if k in cols]
            for row in c.execute(f"SELECT source_page_url, {', '.join(want) or 'NULL'} FROM on_page_seo_pages"):
                out["facts"].setdefault(row[0], dict(zip(want, row[1:])) or {"_": 1})
        if "on_page_source_pages" in have:
            for u, ct in c.execute("SELECT source_page_url, content_type FROM on_page_source_pages"):
                out["ctype"].setdefault(u, ct)
        if "qc_page_checks" in have:
            for u, p, n, can, im, nd in c.execute(
                    "SELECT page_url, rel_prev, rel_next, canonical, images, images_no_dimensions FROM qc_page_checks"):
                out["scan"].setdefault(u, {"rel_prev": p, "rel_next": n, "canonical": can, "images": im,
                                           "images_no_dimensions": nd})
        if "qc_seo_elements" in have:
            for u, d in c.execute("SELECT page_url, data FROM qc_seo_elements"):
                if d is None:
                    out["elements"][u] = "failed"
                    continue
                el = json.loads(d)
                v = str(el.get("v", "?"))
                out["ext_versions"][v] = out["ext_versions"].get(v, 0) + 1
                out["elements"][u] = ({"alternates": media_alternates(el)} if "alternates" in el else {})
        if "qc_seo_relations" in have:
            for kind, verdict, n in c.execute("SELECT kind, verdict, count(*) FROM qc_seo_relations GROUP BY kind, verdict"):
                out["relations"].setdefault(kind, {})[verdict] = n
            for (d,) in c.execute("SELECT data FROM qc_seo_relations WHERE kind = 'hreflang'"):
                x = json.loads(d or "{}")
                h = out["hreflang"]
                h["pages"] += 1
                h["annotations"] += int(x.get("total") or 0)
                h["mismatched"] += int(x.get("mismatches") or 0)
                h["not_tested"] += int(x.get("not_tested") or 0)
    except sqlite3.Error:
        pass
    finally:
        c.close()
    return out


# ------------------------------------------------------------------ the summary (pure: tested without a database)

# The summary is counted in a worker thread of the API process: at 10K pages about 1.4 million rule states of pure Python
# (seconds), holding the interpreter lock. A thread serving another request that reads SQLite gives the lock up on every
# row and then waits up to the 5 ms switch interval to get it back, so its few-ms read took over a second while a summary
# was counted (measured at 10K pages: the Page SEO read went from 24 ms to 1.3 s). Every YIELD_EVERY_S of counting the
# build sleeps YIELD_S, which hands the lock to whichever thread is waiting.
YIELD_EVERY_S = 0.005
YIELD_S = 0.0005


def build(run: Dict[str, Any], pages: List[Dict[str, Any]], findings: List[Dict[str, Any]], capped: Iterable[str],
          issues: List[Dict[str, Any]], record: Optional[Dict[str, Any]], local: Dict[str, Any]) -> Dict[str, Any]:
    """run: the runs row; pages: url, http_status, crawlability, indexability_reason; findings: page_url, rule,
    fix_subject, severity, subject; capped: effective rules whose pages aren't all listed; issues: fixes found in the
    check (one row per fix); record: seo_status._read_record_bulk(...); local: read_local_bulk(...)."""
    from qc6.workers.analysis import page_outcome
    capped = set(capped)
    worst: Dict[str, Dict[str, str]] = {}
    shared_subjects = set()
    for f in findings:
        r = S.effective_rule(f["rule"], f.get("fix_subject") or "")
        if r not in S.CATEGORY_OF:
            continue
        cur = worst.setdefault(f["page_url"], {})
        if r not in cur or SEV_RANK[f["severity"]] < SEV_RANK[cur[r]]:
            cur[r] = f["severity"]
        if r == "CANONICAL_SHARED":
            shared_subjects.add(f.get("subject") or "")
    listed_of: Dict[str, set] = {}
    if record is not None:
        for rule, urls in record["listed_by_rule"].items():
            for u in urls:
                listed_of.setdefault(u, set()).add(rule)
    rule_counts = {rule: dict.fromkeys(S.STATES, 0) for c in S.CATEGORIES for rule in c.rules}
    cat_counts = {c.key: dict.fromkeys(S.STATES, 0) for c in S.CATEGORIES}
    reasons: Dict[str, Dict[str, int]] = {}
    page_rows: List[List[Any]] = []
    outcomes: Dict[str, int] = {}
    canon = {"none": 0, "self": 0, "same_host": 0, "other_host": 0}
    next_yield = time.perf_counter() + YIELD_EVERY_S
    for p in pages:
        if time.perf_counter() >= next_yield:
            time.sleep(YIELD_S)
            next_yield = time.perf_counter() + YIELD_EVERY_S
        u = p["url"]
        oc = page_outcome(p["http_status"], p["crawlability"], p["indexability_reason"])
        outcomes[oc or "inspected"] = outcomes.get(oc or "inspected", 0) + 1
        facts = local["facts"].get(u) or {}
        loc = {"facts": facts, "scan": local["scan"].get(u), "content_type": local["ctype"].get(u),
               "elements": local["elements"].get(u)}
        rec = None if record is None else {**record, "listed": listed_of.get(u, set()), "outcome": record["outcomes"].get(u)}
        found = worst.get(u, {})
        inconclusive = any(r in S.LINK_INCONCLUSIVE for r in found)
        states = []
        for cat in S.CATEGORIES:
            rows = []
            for rule in cat.rules:
                sev = found.get(rule)
                st, why = S.rule_state(rule, u, {"severity": sev} if sev else None, rec, loc, oc, capped, inconclusive)
                rule_counts[rule][st] += 1
                if st == S.NOT_TESTED and why:
                    reasons.setdefault(rule, {})[why] = reasons.setdefault(rule, {}).get(why, 0) + 1
                rows.append({"rule": rule, "state": st})
            cs = S.category_state(rows)
            cat_counts[cat.key][cs] += 1
            states.append(cs)
        page_rows.append([u, p["http_status"], *states])
        if facts and "canonical_href" in facts:
            t = (facts.get("canonical_href") or "").strip()
            if not t:
                canon["none"] += 1
            elif t.rstrip("/") == u.rstrip("/") or t.rstrip("/") == str(facts.get("final_url") or "").rstrip("/"):
                canon["self"] += 1
            elif _bare_host(t) == _bare_host(u):
                canon["same_host"] += 1
            else:
                canon["other_host"] += 1
    seo_issues = [i for i in issues if S.effective_rule(i["rule"], i.get("subject") or "") in S.CATEGORY_OF]
    seo_issues.sort(key=lambda i: (SEV_RANK.get(i["severity"], 9), -int(i["pages"] or 0), i["fix_id"]))
    every = []
    for i in seo_issues:
        rule = S.effective_rule(i["rule"], i.get("subject") or "")
        adv = S._advice(rule, {"texts": S._json(i.get("texts"))})
        every.append({"fix_id": i["fix_id"], "rule": rule, "title": i["title"], "severity": i["severity"],
                    "category": S.CATEGORY_OF[rule], "pages": int(i["pages"] or 0), "pages_counted": i.get("pages_counted"),
                    "scored": scored(rule), "recommendation": adv["recommendation"], "why": adv["why"],
                    "examples": [{"page_url": e, "detail": str(d or "")[:300]}
                                 for e, d in zip(i.get("example_pages") or [], i.get("example_details") or [])][:EXAMPLES]})
    top = every[:TOP_ISSUES]
    recs: List[Dict[str, Any]] = []
    for t in top:                                     # the fixes' own texts, worst first; never new text
        if t["recommendation"] and all(t["recommendation"] != r["text"] for r in recs):
            recs.append({"fix_id": t["fix_id"], "severity": t["severity"], "text": t["recommendation"], "why": t["why"]})
    rel = local["relations"]
    opts = run.get("options") or {}
    if isinstance(opts, str):
        opts = json.loads(opts or "{}")
    rsum = run.get("summary") or {}
    if isinstance(rsum, str):
        rsum = json.loads(rsum or "{}")
    totals = dict.fromkeys(S.STATES, 0)
    for c in cat_counts.values():
        for k, v in c.items():
            totals[k] += v
    return {
        "version": VERSION,
        "check": {"id": run["id"], "kind": run["kind"], "status": run["status"], "created_at": _iso(run.get("created_at")),
                  "started_at": _iso(run.get("started_at")), "finished_at": _iso(run.get("finished_at")),
                  "spot": bool(opts.get("spot")), "score": rsum.get("score"),
                  "finished": run["status"] == "completed",
                  "record": None if record is None else {"whole": bool(record.get("whole")), "spot": bool(record.get("spot")),
                                                         "cut": record.get("cut") or "", "relations": int(record.get("relations") or 0),
                                                         "checker_errors": sorted(record.get("checker_errors") or {})}},
        "coverage": {"pages": len(pages), "recorded": record is not None,
                     "pages_with_answer": outcomes.get("inspected", 0),
                     "pages_extracted": sum(local["ext_versions"].values()),
                     "extraction_failed": sum(1 for v in local["elements"].values() if v == "failed"),
                     "extraction_versions": local["ext_versions"],
                     "outcomes": dict(sorted(outcomes.items(), key=lambda kv: -kv[1]))},
        "totals": totals,
        "categories": [{"key": c.key, "label": c.label, "counts": cat_counts[c.key],
                        "rules": [{"rule": r, "counts": rule_counts[r], "scored": scored(r),
                                   "not_tested_reasons": reasons.get(r, {})} for r in c.rules]} for c in S.CATEGORIES],
        "canonical": {"pages": canon, "relations": rel.get("canonical", {}),
                      "loop_pages": rule_counts["CANONICAL_LOOP"][S.FAIL] + rule_counts["CANONICAL_LOOP"][S.WARNING],
                      "shared_groups": len(shared_subjects)},
        "mobile": rel.get("mobile", {}),
        "hreflang": {**local["hreflang"], "verdicts": rel.get("hreflang", {})},
        "top_issues": top,
        "issues": [{k: v for k, v in t.items() if k != "examples"} for t in every],
        "issue_count": len(seo_issues),
        "recommendations": recs[:5],
        "pages": page_rows,
    }


def _iso(v: Any) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat()
    return str(v)


# ------------------------------------------------------------------ gather (async) + file cache

async def _gather_pg(pool, run_id: int) -> Tuple[Any, ...]:
    from qc6 import repo
    pages = await repo.list_pages_for_seo_report(pool, run_id)
    findings = await repo.list_findings_for_seo_report(pool, run_id)
    capped = {S.effective_rule(r["rule"], r["subject"]) for r in await repo.list_fix_counts_capped_for_page_seo(pool, run_id)}
    issues = await repo.list_issues_for_seo_report(pool, run_id, EXAMPLES)
    return [dict(r) for r in pages], [dict(r) for r in findings], capped, [dict(r) for r in issues]


def _read_one(path: str, key: List[Any]) -> Optional[Dict[str, Any]]:
    try:
        with open(path, encoding="utf-8") as fh:
            blob = json.load(fh)
    except (OSError, ValueError):
        return None
    return blob.get("summary") if blob.get("key") == key else None


def _read_cache(run_id: int, key: List[Any], detail: bool = False) -> Optional[Dict[str, Any]]:
    core = _read_one(cache_path(run_id), key)
    if core is None or not detail:
        return core
    more = _read_one(cache_path(run_id, detail=True), key)      # same key, or it's from another computation: recompute
    return None if more is None else {**core, **more}


def _write_one(path: str, key: List[Any], part: Dict[str, Any]) -> None:
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".seo_summary.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"key": key, "summary": part}, fh, default=str)
        os.replace(tmp, path)                          # atomic: a reader sees the old file or the new one
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _write_cache(run_id: int, key: List[Any], summary: Dict[str, Any]) -> None:
    if not os.path.isdir(os.path.dirname(cache_path(run_id))):
        return
    _write_one(cache_path(run_id, detail=True), key, {k: summary[k] for k in DETAIL})   # detail first: a core hit
    _write_one(cache_path(run_id), key, {k: v for k, v in summary.items() if k not in DETAIL})   # implies both


_locks: Dict[int, asyncio.Lock] = {}


async def summary(pool, run: Dict[str, Any], detail: bool = False) -> Dict[str, Any]:
    """The SEO summary of a finished check (cached), or NotFinished. Without `detail`, the DETAIL keys are left out
    (and their cached file isn't read)."""
    from qc6.report_cache import file_identity
    if run["status"] not in FINISHED:
        raise NotFinished(run["status"])
    from qc6 import repo
    rid = int(run["id"])
    path = db_path(rid)
    inputs = await repo.fixes_digest_for_seo_report(pool, run["site_id"], rid)   # fix rows change after a check
    ident = file_identity([path])
    key = [VERSION, rid, run["status"], inputs, [list(x) for x in ident] if ident else None]
    if ident is not None:
        hit = await asyncio.to_thread(_read_cache, rid, key, detail)
        if hit is not None:
            return hit
    lock = _locks.setdefault(rid, asyncio.Lock())     # one computation per check at a time in this process
    async with lock:
        if ident is not None:
            hit = await asyncio.to_thread(_read_cache, rid, key, detail)
            if hit is not None:
                return hit
        pages, findings, capped, issues = await _gather_pg(pool, rid)

        def work() -> Dict[str, Any]:
            record = S._read_record_bulk(path, S.SEO_RULES)
            return {**build(run, pages, findings, capped, issues, record, read_local_bulk(path)), "inputs": inputs}
        out = await asyncio.to_thread(work)
        if ident is not None and file_identity([path]) == ident:
            await asyncio.to_thread(_write_cache, rid, key, out)
    return out if detail else {k: v for k, v in out.items() if k not in DETAIL}


def compare(a: Dict[str, Any], b: Dict[str, Any]) -> Dict[str, Any]:
    """Two summaries (a older, b newer): per element and per rule, the pages in each state in each check and the change.
    A rule the older check didn't judge reads NOT_TESTED there (rule_newer), so no PASS is invented for it."""
    def by_rule(s):
        return {r["rule"]: r["counts"] for c in s["categories"] for r in c["rules"]}
    ra, rb = by_rule(a), by_rule(b)
    ca = {c["key"]: c["counts"] for c in a["categories"]}
    rules = []
    for c in b["categories"]:
        for r in c["rules"]:
            x, y = ra.get(r["rule"]), rb[r["rule"]]
            bad_a = None if x is None else x[S.FAIL] + x[S.WARNING]
            bad_b = y[S.FAIL] + y[S.WARNING]
            rules.append({"rule": r["rule"], "category": c["key"], "scored": r["scored"], "a": x, "b": y,
                          "problem_pages_a": bad_a, "problem_pages_b": bad_b,
                          "change": None if bad_a is None else bad_b - bad_a})
    return {"a": a["check"], "b": b["check"],
            "categories": [{"key": c["key"], "label": c["label"], "a": ca.get(c["key"]), "b": c["counts"]} for c in b["categories"]],
            "totals": {"a": a["totals"], "b": b["totals"]},
            "rules": sorted(rules, key=lambda r: (-(abs(r["change"]) if r["change"] is not None else 0), r["rule"]))}


# ------------------------------------------------------------------ Phase 3.2: what the SEO PDFs add to the summary

def by_rule(summ: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The check's SEO problems grouped by rule, worst first: the problems' count, the DISTINCT pages whose state for
    the rule is Fail or Warning (the page screen's own states, counted in `categories`), and the first problem's title,
    advice and examples. Every rule with a problem has a group; nothing is cut. Uses `issues` (the detail summary) when
    present, else the top problems only."""
    counts = {r["rule"]: r["counts"] for c in summ["categories"] for r in c["rules"]}
    label = {c["key"]: c["label"] for c in summ["categories"]}
    ex = {t["fix_id"]: t.get("examples") or [] for t in summ.get("top_issues") or []}
    groups: Dict[str, Dict[str, Any]] = {}
    for t in summ.get("issues") or summ.get("top_issues") or []:       # already worst first, widest first
        g = groups.get(t["rule"])
        if g is None:
            c = counts.get(t["rule"])
            pages = (c[S.FAIL] + c[S.WARNING]) if c else int(t["pages"] or 0)
            g = groups[t["rule"]] = {"rule": t["rule"], "severity": t["severity"], "category": label.get(t["category"], t["category"]),
                                     "scored": t["scored"], "problems": 0, "pages": pages, "title": t["title"],
                                     "recommendation": t["recommendation"], "why": t["why"], "fix_id": t["fix_id"],
                                     "examples": ex.get(t["fix_id"], [])}
        g["problems"] += 1
    return sorted(groups.values(), key=lambda g: (SEV_RANK.get(g["severity"], 9), -g["pages"], -g["problems"], g["rule"]))


async def report_extra(pool, run: Dict[str, Any], summ: Dict[str, Any], technical: bool = True) -> Dict[str, Any]:
    """Stored data the SEO PDFs show next to the summary (Phase 3.2), read for the check itself: its score snapshot
    (formula, areas, weights), indexability, examples for the rule groups beyond the top problems, and every problem of
    the check that isn't an SEO element problem (security, HTTPS, performance, ...), grouped by rule. The executive
    report (technical=False) shows none of the last three, so they aren't read for it. The summary JSON and its cache
    are unchanged."""
    from qc6 import indexability, report
    from qc6.domain import score as SC
    rid = int(run["id"])
    snap = await pool.fetchrow("""SELECT score, formula, dimensions, explain FROM score_snapshots WHERE run_id = $1
                                  ORDER BY id DESC LIMIT 1""", rid)
    score = None
    if snap and snap["score"] is not None:
        ex = (snap["explain"] or {}).get("dimensions") or {}
        weights = {k: v.get("weight") for k, v in ex.items()} or (dict(SC.WEIGHTS) if snap["formula"] == SC.FORMULA else {})
        score = {"score": snap["score"], "formula": snap["formula"], "dimensions": snap["dimensions"] or {}, "weights": weights}
    has_pages = bool(await pool.fetchval("SELECT EXISTS (SELECT 1 FROM pages WHERE run_id = $1)", rid))
    groups = by_rule(summ)
    # distinct URLs per rule, from the check's findings (a problem can list a URL the check knows of but didn't crawl,
    # which the page states can't show): the same basis as the summary report's rule groups
    items = summ.get("issues") or []
    urls: Dict[str, int] = {}
    if items:
        rows = await pool.fetch("""SELECT m.rule, count(DISTINCT fd.page_url) AS urls
                                   FROM unnest($2::bigint[], $3::text[]) AS m(fix_id, rule)
                                   JOIN findings fd ON fd.run_id = $1 AND fd.fix_id = m.fix_id GROUP BY m.rule""",
                                rid, [t["fix_id"] for t in items], [t["rule"] for t in items])
        urls = {r["rule"]: int(r["urls"]) for r in rows}
        for g in groups:
            g["pages"] = urls.get(g["rule"], 0)
        groups.sort(key=lambda g: (SEV_RANK.get(g["severity"], 9), -g["pages"], -g["problems"], g["rule"]))
    from qc6 import image_review                                    # Image QC: confirmed and needs review apart
    image_qc = await image_review.summary(pool, int(run["site_id"]), rid, items=technical)
    if not technical:
        return {"score": score, "indexability": None, "examples": {}, "groups": groups, "other": None, "urls": bool(urls),
                "image_qc": image_qc}
    need = [g["fix_id"] for g in groups if not g["examples"]]
    rows = await pool.fetch("""SELECT fix_id, page_url, detail FROM (
                                   SELECT fix_id, page_url, coalesce(evidence->>'detail', evidence->>'explanation', '') AS detail,
                                          row_number() OVER (PARTITION BY fix_id ORDER BY page_url) AS k
                                   FROM findings WHERE run_id = $1 AND fix_id = ANY($2::bigint[])) x
                               WHERE k <= $3 ORDER BY fix_id, page_url""", rid, need, EXAMPLES) if need else []
    examples: Dict[int, List[Dict[str, Any]]] = {}
    for r in rows:
        examples.setdefault(r["fix_id"], []).append({"page_url": r["page_url"], "detail": str(r["detail"] or "")[:300]})
    seo_ids = [t["fix_id"] for t in summ.get("issues") or summ.get("top_issues") or []]
    other = (await report.check_problems(pool, rid, exclude=seo_ids, examples=EXAMPLES)) \
        if has_pages and summ.get("issues") is not None else None          # only with every SEO problem known
    return {"score": score, "indexability": (await indexability.summary(pool, rid)) if has_pages else None,
            "examples": examples, "groups": groups, "other": other, "urls": bool(urls), "image_qc": image_qc}
