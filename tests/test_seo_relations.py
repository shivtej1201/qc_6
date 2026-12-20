"""SEO-1c.1: cross-page canonical relationships (qc6.seo_relations) — CANONICAL_TARGET_MISMATCH, CANONICAL_LOOP,
CANONICAL_SHARED — their evidence, the relationship record (qc_seo_relations) and the score guard: the new rules are
shown, never counted in the health score."""
import asyncio
import hashlib
import json
import os
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import seo_extract as X  # noqa: E402
from qc6 import seo_relations as R  # noqa: E402
from qc6 import seo_status as S  # noqa: E402
from qc6.domain import score as SC  # noqa: E402
from qc6.domain.score_scope import SCORE_EXCLUDED_RULES, scored  # noqa: E402

H = "https://www.example.com"
SHOE = ("Leather running shoe with a cushioned sole, breathable mesh lining and a reinforced heel cup for long "
        "distances on road and track. Available in five colours and every half size from five to thirteen. The upper "
        "is cut from full grain leather, stitched by hand and treated against rain. A removable insole supports the arch, "
        "the outsole grips wet pavement and the laces are waxed cotton. Free returns within thirty days; care guide "
        "included with every pair shipped from our workshop.")
LOAN = ("Our personal loan offers fixed monthly instalments, no prepayment charges after six months and approval "
        "within two working days. Check your eligibility with your monthly income and city before you apply. Interest "
        "rates start at ten percent yearly for salaried applicants; self employed borrowers need audited statements. "
        "Disbursal goes straight into your bank account, tenure runs from one to five years and a processing fee "
        "applies. Documents: identity proof, address proof, salary slips and bank statements.")


def html(title, h1, text, canonical=None, extra_head=""):
    can = f'<link rel="canonical" href="{canonical}">' if canonical else ""
    return (f"<!doctype html><html lang='en'><head><title>{title}</title>{can}{extra_head}</head>"
            f"<body><h1>{h1}</h1><p>{text}</p></body></html>")


def fp(text):
    from qc6.linkgraph import text_simhash
    return text_simhash(f"<html><body><p>{text}</p></body></html>")


def site(pages):
    """pages: url -> (title, h1, text, canonical, status, noindex, extra_head). Returns analyse() inputs."""
    rows, els, fps, tpl = [], {}, {}, {}
    for u, p in pages.items():
        title, h1, text, can = p[:4]
        status = p[4] if len(p) > 4 else 200
        noindex = p[5] if len(p) > 5 else False
        extra = p[6] if len(p) > 6 else ""
        rows.append({"url": u, "final_url": u, "http_status": status, "canonical_url": can or "", "noindex": noindex})
        if status == 200:
            els[u] = X.extract(html(title, h1, text, can, extra), u)
            fps[u] = fp(text)  # may be None for very short text
        tpl[u] = 1
    return rows, els, fps, tpl


def run(pages, **kw):
    return R.analyse(*site(pages), **kw)


def rules(res):
    return sorted((u, r) for u, r, *_ in res["problems"])


# ------------------------------------------------------------------ CANONICAL_TARGET_MISMATCH
def test_canonical_to_a_clearly_different_page_is_a_mismatch_with_full_evidence():
    res = run({f"{H}/shoe": ("Leather running shoe", "Leather running shoe", SHOE, f"{H}/loan"),
               f"{H}/loan": ("Personal loan in Pune", "Personal loan", LOAN, None)})
    assert rules(res) == [(f"{H}/shoe", "CANONICAL_TARGET_MISMATCH")]
    url, rule, subject, fields, ev = res["problems"][0]
    assert subject == f"{H}/loan" and "Leather running shoe" in fields["value"]
    # master prompt §6 acceptance: source page, target page, actual values and explanation
    assert ev["source"] == f"{H}/shoe" and ev["target"] == f"{H}/loan"
    a = ev["actual"]
    assert a["source"]["title"] == "Leather running shoe" and a["target"]["title"] == "Personal loan in Pune"
    assert a["source"]["h1"] == "Leather running shoe" and a["target"]["h1"] == "Personal loan"
    assert a["target"]["status"] == 200 and a["target"]["indexable"] is True
    assert a["signals"]["title"] == "different" and a["signals"]["text"] == "different"
    assert ev["expected"] and ev["explanation"] and ev["method"] == R.METHOD
    assert f"{H}/shoe" in res["judged"]["CANONICAL_TARGET_MISMATCH"]
    rel = next(r for r in res["relations"] if r["source_url"] == f"{H}/shoe")
    assert rel["verdict"] == "mismatch" and rel["data"]["explanation"] == ev["explanation"]


def test_parameter_slash_and_case_variants_are_not_mismatches():
    res = run({f"{H}/shoe?colour=red": ("Leather running shoe – red", "Leather running shoe", SHOE, f"{H}/shoe"),
               f"{H}/Shoe/": ("Leather running shoe", "Leather running shoe", SHOE, f"{H}/shoe"),
               f"{H}/shoe": ("Leather running shoe", "Leather running shoe", SHOE, f"{H}/shoe")})
    assert rules(res) == []
    v = {r["source_url"]: r["verdict"] for r in res["relations"]}
    assert set(v.values()) <= {"variant", "same"}
    assert {f"{H}/shoe?colour=red", f"{H}/Shoe/", f"{H}/shoe"} <= res["judged"]["CANONICAL_TARGET_MISMATCH"]


def test_url_similarity_alone_never_makes_pages_related():
    """Two addresses that look alike but have different content: the variant key doesn't excuse a clear mismatch."""
    res = run({f"{H}/item?id=1": ("Leather running shoe", "Leather running shoe", SHOE, f"{H}/item"),
               f"{H}/item": ("Personal loan in Pune", "Personal loan", LOAN, None)})
    assert rules(res) == [(f"{H}/item?id=1", "CANONICAL_TARGET_MISMATCH")]


