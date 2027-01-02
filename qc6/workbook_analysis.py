"""The analyst sheets of the detailed SEO data workbook (qc6.data_workbook), 20 to 24.

Each sheet reads the same check data as the other sheets (the findings and pages spilled from PostgreSQL, the check's
own page record in coverage.db) and adds no threshold, score or rule of its own:

  20 Pareto Analysis          one row per rule: findings, their share and the cumulative share, pages affected
  21 Root Cause Analysis      problems that share one cause: Confirmed when QC grouped them by one shared value (the
                              same broken address, the same duplicate text), Inferred when a rule is on most pages of
                              one template, one folder or the whole check (a likely cause, never a confirmed one)
  22 Pivot Summary            pre-aggregated tables (not Excel PivotTables): findings by category and severity, by
                              template and folder, pages by HTTP status class, element statuses of sheets 03 to 06
  23 Rule Coverage            per rule: pages it could judge, judged, passed, failed, not checked, no answer, error
  24 Reconciliation           the database's counts beside the workbook's rows, with the reason for any difference

Findings and pages are always separate numbers: one page with two findings of a rule is 2 findings, 1 page.
A page a rule didn't judge is Not checked, never Passed.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlsplit

SHEETS = {"pareto": "20 Pareto Analysis", "roots": "21 Root Cause Analysis", "pivot": "22 Pivot Summary",
          "coverage": "23 Rule Coverage", "recon": "24 Reconciliation"}

PARETO_CUT = 80.0                     # the "vital few": the rules that together make the first 80 % of findings
GROUP_SHARE = 0.8                     # an inferred cause: the rule on at least 80 % of a group's pages ...
GROUP_MIN = 5                         # ... and on at least 5 of them (a 2-page template proves nothing)
SEV_ORDER = ("critical", "high", "medium", "low")
SEV_LABEL = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low"}

CONFIRMED, INFERRED = "Confirmed", "Inferred"


def pct(part: int, whole: int) -> Optional[float]:
    """A share in percent with one decimal; None (a blank cell) when there is nothing to divide by, never 0 or 100."""
    return round(100.0 * part / whole, 1) if whole else None


def folder(url: str) -> str:
    """The first path segment: /blog/post and /blog/ are /blog/; a page at the top (/, /about) is /."""
    parts = (urlsplit(url).path or "/").split("/")
    return f"/{parts[1]}/" if len(parts) > 2 and parts[1] else "/"


def _worst(sevs: Iterable[str]) -> str:
    ranked = [s for s in sevs if s in SEV_ORDER]
    return SEV_LABEL[min(ranked, key=SEV_ORDER.index)] if ranked else ""


def _title(d: Any, rule: str) -> str:
    """One name per rule (not the title of one of its fixes): its title with the page count and template read as
    "Pages", other placeholders shown as … (17 Rule Reference keeps the title as written)."""
    import re
    rr = d.rules.get(rule)
    if not rr:
        return rule
    t = re.sub(r"^\{n_pages\} \{template\}|^\{template\}|^\{n_pages\} pages|^\{value\} pages", "Pages", rr.title)
    return re.sub(r"\{[a-z_]+\}", "…", t)


def _category(d: Any, rule: str) -> str:
    from qc6.data_workbook import category
    fx = d.fix_of_rule.get(rule) or {}
    rr = d.rules.get(rule)
    return category(rule, fx.get("dimension") or (rr.dimension if rr else ""))


# ------------------------------------------------------------------------------------------------ 20 Pareto
PARETO_HEADER = ["Rank", "Rule ID", "Issue", "Category", "Worst severity", "Findings", "Share of findings (%)",
                 "Cumulative share (%)", "Addresses affected", "Share of pages in the check (%)", "Root causes (fixes)",
                 "In the first 80 %", "Basis"]
PARETO_WIDTHS = [6, 30, 50, 14, 10, 9, 10, 10, 9, 10, 9, 10, 12]


def pareto(d: Any) -> List[Dict[str, Any]]:
    """Rules by findings, most first (ties by rule ID, so the order never changes between two writes)."""
    stats = d.sp.execute("""SELECT rule, count(*), count(DISTINCT page_url), count(DISTINCT fix_id), group_concat(DISTINCT severity),
                                   count(DISTINCT CASE WHEN page_url IN (SELECT url FROM pg) THEN page_url END)
                            FROM f GROUP BY rule""").fetchall()
    total = sum(r[1] for r in stats)
    out, cum = [], 0
    for rank, (rule, n, pages, fixes, sevs, in_check) in enumerate(sorted(stats, key=lambda r: (-r[1], r[0])), 1):
        before = pct(cum, total) or 0.0
        cum += n
        out.append({"rank": rank, "rule": rule, "findings": n, "pages": pages, "in_check": in_check, "fixes": fixes,
                    "severity": _worst((sevs or "").split(",")), "share": pct(n, total), "cum": pct(cum, total),
                    "vital": before < PARETO_CUT})
    return out


def pareto_rows(d: Any, rows: List[Dict[str, Any]]) -> Iterator[List[Any]]:
    from qc6.rule_basis import basis
    for r in rows:
        yield [r["rank"], r["rule"], _title(d, r["rule"]), _category(d, r["rule"]), r["severity"], r["findings"],
               r["share"], r["cum"], r["pages"], pct(r["in_check"], d.universe), r["fixes"], "yes" if r["vital"] else "no",
               basis(r["rule"])]


# ------------------------------------------------------------------------------------------------ 21 Root cause
ROOT_HEADER = ["Rule ID", "Issue", "Cause kind", "Cause", "Basis", "Pages affected", "Pages in the group",
               "Share of the group (%)", "Findings", "Evidence", "Example page", "Recommended fix"]
ROOT_WIDTHS = [30, 50, 16, 60, 10, 9, 9, 10, 9, 80, 60, 60]


def _groups(d: Any) -> Tuple[Dict[str, Set[str]], Dict[str, Set[str]]]:
    templates: Dict[str, Set[str]] = defaultdict(set)
    folders: Dict[str, Set[str]] = defaultdict(set)
    for url, tpl in d.sp.execute("SELECT url, template FROM pg"):
        if tpl:
            templates[tpl].add(url)
        folders[folder(url)].add(url)
    return templates, folders


def root_rows(d: Any) -> Iterator[List[Any]]:
    """Confirmed causes first (QC's own grouping by a shared value), then inferred ones, each by pages affected."""
    rows: List[Tuple[int, int, str, List[Any]]] = []
    # Confirmed: one fix whose findings share one subject (the same broken address, the same duplicate value) on
    # two or more pages. The rule's fix key is that subject, so one change answers every page.
    for fid, n, pages, first in d.sp.execute(
            "SELECT fix_id, count(*), count(DISTINCT page_url), min(page_url) FROM f GROUP BY fix_id HAVING count(DISTINCT page_url) > 1"):
        fx = d.fixes.get(fid) or {}
        if fx.get("scope") != "subject" or not fx.get("subject"):
            continue
        rule = fx["rule"]
        rows.append((0, -pages, rule, [
            rule, fx.get("title") or _title(d, rule), "Shared value", str(fx["subject"])[:2000], CONFIRMED, pages, None,
            None, n, f"All {pages:,} pages have the same {rule} subject; QC groups them as one fix (fix {fid}).",
            fx.get("example_url") or first, d.recommendation(rule, fid)]))
    # Inferred: a rule on most pages of one group. Likely a shared template, layout or folder setting; not proven.
    templates, folders = _groups(d)
    by_rule: Dict[str, Set[str]] = defaultdict(set)
    count: Dict[str, int] = defaultdict(int)
    for rule, url in d.sp.execute("SELECT rule, page_url FROM f"):
        by_rule[rule].add(url)
        count[rule] += 1
    everything = {u for (u,) in d.sp.execute("SELECT url FROM pg")}
    for rule in sorted(by_rule):
        hit = by_rule[rule] & everything
        if len(hit) >= GROUP_MIN and len(hit) >= GROUP_SHARE * len(everything):
            rows.append((1, -len(hit), rule, _inferred(d, rule, "Whole check", "Every kind of page", hit, everything,
                                                       count[rule], "a site-wide part (header, footer, layout, server "
                                                       "setting) is the likely cause")))
            continue                      # on nearly every page: a template or folder row would say the same again
        for kind, groups, why in (("Template", templates, "the template is the likely cause"),
                                  ("Folder", folders, "a setting shared by the folder is the likely cause")):
            for name in sorted(groups):
                members = groups[name]
                if len(members) >= len(everything):
                    continue              # one group holding every page is the whole check, handled above
                inside = hit & members
                if len(inside) >= GROUP_MIN and len(inside) >= GROUP_SHARE * len(members):
                    rows.append((1, -len(inside), rule, _inferred(d, rule, kind, name, inside, members, None, why)))
    rows.sort(key=lambda r: (r[0], r[1], r[2], r[3][2], r[3][3]))
    for *_k, row in rows:
        yield row


def _inferred(d: Any, rule: str, kind: str, name: str, hit: Set[str], members: Set[str], findings: Optional[int],
              why: str) -> List[Any]:
    share = pct(len(hit), len(members))
    return [rule, _title(d, rule), kind, name, INFERRED, len(hit), len(members), share, findings,
            f"{len(hit):,} of the {len(members):,} pages of this {kind.lower()} ({share} %): {why}. Inferred from "
            "where the pages are, not proven: check one page's source before changing the shared part.",
            min(hit), d.recommendation(rule)]


# ------------------------------------------------------------------------------------------------ 22 Pivot summary
PIVOT_HEADER = ["Table", "Group", "Subgroup", "Count", "Counted", "Share (%)", "Share of", "Source (sheet: column)"]
PIVOT_WIDTHS = [36, 40, 24, 10, 10, 9, 30, 50]


def tally_by(rows: Iterable[Sequence[Any]], cols: Sequence[int], into: Dict[Tuple[Any, ...], int]) -> Iterator[Sequence[Any]]:
    """The rows unchanged, counting each combination of some columns as the rows are written."""
    for row in rows:
        k = tuple(row[c] for c in cols)
        into[k] = into.get(k, 0) + 1
        yield row


def pivot_rows(d: Any, tallies: Dict[str, Dict[Tuple[Any, ...], int]]) -> Iterator[List[Any]]:
    from qc6 import data_workbook as DW
    cats: Dict[Tuple[str, str], int] = defaultdict(int)
    cat_pages: Dict[Tuple[str, str], Set[str]] = defaultdict(set)
    total = 0
    everything = {u for (u,) in d.sp.execute("SELECT url FROM pg")}
    outside = 0                                        # findings on robots.txt, sitemaps, link targets: not pages
    cat_of: Dict[str, str] = {}
    for rule, sev, url in d.sp.execute("SELECT rule, severity, page_url FROM f"):
        if rule not in cat_of:
            cat_of[rule] = _category(d, rule)
        k = (cat_of[rule], SEV_LABEL.get(sev, sev))
        cats[k] += 1
        total += 1
        if url in everything:
            cat_pages[k].add(url)
        else:
            outside += 1
    src = "10-12 Issues: Category, Severity"
    for (cat, sev) in sorted(cats, key=lambda k: (k[0], SEV_ORDER.index(k[1].lower()) if k[1].lower() in SEV_ORDER else 9)):
        yield ["Findings by category and severity", cat, sev, cats[(cat, sev)], "findings", pct(cats[(cat, sev)], total),
               "all findings", src]
        yield ["Pages of the check by category and severity", cat, sev, len(cat_pages[(cat, sev)]), "pages",
               pct(len(cat_pages[(cat, sev)]), d.universe), "pages in the check", src]
    pages_with = dict(d.sp.execute("SELECT page_url, count(*) FROM f GROUP BY page_url").fetchall())
    templates, folders = _groups(d)
    for label, groups, source in (("template", templates, "02 Page Inventory: Page type"),
                                  ("folder", folders, "02 Page Inventory: Page (first path segment)")):
        for name in sorted(groups, key=lambda g: (-len(groups[g]), g)):
            members = groups[name]
            hit = [u for u in members if u in pages_with]
            n = sum(pages_with[u] for u in hit)
            yield [f"Pages by {label}", name, "", len(members), "pages", pct(len(members), d.universe),
                   "pages in the check", source]
            yield [f"Pages with a problem by {label}", name, "", len(hit), "pages", pct(len(hit), len(members)),
                   f"pages of this {label}", source]
            yield [f"Findings by {label}", name, "", n, "findings", pct(n, total), "all findings",
                   "10-12 Issues: Page"]
        if outside:
            yield [f"Findings by {label}", "(not a page of the check)", "", outside, "findings", pct(outside, total),
                   "all findings", "10-12 Issues: Page (robots.txt, sitemaps, link targets)"]
    status: Dict[str, int] = defaultdict(int)
    for (st,) in d.sp.execute("SELECT http_status FROM pg"):
        status["No answer" if st is None else f"{int(st) // 100}xx"] += 1
    for k in sorted(status):
        yield ["Pages by HTTP status class", k, "", status[k], "pages", pct(status[k], d.universe), "pages in the check",
               "02 Page Inventory: HTTP status"]
    for key, table, what, source in (
            ("meta", "Metadata rows by element and status", "rows", "03 Metadata Details: Element type, Validation status"),
            ("headings", "Heading rows by tag and status", "rows", "04 Heading Details: Heading tag, Status"),
            ("images", "Image rows by status", "rows", "05 Image Details: Status"),
            ("links", "Link rows by status", "rows", "06 Link Details: Status")):
        t = tallies.get(key) or {}
        whole = sum(t.values())
        for k in sorted(t, key=lambda k: tuple("" if x is None else str(x) for x in k)):
            group, sub = (k[0], k[1]) if len(k) > 1 else (k[0], "")
            yield [table, "" if group is None else group, "" if sub is None else sub, t[k], what, pct(t[k], whole),
                   f"rows of {DW.SHEETS[key]}", source]


# ------------------------------------------------------------------------------------------------ 23 Rule coverage
COVER_HEADER = ["Rule ID", "Issue", "How the rule is judged", "Eligible pages", "Checked", "Passed", "Failed",
                "Not checked", "No answer (page not analysed)", "Not applicable", "Checker error", "Coverage (%)",
                "Findings", "Note"]
COVER_WIDTHS = [30, 50, 22, 9, 9, 9, 9, 9, 10, 10, 9, 9, 9, 70]
NO_RECORD = ("This check has no page record (made before per-page states were kept, or imported): which pages each "
             "rule judged isn't known, so no rule is shown as passed.")


def _record(db: Optional[str]) -> Optional[Dict[str, Any]]:
    """The check's page record, read whole (every rule's listed pages)."""
    import json
    import os
    import sqlite3
    from qc6 import seo_status
    from qc6.sqlite_ro import ro_uri
    if not db or not os.path.exists(db):
        return None
    c = sqlite3.connect(ro_uri(db), uri=True, timeout=5)
    try:
        have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if not {"qc_seo_judged_meta", "qc_seo_judged_rules", "qc_seo_judged_pages"} <= have:
            return None
        meta = {k: json.loads(v) for k, v in c.execute("SELECT k, v FROM qc_seo_judged_meta")}
        if meta.get("version") != seo_status.JUDGED_VERSION:
            return None
        modes = dict(c.execute("SELECT rule, mode FROM qc_seo_judged_rules WHERE page_url = ''"))
        listed: Dict[str, Set[str]] = defaultdict(set)
        for r, u in c.execute("SELECT rule, page_url FROM qc_seo_judged_rules WHERE page_url <> ''"):
            listed[r].add(u)
        outcomes = dict(c.execute("SELECT page_url, outcome FROM qc_seo_judged_pages"))
        return {"meta": meta, "modes": modes, "listed": listed, "outcomes": outcomes}
    except sqlite3.Error:
        return None
    finally:
        c.close()


def _gate(rule: str, meta: Dict[str, Any]) -> Optional[str]:
    """Why a rule judged no page of this check at all, as the page view says it (qc6.seo_status.rule_state)."""
    from qc6 import seo_status as SS
    from qc6.domain import rule_checkers as RC
    if rule in SS.RELATION_RULES and int(meta.get("relations") or 0) < SS._since(rule):
        return "The check ran before this rule existed."
    if rule in SS.RULES_SINCE and int(meta.get("rules") or 0) < SS.RULES_SINCE[rule]:
        return "The check ran before this rule existed."
    if rule in RC.IMAGE_AUDIT_RULES and not meta.get("images", True):
        return "Image Audit was off in this check."
    if SS._site_wide(rule):
        if meta.get("spot"):
            return "The rule compares the whole site; this was a spot check."
        if not meta.get("whole"):
            return "The rule compares the whole site; limits cut this check."
        if meta.get("pages_without_answer"):
            return "The rule compares the whole site; some pages of this check have no answer."
    if RC.needs_every_page_content(rule, "") and meta.get("robots_blocked_pages"):
        return "The rule needs every page's content; robots.txt blocked some pages."
    return None


def coverage(d: Any, record: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Per rule judged page by page, every page of the check in exactly one state, in the page view's order
    (qc6.seo_status.rule_state): Failed (a finding), Not applicable (the page was removed or isn't HTML), No answer
    (the page's own checks failed or didn't all run), Checker error, Not checked (the rule didn't judge the page, or
    judged no page of this check), Passed. Rules judged for the host (robots.txt, the server) are listed with their
    findings only."""
    if record is None:
        return []
    from qc6.domain.rule_checkers import CHECKERS, RULE_CHECKER
    meta = record["meta"]
    universe = {u for (u,) in d.sp.execute("SELECT url FROM pg")}
    removed, no_answer = set(), set()
    for u, reason in record["outcomes"].items():
        if u in universe:
            (removed if reason == "removed" else no_answer).add(u)
    not_html: Set[str] = set()
    if d.cov_has("on_page_source_pages"):
        for u, ct in d.cov.execute("SELECT source_page_url, content_type FROM on_page_source_pages WHERE job_id = ?", (d.job,)):
            if ct and "html" not in str(ct).lower() and u in universe:
                not_html.add(u)
    na_pages = removed | (not_html - no_answer)
    no_answer -= na_pages
    errors = set(meta.get("checker_errors") or {})
    hits: Dict[str, Set[str]] = defaultdict(set)
    nfind: Dict[str, int] = defaultdict(int)
    for rule, url in d.sp.execute("SELECT rule, page_url FROM f"):
        hits[rule].add(url)
        nfind[rule] += 1

    def level(rule: str) -> str:
        return getattr(CHECKERS.get(RULE_CHECKER.get(rule, "")), "level", "") if rule in RULE_CHECKER else ""
    rules = {r for r in RULE_CHECKER if level(r) != "host"} | set(record["modes"]) | set(hits)
    out = []
    for rule in sorted(rules):
        row: Dict[str, Any] = {"rule": rule, "findings": nfind.get(rule, 0)}
        if level(rule) in ("host", ""):
            row.update(how="for the site", failed=None,
                       note=f"Judged once for the host or the site, not page by page: {len(hits.get(rule, ())):,} "
                            "address(es) with a finding.")
            out.append(row)
            continue
        mode = record["modes"].get(rule, "all")            # no entry: judged on every page (as the page view reads it)
        listed = record["listed"].get(rule, set())
        checked = {"all": universe, "none": set(), "only": listed & universe, "except": universe - listed}[mode]
        failed = hits.get(rule, set()) & universe
        rest = universe - failed
        na, nans = rest & na_pages, rest & no_answer
        rest = rest - na_pages - no_answer
        gate = _gate(rule, meta)
        err = RULE_CHECKER.get(rule) in errors
        judged = set() if gate or err else (rest if mode == "all" else rest & checked)
        row.update(how="page by page", eligible=len(universe), failed=len(failed), na=len(na), no_answer=len(nans),
                   error=len(rest) if err and not gate else 0, passed=len(judged),
                   not_checked=0 if err and not gate else len(rest) - len(judged))
        row["checked"] = row["failed"] + row["passed"]
        row["coverage"] = pct(row["checked"], len(universe) - len(na))
        if gate:
            row["note"] = gate
        elif err:
            row["note"] = (f"The rule's checker ({RULE_CHECKER.get(rule)}) failed in this check: its pages are "
                           "errors, not passes.")
        elif mode == "none":
            row["note"] = "The rule judged no page in this check (the data it reads wasn't collected, or it is off)."
        else:
            row["note"] = ""
        out.append(row)
    return out


def coverage_rows(d: Any, rows: List[Dict[str, Any]]) -> Iterator[List[Any]]:
    for r in rows:
        if r["how"] == "for the site":
            yield [r["rule"], _title(d, r["rule"]), r["how"], None, None, None, None, None, None, None, None, None,
                   r["findings"], r["note"]]
            continue
        yield [r["rule"], _title(d, r["rule"]), r["how"], r["eligible"], r["checked"], r["passed"], r["failed"],
               r["not_checked"], r["no_answer"], r["na"], r["error"], r["coverage"], r["findings"], r["note"]]


# ------------------------------------------------------------------------------------------------ 24 Reconciliation
RECON_HEADER = ["Measure", "Database", "Workbook", "Result", "Where in the workbook", "Note"]
RECON_WIDTHS = [44, 12, 12, 10, 40, 90]


async def db_counts(pool: Any, run_id: int) -> Dict[str, int]:
    """Counted in PostgreSQL directly, not from the workbook's own copy: what the reconciliation compares against."""
    r = await pool.fetchrow(
        """SELECT (SELECT count(*) FROM pages WHERE run_id = $1) AS pages,
                  (SELECT count(*) FROM findings WHERE run_id = $1) AS findings,
                  (SELECT count(DISTINCT fix_id) FROM findings WHERE run_id = $1) AS fixes,
                  (SELECT count(DISTINCT page_url) FROM findings WHERE run_id = $1) AS finding_addresses,
                  (SELECT count(DISTINCT fd.page_url) FROM findings fd JOIN pages p ON p.run_id = fd.run_id AND p.url = fd.page_url
                    WHERE fd.run_id = $1) AS pages_with_findings""", run_id)
    return {k: int(r[k] or 0) for k in r.keys()}


def recon_rows(d: Any, db: Optional[Dict[str, int]], counts: Dict[str, int], inventory_with: int,
               pareto_rows_: List[Dict[str, Any]], record: Optional[Dict[str, Any]]) -> Iterator[List[Any]]:
    from qc6 import data_workbook as DW

    def row(measure: str, want: Optional[int], got: Optional[int], where: str, note_if_differs: str = "",
            note: str = "") -> List[Any]:
        if want is None or got is None:
            return [measure, want, got, "Not compared", where, note or "One side isn't available for this check."]
        ok = want == got
        return [measure, want, got, "Matches" if ok else "Differs", where, note if ok else (note_if_differs or note)]
    db = db or {}
    issues = counts.get("seo", 0) + counts.get("geo", 0) + counts.get("aeo", 0)
    yield row("Pages in the check", db.get("pages"), counts.get("pages"), f"{DW.SHEETS['pages']}: rows",
              "The page list is cut by nothing: a difference means the check changed while the workbook was made.")
    yield row("Findings", db.get("findings"), issues, "10 + 11 + 12 Issues: rows",
              "A difference means the check changed while the workbook was made.")
    yield row("Findings (Pareto total)", db.get("findings"), sum(r["findings"] for r in pareto_rows_),
              f"{SHEETS['pareto']}: sum of Findings")
    yield row("Fixes (root causes) with a finding", db.get("fixes"), counts.get("fixes"), f"{DW.SHEETS['fixes']}: rows")
    yield row("Pages with at least one finding", db.get("pages_with_findings"), inventory_with,
              f"{DW.SHEETS['pages']}: rows with Total issues above 0")
    addresses = int(d.sp.execute("SELECT count(DISTINCT page_url) FROM f").fetchone()[0] or 0)
    yield row("Addresses with a finding (pages and site files)", db.get("finding_addresses"), addresses,
              "10-12 Issues: distinct Page",
              note=f"{addresses - inventory_with:,} of them aren't pages of the check (robots.txt, sitemaps, link "
                   "targets): they are in the issue sheets, not in the page inventory.")
    if record is not None:
        yield row("Pages in the check's page record", db.get("pages"), int(record["meta"].get("pages") or 0),
                  f"{SHEETS['coverage']}: Eligible pages",
                  "The page record counts the pages the post-crawl step analysed; a difference is pages added or "
                  "removed after it ran (a resumed check).")
        yield ["Pages without a conclusive answer (record)", None, int(record["meta"].get("pages_without_answer") or 0),
               "Info", f"{SHEETS['coverage']}: No answer", "Pages whose own checks failed or didn't all run: no rule "
               "passes on them."]
        whole = bool(record["meta"].get("whole"))
        yield ["Whole-site check", None, "yes" if whole else "no", "Info", "",
               "Every page of the site was in scope." if whole else
               "A spot check, or limits cut the crawl: a missing finding on an unchecked page proves nothing."]
    else:
        yield ["Page record", None, None, "Not compared", SHEETS["coverage"], NO_RECORD]
