"""Image QC part 5: text read inside plain pictures (Tesseract, optional) and an optional vision model through the AI
provider setting (off by default, capped, always needs manual review)."""
import asyncio
import io
import json
import os

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import httpx  # noqa: E402
import pytest  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from qc6 import ai, image_placeholders as IP, image_vision as IV  # noqa: E402
from qcv5.audit import image_inspect as II, image_ocr as OCR  # noqa: E402

HAVE_TESSERACT = OCR.program() is not None


def _font(size):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf",
              "C:\\Windows\\Fonts\\arial.ttf"):
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def coming_soon(fmt="PNG", text="Image coming soon", size=(600, 400)):
    im = Image.new("RGB", size, (235, 235, 235))
    ImageDraw.Draw(im).text((70, size[1] // 2 - 25), text, fill=(80, 80, 80), font=_font(46))
    b = io.BytesIO()
    im.save(b, fmt, **({"quality": 92} if fmt == "JPEG" else {}))
    return b.getvalue()


def photo(seed=1, size=(600, 400)):
    im = Image.effect_noise(size, 90).convert("RGB")
    d = ImageDraw.Draw(im)
    for i in range(8):
        x, y = (seed * 53 + i * 97) % size[0], (seed * 29 + i * 61) % size[1]
        d.ellipse([x, y, x + 140, y + 140], fill=((seed * 70 + i * 40) % 256, (i * 80) % 256, (i * 50) % 256))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=88)
    return b.getvalue()


@pytest.fixture(autouse=True)
def _fresh_ocr(monkeypatch):
    monkeypatch.delenv("QC6_IMAGE_OCR", raising=False)
    monkeypatch.delenv("QC6_IMAGE_OCR_MAX", raising=False)
    OCR.reset()
    yield
    OCR.reset()


# ------------------------------------------------------------------ OCR
def test_placeholder_phrases_are_found_in_read_text():
    assert OCR.phrase("IMAGE\nCOMING   SOON") == "image coming soon"
    assert OCR.phrase("Sorry, no image available") == "no image available"
    assert OCR.phrase("Photo not available.") == "photo not available"
    assert OCR.phrase("Summer sale 20% off") is None
    assert OCR.phrase("economy imagery") is None                  # whole words only


def test_only_plain_pictures_are_candidates():
    assert OCR.plain(Image.open(io.BytesIO(coming_soon())))
    assert not OCR.plain(Image.open(io.BytesIO(photo())))


def test_without_tesseract_a_plain_picture_is_not_read_and_a_photo_is_not_a_candidate(monkeypatch):
    monkeypatch.setattr(OCR, "program", lambda: None)
    assert II.inspect(coming_soon())["ocr"] == {"state": "NOT_INSTALLED"}     # never "no text"
    assert "ocr" not in II.inspect(photo())
    assert OCR.status()["available"] is False


def test_off_means_nothing_is_read(monkeypatch):
    monkeypatch.setenv("QC6_IMAGE_OCR", "off")
    assert "ocr" not in II.inspect(coming_soon())
    assert OCR.status() == {"available": False, "reason": "turned off (QC6_IMAGE_OCR=off)"}


def test_cap_failure_and_timeout_are_not_read(monkeypatch):
    import subprocess
    monkeypatch.setattr(OCR, "program", lambda: "tesseract")
    monkeypatch.setattr(OCR, "_run", lambda png: "No image")
    monkeypatch.setenv("QC6_IMAGE_OCR_MAX", "1")
    assert II.inspect(coming_soon())["ocr"] == {"state": "READ", "text": "No image", "phrase": "no image"}
    assert II.inspect(coming_soon())["ocr"] == {"state": "CAP"}
    monkeypatch.delenv("QC6_IMAGE_OCR_MAX")
    OCR.reset()
    monkeypatch.setattr(OCR, "program", lambda: "tesseract")

    def boom(png):
        raise subprocess.TimeoutExpired("tesseract", 10)
    monkeypatch.setattr(OCR, "_run", boom)
    assert II.inspect(coming_soon())["ocr"] == {"state": "FAILED", "error": "timed out"}
    monkeypatch.setattr(OCR, "_run", lambda png: "  ~ .  ")
    assert II.inspect(coming_soon())["ocr"] == {"state": "NO_TEXT"}
    r = II.inspect(coming_soon())
    assert r["state"] == "OK" and r["dhash"]                     # the image's own facts are unchanged


def test_tesseract_gets_a_png_made_by_qc_on_stdin(monkeypatch):
    got = {}

    def fake_run(cmd, input, capture_output, timeout, check, env):
        got["cmd"], got["png"], got["threads"] = cmd, input, env.get("OMP_THREAD_LIMIT")
        return type("R", (), {"returncode": 0, "stdout": b"coming soon", "stderr": b""})()
    monkeypatch.setattr(OCR, "program", lambda: "/usr/bin/tesseract")
    monkeypatch.setattr(OCR.subprocess, "run", fake_run)
    assert II.inspect(coming_soon("JPEG"))["ocr"]["phrase"] == "coming soon"
    assert got["cmd"] == ["/usr/bin/tesseract", "stdin", "stdout", "--psm", "11", "-l", "eng"]
    assert got["png"][:8] == b"\x89PNG\r\n\x1a\n" and Image.open(io.BytesIO(got["png"])).mode == "L"
    assert got["threads"] == "1"                          # one OpenMP thread (PR 6: oversubscription beside a crawl)


@pytest.mark.skipif(not HAVE_TESSERACT, reason="Tesseract isn't installed here (it is optional)")
def test_real_tesseract_reads_a_coming_soon_picture():
    r = II.inspect(coming_soon("JPEG"))
    assert r["ocr"]["state"] == "READ" and r["ocr"]["phrase"] == "image coming soon", r["ocr"]
    plain_no_text = io.BytesIO()
    Image.new("RGB", (400, 300), (240, 240, 240)).save(plain_no_text, "PNG")
    assert II.inspect(plain_no_text.getvalue())["ocr"] == {"state": "NO_TEXT"}


def _row(page, image, f, alt="", location="Main content", sources=("img.src",)):
    return {"page": page, "image": image, "sources": list(sources), "alt_present": 1 if alt else 0, "alt": alt,
            "facts": f, "status": 200, "location": location}


def _facts(ocr=None, **kw):
    f = {"state": "OK", "dhash": "0f0f0f0f0f0f0f0f", "sha256": "cd" * 32, "width": 600, "height": 400, "flat": False,
         "format": "JPEG", **kw}
    if ocr is not None:
        f["ocr"] = ocr
    return f


def test_read_phrase_is_one_more_placeholder_signal_always_needs_review():
    ocr = {"state": "READ", "text": "Image coming soon", "phrase": "image coming soon"}
    found, _ = IP.findings([_row("https://shop.test/p/5", "https://shop.test/img/c5.jpg", _facts(ocr), alt="Kettle 5")],
                           [], {"https://shop.test/p/5": 1})
    assert len(found) == 1
    page, rule, image, fields, ev = found[0]
    assert rule == "IMG_DEFAULT_PLACEHOLDER" and ev["qc_verdict"] == "needs_review" and ev["confidence"] == 0.6
    assert ev["ocr_phrase"] == "image coming soon" and ev["ocr_text"] == "Image coming soon"
    assert 'text in the picture: "image coming soon"' in fields["value"]
    # in the header / a logo: not a signal; text that isn't a placeholder phrase: not a signal
    assert IP.findings([_row("https://shop.test/p/5", "https://shop.test/img/h.jpg", _facts(ocr), location="Header")],
                       [], {})[0] == []
    assert IP.findings([_row("https://shop.test/p/5", "https://shop.test/img/s.jpg",
                             _facts({"state": "READ", "text": "Summer sale"}))], [], {})[0] == []
    assert IP.findings([_row("https://shop.test/p/5", "https://shop.test/img/s.jpg",
                             _facts({"state": "NOT_INSTALLED"}))], [], {})[0] == []


def test_summary_counts_pictures_by_ocr_state():
    from qc6 import image_qc
    rows = [_row("https://a/1", "https://a/x.jpg", _facts({"state": "READ", "text": "no photo", "phrase": "no photo"})),
            _row("https://a/2", "https://a/x.jpg", _facts({"state": "READ", "text": "no photo", "phrase": "no photo"})),
            _row("https://a/1", "https://a/y.jpg", _facts({"state": "NOT_INSTALLED"})),
            _row("https://a/1", "https://a/z.jpg", _facts())]
    assert image_qc.summary(rows, [])["ocr"] == {"NOT_INSTALLED": 1, "PHRASE": 1}


# ------------------------------------------------------------------ the AI helper carries a picture
def _capture(answer_body):
    seen = {}

    def handler(request):
        seen["url"], seen["body"], seen["headers"] = str(request.url), json.loads(request.content), request.headers
        return httpx.Response(200, json=answer_body)
    return seen, httpx.MockTransport(handler)


ANSWER = '{"matches": "no", "variant_mismatch": "unsure", "seen": "a shoe", "reason": "r"}'


@pytest.mark.parametrize("provider, reply, check", [
    ("ollama", {"message": {"content": ANSWER}},
     lambda b: b["messages"][1]["images"][0] and b["messages"][1]["content"] == "question"),
    ("openai", {"choices": [{"message": {"content": ANSWER}, "finish_reason": "stop"}]},
     lambda b: b["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")),
    ("gemini", {"candidates": [{"content": {"parts": [{"text": ANSWER}]}}]},
     lambda b: b["contents"][0]["parts"][1]["inlineData"]["mimeType"] == "image/jpeg"),
])
def test_chat_json_sends_the_picture_to_each_provider(monkeypatch, provider, reply, check):
    monkeypatch.setenv("QC6_AI_PROVIDER", provider)
    monkeypatch.setenv("QC6_AI_MODEL", "vision-model")
    monkeypatch.setenv("QC6_OPENAI_API_KEY", "k")
    monkeypatch.setenv("QC6_GEMINI_API_KEY", "k")
    seen, t = _capture(reply)
    ai.set_transport(t)
    try:
        got = asyncio.run(ai.chat_json("sys", "question", image=(b"\xff\xd8jpeg", "image/jpeg")))
    finally:
        ai.set_transport(None)
    assert got["matches"] == "no" and check(seen["body"])
    import base64
    assert base64.b64encode(b"\xff\xd8jpeg").decode() in json.dumps(seen["body"])


def test_chat_json_without_a_picture_is_unchanged(monkeypatch):
    monkeypatch.setenv("QC6_AI_PROVIDER", "openai")
    monkeypatch.setenv("QC6_AI_MODEL", "m")
    monkeypatch.setenv("QC6_OPENAI_API_KEY", "k")
    seen, t = _capture({"choices": [{"message": {"content": "{}"}}]})
    ai.set_transport(t)
    try:
        asyncio.run(ai.chat_json("sys", "question"))
    finally:
        ai.set_transport(None)
    assert seen["body"]["messages"][1] == {"role": "user", "content": "question"}


def test_anthropic_gets_an_image_block(monkeypatch):
    import sys
    import types
    if "anthropic" not in sys.modules:
        try:
            import anthropic  # noqa: F401
        except ImportError:                              # the SDK is optional: a stand-in with its error classes
            fake = types.ModuleType("anthropic")
            for n in ("AuthenticationError", "NotFoundError", "RateLimitError", "APIStatusError", "APIConnectionError"):
                setattr(fake, n, type(n, (Exception,), {}))
            monkeypatch.setitem(sys.modules, "anthropic", fake)
    calls = {}

    class Msgs:
        async def create(self, **kw):
            calls.update(kw)
            return type("M", (), {"stop_reason": "end_turn",
                                  "content": [type("B", (), {"type": "text", "text": ANSWER})()]})()
    monkeypatch.setenv("QC6_AI_PROVIDER", "anthropic")
    monkeypatch.setenv("QC6_AI_MODEL", "claude-opus-5-5")
    monkeypatch.setenv("QC6_ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(ai, "_anthropic_client", type("C", (), {"messages": Msgs()})())
    assert asyncio.run(ai.chat_json("sys", "q", image=(b"jpg", "image/jpeg")))["matches"] == "no"
    content = calls["messages"][0]["content"]
    assert content[0]["type"] == "image" and content[0]["source"]["media_type"] == "image/jpeg" and content[1]["text"] == "q"


# ------------------------------------------------------------------ vision: selection, verdicts, limits
def test_vision_is_off_by_default_and_a_site_can_turn_it_off(monkeypatch):
    monkeypatch.delenv("QC6_IMAGE_VISION", raising=False)
    assert IV.config()["enabled"] is False
    monkeypatch.setenv("QC6_IMAGE_VISION", "on")
    assert IV.config({})["enabled"] is True
    assert IV.config({"image_qc": {"vision": False}})["enabled"] is False


def test_candidates_one_content_picture_per_page_one_page_per_picture_spread_over_templates():
    B = "https://shop.test"
    pages = {f"{B}/p/{i}": {"title": f"Kettle {i}", "h1": f"Kettle {i}"} for i in range(1, 9)}
    pages[f"{B}/p/8"] = {"title": "", "h1": ""}
    rows = [_row(f"{B}/p/1", f"{B}/logo.jpg", _facts(sha256="11" * 32), location="Header"),     # layout: skipped
            _row(f"{B}/p/1", f"{B}/k1.jpg", _facts(sha256="01" * 32)),
            _row(f"{B}/p/1", f"{B}/k1b.jpg", _facts(sha256="02" * 32)),                         # not the first
            _row(f"{B}/p/2", f"{B}/small.jpg", _facts(sha256="03" * 32, width=100)),            # too small
            _row(f"{B}/p/2", f"{B}/k2.jpg", _facts(sha256="04" * 32)),
            _row(f"{B}/p/3", f"{B}/k1.jpg", _facts(sha256="01" * 32)),                          # same picture as p/1
            _row(f"{B}/p/4", f"{B}/v.svg", _facts(sha256="05" * 32, format="SVG")),
            _row(f"{B}/p/5", f"{B}/og.jpg", _facts(sha256="06" * 32), sources=("og:image",)),   # not an <img>
            _row(f"{B}/p/6", f"{B}/k6.jpg", _facts(sha256="07" * 32)),
            _row(f"{B}/p/7", f"{B}/k7.jpg", _facts(sha256="08" * 32)),
            _row(f"{B}/p/8", f"{B}/k8.jpg", _facts(sha256="09" * 32)),                          # no title or heading
            _row(f"{B}/p/9", f"{B}/k9.jpg", _facts(sha256="10" * 32))]                          # page not 2xx
    ok = set(pages) - {f"{B}/p/9"}
    tpl = {f"{B}/p/1": 1, f"{B}/p/2": 1, f"{B}/p/6": 1, f"{B}/p/7": 2}
    got = IV.candidates(rows, pages, ok, tpl, 10)
    assert [c["page"] for c in got] == [f"{B}/p/1", f"{B}/p/7", f"{B}/p/2", f"{B}/p/6"]
    assert got[0]["image"] == f"{B}/k1.jpg" and got[0]["title"] == "Kettle 1"
    assert len(IV.candidates(rows, pages, ok, tpl, 2)) == 2


def test_verdicts_are_needs_review_and_unsure_judges_nothing():
    c = {"page": "https://s/p", "image": "https://s/i.jpg", "alt": "Red kettle", "title": "Red kettle", "h1": "Red kettle",
         "sha256": "ab" * 32, "width": 600, "height": 400}
    found, judged = IV.verdicts(c, {"matches": "no", "variant_mismatch": "yes", "seen": "a blue shoe " * 30,
                                    "reason": "shoe"}, "m", "ollama")
    assert judged == {"IMG_CONTEXT_MISMATCH", "IMG_WRONG_VARIANT"}
    assert {f[1] for f in found} == {"IMG_CONTEXT_MISMATCH", "IMG_WRONG_VARIANT"}
    assert all(f[4]["qc_verdict"] == "needs_review" and f[4]["confidence"] == 0.5 for f in found)
    assert len(found[0][4]["model_saw"]) == 120 and found[0][4]["model"] == "m"
    assert IV.verdicts(c, {"matches": "yes", "variant_mismatch": "no"}, "m", "ollama") == ([], judged)
    assert IV.verdicts(c, {"matches": "maybe", "variant_mismatch": None}, "m", "ollama") == ([], set())
    assert IV.verdicts(c, {"matches": "unsure"}, "m", "ollama") == ([], set())


def test_judge_stops_when_the_model_is_unavailable_and_skips_a_bad_answer(monkeypatch):
    cands = [{"page": f"https://s/p/{i}", "image": f"https://s/{i}.jpg", "alt": "", "title": f"T{i}", "h1": ""}
             for i in range(4)]

    async def fake_fetch(url, site):
        return (b"jpg", None) if not url.endswith("/1.jpg") else (None, "http_404")
    answers = iter([{"matches": "no"}, ai.AIUnavailable("The model didn't answer in the expected format."),
                    ai.AIUnavailable("Ollama didn't answer at http://127.0.0.1:11434 (ConnectError). Is it running?")])

    async def fake_chat(system, user, temperature=0.2, image=None):
        assert image == (b"jpg", "image/jpeg") and json.loads(user)["page_title"].startswith("T")
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(IV, "fetch", fake_fetch)
    monkeypatch.setattr(ai, "chat_json", fake_chat)
    found, judged, stats = asyncio.run(IV.judge(cands, {"primary_host": "s"}, {"budget_s": 60}))
    assert [f[0] for f in found] == ["https://s/p/0"] and judged["IMG_CONTEXT_MISMATCH"] == {"https://s/p/0"}
    assert stats["answered"] == 1 and stats["errors"] == 1 and stats["not_checked"] == 3
    assert stats["not_checked_reasons"] == {"http_404": 1} and "Ollama" in stats["stopped"]


def test_fetch_reads_only_the_sites_own_images_within_the_caps(monkeypatch):
    from qc6.workers import extras
    seen = []

    def handler(request):
        seen.append(str(request.url))
        if request.url.path == "/big.jpg":
            return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"x" * 64)
        if request.url.path == "/page":
            return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html>")
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=photo())
    extras.set_transport(httpx.MockTransport(handler))
    monkeypatch.setattr(II, "IMAGE_INSPECT_BYTES", 32)
    site = {"primary_host": "shop.test", "id": 1, "settings": {}, "access_token": "t"}
    try:
        assert asyncio.run(IV.fetch("https://cdn.other.test/a.jpg", site)) == (None, "not checked: the picture is on another host")
        assert asyncio.run(IV.fetch("https://shop.test/big.jpg", site)) == (None, "over the per-image size cap")
        assert asyncio.run(IV.fetch("https://shop.test/page", site)) == (None, "not an image")
        monkeypatch.setattr(II, "IMAGE_INSPECT_BYTES", 5 * 1024 * 1024)
        jpeg, why = asyncio.run(IV.fetch("https://shop.test/a.jpg", site))
    finally:
        extras.set_transport(None)
    assert why is None and max(Image.open(io.BytesIO(jpeg)).size) <= IV.SEND_SIDE
    assert all("other.test" not in u for u in seen)