def test_valid_mobile_to_desktop_canonical_is_never_flagged():
    """m. page -> www. page (the desktop page names it as its mobile alternate): a valid pair, not a mismatch, even
    when the mobile page's title and text are shorter."""
    m, d = "https://m.example.com/shoe", f"{H}/shoe"
    alt = f'<link rel="alternate" media="only screen and (max-width: 640px)" href="{m}">'
    res = run({m: ("Running shoe", "Shoe", "Leather running shoe, cushioned sole.", d),
               d: ("Leather running shoe", "Leather running shoe", SHOE, None, 200, False, alt)})
    assert rules(res) == []
    rel = res["relations"][0]
    assert rel["verdict"] in ("variant", "same", "review") and rel["data"].get("mobile_pair") in (True, None)


def test_different_product_identifiers_are_a_mismatch():
    ld = '<script type="application/ld+json">{{"@type": "Product", "name": "Shoe", "sku": "{}"}}</script>'
    res = run({f"{H}/shoe-41": ("Leather running shoe", "Leather running shoe", SHOE, f"{H}/shoe-42", 200, False, ld.format("SKU-41")),
               f"{H}/shoe-42": ("Leather running shoe", "Leather running shoe", SHOE, None, 200, False, ld.format("SKU-42"))})
    assert rules(res) == [(f"{H}/shoe-41", "CANONICAL_TARGET_MISMATCH")]
    assert res["problems"][0][4]["actual"]["product_ids"] == ["SKU-41", "SKU-42"]


def test_mixed_signals_are_review_and_not_judged():
    """Same title, different text: neither clearly the same nor clearly different -> no finding, never PASS."""
    res = run({f"{H}/a": ("Leather running shoe", "Running shoes", LOAN, f"{H}/b"),
               f"{H}/b": ("Leather running shoe", "Shoe care", SHOE, None)})
    assert rules(res) == []
    assert res["relations"][0]["verdict"] == "review"
    assert f"{H}/a" not in res["judged"]["CANONICAL_TARGET_MISMATCH"]


@pytest.mark.parametrize("status, noindex", [(404, False), (301, False), (200, True)])
def test_broken_redirected_or_noindex_target_is_left_to_the_existing_rules(status, noindex):
    pages = {f"{H}/shoe": ("Leather running shoe", "Leather running shoe", SHOE, f"{H}/t"),
             f"{H}/t": ("Personal loan", "Personal loan", LOAN, None, status, noindex)}
    res = run(pages)
    assert rules(res) == []                                            # CANONICAL_TO_* reports it, not a second rule
    assert f"{H}/shoe" not in res["judged"]["CANONICAL_TARGET_MISMATCH"]
    assert res["relations"][0]["verdict"] in ("target_unusable", "not_tested")


def test_one_clear_difference_on_the_same_page_type_is_only_review():
    """Title clearly different, nothing else known (no H1, text too short to fingerprint): not enough for a finding."""
    res = run({f"{H}/a": ("Leather running shoe", "", "short", f"{H}/b"),
               f"{H}/b": ("Personal loan in Pune", "", "short", None)})
    assert rules(res) == [] and res["relations"][0]["verdict"] == "review"
    assert res["relations"][0]["data"]["signals"] == {"title": "different", "h1": None, "text": None}


def test_partly_alike_titles_are_mixed_not_different():
    """Titles sharing some words (Jaccard between the thresholds) are mixed: with one other clear difference that is
    review, not a mismatch."""
    res = run({f"{H}/a": ("Leather running shoe in red", "", SHOE, f"{H}/b"),
               f"{H}/b": ("Leather running shoe care kit and polish", "", LOAN, None)})
    sig = res["relations"][0]["data"]
    assert R.TITLE_DIFF < sig["title_similarity"] < R.TITLE_SAME and sig["signals"]["title"] == "mixed"
    assert sig["signals"]["text"] == "different" and rules(res) == [] and res["relations"][0]["verdict"] == "review"


def test_target_that_answered_an_error_page_is_left_to_the_existing_rules():
    """The target's error page was read (it has extracted elements): still not compared, CANONICAL_TO_BROKEN reports it."""
    rows, els, fps, tpl = site({f"{H}/shoe": ("Leather running shoe", "Leather running shoe", SHOE, f"{H}/t"),
                                f"{H}/t": ("Personal loan", "Personal loan", LOAN, None)})
    rows[1]["http_status"] = 404
    res = R.analyse(rows, els, fps, tpl)
    assert rules(res) == [] and res["relations"][0]["verdict"] == "target_unusable"
    assert f"{H}/shoe" not in res["judged"]["CANONICAL_TARGET_MISMATCH"]


def test_target_not_fetched_is_not_tested():
    res = run({f"{H}/shoe": ("Leather running shoe", "Leather running shoe", SHOE, f"{H}/elsewhere")})
    assert rules(res) == [] and res["relations"][0]["verdict"] == "not_tested"
    assert f"{H}/shoe" not in res["judged"]["CANONICAL_TARGET_MISMATCH"]
    assert f"{H}/shoe" not in res["judged"]["CANONICAL_LOOP"]


def test_page_without_extraction_decides_nothing():
    """V5 imports and checks from before SEO-1b have no extraction: no verdict, not judged."""
    rows, els, fps, tpl = site({f"{H}/shoe": ("Leather running shoe", "Leather running shoe", SHOE, f"{H}/loan"),
                                f"{H}/loan": ("Personal loan", "Personal loan", LOAN, None)})
    res = R.analyse(rows, {}, fps, tpl)
    assert res["problems"] == [] and res["relations"] == []
    assert not res["judged"]["CANONICAL_TARGET_MISMATCH"] and not res["judged"]["CANONICAL_SHARED"]


