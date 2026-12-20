"""Reading a QC V5 database for the importer (WP-14), whatever QC5 version wrote it. Read-only, SQLite only.

QC5 created its tables at start-up and added columns when missing, so a database's shape is that of the newest QC5
version that opened it. Three generations exist (U2 design §2.2, from the QC5 history):

    G-A  QC5 up to 27e0987: audits, pages, links, images and their validation caches. No SEO rows, no issues table.
    G-B  QC5 753f100: G-A + SEO page rows and sitemap tables. Still no issues table.
    G-C  QC5 e4a3212 .. 4b28bad: G-B + issues, issue statuses, scores, input exceptions.

Nothing here writes to the QC5 file: it's opened through `ro_uri` (mode=ro) and attached read-only when copied.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import sqlite3
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from qc6.sqlite_ro import ro_uri

# The engine tables of one audit, copied into a QC6 working file (every one has job_id). Order: parents first.
JOB_TABLES = ("on_page_audit_jobs", "on_page_source_pages", "on_page_validation_cache", "on_page_link_relationships",
              "on_page_image_relationships", "on_page_image_validation_cache", "on_page_seo_pages",
              "on_page_sitemap_entries", "on_page_sitemap_sources", "on_page_input_exceptions", "on_page_issues",
              "on_page_scores")
GEN_A = {"on_page_audit_jobs", "on_page_source_pages", "on_page_validation_cache", "on_page_link_relationships"}
GEN_B = {"on_page_seo_pages"}
GEN_C = {"on_page_issues"}


class SourceError(Exception):
    """The QC5 file can't be used as it is (not a QC5 database, or the copy didn't match the source)."""


def source_uri(db: str) -> str:
    """Read-only URI for a QC5 file. Without pending WAL content it's also `immutable`, so SQLite creates no -wal /
    -shm side files next to it (a WAL-mode database opened with mode=ro alone gets two empty ones). With a non-empty
    WAL the WAL has to be read, so mode=ro only."""
    wal = db + "-wal"
    pending = os.path.exists(wal) and os.path.getsize(wal) > 0
    return ro_uri(db) + ("" if pending else "&immutable=1")


def connect_ro(db: str) -> sqlite3.Connection:
    if not os.path.isfile(db):
        raise SourceError(f"There is no file {db}")
    c = sqlite3.connect(source_uri(db), uri=True)
    c.row_factory = sqlite3.Row
    return c


def tables(c: sqlite3.Connection, schema: str = "main") -> List[str]:
    return [r[0] for r in c.execute(f"SELECT name FROM {schema}.sqlite_master WHERE type = 'table' ORDER BY name")]


def columns(c: sqlite3.Connection, table: str, schema: str = "main") -> List[str]:
    return [r[1] for r in c.execute(f'PRAGMA {schema}.table_info("{table}")')]


def generation(present: set) -> str:
    if not GEN_A <= present:
        return "not a QC5 audit database"
    if GEN_C <= present:
        return "G-C"
    if GEN_B <= present:
        return "G-B"
    return "G-A"


GEN_TEXT = {"G-A": "QC5 up to 27e0987: no SEO rows, no issues table",
            "G-B": "QC5 753f100: SEO rows, no issues table",
            "G-C": "QC5 e4a3212 or later: issues, statuses and scores"}


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def fingerprint(db: str) -> Dict[str, str]:
    """Checksums of the QC5 file and its WAL (when present): equal before and after = the source was not changed."""
    out = {"db": sha256_file(db)}
    if os.path.exists(db + "-wal") and os.path.getsize(db + "-wal") > 0:
        out["wal"] = sha256_file(db + "-wal")
    return out


def list_jobs(db: str) -> List[Dict[str, Any]]:
    """Every audit in the file, oldest first. `issues` is None when the file has no issues table (G-A / G-B)."""
    c = connect_ro(db)
    try:
        present = set(tables(c))
        if "on_page_audit_jobs" not in present:
            raise SourceError(f"{db} has no QC5 on-page audits (no on_page_audit_jobs table)")
        have = set(columns(c, "on_page_audit_jobs"))
        want = ("job_id", "name", "status", "source_pages_total", "source_pages_pending", "url_relationships_persisted",
                "created_at", "updated_at")
        sel = ", ".join(k if k in have else f"NULL AS {k}" for k in want)
        rows = c.execute(f"SELECT {sel} FROM on_page_audit_jobs ORDER BY created_at, job_id").fetchall()
        issues: Optional[Dict[str, int]] = None
        if "on_page_issues" in present:
            issues = {r[0]: r[1] for r in c.execute("SELECT job_id, count(*) FROM on_page_issues GROUP BY job_id")}
    finally:
        c.close()
    return [{**dict(r), "issues": None if issues is None else issues.get(r["job_id"], 0)} for r in rows]


def inventory(db: str) -> Dict[str, Any]:
    """What the file holds (D12): generation, every table with its row count, the audits, the QC5 projects."""
    c = connect_ro(db)
    try:
        names = tables(c)
        counts = {t: c.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in names}
        projects: List[str] = []
        for t in ("on_page_issue_status", "on_page_scores"):
            if t in counts and "project_id" in columns(c, t):
                projects += [r[0] for r in c.execute(f"SELECT DISTINCT project_id FROM {t} WHERE project_id <> ''")]
    finally:
        c.close()
    gen = generation(set(names))
    return {"file": os.path.abspath(db), "generation": gen, "generation_text": GEN_TEXT.get(gen, gen),
            "tables": counts, "jobs": list_jobs(db) if "on_page_audit_jobs" in counts else [],
            "projects": sorted(set(projects))}


def ensure_engine_schema(conn: sqlite3.Connection) -> None:
    """The QC6 engine's own tables and columns (as a live check creates them), so every QC6 reader finds what it reads."""
    from qcv5.audit.issue_store import ensure_issue_schema
    from qcv5.crawler.on_page_audit_engine import OnPageAuditEngine
    OnPageAuditEngine._ensure_schema(None, conn)        # uses no engine state: it only runs the DDL on `conn`
    ensure_issue_schema(conn)


def build_working_copy(src: str, v5_job: str, dest: str, job: str) -> Dict[str, Dict[str, int]]:
    """Copy one QC5 audit's rows into a new QC6 working file `dest` under job id `job` (QC6 readers look for
    RUN<check id>). Columns both sides have are copied; QC6-only columns keep their defaults; QC5-only columns are
    left out. Returns {table: {"source": n, "copied": n}}; raises SourceError if any count differs."""
    if os.path.exists(dest):
        raise SourceError(f"{dest} already exists; an import never overwrites a working file")
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    conn = sqlite3.connect(pathlib.Path(dest).resolve().as_uri(), uri=True)    # uri=True: ATTACH takes the ro URI
    try:
        ensure_engine_schema(conn)
        conn.execute("ATTACH DATABASE ? AS v5", (source_uri(src),))
        present = set(tables(conn, "v5"))
        out: Dict[str, Dict[str, int]] = {}
        for t in JOB_TABLES:
            if t not in present:
                continue
            mine = columns(conn, t)
            theirs = set(columns(conn, t, "v5"))
            common = [k for k in mine if k in theirs and k not in ("job_id", "id")]
            n_src = conn.execute(f"SELECT count(*) FROM v5.{t} WHERE job_id = ?", (v5_job,)).fetchone()[0]
            cols = ", ".join(f'"{k}"' for k in common)
            conn.execute(f'INSERT INTO main.{t} (job_id, {cols}) SELECT ?, {cols} FROM v5.{t} WHERE job_id = ? ORDER BY rowid',
                         (job, v5_job))
            n_dst = conn.execute(f"SELECT count(*) FROM main.{t} WHERE job_id = ?", (job,)).fetchone()[0]
            out[t] = {"source": n_src, "copied": n_dst}
        conn.commit()
        conn.execute("DETACH DATABASE v5")
    finally:
        conn.close()
    bad = {t: v for t, v in out.items() if v["source"] != v["copied"]}
    if bad:
        raise SourceError(f"the working copy doesn't match the QC5 rows: {bad}")
    return out


def read_score(db: str, v5_job: str) -> Optional[Dict[str, Any]]:
    """QC5's own score for the audit (formula qcv5-health-1.0), as stored. Never converted (D3)."""
    c = connect_ro(db)
    try:
        if "on_page_scores" not in tables(c):
            return None
        r = c.execute("SELECT * FROM on_page_scores WHERE job_id = ?", (v5_job,)).fetchone()
    finally:
        c.close()
    if r is None:
        return None
    d = {k: r[k] for k in r.keys() if k != "job_id"}
    if isinstance(d.get("weights"), str):
        try:
            d["weights"] = json.loads(d["weights"])
        except ValueError:
            pass
    return d


def read_statuses(db: str) -> List[Dict[str, Any]]:
    c = connect_ro(db)
    try:
        if "on_page_issue_status" not in tables(c):
            return []
        return [dict(r) for r in c.execute("SELECT * FROM on_page_issue_status ORDER BY updated_at, project_id, issue_key")]
    finally:
        c.close()


def read_remediations(db: str) -> List[Dict[str, Any]]:
    """QC5 remediations. In QC5 they belong to classic Link Auditor jobs (the `jobs` table), not to on-page audits."""
    c = connect_ro(db)
    try:
        if "remediations" not in tables(c):
            return []
        return [dict(r) for r in c.execute("SELECT * FROM remediations ORDER BY updated_at, id")]
    finally:
        c.close()


def issue_row(working_db: str, job: str, issue_key: str) -> Optional[sqlite3.Row]:
    c = sqlite3.connect(ro_uri(working_db), uri=True)
    c.row_factory = sqlite3.Row
    try:
        return c.execute("SELECT * FROM on_page_issues WHERE job_id = ? AND issue_key = ?", (job, issue_key)).fetchone()
    finally:
        c.close()


def host_key(value: str) -> str:
    """A QC5 project id (the primary domain) or a URL -> the host compared with a site's: lower case, no port, no www."""
    v = (value or "").strip().lower()
    h = urllib.parse.urlsplit(v if "://" in v else f"http://{v}").hostname or ""
    return h[4:] if h.startswith("www.") else h


def url_variants(u: str) -> Tuple[str, ...]:
    u = (u or "").strip()
    if not u:
        return ()
    base = u.split("#")[0]
    return tuple(dict.fromkeys((base, base.rstrip("/"), base.rstrip("/") + "/")))
