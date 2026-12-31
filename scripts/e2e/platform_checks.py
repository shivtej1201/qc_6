"""E2E platform phases (workflows H settings and I worker, plus security and API checks) against the real app.

    python scripts/e2e/platform_checks.py --app http://127.0.0.1:8097 --out OUTDIR --pass-no 2 --db DSN \
        --phase mail --phase server-settings --phase api-sweep --phase ssrf --phase worker-kill --phase restart

Same record format as programme.py (OUTDIR/results.jsonl). Nothing here reaches a public website: the mail checks use
an SMTP sink on 127.0.0.1, crawls use the local fixture sites, and the SSRF phase starts a second QC instance (its own
database and data folder) without QC6_ALLOW_PRIVATE_TARGETS. The worker and restart phases signal the launcher found
on --app's port (only processes this programme's operator started). Waits are conditions with a deadline, no sleeps
of a fixed length.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time

import httpx

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from programme import HDR, Run  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# ------------------------------------------------------------------ helpers
def until(fn, timeout: float, step: float = 0.25):
    t = time.time()
    while time.time() - t < timeout:
        v = fn()
        if v:
            return v
        time.sleep(step)
    return fn()


class SmtpSink(socketserver.ThreadingTCPServer):
    """Just enough SMTP (no TLS, no auth) to receive one message and keep it."""
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, expect_password: str = ""):
        self.messages: list = []
        self.expect, self.auth_ok = expect_password, []      # only whether the password matched is kept
        super().__init__(("127.0.0.1", 0), _SmtpHandler)


class _SmtpHandler(socketserver.StreamRequestHandler):
    def handle(self):
        w = lambda s: (self.wfile.write((s + "\r\n").encode()), self.wfile.flush())  # noqa: E731
        w("220 sink ESMTP")
        msg = {"from": "", "to": [], "data": ""}
        while True:
            line = self.rfile.readline().decode(errors="replace")
            if not line:
                return
            cmd = line.strip().upper()
            if cmd.startswith("EHLO"):
                self.wfile.write(b"250-sink\r\n250 AUTH PLAIN\r\n")
                self.wfile.flush()
            elif cmd.startswith("HELO"):
                w("250 sink")
            elif cmd.startswith("AUTH PLAIN"):
                import base64
                arg = line.strip().split(" ", 2)[2] if len(line.strip().split(" ")) > 2 else ""
                if not arg:
                    w("334 ")
                    arg = self.rfile.readline().decode().strip()
                parts = base64.b64decode(arg).split(b"\0")
                ok = len(parts) == 3 and parts[2].decode(errors="replace") == self.server.expect
                self.server.auth_ok.append(ok)
                w("235 ok" if ok else "535 no")
            elif cmd.startswith("MAIL FROM"):
                msg["from"] = line.split(":", 1)[1].strip()
                w("250 ok")
            elif cmd.startswith("RCPT TO"):
                msg["to"].append(line.split(":", 1)[1].strip())
                w("250 ok")
            elif cmd == "DATA":
                w("354 go ahead")
                body = []
                while True:
                    ln = self.rfile.readline().decode(errors="replace")
                    if ln in (".\r\n", ".\n", ""):
                        break
                    body.append(ln)
                msg["data"] = "".join(body)
                self.server.messages.append(dict(msg))
                w("250 queued")
            elif cmd == "QUIT":
                w("221 bye")
                return
            else:
                w("250 ok")


def launcher_on(port: int):
    """(launcher pid, its environment) for the QC launcher serving this port."""
    import psutil
    for p in psutil.process_iter(["pid", "cmdline"]):
        cmd = p.info["cmdline"] or []
        if cmd[-2:] == ["-m", "qc6.launcher"]:
            try:
                env = p.environ()
            except psutil.Error:
                continue
            if env.get("PORT") == str(port) or env.get("QC6_PORT") == str(port):
                return p.pid, env, p.cwd()
    return None, None, None


def worker_of(launcher_pid: int):
    import psutil
    try:
        kids = psutil.Process(launcher_pid).children()
    except psutil.Error:
        return None
    for k in kids:
        try:                                  # a killed worker is a zombie until the launcher reaps it: not running
            if k.status() != psutil.STATUS_ZOMBIE and "qc6.workers.runner" in " ".join(k.cmdline()):
                return k.pid
        except psutil.Error:
            continue
    return None


def start_launcher(env: dict, cwd: str, log_path: str) -> subprocess.Popen:
    log = open(log_path, "a")
    return subprocess.Popen([sys.executable, "-m", "qc6.launcher"], cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT,
                            start_new_session=True)


def answering(app: str) -> bool:
    try:
        return httpx.get(app + "/api/v2/me", headers=HDR, timeout=3).status_code == 200
    except httpx.HTTPError:
        return False


# ------------------------------------------------------------------ H: e-mail settings and the test e-mail
def phase_mail(run: Run):
    run.phase = "workflow-settings"
    A = "settings"
    secret = "pw-e2e-" + os.urandom(6).hex()           # a throwaway password made here, to look for afterwards
    sink = SmtpSink(secret)
    threading.Thread(target=sink.serve_forever, daemon=True).start()
    port = sink.server_address[1]
    body = {"enabled": True, "host": "127.0.0.1", "port": port, "security": "none", "username": "qc-e2e",
            "password": secret, "sender": "qc@e2e.test", "recipients": ["lead@e2e.test"], "attach_report": True}

    def s_save():
        r = run.api("PUT", "/api/v2/mail", json=body)
        g = run.api("GET", "/api/v2/mail").json()
        stored = run.sql("select coalesce(password_sealed::text,'') from mail_settings")
        leaked = secret in json.dumps(g) or any(secret in (row[0] or "") for row in stored)
        ok = r.status_code == 200 and g.get("host") == "127.0.0.1" and g.get("port") == port and not leaked
        return ok, {"status": r.status_code, "host": g.get("host"), "port": g.get("port"),
                    "password_in_api_or_db_plaintext": leaked, "keys": sorted(g)}, []
    run.check("P-H1", A, "PUT /api/v2/mail, GET /api/v2/mail", "save SMTP settings with a password, read them back, "
              "look for the password in the answer and the database", "saved; the password is never returned and is "
              "stored sealed (not as plain text)", s_save)

    def s_test():
        n0 = len(sink.messages)
        r = run.api("POST", "/api/v2/mail/test", json={**body, "password": None})
        got = until(lambda: len(sink.messages) > n0, 15)
        m = sink.messages[-1] if got else {}
        subj = next((ln for ln in m.get("data", "").splitlines() if ln.lower().startswith("subject:")), "")
        ok = (r.status_code == 200 and bool(got) and "lead@e2e.test" in " ".join(m.get("to", [])) and "Test" in subj
              and sink.auth_ok[-1:] == [True])
        return ok, {"status": r.status_code, "received": bool(got), "to": m.get("to"), "subject": subj,
                    "signed_in_with_the_saved_password": sink.auth_ok[-1:] == [True]}, []
    run.check("P-H2", A, "POST /api/v2/mail/test", "send the test e-mail to a local SMTP sink (AUTH PLAIN) with the "
              "password field left empty, so the saved (sealed) password must be used",
              "200; the sink is signed in to with the saved password and receives one message to the recipient", s_test)

    def s_refused():
        free = socket.socket()
        free.bind(("127.0.0.1", 0))
        closed = free.getsockname()[1]
        free.close()
        r = run.api("POST", "/api/v2/mail/test", json={**body, "port": closed, "password": None})
        j = r.json() if r.headers.get("content-type", "").startswith(("application/json", "application/problem")) else {}
        ok = r.status_code == 502 and secret not in r.text
        return ok, {"status": r.status_code, "title": j.get("title"), "detail": (j.get("detail") or "")[:160]}, []
    run.check("P-H3", A, "POST /api/v2/mail/test (nothing listening)", "send the test e-mail to a port where nothing "
              "listens", "502 with a plain reason, no server error, no password in the answer", s_refused)

    def s_invalid():
        r = run.api("PUT", "/api/v2/mail", json={**body, "security": "rot13"})
        r2 = run.api("PUT", "/api/v2/mail", json={**body, "host": "bad host name!"})
        return r.status_code == 400 and r2.status_code == 400, {"security": r.status_code, "host": r2.status_code}, []
    run.check("P-H4", A, "PUT /api/v2/mail (invalid)", "save an unknown security mode, then a host with spaces",
              "400 for both with a plain reason; nothing saved", s_invalid)
    run.api("PUT", "/api/v2/mail", json={**body, "enabled": False, "password": ""})   # leave it off, password removed
    sink.shutdown()


def phase_server_settings(run: Run):
    run.phase = "workflow-settings"
    A = "settings"

    def s_roundtrip():
        before = {s["key"]: s for s in run.api("GET", "/api/v2/server-settings").json()["settings"]}
        r = run.api("PUT", "/api/v2/server-settings", json={"values": {"REUSE_HOURS": "36"}})
        mid = {s["key"]: s for s in run.api("GET", "/api/v2/server-settings").json()["settings"]}
        r2 = run.api("PUT", "/api/v2/server-settings", json={"values": {"REUSE_HOURS": None}})
        after = {s["key"]: s for s in run.api("GET", "/api/v2/server-settings").json()["settings"]}
        bad = run.api("PUT", "/api/v2/server-settings", json={"values": {"REUSE_HOURS": "soon"}})
        unknown = run.api("PUT", "/api/v2/server-settings", json={"values": {"QC6_DATABASE_URL": "x"}})
        pick = lambda d: {k: d.get("REUSE_HOURS", {}).get(k) for k in ("value", "source")}  # noqa: E731
        ok = (r.status_code == 200 and float(pick(mid)["value"]) == 36 and pick(mid)["source"] == "app" and r2.status_code == 200
              and pick(after) == pick(before) and bad.status_code == 400 and unknown.status_code == 400)
        return ok, {"before": pick(before), "saved": pick(mid), "after_reset": pick(after), "invalid": bad.status_code,
                    "not_listed": unknown.status_code}, []
    run.check("P-H5", A, "GET/PUT /api/v2/server-settings", "save REUSE_HOURS=36, read back, reset, then try an invalid "
              "value and a setting that isn't in the list", "saved and shown; reset restores the earlier value; 400 for "
              "the invalid value and for the unlisted setting", s_roundtrip)


# ------------------------------------------------------------------ API sweep: every route, wrong ids, no server errors
def phase_api_sweep(run: Run):
    run.phase = "api-sweep"
    spec = run.api("GET", "/openapi.json").json()
    rows, five, risky_skipped = [], [], []
    for path, ops in sorted(spec["paths"].items()):
        if not path.startswith("/api/"):
            continue
        for method in ops:
            m = method.upper()
            if m not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                continue
            has_param = "{" in path
            if m != "GET" and not has_param:
                risky_skipped.append(f"{m} {path}")       # acts on the workspace as a whole: covered by the workflows
                continue
            url = path
            for seg in [s for s in path.split("/") if s.startswith("{")]:
                name = seg.strip("{}")
                url = url.replace(seg, "pdf" if name == "fmt" else "999999")
            if m == "GET" and path == "/api/v2/stream":
                url += "?run=999999"
            try:
                kw = {"json": {}} if m in ("POST", "PUT", "PATCH") else {}
                r = run.api(m, url, timeout=60, **kw)
                st = r.status_code
            except httpx.HTTPError as e:
                st = f"error {type(e).__name__}"
            rows.append({"method": m, "path": path, "called": url, "status": st})
            if not isinstance(st, int) or st >= 500:
                five.append(f"{m} {url} -> {st}")
    by = {}
    for r in rows:
        by[str(r["status"])] = by.get(str(r["status"]), 0) + 1
    json.dump(rows, open(os.path.join(run.out, "api_sweep.json"), "w"), indent=1)
    run.record(id="P-API1", area="API", entry=f"{len(rows)} operations from /openapi.json",
               steps="call every GET (unknown ids where the path has one) and every POST/PUT/PATCH/DELETE that names an "
                     "object, with an unknown id and an empty body",
               expected="no 5xx and no dropped connection; unknown objects answer 4xx",
               actual={"calls": len(rows), "by_status": by, "server_errors": five[:20],
                       "not_called (whole-workspace actions, covered by workflows)": len(risky_skipped)},
               result="FAIL" if five else "PASS", evidence=["api_sweep.json"])

    def csrf():
        evil = {"Origin": "http://other-site.test"}
        r = httpx.post(run.app + "/api/v2/sites", json={"name": "x", "base_url": "http://good-site.test:8765"},
                       headers=evil, timeout=30)
        r2 = httpx.request("DELETE", run.app + "/api/v2/sites/999999", headers=evil, timeout=30)
        r3 = httpx.get(run.app + "/api/v2/sites", headers={"Host": "rebind.other-site.test"}, timeout=30)
        n = run.sql("select count(*) from sites where name = 'x'")[0][0]
        ok = r.status_code == 403 and r2.status_code == 403 and r3.status_code == 400 and n == "0"
        return ok, {"post_from_other_origin": r.status_code, "delete_from_other_origin": r2.status_code,
                    "other_host_name": r3.status_code, "site_created": n != "0"}, []
    run.check("P-API2", "API", "POST /api/v2/sites, DELETE /api/v2/sites/{id} from another website; GET with another "
              "Host name", "send changes with Origin: another website (what a page elsewhere would send), then a read "
              "under a host name the server doesn't own (DNS rebinding)", "403 for both changes, 400 for the unknown "
              "host name, nothing created", csrf)


# ------------------------------------------------------------------ SSRF guard on an instance without private targets
def phase_ssrf(run: Run, base_env: dict, cwd: str):
    """A second QC instance (own database and data folder) without QC6_ALLOW_PRIVATE_TARGETS: real checks of local,
    private and metadata addresses must fetch nothing. Adding such a site is allowed (the guard is applied to every
    fetch, so a name that resolves elsewhere later is still refused); what is tested is that no request reaches them."""
    run.phase = "security-ssrf"
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    hits: list = []

    class Count(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(f"{self.path} ({self.headers.get('User-Agent', '')[:60]})")
            body = b"<html><head><title>local</title></head><body>local</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Count)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    cport = srv.server_address[1]
    port = 8101
    dbname = "qc6_e2e_ssrf"
    base = run.db.rsplit("/", 1)[0]
    subprocess.run(["psql", base + "/postgres", "-qc", f"DROP DATABASE IF EXISTS {dbname}", "-c", f"CREATE DATABASE {dbname}"],
                   capture_output=True, timeout=60)
    db = f"{base}/{dbname}"
    data = os.path.join(run.out, "ssrf_data")
    # QC6_PORT would win over PORT and start the second instance on the first one's port
    env = {k: v for k, v in base_env.items() if k not in ("QC6_ALLOW_PRIVATE_TARGETS", "QC6_PORT")}
    env.update({"PORT": str(port), "QC6_DATABASE_URL": db, "QC6_DATA_DIR": data, "QC6_NO_BROWSER": "1", "QC6_ENV_FILE": "none"})
    app = f"http://127.0.0.1:{port}"
    log_path = os.path.join(run.out, "ssrf_launcher.log")
    p = start_launcher(env, cwd, log_path)
    try:
        if not until(lambda: answering(app), 90, 0.5):
            run.record(id="P-S1", area="security", entry="second instance", steps="start a second QC instance",
                       expected="it starts", actual=open(log_path).read()[-800:], result="BLOCKED")
            return
        c = httpx.Client(base_url=app, headers=HDR, timeout=60)
        targets = [f"http://127.0.0.1:{cport}/", f"http://localhost:{cport}/", f"http://good-site.test:{cport}/",
                   f"http://0.0.0.0:{cport}/", f"http://[::1]:{cport}/", "http://10.1.2.3/", "http://192.168.0.10/",
                   "http://169.254.169.254/latest/meta-data/"]
        res, runs = {}, {}
        for t in targets:
            r = c.post("/api/v2/sites", json={"name": "Local " + str(len(res)), "base_url": t})
            if r.status_code >= 300:
                res[t] = {"site": r.status_code}
                continue
            sid = r.json().get("id") or r.json().get("site_id")
            r2 = c.post(f"/api/v2/sites/{sid}/checks/urls", json={"text": t, "kind": "coverage"})
            if r2.status_code >= 300:
                res[t] = {"check": r2.status_code, "detail": r2.text[:160]}
                continue
            runs[t] = r2.json().get("run_id") or r2.json().get("id")
        q = lambda sql: subprocess.run(["psql", db, "-tAF", "\t", "-c", sql], capture_output=True, text=True,  # noqa: E731
                                       timeout=60).stdout.strip()
        done = until(lambda: all(q(f"select status from runs where id={rid}") in ("completed", "failed", "partial", "cancelled")
                                 for rid in runs.values()), 300, 1)
        for t, rid in runs.items():
            res[t] = {"run": q(f"select status from runs where id={rid}"),
                      "pages": q(f"select coalesce(string_agg(coalesce(http_status::text,'-')||'/'||coalesce(crawlability,'-'), ','),'') "
                                 f"from pages where run_id={rid}")}
        fetched = [t for t, v in res.items() if "/200" in v.get("pages", "") or v.get("pages", "").startswith("200")]
        ok = bool(done) and not hits and not fetched
        run.record(id="P-S1", area="security", entry="checks of local, private and metadata addresses",
                   steps="on a second instance without QC6_ALLOW_PRIVATE_TARGETS, add a site for each address and run a "
                         "check of it; a local server counts every request it receives",
                   expected="every check ends without fetching; the local server receives no request",
                   actual={"tree": cwd, "by_target": res, "requests_received": len(hits), "request_paths": hits[:10], "fetched": fetched, "all_finished": bool(done)},
                   result="PASS" if ok else "FAIL")
    finally:
        p.send_signal(signal.SIGINT)
        try:
            p.wait(timeout=60)
        except subprocess.TimeoutExpired:
            p.kill()
        srv.shutdown()


# ------------------------------------------------------------------ I: worker killed mid-check; app restarted
def phase_worker_kill(run: Run, port: int):
    run.phase = "workflow-worker"
    A = "worker"
    lp, _, _ = launcher_on(port)
    if not lp:
        run.record(id="P-I1", area=A, entry="worker", steps="find the launcher", expected="found", actual="no launcher",
                   result="BLOCKED")
        return
    sid = run.state.get("site_id")
    urls = [f"http://good-site.test:8765/archive/page-{i:02d}" for i in range(1, 31)]

    def s_kill():
        r = run.api("POST", f"/api/v2/sites/{sid}/runs", json={"kind": "coverage", "options": {"urls": urls, "rate_rps": 2}})
        rid = r.json().get("run_id") or r.json().get("id")
        pages_done = lambda: int((run.run_info(rid).get("progress") or {}).get("pages_done") or 0)  # noqa: E731 - live
        until(lambda: run.run_info(rid).get("status") == "running" and pages_done() >= 3, 120)
        w1 = worker_of(lp)
        done_before, st_before = pages_done(), run.run_info(rid).get("status")
        if st_before != "running" or done_before >= len(urls):
            return False, {"run": rid, "not_mid_check": True, "status": st_before, "pages": done_before}, []
        os.kill(w1, signal.SIGKILL)
        w2 = until(lambda: (worker_of(lp) if worker_of(lp) not in (None, w1) else None), 60)
        final = run.wait_run(rid, timeout=600)
        pages = run.sql(f"select count(*), count(distinct url) from pages where run_id={rid}")[0]
        ev = [e[0] for e in run.sql(f"select kind from run_events where run_id={rid} order by id")] \
            if run.sql("select to_regclass('run_events') is not null")[0][0] == "t" else []
        ok = bool(w2) and final.get("status") == "completed" and pages[0] == pages[1] == str(len(urls))
        return ok, {"run": rid, "worker_killed": w1, "worker_restarted_as": w2, "pages_before_kill": done_before, "status_at_kill": st_before,
                    "status": final.get("status"), "pages": pages[0], "distinct_pages": pages[1], "events": ev[-12:]}, []
    run.check("P-I1", A, "worker killed (SIGKILL) during a check", "start a 30-page check at 2 requests/s, kill the worker "
              "process (SIGKILL) once 3 pages are read, wait", "the launcher starts a new worker; the check is picked up again and completes with every "
              "page exactly once", s_kill)


def phase_restart(run: Run, port: int):
    run.phase = "workflow-worker"
    A = "restart"
    lp, env, cwd = launcher_on(port)
    if not lp:
        run.record(id="P-I2", area=A, entry="restart", steps="find the launcher", expected="found", actual="no launcher",
                   result="BLOCKED")
        return
    q = ("select (select count(*) from sites), (select count(*) from runs), (select count(*) from pages), "
         "(select count(*) from fixes), (select count(*) from reports where status='ready')")
    # a check starts its report package by itself: let packages still being made finish, so "before" counts them
    building = "select count(*) from reports where status in ('queued', 'building')"
    settled = until(lambda: int(run.sql(building)[0][0]) == 0, 180, 1)
    before = run.sql(q)[0]
    wpid = worker_of(lp)
    import psutil
    t = time.time()
    os.kill(lp, signal.SIGINT)                               # Ctrl+C, the documented way to stop the app
    stopped = until(lambda: not psutil.pid_exists(lp) or psutil.Process(lp).status() == psutil.STATUS_ZOMBIE, 60, 0.5)
    stop_s = round(time.time() - t, 1)
    forced = False
    if not stopped:
        os.kill(lp, signal.SIGINT)                           # asked twice: uvicorn stops at once
        forced = not until(lambda: not psutil.pid_exists(lp), 30, 0.5)
        if forced:
            os.kill(lp, signal.SIGKILL)
    worker_left = bool(wpid and psutil.pid_exists(wpid) and psutil.Process(wpid).status() != psutil.STATUS_ZOMBIE)
    run.record(id="P-I2", area=A, entry="Ctrl+C (SIGINT) to the launcher",
               steps="stop the running app the documented way and time it", expected="the app and its worker stop within "
               "60 s", actual={"stopped_within_60s": bool(stopped), "seconds": stop_s, "needed_second_ctrl_c": not stopped,
                               "had_to_kill": forced, "worker_still_running": worker_left},
               result="PASS" if stopped and not worker_left else "FAIL")
    if worker_left:
        os.kill(wpid, signal.SIGTERM)
        until(lambda: not psutil.pid_exists(wpid), 30, 0.5)
    t = time.time()
    p = start_launcher(env, cwd, os.path.join(run.out, "restart_launcher.log"))
    up = until(lambda: answering(run.app), 120, 0.5)
    up_s = round(time.time() - t, 1)
    after = run.sql(q)[0]
    rep = None
    rid = run.state.get("run_id")
    if up and rid:
        lst = run.api("GET", f"/api/v2/runs/{rid}/reports").json().get("reports") or []
        ready = [x for x in lst if x.get("status") == "ready"]
        if ready:
            d = run.api("GET", f"/api/v2/reports/{ready[0]['id']}/download", timeout=120)
            rep = {"kind": ready[0].get("kind"), "status": d.status_code, "bytes": len(d.content)}
    ok = bool(up) and before == after and (rep is None or rep["status"] == 200)
    run.record(id="P-I3", area=A, entry="start again after a stop", steps="start the launcher again with the same "
               "database and data folder; compare sites, checks, pages, fixes and ready reports; download a report made "
               "before the restart", expected="everything is still there and the old report downloads",
               actual={"started": bool(up), "seconds_to_answer": up_s, "before": before, "after": after,
                       "reports_settled_before_stop": bool(settled),
                       "report_download": rep, "launcher_pid": p.pid},
               result="PASS" if ok else "FAIL")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--phase", action="append", required=True)
    ap.add_argument("--pass-no", type=int, default=1)
    ap.add_argument("--db", default=os.environ.get("QC6_DATABASE_URL", ""))
    ap.add_argument("--ssrf-tree", default="", help="source tree to start the second instance from (default: --app's)")
    a = ap.parse_args()
    run = Run(a.app, a.out, a.pass_no, a.db)
    port = int(a.app.rsplit(":", 1)[1].strip("/"))
    _, env, cwd = launcher_on(port)
    for ph in a.phase:
        t = time.time()
        try:
            {"mail": lambda: phase_mail(run), "server-settings": lambda: phase_server_settings(run),
             "api-sweep": lambda: phase_api_sweep(run), "ssrf": lambda: phase_ssrf(run, dict(env or os.environ), a.ssrf_tree or cwd or ROOT),
             "worker-kill": lambda: phase_worker_kill(run, port), "restart": lambda: phase_restart(run, port)}[ph]()
        except Exception as e:                                   # a crashed phase is a FAIL, never silence
            import traceback
            run.record(id=f"PHASE-{ph}", area="programme", entry=ph, steps="run the phase", expected="phase completes",
                       actual=f"{type(e).__name__}: {e}\n{traceback.format_exc()[-1500:]}", result="FAIL")
        print(f"\n[{ph}] {time.time() - t:.0f}s", flush=True)
    print(json.dumps(run.counts))


if __name__ == "__main__":
    main()