# ------------------------------------------------------------------ CANONICAL_LOOP
def test_two_and_three_page_loops_are_reported_on_every_page_in_them():
    res = run({f"{H}/a": ("A", "A", SHOE, f"{H}/b"), f"{H}/b": ("A", "A", SHOE, f"{H}/a"),
               f"{H}/x": ("X", "X", LOAN, f"{H}/y"), f"{H}/y": ("X", "X", LOAN, f"{H}/z"), f"{H}/z": ("X", "X", LOAN, f"{H}/x"),
               f"{H}/ok": ("O", "O", SHOE, f"{H}/a")})                      # leads into a loop, isn't in it
    loops = sorted(u for u, r, *_ in res["problems"] if r == "CANONICAL_LOOP")
    assert loops == [f"{H}/a", f"{H}/b", f"{H}/x", f"{H}/y", f"{H}/z"]
    ev = next(e for u, r, s, f, e in res["problems"] if r == "CANONICAL_LOOP" and u == f"{H}/x")
    assert ev["actual"]["loop"] == [f"{H}/x", f"{H}/y", f"{H}/z", f"{H}/x"] and ev["target"] == f"{H}/y"
    assert f"{H}/ok" in res["judged"]["CANONICAL_LOOP"]
    assert res["counts"]["loops"] == 5


def test_a_page_leading_into_a_loop_is_not_in_it_whatever_the_order():
    """The walk starting at the lead-in page closes the loop: only the pages on the cycle are reported."""
    res = run({f"{H}/in": ("O", "O", SHOE, f"{H}/a"), f"{H}/a": ("A", "A", SHOE, f"{H}/b"), f"{H}/b": ("A", "A", SHOE, f"{H}/a")})
    assert sorted(u for u, r, *_ in res["problems"] if r == "CANONICAL_LOOP") == [f"{H}/a", f"{H}/b"]
    assert f"{H}/in" in res["judged"]["CANONICAL_LOOP"]


def test_a_chain_that_ends_is_not_a_loop():
    res = run({f"{H}/a": ("A", "A", SHOE, f"{H}/b"), f"{H}/b": ("A", "A", SHOE, f"{H}/c"), f"{H}/c": ("A", "A", SHOE, None)})
    assert not [p for p in res["problems"] if p[1] == "CANONICAL_LOOP"]
    assert {f"{H}/a", f"{H}/b", f"{H}/c"} <= res["judged"]["CANONICAL_LOOP"]


def test_loop_through_an_unfetched_page_is_undecided():
    res = run({f"{H}/a": ("A", "A", SHOE, f"{H}/b"), f"{H}/b": ("A", "A", SHOE, f"{H}/missing")})
    assert not res["problems"]
    assert f"{H}/a" not in res["judged"]["CANONICAL_LOOP"]


# ------------------------------------------------------------------ CANONICAL_SHARED
def _shared(n_variants, unrelated, other="loan"):
    pages = {f"{H}/shoe": ("Leather running shoe", "Leather running shoe", SHOE, None)}
    for i in range(n_variants):
        pages[f"{H}/shoe?size={i}"] = (f"Leather running shoe size {i}", "Leather running shoe", SHOE, f"{H}/shoe")
    for i in range(unrelated):
        pages[f"{H}/{other}/{i}"] = (f"Personal loan in city {i}", f"Personal loan {i}", LOAN, f"{H}/shoe")
    return pages


def test_many_pages_sharing_a_canonical_with_unrelated_ones_is_reported_on_those():
    res = run(_shared(9, 2))                                               # 11 pages name /shoe
    shared = sorted(u for u, r, *_ in res["problems"] if r == "CANONICAL_SHARED")
    assert shared == [f"{H}/loan/0", f"{H}/loan/1"]
    ev = next(e for u, r, s, f, e in res["problems"] if r == "CANONICAL_SHARED")
    assert ev["actual"]["group_size"] == 11 and ev["actual"]["clearly_other_pages"] == 2
    assert ev["actual"]["variants_or_same"] == 9 and ev["target"] == f"{H}/shoe"
    assert f"{H}/shoe?size=0" in res["judged"]["CANONICAL_SHARED"]


def test_many_true_variants_sharing_a_canonical_is_fine():
    res = run(_shared(15, 0))
    assert not [p for p in res["problems"] if p[1] == "CANONICAL_SHARED"]


def test_shared_threshold_is_per_site():
    assert not [p for p in run(_shared(5, 1))["problems"] if p[1] == "CANONICAL_SHARED"]      # 6 < 10
    assert [p for p in run(_shared(5, 1), shared_min=5)["problems"] if p[1] == "CANONICAL_SHARED"]


def test_shared_is_not_judged_on_a_spot_check():
    res = run(_shared(9, 2), spot=True)
    assert not [p for p in res["problems"] if p[1] == "CANONICAL_SHARED"] and res["judged"]["CANONICAL_SHARED"] == set()


