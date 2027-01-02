"""Content quality reports: the check's content.db (qc6.content_quality) read back into one temporary SQLite "spill"
(so a large check never sits in memory), then the API's summary and issue list and the 12-sheet workbook
Website_Content_Quality_Intelligence_Report.xlsx.

Cross-page work happens here, not in the crawl: the same mistake on many pages is grouped (every occurrence kept),
blocks of main content repeated across pages are exact duplicates, pages whose main text simhashes lie within 3 bits
are near duplicates (navigation, header and footer text is never compared: it repeats by design), a site using two
spelling conventions is told once, and the issues are compared with the site's previous check (new / unchanged /
suggestion changed / not found again).

Review and fixing (table content_reviews, migration 038): Detected -> Under review -> Approved -> Fixed ->
Revalidated, or Rejected / False positive, and Reopened when a fixed issue is found again. An issue is revalidated only
when its page was analysed again, the issue is gone, the original text is no longer in that part of the page and
the approved correction (when one was given) is there; a page that was simply crawled again proves nothing.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from collections import defaultdict
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from qc6 import content_quality as CQ
from qc6 import timezones

VERSION = 1
FILENAME = "Website_Content_Quality_Intelligence_Report.xlsx"
SHEET_MAX_ROWS = 1_048_576
CELL_MAX = 32_000
NEAR_BITS = 3                    # simhash distance for near-duplicate pages (of 64)
BUCKET_MAX = 500                 # near-duplicate candidates compared per simhash band value (a larger bucket is sampled)

STATES = ("detected", "under_review", "approved", "fixed", "revalidated", "rejected", "false_positive", "reopened")
STATE_LABEL = {"detected": "Detected", "under_review": "Under review", "approved": "Approved", "fixed": "Fixed",
               "revalidated": "Revalidated", "rejected": "Rejected", "false_positive": "False positive",
               "reopened": "Reopened"}
LABEL_STATE = {v: k for k, v in STATE_LABEL.items()}
# allowed moves (anything may go back to under_review; fixed -> revalidated / reopened is the revalidation's)
TRANSITIONS = {"detected": {"under_review", "approved", "rejected", "false_positive", "fixed"},
               "under_review": {"approved", "rejected", "false_positive", "detected", "fixed"},
               "approved": {"fixed", "under_review", "rejected"},
               "fixed": {"revalidated", "reopened", "under_review"},
               "revalidated": {"reopened", "under_review"},
               "rejected": {"under_review", "detected"},
               "false_positive": {"under_review", "detected"},
               "reopened": {"under_review", "approved", "fixed", "rejected", "false_positive"}}
CLOSED = {"revalidated", "rejected", "false_positive"}

SEV_LABEL = {"high": "High", "medium": "Medium", "low": "Low", "info": "Informational"}
SEV_RANK = {"high": 0, "medium": 1, "low": 2, "info": 3}
BAND_LABEL = {"high": "High confidence", "likely": "Likely", "review": "Manual review"}
PRIO_LABEL = {"P1": "P1 - Fix now", "P2": "P2 - Fix soon", "P3": "P3 - Minor", "P4": "P4 - Optional"}
CAT_LABEL = {"spelling": "Spelling", "grammar": "Grammar", "punctuation": "Punctuation", "style": "Style",
             "language": "Language", "duplicate": "Duplicate", "quality": "Content quality"}

SHEETS = {"summary": "01 Executive Summary", "pages": "02 Page-wise Summary", "spelling": "03 Spelling Details",
          "grammar": "04 Grammar Details", "punct": "05 Punctuation & Formatting", "dups": "06 Duplicate Content",
          "lang": "07 Language Analysis", "global": "08 Global Repeated Mistakes", "extract": "09 Content Extraction",
          "quality": "10 Content Quality", "tracker": "11 Fix Priority & Action", "rules": "12 Dictionary & Rules"}


def url_key(u: str) -> str:
    return (u or "").split("#", 1)[0]


def issue_key(url: str, it: Dict[str, Any]) -> str:
    """Stable across checks: the page, the rule, the text (or the finding's anchor: a punctuation mark, whose `orig` is
    the text around it), the element and its occurrence number on the page."""
    what = it.get("anchor") if it.get("anchor") is not None else (it.get("orig") or "")
    raw = "|".join((url_key(url), it["rule"], what.lower(), it.get("tag") or "", str(it.get("occ") or 1)))
    return hashlib.blake2b(raw.encode("utf-8"), digest_size=10).hexdigest()


def group_key(it: Dict[str, Any]) -> str:
    return f"{it['rule']}|{(it.get('orig') or '').lower()}"


def _clip(v: Any, n: int = CELL_MAX) -> Any:
    if isinstance(v, str) and len(v) > n:
        return v[:n - 30] + " ... [cut at Excel's cell limit]"
    return v


# ------------------------------------------------------------------------------------------------ spill
SPILL_SQL = """
PRAGMA journal_mode = OFF; PRAGMA synchronous = OFF;
CREATE TABLE pg (url TEXT PRIMARY KEY, title TEXT, template TEXT, lang TEXT, lconf INTEGER, declared TEXT, mixed INTEGER,
                 words INTEGER, sentences INTEGER, blocks INTEGER, paragraphs INTEGER, hidden INTEGER, main_words INTEGER,
                 avg_sentence REAL, flesch REAL, long_sentences INTEGER, top_term TEXT, top_share REAL, sim TEXT,
                 truncated INTEGER, suppressed INTEGER, dropped INTEGER, n INTEGER, n_spelling INTEGER,
                 n_grammar INTEGER, n_punct INTEGER, n_style INTEGER, n_language INTEGER, n_dup INTEGER,
                 n_quality INTEGER, n_high INTEGER, n_review INTEGER, max_sev TEXT, prio TEXT, lang_words TEXT);
CREATE TABLE iss (id TEXT, url TEXT, rule TEXT, cat TEXT, orig TEXT, sugg TEXT, sentence TEXT, sugg_sentence TEXT,
                  tag TEXT, path TEXT, section TEXT, lang TEXT, conf INTEGER, band TEXT, sev TEXT, prio TEXT,
                  method TEXT, why TEXT, rec TEXT, occ INTEGER, gkey TEXT, change TEXT);
CREATE TABLE blk (url TEXT, seq INTEGER, tag TEXT, path TEXT, section TEXT, lang TEXT, lconf REAL, words INTEGER,
                  chars INTEGER, visible INTEGER, h TEXT, norm TEXT, raw TEXT);
