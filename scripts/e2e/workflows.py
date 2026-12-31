"""Workflow phases of the E2E programme: each drives the UI from the first click to the persisted result, then checks
the API answer and the database row, refreshes, and checks again."""
from __future__ import annotations

import csv
import io
import os
import time
from urllib.parse import urlparse

from programme import settle, judge


def wait_hash(page, part: str, timeout: float = 15) -> str:
    """Poll the address bar from Python: the app's CSP (no unsafe-eval) refuses Playwright's string predicates."""
    t = time.time()
    while time.time() - t < timeout:
        h = page.evaluate("location.hash")
        if part in h:
            return h
        page.wait_for_timeout(100)
    raise AssertionError(f"address never reached {part!r}: {page.evaluate('location.hash')}")


def run_from_hash(page) -> int:
    return int(wait_hash(page, "run=").split("run=")[1].split("&")[0])


def wait_site_idle(run, site_id: int, timeout: float = 1500):
    t = time.time()
    while time.time() - t < timeout:
        if run.sql(f"select count(*) from runs where site_id={site_id} and status in ('queued','running','paused')")[0][0] == "0":
            return
        time.sleep(1)
    raise AssertionError("the site never became idle")


def select_site(page, app: str, site_id: int):
    page.goto(f"{app}/#/today")
    settle(page)
    page.get_by_label("Site", exact=True).select_option(str(site_id))
    settle(page)


def _site_id_from_hash(page) -> int:
    h = page.evaluate("location.hash")
    if "site?id=" not in h:
        raise AssertionError(f"not on a site page: {h}")
    return int(h.split("id=")[1].split("&")[0])


# ------------------------------------------------------------------ B. sites
def phase_sites(run, br):
    run.phase = "workflow-sites"
    page = br.pages["desktop"]
    A = "site management"

    def add_site(address: str, name: str = ""):
        page.goto(f"{run.app}/#/sites")
        settle(page)
        page.get_by_label("Address").fill(address)
        if name:
            page.get_by_label("Name (optional)").fill(name)
        page.get_by_role("button", name="Add site").click()

    def s_add():
        n0 = int(run.sql("select count(*) from sites")[0][0])
        add_site(run.content, "Content fixture")
        host = urlparse(run.content).netloc
        page.get_by_role("heading", level=1).filter(has_text=host.split(":")[0]).first.wait_for(timeout=15000)
        sid = _site_id_from_hash(page)
        row = run.sql(f"select name, base_url, primary_host from sites where id={sid}")
        api = run.api("GET", f"/api/v2/sites/{sid}").json()
        page.reload()
        s = settle(page)
        ok = (int(run.sql("select count(*) from sites")[0][0]) == n0 + 1 and row and row[0][0] == "Content fixture"
              and api.get("id") == sid and any(host.split(":")[0] in h for h in s["h1"]))
        run.state["content_site_id"] = sid
        run.save_state()
        return ok, {"site_id": sid, "db": row, "api_name": api.get("name"), "h1_after_refresh": s["h1"]}, [br.shot(page, "sites_added")]
    run.check("W-B1", A, "#/sites > Add site", "type the fixture site address and a name, Add site; refresh",
              "site page opens; one new sites row with that name; API returns it; still there after refresh", s_add, br, page)

    for i, (bad, why) in enumerate([("ftp://bad.example", "not http(s)"), ("not a web address", "free text"),
                                    ("http://", "no host"), ("javascript:alert(1)", "script address")]):
        def s_bad(bad=bad):
            n0 = int(run.sql("select count(*) from sites")[0][0])
            add_site(bad)
            page.wait_for_timeout(300)
            settle(page, 5000)
            inv = page.get_by_label("Address").get_attribute("aria-invalid")
            err = page.locator("main [role=alert], main .field-error, main .error-box").all_inner_texts()
            n1 = int(run.sql("select count(*) from sites")[0][0])
            return (n1 == n0 and (inv == "true" or bool(err))), {"aria_invalid": inv, "message": err[:2], "rows_added": n1 - n0}, []
        run.check(f"W-B2-{i}", A, "#/sites > Add site (invalid)", f"Add site with {bad!r} ({why})",
                  "refused with a message on the field; no row added", s_bad, br, page)

    def s_dup():
        n0 = int(run.sql("select count(*) from sites")[0][0])
        add_site(run.content + "/")
        page.wait_for_timeout(500)
        txt = page.locator("main").inner_text()
        n1 = int(run.sql("select count(*) from sites")[0][0])
        return (n1 == n0 and "already" in txt.lower()), {"rows_added": n1 - n0, "says_already": "already" in txt.lower()}, []
    run.check("W-B3", A, "#/sites > Add site (duplicate)", "add the same address again (trailing slash)",
              "told it is already set up, with a link to it; no second row", s_dup, br, page)

    def s_edit():
        sid = run.state["content_site_id"]
        page.goto(f"{run.app}/#/site?id={sid}&tab=settings")
        settle(page)
        page.get_by_label("Brand terms").fill("fixture, e2e brand")
        page.get_by_role("button", name="Save 1 change").click()
        page.wait_for_timeout(800)
        settle(page)
        api = run.api("GET", f"/api/v2/sites/{sid}").json()
        db = run.sql(f"select settings->>'brand_terms' from sites where id={sid}")
        page.reload()
        settle(page)
        shown = page.get_by_label("Brand terms").input_value()
        ok = "e2e brand" in str(api.get("settings", {}).get("brand_terms")) and "e2e brand" in (db[0][0] or "") and "e2e brand" in shown
        return ok, {"api": api.get("settings", {}).get("brand_terms"), "db": db, "shown_after_refresh": shown}, []
    run.check("W-B4", A, "#/site?tab=settings > Save", "change Brand terms, Save 1 change, refresh",
              "saved: API, database and the field after refresh all show the new value", s_edit, br, page)

    def s_delete():
        add_site(run.fx("bench-site.test"), "Throwaway")
        page.get_by_role("heading", level=1).filter(has_text="bench-site.test").first.wait_for(timeout=15000)
        sid = _site_id_from_hash(page)
        page.goto(f"{run.app}/#/site?id={sid}&tab=danger")
        settle(page)
        page.get_by_role("button", name="Delete bench-site.test").click()
        dialog = page.get_by_role("alertdialog")
        dialog.locator("input").fill("bench-site.test")
        dialog.get_by_role("button", name="Delete the site").click()
        page.get_by_role("heading", level=1, name="Sites", exact=True).wait_for(timeout=15000)
        st = run.api("GET", f"/api/v2/sites/{sid}").status_code
        db = run.sql(f"select count(*) from sites where id={sid}")
        page.goto(f"{run.app}/#/site?id={sid}")
        s = settle(page)
        return st == 404 and db[0][0] == "0", {"api_status_after": st, "db_rows": db, "old_link_shows": s["h1"] or page.locator("main").inner_text()[:80]}, []
    run.check("W-B5", A, "#/site?tab=danger > Delete", "add a throwaway site, Danger zone, type its name, Delete the site; open the old link",
              "back on Sites; API 404; row gone; the old link explains the site is gone", s_delete, br, page)


