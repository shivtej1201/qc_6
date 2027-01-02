"""Image QC part 3: each image as the browser draws it (qc6.image_rendered) - rules, evidence, lifecycle, real runs."""
import asyncio
import http.server
import os
import threading

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import image_render, image_rendered as IR, services  # noqa: E402
from qc6.domain.rules import RULES  # noqa: E402
from qc6.domain.score_scope import scored  # noqa: E402
from qc6.workers import analysis  # noqa: E402
from qc6.workers.visit import VisitResult  # noqa: E402

BASE = "https://www.example.com"
A, B = f"{BASE}/p/one", f"{BASE}/p/two"


def el(w=400, h=400, cw=400, ch=400, fit="fill", src="/img/a.jpg", **kw):
    """One element as IMAGES_JS returns it (schema 2), drawn and visible unless told otherwise."""
    return {"v": 2, "src": src, "current": kw.pop("current", f"{BASE}{src}" if src.startswith("/") else src),
            "complete": True, "w": w, "h": h, "cw": cw, "ch": ch, "fit": fit, "vis": True, "dpr": 1, "aw": 0, "ah": 0,
            "pic": False, "srcset": False, "x": 10, "y": 20, "pos": "50% 50%", "alt": "", "area": "", **kw}


def rules_of(e):
    return {r: v for r, v, *_ in IR.judge(e)}


# ------------------------------------------------------------------ the measurements
@pytest.mark.parametrize("e, want", [
    (el(cw=400, ch=200), {"IMG_DISTORTED": "confirmed"}),                          # square picture in a 2:1 box
    (el(w=400, h=300, cw=400, ch=280), {}),                                       # 7% off: under the 8% floor
    (el(w=400, h=300, cw=400, ch=270), {"IMG_DISTORTED": "needs_review"}),        # 11%: finding, not confirmed
    (el(cw=400, ch=200, fit="contain"), {}),                                      # contain / cover never distort
    (el(w=400, h=300, cw=400, ch=400, fit="cover"), {}),                          # 75% visible: normal crop
    (el(w=800, h=200, cw=200, ch=200, fit="cover"), {"IMG_EXCESSIVE_CROP": "needs_review"}),
    (el(w=800, h=800, cw=200, ch=200, fit="none"), {"IMG_EXCESSIVE_CROP": "needs_review"}),
    (el(w=100, h=100, cw=300, ch=300), {"IMG_UPSCALE_BLUR": "confirmed"}),
    (el(w=100, h=100, cw=170, ch=170), {"IMG_UPSCALE_BLUR": "needs_review"}),
    (el(w=60, h=60, cw=90, ch=90), {}),                                           # enlarged, but a small box
    (el(w=100, h=100, cw=300, ch=300, fit="scale-down"), {}),                     # scale-down never enlarges
    (el(w=400, h=400, aw=400, ah=300), {"IMG_ASPECT_RATIO_MISMATCH": "confirmed"}),
    (el(w=400, h=400, aw=400, ah=300, pic=True), {"IMG_ASPECT_RATIO_MISMATCH": "needs_review"}),   # art direction
    (el(w=400, h=400, aw=800, ah=800), {}),                                       # same ratio, other size: fine
    # the attributes made it stretched: one cause, one finding (DISTORTED), not two
    (el(w=400, h=400, cw=400, ch=300, aw=400, ah=300), {"IMG_DISTORTED": "confirmed"}),
])
def test_judge(e, want):
    assert IR.why_not_measured(e) is None
    assert rules_of(e) == want


def test_distortion_and_enlargement_are_separate_problems():
    got = rules_of(el(w=100, h=100, cw=400, ch=200))
    assert got == {"IMG_DISTORTED": "confirmed", "IMG_UPSCALE_BLUR": "confirmed"}
    value = {r: v for r, _, _, v, _ in IR.judge(el(w=100, h=100, cw=400, ch=200))}
    assert value["IMG_DISTORTED"] == "stretched 100% wider than the picture (shown 400x200, picture 100x100)"
    assert value["IMG_UPSCALE_BLUR"].startswith("drawn at 4.0x its real size")


@pytest.mark.parametrize("e, why", [
    ({**el(), "v": None}, "older_record"),                 # a visit stored before this record existed
    (el(complete=False), "not_drawn"),
    (el(w=0, h=0), "not_drawn"),
    (el(vis=False), "hidden"),
    (el(src="/img/logo.svg"), "svg"),
    (el(src="data:image/svg+xml;base64,AAAA", current="data:image/svg+xml;base64,AAAA"), "svg"),
    (el(w=1, h=1, cw=1, ch=1), "tiny_picture"),
    (el(w=1200, h=4, cw=1200, ch=4), "tiny_picture"),       # a divider line
    (el(cw=40, ch=400), "small_box"),
])
def test_not_measured(e, why):
    assert IR.why_not_measured(e) == why


