"""Bring QC V5 audits into V6 (blueprint §15.1, U2 design): V5 runs become V6 checks, V5 issues become V6 fixes.

    python -m qc6.import_v5 list      path/to/qc_v5/audit_cache.db
    python -m qc6.import_v5 inventory path/to/qc_v5/audit_cache.db
    python -m qc6.import_v5 import    path/to/qc_v5/audit_cache.db --site 1 [--job onpage_64a55489fab9 ...] [--v5-data path/to/qc_v5/data/onpage]

V5 and V6 crawl with the same engine and write the same SQLite tables. Each imported audit is first copied into the
new check's own working file (data/runs/<check>/coverage.db, the file every QC6 screen and report rebuild reads), and
then goes through exactly the import path a V6 page check uses: same fix grouping, same plain-language texts, same
score. Jobs are imported oldest first, so the fix lifecycle (found -> confirmed fixed -> back again) builds up as it
would have in V6. After the audits, the decisions people made in QC5 (issue statuses and notes, remediation reviews)
are laid on top, never over a decision made in QC6 (see apply_decisions).

What is different, and said on the check: V5 kept no page HTML, so pages are grouped into page types by URL pattern
instead of by layout; links and images are copied into the explorer as they were. QC5's own score is kept next to
QC6's, never converted. A job that was already imported is skipped (re-running is safe). The V5 database is only
read (checksums before and after are in the check's import report).

`list` and `inventory` read the file only and need no PostgreSQL. Audits from QC5 versions before e4a3212 (no issues
table) are listed, and refused by `import`: their issues exist only in each audit's 12_issues.csv (U2 decision U2-3).
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from qc6.sqlite_ro import ro_uri
from qc6 import v5_source as V
from qc6.domain import templates as T
from qc6.settings import settings


def list_jobs(db: str) -> List[Dict[str, Any]]:
    return V.list_jobs(db)


def url_fingerprints(db: str, job: str) -> Dict[str, int]:
    """Without HTML, a page's 'layout' is its URL pattern: same pattern -> same fingerprint, others far apart."""
    c = sqlite3.connect(ro_uri(db), uri=True)
    try:
        urls = [r[0] for r in c.execute("SELECT source_page_url FROM on_page_source_pages WHERE job_id = ?", (job,))]
    finally:
        c.close()
    out = {}
    for u in urls:
        pat = T.path_pattern(urllib.parse.urlsplit(u).path or "/")
        out[u] = int.from_bytes(hashlib.blake2b(pat.encode(), digest_size=8).digest(), "big")
    return out


def _ts(v: Optional[str]) -> Optional[datetime]:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _v5_result(v5_data: Optional[str], job: str) -> Dict[str, Any]:
    if not v5_data:
        return {}
    out: Dict[str, Any] = {}
    for name in ("result.json", "config.json"):
        p = os.path.join(v5_data, job, name)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                out[name] = json.load(f)
    return out


def working_db(run_id: int) -> str:
    return os.path.join(settings.data_dir, "runs", str(int(run_id)), "coverage.db")


def _job_counters(db: str, job: str) -> Dict[str, Any]:
    c = sqlite3.connect(ro_uri(db), uri=True)
    c.row_factory = sqlite3.Row
    try:
        r = c.execute("SELECT * FROM on_page_audit_jobs WHERE job_id = ?", (job,)).fetchone()
    finally:
        c.close()
    return {k: r[k] for k in r.keys() if isinstance(r[k], (int, float)) and not isinstance(r[k], bool)} if r else {}


def _progress(db: str, job: str) -> Dict[str, Any]:
    from qc6.workers.coverage import crawl_progress
    c = sqlite3.connect(ro_uri(db), uri=True)
    try:
        f = crawl_progress(c, job)
    finally:
        c.close()
    f.pop("_ms", None)
    return {**f, "stage": "done"}


NO_ISSUES = ("this audit was written by a QC5 version before e4a3212, which kept no issues table; its issues exist only "
             "in the audit's 12_issues.csv (not imported: decision U2-3 pending)")


