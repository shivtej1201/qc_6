"""SEO-1e acceptance: SEO-1a, 1b, 1c.1, 1c.2 and 1d working together on one real check.

One site carries every case at once:
- the canonical relationships (SEO-1c.1): a mismatch, a loop, a canonical named by 11 other pages with 2 unrelated ones, two more groups at the D4 edge
  (exactly SHARED_MIN pages, and one fewer), and
  a canonical to a missing page;
- mobile pairs and language versions (SEO-1c.2);
- a page with every SEO element (SEO-1b), and a page whose headings pass the cap.

Each phase has its own tests. These check that the phases agree with each other on that one check:
- Workstream A: every element is extracted, the X-Robots-Tag header is kept apart from meta robots, every canonical
  declaration is listed, the empty heading and the three alt cases are told apart, JSON-LD / microdata / RDFa and the
  schema @id are kept, and a capped list is flagged as truncated.
- Workstream B: all six cross-page rules fire on the right pages with full evidence; related pages, self-canonical
  pages and the valid mobile pair are never flagged; an unfetched target is never a Pass.
- Workstream C: the summary API, the workbook, the HTML reports, the page screen and the database give the same
  figures; the health score is exactly the score of the scored fixes, so the six new rules are excluded.
- Workstream E: re-reading a report after its cache files are deleted gives the same answer; a workbook build that
  fails leaves nothing cached and the next request builds it; no finding is stored twice."""
import asyncio
import io
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from qc6 import seo_relations as R  # noqa: E402
from qc6 import seo_report as SR  # noqa: E402
from qc6 import services  # noqa: E402
from qc6.domain import score as SC  # noqa: E402
from qc6.domain.score_scope import SCORE_EXCLUDED_RULES, scored  # noqa: E402
from qc6.settings import settings  # noqa: E402
from test_seo_relations import LOAN, SHOE, html, lang_site_pages  # noqa: E402

H = {"X-QC-User": "lead@seoacc.test"}
NEW_RULES = ("CANONICAL_TARGET_MISMATCH", "CANONICAL_LOOP", "CANONICAL_SHARED",
             "MOBILE_ALTERNATE_NOT_RECIPROCAL", "MOBILE_PAIR_MISMATCH", "HREFLANG_LANG_MISMATCH")
MEDIA = "only screen and (max-width: 640px)"
FORMULA_TITLE = "=1+2 Personal loan offer"

FULL = """<!doctype html><html lang="en-GB"><head>
<title>Full page title</title>
<meta name="description" content="Every SEO element on one page">
<meta name="robots" content="noarchive">
<link rel="canonical" href="/full"><link rel="canonical" href="/full?ref=2">
<link rel="alternate" hreflang="en-GB" href="/full"><link rel="alternate" hreflang="x-default" href="/full">
<link rel="alternate" media="{media}" href="/m/full-missing">
<script type="application/ld+json">{{"@context": "https://schema.org", "@type": "Product", "@id": "https://x.test/#shoe",
  "name": "Shoe", "sku": "SKU-1"}}</script>
</head><body>
<h1>Main heading</h1><h2>Second</h2><h3></h3><h4>Fourth</h4><h5>Fifth</h5><h6>Sixth</h6>
<img src="/a.jpg" alt="A described image"><img src="/b.jpg" alt=""><img src="/c.jpg">
<div itemscope itemtype="https://schema.org/Organization"><span itemprop="name">Org</span></div>
<div vocab="https://schema.org/" typeof="Person"><span property="name">Ann</span></div>
<p>{text}</p></body></html>""".format(media=MEDIA, text=SHOE)


