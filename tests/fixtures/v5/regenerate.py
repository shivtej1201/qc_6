"""Rebuild the QC5 database fixtures (ga.sql, gb.sql, gc.sql) with QC5's own code. Not a test; run by hand.

    python tests/fixtures/v5/regenerate.py --qc5 path/to/qc_v5-git-checkout --python path/to/python-with-QC5-deps

For each QC5 schema generation (U2 design §2.2) the QC5 version of that generation audits a three-page synthetic site
served on 127.0.0.1, and the resulting SQLite database is dumped as SQL text:

    ga.sql  QC5 63af5a0  one audit (no SEO rows, no issues table)
    gb.sql  QC5 753f100  one audit (SEO rows, no issues table)
    gc.sql  QC5 4b28bad  two audits of the same site with one page changed in between, plus the issue statuses and
                         remediation reviews a person would set, written through QC5's own functions
                         (issue_store.set_status, Database.upsert_remediations / update_remediation_status)

Nothing here is real client data. URLs point at 127.0.0.1:<port>; timestamps are the time of regeneration.
"""
from __future__ import annotations

import argparse
import http.server
import os
import sqlite3
import subprocess
import tempfile
import textwrap
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
WORDS = "word " * 150
PAGES = {
    "index.html": ('<title>Page index title for testing</title><meta name="description" content="desc index">',
                   '<h1>index</h1><p>{w}</p><a href="/a.html">A</a><a href="/b.html">B</a><a href="/missing.html">gone</a>'
                   '<img src="/img/ok.png" alt="ok"><img src="/img/none.png">'),
    "a.html": ('<title>Page a title for testing</title><meta name="description" content="desc a">',
               '<h1>a</h1><p>{w}</p><a href="/b.html">B</a><a href="/redir">moved</a><img src="/img/ok.png" alt="">'),
    "b.html": ('<title>Page b title for testing</title><meta name="description" content="desc b">',
               '<h1>b</h1><p>{w}</p><a href="/a.html">A</a><link rel="canonical" href="/a.html">'),
}
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


def write_site(root: str, viewport_on_a: bool = False) -> None:
    os.makedirs(os.path.join(root, "img"), exist_ok=True)
    for name, (head, body) in PAGES.items():
        extra = '<meta name="viewport" content="width=device-width">' if (viewport_on_a and name == "a.html") else ""
        with open(os.path.join(root, name), "w", encoding="utf-8") as f:
            f.write(f'<!doctype html><html lang="en"><head>{head}{extra}</head><body>{body.format(w=WORDS)}</body></html>')
    with open(os.path.join(root, "img", "ok.png"), "wb") as f:
        f.write(PNG)


def serve(root: str, port: int) -> http.server.ThreadingHTTPServer:
    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=root, **k)

        def do_GET(self):
            if self.path == "/redir":
                self.send_response(301)
                self.send_header("Location", "/a.html")
                self.end_headers()
                return
            return super().do_GET()

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def audit(py: str, src: str, layout: str, db: str, job: str, urls: str, out: str) -> None:
    cmd = ([py, "run_on_page_audit.py"] if layout == "flat" else [py, "-m", "qcv5.cli.run_on_page_audit"])
    cmd += ["--urls", urls, "--db", db, "--job-id", job, "--job-name", f"synthetic {job}", "--primary-domain", "127.0.0.1",
            "--allow-local", "--out-dir", out, "--result-json", os.path.join(out, f"{job}.json")]
    subprocess.run(cmd, cwd=src, check=True, stdout=subprocess.DEVNULL)


