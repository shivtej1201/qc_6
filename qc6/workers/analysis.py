"""Findings -> fixes -> lifecycle -> score. Shared by every worker (blueprint §5 step 7-8, §10.4)."""
from __future__ import annotations

import json
import os
import urllib.parse
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

from qc6.domain import fixes as fx
from qc6.domain import rules as R
from qc6.domain import score as S
from qc6.domain.score_scope import scored
from qc6 import remap


@dataclass
class Item:
    rule: str
    page_url: str
    source: str                         # coverage | visit | journey | integration
    template_id: Optional[int] = None
    subject: str = ""                   # part of the fix key (broken target, a11y rule id …)
    fields: Dict[str, Any] = field(default_factory=dict)    # rendering values (value, subject text …)
    evidence: Dict[str, Any] = field(default_factory=dict)
    legacy: Optional[Any] = None        # qc6.remap.Legacy: the generic fix this finding had before Phase 2


async def notify(conn, run_id: int, event: str, **data) -> None:
    payload = json.dumps({"run": run_id, "event": event, **data}, default=str)[:7900]
    await conn.execute("SELECT pg_notify('qc6', $1)", payload)


MAX_PAGES_PER_FIX = int(os.environ.get("QC6_MAX_PAGES_PER_FIX", "20000"))   # example pages stored per fix per check
# B8: which pages a capped fix stores. "pages" (default): MAX_PAGES_PER_FIX distinct pages chosen by address, the same
# whatever order the pages were crawled in, duplicates never counted. "legacy": the first MAX_PAGES_PER_FIX rows in crawl
# order (before B8), for one release as a rollback.
FINDINGS_CAP_MODE = os.environ.get("QC6_FINDINGS_CAP_MODE", "pages").strip().lower()


def _evidence_key(r: "Item") -> Tuple[str, str]:
    return json.dumps(r.evidence, sort_keys=True, default=str), r.source or ""


def stored_rows(rows: List["Item"]) -> List["Item"]:
    """The findings one fix stores for this check (B8).

    One row per (page, subject): where a page gave the same subject more than once, the row kept is chosen by its
    evidence and source (the smallest), not by which came first. A fix found on more than MAX_PAGES_PER_FIX pages keeps
    the rows of the first MAX_PAGES_PER_FIX page addresses in sorted order. So the stored set depends only on what was
    found, never on crawl order, and duplicates no longer use up the cap. The rows stay in the order they were found
    (row ids, and so "first finding" picks, follow it as before). Counts (pages_affected, fix_counts) are not affected:
    they are worked out from every page before this."""
    if FINDINGS_CAP_MODE == "legacy":
        return rows[:MAX_PAGES_PER_FIX]
    pages = {r.page_url for r in rows}
    keep = pages if len(pages) <= MAX_PAGES_PER_FIX else set(sorted(pages)[:MAX_PAGES_PER_FIX])
    best: Dict[Tuple[str, str], Tuple[Tuple[str, str], "Item"]] = {}      # insertion order = first appearance
    for r in rows:
        if r.page_url not in keep:
            continue
        k, ek = (r.page_url, r.subject), _evidence_key(r)
        if k not in best or ek < best[k][0]:
            best[k] = (ek, r)                              # an update keeps its first-appearance position
    return [r for _, r in best.values()]


# Which pages of a check may verify their fixes (Phase 3.1). A fix that a check didn't find is only "verified" when
# that check got a conclusive answer from the pages the fix was last found on. Ending the crawl isn't enough: a page
# that timed out, answered 5xx / 429 / 401 / 403, was blocked by robots.txt or a block page, or wasn't parsed says
# nothing about whether the problem is gone. 404 and 410 are conclusive: the page was removed, and its problems with it.
# A redirect counts by where it ended (pages.http_status is the final status): resolved to 2xx = inspected; to 404/410
# = removed; a loop or too many hops (still 3xx) = inconclusive.
REMOVED = "removed"
VERIFIABLE_STATES = ("open", "in_progress", "fixed_pending_check")   # what fx.after_run verifies when unseen
REMOVED_STATUSES = (404, 410)


