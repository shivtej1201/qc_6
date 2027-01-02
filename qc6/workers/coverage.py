"""Coverage crawl: the V5 engine (proven at 300K pages / 3 h 22 min), wrapped for V6 (blueprint §7).

* identifies honestly: V5's request headers + `User-Agent: … QC-Audit/6.0` + `X-QC-Audit: <site token>`
* fingerprints every parsed page for template clustering (no second fetch)
* runs V5's report builder (18-file ZIP kept for compatibility), then imports pages, templates and issues into
  Postgres as V6 findings -> fixes.
"""
from __future__ import annotations

import asyncio
import time
import json
import logging
import os
import re
import sqlite3
import threading
import traceback
import urllib.parse
from typing import Any, Dict, Iterable, List, Optional, Tuple

from qcv5.audit.on_page_issue_rules import ACTIONS
from qcv5.crawler.on_page_audit_engine import OnPageAuditEngine
from qcv5.reports.on_page_csv_packager import build_on_page_csv_package

from qc6.sqlite_ro import ro_uri
from qc6.domain import templates as T
from qc6.domain import fixes as fx
from qc6.domain import v5_map
from qc6 import evidence as E
from qc6.remap import Legacy
from qc6 import semantic, site_checks
from qc6.linkgraph import main_text_words, text_simhash
from qc6 import schema_check
from qc6 import page_checks
from qc6 import seo_checks
from qc6 import answer_checks
from qc6 import ruleset_cross_checks
from qc6 import ruleset_header_checks
from qc6 import ruleset_sitemap_checks
from qc6 import ruleset_llms_checks
from qc6 import content_quality
from qc6 import seo_extract
from qc6.components import component as component_of
from qc6.product import extract as product_extract
from qc6.settings import settings
from qc6.domain import rule_checkers as RC
from qc6.workers.analysis import (REMOVED, VERIFIABLE_STATES, Item, apply, close_run, covered_pages, judged_on_all, not_inspected,
                                  notify, page_outcome, page_outcomes, snapshot_score, spot_pages, truncation)

log = logging.getLogger("qc6.coverage")

class PageAnalysisStore:
    """Each parsed page's V6 analysis, saved as the page is parsed (Phase 4.1).

    The engine marks a page finished in coverage.db only after _parse_and_classify returns, and a finished page is
    not fetched again when a check resumes. So the analysis is written here first, durably (synchronous=FULL),
    inside _parse_and_classify: a page can't be finished without its analysis on disk, and a worker that crashes
    (killed, out of memory, power cut) resumes with every finished page's results - not only those of the last
    once-a-minute checkpoint. Its own file, so it never waits on the crawl writer's lock."""

    NAME = "page_analysis.db"

    def __init__(self, run_dir: str):
        self.path = os.path.join(run_dir, self.NAME)
        self._lock = threading.Lock()
        self._warned = False
        self._c = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        self._c.execute("PRAGMA journal_mode=WAL")
        self._c.execute("PRAGMA synchronous=FULL")
        self._c.execute("CREATE TABLE IF NOT EXISTS page_analysis (url TEXT PRIMARY KEY, data TEXT NOT NULL)")
        self._c.commit()

    def put(self, url: str, rec: Dict[str, Any]) -> None:
        try:
            data = json.dumps(rec)
            with self._lock:
                self._c.execute("INSERT OR REPLACE INTO page_analysis (url, data) VALUES (?, ?)", (url, data))
                self._c.commit()
        except Exception:                              # noqa: BLE001  disk full or similar: the crawl goes on
            if not self._warned:
                self._warned = True
                log.warning("could not save page analysis to %s (a crash before the check ends would lose some page "
                            "results): %s", self.path, traceback.format_exc())

    def finished(self, db_path: str, job: str) -> Dict[str, Dict[str, Any]]:
        """The saved analysis of pages the crawl has finished. A page still PENDING is fetched and parsed again, so
        its saved analysis (if any) is left out - as if the check had never stopped."""
        with self._lock:
            rows = self._c.execute("SELECT url, data FROM page_analysis").fetchall()
        if not rows or not os.path.exists(db_path):
            return {}
        c = sqlite3.connect(ro_uri(db_path), uri=True, timeout=30)
        try:
            pending = {r[0] for r in c.execute("SELECT source_page_url FROM on_page_source_pages "
                                               "WHERE job_id = ? AND crawl_state = 'PENDING'", (job,))}
        finally:
            c.close()
        return {u: json.loads(d) for u, d in rows if u not in pending}

    def close(self) -> None:
        with self._lock:
            try:
                self._c.close()
            except sqlite3.Error:
                pass


BROWSER_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


# PERF-1D: one HTML tokenization per page for the V5 links, the layout skeleton and the SEO elements. QC6_SHARED_PARSE=0
# goes back to three separate passes (same results, slower); pages longer than the skeleton's cut always use them.
SHARED_PARSE = os.environ.get("QC6_SHARED_PARSE", "1").strip() != "0"
SHARED_PARSE_MAX = T.SKELETON_LIMIT


