"""E2E checks of QC's command-line entry points, run as a user runs them (subprocesses of the real modules).

    python scripts/e2e/cli_checks.py --tree SRC --out OUTDIR --pass-no 3 --db-base postgresql://postgres@127.0.0.1:5440 \
        --site http://good-site.test:8765 [--workbook some.xlsx]

Each check gets a fresh database (qc6_e2e_cli) and data folder; the target is the local fixture site. Output is
recorded with the same record format as programme.py. Nothing here contacts a public website.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from programme import Run  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tree", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--pass-no", type=int, default=1)
    ap.add_argument("--db-base", required=True)
    ap.add_argument("--site", required=True)
    ap.add_argument("--workbook", default="")
    a = ap.parse_args()
    dbname = "qc6_e2e_cli"
    db = f"{a.db_base}/{dbname}"
    run = Run("http://127.0.0.1:9", a.out, a.pass_no, db)
    run.phase = "entry-cli"
    data = os.path.join(a.out, "cli_data")
    shutil.rmtree(data, ignore_errors=True)
    os.makedirs(data)
    subprocess.run(["psql", f"{a.db_base}/postgres", "-qc", f"DROP DATABASE IF EXISTS {dbname}", "-c", f"CREATE DATABASE {dbname}"],
                   capture_output=True, timeout=60)
    env = {k: v for k, v in os.environ.items() if not k.startswith("QC6_")}
    env.update({"QC6_DATABASE_URL": db, "QC6_DATA_DIR": data, "QC6_ENV_FILE": "none", "QC6_ALLOW_PRIVATE_TARGETS": "true",
                "PYTHONPATH": os.path.join(a.tree, "engine")})

    def py(*args, stdin=None, timeout=600):
        t = time.time()
        p = subprocess.run([sys.executable, "-m", *args], cwd=a.tree, env=env, input=stdin, capture_output=True,
                           text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr, round(time.time() - t, 1)

    def tail(s, n=400):
        s = (s or "").strip()
        return s[-n:]

    # ---------------------------------------------------------------- migrations
    def migrate():
        c1, o1, e1, s1 = py("qc6.db.migrate")
        n1 = run.sql("select count(*) from schema_migrations")[0][0]
        c2, o2, e2, s2 = py("qc6.db.migrate")
        n2 = run.sql("select count(*) from schema_migrations")[0][0]
        files = len([f for f in os.listdir(os.path.join(a.tree, "qc6", "db", "migrations")) if f.endswith(".sql")])
        ok = c1 == 0 and c2 == 0 and int(n1) == files and n1 == n2
        return ok, {"first": {"exit": c1, "applied": n1, "s": s1, "out": tail(o1 + e1, 200)},
                    "again": {"exit": c2, "applied": n2, "s": s2, "out": tail(o2 + e2, 200)}, "migration_files": files}, []
    run.check("C-1", "entry points (command line)", "python -m qc6.db.migrate", "run on an empty database, then again",
              "every migration applied once; the second run changes nothing; exit 0 both times", migrate)

    # ---------------------------------------------------------------- admin
    def admin():
        c1, o1, e1, _ = py("qc6.admin", "create-workspace", "E2E Studio", "lead@e2e.test", "Lead Tester")
        c2, o2, e2, _ = py("qc6.admin", "add-member", "1", "editor@e2e.test", "Editor Tester", "editor")
        c3, o3, e3, _ = py("qc6.admin", "list")
        c4, o4, e4, _ = py("qc6.admin", "add-member", "1", "editor@e2e.test", "Editor Tester", "superhero")
        ok = c1 == c2 == c3 == 0 and "E2E Studio" in o3 and "editor@e2e.test" in o3 and c4 != 0 and "Traceback" not in e4
        return ok, {"create": [c1, tail(o1 + e1, 160)], "add_member": [c2, tail(o2 + e2, 160)], "list": [c3, tail(o3, 300)],
                    "invalid_role": [c4, tail(o4 + e4, 200)]}, []
    run.check("C-2", "entry points (command line)", "python -m qc6.admin create-workspace / add-member / list",
              "create a workspace, add an editor, list; then add a member with a role that doesn't exist",
              "created and listed; the unknown role is refused with a message and a non-zero exit, no traceback", admin)

    # ---------------------------------------------------------------- cli: sites, check, status, problems, page, export
    st: dict = {}

    def cli_check():
        c0, o0, e0, _ = py("qc6.cli", "sites")
        urls = [f"{a.site}/", f"{a.site}/archive/page-01", f"{a.site}/archive/page-02"]
        args = ["qc6.cli", "--json", "check"]
        for u in urls:
            args += ["--url", u]
        c1, o1, e1, s1 = py(*args, "--run-here", "--fail-on", "critical")
        try:
            got = json.loads(o1.strip().splitlines()[-1]) if o1.strip() else {}
        except ValueError:
            got = {}
        rid = got.get("check") or (run.sql("select max(id) from runs")[0][0])
        st["rid"] = int(rid) if rid else None
        row = run.sql(f"select status, (select count(*) from pages where run_id = {rid}) from runs where id = {rid}") if rid else []
        ok = c0 == 0 and c1 in (0, 1) and row and row[0][0] == "completed" and int(row[0][1]) == len(urls)
        return ok, {"sites_before": [c0, tail(o0, 120)], "check_exit": c1, "seconds": s1, "answer": got,
                    "run": row, "stderr": tail(e1, 300)}, []
    run.check("C-3", "entry points (command line)", "python -m qc6.cli check --url ... --run-here --fail-on critical",
              "list sites (none yet), then check three pages of the fixture site in this process",
              "the check completes with all three pages; exit 0, or 1 only if critical problems were found", cli_check)

    def cli_read():
        rid = st.get("rid")
        c1, o1, e1, _ = py("qc6.cli", "status", str(rid))
        c2, o2, e2, _ = py("qc6.cli", "--json", "problems", a.site.split("//")[1].split(":")[0])
        c3, o3, e3, _ = py("qc6.cli", "page", f"{a.site}/archive/page-01")
        out = os.path.join(a.out, "cli_export")
        shutil.rmtree(out, ignore_errors=True)
        os.makedirs(out)
        c4, o4, e4, _ = py("qc6.cli", "export", str(rid), "--out", out, timeout=900)
        files = sorted(os.listdir(out))
        c5, o5, e5, _ = py("qc6.cli", "status", "999999")
        ok = (c1 == 0 and "completed" in o1.lower() and c2 == 0 and c3 == 0 and "page-01" in o3 and c4 == 0 and files
              and c5 != 0 and "Traceback" not in e5)
        return ok, {"status": [c1, tail(o1, 200)], "problems": [c2, tail(o2, 200)], "page": [c3, tail(o3, 200)],
                    "export": [c4, files, tail(o4 + e4, 160)], "unknown_check": [c5, tail(o5 + e5, 160)]}, []
    run.check("C-4", "entry points (command line)", "python -m qc6.cli status / problems / page / export",
              "read the check's status, the site's problems and one page; export its report; ask for a check that "
              "doesn't exist", "each answers with what the check found; the report file is written; the unknown "
              "check is a plain message and a non-zero exit, no traceback", cli_read)

    # ---------------------------------------------------------------- MCP server over stdio
    def mcp():
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
                 "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e2e", "version": "1"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_sites", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                 "params": {"name": "check_status", "arguments": {"check": st.get("rid")}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "no_such_tool", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 6, "method": "no/such/method"}]
        c, o, e, s = py("qc6.mcp_server", stdin="\n".join(json.dumps(m) for m in msgs) + "\n", timeout=120)
        answers = {}
        for line in o.splitlines():
            try:
                j = json.loads(line)
            except ValueError:
                continue
            answers[j.get("id")] = j
        tools = [t["name"] for t in (answers.get(2, {}).get("result") or {}).get("tools", [])]
        sites_text = json.dumps(answers.get(3, {}).get("result", {}))
        status_text = json.dumps(answers.get(4, {}).get("result", {}))
        bad_tool = answers.get(5, {})
        bad_method = answers.get(6, {})
        ok = (answers.get(1, {}).get("result", {}).get("serverInfo", {}).get("name") == "qc6" and "list_sites" in tools
              and "good-site.test" in sites_text and "completed" in status_text
              and (bad_tool.get("error") or (bad_tool.get("result") or {}).get("isError")) and bad_method.get("error")
              and "Traceback" not in e)
        return ok, {"exit": c, "tools": tools, "list_sites": sites_text[:200], "check_status": status_text[:200],
                    "unknown_tool": json.dumps(bad_tool)[:200], "unknown_method": json.dumps(bad_method)[:200],
                    "stderr": tail(e, 200)}, []
    run.check("C-5", "entry points (command line)", "python -m qc6.mcp_server (JSON-RPC over stdio)",
              "initialize, list tools, call list_sites and check_status, then an unknown tool and an unknown method",
              "the server names itself, lists its tools, answers with the site and the completed check, and answers the "
              "unknown tool and method with errors", mcp)

    # ---------------------------------------------------------------- V5 import (synthetic QC5 fixture from the repo)
    def v5():
        src = os.path.join(a.tree, "tests", "fixtures", "v5", "gc.sql")
        dbf = os.path.join(a.out, "gc_audit_cache.db")
        if os.path.exists(dbf):
            os.remove(dbf)
        c = sqlite3.connect(dbf)
        c.executescript(open(src, encoding="utf-8").read())
        c.commit()
        c.close()
        c1, o1, e1, _ = py("qc6.import_v5", "list", dbf)
        c2, o2, e2, _ = py("qc6.import_v5", "inventory", dbf)
        sid = run.sql("select min(id) from sites")[0][0]
        before = run.sql("select count(*) from runs")[0][0]
        c3, o3, e3, s3 = py("qc6.import_v5", "import", dbf, "--site", str(sid), timeout=900)
        after = run.sql("select count(*) from runs")[0][0]
        empty = os.path.join(a.out, "not_qc5.db")
        sqlite3.connect(empty).close()
        c4, o4, e4, _ = py("qc6.import_v5", "list", empty)
        ok = c1 == c2 == c3 == 0 and int(after) > int(before) and c4 != 0 and "Traceback" not in e4
        return ok, {"list": [c1, tail(o1, 200)], "inventory": [c2, tail(o2, 200)], "import": [c3, s3, tail(o3 + e3, 300)],
                    "checks_before_after": [before, after], "not_a_qc5_file": [c4, tail(o4 + e4, 160)]}, []
    run.check("C-6", "entry points (command line)", "python -m qc6.import_v5 list / inventory / import",
              "build a QC5 audit database from the repo's synthetic fixture (tests/fixtures/v5/gc.sql), list it, show "
              "its inventory, import it into the site; then give it a file that isn't a QC5 database",
              "listed and imported as new checks; the other file is refused with a message, no traceback", v5)

    # ---------------------------------------------------------------- Excel structural check
    def xlsx():
        if not a.workbook or not os.path.exists(a.workbook):
            return "BLOCKED", "no workbook given", []
        c1, o1, e1, _ = py("qc6.xlsx_check", a.workbook)
        bad = os.path.join(a.out, "not_a_workbook.xlsx")
        open(bad, "wb").write(b"this is not a zip file")
        c2, o2, e2, _ = py("qc6.xlsx_check", bad)
        ok = c1 == 0 and c2 != 0 and "Traceback" not in e2
        return ok, {"workbook": os.path.basename(a.workbook), "exit": c1, "out": tail(o1 + e1, 300),
                    "broken_file": [c2, tail(o2 + e2, 200)]}, []
    run.check("C-7", "entry points (command line)", "python -m qc6.xlsx_check FILE",
              "check a workbook QC produced (--workbook), then a file that isn't a workbook",
              "the QC workbook passes (exit 0); the broken file is reported (non-zero exit), no traceback", xlsx)

    # ---------------------------------------------------------------- local PostgreSQL finder
    def finder():
        import socket
        s = socket.socket()
        busy = s.connect_ex(("127.0.0.1", 5432)) == 0
        s.close()
        c, o, e, _ = py("qc6.db.find_server", timeout=60)
        want = 0 if busy else 2
        ok = c == want and "Traceback" not in e and "password=" not in (o + e).lower()
        return ok, {"port_5432_in_use": busy, "exit": c, "expected_exit": want, "out": tail(o + e, 300)}, []
    run.check("C-8", "entry points (command line)", "python -m qc6.db.find_server",
              "run the start scripts' database finder on this machine (nothing listens on 5432 here; the test "
              "server is on another port)", "exit 2 (its documented 'nothing answers on the port') when nothing "
              "answers on 5432 (exit 0 if something does; the start scripts print the message for each exit code); never a "
              "password in the output", finder)
    print(json.dumps(run.counts))


if __name__ == "__main__":
    main()