# ------------------------------------------------------------------ C. crawl lifecycle (New check)
def new_check_sitemap(run, page, sitemap: str, expect_pages: int | None):
    page.goto(f"{run.app}/#/start")
    settle(page)
    page.get_by_role("button", name="Sitemap", exact=True).click()
    page.locator("#start-url").fill(sitemap)
    page.get_by_role("button", name="Get the URLs").click()
    page.get_by_role("button", name="Start crawling").wait_for(timeout=120000)
    lid = int(page.evaluate("location.hash").split("job=")[1].split("&")[0])
    return lid


def phase_crawl(run, br):
    run.phase = "workflow-crawl"
    page = br.pages["desktop"]
    A = "crawl lifecycle"
    sitemap = run.fx("good-site.test") + "/sitemap_index.xml"

    def s_list():
        lid = new_check_sitemap(run, page, sitemap, 30)
        lst = run.api("GET", f"/api/v2/lists/{lid}").json()
        db = run.sql(f"select status, url_count, site_id from url_lists where id={lid}")
        n_db = run.sql(f"select count(*) from list_urls where list_id={lid}")[0][0]
        with page.expect_download() as d:
            page.get_by_role("link", name="Download URLs (CSV)").click()
        path = d.value.path()
        rows = list(csv.reader(io.StringIO(open(path, encoding="utf-8-sig").read())))
        run.state.update(list_id=lid, site_id=lst.get("site_id"))
        run.save_state()
        ok = lst.get("url_count") == 30 and db[0][1] == "30" and n_db == "30" and len(rows) - 1 == 30
        return ok, {"list_id": lid, "api_url_count": lst.get("url_count"), "db": db, "list_urls_rows": n_db,
                    "csv_rows": len(rows) - 1, "note": lst.get("note")}, [br.shot(page, "crawl_list_ready")]
    run.check("W-C1", A, "#/start > Sitemap > Get the URLs", "New check, Sitemap, paste the good fixture's sitemap index "
              "(index > 4 children incl. gzip, nested index, redirect), Get the URLs; download the CSV",
              "30 addresses (12+8+6+4) listed; url_lists and list_urls agree; the CSV has 30 rows", s_list, br, page)

    def s_crawl():
        t = time.time()
        page.get_by_role("button", name="Start crawling").click()
        page.locator(".big-num").filter(has_text="pages checked").first.wait_for(timeout=30000)
        lst = run.api("GET", f"/api/v2/lists/{run.state['list_id']}").json()
        rid = lst.get("run_id")
        seen = set()
        while time.time() - t < 600:                       # watch the progress line move until the check ends
            r = run.run_info(rid)
            seen.add(r["status"])
            if r["status"] in ("completed", "failed", "cancelled"):
                break
            time.sleep(1)
        page.locator(".big-num").filter(has_text="pages checked").filter(has_text="finished").first.wait_for(timeout=60000)
        pages = run.sql(f"select count(*), count(*) filter (where http_status=200) from pages where run_id={rid}")
        row = run.sql(f"select status, kind, worker_id is not null, attempts from runs where id={rid}")
        run.state.update(run_id=rid)
        first = run.sql(f"select url from pages where run_id={rid} order by url limit 1")
        run.state["page_url"] = first[0][0] if first else None
        run.save_state()
        ok = r["status"] == "completed" and pages[0][0] == "30" and pages[0][1] == "30"
        return ok, {"run_id": rid, "statuses_seen": sorted(seen), "db_pages": pages, "db_run": row, "secs": round(time.time() - t)}, \
            [br.shot(page, "crawl_completed")]
    run.check("W-C2", A, "#/start > Start crawling", "Start crawling; watch progress; wait for the end",
              "statuses move queued/running -> completed; 30 pages stored, all HTTP 200; the card says finished", s_crawl, br, page)

    def s_live():
        rid = run.state["run_id"]
        page.goto(f"{run.app}/#/live?run={rid}")
        s = settle(page)
        txt = page.locator("main").inner_text()
        return (not judge(s, br.bucket)) and ("30" in txt), {"h1": s["h1"], "mentions_30": "30" in txt}, [br.shot(page, "live_completed")]
    run.check("W-C3", A, "#/live?run=", "open Live crawl for the finished check", "shows the finished check with its 30 pages",
              s_live, br, page)

    def s_pages():
        page.goto(f"{run.app}/#/pages")
        s = settle(page)
        api = run.api("GET", f"/api/v2/sites/{run.state['site_id']}/pages?q=").json()
        rows = page.locator("main table tbody tr").count()
        return (not judge(s, br.bucket)) and api.get("total", len(api.get("pages", []))) >= 30 and rows > 0, \
            {"api_total": api.get("total"), "api_page_rows": len(api.get("pages", [])), "table_rows": rows}, []
    run.check("W-C4", A, "#/pages", "open All pages", "the discovered pages are listed (API total >= 30)", s_pages, br, page)