async def import_job(pool, db: str, job: Dict[str, Any], site: Dict[str, Any], v5_data: Optional[str] = None) -> Dict[str, Any]:
    from qc6 import facts
    from qc6.workers.coverage import import_coverage
    done = await pool.fetchval("SELECT id FROM runs WHERE site_id = $1 AND options->>'v5_job' = $2", site["id"], job["job_id"])
    if done:
        return {"job": job["job_id"], "skipped": f"already imported as check #{done}"}
    if job.get("issues") is None:
        return {"job": job["job_id"], "refused": NO_ISSUES}
    extra = _v5_result(v5_data, job["job_id"])
    trust = (extra.get("result.json") or {}).get("final_qc_status")
    opts = {"v5_job": job["job_id"], "v5_name": job["name"], "imported_from": "QC V5",
            "v5_preset": (extra.get("config.json") or {}).get("preset"), "template_basis": "url_pattern"}
    started, finished = _ts(job["created_at"]), _ts(job["updated_at"]) or _ts(job["created_at"])
    run_id = await pool.fetchval(
        """INSERT INTO runs (site_id, kind, status, options, started_at, created_at) VALUES ($1, 'coverage', 'running', $2, $3, $3)
           RETURNING id""", site["id"], opts, started or datetime.now(timezone.utc))
    wdb, rjob = working_db(run_id), f"RUN{run_id}"
    try:
        before = await asyncio.to_thread(V.fingerprint, db)
        copied = await asyncio.to_thread(V.build_working_copy, db, job["job_id"], wdb, rjob)
        progress = await asyncio.to_thread(_progress, wdb, rjob)
        await pool.execute("UPDATE runs SET progress = $2 WHERE id = $1", run_id, progress)
        stats = {"source_pages_pending": job["source_pages_pending"] or 0,
                 "url_relationships_persisted": job["url_relationships_persisted"]}
        fact_counts = await asyncio.to_thread(facts.export, wdb, rjob, run_id)   # links first: the link analysis reads them
        summary = await import_coverage(pool, run_id, site, wdb, rjob, url_fingerprints(wdb, rjob), stats,
                                        {"final_qc_status": trust})
        after = await asyncio.to_thread(V.fingerprint, db)
        if after != before:
            raise V.SourceError("the QC5 file changed while it was being imported")
        summary["facts"] = fact_counts
        summary.update({"imported_from": "QC V5", "v5_job": job["job_id"], "template_basis": "url_pattern",
                        "trust_gate": trust or "NOT VERIFIED (V5 result.json not given)",
                        "v5_score": await asyncio.to_thread(V.read_score, db, job["job_id"]),
                        "v5_counters": await asyncio.to_thread(_job_counters, wdb, rjob),
                        "import_report": {"source": os.path.abspath(db), "source_sha256": before, "tables": copied,
                                          "issues_v5": job["issues"]}})
        await pool.execute("UPDATE runs SET status = 'completed', summary = $2, finished_at = $3 WHERE id = $1",
                           run_id, summary, finished or datetime.now(timezone.utc))
    except Exception as e:
        await pool.execute("UPDATE runs SET status = 'failed', error = $2, finished_at = now() WHERE id = $1",
                           run_id, f"V5 import failed: {type(e).__name__}: {e}"[:500])
        shutil.rmtree(os.path.dirname(wdb), ignore_errors=True)        # no half-made working files
        raise
    return {"job": job["job_id"], "run_id": run_id, "pages": summary.get("pages"), "fixes": summary.get("fixes_new"),
            "issues_v5": summary.get("issues_v5"), "trust_gate": summary["trust_gate"],
            "v5_score": (summary.get("v5_score") or {}).get("score"), "score": summary.get("score")}


