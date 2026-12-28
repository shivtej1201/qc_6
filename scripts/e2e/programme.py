"""E2E programme: drives a running QC app (started the documented way) in Chromium and over HTTP.

    python scripts/e2e/programme.py --app http://127.0.0.1:8093 --out OUTDIR --phase routes [--phase ...] [--pass-no 1]

Nothing here talks to a public website: the app crawls the local fixture sites (scripts/e2e/fixture_sites.py and the
test suite's FixtureSite / SpiderSite). Every check appends one JSON line to OUTDIR/results.jsonl:
    id, phase, area, entry, steps, expected, actual, result (PASS / FAIL / BLOCKED / NOT APPLICABLE), evidence,
    console (browser console errors and uncaught page errors), network (failed requests and HTTP >= 400), ms, pass_no
A FAIL also saves a screenshot. Phases share state through OUTDIR/state.json (site, run and fix ids).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
import traceback
from urllib.parse import quote

import subprocess

import httpx

VIEWPORTS = {"desktop": (1366, 900), "tablet": (820, 1180), "phone": (390, 844)}
HDR = {"X-QC-Requested-With": "qc6"}


class Run:
    def __init__(self, app: str, out: str, pass_no: int, db: str = "", content: str = "", fixture_port: int = 8765):
        self.app, self.out, self.pass_no, self.db = app.rstrip("/"), out, pass_no, db
        self.content, self.fport = content.rstrip("/"), fixture_port
        os.makedirs(os.path.join(out, "shots"), exist_ok=True)
        self.results = open(os.path.join(out, "results.jsonl"), "a", encoding="utf-8")
        self.state_path = os.path.join(out, "state.json")
        self.state = json.load(open(self.state_path)) if os.path.exists(self.state_path) else {}
        self.http = httpx.Client(base_url=self.app, headers=HDR, timeout=120)
        self.phase = ""
        self.counts = {"PASS": 0, "FAIL": 0, "BLOCKED": 0, "NOT APPLICABLE": 0}

    def save_state(self):
        json.dump(self.state, open(self.state_path, "w"), indent=1)

    def record(self, **r):
        r.setdefault("phase", self.phase)
        r["pass_no"] = self.pass_no
        r["at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        self.counts[r["result"]] = self.counts.get(r["result"], 0) + 1
        self.results.write(json.dumps(r, ensure_ascii=False) + "\n")
        self.results.flush()
        mark = {"PASS": ".", "FAIL": "F", "BLOCKED": "B"}.get(r["result"], "n")
        print(mark if r["result"] == "PASS" else f"\n{r['result']} {r['id']}: {str(r.get('actual'))[:300]}", end="", flush=True)

    def sql(self, q: str) -> list:
        """Read-only database check (psql, tab-separated rows)."""
        out = subprocess.run(["psql", self.db, "-tAF", "\t", "-c", q], capture_output=True, text=True, timeout=60)
        if out.returncode:
            raise RuntimeError(out.stderr.strip())
        return [line.split("\t") for line in out.stdout.strip().splitlines() if line]

    def fx(self, host: str) -> str:
        return f"http://{host}:{self.fport}"

    def check(self, id: str, area: str, entry: str, steps: str, expected: str, fn, br=None, page=None):
        """Run fn() -> (ok, actual, evidence list); record PASS/FAIL; an exception is a FAIL with its message."""
        if br:
            br.reset()
        t = time.time()
        try:
            ok, actual, ev = fn()
        except Exception as e:
            ok, actual, ev = False, f"{type(e).__name__}: {e} | {traceback.format_exc()[-600:]}", []
        if not ok and br and page is not None:
            ev = list(ev) + [br.shot(page, f"FAIL_{id}")]
        res = "PASS" if ok is True else ("BLOCKED" if ok == "BLOCKED" else ("NOT APPLICABLE" if ok == "NA" else "FAIL"))
        self.record(id=id, area=area, entry=entry, steps=steps, expected=expected, actual=actual, result=res, evidence=ev,
                    console=br.bucket["console"] if br else [], network=br.bucket["network"] if br else [],
                    ms=int((time.time() - t) * 1000))
        return ok is True

    # -------------------------------------------------------------- API helpers
    def api(self, method: str, path: str, **kw) -> httpx.Response:
        return self.http.request(method, path, **kw)

    def api_raw(self, url: str) -> httpx.Response:
        return httpx.get(url, timeout=30)

    def run_info(self, run_id: int) -> dict:
        j = self.api("GET", f"/api/v2/runs/{run_id}").json()
        return j.get("run", j)

    def wait_run(self, run_id: int, timeout: float = 600, until=("completed", "failed", "cancelled", "partial")) -> dict:
        t = time.time()
        while time.time() - t < timeout:
            r = self.run_info(run_id)
            if r.get("status") in until:
                return r
            time.sleep(1)
        raise TimeoutError(f"run {run_id} still {r.get('status')} after {timeout}s")


class Browser:
    """One Chromium; one context per viewport; console / page errors / failed requests / HTTP >= 400 per check."""

    def __init__(self, pw, run: Run):
        self.run = run
        self.b = pw.chromium.launch()
        self.ctx, self.pages = {}, {}
        self.bucket = {"console": [], "network": []}
        for name, (w, h) in VIEWPORTS.items():
            ctx = self.b.new_context(viewport={"width": w, "height": h}, has_touch=w < 800, accept_downloads=True)
            page = ctx.new_page()
            page.on("console", lambda m: m.type == "error" and self.bucket["console"].append(m.text[:300]))
            page.on("pageerror", lambda e: self.bucket["console"].append("pageerror: " + str(e)[:300]))
            page.on("requestfailed", lambda q: (q.failure or "") != "net::ERR_ABORTED" and
                    self.bucket["network"].append(f"failed {q.method} {q.url[len(run.app):][:160]} {q.failure}"))
            page.on("response", lambda r: r.status >= 400 and
                    self.bucket["network"].append(f"{r.status} {r.request.method} {r.url[len(run.app):][:160]}"))
            self.ctx[name], self.pages[name] = ctx, page

    def reset(self):
        self.bucket = {"console": [], "network": []}

    def shot(self, page, name: str) -> str:
        p = os.path.join(self.run.out, "shots", re.sub(r"[^A-Za-z0-9_.-]+", "_", name)[:120] + ".png")
        try:
            page.screenshot(path=p, full_page=False)
        except Exception:
            return ""
        return os.path.relpath(p, self.run.out)

    def close(self):
        self.b.close()


STATE_JS = """() => {
  const main = document.querySelector('main');
  const vis = (e) => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  return {
    hash: location.hash,
    h1: [...document.querySelectorAll('h1')].filter(vis).map(h => h.textContent.trim()),
    title: document.title,
    main_text: main ? main.innerText.trim().length : -1,
    skeleton: !!document.querySelector('main .skeleton, main [aria-busy="true"]'),
    errorbox: [...document.querySelectorAll('main .error-box, main [role="alert"]')].map(e => e.innerText.trim().slice(0, 160)),
    overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
  };
}"""


def settle(page, timeout_ms: int = 20000):
    """Wait for the screen to be ready: an h1, no network for 500 ms, no skeleton (state waits, no fixed sleeps)."""
    try:
        page.wait_for_selector("h1", state="visible", timeout=timeout_ms)
    except Exception:
        pass
    try:
        page.wait_for_load_state("networkidle", timeout=timeout_ms)
    except Exception:
        pass
    # a hash change keeps the document, so the previous screen's h1 is there for the first few dozen milliseconds
    # (measured: the new heading is up within 51 ms): the screen counts as settled once its h1 has stayed the same
    # over two readings 200 ms apart, with no skeleton
    t = time.time()
    last = None
    while time.time() - t < timeout_ms / 1000:
        s = page.evaluate(STATE_JS)
        if not s["skeleton"] and last is not None and s["h1"] == last["h1"] and s["hash"] == last["hash"]:
            return s
        last = s
        page.wait_for_timeout(200)
    return page.evaluate(STATE_JS)


def judge(state: dict, bucket: dict, allow_status=()) -> list:
    """Problems with a screen as a user meets it. allow_status: HTTP codes that are the expected answer (e.g. 404)."""
    p = []
    if not state["h1"] or not any(state["h1"]):
        p.append("no visible h1")
    if state["main_text"] <= 0:
        p.append("blank main area")
    if state["skeleton"]:
        p.append("still loading after 20 s")
    if state["overflow"] > 0:
        p.append(f"page scrolls sideways by {state['overflow']}px")
    bad_net = [n for n in bucket["network"] if not any(n.startswith(f"{c} ") for c in allow_status)]
    if bad_net:
        p.append("network: " + "; ".join(bad_net[:5]))
    allowed_console = [f"status of {c}" for c in allow_status]
    bad_con = [c for c in bucket["console"] if not any(a in c for a in allowed_console)]
    if bad_con:
        p.append("console: " + "; ".join(bad_con[:5]))
    return p


# ------------------------------------------------------------------ phase: frontend routes
def route_list(run: Run, br: Browser) -> list:
    """The screens as the app itself lists them (the side menu), plus the hidden ones and deep links with parameters."""
    page = br.pages["desktop"]
    page.goto(f"{run.app}/#/today")
    settle(page)
    nav = page.evaluate("""() => [...document.querySelectorAll('.rail nav a.nav')].map(a =>
        [a.getAttribute('href').replace('#/', ''), (a.querySelector('.nav-text') || a).textContent.trim()])""")
    routes = [(h, f"menu: {label}") for h, label in nav]
    routes += [("design", "hidden: design system (menu: Settings group)"), ("account", "hidden: account (local sign-in only)")]
    st = run.state
    if st.get("site_id"):
        sid = st["site_id"]
        for tab in ("overview", "history", "settings", "danger"):
            routes.append((f"site?id={sid}&tab={tab}", f"site tab {tab}"))
        if st.get("page_url"):
            routes.append((f"page?url={quote(st['page_url'], safe='')}", "deep link: page detail"))
        if st.get("run_id"):
            rid = st["run_id"]
            for v in ("live", "reports", "seo", "sitemaps", "queue"):     # journeys?run= takes a journey run, not a check
                routes.append((f"{v}?run={rid}", f"deep link: {v} for a check"))
        if st.get("fix_id"):
            routes.append((f"fixes?fix={st['fix_id']}", "deep link: one problem"))
        for v, q in (("fixes", "view=done"), ("fixes", "layout=list"), ("pages", "tab=compare"), ("links", "d=links&f=broken"),
                     ("tickets", "view=internal"), ("growth", "tab=queries"), ("custom", "tab=extract"), ("sitemaps", "show=all")):
            routes.append((f"{v}?{q}", f"deep link: {v} {q}"))
    seen, out = set(), []
    for r in routes:
        if r[0] not in seen:
            seen.add(r[0])
            out.append(r)
    return out


INVALID = [("site?id=999999", "unknown site id"), ("site?id=abc", "non-numeric site id"),
           ("page?url=http%3A%2F%2Fnot-crawled.test%2Fx", "a page that was never checked"),
           ("live?run=999999", "unknown check id"), ("reports?run=999999", "unknown check id"),
           ("seo?run=999999", "unknown check id"), ("sitemaps?run=999999", "unknown check id"),
           ("queue?run=999999", "unknown check id"), ("journeys?run=999999", "unknown check id"),
           ("fixes?fix=999999", "unknown problem id"), ("start?job=999999", "unknown list id"),
           ("no-such-screen", "unknown screen"), ("reset?token=x", "reset link outside local sign-in"),
           ("verify?token=x", "sign-up link outside local sign-in")]


def phase_routes(run: Run, br: Browser, label: str):
    run.phase = f"routes-{label}"
    routes = route_list(run, br)
    run.state.setdefault("route_inventory", {})[label] = routes
    run.save_state()
    for vp, page in br.pages.items():
        for route, what in routes:
            br.reset()
            t = time.time()
            page.goto(f"{run.app}/#/{route}")
            s1 = settle(page)
            probs = judge(s1, br.bucket)
            shot = br.shot(page, f"{label}_{vp}_{route}")
            br.reset()
            page.reload()
            s2 = settle(page)
            p2 = judge(s2, br.bucket)
            if p2:
                probs.append("after refresh: " + "; ".join(p2))
            if s2["h1"] != s1["h1"]:
                probs.append(f"refresh changed the screen: {s1['h1']} -> {s2['h1']}")
            run.record(id=f"R-{label}-{vp}-{route}", area="frontend route", entry=f"#/{route}", steps=f"open directly at {vp} "
                       f"{VIEWPORTS[vp][0]}px, then refresh", expected="screen renders with its heading; no errors; no sideways scroll",
                       actual={"what": what, "h1": s1["h1"], "title": s1["title"], "hash": s1["hash"], "errorbox": s1["errorbox"],
                               "problems": probs}, result="FAIL" if probs else "PASS", evidence=[shot],
                       console=br.bucket["console"], network=br.bucket["network"], ms=int((time.time() - t) * 1000))
    # invalid identifiers and unknown screens (desktop and phone)
    for vp in ("desktop", "phone"):
        page = br.pages[vp]
        for route, what in INVALID:
            br.reset()
            page.goto(f"{run.app}/#/{route}")
            s = settle(page)
            probs = judge(s, br.bucket, allow_status=(404, 422))
            shot = br.shot(page, f"{label}_{vp}_invalid_{route}")
            run.record(id=f"RI-{label}-{vp}-{route}", area="frontend route (invalid input)", entry=f"#/{route}",
                       steps=f"open directly at {vp}", expected="a screen with a heading or an explanation; no crash, no blank page, no 5xx",
                       actual={"what": what, "h1": s["h1"], "hash": s["hash"], "errorbox": s["errorbox"], "problems": probs},
                       result="FAIL" if probs else "PASS", evidence=[shot], console=br.bucket["console"], network=br.bucket["network"])
    # navigation through the app, and back / forward
    page = br.pages["desktop"]
    page.goto(f"{run.app}/#/today")
    settle(page)
    links = page.evaluate("""() => [...document.querySelectorAll('.rail nav a.nav')].map(a => a.getAttribute('href'))""")
    visited = []
    for href in links:
        br.reset()
        page.locator(f'.rail nav a.nav[href="{href}"]').first.click()
        s = settle(page)
        probs = judge(s, br.bucket)
        if not s["hash"].startswith(href.split("?")[0]):
            probs.append(f"menu link {href} landed on {s['hash']}")
        visited.append((href, s["h1"]))
        run.record(id=f"RN-{label}-{href}", area="navigation", entry=href, steps="click the side-menu entry",
                   expected="address changes to the entry and its screen renders", actual={"h1": s["h1"], "hash": s["hash"],
                   "problems": probs}, result="FAIL" if probs else "PASS", console=br.bucket["console"], network=br.bucket["network"])
    probs = []
    for i in range(len(visited) - 1, max(len(visited) - 6, 0), -1):
        page.go_back()
        s = settle(page)
        if s["h1"] != visited[i - 1][1]:
            probs.append(f"back from {visited[i][0]}: {s['h1']} != {visited[i - 1][1]}")
    for i in range(max(len(visited) - 5, 1), len(visited)):
        page.go_forward()
        s = settle(page)
        if s["h1"] != visited[i][1]:
            probs.append(f"forward to {visited[i][0]}: {s['h1']} != {visited[i][1]}")
    run.record(id=f"RB-{label}", area="navigation", entry="browser back / forward", steps="5 x back, then 5 x forward after menu navigation",
               expected="each step shows the screen of that address", actual={"problems": probs}, result="FAIL" if probs else "PASS")


PHASES = {"routes-empty": lambda r, b: phase_routes(r, b, "empty"), "routes-data": lambda r, b: phase_routes(r, b, "data")}


def _workflows():
    import workflows as w
    PHASES.update({"sites": w.phase_sites, "crawl": w.phase_crawl, "crawl-control": w.phase_crawl_control,
                   "sitemaps": w.phase_sitemaps, "fixes": w.phase_fixes,
                   "reports": w.phase_reports})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--phase", action="append", required=True)
    ap.add_argument("--pass-no", type=int, default=1)
    ap.add_argument("--db", default=os.environ.get("QC6_DATABASE_URL", ""))
    ap.add_argument("--content", default="", help="base address of the content fixture site")
    ap.add_argument("--fixture-port", type=int, default=8765)
    a = ap.parse_args()
    run = Run(a.app, a.out, a.pass_no, a.db, a.content, a.fixture_port)
    _workflows()
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        br = Browser(pw, run)
        try:
            for ph in a.phase:
                t = time.time()
                try:
                    PHASES[ph](run, br)
                except Exception as e:                       # a crashed phase is a FAIL with its traceback, never silence
                    run.record(id=f"PHASE-{ph}", area="programme", entry=ph, steps="run the phase", expected="phase completes",
                               actual=f"{type(e).__name__}: {e}\n{traceback.format_exc()[-1500:]}", result="FAIL")
                print(f"\n[{ph}] {time.time() - t:.0f}s", flush=True)
        finally:
            br.close()
    print("\n" + json.dumps(run.counts))


if __name__ == "__main__":
    main()