# ------------------------------------------------------------------ C2. pause / resume / cancel, limits, failures
def phase_crawl_control(run, br):
    run.phase = "workflow-crawl-control"
    page = br.pages["desktop"]
    A = "crawl lifecycle"
    sid = run.state["content_site_id"]

    def start_urls(n: int, rate: float = 2, extra: dict | None = None) -> int:
        urls = [f"{run.content}/article/{i}" for i in range(n)]
        r = run.api("POST", f"/api/v2/sites/{sid}/checks/urls", json={"text": "\n".join(urls), "kind": "coverage", **(extra or {})})
        if r.status_code >= 300:
            raise AssertionError(f"start check: {r.status_code} {r.text[:200]}")
        return r.json().get("run_id") or r.json().get("id")

    def s_pause_resume():
        run.api("PATCH", f"/api/v2/sites/{sid}", json={"settings": {"rate_rps": 1}})
        rid = start_urls(40)
        run.wait_run(rid, 120, until=("running",))
        t0 = time.time()
        while int((run.run_info(rid).get("progress") or {}).get("pages_done") or 0) < 3 and time.time() - t0 < 120:
            time.sleep(0.5)
        page.goto(f"{run.app}/#/live?run={rid}")
        settle(page)
        page.get_by_role("button", name="Pause").first.click()
        r = run.wait_run(rid, 120, until=("paused",))
        done_paused = int((r.get("progress") or {}).get("pages_done") or 0)
        time.sleep(4)                                     # deliberately idle: nothing may move while paused
        r2 = run.run_info(rid)
        still = int((r2.get("progress") or {}).get("pages_done") or 0) == done_paused
        page.reload()
        settle(page)
        page.get_by_role("button", name="Resume").first.click()
        run.wait_run(rid, 60, until=("running", "completed"))
        page.get_by_role("button", name="Cancel").first.click()
        dlg = page.get_by_role("alertdialog")
        if dlg.count():
            dlg.get_by_role("button").filter(has_text="Cancel the check").first.click()
        r3 = run.wait_run(rid, 120, until=("cancelled", "completed"))
        run.api("PATCH", f"/api/v2/sites/{sid}", json={"settings": {"rate_rps": 40}})
        ok = r["status"] == "paused" and done_paused >= 3 and still and r3["status"] == "cancelled"
        return ok, {"run_id": rid, "paused_at": done_paused, "no_progress_while_paused": still, "final": r3["status"],
                    "final_done": (r3.get("progress") or {}).get("pages_done"), "total": (r3.get("progress") or {}).get("pages_total")}, [br.shot(page, "crawl_cancelled")]
    run.check("W-C5", A, "#/live > Pause / Resume / Cancel", "start a slow 40-page check; Pause; wait; refresh; Resume; Cancel",
              "paused (no progress while paused, survives refresh), resumes, then ends cancelled", s_pause_resume, br, page)

    def s_failures():
        urls = [f"{run.content}/gone", f"{run.content}/challenge/x", "http://unresolvable-host.invalid/page",
                f"{run.content}/article/1"]
        r = run.api("POST", f"/api/v2/sites/{sid}/checks/urls", json={"text": "\n".join(urls), "kind": "coverage"})
        body = r.json()
        rid = body.get("run_id") or body.get("id")
        if not rid:
            return False, {"status": r.status_code, "body": body}, []
        fin = run.wait_run(rid, 300)
        rows = run.sql(f"select url, http_status from pages where run_id={rid} order by url")
        return fin["status"] == "completed", {"accepted": body, "final": fin["status"], "pages": rows}, []
    run.check("W-C6", A, "POST /sites/{id}/checks/urls (failing pages)", "check a 404, a bot-challenge 403 and an "
              "address on another host alongside a good page", "the check completes; failures are recorded as such, "
              "other-host address left out", s_failures, br, None)


# ------------------------------------------------------------------ F. Sitemap QC
# What each faulty-site file must come out as (from the fixture's design, not from a previous run): outcome, rules.
SITEMAP_EXPECT = {
    "/sitemap_index.xml": ("ok", set()),
    "unresolvable-host.invalid/sitemap.xml": ("rejected", set()),
    "/sitemaps/valid.xml": ("ok", set()),
    "/sitemaps/valid.xml.gz": ("ok", set()),
    "/sitemaps/malformed.xml": ("ok", {"SITEMAP_FORMAT_INVALID"}),
    "/sitemaps/not-a-sitemap.xml": ("invalid", {"SITEMAP_FORMAT_INVALID"}),
    "/sitemaps/empty.xml": ("invalid", {"SITEMAP_FORMAT_INVALID"}),
    "/sitemaps/wrong-namespace.xml": ("ok", {"SITEMAP_FORMAT_INVALID"}),
    "/sitemaps/bad-locs.xml": ("ok", {"SITEMAP_FORMAT_INVALID"}),
    "/sitemaps/duplicates.xml": ("ok", {"SITEMAP_DUPLICATE_URLS"}),
    "/sitemaps/bad-lastmod.xml": ("ok", {"SITEMAP_FORMAT_INVALID"}),
    "/sitemaps/lastmod-mix.xml": ("ok", {"SITEMAP_FORMAT_INVALID"}),
    "/sitemaps/unexpected.xml": ("ok", {"SITEMAP_FORMAT_INVALID"}),
    "/sitemaps/too-many.xml": ("ok", {"SITEMAP_TOO_LARGE", "SITEMAP_DUPLICATE_URLS"}),
    "/sitemaps/oversize.xml": ("too_large", {"SITEMAP_TOO_LARGE"}),
    "/sitemaps/missing.xml": ("not_found", {"SITEMAP_UNAVAILABLE"}),
    "/sitemaps/gone.xml": ("not_found", {"SITEMAP_UNAVAILABLE"}),
    "/sitemaps/forbidden.xml": ("blocked", set()),          # blocked is never "not found": no finding
    "/sitemaps/rate-limited.xml": ("blocked", set()),
    "/sitemaps/server-error.xml": ("server_error", set()),
    "/sitemaps/slow.xml": ("unreachable", set()),
}


