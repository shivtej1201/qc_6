"""What the first bytes of an image response really are (no decoding library, no full download).

The image audit reads at most the first IMAGE_SNIFF_BYTES of a 2xx image response (the same 64 KB it used to drain
and throw away) and asks this module what they are:

    sniff(head) -> {"kind": "image", "format": "JPEG", "width": 900, "height": 506}
                   {"kind": "html"}      an HTML page (error page, login wall, soft 404) served as the image
                   {"kind": "empty"}     no bytes at all
                   {"kind": "unknown"}   bytes that match no image format we know

Width and height are read from the format's header (PNG IHDR, GIF screen, WebP VP8/VP8L/VP8X, JPEG SOFn, BMP); they
are None when the header isn't in the first bytes (a JPEG with a very large EXIF block) - that is not a defect.
"""
from __future__ import annotations

import struct
from typing import Any, Dict, Optional, Tuple

IMAGE_SNIFF_BYTES = 64 * 1024

# Content-Type subtypes whose formats sniff() recognises: when the server says one of these but the bytes are none of
# the image formats below (and not empty), the body is not that image. Other image/* types (JPEG XL, ...) are left alone.
SNIFFABLE_TYPES = frozenset({"image/jpeg", "image/jpg", "image/pjpeg", "image/png", "image/gif", "image/webp",
                             "image/bmp", "image/x-ms-bmp", "image/avif", "image/heic", "image/heif", "image/svg+xml",
                             "image/x-icon", "image/vnd.microsoft.icon", "image/tiff"})

_HTML_STARTS = (b"<!doctype html", b"<html", b"<head", b"<body", b"<title", b"<meta", b"<script", b"<div", b"<p>",
                b"<center", b"<h1")


def _jpeg_size(b: bytes) -> Tuple[Optional[int], Optional[int]]:
    i, n = 2, len(b)
    while i + 9 < n:
        if b[i] != 0xFF:
            i += 1
            continue
        marker = b[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:      # SOI, TEM, RSTn: no length
            i += 2
            continue
        if marker == 0xFF:                                         # fill byte
            i += 1
            continue
        seg = struct.unpack(">H", b[i + 2:i + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", b[i + 5:i + 9])
            return w, h
        if seg < 2:
            break
        i += 2 + seg
    return None, None


def _webp_size(b: bytes) -> Tuple[Optional[int], Optional[int]]:
    chunk = b[12:16]
    try:
        if chunk == b"VP8 " and b[23:26] == b"\x9d\x01\x2a":
            w, h = struct.unpack("<HH", b[26:30])
            return w & 0x3FFF, h & 0x3FFF
        if chunk == b"VP8L" and b[20] == 0x2F:
            v = int.from_bytes(b[21:25], "little")
            return (v & 0x3FFF) + 1, ((v >> 14) & 0x3FFF) + 1
        if chunk == b"VP8X":
            return int.from_bytes(b[24:27], "little") + 1, int.from_bytes(b[27:30], "little") + 1
    except (IndexError, struct.error):
        pass
    return None, None


def _image(fmt: str, w: Optional[int] = None, h: Optional[int] = None) -> Dict[str, Any]:
    if w is not None and h is not None and (w <= 0 or h <= 0):
        w = h = None
    return {"kind": "image", "format": fmt, "width": w, "height": h}


def sniff(head: Optional[bytes]) -> Dict[str, Any]:
    b = head or b""
    if not b:
        return {"kind": "empty"}
    try:
        if b[:3] == b"\xff\xd8\xff":
            return _image("JPEG", *_jpeg_size(b))
        if b[:8] == b"\x89PNG\r\n\x1a\n":
            return _image("PNG", *(struct.unpack(">II", b[16:24]) if len(b) >= 24 and b[12:16] == b"IHDR" else (None, None)))
        if b[:6] in (b"GIF87a", b"GIF89a"):
            return _image("GIF", *(struct.unpack("<HH", b[6:10]) if len(b) >= 10 else (None, None)))
        if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
            return _image("WEBP", *_webp_size(b))
        if b[4:8] == b"ftyp" and b[8:12] in (b"avif", b"avis", b"heic", b"heix", b"hevc", b"heif", b"mif1", b"msf1"):
            return _image("AVIF" if b[8:12] in (b"avif", b"avis") else "HEIF")
        if b[:2] == b"BM" and len(b) >= 26:
            w, h = struct.unpack("<ii", b[18:26])
            return _image("BMP", abs(w), abs(h))
        if b[:4] in (b"\x00\x00\x01\x00", b"\x00\x00\x02\x00"):
            return _image("ICO")
        if b[:4] in (b"II*\x00", b"MM\x00*"):
            return _image("TIFF")
    except struct.error:
        pass
    text = b[:2048].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if text.startswith(b"<svg") or (text.startswith(b"<?xml") and b"<svg" in b[:4096].lower()):
        return _image("SVG")
    if text.startswith(_HTML_STARTS) or (text.startswith(b"<?xml") and b"<html" in text):
        return {"kind": "html"}
    return {"kind": "unknown"}


def describe(s: Dict[str, Any]) -> str:
    """'JPEG 900x506' / 'JPEG' / '' for the record's remark."""
    if s.get("kind") != "image":
        return ""
    if s.get("width") and s.get("height"):
        return f"{s['format']} {s['width']}x{s['height']}"
    return str(s.get("format") or "")
