"""WP-14: the QC V5 importer on databases written by the three QC5 schema generations.

The fixtures (tests/fixtures/v5/*.sql) were produced by QC5 itself (tests/fixtures/v5/regenerate.py): QC5 63af5a0 (G-A),
753f100 (G-B) and 4b28bad (G-C: two audits, issue statuses and remediation reviews set through QC5's own functions),
auditing a three-page synthetic site. No real data.
"""
import asyncio
import io
import os
import sqlite3
from contextlib import redirect_stderr, redirect_stdout

import pytest

from qc6 import v5_source as V          # reads no settings: test modules set QC6_* before settings are read

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "v5")


def load(tmp_path, name: str, sql: str = "", wal: bool = False) -> str:
    db = str(tmp_path / f"{name}_audit_cache.db")
    c = sqlite3.connect(db)
    with open(os.path.join(FIX, f"{name}.sql"), encoding="utf-8") as f:
        c.executescript(f.read())
    if sql:
        c.executescript(sql)
    if wal:
        c.execute("PRAGMA journal_mode=WAL")
    c.commit()
    c.close()
    return db


def _data(monkeypatch, tmp_path):
    from qc6.settings import settings
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))


def side_files(db: str):
    return sorted(p for p in os.listdir(os.path.dirname(db)) if p.startswith(os.path.basename(db)) and p != os.path.basename(db))


def cli(*argv):
    from qc6.import_v5 import _main
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = asyncio.run(_main(list(argv)))
    return code, out.getvalue(), err.getvalue()


# ---- read-only: list / inventory (no PostgreSQL) --------------------------------------------------------------------

@pytest.mark.parametrize("name,gen,issues", [("ga", "G-A", [None]), ("gb", "G-B", [None]), ("gc", "G-C", [30, 29])])
def test_list_and_inventory_read_every_generation(tmp_path, name, gen, issues):
    db = load(tmp_path, name, wal=True)                 # WAL mode, as QC5 leaves its database
    before, files = V.fingerprint(db), side_files(db)
    jobs = V.list_jobs(db)
    assert [j["issues"] for j in jobs] == issues and all(j["status"] == "COMPLETED" for j in jobs)
    inv = V.inventory(db)
    assert inv["generation"] == gen and inv["tables"]["on_page_audit_jobs"] == len(issues)
    assert inv["projects"] == (["127.0.0.1", "other.example"] if name == "gc" else [])
    code, out, _ = cli("list", db)
    assert code == 0 and len([ln for ln in out.splitlines() if ln.startswith("onpage_")]) == len(issues)
    assert ("— issues" in out) == (name != "gc")       # was: sqlite3.OperationalError: no such table: on_page_issues
    code, out, _ = cli("inventory", db)
    assert code == 0 and f"Generation: {gen}" in out
    assert V.fingerprint(db) == before and side_files(db) == files      # nothing written, no -wal / -shm created


def test_list_reads_a_jobs_table_with_missing_columns(tmp_path):
    db = load(tmp_path, "ga", """
        CREATE TABLE j2 AS SELECT job_id, name, status, created_at FROM on_page_audit_jobs;
        DROP TABLE on_page_audit_jobs; ALTER TABLE j2 RENAME TO on_page_audit_jobs;""")
    [j] = V.list_jobs(db)
    assert j["source_pages_total"] is None and j["url_relationships_persisted"] is None and j["issues"] is None
    assert cli("list", db)[0] == 0


def test_a_file_that_is_not_a_qc5_database_is_refused(tmp_path):
    empty = str(tmp_path / "empty.db")
    sqlite3.connect(empty).close()
    with pytest.raises(V.SourceError):
        V.list_jobs(empty)
    text = tmp_path / "notes.txt"
    text.write_text("not a database")
    for f in (empty, str(text), str(tmp_path / "missing.db")):
        code, _, err = cli("list", f)
        assert code == 2 and "Can't read" in err
    assert cli("import", empty, "--site", "1")[0] == 2      # stops before PostgreSQL