class FingerprintEngine(OnPageAuditEngine):
    """V5 engine + a SimHash of each parsed page's layout, computed in the existing parse pass."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fingerprints: Dict[str, int] = {}
        self.text_fps: Dict[str, int] = {}            # SimHash of the main text, for near-duplicate pages
        self.products: Dict[str, Any] = {}            # product structured data per page (qc6.product)
        self.schema: Dict[str, Any] = {}              # schema + EMI checks per page (qc6.schema_check)
        self.emi_cfg: Dict[str, Any] = {}
        self.custom_search: List[Dict[str, Any]] = []  # per-site custom search rules (qc6.seo_checks)
        self.extractor = None                          # per-site custom extraction (qc6.extraction.Extractor)
        self.wi_ssr = None                             # WI-2: the site's components in the server HTML (qc6.wi.observe)
        self.page_checks: Dict[str, Any] = {}         # images + pagination per page (qc6.page_checks)
        self.embed_left = semantic.embed_max()         # pages whose text is kept for AI embeddings
        self.sec_headers: Dict[str, Dict[str, str]] = {}  # security response headers per page (qc6.security_checks)
        self.analysis_store: Optional[PageAnalysisStore] = None   # each page's analysis, saved as it is parsed
        self.content_store: Optional[content_quality.ContentStore] = None   # each page's text and its checks
        self.cq_cfg: Optional[Dict[str, Any]] = None  # the site's content-quality settings (qc6.content_quality)
        self._fp_lock = threading.Lock()

    def on_source_fetched(self, src_url, fetch_res):
        with self._fp_lock:
            self.sec_headers[src_url] = dict(fetch_res.get("security_headers") or {})

    def _parse_and_classify(self, src_url, final_url, html, seo_ctx=None):
        sk = sx = cq = None
        if html and SHARED_PARSE and len(html) <= SHARED_PARSE_MAX:
            # PERF-1D: the layout skeleton and the SEO elements read the V5 Parser's tokenization (qcv5 html_tee)
            # instead of tokenizing the page twice more; pages longer than the skeleton's cut keep separate passes.
            # The content blocks (qc6.content_quality) read the same tokenization.
            sk, sx = T.skeleton(), seo_extract.parser(final_url or src_url)
            cq = content_quality.BlockParser() if self.content_store is not None else None
            more = (cq,) if cq is not None else ()
            out = super()._parse_and_classify(src_url, final_url, html, seo_ctx, listeners=(sk, sx, *more),
                                              closers=(sx, *more))
        else:
            out = super()._parse_and_classify(src_url, final_url, html, seo_ctx)
        if html:
            fp = T.simhash_of(sk.paths) if sk is not None else T.simhash(html)
            words = main_text_words(html)
            tfp = text_simhash(html, words=words)
            prod = product_extract(html)
            sch = schema_check.check(html, final_url or src_url, self.emi_cfg)
            slim = {"types": sch["types"][:20], "product": sch["product"], "offer": sch["offer"], "price": sch["price"],
                    "currency": sch["currency"], "problems": sch["problems"][:40], "emi": sch["emi"]}
            pchk = page_checks.slim(page_checks.scan(html, final_url or src_url))
            pchk["html_bytes"] = len(html.encode("utf-8", "replace"))
            with self._fp_lock:
                if src_url in self.sec_headers:
                    pchk["hdr"] = self.sec_headers.pop(src_url)
            try:
                pchk["seo"] = seo_checks.scan(html, final_url or src_url, custom=self.custom_search)
                og = seo_checks.og_image(html, final_url or src_url)
                if og:
                    pchk["og"] = og                    # OG_IMAGE_SHARED, compared across pages after the crawl
            except Exception:                          # noqa: BLE001  an odd page never stops the crawl
                pchk["seo"] = []
                pchk.setdefault("scan_errors", []).append("seo")    # its checks didn't run: holds its fixes
            try:                                       # GEO / AEO checks (qc6.answer_checks), same scan record
                ans: Dict[str, int] = {}
                ents: List[Any] = []
                pchk["seo"].extend(answer_checks.scan(html, final_url or src_url, facts=ans, entities=ents))
                pchk["ans"] = ans                      # what the page had to check: the rules' applicability
                if ents:
                    pchk["ent"] = ents                 # its organisations, compared across pages after the crawl
            except Exception:                          # noqa: BLE001  an odd page never stops the crawl
                pchk.setdefault("scan_errors", []).append("answer")    # its checks didn't run: holds the page's fixes
            try:                                       # hreflang targets, viewport (qc6.site_checks)
                sig, sprobs = site_checks.page_signals(html, final_url or src_url)
                pchk["seo"].extend(sprobs)
                if sig:
                    pchk["sig"] = sig
            except Exception:                          # noqa: BLE001
                pchk.setdefault("scan_errors", []).append("signals")
            try:                                       # topic words (qc6.semantic)
                sem = semantic.page_terms(words)
                if sem:
                    pchk["sem"] = sem
                    if self.embed_left > 0:            # main text for AI embeddings (qc6.semantic), first N pages
                        with self._fp_lock:
                            self.embed_left -= 1
                        pchk["text"] = " ".join(words)[:semantic.EMBED_TEXT]
            except Exception:                          # noqa: BLE001
                pchk.setdefault("scan_errors", []).append("semantic")
            try:                                       # SEO-1b: the page's SEO elements as evidence (qc6.seo_extract)
                pchk["el"] = _compact_el(seo_extract.extract(html, final_url or src_url, fed=sx,
                                                             error=getattr(sx, "tee_error", None) if sx is not None else None))
            except Exception:                          # noqa: BLE001  extraction only: never holds fixes or the crawl
                pchk["el_error"] = True
            if self.content_store is not None:         # the page's text and its checks, to content.db
                try:
                    fed = cq if cq is not None and getattr(cq, "tee_error", None) is None else None
                    rec = content_quality.analyse(html, final_url or src_url, fed=fed, cfg=self.cq_cfg)
                    self.content_store.put(src_url, rec)
                except Exception:                      # noqa: BLE001  evidence only: never holds fixes or the crawl
                    pchk["cq_error"] = True
            if self.extractor:
                try:
                    ext = self.extractor.run(html)
                    if any(ext.values()):
                        pchk["extract"] = ext
                except Exception:                      # noqa: BLE001
                    pass
            if self.wi_ssr:
                try:
                    pchk["wi"] = self.wi_ssr.run(html)
                    if slim.get("price") is not None:  # WI-4: the JSON-LD Offer price, compared with the page
                        pchk["wi"]["_jsonld"] = {"price": slim["price"], "currency": slim.get("currency")}
                except Exception:                      # noqa: BLE001  observation only: never stops the crawl
                    pchk["wi_error"] = True
            with self._fp_lock:
                self.schema[src_url] = slim
                self.page_checks[src_url] = pchk
                self.fingerprints[src_url] = fp
                if tfp is not None:
                    self.text_fps[src_url] = tfp
                self.products[src_url] = prod
            if self.analysis_store is not None:        # on disk before the engine can mark the page finished
                self.analysis_store.put(src_url, {"layout": str(fp), "text": None if tfp is None else str(tfp),
                                                  "product": prod, "schema": slim, "page_checks": pchk})
        return out

    def restore_analysis(self, saved: Dict[str, Dict[str, Any]]) -> None:
        """Put back the saved analysis of pages finished before a pause or a crash (PageAnalysisStore.finished)."""
        with self._fp_lock:
            for url, r in saved.items():
                self.fingerprints[url] = int(r["layout"])
                if r.get("text") is not None:
                    self.text_fps[url] = int(r["text"])
                self.products[url] = r.get("product")
                self.schema[url] = r.get("schema")
                self.page_checks[url] = r.get("page_checks")

    def save_fingerprints(self, path: str) -> None:
        """Checkpoint both fingerprint maps (atomic replace), so a paused or crashed check keeps its page types."""
        import json as _json
        with self._fp_lock:
            data = {"layout": {k: str(v) for k, v in self.fingerprints.items()},
                    "text": {k: str(v) for k, v in self.text_fps.items()}, "product": dict(self.products),
                    "schema": dict(self.schema), "page_checks": dict(self.page_checks)}
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            _json.dump(data, f)
        os.replace(tmp, path)

    def load_fingerprints(self, path: str) -> None:
        import json as _json
        with open(path, encoding="utf-8") as f:
            data = _json.load(f)
        if "layout" not in data:                       # older checkpoints: a flat url -> layout map
            data = {"layout": data, "text": {}}
        self.fingerprints.update({k: int(v) for k, v in data["layout"].items()})
        self.text_fps.update({k: int(v) for k, v in data.get("text", {}).items()})
        self.products.update(data.get("product", {}))
        self.schema.update(data.get("schema", {}))
        self.page_checks.update(data.get("page_checks", {}))


# V5 rule code -> V6 rule (+ how to build subject/fields). The specific branches below come first; then the Phase 2
# table (qc6.domain.v5_map); a code in neither stays PAGE_CHECK / LINK_CHECK with V5's own recommended action as the
# fix text (and evidence "unmapped"), so nothing V5 finds is lost.
LINK_BROKEN = {"NOT_FOUND", "GONE", "CLIENT_ERROR", "BROKEN_REDIRECT", "REDIRECT_TO_BROKEN", "SERVER_ERROR",
               "DNS_FAILURE", "CONNECTION_FAILED", "SSL_ERROR", "REDIRECT_LOOP", "TIMEOUT"}
DIRECT = {"H1_MISSING": "H1_MISSING", "MISSING_TITLE": "TITLE_MISSING", "META_DESCRIPTION_MISSING": "DESCRIPTION_MISSING",
          "NOINDEX_IN_SITEMAP": "NOINDEX_IN_SITEMAP", "SITEMAP_URL_NOT_CANONICAL": "CANONICAL_ELSEWHERE",
          "SLOW_RESPONSE": "SLOW_SERVER", "MIXED_CONTENT": "MIXED_CONTENT", "MIXED_CONTENT_IMAGE": "MIXED_CONTENT",
          "SOURCE_NOT_FOUND": "PAGE_NOT_FOUND", "SOURCE_SERVER_ERROR": "PAGE_SERVER_ERROR",
          "DUPLICATE_TITLE": "TITLE_DUPLICATE", "SOURCE_WAF_BLOCKED": "ACCESS_CHALLENGED",
          # named problems for checks the V5 engine makes (they used to arrive as generic page checks)
          "MULTIPLE_H1": "H1_MULTIPLE", "TITLE_TOO_SHORT": "TITLE_TOO_SHORT", "META_DESCRIPTION_TOO_SHORT": "DESCRIPTION_TOO_SHORT",
          "MISSING_ALT": "IMAGE_ALT_MISSING", "URL_HAS_UPPERCASE": "URL_UPPERCASE", "URL_TOO_LONG": "URL_TOO_LONG",
          "URL_HAS_UNDERSCORES": "URL_UNDERSCORES", "DUPLICATE_META_DESCRIPTION": "DESCRIPTION_DUPLICATE",
          "DUPLICATE_H1": "H1_DUPLICATE"}
BY_TEXT = {"TITLE_DUPLICATE", "DESCRIPTION_DUPLICATE", "H1_DUPLICATE"}       # one problem per shared text, site-wide
SKIP = {"CLASSIFICATION_NEEDS_REVIEW"}       # internal bookkeeping, not a site problem


def human(code: str) -> str:
    return code.replace("_", " ").capitalize()


_IMG_BYTES = re.compile(r"image bytes: ([A-Z0-9]+)(?: (\d+)x(\d+))?")


def _col(r, name: str):
    return r[name] if name in r.keys() else None


def image_evidence(r) -> Dict[str, Any]:
    """What an image finding rests on, from the V5 row (evidence only: never part of the fix's identity). The request
    chain (first status, final address, hops), how the page referenced the image (element / attribute and the address
    as written), the sniffed format and size of the bytes when they were read, and whether the result came from the
    end-of-crawl second check (confirmed = failed twice; recovered = worked the second time)."""
    out: Dict[str, Any] = {}
    detail = str(_col(r, "detail") or "")
    first, final, hops = _col(r, "initial_status"), _col(r, "final_url"), _col(r, "hop_count")
    target = _col(r, "subject_url") or _col(r, "found_url") or ""
    if first is not None and first != _col(r, "http_status"):
        out["initial_status"] = first
    if final and final != target:
        out["final_url"] = str(final)[:500]
    if hops:
        out["hops"] = int(hops)
    if _col(r, "element_type"):
        out["reference"] = str(_col(r, "element_type"))[:40]
    found = _col(r, "found_url")
    if found and found != target:
        out["as_written"] = str(found)[:500]
    m = _IMG_BYTES.search(detail)
    if m:
        out["bytes"] = {"format": m.group(1), **({"width": int(m.group(2)), "height": int(m.group(3))} if m.group(2) else {})}
    for code in ("NOT_AN_IMAGE_CONTENT_TYPE", "CONTENT_TYPE_MISMATCH", "EMPTY_IMAGE"):
        if code in detail:
            out["content_check"] = code
            break
    if "confirmed on a second check" in detail:
        out["second_check"] = "confirmed"
    elif "worked on a second check" in detail:
        out["second_check"] = "recovered"
    return out


def map_issue(r: sqlite3.Row, template_id: Optional[int], host: str) -> Optional[Item]:
    code, el = r["rule_code"], (r["element_type"] or "").upper()
    page = r["page_url"]
    target = r["subject_url"] or r["found_url"] or ""
    if code in SKIP:
        return None
    ev = {"v5_rule": code, "detail": (r["detail"] or "")[:300], "status": r["http_status"],
          "component": component_of(code, el, (r["location"] if "location" in r.keys() else "") or "")}
    if code == "REDIRECT_LOOP" and r["category"] != "SOURCE_PAGE" and target:
        return Item("REDIRECT_LOOP", page, "coverage", template_id, target, {"value": (r["detail"] or "a redirect loop")[:120]}, ev)
    if code in ("REDIRECT_CHAIN", "IMAGE_REDIRECT_CHAIN") and target:
        if code == "IMAGE_REDIRECT_CHAIN":
            ev["image_status"] = "REDIRECTED"
            ev.update(image_evidence(r))
        hops = r["hop_count"] if "hop_count" in r.keys() and r["hop_count"] else None
        return Item("REDIRECT_CHAIN", page, "coverage", template_id, target,
                    {"value": f"{hops} redirects" if hops else (r["detail"] or "2 or more redirects")[:120],
                     "subject": r["final_url"] or "the final address"}, ev)
    if code in LINK_BROKEN and r["category"] != "SOURCE_PAGE":
        image = "IMAGE" in el or r["category"] in ("IMAGE", "BROKEN_IMAGE")
        rule = "BROKEN_LINK" if not image else ("LINK_NOT_VERIFIED" if code in v5_map.IMAGE_UNVERIFIED else "BROKEN_IMAGE")
        if image:
            ev["image_status"] = v5_map.IMAGE_STATUS[rule]
            ev.update(image_evidence(r))
        return Item(rule, page, "coverage", template_id, target, {"value": r["http_status"] or code}, ev)
    if code in ("REDIRECTED", "IMAGE_REDIRECTED"):
        if code == "IMAGE_REDIRECTED":
            ev["image_status"] = "REDIRECTED"
            ev.update(image_evidence(r))
        return Item("REDIRECTED_LINK", page, "coverage", template_id, target, {"value": r["final_url"] or "the final address"}, ev)
    if code in DIRECT:
        rule = DIRECT[code]
        subject = (r["anchor_or_alt_text"] or target)[:200] if rule in BY_TEXT else {"ACCESS_CHALLENGED": host}.get(rule, "")
        value = {"PAGE_NOT_FOUND": r["http_status"] or 404, "PAGE_SERVER_ERROR": r["http_status"] or 500,
                 "CANONICAL_ELSEWHERE": target, "SLOW_SERVER": (r["detail"] or "over 3 s")[:40]}.get(rule, "")
        if rule in ("TITLE_TOO_SHORT", "DESCRIPTION_TOO_SHORT", "H1_MULTIPLE", "URL_TOO_LONG"):
            value = (r["detail"] or "")[:120]
        if target and target != page and target not in (subject, value):
            ev["target"] = target                  # the image / resource address itself (evidence only, not identity)
        if rule == "SLOW_SERVER":                  # one crawler request: an estimate, never a Core Web Vital
            ms = E.response_time(r["detail"] or "")
            if ms:
                ev["measurements"] = ms
        return Item(rule, page, "coverage", template_id if rule not in BY_TEXT else None, subject, {"value": value}, ev)
    m = v5_map.resolve(code, r["category"] or "")
    if m is not None and (target or (m.subject != "target" and m.page != "target")):
        return _mapped(m, r, code, page, target, template_id, ev)
    action = ACTIONS.get(code) or (r["detail"] or human(code))     # no Phase 2 mapping: kept, as a generic check
    ev["unmapped"] = True
    if r["category"] in ("LINK", "INTERNAL", "EXTERNAL", "IMAGE", "BROKEN_LINK", "REDIRECT") and target:
        return Item("LINK_CHECK", page, "coverage", template_id, f"{code}|{target}", {"value": human(code), "subject": action}, ev)
    return Item("PAGE_CHECK", page, "coverage", template_id, code, {"value": human(code).lower(), "subject": action}, ev)


def map_issues(issues, template_of, host: str) -> Tuple[List[Item], Dict[str, int]]:
    """All V5 rows of a run as findings, plus how many rows each V5 code with no Phase 2 mapping had (kept as generic
    checks; the run summary shows them as unmapped_v5_codes so a new V5 code is noticed, not silently absorbed)."""
    items: List[Item] = []
    unmapped: Dict[str, int] = {}
    for r in issues:
        it = map_issue(r, template_of(r["page_url"]), host)
        if it is not None:
            items.append(it)
            if it.evidence.get("unmapped"):
                unmapped[r["rule_code"]] = unmapped.get(r["rule_code"], 0) + 1
    return items, unmapped


# A V5 check and a V6-native check that report the same problem on the same page: the native one is kept (it is
# measured, e.g. pixel width rather than characters); the V5 finding is dropped and its old generic key travels on the
# native finding, so the generic fix is superseded rather than shown as fixed. Only where both fired on the page:
# where only one did, it stays (their thresholds differ; see PHASE_2_RULE_COVERAGE_AUDIT.md, duplicate reporting).
OVERLAP = {"TITLE_TOO_LONG": "TITLE_OVER_PIXELS", "DESCRIPTION_TOO_LONG": "DESCRIPTION_OVER_PIXELS",
           "CONTENT_DUPLICATE": "NEAR_DUPLICATE", "HEAVY_ASSET": "HEAVY_ASSET"}
SAME_SUBJECT = {"HEAVY_ASSET"}          # the same file, not just the same page


def drop_overlaps(items: List[Item]) -> Tuple[List[Item], Dict[str, int]]:
    """Remove V5 findings a native check already reports on the same page (OVERLAP). Returns the kept items and the
    number dropped per V5 rule, for the run summary."""
    native: Dict[Tuple[str, str, str], Item] = {}
    for it in items:
        if it.rule in OVERLAP.values() and "v5_rule" not in it.evidence:
            native.setdefault((it.rule, it.page_url, it.subject if it.rule in SAME_SUBJECT else ""), it)
    if not native:
        return items, {}
    kept: List[Item] = []
    dropped: Dict[str, int] = {}
    for it in items:
        twin = OVERLAP.get(it.rule) if "v5_rule" in it.evidence else None
        nat = native.get((twin, it.page_url, it.subject if twin in SAME_SUBJECT else "")) if twin else None
        if nat is None:
            kept.append(it)
            continue
        dropped[it.rule] = dropped.get(it.rule, 0) + 1
        nat.evidence.setdefault("also_reported_by_v5", it.evidence["v5_rule"])
        if it.legacy is not None and nat.legacy is None:
            same = nat.rule == it.rule and nat.subject == it.subject
            nat.legacy = it.legacy if same else Legacy(it.legacy.key, "split", it.legacy.v5_code)
    return kept, dropped


def _mapped(m: "v5_map.Mapping", r, code: str, page: str, target: str, template_id: Optional[int], ev: Dict[str, Any]) -> Item:
    """A V5 row as its specific Phase 2 rule, carrying the key the same row had as a generic check (qc6.remap)."""
    detail = (r["detail"] or "").strip()
    status = r["http_status"]
    subject = {"target": target, "sitemap": page, "": ""}.get(m.subject, m.subject)
    at = target if m.page == "target" else page
    if m.rule == "BROKEN_IMAGE":
        value: Any = status or code
    elif m.rule == "HEAVY_ASSET":
        value = f"image {detail}" if detail else "an image over 300 KB"
    elif m.rule in ("PAGE_CLIENT_ERROR",) and status:
        value = f"{status}" + (f", {detail[:100]}" if detail else "")
    else:
        value = detail[:160] or (f"status {status}" if status else human(code).lower())
    if m.legacy == "link":
        key = fx.legacy_link_key(code, target)
    else:
        key = fx.legacy_page_key(code, template_id, urllib.parse.urlsplit(page).path or "/")
    ev = {**ev, "target": target} if target and m.subject != "target" else ev
    if code.startswith("IMAGE_") and m.rule in v5_map.IMAGE_STATUS:     # the image status model, as evidence
        ev = {**ev, "image_status": v5_map.IMAGE_STATUS[m.rule], **image_evidence(r)}
    if m.rule == "HEAVY_ASSET" and (n := E.bytes_from_text(detail)) is not None:   # V5's image size: crawler estimate
        ev = {**ev, "measurements": E.transfer("file size", n)}
    return Item(m.rule, at, "coverage", template_id if m.template else None, subject, {"value": value}, ev,
                legacy=Legacy(key, m.kind, code))


def spider_hosts(site: Dict[str, Any]) -> set:
    """Hosts the spider may crawl: the site's own host and its www / bare twin (other subdomains and other sites are
    link-checked, never crawled)."""
    h = (site.get("primary_host") or urllib.parse.urlsplit(site.get("base_url") or "").hostname or "").lower()
    twin = h[4:] if h.startswith("www.") else f"www.{h}"
    return {h, twin} if h and not h.replace(".", "").isdigit() and h != "localhost" else {h}


def crawl_progress(c: sqlite3.Connection, job: str) -> Dict[str, Any]:
    """Live figures of one coverage crawl from its SQLite working file, from the engine's single accounting
    (qcv5 crawl_figures): discovered = pending + blocked by robots.txt + fetched; fetched = failed (no usable answer)
    + crawled (some of which answered with an HTTP error); audited = parsed pages; the deepest depth fetched so far."""
    from qcv5.crawler.on_page_audit_engine import crawl_figures
    f = crawl_figures(c, job)
    f.pop("accounting_ok", None)
    f.pop("seeds", None)
    f["pages_total"] = f["urls_discovered"]
    f["pages_done"] = f["urls_discovered"] - f["pages_pending"]
    return f


def read_progress(db_path: str, job: str) -> Dict[str, Any]:
    """crawl_progress on its own read-only connection. Run in a worker thread (asyncio.to_thread) during the crawl: the
    figures scan every page row of the check (about 15 ms at 10,000 pages, growing with the page count), and on the
    event loop that time would pause every fetch of the check."""
    c = sqlite3.connect(ro_uri(db_path), uri=True, timeout=1)
    try:
        return crawl_progress(c, job)
    finally:
        c.close()


def pipeline_figures(eng) -> Dict[str, Any]:
    """Worker observability for the progress line: pipeline queue depths, pages now being fetched, retries so far and
    the achieved fetch rate. Read-only; a figure the engine cannot give is left out rather than guessed."""
    out: Dict[str, Any] = {}
    try:
        out["queues"] = eng.queue_depths()
        m = eng.metrics
        el = max(1e-6, time.monotonic() - m["started_monotonic"])
        out["retries"] = int(m.get("retries", 0))
        out["requests_per_sec"] = round(m["http_requests"] / el, 2)
        out["primary_requests_per_sec"] = round(m["primary_requests"] / el, 2)
        out["target_rps"] = eng.target_rps
    except Exception:                                 # noqa: BLE001 - figures only; never fail the crawl over them
        pass
    return out


def identity_headers(site: Dict[str, Any]) -> Dict[str, str]:
    """How QC introduces itself on every request, to every host: a real browser UA plus 'QC-Audit/6.0'.
    The site's allow-token and staging login are private: see qc6.site_access.httpx_hook."""
    return {"User-Agent": f"{BROWSER_UA} {settings.ua_suffix}"}