# ---- decisions made in QC5 (issue statuses + notes, remediation reviews) -> QC6 fix history --------------------------
#
# QC5 status -> QC6 status. OPEN is QC5's default and VERIFIED is set by QC5's own audits (an issue not seen again);
# QC6 has just rebuilt that lifecycle from the same audits, and in QC6 only a check can verify a fix, so neither moves a
# fix: a QC5 VERIFIED that QC6 didn't confirm is kept as a note. IN_PROGRESS, RESOLVED (someone said it's fixed) and
# DISMISSED are decisions people made, carried over as such.
STATUS_TO = {"IN_PROGRESS": "in_progress", "RESOLVED": "fixed_pending_check", "DISMISSED": "wont_fix"}
REMEDIATION_TO = {"IN_PROGRESS": "in_progress", "RESOLVED": "fixed_pending_check", "DISMISSED": "wont_fix"}
UNMATCHED_KEPT = 200
# Notes QC5 writes itself when its lifecycle moves a status (qcv5 issue_store.apply_lifecycle): not a person's note.
AUTO_NOTES = ("Regression: detected again in ", "Not detected in ")


def _import_key(*parts: Any) -> str:
    return hashlib.sha256("|".join("" if p is None else str(p) for p in parts).encode()).hexdigest()[:32]


async def _resolve_fix(conn, fix_id: Optional[int]) -> Optional[Dict[str, Any]]:
    """The fix, or the one that replaced it when it was superseded (followed up to 3 times)."""
    for _ in range(4):
        if fix_id is None:
            return None
        f = await conn.fetchrow("SELECT id, status, superseded_by, scope, pages_affected FROM fixes WHERE id = $1", fix_id)
        if f is None:
            return None
        if f["status"] != "superseded":
            return dict(f)
        fix_id = f["superseded_by"]
    return None


async def _decide(conn, fix: Dict[str, Any], target: Optional[str], when: Optional[datetime], run_id: Optional[int],
                  ikey: str, detail: Dict[str, Any], text: str) -> str:
    """One QC5 decision on one fix, in the caller's transaction (site lock held). Returns what happened."""
    from qc6.domain import fixes as fx
    if await conn.fetchval("SELECT 1 FROM fix_events WHERE fix_id = $1 AND detail->>'v5_import_key' = $2", fix["id"], ikey):
        return "already_imported"
    detail = {**detail, "imported_from": "QC V5", "v5_import_key": ikey}
    at = when or datetime.now(timezone.utc)
    why = None
    if target is None:
        why = "no_status_change"
    elif fix["status"] == target:
        why = "same_status"
    elif await conn.fetchval("SELECT 1 FROM fix_events WHERE fix_id = $1 AND actor_id IS NOT NULL", fix["id"]):
        why = "decided_in_qc6"                     # a person already worked on it in QC6: theirs stands
    elif fix.get("scope") == "template" and (fix.get("pages_affected") or 0) > 1:
        why = "fix_covers_more_pages"              # QC5 decided for one page; this fix is a page type of several
    elif not fx.can_move(fix["status"], target):
        why = f"not_allowed_from_{fix['status']}"
    elif target == "fixed_pending_check" and when is not None and await conn.fetchval(
            """SELECT 1 FROM findings fd JOIN runs r ON r.id = fd.run_id
                WHERE fd.fix_id = $1 AND r.status = 'completed' AND r.finished_at > $2 LIMIT 1""", fix["id"], when):
        why = "seen_after_decision"                # QC5 said fixed, a later check still found it
    if why is None:
        await conn.execute("UPDATE fixes SET status = $2, regressed = false, updated_at = now() WHERE id = $1", fix["id"], target)
        await conn.execute("INSERT INTO fix_events (fix_id, kind, actor_id, run_id, detail, created_at) VALUES ($1,'status',NULL,$2,$3,$4)",
                           fix["id"], run_id, {**detail, "from": fix["status"], "to": target}, at)
        if text:
            await conn.execute("INSERT INTO fix_events (fix_id, kind, actor_id, run_id, detail, created_at) VALUES ($1,'comment',NULL,$2,$3,$4)",
                               fix["id"], run_id, {**detail, "v5_import_key": ikey + ":note", "text": text[:4000]}, at)
        fix["status"] = target
        return "applied"
    if text or why not in ("no_status_change", "same_status"):
        await conn.execute("INSERT INTO fix_events (fix_id, kind, actor_id, run_id, detail, created_at) VALUES ($1,'comment',NULL,$2,$3,$4)",
                           fix["id"], run_id, {**detail, "not_applied": why, "text": (text or "")[:4000]}, at)
        return "noted"
    return why


