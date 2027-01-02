"""Text drawn inside a picture, read with Tesseract when it is installed (Image QC PR 5, owner decision 3).

Optional by design: Tesseract is a system program (not pip-installable on every platform), so QC never requires it.

    QC6_IMAGE_OCR        auto (default): used when the tesseract program is found; off: never
    QC6_TESSERACT        path to the tesseract program (default: found on PATH)
    QC6_IMAGE_OCR_MAX    pictures read per check, at most (default 2,000); more: "not read (cap)"

Only candidate pictures are read: decoded, at least 64 px on each side, and mostly one colour (a "no image" or
"coming soon" picture is a plain background with a few words or an icon). Photos are not sent to OCR.

The result is a fact of the image, never a verdict on its own:

    {"state": "READ", "text": "image coming soon", "phrase": "coming soon"}   a placeholder phrase was read
    {"state": "READ", "text": "summer sale"}                                  text, but no placeholder phrase
    {"state": "NO_TEXT"}                 nothing readable
    {"state": "NOT_INSTALLED"}           Tesseract isn't installed: not read (never "no text")
    {"state": "CAP"}                     over QC6_IMAGE_OCR_MAX in this check: not read
    {"state": "FAILED", "error": "..."}  Tesseract failed or timed out: not read

Safety: Tesseract reads a PNG that QC made itself from already-decoded pixels (at most OCR_SIDE px), through
stdin, with a time limit; nothing from the site reaches its command line. Its text is kept short and is data only.
"""
from __future__ import annotations

import io
import contextvars
import os
import re
import shutil
import subprocess
import threading
from typing import Any, Dict, Optional

OCR_SIDE = 1024                  # pictures are read at most this size (enough for text a visitor can read)
TIMEOUT_S = 10.0
TEXT_LIMIT = 200
MIN_SIDE = 64
DOMINANT_SHARE = 0.55            # at least this share of pixels in one coarse colour: a plain picture
# the phrases a default picture shows. Matched on the read text, lower case, spaces normalised
PHRASES = ("no image available", "image not available", "image unavailable", "no image", "no photo",
           "photo not available", "no picture", "picture not available", "image coming soon", "photo coming soon",
           "coming soon", "no preview", "preview not available", "placeholder", "default image", "image not found")
_PHRASE_RE = re.compile(r"\b(" + "|".join(re.escape(p).replace(r"\ ", r"\s+") for p in PHRASES) + r")\b")

_lock = threading.Lock()
_used = 0                        # readings outside any check's budget (tests, scripts)
# each check's own count (new_budget): copied into the tasks and to_thread workers the check starts, so checks of
# different sites running in one worker never share or reset each other's count
_budget: contextvars.ContextVar = contextvars.ContextVar("qc6_image_ocr_budget", default=None)
_found: Optional[str] = None
_looked = False


def mode() -> str:
    v = os.environ.get("QC6_IMAGE_OCR", "auto").strip().lower()
    return "off" if v in ("0", "off", "false", "no") else "auto"


def _cap() -> int:
    try:
        return max(0, int(os.environ.get("QC6_IMAGE_OCR_MAX", "") or 2000))
    except ValueError:
        return 2000


def program() -> Optional[str]:
    """The tesseract program, or None when it isn't installed (looked up once per process)."""
    global _found, _looked
    with _lock:
        if not _looked:
            p = os.environ.get("QC6_TESSERACT", "").strip()
            _found = (p if p and os.path.isfile(p) else None) or shutil.which("tesseract")
            _looked = True
        return _found


def status() -> Dict[str, Any]:
    """For the Image QC screen: whether pictures' text is read, and why not."""
    if mode() == "off":
        return {"available": False, "reason": "turned off (QC6_IMAGE_OCR=off)"}
    if program() is None:
        return {"available": False, "reason": "Tesseract isn't installed on the server: text inside pictures is not read"}
    return {"available": True, "reason": None}


