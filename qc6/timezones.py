"""The time zone QC uses when a site or a schedule has none of its own: QC6_TIMEZONE, default Asia/Kolkata.

One place for it. A site's own `timezone` setting (Sites > settings) and a schedule's own time zone still win; this
is only what they start from and what is used when they are missing or no longer valid.

Reports show times in the site's time zone, named beside them ("22 Dec 2026, 21:45 IST"; Excel date cells in that
zone, with the zone's name in the cell format and the column titles). Whoever builds a report for a site says so
once (`with reporting(site):`, or `use_site(site)` in a web request); the date helpers read it from there. Where
nothing said so, reports stay in UTC, as before: a time and the zone named beside it always agree.
"""
import contextlib
import contextvars
import logging
import os
import re
from datetime import datetime, timezone
from typing import Any, Iterator, Mapping, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT = "Asia/Kolkata"
log = logging.getLogger("qc6.timezones")
_warned: set = set()


def valid(name: Any) -> bool:
    """A time zone name this computer knows (IANA, e.g. 'Europe/London', 'UTC')."""
    if not isinstance(name, str) or not name.strip() or len(name) > 64:
        return False
    try:
        ZoneInfo(name.strip())
        return True
    except (ZoneInfoNotFoundError, ValueError):
        return False


def install_default() -> str:
    """QC6_TIMEZONE when it names a known time zone, else Asia/Kolkata (an unknown name is logged once, not fatal:
    schedules keep running)."""
    name = (os.environ.get("QC6_TIMEZONE") or "").strip()
    if not name:
        return DEFAULT
    if valid(name):
        return name
    if name not in _warned:
        _warned.add(name)
        log.warning("QC6_TIMEZONE=%r isn't a time zone this computer knows; using %s. Use a name like "
                    "Europe/London or UTC.", name[:64], DEFAULT)
    return DEFAULT


def of_site(site: Optional[Mapping[str, Any]]) -> str:
    """A site's time zone: its own setting if that is a known zone, else the install default."""
    settings = (site or {}).get("settings") if isinstance(site, Mapping) else None
    own = (settings or {}).get("timezone") if isinstance(settings, Mapping) else None
    return own.strip() if valid(own) else install_default()


def pick(name: Any) -> str:
    """`name` if it is a known zone, else the install default."""
    return name.strip() if valid(name) else install_default()


# ------------------------------------------------------------------ the zone reports are written in
_report: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("qc6_report_zone", default=None)


def report_zone() -> str:
    """The time zone report times are written in: the site's, once set; UTC otherwise."""
    return _report.get() or "UTC"


def use(zone: Optional[str]) -> contextvars.Token:
    """Write report times in `zone` from here on (this task, and threads and child processes started for it)."""
    return _report.set(pick(zone) if zone else None)


def use_site(site: Optional[Mapping[str, Any]]) -> contextvars.Token:
    return use(of_site(site))


@contextlib.contextmanager
def reporting(site_or_zone: Any) -> Iterator[str]:
    """`with reporting(site):` - report times inside are in the site's zone (or the zone name given)."""
    zone = site_or_zone if isinstance(site_or_zone, str) else of_site(site_or_zone)
    token = use(zone)
    try:
        yield report_zone()
    finally:
        _report.reset(token)


def local(v: datetime, zone: Optional[str] = None) -> datetime:
    """An aware datetime in the report zone; a naive one is taken as UTC, as everything QC stores is."""
    v = v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    return v.astimezone(ZoneInfo(zone or report_zone()))


def abbr(v: datetime) -> str:
    """The zone's short name at that moment (IST, BST, CET, UTC), or its offset where it has none (UTC+04:00)."""
    name = v.tzname() or ""
    if re.fullmatch(r"[A-Z]{2,5}", name):
        return name
    off = v.utcoffset()
    if off is None:
        return "UTC"
    mins = int(off.total_seconds() // 60)
    sign = "+" if mins >= 0 else "-"
    return f"UTC{sign}{abs(mins) // 60:02d}:{abs(mins) % 60:02d}"


def stamp(v: datetime, fmt: str = "%d %b %Y %H:%M") -> str:
    """'22 Dec 2026 21:45 IST': `v` in the report zone, formatted, with the zone's short name."""
    t = local(v)
    return f"{t.strftime(fmt)} {abbr(t)}"


def now_stamp(fmt: str = "%d %b %Y %H:%M") -> str:
    return stamp(datetime.now(timezone.utc), fmt)


def label() -> str:
    """The report zone's name for column titles and Excel cell formats: 'UTC', 'Asia/Kolkata'."""
    return report_zone()