# ---- the working copy ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["ga", "gb", "gc"])
def test_working_copy_has_every_row_of_the_audit_under_the_check_job(tmp_path, name):
    db = load(tmp_path, name)
    before = V.fingerprint(db)
    job = V.list_jobs(db)[0]["job_id"]
    dest = str(tmp_path / "runs" / "7" / "coverage.db")
    copied = V.build_working_copy(db, job, dest, "RUN7")
    assert copied and all(v["source"] == v["copied"] for v in copied.values())
    assert copied["on_page_source_pages"]["copied"] == 4 if name != "gc" else 3
    c = sqlite3.connect(dest)
    assert {r[0] for r in c.execute("SELECT DISTINCT job_id FROM on_page_source_pages")} == {"RUN7"}
    cols = {r[1] for r in c.execute("PRAGMA table_info(on_page_source_pages)")}
    assert {"crawl_depth", "discovery_source", "dedup_key"} <= cols                  # QC6 readers' columns exist
    assert c.execute("SELECT count(*) FROM on_page_issues").fetchone()[0] == (30 if name == "gc" else 0)
    c.close()
    with pytest.raises(V.SourceError):
        V.build_working_copy(db, job, dest, "RUN7")              # never overwrites a working file
    assert V.fingerprint(db) == before


def test_working_copy_of_partial_data(tmp_path):
    """A G-C file that lost optional tables still copies what is there."""
    db = load(tmp_path, "gc", "DROP TABLE on_page_seo_pages; DROP TABLE on_page_image_relationships; DROP TABLE on_page_scores;")
    copied = V.build_working_copy(db, "onpage_gc_1", str(tmp_path / "w" / "coverage.db"), "RUN1")
    assert "on_page_seo_pages" not in copied and copied["on_page_issues"]["copied"] == 30
    assert V.read_score(db, "onpage_gc_1") is None


# ---- the import (PostgreSQL) -----------------------------------------------------------------------------------------

async def _site(pool, name="QC5 import"):
    from qc6 import services
    ws = await pool.fetchval("INSERT INTO workspaces (name) VALUES ($1) RETURNING id", name)
    return await services.create_site(pool, ws, name, "http://127.0.0.1:8931"), ws


def _run(pg_pool, fn):
    async def go():
        pool = await pg_pool()
        try:
            return await fn(pool)
        finally:
            await pool.close()
    return asyncio.run(go())


