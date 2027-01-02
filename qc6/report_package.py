"""The complete report of a check as ONE ZIP, stored locally, with its metadata in Postgres.

A multi-GB single workbook comes from repeating the same link once per page ("Redirect URLs": a redirecting header
link on 1.25 lakh pages = 1.25 lakh rows). Here every Excel sheet is aggregated (one row per unique URL, or per
URL x page component with the page count and example pages) and the page-by-page detail goes to CSV inside the ZIP,
where it compresses about 10x. Nothing is lost; each file is small enough to open.

    QC-report-<host>-check<id>.zip
      Crawl_Summary.xlsx           dashboard, key findings, charts (the Management report)
      Issue_Summary.xlsx           Template x Component x Issue with affected pages and examples; issues by type
      URL_Audit.xlsx               every unique URL with its status; problem links grouped by URL x component
      Image_Audit.xlsx             every unique image; problem images grouped by image x component
      Schema_Audit.xlsx            per page: title, description, H1, canonical, indexability, structured data
      Non_Domain_URL_Audit.xlsx    URLs on other hosts than the primary domain: QA / UAT / dev / other subdomains, external
      data/Pages.csv               every page crawled
      data/All_Links.csv           every page -> URL placement with status and component
      data/All_Images.csv          every page -> image placement with status
      data/Excluded_URLs.csv       URLs found but not reported (JS, CSS, tag managers, tracking...) with the reason
      seed/                        what the check was given: Input_URLs.csv (with sources), sitemaps, uploaded files
      README.txt

Written with XlsxWriter in constant-memory mode and CSV streaming: memory stays flat at any size. Sheets split at
Excel's row limit (…_2, …_3). Built after the check completes (in the worker); also on demand.
"""
from __future__ import annotations

import csv
import itertools
import json
import logging
import os
import re
import shutil
import sqlite3
import time
import zipfile
from typing import Any, Dict, Iterable, List, Optional, Sequence

from qc6.components import component
from qc6.settings import settings
from qc6 import sheet_safe, xlsx_compact, xlsx_style
from qc6.sqlite_ro import ro_uri
from qc6 import sheet_dates
from qc6 import timezones

log = logging.getLogger("qc6.report_package")
XL_MAX = 1_000_000
EXAMPLES = 3
BROKEN = ("(c.status_bucket IN ('4xx','5xx','Timeout','DNS/Network','SSL','Robots blocked','WAF blocked','Other errors') "
          "OR (c.status_bucket = '3xx' AND (c.http_status IS NULL OR c.http_status >= 400)))")
PROBLEM = f"({BROKEN} OR COALESCE(c.redirect_count, 0) > 0 OR c.normalized_url LIKE 'http://%')"


def run_dir(run_id: int) -> str:
    return os.path.join(settings.data_dir, "runs", str(int(run_id)))


def seed_dir(list_id: int) -> str:
    return os.path.join(settings.data_dir, "lists", str(int(list_id)), "seed")


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name)[:80] or "site"


# ------------------------------------------------------------------ writers
class _Xlsx:
    """One package workbook in XlsxWriter's constant-memory mode, styled by qc6.xlsx_style (Phase 3.3): the shared
    header, a width for every column, frozen header, a filter over the rows written, counts in #,##0 (codes and numbers
    stay as written), severity colours, print settings, and links on the address column of sheets with at most
    xlsx_style.LINK_MAX_ROWS rows."""

    def __init__(self, path: str, props: Optional[Dict[str, str]] = None, kind: str = "package"):
        self.path, self.kind = path, kind
        self.wb = sheet_safe.xlsx_workbook(path, {"constant_memory": True, "strings_to_urls": False,
                                             "strings_to_formulas": False, "strings_to_numbers": False})
        self.st = xlsx_style.XwStyle(self.wb)
        self.head = self.st.head
        self.props = props
        if props:
            self.st.set_properties({k: v for k, v in props.items() if k != "meta"})
        self.rows = 0
        self.links = 0
        self.sheets: Dict[str, Any] = {}

    def bar_chart(self, sheet: str, cat_col: int, val_col: int, n: int, title: str, axis: str, at_col: int) -> bool:
        """D4: a bar chart from a sheet's own cells (rows 1..n), right of its table. Only with at least two rows and a
        value above zero: no chart of nothing."""
        ws = self.sheets.get(sheet)
        if ws is None or n < 2:
            return False
        ch = self.wb.add_chart({"type": "bar"})
        ch.add_series({"name": title, "categories": [ws.name, 1, cat_col, n, cat_col], "values": [ws.name, 1, val_col, n, val_col],
                       "fill": {"color": xlsx_style.INK}, "border": {"none": True}, "gap": 60, "data_labels": {"value": True,
                       "num_format": "#,##0"}})
        ch.set_title({"name": title, "name_font": {"size": 11, "bold": True}})
        ch.set_x_axis({"name": axis, "num_format": "#,##0", "major_gridlines": {"visible": True, "line": {"color": xlsx_style.LINE}}})
        ch.set_y_axis({"reverse": True})
        ch.set_legend({"none": True})
        ch.set_size({"width": 620, "height": max(240, 24 * min(n, 30) + 110)})
        ws.insert_chart(1, at_col, ch, {"x_offset": 12, "y_offset": 4, "object_position": 3})
        return True

    def sheet(self, name: str, header: Sequence[str], rows: Iterable[Sequence[Any]], widths: Sequence[int],
              empty_note: str = "") -> int:
        """Writes rows, starting a new sheet (name_2, name_3...) at Excel's limit. Returns the number of rows.
        A two-column Item / Value sheet is a key-value list: no filter, and each value is formatted by its own label."""
        header = list(header)
        kv = header == ["Item", "Value"]
        lc = xlsx_style.link_column(header)
        first: List[Sequence[Any]] = []
        rest: Iterable[Sequence[Any]] = rows
        small = False
        if lc is not None:                               # D5: links only when the whole sheet has <= LINK_MAX_ROWS rows
            first, rest, small = xlsx_style.peek(rows)
        write = self.st.row_writer(header, lc if small else None, kv=kv)
        sev = [i for i, h in enumerate(header) if h in ("Severity", "Priority")]
        parts: List[List[Any]] = []                      # [worksheet, rows written]

        def new(p: int):
            w = self.wb.add_worksheet((name if p == 1 else f"{name[:27]}_{p}")[:31])
            self.st.list_sheet(w, header, widths)
            parts.append([w, 0])
            self.sheets.setdefault(name, w)
            return w
        ws = new(1)
        n = total = 0
        for row in itertools.chain(first, rest):
            if n >= XL_MAX:
                ws, n = new(len(parts) + 1), 0
            n += 1
            total += 1
            parts[-1][1] = n
            self.links += write(ws, n, ["" if v is None else (v if isinstance(v, (int, float)) else str(v)[:32000]) for v in row])
        for w, k in parts:
            if not kv:
                self.st.autofilter(w, 0, k, len(header))
            for col in sev:
                self.st.rules(w, 1, k, col, xlsx_style.SEVERITY)
        if total == 0 and empty_note:
            self.st.empty_state(ws, 1, empty_note)
        self.rows += total
        return total

    def order(self, first: Sequence[str]) -> None:
        """Put these sheets first (written last because they're small summaries of the long sheet)."""
        objs = self.wb.worksheets_objs
        front = [w for n in first for w in objs if w.name == n]
        rest = [w for w in objs if w not in front]
        self.wb.worksheets_objs = front + rest
        for i, w in enumerate(self.wb.worksheets_objs):
            w.index = i
        if front:
            front[0].activate()

    def close(self) -> None:
        """An About sheet, last, in a book with no Summary of its own: which site, which check, what is inside, so a
        forwarded file keeps its context (Phase 3.3). The other sheets keep their order."""
        if self.props and "Summary" not in self.sheets:
            ws = self.wb.add_worksheet("About")
            ws.set_column(0, 0, 22)
            ws.set_column(1, 1, 90)
            ws.hide_gridlines(2)
            ws.write(0, 0, self.props["title"], self.st.title)
            ws.write(0, 1, "", self.st.title)
            ws.set_row(0, 28)
            meta = self.props.get("meta") or {}
            rows = [("Site", meta.get("site", "")), ("Check", meta.get("check", "")), ("Made by", "QC V6")]
            left = self.wb.add_format({"align": "left"})
            for i, (k, v) in enumerate(rows, start=2):
                ws.write(i, 0, k, self.st.key)
                ws.write(i, 1, v, left)                  # the check number reads as a label here, not a quantity
            if meta.get("made") is not None:
                ws.write(len(rows) + 2, 0, f"Made ({timezones.label()})", self.st.key)
                ws.write_datetime(len(rows) + 2, 1, sheet_dates.to_excel(meta["made"]),
                                  self.wb.add_format({"num_format": sheet_dates.date_format(),
                                                                                       "align": "left"}))
            r = len(rows) + 4
            ws.write(r, 0, "Sheets", self.st.key)
            for i, name in enumerate(w.name for w in self.wb.worksheets_objs if w is not ws):
                ws.write(r + i, 1, name)
        self.wb.close()
        xlsx_compact.compact(self.path, self.kind)       # Phase 3.4: only when the setting enables this kind