async def apply_decisions(pool, db: str, site: Dict[str, Any]) -> Dict[str, Any]:
    """QC5 issue statuses (with notes) and remediation reviews onto this site's fixes, after its audits are imported.

    A status row is matched through its issue: the issue in the audit QC5 last saw it in (or, if that audit wasn't
    imported, the newest imported audit that has it) is mapped exactly as the import mapped it, giving the fix key.
    A remediation (QC5 keeps them for classic Link Auditor jobs) is matched by its target URL to this site's fixes
    about that URL; its status is applied only when exactly one fix matches, otherwise it's a note on each.
    A status is never applied over a QC6 person's decision, never to verify, never when a later check still found the
    problem, and never to a page-type fix covering more than the one page QC5 decided about: those become notes.
    Re-running adds nothing (each event carries detail.v5_import_key)."""
    from qc6 import remap
    from qc6.domain import fixes as fx
    from qc6.domain import rules as R
    from qc6.workers.coverage import map_issue
    host = V.host_key(site["primary_host"])
    runs = await pool.fetch("""SELECT id, options->>'v5_job' AS job FROM runs WHERE site_id = $1 AND status = 'completed'
                                 AND options->>'imported_from' = 'QC V5' ORDER BY finished_at DESC, id DESC""", site["id"])
    by_job = {r["job"]: r["id"] for r in runs}
    out: Dict[str, Any] = {"statuses": {}, "remediations": {}, "unmatched": []}

    def count(group: str, what: str) -> None:
        out[group][what] = out[group].get(what, 0) + 1

    def unmatched(group: str, why: str, ref: Dict[str, Any]) -> None:
        count(group, "unmatched")
        if len(out["unmatched"]) < UNMATCHED_KEPT:
            out["unmatched"].append({"from": group, "why": why, **ref})

    statuses = await asyncio.to_thread(V.read_statuses, db)
    for st in statuses:
        if V.host_key(st.get("project_id") or "") != host:
            count("statuses", "other_project")
            continue
        status, note = (st.get("status") or "").upper(), (st.get("note") or "").strip()
        if note.startswith(AUTO_NOTES):
            note = ""                             # QC6 rebuilt that lifecycle from the same audits
        if status == "OPEN" and not note:
            count("statuses", "no_decision")
            continue
        ref = {"issue_key": st["issue_key"], "status": status, "page_url": st.get("page_url")}
        order = ([by_job[st["last_job_id"]]] if st.get("last_job_id") in by_job else []) + [r["id"] for r in runs]
        row = rid = None
        for cand in dict.fromkeys(order):
            if os.path.exists(working_db(cand)):
                row = await asyncio.to_thread(V.issue_row, working_db(cand), f"RUN{cand}", st["issue_key"])
                if row is not None:
                    rid = cand
                    break
        if row is None:
            unmatched("statuses", "issue_not_in_an_imported_audit", ref)
            continue
        tid = await pool.fetchval("SELECT template_id FROM pages WHERE run_id = $1 AND url = $2", rid, row["page_url"])
        it = map_issue(row, tid, site["primary_host"])
        if it is None:
            unmatched("statuses", "not_a_fix_in_qc6", ref)
            continue
        key = fx.fix_key(it.rule, R.RULES[it.rule].scope, it.template_id, it.subject,
                         urllib.parse.urlsplit(it.page_url).path or "/")
        text = f"QC5 note ({status}): {note}" if note else ""
        detail = {"v5_status": status, "v5_issue_key": st["issue_key"], "v5_updated_at": st.get("updated_at")}
        async with pool.acquire() as conn:
            async with conn.transaction():
                await remap.lock_site(conn, site["id"])
                fix = await _resolve_fix(conn, await conn.fetchval("SELECT id FROM fixes WHERE site_id = $1 AND fix_key = $2",
                                                                   site["id"], key))
                if fix is None:
                    unmatched("statuses", "no_fix_with_that_key", ref)
                    continue
                if status == "VERIFIED" and fix["status"] != "verified":
                    text = (f"QC5 marked this verified ({st.get('updated_at') or 'date unknown'}); QC6's checks haven't "
                            f"confirmed it yet, so it isn't verified here." + (f" Note: {note}" if note else ""))
                ikey = _import_key("status", st.get("project_id"), st["issue_key"], status, st.get("updated_at"), note)
                count("statuses", await _decide(conn, fix, STATUS_TO.get(status), _ts(st.get("updated_at")), rid, ikey,
                                                detail, text))

    rems = await asyncio.to_thread(V.read_remediations, db)
    for rm in rems:
        status, notes = (rm.get("status") or "").upper(), (rm.get("review_notes") or "").strip()
        if status == "OPEN" and not notes:
            count("remediations", "no_decision")
            continue
        try:
            srcs = json.loads(rm.get("source_urls") or "[]")
        except ValueError:
            srcs = []
        hosts = {V.host_key(rm.get("target_url") or "")} | {V.host_key(u) for u in srcs if isinstance(u, str)}
        if host not in hosts:
            count("remediations", "other_site")
            continue
        ref = {"remediation_id": rm.get("remediation_id"), "status": status, "target_url": rm.get("target_url")}
        variants = list(V.url_variants(rm.get("target_url") or ""))
        text = " ".join(x for x in (f"QC5 remediation ({rm.get('priority') or '?'}, {status}): {rm.get('title') or ''}".strip(),
                                    f"Review notes: {notes}" if notes else "") if x)
        detail = {"v5_remediation_id": rm.get("remediation_id"), "v5_status": status, "v5_priority": rm.get("priority"),
                  "v5_job": rm.get("job_id"), "v5_updated_at": rm.get("updated_at")}
        async with pool.acquire() as conn:
            async with conn.transaction():
                await remap.lock_site(conn, site["id"])
                ids = [r["id"] for r in await conn.fetch(
                    """SELECT id FROM fixes WHERE site_id = $1 AND status <> 'superseded'
                         AND (subject = ANY($2::text[]) OR split_part(subject, '|', 2) = ANY($2::text[])) ORDER BY id""",
                    site["id"], variants)]
                if not ids:
                    unmatched("remediations", "no_fix_about_that_url", ref)
                    continue
                target = REMEDIATION_TO.get(status) if len(ids) == 1 else None
                ikey = _import_key("remediation", rm.get("job_id"), rm.get("remediation_id"), status, rm.get("updated_at"), notes)
                for fid in ids:
                    fix = await _resolve_fix(conn, fid)
                    if fix is None:                    # removed meanwhile
                        unmatched("remediations", "fix_gone", ref)
                        continue
                    count("remediations", await _decide(conn, fix, target, _ts(rm.get("updated_at")), None, ikey,
                                                        detail, text))
    if runs:
        await pool.execute(                       # one entry per import run, so a re-run doesn't hide the first
            """UPDATE runs SET summary = summary || jsonb_build_object('v5_decisions',
                      CASE WHEN jsonb_typeof(summary->'v5_decisions') = 'array' THEN summary->'v5_decisions' ELSE '[]'::jsonb END
                      || jsonb_build_array($2::jsonb)) WHERE id = $1""", runs[0]["id"], out)
    return out