def test_the_new_rules_are_unscored_and_reviewed():
    from qc6 import image_review
    from qc6.domain import rule_checkers, rules, score_scope
    for r in IV.RULES:
        assert r in rules.RULES and not score_scope.scored(r) and r in image_review.RULES
    assert rule_checkers.CHECKERS["image_vision"].rules == IV.RULES


# ------------------------------------------------------------------ a real check through execute_run
def _shop():
    """/p/1-4: kettles with their own photos; /p/5 shows an "Image coming soon" picture."""
    import http.server
    import socketserver
    import threading
    pics = {n: photo(n) for n in range(1, 5)}
    pics[5] = coming_soon("JPEG")

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            p = self.path
            if p.startswith("/p/"):
                n = p[3:]
                body = (f'<html lang="en"><head><title>Kettle {n} - shop</title></head><body><main><h1>Kettle {n}</h1>'
                        f'<img src="/img/c{n}.jpg" alt="Kettle {n}" width="600" height="400"></main></body></html>').encode()
                return self._send(200, "text/html", body)
            if p.startswith("/img/c"):
                return self._send(200, "image/jpeg", pics[int(p[6:-4])])
            return self._send(404, "text/plain", b"no")

        def _send(self, code, ct, body):
            self.send_response(code)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
    srv = S(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


def test_real_check_reads_the_picture_text_and_asks_the_model(migrated, tmp_path, monkeypatch):
    import asyncpg
    from qc6 import services
    from qc6.db.pool import _init
    from qc6.settings import settings
    from qc6.workers.runner import execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    monkeypatch.setenv("QC6_IMAGE_VISION", "on")
    asked = []

    async def fake_chat(system, user, temperature=0.2, image=None):
        title = json.loads(user)["page_title"]
        asked.append(title)
        assert Image.open(io.BytesIO(image[0])).format == "JPEG"
        return {"matches": "no" if title.startswith("Kettle 2") else "yes", "variant_mismatch": "unsure",
                "seen": "a shoe" if title.startswith("Kettle 2") else "a kettle", "reason": "test model"}
    monkeypatch.setattr(ai, "chat_json", fake_chat)
    srv, base = _shop()

    async def go():
        c = await asyncpg.connect(migrated)
        await c.execute("TRUNCATE workspaces CASCADE")
        await c.close()
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=3, init=_init)
        try:
            ws = await services.create_workspace(pool, "Shop", "owner@vision.test", "Owner")
            sid = await services.create_site(pool, ws["workspace_id"], "Shop", base, {"rate_rps": 30})
            rid = await services.start_run(pool, sid, "coverage", {"urls": [f"{base}/p/{n}" for n in range(1, 6)]})
            await execute_run(pool, rid)
            assert await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid) == "completed"
            rows = await pool.fetch("SELECT f.rule, fd.page_url AS url, fd.evidence FROM findings fd JOIN fixes f ON f.id = fd.fix_id "
                                    "WHERE fd.run_id = $1 AND f.rule LIKE 'IMG_%'", rid)
            summ = await pool.fetchval("SELECT summary FROM runs WHERE id = $1", rid)
            return rows, summ
        finally:
            await pool.close()
    try:
        rows, summ = asyncio.run(go())
    finally:
        srv.shutdown()
    ev = {(r["rule"], r["url"]): (json.loads(r["evidence"]) if isinstance(r["evidence"], str) else r["evidence"]) for r in rows}
    mis = ev[("IMG_CONTEXT_MISMATCH", f"{base}/p/2")]
    assert mis["qc_verdict"] == "needs_review" and mis["model_saw"] == "a shoe" and mis["page_title"].startswith("Kettle 2")
    assert [k for k in ev if k[0] == "IMG_CONTEXT_MISMATCH"] == [("IMG_CONTEXT_MISMATCH", f"{base}/p/2")]
    assert sorted(asked) == [f"Kettle {n} - shop" for n in range(1, 6)]      # one content picture per page
    s = summ if isinstance(summ, dict) else json.loads(summ)
    vision = s["image_qc"]["vision"]
    assert vision["answered"] == 5 and vision["findings"]["IMG_CONTEXT_MISMATCH"] == 1
    ph = ev.get(("IMG_DEFAULT_PLACEHOLDER", f"{base}/p/5"))
    if HAVE_TESSERACT:
        assert ph and ph["qc_verdict"] == "needs_review" and ph["ocr_phrase"] == "image coming soon", ph
        assert s["image_qc"]["ocr"] == {"PHRASE": 1}
    else:
        assert ph is None and s["image_qc"]["ocr"] == {"NOT_INSTALLED": 1}