def _props(title: str, host: str, run_id: int) -> Dict[str, Any]:
    """Document properties of a package workbook: which site and which check it belongs to (Phase 3.3)."""
    from datetime import datetime, timezone
    p: Dict[str, Any] = xlsx_style.properties(f"{title} - {host} - check #{run_id}", host, run_id, "QC report package")
    p["meta"] = {"site": host, "check": run_id, "made": datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)}
    return p


def _csv(path: str, header: Sequence[str], rows: Iterable[Sequence[Any]]) -> int:
    n = 0
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = sheet_safe.writer(f)                         # SEC-1B: crawled text never runs as a formula
        w.writerow(header)
        for r in rows:
            w.writerow(r)
            n += 1
    return n


def _examples(s: Optional[str]) -> List[str]:
    out = [x for x in (s or "").split("\x1f") if x][:EXAMPLES]
    return out + [""] * (EXAMPLES - len(out))


# ------------------------------------------------------------------ the package
def build_files(run_id: int, host: str, templates: Dict[str, str], out_dir: str, summary_xlsx: Optional[str],
                seed: Optional[Dict[str, Any]] = None, site_for_audit: Optional[Dict[str, Any]] = None,
                images_checked: bool = True, summary_later: bool = False) -> Dict[str, Any]:
    """Write every file of the package into out_dir (blocking; run in a thread). images_checked: the check's image
    audit was on (run option images), so an empty image list means none were found rather than none were checked.
    summary_later: the management report is still being made (beside this, by build_for_run) and is copied in as
    Crawl_Summary.xlsx afterwards; it is listed in the same place as when it is copied first."""
    os.makedirs(os.path.join(out_dir, "data"), exist_ok=True)
    db = os.path.join(run_dir(run_id), "coverage.db")
    files: Dict[str, int] = {}
    if summary_later:
        files["Crawl_Summary.xlsx"] = 1
    elif summary_xlsx and os.path.exists(summary_xlsx):
        shutil.copyfile(summary_xlsx, os.path.join(out_dir, "Crawl_Summary.xlsx"))
        files["Crawl_Summary.xlsx"] = 1
    if not os.path.exists(db):
        files.update(_seed(out_dir, seed))
        _readme(out_dir, host, run_id, files)
        return files
    c = sqlite3.connect(ro_uri(db), uri=True, timeout=30)
    job = f"RUN{run_id}"
    try:
        c.execute("CREATE TEMP TABLE tpl (url TEXT PRIMARY KEY, name TEXT)")
        c.executemany("INSERT OR IGNORE INTO temp.tpl VALUES (?, ?)", templates.items())
        has = lambda t: bool(c.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (t,)).fetchone())  # noqa: E731
        tpl_sql = "COALESCE(t.name, NULLIF(s.page_type, ''), 'Unclassified')"

        # ---------------- Issue_Summary.xlsx: Template x Component x Issue
        from qc6.internal_tickets import humanize
        agg: Dict[tuple, Dict[str, Any]] = {}
        for rule, sev, cat, et, loc, tmpl, page, found in c.execute(f"""
                SELECT i.rule_code, i.severity, i.category, i.element_type, COALESCE(i.location, ''), {tpl_sql}, i.page_url,
                       COALESCE(i.found_url, '')
                  FROM on_page_issues i LEFT JOIN on_page_source_pages s ON s.job_id = i.job_id AND s.source_page_url = i.page_url
                  LEFT JOIN temp.tpl t ON t.url = i.page_url WHERE i.job_id = ?""", (job,)):
            comp = component(rule, et, loc)
            k = (tmpl, comp, rule)
            a = agg.get(k)
            if a is None:
                a = agg[k] = {"sev": sev, "cat": cat, "pages": set(), "occ": 0, "urls": set(), "ex_pages": [], "ex_urls": []}
            a["occ"] += 1
            if page not in a["pages"]:
                a["pages"].add(page)
                if len(a["ex_pages"]) < EXAMPLES:
                    a["ex_pages"].append(page)
            if found and found not in a["urls"]:
                if len(a["urls"]) < 100_000:
                    a["urls"].add(found)
                if len(a["ex_urls"]) < EXAMPLES:
                    a["ex_urls"].append(found)
        if has("qc_schema_checks"):                    # schema + EMI problems (qc6.schema_check), same grouping
            for page, tmpl, probs, emi, emi_note in c.execute(f"""
                    SELECT q.page_url, {tpl_sql}, q.problems, q.emi_status, q.emi_note FROM qc_schema_checks q
                      LEFT JOIN on_page_source_pages s ON s.job_id = q.job_id AND s.source_page_url = q.page_url
                      LEFT JOIN temp.tpl t ON t.url = q.page_url WHERE q.job_id = ?""", (job,)):
                entries = []
                for part in [x for x in (probs or "").split("; ") if x]:
                    path, _, rest = part.partition(" ")
                    kind = rest.split(" ", 1)[0]
                    entries.append(("SCHEMA_FIELD_MISSING" if kind == "missing" else "SCHEMA_VALUE_INVALID",
                                    f"{path.split('.', 1)[0]} schema", path, "MEDIUM"))
                if emi in ("missing", "invalid"):
                    entries.append((f"EMI_{emi.upper()}", "EMI", emi_note or "", "MEDIUM"))
                for rule, comp, found, sev in entries:
                    k = (tmpl, comp, rule if not found or rule.startswith("EMI") else f"{rule}:{found}")
                    a = agg.get(k)
                    if a is None:
                        a = agg[k] = {"sev": sev, "cat": "SCHEMA" if rule.startswith("SCHEMA") else "EMI", "pages": set(),
                                      "occ": 0, "urls": set(), "ex_pages": [], "ex_urls": []}
                    a["occ"] += 1
                    if page not in a["pages"]:
                        a["pages"].add(page)
                        if len(a["ex_pages"]) < EXAMPLES:
                            a["ex_pages"].append(page)
        sev_rank = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "INFO": 4}
        rows = sorted(agg.items(), key=lambda kv: (sev_rank.get(str(kv[1]["sev"]).upper(), 9), -len(kv[1]["pages"])))
        x = _Xlsx(os.path.join(out_dir, "Issue_Summary.xlsx"), _props("Issue summary", host, run_id))
        files["Issue_Summary.xlsx"] = x.sheet(
            "Template-wise issues", ["Template", "Component", "Issue", "Rule", "Severity", "Category", "Affected pages",
                                     "Occurrences", "Different URLs"] + [f"Example page {i}" for i in range(1, EXAMPLES + 1)]
            + [f"Example URL {i}" for i in range(1, EXAMPLES + 1)],
            ([k[0], k[1], humanize(k[2].split(":")[0]) + (f": {k[2].split(':', 1)[1]}" if ":" in k[2] else ""), k[2], v["sev"],
              v["cat"], len(v["pages"]), v["occ"], len(v["urls"])]
             + (v["ex_pages"] + [""] * EXAMPLES)[:EXAMPLES] + (v["ex_urls"] + [""] * EXAMPLES)[:EXAMPLES] for k, v in rows),
            [26, 26, 34, 26, 10, 14, 14, 12, 14] + [60] * (2 * EXAMPLES), "No issues found.")
        by_rule: Dict[str, Dict[str, Any]] = {}
        for (tmpl, comp, rule), v in agg.items():
            b = by_rule.setdefault(rule, {"sev": v["sev"], "cat": v["cat"], "pages": set(), "occ": 0, "tpl": set(), "comp": set()})
            b["pages"] |= v["pages"]
            b["occ"] += v["occ"]
            b["tpl"].add(tmpl)
            b["comp"].add(comp)
        x.sheet("Issues by type", ["Issue", "Rule", "Severity", "Category", "Affected pages", "Occurrences", "Templates", "Components"],
                ([humanize(r), r, v["sev"], v["cat"], len(v["pages"]), v["occ"], ", ".join(sorted(v["tpl"]))[:500],
                  ", ".join(sorted(v["comp"]))[:500]]
                 for r, v in sorted(by_rule.items(), key=lambda kv: (sev_rank.get(str(kv[1]["sev"]).upper(), 9), -len(kv[1]["pages"])))),
                [34, 26, 10, 14, 14, 12, 50, 50], "No issues found.")
        if len(by_rule) <= 30 and any(v["pages"] for v in by_rule.values()):   # D4: readable, real data only
            x.bar_chart("Issues by type", 0, 4, len(by_rule), "Affected pages by issue type", "Affected pages", 9)
        x.close()
        del agg, by_rule

        # ---------------- URL_Audit.xlsx
        x = _Xlsx(os.path.join(out_dir, "URL_Audit.xlsx"), _props("URL audit", host, run_id))
        files["URL_Audit.xlsx"] = x.sheet(
            "Unique URLs", ["URL", "Scope", "First status", "Final status", "Status bucket", "Final URL", "Redirects",
                            "Remark", "Error", "Response ms", "Robots", "Found on (pages)", "First found on", "Checked"],
            c.execute("""SELECT c.normalized_url, c.url_scope, c.initial_http_status, c.http_status, c.status_bucket, c.final_url,
                                c.redirect_count, c.remark, c.error_message, ROUND(c.response_time_ms), c.robots_status,
                                (SELECT COUNT(*) FROM on_page_link_relationships r INDEXED BY idx_oplr_dest
                                  WHERE r.job_id = c.job_id AND r.normalized_found_url = c.normalized_url),
                                c.first_seen_source_url, CASE WHEN c.seeded_by = 'PREVIOUS_CHECK' THEN 'reused from previous check' ELSE 'checked' END
                           FROM on_page_validation_cache c WHERE c.job_id = ? AND c.referenced = 1
                          ORDER BY c.status_bucket = '2xx', c.normalized_url""", (job,)),
            [70, 10, 10, 10, 12, 60, 9, 40, 40, 11, 12, 14, 60, 18], "No links were found on the pages of this check.")
        x.sheet("Problem links by component", ["URL", "Status", "Status bucket", "Final URL", "Template", "Component",
                                               "Link type", "Pages"] + [f"Example page {i}" for i in range(1, EXAMPLES + 1)],
                ([u, st, bk, fu, tm, comp, lt, n] + _examples(ex) for u, st, bk, fu, tm, comp, lt, n, ex in c.execute(f"""
                    SELECT r.normalized_found_url, c.http_status, c.status_bucket, c.final_url, {tpl_sql},
                           COALESCE(NULLIF(r.representative_location, ''), 'Content Section'), r.found_url_type,
                           COUNT(DISTINCT r.source_page_url), substr(GROUP_CONCAT(r.source_page_url, char(31)), 1, 3000)
                      FROM on_page_link_relationships r JOIN on_page_validation_cache c
                        ON c.job_id = r.job_id AND c.normalized_url = r.normalized_found_url
                      LEFT JOIN on_page_source_pages s ON s.job_id = r.job_id AND s.source_page_url = r.source_page_url
                      LEFT JOIN temp.tpl t ON t.url = r.source_page_url
                     WHERE r.job_id = ? AND r.found_url_scope IN ('INTERNAL','EXTERNAL') AND {PROBLEM}
                     GROUP BY 1, 5, 6, 7 ORDER BY 8 DESC""", (job,))),
                [70, 9, 12, 60, 24, 24, 12, 10] + [60] * EXAMPLES, "No broken, redirecting or http:// links.")
        x.close()

        # ---------------- Image_Audit.xlsx
        x = _Xlsx(os.path.join(out_dir, "Image_Audit.xlsx"), _props("Image audit", host, run_id))
        img_ok = has("on_page_image_validation_cache")
        files["Image_Audit.xlsx"] = x.sheet(
            "Unique images", ["Image URL", "Type", "Scope", "First status", "Final status", "Status bucket", "Content type",
                              "Bytes", "Image issue", "Remark", "Robots", "Response ms", "First found on"],
            c.execute("""SELECT normalized_url, image_type, internal_external, initial_http_status, http_status, status_bucket,
                                content_type, content_length, image_issue, remark, robots_status, ROUND(response_time_ms),
                                first_seen_source_url FROM on_page_image_validation_cache WHERE job_id = ?
                          ORDER BY status_bucket = '2xx', normalized_url""", (job,)) if img_ok else [],
            [70, 12, 14, 10, 10, 12, 18, 10, 24, 40, 12, 11, 60],
            # Phase 3.1: never silently empty (owner decision: keep the file, say why)
            "No images were found on the pages of this check." if img_ok and images_checked
            else "Images were not checked in this check.")
        if img_ok:
            x.sheet("Problem images by component", ["Image URL", "Status", "Status bucket", "Image issue", "Template",
                                                    "Component", "Pages"] + [f"Example page {i}" for i in range(1, EXAMPLES + 1)],
                    ([u, st, bk, iss, tm, comp, n] + _examples(ex) for u, st, bk, iss, tm, comp, n, ex in c.execute(f"""
                        SELECT i.normalized_image_url, c.http_status, c.status_bucket, c.image_issue, {tpl_sql},
                               COALESCE(NULLIF(i.representative_location, ''), 'Content Section'),
                               COUNT(DISTINCT i.source_page_url), substr(GROUP_CONCAT(i.source_page_url, char(31)), 1, 3000)
                          FROM on_page_image_relationships i JOIN on_page_image_validation_cache c
                            ON c.job_id = i.job_id AND c.normalized_url = i.normalized_image_url
                          LEFT JOIN on_page_source_pages s ON s.job_id = i.job_id AND s.source_page_url = i.source_page_url
                          LEFT JOIN temp.tpl t ON t.url = i.source_page_url
                         WHERE i.job_id = ? AND ({BROKEN} OR COALESCE(c.redirect_count, 0) > 0 OR COALESCE(c.image_issue, '') != ''
                               OR c.normalized_url LIKE 'http://%')
                         GROUP BY 1, 5, 6 ORDER BY 7 DESC""", (job,))),
                    [70, 9, 12, 24, 24, 24, 10] + [60] * EXAMPLES, "No broken, redirecting or http:// images.")
        x.close()

        # ---------------- Schema_Audit.xlsx (per page)
        x = _Xlsx(os.path.join(out_dir, "Schema_Audit.xlsx"), _props("Schema audit", host, run_id))
        if has("on_page_seo_pages"):
            cols = {r[1] for r in c.execute("PRAGMA table_info(on_page_seo_pages)")}
            want = [("title", "Title"), ("title_length", "Title length"), ("meta_description_length", "Description length"),
                    ("h1_count", "H1 count"), ("canonical_href", "Canonical"), ("indexable", "Indexable"),
                    ("meta_robots", "Meta robots"), ("schema_types", "Schema types"), ("jsonld_blocks", "JSON-LD blocks"),
                    ("jsonld_invalid", "Invalid JSON-LD"), ("og_title", "OG title"), ("og_image", "OG image"),
                    ("hreflang_count", "Hreflang"), ("word_count", "Words"), ("insecure_resources", "http:// resources")]
            want += [(k, k.replace("_", " ").capitalize()) for k in sorted(cols) if k.startswith(("product_", "emi_", "schema_check"))]
            have = [(k, h) for k, h in want if k in cols]
            files["Schema_Audit.xlsx"] = x.sheet(
                "Pages", ["Page", "Template"] + [h for _, h in have],
                c.execute(f"""SELECT p.source_page_url, {tpl_sql}, {', '.join('p.' + k for k, _ in have)}
                                FROM on_page_seo_pages p LEFT JOIN on_page_source_pages s
                                  ON s.job_id = p.job_id AND s.source_page_url = p.source_page_url
                                LEFT JOIN temp.tpl t ON t.url = p.source_page_url WHERE p.job_id = ?
                               ORDER BY p.source_page_url""", (job,)),
                [70, 24] + [18] * len(have), "No page facts in this check.")
        else:
            files["Schema_Audit.xlsx"] = x.sheet("Pages", ["Page"], [], [70], "No page facts in this check.")
        if has("qc_schema_checks"):
            x.sheet("Schema & EMI", ["Page", "Template", "Schema types", "Product", "Offer", "Price", "Currency",
                                     "Schema problems", "Problems", "EMI", "EMI found in", "EMI amount", "EMI note"],
                    c.execute(f"""SELECT q.page_url, {tpl_sql}, q.schema_types, CASE q.product WHEN 1 THEN 'yes' ELSE 'no' END,
                                         CASE q.offer WHEN 1 THEN 'yes' ELSE 'no' END, q.price, q.currency, q.problem_count,
                                         q.problems, q.emi_status, q.emi_sources, q.emi_amount, q.emi_note
                                    FROM qc_schema_checks q LEFT JOIN on_page_source_pages s
                                      ON s.job_id = q.job_id AND s.source_page_url = q.page_url
                                    LEFT JOIN temp.tpl t ON t.url = q.page_url WHERE q.job_id = ?
                                   ORDER BY q.problem_count DESC, q.page_url""", (job,)),
                    [70, 24, 40, 9, 8, 12, 9, 10, 80, 14, 30, 12, 40], "No schema or EMI checks in this check.")
        x.close()

        # ---------------- Page_Weight_Audit.xlsx (qc6.page_weight): bytes per page and the files behind them
        if has("qc_page_weight"):
            kb = lambda n: None if n is None else round(n / 1024, 1)  # noqa: E731
            rows = c.execute(f"""SELECT w.page_url, {tpl_sql}, w.total_bytes, w.html_bytes, w.image_bytes, w.js_bytes, w.css_bytes,
                                        w.font_bytes, w.third_party_bytes, w.requests, w.unknown_size, w.heaviest
                                   FROM qc_page_weight w LEFT JOIN on_page_source_pages s
                                     ON s.job_id = w.job_id AND s.source_page_url = w.page_url
                                   LEFT JOIN temp.tpl t ON t.url = w.page_url WHERE w.job_id = ?
                                  ORDER BY w.total_bytes DESC""", (job,)).fetchall()
            x = _Xlsx(os.path.join(out_dir, "Page_Weight_Audit.xlsx"), _props("Page weight audit", host, run_id))
            by: Dict[str, List[Any]] = {}
            for r in rows:
                by.setdefault(r[1], []).append(r)

            def summary():
                for tname, rs in sorted(by.items(), key=lambda kv: -len(kv[1])):
                    tot = sorted(r[2] for r in rs)
                    n = len(tot)
                    yield (tname, n, kb(tot[n // 2]), kb(tot[min(n - 1, int(n * 0.9))]), kb(tot[-1]),
                           *(kb(sum(r[i] for r in rs) / n) for i in (4, 5, 6, 7, 3)))
            files["Page_Weight_Audit.xlsx"] = x.sheet(
                "Pages", ["Page", "Template", "Total KB", "HTML KB", "Images KB", "JavaScript KB", "CSS KB", "Fonts KB",
                          "Third-party KB", "Requests", "Files of unknown size", "Heaviest files"],
                ((r[0], r[1], *(kb(v) for v in r[2:9]), r[9], r[10],
                  "; ".join(f"{h['kind']} {kb(h['bytes'])} KB {h['url']}" for h in json.loads(r[11] or "[]")))
                 for r in rows), [70, 24, 10, 9, 10, 12, 9, 9, 12, 9, 10, 120], "No page weight in this check.")
            x.sheet("By template", ["Template", "Pages", "Median KB", "90th percentile KB", "Heaviest KB", "Avg images KB",
                                    "Avg JavaScript KB", "Avg CSS KB", "Avg fonts KB", "Avg HTML KB"], summary(),
                    [30, 9, 11, 14, 12, 13, 15, 11, 12, 11], "No page weight in this check.")
            if has("qc_assets"):
                x.sheet("Files", ["File", "Kind", "KB", "Compression", "Status", "Pages using it", "Third-party", "Note"],
                        c.execute("""SELECT url, kind, ROUND(bytes / 1024.0, 1), encoding, status, pages,
                                            CASE third_party WHEN 1 THEN 'yes' ELSE 'no' END, note
                                       FROM qc_assets WHERE job_id = ? ORDER BY COALESCE(bytes, -1) DESC""", (job,)),
                        [80, 8, 10, 12, 8, 12, 11, 30], "No files measured in this check.")
            x.order(["By template"])
            x.close()

        # ---------------- Non_Domain_URL_Audit.xlsx (additive: QA / UAT / dev / other hosts found on the pages)
        if site_for_audit is not None:
            from qc6 import host_audit
            res = host_audit.write_report(run_id, site_for_audit, templates, os.path.join(out_dir, "Non_Domain_URL_Audit.xlsx"),
                                          csv_path=os.path.join(out_dir, "data", "Non_Domain_URLs.csv"))
            files["Non_Domain_URL_Audit.xlsx"] = res["rows"]
            files["data/Non_Domain_URLs.csv"] = res["rows"]

        # ---------------- CSV detail: the crawl's own 18-file CSV package when it's there (every link, unique URL,
        # image, SEO fact, issue, reconciliation, excluded URL: written once, by the crawl), else made here
        d = os.path.join(out_dir, "data")
        v5 = v5_dir(run_id)
        if os.path.exists(os.path.join(v5, "00_manifest.csv")):
            with open(os.path.join(v5, "00_manifest.csv"), encoding="utf-8", newline="") as mf:
                rows_of = {r["filename"]: int(r["row_count"] or 0) for r in csv.DictReader(mf)}
            for name in sorted(os.listdir(v5)):
                if name.endswith(".csv"):
                    _link_or_copy(os.path.join(v5, name), os.path.join(d, name))
                    files[f"data/{name}"] = rows_of.get(name, 0)
            c.close()
            files.update(_seed(out_dir, seed))
            _readme(out_dir, host, run_id, files)
            return files
        d = os.path.join(out_dir, "data")
        files["data/Pages.csv"] = _csv(os.path.join(d, "Pages.csv"), [
            "page", "template", "state", "first_status", "final_status", "final_url", "redirects", "title", "response_ms",
            "links_found", "links_reported", "links_excluded", "images_found", "images_reported", "error", "remark", "checked_at"],
            c.execute(f"""SELECT s.source_page_url, {tpl_sql}, s.crawl_state, s.initial_http_status, s.http_status, s.final_url,
                                 s.redirect_count, s.page_title, ROUND(s.response_time_ms),
                                 {"COALESCE(s.discovered_url_count, 0)" if _col(c, "on_page_source_pages", "discovered_url_count") else "''"},
                                 s.raw_occurrences_count,
                                 {"COALESCE(s.excluded_url_occurrences, 0)" if _col(c, "on_page_source_pages", "excluded_url_occurrences") else "''"},
                                 {"COALESCE(s.discovered_image_count, 0)" if _col(c, "on_page_source_pages", "discovered_image_count") else "''"},
                                 s.raw_image_occurrences_count, s.error_message, s.remark, s.checked_at
                            FROM on_page_source_pages s LEFT JOIN temp.tpl t ON t.url = s.source_page_url
                           WHERE s.job_id = ? ORDER BY s.source_page_id""", (job,)))
        files["data/All_Links.csv"] = _csv(os.path.join(d, "All_Links.csv"), [
            "page", "url", "url_as_written", "type", "scope", "component", "anchor_text", "occurrences", "status",
            "status_bucket", "final_url", "redirects", "validation"],
            c.execute("""SELECT r.source_page_url, r.normalized_found_url, r.found_url, r.found_url_type, r.found_url_scope,
                                r.representative_location, r.anchor_text, r.occurrence_count, c.http_status, c.status_bucket,
                                c.final_url, c.redirect_count, r.validation_source
                           FROM on_page_link_relationships r LEFT JOIN on_page_validation_cache c
                             ON c.job_id = r.job_id AND c.normalized_url = r.normalized_found_url
                          WHERE r.job_id = ? ORDER BY r.id""", (job,)))
        if has("on_page_image_relationships"):
            files["data/All_Images.csv"] = _csv(os.path.join(d, "All_Images.csv"), [
                "page", "image_url", "image_as_written", "type", "scope", "component", "alt_present", "alt_text", "occurrences",
                "status", "status_bucket", "image_issue"],
                c.execute("""SELECT i.source_page_url, i.normalized_image_url, i.image_url, i.image_type, i.internal_external,
                                    i.representative_location, i.alt_present, i.alt_text, i.occurrence_count, c.http_status,
                                    c.status_bucket, c.image_issue
                               FROM on_page_image_relationships i LEFT JOIN on_page_image_validation_cache c
                                 ON c.job_id = i.job_id AND c.normalized_url = i.normalized_image_url
                              WHERE i.job_id = ? ORDER BY i.id""", (job,)))
        if has("on_page_excluded_urls"):
            files["data/Excluded_URLs.csv"] = _csv(os.path.join(d, "Excluded_URLs.csv"), [
                "page", "kind", "url_as_written", "url", "type", "reason", "occurrences", "component"],
                c.execute("""SELECT source_page_url, kind, found_url, normalized_url, url_type, reason, occurrence_count, location
                               FROM on_page_excluded_urls WHERE job_id = ? ORDER BY id""", (job,)))
    finally:
        c.close()
    files.update(_seed(out_dir, seed))
    _readme(out_dir, host, run_id, files)
    return files


def v5_dir(run_id: int) -> str:
    return os.path.join(run_dir(run_id), "reports", "QC_V6_COVERAGE")


def _link_or_copy(src: str, dst: str) -> None:
    try:
        os.link(src, dst)                   # same disk: no copy at all
    except OSError:
        shutil.copyfile(src, dst)


def _col(c: sqlite3.Connection, table: str, col: str) -> bool:
    return col in {r[1] for r in c.execute(f"PRAGMA table_info({table})")}


def _seed(out_dir: str, seed: Optional[Dict[str, Any]]) -> Dict[str, int]:
    """The check's input: every queued URL with its sources, the sitemaps, and the original uploaded files / text."""
    if not seed:
        return {}
    d = os.path.join(out_dir, "seed")
    os.makedirs(d, exist_ok=True)
    files: Dict[str, int] = {}
    files["seed/Input_URLs.csv"] = _csv(os.path.join(d, "Input_URLs.csv"), ["#", "url", "sources", "first_seen_at"], seed.get("rows") or [])
    if seed.get("sitemaps"):
        with open(os.path.join(d, "sitemaps.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(seed["sitemaps"]) + "\n")
        files["seed/sitemaps.txt"] = len(seed["sitemaps"])
    src = seed.get("dir")
    if src and os.path.isdir(src):
        for name in sorted(os.listdir(src)):
            p = os.path.join(src, name)
            if os.path.isfile(p):
                shutil.copyfile(p, os.path.join(d, name))
                files[f"seed/{name}"] = 1
    return files


def _readme(out_dir: str, host: str, run_id: int, files: Dict[str, int]) -> None:
    lines = [f"QC report for {host}, check {run_id}", f"Made {timezones.now_stamp()}", "",
             "Start with Crawl_Summary.xlsx (dashboard) and Issue_Summary.xlsx (Template x Component x Issue).",
             "Excel sheets are grouped (one row per URL or per URL x page component, with the page count and examples);",
             "every page-by-page row is in data/*.csv. seed/ is what the check was given.", "", "Files (rows):"]
    lines += [f"  {k}: {v:,}" for k, v in sorted(files.items())]
    with open(os.path.join(out_dir, "README.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def zip_dir(src: str, dest: str) -> int:
    tmp = dest + ".part"
    n = 0
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as z:
        top = os.path.basename(src.rstrip(os.sep))
        for root, _, names in os.walk(src):
            for name in sorted(names):
                p = os.path.join(root, name)
                # xlsx are zips already: store them, deflate the CSV / text (about 10x)
                z.write(p, os.path.join(top, os.path.relpath(p, src)),
                        compress_type=zipfile.ZIP_STORED if name.endswith(".xlsx") else zipfile.ZIP_DEFLATED)
                n += 1
    with zipfile.ZipFile(tmp) as z:                       # complete before it's offered
        bad = z.testzip()
        if bad:
            raise RuntimeError(f"the ZIP is damaged ({bad})")
    os.replace(tmp, dest)
    return n


# ------------------------------------------------------------------ orchestration + metadata
def _names(run_id: int, site: Dict[str, Any]) -> tuple:
    base = f"QC-report-{_safe(site.get('primary_host') or 'site')}-check{run_id}"
    pkg_root = os.path.join(run_dir(run_id), "package")
    return base, os.path.join(pkg_root, base), os.path.join(pkg_root, base + ".zip")


async def enqueue(pool, run_id: int, site: Dict[str, Any], send_mail: bool = False) -> int:
    """Queue the package of a check for the worker's report loop (one waiting job per check)."""
    base, _, zip_path = _names(run_id, site)
    have = await pool.fetchval("SELECT id FROM reports WHERE run_id = $1 AND kind = 'package' AND status = 'queued'", run_id)
    if have:
        if send_mail:
            await pool.execute("UPDATE reports SET send_mail = true WHERE id = $1", have)
        return have
    return await pool.fetchval("""INSERT INTO reports (run_id, site_id, kind, file_name, path, status, send_mail)
                                  VALUES ($1, $2, 'package', $3, $4, 'queued', $5) RETURNING id""",
                               run_id, site["id"], base + ".zip", zip_path, send_mail)


async def recover(pool) -> int:
    """Jobs left 'building' by a worker that stopped go back in the queue."""
    r = await pool.execute("""UPDATE reports SET status = 'queued', claimed_by = NULL WHERE status = 'building'
                              AND (claimed_by IS NULL OR claimed_by NOT IN
                                   (SELECT id FROM workers WHERE last_seen > now() - interval '3 minutes'))""")
    return int(r.split()[-1]) if r else 0


async def process_one(pool, worker_id: str) -> Optional[int]:
    """Claim the oldest queued report job, build it, then (a package) send the summary e-mail if asked. Returns its id,
    or None. Packages are built here; the Excel and PDF reports of the Report Centre by qc6.report_centre."""
    row = await pool.fetchrow("""UPDATE reports SET status = 'building', claimed_by = $1 WHERE id =
                                   (SELECT id FROM reports WHERE status = 'queued' ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1)
                                 RETURNING id, run_id, site_id, send_mail, kind""", worker_id)
    if row is None:
        return None
    try:
        return await _process_claimed(pool, row)
    except Exception as e:
        from qc6 import connectivity
        if not (isinstance(e, connectivity.ConnectionLost) or await connectivity.classify(pool, e)):
            raise
        # The database went away while the report was being built: the half-written file is already gone (written
        # under a temporary name); wait for the database, then put the same job back in the queue to be built again.
        from qc6.settings import settings
        o = await connectivity.wait_for_db(pool, data_dir=settings.data_dir, worker_id=f"{worker_id}-reports",
                                           operation={"kind": "report", "id": row["id"], "name": f"Report {row['id']} ({row['kind']})",
                                                      "run_id": row["run_id"]},
                                           reason=f"{type(getattr(e, 'cause', e)).__name__} while building the report")
        await pool.execute("UPDATE reports SET status = 'queued', claimed_by = NULL, error = NULL WHERE id = $1 "
                           "AND status IN ('building', 'failed')", row["id"])
        from qc6 import events
        await events.record(pool, row["run_id"], "connection_lost",
                            f"Report {row['id']} paused: the database connection was lost; it is built again from the start "
                            f"(reconnected after {o.attempts} attempt{'s' if o.attempts != 1 else ''})",
                            report_id=row["id"], **{k: v for k, v in o.summary().items() if k in ("lost_at", "restored_at", "attempts")})
        connectivity.clear_status(settings.data_dir, f"{worker_id}-reports")
        return row["id"]


async def _process_claimed(pool, row) -> Optional[int]:
    from qc6 import events
    if row["kind"] != "package":                 # Phase 3.5: an Excel or PDF report asked for in the Report Centre
        from qc6 import report_centre
        from qc6 import connectivity
        try:
            r = await report_centre.build(pool, row["id"])
            await events.record(pool, row["run_id"], "report", f"{report_centre.KINDS[r['kind']]['label']} ready: "
                                f"{r['size'] / 1048576:.1f} MB", report_id=row["id"])
        except connectivity.ConnectionLost:
            raise
        except Exception:
            log.warning("report %s (%s) of run %s failed", row["id"], row["kind"], row["run_id"], exc_info=True)
        return row["id"]
    site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", row["site_id"]))
    from qc6 import connectivity
    try:
        pkg = await build_for_run(pool, row["run_id"], site, report_id=row["id"])
        await events.record(pool, row["run_id"], "report", f"Report package ready: {pkg['files']} files, "
                            f"{pkg['size'] / 1048576:.1f} MB (ZIP)", report_id=pkg["id"])
    except connectivity.ConnectionLost:
        raise
    except Exception:
        log.warning("report package for run %s failed", row["run_id"], exc_info=True)
    if row["send_mail"]:
        try:
            from qc6 import mailer, schedules
            if not await schedules.after_report(pool, row["run_id"], site):     # a scheduled check e-mails by its own rules
                await mailer.after_run(pool, row["run_id"], site)
        except Exception:
            log.warning("summary e-mail after run %s failed", row["run_id"], exc_info=True)
    return row["id"]


async def process_queue(pool, worker_id: str = "inline") -> int:
    n = 0
    while await process_one(pool, worker_id) is not None:
        n += 1
    return n


async def build_for_run(pool, run_id: int, site: Dict[str, Any], report_id: Optional[int] = None) -> Dict[str, Any]:
    """Build the package of a check, store it under runs/<id>/package/ and record it in `reports`. Times in it are in
    the site's time zone (qc6.timezones)."""
    with timezones.reporting(site):
        return await _build_for_run(pool, run_id, site, report_id)


async def _build_for_run(pool, run_id: int, site: Dict[str, Any], report_id: Optional[int] = None) -> Dict[str, Any]:
    import asyncio
    base, out_dir, zip_path = _names(run_id, site)
    host = site.get("primary_host") or "site"
    if report_id is not None:
        rid = report_id
        await pool.execute("UPDATE reports SET status = 'building', file_name = $2, path = $3 WHERE id = $1",
                           rid, base + ".zip", zip_path)
    else:
        rid = await pool.fetchval("""INSERT INTO reports (run_id, site_id, kind, file_name, path, status)
                                     VALUES ($1, $2, 'package', $3, $4, 'building') RETURNING id""",
                                  run_id, site["id"], base + ".zip", zip_path)
    t0 = time.perf_counter()
    summary = None
    try:
        templates = {r["url"]: r["name"] for r in await pool.fetch(
            "SELECT p.url, t.name FROM pages p JOIN templates t ON t.id = p.template_id WHERE p.run_id = $1", run_id)}

        async def management() -> Optional[str]:
            try:
                from qc6 import smt_report
                # cache: the crawl-file figures are kept (exact-input key, qc6.report_cache), so the management report
                # asked for next in the Report Centre doesn't read the 2M-link check again
                return await smt_report.report_file(pool, site, run_id, cache=True)
            except Exception as e:                          # noqa: BLE001 - the rest of the package still helps
                from qc6 import connectivity
                if connectivity.is_db_connection_error(e):  # ... but never a package quietly missing it: build it again
                    raise
                log.warning("management report for run %s failed", run_id, exc_info=True)
                return None

        from qc6 import child_process
        pages = await pool.fetchval("SELECT COUNT(*) FROM pages WHERE run_id = $1", run_id) or 0
        if not child_process.worth_it(pages):
            summary = await management()
        seed = await seed_for_run(pool, run_id)
        if os.path.isdir(out_dir):
            shutil.rmtree(out_dir)
        images = ((await pool.fetchval("SELECT options FROM runs WHERE id = $1", run_id)) or {}).get("images", True) is not False
        if child_process.worth_it(pages):
            # A big check: the workbooks and CSV files in another process while the management report is made here
            # (each is a minute of pure Python at 50,000 pages); it is copied in when both are done.
            books = asyncio.create_task(child_process.run(build_files, run_id, host, templates, out_dir, None, seed, site,
                                                        images, summary_later=True, data_dir=settings.data_dir))
            try:
                summary = await management()
            except BaseException:
                books.cancel()
                raise
            files = await books
            if summary and os.path.exists(summary):
                shutil.copyfile(summary, os.path.join(out_dir, "Crawl_Summary.xlsx"))
            else:                                           # no management report: build as before, without it listed
                shutil.rmtree(out_dir, True)
                files = await asyncio.to_thread(build_files, run_id, host, templates, out_dir, summary, seed, site, images)
        else:
            files = await asyncio.to_thread(build_files, run_id, host, templates, out_dir, summary, seed, site, images)
        n = await asyncio.to_thread(zip_dir, out_dir, zip_path)
        size = os.path.getsize(zip_path)
        # the ZIP is verified: the unzipped copies are duplicates (they were about 2/3 of a check's disk use)
        await asyncio.to_thread(shutil.rmtree, out_dir, True)
        await asyncio.to_thread(shutil.rmtree, v5_dir(run_id), True)
        await pool.execute("""UPDATE reports SET status = 'ready', size_bytes = $2, files = $3, compressed = true, finished_at = now(),
                              detail = $4 WHERE id = $1""", rid, size, n,
                           {"rows": files, "seconds": round(time.perf_counter() - t0, 1)})
        await pool.execute("UPDATE reports SET status = 'replaced' WHERE run_id = $1 AND kind = 'package' AND id < $2 AND status = 'ready'",
                           run_id, rid)
        return {"id": rid, "path": zip_path, "size": size, "files": n, "rows": files}
    except Exception as e:
        from qc6 import connectivity
        if await connectivity.classify(pool, e):            # not a fault of the package: built again when the database is back
            raise connectivity.ConnectionLost(e) from e
        log.exception("report package for run %s failed", run_id)
        await pool.execute("UPDATE reports SET status = 'failed', error = $2, finished_at = now() WHERE id = $1",
                           rid, f"{type(e).__name__}: {e}"[:500])
        raise
    finally:
        if summary and os.path.exists(summary):
            os.unlink(summary)


async def seed_for_run(pool, run_id: int) -> Optional[Dict[str, Any]]:
    row = await pool.fetchrow("SELECT id, urls, sitemaps, label, source FROM url_lists WHERE run_id = $1 ORDER BY id DESC LIMIT 1", run_id)
    if row is None:
        opts = await pool.fetchval("SELECT options FROM runs WHERE id = $1", run_id) or {}
        urls = (opts or {}).get("urls") or []
        return {"rows": [[i, u, "", ""] for i, u in enumerate(urls, 1)]} if urls else None
    from qc6 import jobs
    rows = await jobs.url_rows(pool, row["id"], dict(row))
    sitemaps = [s for s in (row["sitemaps"] or []) if str(s).startswith(("http://", "https://"))]
    if row["source"] in ("sitemap", "mixed") and str(row["label"]).startswith(("http://", "https://")):
        sitemaps = list(dict.fromkeys([row["label"]] + sitemaps))
    return {"rows": rows, "sitemaps": sitemaps, "dir": seed_dir(row["id"])}


async def latest(pool, run_id: int) -> Optional[Dict[str, Any]]:
    r = await pool.fetchrow("""SELECT * FROM reports WHERE run_id = $1 AND kind = 'package' AND status IN ('ready', 'building', 'queued')
                               ORDER BY id DESC LIMIT 1""", run_id)
    return dict(r) if r else None