CREATE TABLE gone (id TEXT, url TEXT, rule TEXT, cat TEXT, orig TEXT, sugg TEXT, tag TEXT, sev TEXT);
CREATE TABLE var (word TEXT, n INTEGER);
"""


def build_spill(content_db: str, templates: Optional[Dict[str, str]] = None, prev_db: Optional[str] = None,
                dir: Optional[str] = None) -> str:
    """content.db -> a temporary SQLite file with pages, issues and blocks (the caller removes it), in dir (default:
    the system's temporary folder)."""
    fd, spill = tempfile.mkstemp(suffix=".qc6-content.sqlite", dir=dir)
    os.close(fd)
    c = sqlite3.connect(spill)
    try:
        c.executescript(SPILL_SQL)
        prev: Dict[str, Tuple[str, str, str, str, str, str, str]] = {}
        if prev_db and os.path.exists(prev_db):
            for rec in CQ.read_pages(prev_db):
                for it in rec.get("issues") or []:
                    prev[issue_key(rec["url"], it)] = (rec["url"], it["rule"], it["cat"], it.get("orig") or "",
                                                       it.get("sugg") or "", it.get("tag") or "", it.get("sev") or "")
        variants: Dict[str, int] = defaultdict(int)
        seen: set = set()
        pages = issues = blocks = []                   # batches
        pages, issues, blocks = [], [], []

        def flush() -> None:
            c.executemany(f"INSERT OR REPLACE INTO pg VALUES ({','.join('?' * 35)})", pages)
            c.executemany(f"INSERT INTO iss VALUES ({','.join('?' * 22)})", issues)
            c.executemany(f"INSERT INTO blk VALUES ({','.join('?' * 13)})", blocks)
            pages.clear()
            issues.clear()
            blocks.clear()
        for rec in CQ.read_pages(content_db):
            url = rec["url"]
            st, lg = rec.get("stats") or {}, rec.get("lang") or {}
            title = next((b.get("norm") for b in rec.get("blocks") or [] if b.get("tag") == "title"), None)
            n = defaultdict(int)
            n_high = n_review = 0
            max_sev, best_prio = None, None
            for it in rec.get("issues") or []:
                k = issue_key(url, it)
                if k in seen:
                    continue                           # never the same finding twice
                seen.add(k)
                n[it["cat"]] += 1
                n_high += it["band"] == "high"
                n_review += it["band"] == "review"
                if max_sev is None or SEV_RANK[it["sev"]] < SEV_RANK[max_sev]:
                    max_sev = it["sev"]
                if best_prio is None or it["prio"] < best_prio:
                    best_prio = it["prio"]
                p = prev.pop(k, None)
                change = "" if not prev_db else ("New" if p is None else
                                                  ("Unchanged" if p[4] == (it.get("sugg") or "") else "Suggestion changed"))
                issues.append((k, url, it["rule"], it["cat"], it.get("orig"), it.get("sugg"), it.get("sentence"),
                               it.get("sugg_sentence"), it.get("tag"), it.get("path"), it.get("section"), it.get("lang"),
                               it["conf"], it["band"], it["sev"], it["prio"], it.get("method"), it.get("why"),
                               it.get("rec"), it.get("occ"), group_key(it), change))
            for d in (rec.get("variants") or {}).values():
                for w, cnt in d.items():
                    variants[w] += int(cnt)
            for b in rec.get("blocks") or []:
                blocks.append((url, b.get("seq"), b.get("tag"), b.get("path"), b.get("section"), b.get("lang"),
                               b.get("lconf"), b.get("words"), b.get("chars"), int(bool(b.get("visible", True))),
                               b.get("h"), b.get("norm"), b.get("raw")))
            total = sum(n.values())
            pages.append((url, title, (templates or {}).get(url), lg.get("page"), lg.get("conf"), lg.get("declared"),
                          int(bool(lg.get("mixed"))), st.get("words"), st.get("sentences"), st.get("blocks"),
                          st.get("paragraphs"), st.get("hidden_blocks"), st.get("main_words"), st.get("avg_sentence"),
                          st.get("flesch"), st.get("long_sentences"), st.get("top_term"), st.get("top_share"),
                          rec.get("sim"), int(bool(rec.get("truncated"))), rec.get("suppressed") or 0,
                          rec.get("dropped") or 0, total, n["spelling"], n["grammar"], n["punctuation"], n["style"],
                          n["language"], n["duplicate"], n["quality"], n_high, n_review, max_sev, best_prio,
                          json.dumps(lg.get("words") or {}, ensure_ascii=False)))
            if len(issues) > 5000 or len(blocks) > 20000 or len(pages) > 2000:
                flush()
        flush()
        analysed = {r[0] for r in c.execute("SELECT url FROM pg")}
        c.executemany("INSERT INTO gone VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                      [(k, *v) for k, v in prev.items() if v[0] in analysed])
        c.executemany("INSERT INTO var VALUES (?, ?)", sorted(variants.items()))
        c.executescript("""CREATE INDEX iss_url ON iss (url); CREATE INDEX iss_g ON iss (gkey); CREATE INDEX iss_id ON iss (id);
                           CREATE INDEX blk_url ON blk (url); CREATE INDEX blk_h ON blk (h);""")
        c.commit()
    except BaseException:
        c.close()
        os.unlink(spill)
        raise
    c.close()
    return spill


def _con(spill: str) -> sqlite3.Connection:
    c = sqlite3.connect(spill)
    c.row_factory = sqlite3.Row
    return c


# ------------------------------------------------------------------------------------------------ cross-page analysis
def duplicate_groups(c: sqlite3.Connection, min_words: int = 8) -> List[Dict[str, Any]]:
    """Exact: a main-content block on two or more pages. Near: pages whose main text is within NEAR_BITS of each
    other (simhash), exact page copies included. Navigation, header, footer and forms are never compared."""
    out: List[Dict[str, Any]] = []
    for r in c.execute("""SELECT h, count(DISTINCT url) AS pages, count(*) AS n, min(norm) AS text, min(tag) AS tag,
                                 group_concat(DISTINCT url) AS urls, group_concat(DISTINCT path) AS paths
                          FROM blk WHERE section = 'main' AND words >= ? AND tag NOT LIKE 'jsonld%'
                                AND tag NOT LIKE 'meta%' AND tag NOT LIKE 'img@%' AND tag != 'title'
                          GROUP BY h HAVING count(DISTINCT url) > 1 ORDER BY pages DESC, n DESC""", (min_words,)):
        out.append({"type": "Exact duplicate block", "text": r["text"] or "", "similarity": 100, "n": r["n"],
                    "pages": r["pages"], "urls": sorted((r["urls"] or "").split(",")), "tag": r["tag"],
                    "paths": sorted(set((r["paths"] or "").split(",")))[:10],
                    "rec": "The same paragraph is in the main content of several pages: write page-specific text, or "
                           "keep one page as the source and link to it."})
    sims = [(r["url"], int(r["sim"], 16)) for r in c.execute("SELECT url, sim FROM pg WHERE sim IS NOT NULL ORDER BY url")]
    parent = {u: u for u, _ in sims}

    def find(u: str) -> str:
        while parent[u] != u:
            parent[u] = parent[parent[u]]
            u = parent[u]
        return u
    best: Dict[Tuple[str, str], int] = {}
    for band_i in range(4):
        buckets: Dict[int, List[Tuple[str, int]]] = defaultdict(list)
        for u, s in sims:
            buckets[(s >> (16 * band_i)) & 0xFFFF].append((u, s))
        for items in buckets.values():
            if len(items) < 2:
                continue
            items = items[:BUCKET_MAX]
            for i in range(len(items)):
                for j in range(i + 1, len(items)):
                    d = bin(items[i][1] ^ items[j][1]).count("1")
                    if d <= NEAR_BITS:
                        a, b = find(items[i][0]), find(items[j][0])
                        if a != b:
                            parent[a] = b
                        key = (items[i][0], items[j][0])
                        best[key] = min(best.get(key, 64), d)
    groups: Dict[str, List[str]] = defaultdict(list)
    for u, _ in sims:
        groups[find(u)].append(u)
    dist: Dict[str, int] = defaultdict(int)
    for (a, _b), d in best.items():
        dist[find(a)] = max(dist[find(a)], d)
    for root, urls in groups.items():
        if len(urls) < 2:
            continue
        d = dist.get(root, 0)
        sim = round(100 * (64 - d) / 64)
        first = c.execute("SELECT norm FROM blk WHERE url = ? AND section = 'main' AND tag IN ('p', 'h1', 'li') "
                          "ORDER BY seq LIMIT 1", (urls[0],)).fetchone()
        out.append({"type": "Identical main text" if d == 0 else "Near-duplicate main text", "text": (first[0] if first else "") or "",
                    "similarity": sim, "n": len(urls), "pages": len(urls), "urls": sorted(urls), "tag": "main",
                    "paths": [], "rec": "These pages say nearly the same thing: merge them, make each one specific, or "
                                        "point the copies to one canonical page."})
    return out


def variant_pairs(c: sqlite3.Connection) -> List[Tuple[str, str, int, int]]:
    """Spelling-convention pairs both used on the site: (Indian / British word, American word, uses, uses)."""
    n = {r[0]: r[1] for r in c.execute("SELECT word, n FROM var")}
    return [(a, b, n[a], n[b]) for a, b in CQ.VARIANTS if n.get(a) and n.get(b)]


# ------------------------------------------------------------------------------------------------ reviews
def revalidate(c: sqlite3.Connection, reviews: Dict[str, Dict[str, Any]]) -> Dict[str, Tuple[str, Optional[str]]]:
    """For each reviewed issue: (the result in words, the state it should move to or None). Evidence only: an issue
    is 'revalidated' when its page was analysed in this check, the issue isn't found, the original text isn't in the
    page's text any more and the approved correction (when given) is."""
    out: Dict[str, Tuple[str, Optional[str]]] = {}
    if not reviews:
        return out
    c.execute("CREATE TEMP TABLE IF NOT EXISTS rv (id TEXT PRIMARY KEY)")
    c.execute("DELETE FROM temp.rv")
    c.executemany("INSERT OR IGNORE INTO temp.rv VALUES (?)", [(k,) for k in reviews])
    present = {r[0] for r in c.execute("SELECT DISTINCT id FROM iss WHERE id IN (SELECT id FROM temp.rv)")}
    analysed: Dict[str, bool] = {}
    for k, rv in reviews.items():
        st = rv.get("state") or "detected"
        url = rv.get("page_url") or ""
        if k in present:
            if st in ("fixed", "revalidated"):
                out[k] = ("Found again in this check: reopened", "reopened")
            else:
                out[k] = ("Still present", None)
            continue
        if url not in analysed:
            analysed[url] = c.execute("SELECT 1 FROM pg WHERE url = ?", (url,)).fetchone() is not None
        if not analysed[url]:
            out[k] = ("Not re-checked: the page isn't in this check", None)
            continue
        text = " \n ".join(r[0] or "" for r in c.execute("SELECT norm FROM blk WHERE url = ?", (url,)))
        orig = (rv.get("original") or "").strip()
        corr = (rv.get("approved_correction") or "").strip()
        if orig and _contains_word(text, orig):
            out[k] = ("The original text is still on the page (the finding itself may have moved): check", None)
        elif corr and corr.lower() not in text.lower():
            out[k] = ("The issue is gone but the approved correction isn't on the page: check", None)
        elif st in ("fixed", "approved", "reopened"):
            out[k] = ("Revalidated: the issue is gone and the corrected text is on the page"
                      if corr else "Revalidated: the issue and the original text are gone", "revalidated")
        elif st in CLOSED:
            out[k] = ("Not found in this check", None)
        else:
            out[k] = ("Not found in this check (not marked fixed)", None)
    return out


def _contains_word(text: str, word: str) -> bool:
    import re
    return re.search(r"(?<![\w])" + re.escape(word) + r"(?![\w])", text, re.I) is not None


# ------------------------------------------------------------------------------------------------ API views
def summary(spill: str, reviews: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    c = _con(spill)
    try:
        t = c.execute("""SELECT count(*) AS pages, coalesce(sum(blocks), 0) AS blocks, coalesce(sum(words), 0) AS words,
                                sum(n > 0) AS affected, sum(truncated) AS truncated, coalesce(sum(suppressed), 0) AS sup,
                                coalesce(sum(dropped), 0) AS dropped FROM pg""").fetchone()
        cats = {r[0]: r[1] for r in c.execute("SELECT cat, count(*) FROM iss GROUP BY cat")}
        sev = {r[0]: r[1] for r in c.execute("SELECT sev, count(*) FROM iss GROUP BY sev")}
        band = {r[0]: r[1] for r in c.execute("SELECT band, count(*) FROM iss GROUP BY band")}
        langs = {r[0] or "und": r[1] for r in c.execute("SELECT lang, count(*) FROM pg GROUP BY lang")}
        change = {r[0]: r[1] for r in c.execute("SELECT change, count(*) FROM iss WHERE change != '' GROUP BY change")}
        gone = c.execute("SELECT count(*) FROM gone").fetchone()[0]
        top = [dict(r) for r in c.execute("""SELECT rule, cat, min(orig) AS orig, min(sugg) AS sugg, count(*) AS n,
                                                    count(DISTINCT url) AS pages FROM iss
                                             WHERE cat IN ('spelling', 'grammar', 'punctuation')
                                             GROUP BY gkey ORDER BY n DESC, pages DESC LIMIT 10""")]
        worst = [dict(r) for r in c.execute("""SELECT url, title, n, n_spelling, n_grammar, n_punct FROM pg WHERE n > 0
                                               ORDER BY n_spelling + n_grammar + n_punct DESC, n DESC, url LIMIT 10""")]
        dups = duplicate_groups(c)
        states: Dict[str, int] = defaultdict(int)
        for rv in (reviews or {}).values():
            states[rv.get("state") or "detected"] += 1
        return {"pages": t["pages"], "blocks": t["blocks"], "words": t["words"], "affected_pages": t["affected"] or 0,
                "truncated_pages": t["truncated"] or 0, "suppressed": t["sup"], "not_listed": t["dropped"],
                "issues": sum(cats.values()), "by_category": cats, "by_severity": sev, "by_confidence": band,
                "languages": langs, "change": dict(change, **({"Not found again": gone} if gone else {})),
                "top_mistakes": top, "most_affected": worst,
                "duplicates": {"exact_blocks": sum(1 for d in dups if d["type"] == "Exact duplicate block"),
                               "near_pages": sum(1 for d in dups if d["type"] != "Exact duplicate block")},
                "conventions": [{"a": a, "b": b, "a_n": x, "b_n": y} for a, b, x, y in variant_pairs(c)],
                "reviews": dict(states)}
    finally:
        c.close()


ISSUE_FILTERS = ("url", "cat", "rule", "sev", "band", "lang", "tag", "section", "prio", "change")


def issues(spill: str, filters: Dict[str, Any], offset: int = 0, limit: int = 100, sort: str = "prio",
           q: str = "", ids: Sequence[str] = (), reviews: Optional[Dict[str, Dict[str, Any]]] = None,
           state: str = "", min_conf: int = 0) -> Dict[str, Any]:
    """A page of issues with filters (exact values), search in the text and sort."""
    where, args = [], []
    for k in ISSUE_FILTERS:
        v = filters.get(k)
        if v:
            where.append(f"{k} = ?")
            args.append(v)
    if min_conf:
        where.append("conf >= ?")
        args.append(int(min_conf))
    if q:
        where.append("(orig LIKE ? OR sentence LIKE ? OR url LIKE ? OR sugg LIKE ?)")
        args += [f"%{q}%"] * 4
    sel_ids: Optional[List[str]] = list(ids) if ids else None
    not_ids: Optional[List[str]] = None
    if state:
        other = [k for k, rv in (reviews or {}).items() if (rv.get("state") or "detected") != "detected"]
        if state == "detected":
            not_ids = other
        else:
            keys = [k for k, rv in (reviews or {}).items() if rv.get("state") == state]
            sel_ids = keys if sel_ids is None else [k for k in sel_ids if k in set(keys)]
    if sel_ids is not None:
        where.append("id IN (SELECT id FROM temp.sel)")
    if not_ids:
        where.append("id NOT IN (SELECT id FROM temp.nsel)")
    order = {"prio": "prio, CASE sev WHEN 'high' THEN 0 WHEN 'medium' THEN 1 WHEN 'low' THEN 2 ELSE 3 END, conf DESC, url, rowid",
             "url": "url, rowid", "conf": "conf DESC, url, rowid", "rule": "rule, url, rowid", "cat": "cat, url, rowid"}.get(sort, "prio, url, rowid")
    w = (" WHERE " + " AND ".join(where)) if where else ""
    c = _con(spill)
    try:
        if sel_ids is not None:
            c.execute("CREATE TEMP TABLE sel (id TEXT PRIMARY KEY)")
            c.executemany("INSERT OR IGNORE INTO temp.sel VALUES (?)", [(k,) for k in sel_ids])
        if not_ids:
            c.execute("CREATE TEMP TABLE nsel (id TEXT PRIMARY KEY)")
            c.executemany("INSERT OR IGNORE INTO temp.nsel VALUES (?)", [(k,) for k in not_ids])
        total = c.execute(f"SELECT count(*) FROM iss{w}", args).fetchone()[0]
        rows = [dict(r) for r in c.execute(f"SELECT * FROM iss{w} ORDER BY {order} LIMIT ? OFFSET ?",
                                           [*args, max(1, min(int(limit), 1000)), max(0, int(offset))])]
        gcount = {}
        for r in rows:
            if r["gkey"] not in gcount:
                gcount[r["gkey"]] = c.execute("SELECT count(*), count(DISTINCT url) FROM iss WHERE gkey = ?",
                                              (r["gkey"],)).fetchone()
            r["site_occurrences"], r["site_pages"] = gcount[r["gkey"]]
            rv = (reviews or {}).get(r["id"]) or {}
            r["review"] = {k: rv.get(k) for k in ("state", "approved_correction", "owner", "note", "fix_date",
                                                  "decided_at", "revalidation")} if rv else {"state": "detected"}
        return {"total": total, "offset": offset, "limit": limit, "items": rows}
    finally:
        c.close()


# ------------------------------------------------------------------------------------------------ workbook
class _Book:
    def __init__(self, path: str, site: str, run_id: Any) -> None:
        from qc6 import sheet_safe
        from qc6 import xlsx_style as X
        self.X = X
        self.wb = sheet_safe.xlsx_workbook(path, {"constant_memory": True, "strings_to_urls": False,
                                                  "strings_to_numbers": False})
        self.st = X.XwStyle(self.wb)
        self.st.set_properties(X.properties("Website content quality intelligence report", site, run_id,
                                            "content quality workbook"))
        dark_orange, light_yellow = ("#F4C7A6", "#7A2E05"), ("#FDF7DF", "#6B5A00")
        self.sev_pal = {"Critical": X.ERROR, "High": dark_orange, "Medium": X.SERIOUS, "Low": X.WARNING,
                        "Informational": X.INFO}
        self.band_pal = {"High confidence": X.SUCCESS, "Likely": X.INFO, "Manual review": light_yellow}
        self.state_pal = {"Fixed": X.SUCCESS, "Revalidated": X.SUCCESS, "Under review": light_yellow,
                          "Approved": X.INFO, "Reopened": X.ERROR, "Rejected": X.NEUTRAL, "False positive": X.NEUTRAL}
        self.prio_pal = {PRIO_LABEL["P1"]: dark_orange, PRIO_LABEL["P2"]: X.SERIOUS, PRIO_LABEL["P3"]: X.WARNING,
                         PRIO_LABEL["P4"]: X.INFO}
        self.parts: Dict[str, List[Tuple[str, int]]] = {}
        self.counts: Dict[str, int] = {}

    def table(self, key: str, header: List[str], rows: Iterable[Sequence[Any]], widths: Optional[List[int]] = None,
              severity: Sequence[str] = (), band: Sequence[str] = (), state: Sequence[str] = (),
              prio: Sequence[str] = (), dropdown: Optional[Tuple[str, Sequence[str]]] = None,
              empty: str = "Nothing to list for this check.") -> int:
        import itertools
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
            for cols, pal in ((severity, self.sev_pal), (band, self.band_pal), (state, self.state_pal),
                              (prio, self.prio_pal)):
                for col in cols:
                    st.rules(ws, 1, n, idx[col], pal)
            if dropdown:
                col, values = dropdown
                ws.data_validation(1, idx[col], n, idx[col], {"validate": "list", "source": list(values)})
        self.parts[key] = [(ws.get_name(), n) for ws, n in parts]
        self.counts[key] = total
        return total


def _countifs(parts: List[Tuple[str, int]], col: str, val: Optional[str] = None) -> str:
    terms = []
    for name, _n in parts:
        if val is None:
            terms.append(f"MAX(COUNTA('{name}'!${col}:${col})-1,0)")
        else:
            terms.append(f"COUNTIF('{name}'!${col}:${col},\"{val}\")")
    return "=" + ("+".join(terms) if terms else "0")


def _review(reviews: Dict[str, Dict[str, Any]], k: str) -> Dict[str, Any]:
    return reviews.get(k) or {}


DETAIL_COMMON = ["Confidence", "Confidence band", "Severity", "Priority"]


def spelling_rows(c, titles, reviews) -> Iterator[List[Any]]:
    for r in c.execute("SELECT * FROM iss WHERE cat = 'spelling' ORDER BY url, rowid"):
        rv = _review(reviews, r["id"])
        yield [r["id"], r["url"], titles.get(r["url"]), r["orig"], r["sugg"] or "", r["sentence"], r["tag"], r["path"],
               r["section"], CQ.LANGS.get(r["lang"], r["lang"]), r["conf"], BAND_LABEL.get(r["band"], r["band"]),
               r["occ"], SEV_LABEL[r["sev"]], PRIO_LABEL[r["prio"]], r["method"], r["why"], r["rec"],
               STATE_LABEL.get(rv.get("state") or "detected"), r["change"] or ""]


SPELL_HEADER = ["Issue ID", "URL", "Page title", "Incorrect word", "Suggested correction", "Full sentence", "HTML element",
                "DOM selector", "Content section", "Language", "Confidence", "Confidence band", "Occurrence number",
                "Severity", "Priority", "Detection method", "Reason", "Recommendation", "Review status",
                "Since last check"]


def grammar_rows(c, reviews) -> Iterator[List[Any]]:
    for r in c.execute("SELECT * FROM iss WHERE cat IN ('grammar', 'duplicate') ORDER BY url, rowid"):
        rv = _review(reviews, r["id"])
        yield [r["id"], r["url"], r["sentence"], r["sugg_sentence"] or "", r["orig"], r["sugg"] or "",
               CQ.RULES[r["rule"]]["what"] if r["rule"] in CQ.RULES else r["rule"], r["why"], r["tag"], r["path"],
               CQ.LANGS.get(r["lang"], r["lang"]), r["conf"], BAND_LABEL.get(r["band"], r["band"]), SEV_LABEL[r["sev"]],
               PRIO_LABEL[r["prio"]], r["rec"], STATE_LABEL.get(rv.get("state") or "detected"), r["rule"],
               r["change"] or ""]


GRAMMAR_HEADER = ["Issue ID", "URL", "Original sentence", "Suggested sentence", "Incorrect phrase", "Suggested phrase",
                  "Grammar category", "Explanation", "HTML element", "DOM location", "Language", "Confidence",
                  "Confidence band", "Severity", "Priority", "Recommendation", "Review status", "Rule ID",
                  "Since last check"]


def punct_rows(c, reviews) -> Iterator[List[Any]]:
    for r in c.execute("SELECT * FROM iss WHERE cat IN ('punctuation', 'style') ORDER BY cat, url, rowid"):
        rv = _review(reviews, r["id"])
        yield [r["id"], r["url"], r["sentence"], r["orig"], r["sugg"] or "",
               ("Error: " if r["cat"] == "punctuation" else "Style suggestion: ") + CQ.RULES.get(r["rule"], {}).get("what", r["rule"]),
               r["tag"], r["path"], CQ.LANGS.get(r["lang"], r["lang"]), r["conf"], BAND_LABEL.get(r["band"], r["band"]),
               SEV_LABEL[r["sev"]], r["why"], r["rec"], STATE_LABEL.get(rv.get("state") or "detected"), r["rule"]]


PUNCT_HEADER = ["Issue ID", "URL", "Original text", "Problematic section", "Suggested correction", "Error category",
                "HTML element", "DOM location", "Language", "Confidence", "Confidence band", "Severity", "Reason",
                "Recommendation", "Review status", "Rule ID"]


def dup_rows(groups: List[Dict[str, Any]]) -> Iterator[List[Any]]:
    for i, g in enumerate(groups, 1):
        yield [f"D{i:05d}", g["text"], g["type"], g["similarity"], g["n"], g["pages"], "\n".join(g["urls"][:50]) +
               (f"\n... and {len(g['urls']) - 50} more" if len(g["urls"]) > 50 else ""), g["tag"],
               "\n".join(g["paths"]), g["rec"]]


DUP_HEADER = ["Duplicate group ID", "Duplicate text", "Duplicate type", "Similarity score", "Occurrence count",
              "Affected page count", "Affected URLs", "Element type", "DOM locations", "Recommendation"]


def lang_rows(c) -> Iterator[List[Any]]:
    for p in c.execute("SELECT url, lang, lconf, declared, mixed, words FROM pg ORDER BY url"):
        declared = (p["declared"] or "").split("-")[0].lower()
        mism = declared in CQ.SUPPORTED and p["lang"] in CQ.SUPPORTED and p["lang"] != declared
        rec = ("Set lang to the page's language, or check the text." if mism else
               "Nothing is checked in this language." if p["lang"] == "other" else
               "Confirm Hindi or Marathi; set lang." if p["lang"] == "deva" else
               "Mixed languages are normal for Indian audiences; set lang on the parts in the other language." if p["mixed"] else "")
        yield [p["url"], "(whole page)", CQ.LANGS.get(p["lang"], p["lang"]), p["lconf"], p["declared"] or "MISSING",
               "Mixed" if p["mixed"] else "Single", "Unsupported" if p["lang"] == "other" else "Supported", p["words"],
               "Differs from lang" if mism else "", rec]
        for b in c.execute("""SELECT seq, tag, path, lang, lconf, words, norm FROM blk WHERE url = ? AND words >= 4
                              AND lang NOT IN ('en', 'und') ORDER BY seq""", (p["url"],)):
            yield [p["url"], f"{b['tag']} #{b['seq']}: {(b['norm'] or '')[:200]}", CQ.LANGS.get(b["lang"], b["lang"]),
                   round(100 * (b["lconf"] or 0)), p["declared"] or "MISSING",
                   "Mixed" if b["lang"] == "mixed" else "Single", "Unsupported" if b["lang"] == "other" else "Supported",
                   b["words"], "", "Spelling and grammar are checked for English only: review by a speaker."
                   if b["lang"] in ("hi", "mr", "deva", "mixed") else "Nothing is checked in this language."]


LANG_HEADER = ["URL", "Content block", "Detected language", "Language confidence", "Expected language (lang)",
               "Mixed-language status", "Unsupported-language status", "Content word count", "Observation",
               "Recommendation"]


def global_rows(c) -> Iterator[List[Any]]:
    for g in c.execute("""SELECT gkey, rule, cat, min(orig) AS orig, min(sugg) AS sugg, min(lang) AS lang, count(*) AS n,
                                 count(DISTINCT url) AS pages, group_concat(DISTINCT url) AS urls,
                                 min(CASE sev WHEN 'high' THEN 0 WHEN 'medium' THEN 1 WHEN 'low' THEN 2 ELSE 3 END) AS s,
                                 min(prio) AS prio
                          FROM iss WHERE cat IN ('spelling', 'grammar', 'punctuation')
                          GROUP BY gkey HAVING count(*) > 1 ORDER BY n DESC, pages DESC, gkey"""):
        tag = c.execute("SELECT tag, count(*) AS k FROM iss WHERE gkey = ? GROUP BY tag ORDER BY k DESC LIMIT 1",
                        (g["gkey"],)).fetchone()
        urls = sorted((g["urls"] or "").split(","))
        yield [g["orig"], g["sugg"] or "", CAT_LABEL[g["cat"]], CQ.LANGS.get(g["lang"], g["lang"]), g["n"], g["pages"],
               "\n".join(urls[:50]) + (f"\n... and {len(urls) - 50} more (every occurrence is on the detail sheets)"
                                       if len(urls) > 50 else ""),
               tag["tag"] if tag else "", SEV_LABEL[("high", "medium", "low", "info")[g["s"]]], PRIO_LABEL[g["prio"]],
               g["rule"]]


GLOBAL_HEADER = ["Incorrect word or phrase", "Suggested correction", "Category", "Language", "Total occurrences",
                 "Affected page count", "Affected URLs", "Most common element", "Highest severity", "Priority", "Rule ID"]


def extract_rows(c) -> Iterator[List[Any]]:
    for b in c.execute("SELECT * FROM blk ORDER BY url, seq"):
        yield [b["url"], b["tag"], b["seq"], b["path"], b["section"],
               b["raw"] if b["raw"] is not None else (b["norm"] if b["norm"] is not None else "NOT KEPT (page text budget)"),
               b["norm"] if b["norm"] is not None else "NOT KEPT (page text budget)", CQ.LANGS.get(b["lang"], b["lang"]),
               b["words"], b["chars"], "Visible" if b["visible"] else "Hidden (hidden / aria-hidden / display:none)",
               b["h"]]


EXTRACT_HEADER = ["URL", "HTML tag", "Element sequence", "DOM path", "Content section", "Original text",
                  "Normalised text", "Language", "Word count", "Character count", "Visibility", "Fingerprint"]


def quality_rows(c) -> Iterator[List[Any]]:
    for p in c.execute("SELECT * FROM pg ORDER BY url"):
        obs, rec = [], []
        fl = p["flesch"]
        read = "n/a (not English, or under 30 words)" if fl is None else \
            f"Flesch {fl}: " + ("easy" if fl >= 60 else "fairly difficult" if fl >= 50 else "difficult" if fl >= 30 else "very difficult")
        if fl is not None and fl < 30:
            rec.append("Shorter sentences and plainer words would help most readers.")
        if (p["main_words"] or 0) < 150 and p["lang"] in ("en", "mixed"):
            obs.append(f"thin main text ({p['main_words']} English words)")
        if p["long_sentences"]:
            obs.append(f"{p['long_sentences']} sentences over 40 words")
        if p["top_share"] and p["top_share"] > 0.05:
            obs.append(f"'{p['top_term']}' is {round(p['top_share'] * 100, 1)} % of the text")
        if p["n_dup"]:
            obs.append(f"{p['n_dup']} sentences repeated on the page")
        if p["truncated"]:
            obs.append("text kept partly (very long page); every block was still checked")
        structure = f"{p['blocks']} blocks, {p['paragraphs']} paragraphs" + (f", {p['hidden']} hidden" if p["hidden"] else "")
        yield [p["url"], "main", p["main_words"], p["sentences"], p["avg_sentence"], read,
               f"top word: {p['top_term']} ({round((p['top_share'] or 0) * 100, 1)} %)" if p["top_term"] else "",
               structure, "; ".join(obs) or "No observations", " ".join(rec) or
               ("Add useful, specific text." if (p["main_words"] or 0) < 150 and p["lang"] in ("en", "mixed") else "")]


QUALITY_HEADER = ["URL", "Content section", "Word count", "Sentence count", "Average sentence length",
                  "Readability indicators", "Repetition indicators", "Content structure indicators",
                  "Quality observations", "Recommendation"]


def page_rows(c) -> Iterator[List[Any]]:
    for p in c.execute("SELECT * FROM pg ORDER BY url"):
        status = ("Needs fixes" if (p["n_spelling"] + p["n_grammar"] + p["n_punct"] + p["n_language"]) else
                  "Observations only" if p["n"] else "No issues")
        yield [p["url"], p["title"] or "MISSING", p["template"] or "", CQ.LANGS.get(p["lang"], p["lang"]), p["words"],
               p["sentences"], p["n_spelling"], p["n_grammar"], p["n_punct"], p["n_dup"], p["n_style"] + p["n_quality"],
               p["n_high"], p["n_review"], p["n"], SEV_LABEL.get(p["max_sev"], "") if p["max_sev"] else "",
               PRIO_LABEL.get(p["prio"], "") if p["prio"] else "", status, p["suppressed"]]


PAGE_HEADER = ["URL", "Title", "Page type", "Language", "Word count", "Sentence count", "Spelling count", "Grammar count",
               "Punctuation count", "Duplicate count", "Content-quality findings", "High-confidence findings",
               "Review findings", "Total issues", "Highest severity", "Priority", "Content-quality status",
               "Suppressed (low confidence)"]


def tracker_rows(c, reviews, reval) -> Iterator[List[Any]]:
    rank = 0
    for r in c.execute("""SELECT i.*, (SELECT count(DISTINCT url) FROM iss j WHERE j.gkey = i.gkey) AS pages FROM iss i
                          WHERE cat NOT IN ('style', 'quality')
                          ORDER BY prio, CASE sev WHEN 'high' THEN 0 WHEN 'medium' THEN 1 WHEN 'low' THEN 2 ELSE 3 END,
                                   pages DESC, conf DESC, url, rowid"""):
        rank += 1
        rv = _review(reviews, r["id"])
        yield [rank, r["id"], r["url"], r["orig"], r["sugg"] or "", CAT_LABEL[r["cat"]], SEV_LABEL[r["sev"]], r["conf"],
               r["pages"], r["rec"], rv.get("owner") or "", STATE_LABEL.get(rv.get("state") or "detected"),
               rv.get("approved_correction") or "", rv.get("fix_date") or "",
               (reval.get(r["id"]) or ("",))[0], rv.get("note") or "", r["change"] or ""]
    for g in c.execute("SELECT * FROM gone ORDER BY url, rule"):
        rank += 1
        rv = _review(reviews, g["id"])
        res = (reval.get(g["id"]) or ("Not found in this check (not verified as fixed)",))[0]
        yield [rank, g["id"], g["url"], g["orig"], g["sugg"] or "", CAT_LABEL.get(g["cat"], g["cat"]),
               SEV_LABEL.get(g["sev"], g["sev"]), None, None, "Confirm the text was corrected.", rv.get("owner") or "",
               STATE_LABEL.get(rv.get("state") or "detected"), rv.get("approved_correction") or "",
               rv.get("fix_date") or "", res, rv.get("note") or "", "Not found again"]


TRACKER_HEADER = ["Priority rank", "Issue ID", "URL", "Original text", "Suggested correction", "Issue category",
                  "Severity", "Confidence", "Affected URL count", "Recommended action", "Assigned owner", "Status",
                  "Approved correction", "Fix date", "Revalidation result", "Notes", "Since last check"]


def rule_rows(cfg: Dict[str, Any]) -> Iterator[List[Any]]:
    excl = ("URLs, e-mail addresses, domains, phone numbers, @handles and #tags, words with digits (SKUs, GTINs, codes), "
            "file names, snake_case, template tokens, acronyms (up to 6 capitals), CamelCase names, the site's allowlist, "
            "Indian English words (lakh, crore, prepone, ...), code / script / style / svg text")
    conf = (f"bands: high >= {cfg['bands']['high']}, likely >= {cfg['bands']['likely']}, review >= "
            f"{cfg['bands']['review']}, below: not listed (counted)")
    for k, r in CQ.RULES.items():
        yield [k, CAT_LABEL[r["cat"]], r["what"], r["langs"], r["method"], r["conf"], excl if r["cat"] in
               ("spelling", "grammar") else "hidden text, code", r["fix"], conf]
    yield ["(dictionary)", "Spelling", f"{len(CQ.MISSPELLINGS)} curated misspellings, v{CQ.VERSION}", "English",
           CQ.METHOD_LIST, "", "", "", f"locale {cfg['locale']}; optional dictionary: {cfg['dictionary']}"]
    yield ["(conventions)", "Style", f"{len(CQ.VARIANTS)} Indian / British vs American pairs, all accepted", "English",
           "variant pairs", "", "", "Pick one convention per site.", ""]
    yield ["(allowlist)", "Configuration", f"{len(cfg['allow'])} site terms never flagged: " +
           ", ".join(sorted(cfg["allow"])[:100]), "all", "settings.content_quality.allow", "", "", "", ""]


RULE_HEADER = ["Rule ID", "Rule category", "Detection definition", "Supported languages", "Detection method",
               "Confidence criteria", "False-positive exclusions", "Recommendation", "Configuration details"]


def write(path: str, spill: str, meta: Dict[str, Any], reviews: Optional[Dict[str, Dict[str, Any]]] = None,
          cfg: Optional[Dict[str, Any]] = None) -> Dict[str, int]:
    """The 12-sheet workbook (blocking). meta: site, run_id, started_at, finished_at, total_urls."""
    reviews = reviews or {}
    cfg = cfg or CQ.config({})
    c = _con(spill)
    b = _Book(path, meta.get("site") or "", meta.get("run_id"))
    try:
        reval = revalidate(c, reviews)
        titles = {r[0]: r[1] for r in c.execute("SELECT url, title FROM pg")}
        groups = duplicate_groups(c)
        summary_ws = b.wb.add_worksheet(SHEETS["summary"])
        states = [STATE_LABEL[s] for s in STATES]
        b.table("pages", PAGE_HEADER, page_rows(c), [60, 40, 16, 14, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 12, 14, 18, 12],
                severity=["Highest severity"], prio=["Priority"])
        b.table("spelling", SPELL_HEADER, spelling_rows(c, titles, reviews),
                [12, 50, 30, 18, 18, 60, 14, 40, 12, 12, 10, 14, 10, 12, 14, 30, 40, 40, 14, 14],
                severity=["Severity"], band=["Confidence band"], prio=["Priority"], state=["Review status"],
                dropdown=("Review status", states), empty="No spelling findings.")
        b.table("grammar", GRAMMAR_HEADER, grammar_rows(c, reviews),
                [12, 50, 60, 60, 24, 24, 30, 40, 14, 40, 12, 10, 14, 12, 14, 40, 14, 24, 14], severity=["Severity"],
                band=["Confidence band"], prio=["Priority"], state=["Review status"],
                dropdown=("Review status", states), empty="No grammar findings.")
        b.table("punct", PUNCT_HEADER, punct_rows(c, reviews),
                [12, 50, 60, 40, 40, 40, 14, 40, 12, 10, 14, 12, 30, 40, 14, 24], severity=["Severity"],
                band=["Confidence band"], state=["Review status"], dropdown=("Review status", states),
                empty="No punctuation or formatting findings.")
        b.table("dups", DUP_HEADER, dup_rows(groups), [12, 60, 24, 10, 10, 10, 60, 12, 40, 50],
                empty="No duplicate main content across pages.")
        b.table("lang", LANG_HEADER, lang_rows(c), [50, 60, 20, 10, 14, 14, 14, 10, 18, 50])
        b.table("global", GLOBAL_HEADER, global_rows(c), [30, 30, 14, 12, 10, 10, 60, 16, 12, 14, 24],
                severity=["Highest severity"], prio=["Priority"], empty="No mistake occurs more than once.")
        b.table("extract", EXTRACT_HEADER, extract_rows(c), [50, 16, 8, 50, 14, 60, 60, 12, 8, 8, 16, 22])
        b.table("quality", QUALITY_HEADER, quality_rows(c), [50, 10, 10, 10, 10, 30, 30, 30, 50, 50])
        b.table("tracker", TRACKER_HEADER, tracker_rows(c, reviews, reval),
                [8, 14, 50, 30, 30, 14, 12, 10, 10, 40, 18, 14, 30, 14, 40, 40, 14], severity=["Severity"],
                state=["Status"], dropdown=("Status", states), empty="No issues to fix.")
        b.table("rules", RULE_HEADER, rule_rows(cfg), [30, 14, 50, 18, 40, 40, 60, 40, 40])
        _summary(b, summary_ws, c, meta, groups, cfg)
        summary_ws.activate()
        return dict(b.counts)
    finally:
        c.close()
        b.wb.close()


def _summary(b: _Book, ws: Any, c: sqlite3.Connection, meta: Dict[str, Any], groups: List[Dict[str, Any]],
             cfg: Dict[str, Any]) -> None:
    st = b.st
    ws.set_column(0, 0, 44)
    ws.set_column(1, 3, 16)
    ws.set_column(4, 4, 70)
    ws.set_row(0, 24)
    ws.merge_range(0, 0, 0, 4, f"Website content quality: {meta.get('site') or ''}", st.title)
    ws.write_string(1, 0, "Every count below is a formula over the detail sheets; nothing on the site was changed.", st.note)
    pg_parts, sp, gr, pu = (b.parts[k] for k in ("pages", "spelling", "grammar", "punct"))
    tr = b.parts["tracker"]
    t = c.execute("""SELECT count(*), coalesce(sum(blocks), 0), coalesce(sum(words), 0), sum(n > 0), coalesce(sum(suppressed), 0),
                            sum(truncated) FROM pg""").fetchone()
    # each formula's value, counted from the same rows, stored beside it: a reader that doesn't recalculate (a
    # viewer, pandas, LibreOffice by default) shows the count, not 0; Excel recalculates it on opening
    def one(sql: str, *a: Any) -> int:
        return int(c.execute(sql, a).fetchone()[0] or 0)
    cached = {
        "Analysed URLs": one("SELECT count(*) FROM pg"),
        "Spelling findings": one("SELECT count(*) FROM iss WHERE cat = 'spelling'"),
        "Grammar findings": one("SELECT count(*) FROM iss WHERE cat IN ('grammar', 'duplicate') AND substr(rule, 1, 8) = 'GRAMMAR_'"),
        "Duplicate sentences on a page": one("SELECT count(*) FROM iss WHERE cat IN ('grammar', 'duplicate') "
                                             "AND substr(rule, 1, 10) = 'DUPLICATE_'"),
        "Punctuation findings": one("SELECT count(*) FROM iss WHERE cat IN ('punctuation', 'style') AND substr(rule, 1, 6) = 'PUNCT_'"),
        "Style suggestions (not errors)": one("SELECT count(*) FROM iss WHERE cat IN ('punctuation', 'style') "
                                              "AND substr(rule, 1, 6) = 'STYLE_'"),
        "Duplicate content groups across pages": b.counts.get("dups", 0),
        "Pages affected": one("SELECT count(*) FROM pg WHERE n > 0"),
        "High-confidence findings": one("SELECT sum(n_high) FROM pg"),
        "Manual-review findings": one("SELECT sum(n_review) FROM pg"),
        "Issues in the action tracker": b.counts.get("tracker", 0),
    }
    facts: List[Tuple[str, Any, str]] = [
        ("Website", meta.get("site") or "", ""), ("Crawl ID", meta.get("run_id"), ""),
        (f"Crawl started ({timezones.label()})", meta.get("started_at") or "", ""),
        (f"Crawl finished ({timezones.label()})", meta.get("finished_at") or "", ""),
        ("Total URLs in the check", meta.get("total_urls"), "pages the crawl recorded"),
        ("Analysed URLs", _countifs(pg_parts, "A"), "pages with text analysed (HTML pages the crawl parsed)"),
        ("Total extracted content blocks", t[1], "09 Content Extraction has every block kept"),
        ("Total extracted words", t[2], ""),
        ("Spelling findings", _countifs(sp, "A"), "03 Spelling Details"),
        ("Grammar findings", "=" + "+".join(f"COUNTIF('{n}'!$R:$R,\"GRAMMAR_*\")" for n, _ in gr) if gr else "=0",
         "04 Grammar Details (grammar rules)"),
        ("Duplicate sentences on a page", "=" + "+".join(f"COUNTIF('{n}'!$R:$R,\"DUPLICATE_*\")" for n, _ in gr) if gr else "=0",
         "04 Grammar Details (DUPLICATE_SENTENCE)"),
        ("Punctuation findings", "=" + "+".join(f"COUNTIF('{n}'!$P:$P,\"PUNCT_*\")" for n, _ in pu) if pu else "=0",
         "05 Punctuation & Formatting (errors)"),
        ("Style suggestions (not errors)", "=" + "+".join(f"COUNTIF('{n}'!$P:$P,\"STYLE_*\")" for n, _ in pu) if pu else "=0",
         "05 Punctuation & Formatting (style)"),
        ("Duplicate content groups across pages", _countifs(b.parts["dups"], "A"), "06 Duplicate Content"),
        ("Pages affected", "=" + "+".join(f"COUNTIF('{n}'!$N:$N,\">0\")" for n, _ in pg_parts) if pg_parts else "=0",
         "pages with at least one finding"),
        ("High-confidence findings", "=" + "+".join(f"SUM('{n}'!$L:$L)" for n, _ in pg_parts) if pg_parts else "=0",
         f"confidence >= {cfg['bands']['high']}"),
        ("Manual-review findings", "=" + "+".join(f"SUM('{n}'!$M:$M)" for n, _ in pg_parts) if pg_parts else "=0",
         f"confidence {cfg['bands']['review']}-{cfg['bands']['likely'] - 1}: a person decides"),
        ("Low-confidence findings not listed", t[4], f"below {cfg['bands']['review']}: counted, never shown as issues"),
        ("Issues in the action tracker", _countifs(tr, "A"), "11 Fix Priority & Action (errors, no style notes)"),
    ]
    r = 3
    ws.write_row(r, 0, ["Figure", "Value", "", "", "Where it comes from"], st.head)
    for label, value, note in facts:
        r += 1
        ws.write_string(r, 0, label, st.key)
        if isinstance(value, str) and value.startswith("="):
            ws.write_formula(r, 1, value, None, cached.get(label, 0))
        elif isinstance(value, (int, float)):
            ws.write_number(r, 1, value)
        elif value is not None:
            ws.write_string(r, 1, str(value))
        ws.write_string(r, 4, note, st.note)
    r += 2
    ws.write_row(r, 0, ["Severity", "Findings", "", "", ""], st.head)
    sev_first = r + 1
    for sv in ("High", "Medium", "Low", "Informational"):
        r += 1
        ws.write_string(r, 0, sv, st.key)
        f = []
        for key, col in (("spelling", "N"), ("grammar", "N"), ("punct", "L")):
            f += [f"COUNTIF('{n}'!${col}:${col},\"{sv}\")" for n, _ in b.parts[key]]
        sevs = [k for k, v in SEV_LABEL.items() if v == sv]
        n_sev = one(f"SELECT count(*) FROM iss WHERE cat IN ('spelling', 'grammar', 'duplicate', 'punctuation', 'style') "
                    f"AND sev IN ({','.join('?' * len(sevs))})", *sevs) if sevs else 0
        ws.write_formula(r, 1, "=" + ("+".join(f) if f else "0"), None, n_sev)
    sev_last = r
    r += 2
    ws.write_row(r, 0, ["Language (pages)", "Pages", "", "", ""], st.head)
    lang_first = r + 1
    for code, n in c.execute("SELECT lang, count(*) FROM pg GROUP BY lang ORDER BY count(*) DESC"):
        r += 1
        label = CQ.LANGS.get(code, code or "")
        ws.write_string(r, 0, label, st.key)
        ws.write_formula(r, 1, "=" + "+".join(f"COUNTIF('{n2}'!$D:$D,\"{label}\")" for n2, _ in pg_parts), None, n)
    lang_last = r
    r += 2
    ws.write_row(r, 0, ["Top recurring mistakes", "Occurrences", "Pages", "Correction", ""], st.head)
    for g in c.execute("""SELECT min(orig) AS orig, min(sugg) AS sugg, count(*) AS n, count(DISTINCT url) AS p FROM iss
                          WHERE cat IN ('spelling', 'grammar', 'punctuation') GROUP BY gkey ORDER BY n DESC, p DESC LIMIT 10"""):
        r += 1
        ws.write_string(r, 0, g["orig"] or "")
        ws.write_number(r, 1, g["n"])
        ws.write_number(r, 2, g["p"])
        ws.write_string(r, 3, g["sugg"] or "")
    r += 2
    ws.write_row(r, 0, ["Most affected pages", "Findings", "Spelling + grammar", "", ""], st.head)
    for p in c.execute("""SELECT url, n, n_spelling + n_grammar AS sg FROM pg WHERE n > 0
                          ORDER BY n_spelling + n_grammar + n_punct DESC, n DESC, url LIMIT 10"""):
        r += 1
        ws.write_string(r, 0, p["url"])
        ws.write_number(r, 1, p["n"])
        ws.write_number(r, 2, p["sg"])
    r += 2
    ws.write_row(r, 0, ["Insights", "", "", "", ""], st.head)
    insights = []
    top = c.execute("""SELECT min(orig), count(*), count(DISTINCT url) FROM iss WHERE cat = 'spelling'
                       GROUP BY gkey ORDER BY count(*) DESC LIMIT 1""").fetchone()
    if top:
        insights.append(f"The most repeated misspelling is '{top[0]}' ({top[1]} times on {top[2]} pages): fixing it in "
                        "the shared template or component may fix every page at once.")
    prominent = c.execute("SELECT count(*) FROM iss WHERE sev = 'high'").fetchone()[0]
    if prominent:
        insights.append(f"{prominent} high-severity findings are in titles, H1s or descriptions, which search results "
                        "and social cards show: fix those first (P1).")
    for a, bb, x, y in variant_pairs(c)[:3]:
        insights.append(f"Both '{a}' ({x}) and '{bb}' ({y}) are used: both are correct; pick one convention.")
    if groups:
        insights.append(f"{len(groups)} groups of duplicate main content across pages (06 Duplicate Content).")
    if t[5]:
        insights.append(f"{t[5]} very long pages had part of their text left out of the workbook (every block was still "
                        "checked and counted).")
    insights.append("Spelling and grammar are checked for English text; Hindi and Marathi text is identified and measured, "
                    "not spell-checked. Style notes are suggestions, never errors.")
    for s in insights:
        r += 1
        ws.merge_range(r, 0, r, 4, s, st.note)
    sname = SHEETS["summary"]
    ch = b.wb.add_chart({"type": "bar"})
    ch.add_series({"categories": f"='{sname}'!$A${sev_first + 1}:$A${sev_last + 1}",
                   "values": f"='{sname}'!$B${sev_first + 1}:$B${sev_last + 1}", "border": {"none": True}, "gap": 80,
                   "points": [{"fill": {"color": x}} for x in ("#7A2E05", "#C2410C", "#B7791F", "#1D5578")]})
    ch.set_title({"name": "Findings by severity", "name_font": {"size": 11, "bold": True}})
    ch.set_legend({"none": True})
    ch.set_size({"width": 480, "height": 240})
    ws.insert_chart("G4", ch)
    ch = b.wb.add_chart({"type": "bar"})
    ch.add_series({"categories": f"='{sname}'!$A${lang_first + 1}:$A${lang_last + 1}",
                   "values": f"='{sname}'!$B${lang_first + 1}:$B${lang_last + 1}", "fill": {"color": "#1D5578"},
                   "border": {"none": True}, "gap": 80})
    ch.set_title({"name": "Pages by language", "name_font": {"size": 11, "bold": True}})
    ch.set_legend({"none": True})
    ch.set_size({"width": 480, "height": 240})
    ws.insert_chart("G18", ch)
    ch = b.wb.add_chart({"type": "bar"})
    cat_first = 4 + 9                                   # rows of the spelling .. punctuation facts (1-based below)
    ch.add_series({"categories": f"='{sname}'!$A${cat_first}:$A${cat_first + 4}",
                   "values": f"='{sname}'!$B${cat_first}:$B${cat_first + 4}", "fill": {"color": "#1D5578"},
                   "border": {"none": True}, "gap": 80})
    ch.set_title({"name": "Findings by kind", "name_font": {"size": 11, "bold": True}})
    ch.set_legend({"none": True})
    ch.set_size({"width": 480, "height": 240})
    ws.insert_chart("G32", ch)
    ws.write_string(r + 2, 0, f"Made {timezones.now_stamp('%Y-%m-%d %H:%M')} by QC content quality "
                              f"v{CQ.VERSION} (report v{VERSION}).", st.note)


# ------------------------------------------------------------------------------------------------ the spill, kept
SPILL_NAME = f"content_report.v{VERSION}.sqlite"       # the single spill of earlier versions (removed when seen)
SPILL_STEM = f"content_report.v{VERSION}"


def cached_spill(run_dir: str, templates: Optional[Dict[str, str]] = None, prev_db: Optional[str] = None) -> Optional[str]:
    """The check's spill, kept in its folder beside content.db and rebuilt when content.db (or the previous check's)
    changes. None when the check has no content.db. Blocking; one build at a time per process.

    It is built in the check's folder itself, never in the system's temporary folder: moving a file there from
    another drive (a data folder on D: with Windows' temporary folder on C:, or a Docker volume) fails. Each set of
    inputs has its own file name, so a rebuild never replaces a spill another request still has open (which Windows
    refuses); spills of older inputs are removed when nothing has them open."""
    src = CQ.db_path(run_dir)
    if not os.path.exists(src):
        return None
    sig = json.dumps([os.path.getmtime(src), os.path.getsize(src), prev_db,
                      os.path.getmtime(prev_db) if prev_db and os.path.exists(prev_db) else None, VERSION, CQ.VERSION,
                      sorted((templates or {}).items())])
    path = os.path.join(run_dir, f"{SPILL_STEM}.{hashlib.sha256(sig.encode()).hexdigest()[:16]}.sqlite")
    with _SPILL_LOCK:
        if os.path.exists(path):
            return path
        tmp = build_spill(src, templates, prev_db, dir=run_dir)
        os.replace(tmp, path)                      # same folder, a name nothing has open
        _drop_old_spills(run_dir, keep=path)
    return path


def _drop_old_spills(run_dir: str, keep: str) -> None:
    for name in os.listdir(run_dir):
        full = os.path.join(run_dir, name)
        if full == keep or not (name.startswith(SPILL_STEM + ".") or name in (SPILL_NAME, SPILL_NAME + ".sig")):
            continue
        try:
            os.unlink(full)
        except OSError:                            # open elsewhere (Windows): removed by a later rebuild
            pass


import threading as _threading  # noqa: E402

_SPILL_LOCK = _threading.Lock()
