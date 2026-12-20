"""Extra free checks on one page per page type (blueprint §3, phase 5). Each runs only when configured:

    QC6_NU_URL             self-hosted W3C Nu Html Checker, e.g. http://nu:8888   (docker: ghcr.io/validator/validator)
    QC6_LANGUAGETOOL_URL   self-hosted LanguageTool server, e.g. http://lt:8010   (docker: erikvl87/languagetool)
    QC6_LIGHTHOUSE_CMD     path to the Lighthouse CLI (npm i lighthouse), run locally against Chromium
    QC6_CHROME_PATH        Chromium for Lighthouse (defaults to Playwright's)
    QC6_PSI=1 or QC6_PSI_API_KEY   Google PageSpeed Insights API (free; a key raises the daily quota). Lab scores
                           from Google's servers plus field data from real Chrome users (CrUX). Google fetches the
                           page itself, so it works for public pages only. Used when no local Lighthouse is set.

These services run inside your own network, so their URLs are trusted configuration (not user input). The pages
they look at are fetched by QC with its honest identity and the SSRF guard, like every other request.
"""
from __future__ import annotations

import asyncio
import html as htmllib
import json
import os
import re
import tempfile
from typing import Any, Dict, List, Optional, Tuple

import httpx

from qc6 import evidence as E
from qc6.settings import settings
from qc6.workers.analysis import Item

_transport: Optional[httpx.AsyncBaseTransport] = None


def set_transport(t) -> None:
    global _transport
    _transport = t


def configured() -> Dict[str, bool]:
    return {"nu": bool(os.environ.get("QC6_NU_URL")), "languagetool": bool(os.environ.get("QC6_LANGUAGETOOL_URL")),
            "lighthouse": bool(os.environ.get("QC6_LIGHTHOUSE_CMD")),
            "psi": bool(os.environ.get("QC6_PSI_API_KEY") or os.environ.get("QC6_PSI", "").lower() in ("1", "true", "yes"))}