def test_geometry_by_object_fit():
    g = IR.geometry(el(w=800, h=200, cw=200, ch=200, fit="cover"))
    assert g["scale"] == 1.0 and g["visible"] == pytest.approx(0.25)
    g = IR.geometry(el(w=200, h=200, cw=400, ch=200, fit="contain", dpr=3))
    assert g["scale"] == 1.0 and g["stretch"] == 1.0 and g["device_scale"] == 3.0
    g = IR.geometry(el(w=200, h=200, cw=400, ch=200, fit="weird-value"))             # unknown: the browser's fill
    assert g["fit"] == "fill" and g["stretch"] == 2.0


def test_address():
    assert IR.address({"src": "/img/A.jpg?v=2#x"}, "https://WWW.Example.com/p/1") == "https://www.example.com/img/A.jpg?v=2"
    assert IR.address({"src": "data:image/gif;base64,R0", "current": "https://cdn.test/x.jpg"}, A) == "https://cdn.test/x.jpg"
    assert IR.address({"src": "", "current": ""}, A) == ""


# ------------------------------------------------------------------ findings over visits
def visit(url, els, device="mobile", status="ok", http=200, tid=7):
    return VisitResult(url=url, device=device, template_id=tid, status=status, http_status=http,
                       render_diff={"images_render": els}, screenshot="visit-1.jpg")


def test_findings_items_evidence_and_sets():
    bad = el(cw=400, ch=200, src="/img/a.jpg", alt="Red chair", area="header")
    copy_ok = el(src="/img/a.jpg")                                   # the same picture again, fine this time
    hidden = el(src="/img/h.jpg", vis=False)
    f = IR.findings([visit(A, [bad, copy_ok, hidden]),
                     visit(B, [bad], status="failed", http=None),   # a failed visit decides nothing
                     visit(f"{BASE}/p/3", [bad], http=503)], max_images=100)
    assert [(i.rule, i.page_url, i.subject, i.source, i.template_id) for i in f["items"]] == \
        [("IMG_DISTORTED", A, f"{BASE}/img/a.jpg", "visit", 7)]
    ev = f["items"][0].evidence
    assert ev["qc_verdict"] == "confirmed" and ev["device"] == "mobile" and ev["natural"] == [400, 400]
    assert ev["box"] == [400, 200] and ev["object_fit"] == "fill" and ev["screenshot"] == "visit-1.jpg"
    assert ev["position"] == [10, 20] and ev["alt"] == "Red chair" and ev["page_area"] == "header"
    assert f["items"][0].fields == {"value": "stretched 100% wider than the picture (shown 400x200, picture 400x400)"}
    assert f["measured"] == {(A, "mobile", f"{BASE}/img/a.jpg")}
    assert f["unsure"] == {(A, "mobile", f"{BASE}/img/h.jpg")} and f["complete"] == {(A, "mobile")}
    assert f["summary"] == {"elements": 3, "measured": 1, "not_measured": {"hidden": 1},
                            "findings": {"IMG_DISTORTED": {"confirmed": 1, "needs_review": 0}}}


def test_the_worst_copy_of_an_image_on_a_page_is_the_one_kept():
    mild = el(w=400, h=300, cw=400, ch=270)                           # needs review
    strong = el(w=400, h=300, cw=400, ch=200)                         # confirmed
    items = IR.findings([visit(A, [mild, strong, mild])], 100)["items"]
    assert len(items) == 1 and items[0].evidence["qc_verdict"] == "confirmed"
    # desktop and phone are separate findings (the layout differs per screen)
    items = IR.findings([visit(A, [strong]), visit(A, [strong], device="desktop")], 100)["items"]
    assert sorted(i.evidence["device"] for i in items) == ["desktop", "mobile"]


def test_a_cut_or_old_image_list_is_never_complete():
    f = IR.findings([visit(A, [el(src=f"/i/{n}.jpg") for n in range(5)])], max_images=5)
    assert f["complete"] == set() and len(f["measured"]) == 5
    f = IR.findings([visit(A, [{**el(), "v": None}])], 100)            # stored before schema 2: nothing judged
    assert f["items"] == [] and f["complete"] == set() and f["summary"]["not_measured"] == {"older_record": 1}
    f = IR.findings([VisitResult(url=A, device="mobile", template_id=1, status="ok", http_status=200,
                                 render_diff={"images_render_error": True})], 100)
    assert f["complete"] == set() and f["items"] == []


