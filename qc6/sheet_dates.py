"""Dates in Excel reports (Phase 3.1, D4): one rule for every workbook.

A date or time is written as a real Excel date cell (so it sorts and filters as a date), in the report's time zone
(qc6.timezones: the site's, UTC where none was set), shown with one format: `23 Dec 2026 14:48 Asia/Kolkata`. Excel
cells have no time zone, so the value is converted to that zone and the format names it. Before this, workbooks wrote dates as text in four different styles (ISO with microseconds, `+00:00`, `2026-12-22
15:59`, `22 Dec 2026 15:59`), and the full audit workbook alone had 51,201 of them.

CSV files are not changed: they keep their text dates.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from qc6 import timezones

# Excel number format: day, short month name, year, 24-hour time, and the literal text UTC. Works in every Excel
# version and in LibreOffice; the month name follows the reader's Excel language.
DATE_FORMAT = 'dd mmm yyyy hh:mm "UTC"'


def date_format() -> str:
    """The format for the report's zone: 'dd mmm yyyy hh:mm "Asia/Kolkata"' (DATE_FORMAT where that is UTC)."""
    return f'dd mmm yyyy hh:mm "{timezones.label()}"'


def to_excel(v: Any) -> Optional[datetime]:
    """A datetime, or an ISO 8601 text date ('2026-12-22T15:59:28.007696Z', '...+00:00', '2026-12-22 15:59'), as a naive
    datetime in the report's zone for an Excel date cell; None for anything else (the caller writes it unchanged). A
    naive datetime or text is taken as UTC, as everything QC stores is."""
    if isinstance(v, datetime):
        dt = v
    elif isinstance(v, str) and 16 <= len(v) <= 40 and v[:4].isdigit() and v[4:5] == "-" and v[7:8] == "-" and v[10:11] in ("T", " "):
        try:
            dt = datetime.fromisoformat(v[:-1] + "+00:00" if v.endswith("Z") else v)
        except ValueError:
            return None
    else:
        return None
    return timezones.local(dt).replace(tzinfo=None)