async def import_all(pool, db: str, site_id: int, jobs: Optional[List[str]] = None, v5_data: Optional[str] = None,
                     decisions: bool = True) -> List[Dict[str, Any]]:
    site = await pool.fetchrow("SELECT * FROM sites WHERE id = $1", site_id)
    if site is None:
        raise SystemExit(f"There is no site {site_id}. See the site numbers with: python -m qc6.admin list-sites")
    site = dict(site)
    picked = [j for j in list_jobs(db) if j["status"] == "COMPLETED" and (not jobs or j["job_id"] in jobs)]
    missing = set(jobs or []) - {j["job_id"] for j in picked}
    if missing:
        raise SystemExit(f"Not found or not completed in {db}: {', '.join(sorted(missing))}")
    out = []
    for j in picked:                      # oldest first, so the fix lifecycle builds up in order
        out.append(await import_job(pool, db, j, site, v5_data))
    if decisions:
        out.append({"decisions": await apply_decisions(pool, db, site)})
    return out


def _print_list(db: str) -> None:
    jobs = list_jobs(db)
    for j in jobs:
        issues = "       — issues" if j["issues"] is None else f"{j['issues']:>8,} issues"
        print(f"{j['job_id']:<24} {(j['status'] or ''):<10} {j['source_pages_total'] or 0:>8,} pages {issues}  "
              f"{(j['created_at'] or '')[:16]}  {j['name'] or ''}")
    if any(j["issues"] is None for j in jobs):
        print("\n— : no issues table in this file (QC5 before e4a3212). `import` refuses these audits; "
              "`inventory` shows the tables.")


