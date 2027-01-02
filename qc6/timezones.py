"""The time zone QC uses when a site or a schedule has none of its own: QC6_TIMEZONE, default Asia/Kolkata.

One place for it. A site's own `timezone` setting (Sites > settings) and a schedule's own time zone still win; this
is only what they start from and what is used when they are missing or no longer valid.
"""
import logging
import os
from typing import Any, Mapping, Optional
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
