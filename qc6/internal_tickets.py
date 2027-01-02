"""Internal tickets, one per ISSUE TYPE: all redirecting links are one ticket, all broken links another, each kind of
page problem another. Every affected URL goes in the ticket's attachment (an Excel sheet), not in a ticket of its own.

A ticket is the group of the site's fixes with the same issue key:
  address issues (broken / redirecting links, broken images, near-duplicates...): key = the rule
  page checks that share one rule (soft 404, structured data missing...):       key = rule + the check's code
Its number (QC-0001...) is stable per site and issue, kept in issue_tickets with what the Ops team's tool called it.
The text comes from the site's ticket template; {placeholders} are listed in PLACEHOLDERS.
"""
from __future__ import annotations

import os
import re
import tempfile
from typing import Any, Dict, List, Optional

from qc6.domain.rules import RULES
from datetime import datetime
from qc6 import timezones

PRIORITY = {"critical": "P1 - Critical", "high": "P2 - High", "medium": "P3 - Medium", "low": "P4 - Low"}
SEV_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}
LISTED = 20                  # addresses / pages written into the ticket text; the attachment has all of them
OPEN = "f.status NOT IN ('verified','wont_fix','superseded')"
# One finding of a fix: the oldest (lowest id), so two reads of the same data agree. "+ 0" keeps Postgres on the
# findings_fix (fix_id, run_id) index; a bare "ORDER BY fd.id LIMIT 1" makes it walk the primary key instead
# (measured at 10K: 8.5 ms per fix instead of 0.2 ms).
FIRST_FINDING = "ORDER BY fd.id + 0 LIMIT 1"

# one name per issue type, as people would write it on a ticket
GROUP_NAMES = {
    "BROKEN_LINK": "Broken links (4xx / 5xx / no answer)", "REDIRECTED_LINK": "Links that redirect (3xx)",
    "BROKEN_IMAGE": "Broken images", "LINK_CHECK": "Links with problems", "NEAR_DUPLICATE": "Near-duplicate pages",
    "PAGE_NOT_FOUND": "Sitemap pages that return an error", "PAGE_SERVER_ERROR": "Sitemap pages with server errors",
    "TITLE_DUPLICATE": "Pages with duplicate titles", "NOINDEX_IN_SITEMAP": "Noindex pages listed in the sitemap",
    "CANONICAL_ELSEWHERE": "Pages whose canonical points elsewhere", "JOURNEY_FAILED": "User journeys that fail",
    "ACCESS_CHALLENGED": "Hosts that block QC as a bot", "H1_MISSING": "Pages without a main heading (H1)",
    "TITLE_MISSING": "Pages without a title", "DESCRIPTION_MISSING": "Pages without a meta description",
    "SLOW_SERVER": "Slow server responses", "MIXED_CONTENT": "Insecure (http) content on https pages",
    # Phase 2: V5 checks with their own rule
    "LINK_ACCESS_DENIED": "Links to addresses that refuse access (401 / 403)",
    "LINK_NOT_VERIFIED": "Links QC could not verify (rate-limited, firewall, network)",
    "LINK_BLOCKED_BY_ROBOTS": "Links to addresses blocked by robots.txt", "LINK_TO_PRIVATE_ADDRESS": "Links to private network addresses",
    "LINK_REDIRECT_UNRESOLVED": "Links whose redirects can't be followed", "LINK_MALFORMED": "Malformed links",
    "LINK_INSECURE_HTTP": "Links to insecure http addresses", "SIGNAL_URL_INSECURE_HTTP": "Canonical / hreflang on http addresses",
    "PAGE_CLIENT_ERROR": "Pages that answer with a client error", "PAGE_UNREACHABLE": "Pages that could not be loaded",
    "SOFT_404": "Pages that look like 'not found' but answer 200", "NOT_IN_SITEMAP": "Linked pages missing from the sitemap",
    "ORPHAN_PAGE": "Pages with no internal links to them",
}
# what to do, written for the whole group (the per-URL rule text names one address)
GROUP_FIX = {
    "BROKEN_LINK": "For each address in the attachment: restore the page, or update / remove the link on the pages listed. "
                   "If the target moved, redirect it to its new address.",
    "REDIRECTED_LINK": "For each address in the attachment: change the links on the pages listed to point straight at the "
                       "final address (column 'Goes to'), so no redirect is needed.",
    "BROKEN_IMAGE": "For each image in the attachment: restore it at its address, or correct the image address on the pages listed.",
    "LINK_CHECK": "Fix each link in the attachment as its 'Detail' column says.",
    **{r: "For each address in the attachment: " + t for r, t in {
        "LINK_ACCESS_DENIED": "link to a public page instead, or remove the link on the pages listed.",
        "LINK_NOT_VERIFIED": "open it yourself; if it works, allow QC's checker, otherwise fix or remove the link.",
        "LINK_BLOCKED_BY_ROBOTS": "allow it in robots.txt if it should be found in search; otherwise nothing to do.",
        "LINK_TO_PRIVATE_ADDRESS": "replace the link with the public address, or remove it.",
        "LINK_REDIRECT_UNRESOLVED": "link straight to the final page and make the redirect a single step.",
        "LINK_MALFORMED": "correct the address in the page or template it comes from.",
        "LINK_INSECURE_HTTP": "change the link to its https version.",
        "SIGNAL_URL_INSECURE_HTTP": "point the canonical or hreflang tag at the https version.",
    }.items()},
    "NEAR_DUPLICATE": "For each group in the attachment: merge the pages, make their main text different, or point the copies' "
                      "canonical at the main page.",
}
ADDRESS_RULES = {"BROKEN_LINK", "REDIRECTED_LINK", "BROKEN_IMAGE", "LINK_CHECK", "JOURNEY_FAILED", "ACCESS_CHALLENGED",
                 "LINK_ACCESS_DENIED", "LINK_NOT_VERIFIED", "LINK_BLOCKED_BY_ROBOTS", "LINK_TO_PRIVATE_ADDRESS",
                 "LINK_REDIRECT_UNRESOLVED", "LINK_MALFORMED", "LINK_INSECURE_HTTP", "SIGNAL_URL_INSECURE_HTTP"}