def page_outcome(http_status: Optional[int], crawlability: Optional[str] = "crawled",
                 indexability_reason: Optional[str] = "") -> Optional[str]:
    """None: inspected (may verify its fixes). REMOVED: 404 / 410 (verifies them as a page removal). Anything else:
    the reason the check has no conclusive answer from this page (verifies nothing)."""
    if crawlability != "crawled":
        return {"robots_blocked": "robots_blocked", "fetch_failed": "fetch_failed",
                "pending": "not_fetched"}.get(crawlability or "", "unknown")
    if http_status is None:
        return "unknown"
    if http_status in REMOVED_STATUSES:
        return REMOVED
    if 200 <= http_status <= 299:
        return "not_parsed" if (indexability_reason or "") == "UNKNOWN" else None
    if 300 <= http_status <= 399:
        return "redirect_unresolved"
    if http_status == 429:
        return "rate_limited"
    if http_status in (401, 403):
        return "access_denied"
    return f"http_{http_status // 100}xx"


async def page_outcomes(pool, run_id: int) -> Dict[str, str]:
    """URL -> outcome for this check's pages that are NOT a plain inspection (removed or inconclusive). Only those rows
    are read, so a healthy 300K-page check costs one indexed scan returning nothing."""
    rows = await pool.fetch("""SELECT url, http_status, crawlability, indexability_reason FROM pages WHERE run_id = $1
                               AND NOT coalesce(crawlability = 'crawled' AND http_status BETWEEN 200 AND 299
                                                AND coalesce(indexability_reason, '') <> 'UNKNOWN', false)""", run_id)
    return {r["url"]: page_outcome(r["http_status"], r["crawlability"], r["indexability_reason"]) or "unknown" for r in rows}


def truncation(options: Optional[Dict[str, Any]], stats: Optional[Dict[str, Any]] = None,
               deepest: Optional[int] = None) -> Optional[str]:
    """Why a whole-site check did NOT reach every page it knew of, or None. Processing can finish (nothing pending)
    while coverage is partial:
      * the page limit cut the sitemap / URL list / spider seeds, or the URL list itself was cut when it was made
        (options['_truncated'], set at discovery or by start_crawl; stored with the run, so it survives a resume);
      * the spider stopped admitting links at max_pages (links refused for the limit, or the inventory full: the
        inventory count is re-read on resume);
      * the spider's depth limit bit (links refused for depth, pages at the limit not followed, or, surviving a
        resume, a page of this run at crawl depth >= max_depth: `deepest`).
    Reaching a limit exactly counts as cut (conservative: whatever lay beyond it was never looked at)."""
    why = (options or {}).get("_truncated")
    if why:
        return str(why)
    sp = (stats or {}).get("spider") or {}
    if not sp.get("enabled"):
        return None
    if (sp.get("rejected") or {}).get("limit") or int(sp.get("inventory_rows") or 0) >= int(sp.get("max_pages") or 0) > 0:
        return "spider_max_pages"
    depth = sp.get("max_depth")
    if ((sp.get("rejected") or {}).get("depth") or (sp.get("pages_not_followed") or {}).get("page_at_max_depth")
            or (depth is not None and deepest is not None and deepest >= int(depth))):
        return "spider_max_depth"
    return None


async def covered_pages(pool, run_id: int) -> set:
    """The URLs a check actually has a record of (any outcome): what a partial check may speak for."""
    return {r["url"] for r in await pool.fetch("SELECT url FROM pages WHERE run_id = $1", run_id)}


def visit_outcomes(results: Iterable[Any]) -> Dict[str, str]:
    """The same for real-browser visits: a page is inspected only if every visit of it in this check loaded (status
    'ok' with a 2xx answer); removed only if every visit got 404 / 410. A browser that ran without an HTTP answer
    for the page (no response object) inspected nothing."""
    per: Dict[str, List[Optional[str]]] = defaultdict(list)
    for v in results:
        if v.status != "ok":
            per[v.url].append(f"visit_{v.status or 'unknown'}")         # failed | challenged | skipped
        elif v.http_status is None:
            per[v.url].append("visit_no_response")
        else:
            per[v.url].append(page_outcome(v.http_status))
    out: Dict[str, str] = {}
    for url, oc in per.items():
        bad = [o for o in oc if o not in (None, REMOVED)]
        if bad:
            out[url] = bad[0]
        elif all(o == REMOVED for o in oc):
            out[url] = REMOVED
    return out


BOILERPLATE = {"Header", "Footer", "Navigation", "Modal / popup", "Header/Footer"}


