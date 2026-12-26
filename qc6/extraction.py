"""Custom extraction: pull values out of every crawled page with CSS selectors, XPath or a regular expression, the way
a desktop SEO spider's "custom extraction" does (prices, authors, dates, SKUs, breadcrumbs, schema values, tag IDs …).

Per site (settings.custom_extract), up to 20 rules:
  {"name": "Price", "kind": "css",   "expr": ".price",                  "value": "text"}
  {"name": "Author","kind": "xpath", "expr": "//meta[@name='author']/@content"}
  {"name": "GTM id","kind": "regex", "expr": "GTM-[A-Z0-9]+"}
  value: "text" (the element's text, default), "html" (its HTML), "attr" (an attribute: "attr": "href"),
         "count" (how many matched)
Every match is kept (up to 10 per rule and page, 500 characters each). The values go into the page's facts
(facts.extract = {name: [values]}), so the Custom search screen lists them per page, with a CSV download.
It runs on the HTML the crawl already fetched: no extra requests.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

MAX_RULES = 20
MAX_VALUES = 10
MAX_CHARS = 500
KINDS = ("css", "xpath", "regex")
VALUES = ("text", "html", "attr", "count")


class ExtractError(ValueError):
    pass


def _compile(rule: Dict[str, Any]):
    kind, expr = rule["kind"], rule["expr"]
    if kind == "regex":
        try:
            return re.compile(expr, re.I | re.S)
        except re.error as e:
            raise ExtractError(f"{rule['name']}: the regular expression doesn't work ({e}).")
    from lxml import etree
    if kind == "css":
        from cssselect import GenericTranslator, SelectorError
        try:
            return etree.XPath(GenericTranslator().css_to_xpath(expr))
        except SelectorError as e:
            raise ExtractError(f"{rule['name']}: the CSS selector doesn't work ({e}).")
    try:
        return etree.XPath(expr)
    except etree.XPathSyntaxError as e:
        raise ExtractError(f"{rule['name']}: the XPath doesn't work ({e}).")


def validate(rules: Any) -> List[Dict[str, str]]:
    """Clean the per-site rules; raises ExtractError in plain words."""
    if not isinstance(rules, list):
        raise ExtractError("Custom extraction must be a list of rules.")
    if len(rules) > MAX_RULES:
        raise ExtractError(f"Up to {MAX_RULES} extraction rules.")
    out = []
    for r in rules:
        if not isinstance(r, dict):
            raise ExtractError("Each extraction needs a name, a selector and how to read it.")
        name = " ".join(str(r.get("name") or "").split())[:60]
        expr = str(r.get("expr") or "").strip()[:500]
        kind = r.get("kind") or "css"
        value = r.get("value") or "text"
        attr = " ".join(str(r.get("attr") or "").split())[:60]
        if not name or not expr:
            raise ExtractError("Each extraction needs a name and a selector.")
        if kind not in KINDS:
            raise ExtractError("Use a CSS selector, an XPath or a regular expression.")
        if value not in VALUES:
            raise ExtractError("Read the element's text, its HTML, an attribute, or count the matches.")
        if value == "attr" and kind != "regex" and not re.fullmatch(r"[A-Za-z_:][\w:.-]*", attr):
            raise ExtractError(f"{name}: say which attribute to read (for example href, content, src).")
        clean = {"name": name, "kind": kind, "expr": expr, "value": value}
        if value == "attr":
            clean["attr"] = attr
        _compile(clean)
        out.append(clean)
    if len({r["name"].lower() for r in out}) != len(out):
        raise ExtractError("Give each extraction its own name.")
    return out


class Extractor:
    """Compiled rules, reused for every page (thread-safe: XPath objects are only read)."""

    def __init__(self, rules: Optional[List[Dict[str, Any]]]):
        self.rules = [(r, _compile(r)) for r in (rules or [])[:MAX_RULES]]

    def __bool__(self) -> bool:
        return bool(self.rules)

    def run(self, html: str, limit: int = 3_000_000) -> Dict[str, List[str]]:
        if not self.rules or not html:
            return {}
        html = html[:limit]
        doc = None
        # A NUL byte near the start means binary content (a PDF, an image served as a page), not HTML: no CSS/XPath
        # values. Decided here, not by the parser: libxml2 < 2.14 wraps such text in an implied <p>, 2.14 doesn't,
        # and the lxml wheels for different platforms bundle different libxml2 versions.
        if any(r["kind"] != "regex" for r, _ in self.rules) and "\x00" not in html[:8000]:
            import lxml.html
            try:
                doc = lxml.html.document_fromstring(html.encode("utf-8", "replace"),
                                                    parser=lxml.html.HTMLParser(encoding="utf-8", remove_comments=True))
            except Exception:                           # noqa: BLE001  not HTML at all
                doc = None
        out: Dict[str, List[str]] = {}
        for r, comp in self.rules:
            vals: List[str] = []
            if r["kind"] == "regex":
                ms = list(comp.finditer(html))
                if r["value"] == "count":
                    vals = [str(len(ms))]
                else:
                    vals = [(m.group(1) if m.re.groups else m.group(0)) or "" for m in ms[:MAX_VALUES]]
            elif doc is not None:
                try:
                    res = comp(doc)
                except Exception:                       # noqa: BLE001  e.g. an XPath function error on this page
                    res = []
                vals = _values(res, r)
            out[r["name"]] = [" ".join(v.split())[:MAX_CHARS] for v in vals if v is not None and str(v).strip()][:MAX_VALUES] \
                if r["value"] != "count" else vals
        return out


def _values(res: Any, r: Dict[str, Any]) -> List[str]:
    from lxml import etree
    if isinstance(res, (str, bytes)):                  # XPath string(), concat() …
        res = [res]
    elif isinstance(res, (int, float, bool)):          # count(), boolean()
        v = int(res) if isinstance(res, float) and res.is_integer() else res
        return [str(v)]
    res = list(res or [])
    if r["value"] == "count":
        return [str(len(res))]
    out: List[str] = []
    for x in res[:MAX_VALUES]:
        if isinstance(x, (str, bytes)):                # @attr or text() in the XPath itself
            out.append(x.decode() if isinstance(x, bytes) else str(x))
        elif r["value"] == "attr":
            out.append(x.get(r.get("attr", "")) or "")
        elif r["value"] == "html":
            out.append(etree.tostring(x, encoding="unicode", method="html", with_tail=False))
        else:
            out.append(x.text_content() if hasattr(x, "text_content") else "".join(x.itertext()))
    return out


# ------------------------------------------------------------------ results (pages.facts.extract)
async def latest_run(pool, site_id: int) -> Optional[int]:
    return await pool.fetchval("""SELECT max(p.run_id) FROM pages p JOIN runs r ON r.id = p.run_id
                                  WHERE r.site_id = $1 AND r.status = 'completed' AND p.facts ? 'extract'""", site_id)


async def results(pool, site_id: int, run_id: Optional[int], q: str = "", offset: int = 0, limit: int = 100) -> Dict[str, Any]:
    """{run_id, names, total, rows: [{url, http_status, values: {name: [..]}}]} for one check."""
    rid = run_id or await latest_run(pool, site_id)
    if rid is None:
        return {"run_id": None, "names": [], "total": 0, "rows": [], "filled": {}}
    where = "p.run_id = $1 AND p.facts ? 'extract'" + (" AND (p.url ILIKE $2 OR (p.facts->'extract')::text ILIKE $2)" if q else "")
    args: List[Any] = [rid] + ([f"%{q}%"] if q else [])
    total = await pool.fetchval(f"SELECT count(*) FROM pages p WHERE {where}", *args)
    rows = await pool.fetch(f"""SELECT p.url, p.http_status, p.facts->'extract' AS ext FROM pages p WHERE {where}
                                ORDER BY p.url OFFSET {int(offset)} LIMIT {int(min(limit, 500))}""", *args)
    filled = {r["k"]: r["n"] for r in await pool.fetch(
        """SELECT k, count(*) AS n FROM pages p, jsonb_each(p.facts->'extract') AS e(k, v)
           WHERE p.run_id = $1 AND jsonb_array_length(v) > 0 GROUP BY k""", rid)}
    pages = await pool.fetchval("SELECT count(*) FROM pages WHERE run_id = $1", rid)
    names = sorted(filled, key=lambda k: (-filled[k], k))
    return {"run_id": rid, "names": names, "total": total, "pages": pages, "filled": filled,
            "rows": [{"url": r["url"], "http_status": r["http_status"], "values": r["ext"] or {}} for r in rows]}


async def csv_rows(pool, run_id: int, names: List[str]):
    """One row per page; several values in one cell joined with ' | '."""
    import csv
    import io
    from qc6.inventory import _cell
    buf = io.StringIO()
    w = csv.writer(buf)
    buf.write("﻿")
    w.writerow(["URL", "Status"] + names)
    yield buf.getvalue()
    async with pool.acquire() as conn:
        async with conn.transaction():
            n = 0
            async for r in conn.cursor("""SELECT url, http_status, facts->'extract' AS ext FROM pages
                                          WHERE run_id = $1 AND facts ? 'extract' ORDER BY url""", run_id):
                ext = r["ext"] or {}
                buf = io.StringIO()
                csv.writer(buf).writerow([_cell(r["url"]), r["http_status"] or ""] +
                                         [_cell(" | ".join(ext.get(k) or [])) for k in names])
                yield buf.getvalue()
                n += 1