def test_check_notes_say_what_was_and_was_not_read():
    from qc6 import image_review as IRV
    assert IRV.check_notes(None) == {"ocr": None, "vision": None}
    n = IRV.check_notes({"image_qc": {"ocr": {"NOT_INSTALLED": 3}, "vision": {"enabled": False, "reason": "off"}}})
    assert "not read" in n["ocr"] and "Tesseract" in n["ocr"] and n["vision"] == "Vision model: not used (off)."
    n = IRV.check_notes({"image_qc": {"ocr": {"PHRASE": 1, "NO_TEXT": 2, "CAP": 1},
                                      "vision": {"enabled": True, "model": "m", "provider": "ollama", "answered": 4,
                                                 "candidates": 5, "not_checked": 1, "stopped": "time budget"}}})
    assert n["ocr"] == "Text read inside 3 plain pictures; 1 say an image is missing. 1 not read (cap or error)."
    assert "4 of 5 pictures answered" in n["vision"] and "review" in n["vision"] and "time budget" in n["vision"]


def test_the_ocr_cap_counts_per_check_across_tasks_and_threads(monkeypatch):
    """PR 6: a worker process runs many checks (and several sites at once). Each check has its own QC6_IMAGE_OCR_MAX
    count, carried into the tasks and decode threads it starts; one check never uses up or resets another's."""
    monkeypatch.setattr(OCR, "program", lambda: "tesseract")
    monkeypatch.setattr(OCR, "_run", lambda png: "coming soon")
    monkeypatch.setenv("QC6_IMAGE_OCR_MAX", "2")
    pic = coming_soon()

    async def check():
        OCR.new_budget()

        async def one():
            return (await II.inspect_async(pic))["ocr"]["state"]
        return sorted(await asyncio.gather(*(asyncio.create_task(one()) for _ in range(3))))

    async def two_sites_at_once():
        return await asyncio.gather(asyncio.create_task(check()), asyncio.create_task(check()))
    assert asyncio.run(two_sites_at_once()) == [["CAP", "READ", "READ"]] * 2
    assert asyncio.run(check()) == ["CAP", "READ", "READ"]          # the next check starts again
