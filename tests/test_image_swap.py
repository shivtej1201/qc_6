"""Image QC: an image a page script replaces with a placeholder (qc6.image_rendered IMG_REPLACED_BY_PLACEHOLDER) -
the rule, its evidence, its lifecycle, and a real browser check of a neutral fixture shop."""
import asyncio
import http.server
import os
import threading

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import image_review, image_rendered as IR, services  # noqa: E402
from qc6.domain.rules import RULES  # noqa: E402
from qc6.domain.score_scope import scored  # noqa: E402
from test_image_rendered import A, B, BASE, _check, _go, _site, _state, el, visit  # noqa: E402

RULE = "IMG_REPLACED_BY_PLACEHOLDER"
X = f"{BASE}/img/chair.jpg"


def swapped(shown="/img/no-image.png", first="/img/chair.jpg", **kw):
    """An element whose src a script changed: the HTML gave `first`, the browser drew `shown`."""
    return el(src=shown, first_src=first, **kw)


# ------------------------------------------------------------------ the rule
@pytest.mark.parametrize("e, want", [
    (swapped(), (X, f"{BASE}/img/no-image.png")),                          # onerror fallback to a placeholder
    (swapped("/img/coming-soon.webp"), (X, f"{BASE}/img/coming-soon.webp")),
    (swapped("/img/placeholder.svg", w=10, h=10, cw=20, ch=20), (X, f"{BASE}/img/placeholder.svg")),  # any size, SVG too
    (swapped("/img/chair-800.jpg"), None),                                 # a responsive swap: not a placeholder name
    (swapped("/img/chair.jpg", first="/img/placeholder.gif"), None),       # a lazy loader: placeholder -> real picture
    (swapped("/img/no-image.png", first="/img/default-image.png"), None),  # the HTML gave a placeholder (crawler's rule)
    (swapped("/img/chair.jpg"), None),                                     # the same address again
    (el(src="/img/no-image.png"), None),                                   # no script change recorded
    (swapped(complete=False), None),                                       # not drawn
    (swapped(vis=False), None),                                            # hidden
    (swapped(current="data:image/png;base64,AAAA"), None),                 # an inline picture: no file name
    ({**swapped(), "v": None}, None),                                      # a record from before schema 2
])
def test_swap(e, want):
    assert IR.swap(e, A) == want


def test_findings_evidence_and_the_seen_set():
    ok = el(src="/img/sofa.jpg")
    f = IR.findings([visit(A, [swapped(alt="Red chair"), ok]), visit(B, [swapped()], device="desktop")], 100)
    items = sorted(((i.rule, i.page_url, i.subject, i.source, i.template_id, i.evidence["device"]) for i in f["items"]
                    if i.rule == RULE))
    assert items == [(RULE, A, X, "visit", 7, "mobile"), (RULE, B, X, "visit", 7, "desktop")]
    it = next(i for i in f["items"] if i.rule == RULE and i.page_url == A)
    ev = it.evidence
    assert ev["qc_verdict"] == "needs_review" and ev["confidence"] == 0.6          # never confirmed by itself
    assert ev["first_src"] == X and ev["current_src"] == f"{BASE}/img/no-image.png"
    assert ev["browser_verdict"] == "TEMPLATE_MISMATCH" and ev["signals"] == ["file name"]
    assert ev["screenshot"] == "visit-1.jpg" and ev["position"] == [10, 20] and ev["alt"] == "Red chair"
    assert it.fields == {"value": f"the page's script replaced it with {BASE}/img/no-image.png"}
    # the fine picture and nothing of the replaced one count as "seen" (answered without the problem)
    assert (A, "mobile", f"{BASE}/img/sofa.jpg") in f["seen"] and (A, "mobile", X) not in f["seen"]
    assert f["summary"]["findings"][RULE] == {"confirmed": 0, "needs_review": 2}
    # the geometry rules still judge the picture that was drawn, as before
    assert (A, "mobile", f"{BASE}/img/no-image.png") in f["measured"]


