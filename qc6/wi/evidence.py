"""Website Intelligence evidence (WI-8): screenshots of the browser sample pages, on a computer screen and on a phone.

Kept only when the site asks for them (settings.wi_screenshots), at most MAX_BYTES per check (D5: 500 MB). Once a
check reaches the limit, its later pages keep no screenshot and say why ("screenshot_skipped"); nothing is dropped
silently and no screenshot is ever reported as kept when it was not. Files live in the objects folder as
wi-<check>-<page>-<1 computer | 2 phone>.jpg, are served by /api/v2/objects like the visit screenshots, and are
removed with their check, site or workspace data (qc6.deletion).
"""
from __future__ import annotations

import asyncio
import os
import re
from typing import Any, Dict, Iterable, List, Optional

from qc6.settings import settings

MAX_BYTES = 500 * 1024 * 1024
QUALITY = 60
SHOT_MS = 10_000
DEVICE_CODE = {"desktop": 1, "mobile": 2}
NAME = re.compile(r"wi-([0-9]+)-([0-9]+)-([12])\.jpg")


def name(run_id: int, page_id: int, device: str) -> str:
    return f"wi-{int(run_id)}-{int(page_id)}-{DEVICE_CODE[device]}.jpg"


def of_runs(run_ids: Iterable[int]) -> List[str]:
    """The WI screenshot files of these checks that are in the objects folder."""
    want = {str(int(r)) for r in run_ids}
    try:
        names = os.listdir(settings.objects_dir)
    except OSError:
        return []
    out = []
    for n in names:
        m = NAME.fullmatch(n)
        if m and m.group(1) in want:
            out.append(n)
    return sorted(out)


def _size(n: str) -> int:
    try:
        return os.path.getsize(os.path.join(settings.objects_dir, n))
    except OSError:
        return 0


class Budget:
    """The screenshots of one check and the bytes they take, counting files kept before a pause or restart."""

    def __init__(self, run_id: int, cap: Optional[int] = None):
        self.run_id, self.cap = int(run_id), MAX_BYTES if cap is None else int(cap)
        self.used = sum(_size(n) for n in of_runs([self.run_id]))
        self.kept = self.skipped = self.failed = 0

    def reason(self) -> str:
        return f"Evidence limit for this check reached ({self.cap // (1024 * 1024):,} MB): no screenshot kept"

    async def take(self, page, page_id: int, device: str) -> Dict[str, Any]:
        """Screenshot of what the page shows now (the screen, not the whole page): {"screenshot": file} when kept,
        else {"screenshot_skipped": why}."""
        n = name(self.run_id, page_id, device)
        if self.used >= self.cap:
            self.skipped += 1
            return {"screenshot_skipped": self.reason()}
        try:
            data = await page.screenshot(type="jpeg", quality=QUALITY, full_page=False, timeout=SHOT_MS)
        except Exception as e:                           # noqa: BLE001  a page that can't be drawn keeps its reason
            self.failed += 1
            return {"screenshot_skipped": f"Screenshot failed: {str(e).splitlines()[0][:120]}"}
        old = _size(n)                                   # the same page again after a pause: replaces its file
        if self.used - old + len(data) > self.cap:
            self.skipped += 1
            return {"screenshot_skipped": self.reason()}
        self.used += len(data) - old
        await asyncio.to_thread(_write, n, data)
        self.kept += 1
        return {"screenshot": n}


def _write(n: str, data: bytes) -> None:
    os.makedirs(settings.objects_dir, exist_ok=True)
    path = os.path.join(settings.objects_dir, n)
    tmp = path + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