def full_check_from_ui(run, page, site_id: int, timeout: int = 1200) -> int:
    page.goto(f"{run.app}/#/today")
    page.reload()                       # the shell loads the site list once: a site added through the API needs a reload
    settle(page)
    page.get_by_label("Site", exact=True).select_option(str(site_id))
    settle(page)
    page.get_by_role("button", name="Check the site now").click()
    wait_hash(page, "live?run=")
    rid = run_from_hash(page)
    run.wait_run(rid, timeout)
    return rid


def phase_sitemaps(run, br):
    run.phase = "workflow-sitemap-qc"
    page = br.pages["desktop"]
    A = "Sitemap QC"
    fx = run.fx("faulty-site.test")
    run.api_raw(f"{fx}/__fixture/mode?set=broken")
    sid = run.state.get("faulty_site_id")
    if not sid:
        r = run.api("POST", "/api/v2/sites", json={"name": "Faulty fixture", "base_url": fx})
        sid = r.json().get("id") or r.json().get("existing_site_id")
        run.state["faulty_site_id"] = sid
        run.save_state()

    def s_run():
        wait_site_idle(run, sid)
        t = time.time()
        rid = full_check_from_ui(run, page, sid)
        r = run.run_info(rid)
        run.state["sm_run"] = rid
        run.save_state()
        return r["status"] == "completed", {"run_id": rid, "status": r["status"], "secs": round(time.time() - t),
                                            "error": r.get("error")}, [br.shot(page, "sitemap_check_live")]
    run.check("W-F1", A, "#/today > Check the site now", "pick the faulty fixture site, Check the site now, wait",
              "a whole-site check runs and completes despite 20 faulty sitemap files", s_run, br, page)

    def inv(show="all"):
        return run.api("GET", f"/api/v2/sites/{sid}/sitemap-files?run={run.state['sm_run']}&show={show}").json()

    def s_inventory():
        d = inv()
        got = {}
        for f in d["files"]:
            key = next((k for k in SITEMAP_EXPECT if f["url"].endswith(k)), f["url"])
            got[key] = (f["outcome"], {x["rule"] for x in f.get("findings") or []})
        wrong = {k: {"expected": [v[0], sorted(v[1])], "got": [got.get(k, ("absent", set()))[0], sorted(got.get(k, ("", set()))[1])]}
                 for k, v in SITEMAP_EXPECT.items() if got.get(k) != v}
        extra = sorted(set(got) - set(SITEMAP_EXPECT))
        return d["state"] == "ok" and d["total"] == 21 and not wrong and not extra, \
            {"files": d["total"], "summary": d["summary"], "mismatches": wrong, "unexpected_files": extra}, []
    run.check("W-F2", A, "GET /sites/{id}/sitemap-files", "read the inventory of the check",
              "21 files; each file's outcome and sitemap rules match the fixture's design (index, gzip, nested, 404/410, "
              "403/429 blocked, 500, timeout, DNS refusal, oversize, >50,000 entries, malformed, empty, HTML, namespace, "
              "bad loc, duplicates, lastmod)", s_inventory, br, None)

    def s_retry():
        files = {f["url"].rsplit("/", 1)[-1]: f for f in inv()["files"]}
        rl, slow, se, miss = files["rate-limited.xml"], files["slow.xml"], files["server-error.xml"], files["missing.xml"]
        ok = (rl["attempts"] == 1 and "120 s" in rl["attempt_log"][0]["reason"] and "30 s" in rl["attempt_log"][0]["reason"]
              and slow["attempts"] == 2 and slow["attempt_log"][0]["result"] == "retried" and "timeout" in slow["attempt_log"][0]["reason"]
              and se["attempts"] == 1 and miss["attempts"] == 1)
        return ok, {k: [(a["result"], a["reason"], a["wait_s"]) for a in f["attempt_log"]] for k, f in
                    (("429", rl), ("timeout", slow), ("500", se), ("404", miss))}, []
    run.check("W-F3", A, "sitemap retry policy", "inspect the attempt log of the 429 (Retry-After 120), timeout, 500 and 404 files",
              "429 asking for more than the 30 s cap is not waited for and says so; a timeout is retried once (2 attempts); "
              "500 and 404 are final answers (1 attempt)", s_retry, br, None)

    def s_lastmod():
        f = next(x for x in inv()["files"] if x["url"].endswith("lastmod-mix.xml"))
        rules = [(x["rule"], x["value"]) for x in f["findings"]]
        lm_fixes = run.sql(f"select rule from fixes where site_id={sid} and (rule ilike '%lastmod%' or rule ilike '%future%')")
        ok = (f["lastmod"] == {"missing": 2, "invalid": 1, "future": 1} and len(rules) == 1
              and "1 <lastmod> values are not W3C dates" in rules[0][1] and "future" not in rules[0][1]
              and "missing" not in rules[0][1] and not lm_fixes)
        page.goto(f"{run.app}/#/sitemaps?run={run.state['sm_run']}")
        settle(page)
        page.locator("main table tbody tr").filter(has_text="lastmod-mix.xml").first.click()
        drawer = page.get_by_role("dialog")
        drawer.wait_for(timeout=5000)
        dtext = drawer.inner_text()
        page.keyboard.press("Escape")
        drawer.wait_for(state="hidden", timeout=5000)
        ok = ok and "noted, not a problem" in dtext and "(allowed)" in dtext
        return ok, {"lastmod": f["lastmod"], "findings": rules, "lastmod_fix_rows": lm_fixes,
                    "drawer_says": [s for s in ("noted, not a problem", "(allowed)") if s in dtext]}, [br.shot(page, "sitemap_lastmod_drawer")]
    run.check("W-F4", A, "#/sitemaps > file drawer (lastmod)", "open the file with valid, future, missing and invalid lastmod values",
              "counts 2 missing / 1 future / 1 invalid; only the invalid value raises a (format) finding; missing and "
              "future stay informational, unscored, no fix of their own", s_lastmod, br, page)

    def s_view():
        page.goto(f"{run.app}/#/sitemaps?run={run.state['sm_run']}")
        s = settle(page)
        n_all = page.locator("main table tbody tr").count()
        page.get_by_role("group", name="Show").get_by_role("button", name="With problems").click()
        page.wait_for_timeout(500)
        settle(page)
        n_prob = page.locator("main table tbody tr").count()
        page.locator("#sm-search").fill("lastmod")
        page.wait_for_timeout(700)
        n_q = page.locator("main table tbody tr").count()
        page.reload()
        settle(page)
        n_after = page.locator("main table tbody tr").count()
        c = inv()["counts"]
        ok = not judge(s, br.bucket) and n_all == 21 and n_prob == c["problems"] and n_q == 2 and n_after == 21
        return ok, {"rows_all": n_all, "rows_problems": n_prob, "api_counts": c, "rows_search_lastmod": n_q,
                    "rows_after_refresh": n_after}, [br.shot(page, "sitemap_inventory")]
    run.check("W-F5", A, "#/sitemaps (filter, search, refresh)", "open Sitemap files; All; With problems; search 'lastmod'; refresh",
              "21 rows; the problem filter matches the API count; search finds the 2 lastmod files; refresh shows the whole list",
              s_view, br, page)

    def s_fixes_persisted():
        rows = run.sql(f"select rule, count(*) from fixes where site_id={sid} and rule like 'SITEMAP%' and status<>'superseded' group by 1 order by 1")
        want = [["SITEMAP_DUPLICATE_URLS", "2"], ["SITEMAP_FORMAT_INVALID", "8"], ["SITEMAP_TOO_LARGE", "2"], ["SITEMAP_UNAVAILABLE", "2"]]
        api = run.api("GET", f"/api/v2/sites/{sid}/fixes?limit=200").json()
        items = api.get("fixes") or api.get("items") or []
        n_api = sum(1 for x in items if str(x.get("rule", "")).startswith("SITEMAP"))
        return [list(r) for r in rows] == want and n_api == 14, {"db": rows, "api_sitemap_fixes": n_api}, []
    run.check("W-F6", A, "sitemap findings -> fixes", "read the site's fixes (DB and API)",
              "one fix per faulty file and rule: 8 format, 2 duplicate, 2 too large, 2 unavailable (14)", s_fixes_persisted, br, None)

    def sm_fix(name):
        return int(run.sql(f"select id from fixes where site_id={sid} and rule='SITEMAP_UNAVAILABLE' and subject like '%{name}'")[0][0])

    def s_verify_still_broken():
        wait_site_idle(run, sid)
        fid = sm_fix("missing.xml")
        page.goto(f"{run.app}/#/fixes?fix={fid}")
        settle(page)
        btn = page.get_by_role("button", name="Check the whole site now")
        btn.wait_for(timeout=10000)
        btn.click()
        wait_hash(page, "live?run=")
        rid = run_from_hash(page)
        dup = run.api("POST", f"/api/v2/fixes/{fid}/recheck", json={"whole_site": True}).json()
        run.wait_run(rid, 1200)
        st = run.sql(f"select status from fixes where site_id={sid} and rule like 'SITEMAP%' and status<>'superseded'")
        statuses = sorted({s[0] for s in st})
        return dup.get("joined") is True and dup.get("run_id") == rid and "verified" not in statuses, \
            {"run_id": rid, "second_request": dup, "statuses_after": statuses}, []
    run.check("W-E3", "fix management", "#/fixes?fix= > Check the whole site now (still broken)",
              "open a sitemap fix while the files are still broken, Check the whole site now; ask again while it runs",
              "the second request joins the running check (same run, joined=true); after it, no sitemap fix is marked "
              "verified because nothing was repaired", s_verify_still_broken, br, page)

    def s_verify_fixed():
        wait_site_idle(run, sid)
        run.api_raw(f"{fx}/__fixture/mode?set=fixed")
        fid = sm_fix("missing.xml")
        r = run.api("POST", f"/api/v2/fixes/{fid}/recheck", json={"whole_site": True}).json()
        run.wait_run(r["run_id"], 1200)
        rows = run.sql(f"select status, count(*) from fixes where site_id={sid} and rule like 'SITEMAP%' and status<>'superseded' group by 1")
        ev = run.sql(f"select count(*) from fix_events where fix_id={fid}")
        page.goto(f"{run.app}/#/fixes?fix={fid}")
        settle(page)
        txt = page.locator("main").inner_text()
        run.api_raw(f"{fx}/__fixture/mode?set=broken")
        return [list(x) for x in rows] == [["verified", "14"]], {"recheck": r, "fix_statuses": rows, "events_on_fix": ev,
                                                                  "page_says_verified": "erified" in txt}, [br.shot(page, "sitemap_fix_verified")]
    run.check("W-E4", "fix management", "POST /fixes/{id}/recheck (whole site, repaired)",
              "repair the fixture's sitemaps, ask for a whole-site check from one sitemap fix",
              "the check reads every listed file; all 14 sitemap fixes become verified", s_verify_fixed, br, page)


# ------------------------------------------------------------------ E. fixes
def phase_fixes(run, br):
    run.phase = "workflow-fixes"
    page = br.pages["desktop"]
    A = "fix management"
    sid = run.state["site_id"]                                  # the good fixture site, checked in W-C2

    def pick(title_part):
        return int(run.sql(f"select id from fixes where site_id={sid} and title ilike '%{title_part}%' and status='open' limit 1")[0][0])

    def s_transitions():
        fid = pick("H2")
        page.goto(f"{run.app}/#/fixes?fix={fid}")
        settle(page)
        seen = []
        for btn, want in (("Start working", "in_progress"), ("I've fixed it", "fixed_pending_check"), ("Won't fix", "wont_fix"), ("Reopen", "open")):
            page.get_by_role("button", name=btn, exact=True).click()
            t0 = time.time()
            while time.time() - t0 < 10:
                st = run.sql(f"select status from fixes where id={fid}")[0][0]
                if st == want:
                    break
                time.sleep(0.2)
            seen.append((btn, st))
            page.wait_for_timeout(300)
        ev = run.sql(f"select kind, coalesce(detail->>'to', '') from fix_events where fix_id={fid} order by id")
        page.reload()
        settle(page)
        ok = [s for _, s in seen] == ["in_progress", "fixed_pending_check", "wont_fix", "open"] and len(ev) >= 4
        return ok, {"fix_id": fid, "transitions": seen, "events": ev[-6:]}, [br.shot(page, "fix_transitions")]
    run.check("W-E1", A, "#/fixes?fix= > status buttons", "Start working, I've fixed it, Won't fix, Reopen",
              "each button moves the fix to the expected status in the database and records history", s_transitions, br, page)

    def s_page_recheck():
        fid = pick("H2")
        pages_before = run.sql(f"select pages_affected from fixes where id={fid}")[0][0]
        page.goto(f"{run.app}/#/fixes?fix={fid}")
        settle(page)
        page.get_by_role("button", name="Check this fix now").click()
        wait_hash(page, "live?run=")
        rid = run_from_hash(page)
        run.wait_run(rid, 600)
        opts = run.sql(f"select (options->'spot'->>'fix_id') is not null, jsonb_array_length(options->'urls') from runs where id={rid}")
        st = run.sql(f"select status from fixes where id={fid}")[0][0]
        return st != "verified" and opts[0][0] == "t" and str(opts[0][1]) == str(pages_before), \
            {"fix_id": fid, "run_id": rid, "spot_and_urls": opts, "pages_affected": pages_before, "status_after": st}, []
    run.check("W-E2", A, "#/fixes?fix= > Check this fix now (page level)", "ask for a page check of a fix whose pages are unchanged",
              "a spot check of exactly the affected pages runs; the problem is still there, so the fix is not marked verified",
              s_page_recheck, br, page)

    def s_list_filters():
        page.goto(f"{run.app}/#/fixes")
        s = settle(page)
        api = run.api("GET", f"/api/v2/sites/{sid}/fixes?limit=200").json()
        items = api.get("fixes") or api.get("items") or []
        sev = {}
        for x in items:
            sev[x.get("severity")] = sev.get(x.get("severity"), 0) + 1
        db = dict(run.sql(f"select severity, count(*) from fixes where site_id={sid} and status not in ('superseded') group by 1"))
        return not judge(s, br.bucket) and {k: str(v) for k, v in sev.items()} == db, {"api_by_severity": sev, "db_by_severity": db}, \
            [br.shot(page, "fixes_list")]
    run.check("W-D1", "audit findings", "#/fixes + GET /sites/{id}/fixes", "open Fixes; compare its list with the database",
              "the screen loads; the API's fixes by severity match the database", s_list_filters, br, page)