# ------------------------------------------------------------------ score guard
def test_new_rules_never_change_the_health_score():
    base = [{"rule": "TITLE_MISSING", "severity": "high", "dimension": "content", "pages": 3},
            {"rule": "ENV_URL_ON_PRODUCTION", "severity": "high", "dimension": "technical", "pages": 1}]
    extra = [{"rule": r, "severity": "high", "dimension": "technical", "pages": 50} for r in R.RULES]
    keep = lambda fs: [f for f in fs if scored(f["rule"])]                 # what snapshot_score passes on
    assert keep(base + extra) == keep(base)
    norm = lambda fs: [{**f, "pages_affected": f["pages"]} for f in fs]
    assert SC.compute(100, norm(keep(base + extra))) == SC.compute(100, norm(keep(base)))
    assert SC.explain(100, norm(keep(base + extra))) == SC.explain(100, norm(keep(base)))
    assert set(R.RULES) == SCORE_EXCLUDED_RULES
    assert all(not scored(r) for r in R.RULES) and not scored("ENV_URL_ON_PRODUCTION") and scored("TITLE_MISSING")


def test_snapshot_score_filters_through_score_scope():
    import inspect
    from qc6.workers import analysis
    src = inspect.getsource(analysis.snapshot_score)
    assert "scored(" in src and "NOT LIKE 'ENV" in src                    # the existing SQL exclusion stays


def test_rules_are_registered_and_cross_page():
    from qc6.domain import rule_checkers as RC
    from qc6.domain.rules import RULES
    from qc6.workers.analysis import CROSS_PAGE_RULES, SITE_DEPENDENT_RULES
    for r in R.RULES:
        assert r in RULES and RC.RULE_CHECKER[r] == "seo_relations" and S.CATEGORY_OF[r] == "canonical"
    assert {"CANONICAL_LOOP", "CANONICAL_SHARED"} <= CROSS_PAGE_RULES and "CANONICAL_TARGET_MISMATCH" in SITE_DEPENDENT_RULES
    assert RULES["CANONICAL_TARGET_MISMATCH"].severity == "high"
    assert RULES["CANONICAL_LOOP"].severity == "medium" and RULES["CANONICAL_SHARED"].severity == "low"


def test_a_check_from_before_seo1c_shows_the_new_rules_not_tested():
    rec = {"version": S.JUDGED_VERSION, "whole": True, "spot": False, "modes": {}, "listed": set(), "outcome": None}
    for r in R.RULES:
        assert S.rule_state(r, f"{H}/a", None, rec, {}, None, set(), False) == (S.NOT_TESTED, "rule_newer")
        assert S.rule_state(r, f"{H}/a", None, {**rec, "relations": True}, {}, None, set(), False)[0] == S.PASS
    assert S.outcome_of("rule_newer") == "not_recorded"


# ------------------------------------------------------------------ the record
def _own_db(tmp_path, monkeypatch, run_id=1):
    from qc6.settings import settings
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    d = tmp_path / "runs" / str(run_id)
    d.mkdir(parents=True, exist_ok=True)
    return str(d / "coverage.db")


def test_store_and_read_relations(tmp_path, monkeypatch):
    from qc6.workers import coverage
    db = _own_db(tmp_path, monkeypatch)
    res = run(_shared(9, 2))
    coverage._store_seo_relations(1, db, "job", res["relations"])
    coverage._store_seo_relations(1, db, "job", res["relations"])           # repeated processing: same rows
    c = sqlite3.connect(db)
    assert c.execute("SELECT count(*), count(DISTINCT source_url) FROM qc_seo_relations").fetchone() == (11, 11)
    c.close()
    own = S._read_local(db, f"{H}/loan/0")["relations"]
    assert own["canonical"]["target_url"] == f"{H}/shoe" and own["canonical"]["verdict"] == "mismatch"
    assert own["canonical"]["source"]["title"] == "Personal loan in city 0"
    tgt = S._read_local(db, f"{H}/shoe")["relations"]
    assert tgt["canonical"] is None and tgt["named_by_count"] == 11 and not tgt["named_by_capped"]


def test_pages_with_other_content_are_listed_first(tmp_path, monkeypatch):
    from qc6.workers import coverage
    db = _own_db(tmp_path, monkeypatch)
    coverage._store_seo_relations(1, db, "job", run(_shared(9, 2, other="zz-loan"))["relations"])   # sort after /shoe?size
    tgt = S._read_local(db, f"{H}/shoe")["relations"]
    assert [x["verdict"] for x in tgt["named_by"][:2]] == ["mismatch", "mismatch"]
    assert all(x["verdict"] != "mismatch" for x in tgt["named_by"][2:])


def test_a_relation_that_disappears_on_reprocessing_is_removed(tmp_path, monkeypatch):
    """INSERT OR REPLACE alone would keep a page's old relationship when the next run of the step has none for it."""
    from qc6.workers import coverage
    db = _own_db(tmp_path, monkeypatch)
    rels = run(_shared(9, 2))["relations"]
    coverage._store_seo_relations(1, db, "job", rels)
    coverage._store_seo_relations(1, db, "job", rels[:3])
    c = sqlite3.connect(db)
    assert c.execute("SELECT count(*) FROM qc_seo_relations").fetchone()[0] == 3
    c.close()


def test_store_never_writes_into_another_database(tmp_path, monkeypatch):
    from qc6.workers import coverage
    _own_db(tmp_path, monkeypatch)
    other = tmp_path / "v5" / "coverage.db"
    other.parent.mkdir()
    c = sqlite3.connect(other)
    c.execute("CREATE TABLE on_page_seo_pages (source_page_url TEXT)")
    c.commit()
    c.close()
    digest = hashlib.sha256(other.read_bytes()).hexdigest()
    coverage._store_seo_relations(1, str(other), "job", run(_shared(9, 2))["relations"])
    assert hashlib.sha256(other.read_bytes()).hexdigest() == digest


def test_extraction_v2_keeps_alternates_and_product_id():
    e = X.extract(html("T", "T", "x", None, '<link rel="alternate" media="only screen and (max-width: 640px)" href="https://m.example.com/p">'
                       '<script type="application/ld+json">{"@type": "Product", "gtin13": "4006381333931"}</script>'), f"{H}/p")
    assert e["v"] == 2 and e["alternates"][0]["resolved"] == "https://m.example.com/p" and e["alternates"][0]["media"]
    assert R.product_id(e) == "4006381333931"