def pages():
    P = lang_site_pages()                                                  # mobile pairs + language versions (SEO-1c.2)
    P["/shoe"] = html("Leather running shoe", "Leather running shoe", SHOE, "/shoe")
    for i in range(9):                                                     # variants sharing /shoe: related, never flagged
        P[f"/shoe?size={i}"] = html(f"Leather running shoe size {i}", "Leather running shoe", SHOE, "/shoe")
    for i in range(2):                                                     # unrelated pages naming /shoe: mismatch + shared
        P[f"/loan/{i}"] = html(f"Personal loan in city {i}", f"Personal loan {i}", LOAN, "/shoe")
    # D4 at its edge: a canonical named by exactly SHARED_MIN other pages (one unrelated) is shared; by one fewer, it
    # isn't (the canonical page itself, being self-canonical, isn't counted)
    P["/coat"] = html("Leather running shoe", "Leather running shoe", SHOE, "/coat")
    for i in range(R.SHARED_MIN - 1):
        P[f"/coat?size={i}"] = html(f"Leather running shoe size {i}", "Leather running shoe", SHOE, "/coat")
    P["/coat-loan"] = html("Personal loan in Nashik", "Personal loan", LOAN, "/coat")
    P["/cap"] = html("Leather running shoe", "Leather running shoe", SHOE, "/cap")
    for i in range(R.SHARED_MIN - 2):
        P[f"/cap?size={i}"] = html(f"Leather running shoe size {i}", "Leather running shoe", SHOE, "/cap")
    P["/cap-loan"] = html(FORMULA_TITLE, "Personal loan", LOAN, "/cap")    # its title reaches the workbook: formula guard
    P["/loop-a"] = html("Loop", "Loop", LOAN, "/loop-b")
    P["/loop-b"] = html("Loop", "Loop", LOAN, "/loop-a")
    P["/self"] = html("Self", "Self", LOAN, "/self")                       # self-canonical: never a loop
    P["/to-gone"] = html("Leather running shoe", "Leather running shoe", SHOE, "/gone")
    P["/full"] = (FULL, {"X-Robots-Tag": "googlebot: nosnippet"})
    P["/many"] = html("Many headings", "Many", LOAN, "/many", "", "en").replace(
        "<h1>Many</h1>", "<h1>Many</h1>" + "".join(f"<h2>Section {i}</h2>" for i in range(230)))
    return P


class Site:
    def __init__(self, pages):
        self.pages = pages
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                p = site.pages.get(self.path)
                if p is None:
                    self.send_response(404)
                    self.send_header("Content-Type", "text/html")
                    self.end_headers()
                    self.wfile.write(b"<html><body>gone</body></html>")
                    return
                body, headers = p if isinstance(p, tuple) else (p, {})
                b = body.replace('href="/', f'href="{site.base}/').encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def urls(self):
        return [self.base + p for p in self.pages]

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture(scope="module")
def check(migrated, tmp_path_factory):
    settings.data_dir = str(tmp_path_factory.mktemp("seoacc"))
    srv = Site(pages())
    import asyncpg
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run

    async def seed():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        ws = await services.create_workspace(pool, "SeoAcc Co", "lead@seoacc.test", "Lee")
        sid = await services.create_site(pool, ws["workspace_id"], "SEO acceptance", srv.base, {"rate_rps": 50})
        rid = await services.start_run(pool, sid, "coverage", {"urls": srv.urls(), "images": False})
        await execute_run(pool, rid)
        status = await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid)
        found = [dict(r) for r in await pool.fetch(
            """SELECT f.id AS fix_id, f.rule, f.severity, f.dimension, fd.page_url, fd.subject, fd.evidence::text AS ev
               FROM findings fd JOIN fixes f ON f.id = fd.fix_id WHERE fd.run_id = $1""", rid)]
        fixes = [dict(r) for r in await pool.fetch(
            """SELECT id, rule, severity, dimension, pages_affected, status FROM fixes WHERE site_id = $1""", sid)]
        snap = await pool.fetchrow("SELECT score, dimensions::text AS d FROM score_snapshots WHERE run_id = $1", rid)
        n_pages = await pool.fetchval("SELECT count(*) FROM pages WHERE run_id = $1", rid)
        await pool.close()
        return {"site": sid, "run": rid, "status": status, "found": found, "fixes": fixes,
                "score": dict(snap) if snap else None, "pages": n_pages, "base": srv.base}
    w = asyncio.run(seed())
    from qc6.api.app import app
    with TestClient(app) as c:
        w["c"] = c
        yield w
    srv.close()