def _group_of(rows, scope: str, template_names: Dict[int, str]) -> tuple:
    """(component, template label) of a fix for Template x Component x Issue tickets: the component most of its
    findings are in; the template of its pages, or 'Site-wide' when a header / footer / navigation link (or any
    problem) spans several templates."""
    from collections import Counter
    from qc6.components import component as comp_of
    comps = Counter()
    tpls = Counter()
    for r in rows:
        ev = r.evidence if isinstance(r.evidence, dict) else {}
        comps[ev.get("component") or comp_of(r.rule, subject=r.subject)] += 1
        tpls[r.template_id] += 1
    comp = comps.most_common(1)[0][0] if comps else ""
    if scope == "template" or len(tpls) <= 1:
        tid = next(iter(tpls)) if tpls else None
        label = template_names.get(tid, "") if tid is not None else ""
        return comp, label or "Unclassified pages"
    if comp in BOILERPLATE:
        return comp, "Site-wide"
    top, n = tpls.most_common(1)[0]
    if n * 2 > sum(tpls.values()) and top is not None:
        return comp, template_names.get(top, "") or "Unclassified pages"
    return comp, f"Several templates ({len(tpls)})"


async def record_counts(conn, run_id: int, ids: Dict[str, int], counts: Dict[str, list]) -> None:
    """Phase 3.4: upsert this check's count evidence for these fixes (key -> fix id; key -> [checked, found, counted,
    method, template id, template name, template pages, title, texts]). examples_stored is read back from findings
    (capped rows). title (migration 033) and texts (035) are the fix's wording in this check; None where the caller
    has none."""
    if not counts:
        return
    fids = [ids[k] for k in counts]
    stored = {r["fix_id"]: r["n"] for r in await conn.fetch(
        "SELECT fix_id, count(DISTINCT page_url) AS n FROM findings WHERE run_id = $1 AND fix_id = ANY($2::bigint[]) "
        "GROUP BY fix_id", run_id, fids)}
    rows = {ids[k]: (ids[k], k, *c[:7], stored.get(ids[k], 0), c[7] if len(c) > 7 else None,   # one row per fix
                     json.dumps(c[8]) if len(c) > 8 and c[8] is not None else None)
            for k, c in counts.items()}
    cols = list(zip(*rows.values()))
    await conn.execute(                              # one statement for every fix of this call (not one per row)
        """INSERT INTO fix_counts (run_id, fix_id, fix_key, pages_checked, pages_found, pages_counted, count_method,
                                   projection_template_id, projection_template_name, projection_template_pages,
                                   examples_stored, title, texts)
           SELECT $1, x.a, x.b, x.c, x.d, x.e, x.f, x.g, x.h, x.i, x.j, x.k, x.l::jsonb
           FROM unnest($2::bigint[], $3::text[], $4::int[], $5::int[], $6::int[], $7::text[], $8::bigint[], $9::text[],
                       $10::int[], $11::int[], $12::text[], $13::text[]) AS x(a, b, c, d, e, f, g, h, i, j, k, l)
           ON CONFLICT (run_id, fix_id) DO UPDATE SET fix_key = EXCLUDED.fix_key, pages_checked = EXCLUDED.pages_checked,
             pages_found = EXCLUDED.pages_found, pages_counted = EXCLUDED.pages_counted,
             count_method = EXCLUDED.count_method, projection_template_id = EXCLUDED.projection_template_id,
             projection_template_name = EXCLUDED.projection_template_name,
             projection_template_pages = EXCLUDED.projection_template_pages,
             examples_stored = EXCLUDED.examples_stored, title = EXCLUDED.title, texts = EXCLUDED.texts,
             recorded_at = now()""",
        run_id, *[list(c) for c in cols])


