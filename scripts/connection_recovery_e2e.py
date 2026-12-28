"""Connection-loss recovery on the real local app: actual outages, not mocks (docs/connection-recovery/).

Starts QC with its launcher (web app + worker processes) against an isolated PostgreSQL that this script really stops
and starts, runs checks of local fixture sites, and records what happened: when the check paused, how reconnecting
went, when it resumed, and whether its data equals a check without an outage.

    python scripts/connection_recovery_e2e.py --out <dir> --site http://good-site.test:8765 --site2 http://faulty-site.test:8765 \\
        --dsn postgresql://postgres@127.0.0.1:5441/qc6_conn --db-stop "<command>" --db-start "<command>" [--scenario A,B,C,D,E]

  A  normal recovery: outage of ~20 s during the page check
  B  extended outage across several retry intervals (~150 s)
  C  restart while paused: the database stops, QC (web app and worker) is stopped and started again while it is
     still away, then the database comes back
  D  data integrity: a check with an outage against a control check of the same site without one
  E  several operations: two workers, two sites' checks paused by one outage, each resumes exactly once

The database commands are given by the caller (pg_ctl, a service manager, docker stop/start ...); nothing here needs a
password. Use only an isolated, disposable database. Results: <out>/results.json and <out>/shots/*.png.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shlex
import signal
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional

import httpx

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TERMINAL = ("completed", "failed", "cancelled")
PARTIAL: Dict[str, Any] = {}          # what the running scenario has recorded so far (kept if a later step fails)


def now() -> float:
    return time.time()


class App:
    def __init__(self, a, workers: int = 1):
        self.a, self.workers = a, workers
        self.base = f"http://127.0.0.1:{a.port}"
        self.proc: Optional[subprocess.Popen] = None
        self.log_path = os.path.join(a.out, "launcher.log")
        self.c = httpx.Client(base_url=self.base, timeout=15, headers={"X-QC-Requested-With": "qc6"})

    def env(self) -> Dict[str, str]:
        e = dict(os.environ)
        e.update({"QC6_ENV_FILE": "none", "QC6_DATABASE_URL": self.a.dsn, "QC6_DATA_DIR": self.a.data, "PORT": str(self.a.port),
                  "QC6_NO_BROWSER": "1", "QC6_ALLOW_PRIVATE_TARGETS": "true", "QC6_WORKER_PROCESSES": str(self.workers),
                  "PYTHONUNBUFFERED": "1"})
        return e

    def start(self, wait_ready: bool = True) -> None:
        log = open(self.log_path, "a", encoding="utf-8")
        log.write(f"\n===== start {time.strftime('%H:%M:%S')} workers={self.workers}\n")
        log.flush()
        self.proc = subprocess.Popen([sys.executable, "-m", "qc6.launcher"], cwd=HERE, env=self.env(), stdout=log,
                                     stderr=subprocess.STDOUT, start_new_session=True)
        if wait_ready:
            self.wait_ready()

    def wait_ready(self, timeout: float = 120) -> None:
        t = now()
        while now() - t < timeout:
            try:
                if self.c.get("/api/v2/system/connection").json().get("database") == "ok":
                    return
            except (httpx.HTTPError, ValueError):
                pass
            time.sleep(0.5)
        raise RuntimeError("QC did not start")

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            os.killpg(self.proc.pid, signal.SIGINT)        # as Ctrl+C in the launcher window
            try:
                self.proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, signal.SIGKILL)
                self.proc.wait(timeout=10)
        self.proc = None

    def api(self, method: str, path: str, **kw) -> httpx.Response:
        return self.c.request(method, path, **kw)

    def connection(self) -> Dict[str, Any]:
        try:
            return self.c.get("/api/v2/system/connection").json()
        except (httpx.HTTPError, ValueError):
            return {"database": "web app not answering", "operations": []}


def sh(cmd: str) -> None:
    subprocess.run(shlex.split(cmd), check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def sql(dsn: str, q: str, *args) -> List[Dict[str, Any]]:
    import asyncpg

    async def go():
        c = await asyncpg.connect(dsn)
        try:
            return [dict(r) for r in await c.fetch(q, *args)]
        finally:
            await c.close()
    # in a thread of its own: Playwright's sync API keeps an event loop running in this one
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(1) as ex:
        return ex.submit(asyncio.run, go()).result()


def facts(dsn: str, rid: int) -> Dict[str, Any]:
    run = sql(dsn, "SELECT status, attempts, error, progress->'connection' AS conn, started_at, finished_at FROM runs WHERE id = $1", rid)[0]
    conn = run["conn"]
    if isinstance(conn, str):
        conn = json.loads(conn)
    pages = sql(dsn, "SELECT url, http_status FROM pages WHERE run_id = $1 ORDER BY url", rid)
    findings = sql(dsn, """SELECT f.rule, x.page_url, x.subject FROM findings x JOIN fixes f ON f.id = x.fix_id
                           WHERE x.run_id = $1 ORDER BY 1, 2, 3""", rid)
    dup_pages = sql(dsn, "SELECT count(*) AS n FROM (SELECT url FROM pages WHERE run_id = $1 GROUP BY url HAVING count(*) > 1) d", rid)[0]["n"]
    dup_findings = sql(dsn, """SELECT count(*) AS n FROM (SELECT fix_id, page_url, subject FROM findings WHERE run_id = $1
                                GROUP BY 1, 2, 3 HAVING count(*) > 1) d""", rid)[0]["n"]
    events = sql(dsn, "SELECT kind, created_at FROM run_events WHERE run_id = $1 ORDER BY id", rid)
    reports = sql(dsn, "SELECT kind, status, size_bytes FROM reports WHERE run_id = $1 ORDER BY id", rid)
    return {"run": rid, "status": run["status"], "attempts": run["attempts"], "error": run["error"],
            "seconds": (run["finished_at"] - run["started_at"]).total_seconds() if run["finished_at"] and run["started_at"] else None,
            "connection": conn, "pages": len(pages), "pages_by_status": _count(p["http_status"] for p in pages),
            "page_set": [(p["url"], p["http_status"]) for p in pages], "findings": len(findings),
            "finding_set": [tuple(f.values()) for f in findings], "duplicate_pages": dup_pages, "duplicate_findings": dup_findings,
            "event_kinds": _count(e["kind"] for e in events), "reports": reports}


def _count(xs) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for x in xs:
        out[str(x)] = out.get(str(x), 0) + 1
    return out


def add_site(app: App, name: str, base: str) -> int:
    r = app.api("POST", "/api/v2/sites", json={"name": name, "base_url": base, "settings": {"rate_rps": 3, "visitors": 2}})
    if r.status_code == 409:                              # already there from an earlier scenario
        sites = app.api("GET", "/api/v2/sites").json()["sites"]
        return next(s["id"] for s in sites if s["name"] == name)
    r.raise_for_status()
    j = r.json()
    return j.get("id") or j.get("site", {}).get("id") or j["site_id"]


def start_check(app: App, sid: int) -> int:
    r = app.api("POST", f"/api/v2/sites/{sid}/runs", json={"kind": "full", "options": {"rate_rps": 3}})
    r.raise_for_status()
    j = r.json()
    return j.get("id") or j.get("run_id") or j["run"]["id"]


def run_info(app: App, rid: int) -> Dict[str, Any]:
    j = app.api("GET", f"/api/v2/runs/{rid}").json()
    return j.get("run", j)


def wait_for(pred, timeout: float, every: float = 0.5, what: str = ""):
    t = now()
    while now() - t < timeout:
        try:
            v = pred()
        except (httpx.HTTPError, ValueError, KeyError):
            v = None
        if v:
            return v
        time.sleep(every)
    raise TimeoutError(f"timed out waiting for {what}")


def wait_pages(app: App, rid: int, n: int, timeout: float = 300) -> None:
    wait_for(lambda: int((run_info(app, rid).get("progress") or {}).get("pages_done") or 0) >= n, timeout, what=f"{n} pages")


def wait_done(app: App, rid: int, timeout: float = 900) -> str:
    return wait_for(lambda: (lambda s: s if s in TERMINAL else None)(run_info(app, rid).get("status")), timeout, 1, f"check {rid} to end")


def paused_entry(app: App, rid: Optional[int] = None) -> Optional[Dict[str, Any]]:
    for o in app.connection().get("operations") or []:
        if o.get("state") in ("PAUSED_CONNECTION_LOST", "RECONNECTING") and (rid is None or (o.get("operation") or {}).get("id") == rid):
            return o
    return None


class Outage:
    """Stops the database, watches QC while it is away, starts it again; times everything."""

    def __init__(self, a, app: App):
        self.a, self.app = a, app
        self.rec: Dict[str, Any] = {}
        PARTIAL["rec"] = self.rec

    def __enter__(self):
        self.rec["stopped_at"] = now()
        sh(self.a.db_stop)
        return self

    def watch(self, rid: Optional[int], hold_s: float, shots: Optional[List[str]] = None, browser=None) -> None:
        t0 = self.rec["stopped_at"]
        e = wait_for(lambda: paused_entry(self.app, rid), 180, 0.5, "the pause")
        self.rec["paused_seen_after_s"] = round(now() - t0, 1)
        self.rec["paused_entry"] = e
        r = self.app.api("GET", "/api/v2/sites")
        self.rec["api_during_outage"] = {"status": r.status_code, "code": (r.json() or {}).get("code") if r.headers.get("content-type", "").endswith("json") else None,
                                         "retry_after": r.headers.get("retry-after")}
        if browser and shots:
            for s in shots:
                browser.shot(s)
        attempts = []
        while now() - t0 < hold_s:
            p = paused_entry(self.app, rid) or {}
            if p.get("attempts") and (not attempts or attempts[-1][1] != p["attempts"]):
                attempts.append((round(now() - t0, 1), p["attempts"]))
            time.sleep(1)
        self.rec["attempts_seen"] = attempts
        self.rec["run_status_during_outage"] = None

    def __exit__(self, *exc):
        sh(self.a.db_start)
        self.rec["started_at"] = now()
        self.rec["outage_s"] = round(self.rec["started_at"] - self.rec["stopped_at"], 1)
        return False


def restored_after(app: App, rid: int, rec: Dict[str, Any], timeout: float = 240) -> None:
    """Seconds from the database start until the check is running again (its paused entry is gone)."""
    wait_for(lambda: paused_entry(app, rid) is None and run_info(app, rid).get("status") in ("running", "completed", "queued"),
             timeout, 0.5, "the check to resume")
    rec["resumed_seen_after_s"] = round(now() - rec["started_at"], 1)


class Shots:
    def __init__(self, a, app: App):
        from playwright.sync_api import sync_playwright
        self.pw = sync_playwright().start()
        self.b = self.pw.chromium.launch()
        self.page = self.b.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=1)
        self.dir = os.path.join(a.out, "shots")
        os.makedirs(self.dir, exist_ok=True)
        self.app = app

    def open(self, hash_: str) -> None:
        self.page.goto(f"{self.app.base}/#/{hash_}")
        self.page.wait_for_load_state("networkidle")

    def shot(self, name: str) -> None:
        self.page.wait_for_selector(".conn-banner", timeout=60_000)
        time.sleep(1)
        self.page.screenshot(path=os.path.join(self.dir, f"{name}.png"), full_page=False)

    def text(self, sel: str) -> str:
        return self.page.locator(sel).first.inner_text(timeout=60_000)

    def close(self) -> None:
        self.b.close()
        self.pw.stop()


def pick_site(shots: Shots, sid: int) -> None:
    shots.page.goto(f"{shots.app.base}/")                  # localStorage belongs to the app's own page
    shots.page.evaluate(f"localStorage.setItem('qc6-site', '{sid}')")


# ---------------------------------------------------------------- scenarios
def scenario_a(a, app: App, sid: int, shots: Shots) -> Dict[str, Any]:
    rid = start_check(app, sid)
    wait_pages(app, rid, 5)
    pick_site(shots, sid)
    shots.open(f"live?run={rid}")
    with Outage(a, app) as o:
        o.watch(rid, hold_s=20, shots=["A-banner-and-live-while-paused"], browser=shots)
        o.rec["live_text_while_paused"] = shots.text(".live-of") + " | " + shots.text(".lede")
        o.rec["pause_button_while_paused"] = shots.page.get_by_role("button", name="Pause").count()
        o.rec["resume_button_while_paused"] = shots.page.get_by_role("button", name="Resume").count()
    restored_after(app, rid, o.rec)
    try:
        shots.page.wait_for_selector(".conn-banner.restored", timeout=20_000)
        shots.page.screenshot(path=os.path.join(shots.dir, "A-restored.png"))
        o.rec["restored_banner_shown"] = True
    except Exception:                                   # noqa: BLE001 - recorded, not hidden
        o.rec["restored_banner_shown"] = False
    o.rec["final_status"] = wait_done(app, rid)
    o.rec["facts"] = facts(a.dsn, rid)
    shots.open(f"live?run={rid}")
    t0 = time.monotonic()
    try:                                                # the Live view must show the finished state by itself
        shots.page.get_by_text("Completed", exact=True).first.wait_for(timeout=30000)
        o.rec["live_shows_completed_after_s"] = round(time.monotonic() - t0, 1)
    except Exception:                                   # noqa: BLE001 - recorded, not hidden
        o.rec["live_shows_completed_after_s"] = None
    shots.page.screenshot(path=os.path.join(shots.dir, "A-finished.png"))
    return o.rec


def scenario_b(a, app: App, sid: int) -> Dict[str, Any]:
    rid = start_check(app, sid)
    wait_pages(app, rid, 3)
    with Outage(a, app) as o:
        o.watch(rid, hold_s=a.long_outage)
        o.rec["run_status_in_status_file"] = (paused_entry(app, rid) or {}).get("state")
    restored_after(app, rid, o.rec)
    o.rec["final_status"] = wait_done(app, rid)
    o.rec["facts"] = facts(a.dsn, rid)
    gaps = [round(b[0] - x[0], 1) for x, b in zip(o.rec["attempts_seen"], o.rec["attempts_seen"][1:])]
    o.rec["gaps_between_attempts_s"] = gaps
    return o.rec


def scenario_c(a, app: App, sid: int) -> Dict[str, Any]:
    rid = start_check(app, sid)
    wait_pages(app, rid, 5)
    rec: Dict[str, Any] = {}
    PARTIAL["rec"] = rec
    rec["stopped_at"] = now()
    sh(a.db_stop)
    rec["paused_entry"] = wait_for(lambda: paused_entry(app, rid), 180, 0.5, "the pause")
    status_files = os.listdir(os.path.join(a.data, "status"))
    rec["status_files_while_paused"] = status_files
    rec["coverage_file_kept"] = os.path.exists(os.path.join(a.data, "runs", str(rid), "coverage.db"))
    app.stop()                                          # QC stopped while the database is away
    rec["qc_stopped_after_s"] = round(now() - rec["stopped_at"], 1)
    app.start(wait_ready=False)                         # ... and started again while it is still away
    time.sleep(12)
    with open(app.log_path, encoding="utf-8") as f:
        tail = f.read()[-4000:]
    rec["launcher_waits_for_database"] = "waits for the database" in tail
    rec["launcher_still_running"] = app.proc.poll() is None
    sh(a.db_start)
    rec["started_at"] = now()
    rec["outage_s"] = round(rec["started_at"] - rec["stopped_at"], 1)
    app.wait_ready(180)
    rec["qc_ready_after_db_s"] = round(now() - rec["started_at"], 1)
    rec["final_status"] = wait_done(app, rid, 1200)
    rec["completed_after_db_s"] = round(now() - rec["started_at"], 1)
    rec["facts"] = facts(a.dsn, rid)
    return rec


def scenario_d(a, app: App, sid: int) -> Dict[str, Any]:
    control = start_check(app, sid)
    wait_done(app, control)
    fc = facts(a.dsn, control)
    rid = start_check(app, sid)
    wait_pages(app, rid, 6)
    with Outage(a, app) as o:
        o.watch(rid, hold_s=15)
    restored_after(app, rid, o.rec)
    wait_done(app, rid)
    fo = facts(a.dsn, rid)
    ps_c, ps_o = set(map(tuple, fc["page_set"])), set(map(tuple, fo["page_set"]))
    fs_c, fs_o = set(map(tuple, fc["finding_set"])), set(map(tuple, fo["finding_set"]))
    o.rec.update(control=_short(fc), outage=_short(fo),
                 pages_only_in_control=sorted(ps_c - ps_o), pages_only_after_outage=sorted(ps_o - ps_c),
                 findings_only_in_control=sorted(fs_c - fs_o)[:50], findings_only_after_outage=sorted(fs_o - fs_c)[:50],
                 same_pages=ps_c == ps_o, same_findings=fs_c == fs_o)
    return o.rec


def scenario_e(a, app: App, sid1: int, sid2: int) -> Dict[str, Any]:
    r1, r2 = start_check(app, sid1), start_check(app, sid2)
    wait_pages(app, r1, 3)
    wait_pages(app, r2, 3)
    with Outage(a, app) as o:
        o.rec["running_before"] = [run_info(app, r)["status"] for r in (r1, r2)]
        o.watch(None, hold_s=25)
        o.rec["paused_operations"] = [(x.get("operation") or {}).get("id") for x in app.connection().get("operations") or []]
    for r in (r1, r2):
        wait_done(app, r)
    o.rec["facts"] = [_short(facts(a.dsn, r)) for r in (r1, r2)]
    return o.rec


def settle_after_failure(a, app: App) -> None:
    """After a failed scenario: the database back, and no check left running into the next scenario."""
    try:
        sh(a.db_start)
    except Exception:                                  # noqa: BLE001 - already running
        pass
    try:
        app.wait_ready(120)
        for r in sql(a.dsn, "SELECT id FROM runs WHERE status NOT IN ('completed', 'failed', 'cancelled')"):
            wait_done(app, r["id"], 900)
    except Exception as e:                             # noqa: BLE001
        print(f"could not settle after a failure: {e}", flush=True)


def _short(f: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in f.items() if k not in ("page_set", "finding_set")}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True)
    p.add_argument("--data", required=True)
    p.add_argument("--dsn", required=True)
    p.add_argument("--port", type=int, default=8094)
    p.add_argument("--site", required=True)
    p.add_argument("--site2", required=True)
    p.add_argument("--db-stop", required=True)
    p.add_argument("--db-start", required=True)
    p.add_argument("--scenario", default="A,B,C,D,E")
    p.add_argument("--long-outage", type=float, default=150)
    a = p.parse_args()
    os.makedirs(a.out, exist_ok=True)
    results_path = os.path.join(a.out, "results.json")
    results: Dict[str, Any] = json.load(open(results_path)) if os.path.exists(results_path) else {}
    want = [s.strip().upper() for s in a.scenario.split(",") if s.strip()]

    def save():
        with open(results_path, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2, default=str)

    single = [s for s in want if s in "ABCD"]
    if single:
        app = App(a, workers=1)
        app.start()
        sid = add_site(app, "Fixture A", a.site)
        shots = Shots(a, app) if "A" in single else None
        try:
            for s in single:
                print(f"[{time.strftime('%H:%M:%S')}] scenario {s}", flush=True)
                PARTIAL.clear()
                t = now()
                try:
                    rec = {"A": lambda: scenario_a(a, app, sid, shots), "B": lambda: scenario_b(a, app, sid),
                           "C": lambda: scenario_c(a, app, sid), "D": lambda: scenario_d(a, app, sid)}[s]()
                    rec["error"] = None
                except Exception as e:                 # noqa: BLE001 - recorded as a failure, never hidden
                    rec = {"error": f"{type(e).__name__}: {e}", "partial": dict(PARTIAL.get("rec") or {})}
                    settle_after_failure(a, app)
                rec["scenario_seconds"] = round(now() - t, 1)
                results[s] = rec
                save()
        finally:
            try:
                if shots:
                    shots.close()
            finally:
                app.stop()
    if "E" in want:
        app = App(a, workers=2)
        app.start()
        s1, s2 = add_site(app, "Fixture A", a.site), add_site(app, "Fixture B", a.site2)
        print(f"[{time.strftime('%H:%M:%S')}] scenario E", flush=True)
        t = now()
        try:
            rec = scenario_e(a, app, s1, s2)
            rec["error"] = None
        except Exception as e:                         # noqa: BLE001
            rec = {"error": f"{type(e).__name__}: {e}", "partial": dict(PARTIAL.get("rec") or {})}
            settle_after_failure(a, app)
        rec["scenario_seconds"] = round(now() - t, 1)
        results["E"] = rec
        save()
        app.stop()
    print(json.dumps({k: {"error": v.get("error"), "final": v.get("final_status")} for k, v in results.items()}, indent=1))


if __name__ == "__main__":
    main()