DECISIONS_1 = textwrap.dedent("""
    import sqlite3, sys
    from qcv5.audit.issue_store import set_status
    c = sqlite3.connect(sys.argv[1]); J = sys.argv[2]
    k = lambda rule, page: c.execute("SELECT issue_key FROM on_page_issues WHERE job_id=? AND rule_code=? AND page_url LIKE ?",
                                     (J, rule, "%" + page)).fetchone()[0]
    set_status(c, J, "127.0.0.1", k("VIEWPORT_MISSING", "/a.html"), "IN_PROGRESS", "adding the viewport tag")
    set_status(c, J, "127.0.0.1", k("TITLE_TOO_SHORT", "/b.html"), "RESOLVED", "title rewritten")
""")
DECISIONS_2 = textwrap.dedent("""
    import asyncio, sqlite3, sys
    from qcv5.audit.issue_store import set_status
    from qcv5.core.db import Database
    db, J = sys.argv[1], sys.argv[2]
    c = sqlite3.connect(db)
    k = lambda rule, page: c.execute("SELECT issue_key FROM on_page_issues WHERE job_id=? AND rule_code=? AND page_url LIKE ?",
                                     (J, rule, "%" + page)).fetchone()[0]
    set_status(c, J, "127.0.0.1", k("NOT_FOUND", "/index.html"), "IN_PROGRESS", "restoring /missing.html")
    set_status(c, J, "127.0.0.1", k("THIN_CONTENT", "/b.html"), "DISMISSED", "b is a stub on purpose")
    set_status(c, J, "127.0.0.1", k("META_DESCRIPTION_TOO_SHORT", "/index.html"), "RESOLVED", "")
    set_status(c, J, "127.0.0.1", k("OPEN_GRAPH_INCOMPLETE", "/a.html"), "OPEN", "")
    set_status(c, J, "other.example", k("STRUCTURED_DATA_MISSING", "/a.html"), "DISMISSED", "another project")
    c.close()
    base = sys.argv[3]
    def rem(rid, target, title, src):
        return {"job_id": "linkjob1", "remediation_id": rid, "category": "BROKEN_LINK", "severity": "HIGH", "priority": "P1",
                "priority_score": 90, "confidence": 0.9, "target_url": target, "source_urls": [src], "title": title,
                "description": title, "impact": "visitors hit an error", "recommended_action": "fix or remove the link",
                "priority_rationale": "linked from the home page"}
    async def go():
        d = Database(db)
        await d.connect()
        await d.upsert_remediations([rem("REM-1", base + "/missing.html", "Fix the broken link to /missing.html", base + "/index.html"),
                                     rem("REM-2", base + "/nothing.html", "No such fix in QC6", base + "/index.html"),
                                     rem("REM-3", "https://other.example/x", "Another site", "https://other.example/"),
                                     rem("REM-4", base + "/redir", "Left as it is", base + "/a.html")])
        await d.update_remediation_status("linkjob1", "REM-1", "RESOLVED", "link removed from the footer")
        await d.update_remediation_status("linkjob1", "REM-2", "DISMISSED", "not ours")
        await d.update_remediation_status("linkjob1", "REM-3", "RESOLVED", "other site")
        await d.conn.close()
    asyncio.run(go())
""")


def dump(db: str, dest: str, commit: str) -> None:
    c = sqlite3.connect(db)
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    with open(dest, "w", encoding="utf-8") as f:
        f.write(f"-- QC5 {commit} database, synthetic site. Generated by tests/fixtures/v5/regenerate.py; do not edit.\n")
        for line in c.iterdump():
            f.write(line + "\n")
    c.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--qc5", required=True, help="a git checkout of the QC5 repository (has 63af5a0, 753f100, 4b28bad)")
    ap.add_argument("--python", required=True, help="a Python with QC5's dependencies")
    ap.add_argument("--port", type=int, default=8931)
    a = ap.parse_args()
    base = f"http://127.0.0.1:{a.port}"
    with tempfile.TemporaryDirectory() as tmp:
        site = os.path.join(tmp, "site")
        write_site(site)
        srv = serve(site, a.port)
        urls = os.path.join(tmp, "urls.txt")
        with open(urls, "w") as f:
            f.write(f"{base}/index.html\n{base}/a.html\n{base}/b.html\n{base}/index.html\nnot a url\n")
        try:
            for name, commit, layout in (("ga", "63af5a0", "flat"), ("gb", "753f100", "flat"), ("gc", "4b28bad", "package")):
                src = os.path.join(tmp, commit)
                os.makedirs(src)
                subprocess.run(f"git -C {a.qc5} archive {commit} | tar -x -C {src}", shell=True, check=True)
                db = os.path.join(tmp, f"{name}.db")
                out = os.path.join(tmp, f"out_{name}")
                audit(a.python, src, layout, db, f"onpage_{name}_1", urls, out)
                if name == "gc":
                    subprocess.run([a.python, "-c", DECISIONS_1, db, "onpage_gc_1"], cwd=src, check=True)
                    write_site(site, viewport_on_a=True)          # a.html gains its viewport tag
                    audit(a.python, src, layout, db, "onpage_gc_2", urls, out)
                    subprocess.run([a.python, "-c", DECISIONS_2, db, "onpage_gc_2", base], cwd=src, check=True)
                    write_site(site)
                dump(db, os.path.join(HERE, f"{name}.sql"), commit)
        finally:
            srv.shutdown()


if __name__ == "__main__":
    main()