def test_g_c_import_builds_working_files_scores_and_carries_qc5_decisions(tmp_path, monkeypatch, pg_pool):
    from qc6.import_v5 import import_all, working_db
    from qc6 import facts, reuse
    _data(monkeypatch, tmp_path)
    db = load(tmp_path, "gc", wal=True)
    before, files = V.fingerprint(db), side_files(db)

    async def go(pool):
        sid, _ = await _site(pool)
        first = await import_all(pool, db, sid)
        events_1 = await pool.fetchval("SELECT count(*) FROM fix_events e JOIN fixes f ON f.id = e.fix_id WHERE f.site_id = $1", sid)
        again = await import_all(pool, db, sid)
        events_2 = await pool.fetchval("SELECT count(*) FROM fix_events e JOIN fixes f ON f.id = e.fix_id WHERE f.site_id = $1", sid)
        runs = [dict(r) for r in await pool.fetch("SELECT * FROM runs WHERE site_id = $1 ORDER BY id", sid)]
        fixes = {r["rule"]: r["status"] for r in await pool.fetch("SELECT rule, status FROM fixes WHERE site_id = $1 AND subject = ''", sid)}
        ev = [dict(r) for r in await pool.fetch(
            """SELECT e.*, f.rule FROM fix_events e JOIN fixes f ON f.id = e.fix_id
                WHERE f.site_id = $1 AND e.detail ? 'imported_from' ORDER BY e.id""", sid)]
        prev = await reuse.previous_run(pool, sid, 10 ** 9, 24 * 365 * 100)
        return sid, first, again, events_1, events_2, runs, fixes, ev, prev
    sid, first, again, events_1, events_2, runs, fixes_status, ev, prev = _run(pg_pool, go)

    # two checks, oldest first, each with its own working file under the check's job id
    assert [r["job"] for r in first[:2]] == ["onpage_gc_1", "onpage_gc_2"] and len(runs) == 2
    for r, v5job in zip(runs, ("onpage_gc_1", "onpage_gc_2")):
        assert r["status"] == "completed" and r["options"]["v5_job"] == v5job and r["options"]["imported_from"] == "QC V5"
        w = working_db(r["id"])
        assert os.path.exists(w) and os.path.exists(os.path.join(facts.facts_dir(r["id"]), "links.parquet"))
        c = sqlite3.connect(w)
        assert c.execute("SELECT count(*) FROM on_page_issues WHERE job_id = ?", (f"RUN{r['id']}",)).fetchone()[0] == \
            r["summary"]["issues_v5"] == r["summary"]["import_report"]["issues_v5"]
        c.close()
        s = r["summary"]
        assert s["unmapped_v5_codes"] == {} and s["pages"] == 3 and s["v5_score"]["formula_version"] == "qcv5-health-1.0"
        assert s["import_report"]["source_sha256"] == before
        assert all(t["source"] == t["copied"] for t in s["import_report"]["tables"].values())
        assert r["progress"]["pages_total"] == 3 and r["progress"]["pages_audited"] == 3 and r["progress"]["stage"] == "done"
    src = sqlite3.connect(db)
    assert [runs[i]["summary"]["v5_score"]["score"] for i in (0, 1)] == \
        [x[0] for x in src.execute("SELECT score FROM on_page_scores ORDER BY job_id")]          # never converted
    src.close()

    # QC5 decisions (fixture: tests/fixtures/v5/regenerate.py DECISIONS_1 / DECISIONS_2)
    d = first[-1]["decisions"]
    # applied: NOT_FOUND IN_PROGRESS (one link). noted: THIN_CONTENT DISMISSED and META_DESCRIPTION RESOLVED (page-type
    # fixes over 3 pages: QC5 decided for one page), VIEWPORT VERIFIED (QC6 hasn't verified the page type). no_decision:
    # OPEN without a note, and the OPEN whose note QC5 wrote itself (regression). other_project: other.example.
    assert d["statuses"] == {"applied": 1, "noted": 3, "no_decision": 2, "other_project": 1}, d
    by_rule = {}
    for e in ev:
        by_rule.setdefault(e["rule"], []).append(e)
    nf = [e for e in by_rule["BROKEN_LINK"] if e["kind"] == "status"]
    assert [(e["detail"]["from"], e["detail"]["to"], e["detail"]["v5_status"]) for e in nf][:1] == [("open", "in_progress", "IN_PROGRESS")]
    assert any(e["kind"] == "comment" and "restoring /missing.html" in e["detail"]["text"] for e in by_rule["BROKEN_LINK"])
    assert [(e["kind"], e["detail"]["not_applied"], e["detail"]["v5_status"]) for e in by_rule["THIN_CONTENT"]] == \
        [("comment", "fix_covers_more_pages", "DISMISSED")] and "b is a stub" in by_rule["THIN_CONTENT"][0]["detail"]["text"]
    assert [(e["kind"], e["detail"]["not_applied"]) for e in by_rule["DESCRIPTION_TOO_SHORT"]] == [("comment", "fix_covers_more_pages")]
    assert "QC5 marked this verified" in by_rule["VIEWPORT_MISSING"][0]["detail"]["text"]
    assert fixes_status["THIN_CONTENT"] == fixes_status["DESCRIPTION_TOO_SHORT"] == "open"
    assert all(e["actor_id"] is None for e in ev)
    assert not [e for e in ev if e["kind"] == "status" and e["detail"]["to"] == "verified"]     # QC5 never verifies here
    # remediation REM-1 (RESOLVED, about /missing.html) on the one fix about that URL; REM-2 unmatched; REM-3 other site
    assert d["remediations"] == {"applied": 1, "unmatched": 1, "other_site": 1, "no_decision": 1}
    assert any(e["kind"] == "status" and e["detail"].get("v5_remediation_id") == "REM-1" and e["detail"]["to"] == "fixed_pending_check"
               for e in by_rule["BROKEN_LINK"])
    assert {u["why"] for u in d["unmatched"]} == {"no_fix_about_that_url"}
    assert [x["remediations"] for x in runs[-1]["summary"]["v5_decisions"]] == [d["remediations"], {**{
        k: v for k, v in d["remediations"].items() if k != "applied"}, "already_imported": 1}]

    # re-running adds nothing
    assert all("already imported" in r["skipped"] for r in again[:2]) and events_2 == events_1
    assert set(again[-1]["decisions"]["statuses"]) <= {"already_imported", "no_decision", "other_project", "no_status_change",
                                                       "same_status"}
    # imported checks never seed link reuse, though they finished within the window
    assert prev is None
    assert V.fingerprint(db) == before and side_files(db) == files