def test_holds():
    img = f"{BASE}/img/a.jpg"
    f = IR.findings([visit(A, [el(src="/img/a.jpg", vis=False)]),       # on the page, not measured
                     visit(B, [el(src="/img/other.jpg")])], 100)       # gone from B's complete list
    affected = {1: [(A, "mobile", img)], 2: [(B, "mobile", img)], 3: [(A, "desktop", img)]}
    visited = {(A, "mobile"), (B, "mobile")}
    assert IR.holds(affected, f, visited) == {1: {"pages": 1, "example": A, "why": "image_not_measured"}}
    cut = IR.findings([visit(B, [el(src="/img/other.jpg")])], max_images=1)   # B's list was cut: unknown
    assert IR.holds({2: [(B, "mobile", img)]}, cut, {(B, "mobile")}) == {2: {"pages": 1, "example": B,
                                                                          "why": "image_not_measured"}}


def test_rules_are_registered_unscored_and_read_like_a_person():
    for r in IR.RULES:
        assert RULES[r].scope == "subject" and not scored(r)
    t = RULES["IMG_DISTORTED"]
    assert t.severity == "medium" and RULES["IMG_EXCESSIVE_CROP"].severity == "low"
    from qc6.workers.visit_stage import VISIT_RULES
    assert set(IR.RULES) <= set(VISIT_RULES)


def test_images_js_keeps_the_old_fields():
    """cross_check (the browser's view on crawler findings) reads the same fields as before."""
    for k in ("src:", "first_src:", "data_src:", "srcset:", "current:", "complete:", "w:", "h:", "rw:", "rh:", "loading:",
              "v: 2", "fit:", "cw:", "ch:", "vis:", "aw:", "ah:", "dpr:"):
        assert k in image_render.IMAGES_JS, k


# ------------------------------------------------------------------ lifecycle on PostgreSQL
def _go(pg_pool, fn):
    async def main():
        pool = await pg_pool()
        try:
            return await fn(pool)
        finally:
            await pool.close()
    return asyncio.run(main())


async def _site(pool, name):
    ws = await services.create_workspace(pool, name, f"{name.lower()}@rendered.test", name)
    sid = await services.create_site(pool, ws["workspace_id"], name, BASE, {})
    tid = await pool.fetchval("INSERT INTO templates (site_id, fingerprint, name, path_pattern) VALUES ($1,0,'Products','/p/*') "
                              "RETURNING id", sid)
    return sid, tid


async def _check(pool, sid, visits):
    """One visit stage the way run_visit_stage ends: stored, read back, judged, applied, closed."""
    from qc6.workers.visit_stage import _all_results, close_visits, findings_from, stored_diff
    rid = await pool.fetchval("INSERT INTO runs (site_id, kind, status, started_at, finished_at, options) "
                              "VALUES ($1,'visit','completed',now(),now(),'{}') RETURNING id", sid)
    for v in visits:
        await pool.execute("INSERT INTO visits (run_id, page_url, template_id, device, status, http_status, vitals, render_diff) "
                           "VALUES ($1,$2,$3,$4,$5,$6,$7,$8)", rid, v.url, v.template_id, v.device, v.status,
                           v.http_status, {"LCP": 1000}, stored_diff(v))
    results = await _all_results(pool, rid)
    f = findings_from(results, "www.example.com")
    await analysis.apply(pool, rid, sid, f["items"])
    return await close_visits(pool, rid, {"id": sid, "settings": {}}, results, True, f["lcp_unknown"], None, f["below"],
                              images=f["images_found"])


async def _state(pool, sid, rule="IMG_DISTORTED"):
    f = await pool.fetchrow("SELECT id, status, pages_affected, subject FROM fixes WHERE site_id = $1 AND rule = $2", sid, rule)
    ev = [(r["kind"], r["detail"]) for r in await pool.fetch("SELECT kind, detail FROM fix_events WHERE fix_id = $1 ORDER BY id",
                                                             f["id"])]
    return f, ev