def test_holds_for_the_swap_rule():
    f = IR.findings([visit(A, [el(src="/img/chair.jpg", complete=False)]),      # on the page, not drawn
                     visit(B, [el(src="/img/chair.jpg", w=10, h=10)])], 100)     # drawn (tiny is fine here)
    affected = {1: [(A, "mobile", X)], 2: [(B, "mobile", X)]}
    visited = {(A, "mobile"), (B, "mobile")}
    assert IR.holds(affected, f, visited, answered="seen") == {1: {"pages": 1, "example": A, "why": "image_not_measured"}}
    # the geometry rules' answer is unchanged: a tiny picture is not measured, so it holds there
    assert set(IR.holds(affected, f, visited)) == {1, 2}


def test_rule_is_registered_unscored_and_on_the_image_qc_screen():
    r = RULES[RULE]
    assert r.scope == "subject" and r.severity == "medium" and r.dimension == "content" and not scored(RULE)
    assert RULE in image_review.RULES and RULE not in IR.RULES and IR.ALL_RULES == IR.RULES + IR.SWAP_RULES
    from qc6.workers.visit_stage import VISIT_RULES
    assert set(IR.ALL_RULES) <= set(VISIT_RULES)


# ------------------------------------------------------------------ lifecycle (PostgreSQL)
def test_a_fixed_swap_is_verified_and_an_unanswered_one_held(pg_pool):
    async def body(pool):
        sid, tid = await _site(pool, "SwapLife")
        await _check(pool, sid, [visit(A, [swapped()], tid=tid), visit(B, [swapped()], tid=tid)])
        f, ev = await _state(pool, sid, RULE)
        assert f["status"] == "open" and f["pages_affected"] == 2 and f["subject"] == X and [k for k, _ in ev] == ["found"]
        # the geometry rules don't see this picture as a problem of theirs
        assert await pool.fetchval("SELECT count(*) FROM fixes WHERE site_id = $1 AND rule = ANY($2::text[])",
                                   sid, list(IR.RULES)) == 0
        await _check(pool, sid, [visit(A, [el(src="/img/chair.jpg")], device="desktop", tid=tid)])   # another device: unchanged
        f, ev = await _state(pool, sid, RULE)
        assert f["status"] == "open" and [k for k, _ in ev] == ["found"]
        # B draws the real picture, A's copy wasn't drawn (lazy): no answer on A -> held, not verified
        await _check(pool, sid, [visit(A, [el(src="/img/chair.jpg", complete=False)], tid=tid),
                                 visit(B, [el(src="/img/chair.jpg")], tid=tid)])
        f, ev = await _state(pool, sid, RULE)
        assert f["status"] == "open" and ev[-1] == ("unverified", {"pages": 1, "example": A, "why": "image_not_measured"})
        # both pages draw the real picture now -> verified; a small thumbnail is an answer for this rule (drawn and
        # visible), though too small for the geometry rules to measure
        thumb = el(src="/img/chair.jpg", w=40, h=40, cw=40, ch=40)
        await _check(pool, sid, [visit(A, [thumb], tid=tid), visit(B, [thumb], tid=tid)])
        f, ev = await _state(pool, sid, RULE)
        assert f["status"] == "verified" and ev[-1][0] == "verified"
    _go(pg_pool, body)