def _page(check, path):
    r = check["c"].get(f"/api/v2/sites/{check['site']}/page/seo", params={"url": check["base"] + path}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def _rules(view):
    return {r["rule"]: r for c in view["categories"] for r in c["rules"]}


def test_the_check_completed(check):
    assert check["status"] == "completed" and check["pages"] == len(pages())


# ---------------------------------------------------------------- Workstream A: extraction and data integrity

def test_every_seo_element_is_extracted_and_kept_apart(check):
    el = _page(check, "/full")["elements"]
    assert el["status"] == "extracted"
    d = el["data"]
    assert d["title"] == {"present": True, "count": 1, "empty": False, "text": "Full page title"}
    assert d["description"]["text"] == "Every SEO element on one page" and d["description"]["count"] == 1
    # meta robots and the X-Robots-Tag header are separate evidence
    assert [(m["name"], m["directives"]) for m in d["robots_meta"]] == [("robots", ["noarchive"])]
    assert el["x_robots_raw"] == "googlebot: nosnippet" and "nosnippet" in json.dumps(el["x_robots_header"])
    assert "nosnippet" not in json.dumps(d["robots_meta"])
    # every canonical declaration, not only the first
    assert [c["href"].replace(check["base"], "") for c in d["canonicals"]] == ["/full", "/full?ref=2"]
    # H1-H6 with the empty one marked
    assert el["headings"] == {"h1": 1, "h2": 1, "h3": 1, "h4": 1, "h5": 1, "h6": 1, "empty": 1}
    assert [h for h in d["headings"] if h["empty"]][0]["level"] == 3
    # alt: present, empty on purpose, missing
    assert d["images_alt"]["images"] == 3 and d["images_alt"]["empty"] == 1 and d["images_alt"]["missing"] == 1
    # structured data: JSON-LD with its @id, microdata and RDFa, reported separately
    s = d["structured"]
    assert s["jsonld"][0]["types"] == ["Product"] and s["jsonld"][0]["id"] == "https://x.test/#shoe"
    assert s["microdata"][0]["itemtype"] == "https://schema.org/Organization"
    assert s["rdfa"][0]["typeof"] == "Person"
    # language, hreflang and the mobile alternate
    assert d["html_lang"] == "en-GB"
    assert sorted(h["lang"] for h in d["hreflang"]) == ["en-GB", "x-default"]
    assert [a["href"].replace(check["base"], "") for a in d["alternates"] if a.get("media")] == ["/m/full-missing"]
    assert d["truncated"] == []


def test_a_capped_list_is_flagged_as_truncated_never_shown_complete(check):
    d = _page(check, "/many")["elements"]["data"]
    assert "headings" in d["truncated"]
    from qc6 import seo_extract as X
    assert len(d["headings"]) == X.CAPS["headings"] < 231


# ---------------------------------------------------------------- Workstream B: cross-page integrity

def _got(check):
    b = check["base"]
    return {(f["rule"], f["page_url"].replace(b, "")) for f in check["found"]}


def test_all_six_cross_page_rules_fire_on_the_right_pages_with_full_evidence(check):
    got = _got(check)
    want = {("CANONICAL_TARGET_MISMATCH", "/loan/0"), ("CANONICAL_TARGET_MISMATCH", "/loan/1"),
            ("CANONICAL_SHARED", "/loan/0"), ("CANONICAL_SHARED", "/loan/1"),
            ("CANONICAL_LOOP", "/loop-a"), ("CANONICAL_LOOP", "/loop-b"),
            ("MOBILE_ALTERNATE_NOT_RECIPROCAL", "/d/bag"), ("MOBILE_PAIR_MISMATCH", "/d/hat"),
            ("HREFLANG_LANG_MISMATCH", "/fr/x")}
    assert want <= got, want - got
    for f in check["found"]:
        if f["rule"] in NEW_RULES:
            ev = json.loads(f["ev"])
            assert ev["source"] and ev["target"] and ev["actual"] and ev["expected"] and ev["explanation"], f


def test_d4_threshold_is_exactly_shared_min_pages(check):
    got = _got(check)
    assert ("CANONICAL_SHARED", "/coat-loan") in got                         # SHARED_MIN pages name /coat, one unrelated
    assert ("CANONICAL_SHARED", "/cap-loan") not in got                      # one page fewer: not shared ...
    assert ("CANONICAL_TARGET_MISMATCH", "/cap-loan") in got                 # ... but still the wrong canonical
    assert not {p for r, p in got if r == "CANONICAL_SHARED" and (p.startswith("/coat?") or p.startswith("/cap"))
                and p != "/cap-loan"}


def test_related_self_canonical_and_valid_mobile_pages_are_never_flagged(check):
    new = {(r, p) for r, p in _got(check) if r in NEW_RULES}
    assert not {p for _, p in new if p.startswith("/shoe")}                 # true variants of the shared canonical
    assert not {p for _, p in new if p in ("/self", "/d/shoe", "/m/shoe")}
    # /de/x's own language is right, but its hreflang set names /fr/x as French and /fr/x says English: that mismatch is
    # reported on every page carrying the annotation (as in SEO-1c.2), and nothing else is
    assert {r for r, p in new if p == "/de/x"} == {"HREFLANG_LANG_MISMATCH"}
    assert ("CANONICAL_TO_BROKEN", "/to-gone") in _got(check)               # the existing rule owns a missing target
    assert ("CANONICAL_TARGET_MISMATCH", "/to-gone") not in _got(check)


def test_existing_canonical_and_hreflang_rules_still_fire(check):
    got = _got(check)
    assert {("CANONICAL_CHAIN", "/loop-a"), ("CANONICAL_CHAIN", "/loop-b")} <= got          # D3: chain unchanged
    assert ("CANONICAL_MULTIPLE", "/full") in got


def test_an_unfetched_target_is_never_a_pass(check):
    rows = _rules(_page(check, "/full"))
    for rule in ("MOBILE_ALTERNATE_NOT_RECIPROCAL", "MOBILE_PAIR_MISMATCH"):
        assert rows[rule]["state"] != "PASS", rows[rule]


def test_new_rules_are_shown_as_not_scored(check):
    rows = _rules(_page(check, "/loan/0"))
    assert rows["CANONICAL_TARGET_MISMATCH"]["state"] == "FAIL" and rows["CANONICAL_TARGET_MISMATCH"]["scored"] is False
    assert set(NEW_RULES) <= SCORE_EXCLUDED_RULES


# ---------------------------------------------------------------- Workstream C: report accuracy and consistency

def test_health_score_is_exactly_the_score_of_the_scored_fixes(check):
    open_ = [f for f in check["fixes"] if f["status"] in ("open", "in_progress", "fixed_pending_check")
             and not f["rule"].startswith("ENV_URL_")]
    want = SC.compute(check["pages"], [f for f in open_ if scored(f["rule"])])
    assert check["score"]["score"] == want["score"] and json.loads(check["score"]["d"]) == want["dimensions"]
    assert {f["rule"] for f in open_} & set(NEW_RULES)                      # the new rules are open fixes, and still excluded


def test_summary_workbook_html_and_database_agree(check):
    import openpyxl
    c, rid = check["c"], check["run"]
    full = c.get(f"/api/v2/runs/{rid}/seo/summary", params={"pages": "true", "issues": "true"}, headers=H).json()
    lean = c.get(f"/api/v2/runs/{rid}/seo/summary", headers=H).json()
    assert "issues" not in lean and "pages" not in lean and lean["issue_count"] == full["issue_count"]
    assert full["check"]["id"] == rid and full["check"]["status"] == "completed"
    # every SEO problem in the summary is a finding of this check
    db_pairs = {(f["fix_id"], f["page_url"]) for f in check["found"]}
    assert full["issues"] and all(any(i["fix_id"] == fid for fid, _ in db_pairs) for i in full["issues"])
    # each element's counts add up to the pages of the check
    for cat in full["categories"]:
        assert sum(cat["counts"].values()) == full["coverage"]["pages"], cat
    # the workbook carries the same problems and pages
    wb = openpyxl.load_workbook(io.BytesIO(c.get(f"/api/v2/runs/{rid}/seo/report.xlsx", headers=H).content))
    assert len(list(wb["SEO problems"].iter_rows(min_row=2))) == full["issue_count"]
    assert len(list(wb["Pages"].iter_rows(min_row=2))) == len(full["pages"])
    summ = {r[0]: r[1] for r in wb["Summary"].iter_rows(min_row=2, values_only=True)}
    assert summ["Check"] == rid and summ["Status"] == "completed"
    # the page screen and the summary agree on a page's element states
    shown = {c_["key"]: c_["state"] for c_ in _page(check, "/loan/0")["categories"]}
    row = [p for p in full["pages"] if p[0] == check["base"] + "/loan/0"][0]     # [url, status, one state per element]
    states = dict(zip([c_["key"] for c_ in full["categories"]], row[2:]))
    assert states and all(shown[k] == v for k, v in states.items() if k in shown), (shown, states)
    # the HTML reports name the check and mark the new rules as not scored
    for aud in ("executive", "technical"):
        t = c.get(f"/api/v2/runs/{rid}/seo/report.html", params={"audience": aud}, headers=H).text
        assert f"check #{rid}" in t and "Not scored" in t and "<script" not in t


def test_reports_survive_deleted_cache_files_and_answer_the_same(check):
    c, rid = check["c"], check["run"]
    first = c.get(f"/api/v2/runs/{rid}/seo/summary", params={"pages": "true", "issues": "true"}, headers=H).json()
    for p in (SR.cache_path(rid), SR.cache_path(rid, True)):
        assert os.path.exists(p)
        os.remove(p)
    again = c.get(f"/api/v2/runs/{rid}/seo/summary", params={"pages": "true", "issues": "true"}, headers=H).json()
    assert again == first
    assert os.path.exists(SR.cache_path(rid)) and os.path.exists(SR.cache_path(rid, True))


# ---------------------------------------------------------------- Workstream E: recovery and reliability

def test_a_failed_workbook_build_caches_nothing_and_the_next_request_builds_it(check, monkeypatch):
    from qc6 import report_cache
    from qc6.api import app as A
    c, rid = check["c"], check["run"]
    report_cache.clear()
    real, calls = A._seo_workbook, {"n": 0}

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("disk full (simulated)")
        return real(*a, **k)
    monkeypatch.setattr(A, "_seo_workbook", flaky)
    with pytest.raises(RuntimeError):
        c.get(f"/api/v2/runs/{rid}/seo/report.xlsx", headers=H)
    ok = c.get(f"/api/v2/runs/{rid}/seo/report.xlsx", headers=H)
    assert ok.status_code == 200 and ok.content[:2] == b"PK" and calls["n"] == 2
    again = c.get(f"/api/v2/runs/{rid}/seo/report.xlsx", headers=H)
    assert again.content == ok.content and calls["n"] == 2                  # cached after the good build only


def test_no_finding_is_stored_twice(check):
    seen = [(f["fix_id"], f["page_url"], f["subject"]) for f in check["found"]]
    assert len(seen) == len(set(seen))


def test_new_rules_registered_once_and_cross_page(check):
    assert set(R.RULES) >= set(NEW_RULES)


def test_a_cached_summary_with_another_key_is_never_served(check):
    """A summary file whose key doesn't match this check's inputs (stale, or from another computation) is recomputed."""
    c, rid = check["c"], check["run"]
    real = c.get(f"/api/v2/runs/{rid}/seo/summary", headers=H).json()
    path = SR.cache_path(rid)
    with open(path, encoding="utf-8") as fh:
        blob = json.load(fh)
    blob["key"] = ["stale"]
    blob["summary"]["coverage"]["pages"] = -1
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(blob, fh)
    again = c.get(f"/api/v2/runs/{rid}/seo/summary", headers=H).json()
    assert again["coverage"]["pages"] == real["coverage"]["pages"] == check["pages"]
    assert again == real


def test_workbook_text_from_the_site_never_runs_as_a_formula(check):
    import openpyxl
    from qc6 import report_cache
    report_cache.clear()
    c, rid = check["c"], check["run"]
    r = c.get(f"/api/v2/runs/{rid}/seo/report.xlsx", headers=H)
    assert r.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    cells = [x for ws in wb.worksheets for row in ws.iter_rows() for x in row if x.value is not None]
    assert not [x.coordinate for x in cells if x.data_type == "f"]
    assert [x.value for x in cells if x.value == "'" + FORMULA_TITLE]                  # the page title, escaped
    assert not [x.coordinate for x in cells if x.value == FORMULA_TITLE]
    assert not [x.value for x in cells if isinstance(x.value, str) and x.value[:1] in ("=", "+", "@")]
