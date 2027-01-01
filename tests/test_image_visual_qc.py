"""Visual image QC, PR 1: the decoded image (qcv5.audit.image_inspect) and the findings from it (qc6.image_qc).

* image_inspect: real decodes of generated fixtures: valid JPEG / PNG / WebP / GIF, truncated and corrupt files,
  fully transparent and flat images, EXIF orientation, an animated GIF, a decompression bomb (refused from the header,
  no pixels decoded), a body over the size cap (not decoded), SVG with a script (never rasterised), an HTML page.
  dHash: the same picture resized and recompressed stays close; a different picture does not.
* image_qc: confirmed vs needs manual review, spacer / tracking pixels excluded, social image minimums, an image not
  inspected raises nothing and is not conclusive, one finding per page and image.
* End to end: the V5 engine on a local site reads each image once with its own GET, stores only the facts (never the
  bytes), respects the size cap, and qc6.image_qc turns the stored facts into the expected findings.
All fixtures are generated here; nothing touches the internet.
"""
import asyncio
import http.server
import io
import json
import os
import socketserver
import sqlite3
import threading
import time

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402
from PIL import Image, ImageFilter  # noqa: E402

from qc6 import image_qc  # noqa: E402
from qcv5.audit import image_inspect  # noqa: E402
from qcv5.audit.image_inspect import inspect  # noqa: E402
from qcv5.crawler.on_page_audit_engine import OnPageAuditEngine  # noqa: E402


def enc(im, fmt, **kw):
    buf = io.BytesIO()
    im.save(buf, fmt, **kw)
    return buf.getvalue()