async def apply(pool, run_id: int, site_id: int, items: Iterable[Item],
                template_pages: Optional[Dict[int, int]] = None, template_names: Optional[Dict[int, str]] = None,
                project_templates: bool = False, spot: bool = False, checked: Optional[int] = None,
                checked_by_template: Optional[Dict[Optional[int], int]] = None) -> Dict[str, int]:
    """spot=True (a check of a few chosen URLs): findings are recorded, but existing fixes keep their site-wide
    title, page count and last-seen check; only genuinely new problems create a fix."""
    """Upsert fixes for these findings. With project_templates=True (sampled visits), a template-scoped fix that was
    seen on at least half of a template's sampled visits counts every page of that template as affected.

    Phase 3.4: every fix also gets its count evidence for this check in fix_counts, in the same transaction (one
    statement per call): pages checked (`checked` for every fix, or `checked_by_template` summed over the templates
    of the fix's pages; NULL when neither is given), pages found (before any projection), pages counted (exactly the
    pages_affected value written here; the score input is unchanged) and how it was counted."""
    template_pages = template_pages or {}
    template_names = template_names or {}
    if spot:                                     # on a few pages, "nothing links here" or "duplicate of" means nothing
        items = [it for it in items if not cross_page(it.rule, it.subject)]
    groups: Dict[str, Dict[str, Any]] = {}
    for it in items:
        rule = R.RULES[it.rule]
        path = urllib.parse.urlsplit(it.page_url).path or "/"
        key = fx.fix_key(it.rule, rule.scope, it.template_id, it.subject, path)
        g = groups.setdefault(key, {"item": it, "rule": rule, "pages": set(), "rows": []})
        g["pages"].add(it.page_url)
        g["rows"].append(it)
    new = updated = 0
    ids: Dict[str, int] = {}
    counts: Dict[str, list] = {}
    async with pool.acquire() as conn:
        async with conn.transaction():
            await remap.lock_site(conn, site_id)          # one apply() per site at a time (remaps, collisions)
            plan = await remap.plan_and_rename(conn, site_id, run_id, groups)
            for key, g in groups.items():
                it: Item = g["item"]
                rule = R.RULES[it.rule]
                n = max(len(g["pages"]), int(it.fields.get("pages_total") or 0))   # a sampled finding knows its full count
                found = n                                        # observed in this check (link targets: true count)
                if project_templates and rule.scope == "template" and it.template_id in template_pages:
                    n = max(n, template_pages[it.template_id])   # caller passes only findings seen on >= half the sample
                tname = template_names.get(it.template_id, "") if it.template_id is not None else ""
                if checked_by_template is not None:
                    chk: Optional[int] = sum(checked_by_template.get(t, 0) for t in {r.template_id for r in g["rows"]})
                else:
                    chk = checked
                proj = n > found                                 # only a projection can raise the count above found
                counts[key] = [chk, found, n, "projected" if proj else "measured",
                               it.template_id if proj else None, (tname or "Unclassified pages") if proj else None,
                               n if proj else None]
                comp, ttpl = _group_of(g["rows"], rule.scope, template_names)
                texts = R.render(it.rule, n_pages=n, template=tname or "matching", example=it.page_url,
                                 **{"subject": it.subject, **it.fields})
                counts[key] += [texts["title"], texts]         # this check's wording (fix_counts.title 033, texts 035)
                row = await conn.fetchrow(
                    """INSERT INTO fixes (site_id, fix_key, rule, severity, dimension, scope, template_id, subject, title,
                                          pages_affected, first_seen_run, last_seen_run, source, texts, example_url,
                                          component, ticket_template)
                       VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$11,$12,$13,$14,$15,$16)
                       ON CONFLICT (site_id, fix_key) DO UPDATE SET """ + ("""updated_at = fixes.updated_at,
                         component = CASE WHEN fixes.component = '' THEN EXCLUDED.component ELSE fixes.component END,
                         ticket_template = CASE WHEN fixes.ticket_template = '' THEN EXCLUDED.ticket_template ELSE fixes.ticket_template END"""
                                                                             if spot else """
                         title = EXCLUDED.title, pages_affected = EXCLUDED.pages_affected, last_seen_run = EXCLUDED.last_seen_run,
                         texts = EXCLUDED.texts, example_url = EXCLUDED.example_url, component = EXCLUDED.component,
                         ticket_template = EXCLUDED.ticket_template, updated_at = now()""") + """
                       RETURNING id, (xmax = 0) AS inserted""",
                    site_id, key, it.rule, rule.severity, rule.dimension, rule.scope, it.template_id, it.subject,
                    texts["title"], n, run_id, it.source, texts, it.page_url, comp, ttpl)
                ids[key] = row["id"]
                if row["inserted"]:
                    new += 1
                    await conn.execute("INSERT INTO fix_events (fix_id, kind, run_id, detail) VALUES ($1,'found',$2,$3)",
                                       row["id"], run_id, {"pages": n})
                else:
                    updated += 1
                if not FINDINGS_COPY:
                    await conn.executemany(
                        "INSERT INTO findings (run_id, fix_id, page_url, subject, evidence, source) VALUES ($1,$2,$3,$4,$5,$6) "
                        "ON CONFLICT DO NOTHING",
                        [(run_id, row["id"], r.page_url, r.subject, r.evidence, r.source) for r in stored_rows(g["rows"])])
            if FINDINGS_COPY:
                await insert_findings(conn, run_id, ((ids[key], r) for key, g in groups.items()
                                                     for r in stored_rows(g["rows"])))
            await record_counts(conn, run_id, ids, counts)
            remapped = await remap.finish(conn, site_id, run_id, plan, ids)
    return {"fixes_new": new, "fixes_updated": updated, "findings": sum(len(g["rows"]) for g in groups.values()),
            **({f"fixes_{k}": v for k, v in remapped.items()} if remapped else {})}