DEFAULT_TITLE = "[{ticket_id}] {site}: {issue} - {affected}"
DEFAULT_BODY = """Ticket: {ticket_id}
Issue: {issue}
Priority: {priority}
Type: {type}
Website: {site}
Affected: {affected}
Template: {template_name}
Component: {component}
Page types: {page_types}
Status in QC: {status}
First found: {first_found} · Last seen: {last_seen} (QC check #{check})

DESCRIPTION
{issue}: {affected}.
{why}

AFFECTED ADDRESSES (first {listed} of {urls}; all of them are in the attachment)
{url_list}

STEPS TO REPRODUCE
1. Open {example_page}
2. {reproduce}
3. Repeat for the other addresses in the attachment.

EXPECTED
{expected}

ACTUAL
{issue}: {affected}.

HOW TO FIX
{fix}

HOW WE WILL CHECK
QC re-checks every page on the next check. The ticket closes by itself when none of the addresses fail.

ATTACHMENT
{attachment} - every address with its status, the number of pages it is on, example pages, and every page / address pair.

Raised from QC V6 ({link})"""

PLACEHOLDERS = {
    "ticket_id": "QC ticket number, e.g. QC-0003", "issue": "the issue type, e.g. Links that redirect (3xx)",
    "priority": "P1 to P4 from the worst severity in the group", "severity": "critical / high / medium / low",
    "type": "kind of problem (Links, Images, SEO, Speed...)", "site": "website",
    "affected": "e.g. '100 URLs on 10,000 pages'", "urls": "number of affected addresses", "pages": "number of affected pages",
    "listed": "how many addresses are written in the ticket", "url_list": "first addresses, one per line, with their status",
    "template_name": "the template the issue is on (or Site-wide)", "component": "the page component, e.g. Breadcrumb, Product schema",
    "page_types": "page types involved", "status": "Open / Raised / Closed", "example_page": "one affected page",
    "reproduce": "what to look at on that page", "expected": "what should happen", "why": "why it matters", "fix": "how to fix",
    "first_found": "date first found", "last_seen": "date last seen", "check": "latest QC check number",
    "attachment": "file name of the attachment", "link": "link to the ticket in QC", "raised_as": "the Ops ticket number, once raised",
}
_PH = re.compile(r"\{([a-z_]+)\}")
_ADDR = "^(https?://|/)"


def ticket_id(n: int) -> str:
    return f"QC-{n:04d}"


SEP = "@@"
MODES = ("template_component", "issue_type")


def group_key_sql(alias: str = "f", mode: str = "issue_type") -> str:
    """The ticket a fix belongs to. issue_type: one ticket per issue (all redirecting links). template_component:
    one per Template + Component + Issue (redirecting links in the Header, site-wide; missing price in the Product
    schema of PDP pages), the key is the issue key + '@@template@@component'."""
    base = f"CASE WHEN {alias}.subject = '' OR {alias}.subject ~ '{_ADDR}' THEN {alias}.rule ELSE {alias}.rule || ':' || {alias}.subject END"
    if mode == "template_component":
        return f"(({base}) || '{SEP}' || {alias}.ticket_template || '{SEP}' || {alias}.component)"
    return base


def mode_of_key(key: str) -> str:
    return "template_component" if SEP in (key or "") else "issue_type"


def split_key(key: str) -> tuple:
    base, _, rest = (key or "").partition(SEP)
    tpl, _, comp = rest.partition(SEP)
    return base, tpl, comp


async def grouping(pool, site: Dict[str, Any]) -> str:
    """The site's ticket grouping: its setting; else Template + Component, except for a site that already has raised
    tickets under the older one-per-issue grouping (they keep their numbers until it's switched)."""
    m = (site.get("settings") or {}).get("ticket_grouping")
    if m in MODES:
        return m
    old = await pool.fetchval("SELECT 1 FROM issue_tickets WHERE site_id = $1 AND raised_ref IS NOT NULL "
                              "AND position('@@' in group_key) = 0 LIMIT 1", site["id"])
    return "issue_type" if old else "template_component"


def humanize(code: str) -> str:
    s = code.replace("_", " ").strip().lower()
    return s[:1].upper() + s[1:]


def group_name(key: str) -> str:
    base, tpl, comp = split_key(key)
    rule, _, sub = base.partition(":")
    name = humanize(sub) if sub and rule not in ("SCHEMA_FIELD_MISSING", "SCHEMA_VALUE_INVALID") else \
        (f"{GROUP_NAMES.get(rule) or humanize(rule)}: {sub}" if sub else GROUP_NAMES.get(rule) or humanize(rule))
    if tpl or comp:
        return f"{name} · {comp or 'Page'} · {tpl or 'Unclassified pages'}"
    return name


def kind_of(key: str, dimension: str) -> str:
    rule = split_key(key)[0].split(":")[0]
    if "IMAGE" in rule:
        return "Images"
    if "LINK" in rule or rule in ("PAGE_NOT_FOUND", "PAGE_SERVER_ERROR"):
        return "Links"
    return {"technical": "Technical SEO", "content": "Content", "performance": "Speed", "experience": "Experience",
            "security": "Security", "links": "Links"}.get((dimension or "").lower(), (dimension or "Quality").title())


def template_of(settings: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    t = (settings or {}).get("ticket_template") or {}
    title, body = (t.get("title") or "").strip(), (t.get("body") or "").strip()
    return {"title": title or DEFAULT_TITLE, "body": body or DEFAULT_BODY, "is_default": not (title or body)}


def check_template(title: str, body: str) -> None:
    unknown = sorted({m for m in _PH.findall(f"{title}\n{body}") if m not in PLACEHOLDERS})
    if unknown:
        raise ValueError("Unknown {placeholders}: " + ", ".join("{" + u + "}" for u in unknown)
                         + ". Use the ones listed under the template.")
    if len(title) > 300 or len(body) > 20_000:
        raise ValueError("The template is too long (title up to 300, text up to 20,000 characters).")


def render(text: str, values: Dict[str, Any]) -> str:
    return _PH.sub(lambda m: str(values.get(m.group(1), m.group(0))), text)


def attachment_name(host: str, tid: str) -> str:
    return f"qc-ticket-{tid}-{re.sub(r'[^a-z0-9.-]+', '-', host.lower())}.xlsx"


def _date(ts) -> str:
    return timezones.local(ts).strftime("%d %b %Y") if isinstance(ts, datetime) else (ts.strftime("%d %b %Y") if ts else "-")


VIEWS = {"to_raise": "g.open_fixes > 0 AND it.raised_ref IS NULL", "raised": "g.open_fixes > 0 AND it.raised_ref IS NOT NULL",
         "closed": "g.open_fixes = 0", "all": "true"}

def groups_sql(mode: str) -> str:
    return GROUPS_SQL.replace("__GKEY__", group_key_sql("f", mode))


GROUPS_SQL = """
  WITH fx AS (SELECT f.*, __GKEY__ AS gkey FROM fixes f WHERE f.site_id = $1),
  g AS (SELECT gkey, COUNT(*) AS fixes, COUNT(*) FILTER (WHERE {OPEN}) AS open_fixes,
               MIN(CASE f.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END) AS sev,
               MIN(f.first_seen_run) AS first_run, MAX(f.last_seen_run) AS last_run, BOOL_OR(f.regressed) AS regressed,
               MIN(f.dimension) AS dimension, ARRAY_AGG(DISTINCT t.name) FILTER (WHERE t.name IS NOT NULL) AS page_types,
               SUM(f.pages_affected) AS pages_sum
          FROM fx f LEFT JOIN templates t ON t.id = f.template_id GROUP BY gkey)"""
GROUPS_SQL = GROUPS_SQL.replace("{OPEN}", OPEN)


async def _ensure_numbers(pool, site_id: int, mode: str = "issue_type") -> None:
    await pool.execute(f"""INSERT INTO issue_tickets (site_id, group_key)
                           SELECT DISTINCT $1::bigint, {group_key_sql('f', mode)} FROM fixes f WHERE f.site_id = $1
                           ON CONFLICT (site_id, group_key) DO NOTHING""", site_id)


# One check's tickets (Phase 3.1): the groups found in that check, with every figure taken from that check alone, so a
# report of check N reads the same after later checks and status changes. A fix belongs to check N when it has findings
# in N (the same test the ticket list always used). Its pages are that check's fix_counts record; a check from before
# fix_counts (migration 032) has none, so the fix's stored count is used, as the problem rows of that check do.
# Ticket numbers, "raised as" and the page-type names stay as they are now: they name the ticket, they are not counts.
RUN_GROUPS_SQL = """
  WITH fx AS (SELECT f.*, __GKEY__ AS gkey FROM fixes f
               WHERE f.site_id = $1 AND EXISTS (SELECT 1 FROM findings fd WHERE fd.fix_id = f.id AND fd.run_id = $2)),
  g AS (SELECT gkey, COUNT(*) AS fixes, COUNT(*) AS open_fixes,
               MIN(CASE f.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END) AS sev,
               MIN(f.first_seen_run) AS first_run, $2::bigint AS last_run,
               BOOL_OR(EXISTS (SELECT 1 FROM fix_events e WHERE e.fix_id = f.id AND e.kind = 'regressed' AND e.run_id = $2)) AS regressed,
               MIN(f.dimension) AS dimension, ARRAY_AGG(DISTINCT t.name) FILTER (WHERE t.name IS NOT NULL) AS page_types,
               SUM(COALESCE(fc.pages_counted, f.pages_affected)) AS pages_sum
          FROM fx f LEFT JOIN templates t ON t.id = f.template_id
          LEFT JOIN fix_counts fc ON fc.fix_id = f.id AND fc.run_id = $2 GROUP BY gkey)"""


async def _details_of_run(pool, site_id: int, run_id: int, keys: List[str], mode: str) -> Dict[str, Dict[str, Any]]:
    """_details() for one check: addresses, pages, listed addresses and example page from that check's findings."""
    out: Dict[str, Dict[str, Any]] = {k: {"urls": 0, "pages": 0, "list": [], "example": "", "fix": "", "why": "", "text": ""} for k in keys}
    gk = group_key_sql('f', mode)
    rows = await pool.fetch(f"""
        WITH fx AS (SELECT f.*, {gk} AS gkey FROM fixes f
                     WHERE f.site_id = $1 AND {gk} = ANY($2::text[])
                       AND EXISTS (SELECT 1 FROM findings fd WHERE fd.fix_id = f.id AND fd.run_id = $3))
        ,
        -- FU-03: each group's pages in one grouped pass (was a subquery per group over every group's findings)
        pg AS (SELECT x2.gkey, COUNT(DISTINCT fd.page_url) AS pages, MIN(fd.page_url) AS example
                 FROM fx x2 JOIN findings fd ON fd.fix_id = x2.id AND fd.run_id = $3 GROUP BY x2.gkey)
        SELECT x.gkey, COUNT(DISTINCT CASE WHEN x.subject ~ '{_ADDR}' THEN x.subject END) AS urls,
               COALESCE(MIN(pg.pages), 0) AS pages, MIN(pg.example) AS example,
               (ARRAY_AGG(COALESCE(fc.texts, x.texts) ORDER BY x.pages_affected DESC, x.id))[1] AS texts  -- that check's (035)
          FROM fx x LEFT JOIN pg ON pg.gkey = x.gkey
          LEFT JOIN fix_counts fc ON fc.fix_id = x.id AND fc.run_id = $3 GROUP BY x.gkey""", site_id, keys, int(run_id))
    for r in rows:
        out[r["gkey"]].update(urls=int(r["urls"] or 0), pages=int(r["pages"] or 0), example=r["example"] or "",
                              texts=r["texts"] or {})
    lst = await pool.fetch(f"""
        SELECT gkey, subject, pages,
               (SELECT MIN(fd.page_url) FROM findings fd WHERE fd.fix_id = x.id AND fd.run_id = $3) AS example,
               (SELECT fd.evidence->>'detail' FROM findings fd WHERE fd.fix_id = x.id AND fd.run_id = $3 {FIRST_FINDING}) AS detail
          FROM (
          SELECT {gk} AS gkey, f.id, f.subject, COALESCE(fc.pages_counted, f.pages_affected) AS pages,
                 ROW_NUMBER() OVER (PARTITION BY {gk} ORDER BY COALESCE(fc.pages_counted, f.pages_affected) DESC, f.subject, f.id) AS rn
            FROM fixes f LEFT JOIN fix_counts fc ON fc.fix_id = f.id AND fc.run_id = $3
           WHERE f.site_id = $1 AND {gk} = ANY($2::text[]) AND f.subject ~ '{_ADDR}'
             AND EXISTS (SELECT 1 FROM findings fd WHERE fd.fix_id = f.id AND fd.run_id = $3)) x
         WHERE rn <= {LISTED} ORDER BY gkey, rn""", site_id, keys, int(run_id))       # FU-03: lookups for listed rows only
    for r in lst:
        out[r["gkey"]]["list"].append({"url": r["subject"], "detail": r["detail"] or "", "pages": r["pages"], "example": r["example"] or ""})
    return out


async def list_for_site(pool, site: Dict[str, Any], view: str = "to_raise", q: str = "", base_link: str = "",
                        run_id: Optional[int] = None, limit: Optional[int] = None, offset: int = 0,
                        tid: Optional[int] = None) -> Dict[str, Any]:
    """Every issue ticket of the site as it is now, or, with run_id, the tickets of one check as that check found them
    (RUN_GROUPS_SQL): reports of a past check don't change when later checks run or fixes change status.

    FU-03: limit / offset return one page of the same list in the same order (total: how many match); tid, one ticket.
    Each ticket is the same as in the whole list. Without them the answer is the whole list, as before. A page without
    a search works out only its own tickets' details; a search reads the tickets' text, so it works out all of them."""
    mode = await grouping(pool, site)
    await _ensure_numbers(pool, site["id"], mode)
    tpl = template_of(site.get("settings"))
    if run_id:
        head, args = RUN_GROUPS_SQL.replace("__GKEY__", group_key_sql("f", mode)), [site["id"], int(run_id)]
    else:
        head, args = groups_sql(mode), [site["id"]]
    rows = await pool.fetch(f"""{head}
        SELECT g.*, it.id AS tid, it.raised_ref, it.raised_at, r1.created_at AS first_found, r2.created_at AS last_seen
          FROM g JOIN issue_tickets it ON it.site_id = $1 AND it.group_key = g.gkey
          LEFT JOIN runs r1 ON r1.id = g.first_run LEFT JOIN runs r2 ON r2.id = g.last_run
         WHERE {VIEWS[view]} ORDER BY (g.open_fixes = 0), g.regressed DESC, g.sev, g.pages_sum DESC, it.id""", *args)
    if tid is not None:
        rows = [r for r in rows if r["tid"] == tid]
    total = len(rows)
    paged = limit is not None and not q
    if paged:
        rows = rows[max(0, offset):max(0, offset) + max(0, limit)]
    keys = [r["gkey"] for r in rows]
    if not keys:
        detail = {}
    elif run_id:
        detail = await _details_of_run(pool, site["id"], int(run_id), keys, mode)
    else:
        detail = await _details(pool, site["id"], keys, mode)
    tickets = []
    for r in rows:
        t = build(dict(r), site, tpl, detail.get(r["gkey"], {}), base_link)
        if q and q.lower() not in f"{t['ticket_id']} {t['issue']} {t['raised_ref'] or ''} {t['title']}".lower():
            continue
        tickets.append(t)
    if q:
        total = len(tickets)
        if limit is not None:
            tickets = tickets[max(0, offset):max(0, offset) + max(0, limit)]
    counts = dict(await pool.fetchrow(f"""{head}
        SELECT {', '.join(f"COUNT(*) FILTER (WHERE {v}) AS {k}" for k, v in VIEWS.items())}
          FROM g JOIN issue_tickets it ON it.site_id = $1 AND it.group_key = g.gkey""", *args))
    out = {"tickets": tickets, "counts": counts, "template": tpl, "grouping": mode,
           "placeholders": [{"name": k, "means": v} for k, v in PLACEHOLDERS.items()]}
    if limit is not None:
        out.update(total=total, offset=max(0, offset), limit=limit)
    return out


async def _details(pool, site_id: int, keys: List[str], mode: str = "issue_type") -> Dict[str, Dict[str, Any]]:
    """Per group: affected addresses / pages counted, the first LISTED addresses with status, and an example page.
    Open fixes only when the group still has some (a closed group shows what it had)."""
    out: Dict[str, Dict[str, Any]] = {k: {"urls": 0, "pages": 0, "list": [], "example": "", "fix": "", "why": "", "text": ""} for k in keys}
    rows = await pool.fetch(f"""
        WITH fx AS (SELECT f.*, {group_key_sql('f', mode)} AS gkey,
                           BOOL_OR({OPEN}) OVER (PARTITION BY {group_key_sql('f', mode)}) AS group_open
                      FROM fixes f WHERE f.site_id = $1),
        live AS (SELECT * FROM fx WHERE gkey = ANY($2::text[]) AND ({OPEN.replace('f.', 'fx.')} OR NOT group_open)),
        -- FU-03: each group's pages in one grouped pass (was a subquery per group over every group's findings:
        -- 14.7 s of 15.3 s for 1,553 tickets of a 50,000-page check)
        pg AS (SELECT l2.gkey, COUNT(DISTINCT fd.page_url) AS pages
                 FROM live l2 JOIN findings fd ON fd.fix_id = l2.id AND fd.run_id = l2.last_seen_run GROUP BY l2.gkey)
        SELECT l.gkey, COUNT(DISTINCT l.id) AS fixes,
               COUNT(DISTINCT CASE WHEN l.subject ~ '{_ADDR}' THEN l.subject END) AS urls,
               COALESCE(MIN(pg.pages), 0) AS pages,
               MIN(l.example_url) AS example, (ARRAY_AGG(l.texts ORDER BY l.pages_affected DESC, l.id))[1] AS texts
          FROM live l LEFT JOIN pg ON pg.gkey = l.gkey GROUP BY l.gkey""", site_id, keys)
    for r in rows:
        d = out[r["gkey"]]
        d.update(urls=int(r["urls"] or 0), pages=int(r["pages"] or 0), example=r["example"] or "", texts=r["texts"] or {})
    lst = await pool.fetch(f"""
        SELECT gkey, subject, pages, example,
               (SELECT fd.evidence->>'detail' FROM findings fd WHERE fd.fix_id = x.id AND fd.run_id = x.last_seen_run {FIRST_FINDING}) AS detail
          FROM (
          SELECT {group_key_sql('f', mode)} AS gkey, f.id, f.last_seen_run, f.subject, f.pages_affected AS pages, f.example_url AS example,
                 ROW_NUMBER() OVER (PARTITION BY {group_key_sql('f', mode)} ORDER BY f.pages_affected DESC, f.subject, f.id) AS rn
            FROM fixes f WHERE f.site_id = $1 AND {group_key_sql('f', mode)} = ANY($2::text[]) AND {OPEN} AND f.subject ~ '{_ADDR}') x
         WHERE rn <= {LISTED} ORDER BY gkey, rn""", site_id, keys)                  # FU-03: lookups for listed rows only
    for r in lst:
        out[r["gkey"]]["list"].append({"url": r["subject"], "detail": r["detail"] or "", "pages": r["pages"], "example": r["example"] or ""})
    return out


def build(g: Dict[str, Any], site: Dict[str, Any], tpl: Dict[str, Any], d: Dict[str, Any], base_link: str = "") -> Dict[str, Any]:
    key = g["gkey"]
    _, g_tpl, g_comp = split_key(key)
    rule = split_key(key)[0].split(":")[0]
    tid = ticket_id(g["tid"])
    sev = ("critical", "high", "medium", "low")[int(g["sev"])]
    issue = group_name(key)
    texts = d.get("texts") or {}
    rdef = RULES.get(rule)
    urls, pages = d.get("urls", 0), d.get("pages", 0)
    address = rule in ADDRESS_RULES or rule in GROUP_FIX or urls > 0
    if address and urls:
        affected = f"{urls:,} URL{'s' if urls != 1 else ''} on {pages:,} page{'s' if pages != 1 else ''}"
    else:
        affected = f"{pages:,} page{'s' if pages != 1 else ''}"
    lst = d.get("list") or []
    url_list = "\n".join(f"- {x['url']}" + (f" ({x['detail']})" if x["detail"] else "") + f" - on {x['pages']:,} pages" for x in lst)
    if not url_list:
        url_list = "- (not about single addresses: the affected pages are in the attachment)"
    example = (lst[0]["example"] if lst and lst[0]["example"] else "") or d.get("example") or site["base_url"]
    if lst:
        what = "image" if "IMAGE" in rule else "link"
        reproduce = f"Find the {what} to {lst[0]['url']} and open it" + (f": {lst[0]['detail']}" if lst[0]["detail"] else "")
    else:
        reproduce = f"Look for: {issue.lower()}"
    kind = kind_of(key, g.get("dimension") or "")
    fix = GROUP_FIX.get(rule) or texts.get("fix") or (rdef.fix if rdef and "{" not in rdef.fix else "") or "See the attachment."
    why = (rdef.why if rdef and rule not in ("PAGE_CHECK", "LINK_CHECK") else texts.get("why")) or texts.get("why") or ""
    closed = int(g["open_fixes"]) == 0
    state = "closed" if closed else "raised" if g.get("raised_ref") else "to_raise"
    att = attachment_name(site["primary_host"], tid)
    values = {
        "ticket_id": tid, "issue": issue, "priority": PRIORITY[sev], "severity": sev, "type": kind, "site": site["primary_host"],
        "affected": affected, "urls": f"{urls:,}" if urls else "-", "pages": f"{pages:,}", "listed": len(lst),
        "url_list": url_list, "page_types": ", ".join(sorted(g.get("page_types") or [])) or "-",
        "status": {"to_raise": "Open", "raised": f"Raised as {g.get('raised_ref')}", "closed": "Closed (fixed)"}[state],
        "example_page": example, "reproduce": reproduce,
        "expected": {"Links": "Every link opens a working page directly (HTTP 200, no error, no redirect).",
                     "Images": "Every image loads (HTTP 200)."}.get(kind, "Every affected page passes this check."),
        "why": why, "fix": fix, "first_found": _date(g.get("first_found")), "last_seen": _date(g.get("last_seen")),
        "check": g.get("last_run") or "-", "attachment": att, "link": f"{base_link}#/tickets?t={g['tid']}",
        "raised_as": g.get("raised_ref") or "not raised yet",
        "template_name": g_tpl or (", ".join(sorted(g.get("page_types") or [])) or "-"), "component": g_comp or "-",
    }
    return {"id": g["tid"], "ticket_id": tid, "group_key": key, "issue": issue, "title": render(tpl["title"], values),
            "text": render(tpl["body"], values), "priority": PRIORITY[sev], "severity": sev, "type": kind,
            "urls": urls, "pages": pages, "affected": affected, "fixes": int(g["fixes"]), "state": state,
            "raised_ref": g.get("raised_ref"), "raised_at": g.get("raised_at"), "regressed": bool(g.get("regressed")),
            "attachment": att, "template_name": g_tpl, "component": g_comp}


# ------------------------------------------------------------------ the attachment
async def attachment_rows(pool, site_id: int, group_key: str):
    """Rows for the ticket's attachment: one per affected address (or page), and every page / address pair."""
    mode = mode_of_key(group_key)
    open_only = await pool.fetchval(f"SELECT BOOL_OR({OPEN}) FROM fixes f WHERE f.site_id = $1 AND {group_key_sql('f', mode)} = $2",
                                    site_id, group_key)
    cond = OPEN if open_only else "true"
    addrs = await pool.fetch(f"""
        SELECT f.id, f.subject, f.severity, f.pages_affected, f.example_url, t.name AS page_type, f.texts->>'title' AS title,
               f.texts->>'fix' AS fix_text,
               (SELECT fd.evidence->>'detail' FROM findings fd WHERE fd.fix_id = f.id AND fd.run_id = f.last_seen_run {FIRST_FINDING}) AS detail,
               (SELECT fd.evidence->>'status' FROM findings fd WHERE fd.fix_id = f.id AND fd.run_id = f.last_seen_run {FIRST_FINDING}) AS final_status,
               (SELECT fd.evidence->>'value' FROM findings fd WHERE fd.fix_id = f.id AND fd.run_id = f.last_seen_run {FIRST_FINDING}) AS value
          FROM fixes f LEFT JOIN templates t ON t.id = f.template_id
         WHERE f.site_id = $1 AND {group_key_sql('f', mode)} = $2 AND {cond}
         ORDER BY f.pages_affected DESC, f.subject, f.id""", site_id, group_key)
    pairs = await pool.fetch(f"""
        SELECT fd.page_url, f.subject, fd.evidence->>'detail' AS detail, t.name AS page_type
          FROM findings fd JOIN fixes f ON f.id = fd.fix_id AND fd.run_id = f.last_seen_run
          LEFT JOIN templates t ON t.id = f.template_id
         WHERE f.site_id = $1 AND {group_key_sql('f', mode)} = $2 AND {cond}
         ORDER BY f.subject, fd.page_url, fd.id LIMIT 1000000""", site_id, group_key)
    return addrs, pairs


def _goes_to(a: Dict[str, Any]) -> str:
    m = re.search(r"straight at (\S+?)\.?$", a["fix_text"] or "")
    return m.group(1) if m else ""


def write_attachment(ticket: Dict[str, Any], addrs, pairs) -> str:
    """The Excel file to attach to the Ops ticket: About, Affected addresses (or pages), Where found.
    Styled by qc6.xlsx_style (Phase 3.3): shared header, widths, frozen header, filter, counts in #,##0, and links on the
    address column of sheets with at most xlsx_style.LINK_MAX_ROWS rows."""
    import openpyxl
    from qc6 import xlsx_style as X
    from qc6.sheet_safe import xlsx_row
    wb = openpyxl.Workbook(write_only=True)
    st = X.OpStyle()
    st.set_properties(wb, X.properties(f"Ticket {ticket['ticket_id']} attachment - {ticket.get('site') or ''}".rstrip(" -"),
                                       str(ticket.get("site") or ""), None, "Ticket attachment"))

    def table(ws, cols, widths, n: int, rows) -> None:
        st.list_sheet(ws, cols, widths)
        lc = X.link_column(cols) if n <= X.link_max_rows() else None       # D5: per sheet, at most LINK_MAX_ROWS rows
        counts = {i for i, h in enumerate(cols) if not X.plain_int(h)}
        for row in rows:
            cells = xlsx_row(ws, row)                    # SEC-1B: text cells are never formulas
            for i, v in enumerate(row):
                if i == lc and X.link_target(v):
                    cells[i] = st.link_cell(ws, v, target=v)
                elif i in counts and type(v) is int:
                    cells[i] = st.count_cell(ws, v)
            ws.append(cells)
        if n:
            st.autofilter(ws, len(cols), n)
        else:
            ws.append([st.note_cell(ws, "No rows for this ticket in its latest check.")])

    ws = wb.create_sheet("About")
    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 110
    st.print_setup(ws, repeat_header=False)
    for k, v in (("Ticket", ticket["ticket_id"]), ("Issue", ticket["issue"]), ("Priority", ticket["priority"]),
                 ("Affected", ticket["affected"]), ("Type", ticket["type"]), ("Title", ticket["title"])):
        row = xlsx_row(ws, [k, v])                       # SEC-1B: text cells are never formulas
        if not isinstance(row[0], str):
            row[0].font = st.key_font
        ws.append(row)
    ws.append([])
    for line in ticket["text"].split("\n"):
        ws.append(xlsx_row(ws, ["", line]))
    address = any((a["subject"] or "").startswith(("http://", "https://", "/")) for a in addrs)
    if address:
        ws = wb.create_sheet("Affected addresses")
        table(ws, ["#", "Address", "Status / detail", "Goes to", "Found on (pages)", "Example page", "Page type"],
              [6, 80, 30, 70, 16, 80, 22], len(addrs),
              ([i, a["subject"], a["detail"] or a["value"] or "", _goes_to(a), a["pages_affected"], a["example_url"] or "",
                a["page_type"] or ""] for i, a in enumerate(addrs, 1)))
        ws = wb.create_sheet("Where found")
        table(ws, ["Page", "Address on it", "Status / detail"], [80, 80, 34], len(pairs),
              ([p["page_url"], p["subject"], p["detail"] or ""] for p in pairs))
    else:
        ws = wb.create_sheet("Affected pages")
        table(ws, ["#", "Page", "Page type", "Detail"], [6, 90, 24, 50], len(pairs),
              ([i, p["page_url"], p["page_type"] or "", p["detail"] or ""] for i, p in enumerate(pairs, 1)))
    fd, path = tempfile.mkstemp(suffix=".xlsx")
    os.close(fd)
    wb.save(path)
    X.compact(path, "ticket")                            # Phase 3.4: only when the setting enables this kind
    return path