async def run_coverage(pool, run_id: int, site: Dict[str, Any], urls: List[str], opts: Dict[str, Any],
                       control: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    run_dir = os.path.join(settings.data_dir, "runs", str(run_id))
    os.makedirs(run_dir, exist_ok=True)
    db_path = os.path.join(run_dir, "coverage.db")
    job = f"RUN{run_id}"
    host = site["primary_host"]
    from qc6.presets import engine_options
    eo = engine_options(site.get("settings") or {}, opts)          # V5 presets + per-site V5 settings
    # The whole agreed rate: a check's real-browser visits run after this stage (one check per site at a time), so
    # holding back their share here only left it unused (a Full check crawled at 9.6 of 12 requests a second).
    coverage_rate, coverage_max = max(0.5, eo["target_rps"]), max(0.5, eo["max_rps"])
    from qcv5.audit import image_ocr
    image_ocr.new_budget()                          # QC6_IMAGE_OCR_MAX counts per check, not per worker process
    eng = FingerprintEngine(
        db_path=db_path, job_id=job, job_name=f"Run {run_id}", allow_local=settings.allow_private_targets,
        primary_domain=host, target_rps=coverage_rate, min_rps=max(0.5, coverage_rate / 3), max_rps=coverage_max,
        source_concurrency=eo["source_concurrency"], dest_concurrency=eo["dest_concurrency"],
        image_concurrency=eo["image_concurrency"], audit_images=opts.get("images", True),
        read_timeout=eo.get("read_timeout"), max_retries=eo.get("max_retries"),
        audit_seo=True, probe_url=f"{site['base_url'].rstrip('/')}/robots.txt")
    eng.crawl_delay = float(opts.get("_crawl_delay") or 0.0)   # robots.txt Crawl-delay: at least this long between requests
    eng.extra_headers = identity_headers(site)
    eng.emi_cfg = dict((site.get("settings") or {}).get("emi") or {})
    eng.custom_search = list((site.get("settings") or {}).get("custom_search") or [])
    if (site.get("settings") or {}).get("custom_extract"):
        from qc6.extraction import Extractor
        try:
            eng.extractor = Extractor(site["settings"]["custom_extract"])
        except Exception:                              # noqa: BLE001  a stored rule that no longer compiles
            log.warning("custom extraction off for site %s: %s", site.get("id"), traceback.format_exc(limit=1))
    from qc6.wi import observe as wi_observe
    wi_comps = wi_observe.enabled(site.get("settings"))
    if wi_comps:
        try:
            eng.wi_ssr = wi_observe.SsrObserver(wi_comps)
        except Exception:                              # noqa: BLE001  a stored selector that no longer compiles
            log.warning("components off for site %s: %s", site.get("id"), traceback.format_exc(limit=1))
    from qcv5.crawler.url_rules import UrlRules
    eng.url_rules = UrlRules.load((site.get("settings") or {}).get("url_rules"))   # what isn't reported, and why
    from qc6.site_access import httpx_hook
    eng.site_request_hook = httpx_hook(site)
    from qc6.presets import spider_options
    sp = spider_options(site.get("settings") or {}, opts)
    if sp["enabled"]:                                 # follow internal links (docs/implementation/PHASE_1_TECHNICAL_DESIGN.md)
        from qc6.site_access import in_scope
        from qc6.url_lists import dedup_key
        scope = (site.get("settings") or {}).get("scope")
        eng.spider = True
        eng.spider_max_depth = sp["max_depth"]
        eng.spider_max_pages = sp["max_pages"]
        eng.spider_hosts = spider_hosts(site)
        eng.spider_filter = (lambda u: None if in_scope(u, scope) else "outside the crawl scope") if scope else None
        eng.spider_key = dedup_key
    home = opts.get("_home")
    seed_source = opts.get("_seed_source") or ("supplied" if opts.get("urls") and not opts.get("_sitemaps") else "sitemap")
    sms, idx = opts.get("_sitemaps") or [], opts.get("_sm_idx") or []
    body = urls[1:] if home and urls and urls[0] == home else urls
    if len(idx) == len(body) and sms:             # each page's own sitemap (number = its place in the list, from 1)
        entries = [{"url": u, "source_sitemap": sms[i], "source_sitemap_number": i + 1, "discovery_source": seed_source}
                   for u, i in zip(body, idx)]
    else:
        entries = [{"url": u, "source_sitemap": "", "source_sitemap_number": 1, "discovery_source": seed_source} for u in body]
    if body is not urls:                              # the home page: spider seed 0
        entries.insert(0, {"url": home, "source_sitemap": "", "source_sitemap_number": 0, "discovery_source": "homepage"})
    eng.initialize_inventory(entries)                 # idempotent: on resume, finished pages stay finished
    from qc6 import reuse
    win = reuse.hours()
    if opts.get("reuse", True) and win > 0:           # existing-results check: fresh 200 links of the last check
        prev = await reuse.previous_run(pool, site["id"], run_id, win)
        if prev:
            try:
                n = await asyncio.to_thread(reuse.seed, db_path, job, prev, win)
                if n:
                    from qc6 import events
                    await events.record(pool, run_id, "reuse", f"{n:,} links that answered 200 in check {prev} (last {win:g} h) "
                                        "won't be fetched again unless this check finds them changed", previous_run=prev, links=n)
            except Exception:
                log.warning("reusing results of run %s failed (every link will be checked): %s", prev, traceback.format_exc())
    fp_path = os.path.join(run_dir, "fingerprints.json")
    if os.path.exists(fp_path):                       # a checkpoint written by an earlier version (pause or crash)
        eng.load_fingerprints(fp_path)
    analysis = PageAnalysisStore(run_dir)             # pages parsed before a pause or a crash, saved page by page
    eng.restore_analysis(await asyncio.to_thread(analysis.finished, db_path, job))
    eng.analysis_store = analysis
    cq_cfg = content_quality.config(site.get("settings"))
    content = None
    if cq_cfg["enabled"]:                             # each page's text and its checks (content.db, this check's own)
        try:
            content = content_quality.ContentStore(run_dir)
            eng.cq_cfg = cq_cfg
            eng.content_store = content
        except Exception:                             # noqa: BLE001  the check goes on without it
            log.warning("content quality off for run %s: %s", run_id, traceback.format_exc(limit=1))
    if control is not None:
        control["engine"] = eng
    from qc6 import html_store
    store = html_store.HtmlStore(run_dir) if html_store.enabled() else None
    eng.html_sink = store

    last = {"done": None, "errors": 0, "ms": 0.0}

    async def record_minute(c_done: int, c_err: int, c_ms: float) -> None:
        """Per-minute figures (CrawlPulse job orchestration §4.5): pages, errors and response time in each minute."""
        if last["done"] is None:                      # first tick (or a resume): start counting from here
            last.update(done=c_done, errors=c_err, ms=c_ms)
            return
        dp, de, dm = c_done - last["done"], c_err - last["errors"], c_ms - last["ms"]
        last.update(done=c_done, errors=c_err, ms=c_ms)
        if dp <= 0:
            return
        await pool.execute("""INSERT INTO run_minutes (run_id, minute, pages, errors, latency_ms_sum)
                              VALUES ($1, date_trunc('minute', now()), $2, $3, $4)
                              ON CONFLICT (run_id, minute) DO UPDATE SET pages = run_minutes.pages + EXCLUDED.pages,
                                errors = run_minutes.errors + EXCLUDED.errors,
                                latency_ms_sum = run_minutes.latency_ms_sum + EXCLUDED.latency_ms_sum""",
                           run_id, dp, max(0, de), max(0.0, dm))

    async def progress_loop():
        while True:
            await asyncio.sleep(2.0)
            try:                                      # off the event loop: the figures scan every page row of the check
                prog = await asyncio.to_thread(read_progress, db_path, job)
            except sqlite3.Error:
                continue
            try:
                await record_minute(prog["pages_done"], prog["pages_failed"] + prog["pages_http_error"], prog.pop("_ms"))
            except Exception:
                log.warning("per-minute figures for run %s not saved", run_id)
            prog.update(stage="coverage", spider=bool(eng.spider), current_depth=eng._spider_depth_now if eng.spider else None,
                        pipeline=pipeline_figures(eng))
            try:
                async with pool.acquire() as conn:
                    await conn.execute("UPDATE runs SET progress = progress || $2::jsonb WHERE id = $1", run_id, prog)
                    await notify(conn, run_id, "progress", **prog)
            except Exception:                         # the database is away: the crawl itself writes only to its working
                log.warning("progress of run %s not saved (database not answering); the crawl goes on", run_id)

    ticker = asyncio.create_task(progress_loop())
    try:
        stats = await eng.run()
    finally:
        ticker.cancel()
        eng.close()
        eng.analysis_store = None
        analysis.close()
        eng.content_store = None
        if content is not None:
            content.close()
            if content.failed:                        # disk full or similar: those pages have no content record
                log.warning("content quality: %s page records of run %s could not be written", content.failed, run_id)
        if store is not None:
            store.close()
        if control is not None:
            control["engine"] = None
    if eng._stop_requested:                           # paused: every parsed page is already saved; build nothing yet
        return {"paused": True, "pages_done": int(stats.get("source_pages_processed") or 0)}
    llms = None
    if not opts.get("spot"):                          # GEO-026: the one approved extra request (qc6.ruleset_llms_checks)
        try:
            llms = await ruleset_llms_checks.fetch(eng, site)
        except Exception:                             # noqa: BLE001  never stops the check: nothing judged
            log.warning("llms.txt not read (the check goes on): %s", traceback.format_exc(limit=2))
    total = int(stats.get("source_pages_total") or len(urls))
    async with pool.acquire() as conn:                # every page is read; grouping problems and building the report next
        prog = {"stage": "analysing", "pages_done": int(stats.get("source_pages_processed") or total), "pages_total": total,
                "urls_discovered": total, "pages_pending": int(stats.get("source_pages_pending") or 0)}
        try:                                          # the final crawl figures, not the last 2-second sample
            c = sqlite3.connect(ro_uri(db_path), uri=True, timeout=5)
            fin = crawl_progress(c, job)
            c.close()
            fin.pop("_ms", None)
            prog.update(fin, stage="analysing", current_depth=None, spider=bool(eng.spider))
        except sqlite3.Error:
            pass
        await conn.execute("UPDATE runs SET progress = progress || $2::jsonb WHERE id = $1", run_id, prog)
        await notify(conn, run_id, "progress", **prog)
    steps = _Steps()
    from qc6 import child_process
    pkg_args = (build_on_page_csv_package, db_path, job, os.path.join(run_dir, "reports"))
    pkg_kw = dict(package_name="QC_V6_COVERAGE", project_id=host, make_zip=False,
                  full_integrity_check=False)                                   # zipped once, into the report ZIP
    pkg_task = None
    if child_process.worth_it(total):
        # A big check: the CSV package in another process, beside the link facts and the page weight. Neither reads
        # what it writes (issue tables; files under reports/) and its writes are two short transactions, so the
        # result is the same as one after the other. Its step time is then the wait left after those two.
        pkg_task = asyncio.create_task(child_process.run(*pkg_args, **pkg_kw))
    else:
        pkg = await asyncio.to_thread(*pkg_args, **pkg_kw)
        steps.done("report_package")
    from qc6 import facts
    weight = None
    try:
        fact_counts = await asyncio.to_thread(facts.export, db_path, job, run_id)
        steps.done("link_facts")
        from qc6 import page_weight
        if page_weight.cfg(site)["check"]:             # bytes per page: HTML + images + CSS / JS / fonts (measured once)
            try:
                weight = await page_weight.run(db_path, job, site, {u: r.get("html_bytes") or 0 for u, r in eng.page_checks.items()},
                                               crawl_delay=float(opts.get("_crawl_delay") or 0.0))
            except Exception:
                log.warning("page weight not measured (the check goes on): %s", traceback.format_exc())
            steps.done("page_weight")
        if pkg_task is not None:
            pkg = await pkg_task
            steps.done("report_package")
    except BaseException:
        if pkg_task is not None and not pkg_task.done():   # don't leave the package running on its own
            pkg_task.cancel()
        raise
    out = await import_coverage(pool, run_id, site, db_path, job, eng.fingerprints, stats, pkg, text_fps=eng.text_fps,
                                products=eng.products, steps=steps, schema=eng.schema, page_scans=eng.page_checks,
                                robots_raw=_primary_robots(eng, site), weight=weight, llms=llms)
    out["facts"] = fact_counts
    if stats.get("spider"):
        out["spider"] = dict(stats["spider"])
    from qc6 import reuse as _reuse
    out["links_reused_from_previous"] = await asyncio.to_thread(_reuse.reused_count, db_path, job)
    out["timings"] = steps.out
    return out


def _store_schema(db_path: str, job: str, schema: Dict[str, Any]) -> None:
    """Per page schema + EMI result into the check's crawl database (report package, Data explorer `schema` view)."""
    c = sqlite3.connect(db_path, timeout=30)
    try:
        c.execute("""CREATE TABLE IF NOT EXISTS qc_schema_checks (job_id TEXT, page_url TEXT, schema_types TEXT, product INTEGER,
                     offer INTEGER, price REAL, currency TEXT, problem_count INTEGER, problems TEXT, emi_status TEXT,
                     emi_sources TEXT, emi_amount REAL, emi_note TEXT, PRIMARY KEY (job_id, page_url))""")
        c.executemany("INSERT OR REPLACE INTO qc_schema_checks VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", [
            (job, u, ", ".join(r.get("types") or []), int(bool(r.get("product"))), int(bool(r.get("offer"))), r.get("price"),
             r.get("currency"), sum(1 for p in r.get("problems") or [] if p["kind"] != "recommended"),
             "; ".join(f"{p['type']}.{p['field']} {p['kind']}{(' ' + p['detail']) if p.get('detail') else ''}" for p in r.get("problems") or []),
             (r.get("emi") or {}).get("status"), ", ".join((r.get("emi") or {}).get("sources") or []),
             (r.get("emi") or {}).get("amount"), (r.get("emi") or {}).get("why")) for u, r in schema.items()])
        c.commit()
    finally:
        c.close()


class _Steps:
    """Seconds each post-crawl step took: printed to the worker log and kept in the run summary (timings)."""
    def __init__(self):
        self.t, self.out = time.perf_counter(), {}

    def done(self, name: str) -> None:
        now = time.perf_counter()
        self.out[name] = round(now - self.t, 2)
        self.t = now
        print(f"[QC6] step {name}: {self.out[name]:.2f} s", flush=True)


def _primary_robots(eng, site: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    p = urllib.parse.urlsplit(site.get("base_url") or "")
    raw = getattr(getattr(eng, "robots", None), "raw", None) or {}
    return raw.get(f"{p.scheme}://{p.netloc}".lower()) or next(iter(raw.values()), None) if raw else None


def _page_check_items(db_path: str, job: str, scans: Dict[str, Any], status: Dict[str, Any], tpl_of) -> List[Item]:
    """Image (dimensions, responsive) and pagination findings. Image sizes come from the crawl's own image checks."""
    from qcv5.crawler.url_normalizer import URLNormalizer
    sizes: Dict[str, int] = {}
    c = sqlite3.connect(ro_uri(db_path), uri=True, timeout=10)
    try:
        if c.execute("SELECT 1 FROM sqlite_master WHERE name = 'on_page_image_validation_cache'").fetchone():
            sizes = {u: n for u, n in c.execute("""SELECT normalized_url, content_length FROM on_page_image_validation_cache
                                                    WHERE job_id = ? AND content_length > 30000""", (job,))}
    finally:
        c.close()

    def size_of(u: str) -> Optional[int]:
        if u in sizes:
            return sizes[u]
        try:
            return sizes.get(URLNormalizer.normalize(u))
        except Exception:
            return None
    out: List[Item] = []
    for url, res in scans.items():
        st = status.get(url)
        if not st or not 200 <= st < 300:
            continue
        for rule, subject, fields in page_checks.image_findings(url, res, size_of):
            out.append(Item(rule, url, "coverage", tpl_of(url), subject, {"value": fields["value"]},
                            {"component": component_of(rule), "detail": fields["value"][:300], "examples": fields.get("examples")}))
        for rule, subject, value, examples in res.get("seo") or []:
            out.append(Item(rule, url, "coverage", tpl_of(url), subject, {"value": value},
                            {"component": component_of(rule), "detail": value[:300], "examples": examples or None}))
    for url, rule, subject, fields in page_checks.pagination_findings(scans, status):
        out.append(Item(rule, url, "coverage", tpl_of(url), subject, {"value": fields["value"]},
                        {"component": "Pagination", "detail": str(fields["value"])[:300]}))
    return out


ROBOTS_ASSET_CAP = 5000
# Phase 3.1 scope audit: the rules each optional checker raises. When a checker didn't run (or failed) in a check, or
# didn't run on a page, its rules can't be judged there: the fixes stay as they are.
ROBOTS_RULES = RC.rules_of("robots_lint")      # incl. SEARCH_ENGINE_BLOCKED, AI_CRAWLER_BLOCKED (crawler access)
HEADER_RULES = ("PAGE_NOT_HTTPS", "SECURITY_NO_HSTS", "SECURITY_NO_CSP", "SECURITY_NO_NOSNIFF",
                "SECURITY_NO_FRAME_PROTECTION", "SECURITY_NO_REFERRER_POLICY")
WEIGHT_RULES = RC.rules_of("page_weight")       # incl. ASSET_NOT_COMPRESSED (acceptance audit)
# rules decided from each HTML page's scan record (parse hook, checkpointed): a page without one says nothing
SCAN_RULES = RC.rules_of("seo_scan", "answer_scan", "page_signals", "page_checks", "schema")
PRODUCT_FIELD_RULES = tuple(r for r in RC.CHECKERS["product"].rules if r != "PRODUCT_DATA_MISSING")
NO_V6_PRODUCER = RC.CHECKERS["v5_sitemap_files"].rules   # only from imported V5 history: never judged by a V6 check
ENV_RULES = ("ENV_URL_DEV", "ENV_URL_QA", "ENV_URL_UAT", "ENV_URL_OTHER_SUBDOMAIN")
LINKGRAPH_RULES = ("CANONICAL_CHAIN", "CANONICAL_TO_BROKEN", "CANONICAL_TO_NOINDEX", "CANONICAL_TO_REDIRECT", "DEEP_PAGE",
                   "NEAR_DUPLICATE", "NOT_REACHABLE_FROM_HOME", "LINK_TO_NOINDEX", "LINK_TO_NON_CANONICAL",
                   "PARAMETER_URL_INDEXABLE")
SEARCH_RULES = ("SEARCH_PAGE_NOT_OK", "SITEMAP_PAGE_NO_IMPRESSIONS")
INSPECTION_RULES = ("GOOGLE_NOT_INDEXED", "GOOGLE_OTHER_CANONICAL")
HREFLANG_TARGET_RULES = ("HREFLANG_TO_BROKEN", "HREFLANG_TO_REDIRECT", "HREFLANG_TO_NOINDEX", "HREFLANG_TO_NON_CANONICAL")
SEMANTIC_RULES = ("SEMANTIC_SIMILAR", "LOW_RELEVANCE")
# a link whose target this check couldn't validate: fixes about that target can't be judged
LINK_INCONCLUSIVE = ("LINK_NOT_VERIFIED", "LINK_REDIRECT_UNRESOLVED", "LINK_ACCESS_DENIED", "LINK_BLOCKED_BY_ROBOTS")
V5_LINK_INCONCLUSIVE = {"NOT_VALIDATED", "RATE_LIMITED", "WAF_BLOCKED", "NETWORK_ERROR", "VALIDATION_ERROR", "ACCESS_DENIED",
                        "ROBOTS_BLOCKED", "REDIRECT_UNRESOLVED"}     # the same, still a generic LINK_CHECK row


def _sitemap_file_items(rec: Optional[Dict[str, Any]]) -> Tuple[List[Item], Dict[str, set]]:
    """Findings about the sitemap FILES a whole-site check read (subject and page: the sitemap's address), and the
    sitemaps each of those rules was judged on. No record (spot check, or the sitemap wasn't read): no finding,
    nothing judged (their fixes stay as they are)."""
    from qc6 import sitemap_audit
    items = [Item(rule, url, "coverage", None, url, {"value": value}, ev)
             for rule, url, value, ev in sitemap_audit.findings(rec or {})]
    return items, sitemap_audit.judged(rec)


async def _sitemap_reach(pool, site_id: int, rec: Optional[Dict[str, Any]]) -> set:
    """Sitemap files this check inspected for the native sitemap rules: each file that gave the site's own answer, and,
    when the reader saw the whole tree with every file answering, the sitemaps of open sitemap-file fixes that are no
    longer listed anywhere (gone: their fixes are verified)."""
    from qc6 import sitemap_audit
    if not rec or not rec.get("files"):
        return set()
    out = {f["url"] for f in rec["files"] if f["outcome"] in sitemap_audit.CONCLUSIVE}
    if sitemap_audit.judged(rec) == {}:
        out |= {r["page_url"] for r in await pool.fetch(
            """SELECT DISTINCT fd.page_url FROM fixes f JOIN findings fd ON fd.fix_id = f.id AND fd.run_id = f.last_seen_run
               WHERE f.site_id = $1 AND f.source = 'coverage' AND f.rule = ANY($2::text[]) AND f.status = ANY($3::text[])""",
            site_id, list(sitemap_audit.FILE_RULES) + list(ruleset_sitemap_checks.ENTRY_RULES.values()),
            list(VERIFIABLE_STATES))}
    return out


def _robots_items(db_path: str, job: str, raw: Dict[str, Any]) -> Tuple[List[Item], bool]:
    """robots.txt problems, and whether the list of CSS / JS files the pages load was complete (False: capped, so
    ROBOTS_TXT_BLOCKS_ASSETS can't be judged)."""
    from qc6 import robots_check
    assets: List[str] = []
    capped = False
    origin = urllib.parse.urlsplit(raw.get("url") or "")
    c = sqlite3.connect(ro_uri(db_path), uri=True, timeout=10)
    try:
        have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        q = []                                         # CSS / JS the pages load (usually in the exclusion ledger)
        if "on_page_link_relationships" in have:
            q.append("""SELECT normalized_found_url FROM on_page_link_relationships
                         WHERE job_id = :j AND found_url_type IN ('SCRIPT', 'STYLESHEET')""")
        if "on_page_excluded_urls" in have:
            q.append("""SELECT normalized_url FROM on_page_excluded_urls
                         WHERE job_id = :j AND url_type IN ('SCRIPT', 'STYLESHEET')""")
        if q:
            got = c.execute(" UNION ".join(q) + f" LIMIT {ROBOTS_ASSET_CAP + 1}", {"j": job}).fetchall()
            capped = len(got) > ROBOTS_ASSET_CAP
            for (u,) in got[:ROBOTS_ASSET_CAP]:
                if u and urllib.parse.urlsplit(u).netloc.lower() == origin.netloc.lower():
                    assets.append(u)
    except sqlite3.Error:
        log.warning("robots.txt asset list not read: %s", traceback.format_exc())
        capped = True                                  # unknown which files the pages load
    finally:
        c.close()
    return [Item(rule, raw.get("url") or "", "coverage", None, subject, {"value": fields["value"]},
                 {"component": "robots.txt", "detail": str(fields["value"])[:300], "lines": fields.get("lines")})
            for rule, subject, fields in robots_check.lint(raw, assets)], not capped


def _compact_el(el: Any) -> Optional[str]:
    """Issue #77: a page's SEO elements are held for the whole check as one compact JSON string, not as a dict
    (about 1 KB a page instead of about 3.7 KB). qc_seo_elements stores this string as it is."""
    return None if el is None else json.dumps(el, separators=(",", ":"))


def el_of(v: Any) -> Optional[Dict[str, Any]]:
    """A page record's SEO elements as a dict: the compact string (current), or a dict (a checkpoint written before
    issue #77 and restored after an upgrade)."""
    return json.loads(v) if isinstance(v, str) else v


class _Elements:
    """Read-only url -> SEO elements view over the page records, decoding one page when it is asked for, so the
    relationship step never holds every page's elements as dicts at once. Supports what seo_relations uses:
    get, in, [], iteration and len."""
    __slots__ = ("_scans",)

    def __init__(self, scans: Optional[Dict[str, Any]]) -> None:
        self._scans = scans or {}

    def _raw(self, url: str) -> Any:
        r = self._scans.get(url)
        return r.get("el") if isinstance(r, dict) else None

    def get(self, url: str, default: Any = None) -> Any:
        v = self._raw(url)
        return default if v is None else el_of(v)

    def __contains__(self, url: object) -> bool:
        return isinstance(url, str) and self._raw(url) is not None

    def __getitem__(self, url: str) -> Dict[str, Any]:
        v = self._raw(url)
        if v is None:
            raise KeyError(url)
        return el_of(v)

    def __iter__(self):
        return (u for u in self._scans if self._raw(u) is not None)

    def __len__(self) -> int:
        return sum(1 for _ in self)

    def __bool__(self) -> bool:
        return any(True for _ in self)


def _og_rows(pages: List[Dict[str, Any]], products: Dict[str, Any], ogs: Dict[str, Any],
             scans: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The OG_IMAGE_SHARED input rows (qc6.seo_checks.og_shared): each product is told apart by its key, read from
    the page's SEO elements (el_of: the compact record or an older dict)."""
    return [{"url": r["url"], "http_status": r["http_status"], "product": products.get(r["url"]),
             "og_image": ogs.get(r["url"]),
             "product_key": seo_checks.product_key_of(el_of((scans.get(r["url"]) or {}).get("el")))} for r in pages]


def _store_seo_elements(run_id: int, db_path: str, job: str, scans: Dict[str, Any]) -> None:
    """SEO-1b: each page's extracted SEO elements (qc6.seo_extract) into the check's own coverage.db, table
    qc_seo_elements (data: the JSON, or NULL where extraction failed on that page). Evidence only: nothing here feeds
    findings, verification or the score. Never written into another database (the V5 importer passes its source
    database here) and a failure never stops the check."""
    own = os.path.join(settings.data_dir, "runs", str(run_id), "coverage.db")
    if os.path.realpath(db_path) != os.path.realpath(own):
        return
    rows = [(job, u, (r["el"] if isinstance(r["el"], str) else json.dumps(r["el"])) if r.get("el") is not None else None)
            for u, r in (scans or {}).items() if isinstance(r, dict) and ("el" in r or r.get("el_error"))]
    if not rows:
        return
    c = sqlite3.connect(db_path, timeout=30)
    try:
        c.execute("CREATE TABLE IF NOT EXISTS qc_seo_elements (job_id TEXT, page_url TEXT, data TEXT, PRIMARY KEY (job_id, page_url))")
        c.executemany("INSERT OR REPLACE INTO qc_seo_elements VALUES (?, ?, ?)", rows)
        c.commit()
    finally:
        c.close()


def seo_relations_rules():
    from qc6 import seo_relations
    return seo_relations.RULES


def _store_seo_relations(run_id: int, db_path: str, job: str, relations: List[Dict[str, Any]]) -> None:
    """SEO-1c: each page's canonical relationship (qc6.seo_relations) into the check's own coverage.db, table
    qc_seo_relations, with both sides' values and the verdict. Evidence for the page view; the findings themselves go
    through the usual fixes. Never written into another database (the V5 importer passes its source database here)."""
    own = os.path.join(settings.data_dir, "runs", str(run_id), "coverage.db")
    if os.path.realpath(db_path) != os.path.realpath(own):
        return
    from qc6 import seo_relations
    c = sqlite3.connect(db_path, timeout=30)
    try:
        # a derived record, rewritten whole on every run of the step: recreated, so an older layout (SEO-1c.1 keyed one
        # relation per page and kind; hreflang and mobile need one per target) never blocks the write
        c.execute("DROP TABLE IF EXISTS qc_seo_relations")
        c.execute("""CREATE TABLE qc_seo_relations (job_id TEXT, source_url TEXT, target_url TEXT, kind TEXT,
                     verdict TEXT, data TEXT, PRIMARY KEY (job_id, source_url, kind, target_url))""")
        c.execute("CREATE INDEX qc_seo_relations_target ON qc_seo_relations (target_url)")
        c.execute("CREATE INDEX qc_seo_relations_source ON qc_seo_relations (source_url, kind)")   # page reads
        c.executemany("INSERT OR REPLACE INTO qc_seo_relations VALUES (?, ?, ?, ?, ?, ?)", seo_relations.iter_rows(job, relations))
        c.commit()
    finally:
        c.close()


def _store_page_checks(db_path: str, job: str, scans: Dict[str, Any]) -> None:
    c = sqlite3.connect(db_path, timeout=30)
    try:
        c.execute("""CREATE TABLE IF NOT EXISTS qc_page_checks (job_id TEXT, page_url TEXT, page_number INTEGER, rel_prev TEXT,
                     rel_next TEXT, canonical TEXT, noindex INTEGER, images INTEGER, images_no_dimensions INTEGER,
                     images_not_responsive INTEGER, no_dimension_examples TEXT, not_responsive_examples TEXT,
                     PRIMARY KEY (job_id, page_url))""")
        c.executemany("INSERT OR REPLACE INTO qc_page_checks VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                      [(job, *row) for row in page_checks.iter_rows(scans)])
        c.commit()
    finally:
        c.close()


async def close_coverage(pool, run_id: int, site_id: int, reach: Optional[set], outcomes: Dict[str, str], complete: bool,
                         whole: bool, rule_pages: Dict[str, set], items: List[Item], fetched: Optional[set] = None,
                         products: Optional[Dict[str, Any]] = None, images: bool = True,
                         image_qc: Optional[Dict[str, Any]] = None) -> Dict[str, int]:
    """The coverage lifecycle (Phase 3.1). whole: a whole-site check the limits didn't cut. rule_pages: rule -> pages its
    checker decided (qc6.domain.rule_checkers); outcomes: page_outcomes plus pages whose own checks were incomplete.
    Generic PAGE_CHECK fixes (V5 code as subject, from before Phase 2) get the judged set of their code's rule; the V5
    per-sitemap codes are always kept (no V6 producer). images=False: the V5 image audit was off, so fixes it found
    are kept."""
    keep = await not_inspected(pool, site_id, ["coverage"], rule_pages, handled=outcomes)
    keep |= await _generic_not_inspected(pool, site_id, rule_pages, handled=outcomes)
    keep |= await _generic_unjudged(pool, site_id, RC.LEGACY_SITEMAP_FILE_SUBJECTS)
    if not images:
        keep |= await _image_audit_fixes(pool, site_id, handled=outcomes)
    keep |= await _link_targets_unsure(pool, site_id, items)
    if image_qc is not None:
        keep |= await _image_qc_unsure(pool, site_id, image_qc["conclusive"], image_qc["referenced"])
    if fetched is not None:                            # links to noindex / non-canonical pages: the target's own HTML
        keep |= await _subjects_not_fetched(pool, site_id, ("LINK_TO_NOINDEX", "LINK_TO_NON_CANONICAL"), fetched)
    # Pages that failed (5xx, timeout, network ...) gave no answer at all: while any exists, every site-wide verdict
    # (duplicates, orphans, targets ...) is held. A robots-blocked page answered the crawl-permission question but its
    # HTML can't be read: only rules that compare every page's content are held for it (rule_checkers); rules decided
    # from links seen, sitemap files, or the fix's own page / target go on (targets are checked rule by rule).
    bad = sorted(u for u, o in outcomes.items() if o not in (REMOVED, "robots_blocked"))
    blocked = sorted(u for u, o in outcomes.items() if o == "robots_blocked")
    hold = await _unread_page_holds(pool, site_id, blocked, products or {}) if whole and not bad and blocked else None
    return await close_run(pool, run_id, site_id, ["coverage"], complete=complete, pages=reach, outcomes=outcomes,
                           judge_cross_page=whole and not bad,       # the whole site, every page answered
                           cross_page_hold={"pages": len(bad), "example": bad[0], "why": "site_incomplete"}
                           if whole and bad else None, keep=keep, hold=hold)


def sitemap_membership_unjudged(run_opts: Dict[str, Any], spider_on: bool) -> Dict[str, set]:
    """V5 decides sitemap membership against the check's own source pages. That is the sitemap only when the pages came
    from the sitemap: a URL list is not the sitemap, and the spider adds every linked page to the sources (so nothing
    is ever 'not in the sitemap'). In those checks the membership rules are not judged (acceptance audit)."""
    seeded = run_opts.get("_seed_source") or ("supplied" if run_opts.get("urls") and not run_opts.get("_sitemaps") else "sitemap")
    out: Dict[str, set] = {}
    if seeded != "sitemap" or spider_on:
        out["NOT_IN_SITEMAP"] = set()
    if seeded != "sitemap":
        out["SITEMAP_SLASH_DUPLICATE"] = set()
    return out


def _v5_html_facts(c: sqlite3.Connection, job: str) -> Tuple[set, set]:
    """(pages V5 parsed as 2xx HTML, pages whose hreflang return links V5 could decide). V5's reciprocity check only
    judges targets that are audited pages with hreflang of their own: a target outside that set is skipped, so its
    silence proves nothing (acceptance audit)."""
    from qcv5.crawler.url_normalizer import URLNormalizer
    try:
        rows = c.execute("""SELECT p.source_page_url, s.normalized_source_url, s.final_url, p.hreflang_json, p.hreflang_count
                              FROM on_page_seo_pages p JOIN on_page_source_pages s
                                ON s.job_id = p.job_id AND s.source_page_url = p.source_page_url
                             WHERE p.job_id = ?""", (job,)).fetchall()
    except sqlite3.Error:
        return set(), set()
    keys = []
    with_hl: set = set()
    for page, ns, fin, _hj, n in rows:
        try:
            nf = URLNormalizer.normalize(str(fin)) if fin else ""
        except Exception:                              # noqa: BLE001
            nf = ""
        keys.append({ns or "", nf} - {""})
        if int(n or 0):
            with_hl |= keys[-1]
    judged = set()
    for (page, _ns, _fin, hj, _n), me in zip(rows, keys):
        try:
            targets = [u for _, u in json.loads(hj or "[]") if u]
        except (ValueError, TypeError):
            continue
        if all(t in me or t in with_hl for t in targets):
            judged.add(page)
    return {r[0] for r in rows}, judged


def _v5_orphan_ran(c: sqlite3.Connection, job: str) -> bool:
    """Whether V5's packager ran its orphan check for this job: it does only when 2 or more source pages answered 2xx
    (on_page_csv_packager: `if len(ok_pages) > 1`). Otherwise no ORPHAN_PAGE is raised and its silence proves nothing
    (Phase 3.1 acceptance gate). Unknown (table unreadable) counts as not run."""
    try:
        n = c.execute("SELECT COUNT(*) FROM on_page_source_pages WHERE job_id = ? AND http_status BETWEEN 200 AND 299",
                      (job,)).fetchone()[0]
    except sqlite3.Error:
        return False
    return int(n or 0) > 1


async def _generic_unjudged(pool, site_id: int, subjects: Iterable[str]) -> set:
    """Open generic PAGE_CHECK fixes (V5 code as subject) whose V5 check this check didn't run: kept as they are."""
    subjects = sorted(set(subjects))
    if not subjects:
        return set()
    rows = await pool.fetch("SELECT id FROM fixes WHERE site_id = $1 AND source = 'coverage' AND rule = 'PAGE_CHECK' "
                            "AND subject = ANY($2::text[]) AND status = ANY($3::text[])",
                            site_id, subjects, list(VERIFIABLE_STATES))
    return {r["id"] for r in rows}


# V5 code -> rule, for the generic PAGE_CHECK form a code had before Phase 2 (qc6.domain.v5_map and the direct table)
GENERIC_CODE_RULE: Dict[str, str] = {**v5_map.CODES, **DIRECT}


async def _generic_not_inspected(pool, site_id: int, rule_pages: Dict[str, set], handled: Iterable[str] = ()) -> set:
    """not_inspected() for generic PAGE_CHECK fixes: a fix whose V5 code maps to a rule with a judged set this check
    restricted (e.g. NOT_IN_SITEMAP in a spider check, HREFLANG_NO_RETURN_LINK, ORPHAN_PAGE when the orphan check
    didn't run) is kept unless every page it was last found on was judged or decided by its own outcome."""
    codes = {c: r for c, r in GENERIC_CODE_RULE.items() if r in rule_pages}
    if not codes:
        return set()
    rows = await pool.fetch("""SELECT f.id, f.subject, array_agg(fd.page_url) AS pages FROM fixes f
                               JOIN findings fd ON fd.fix_id = f.id AND fd.run_id = f.last_seen_run
                               WHERE f.site_id = $1 AND f.source = 'coverage' AND f.rule = 'PAGE_CHECK'
                                 AND f.subject = ANY($2::text[]) AND f.status = ANY($3::text[])
                               GROUP BY f.id, f.subject""", site_id, sorted(codes), list(VERIFIABLE_STATES))
    handled = set(handled)
    return {r["id"] for r in rows if not judged_on_all(r["pages"], rule_pages[codes[r["subject"]]], handled)}


async def _image_audit_fixes(pool, site_id: int, handled: Iterable[str] = ()) -> set:
    """With the V5 image audit off, open fixes it found (image rules, or a last finding carrying an image-audit code:
    image targets of link rules, alt text, mixed-content images, large images; generic forms too) can't be judged:
    kept, unless every page they were found on was removed or is otherwise decided by its own outcome."""
    rows = await pool.fetch("""SELECT f.id, f.rule, f.subject, array_agg(DISTINCT fd.evidence->>'v5_rule') AS codes,
                                      array_agg(fd.page_url) AS pages FROM fixes f
                               JOIN findings fd ON fd.fix_id = f.id AND fd.run_id = f.last_seen_run
                               WHERE f.site_id = $1 AND f.source = 'coverage' AND f.status = ANY($2::text[])
                               GROUP BY f.id, f.rule, f.subject""", site_id, list(VERIFIABLE_STATES))
    handled = set(handled)
    out = set()
    for r in rows:
        generic = (r["subject"] or "").split("|", 1)[0] if r["rule"] in ("PAGE_CHECK", "LINK_CHECK") else ""
        if (r["rule"] in RC.IMAGE_AUDIT_RULES or RC.is_image_audit_code(generic)
                or any(RC.is_image_audit_code(c or "") for c in r["codes"])) and not set(r["pages"]) <= handled:
            out.add(r["id"])
    return out


async def _image_qc_unsure(pool, site_id: int, conclusive: Dict[str, set], referenced: set) -> set:
    """Open visual image QC fixes whose image is still used by a page of this check but could not be judged for the
    rule (over the size / pixel cap, a format this build can't decode, not fetched): kept as they are. An image no
    page uses any more is decided by its pages (verified there)."""
    rows = await pool.fetch("SELECT id, rule, subject FROM fixes WHERE site_id = $1 AND source = 'coverage' "
                            "AND rule = ANY($2::text[]) AND status = ANY($3::text[])",
                            site_id, list(conclusive), list(VERIFIABLE_STATES))
    return {r["id"] for r in rows
            if (r["subject"] or "") in referenced and (r["subject"] or "") not in conclusive.get(r["rule"], set())}


async def _subjects_not_fetched(pool, site_id: int, rules: Tuple[str, ...], fetched: set) -> set:
    """Open fixes of these rules whose subject (the target page) this check didn't fetch: its noindex / canonical are
    unknown (robots-blocked, failed, not crawled), so the fix can't be judged."""
    rows = await pool.fetch("SELECT id, subject FROM fixes WHERE site_id = $1 AND source = 'coverage' AND rule = ANY($2::text[]) "
                            "AND status = ANY($3::text[])", site_id, list(rules), list(VERIFIABLE_STATES))
    return {r["id"] for r in rows if (r["subject"] or "") not in fetched}


async def _unread_page_holds(pool, site_id: int, blocked: List[str], products: Dict[str, Any]) -> Dict[int, Dict[str, Any]]:
    """Fixes of rules that compare every page's content (duplicates, near-duplicates, topics, product data across the
    template, assets the pages load), held while robots-blocked pages kept part of the site unread. A product-data fix
    whose pages now have product data is decided by the pages themselves."""
    rows = await pool.fetch("""SELECT f.id, f.rule, f.subject, array_agg(fd.page_url) AS pages FROM fixes f
                               JOIN findings fd ON fd.fix_id = f.id AND fd.run_id = f.last_seen_run
                               WHERE f.site_id = $1 AND f.source = 'coverage' AND f.status = ANY($2::text[])
                               GROUP BY f.id, f.rule, f.subject""", site_id, list(VERIFIABLE_STATES))
    out = {}
    for r in rows:
        if not RC.needs_every_page_content(r["rule"], r["subject"]):
            continue
        if r["rule"] == "PRODUCT_DATA_MISSING" and all(products.get(u) for u in r["pages"]):
            continue
        out[r["id"]] = {"pages": len(blocked), "example": blocked[0], "why": "robots_blocked_pages"}
    return out


async def _link_targets_unsure(pool, site_id: int, items: List[Item]) -> set:
    """Open fixes about a link target this check couldn't validate (timeout, 401/403, robots, unresolved redirect):
    the target's answer is unknown, so a broken / redirected link to it is neither confirmed nor fixed."""
    targets = {it.subject for it in items if it.rule in LINK_INCONCLUSIVE and it.subject}
    targets |= {it.subject.split("|", 1)[1] for it in items if it.rule == "LINK_CHECK" and "|" in (it.subject or "")
                and it.subject.split("|", 1)[0] in V5_LINK_INCONCLUSIVE}
    if not targets:
        return set()
    rows = await pool.fetch("""SELECT id FROM fixes WHERE site_id = $1 AND source = 'coverage' AND status = ANY($2::text[])
                               AND (subject = ANY($3::text[]) OR split_part(subject, '|', 2) = ANY($3::text[]))""",
                            site_id, list(VERIFIABLE_STATES), list(targets))
    return {r["id"] for r in rows}


async def inspected_pages(pool, run_id: int, robots_raw: Optional[Dict[str, Any]], run_opts: Dict[str, Any]) -> set:
    """What a whole-site check inspected directly: every page it has a record of (failed ones are then held by their
    outcome), robots.txt when it answered conclusively (2xx, or 404 / 410: none), and the sitemaps
    that supplied its pages."""
    reach = await covered_pages(pool, run_id)
    if robots_raw and robots_raw.get("url") and page_outcome(robots_raw.get("status")) in (None, REMOVED):
        reach.add(robots_raw["url"])
    reach.update(u for u in (run_opts.get("_sitemaps") or []) if isinstance(u, str) and u)   # each gave pages
    return reach


async def import_coverage(pool, run_id: int, site: Dict[str, Any], db_path: str, job: str,
                          fingerprints: Dict[str, int], stats: Dict[str, Any], pkg: Dict[str, Any],
                          text_fps: Optional[Dict[str, int]] = None, products: Optional[Dict[str, Any]] = None,
                          steps: Optional["_Steps"] = None, schema: Optional[Dict[str, Any]] = None,
                          page_scans: Optional[Dict[str, Any]] = None,
                          robots_raw: Optional[Dict[str, Any]] = None,
                          weight: Optional[Dict[str, Any]] = None,
                          llms: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    steps = steps or _Steps()
    spot = await spot_pages(pool, run_id)
    c = sqlite3.connect(db_path)
    c.row_factory = sqlite3.Row
    pages = c.execute(_pages_sql(c), (job,)).fetchall()
    from qc6 import indexability as IX
    idx_of = {r["url"]: IX.from_row(r) for r in pages}       # the one indexability evaluation (qc6.indexability)

    # templates
    idx = T.TemplateIndex(radius=10)
    page_tpl: Dict[str, int] = {}
    for r in pages:
        fp = fingerprints.get(r["url"])
        if fp is not None:
            page_tpl[r["url"]] = idx.assign(fp, urllib.parse.urlsplit(r["url"]).path)
    # the site's own page-type labels (V5 reads data-pageType, e.g. "b2c-pdp" -> "B2C PDP") name a template when
    # most of its pages agree; otherwise the name comes from the URL pattern
    from collections import Counter
    from qc6.presets import page_type_label
    site_labels: Dict[int, Counter] = {}
    for r in pages:
        t = page_tpl.get(r["url"])
        lab = page_type_label(r["page_type"], r["business"])
        if t is not None:
            site_labels.setdefault(t, Counter())[lab] += 1
    def tpl_name(t: Dict[str, Any]) -> str:
        cnt = site_labels.get(t["id"])
        if cnt:
            lab, n = cnt.most_common(1)[0]
            if lab and n >= 0.6 * sum(cnt.values()):
                return f"{lab} pages"
        return t["name"]
    db_tpl: Dict[int, int] = {}
    names: Dict[int, str] = {}
    async with pool.acquire() as conn:
        async with conn.transaction():
            # Templates keep their identity across runs (fix keys depend on it): a cluster joins the site's existing
            # template with the nearest layout fingerprint (within the clustering radius) and the same URL pattern
            # family; only genuinely new layouts get a new template.
            existing = [(r["id"], T.from_signed(r["fingerprint"]), r["path_pattern"])
                        for r in await conn.fetch("SELECT id, fingerprint, path_pattern FROM templates WHERE site_id = $1", site["id"])]
            taken: set = set()
            for t in idx.summary():
                fp = idx.centroids[t["id"]]
                cands = [(T.distance(fp, efp), eid) for eid, efp, pat in existing
                         if eid not in taken and T.distance(fp, efp) <= idx.radius]
                same_pattern = [c for c in cands if next(p for i, _, p in existing if i == c[1]) == t["pattern"]]
                pick = min(same_pattern or cands, default=None)
                if pick is not None:
                    tid = pick[1]
                    if spot is None:                  # a spot check matches page types but doesn't redefine them
                        await conn.execute("UPDATE templates SET name = $2, path_pattern = $3, page_count = $4 WHERE id = $1",
                                           tid, tpl_name(t), t["pattern"], t["pages"])
                else:
                    tid = await conn.fetchval(
                        "INSERT INTO templates (site_id, fingerprint, name, path_pattern, page_count) VALUES ($1,$2,$3,$4,$5) RETURNING id",
                        site["id"], T.to_signed(fp), tpl_name(t), t["pattern"], t["pages"])
                taken.add(tid)
                db_tpl[t["id"]] = tid
                names[tid] = tpl_name(t)
            wpages = (weight or {}).get("pages") or {}
            await conn.executemany(
                """INSERT INTO pages (run_id, url, path, template_id, http_status, final_url, title, facts, fetched_at,
                                      crawl_depth, discovery_source, indexability, indexability_reason, crawlability,
                                      discovered_from)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8, now(), $9, $10, $11, $12, $13, $14) ON CONFLICT (run_id, url) DO NOTHING""",
                [(run_id, r["url"], urllib.parse.urlsplit(r["url"]).path or "/",
                  db_tpl.get(page_tpl.get(r["url"], -1)), r["http_status"], r["final_url"], r["page_title"],
                  {**{k: r[k] for k in ("h1_count", "title_length", "meta_description_length", "word_count", "internal_links",
                                        "external_links", "noindex", "canonical_url", "schema_types", "js_rendering_suspected")},
                   **_compare_facts(r, wpages),
                   "indexability": idx_of[r["url"]].details,
                   **_redirect_facts(r),
                   **({"site_page_type": page_type_label(r["page_type"], r["business"])}
                      if page_type_label(r["page_type"], r["business"]) else {})},
                  r["crawl_depth"], r["discovery_source"] or None, idx_of[r["url"]].status, idx_of[r["url"]].reason,
                  idx_of[r["url"]].crawlability, r["discovered_from"] or "")
                 for r in pages])

    # issues -> findings -> fixes
    # PERF-FU-04: the V5 rows are mapped as they are read, never all held at once (174 MB of a 715 MB import high on
    # the 10K mixed check, kept until the end of the import only for their count)
    issues_read = [0]

    def _issue_rows():
        for r in c.execute("SELECT * FROM on_page_issues WHERE job_id = ?", (job,)):
            issues_read[0] += 1
            yield r
    items, unmapped = map_issues(_issue_rows(), lambda u: db_tpl.get(page_tpl.get(u, -1)), site["primary_host"])
    v5_html, return_judged = _v5_html_facts(c, job)      # pages V5 parsed as HTML; hreflang return-link decidable
    orphan_ran = _v5_orphan_ran(c, job)                  # V5 checks orphans only with 2+ pages answering 2xx
    c.close()
    if products:                                       # product pages: is the product's data complete?
        from qc6.presets import page_type_label
        from qc6.product import problems as product_problems
        prows = [{"url": r["url"], "http_status": r["http_status"], "template_id": db_tpl.get(page_tpl.get(r["url"], -1)),
                  "product": products.get(r["url"]), "site_type": page_type_label(r["page_type"], r["business"])} for r in pages]
        for url, rule, fields in product_problems(prows):
            items.append(Item(rule, url, "coverage", db_tpl.get(page_tpl.get(url, -1)), "", fields,
                              {"product": products.get(url), "component": component_of(rule)}))
        ogs = {u: r.get("og") for u, r in (page_scans or {}).items() if isinstance(r, dict) and r.get("og")}
        if ogs:                                        # one og:image on many products' pages (qc6.seo_checks.og_shared)
            for url, img, n in seo_checks.og_shared(_og_rows(pages, products, ogs, page_scans)):
                items.append(Item("OG_IMAGE_SHARED", url, "coverage", db_tpl.get(page_tpl.get(url, -1)), img,
                                  {"value": str(n), "subject": img}, {"og_image": img, "products": n,
                                                                       "component": component_of("OG_IMAGE_SHARED")}))
        await pool.execute("""UPDATE pages p SET facts = p.facts || jsonb_build_object('product', x.prod::jsonb)
                              FROM unnest($2::text[], $3::text[]) AS x(url, prod) WHERE p.run_id = $1 AND p.url = x.url""",
                           run_id, [u for u, v in products.items() if v], [json.dumps(v) for v in products.values() if v])
    seg_rules = (site.get("settings") or {}).get("segments") or []
    if seg_rules:                                      # your own URL segments (qc6.site_checks)
        try:
            seg = site_checks.segmenter(seg_rules)
            named = [(r["url"], seg(r["url"])) for r in pages]
            named = [(u, n) for u, n in named if n]
            if named:
                await pool.execute("""UPDATE pages p SET facts = p.facts || jsonb_build_object('segment', x.s)
                                      FROM unnest($2::text[], $3::text[]) AS x(url, s) WHERE p.run_id = $1 AND p.url = x.url""",
                                   run_id, [u for u, _ in named], [n for _, n in named])
        except Exception:                              # noqa: BLE001
            log.warning("segments failed for run %s", run_id, exc_info=True)
    if page_scans:                                     # custom extraction values (qc6.extraction)
        ext = {u: r["extract"] for u, r in page_scans.items() if isinstance(r, dict) and r.get("extract")}
        if ext:
            await pool.execute("""UPDATE pages p SET facts = p.facts || jsonb_build_object('extract', x.v::jsonb)
                                  FROM unnest($2::text[], $3::text[]) AS x(url, v) WHERE p.run_id = $1 AND p.url = x.url""",
                               run_id, list(ext), [json.dumps(v) for v in ext.values()])
    if page_scans:                                     # WI-2: components in the server HTML (qc6.wi.observe)
        wi = {u: (r.get("wi") if not r.get("wi_error") else {"_error": True}) for u, r in page_scans.items()
              if isinstance(r, dict) and ("wi" in r or r.get("wi_error"))}
        if wi:
            await pool.execute("""UPDATE pages p SET facts = p.facts || jsonb_build_object('wi_ssr', x.v::jsonb)
                                  FROM unnest($2::text[], $3::text[]) AS x(url, v) WHERE p.run_id = $1 AND p.url = x.url""",
                               run_id, list(wi), [json.dumps(v) for v in wi.values()])
    if schema:                                         # every schema type + EMI (qc6.schema_check)
        ok_pages = {r["url"] for r in pages if r["http_status"] and 200 <= r["http_status"] < 300}
        for url, res in schema.items():
            if url not in ok_pages:
                continue
            tpl = db_tpl.get(page_tpl.get(url, -1))
            for rule, subject, fields in schema_check.findings(url, res):
                items.append(Item(rule, url, "coverage", tpl, subject, fields,
                                  {"component": component_of(rule, subject=subject), "detail": str(fields.get("value") or "")[:300],
                                   "emi": res.get("emi") if rule.startswith("EMI_") else None}))
        await asyncio.to_thread(_store_schema, db_path, job, schema)
    ok_status = {r["url"]: r["http_status"] for r in pages}
    cross_failed = ""
    if page_scans:                                     # the organisation across pages (qc6.ruleset_cross_checks)
        try:
            ents = {u: ruleset_cross_checks.record_of(r) for u, r in page_scans.items()
                    if isinstance(r, dict) and r.get("ent") and 200 <= (ok_status.get(u) or 0) < 300}
            for rule, url, subject, value, fld in ruleset_cross_checks.compare(ents):
                items.append(Item(rule, url, "coverage", db_tpl.get(page_tpl.get(url, -1)), subject[:200],
                                  {"value": value, "subject": subject},
                                  {"field": fld, "component": component_of(rule)}))
        except Exception:                              # noqa: BLE001  never stops the import
            log.warning("organisation comparison failed for run %s", run_id, exc_info=True)
            cross_failed = "exception"
    rule_pages: Dict[str, set] = {}                    # Phase 3.1: rule -> pages its checker ran on in this check
    scan_failed: Dict[str, str] = {}                   # page -> why its own checks are incomplete (holds its fixes)
    checker_errors: Dict[str, str] = {}                # SEO-1a record: checker -> it raised in this check (never ran out)
    if cross_failed:
        checker_errors["entity_compare"] = cross_failed
    for u, res in (page_scans or {}).items():
        if isinstance(res, dict) and res.get("scan_errors"):
            scan_failed[u] = "checks_incomplete"
    if page_scans:                                     # images + pagination (qc6.page_checks)
        try:
            items.extend(await asyncio.to_thread(_page_check_items, db_path, job, page_scans, ok_status,
                                                 lambda u: db_tpl.get(page_tpl.get(u, -1))))
            await asyncio.to_thread(_store_page_checks, db_path, job, page_scans)
        except Exception:
            log.warning("image / pagination checks failed (the check goes on): %s", traceback.format_exc())
            scan_failed.update({u: "checks_incomplete" for u in page_scans})
            checker_errors["page_checks"] = "exception"
        try:                                           # SEO-1b evidence; separate, so it can't affect the checks above
            await asyncio.to_thread(_store_seo_elements, run_id, db_path, job, page_scans)
        except Exception:                              # noqa: BLE001
            log.warning("SEO element extraction could not be stored for run %s (the check goes on): %s", run_id,
                        traceback.format_exc())
    rule_pages.update({r: set((weight or {}).get("pages") or {}) for r in WEIGHT_RULES})   # not measured: not judged
    # Acceptance audit: every rule is judged only where its own checker ran (qc6.domain.rule_checkers)
    scanned = set(page_scans or {})                    # pages with a scan record (lost ones: crash before checkpoint)
    unscanned = {u for u in v5_html if u not in scanned}
    rule_pages.update({r: set(scanned) for r in SCAN_RULES})
    rule_pages["PAGINATION_REL_NOT_RECIPROCAL"] = page_checks.reciprocal_judged(page_scans or {}, ok_status)
    with_product = {u for u in scanned if (products or {}).get(u)}
    rule_pages.update({r: set(with_product) for r in PRODUCT_FIELD_RULES})   # no product data: fields not read
    if unscanned:                                      # the template's other pages unknown: only the page's own data
        rule_pages["PRODUCT_DATA_MISSING"] = set(with_product)
    # OG_IMAGE_SHARED compares every product page: judged only when every HTML page has a scan record without a
    # 'seo' scan error (whole-site, uncut and every page answered are added by the cross-page rule handling)
    seo_failed = {u for u, r in (page_scans or {}).items() if isinstance(r, dict) and "seo" in (r.get("scan_errors") or ())}
    rule_pages["OG_IMAGE_SHARED"] = set() if unscanned or seo_failed else set(scanned)
    # the organisation compared across pages: the same, with the GEO / AEO scan ('answer' errors)
    ans_failed = {u for u, r in (page_scans or {}).items() if isinstance(r, dict) and "answer" in (r.get("scan_errors") or ())}
    rule_pages.update({r: set() if unscanned or ans_failed or cross_failed else set(scanned)
                       for r in ruleset_cross_checks.RULES})
    applicable = answer_applicable(page_scans or {}, ok_status)   # SEO / GEO / AEO report: N/A vs pass
    rule_pages.update({r: set() for r in NO_V6_PRODUCER})
    run_opts = await pool.fetchval("SELECT options FROM runs WHERE id = $1", run_id) or {}
    from qc6 import sitemap_audit
    sm_rec = None if spot is not None else sitemap_audit.load_records(run_opts.get("_sitemap_files_file"))
    sm_items, sm_judged = _sitemap_file_items(sm_rec)             # native sitemap findings (qc6.sitemap_audit)
    for rule, url, value, ev in ruleset_sitemap_checks.findings(sm_rec):   # their extensions (image, video, news ...)
        sm_items.append(Item(rule, url, "coverage", None, url, {"value": value}, ev))
    sm_judged.update(ruleset_sitemap_checks.judged(sm_rec))
    llms_judged: Dict[str, set] = {r: set() for r in ruleset_llms_checks.RULES}
    if spot is None and llms:                          # GEO-026: llms.txt and its links to this site's pages
        try:
            keys = {k for u in (llms.get("links") or []) for k in ruleset_llms_checks._variants(u)}
            known = {r["url"]: {"http_status": r["http_status"], "final_url": r["final_url"], "noindex": bool(r["noindex"])}
                     for r in pages if r["url"] in keys}          # the pages this check fetched (its crawl records)
            h = (urllib.parse.urlsplit(site.get("base_url") or "").hostname
                 or (site.get("primary_host") or "").split(":", 1)[0]).lower()
            hosts = {h, h[4:] if h.startswith("www.") else f"www.{h}"}
            llms_judged, got = ruleset_llms_checks.judge(llms, known, hosts)
            for rule, value, ev in got:
                sm_items.append(Item(rule, llms["url"], "coverage", None, llms["url"], {"value": value}, ev))
        except Exception:                              # noqa: BLE001
            checker_errors["llms_txt"] = "exception"
            log.warning("llms.txt checks failed (the check goes on): %s", traceback.format_exc())
            llms_judged = {r: set() for r in ruleset_llms_checks.RULES}
    sm_judged.update(llms_judged)
    items.extend(sm_items)
    rule_pages.update(sm_judged)
    rule_pages.update(sitemap_membership_unjudged(run_opts, bool((stats.get("spider") or {}).get("enabled"))))
    rule_pages["HREFLANG_NO_RETURN_LINK"] = return_judged
    if not orphan_ran:                                 # the orphan check didn't run: no page's orphan state is known
        rule_pages["ORPHAN_PAGE"] = set()
    images_on = run_opts.get("images", True) is not False     # V5 image audit (imported V5 jobs: V5's default, on)
    from qc6 import image_qc
    img_qc: Optional[Dict[str, Any]] = None
    img_rows: Optional[List[Dict[str, Any]]] = None
    rule_pages.update({r: set() for r in image_qc.RULES + ("IMG_DEFAULT_PLACEHOLDER", "IMG_REPEATED_PLACEHOLDER",
                                                          "STATIC_FILES_NOT_CACHED", "IMAGE_SITEMAP_MISSING")})
    if images_on:                                      # visual image QC: the decoded facts of each image (qc6.image_qc)
        try:
            img_rows = await asyncio.to_thread(image_qc.load, db_path, job)
            img_found = image_qc.findings(img_rows)
            for url, rule, subject, fields, ev in img_found:
                items.append(Item(rule, url, "coverage", db_tpl.get(page_tpl.get(url, -1)), subject, fields, ev))
            # the page's images were listed: an image gone from the page decides its fixes there; an image still on
            # the page but not decoded this time keeps them (close_coverage, _image_qc_unsure)
            rule_pages.update({r: {u for u, st in ok_status.items() if st and 200 <= st < 300} for r in image_qc.RULES})
            img_qc = {"conclusive": image_qc.conclusive_images(img_rows), "referenced": {r["image"] for r in img_rows},
                      "summary": image_qc.summary(img_rows, img_found)}
            judged, missing = ruleset_sitemap_checks.image_sitemap_missing(sm_rec, (r["image"] for r in img_rows))
            if judged and spot is None:                                      # IMG-015: many images, none in a sitemap
                home = site.get("base_url") or f"https://{site['primary_host']}/"
                rule_pages["IMAGE_SITEMAP_MISSING"] = {home}
                if missing:
                    items.append(Item("IMAGE_SITEMAP_MISSING", home, "coverage", None, site["primary_host"],
                                      {"value": missing}, {"component": component_of("IMAGE_SITEMAP_MISSING"),
                                                           "detail": missing}))
            judged, cache = ruleset_header_checks.site_finding(img_rows)      # PERF-012: the images' cache lifetime
            if judged and spot is None:
                home = site.get("base_url") or f"https://{site['primary_host']}/"
                rule_pages["STATIC_FILES_NOT_CACHED"] = {home}
                if cache:
                    items.append(Item("STATIC_FILES_NOT_CACHED", home, "coverage", None, site["primary_host"],
                                      {"value": cache[0]}, {"component": component_of("STATIC_FILES_NOT_CACHED"),
                                                            "detail": cache[0], "images": cache[1]}))
        except Exception:                              # noqa: BLE001 - a failed checker judges nothing
            log.exception("visual image QC failed for run %s", run_id)
            checker_errors["image_qc"] = "exception"
            rule_pages.update({r: set() for r in image_qc.RULES})
            img_rows = None
        if img_qc is not None and img_rows is not None:   # placeholders (qc6.image_placeholders + the site's registry)
            from qc6 import image_placeholders as IP
            try:
                ok_pages = {u for u, st in ok_status.items() if st and 200 <= st < 300}
                registry = await IP.load_registry(pool, site["id"])
                ph_found, ph_suggest = IP.findings(img_rows, registry,
                                                   {u: db_tpl.get(page_tpl.get(u, -1)) for u in ok_pages})
                if spot is not None:                   # a repeated picture is judged across the whole site only
                    ph_found = [f for f in ph_found if f[1] != "IMG_REPEATED_PLACEHOLDER"]
                    ph_suggest = []
                suggested = await IP.save_suggestions(pool, site["id"], run_id, ph_suggest)
                # nothing below can fail: the findings, judged pages and summary are recorded together or not at all
                for url, rule, subject, fields, ev in ph_found:
                    items.append(Item(rule, url, "coverage", db_tpl.get(page_tpl.get(url, -1)), subject, fields, ev))
                rule_pages["IMG_DEFAULT_PLACEHOLDER"] = set(ok_pages)
                rule_pages["IMG_REPEATED_PLACEHOLDER"] = set(ok_pages) if spot is None else set()
                img_qc["conclusive"].update(IP.conclusive_images(img_rows))
                per = {r: {"confirmed": 0, "needs_review": 0} for r in IP.RULES}
                for _u, rule, _s, _f, ev in ph_found:
                    per[rule][ev["qc_verdict"]] += 1
                img_qc["summary"]["findings"].update(per)
                img_qc["summary"]["confirmed"] += sum(v["confirmed"] for v in per.values())
                img_qc["summary"]["needs_review"] += sum(v["needs_review"] for v in per.values())
                img_qc["summary"]["placeholder_suggestions"] = suggested
            except Exception:                          # noqa: BLE001 - a failed checker judges nothing
                log.exception("image placeholder check failed for run %s", run_id)
                checker_errors["image_placeholders"] = "exception"
                rule_pages.update({r: set() for r in IP.RULES})
    from qc6 import image_vision as IV
    rule_pages.update({r: set() for r in IV.RULES})   # judged only where the model gave a clear answer this check
    if img_qc is not None and img_rows is not None:   # Image QC part 5: optional vision model, off by default
        vcfg = IV.config(site.get("settings"))
        if not vcfg["enabled"]:
            img_qc["summary"]["vision"] = {"enabled": False, "reason": vcfg["reason"]}
        else:
            try:
                ok_pages = {u for u, st in ok_status.items() if st and 200 <= st < 300}
                vpages = await asyncio.to_thread(IV.load_pages, db_path, job)
                cands = IV.candidates(img_rows, vpages, ok_pages, {u: page_tpl.get(u) for u in ok_pages}, vcfg["max"])
                v_found, v_judged, v_stats = await IV.judge(cands, site, vcfg)
                for url, rule, subject, fields, ev in v_found:
                    items.append(Item(rule, url, "coverage", db_tpl.get(page_tpl.get(url, -1)), subject, fields, ev))
                rule_pages.update(v_judged)
                judged_images = {c["image"] for c in cands if any(c["page"] in v_judged[r] for r in IV.RULES)}
                for r in IV.RULES:
                    img_qc["conclusive"][r] = {c["image"] for c in cands if c["page"] in v_judged[r]} & judged_images
                img_qc["summary"]["findings"].update({r: {"confirmed": 0, "needs_review": v_stats["findings"][r]}
                                                      for r in IV.RULES})
                img_qc["summary"]["needs_review"] += sum(v_stats["findings"].values())
                img_qc["summary"]["vision"] = v_stats
            except Exception:                          # noqa: BLE001 - a failed checker judges nothing
                log.exception("image vision check failed for run %s", run_id)
                checker_errors["image_vision"] = "exception"
                rule_pages.update({r: set() for r in IV.RULES})
    if weight:                                         # page weight (qc6.page_weight)
        from qc6 import page_weight
        ok = {u for u, st in ok_status.items() if st and 200 <= st < 300}
        for url, rule, subject, fields in page_weight.findings(weight["pages"], weight["files"], weight["conf"], ok):
            w = weight["pages"].get(url) or {}
            n = {"PAGE_WEIGHT_HEAVY": w.get("total"), "PAGE_JS_HEAVY": w.get("js")}.get(rule) if rule != "HEAVY_ASSET" \
                else (weight["files"].get(subject) or {}).get("bytes")
            metric = {"PAGE_WEIGHT_HEAVY": "page weight", "PAGE_JS_HEAVY": "JavaScript weight"}.get(rule, "file size")
            items.append(Item(rule, url, "coverage", db_tpl.get(page_tpl.get(url, -1)), subject, {"value": fields["value"]},
                              {"component": "Page weight", "detail": fields["value"],
                               "weight": {k: w.get(k) for k in ("total", "html", "image", "js", "css", "font")} if w else None,
                               **({"measurements": E.transfer(metric, n)} if n is not None else {})}))
    if weight:                                         # CO2 per page view (qc6.carbon): the heaviest ratings only
        from qc6 import carbon
        for url, w in (weight.get("pages") or {}).items():
            st = ok_status.get(url)
            co2 = carbon.page(int(w.get("total") or 0)) if st and 200 <= st < 300 else None
            if co2 and co2[1] in carbon.HIGH_RATINGS:
                items.append(Item("PAGE_CO2_HIGH", url, "coverage", db_tpl.get(page_tpl.get(url, -1)), "",
                                  {"value": f"{co2[0]:.2f} g CO2e per view (rating {co2[1]})"},
                                  {"component": "Page weight", "co2_g": co2[0], "rating": co2[1], "bytes": w.get("total"),
                                   "measurements": E.co2(co2[0]) + E.transfer("page weight", w.get("total"))}))
    rule_pages["COOKIE_FLAGS_MISSING"] = {u for u, res in (page_scans or {}).items() if isinstance(res, dict)
                                          and isinstance(res.get("hdr"), dict) and "set-cookie" in res["hdr"]}
    rule_pages.update({r: {u for u, res in (page_scans or {}).items() if isinstance(res, dict) and "hdr" in res}
                       for r in HEADER_RULES})        # pages whose response headers were recorded
    if page_scans:                                     # security headers and HTTPS, per page (qc6.security_checks)
        from qc6 import security_checks
        for url, res in page_scans.items():
            st = ok_status.get(url)
            if not isinstance(res, dict) or "hdr" not in res or not st or not 200 <= st < 300:
                continue
            for rule, value in security_checks.page_findings(url, res["hdr"]):
                items.append(Item(rule, url, "coverage", db_tpl.get(page_tpl.get(url, -1)), "", {"value": value},
                                  {"component": component_of(rule), "detail": value}))
            bad = ruleset_header_checks.cookie_problems(url, res["hdr"])     # SEC-009: names and flags only
            if bad:
                value = f"{len(bad)} cookie(s) without the flags they need: {bad[0]}"
                items.append(Item("COOKIE_FLAGS_MISSING", url, "coverage", db_tpl.get(page_tpl.get(url, -1)), "",
                                  {"value": value}, {"component": component_of("COOKIE_FLAGS_MISSING"), "detail": value,
                                                     "cookies": bad[:10]}))
    rule_pages["HTTP_NOT_REDIRECTED"] = set()           # judged only when the request below gave an answer
    if spot is None:                                   # http:// of the home page moves to https://? (one request)
        try:
            from qc6 import security_checks
            got = await security_checks.http_redirect(site, settings.allow_private_targets)
            home = site.get("base_url") or f"https://{site['primary_host']}/"
            rule_pages["HTTP_NOT_REDIRECTED"] = {home}
            if got:
                items.append(Item(got[0], home, "coverage", None, site["primary_host"], {"value": got[1]},
                                  {"component": component_of(got[0]), "detail": got[1]}))
        except Exception:
            log.warning("http -> https check failed (the check goes on): %s", traceback.format_exc())
            checker_errors["http_redirect"] = "exception"
    if robots_raw:                                     # the site's own robots.txt (qc6.robots_check)
        try:
            got_items, assets_complete = await asyncio.to_thread(_robots_items, db_path, job, robots_raw)
            items.extend(got_items)
            if not assets_complete:
                rule_pages["ROBOTS_TXT_BLOCKS_ASSETS"] = set()
        except Exception:
            log.warning("robots.txt checks failed (the check goes on): %s", traceback.format_exc())
            rule_pages.update({r: set() for r in ROBOTS_RULES})
            checker_errors["robots_lint"] = "exception"
    try:                                               # QA / UAT / dev URLs on production pages (qc6.host_audit)
        from qc6 import host_audit
        for page, rule, host_, comp, _occ in await asyncio.to_thread(host_audit.findings, db_path, job,
                                                                      host_audit.policy_for(site)):
            items.append(Item(rule, page, "coverage", db_tpl.get(page_tpl.get(page, -1)), host_, {"value": host_},
                              {"component": comp, "host": host_}))
    except Exception:
        log.warning("environment URL audit failed (the check goes on): %s", traceback.format_exc())
        rule_pages.update({r: set() for r in ENV_RULES})
        checker_errors["env_audit"] = "exception"
    steps.done("pages_and_problems")
    graph = await _link_intelligence(pool, run_id, site, pages, page_tpl, db_tpl, text_fps or {}, items, spot=spot is not None,
                                     scanned=scanned,
                                     signals={u: r["sig"] for u, r in (page_scans or {}).items() if isinstance(r, dict) and r.get("sig")},
                                     sem={u: r["sem"] for u, r in (page_scans or {}).items() if isinstance(r, dict) and r.get("sem")},
                                     texts={u: r["text"] for u, r in (page_scans or {}).items() if isinstance(r, dict) and r.get("text")},
                                     els=_Elements(page_scans))
    steps.done("link_intelligence")
    relations = graph.pop("_relations", None)
    if relations is not None:                          # SEO-1c: the relationship record (own coverage.db only)
        try:
            await asyncio.to_thread(_store_seo_relations, run_id, db_path, job, relations)
        except Exception:
            log.warning("storing page relations failed (the check goes on): %s", traceback.format_exc())
    rule_pages.update(graph.pop("_unjudged", None) or {})
    fetched = graph.pop("_fetched", None)
    checker_errors.update(graph.pop("_errors", None) or {})
    if unscanned:                                      # compared with every page's text: some pages' text unknown
        rule_pages.update({r: set() for r in ("NEAR_DUPLICATE", "SEMANTIC_SIMILAR", "LOW_RELEVANCE")})
    items, overlaps = drop_overlaps(items)
    applied = await apply(pool, run_id, site["id"], items, template_names=names, spot=spot is not None,
                          checked=len(pages))   # Phase 3.4: crawl rules are evaluated on every page of the check
    steps.done("fixes")
    complete = int(stats.get("source_pages_pending") or 0) == 0     # processing finished (nothing pending) ...
    reach = spot
    cut = None
    if spot is None:
        # A fix is verified only from pages this check inspected: absence from the sitemap, the link inventory or the
        # spider's results is never proof (Phase 3.1). Inspected = the pages it has a record of (failed ones are held
        # by their outcome) plus the site files it read: robots.txt when it answered, the sitemaps it read.
        deepest = (await pool.fetchval("SELECT max(crawl_depth) FROM pages WHERE run_id = $1", run_id)
                   if (stats.get("spider") or {}).get("enabled") else None)
        cut = truncation(run_opts, stats, deepest)
        reach = await inspected_pages(pool, run_id, robots_raw, run_opts)
        reach |= await _sitemap_reach(pool, site["id"], sm_rec)
        reach |= {u for v in llms_judged.values() for u in v}          # llms.txt, when it answered
    outcomes = await page_outcomes(pool, run_id)      # failed pages verify nothing (Phase 3.1)
    for u, why in scan_failed.items():                 # the page answered, but its own checks didn't all run
        outcomes.setdefault(u, why)
    await asyncio.to_thread(_record_judged, run_id, db_path, pages=[r["url"] for r in pages], rule_pages=rule_pages,
                            outcomes=outcomes, whole=spot is None and not cut, spot=spot is not None, cut=cut,
                            images=images_on, fetched=fetched, checker_errors=checker_errors, applicable=applicable)
    moved = await close_coverage(pool, run_id, site["id"], reach=reach, outcomes=outcomes, complete=complete,
                                 whole=spot is None and not cut, rule_pages=rule_pages, items=items, fetched=fetched,
                                 products=products or {}, images=images_on, image_qc=img_qc)
    if cut:
        moved["coverage_partial"] = cut
    # a spot check doesn't speak for the whole site: no health score from it
    sc = await snapshot_score(pool, run_id, site["id"], len(pages)) if spot is None else {"score": None}
    steps.done("lifecycle_and_score")
    summary = {"pages": len(pages), "templates": len(db_tpl), "issues_v5": issues_read[0], "unmapped_v5_codes": unmapped, "v5_duplicates_dropped": overlaps, **applied, "lifecycle": moved,
               "page_weight": {k: weight[k] for k in ("measured", "assets", "seconds")} if weight else None,
               "link_graph": graph,
               "score": sc.get("score"), "trust_gate": pkg.get("final_qc_status"), "zip": pkg.get("zip_path"),
               "links": stats.get("url_relationships_persisted"), "images": stats.get("image_relationships_persisted"),
               "image_qc": img_qc["summary"] if img_qc else None}
    return summary


def answer_applicable(scans: Dict[str, Any], status: Dict[str, Any]) -> Dict[str, Any]:
    """For the SEO / GEO / AEO report: on how many 2xx HTML pages each qc6.answer_checks rule applied (the page had
    question headings, an article, form fields ...), out of the pages whose scan recorded it ("pages")."""
    counts = {r: 0 for r in answer_checks.APPLIES}
    n = 0
    for u, r in scans.items():
        st = status.get(u)
        if not isinstance(r, dict) or not isinstance(r.get("ans"), dict) or not st or not 200 <= st < 300:
            continue
        n += 1
        for rule in answer_checks.applicable(r["ans"]):
            counts[rule] += 1
    return {"pages": n, "rules": counts}


def _record_judged(run_id: int, db_path: str, *, pages, rule_pages: Dict[str, set], outcomes: Dict[str, str], whole: bool,
                   spot: bool, cut: Optional[str], images: bool, fetched: Optional[set],
                   checker_errors: Dict[str, str], applicable: Optional[Dict[str, Any]] = None) -> None:
    """SEO-1a: write what verification is about to use (the same rule -> judged pages sets, the pages without an
    answer, checker exceptions) into this check's own coverage.db, so the page view can show per-page states later.
    Record only: verification itself is untouched. Never written into another database (the V5 importer passes the
    V5 source database here), and a failure never stops the check: the record is dropped, the view says so."""
    from qc6 import facts, seo_status
    own = os.path.join(settings.data_dir, "runs", str(run_id), "coverage.db")
    if os.path.realpath(db_path) != os.path.realpath(own):
        return
    try:
        judged = {r: set(v) for r, v in rule_pages.items()}
        if fetched is None:                            # whether the link targets were fetched is unknown
            judged.update({r: set() for r in seo_status.FETCHED_TARGET_RULES})
        else:
            unsure = seo_status.pages_linking_unfetched(os.path.join(facts.facts_dir(run_id), "links.parquet"), fetched)
            for r in seo_status.FETCHED_TARGET_RULES:
                base = judged.get(r, set(pages))
                judged[r] = set() if unsure is None else set(base) - unsure
        seo_status.store_judged(db_path, pages=pages, rule_pages=judged, outcomes=outcomes, whole=whole, spot=spot,
                                cut=cut, images=images, checker_errors=checker_errors, applicable=applicable)
    except Exception:                                  # noqa: BLE001
        log.warning("SEO page-status record failed for run %s (the check goes on): %s", run_id, traceback.format_exc())
        try:
            seo_status.drop_judged(db_path)
        except Exception:                              # noqa: BLE001
            log.warning("could not remove the SEO page-status record for run %s", run_id, exc_info=True)


REDIRECT_HOPS_KEPT = 10


def _redirect_facts(r) -> Dict[str, Any]:
    """The first answer and the redirect chain of a page that redirected (at most 10 hops kept; redirect_hops is the
    full count). Pages that answered directly add nothing."""
    from qc6.indexability import _chain
    chain = _chain(r["redirect_chain"])
    hops = max(len(chain), int(r["redirect_count"] or 0))
    if not hops:
        return {}
    keep = [{"url": str(h.get("url", ""))[:500], "status": h.get("status")} if isinstance(h, dict) else h
            for h in chain[:REDIRECT_HOPS_KEPT]]
    return {"requested_status": r["initial_http_status"], "redirect_chain": keep, "redirect_hops": hops}


def _pages_sql(c: sqlite3.Connection) -> str:
    """One row per inventory page with the SEO row's facts and every signal the indexability evaluation reads. Columns
    an older working file doesn't have read as empty. (Before Phase 1 this query was gated on a column that never
    exists, so meta description and H1 never reached PostgreSQL.)"""
    def col(table: str, name: str, alias: str, default: str = "''") -> str:
        return f"{alias}.{name}" if _has_col(c, table, name) else f"{default} AS {name}"
    S, P = "on_page_source_pages", "on_page_seo_pages"
    return f"""SELECT s.source_page_url AS url, s.http_status, s.final_url, s.source_sitemap, s.page_title, s.page_type, s.business,
                      s.response_time_ms, s.redirect_count, s.crawl_state, s.initial_http_status, s.robots_status, s.error_type,
                      s.waf_status, s.content_type, {col(S, "crawl_depth", "s", "NULL")}, {col(S, "discovery_source", "s")},
                      {col(S, "discovered_from", "s")}, {col(S, "redirect_chain", "s")},
                      {col(P, "meta_description", "p")}, {col(P, "h1_text", "p")}, p.h1_count, p.title_length,
                      p.meta_description_length, p.word_count, p.internal_links, p.external_links, p.noindex,
                      '' AS canonical_url, p.schema_types, p.js_rendering_suspected,
                      {col(P, "meta_robots", "p")}, {col(P, "x_robots_tag", "p")}, {col(P, "canonical_href", "p")},
                      CASE WHEN p.source_page_url IS NULL THEN 0 ELSE 1 END AS seo_parsed
                 FROM {S} s LEFT JOIN {P} p ON p.job_id = s.job_id AND p.source_page_url = s.source_page_url
                WHERE s.job_id = ?
               ORDER BY s.rowid"""


def _compare_facts(r, wpages: Dict[str, Any]) -> Dict[str, Any]:
    """What two checks are compared on, beyond the columns above: the texts (shortened), speed and page weight."""
    out: Dict[str, Any] = {"meta_description": (r["meta_description"] or "")[:320], "h1_text": (r["h1_text"] or "")[:200],
                           "redirect_count": r["redirect_count"] or 0}
    if r["response_time_ms"]:
        out["response_ms"] = int(r["response_time_ms"])
    w = wpages.get(r["url"])
    if w and w.get("total"):
        out["page_bytes"], out["js_bytes"] = int(w["total"]), int(w.get("js") or 0)
        from qc6 import carbon
        co2 = carbon.page(int(w["total"]))
        if co2:
            out["co2_g"], out["co2_rating"] = co2
    return out


async def _link_intelligence(pool, run_id: int, site: Dict[str, Any], pages, page_tpl: Dict[str, int], db_tpl: Dict[int, int],
                             text_fps: Dict[str, int], items: List[Item], spot: bool = False,
                             signals: Optional[Dict[str, Any]] = None, sem: Optional[Dict[str, str]] = None,
                             texts: Optional[Dict[str, str]] = None, scanned: Optional[set] = None,
                             els: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Click depth, link strength and inlinks into each page's facts; deep / unreachable pages, canonical targets and
    near-duplicates become fixes like any other finding. Uses the links already exported to Parquet."""
    from qc6 import facts, linkgraph
    rows = [{"url": r["url"], "final_url": r["final_url"], "http_status": r["http_status"],
             "canonical_url": r["canonical_url"] or "", "noindex": bool(r["noindex"]),
             "in_sitemap": bool(r["source_sitemap"])} for r in pages]
    links = os.path.join(facts.facts_dir(run_id), "links.parquet")
    unjudged: Dict[str, set] = {}                      # rule -> pages it can be judged on (empty: none), Phase 3.1
    errors: Dict[str, str] = {}                        # checker -> it raised (SEO-1a record only)
    try:
        res = await asyncio.to_thread(linkgraph.analyse, rows, site["base_url"], links, text_fps)
    except Exception:                                  # never lose a finished check over the extra analysis
        log.warning("link analysis failed for run %s", run_id, exc_info=True)
        return {"error": "link analysis failed; see the worker log",
                "_unjudged": {r: set() for r in (*LINKGRAPH_RULES, *SEARCH_RULES, *INSPECTION_RULES,
                                                 *HREFLANG_TARGET_RULES, *SEMANTIC_RULES, *seo_relations_rules())},
                "_errors": {c: "exception" for c in ("link_graph", "search_console", "url_inspection",
                                                     "hreflang_targets", "semantic")}}
    relations = None
    try:                                               # SEO-1c: canonical relationships across pages (qc6.seo_relations)
        from qc6 import seo_relations
        smin = int(((site.get("settings") or {}).get("canonical_shared_min")) or seo_relations.SHARED_MIN)
        rel = await asyncio.to_thread(seo_relations.analyse, rows, els or {}, text_fps, page_tpl, spot, max(2, smin))
        unjudged.update(rel["judged"])
        for url, rule, subject, fields, ev in rel["problems"]:
            items.append(Item(rule, url, "coverage", db_tpl.get(page_tpl.get(url, -1)), subject, fields, ev))
        relations = rel["relations"]
        res["relations"] = rel["counts"]
    except Exception:                                  # noqa: BLE001
        log.warning("page relations failed for run %s", run_id, exc_info=True)
        unjudged.update({r: set() for r in seo_relations_rules()})
        errors["seo_relations"] = "exception"
    m = res["metrics"]
    unjudged.update(res.get("judged") or {})          # canonical targets, depth / reach: only what was decided
    if spot:                                           # a few pages are not the site's link graph
        unjudged.update({"DEEP_PAGE": set(), "NOT_REACHABLE_FROM_HOME": set()})
        for v in m.values():
            v["depth"] = v["inlinks"] = v["authority"] = None
        res["problems"] = [p for p in res["problems"] if p[1] not in ("DEEP_PAGE", "NOT_REACHABLE_FROM_HOME")]
    urls = list(m)
    await pool.execute("""UPDATE pages p SET facts = p.facts || jsonb_strip_nulls(jsonb_build_object(
                              'depth', x.depth, 'inlinks', x.inlinks, 'authority', x.authority, 'canonical_url', x.canonical))
                          FROM unnest($2::text[], $3::int[], $4::int[], $5::float8[], $6::text[]) AS x(url, depth, inlinks, authority, canonical)
                          WHERE p.run_id = $1 AND p.url = x.url""",
                       run_id, urls, [m[u]["depth"] for u in urls], [m[u]["inlinks"] for u in urls], [m[u]["authority"] for u in urls],
                       [m[u]["canonical_url"] for u in urls])
    for url, rule, subject, fields in res["problems"]:
        items.append(Item(rule, url, "coverage", db_tpl.get(page_tpl.get(url, -1)), subject, fields,
                          {"metrics": m.get(url, {}), **({"target": subject} if subject else {})}))
    if spot:                                           # not run on a spot check
        unjudged.update({r: set() for r in (*SEARCH_RULES, *INSPECTION_RULES)})
    if not spot:                                       # Search Console and URL Inspection against the crawl (qc6.tech_checks)
        try:
            from qc6 import tech_checks
            res["search_sync"] = await tech_checks.fresh_sync(pool, site)
            imp, days, ins = await tech_checks.search_inputs(pool, site["id"], {r["url"] for r in rows})
            sp = tech_checks.search_problems(rows, imp, days, ins)
            if days <= 0 and not imp:                  # no fresh Search Console data: these say nothing
                unjudged.update({r: set() for r in SEARCH_RULES})
            unjudged.update({r: {u for u in (r_["url"] for r_ in rows) if u in ins or tech_checks.key(u) in ins}
                             for r in INSPECTION_RULES})       # only pages with a URL Inspection result
            for url, rule, subject, fields in sp:
                items.append(Item(rule, url, "coverage", db_tpl.get(page_tpl.get(url, -1)), subject, fields,
                                  {"impressions": fields.get("impressions")} if fields.get("impressions") else {}))
            res["search_problems"] = len(sp)
        except Exception:                              # noqa: BLE001
            log.warning("search checks failed for run %s", run_id, exc_info=True)
            unjudged.update({r: set() for r in (*SEARCH_RULES, *INSPECTION_RULES)})
            errors.update({"search_console": "exception", "url_inspection": "exception"})
    if signals:                                        # hreflang targets across pages (qc6.site_checks)
        try:
            targets = [h for s in signals.values() for _, h in s.get("hreflang", [])]
            st = await asyncio.to_thread(linkgraph.link_status_map, links, targets) if targets else {}
            sres = await asyncio.to_thread(site_checks.analyse, rows, signals, st)
            for url, rule, subject, fields in sres["problems"]:
                ex = fields.pop("examples", None)
                items.append(Item(rule, url, "coverage", db_tpl.get(page_tpl.get(url, -1)), subject, fields,
                                  {"target": subject, **({"examples": ex} if ex else {})}))
            res["hreflang_pages"] = sres["hreflang_pages"]
            plain = set(scanned or ()) - set(signals)  # scanned pages without hreflang: nothing to point at
            unjudged.update({r: (sres.get("judged") or {}).get(r, set()) | plain for r in HREFLANG_TARGET_RULES})
        except Exception:                              # noqa: BLE001
            log.warning("site checks failed for run %s", run_id, exc_info=True)
            unjudged.update({r: set() for r in HREFLANG_TARGET_RULES})
            errors["hreflang_targets"] = "exception"
    if sem:                                            # topics and semantically similar pages (qc6.semantic)
        try:
            ok = {r["url"] for r in rows if r["http_status"] and 200 <= r["http_status"] < 300}
            terms = {u: t for u, t in sem.items() if u in ok}
            vectors, sim_at = None, semantic.SIMILAR_AT
            res["semantic_method"] = "words"
            if texts and semantic.embed_config():
                keep = [u for u in terms if u in texts]
                try:
                    X = await semantic.embed([texts[u] for u in keep])
                    vectors = {u: X[i] for i, u in enumerate(keep)}
                    sim_at = float(os.environ.get("QC6_EMBED_SIMILAR_AT", "0.95"))
                    res["semantic_method"] = "embeddings"
                except Exception as e:                     # noqa: BLE001  fall back to the word vectors
                    log.warning("embeddings failed for run %s: %s", run_id, e)
                    res["semantic_method"] = f"words (embeddings failed: {str(e)[:120]})"
                    unjudged.update({r: set() for r in SEMANTIC_RULES})   # another method: not comparable
            sres = await asyncio.to_thread(semantic.analyse, terms, text_fps, linkgraph.NEAR_DUP_BITS, vectors, sim_at)
            pt = sres["page_topic"]
            if pt:
                tu = list(pt)
                await pool.execute("""UPDATE pages p SET facts = p.facts || jsonb_build_object('topic', x.topic)
                                      FROM unnest($2::text[], $3::text[]) AS x(url, topic) WHERE p.run_id = $1 AND p.url = x.url""",
                                   run_id, tu, [pt[u] for u in tu])
            for url, (other, score) in sres["similar"].items():
                items.append(Item("SEMANTIC_SIMILAR", url, "coverage", db_tpl.get(page_tpl.get(url, -1)), other,
                                  {"value": f"{int(score * 100)} % alike: {other}"}, {"target": other, "similarity": score,
                                                                                    "topic": pt.get(url)}))
            for url, score in sres["low_relevance"].items():
                items.append(Item("LOW_RELEVANCE", url, "coverage", db_tpl.get(page_tpl.get(url, -1)), "",
                                  {"value": f"{int(max(score, 0) * 100)} % like the rest of the site"},
                                  {"similarity": score, "topic": pt.get(url)}))
            res["low_relevance"] = len(sres["low_relevance"])
            res["topics"] = sres["topics"][:40]
            res["semantic_similar"] = len(sres["similar"])
        except Exception:                              # noqa: BLE001
            log.warning("topic analysis failed for run %s", run_id, exc_info=True)
            unjudged.update({r: set() for r in SEMANTIC_RULES})
            errors["semantic"] = "exception"
    else:                                              # no page gave topic words: the topic analysis didn't run
        unjudged.update({r: set() for r in SEMANTIC_RULES})
    if not signals:                                    # no page has hreflang: decided wherever a page was scanned
        unjudged.update({r: set(scanned or ()) for r in HREFLANG_TARGET_RULES})
    return {k: res[k] for k in ("home_found", "edges", "near_duplicate_groups", "hreflang_pages", "topics", "semantic_similar",
                                "low_relevance", "semantic_method", "search_problems", "search_sync", "relations")
            if k in res} \
        | {"problems": len(res["problems"]), "_unjudged": unjudged, "_errors": errors, "_relations": relations,
           "_fetched": {r["url"] for r in rows if r["http_status"] is not None}}


def _has_col(c: sqlite3.Connection, table: str, col: str) -> bool:
    return any(r[1] == col for r in c.execute(f"PRAGMA table_info({table})"))