def new_budget() -> None:
    """Start a fresh QC6_IMAGE_OCR_MAX count for the current check (call before its crawl starts)."""
    _budget.set({"used": 0})


def reset() -> None:
    """Forget the program lookup and the count (tests; a new check run)."""
    global _used, _found, _looked
    with _lock:
        _used, _found, _looked = 0, None, False


def plain(rgb) -> bool:
    """A candidate for OCR: mostly one colour (quantised to 8 levels per channel)."""
    small = rgb if rgb.size == (64, 64) and rgb.mode == "RGB" else rgb.convert("RGB").resize((64, 64))
    q = small.point(lambda v: v >> 5)
    colors = q.getcolors(64 * 64) or []
    top = max((n for n, _c in colors), default=0)
    return top >= DOMINANT_SHARE * 64 * 64


def phrase(text: str) -> Optional[str]:
    m = _PHRASE_RE.search(" ".join((text or "").lower().split()))
    return " ".join(m.group(1).split()) if m else None


def _run(png: bytes) -> str:
    """Tesseract on one PNG through stdin; its text on stdout. Raises on failure or timeout. One OpenMP thread: with
    Tesseract's default (a thread per core) several readings beside a running crawl oversubscribe the CPU, and one
    reading was measured at up to 9.5 s instead of 0.1 s (docs: Image QC section 12)."""
    prog = program()
    r = subprocess.run([prog, "stdin", "stdout", "--psm", "11", "-l", "eng"], input=png, capture_output=True,
                       timeout=TIMEOUT_S, check=False, env={**os.environ, "OMP_THREAD_LIMIT": "1"})
    if r.returncode != 0:
        raise RuntimeError((r.stderr or b"").decode("utf-8", "replace").strip().splitlines()[-1:][0][:160]
                           if r.stderr else f"exit {r.returncode}")
    return r.stdout.decode("utf-8", "replace")


def read(image) -> Optional[Dict[str, Any]]:
    """The OCR fact for one decoded PIL image (any mode), or None when the picture is not a candidate or OCR is
    off. Called from image_inspect.inspect, in its worker thread, before the analysis thumbnail is made."""
    global _used
    if mode() == "off" or min(image.size) < MIN_SIDE:
        return None
    try:                                                # the plain test on a small copy: a photo costs ~0.5 ms here
        from PIL import Image
        src = image if image.mode in ("RGB", "L") else image.convert("RGB")
        small = src.resize((64, 64), Image.BILINEAR, reducing_gap=2.0).convert("RGB")
    except Exception:                                   # noqa: BLE001 - an image that can't be converted isn't read
        return None
    if not plain(small):
        return None
    rgb = src.convert("RGB")
    if program() is None:
        return {"state": "NOT_INSTALLED"}
    b = _budget.get()
    with _lock:
        if (b["used"] if b is not None else _used) >= _cap():
            return {"state": "CAP"}
        if b is not None:
            b["used"] += 1
        else:
            _used += 1
    grey = rgb.convert("L")
    grey.thumbnail((OCR_SIDE, OCR_SIDE))
    if min(grey.size) < 300:                           # small pictures are read enlarged: Tesseract wants ~30 px letters
        k = 300 / min(grey.size)
        grey = grey.resize((max(1, int(grey.width * k)), max(1, int(grey.height * k))))
    buf = io.BytesIO()
    grey.save(buf, "PNG")
    try:
        text = " ".join(_run(buf.getvalue()).split())
    except subprocess.TimeoutExpired:
        return {"state": "FAILED", "error": "timed out"}
    except Exception as e:                              # noqa: BLE001 - OCR failing never fails the image check
        return {"state": "FAILED", "error": f"{type(e).__name__}: {str(e)[:120]}"}
    if not re.search(r"[A-Za-z]{2}", text):
        return {"state": "NO_TEXT"}
    out: Dict[str, Any] = {"state": "READ", "text": text[:TEXT_LIMIT]}
    p = phrase(text)
    if p:
        out["phrase"] = p
    return out