def _print_inventory(db: str) -> None:
    inv = V.inventory(db)
    print(f"File:       {inv['file']}\nGeneration: {inv['generation']} ({inv['generation_text']})")
    print(f"Projects:   {', '.join(inv['projects']) or '(none recorded)'}\nTables:")
    for t, n in inv["tables"].items():
        print(f"  {t:<40} {n:>12,}")
    print(f"Audits:     {len(inv['jobs'])}")
    for st in sorted({j['status'] or '' for j in inv["jobs"]}):
        print(f"  {st or '(none)':<12} {sum(1 for j in inv['jobs'] if (j['status'] or '') == st):>6}")


async def _main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(prog="python -m qc6.import_v5", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list", help="show the audits in a V5 database (read-only)")
    ls.add_argument("db")
    iv = sub.add_parser("inventory", help="show the generation, tables, row counts and projects of a V5 database (read-only)")
    iv.add_argument("db")
    im = sub.add_parser("import", help="import completed V5 audits into a V6 site")
    im.add_argument("db")
    im.add_argument("--site", type=int, required=True)
    im.add_argument("--job", action="append", help="only this V5 job (repeatable); default: every completed job")
    im.add_argument("--v5-data", help="V5 data/onpage folder, to carry over each audit's trust gate and preset")
    im.add_argument("--no-decisions", action="store_true", help="don't carry over QC5 statuses, notes and remediation reviews")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "list":
            _print_list(a.db)
            return 0
        if a.cmd == "inventory":
            _print_inventory(a.db)
            return 0
        list_jobs(a.db)                       # a file that isn't a QC5 database stops here, before PostgreSQL
    except (V.SourceError, sqlite3.DatabaseError) as e:
        print(f"Can't read {a.db} as a QC5 database: {e}", file=sys.stderr)
        return 2
    from qc6.db.migrate import migrate
    from qc6.db.pool import close_pool, get_pool
    await migrate()
    pool = await get_pool()
    refused = 0
    try:
        for r in await import_all(pool, a.db, a.site, a.job, a.v5_data, decisions=not a.no_decisions):
            if "decisions" in r:
                d = r["decisions"]
                print(f"QC5 decisions: statuses {d['statuses'] or 'none'}; remediations {d['remediations'] or 'none'}")
            elif r.get("skipped"):
                print(f"{r['job']}: skipped, {r['skipped']}")
            elif r.get("refused"):
                refused += 1
                print(f"{r['job']}: NOT IMPORTED (unsupported QC5 version): {r['refused']}", file=sys.stderr)
            else:
                print(f"{r['job']}: check #{r['run_id']}, {r['pages']:,} pages, {r['issues_v5']:,} V5 issues -> "
                      f"{r['fixes']} new fixes, trust gate {r['trust_gate']}, QC5 score {r['v5_score']}, QC6 score {r['score']}")
    finally:
        await close_pool()
    if refused:
        print(f"{refused} audit(s) were refused and not imported.", file=sys.stderr)
        return 3                              # never reads as a successful import to a script
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main(sys.argv[1:])))