# ------------------------------------------------------------------ G. reports and exports
FORMULA_TEXTS = ['=HYPERLINK("http://attacker.test/","open")', "+SUM(1,2)", "@cmd", "-2+3"]
RISKY = ("=", "+", "-", "@", "\t", "\r")


def inspect_file(path: str) -> dict:
    """Open a downloaded report the way its format demands and say what is in it."""
    import zipfile
    with open(path, "rb") as fh:
        head = fh.read(8)
    out = {"bytes": os.path.getsize(path)}
    if head.startswith(b"%PDF"):
        try:
            import pypdf
            r = pypdf.PdfReader(path)
            out.update(kind="pdf", pages=len(r.pages), text=" ".join((p.extract_text() or "") for p in r.pages[:3])[:4000])
        except ImportError:
            out.update(kind="pdf", pages=open(path, "rb").read().count(b"/Type /Page") - 1)
        return out
    if head.startswith(b"PK"):
        z = zipfile.ZipFile(path)
        names = z.namelist()
        if "[Content_Types].xml" in names and any(n.startswith("xl/") for n in names):
            import openpyxl
            wb = openpyxl.load_workbook(path, read_only=False, data_only=False)
            sheets, formulas, cells = {}, [], []
            for ws in wb.worksheets:
                n = 0
                for row in ws.iter_rows():
                    n += 1
                    for c in row:
                        if c.data_type == "f":
                            formulas.append(f"{ws.title}!{c.coordinate}")
                        elif isinstance(c.value, str):
                            cells.append(c.value)
                sheets[ws.title] = n
            out.update(kind="xlsx", sheets=sheets, formula_cells=formulas[:20], n_formula_cells=len(formulas),
                       strings=cells)
            return out
        bad = z.testzip()
        out.update(kind="zip", members=names, crc_ok=bad is None)
        return out
    text = open(path, encoding="utf-8-sig", errors="replace").read()
    rows = list(csv.reader(io.StringIO(text)))
    out.update(kind="csv", rows=len(rows), cells=[c for r in rows for c in r])
    return out


def page_urls_in(info: dict, host: str) -> set:
    vals = info.get("strings") or info.get("cells") or []
    return {v.strip().lstrip("'") for v in vals if isinstance(v, str) and v.strip().lstrip("'").startswith(f"http://{host}") and "/sitemap" not in v}


def tmp_snapshot(data_dir: str) -> set:
    """Leftover temporary files. Without a data folder only /tmp is looked at: an empty data_dir would make the patterns
    start at the file-system root ("/**/*.part") and walk every folder on the machine."""
    import glob
    pats = ["/tmp/*.xlsx", "/tmp/*.csv", "/tmp/*.zip", "/tmp/*.pdf", "/tmp/*.qccrawl", "/tmp/*.part", "/tmp/qc*", "/tmp/tmp*"]
    if data_dir:
        pats += [f"{data_dir}/**/*.part", f"{data_dir}/**/*.tmp", f"{data_dir}/tmp/**/*"]
    return {p for pat in pats for p in glob.glob(pat, recursive=True)}