_TAGS = re.compile(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", re.S | re.I)
_BLOCK = re.compile(r"<(title|h[1-6]|p|li|td|th|figcaption|blockquote|button|a)\b[^>]*>(.*?)</\1>", re.S | re.I)
_ANY = re.compile(r"<[^>]+>")


def visible_text(html: str, limit: int = 4000) -> str:
    """Headings, paragraphs, list items, buttons and links, in order: the words a visitor reads."""
    h = _TAGS.sub(" ", html or "")
    parts = []
    for _, inner in _BLOCK.findall(h):
        t = " ".join(htmllib.unescape(_ANY.sub(" ", inner)).split())
        if len(t) >= 3:
            parts.append(t if t.endswith((".", "!", "?", ":")) else t + ".")
        if sum(len(p) for p in parts) > limit:
            break
    return " ".join(parts)[:limit]



def _checked_per_template(rows) -> Dict[Any, int]:
    """Phase 3.4: pages checked per template = the distinct pages these tools ran on in this check."""
    out: Dict[Any, set] = {}
    for r in rows:
        out.setdefault(r["template_id"], set()).add(r["url"])
    return {t: len(u) for t, u in out.items()}

async def _client(timeout: float = 30, site_fetch: bool = False) -> httpx.AsyncClient:
    kw: Dict[str, Any] = {"timeout": timeout}
    if _transport is not None:
        kw["transport"] = _transport
    elif site_fetch:                           # the audited site: pinned to checked addresses, certificates checked
        from qcv5.crawler.safe_net import safe_transport
        kw["transport"] = safe_transport(settings.allow_private_targets)
    return httpx.AsyncClient(**kw)


def _network_errors() -> tuple:
    """What fetching a page can raise when the network or the site fails (not a bug in QC): every httpx error
    (DNS, connect, timeout, protocol, too many redirects), raw socket errors the pinned transport re-raises, and
    the SSRF guard refusing an address."""
    from qcv5.core.request_errors import SSRFRedirectBlocked
    return (httpx.HTTPError, OSError, SSRFRedirectBlocked)


async def fetch_page(url: str, site: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """(html, None) when the page answered 200 with HTML; else (None, why) and nothing was inspected:
    'fetch_refused' (not a public URL of this site), 'fetch_error: <Exception>: <message>' (network / DNS / timeout),
    a page_outcome code for another HTTP status ('removed' for 404 / 410), or 'not_html'. Programming errors raise."""
    from qcv5.crawler.url_normalizer import URLNormalizer
    if not settings.allow_private_targets and not URLNormalizer.is_safe_url(url):
        return None, "fetch_refused"
    from qc6.site_access import httpx_hook, is_site_url
    if not is_site_url(url, site["primary_host"]):
        return None, "fetch_refused"
    try:
        async with await _client(site_fetch=True) as c:
            c.event_hooks["request"].append(httpx_hook(site))
            r = await c.get(url, headers={"User-Agent": f"Mozilla/5.0 {settings.ua_suffix}"})
            text = r.text
    except _network_errors() as e:
        return None, f"fetch_error: {type(e).__name__}: {str(e).splitlines()[0][:160] if str(e) else ''}".rstrip(": ")
    if r.status_code != 200:
        from qc6.workers.analysis import page_outcome
        return None, page_outcome(r.status_code) or f"http_{r.status_code}"
    if "html" not in r.headers.get("content-type", "html"):
        return None, "not_html"
    return text, None


async def fetch_html(url: str, site: Dict[str, Any]) -> Optional[str]:
    """The page's HTML, or None when it couldn't be read (see fetch_page for why)."""
    return (await fetch_page(url, site))[0]


async def nu_check(html: str) -> Dict[str, Any]:
    async with await _client() as c:
        r = await c.post(os.environ["QC6_NU_URL"].rstrip("/") + "/?out=json", content=html.encode("utf-8"),
                         headers={"Content-Type": "text/html; charset=utf-8"})
        r.raise_for_status()
        body = r.json()
    msgs = body.get("messages") if isinstance(body, dict) else None
    if not isinstance(msgs, list) or any(m.get("type") == "non-document-error" for m in msgs):
        raise ValueError("Nu returned no result for the page")   # its own failure: nothing was checked (Phase 3.1)
    errors = [m for m in msgs if m.get("type") == "error"]
    return {"errors": len(errors), "first": [f"line {m.get('lastLine', '?')}: {m.get('message', '')[:120]}" for m in errors[:3]]}


async def language_check(text: str, language: str) -> Dict[str, Any]:
    async with await _client() as c:
        r = await c.post(os.environ["QC6_LANGUAGETOOL_URL"].rstrip("/") + "/v2/check",
                         data={"text": text, "language": language, "enabledOnly": "false"})
        r.raise_for_status()
        body = r.json()
    matches = body.get("matches") if isinstance(body, dict) else None
    if not isinstance(matches, list):
        raise ValueError("LanguageTool returned no result for the text")   # nothing was checked (Phase 3.1)
    keep = [m for m in matches if (m.get("rule", {}).get("category", {}).get("id") in ("TYPOS", "GRAMMAR", "CONFUSED_WORDS"))]
    words = []
    for m in keep[:5]:
        ctx = m.get("context", {})
        bad = (ctx.get("text", "")[ctx.get("offset", 0): ctx.get("offset", 0) + ctx.get("length", 0)]).strip()
        fix = (m.get("replacements") or [{}])[0].get("value", "")
        words.append(f'"{bad}" → "{fix}"' if fix else f'"{bad}"')
    return {"mistakes": len(keep), "examples": words}


def _scores(d: Dict[str, Any]) -> Dict[str, Optional[int]]:
    """Category -> 0-100. A category Lighthouse returned without a numeric score (null when the category errored, e.g.
    no paint) is kept as None: not measured, never 0. lab_complete() then holds its fixes ('tool_incomplete') and no
    finding is raised, the same as a category that is missing altogether (acceptance audit)."""
    out: Dict[str, Optional[int]] = {}
    for k, v in (d.get("categories") or {}).items():
        sc = (v or {}).get("score")
        out[k] = round(sc * 100) if isinstance(sc, (int, float)) and not isinstance(sc, bool) else None
    return out


async def lighthouse(url: str, device: str = "mobile") -> Dict[str, Any]:
    cmd = os.environ["QC6_LIGHTHOUSE_CMD"]
    chrome = os.environ.get("QC6_CHROME_PATH") or await _playwright_chromium()
    fd, out = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    try:
        proc = await asyncio.create_subprocess_exec(
            cmd, url, "--quiet", "--output=json", f"--output-path={out}", "--only-categories=performance,accessibility,seo",
            "--chrome-flags=--headless=new --no-sandbox", f"--form-factor={device}",
            *(["--screenEmulation.disabled"] if device == "desktop" else []),
            env={**os.environ, "CHROME_PATH": chrome}, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        _, err = await asyncio.wait_for(proc.communicate(), timeout=120)
        with open(out, encoding="utf-8") as f:
            d = json.load(f)
    finally:
        os.unlink(out)
    cats = _scores(d)
    audits = d.get("audits", {})
    opps = sorted(((a.get("title", k), (a.get("details") or {}).get("overallSavingsMs") or 0) for k, a in audits.items()
                   if (a.get("details") or {}).get("type") == "opportunity"), key=lambda x: -x[1])
    failed_a11y = [audits[r["id"]]["title"] for r in d.get("categories", {}).get("accessibility", {}).get("auditRefs", [])
                   if audits.get(r["id"], {}).get("score") == 0][:3]
    return {"scores": cats, "lcp_ms": (audits.get("largest-contentful-paint") or {}).get("numericValue"),
            "opportunities": [f"{t} (~{round(ms)} ms)" for t, ms in opps[:3] if ms > 0], "a11y_failed": failed_a11y,
            "version": d.get("lighthouseVersion"), "measured_at": d.get("fetchTime")}


PSI_URL = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
# real-visitor (CrUX) metrics PSI reports, and how they're named here
FIELD = {"LARGEST_CONTENTFUL_PAINT_MS": "main content (LCP)", "INTERACTION_TO_NEXT_PAINT": "response to taps (INP)",
         "CUMULATIVE_LAYOUT_SHIFT_SCORE": "layout shift (CLS)"}


async def pagespeed(url: str, strategy: str = "mobile") -> Dict[str, Any]:
    """Google PageSpeed Insights: the same shape as lighthouse() plus field data from real Chrome users."""
    params = [("url", url), ("strategy", strategy), ("category", "performance"), ("category", "accessibility"), ("category", "seo")]
    if os.environ.get("QC6_PSI_API_KEY"):
        params.append(("key", os.environ["QC6_PSI_API_KEY"]))
    async with await _client(120) as c:
        r = await c.get(PSI_URL, params=params)
    if r.status_code == 429:
        raise ValueError("PageSpeed Insights quota used up: set QC6_PSI_API_KEY for a larger free quota")
    if r.status_code != 200:
        raise ValueError(f"PageSpeed Insights answered HTTP {r.status_code}")
    data = r.json()
    d = data.get("lighthouseResult") or {}
    cats = _scores(d)
    audits = d.get("audits", {})
    opps = sorted(((a.get("title", k), (a.get("details") or {}).get("overallSavingsMs") or 0) for k, a in audits.items()
                   if (a.get("details") or {}).get("type") == "opportunity"), key=lambda x: -x[1])
    failed_a11y = [audits[x["id"]]["title"] for x in d.get("categories", {}).get("accessibility", {}).get("auditRefs", [])
                   if audits.get(x["id"], {}).get("score") == 0][:3]
    le = data.get("loadingExperience") or {}
    scope = "page"
    if not le.get("metrics"):
        le, scope = data.get("originLoadingExperience") or {}, "site"
    field = {FIELD[k]: {"p75": v.get("percentile"), "rating": (v.get("category") or "").lower()}
             for k, v in (le.get("metrics") or {}).items() if k in FIELD}
    return {"scores": cats, "lcp_ms": (audits.get("largest-contentful-paint") or {}).get("numericValue"),
            "opportunities": [f"{t} (~{round(ms)} ms)" for t, ms in opps[:3] if ms > 0], "a11y_failed": failed_a11y,
            "version": d.get("lighthouseVersion"), "source": "pagespeed",
            "measured_at": data.get("analysisUTCTimestamp") or d.get("fetchTime"), "field": field, "field_scope": scope if field else None,
            "field_overall": (le.get("overall_category") or "").lower() or None}


async def _playwright_chromium() -> str:
    """Playwright's own Chromium, so Lighthouse needs no separate browser install."""
    from playwright.async_api import async_playwright
    p = await async_playwright().start()
    try:
        return p.chromium.executable_path
    finally:
        await p.stop()


def _why_code(fetch_why: Optional[str]) -> str:
    """The outcome code close_run gets for a page the checkers couldn't read ('removed' verifies as a removal)."""
    if not fetch_why:
        return "page_not_fetched"
    return "fetch_error" if fetch_why.startswith("fetch_error") else fetch_why


INTEGRATION_RULES = ("HTML_INVALID", "SPELLING", "LAB_PERFORMANCE", "LAB_ACCESSIBILITY", "FIELD_EXPERIENCE_POOR")
FIELD_METRICS = 3                                   # LCP, INP, CLS (see FIELD)


def lab_complete(rule: str, lh: Dict[str, Any]) -> bool:
    """Did Lighthouse / PageSpeed answer this rule's question for the page? A missing category score, or real-user data
    that is missing, site-wide only, or lacks a metric, is no answer (its absence must not verify a fix)."""
    if rule == "LAB_PERFORMANCE":
        return (lh.get("scores") or {}).get("performance") is not None
    if rule == "LAB_ACCESSIBILITY":
        return (lh.get("scores") or {}).get("accessibility") is not None
    field = lh.get("field") or {}
    return (lh.get("field_scope") == "page" and len(field) >= FIELD_METRICS
            and all(v.get("p75") is not None and v.get("rating") for v in field.values()))


async def run_extras(pool, run_id: int, site: Dict[str, Any], max_templates: int = 10) -> Dict[str, Any]:
    cfg = configured()
    if not any(cfg.values()):
        return {"extras": "not configured"}
    rows = await pool.fetch("""SELECT DISTINCT ON (p.template_id) p.url, p.template_id, t.name, t.page_count FROM pages p
        LEFT JOIN templates t ON t.id = p.template_id WHERE p.run_id = $1 AND p.http_status BETWEEN 200 AND 299
        AND p.template_id IS NOT NULL ORDER BY p.template_id, p.url""", run_id)
    rows = sorted(rows, key=lambda r: -(r["page_count"] or 0))[:max_templates]
    lang = (site.get("settings") or {}).get("language", "en-US")
    items: List[Item] = []
    report: Dict[str, Any] = {"pages": []}
    unsure: Dict[str, str] = {}
    # Phase 3.1 scope audit: each rule is judged only on the pages its own tool answered completely for in this check
    judged: Dict[str, set] = {rule: set() for rule in INTEGRATION_RULES}
    unsure_by: Dict[str, Dict[str, str]] = {rule: {} for rule in INTEGRATION_RULES}
    for r in rows:
        entry: Dict[str, Any] = {"url": r["url"], "template": r["name"]}
        html, fetch_why = (await fetch_page(r["url"], site)) if (cfg["nu"] or cfg["languagetool"]) else (None, None)
        if fetch_why:
            entry["fetch_error"] = fetch_why                    # the original reason, kept for the report
        if html and cfg["nu"]:
            try:
                nu = await nu_check(html)
                entry["nu"] = nu
                if nu["errors"]:
                    items.append(Item("HTML_INVALID", r["url"], "integration", r["template_id"], "",
                                      {"value": nu["errors"], "subject": "; ".join(nu["first"])}, {"nu": nu}))
            except (httpx.HTTPError, ValueError) as e:
                entry["nu_error"] = type(e).__name__
        if html and cfg["languagetool"]:
            try:
                lt = await language_check(visible_text(html), lang)
                entry["languagetool"] = lt
                if lt["mistakes"]:
                    items.append(Item("SPELLING", r["url"], "integration", r["template_id"], "",
                                      {"value": lt["mistakes"], "subject": ", ".join(lt["examples"])}, {"languagetool": lt}))
            except (httpx.HTTPError, ValueError) as e:
                entry["languagetool_error"] = type(e).__name__
        if cfg["lighthouse"] or cfg["psi"]:
            try:
                lh = await (lighthouse(r["url"]) if cfg["lighthouse"] else pagespeed(r["url"]))
                entry["lighthouse"] = lh
                perf, a11y = lh["scores"].get("performance"), lh["scores"].get("accessibility")
                if perf is not None and perf < 90:
                    items.append(Item("LAB_PERFORMANCE", r["url"], "integration", r["template_id"], "",
                                      {"value": perf, "subject": "; ".join(lh["opportunities"]) or "see the report"},
                                      {"lighthouse": lh["scores"], "measurements": E.lab(lh)}))
                if a11y is not None and a11y < 90:
                    items.append(Item("LAB_ACCESSIBILITY", r["url"], "integration", r["template_id"], "",
                                      {"value": a11y, "subject": "; ".join(lh["a11y_failed"]) or "see the report"},
                                      {"lighthouse": lh["scores"], "measurements": E.lab(lh)}))
                slow = [f"{k} {'needs work' if v['rating'] == 'average' else 'poor'}"
                        f" ({v['p75'] / 100 if 'CLS' in k else v['p75']}{'' if 'CLS' in k else ' ms'} at the 75th percentile)"
                        for k, v in (lh.get("field") or {}).items() if v["rating"] in ("slow", "average") and v["p75"] is not None]
                if slow and lh.get("field_scope") == "page":
                    items.append(Item("FIELD_EXPERIENCE_POOR", r["url"], "integration", r["template_id"], "",
                                      {"value": "; ".join(slow)}, {"pagespeed_field": lh["field"], "measurements": E.field(lh)}))
            except (asyncio.TimeoutError, OSError, ValueError, KeyError, httpx.HTTPError) as e:
                entry["lighthouse_error"] = str(e)[:200] if isinstance(e, ValueError) else type(e).__name__
        report["pages"].append(entry)
        # Phase 3.1: a page a checker couldn't read or a tool failed on verifies none of its integration fixes
        why = (_why_code(fetch_why) if (cfg["nu"] or cfg["languagetool"]) and not html else
               next((k for k in ("nu_error", "languagetool_error", "lighthouse_error") if k in entry), None))
        if why:
            unsure[r["url"]] = why
        u = r["url"]
        for rule, tool, key in (("HTML_INVALID", "nu", "nu"), ("SPELLING", "languagetool", "languagetool")):
            if not cfg[tool]:
                continue                                        # not configured: this check says nothing
            if key in entry:
                judged[rule].add(u)
            else:
                unsure_by[rule][u] = f"{key}_error" if f"{key}_error" in entry else _why_code(fetch_why or "unknown")
        if cfg["lighthouse"] or cfg["psi"]:
            lh = entry.get("lighthouse")
            for rule in ("LAB_PERFORMANCE", "LAB_ACCESSIBILITY", "FIELD_EXPERIENCE_POOR"):
                if lh is None:
                    unsure_by[rule][u] = "lighthouse_error"
                elif lab_complete(rule, lh):
                    judged[rule].add(u)
                elif rule != "FIELD_EXPERIENCE_POOR" or lh.get("source") == "pagespeed":
                    unsure_by[rule][u] = "tool_incomplete"  # local Lighthouse never has field data: nothing to say
    from qc6.workers.analysis import apply, close_run
    tpl = {r["template_id"]: r for r in rows}
    applied = await apply(pool, run_id, site["id"], items, template_pages={k: v["page_count"] for k, v in tpl.items()},
                          template_names={k: v["name"] for k, v in tpl.items()}, project_templates=True,
                          checked_by_template=_checked_per_template(rows))
    # Phase 3.1: one page per template is checked. A fix is judged only on the page it was found on, and only when
    # that rule's own tool answered completely for it in this check (another page of the template says nothing).
    for rule in INTEGRATION_RULES:
        await close_run(pool, run_id, site["id"], ["integration"], complete=True, rules=[rule], pages=judged[rule],
                        outcomes=unsure_by[rule])
    return {"extras": {k: v for k, v in cfg.items() if v}, "extras_pages": len(rows),
            **{f"extras_{k}": v for k, v in applied.items()}, "extras_report": report}