# ================================================================== a real check (PostgreSQL)
class RelSite:
    """A small site with known canonical relationships (one host)."""

    def __init__(self):
        P = {}
        P["/"] = html("Home", "Home", "Welcome. " + SHOE)
        P["/shoe"] = html("Leather running shoe", "Leather running shoe", SHOE, "/shoe")
        for i in range(9):
            P[f"/shoe?size={i}"] = html(f"Leather running shoe size {i}", "Leather running shoe", SHOE, "/shoe")
        for i in range(2):
            P[f"/loan/{i}"] = html(f"Personal loan in city {i}", f"Personal loan {i}", LOAN, "/shoe")
        P["/loop-a"] = html("Loop", "Loop", LOAN, "/loop-b")
        P["/loop-b"] = html("Loop", "Loop", LOAN, "/loop-a")
        P["/to-gone"] = html("Leather running shoe", "Leather running shoe", SHOE, "/gone")
        self.pages = P
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                body = site.pages.get(self.path)
                if body is None:
                    self.send_response(404)
                    self.send_header("Content-Type", "text/html")
                    self.end_headers()
                    self.wfile.write(b"<html><body>gone</body></html>")
                    return
                b = body.replace('href="/', f'href="{site.base}/').encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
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


def _go(pg_pool, fn):
    async def main():
        pool = await pg_pool()
        try:
            return await fn(pool)
        finally:
            await pool.close()
    return asyncio.run(main())


def _db(rid):
    from qc6.settings import settings
    return os.path.join(settings.data_dir, "runs", str(rid), "coverage.db")


def _relations(rid):
    c = sqlite3.connect(_db(rid))
    try:
        return {(s, t, v) for s, t, v in c.execute("SELECT source_url, target_url, verdict FROM qc_seo_relations")}
    finally:
        c.close()


async def _check(pool, srv, name, opts, settings_=None):
    from qc6 import services
    from qc6.workers.runner import execute_run
    ws = await services.create_workspace(pool, f"{name} Co", f"x@{name.lower()}.test", "Ed")
    sid = await services.create_site(pool, ws["workspace_id"], name, srv.base, {"rate_rps": 50, **(settings_ or {})})
    rid = await services.start_run(pool, sid, "coverage", opts)
    await execute_run(pool, rid)
    assert await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid) == "completed"
    return sid, rid


def test_real_check_finds_relations_with_evidence_and_keeps_the_score(migrated, pg_pool, tmp_path, monkeypatch):
    from qc6.settings import settings
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    srv = RelSite()
    try:
        async def body(pool):
            sid, rid = await _check(pool, srv, "Rel", {"urls": srv.urls(), "images": False})
            found = await pool.fetch("""SELECT f.rule, fd.page_url, fd.subject, fd.evidence::text AS ev, f.severity
                                        FROM findings fd JOIN fixes f ON f.id = fd.fix_id WHERE fd.run_id = $1""", rid)
            score = await pool.fetchrow("SELECT score, dimensions::text AS d FROM score_snapshots WHERE run_id = $1", rid)
            view = await S.page_status(pool, rid, srv.base + "/loan/0", _db(rid))
            tview = await S.page_status(pool, rid, srv.base + "/shoe", _db(rid))
            return rid, [dict(r) for r in found], dict(score), view, tview
        rid, found, score, view, tview = _go(pg_pool, body)
    finally:
        srv.close()
    b = srv.base
    got = {(r["rule"], r["page_url"].replace(b, "")) for r in found if r["rule"] in R.RULES}
    assert ("CANONICAL_TARGET_MISMATCH", "/loan/0") in got and ("CANONICAL_TARGET_MISMATCH", "/loan/1") in got
    assert ("CANONICAL_SHARED", "/loan/0") in got and ("CANONICAL_SHARED", "/loan/1") in got
    assert ("CANONICAL_LOOP", "/loop-a") in got and ("CANONICAL_LOOP", "/loop-b") in got
    assert not {g for g in got if g[1].startswith("/shoe")}                   # true variants: nothing
    assert not {g for g in got if g[1] == "/to-gone" and g[0] == "CANONICAL_TARGET_MISMATCH"}
    assert ("CANONICAL_TO_BROKEN", "/to-gone") in {(r["rule"], r["page_url"].replace(b, "")) for r in found}
    assert {("CANONICAL_CHAIN", "/loop-a"), ("CANONICAL_CHAIN", "/loop-b")} <= {(r["rule"], r["page_url"].replace(b, "")) for r in found}
    for r in found:                                                          # every cross-page finding: full evidence
        if r["rule"] in R.RULES:
            ev = json.loads(r["ev"])
            assert ev["source"] and ev["target"] and ev["actual"] and ev["expected"] and ev["explanation"], r
    rel = _relations(rid)
    assert (b + "/loan/0", b + "/shoe", "mismatch") in rel and (b + "/shoe?size=3", b + "/shoe", "variant") in rel
    # the page view: its own canonical relationship and the pages that name it
    assert view["relations"]["canonical"]["verdict"] == "mismatch"
    cards = {c["key"]: c for c in view["categories"]}
    rows = {r["rule"]: r for r in cards["canonical"]["rules"]}
    assert rows["CANONICAL_TARGET_MISMATCH"]["state"] == S.FAIL and rows["CANONICAL_TARGET_MISMATCH"]["scored"] is False
    assert rows["CANONICAL_MISSING"]["scored"] is True
    assert tview["relations"]["named_by_count"] == 11
    # the score: computed without the new rules
    from qc6.domain import score as SCm
    assert score["score"] is not None and set(json.loads(score["d"])) <= set(SCm.WEIGHTS)


def test_real_check_score_is_identical_with_the_new_analysis_off(migrated, pg_pool, tmp_path, monkeypatch):
    """The same site checked with seo_relations raising: the new rules aren't tested, everything else — every other
    finding and the health score — is identical."""
    from qc6.settings import settings
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    srv = RelSite()
    try:
        async def outcome(pool, rid):
            rows = await pool.fetch("""SELECT f.rule, fd.page_url, fd.subject FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                                       WHERE fd.run_id = $1""", rid)
            sc = await pool.fetchrow("SELECT score, dimensions::text AS d FROM score_snapshots WHERE run_id = $1", rid)
            return sorted((r["rule"], r["page_url"].replace(srv.base, ""), r["subject"].replace(srv.base, ""))
                          for r in rows), (sc["score"], sc["d"])

        async def body(pool):
            _, on = await _check(pool, srv, "On", {"urls": srv.urls(), "images": False})
            a = await outcome(pool, on)
            monkeypatch.setattr(R, "analyse", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
            _, off = await _check(pool, srv, "Off", {"urls": srv.urls(), "images": False})
            view = await S.page_status(pool, off, srv.base + "/loan/0", _db(off))
            return a, await outcome(pool, off), view
        on, off, view = _go(pg_pool, body)
    finally:
        srv.close()
    assert [x for x in on[0] if x[0] not in R.RULES] == off[0]
    assert [x for x in on[0] if x[0] in R.RULES] and not [x for x in off[0] if x[0] in R.RULES]
    assert on[1] == off[1]                                                   # identical health score and dimensions
    assert "seo_relations" in view["check"]["checker_errors"]
    rows = {r["rule"]: r for r in next(c for c in view["categories"] if c["key"] == "canonical")["rules"]}
    assert all(rows[r]["state"] == S.NOT_TESTED for r in R.RULES)


def test_paused_and_resumed_check_has_the_same_relations(migrated, pg_pool, tmp_path, monkeypatch):
    from qc6 import services
    from qc6.settings import settings
    from qc6.workers.runner import execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    srv = RelSite()
    try:
        async def body(pool):
            ws = await services.create_workspace(pool, "Pause Co", "p@pause.test", "Pat")
            sid = await services.create_site(pool, ws["workspace_id"], "Pause", srv.base, {"rate_rps": 4})
            plain = await services.start_run(pool, sid, "coverage", {"urls": srv.urls(), "images": False})
            await execute_run(pool, plain)
            rid = await services.start_run(pool, sid, "coverage", {"urls": srv.urls(), "images": False})
            task = asyncio.create_task(execute_run(pool, rid))
            for _ in range(150):
                await asyncio.sleep(0.1)
                prog = await pool.fetchval("SELECT progress FROM runs WHERE id = $1", rid) or {}
                if 2 <= int(prog.get("pages_done", 0)) < 12:
                    break
            await pool.execute("UPDATE runs SET status = 'pausing' WHERE id = $1", rid)
            await asyncio.wait_for(task, 60)
            paused = await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid)
            await pool.execute("UPDATE runs SET status = 'queued' WHERE id = $1", rid)
            await execute_run(pool, rid)
            return plain, rid, paused, await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid)
        plain, rid, paused, done = _go(pg_pool, body)
    finally:
        srv.close()
    assert paused == "paused" and done == "completed"
    a, b = _relations(plain), _relations(rid)
    assert a and a == b


CHILD = r"""
import asyncio, sys
sys.path[:0] = [{root!r}, {root!r} + "/engine", {root!r} + "/tests"]
from qc6.db.pool import _init
from qc6.workers.runner import execute_run
import asyncpg

async def main():
    pool = await asyncpg.create_pool(sys.argv[1], min_size=1, max_size=4, init=_init)
    await execute_run(pool, int(sys.argv[2]))
asyncio.run(main())
"""


def test_killed_worker_resumes_with_identical_relations_and_findings(migrated, pg_pool, tmp_path, monkeypatch):
    """Interrupted, not paused: the worker is SIGKILLed mid-crawl, the check is queued again (as recover_stale does)
    and its relationship record and SEO-1c findings equal an uninterrupted check's."""
    import signal
    import subprocess
    import sys
    import time
    from qc6 import services
    from qc6.settings import settings
    from qc6.workers.runner import execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    srv = RelSite()
    try:
        async def setup(pool):
            out = []
            for name in ("Whole", "Killed"):
                ws = await services.create_workspace(pool, f"{name} Co", f"k@{name.lower()}.test", name)
                sid = await services.create_site(pool, ws["workspace_id"], name, srv.base, {"rate_rps": 2})
                out.append(await services.start_run(pool, sid, "coverage", {"urls": srv.urls(), "images": False}))
            return out
        whole, killed = _go(pg_pool, setup)
        env = {**os.environ, "QC6_DATA_DIR": str(tmp_path), "QC6_DATABASE_URL": migrated}
        p = subprocess.Popen([sys.executable, "-c", CHILD.format(root=root), migrated, str(killed)], cwd=root, env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        db = _db(killed)
        t0 = time.time()
        while time.time() - t0 < 90 and p.poll() is None:
            try:
                c = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1)
                done = c.execute("SELECT COUNT(*) FROM on_page_source_pages WHERE crawl_state = 'COMPLETED'").fetchone()[0]
                pend = c.execute("SELECT COUNT(*) FROM on_page_source_pages WHERE crawl_state = 'PENDING'").fetchone()[0]
                c.close()
                if done >= 4 and pend > 0:
                    break
            except sqlite3.Error:
                pass
            time.sleep(0.05)
        assert p.poll() is None, "the crawl finished before it could be killed"
        os.kill(p.pid, signal.SIGKILL)
        p.wait()
        c = sqlite3.connect(db)
        assert not c.execute("SELECT 1 FROM sqlite_master WHERE name = 'qc_seo_relations'").fetchone()   # nothing half-written
        c.close()

        async def finish(pool):
            await pool.execute("UPDATE runs SET status = 'queued', worker_id = NULL WHERE id = $1", killed)
            await execute_run(pool, killed)
            await execute_run(pool, whole)
            st = {r["id"]: r["status"] for r in await pool.fetch("SELECT id, status FROM runs WHERE id = ANY($1)", [whole, killed])}
            f = {}
            for rid in (whole, killed):
                f[rid] = sorted((r["rule"], r["page_url"], r["subject"]) for r in await pool.fetch(
                    """SELECT f.rule, fd.page_url, fd.subject FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                       WHERE fd.run_id = $1 AND f.rule = ANY($2)""", rid, list(R.RULES)))
            return st, f
        st, f = _go(pg_pool, finish)
    finally:
        srv.close()
    assert st == {whole: "completed", killed: "completed"}
    a, b = _relations(whole), _relations(killed)
    assert a and a == b
    assert f[whole] and f[whole] == f[killed]
    c = sqlite3.connect(_db(killed))
    assert c.execute("SELECT COUNT(*), COUNT(DISTINCT source_url) FROM qc_seo_relations").fetchone() == (len(b), len(b))
    c.close()