# ------------------------------------------------------------------ a real check in Chromium
class _Shop:
    """Three product pages of one template. Each gives a product photo that doesn't exist yet, with an onerror
    fallback to /img/no-image.png, and a lazy-loaded photo (placeholder.gif swapped for the real one by a script)."""

    def __init__(self, root):
        from PIL import Image, ImageDraw
        os.makedirs(os.path.join(root, "img"), exist_ok=True)
        for name in ("no-image.png", "sofa.png"):
            im = Image.new("RGB", (300, 300), (230, 230, 240))
            ImageDraw.Draw(im).rectangle([40, 40, 260, 260], fill=(120, 120, 130) if name == "no-image.png" else (40, 90, 160))
            im.save(os.path.join(root, "img", name))
        Image.new("RGB", (1, 1), (255, 255, 255)).save(os.path.join(root, "img", "placeholder.gif"))
        self.root = root
        self.srv = None

        class H(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *a, **k):
                super().__init__(*a, directory=root, **k)

            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path.startswith("/p/") or self.path == "/":
                    links = "".join(f'<a href="/p/{i}">Product {i}</a> ' for i in range(1, 4))
                    body = ("<!doctype html><html lang=en><head><meta charset=utf-8><title>Product</title>"
                            "<meta name=viewport content='width=device-width'><style>img{display:block;width:300px;"
                            f"height:300px}}</style></head><body><h1>Product</h1><nav>{links}</nav>"
                            "<img src=/img/chair.png alt='Chair' onerror=\"this.onerror=null;this.src='/img/no-image.png'\">"
                            "<img class=lazy src=/img/placeholder.gif data-src=/img/sofa.png alt='Sofa'>"
                            "<script>document.querySelectorAll('img.lazy').forEach(i => { i.src = i.dataset.src; });</script>"
                            f"<p>{'Text. ' * 80}</p></body></html>").encode()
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

    def upload_the_photo(self):
        from PIL import Image
        Image.new("RGB", (300, 300), (160, 60, 40)).save(os.path.join(self.root, "img", "chair.png"))

    def close(self):
        self.srv.shutdown()


def test_real_check_finds_the_fallback_and_then_verifies_it(pg_pool, tmp_path, monkeypatch):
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
            ws = await services.create_workspace(pool, "Swap Shop", "owner@swap.test", "Owner")
            sid = await services.create_site(pool, ws["workspace_id"], "Shop", shop.base,
                                             {"rate_rps": 20, "visitors": 2, "mobile_share": 1.0})
            opts = {"urls": urls, "fast_visits": True, "per_template": 3, "images": False}
            rid = await services.start_run(pool, sid, "full", opts, ws["member_id"])
            await execute_run(pool, rid)
            run1 = await pool.fetchrow("SELECT status, error, summary FROM runs WHERE id = $1", rid)
            fixes1 = {r["rule"]: dict(r) for r in await pool.fetch(
                "SELECT rule, status, subject, pages_affected FROM fixes WHERE site_id = $1 AND rule LIKE 'IMG\\_%'", sid)}
            ev1 = [r["evidence"] for r in await pool.fetch(
                "SELECT fd.evidence FROM findings fd JOIN fixes f ON f.id = fd.fix_id WHERE fd.run_id = $1 AND f.rule = $2",
                rid, RULE)]
            shop.upload_the_photo()
            rid2 = await services.start_run(pool, sid, "full", opts, ws["member_id"])
            await execute_run(pool, rid2)
            run2 = await pool.fetchrow("SELECT status, error FROM runs WHERE id = $1", rid2)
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
    # the onerror fallback is found on all three pages; the lazy loader's swap is not a finding
    assert set(fixes1) == {RULE}, fixes1
    d = fixes1[RULE]
    assert d["subject"] == f"{shop.base}/img/chair.png" and d["pages_affected"] == 3 and d["status"] == "open"
    assert len(ev1) == 3 and all(e["qc_verdict"] == "needs_review" and e["current_src"] == f"{shop.base}/img/no-image.png"
                                 and e["first_src"] == f"{shop.base}/img/chair.png" and e["screenshot"] for e in ev1), ev1
    assert run1["summary"]["images_rendered"]["findings"] == {RULE: {"confirmed": 0, "needs_review": 3}}
    assert run2["status"] == "completed", run2["error"]
    assert fixes2 == {RULE: "verified"}                  # the photo is there now: the browser draws it