@pytest.mark.parametrize("name", ["ga", "gb"])
def test_audits_without_an_issues_table_are_refused_not_half_imported(tmp_path, monkeypatch, pg_pool, name):
    from qc6.import_v5 import import_all
    _data(monkeypatch, tmp_path)
    db = load(tmp_path, name)

    async def go(pool):
        sid, _ = await _site(pool, f"refuse {name}")
        res = await import_all(pool, db, sid)
        return res, await pool.fetchval("SELECT count(*) FROM runs WHERE site_id = $1", sid)
    res, n = _run(pg_pool, go)
    assert "12_issues.csv" in res[0]["refused"] and "run_id" not in res[0] and n == 0
    assert not os.path.exists(os.path.join(str(tmp_path / "data"), "runs"))


def test_the_import_command_reports_a_refused_audit_as_a_failure(tmp_path, monkeypatch, pg_pool):
    """Exit code 3 and a NOT IMPORTED line on stderr: never silent, never looks like a successful import."""
    _data(monkeypatch, tmp_path)
    db = load(tmp_path, "ga")
    before = V.fingerprint(db)
    sid = _run(pg_pool, lambda pool: _site(pool, "cli refuse"))[0]
    code, out, err = cli("import", db, "--site", str(sid))
    assert code == 3 and "onpage_ga_1: NOT IMPORTED (unsupported QC5 version)" in err and "refused and not imported" in err
    assert "check #" not in out

    async def count(pool):
        return await pool.fetchval("SELECT count(*) FROM runs WHERE site_id = $1", sid)
    assert _run(pg_pool, count) == 0 and V.fingerprint(db) == before


def test_a_qc6_persons_decision_is_never_overwritten(tmp_path, monkeypatch, pg_pool):
    from qc6 import services
    from qc6.import_v5 import apply_decisions, import_all
    _data(monkeypatch, tmp_path)
    db = load(tmp_path, "gc")

    async def go(pool):
        sid, ws = await _site(pool, "human wins")
        await import_all(pool, db, sid, decisions=False)
        me = await pool.fetchval("INSERT INTO members (workspace_id, name, email, role) VALUES ($1, 'P', 'p@example.test', 'owner') "
                                 "RETURNING id", ws)
        fid = await pool.fetchval("SELECT id FROM fixes WHERE site_id = $1 AND rule = 'BROKEN_LINK' AND subject LIKE '%missing.html'", sid)
        await services.update_fix(pool, fid, me, status="wont_fix")
        site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
        d = await apply_decisions(pool, db, site)
        st = await pool.fetchval("SELECT status FROM fixes WHERE id = $1", fid)
        notes = await pool.fetch("SELECT detail FROM fix_events WHERE fix_id = $1 AND detail->>'not_applied' = 'decided_in_qc6'", fid)
        return d, st, notes
    d, st, notes = _run(pg_pool, go)
    assert st == "wont_fix" and len(notes) == 2           # the QC5 IN_PROGRESS and REM-1 RESOLVED become notes only
    assert "restoring /missing.html" in notes[0]["detail"]["text"]


def test_qc5_fixed_but_a_later_check_still_found_it(tmp_path, monkeypatch, pg_pool):
    """QC5 said the broken link was fixed after audit 1; audit 2 (a later check here) still found it: stays as found."""
    from qc6.import_v5 import import_all
    _data(monkeypatch, tmp_path)
    db = load(tmp_path, "gc", """UPDATE on_page_issue_status SET status = 'RESOLVED', last_job_id = 'onpage_gc_1',
                                         updated_at = '2000-01-01T00:00:00Z' WHERE rule_code = 'NOT_FOUND';""")

    async def go(pool):
        sid, _ = await _site(pool, "seen again")
        await import_all(pool, db, sid)
        return await pool.fetch("""SELECT e.kind, e.detail FROM fix_events e JOIN fixes f ON f.id = e.fix_id
                                    WHERE f.site_id = $1 AND f.rule = 'BROKEN_LINK' AND e.detail ? 'v5_issue_key'""", sid)
    ev = _run(pg_pool, go)
    assert [(e["kind"], e["detail"]["not_applied"], e["detail"]["v5_status"]) for e in ev] == \
        [("comment", "seen_after_decision", "RESOLVED")]