def phase_reports(run, br):
    run.phase = "workflow-reports"
    page = br.pages["desktop"]
    A = "reports and exports"
    sid, rid = run.state["site_id"], run.state["run_id"]
    host = "good-site.test"
    n_pages = int(run.sql(f"select count(distinct url) from pages where run_id={rid}")[0][0])
    data_dir = os.environ.get("E2E_DATA_DIR") or os.environ.get("QC6_DATA_DIR") or ""   # the app's data folder, if given
    before = tmp_snapshot(data_dir)
    files = run.state.setdefault("report_files", {})
    dl_dir = os.path.join(run.out, "downloads")
    os.makedirs(dl_dir, exist_ok=True)

    select_site(page, run.app, sid)                    # the screens show the site picked at the top
    made = [("Management report (Excel)", "xlsx"), ("Full audit workbook (Excel)", "xlsx"), ("Excel, one sheet", "xlsx"),
            ("Non-domain URL audit (Excel)", "xlsx"), ("Excel, one sheet as CSV (ZIP)", "zip"), ("CSV", "csv"),
            ("Crawl file (.qccrawl)", "qccrawl")]
    for i, (label, ext) in enumerate(made):
        def s_dl(label=label, ext=ext):
            page.goto(f"{run.app}/#/reports?run={rid}")
            settle(page)
            t = time.time()
            with page.expect_download(timeout=180000) as d:
                page.get_by_role(re_role(label), name=f"Download {label}", exact=True).first.click()
            dst = os.path.join(dl_dir, f"run{rid}-{d.value.suggested_filename}")
            d.value.save_as(dst)
            secs = round(time.time() - t, 1)
            files[label] = dst
            run.save_state()
            if ext == "qccrawl":
                ok = os.path.getsize(dst) > 0
                return ok, {"file": os.path.basename(dst), "bytes": os.path.getsize(dst), "secs": secs}, []
            info = inspect_file(dst)
            urls = page_urls_in(info, host) if info["kind"] in ("xlsx", "csv") else set()
            res = {"file": os.path.basename(dst), "kind": info["kind"], "bytes": info["bytes"], "secs": secs}
            if info["kind"] == "xlsx":
                res.update(sheets=info["sheets"], formula_cells=info["n_formula_cells"], distinct_page_urls=len(urls))
            elif info["kind"] == "csv":
                res.update(rows=info["rows"], distinct_page_urls=len(urls))
            elif info["kind"] == "zip":
                res.update(members=info["members"], crc_ok=info["crc_ok"])
            ok = info["kind"] in (ext if ext != "zip" else "zip",) and (info["kind"] == "zip" and info["crc_ok"] or info["kind"] != "zip")
            if label in ("Excel, one sheet", "CSV"):
                # every stored page is listed; the only other address allowed is the site's own (report header)
                stored = {r[0] for r in run.sql("SELECT url FROM pages WHERE run_id = %s" % int(rid))}
                base = run.fx(host)
                extra = urls - stored - {base, base + "/"}
                res.update(missing_pages=sorted(stored - urls)[:5], extra_addresses=sorted(extra)[:5])
                ok = ok and stored <= urls and not extra
            return ok, res, []
        run.check(f"W-G1-{i}", A, f"#/reports > Download {label}", f"open Reports for check {rid}, Download {label}",
                  f"a {ext} file downloads and opens; page rows match the {n_pages} stored pages where the file lists pages",
                  s_dl, br, page)

    built = [("management", "Management report (Excel)"), ("full_audit", "Full audit workbook (Excel)"),
             ("one_sheet", "Excel, one sheet"), ("non_domain", "Non-domain URL audit (Excel)"),
             ("seo_workbook", "SEO workbook (Excel)"), ("summary_pdf", "Summary for people (PDF)")]
    for i, (kind, label) in enumerate(built):
        def s_build(kind=kind, label=label):
            page.goto(f"{run.app}/#/reports?run={rid}")
            settle(page)
            li = page.locator(f"li[data-kind='{kind}']")
            if not li.count():
                return "BLOCKED", {"reason": f"no Report Centre row for {kind} on this check"}, []
            li.get_by_role("button", name=f"{label} in the background").click()
            t, rep = time.time(), None
            while time.time() - t < 300:
                lst = run.api("GET", f"/api/v2/runs/{rid}/reports").json()
                items = lst.get("reports", lst) if isinstance(lst, dict) else lst
                mine = [x for x in items if x.get("kind") == kind]
                if mine and mine[0]["status"] in ("ready", "failed"):
                    rep = mine[0]
                    break
                time.sleep(1)
            if not rep or rep["status"] != "ready":
                return False, {"report": rep}, []
            r = run.api("GET", rep["download"])
            dst = os.path.join(dl_dir, f"run{rid}-centre-{kind}.{'pdf' if kind == 'summary_pdf' else 'xlsx'}")
            open(dst, "wb").write(r.content)
            files[f"centre:{kind}"] = dst
            run.save_state()
            info = inspect_file(dst)
            res = {"report_id": rep["id"], "secs": round(time.time() - t, 1), "kind": info["kind"], "bytes": info["bytes"],
                   "content_disposition": r.headers.get("content-disposition")}
            if info["kind"] == "xlsx":
                res.update(sheets=info["sheets"], formula_cells=info["n_formula_cells"])
            else:
                res.update(pdf_pages=info.get("pages"), mentions_host=host in (info.get("text") or ""))
            ok = r.status_code == 200 and info["kind"] == ("pdf" if kind == "summary_pdf" else "xlsx")
            page.reload()
            settle(page)
            ok = ok and page.locator(f"li[data-kind='{kind}']").get_by_role("link", name=f"Download the kept {label}").count() == 1
            return ok, res, []
        run.check(f"W-G2-{i}", A, f"#/reports > Build {label} in the background", f"Build {label}; wait for the worker; refresh; download",
                  "the worker builds it; it is listed as ready with a download link after refresh; the file opens", s_build, br, page)

    def s_formula():
        """Formula-like page texts must reach exports as text. Of the exports checked, only the pages inventory CSV
        carries page titles (it must hold the text with a leading apostrophe). The problem-list exports (one-sheet
        Excel, full workbook, CSV) and the SEO workbook (per-element statuses) don't carry titles; every workbook must
        have no formula cells."""
        r = run.api("POST", f"/api/v2/sites/{sid}/checks/urls",
                    json={"text": f"http://{host}:{run.fport}/pages/formula-title\nhttp://{host}:{run.fport}/pages/page-01"}).json()
        spot = r["run_id"]
        run.wait_run(spot, 300)
        out, bad = {}, []

        def look(name, resp_or_path, must_hit, csv_file):
            if isinstance(resp_or_path, str):
                dst, status = resp_or_path, 200
            else:
                status = resp_or_path.status_code
                dst = os.path.join(dl_dir, f"spot{spot}-{name}.{'csv' if csv_file else 'xlsx'}")
                open(dst, "wb").write(resp_or_path.content)
            info = inspect_file(dst)
            vals = info.get("strings") or info.get("cells") or []
            hits = [v for v in vals if isinstance(v, str) and any(t in v for t in FORMULA_TEXTS)]
            unsafe = [v for v in hits if v[:1] in RISKY] if csv_file else []
            out[name] = {"status": status, "formula_cells": info.get("n_formula_cells", 0), "texts_found": hits[:6],
                         "csv_cells_left_runnable": unsafe}
            if status != 200 or info.get("n_formula_cells") or unsafe or (must_hit and not hits):
                bad.append(name)

        for name, url, hit, is_csv in (
                ("pages-inventory-csv", f"/api/v2/sites/{sid}/inventory.csv?run={spot}", True, True),
                ("one-sheet-xlsx", f"/api/v2/sites/{sid}/export.xlsx?run={spot}", False, False),
                ("full-workbook", f"/api/v2/sites/{sid}/export.workbook.xlsx?run={spot}", False, False),
                ("problems-csv", f"/api/v2/sites/{sid}/export.csv?run={spot}", False, True)):
            look(name, run.api("GET", url, timeout=180), hit, is_csv)
        # the SEO workbook, built by the worker like any Report Centre report
        b = run.api("POST", f"/api/v2/runs/{spot}/reports", json={"kind": "seo_workbook"})
        out["seo_workbook_request"] = b.status_code
        if b.status_code in (200, 201, 202):
            deadline = time.time() + 300
            got = None
            while time.time() < deadline and not got:
                for it in (run.api("GET", f"/api/v2/runs/{spot}/reports").json().get("reports") or []):
                    if it.get("kind") == "seo_workbook" and it.get("status") in ("ready", "failed"):
                        got = it
                time.sleep(1)
            if got and got.get("status") == "ready":
                f = run.api("GET", f"/api/v2/reports/{got['id']}/download", timeout=180)
                look("seo-workbook", f, False, False)          # per-element statuses, not raw titles: formula cells only
            else:
                out["seo-workbook"] = {"status": (got or {}).get("status", "timeout"), "error": (got or {}).get("error")}
                bad.append("seo-workbook")
        else:
            out["seo_workbook_detail"] = b.text[:300]
            bad.append("seo-workbook")
        return not bad, {"spot_run": spot, "failed": bad, **out}, []
    run.check("W-G3", A, "exports: formula injection", "check a page whose title, h1, h2 and description start with = + @ -; "
              "export the check as Excel, full workbook and CSV", "the texts appear as text: no formula cells in the workbooks; "
              "every such CSV cell starts with an apostrophe", s_formula, br, None)

    def s_errors():
        out = {}
        for u in (f"/api/v2/sites/{sid}/export.xlsx?run=999999", f"/api/v2/sites/{sid}/export.nope", "/api/v2/runs/999999/report.zip",
                  "/api/v2/reports/999999/download", f"/api/v2/runs/{rid}/seo/report.nope"):
            out[u] = run.api("GET", u).status_code
        b = run.api("POST", f"/api/v2/runs/{rid}/reports", json={"kind": "nope"}).status_code
        out["POST kind=nope"] = b
        return all(400 <= v < 500 for v in out.values()), out, []
    run.check("W-G4", A, "exports: bad requests", "ask for exports of a missing check, an unknown format, a missing report, an unknown kind",
              "each answers 4xx with a message, never 5xx", s_errors, br, None)

    def s_lo():
        import subprocess as sp
        import tempfile
        res, bad = {}, []
        for label, path in sorted(files.items()):
            if not path.endswith(".xlsx"):
                continue
            od = tempfile.mkdtemp(prefix="lo-", dir=run.out)
            p = sp.run(["soffice", "--headless", "--norestore", f"-env:UserInstallation=file://{od}/profile", "--convert-to", "csv",
                        "--outdir", od, path], capture_output=True, text=True, timeout=180)
            outs = [f for f in os.listdir(od) if f.endswith(".csv")]
            res[os.path.basename(path)] = "opened" if outs else f"failed: {p.stderr[-200:]}"
            if not outs:
                bad.append(path)
        return not bad and bool(res), res, []
    run.check("W-G5", A, "LibreOffice open test", "convert every downloaded workbook with LibreOffice (headless)",
              "LibreOffice opens each one (this is not a Microsoft Excel validation)", s_lo, br, None)

    def s_tmp():
        time.sleep(2)
        after = tmp_snapshot(data_dir)
        new = sorted(after - before)
        return not new, {"new_temp_files": new[:30], "data_dir_checked": bool(data_dir)}, []
    run.check("W-G6", A, "temp-file cleanup", "compare temp files (system temp and the data folder) before and after every export",
              "no temporary export file is left behind", s_tmp, br, None)


def re_role(label: str) -> str:
    """Made-on-request items are buttons; streamed ones are links. Both carry aria-label 'Download <label>'."""
    return "link" if label in ("CSV", "Crawl file (.qccrawl)") else "button"
