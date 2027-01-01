"""What an image looks like once decoded: the pixel-level facts visual image QC needs (Image QC PR 1).

The crawler's existing GET of an image reads the body up to IMAGE_INSPECT_BYTES. No extra request is made, and the
site's rate limits apply as before. inspect() then decodes it, safely and bounded, and keeps only small facts; the
bytes are dropped by the caller.

    inspect(data, complete, declared_length) -> {"state": "OK", "sha256": ..., "dhash": "9f3c...", "format": "JPEG",
        "width": 1200, "height": 800, "frames": 1, "has_alpha": False, "transparent_share": 0.0,
        "flat": False, "sharpness": 412.7, "exif_orientation": 1, "file_bytes": 183204,
        "ocr": {"state": "READ", "text": "image coming soon", "phrase": "coming soon"}}   # ocr: plain pictures only,
                                                                                       # when Tesseract is installed

States (never a guess: anything not decoded is "not visually checked", not "correct"):
    OK              decoded
    DECODE_FAILED   the file starts as an image but its pixels can't be decoded (truncated, corrupt)
    TOO_LARGE       over IMAGE_INSPECT_BYTES: not downloaded further, not decoded
    TOO_MANY_PIXELS over MAX_PIXELS (decompression-bomb guard): the header is read, the pixels are not
    SVG             vector image: fingerprinted, never rasterised (no script or external reference is ever run)
    UNSUPPORTED     a format outside DECODE_FORMATS (TIFF, HEIF, ...), or one this Pillow build can't decode
    NOT_IMAGE       the bytes are not an image (the crawler's own rules already report it)

Safety: only the web formats in DECODE_FORMATS are decoded. The pixel count is checked from the header before any
decode. JPEGs are decoded at reduced scale (Image.draft), images over LARGE_PIXELS one at a time, everything is
analysed at <= ANALYSIS_SIDE px, and at most DECODE_CONCURRENCY decodes run at once (inspect_async). Pillow's own
decompression-bomb error is caught like any other decode failure. Worst-case decode memory: one large image (40 MP x
4 bytes, ~160 MB) plus one under LARGE_PIXELS (~40 MB).
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import os
import threading
import warnings
from typing import Any, Dict, Optional

from qcv5.audit.image_sniff import sniff


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, "") or default))
    except ValueError:
        return default


IMAGE_INSPECT_BYTES = _env_int("QC6_IMAGE_INSPECT_MAX_BYTES", 5 * 1024 * 1024)      # owner decision: 5 MB per image
MAX_PIXELS = _env_int("QC6_IMAGE_INSPECT_MAX_PIXELS", 40_000_000)                  # owner decision: 40 megapixels
DECODE_CONCURRENCY = _env_int("QC6_IMAGE_DECODE_CONCURRENCY", 2)
READ_SLOTS = _env_int("QC6_IMAGE_INSPECT_READS", 16)          # full-body reads in flight: at most 16 x 5 MB buffered
ENABLED = os.environ.get("QC6_IMAGE_INSPECT", "1").strip().lower() not in ("0", "false", "no", "off")
LARGE_PIXELS = 10_000_000          # decoded one at a time above this (a 40 MP PNG decodes to ~160 MB)
# the web image formats decoded. Others (TIFF, PSD, EPS, ...) are rare on pages and add decoder attack surface:
# reported as not visually checked (UNSUPPORTED)
DECODE_FORMATS = ("JPEG", "PNG", "GIF", "WEBP", "AVIF", "BMP", "ICO")
ANALYSIS_SIDE = 256                 # analysis size: enough for transparency, flatness, sharpness and a 64-bit dHash
TRANSPARENT_ALPHA = 16              # alpha below this counts as a transparent pixel
FLAT_STDDEV = 2.0                   # grey-level standard deviation at or below this: one flat colour

_SEMS: Dict[str, Any] = {}
_LOCK = threading.Lock()
_LARGE = threading.Lock()           # one large decode at a time, across every thread


def _dhash(grey) -> str:
    """64-bit difference hash (9x8 grey thumbnail, each pixel against its right neighbour), as 16 hex digits.
    Identical or near-identical pictures at different addresses, sizes or compression give the same or a close hash."""
    from PIL import Image
    px = grey.resize((9, 8), Image.Resampling.LANCZOS).tobytes()       # mode L: one byte per pixel, row by row
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (1 if px[row * 9 + col] > px[row * 9 + col + 1] else 0)
    return f"{bits:016x}"


def _sharpness(grey) -> float:
    """Variance of the Laplacian of the grey analysis image: low values mean few edges (blurred or flat)."""
    import numpy as np
    a = np.asarray(grey, dtype=np.float32)
    if a.shape[0] < 3 or a.shape[1] < 3:
        return 0.0
    lap = (a[:-2, 1:-1] + a[2:, 1:-1] + a[1:-1, :-2] + a[1:-1, 2:] - 4.0 * a[1:-1, 1:-1])
    return round(float(lap.var()), 2)


def inspect(data: Optional[bytes], complete: bool = True, declared_length: Optional[int] = None) -> Dict[str, Any]:
    """Facts about one image body. `complete` is False when the body was cut at IMAGE_INSPECT_BYTES."""
    body = data or b""
    out: Dict[str, Any] = {"file_bytes": len(body) if complete else (declared_length or None)}
    s = sniff(body[:65536])
    if s.get("kind") != "image":
        return {**out, "state": "NOT_IMAGE"}
    out["format"] = s.get("format")
    if s.get("width") and s.get("height"):
        out["width"], out["height"] = s["width"], s["height"]
    if not complete:
        return {**out, "state": "TOO_LARGE"}
    out["sha256"] = hashlib.sha256(body).hexdigest()
    if s.get("format") == "SVG":
        return {**out, "state": "SVG"}
    from PIL import Image, ImageOps, UnidentifiedImageError
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            im = Image.open(io.BytesIO(body), formats=DECODE_FORMATS)
            w, h = im.size
            out["width"], out["height"] = w, h
            out["format"] = im.format or out.get("format")
            if w * h > MAX_PIXELS:
                return {**out, "state": "TOO_MANY_PIXELS"}
            out["frames"] = int(getattr(im, "n_frames", 1) or 1)
            try:
                o = im.getexif().get(0x0112)
                if o is not None:
                    out["exif_orientation"] = int(o)
            except Exception:                                   # noqa: BLE001 - a broken EXIF block is not a decode failure
                out["exif_orientation"] = -1
            if im.format == "PNG":
                # chunk checksums: a corrupt PNG can otherwise decode "successfully" into wrong pixels (~0.1 ms)
                Image.open(io.BytesIO(body), formats=("PNG",)).verify()
            if im.format == "JPEG":
                im.draft("RGB", (ANALYSIS_SIDE * 2, ANALYSIS_SIDE * 2))   # decode at 1/2 .. 1/8 scale: far less memory
            if im.width * im.height > LARGE_PIXELS:
                with _LARGE:
                    im.load()
                    im.thumbnail((ANALYSIS_SIDE, ANALYSIS_SIDE))     # drop the full-size pixels before releasing
            else:
                im.load()
    except UnidentifiedImageError:
        return {**out, "state": "UNSUPPORTED"}
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        return {**out, "state": "TOO_MANY_PIXELS"}
    except Exception as e:                                      # noqa: BLE001 - truncated / corrupt pixels
        return {**out, "state": "DECODE_FAILED", "error": f"{type(e).__name__}: {str(e)[:160]}"}
    try:
        from qcv5.audit import image_ocr                    # optional: text inside plain pictures (Tesseract, PR 5)
        ocr = image_ocr.read(im)
        if ocr:
            out["ocr"] = ocr
    except Exception:                                       # noqa: BLE001 - OCR never fails the image check
        pass
    try:
        im.thumbnail((ANALYSIS_SIDE, ANALYSIS_SIDE))
        has_alpha = im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info)
        out["has_alpha"] = bool(has_alpha)
        rgba = im.convert("RGBA")
        if out.get("exif_orientation", 1) not in (1, -1):
            rgba = ImageOps.exif_transpose(rgba)                # analyse the picture as it is shown (upright)
        alpha = rgba.getchannel("A")
        n = alpha.width * alpha.height or 1
        hist = alpha.histogram()
        out["transparent_share"] = round(sum(hist[:TRANSPARENT_ALPHA]) / n, 4)
        grey = rgba.convert("L")
        from PIL import ImageStat
        opaque_mask = alpha.point(lambda a: 255 if a >= TRANSPARENT_ALPHA else 0)
        st = ImageStat.Stat(grey, mask=opaque_mask) if out["transparent_share"] < 1.0 else None
        out["flat"] = bool(st is not None and st.stddev[0] <= FLAT_STDDEV)
        out["sharpness"] = _sharpness(grey)
        out["dhash"] = _dhash(grey)
    except Exception as e:                                      # noqa: BLE001
        return {**out, "state": "DECODE_FAILED", "error": f"{type(e).__name__}: {str(e)[:160]}"}
    finally:
        im.close()
    return {**out, "state": "OK"}


def _sem(name: str, size: int) -> asyncio.Semaphore:
    """One semaphore per event loop (a check's crawl runs in its own loop; tests start many)."""
    loop = asyncio.get_running_loop()
    with _LOCK:
        got = _SEMS.get(name)
        if got is None or got[0] is not loop:
            got = _SEMS[name] = (loop, asyncio.Semaphore(size))
        return got[1]


def read_slot() -> asyncio.Semaphore:
    """Held while the crawler reads an image body past its first 64 KB: bounds the bytes buffered at once."""
    return _sem("read", READ_SLOTS)


async def inspect_async(data: Optional[bytes], complete: bool = True, declared_length: Optional[int] = None) -> Dict[str, Any]:
    """inspect() in a worker thread, at most DECODE_CONCURRENCY at a time, so decoding never blocks the crawl's event
    loop and never holds more than a couple of decoded images in memory."""
    async with _sem("decode", DECODE_CONCURRENCY):
        return await asyncio.to_thread(inspect, data, complete, declared_length)