def test_status_rows_that_match_nothing_are_listed(tmp_path, monkeypatch, pg_pool):
    from qc6.import_v5 import import_all
    _data(monkeypatch, tmp_path)
    db = load(tmp_path, "gc", """INSERT INTO on_page_issue_status VALUES ('www.127.0.0.1', 'nokey', 'DISMISSED',
                                  'http://127.0.0.1:8931/x', 'TITLE_TOO_SHORT', 'gone', 'onpage_gc_2', '2026-01-01T00:00:00Z');""")

    async def go(pool):
        sid, _ = await _site(pool, "unmatched")
        return await import_all(pool, db, sid)
    res = _run(pg_pool, go)
    un = [u for u in res[-1]["decisions"]["unmatched"] if u.get("issue_key") == "nokey"]
    assert un == [{"from": "statuses", "why": "issue_not_in_an_imported_audit", "issue_key": "nokey", "status": "DISMISSED",
                   "page_url": "http://127.0.0.1:8931/x"}]


def test_a_failed_import_leaves_no_working_files_and_the_source_untouched(tmp_path, monkeypatch, pg_pool):
    from qc6 import facts
    from qc6.import_v5 import import_all
    _data(monkeypatch, tmp_path)
    db = load(tmp_path, "gc")
    before = V.fingerprint(db)

    def boom(*a, **k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(facts, "export", boom)

    async def go(pool):
        sid, _ = await _site(pool, "fails")
        with pytest.raises(RuntimeError):
            await import_all(pool, db, sid)
        return [dict(r) for r in await pool.fetch("SELECT id, status, error FROM runs WHERE site_id = $1", sid)]
    runs = _run(pg_pool, go)
    assert [r["status"] for r in runs] == ["failed"] and "disk full" in runs[0]["error"]
    assert not os.path.exists(os.path.join(str(tmp_path / "data"), "runs", str(runs[0]["id"])))
    assert V.fingerprint(db) == before


def test_reuse_skips_imported_checks_but_not_crawls(tmp_path, monkeypatch, pg_pool):
    from qc6 import reuse
    from qc6.import_v5 import import_all
    _data(monkeypatch, tmp_path)
    db = load(tmp_path, "gc")

    async def go(pool):
        sid, _ = await _site(pool, "reuse")
        await import_all(pool, db, sid, decisions=False)
        none = await reuse.previous_run(pool, sid, 10 ** 9, 24 * 365 * 100)
        crawl = await pool.fetchval("""INSERT INTO runs (site_id, kind, status, options, finished_at)
                                       VALUES ($1, 'coverage', 'completed', '{}', now()) RETURNING id""", sid)
        return none, crawl, await reuse.previous_run(pool, sid, 10 ** 9, 24)
    none, crawl, got = _run(pg_pool, go)
    assert none is None and got == crawl


def test_imported_checks_work_in_the_screens_and_report_rebuild(tmp_path, monkeypatch, pg_pool):
    """What the missing working file broke before WP-14: Data Explorer, page SEO states, the report package rebuild
    and the SEO report all read data/runs/<check>/coverage.db."""
    from qc6 import data_explorer, report_package, seo_report, seo_status
    from qc6.import_v5 import import_all, working_db
    _data(monkeypatch, tmp_path)
    db = load(tmp_path, "gc")

    async def go(pool):
        sid, _ = await _site(pool, "readers")
        res = await import_all(pool, db, sid, decisions=False)
        rid = res[1]["run_id"]
        site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
        run = dict(await pool.fetchrow("SELECT * FROM runs WHERE id = $1", rid))
        pkg = await report_package.build_for_run(pool, rid, site)
        card = await seo_status.page_status(pool, rid, "http://127.0.0.1:8931/b.html", working_db(rid))
        seo = await seo_report.summary(pool, run)
        return rid, pkg, card, seo
    rid, pkg, card, seo = _run(pg_pool, go)
    assert "pages" in {v["name"] for v in data_explorer.schema(rid)["views"]}
    assert data_explorer.run(rid, "SELECT count(*) AS n FROM pages", 0, 10)["rows"] == [[3]]
    assert os.path.exists(pkg["path"]) and pkg["rows"]["data/Pages.csv"] == 3 and pkg["rows"]["data/All_Links.csv"] == 6
    assert card is not None and card["recorded"] is True          # the SEO-1a record lives in the working copy
    assert seo["check"]["id"] == rid and seo["coverage"]["pages"] == 3
