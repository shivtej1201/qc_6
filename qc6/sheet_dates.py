"""Dates in Excel reports (Phase 3.1, D4): one rule for every workbook.

A date or time is written as a real Excel date cell (so it sorts and filters as a date), in UTC, shown with one
format: `23 Dec 2026 09:18 UTC`. Excel cells have no time zone, so the value is converted to UTC and the format says
UTC. Before this, workbooks wrote dates as text in four different styles (ISO with microseconds, `+00:00`, `2026-12-22
15:59`, `22 Dec 2026 15:59`), and the full audit workbook alone had 51,201 of them.

CSV files are not changed: they keep their text dates.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

# Excel number format: day, short month name, year, 24-hour time, and the literal text UTC. Works in every Excel
# version and in LibreOffice; the month name follows the reader's Excel language.
DATE_FORMAT = 'dd mmm yyyy hh:mm "UTC"'


def to_excel(v: Any) -> Optional[datetime]:
    """A datetime, or an ISO 8601 text date ('2026-12-22T15:59:28.007696Z', '...+00:00', '2026-12-22 15:59'), as a naive
    UTC datetime for an Excel date cell; None for anything else (the caller writes it unchanged). A naive datetime is
    taken as UTC already, as everything QC stores is."""
    if isinstance(v, datetime):
        dt = v
    elif isinstance(v, str) and 16 <= len(v) <= 40 and v[:4].isdigit() and v[4:5] == "-" and v[7:8] == "-" and v[10:11] in ("T", " "):
        try:
            dt = datetime.fromisoformat(v[:-1] + "+00:00" if v.endswith("Z") else v)
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt
