"""The detailed SEO data workbook: what each page actually contains, element by element, then what is wrong with it and
what to do, for SEO analysts, content teams and developers.

Extract first, analyse second, recommend third. Nothing here fetches or parses a page again: every value comes from
what the check already recorded.
- The parse step's extraction (qc6.seo_extract, table qc_seo_elements of the check's coverage.db): title, description,
  canonicals, robots, every heading with its text, hreflang, Open Graph / Twitter tags, structured data (v5: every
  JSON-LD value and the original JSON-LD text), head tags.
- The crawl's own per-page, per-link and per-image records (on_page_* tables) and their response caches.
- The check's findings and fixes (PostgreSQL), browser visits (Core Web Vitals) and the SEO / GEO / AEO scorecard.

Status of an element = the findings of the rules about that element on that page (qc6.domain.rules), never a second
set of thresholds: critical / high -> FAIL, medium -> WARNING, low -> REVIEW, no finding -> PASS. Optional elements that
no rule asks for are INFO, and values the check didn't record say NOT RECORDED, never an empty PASS. So every sheet
agrees with the problems list, the health score and the other reports.

Read-only: nothing is written back. Large lists continue on a second sheet past Excel's row limit (never cut).
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
import urllib.parse
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple
from qc6 import timezones

VERSION = 6                                           # 2: sheets 08 and 09 (content quality); 3: links CSV; 4: 20-24; 5: Basis; 6: link / image attributes
SHEET_MAX_ROWS = 1_048_576
CELL_MAX = 32_000                                     # Excel keeps at most 32,767 characters in a cell

PASS, FAIL, WARNING, REVIEW, INFO, NA, NOT_RECORDED = "PASS", "FAIL", "WARNING", "REVIEW", "INFO", "N/A", "NOT RECORDED"
STATUS_OF_SEVERITY = {"critical": FAIL, "high": FAIL, "medium": WARNING, "low": REVIEW}
SEV_LABEL = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low"}
SEV_ORDER = ("critical", "high", "medium", "low")
PRIORITIES = ("P0", "P1", "P2", "P3", "P4")
PRIORITY_TEXT = {"P0": "P0 - Blocker", "P1": "P1 - High impact", "P2": "P2 - Medium", "P3": "P3 - Minor", "P4": "P4 - Information"}
CATEGORIES = ("Technical SEO", "Metadata", "Headings", "Content", "Links", "Images", "Schema", "GEO", "AEO", "Performance")
FIX_STATES = ("Open", "In progress", "Fixed - waiting for next check", "Verified fixed", "Won't fix", "Rejected",
              "False positive", "Reopened")
QC_FIX_STATE = {"open": "Open", "in_progress": "In progress", "fixed_pending_check": "Fixed - waiting for next check",
                "verified": "Verified fixed", "wont_fix": "Won't fix"}

from qc6 import workbook_analysis as WA  # noqa: E402  (20-24: Pareto, root cause, pivot, coverage, reconciliation)

SHEETS = {
    "summary": "01 Executive Summary", "pages": "02 Page Inventory", "meta": "03 Metadata Details",
    "headings": "04 Heading Details", "images": "05 Image Details", "links": "06 Link Details",
    "schema": "07 Structured Data", "spell": "08 Spelling & Grammar", "content": "09 Content Details",
    "seo": "10 SEO Issues", "geo": "11 GEO Issues", "aeo": "12 AEO Issues",
    "tech": "13 Technical Details", "perf": "14 Performance", "dups": "15 Duplicate Analysis",
    "fixes": "16 Fix Priority", "rules": "17 Rule Reference", "dict": "18 Data Dictionary", "method": "19 Method",
    **WA.SHEETS,
}

AEO_RULES = {"QUESTION_HEADING_NO_ANSWER", "FAQ_SCHEMA_NOT_VISIBLE"}
GEO_RULES = {"ARTICLE_AUTHOR_MISSING", "ARTICLE_DATE_MISSING", "SCHEMA_SAMEAS_INVALID", "ENTITY_NAME_MISMATCH",
             "AI_CRAWLER_BLOCKED"}
# rules whose failure stops a page being crawled or indexed at all: P0 when high or critical
INDEXING_RULES = {"ROBOTS_TXT_BLOCKS_SITE", "ROBOTS_TXT_UNAVAILABLE", "SEARCH_ENGINE_BLOCKED", "NOINDEX_IN_SITEMAP",
                  "CANONICAL_TO_BROKEN", "CANONICAL_TO_NOINDEX", "CANONICAL_INVALID", "PAGE_SERVER_ERROR",
                  "PAGE_UNREACHABLE", "REDIRECT_LOOP", "TITLE_OUTSIDE_HEAD", "ROBOTS_OUTSIDE_HEAD", "HREFLANG_TO_NOINDEX"}
OBSERVATIONS = {"AI_CRAWLER_BLOCKED"}                # told, never scored: P4 whatever its severity
VITALS = (("LCP", "lcp_ms", "ms", 2500, 4000), ("INP", "inp_ms", "ms", 200, 500), ("CLS", "cls", "", 0.1, 0.25),
          ("TTFB", "ttfb_ms", "ms", 800, 1800), ("FCP", "fcp_ms", "ms", 1800, 3000))
_SCHEMA_PROBLEM = re.compile(r"^\s*([\w:.-]+)\.([\w@:-]+)\s+(missing|recommended|.+)$", re.I)


# ------------------------------------------------------------------------------------------------ rules per element
def _rules() -> Dict[str, Any]:
    from qc6.domain.rules import RULES
    return RULES


def _prefixed(*prefixes: str, extra: Sequence[str] = ()) -> Tuple[str, ...]:
    rs = _rules()
    return tuple(sorted({r for r in rs if r.startswith(prefixes)} | {r for r in extra if r in rs}))


def element_rules() -> Dict[str, Tuple[str, ...]]:
    """Which rules speak about which element: the element's status on a page is their findings there."""
    return {
        "title": _prefixed("TITLE_"),
        "description": _prefixed("DESCRIPTION_"),
        "canonical": _prefixed("CANONICAL_", extra=("GOOGLE_OTHER_CANONICAL", "PAGINATION_CANONICAL_TO_FIRST",
                                                    "LINK_TO_NON_CANONICAL")),
        "robots": tuple(r for r in ("ROBOTS_OUTSIDE_HEAD", "NOINDEX_IN_SITEMAP", "PAGINATION_NOINDEX", "LINK_TO_NOINDEX")
                        if r in _rules()),
        "viewport": _prefixed("VIEWPORT_"),
        "lang": tuple(r for r in ("HTML_LANG_MISSING", "HREFLANG_LANG_MISMATCH") if r in _rules()),
        "hreflang": tuple(r for r in _prefixed("HREFLANG_") if r != "HREFLANG_LANG_MISMATCH"),
        "mobile": _prefixed("MOBILE_"),
        "og": tuple(r for r in ("OG_IMAGE_SHARED",) if r in _rules()),
        "head": tuple(r for r in ("HEAD_VALUE_UNFILLED", "META_REFRESH") if r in _rules()),
        "h1": _prefixed("H1_", extra=("TITLE_SAME_AS_H1",)),
        "headings": tuple(r for r in ("HEADING_LEVEL_SKIPPED", "QUESTION_HEADING_NO_ANSWER") if r in _rules()),
        "schema": _prefixed("SCHEMA_", "ARTICLE_", extra=("FAQ_SCHEMA_NOT_VISIBLE", "ENTITY_NAME_MISMATCH")),
        "alt": _prefixed("IMAGE_ALT_"),
    }


def category(rule: str, dimension: str = "") -> str:
    """One category per rule, for the summary's category table and the issue sheets (each finding is counted once)."""
    if rule in AEO_RULES:
        return "AEO"
    if rule in GEO_RULES:
        return "GEO"
    if dimension == "performance":
        return "Performance"
    if "SCHEMA" in rule or rule.startswith(("ARTICLE_", "PRODUCT_", "OFFER_", "EMI_")):
        return "Schema"
    if rule.startswith(("H1_", "HEADING_")):
        return "Headings"
    if rule.startswith(("TITLE_", "DESCRIPTION_", "CANONICAL_", "HREFLANG_", "VIEWPORT_", "OG_", "META_", "HEAD_",
                        "HTML_LANG", "MOBILE_")) or rule in ("ROBOTS_OUTSIDE_HEAD", "GOOGLE_OTHER_CANONICAL"):
        return "Metadata"
    if "IMAGE" in rule or rule.startswith("IMG_"):
        return "Images"
    if "LINK" in rule or "ANCHOR" in rule or rule in ("ORPHAN_PAGE", "DEEP_PAGE", "NOT_REACHABLE_FROM_HOME",
                                                       "BROKEN_BOOKMARK", "REDIRECT_CHAIN"):
        return "Links"
    if dimension == "content":
        return "Content"
    return "Technical SEO"


def issue_sheet_of(cat: str) -> str:
    return "geo" if cat == "GEO" else "aeo" if cat == "AEO" else "seo"


def priority(rule: str, severity: str, pages: int, universe: int) -> str:
    """Fix priority, kept apart from severity: what blocks indexing first, then impact by reach."""
    if rule in OBSERVATIONS:
        return "P4"
    if severity == "critical" or (severity == "high" and rule in INDEXING_RULES):
        return "P0"
    if severity == "high" or (severity == "medium" and pages >= max(10, universe // 10)):
        return "P1"
    if severity == "medium":
        return "P2"
    return "P3"


def owner(dimension: str, cat: str) -> str:
    if cat in ("Metadata", "Headings", "Content", "AEO"):
        return "Content / SEO"
    if cat in ("Schema", "GEO"):
        return "SEO + developer"
    if dimension in ("links",) or cat == "Links":
        return "SEO"
    return "Developer"


def effort(scope: str, pages: int) -> str:
    if scope == "template":
        return "One template change (estimate)"
    if scope == "subject":
        return "One item, site-wide (estimate)"
    return f"Per page: {pages:,} page(s) (estimate)"


def impact(prio: str, pages: int) -> str:
    return {"P0": f"Blocks crawling or indexing ({pages:,} page(s))", "P1": f"High: visibility of {pages:,} page(s)",
            "P2": f"Medium: {pages:,} page(s)", "P3": f"Low: {pages:,} page(s)", "P4": "Information only"}[prio]


def _clip(v: Any, n: int = CELL_MAX) -> Any:
    if isinstance(v, str) and len(v) > n:
        return v[: n - 20] + " … (cut in Excel)"
    return v


def _words(s: str) -> int:
    return len(re.findall(r"\w+", s or "", re.U))


def url_key(u: str) -> str:
    """The same address written differently (case of the host, a trailing slash, parameter order, default port, a
    fragment) gives one key: for the URL duplicate groups."""
    try:
        p = urllib.parse.urlsplit(u.strip())
    except ValueError:
        return u
    host = (p.hostname or "").lower()
    port = f":{p.port}" if p.port and not ((p.scheme == "http" and p.port == 80) or (p.scheme == "https" and p.port == 443)) else ""
    path = p.path.rstrip("/").lower() or "/"
    q = "&".join(sorted(x for x in p.query.split("&") if x))
    return f"{host}{port}{path}" + (f"?{q}" if q else "")


# ------------------------------------------------------------------------------------------------ inputs (async)
async def inputs(pool, run: Dict[str, Any], site: Dict[str, Any], db_path: str) -> Dict[str, Any]:
    """Everything the workbook reads from PostgreSQL, spilled into a temporary SQLite file (so a large check never
    sits in memory) plus the small parts: the run, the site and the SEO / GEO / AEO scorecard. The caller removes
    out["spill"] (cleanup(out))."""
    from qc6 import search_scorecard as SC, seo_status
    run_id = int(run["id"])
    fd, spill = tempfile.mkstemp(suffix=".qc6-data.sqlite")
    os.close(fd)
    c = sqlite3.connect(spill)
    try:
        c.executescript("""
            PRAGMA journal_mode = OFF; PRAGMA synchronous = OFF;
            CREATE TABLE f (page_url TEXT, rule TEXT, subject TEXT, severity TEXT, fix_id INTEGER, value TEXT);
            CREATE TABLE fx (fix_id INTEGER PRIMARY KEY, rule TEXT, severity TEXT, scope TEXT, subject TEXT, title TEXT,
                             status TEXT, regressed INTEGER, why TEXT, fix TEXT, verify TEXT, example_url TEXT,
                             template TEXT, dimension TEXT, first_seen_run INTEGER);
            CREATE TABLE pg (url TEXT PRIMARY KEY, http_status INTEGER, final_url TEXT, title TEXT, template TEXT);
            CREATE TABLE vis (page_url TEXT, device TEXT, status TEXT, vitals TEXT, started_at TEXT, rendered TEXT);
        """)
        generic = sorted(seo_status.GENERIC_RULES)
        async with pool.acquire() as conn:
            async with conn.transaction():
                batch: List[Tuple[Any, ...]] = []
                async for r in conn.cursor(
                        """SELECT fd.page_url, f.rule, fd.subject, f.severity, f.id,
                                  left(coalesce(fd.evidence->>'value', fd.evidence->>'detail', ''), 2000) AS value
                           FROM findings fd JOIN fixes f ON f.id = fd.fix_id WHERE fd.run_id = $1""", run_id,
                        prefetch=5000):
                    rule = seo_status.effective_rule(r["rule"], r["subject"]) if r["rule"] in generic else r["rule"]
                    batch.append((r["page_url"], rule, r["subject"], r["severity"], r["id"], r["value"]))
                    if len(batch) >= 5000:
                        c.executemany("INSERT INTO f VALUES (?, ?, ?, ?, ?, ?)", batch)
                        batch = []
                if batch:
                    c.executemany("INSERT INTO f VALUES (?, ?, ?, ?, ?, ?)", batch)
                batch = []
                async for r in conn.cursor(
                        """SELECT p.url, p.http_status, p.final_url, p.title, t.name AS template
                           FROM pages p LEFT JOIN templates t ON t.id = p.template_id WHERE p.run_id = $1""", run_id,
                        prefetch=5000):
                    batch.append((r["url"], r["http_status"], r["final_url"], r["title"], r["template"]))
                    if len(batch) >= 5000:
                        c.executemany("INSERT OR IGNORE INTO pg VALUES (?, ?, ?, ?, ?)", batch)
                        batch = []
                if batch:
                    c.executemany("INSERT OR IGNORE INTO pg VALUES (?, ?, ?, ?, ?)", batch)
        fixes = await pool.fetch(
            """SELECT f.id, f.rule, f.severity, f.scope, f.subject, f.title, f.status, f.regressed, f.texts,
                      f.example_url, t.name AS template, f.dimension, f.first_seen_run
               FROM fixes f LEFT JOIN templates t ON t.id = f.template_id
               WHERE f.id IN (SELECT DISTINCT fix_id FROM findings WHERE run_id = $1)""", run_id)
        rows = []
        for f in fixes:
            t = f["texts"]
            t = json.loads(t) if isinstance(t, str) else (t or {})
            rule = f["rule"]
            rows.append((f["id"], rule, f["severity"], f["scope"], f["subject"], t.get("title") or f["title"],
                         f["status"], int(bool(f["regressed"])), t.get("why") or "", t.get("fix") or "",
                         t.get("verify") or "", f["example_url"], f["template"], f["dimension"], f["first_seen_run"]))
        c.executemany("INSERT INTO fx VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        vis = await pool.fetch("""SELECT page_url, device, status, vitals, started_at, render_diff FROM visits
                                  WHERE run_id = $1 ORDER BY page_url, device""", run_id)
        c.executemany("INSERT INTO vis VALUES (?, ?, ?, ?, ?, ?)",
                      [(v["page_url"], v["device"], v["status"],
                        v["vitals"] if isinstance(v["vitals"], str) else json.dumps(v["vitals"] or {}),
                        v["started_at"].isoformat() if v["started_at"] else None,
                        v["render_diff"] if isinstance(v["render_diff"], str) else json.dumps(v["render_diff"] or {}))
                       for v in vis])
        c.executescript("CREATE INDEX f_page ON f (page_url); CREATE INDEX f_rule ON f (rule);")
        c.commit()
    except BaseException:
        c.close()
        os.unlink(spill)
        raise
    c.close()
    try:
        sc = await SC.scorecard(pool, run_id, db_path)
    except Exception:                                  # noqa: BLE001  the workbook goes on without the scores
        sc = None
    return {"spill": spill, "run": dict(run), "site": dict(site), "db": db_path, "scorecard": sc,
            "db_counts": await WA.db_counts(pool, run_id)}


def cleanup(inp: Dict[str, Any]) -> None:
    try:
        os.unlink(inp["spill"])
    except OSError:
        pass


# ------------------------------------------------------------------------------------------------ the book
class _Book:
    """Sheets with the shared look (qc6.xlsx_style): frozen header, filter, widths, status colours, links to pages,
    continued on a second sheet past Excel's row limit. Remembers each list's sheets for the summary formulas."""

    def __init__(self, path: str, title: str, site: str, run_id: Any) -> None:
        from qc6 import sheet_safe
        from qc6 import xlsx_style as X
        self.X = X
        self.wb = sheet_safe.xlsx_workbook(path, {"constant_memory": True, "strings_to_urls": False,
                                                  "strings_to_numbers": False})
        self.st = X.XwStyle(self.wb)
        self.st.set_properties(X.properties(title, site, run_id, "detailed SEO data workbook"))
        self.parts: Dict[str, List[Tuple[str, int]]] = {}
        self.counts: Dict[str, int] = {}
        self.status_pal = {PASS: X.SUCCESS, FAIL: X.ERROR, WARNING: X.SERIOUS, REVIEW: X.WARNING, INFO: X.INFO,
                           NA: X.NEUTRAL, NOT_RECORDED: X.NEUTRAL}
        self.sev_pal = {"Critical": X.ERROR, "High": X.SERIOUS, "Medium": X.WARNING, "Low": X.INFO}
        self.prio_pal = {PRIORITY_TEXT["P0"]: X.ERROR, PRIORITY_TEXT["P1"]: X.SERIOUS, PRIORITY_TEXT["P2"]: X.WARNING,
                         PRIORITY_TEXT["P3"]: X.INFO, PRIORITY_TEXT["P4"]: X.NEUTRAL}
        self.missing_fmt = self.wb.add_format({"bg_color": "#F8D7D0", "font_color": "#8A1F11", "bold": True})

    def table(self, key: str, header: List[str], rows: Iterable[Sequence[Any]], widths: Optional[List[int]] = None,
              status: Sequence[str] = (), severity: Sequence[str] = (), prio: Sequence[str] = (),
              dropdown: Optional[Tuple[str, Sequence[str]]] = None, empty: str = "Nothing to list for this check.",
              missing: Sequence[str] = ()) -> int:
        X, st = self.X, self.st
        name = SHEETS[key]
        lc = X.link_column(header)
        first, rest, small = X.peek(rows) if lc is not None else ([], rows, False)
        write = st.row_writer(header, lc if small else None)
        parts: List[List[Any]] = []

        def new_part():
            k = len(parts) + 1
            ws = self.wb.add_worksheet(name if k == 1 else f"{name[:27]}_{k}"[:31])
            st.list_sheet(ws, header, widths)
            parts.append([ws, 0])
            return ws
        ws = new_part()
        r = total = 0
        import itertools
        for row in itertools.chain(first, rest):
            if r >= SHEET_MAX_ROWS - 1:
                ws, r = new_part(), 0
            r += 1
            total += 1
            parts[-1][1] = r
            write(ws, r, [_clip(v) for v in row])
        idx = {h: i for i, h in enumerate(header)}
        for ws, n in parts:
            if n == 0:
                st.empty_state(ws, 1, empty)
                continue
            st.autofilter(ws, 0, n, len(header))
            for col in status:
                st.rules(ws, 1, n, idx[col], self.status_pal)
            for col in severity:
                st.rules(ws, 1, n, idx[col], self.sev_pal)
            for col in prio:
                st.rules(ws, 1, n, idx[col], self.prio_pal)
            for col in missing:                          # MISSING / NULL values stand out
                for word in ("MISSING", "NULL", "EMPTY"):
                    ws.conditional_format(1, idx[col], n, idx[col], {"type": "cell", "criteria": "==",
                                                                      "value": f'"{word}"', "format": self.missing_fmt})
            if dropdown:
                col, values = dropdown
                ws.data_validation(1, idx[col], n, idx[col], {"validate": "list", "source": list(values)})
        self.parts[key] = [(ws.get_name(), n) for ws, n in parts]
        self.counts[key] = total
        return total

    def close(self) -> None:
        self.wb.close()


# ------------------------------------------------------------------------------------------------ helpers over the data
def _con(db_path: str, any_thread: bool = False) -> sqlite3.Connection:
    from qc6.sqlite_ro import ro_uri
    c = sqlite3.connect(ro_uri(db_path), uri=True, timeout=30, check_same_thread=not any_thread)
    c.row_factory = sqlite3.Row
    return c


def _has(c: sqlite3.Connection, table: str) -> bool:
    return c.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is not None


class _Data:
    """The check's data, read lazily and streamed per sheet."""

    def __init__(self, inp: Dict[str, Any], any_thread: bool = False) -> None:
        """any_thread: the connections may be used from one thread after another, never at once (a streamed
        response's generator, whose steps the server runs on its worker threads)."""
        self.inp = inp
        self.run_id = int(inp["run"]["id"])
        self.job = f"RUN{self.run_id}"
        self.cov = _con(inp["db"], any_thread) if inp.get("db") and os.path.exists(inp["db"]) else None
        self.sp = sqlite3.connect(inp["spill"], check_same_thread=not any_thread)
        self.sp.row_factory = sqlite3.Row
        self.rules = _rules()
        self.el_rules = element_rules()
        self.fixes = {r["fix_id"]: dict(r) for r in self.sp.execute("SELECT * FROM fx")}
        self.schema_status: Dict[Any, int] = {}          # 07 Structured Data rows per validation status, as written
        self.fix_of_rule: Dict[str, Dict[str, Any]] = {}
        for f in sorted(self.fixes.values(), key=lambda f: SEV_ORDER.index(f["severity"]) if f["severity"] in SEV_ORDER else 9):
            self.fix_of_rule.setdefault(f["rule"], f)
        self.universe = int(self.sp.execute("SELECT count(*) FROM pg").fetchone()[0] or 0)
        self.dup_ids: Dict[Tuple[str, str], str] = {}

    def close(self) -> None:
        if self.cov is not None:
            self.cov.close()
        self.sp.close()

    def cov_has(self, table: str) -> bool:
        return self.cov is not None and _has(self.cov, table)

    def page_findings(self, url: str) -> Dict[str, List[Tuple[str, str, str, int]]]:
        out: Dict[str, List[Tuple[str, str, str, int]]] = defaultdict(list)
        for r in self.sp.execute("SELECT rule, severity, value, subject, fix_id FROM f WHERE page_url = ?", (url,)):
            out[r["rule"]].append((r["severity"], r["value"] or "", r["subject"] or "", r["fix_id"]))
        return out

    def recommendation(self, rule: str, fix_id: Optional[int] = None) -> str:
        f = self.fixes.get(fix_id) if fix_id else self.fix_of_rule.get(rule)
        if f and f.get("fix"):
            return f["fix"]
        r = self.rules.get(rule)
        return re.sub(r"\{[a-z_]+\}", "this", r.fix) if r else ""

    def expected(self, rule: str, fix_id: Optional[int] = None) -> str:
        f = self.fixes.get(fix_id) if fix_id else self.fix_of_rule.get(rule)
        if f and f.get("verify"):
            return f["verify"]
        r = self.rules.get(rule)
        return re.sub(r"\{[a-z_]+\}", "this", r.verify) if r else ""

    def element_status(self, found: Dict[str, List[Tuple[str, str, str, int]]], element: str,
                       only: Optional[Sequence[str]] = None) -> Tuple[str, str, str, str]:
        """(status, severity label, issue text, recommendation) of one element on one page from its findings."""
        hits = [(rule, x) for rule in (only or self.el_rules.get(element, ())) for x in found.get(rule, ())]
        if not hits:
            return PASS, "", "", "No action"
        hits.sort(key=lambda h: SEV_ORDER.index(h[1][0]) if h[1][0] in SEV_ORDER else 9)
        rule, (sev, value, _s, fix_id) = hits[0]
        issue = "; ".join(f"{r}: {v[:200]}" if v else r for r, (s, v, _x, _f) in hits[:5])
        return STATUS_OF_SEVERITY.get(sev, REVIEW), SEV_LABEL.get(sev, sev), issue, self.recommendation(rule, fix_id)

    def elements(self) -> Iterator[Tuple[str, Optional[Dict[str, Any]]]]:
        if not self.cov_has("qc_seo_elements"):
            return
        for r in self.cov.execute("SELECT page_url, data FROM qc_seo_elements WHERE job_id = ? ORDER BY page_url",
                                  (self.job,)):
            try:
                yield r["page_url"], json.loads(r["data"]) if r["data"] else None
            except ValueError:
                yield r["page_url"], None

    def seo_pages(self) -> Dict[str, Dict[str, Any]]:
        if not self.cov_has("on_page_seo_pages"):
            return {}
        return {r["source_page_url"]: dict(r) for r in
                self.cov.execute("SELECT * FROM on_page_seo_pages WHERE job_id = ?", (self.job,))}


# ------------------------------------------------------------------------------------------------ duplicates
DUP_KINDS = (("T", "Title", "title", "TITLE_DUPLICATE",
              "Give each page its own title that says what is on that page."),
             ("D", "Meta description", "meta_description", "DESCRIPTION_DUPLICATE",
              "Write a description for each page from its own content."),
             ("H", "H1", "h1_text", "H1_DUPLICATE", "Give each page a main heading about that page."),
             ("C", "Canonical target", "canonical_href", None,
              "Several pages name the same canonical: fine for variants of one page; otherwise point each page at itself."),
             ("X", "Content (same text)", "content_hash", "CONTENT_DUPLICATE",
              "Merge the pages, or make one the canonical of the others, or give each its own content."))


def duplicate_groups(d: _Data) -> List[List[Any]]:
    """Duplicate groups: title, description, H1, canonical target, identical content, identical image file (SHA-256)
    and the same address written differently. Each with its value, count and every affected URL (first 50 listed in
    the cell, the count is exact)."""
    out: List[List[Any]] = []
    rules = d.rules
    if d.cov_has("on_page_seo_pages"):
        for code, label, col, rule, advice in DUP_KINDS:
            q = f"""SELECT {col} AS v, count(*) AS n FROM on_page_seo_pages
                    WHERE job_id = ? AND {col} IS NOT NULL AND trim({col}) <> '' GROUP BY {col} HAVING count(*) > 1
                    ORDER BY n DESC, v"""
            for k, g in enumerate(d.cov.execute(q, (d.job,)).fetchall(), 1):
                gid = f"{code}-{k:04d}"
                d.dup_ids[(code, g["v"])] = gid
                urls = [u[0] for u in d.cov.execute(
                    f"SELECT source_page_url FROM on_page_seo_pages WHERE job_id = ? AND {col} = ? ORDER BY 1 LIMIT 51",
                    (d.job, g["v"]))]
                found = rule is not None and d.sp.execute("SELECT 1 FROM f WHERE rule = ? LIMIT 1", (rule,)).fetchone()
                status = (STATUS_OF_SEVERITY.get(rules[rule].severity, REVIEW) if found else REVIEW) if rule else INFO
                out.append([gid, label, g["v"] if code != "X" else f"content fingerprint {str(g['v'])[:16]}", g["n"],
                            _listed(urls, g["n"]), rule or "", status, advice])
    if d.cov_has("on_page_image_validation_cache") and d.cov_has("on_page_image_relationships"):
        groups: Dict[str, List[str]] = defaultdict(list)
        for r in d.cov.execute("""SELECT normalized_url, image_facts FROM on_page_image_validation_cache
                                  WHERE job_id = ? AND image_facts IS NOT NULL AND image_facts <> ''""", (d.job,)):
            try:
                h = (json.loads(r["image_facts"]) or {}).get("sha256")
            except (ValueError, AttributeError):
                h = None
            if h:
                groups[h].append(r["normalized_url"])
        k = 0
        for h, imgs in sorted(groups.items(), key=lambda x: (-len(x[1]), x[0])):
            if len(imgs) < 2:
                continue
            k += 1
            out.append([f"I-{k:04d}", "Image file (same bytes, different address)", f"sha256 {h[:16]}", len(imgs),
                        _listed(sorted(imgs), len(imgs)), "", INFO,
                        "The same image file is served from several addresses: use one address so it is cached once."])
    keys: Dict[str, List[str]] = defaultdict(list)
    for (u,) in d.sp.execute("SELECT url FROM pg ORDER BY url"):
        keys[url_key(u)].append(u)
    k = 0
    for key, urls in sorted(keys.items()):
        if len(urls) > 1:
            k += 1
            out.append([f"U-{k:04d}", "URL (same address written differently)", key, len(urls), _listed(urls, len(urls)),
                        "", REVIEW, "Link to one form of the address and redirect the others to it."])
    return out


def _listed(urls: List[str], n: int) -> str:
    shown = urls[:50]
    more = n - len(shown)
    return "\n".join(shown) + (f"\n… and {more:,} more" if more > 0 else "")


# ------------------------------------------------------------------------------------------------ sheet rows
def _present(x: Dict[str, Any]) -> Optional[str]:
    """The element's text; EMPTY when it is there with no text (an empty <title> is not a missing one); None: missing."""
    if not x.get("present"):
        return None
    return x.get("text") or "EMPTY"


META_HEADER = ["Page", "Element type", "Attribute", "Actual value", "Occurrence count", "Character count",
               "Source location", "Duplicate group", "Validation status", "Severity", "Issue", "Recommendation"]
META_WIDTHS = [60, 18, 22, 60, 10, 10, 16, 12, 12, 10, 50, 60]


def meta_rows(d: _Data) -> Iterator[List[Any]]:
    seo = d.seo_pages()
    for url, el in d.elements():
        if el is None:
            yield [url, "Page", "", NOT_RECORDED, None, None, "", "", NOT_RECORDED, "", "extraction failed on this page", ""]
            continue
        found = d.page_findings(url)
        sp = seo.get(url) or {}

        def row(kind, attr, value, count, where, element, dup="", optional=False, only=None, url=url, found=found):
            if value in (None, "") and not optional:
                value = "MISSING"
            st, sev, issue, rec = d.element_status(found, element, only) if element else (INFO, "", "", "Optional")
            if element and st == PASS and optional and value in (None, ""):
                st, rec = INFO, "Optional"
            chars = (0 if value == "EMPTY" else len(value)) if isinstance(value, str) and value not in ("MISSING", NOT_RECORDED) else None
            return [url, kind, attr, value if value is not None else "", count, chars, where, dup, st, sev, issue, rec]

        t = el.get("title") or {}
        yield row("Title", "<title>", _present(t), t.get("count", 0), "head", "title",
                  d.dup_ids.get(("T", sp.get("title") or ""), ""))
        ds = el.get("description") or {}
        yield row("Meta description", 'meta name="description"', _present(ds), ds.get("count", 0), "head", "description",
                  d.dup_ids.get(("D", sp.get("meta_description") or ""), ""))
        m = el.get("meta") or {}
        if m.get("keywords"):
            yield row("Meta keywords", 'meta name="keywords"', m["keywords"], 1, "head", None, optional=True)
        cans = el.get("canonicals") or []
        if not cans:
            yield row("Canonical", 'link rel="canonical"', None, 0, "", "canonical")
        for cn in cans:
            yield row("Canonical", 'link rel="canonical"', cn.get("href"), len(cans),
                      f"{cn.get('where', '')} line {cn.get('line', '')}".strip(), "canonical",
                      d.dup_ids.get(("C", sp.get("canonical_href") or ""), ""))
        for rb in el.get("robots_meta") or []:
            yield row("Meta robots", f'meta name="{rb.get("name")}"', ", ".join(rb.get("directives") or []) or "(empty)",
                      len(el.get("robots_meta") or []), rb.get("where", ""), "robots")
        if sp.get("x_robots_tag"):
            yield row("X-Robots-Tag", "HTTP header", sp["x_robots_tag"], 1, "HTTP header", "robots")
        yield row("Viewport", 'meta name="viewport"', m.get("viewport") if "meta" in el else sp.get("has_viewport") and "present",
                  1 if (m.get("viewport") or sp.get("has_viewport")) else 0, "head", "viewport")
        yield row("HTML lang", "<html lang>", el.get("html_lang"), 1 if el.get("html_lang") else 0, "html", "lang")
        for h in el.get("hreflang") or []:
            yield row("Hreflang", f'hreflang="{h.get("lang")}"', h.get("href"), len(el.get("hreflang") or []), "head", "hreflang")
        for a in el.get("alternates") or []:
            yield row("Alternate", f'rel="alternate" {a.get("media") or a.get("type") or ""}'.strip(), a.get("href"), 1,
                      f"{a.get('where', '')} line {a.get('line', '')}".strip(), "mobile" if a.get("media") else None,
                      optional=True)
        for k2, v in (m.get("og") or {}).items():
            yield row("Open Graph", k2, v, 1, "head", "og" if k2 == "og:image" else None, optional=True)
        for k2, v in (m.get("twitter") or {}).items():
            yield row("Twitter card", k2, v, 1, "head", None, optional=True)
        head = el.get("head")
        if head is None:
            yield [url, "Head tags", "charset, author, favicon, hints", NOT_RECORDED, None, None, "", "", NOT_RECORDED, "",
                   "this page was read before QC kept these tags (extraction v5)", "Run the check again to record them"]
        else:
            yield row("Charset", "meta charset", head.get("charset") or (sp.get("header_charset") and
                                                                           f"{sp['header_charset']} (HTTP header)"),
                      1 if head.get("charset") else 0, "head", None, optional=not bool(sp.get("has_charset") is not None))
            if head.get("content_language"):
                yield row("Content language", 'http-equiv="content-language"', head["content_language"], 1, "head", None,
                          optional=True)
            for name, v in (head.get("names") or {}).items():
                yield row("Meta", f'meta name="{name}"', v, 1, "head", None, optional=True)
            for ic in head.get("icons") or []:
                yield row("Favicon", f'link rel="{ic.get("rel")}"', ic.get("href"), len(head.get("icons") or []), "head",
                          None, optional=True)
            if not head.get("icons"):
                yield [url, "Favicon", 'link rel="icon"', "MISSING", 0, None, "head", "", INFO, "", "",
                       "Optional: browsers also ask for /favicon.ico"]
            if head.get("manifest"):
                yield row("Manifest", 'link rel="manifest"', head["manifest"], 1, "head", None, optional=True)
            for hn in head.get("hints") or []:
                yield row("Resource hint", f'link rel="{hn.get("rel")}"' + (f' as="{hn["as"]}"' if hn.get("as") else ""),
                          hn.get("href"), 1, "head", None, optional=True)
        for o in m.get("other") or []:
            yield [url, "Other meta", f'meta name="{o.get("name")}"', "(empty)" if o.get("empty") else
                   f"(value not kept: {o.get('chars', 0)} characters)", 1, o.get("chars"), "head", "", INFO, "", "", "Optional"]
        st, sev, issue, rec = d.element_status(found, "head")
        if st != PASS:
            yield [url, "Head values", "unfilled template value / meta refresh", "", None, None, "head", "", st, sev, issue, rec]


HEAD_HEADER = ["Page", "Heading tag", "Actual heading value", "Count of this tag on the page", "Sequence", "Level",
               "Character count", "Word count", "Empty heading", "Text from image alt", "Duplicate heading (on the page)",
               "Duplicate H1 group", "Hierarchy", "Visibility", "DOM location", "Status", "Severity", "Issue",
               "Recommendation"]
HEAD_WIDTHS = [60, 8, 60, 10, 9, 7, 10, 9, 9, 9, 12, 12, 22, 18, 12, 12, 10, 50, 60]


def heading_rows(d: _Data) -> Iterator[List[Any]]:
    seo = d.seo_pages()
    for url, el in d.elements():
        if el is None:
            continue
        found = d.page_findings(url)
        hs = el.get("headings") or []
        per_level = Counter(h["level"] for h in hs)
        texts = Counter((h.get("text") or "").strip().lower() for h in hs if (h.get("text") or "").strip())
        h1_status = d.element_status(found, "h1")
        h1_group = d.dup_ids.get(("H", (seo.get(url) or {}).get("h1_text") or ""), "")
        if not per_level.get(1):
            yield [url, "H1", "NULL", 0, None, 1, None, None, "", "", "", "", "no H1 on the page", "", "",
                   *h1_status[:2], h1_status[2], h1_status[3] if h1_status[0] != PASS else "Add one main heading (H1)"]
        prev = 0
        skip_status = d.element_status(found, "headings", ("HEADING_LEVEL_SKIPPED",))
        q_found = found.get("QUESTION_HEADING_NO_ANSWER") or []
        for h in hs:
            text = h.get("text") or ""
            lvl = h["level"]
            hier = "OK" if not prev or lvl <= prev + 1 else f"skips from H{prev} to H{lvl}"
            if lvl == 1:
                st, sev, issue, rec = h1_status
            elif hier != "OK" and skip_status[0] != PASS:
                st, sev, issue, rec = skip_status
            elif text and any(text[:60].lower() in (v or "").lower() for _s, v, _x, _f in q_found):
                st, sev, issue, rec = d.element_status(found, "headings", ("QUESTION_HEADING_NO_ANSWER",))
            else:
                st, sev, issue, rec = PASS, "", "", "No action"
            prev = lvl
            yield [url, f"H{lvl}", text if text else "EMPTY", per_level[lvl], h.get("pos"), lvl, len(text), _words(text),
                   "yes" if h.get("empty") else "no", "yes" if h.get("from_alt") else "no",
                   "yes" if text and texts[text.strip().lower()] > 1 else "no", h1_group if lvl == 1 else "", hier,
                   "not checked (server HTML)", f"line {h.get('line')}" if h.get("line") else "", st, sev, issue, rec]
        if "headings" in (el.get("truncated") or []):
            yield [url, "", "… more headings than QC keeps (200): the rest aren't listed", None, None, None, None, None,
                   "", "", "", "", "", "", "", INFO, "", "", ""]


IMG_HEADER = ["Page", "Image URL", "Resolved URL", "Placement", "Internal / external", "Alt text", "Alt-text quality",
              "Width (attribute)", "Height (attribute)", "Loading", "Occurrences on the page", "Location", "HTTP status",
              "Status bucket", "Content type", "File size (bytes)", "Format", "Pixel width", "Pixel height",
              "Fingerprint (SHA-256)", "Image issue", "Status", "Recommendation", "Title attribute", "Decoding",
              "Fetch priority", "Sizes"]
IMG_WIDTHS = [60, 60, 60, 12, 10, 40, 22, 9, 9, 9, 9, 24, 8, 12, 16, 12, 8, 9, 9, 20, 30, 12, 60, 40, 9, 9, 30]
IMG_ATTRS = ("title_attr", "decoding", "fetchpriority", "sizes")   # kept since extraction of link / image attributes
_GENERIC_ALT = {"image", "img", "photo", "picture", "pic", "banner", "logo", "icon", "untitled", "placeholder", "default"}


def _num(v: Any) -> Any:
    """A whole number kept as text in coverage.db (width, status, counts) as a number, so Excel sorts and filters it."""
    if isinstance(v, str) and v.strip().isdigit() and len(v.strip()) < 16:
        return int(v.strip())
    return v


def alt_quality(present: Any, alt: str) -> Tuple[str, str]:
    from qc6 import seo_extract
    from qc6.seo_checks import ALT_MAX
    if present in (0, False, None) and not alt:
        return "missing", FAIL
    a = (alt or "").strip()
    if not a:
        return "empty (decorative)", PASS
    if seo_extract.filename_like(a):
        return "file name", REVIEW
    if len(a) > ALT_MAX:
        return f"over {ALT_MAX} characters", REVIEW
    if a.lower() in _GENERIC_ALT:
        return "generic word", REVIEW
    return "descriptive", PASS


def _img_attrs(r: Any, kept: bool, tag: bool) -> List[Any]:
    """title / decoding / fetchpriority / sizes of the image's <img>: NOT RECORDED in a crawl file made before they
    were kept; blank for a picture that isn't an <img> (og:image, CSS, JSON-LD), which has no such attributes."""
    if not kept:
        return [NOT_RECORDED] * len(IMG_ATTRS)
    return [r[a] or "" for a in IMG_ATTRS] if tag else [None] * len(IMG_ATTRS)


def image_rows(d: _Data) -> Iterator[List[Any]]:
    if not (d.cov_has("on_page_image_relationships") and d.cov_has("on_page_image_validation_cache")):
        return
    cols = {r[1] for r in d.cov.execute("PRAGMA table_info(on_page_image_validation_cache)")}
    facts = "c.image_facts" if "image_facts" in cols else "NULL"
    issue = "c.image_issue" if "image_issue" in cols else "NULL"
    length = "c.content_length" if "content_length" in cols else "NULL"
    rcols = {r[1] for r in d.cov.execute("PRAGMA table_info(on_page_image_relationships)")}
    kept = all(a in rcols for a in IMG_ATTRS)          # an older crawl file: the attributes weren't recorded
    attrs = ", ".join(f"r.{a}" if kept else f"NULL AS {a}" for a in IMG_ATTRS)
    for r in d.cov.execute(f"""SELECT r.source_page_url, r.image_url, r.normalized_image_url, r.attribute_source,
                                      r.internal_external, r.alt_present, r.alt_text, r.width, r.height, r.loading, {attrs},
                                      r.occurrence_count, r.representative_location, c.http_status, c.status_bucket,
                                      c.content_type, {length} AS content_length, {facts} AS facts, {issue} AS issue
                               FROM on_page_image_relationships r LEFT JOIN on_page_image_validation_cache c
                                 ON c.job_id = r.job_id AND c.normalized_url = r.normalized_image_url
                               WHERE r.job_id = ? ORDER BY r.source_page_url, r.id""", (d.job,)):
        try:
            f = json.loads(r["facts"]) if r["facts"] else {}
        except ValueError:
            f = {}
        # alt text and width/height belong to an <img> tag (the engine's own rule, on_page_issue_rules): an address
        # used only in og:image, JSON-LD, CSS or a <source> has neither, so they are not applicable there
        sources = [a for a in str(r["attribute_source"] or "").split("|") if a]
        tag = any(a.startswith("img.") and not a.endswith("srcset") for a in sources)
        q, st = alt_quality(r["alt_present"], r["alt_text"] or "") if tag else ("N/A (not an <img> tag)", INFO)
        bucket = (r["status_bucket"] or "").lower()
        broken = bool(r["http_status"] and int(r["http_status"]) >= 400) or "broken" in bucket or "error" in bucket
        rec = "No action" if st != INFO else "Loads; nothing else is checked for an address used outside an <img> tag"
        if broken:
            st, rec = FAIL, "Fix or replace the image address: it doesn't load."
        elif r["issue"]:
            st, rec = (REVIEW if st == PASS else st), f"Check the image: {r['issue']}"
        elif q == "missing":
            rec = d.recommendation("IMAGE_ALT_MISSING")
        elif st == REVIEW:
            rec = "Describe what the image shows (alt text)."
        if tag and (not r["width"] or not r["height"]):
            if st == PASS:
                st = REVIEW
                rec = "Give the image width and height attributes, so the page doesn't shift while it loads."
        yield [r["source_page_url"], r["image_url"], r["normalized_image_url"], r["attribute_source"], r["internal_external"],
               (r["alt_text"] if r["alt_present"] not in (0, None) else "MISSING") if tag else NA, q, _num(r["width"]),
               _num(r["height"]), r["loading"], _num(r["occurrence_count"]), r["representative_location"],
               _num(r["http_status"]), r["status_bucket"], r["content_type"], _num(f.get("file_bytes") or r["content_length"]), f.get("format"), f.get("width"), f.get("height"),
               (f.get("sha256") or "")[:64] or None, r["issue"] or "", st, rec, *_img_attrs(r, kept, tag)]


LINK_HEADER = ["Source page", "Destination", "Resolved URL", "Internal / external", "Anchor text", "Anchor length",
               "Rel", "Follow", "Sponsored", "UGC", "Link type", "Occurrences on the page", "Location", "HTTP status",
               "Status bucket", "Final URL", "Redirects", "Redirect chain", "Status", "Issue", "Recommendation",
               "Title attribute", "Target"]
LINK_WIDTHS = [60, 60, 60, 10, 40, 8, 16, 8, 8, 8, 12, 9, 24, 8, 12, 60, 8, 60, 12, 30, 60, 40, 10]
# More links than one sheet holds (owner decision): the sheet lists only the links with a problem, and every link is
# in the links CSV (links_csv; the API's seo/data-links.csv). Checks whose links fit keep every link in the sheet.
LINKS_IN_SHEET = SHEET_MAX_ROWS - 1
LINK_PROBLEM_STATES = frozenset({FAIL, WARNING, REVIEW})
_LINK_STATUS = LINK_HEADER.index("Status")
_LINK_WHERE = "r.job_id = ? AND r.found_url_scope IN ('INTERNAL', 'EXTERNAL')"


def link_rows(d: _Data) -> Iterator[List[Any]]:
    if not (d.cov_has("on_page_link_relationships") and d.cov_has("on_page_validation_cache")):
        return
    from qc6.seo_checks import _VAGUE
    rcols = {r[1] for r in d.cov.execute("PRAGMA table_info(on_page_link_relationships)")}
    kept = "link_title" in rcols and "link_target" in rcols   # an older crawl file: the attributes weren't recorded
    attrs = "r.link_title, r.link_target" if kept else "NULL AS link_title, NULL AS link_target"
    for r in d.cov.execute(f"""SELECT r.source_page_url, r.found_url, r.normalized_found_url, r.found_url_scope,
                                     r.anchor_text, r.rel, r.link_types, r.occurrence_count, r.representative_location, {attrs},
                                     c.http_status, c.status_bucket, c.final_url, c.redirect_count, c.redirect_chain
                              FROM on_page_link_relationships r LEFT JOIN on_page_validation_cache c
                                ON c.job_id = r.job_id AND c.normalized_url = r.normalized_found_url
                              WHERE {_LINK_WHERE}
                              ORDER BY r.source_page_url, r.id""", (d.job,)):
        rel = (r["rel"] or "").lower().split()
        anchor = (r["anchor_text"] or "").strip()
        status = r["http_status"]
        scope = (r["found_url_scope"] or "").lower()
        st, issue, rec = PASS, "", "No action"
        if status is not None and int(status) >= 400:
            st, issue, rec = FAIL, f"broken ({status})", d.recommendation("BROKEN_LINK") or "Fix or remove the link."
        elif r["redirect_count"]:
            st, issue = WARNING, f"redirects ({r['redirect_count']})"
            rec = d.recommendation("REDIRECTED_LINK") or "Link straight to the final address."
        elif scope == "internal" and not anchor:
            st, issue, rec = REVIEW, "no anchor text", "Give the link text that says where it goes."
        elif scope == "internal" and anchor.lower().strip(" .:›»→>") in _VAGUE:
            st, issue, rec = REVIEW, "generic anchor text", d.recommendation("ANCHOR_NOT_DESCRIPTIVE") or "Use descriptive link text."
        elif status is None:
            st, issue, rec = NA, "not checked", "The destination wasn't requested in this check."
        yield [r["source_page_url"], r["found_url"], r["normalized_found_url"], scope, anchor or "EMPTY", len(anchor),
               r["rel"] or "", "nofollow" if "nofollow" in rel else "follow", "yes" if "sponsored" in rel else "no",
               "yes" if "ugc" in rel else "no", r["link_types"] or "", _num(r["occurrence_count"]), r["representative_location"],
               _num(status), r["status_bucket"], r["final_url"], _num(r["redirect_count"]), r["redirect_chain"], st, issue, rec,
               *((r["link_title"] or "", r["link_target"] or "") if kept else (NOT_RECORDED, NOT_RECORDED))]


def link_count(d: _Data) -> int:
    """How many rows link_rows gives (0 when the check didn't record links)."""
    if not (d.cov_has("on_page_link_relationships") and d.cov_has("on_page_validation_cache")):
        return 0
    return d.cov.execute(f"SELECT count(*) FROM on_page_link_relationships r WHERE {_LINK_WHERE}", (d.job,)).fetchone()[0]


def problem_links(rows: Iterable[List[Any]]) -> Iterator[List[Any]]:
    return (r for r in rows if r[_LINK_STATUS] in LINK_PROBLEM_STATES)


def links_csv(inp: Dict[str, Any]) -> Iterator[bytes]:
    """Every link row (the 06 Link Details columns) as UTF-8 CSV with a byte-order mark, in chunks; cells are written
    with qc6.sheet_safe so a crawled value never starts a formula."""
    import io
    from qc6 import sheet_safe
    d = _Data(inp, any_thread=True)
    try:
        buf = io.StringIO()
        w = sheet_safe.writer(buf)
        buf.write("\ufeff")
        w.writerow(LINK_HEADER)
        for i, row in enumerate(link_rows(d), 1):
            w.writerow(["" if v is None else v for v in row])
            if i % 5000 == 0:
                yield buf.getvalue().encode("utf-8")
                buf.seek(0)
                buf.truncate()
        yield buf.getvalue().encode("utf-8")
    finally:
        d.close()


SCHEMA_HEADER = ["Page", "Block", "Format", "Schema type", "Property", "Actual property value", "Data type",
                 "Required status", "Validation status", "Severity", "Error", "Recommendation", "Original JSON-LD (block)"]
SCHEMA_WIDTHS = [60, 7, 10, 20, 30, 50, 9, 12, 12, 10, 40, 60, 60]


def _schema_problems(d: _Data) -> Dict[str, List[Tuple[str, str, str]]]:
    out: Dict[str, List[Tuple[str, str, str]]] = defaultdict(list)
    if not d.cov_has("qc_schema_checks"):
        return out
    for r in d.cov.execute("SELECT page_url, problems FROM qc_schema_checks WHERE job_id = ?", (d.job,)):
        for p in (r["problems"] or "").split(";"):
            m = _SCHEMA_PROBLEM.match(p)
            if m:
                out[r["page_url"]].append((m.group(1), m.group(2), m.group(3).strip()))
    return out


def _tally(rows: Iterable[List[Any]], col: int, into: Dict[Any, int]) -> Iterator[List[Any]]:
    """The rows unchanged, counting the values of one column as they are written (the summary's stored values)."""
    for row in rows:
        into[row[col]] = into.get(row[col], 0) + 1
        yield row


def schema_rows(d: _Data) -> Iterator[List[Any]]:
    probs = _schema_problems(d)
    for url, el in d.elements():
        if el is None:
            continue
        s = el.get("structured") or {}
        found = d.page_findings(url)
        page_probs = probs.get(url, [])
        blocks_src = {b["block"]: b for b in s.get("jsonld_src") or []}
        values = s.get("jsonld_values")
        if values is None and s.get("jsonld"):
            for n in s["jsonld"]:
                for p in n.get("props") or []:
                    yield [url, None, "JSON-LD", ", ".join(n.get("types") or []), p, NOT_RECORDED, "", "", NOT_RECORDED,
                           "", "value not kept: page read before extraction v5", "Run the check again to record values", ""]
        shown_src = set()
        for v in values or []:
            t = (v.get("type") or "").split(", ")[0]
            prop = v["path"].split(".")[-1].split("[")[0]
            hit = next((p for p in page_probs if p[0] == t and p[1] == prop and p[2].lower() not in ("missing", "recommended")), None)
            if hit:
                st, sev, err, rec = d.element_status(found, "schema", ("SCHEMA_VALUE_INVALID",))
                st = st if st != PASS else WARNING
                err = f"{t}.{prop} {hit[2]}"
            else:
                st, sev, err, rec = PASS, "", "", "No action"
            src = ""
            if v["block"] not in shown_src:
                shown_src.add(v["block"])
                src = (blocks_src.get(v["block"]) or {}).get("text") or ""
            yield [url, v["block"], "JSON-LD", v.get("type") or "", v["path"], v.get("value") if v.get("value") is not None else "NULL",
                   v.get("kind"), "", st, sev, err, rec, src]
        for t, prop, what in page_probs:
            low = what.lower()
            if low not in ("missing", "recommended"):
                continue
            rule = "SCHEMA_FIELD_MISSING" if low == "missing" else "SCHEMA_RECOMMENDED_MISSING"
            st, sev, issue, rec = d.element_status(found, "schema", (rule,))
            if st == PASS:                       # the problem was recorded, its finding wasn't: still shown, as review
                st, rec = REVIEW, d.recommendation(rule)
            yield [url, None, "JSON-LD", t, prop, "MISSING", "", "required" if low == "missing" else "recommended", st,
                   sev, f"{t}.{prop} {low}", rec, ""]
        for b in s.get("jsonld_src") or []:
            if b.get("error"):
                st, sev, issue, rec = d.element_status(found, "schema", ("SCHEMA_JSON_INVALID",))
                yield [url, b["block"], "JSON-LD", "", "", "INVALID JSON", "", "", FAIL if st == PASS else st, sev,
                       b["error"], rec if st != PASS else d.recommendation("SCHEMA_JSON_INVALID"), b.get("text") or ""]
        if values is None and s.get("jsonld_invalid"):
            yield [url, None, "JSON-LD", "", "", "INVALID JSON", "", "", FAIL, "", f"{s['jsonld_invalid']} block(s) not valid JSON",
                   d.recommendation("SCHEMA_JSON_INVALID"), ""]
        for it in s.get("microdata") or []:
            yield [url, None, "Microdata", it.get("itemtype") or "", ", ".join(s.get("microdata_props") or [])[:500],
                   "(values not kept)", "", "", INFO, "", "", "", ""]
        for it in s.get("rdfa") or []:
            yield [url, None, "RDFa", it.get("typeof") or "", ", ".join(s.get("rdfa_props") or [])[:500],
                   "(values not kept)", "", "", INFO, "", "", "", ""]
        if "jsonld_values" in (el.get("truncated") or []) or "jsonld_src" in (el.get("truncated") or []):
            yield [url, None, "JSON-LD", "", "", "… more values than QC keeps (300 values, 20,000 characters of source)",
                   "", "", INFO, "", "", "", ""]


ISSUE_HEADER = ["Page", "Rule ID", "Issue", "Category", "Severity", "Priority", "Actual value (evidence)", "Expected",
                "Recommended fix", "Why it matters", "Counts in score", "Fix status", "Basis"]
ISSUE_WIDTHS = [60, 26, 50, 14, 10, 16, 60, 50, 60, 50, 14, 18, 12]


def _score_dims() -> Dict[str, List[str]]:
    from qc6 import search_scorecard as SC
    dims: Dict[str, List[str]] = defaultdict(list)
    for dim, _key, _label, _w, rules in SC.AREAS:
        for r in rules:
            if dim.upper() not in dims[r]:
                dims[r].append(dim.upper())
    return dims


def issue_rows(d: _Data, which: str, counter: Dict[Tuple[str, str], int]) -> Iterator[List[Any]]:
    from qc6 import rule_basis
    dims = _score_dims()
    pages_of: Dict[int, int] = dict(d.sp.execute("SELECT fix_id, count(DISTINCT page_url) FROM f GROUP BY fix_id").fetchall())
    for r in d.sp.execute("SELECT page_url, rule, subject, severity, fix_id, value FROM f ORDER BY rule, page_url"):
        fx = d.fixes.get(r["fix_id"]) or {}
        rr = d.rules.get(r["rule"])
        cat = category(r["rule"], fx.get("dimension") or (rr.dimension if rr else ""))
        if issue_sheet_of(cat) != which:
            continue
        sev = r["severity"]
        counter[(cat, sev)] = counter.get((cat, sev), 0) + 1
        pr = priority(r["rule"], sev, pages_of.get(r["fix_id"], 1), d.universe)
        yield [r["page_url"], r["rule"], fx.get("title") or (rr.title if rr else r["rule"]), cat, SEV_LABEL.get(sev, sev),
               PRIORITY_TEXT[pr], r["value"] or r["subject"] or "", d.expected(r["rule"], r["fix_id"]),
               d.recommendation(r["rule"], r["fix_id"]), fx.get("why") or "", ", ".join(dims.get(r["rule"], [])) or "no",
               QC_FIX_STATE.get(fx.get("status") or "", fx.get("status") or ""), rule_basis.basis(r["rule"])]


FIX_HEADER = ["Priority rank", "Priority", "Example page", "Pages affected", "Rule ID", "Issue title", "Category",
              "Severity", "Actual value (example)", "Expected", "Recommended fix", "Suggested owner", "Estimated effort",
              "Business impact", "Status", "Revalidation status"]
FIX_WIDTHS = [8, 16, 60, 9, 26, 50, 14, 10, 50, 50, 60, 16, 24, 30, 24, 30]


def fix_list(d: _Data) -> List[Dict[str, Any]]:
    stats = {r[0]: (r[1], r[2]) for r in d.sp.execute(
        "SELECT fix_id, count(DISTINCT page_url), min(page_url) FROM f GROUP BY fix_id")}
    examples = {r[0]: r[1] for r in d.sp.execute(
        "SELECT fix_id, value FROM f WHERE value <> '' GROUP BY fix_id")}
    out = []
    for fid, fx in d.fixes.items():
        pages, first = stats.get(fid, (0, None))
        rr = d.rules.get(fx["rule"])
        cat = category(fx["rule"], fx.get("dimension") or (rr.dimension if rr else ""))
        pr = priority(fx["rule"], fx["severity"], pages, d.universe)
        out.append({**fx, "pages": pages, "example": fx.get("example_url") or first, "category": cat, "priority": pr,
                    "value": examples.get(fid, "")})
    out.sort(key=lambda f: (PRIORITIES.index(f["priority"]), SEV_ORDER.index(f["severity"]) if f["severity"] in SEV_ORDER else 9,
                            -f["pages"], f["rule"], f["fix_id"]))
    return out


def revalidation(fx: Dict[str, Any], run_id: int) -> str:
    if fx.get("regressed"):
        return "Came back after it was fixed"
    s = fx.get("status")
    if s == "verified":
        return "Fixed: a later check confirmed it"
    if s == "fixed_pending_check":
        return "Marked fixed: the next check will confirm"
    if fx.get("first_seen_run") and int(fx["first_seen_run"]) < run_id:
        return "Still found in this check"
    return "New in this check"


def fix_rows(fixes: List[Dict[str, Any]], d: _Data) -> Iterator[List[Any]]:
    for k, f in enumerate(fixes, 1):
        yield [k, PRIORITY_TEXT[f["priority"]], f["example"], f["pages"], f["rule"], f.get("title") or f["rule"],
               f["category"], SEV_LABEL.get(f["severity"], f["severity"]), f["value"], f.get("verify") or d.expected(f["rule"]),
               f.get("fix") or d.recommendation(f["rule"]), owner(f.get("dimension") or "", f["category"]),
               effort(f.get("scope") or "", f["pages"]), impact(f["priority"], f["pages"]),
               QC_FIX_STATE.get(f.get("status") or "", f.get("status") or ""), revalidation(f, d.run_id)]


PAGE_HEADER = ["Page", "Final URL", "HTTP status", "Redirect status", "Page type", "Page language", "Title",
               "Meta description", "H1", "H1 count", "Canonical", "Robots", "Indexability", "Word count", "Image count",
               "Internal links", "External links", "Schema types", "Total issues", "Highest severity", "Top priority",
               "SEO score", "GEO score", "AEO score"]
PAGE_WIDTHS = [60, 60, 8, 14, 16, 8, 50, 60, 50, 7, 60, 20, 14, 9, 9, 9, 9, 30, 9, 12, 16, 9, 9, 9]


def page_scores(d: _Data) -> Dict[str, Dict[str, Optional[float]]]:
    """Each page's own SEO / GEO / AEO score, by the scorecard's method restricted to that page: the page-level rules
    judged on the page (pass 100 / fail 0), severity-weighted per area, area-weighted per score. Rules about the whole
    site or host, and rules that apply only to some pages' content, are left out. None: nothing judged on the page."""
    from qc6 import search_scorecard as SC, seo_status
    from qc6.domain.rule_checkers import CHECKERS, RULE_CHECKER
    bulk = seo_status._read_record_bulk(d.inp["db"], SC.SCORED_RULES) if d.inp.get("db") else None
    if not bulk:
        return {}
    from qc6 import answer_checks
    skip = set(answer_checks.APPLIES)
    page_level = {r for r in SC.SCORED_RULES if r not in skip and r in RULE_CHECKER
                  and getattr(CHECKERS.get(RULE_CHECKER[r]), "level", "") in ("page", "page + device", "template")}
    modes, listed, outcomes = bulk["modes"], bulk["listed_by_rule"], bulk["outcomes"]
    failing: Dict[str, set] = defaultdict(set)
    for u, r in d.sp.execute("SELECT DISTINCT page_url, rule FROM f"):
        failing[u].add(r)
    out: Dict[str, Dict[str, Optional[float]]] = {}
    for (u,) in d.sp.execute("SELECT url FROM pg"):
        if outcomes.get(u):
            continue
        fails = failing.get(u, set())
        res: Dict[str, Optional[float]] = {}
        for dim in ("seo", "geo", "aeo"):
            num = den = 0.0
            for adim, _key, _label, weight, rules in SC.AREAS:
                if adim != dim:
                    continue
                a_num = a_den = 0.0
                for r in rules:
                    if r not in page_level:
                        continue
                    m = modes.get(r, "all")
                    judged = m == "all" or (m == "only" and u in listed.get(r, ())) or (m == "except" and u not in listed.get(r, ()))
                    if not judged and r not in fails:
                        continue
                    w = SC.WEIGHT.get(d.rules[r].severity, 0) if r in d.rules else 0
                    a_num += w * (0.0 if r in fails else 1.0)
                    a_den += w
                if a_den:
                    num += weight * (a_num / a_den)
                    den += weight
            res[dim] = round(100 * num / den, 1) if den else None
        out[u] = res
    return out


def page_rows(d: _Data) -> Iterator[List[Any]]:
    seo = d.seo_pages()
    src = {}
    if d.cov_has("on_page_source_pages"):
        src = {r["source_page_url"]: dict(r) for r in d.cov.execute(
            "SELECT source_page_url, redirect_count, page_type, language FROM on_page_source_pages WHERE job_id = ?", (d.job,))}
    images: Dict[str, int] = {}
    if d.cov_has("on_page_image_relationships"):       # <img> tags only, as in 05 Image Details
        for u, a in d.cov.execute("SELECT source_page_url, attribute_source FROM on_page_image_relationships WHERE job_id = ?",
                                  (d.job,)):
            if any(x.startswith("img.") and not x.endswith("srcset") for x in str(a or "").split("|")):
                images[u] = images.get(u, 0) + 1
    counts = {r[0]: (r[1], r[2]) for r in d.sp.execute(
        """SELECT page_url, count(*), min(CASE severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2
                                               ELSE 3 END) FROM f GROUP BY page_url""")}
    prio_of: Dict[str, str] = {}
    fixes = fix_list(d)
    pr_by_fix = {f["fix_id"]: f["priority"] for f in fixes}
    for u, fid in d.sp.execute("SELECT page_url, fix_id FROM f"):
        p = pr_by_fix.get(fid, "P3")
        if u not in prio_of or PRIORITIES.index(p) < PRIORITIES.index(prio_of[u]):
            prio_of[u] = p
    scores = page_scores(d)
    for r in d.sp.execute("SELECT url, http_status, final_url, title, template FROM pg ORDER BY url"):
        u = r["url"]
        sp, so = seo.get(u) or {}, src.get(u) or {}
        n, worst = counts.get(u, (0, None))
        st = r["http_status"]
        redirect = "redirected" if (so.get("redirect_count") or 0) > 0 or (st and 300 <= int(st) < 400) else "no redirect"
        sc = scores.get(u, {})
        robots = ", ".join(x for x in (sp.get("meta_robots"), sp.get("x_robots_tag") and f"X-Robots-Tag: {sp['x_robots_tag']}") if x)
        idx = sp.get("indexable")
        yield [u, r["final_url"] or sp.get("final_url"), st, redirect, r["template"] or so.get("page_type") or "",
               sp.get("html_lang") or so.get("language") or "", (sp.get("title") or "MISSING") if sp else (r["title"] or ""),
               sp.get("meta_description") if sp.get("meta_description") else ("MISSING" if sp else ""),
               sp.get("h1_text") if sp.get("h1_text") else ("NULL" if sp else ""), sp.get("h1_count"),
               sp.get("canonical_href") or ("MISSING" if sp else ""), robots,
               "" if idx is None else ("indexable" if idx else "not indexable"), sp.get("word_count"),
               images.get(u, 0) if d.cov_has("on_page_image_relationships") else None, sp.get("internal_links"), sp.get("external_links"), sp.get("schema_types") or "", n,
               SEV_LABEL[SEV_ORDER[worst]] if worst is not None else "", PRIORITY_TEXT.get(prio_of.get(u, ""), ""),
               sc.get("seo"), sc.get("geo"), sc.get("aeo")]


TECH_HEADER = ["Page", "Initial HTTP status", "Final HTTP status", "Final URL", "Redirects", "Redirect chain",
               "Content type", "Response time (ms)", "HTML size (bytes)", "HTML cut at QC's limit", "Crawl depth",
               "Found from", "Discovery source", "In sitemap", "robots.txt", "Meta robots", "X-Robots-Tag", "Indexable",
               "Canonical", "JavaScript rendering suspected", "Insecure resources", "Rendered in a browser",
               "Rendered DOM differences", "Crawl state", "Error"]
TECH_WIDTHS = [60, 8, 8, 60, 8, 60, 20, 10, 12, 8, 7, 60, 14, 40, 12, 20, 20, 10, 60, 10, 10, 10, 40, 12, 40]


def tech_rows(d: _Data) -> Iterator[List[Any]]:
    if not d.cov_has("on_page_source_pages"):
        return
    seo = d.seo_pages()
    rendered: Dict[str, List[str]] = defaultdict(list)
    diffs: Dict[str, str] = {}
    for v in d.sp.execute("SELECT page_url, device, status, rendered FROM vis"):
        rendered[v["page_url"]].append(f"{v['device']}: {v['status']}")
        try:
            rd = json.loads(v["rendered"] or "{}")
        except ValueError:
            rd = {}
        if rd:
            diffs[v["page_url"]] = ", ".join(f"{k}: {str(x)[:60]}" for k, x in list(rd.items())[:6])
    for r in d.cov.execute("SELECT * FROM on_page_source_pages WHERE job_id = ? ORDER BY source_page_url", (d.job,)):
        u = r["source_page_url"]
        sp = seo.get(u) or {}
        idx = sp.get("indexable")
        yield [u, r["initial_http_status"], r["http_status"], r["final_url"], r["redirect_count"], r["redirect_chain"],
               r["content_type"], r["response_time_ms"], r["html_bytes"], "yes" if r["html_truncated"] else "no",
               r["crawl_depth"], r["discovered_from"], r["discovery_source"], r["source_sitemap"] or "not in a sitemap",
               r["robots_status"], sp.get("meta_robots"), sp.get("x_robots_tag"),
               "" if idx is None else ("yes" if idx else "no"), sp.get("canonical_href"),
               "yes" if sp.get("js_rendering_suspected") else ("no" if sp else ""), sp.get("insecure_resources"),
               "; ".join(rendered.get(u, [])) or "not rendered (server HTML only)", diffs.get(u, ""),
               r["crawl_state"], r["error_message"] or r["error_type"] or ""]


PERF_HEADER = ["Page", "Device", "Visit status", "Metric", "Value", "Unit", "Rating", "Good up to", "Poor from",
               "Measurement source", "Measured at (UTC)", "Status"]


def perf_header() -> List[str]:
    """PERF_HEADER with the report's time zone in the 'Measured at' title."""
    return [f"Measured at ({timezones.label()})" if h == "Measured at (UTC)" else h for h in PERF_HEADER]
PERF_WIDTHS = [60, 9, 10, 8, 10, 6, 18, 10, 10, 30, 20, 10]


def perf_rows(d: _Data) -> Iterator[List[Any]]:
    for v in d.sp.execute("SELECT page_url, device, status, vitals, started_at FROM vis ORDER BY page_url, device"):
        try:
            vit = json.loads(v["vitals"] or "{}")
        except ValueError:
            vit = {}
        at = v["started_at"]
        for name, key, unit, good, poor in VITALS:
            x = vit.get(key)
            if x is None:
                yield [v["page_url"], v["device"], v["status"], name, None, unit, "not measured", good, poor,
                       "QC browser visit (lab)", at, NA]
                continue
            rating = "good" if x <= good else "needs improvement" if x < poor else "poor"
            yield [v["page_url"], v["device"], v["status"], name, round(float(x), 3), unit, rating, good, poor,
                   "QC browser visit (lab)", at, PASS if rating == "good" else WARNING if rating != "poor" else FAIL]


RULE_HEADER = ["Rule ID", "Title", "Severity", "Category", "Dimension", "Scope", "Scored in health score",
               "Checker", "Level", "Why it matters", "Fix", "How it is verified", "Ruleset IDs (C covered, P partly, N new)",
               "Basis"]
RULE_WIDTHS = [28, 60, 10, 14, 12, 10, 9, 18, 14, 60, 60, 50, 40, 12]


def rule_rows() -> Iterator[List[Any]]:
    from qc6 import rule_basis, ruleset_refs
    from qc6.domain.rule_checkers import CHECKERS, RULE_CHECKER
    from qc6.domain.score_scope import scored
    for code, r in sorted(_rules().items()):
        chk = RULE_CHECKER.get(code, "")
        plain = lambda s: re.sub(r"\{[a-z_]+\}", "…", s or "")  # noqa: E731
        yield [code, plain(r.title), SEV_LABEL.get(r.severity, r.severity), category(code, r.dimension), r.dimension,
               r.scope, "yes" if scored(code) else "no", chk,
               getattr(CHECKERS.get(chk), "level", "") if chk else "", plain(r.why), plain(r.fix), plain(r.verify),
               ", ".join(f"{a} ({b})" for a, b in ruleset_refs.REFS.get(code, ())), rule_basis.basis(code)]


DICTIONARY: Tuple[Tuple[str, str, str], ...] = (
    ("All sheets", "Status", "PASS: no finding of the rules about this element on this page. FAIL: a critical or high "
     "finding. WARNING: a medium finding. REVIEW: a low finding, or something a person should look at. INFO: optional, "
     "no rule asks for it. N/A: the rule doesn't apply here or the value wasn't checked. NOT RECORDED: the check didn't "
     "keep this value (e.g. read before QC kept it); never a pass."),
    ("All sheets", "MISSING / NULL", "The element isn't on the page. EMPTY: it is there with no text."),
    ("All sheets", "Severity", "The rule's own severity (critical, high, medium, low) from QC's rule registry."),
    ("All sheets", "Priority", "Fix priority, separate from severity. P0: blocks crawling or indexing (critical, or high "
     "and about indexing). P1: other high, or medium on at least 10 pages or 10 % of the check. P2: other medium. "
     "P3: low. P4: information only (e.g. AI crawler access)."),
    ("02 Page Inventory", "SEO / GEO / AEO score", "The page's own score by the scorecard's method, over the page-level "
     "rules judged on the page; blank: nothing judged there. Informational: the health score is unchanged."),
    ("03 Metadata Details", "Duplicate group", "The group on 15 Duplicate Analysis with the same value (T- title, "
     "D- description, C- canonical)."),
    ("03 Metadata Details", "Other meta", "Values of unrecognised meta tags aren't kept (they can be private-looking "
     "tokens): only the name and length."),
    ("04 Heading Details", "Visibility", "Whether a heading is hidden by CSS needs a browser: not checked on the server "
     "HTML."),
    ("04 Heading Details", "Hierarchy", "Descriptive: the status comes from the HEADING_LEVEL_SKIPPED finding."),
    ("05 Image Details", "Alt-text quality", "missing, empty (decorative on purpose), file name, over 100 characters, "
     "generic word, descriptive."),
    ("05 Image Details", "Pixel width / height, format, fingerprint", "From the image's own bytes when the image check "
     "read them (Image QC); blank otherwise."),
    ("05 Image Details", "Title attribute / Decoding / Fetch priority / Sizes", "The first non-empty value of the "
     "attribute on the image's <img> tags on the page; blank when none has it or the picture isn't an <img>; NOT "
     "RECORDED in a check made before these were kept. srcset candidates are rows of their own (Placement img.srcset)."),
    ("06 Link Details", "Status", "FAIL broken (4xx / 5xx), WARNING redirected, REVIEW internal link with no or generic "
     "anchor text, N/A destination not requested in this check."),
    ("06 Link Details", "Title attribute / Target", "The first non-empty title / target attribute of the link's tags on "
     "the page (as Rel); blank when none has it; NOT RECORDED in a check made before these were kept."),
    ("07 Structured Data", "Property", "The path inside the JSON-LD block (offers.price, author[0].name)."),
    ("07 Structured Data", "Original JSON-LD", "The block's original text, on its first row; up to 20,000 characters per "
     "page."),
    ("10-12 Issues", "One row per finding", "Each finding is on exactly one of the three sheets, by its category; "
     "'Counts in score' names the scores (SEO / GEO / AEO) its rule is part of."),
    ("14 Performance", "Rating", "Google's published Core Web Vitals thresholds (good up to / poor from). Lab values "
     "from QC's own browser visits of a sample of pages."),
    ("15 Duplicate Analysis", "Affected URLs", "The first 50 addresses; the count is exact."),
    ("16 Fix Priority", "Estimated effort / Suggested owner / Business impact", "Estimates from the rule's scope, "
     "category and reach, to sort the work; not measured."),
    ("16 Fix Priority", "Status", "QC's own fix status when the workbook was made; a dropdown for your tracking."),
    ("16 Fix Priority", "Revalidation status", "From QC's fix history: new, still found, marked fixed (the next check "
     "confirms), fixed (a later check confirmed), came back."),
    ("20 Pareto Analysis", "Findings / Pages affected", "Separate counts: one page with two findings of a rule is 2 "
     "findings and 1 page. Ranked by findings, ties by rule ID."),
    ("20 Pareto Analysis", "In the first 80 %", "Yes for the rules needed to reach 80 % of all findings (the cumulative "
     "share before the rule is under 80 %)."),
    ("21 Root Cause Analysis", "Basis", "Confirmed: QC grouped the findings by one shared value (the same broken address, "
     "the same duplicate text), so one change answers every page. Inferred: the rule is on at least 80 % (and 5) of a "
     "template's, folder's or the whole check's pages; a likely cause, not proven."),
    ("21 Root Cause Analysis", "Folder", "The address's first path segment (/blog/post is /blog/; /about is /)."),
    ("22 Pivot Summary", "Table", "Pre-aggregated counts, not Excel PivotTables: each row names the sheet and columns it "
     "counts, so it can be checked with a filter there."),
    ("23 Rule Coverage", "Eligible / Checked / Passed / Failed", "Every page of the check is in one state per rule: Failed "
     "(a finding), No answer or Not applicable (the page itself wasn't analysed), Passed (judged, no finding), Checker "
     "error, or Not checked (the rule didn't judge it). Not checked is never counted as passed."),
    ("23 Rule Coverage", "Coverage (%)", "Checked / (eligible − not applicable). Blank when nothing was eligible."),
    ("10-12 Issues, 17, 20", "Basis", "How the rule reaches its verdict (qc6.rule_basis). Measured: a quantity measured in "
     "this check against a stated threshold. Rule-based: a deterministic check of what the page contains. Heuristic: "
     "an estimate or a similarity judgement, a signal to review, not a proof. Not measurable / not checked are per page, "
     "in 23 Rule Coverage."),
    ("24 Reconciliation", "Database", "Counted in PostgreSQL when the workbook was made, independently of the sheets."),
)


def method_rows(inp: Dict[str, Any], counts: Dict[str, int]) -> List[List[Any]]:
    return [[x] for x in (
        "How this workbook is made",
        "1. Extract: every value comes from what the check recorded while it crawled (the page's server HTML, parsed once; "
        "the crawl's link and image records; QC's browser visits of a sample of pages). Nothing is fetched again.",
        "2. Analyse: an element's status is the findings of QC's rules about that element on that page, so every sheet "
        "agrees with the problems list and the other reports. No second set of thresholds.",
        "3. Recommend: the fix text of the rule's own problem (with the template or page it is about).",
        "Missing values say MISSING or NULL; values the check didn't keep say NOT RECORDED. Neither is ever shown as a pass.",
        "Pages rendered with JavaScript: the sheets read the server HTML; QC's browser visits (sample pages per template) "
        "are on 13 Technical Details and 14 Performance.",
        "The SEO, GEO and AEO scores are informational (QC's health score is unchanged): see the SEO report's scorecard "
        "for the method, weights, coverage and what was not tested.",
        "Lists longer than Excel's 1,048,576 rows go on over a second sheet with the same name and _2; nothing is cut.",
        "20-24 analyse the rows of the other sheets (Pareto, shared causes, pre-aggregated tables, rule coverage, "
        "reconciliation with the database): no new threshold, score or rule. Inferred causes are labelled Inferred.",
        *([f"06 Link Details: this check has {inp['links_in_csv']:,} links, more than one sheet holds, so the sheet lists "
           f"only the {counts.get('links', 0):,} with a problem (FAIL, WARNING or REVIEW). Every link is in the links "
           "CSV (Download: all links, CSV), with the same columns."] if inp.get("links_in_csv") else []),
        "Spelling, grammar and language checks are a separate part (Content quality); this version lists page data, "
        "metadata, headings, images, links, structured data, issues, duplicates and fix priority.",
        f"Made {timezones.now_stamp()} from check {inp['run']['id']}; "
        f"workbook version {VERSION}.",
    )]


# ------------------------------------------------------------------------------------------------ the summary
def _countifs(parts: List[Tuple[str, int]], crit: List[Tuple[str, str]]) -> str:
    """=COUNTIFS over every part of a list (a list continued on a second sheet is counted on both)."""
    terms = []
    for name, _n in parts:
        args = ",".join(f"'{name}'!${col}:${col},\"{val}\"" for col, val in crit)
        terms.append(f"COUNTIFS({args})")
    return "=" + ("+".join(terms) if terms else "0")


def _write_summary(b: _Book, ws: Any, d: _Data, inp: Dict[str, Any], fixes: List[Dict[str, Any]],
                   counter: Dict[Tuple[str, str], int], dup_rows: List[List[Any]]) -> None:
    X, st = b.X, b.st
    run, site, sc = inp["run"], inp["site"], inp.get("scorecard") or {}
    ws.set_column(0, 0, 34)
    ws.set_column(1, 6, 14)
    ws.set_column(7, 7, 60)
    title_fmt = st.title
    key, note = st.key, st.note
    link_fmt = st.link
    ws.set_row(0, 24)
    ws.merge_range(0, 0, 0, 7, f"Website data audit: {site.get('name') or site.get('primary_host') or ''}", title_fmt)
    ws.write_string(1, 0, "Extract first, analyse second, recommend third. Every number below is counted from the detail "
                          "sheets (formulas).", note)
    seo = d.seo_pages()
    src_rows: List[Dict[str, Any]] = []
    if d.cov_has("on_page_source_pages"):
        src_rows = [dict(r) for r in d.cov.execute(
            "SELECT http_status, redirect_count FROM on_page_source_pages WHERE job_id = ?", (d.job,))]
    status = [int(r["http_status"]) if r["http_status"] is not None else None for r in src_rows]
    fail_pages = int(d.sp.execute("SELECT count(DISTINCT page_url) FROM f WHERE severity IN ('critical', 'high')").fetchone()[0])
    warn_pages = int(d.sp.execute("SELECT count(DISTINCT page_url) FROM f WHERE severity IN ('medium', 'low')").fetchone()[0])
    dims = {x.get("key"): x for x in sc.get("dimensions") or []}

    def score(dim: str) -> Any:
        x = dims.get(dim) or {}
        return x.get("score") if x.get("score") is not None else "not tested"

    def area(dim: str, area_key: str) -> Any:
        for a in (dims.get(dim) or {}).get("areas") or []:
            if a.get("key") == area_key:
                return a.get("score") if a.get("score") is not None else "not tested"
        return "not tested"
    started, finished = run.get("started_at"), run.get("finished_at")
    from qc6 import sheet_dates
    pages_parts = b.parts.get("pages", [])
    facts: List[Tuple[str, Any, Optional[str]]] = [
        ("Website", site.get("base_url") or site.get("primary_host") or "", None),
        ("Project (site in QC)", site.get("name") or "", None),
        ("Check (crawl ID)", int(run["id"]), None),
        (f"Check started ({timezones.label()})", sheet_dates.to_excel(started), None),
        (f"Check ended ({timezones.label()})", sheet_dates.to_excel(finished), None),
        ("Pages in the check", len(src_rows) or d.universe, None),
        ("Pages listed in 02 Page Inventory", b.counts.get("pages", 0),
         "=" + "+".join(f"COUNTA('{n}'!$A:$A)-1" for n, _ in pages_parts) if pages_parts else None),
        ("Pages answering 2xx", sum(1 for s in status if s is not None and 200 <= s < 300), None),
        ("Pages redirected", sum(1 for r in src_rows if (r["redirect_count"] or 0) > 0), None),
        ("Pages broken (4xx / 5xx / no answer)", sum(1 for s in status if s is None or s >= 400), None),
        ("Indexable pages", sum(1 for x in seo.values() if x.get("indexable")),
         _countifs(pages_parts, [("M", "indexable")]) if pages_parts else None),
        ("Not indexable pages", sum(1 for x in seo.values() if x.get("indexable") is not None and not x.get("indexable")),
         _countifs(pages_parts, [("M", "not indexable")]) if pages_parts else None),
        ("Pages with errors (critical or high)", fail_pages, None),
        ("Pages with warnings (medium or low)", warn_pages, None),
        ("SEO score (informational)", score("seo"), None),
        ("GEO score (informational)", score("geo"), None),
        ("AEO score (informational)", score("aeo"), None),
        ("Technical score (SEO: technical)", area("seo", "technical"), None),
        ("Content score (SEO: content)", area("seo", "content"), None),
        ("Schema score (SEO: structured data)", area("seo", "schema"), None),
    ]
    r = 3
    ws.write_string(r, 0, "Check", key)
    r += 1
    fact_row: Dict[str, int] = {}
    for label, value, formula in facts:
        ws.write_string(r, 0, label)
        if isinstance(value, datetime):
            ws.write_datetime(r, 1, value, st.date)
        elif formula and isinstance(value, (int, float)):
            ws.write_formula(r, 1, formula, st.count, value)
        elif isinstance(value, (int, float)):
            ws.write_number(r, 1, value, st.count if isinstance(value, int) else None)
        else:
            ws.write(r, 1, value if value is not None else "")
        fact_row[label] = r
        r += 1
    r += 1
    # issues by category and severity: COUNTIFS over the three issue sheets (Category col D, Severity col E)
    ws.write_string(r, 0, "Issues by category and severity (one row per finding on 10-12 Issues)", key)
    r += 1
    head_row = r
    ws.write_row(r, 0, ["Category", "Critical", "High", "Medium", "Low", "Total"], st.head)
    r += 1
    issue_parts = b.parts.get("seo", []) + b.parts.get("geo", []) + b.parts.get("aeo", [])
    first_cat = r
    for cat in CATEGORIES:
        ws.write_string(r, 0, cat)
        tot = 0
        for j, sev in enumerate(SEV_ORDER, 1):
            v = counter.get((cat, sev), 0)
            tot += v
            ws.write_formula(r, j, _countifs(issue_parts, [("D", cat), ("E", SEV_LABEL[sev])]), st.count, v)
        ws.write_formula(r, 5, f"=SUM(B{r + 1}:E{r + 1})", st.count, tot)
        r += 1
    last_cat = r - 1
    ws.write_string(r, 0, "Total", key)
    for j in range(1, 6):
        col = X.col_letter(j)
        ws.write_formula(r, j, f"=SUM({col}{first_cat + 1}:{col}{last_cat + 1})", st.count,
                         sum(counter.get((c, s), 0) for c in CATEGORIES for s in (SEV_ORDER if j == 5 else (SEV_ORDER[j - 1],))))
    total_row = r
    r += 2
    # top lists, linked to their rows on 16 Fix Priority
    fix_sheet = (b.parts.get("fixes") or [(SHEETS["fixes"], 0)])[0][0]

    def top(label: str, items: List[Tuple[int, Dict[str, Any]]]) -> None:
        nonlocal r
        ws.write_string(r, 0, label, key)
        r += 1
        ws.write_row(r, 0, ["Issue", "Rule", "Severity", "Priority", "Pages", "", "", "Recommended fix"], st.head)
        r += 1
        if not items:
            ws.write_string(r, 0, "None in this check.", note)
            r += 1
        for rank, f in items:
            ws.write_url(r, 0, f"internal:'{fix_sheet}'!A{rank + 1}", link_fmt, (f.get("title") or f["rule"])[:250])
            ws.write_row(r, 1, [f["rule"], SEV_LABEL.get(f["severity"], f["severity"]), PRIORITY_TEXT[f["priority"]]])
            ws.write_number(r, 4, f["pages"], st.count)
            ws.write_string(r, 7, (f.get("fix") or "")[:1000])
            r += 1
        r += 1
    ranked = list(enumerate(fixes, 1))
    top("Top 10 critical issues", [x for x in ranked if x[1]["severity"] == "critical"][:10])
    top("Top 20 high-priority issues (P0 / P1)", [x for x in ranked if x[1]["priority"] in ("P0", "P1")][:20])
    # pages with the most issues
    ws.write_string(r, 0, "Pages with the most issues", key)
    r += 1
    ws.write_row(r, 0, ["Page", "Issues"], st.head)
    r += 1
    top_pages_first = r
    tp = d.sp.execute("SELECT page_url, count(*) n FROM f GROUP BY page_url ORDER BY n DESC, page_url LIMIT 10").fetchall()
    for u, n in tp:
        target = X.link_target(u)
        if target:
            ws.write_url(r, 0, target, link_fmt, u)
        else:
            ws.write_string(r, 0, u)
        ws.write_number(r, 1, n, st.count)
        r += 1
    top_pages_last = r - 1
    r += 1
    ws.write_string(r, 0, "Most frequent issue types", key)
    r += 1
    ws.write_row(r, 0, ["Rule", "Findings", "Pages"], st.head)
    r += 1
    for rule, n, p in d.sp.execute("""SELECT rule, count(*) n, count(DISTINCT page_url) p FROM f GROUP BY rule
                                       ORDER BY n DESC, rule LIMIT 15"""):
        ws.write_string(r, 0, rule)
        ws.write_number(r, 1, n, st.count)
        ws.write_number(r, 2, p, st.count)
        r += 1
    r += 1
    ws.write_string(r, 0, "Duplicate groups (15 Duplicate Analysis)", key)
    r += 1
    ws.write_row(r, 0, ["Kind", "Groups"], st.head)
    r += 1
    dup_parts = b.parts.get("dups", [])
    kinds = Counter(x[1] for x in dup_rows)
    for kind in sorted(kinds):
        ws.write_string(r, 0, kind)
        ws.write_formula(r, 1, _countifs(dup_parts, [("B", kind)]), st.count, kinds[kind])
        r += 1
    if not kinds:
        ws.write_string(r, 0, "No duplicate groups.", note)
        r += 1
    r += 1
    ws.write_string(r, 0, "Structured data (07 Structured Data)", key)
    r += 1
    sch_parts = b.parts.get("schema", [])
    for label, word in (("Rows failing", FAIL), ("Rows with a warning", WARNING), ("Rows to review", REVIEW)):
        ws.write_string(r, 0, label)
        ws.write_formula(r, 1, _countifs(sch_parts, [("I", word)]), st.count, d.schema_status.get(word, 0))
        r += 1
    r += 1
    ws.write_string(r, 0, "Fix first (immediate recommendations)", key)
    r += 1
    for f in [f for f in fixes if f["priority"] in ("P0", "P1")][:5] or fixes[:5]:
        ws.write_string(r, 0, f"{PRIORITY_TEXT[f['priority']]}: {f.get('title') or f['rule']}"[:250])
        ws.write_string(r, 7, (f.get("fix") or "")[:1000])
        r += 1
    if not fixes:
        ws.write_string(r, 0, "No problems found in this check.", note)
        r += 1
    # charts (drawn from the cells above)
    sname = SHEETS["summary"]

    def chart(kind: str, title: str, cats: str, vals: str, at: str, colour: str = "#1D5578") -> None:
        ch = b.wb.add_chart({"type": kind})
        ch.add_series({"categories": f"='{sname}'!{cats}", "values": f"='{sname}'!{vals}",
                       "fill": {"color": colour}, "border": {"none": True}, "gap": 80})
        ch.set_title({"name": title, "name_font": {"size": 11, "bold": True}})
        ch.set_legend({"none": True})
        ch.set_size({"width": 480, "height": 260})
        ws.insert_chart(at, ch)
    chart("bar", "Issues by category", f"$A${first_cat + 1}:$A${last_cat + 1}", f"$F${first_cat + 1}:$F${last_cat + 1}", "J4")
    ch = b.wb.add_chart({"type": "column"})
    ch.add_series({"categories": f"='{sname}'!$B${head_row + 1}:$E${head_row + 1}",
                   "values": f"='{sname}'!$B${total_row + 1}:$E${total_row + 1}", "border": {"none": True}, "gap": 80,
                   "points": [{"fill": {"color": c}} for c in ("#8A1F11", "#C2410C", "#B7791F", "#1D5578")]})
    ch.set_title({"name": "Issues by severity", "name_font": {"size": 11, "bold": True}})
    ch.set_legend({"none": True})
    ch.set_size({"width": 480, "height": 260})
    ws.insert_chart("J18", ch)
    ir, nr = fact_row["Indexable pages"], fact_row["Not indexable pages"]
    chart("bar", "Pages by indexability", f"$A${ir + 1}:$A${nr + 1}", f"$B${ir + 1}:$B${nr + 1}", "J32")
    s1, s3 = fact_row["SEO score (informational)"], fact_row["AEO score (informational)"]
    if all(isinstance(score(x), (int, float)) for x in ("seo", "geo", "aeo")):
        chart("bar", "SEO / GEO / AEO scores", f"$A${s1 + 1}:$A${s3 + 1}", f"$B${s1 + 1}:$B${s3 + 1}", "J46")
    if tp:
        chart("bar", "Pages with the most issues", f"$A${top_pages_first + 1}:$A${top_pages_last + 1}",
              f"$B${top_pages_first + 1}:$B${top_pages_last + 1}", "J60")


# ------------------------------------------------------------------------------------------------ content quality
CONTENT_SPELL_HEADER = ["Issue ID", "URL", "Category", "Rule", "Original text", "Suggested correction", "Full sentence",
                        "Suggested sentence", "HTML element", "DOM location", "Content section", "Language",
                        "Confidence", "Confidence band", "Status", "Priority", "Reason", "Recommendation"]
CONTENT_BLOCK_HEADER = ["URL", "HTML tag", "Element sequence", "DOM path", "Content section", "Normalised text",
                        "Language", "Word count", "Character count", "Visibility"]


def _content_sheets(b: "_Book", inp: Dict[str, Any]) -> None:
    """08 and 09 from the check's content.db (qc6.content_quality), when it has one; the full analysis (12 sheets) is
    Website_Content_Quality_Intelligence_Report.xlsx."""
    from qc6 import content_quality as CQ, content_report as CR
    run_dir = os.path.dirname(inp["db"])
    if not os.path.exists(CQ.db_path(run_dir)):
        note = "No content analysis in this check (checks before content quality, or it was turned off)."
        b.table("spell", CONTENT_SPELL_HEADER, [], empty=note)
        b.table("content", CONTENT_BLOCK_HEADER, [], empty=note)
        return
    spill = CR.cached_spill(run_dir)
    c = CR._con(spill)
    try:
        def issue_rows() -> Iterator[List[Any]]:
            for r in c.execute("SELECT * FROM iss WHERE cat IN ('spelling', 'grammar', 'punctuation') ORDER BY url, rowid"):
                status = STATUS_OF_SEVERITY.get(r["sev"], INFO) if r["band"] != "review" else REVIEW
                yield [r["id"], r["url"], CR.CAT_LABEL.get(r["cat"], r["cat"]), r["rule"], r["orig"], r["sugg"] or "",
                       r["sentence"], r["sugg_sentence"] or "", r["tag"], r["path"], r["section"],
                       CQ.LANGS.get(r["lang"], r["lang"]), r["conf"], CR.BAND_LABEL.get(r["band"], r["band"]), status,
                       PRIORITY_TEXT.get(r["prio"], r["prio"]), r["why"], r["rec"]]

        def block_rows() -> Iterator[List[Any]]:
            for r in c.execute("SELECT * FROM blk ORDER BY url, seq"):
                yield [r["url"], r["tag"], r["seq"], r["path"], r["section"],
                       r["norm"] if r["norm"] is not None else "NOT KEPT (page text budget)",
                       CQ.LANGS.get(r["lang"], r["lang"]), r["words"], r["chars"], "Visible" if r["visible"] else "Hidden"]
        b.table("spell", CONTENT_SPELL_HEADER, issue_rows(),
                [12, 50, 12, 24, 24, 24, 60, 60, 14, 40, 12, 12, 10, 14, 10, 16, 40, 40], status=["Status"],
                prio=["Priority"], empty="No spelling, grammar or punctuation findings.")
        b.table("content", CONTENT_BLOCK_HEADER, block_rows(), [50, 16, 8, 50, 14, 80, 12, 8, 8, 10])
    finally:
        c.close()


# ------------------------------------------------------------------------------------------------ write
def _analysis_sheets(b: "_Book", d: "_Data", inp: Dict[str, Any], tallies: Dict[str, Dict[Tuple[Any, ...], int]]) -> None:
    """20-24 (qc6.workbook_analysis), after the detail sheets: they read what those sheets wrote."""
    par = WA.pareto(d)
    b.table("pareto", WA.PARETO_HEADER, WA.pareto_rows(d, par), WA.PARETO_WIDTHS, severity=["Worst severity"],
            empty="No findings in this check.")
    b.table("roots", WA.ROOT_HEADER, WA.root_rows(d), WA.ROOT_WIDTHS,
            empty="No shared cause: no fix spans several pages with one shared value, and no rule is on most pages of "
                  f"a template, folder or the whole check (at least {WA.GROUP_MIN} pages and "
                  f"{int(WA.GROUP_SHARE * 100)} % of the group).")
    b.table("pivot", WA.PIVOT_HEADER, WA.pivot_rows(d, tallies), WA.PIVOT_WIDTHS)
    record = WA._record(inp.get("db"))
    b.table("coverage", WA.COVER_HEADER, WA.coverage_rows(d, WA.coverage(d, record)), WA.COVER_WIDTHS,
            empty=WA.NO_RECORD)
    with_issues = sum(n for (total,), n in tallies["pages"].items() if total)
    b.table("recon", WA.RECON_HEADER, WA.recon_rows(d, inp.get("db_counts"), b.counts, with_issues, par, record),
            WA.RECON_WIDTHS)


def write(path: str, inp: Dict[str, Any]) -> Dict[str, int]:
    """Write the workbook (blocking). Returns the rows written per list."""
    d = _Data(inp)
    site = inp["site"]
    b = _Book(path, "Detailed SEO data workbook", site.get("name") or site.get("primary_host") or "", inp["run"]["id"])
    try:
        summary = b.wb.add_worksheet(SHEETS["summary"])
        dups = duplicate_groups(d)                    # first: the metadata rows name their duplicate group
        tallies: Dict[str, Dict[Tuple[Any, ...], int]] = {k: {} for k in ("pages", "meta", "headings", "images", "links")}
        b.table("pages", PAGE_HEADER, WA.tally_by(page_rows(d), [PAGE_HEADER.index("Total issues")], tallies["pages"]),
                PAGE_WIDTHS, severity=["Highest severity"], prio=["Top priority"],
                missing=["Meta description", "H1", "Canonical"])
        b.table("meta", META_HEADER, WA.tally_by(meta_rows(d), [META_HEADER.index("Element type"),
                                                              META_HEADER.index("Validation status")], tallies["meta"]),
                META_WIDTHS, status=["Validation status"], severity=["Severity"],
                missing=["Actual value"])
        b.table("headings", HEAD_HEADER, WA.tally_by(heading_rows(d), [HEAD_HEADER.index("Heading tag"),
                                                                       HEAD_HEADER.index("Status")], tallies["headings"]),
                HEAD_WIDTHS, status=["Status"], severity=["Severity"],
                missing=["Actual heading value"])
        b.table("images", IMG_HEADER, WA.tally_by(image_rows(d), [IMG_HEADER.index("Status")], tallies["images"]),
                IMG_WIDTHS, status=["Status"], missing=["Alt text"],
                empty="No image records: the check didn't inspect images (Image Audit off), or the pages have none.")
        n_links = link_count(d)
        if n_links > LINKS_IN_SHEET:                   # too many for one sheet: the problems here, every link in the CSV
            inp["links_in_csv"] = n_links
            b.table("links", LINK_HEADER, WA.tally_by(problem_links(link_rows(d)), [LINK_HEADER.index("Status")], tallies["links"]), LINK_WIDTHS, status=["Status"],
                    missing=["Anchor text"], empty=f"None of the {n_links:,} links has a problem. Every link is in the "
                                                   "links CSV (Download: all links, CSV).")
        else:
            b.table("links", LINK_HEADER, WA.tally_by(link_rows(d), [LINK_HEADER.index("Status")], tallies["links"]), LINK_WIDTHS, status=["Status"], missing=["Anchor text"],
                    empty="No link records: the check didn't record links.")
        b.table("schema", SCHEMA_HEADER, _tally(schema_rows(d), SCHEMA_HEADER.index("Validation status"), d.schema_status),
                SCHEMA_WIDTHS, status=["Validation status"],
                severity=["Severity"], missing=["Actual property value"], empty="No structured data on the pages.")
        _content_sheets(b, inp)
        counter: Dict[Tuple[str, str], int] = {}
        for which in ("seo", "geo", "aeo"):
            b.table(which, ISSUE_HEADER, issue_rows(d, which, counter), ISSUE_WIDTHS, severity=["Severity"],
                    prio=["Priority"], empty="No findings in this group.")
        b.table("tech", TECH_HEADER, tech_rows(d), TECH_WIDTHS)
        b.table("perf", perf_header(), perf_rows(d), PERF_WIDTHS, status=["Status"],
                empty="No browser visits in this check: Core Web Vitals weren't measured.")
        b.table("dups", ["Duplicate group ID", "Kind", "Duplicate value", "Occurrence count", "Affected URLs", "Rule",
                         "Status", "Recommended action"], dups, [12, 30, 60, 10, 80, 22, 10, 60], status=["Status"],
                empty="No duplicate groups.")
        fixes = fix_list(d)
        b.table("fixes", FIX_HEADER, fix_rows(fixes, d), FIX_WIDTHS, severity=["Severity"], prio=["Priority"],
                dropdown=("Status", FIX_STATES), empty="No problems found in this check.")
        b.table("rules", RULE_HEADER, rule_rows(), RULE_WIDTHS, severity=["Severity"])
        b.table("dict", ["Sheet", "Column", "Meaning"], [list(x) for x in DICTIONARY], [22, 34, 120])
        b.table("method", ["Method"], method_rows(inp, b.counts), [160])
        _analysis_sheets(b, d, inp, tallies)
        _write_summary(b, summary, d, inp, fixes, counter, dups)
        summary.activate()
        counts = dict(b.counts)
    finally:
        d.close()
        b.close()
    return counts


async def build_bytes(pool, run: Dict[str, Any], site: Dict[str, Any], db_path: str) -> bytes:
    """The workbook's bytes (the API's download): inputs from PostgreSQL, then the blocking write in a thread."""
    import asyncio
    inp = await inputs(pool, run, site, db_path)
    fd, tmp = tempfile.mkstemp(suffix=".xlsx")
    os.close(fd)
    try:
        await asyncio.to_thread(write, tmp, inp)
        with open(tmp, "rb") as f:
            return f.read()
    finally:
        cleanup(inp)
        os.unlink(tmp)