def photo(size=(480, 320), seed=7):
    """A picture with real structure (gradient + shapes + noise), the same for the same seed."""
    w, h = size
    im = Image.linear_gradient("L").resize(size).convert("RGB")
    from PIL import ImageDraw
    d = ImageDraw.Draw(im)
    for i in range(6):
        x = (seed * 37 + i * 71) % w
        y = (seed * 53 + i * 29) % h
        d.ellipse([x, y, x + w // 5, y + h // 4], fill=((seed * 40 + i * 50) % 256, (i * 90) % 256, (seed * 15) % 256))
    return Image.blend(im, Image.effect_noise(size, 40).convert("RGB"), 0.15)


PHOTO = photo()
JPEG = enc(PHOTO, "JPEG", quality=90)
PNG = enc(PHOTO, "PNG")
WEBP = enc(PHOTO, "WEBP")
TRANSPARENT = enc(Image.new("RGBA", (300, 200), (0, 0, 0, 0)), "PNG")
PIXEL = enc(Image.new("RGBA", (1, 1), (0, 0, 0, 0)), "GIF")
SMALL_OG = enc(photo((120, 90)), "JPEG")


def _exif(orientation):
    ex = Image.Exif()
    ex[0x0112] = orientation
    return enc(PHOTO, "JPEG", exif=ex)


def _strip(f):
    return {k: v for k, v in f.items() if k not in ("sha256", "dhash", "sharpness")}


# ------------------------------------------------------------------ the decoder
@pytest.mark.parametrize("data,fmt", [(JPEG, "JPEG"), (PNG, "PNG"), (WEBP, "WEBP")], ids=["jpeg", "png", "webp"])
def test_valid_images_decode(data, fmt):
    f = inspect(data)
    assert f["state"] == "OK" and f["format"] == fmt and (f["width"], f["height"]) == (480, 320)
    assert f["file_bytes"] == len(data) and len(f["sha256"]) == 64 and len(f["dhash"]) == 16
    assert f["transparent_share"] == 0.0 and f["flat"] is False and f["sharpness"] > 0


def test_truncated_and_corrupt_images_fail_to_decode():
    cut = inspect(JPEG[: len(JPEG) // 2])
    assert cut["state"] == "DECODE_FAILED" and "truncated" in cut["error"].lower()
    corrupt = PNG[:100] + bytes(len(PNG) - 100)                         # a valid PNG header, then zeros
    assert inspect(corrupt)["state"] == "DECODE_FAILED"
    flat = enc(Image.new("RGB", (480, 320), (10, 200, 30)), "PNG")       # tiny file: Pillow alone would decode it
    assert inspect(flat[:100] + bytes(len(flat) - 100))["state"] == "DECODE_FAILED"       # the checksum catches it
    one = bytearray(PNG)
    one[len(one) // 2] ^= 1                                              # one flipped bit
    assert inspect(bytes(one))["state"] == "DECODE_FAILED"


def test_transparent_flat_and_spacer_facts():
    t = inspect(TRANSPARENT)
    assert t["state"] == "OK" and t["has_alpha"] is True and t["transparent_share"] == 1.0
    assert inspect(enc(Image.new("RGB", (200, 200), (230, 230, 230)), "PNG"))["flat"] is True
    assert inspect(PIXEL)["width"] == 1


def test_exif_orientation_is_read():
    assert inspect(_exif(6))["exif_orientation"] == 6
    assert "exif_orientation" not in inspect(JPEG)


def test_animated_gif_frames():
    frames = [photo((64, 64), s).convert("P") for s in (1, 2, 3)]
    assert inspect(enc(frames[0], "GIF", save_all=True, append_images=frames[1:], duration=100))["frames"] == 3


def test_decompression_bomb_is_refused_from_the_header():
    bomb = enc(Image.new("L", (12000, 12000)), "PNG")                   # 144 megapixels in ~140 KB
    t = time.perf_counter()
    f = inspect(bomb)
    assert f["state"] == "TOO_MANY_PIXELS" and (f["width"], f["height"]) == (12000, 12000)
    assert time.perf_counter() - t < 5                                  # the pixels were never decoded


def test_body_over_the_cap_is_not_decoded():
    f = inspect(JPEG[:65536], complete=False, declared_length=9_000_000)
    assert f == {"file_bytes": 9_000_000, "format": "JPEG", "width": 480, "height": 320, "state": "TOO_LARGE"}


def test_svg_is_fingerprinted_never_rasterised():
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><script>alert(2)</script></svg>'
    f = inspect(svg)
    assert f["state"] == "SVG" and "width" not in f and "dhash" not in f


def test_only_web_formats_are_decoded():
    tiff = enc(PHOTO, "TIFF")
    f = inspect(tiff)
    assert f["state"] == "UNSUPPORTED" and "dhash" not in f and f["sha256"]


def test_large_images_decode_one_at_a_time(monkeypatch):
    """Images over LARGE_PIXELS hold the one large-decode lock while their full-size pixels exist."""
    monkeypatch.setattr(image_inspect, "LARGE_PIXELS", 100_000)      # the 480x320 test photo (153,600 px) is "large"
    held = []

    class Spy:
        def __enter__(self):
            held.append(True)

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(image_inspect, "_LARGE", Spy())
    assert inspect(PNG)["state"] == "OK" and held == [True]
    held.clear()
    assert inspect(enc(photo((200, 200)), "PNG"))["state"] == "OK" and held == []


def test_not_an_image():
    assert inspect(b"<!DOCTYPE html><html><body>Not found</body></html>")["state"] == "NOT_IMAGE"
    assert inspect(b"")["state"] == "NOT_IMAGE"


def _hamming(a, b):
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def test_dhash_matches_the_same_picture_and_not_another():
    base = inspect(JPEG)["dhash"]
    resized = inspect(enc(PHOTO.resize((240, 160)), "JPEG", quality=60))["dhash"]
    blurred = inspect(enc(PHOTO.filter(ImageFilter.GaussianBlur(1)), "PNG"))["dhash"]
    other = inspect(enc(photo(seed=99), "JPEG"))["dhash"]
    assert _hamming(base, resized) <= 6 and _hamming(base, blurred) <= 6
    assert _hamming(base, other) > 12


def test_blur_lowers_sharpness():
    assert inspect(enc(PHOTO.filter(ImageFilter.GaussianBlur(6)), "PNG"))["sharpness"] < inspect(PNG)["sharpness"] / 5


def test_async_decode_is_bounded(monkeypatch):
    """inspect_async runs at most DECODE_CONCURRENCY decodes at once, off the event loop."""
    running, peak = [0], [0]
    real = image_inspect.inspect

    def slow(*a, **k):
        running[0] += 1
        peak[0] = max(peak[0], running[0])
        time.sleep(0.05)
        running[0] -= 1
        return real(*a, **k)
    monkeypatch.setattr(image_inspect, "inspect", slow)

    async def go():
        return await asyncio.gather(*[image_inspect.inspect_async(PNG) for _ in range(8)])
    out = asyncio.run(go())
    assert all(f["state"] == "OK" for f in out) and peak[0] <= image_inspect.DECODE_CONCURRENCY


# ------------------------------------------------------------------ findings from the facts
def _row(facts, page="https://s.test/p", image="https://s.test/i.png", sources=("img.src",), alt=""):
    return {"page": page, "image": image, "sources": list(sources), "alt_present": 1 if alt else 0, "alt": alt,
            "facts": facts, "status": 200}


def test_blank_image_confirmed_only_when_the_page_means_it():
    t = inspect(TRANSPARENT)
    meant = image_qc.findings([_row(t, alt="Product photo")])
    maybe = image_qc.findings([_row(t)])
    assert [(r, e["qc_verdict"]) for _p, r, _u, _f, e in meant] == [("IMG_BLANK", "confirmed")]
    assert [(r, e["qc_verdict"]) for _p, r, _u, _f, e in maybe] == [("IMG_BLANK", "needs_review")]
    assert image_qc.findings([_row(inspect(PIXEL), alt="x")]) == []    # 1x1 tracking pixel / spacer: never blank


def test_decode_failure_and_orientation_verdicts():
    bad = image_qc.findings([_row(inspect(JPEG[:3000]))])
    assert [(r, e["qc_verdict"]) for _p, r, _u, _f, e in bad] == [("IMG_DECODE_FAILED", "confirmed")]
    rot = image_qc.findings([_row(inspect(_exif(6)))])
    assert [(r, e["qc_verdict"]) for _p, r, _u, _f, e in rot] == [("IMG_ORIENTATION_INVALID", "needs_review")]
    assert rot[0][3]["value"] == "EXIF orientation 6"


def test_social_preview_minimums():
    small = inspect(SMALL_OG)
    og = image_qc.findings([_row(small, sources=("og:image",))])
    assert [(r, e["qc_verdict"]) for _p, r, _u, _f, e in og] == [("IMG_DIMENSION_TOO_SMALL", "confirmed")]
    tw = image_qc.findings([_row(small, sources=("twitter:image",))])             # 120x90 is under 144x144 too
    assert [f["value"] for _p, _r, _u, f, _e in tw] == ["twitter:image 120x90, under 144x144"]
    ok_tw = image_qc.findings([_row(inspect(enc(photo((150, 150)), "JPEG")), sources=("twitter:image",))])
    assert ok_tw == []                                                             # 150x150: fine for twitter:image
    assert image_qc.findings([_row(small)]) == []                                # a content image: not judged here
    assert image_qc.findings([_row(inspect(JPEG), sources=("og:image",))]) == []


def test_not_inspected_images_raise_nothing_and_are_not_conclusive():
    rows = [_row(None, image="https://s.test/none.png"),
            _row({"state": "TOO_LARGE", "format": "JPEG"}, image="https://s.test/big.jpg"),
            _row({"state": "UNSUPPORTED"}, image="https://s.test/x.heic"),
            _row(inspect(JPEG), image="https://s.test/ok.jpg")]
    assert image_qc.findings(rows) == []
    con = image_qc.conclusive_images(rows)
    assert all(con[r] == {"https://s.test/ok.jpg"} for r in image_qc.RULES)
    s = image_qc.summary(rows, [])
    assert s["images"] == 4 and s["decoded"] == 1 and s["confirmed"] == s["needs_review"] == 0
    assert s["by_state"] == {"NOT_INSPECTED": 1, "OK": 1, "TOO_LARGE": 1, "UNSUPPORTED": 1}


def test_one_finding_per_page_and_image_with_the_strongest_verdict():
    t = inspect(TRANSPARENT)
    rows = [_row(t), _row(t, alt="Hero"), _row(t, page="https://s.test/q")]
    got = image_qc.findings(rows)
    assert [(p[-1], e["qc_verdict"]) for p, _r, _u, _f, e in got] == [("p", "confirmed"), ("q", "needs_review")]
    s = image_qc.summary(rows, got)
    assert s["findings"]["IMG_BLANK"] == {"confirmed": 1, "needs_review": 1} and s["confirmed"] + s["needs_review"] == 2


# ------------------------------------------------------------------ end to end: engine -> stored facts -> findings
class _Site:
    def __init__(self, files, page):
        served = self.served = {}

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                p = self.path
                served[p] = served.get(p, 0) + 1
                if p == "/robots.txt":
                    return self._send(200, "text/plain", b"User-agent: *\nAllow: /\n")
                if p == "/":
                    return self._send(200, "text/html", page)
                if p in files:
                    return self._send(200, *files[p])
                return self._send(404, "text/html", b"<html>not found</html>")

            def _send(self, code, ct, body):
                self.send_response(code)
                self.send_header("Content-Type", ct)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):        # the client stopped reading (size cap)
                    pass

        class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
        self.srv = S(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()


@pytest.fixture(scope="module")
def crawled(tmp_path_factory):
    big = enc(photo((1600, 1200)), "PNG")                                # over the test cap set below
    files = {"/img/ok.jpg": ("image/jpeg", JPEG), "/img/copy.jpg": ("image/jpeg", JPEG),
             "/img/blank.png": ("image/png", TRANSPARENT), "/img/pixel.gif": ("image/gif", PIXEL),
             "/img/cut.jpg": ("image/jpeg", JPEG[: len(JPEG) // 2]), "/img/rotated.jpg": ("image/jpeg", _exif(6)),
             "/img/og.jpg": ("image/jpeg", SMALL_OG), "/img/big.png": ("image/png", big),
             "/img/logo.svg": ("image/svg+xml", b'<svg xmlns="http://www.w3.org/2000/svg"><script>x()</script></svg>')}
    page = ("<html><head><title>Images</title><meta property=\"og:image\" content=\"/img/og.jpg\"></head><body><h1>Q</h1>"
            '<img src="/img/ok.jpg" alt="Product"><img src="/img/copy.jpg" alt="Product again">'
            '<img src="/img/blank.png" alt="Product photo"><img src="/img/pixel.gif" alt="">'
            '<img src="/img/cut.jpg" alt="x"><img src="/img/rotated.jpg" alt="x"><img src="/img/big.png" alt="x">'
            '<img src="/img/logo.svg" alt="Logo"></body></html>').encode()
    site = _Site(files, page)
    tmp = tmp_path_factory.mktemp("imgqc")
    db = str(tmp / "c.db")
    mp = pytest.MonkeyPatch()
    mp.setattr(image_inspect, "IMAGE_INSPECT_BYTES", 512 * 1024)
    try:
        assert len(big) > 512 * 1024
        eng = OnPageAuditEngine(db_path=db, job_id="J", allow_local=True, primary_domain="127.0.0.1", target_rps=50,
                                min_rps=10, max_rps=100, audit_images=True, probe_url=None, read_timeout=5.0,
                                connect_timeout=2.0)
        eng.initialize_inventory([{"url": site.base + "/", "normalized_url": site.base + "/", "crawl_depth": 0,
                                   "discovery_source": "list"}])
        asyncio.run(eng.run())
        metrics = dict(eng.metrics)
        eng.close()
        c = sqlite3.connect(db)
        facts = {u.replace(site.base, ""): json.loads(f) if f else None
                 for u, f in c.execute("SELECT normalized_url, image_facts FROM on_page_image_validation_cache")}
        c.close()
        rows = image_qc.load(db, "J")
        yield site, facts, rows, metrics
    finally:
        mp.undo()
        site.close()


def test_end_to_end_facts_are_stored_not_bytes(crawled):
    site, facts, rows, metrics = crawled
    assert facts["/img/ok.jpg"]["state"] == "OK" and facts["/img/ok.jpg"]["file_bytes"] == len(JPEG)
    assert facts["/img/ok.jpg"]["sha256"] == facts["/img/copy.jpg"]["sha256"]   # the same file at two addresses
    assert facts["/img/cut.jpg"]["state"] == "DECODE_FAILED"
    assert facts["/img/big.png"]["state"] == "TOO_LARGE"                      # Content-Length over the cap: not read
    assert facts["/img/logo.svg"]["state"] == "SVG"
    assert all(len(json.dumps(f)) < 1000 for f in facts.values() if f)       # small facts, no image bytes
    assert metrics.get("image_inspected") == len(facts)
    assert all(site.served.get(p, 0) == 1 for p in facts)                     # one GET per image, no extra request


def test_end_to_end_findings(crawled):
    site, facts, rows, _ = crawled
    got = {(r, u.replace(site.base, ""), e["qc_verdict"]) for _p, r, u, _f, e in image_qc.findings(rows)}
    assert got == {("IMG_BLANK", "/img/blank.png", "confirmed"),
                   ("IMG_DECODE_FAILED", "/img/cut.jpg", "confirmed"),
                   ("IMG_ORIENTATION_INVALID", "/img/rotated.jpg", "needs_review"),
                   ("IMG_DIMENSION_TOO_SMALL", "/img/og.jpg", "confirmed")}
    con = image_qc.conclusive_images(rows)
    assert site.base + "/img/big.png" not in con["IMG_BLANK"]                  # not visually checked: not judged


def test_inspection_off_keeps_the_old_64kb_read(monkeypatch, tmp_path):
    """QC6_IMAGE_INSPECT=0 (image_inspect.ENABLED False): the image GET reads only its first 64 KB, as before."""
    monkeypatch.setattr(image_inspect, "ENABLED", False)
    site = _Site({"/img/ok.jpg": ("image/jpeg", JPEG)}, b'<html><body><img src="/img/ok.jpg" alt="x"></body></html>')
    try:
        db = str(tmp_path / "c.db")
        eng = OnPageAuditEngine(db_path=db, job_id="J", allow_local=True, primary_domain="127.0.0.1", target_rps=50,
                                min_rps=10, max_rps=100, audit_images=True, probe_url=None, read_timeout=5.0,
                                connect_timeout=2.0)
        eng.initialize_inventory([{"url": site.base + "/", "normalized_url": site.base + "/", "crawl_depth": 0,
                                   "discovery_source": "list"}])
        asyncio.run(eng.run())
        eng.close()
        c = sqlite3.connect(db)
        got = c.execute("SELECT image_facts, remark FROM on_page_image_validation_cache").fetchall()
        c.close()
        assert got[0][0] == "" and "JPEG 480x320" in got[0][1]
    finally:
        site.close()