def test_fixed_image_is_verified_on_the_same_page_and_device(pg_pool):
    async def body(pool):
        sid, tid = await _site(pool, "RenderFixed")
        bad, good = el(cw=400, ch=200), el(cw=400, ch=400)
        await _check(pool, sid, [visit(A, [bad], tid=tid), visit(B, [bad], tid=tid)])
        f, ev = await _state(pool, sid)
        assert f["status"] == "open" and f["pages_affected"] == 2 and f["subject"] == f"{BASE}/img/a.jpg"
        row = await pool.fetchrow("SELECT evidence FROM findings WHERE fix_id = $1 LIMIT 1", f["id"])
        assert row["evidence"]["qc_verdict"] == "confirmed" and row["evidence"]["device"] == "mobile"
        # only A visited again: B says nothing -> unchanged, no event
        await _check(pool, sid, [visit(A, [good], tid=tid)])
        f, ev = await _state(pool, sid)
        assert f["status"] == "open" and [k for k, _ in ev] == ["found"]
        # both visited on the phone, the image drawn at its own shape -> verified
        await _check(pool, sid, [visit(A, [good], tid=tid), visit(B, [good], tid=tid)])
        f, ev = await _state(pool, sid)
        assert f["status"] == "verified" and ev[-1][0] == "verified"
    _go(pg_pool, body)


def test_image_not_measured_holds_and_other_device_leaves_unchanged(pg_pool):
    async def body(pool):
        sid, tid = await _site(pool, "RenderHeld")
        await _check(pool, sid, [visit(A, [el(cw=400, ch=200)], tid=tid)])
        await _check(pool, sid, [visit(A, [el(cw=400, ch=400)], device="desktop", tid=tid)])    # other device
        f, ev = await _state(pool, sid)
        assert f["status"] == "open" and [k for k, _ in ev] == ["found"]
        await _check(pool, sid, [visit(A, [el(cw=400, ch=200, vis=False)], tid=tid)])    # hidden this time
        f, ev = await _state(pool, sid)
        assert f["status"] == "open" and ev[-1] == ("unverified", {"pages": 1, "example": A, "why": "image_not_measured"})
        await _check(pool, sid, [visit(A, [el(cw=400, ch=200, complete=False)], tid=tid)])   # not drawn (lazy)
        f, ev = await _state(pool, sid)
        assert f["status"] == "open" and [k for k, _ in ev].count("unverified") == 2
        # the image is gone from the page's complete list -> the problem is gone
        await _check(pool, sid, [visit(A, [el(src="/img/new.jpg")], tid=tid)])
        f, ev = await _state(pool, sid)
        assert f["status"] == "verified"
    _go(pg_pool, body)


def test_image_rules_do_not_touch_template_visit_rules(pg_pool):
    """A page with an image problem and a template rule (LCP_IMAGE_LAZY): each keeps its own lifecycle."""
    async def body(pool):
        sid, tid = await _site(pool, "RenderMixed")
        lazy = {"tag": "IMG", "loading": "lazy", "src": "/hero.jpg"}

        def v(els, lcp):
            r = visit(A, els, tid=tid)
            r.lcp_element = lcp
            return r
        await _check(pool, sid, [v([el(w=100, h=100, cw=300, ch=300)], lazy)])
        rules = {r["rule"] for r in await pool.fetch("SELECT rule FROM fixes WHERE site_id = $1", sid)}
        assert rules == {"IMG_UPSCALE_BLUR", "LCP_IMAGE_LAZY"}
        await _check(pool, sid, [v([el(w=100, h=100, cw=300, ch=300, vis=False)], {"tag": "IMG", "loading": "eager"})])
        st = {r["rule"]: r["status"] for r in await pool.fetch("SELECT rule, status FROM fixes WHERE site_id = $1", sid)}
        assert st == {"IMG_UPSCALE_BLUR": "open", "LCP_IMAGE_LAZY": "verified"}
    _go(pg_pool, body)


# ------------------------------------------------------------------ real runs: crawl + real Chromium visits
SHOP_CSS = {"broken": ".hero{width:480px;height:240px}", "fixed": ".hero{width:480px;height:480px}"}


