"""WP-3: one rule for "is this the same site?", used by every path that creates a site.

A site is (workspace, host). `www.example.com` and `example.com` are the same site; case and the port don't make a
different site (the port stays in the site's address, `base_url`). Before WP-3 only New check applied the www rule
(`jobs.site_for_host`); `POST /api/v2/sites` relied on the exact-host UNIQUE index, so `example.com` beside
`www.example.com` became a second site. Both now go through `find_site` here.

No schema change: twin pairs created before WP-3 stay as they are, are listed by `duplicates` for an owner to decide,
and are never merged automatically (decision W3-3)."""
from __future__ import annotations

import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

LOCK_NS = 0x5137      # advisory-lock namespace: one site creation at a time per workspace


class AddressError(ValueError):
    pass


def bare(host: str) -> str:
    """The host without `www.` and without a trailing dot, lower case: the identity part of a site."""
    h = (host or "").strip().lower().rstrip(".")
    return h[4:] if h.startswith("www.") else h


def same_site(a: str, b: str) -> bool:
    return bool(a) and bare(a) == bare(b)


def normalise_address(address: str, *, allow_dotless: bool = True) -> Tuple[str, str]:
    """(base_url, host) for an address a person typed: scheme http/https (https when none is given), a real host.
    base_url keeps the port; host is the lower-case host name without it. With allow_dotless=False only `localhost`
    may lack a dot (New check's rule). The port is read only to refuse one that isn't a number."""
    raw = (address or "").strip()
    if not raw:
        raise AddressError("Enter the site's address, for example https://www.example.com")
    u = urllib.parse.urlsplit(raw if "://" in raw else "https://" + raw)
    try:
        host = (u.hostname or "").lower().rstrip(".")
        u.port                                   # reading it raises ValueError on a malformed port
    except ValueError:
        raise AddressError("That address has a port QC can't read. Use a number, for example https://example.com:8443")
    if u.scheme not in ("http", "https") or not host:
        raise AddressError("Enter the site's address, for example https://www.example.com")
    if any(c.isspace() or not c.isprintable() for c in u.netloc):
        raise AddressError("That address has a space or another character a site's address can't have. "
                           "Check it, for example https://www.example.com")
    if not allow_dotless and "." not in host and host != "localhost":
        raise AddressError("Enter a full address starting with https://, for example https://www.example.com/sitemap.xml")
    return f"{u.scheme}://{u.netloc}", host          # base_url exactly as both create paths built it before WP-3


async def find_site(db, workspace_id: int, host: str) -> Optional[Dict[str, Any]]:
    """The workspace's site for this host (www. or not), or None. An exact host match wins over a www twin; between
    twins created before WP-3, the oldest."""
    b = bare(host)
    row = await db.fetchrow(
        f"SELECT * FROM sites WHERE workspace_id = $1 AND {_BARE_SQL} = $2 "
        f"ORDER BY (lower(primary_host) = $3) DESC, ({_HOST_SQL} = $4) DESC, id LIMIT 1",
        workspace_id, b, (host or "").lower(), (host or "").strip().lower().rstrip("."))
    return dict(row) if row else None


# SEC-1F (SEC-07): the stored host normalised exactly as bare() does it in Python (spaces, case, trailing dots, then
# www.), so a legacy row such as `example.com.` is the same site as `example.com`. Fixed SQL text, no user input in it.
_HOST_SQL = "rtrim(lower(btrim(primary_host)), '.')"
_BARE_SQL = f"(CASE WHEN {_HOST_SQL} LIKE 'www.%' THEN substr({_HOST_SQL}, 5) ELSE {_HOST_SQL} END)"


async def lock(conn, workspace_id: int) -> None:
    """Serialise site creation in a workspace for the rest of the transaction, so `x` and `www.x` created at the same
    moment can't both pass find_site."""
    await conn.execute("SELECT pg_advisory_xact_lock($1, $2)", LOCK_NS, int(workspace_id) & 0x7FFFFFFF)


async def duplicates(db, workspace_id: int) -> List[Dict[str, Any]]:
    """Groups of sites in the workspace that are one site by the rule above (created before WP-3). Read only."""
    rows = await db.fetch("SELECT id, name, primary_host, base_url, created_at FROM sites WHERE workspace_id = $1 ORDER BY id",
                          workspace_id)
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault(bare(r["primary_host"]), []).append(dict(r))
    return [{"host": k, "sites": v} for k, v in groups.items() if len(v) > 1]