def test_site_setting_raises_the_shared_threshold(migrated, pg_pool, tmp_path, monkeypatch):
    """canonical_shared_min (site settings): with 20, the 11 pages naming /shoe are not 'many'."""
    from qc6.settings import settings
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    srv = RelSite()
    try:
        async def body(pool):
            _, rid = await _check(pool, srv, "Few", {"urls": srv.urls(), "images": False}, {"canonical_shared_min": 20})
            return {r["rule"] for r in await pool.fetch("""SELECT f.rule FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                                                           WHERE fd.run_id = $1""", rid)}
        got = _go(pg_pool, body)
    finally:
        srv.close()
    assert "CANONICAL_TARGET_MISMATCH" in got and "CANONICAL_SHARED" not in got


def test_a_failed_analysis_never_verifies_an_open_fix(migrated, pg_pool, tmp_path, monkeypatch):
    """Check 1 finds the mismatches; check 2 of the same site has seo_relations raising. Its rules weren't judged, so
    the open fixes stay open (not verified as fixed) and the page reads not tested."""
    from qc6 import services
    from qc6.settings import settings
    from qc6.workers.runner import execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    srv = RelSite()
    try:
        async def body(pool):
            ws = await services.create_workspace(pool, "Twice Co", "t@twice.test", "Tw")
            sid = await services.create_site(pool, ws["workspace_id"], "Twice", srv.base, {"rate_rps": 50})
            opts = {"urls": srv.urls(), "images": False}
            r1 = await services.start_run(pool, sid, "coverage", opts)
            await execute_run(pool, r1)
            q = "SELECT rule, status FROM fixes WHERE site_id = $1 AND rule = ANY($2)"
            before = {(r["rule"], r["status"]) for r in await pool.fetch(q, sid, list(R.RULES))}
            monkeypatch.setattr(R, "analyse", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
            r2 = await services.start_run(pool, sid, "coverage", opts)
            await execute_run(pool, r2)
            after = {(r["rule"], r["status"]) for r in await pool.fetch(q, sid, list(R.RULES))}
            return before, after
        before, after = _go(pg_pool, body)
    finally:
        srv.close()
    assert {r for r, _ in before} == set(R.RULES) and all(st == "open" for _, st in before), before
    assert after == before, after


# ------------------------------------------------------------------ threshold boundary (owner decision D4)
def test_shared_threshold_boundary_counts_pages_sharing_the_canonical():
    """D4: CANONICAL_SHARED needs at least 10 pages naming one canonical (one of them clearly other content).
    9 pages (8 variants + 1 other) don't trigger; 10 pages (9 variants + 1 other) do."""
    nine, ten = run(_shared(8, 1)), run(_shared(9, 1))
    assert not [p for p in nine["problems"] if p[1] == "CANONICAL_SHARED"]
    got = [p for p in ten["problems"] if p[1] == "CANONICAL_SHARED"]
    assert [p[0] for p in got] == [f"{H}/loan/0"] and got[0][4]["actual"]["group_size"] == 10
    # the other page is still reported as a mismatch either way: the threshold only governs the group finding
    assert [p[0] for p in nine["problems"] if p[1] == "CANONICAL_TARGET_MISMATCH"] == [f"{H}/loan/0"]
    # per site: 9 trigger when the site sets 9, 10 don't when it sets 11
    assert [p for p in run(_shared(8, 1), shared_min=9)["problems"] if p[1] == "CANONICAL_SHARED"]
    assert not [p for p in run(_shared(9, 1), shared_min=11)["problems"] if p[1] == "CANONICAL_SHARED"]


def _verdicts(res, target):
    return {r["source_url"]: r["verdict"] for r in res["relations"] if r["kind"] == "canonical" and r["target_url"] == target}


def test_shared_threshold_with_only_unrelated_pages_nine_vs_ten():
    """D4 as approved: >= 10 pages name one canonical and at least one of them is clearly another page. With only
    unrelated pages in the group, 9 don't make a group finding and 10 do, on every one of the 10."""
    nine, ten = run(_shared(0, 9)), run(_shared(0, 10))
    assert set(_verdicts(nine, f"{H}/shoe").values()) == set(_verdicts(ten, f"{H}/shoe").values()) == {"mismatch"}
    assert not [p for p in nine["problems"] if p[1] == "CANONICAL_SHARED"]
    got = sorted(p[0] for p in ten["problems"] if p[1] == "CANONICAL_SHARED")
    assert got == sorted(f"{H}/loan/{i}" for i in range(10))
    ev = next(p[4] for p in ten["problems"] if p[1] == "CANONICAL_SHARED")
    assert ev["actual"]["group_size"] == 10 and ev["actual"]["clearly_other_pages"] == 10 and ev["actual"]["variants_or_same"] == 0


def test_related_pages_are_never_counted_as_unrelated():
    """A page is unrelated only with a mismatch verdict. Variants, pages with the same content at another address and
    pages whose evidence is mixed ("review") count toward the group size but are never reported, and a group with no
    mismatch at all makes no finding however large it is."""
    pages = {f"{H}/shoe": ("Leather running shoe", "Leather running shoe", SHOE, None)}
    for i in range(4):                                             # parameter variants
        pages[f"{H}/shoe?colour={i}"] = (f"Leather running shoe colour {i}", "Leather running shoe", SHOE, f"{H}/shoe")
    for i in range(4):                                             # same content, another address
        pages[f"{H}/sale/shoe-{i}"] = ("Leather running shoe", "Leather running shoe", SHOE, f"{H}/shoe")
    for i in range(3):                                             # mixed evidence: same title, other heading and text
        pages[f"{H}/guide/{i}"] = ("Leather running shoe", f"How to lace shoes, part {i}", LOAN, f"{H}/shoe")
    res = run(pages)
    v = _verdicts(res, f"{H}/shoe")
    assert len(v) == 11 and "mismatch" not in v.values(), v
    assert {v[f"{H}/shoe?colour=0"], v[f"{H}/sale/shoe-0"], v[f"{H}/guide/0"]} == {"variant", "same", "review"}, v
    assert not [p for p in res["problems"] if p[1] == "CANONICAL_SHARED"]
    pages[f"{H}/loan/0"] = ("Personal loan in city 0", "Personal loan 0", LOAN, f"{H}/shoe")      # one clearly other page
    res = run(pages)
    v = _verdicts(res, f"{H}/shoe")
    got = [p for p in res["problems"] if p[1] == "CANONICAL_SHARED"]
    assert [p[0] for p in got] == [f"{H}/loan/0"] and [u for u, x in v.items() if x == "mismatch"] == [f"{H}/loan/0"]
    a = got[0][4]["actual"]
    assert a["group_size"] == 12 and a["clearly_other_pages"] == 1 and a["variants_or_same"] == 8   # review is in neither


def test_a_page_never_steps_to_itself_so_one_page_loops_cannot_exist():
    """Evidence for the equivalent mutant of the loop guard (`len(cyc) >= 2`): find() returns a page itself only when
    its canonical is its own address or its final (redirected) address, which is exactly self_canonical(), so the walk
    ends there. Pages naming themselves in both forms, and a page whose final address another page shares, make no
    loop and no relationship from a page to itself."""
    rows, els, fps, tpl = site({f"{H}/a": ("Page A", "Page A", SHOE, f"{H}/a"),                  # exact address
                                f"{H}/old": ("Page B", "Page B", LOAN, f"{H}/b"),               # final address
                                f"{H}/c": ("Page C", "Page C", SHOE, f"{H}/b ")})              # padded: still B
    rows[1]["final_url"] = f"{H}/b"
    res = R.analyse(rows, els, fps, tpl)
    assert not [p for p in res["problems"] if p[1] == "CANONICAL_LOOP"]
    assert all(r["source_url"] != r["target_url"] for r in res["relations"] if r["kind"] == "canonical")
    assert [(r["source_url"], r["target_url"]) for r in res["relations"] if r["kind"] == "canonical"] == [(f"{H}/c", f"{H}/b")]


def test_a_spot_check_never_closes_open_cross_page_fixes(migrated, pg_pool, tmp_path, monkeypatch):
    """Check 1 (whole site) finds the loop, the shared canonical and the mismatches. Check 2 is a spot check of two
    clean pages: the cross-page rules can't be judged from it, so their open fixes stay open."""
    from qc6 import services
    from qc6.settings import settings
    from qc6.workers.runner import execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    srv = RelSite()
    try:
        async def body(pool):
            ws = await services.create_workspace(pool, "Spot Co", "s@spot.test", "Sp")
            sid = await services.create_site(pool, ws["workspace_id"], "Spot", srv.base, {"rate_rps": 50})
            r1 = await services.start_run(pool, sid, "coverage", {"urls": srv.urls(), "images": False})
            await execute_run(pool, r1)
            q = "SELECT rule, status FROM fixes WHERE site_id = $1 AND rule = ANY($2)"
            before = {(r["rule"], r["status"]) for r in await pool.fetch(q, sid, list(R.RULES))}
            spot = [srv.base + "/", srv.base + "/shoe"]
            r2 = await services.start_run(pool, sid, "coverage", {"urls": spot, "images": False, "spot": True})
            await execute_run(pool, r2)
            kind = await pool.fetchval("SELECT options::text FROM runs WHERE id = $1", r2)
            after = {(r["rule"], r["status"]) for r in await pool.fetch(q, sid, list(R.RULES))}
            return before, after, kind
        before, after, kind = _go(pg_pool, body)
    finally:
        srv.close()
    assert {r for r, _ in before} == set(R.RULES) and all(st == "open" for _, st in before), before
    assert after == before, (after, kind)