class _Shop:
    """Three product pages of one template, each with a square product photo that the CSS draws at 2:1 until fixed,
    plus a thumbnail enlarged 3x on every state, and a hidden image."""

    def __init__(self, root):
        from PIL import Image, ImageDraw
        os.makedirs(root, exist_ok=True)
        for name, size in (("photo.png", 480), ("thumb.png", 60)):
            im = Image.new("RGB", (size, size), (230, 230, 240))
            ImageDraw.Draw(im).ellipse([size // 8, size // 8, size * 7 // 8, size * 7 // 8], fill=(180, 40, 40))
            im.save(os.path.join(root, name))
        self.root, self.state = root, "broken"
        shop = self

        class H(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *a, **k):
                super().__init__(*a, directory=root, **k)

            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path.startswith("/p/") or self.path == "/":
                    links = "".join(f'<a href="/p/{i}">Product {i}</a> ' for i in range(1, 4))
                    body = (f"<!doctype html><html lang=en><head><meta charset=utf-8><title>Product {self.path}</title>"
                            f"<meta name=viewport content='width=device-width'><style>img{{display:block}}"
                            f"{SHOP_CSS[shop.state]}</style></head><body><h1>Product</h1><nav>{links}</nav>"
                            f"<img class=hero src=/photo.png alt='Product photo'>"
                            f"<img src=/thumb.png alt='Detail' style='width:180px;height:180px'>"
                            f"<img src=/photo.png alt='' style='display:none'><p>{'Text. ' * 80}</p></body></html>").encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                return super().do_GET()
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_port}"

    def close(self):
        self.srv.shutdown()


def test_real_check_finds_and_then_verifies_a_stretched_image(pg_pool, tmp_path, monkeypatch):
    pytest.importorskip("playwright")
    from qc6 import settings as S
    from qc6.workers.runner import execute_run
    monkeypatch.setenv("QC6_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(S.settings, "data_dir", str(tmp_path))
    shop = _Shop(str(tmp_path / "shop"))
    urls = [f"{shop.base}/p/{i}" for i in range(1, 4)]

    async def go():
        pool = await pg_pool()
        try:
            ws = await services.create_workspace(pool, "Render Shop", "owner@rendered.test", "Owner")
            sid = await services.create_site(pool, ws["workspace_id"], "Shop", shop.base,
                                             {"rate_rps": 20, "visitors": 2, "mobile_share": 1.0})
            opts = {"urls": urls, "fast_visits": True, "per_template": 3, "images": False}
            rid = await services.start_run(pool, sid, "full", opts, ws["member_id"])
            await execute_run(pool, rid)
            run1 = await pool.fetchrow("SELECT status, error, summary FROM runs WHERE id = $1", rid)
            fixes1 = {r["rule"]: dict(r) for r in await pool.fetch(
                "SELECT id, rule, status, subject, pages_affected FROM fixes WHERE site_id = $1 AND rule LIKE 'IMG\\_%'", sid)}
            ev1 = await pool.fetch("SELECT f.rule, fd.page_url, fd.evidence FROM findings fd JOIN fixes f ON f.id = fd.fix_id "
                                   "WHERE fd.run_id = $1 AND f.rule LIKE 'IMG\\_%' ORDER BY 1, 2", rid)
            shop.state = "fixed"
            rid2 = await services.start_run(pool, sid, "full", opts, ws["member_id"])
            await execute_run(pool, rid2)
            run2 = await pool.fetchrow("SELECT status, error, summary FROM runs WHERE id = $1", rid2)
            fixes2 = {r["rule"]: r["status"] for r in await pool.fetch(
                "SELECT rule, status FROM fixes WHERE site_id = $1 AND rule LIKE 'IMG\\_%'", sid)}
            return run1, fixes1, ev1, run2, fixes2
        finally:
            await pool.close()
    try:
        run1, fixes1, ev1, run2, fixes2 = asyncio.run(go())
    finally:
        shop.close()
    assert run1["status"] == "completed", run1["error"]
    img = run1["summary"]["images_rendered"]            # the visit stage's part of the check summary
    assert set(fixes1) == {"IMG_DISTORTED", "IMG_UPSCALE_BLUR"}, fixes1
    d = fixes1["IMG_DISTORTED"]
    assert d["subject"] == f"{shop.base}/photo.png" and d["pages_affected"] == 3 and d["status"] == "open"
    assert fixes1["IMG_UPSCALE_BLUR"]["subject"] == f"{shop.base}/thumb.png"
    dist = [r["evidence"] for r in ev1 if r["rule"] == "IMG_DISTORTED"]
    assert len(dist) == 3 and all(e["natural"] == [480, 480] and e["box"] == [480, 240] and e["device"] == "mobile"
                                  and e["qc_verdict"] == "confirmed" and e["screenshot"] for e in dist)
    assert run2["status"] == "completed", run2["error"]
    # the stretched photo is fixed and verified; the enlarged thumbnail is unchanged and still open
    assert fixes2 == {"IMG_DISTORTED": "verified", "IMG_UPSCALE_BLUR": "open"}
    # 3 pages x 3 images: 6 measured (photo + thumbnail), the hidden copy on each page not measured
    assert img["elements"] == 9 and img["measured"] == 6 and img["not_measured"] == {"hidden": 3}
    assert img["findings"] == {"IMG_DISTORTED": {"confirmed": 3, "needs_review": 0},
                               "IMG_UPSCALE_BLUR": {"confirmed": 3, "needs_review": 0}}