# PERF-1E: a check's findings go in with COPY (into a temporary table dropped at commit) and one INSERT ... SELECT in
# the same transaction, instead of one INSERT per row: the same rows, in the same order (so the same row first when two
# collide), the same ON CONFLICT DO NOTHING, all or nothing with the rest of apply(). QC6_FINDINGS_COPY=0: row by row.
FINDINGS_COPY = os.environ.get("QC6_FINDINGS_COPY", "1").strip() != "0"
FINDINGS_BATCH = 50_000                       # rows per COPY round: bounded memory however large the check


async def insert_findings(conn, run_id: int, rows) -> int:
    """rows: (fix_id, Item) in the order they used to be inserted. Must run inside apply()'s transaction."""
    await conn.execute("""CREATE TEMP TABLE IF NOT EXISTS qc6_findings_load (seq BIGINT, fix_id BIGINT, page_url TEXT,
                          subject TEXT, evidence TEXT, source TEXT) ON COMMIT DROP""")
    seq, batch = 0, []

    async def flush():
        if batch:
            await conn.copy_records_to_table("qc6_findings_load", records=batch,
                                             columns=["seq", "fix_id", "page_url", "subject", "evidence", "source"])
            batch.clear()
    for fix_id, r in rows:
        # evidence as the JSON text the jsonb codec would send (qc6.db.pool: json.dumps); the server parses it the same
        batch.append((seq, fix_id, r.page_url, r.subject, json.dumps(r.evidence), r.source))
        seq += 1
        if len(batch) >= FINDINGS_BATCH:
            await flush()
    await flush()
    if seq:
        await conn.execute("""INSERT INTO findings (run_id, fix_id, page_url, subject, evidence, source)
                              SELECT $1, fix_id, page_url, subject, evidence::jsonb, source FROM qc6_findings_load
                               ORDER BY seq ON CONFLICT DO NOTHING""", run_id)
        await conn.execute("TRUNCATE qc6_findings_load")      # a second apply() in the same transaction starts empty
    return seq


# Problems that depend on other pages (links into a page, duplicates, the sitemap): a spot check can't judge them, so it
# never confirms them fixed. Only a check of the whole site can.
CROSS_PAGE_RULES = {"NEAR_DUPLICATE", "DEEP_PAGE", "NOT_REACHABLE_FROM_HOME", "TITLE_DUPLICATE", "CANONICAL_CHAIN",
                    "NOINDEX_IN_SITEMAP", "CANONICAL_ELSEWHERE", "PRODUCT_DATA_MISSING",
                    "DESCRIPTION_DUPLICATE", "H1_DUPLICATE", "HTTP_NOT_REDIRECTED",
                    # Phase 2 rules for the V5 cross-page / sitemap checks (their generic form is in CROSS_PAGE_SUBJECTS)
                    "ORPHAN_PAGE", "NOT_IN_SITEMAP", "CONTENT_DUPLICATE", "SITEMAP_SLASH_DUPLICATE", "HREFLANG_NO_RETURN_LINK",
                    "SITEMAP_URL_REDIRECTS", "SITEMAP_URL_PARAMETERS", "SITEMAP_LASTMOD_INVALID", "SITEMAP_LASTMOD_FUTURE",
                    "SITEMAP_LASTMOD_MISSING", "SITEMAP_UNAVAILABLE", "SITEMAP_TOO_LARGE", "SITEMAP_DUPLICATE_URLS",
                    "SITEMAP_FORMAT_INVALID",
                    "CANONICAL_LOOP", "CANONICAL_SHARED",     # SEO-1c (qc6.seo_relations)
                    "OG_IMAGE_SHARED",                        # Website Intelligence (qc6.seo_checks.og_shared)
                    "CONTACT_DETAILS_INCONSISTENT", "BRAND_DETAILS_INCONSISTENT", "ENTITY_ID_UNSTABLE",  # ruleset_cross_checks
                    "SITEMAP_IMAGE_ENTRY_INVALID", "SITEMAP_VIDEO_ENTRY_INVALID", "SITEMAP_NEWS_ENTRY_INVALID",
                    "SITEMAP_HREFLANG_INVALID", "IMAGE_SITEMAP_MISSING",      # ruleset_sitemap_checks
                    "LLMS_TXT_LINK_BROKEN", "LLMS_TXT_INVALID"}               # ruleset_llms_checks
CROSS_PAGE_SUBJECTS = {"ORPHAN_PAGE", "NOT_IN_SITEMAP", "DUPLICATE_TITLE", "DUPLICATE_META_DESCRIPTION", "DUPLICATE_H1",
                       "DUPLICATE_CONTENT", "TRAILING_SLASH_DUPLICATE", "NOINDEX_IN_SITEMAP", "SITEMAP_URL_NOT_CANONICAL"}


def cross_page(rule: str, subject: str) -> bool:
    return rule in CROSS_PAGE_RULES or (subject or "") in CROSS_PAGE_SUBJECTS or (subject or "").startswith("SITEMAP_")


# Problems recorded on one page whose verdict depends on another address or the rest of the site (a canonical /
# hreflang / link target's status, how alike the other pages are, which files the crawled pages load). Their findings
# are still recorded by spot checks (apply() is unchanged), but like cross-page rules they are verified only by a
# whole-site check that wasn't cut and had a conclusive answer from every page (Phase 3.1 scope audit).
SITE_DEPENDENT_RULES = {"CANONICAL_TO_BROKEN", "CANONICAL_TO_NOINDEX", "CANONICAL_TO_REDIRECT",
                        "HREFLANG_TO_BROKEN", "HREFLANG_TO_REDIRECT", "HREFLANG_TO_NOINDEX", "HREFLANG_TO_NON_CANONICAL",
                        "LINK_TO_NOINDEX", "LINK_TO_NON_CANONICAL", "SEMANTIC_SIMILAR", "LOW_RELEVANCE",
                        "ROBOTS_TXT_BLOCKS_ASSETS", "CANONICAL_TARGET_MISMATCH",
                        "MOBILE_ALTERNATE_NOT_RECIPROCAL", "MOBILE_PAIR_MISMATCH", "HREFLANG_LANG_MISMATCH",
                        # about the host, not the page: only a whole-site check in which every page answered says
                        # the challenge is gone (acceptance audit)
                        "ACCESS_CHALLENGED",
                        # a picture repeated across a template's pages: judged against every page of the site
                        "IMG_REPEATED_PLACEHOLDER"}


def judged_site_wide(rule: str, subject: str) -> bool:
    return cross_page(rule, subject) or rule in SITE_DEPENDENT_RULES


async def not_inspected(pool, site_id: int, sources: List[str], rule_pages: Dict[str, set],
                        handled: Iterable[str] = ()) -> set:
    """Open fixes of these rules that this check could not judge: some page the fix was last found on is not among the
    pages where the rule's checker actually ran (rule -> those pages; an empty set: the checker didn't run at all).
    handled: pages whose own outcome decides instead (removed -> verified as removed; failed, blocked or with
    incomplete checks -> held), so a checker that naturally skips them doesn't hide that outcome."""
    if not rule_pages:
        return set()
    rows = await pool.fetch("""SELECT f.id, f.rule, array_agg(fd.page_url) AS pages FROM fixes f
                               JOIN findings fd ON fd.fix_id = f.id AND fd.run_id = f.last_seen_run
                               WHERE f.site_id = $1 AND f.source = ANY($2::text[]) AND f.rule = ANY($3::text[])
                                 AND f.status = ANY($4::text[]) GROUP BY f.id, f.rule""",
                            site_id, sources, list(rule_pages), list(VERIFIABLE_STATES))
    handled = set(handled)
    return {r["id"] for r in rows if not judged_on_all(r["pages"], rule_pages[r["rule"]], handled)}


def judged_on_all(pages: Iterable[str], judged: set, handled: set) -> bool:
    """Every page is in judged or in handled: set(pages) <= (judged | handled), without building that union for each
    fix (PERF-1F: one union of every page per fix made this step quadratic, 279 s at 100,000 pages)."""
    return all(p in judged or p in handled for p in pages)


async def spot_pages(pool, run_id: int) -> Optional[set]:
    """The URLs of a spot check (single URL or uploaded list), or None for a check of the whole site."""
    o = await pool.fetchval("SELECT options FROM runs WHERE id = $1", run_id) or {}
    if not o.get("spot"):
        return None
    from qc6 import run_seeds
    return set(run_seeds.load(run_id, o) or o.get("urls") or [])


async def close_run(pool, run_id: int, site_id: int, sources: List[str], complete: bool = True,
                    pages: Optional[set] = None, rules: Optional[List[str]] = None,
                    outcomes: Optional[Dict[str, str]] = None, subjects: Optional[set] = None,
                    judge_cross_page: bool = False, templates: Optional[set] = None,
                    hold: Optional[Dict[int, Dict[str, Any]]] = None, keep: Optional[set] = None,
                    cross_page_hold: Optional[Dict[str, Any]] = None) -> Dict[str, int]:
    """Lifecycle for fixes of the given sources after a run. Only a complete run can verify a fix, and only from pages
    it inspected: absence from the sitemap, the link inventory, a URL list or the spider's results is never proof.
    pages: the URLs this check inspected (spot check: its URLs; whole-site check: the pages it has a record of, plus
    the site files it read). A fix it didn't see is verified only if every page the fix was last found on is among
    them. Cross-page rules (duplicates, orphans, sitemap membership ...) need the whole site: they are judged only
    when judge_cross_page (a whole-site check the limits didn't cut), otherwise they stay as they are.
    templates: (visits) the templates this check inspected conclusively; a template fix it didn't see is verified only
    if its template is among them (None in the set: a fix with no template may be judged).
    hold: fix id -> detail for fixes whose evidence in this check was incomplete (one 'unverified' event, kept).
    keep: fix ids this check did not inspect (their checker didn't run or failed, see not_inspected): unchanged, no event.
    cross_page_hold: detail for cross-page / site-dependent fixes of an uncut whole-site check in which some page gave
    no conclusive answer: they are held ('unverified') instead of judged.
    outcomes: page_outcomes / visit_outcomes of this check (URL -> REMOVED or why it was inconclusive). A fix it didn't
    see stays as it is when any page it was last found on was inconclusive (one 'unverified' event per fix and check);
    a fix whose last pages were all removed (404 / 410) is verified with basis 'page_removed'. Full and spot checks
    alike.
    subjects: when given, a fix it didn't see is verified only if its subject is in the set (journeys: only the
    journeys that ran and passed in this check; one that wasn't run says nothing about its own fix)."""
    outcomes = outcomes or {}
    moved = defaultdict(int)
    async with pool.acquire() as conn:
        async with conn.transaction():
            await remap.lock_site(conn, site_id)
            rows = await conn.fetch("SELECT id, status, last_seen_run, rule, subject, template_id FROM fixes WHERE site_id = $1 AND source = ANY($2::text[]) "
                                    "AND ($3::text[] IS NULL OR rule = ANY($3::text[])) AND status <> 'superseded'", site_id, sources, rules)
            seen_ids = {r["fix_id"] for r in await conn.fetch("SELECT DISTINCT fix_id FROM findings WHERE run_id = $1", run_id)}
            covered: Dict[int, bool] = {}
            if pages is not None:
                unseen = [r["id"] for r in rows if r["id"] not in seen_ids]
                for r in await conn.fetch("""SELECT fd.fix_id, bool_and(fd.page_url = ANY($2::text[])) AS all_in FROM findings fd
                                             JOIN fixes f ON f.id = fd.fix_id AND fd.run_id = f.last_seen_run
                                             WHERE fd.fix_id = ANY($1::bigint[]) GROUP BY fd.fix_id""", unseen, list(pages)):
                    covered[r["fix_id"]] = r["all_in"]
            # Phase 3.1: the pages each unseen, still-open fix was last found on, against this check's outcomes
            held: Dict[int, Dict[str, Any]] = {}
            removed: set = set()
            open_unseen = [r["id"] for r in rows if r["id"] not in seen_ids and r["status"] in VERIFIABLE_STATES]
            open_unseen_set = set(open_unseen)
            if open_unseen and outcomes and complete:
                bad = [u for u, o in outcomes.items() if o != REMOVED]
                gone = [u for u, o in outcomes.items() if o == REMOVED]
                for r in await conn.fetch(
                        """WITH h AS (SELECT DISTINCT u FROM unnest($2::text[]) u), g AS (SELECT DISTINCT u FROM unnest($3::text[]) u)
                           SELECT fd.fix_id, count(h.u) AS held_pages, min(h.u) AS example, bool_and(g.u IS NOT NULL) AS all_removed
                           FROM findings fd JOIN fixes f ON f.id = fd.fix_id AND fd.run_id = f.last_seen_run
                           LEFT JOIN h ON h.u = fd.page_url LEFT JOIN g ON g.u = fd.page_url
                           WHERE fd.fix_id = ANY($1::bigint[]) GROUP BY fd.fix_id""", open_unseen, bad, gone):
                    if r["held_pages"]:
                        held[r["fix_id"]] = {"pages": int(r["held_pages"]), "example": r["example"],
                                             "why": outcomes.get(r["example"], "unknown")}
                    elif r["all_removed"]:
                        removed.add(r["fix_id"])
            for fid, d in (hold or {}).items():                    # evidence incomplete in this check (e.g. LCP element)
                if fid in open_unseen_set and complete:
                    held.setdefault(fid, d)
            if cross_page_hold and complete and pages is not None:  # the site's answer was incomplete: can't judge
                for r in rows:
                    if (r["id"] in open_unseen_set and judged_site_wide(r["rule"], r["subject"])
                            and covered.get(r["id"], False) and r["id"] not in (keep or ())):
                        held.setdefault(r["id"], cross_page_hold)
            for r in rows:
                seen = r["id"] in seen_ids
                if not seen and not complete:
                    continue
                if not seen and r["id"] in (keep or ()):           # its checker didn't run on its pages
                    continue
                if not seen and r["id"] in held:                   # no conclusive answer from its page(s): keep as is
                    continue
                if not seen and pages is not None and (not covered.get(r["id"], False)
                                                       or (judged_site_wide(r["rule"], r["subject"]) and not judge_cross_page)):
                    continue                                       # not inspected in this check: nothing is known
                if not seen and templates is not None and r["template_id"] not in templates:
                    continue
                if not seen and r["id"] in held:                   # no conclusive answer from its page(s): keep as is
                    continue
                if not seen and subjects is not None and (r["subject"] or "") not in subjects:
                    continue
                new_status, regressed = fx.after_run(r["status"], seen)
                if new_status != r["status"] or regressed:
                    await conn.execute("UPDATE fixes SET status = $2, regressed = $3, updated_at = now() WHERE id = $1",
                                       r["id"], new_status, regressed)
                    kind = "regressed" if regressed else ("verified" if new_status == "verified" else "status")
                    detail = {"from": r["status"], "to": new_status}
                    if kind == "verified" and r["id"] in removed:
                        detail["basis"] = "page_removed"
                        moved["verified_page_removed"] += 1
                    await conn.execute("INSERT INTO fix_events (fix_id, kind, run_id, detail) VALUES ($1,$2,$3,$4)",
                                       r["id"], kind, run_id, detail)
                    moved[kind] += 1
            if held:                                               # once per fix and check, however often this runs
                ids = list(held)
                n = await conn.fetchval(
                    """WITH x AS (SELECT * FROM unnest($1::bigint[], $2::jsonb[]) AS t(id, detail)), ins AS (
                         INSERT INTO fix_events (fix_id, kind, run_id, detail)
                         SELECT x.id, 'unverified', $3, x.detail FROM x
                         WHERE NOT EXISTS (SELECT 1 FROM fix_events e WHERE e.fix_id = x.id AND e.run_id = $3 AND e.kind = 'unverified')
                         RETURNING 1) SELECT count(*) FROM ins""",
                    ids, [held[i] for i in ids], run_id)
                moved["unverified"] = len(held)
                moved["unverified_events"] = int(n or 0)
            if await remap.reconcile_tickets(conn, site_id):       # group tickets follow renamed issue types
                moved["tickets_moved"] += 1
    return dict(moved)


async def snapshot_score(pool, run_id: int, site_id: int, pages_total: int) -> Dict[str, Any]:
    async with pool.acquire() as conn:
        open_fixes = await conn.fetch("SELECT id, rule, title, severity, dimension, pages_affected FROM fixes WHERE site_id = $1 "
                                      "AND status IN ('open', 'in_progress', 'fixed_pending_check') "
                                      "AND rule NOT LIKE 'ENV\\_URL\\_%'", site_id)   # the environment-URL audit is additive
        fixes = [dict(r) for r in open_fixes if scored(r["rule"])]    # SEO-1c: new rules shown, not scored (score_scope)
        sc = S.compute(pages_total, fixes)
        if sc["score"] is not None:                    # explain: the same inputs, broken down per fix (Phase 3.2)
            await conn.execute("INSERT INTO score_snapshots (site_id, run_id, formula, score, dimensions, explain) "
                               "VALUES ($1,$2,$3,$4,$5,$6) ON CONFLICT (run_id, formula) DO UPDATE SET score = EXCLUDED.score, "
                               "dimensions = EXCLUDED.dimensions, explain = EXCLUDED.explain",
                               site_id, run_id, sc["formula"], sc["score"], sc["dimensions"], S.explain(pages_total, fixes))
    return sc
