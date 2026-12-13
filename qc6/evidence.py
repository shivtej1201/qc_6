"""What kind of measurement a performance number is, kept next to the number (Phase 2).

Four kinds, never combined in one figure:
  FIELD             real Chrome users (CrUX, via PageSpeed Insights): p75 over Google's collection period
  LAB               a lab test (PageSpeed Insights' Lighthouse run, or a local Lighthouse): one simulated load
  REAL_BROWSER      QC's own Playwright visits with the web-vitals library: real browser, but QC's visit, not users
  CRAWLER_ESTIMATE  numbers from the crawler (response time of one request, transfer sizes, CO2 model): not a browser
                    load and not a Core Web Vital

Producers add ``evidence["measurements"] = [measurement(...), ...]``. Only fields actually known are stored; nothing
is filled in when the source doesn't say it (e.g. PageSpeed Insights gives no CrUX sample size or collection period).
Existing evidence keys stay, so older readers keep working.
"""
from __future__ import annotations

import datetime as _dt
import re
from typing import Any, Dict, Iterable, List, Optional

FIELD, LAB, REAL_BROWSER, CRAWLER_ESTIMATE = "FIELD", "LAB", "REAL_BROWSER", "CRAWLER_ESTIMATE"
TYPES = (FIELD, LAB, REAL_BROWSER, CRAWLER_ESTIMATE)
LABELS = {FIELD: "Field data (real users)", LAB: "Lab test", REAL_BROWSER: "Real browser (QC visit)",
          CRAWLER_ESTIMATE: "Crawler estimate"}

SRC_PSI_FIELD = "CrUX via PageSpeed Insights"
SRC_PSI_LAB = "PageSpeed Insights (Lighthouse)"
SRC_LIGHTHOUSE = "Lighthouse (local)"
SRC_VISIT = "QC browser visit"
SRC_CRAWLER = "QC crawler"
SRC_CO2 = "QC CO2 model"

LIMIT_PSI_FIELD = "PageSpeed Insights reports no sample size or collection period for this data"
LIMIT_LAB = "one simulated load, not real users"
LIMIT_VISIT = "QC's own browser visits, not real users (not field data)"
LIMIT_INP_VISIT = "INP from one scripted key press in QC's visit: an estimate, not real users' interactions"
LIMIT_RESPONSE = "one request from QC's server; not a Core Web Vital"
LIMIT_BYTES = "transfer sizes from response headers, not a browser load"
LIMIT_CO2 = "model estimate from transfer size"


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def measurement(metric: str, value: Any, unit: str, type_: str, source: str, measured_at: Optional[str] = None,
                device: Optional[str] = None, sample: Optional[int] = None, scope: Optional[str] = None,
                percentile: Optional[int] = None, limitations: Optional[str] = None) -> Dict[str, Any]:
    if type_ not in TYPES:
        raise ValueError(f"unknown evidence type {type_!r}")
    m = {"metric": metric, "value": value, "unit": unit, "type": type_, "source": source, "measured_at": measured_at,
         "device": device, "sample": sample, "scope": scope, "percentile": percentile, "limitations": limitations}
    return {k: v for k, v in m.items() if v is not None}


def summary(evidence: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """The kind and source of a finding's measurements for one-line readers (exports, badges). Empty when the finding
    has none: never guessed from the rule."""
    ms = (evidence or {}).get("measurements") or []
    types = sorted({m.get("type") for m in ms if m.get("type")}, key=TYPES.index)
    sources = sorted({m.get("source") for m in ms if m.get("source")})
    return {"evidence_type": ", ".join(types), "evidence_source": ", ".join(sources)} if ms else \
        {"evidence_type": "", "evidence_source": ""}


# ---------------------------------------------------------------- producers' helpers
LAB_METRICS = {"performance": "performance score", "accessibility": "accessibility score", "seo": "SEO score"}


def lab(result: Dict[str, Any], device: str = "mobile") -> List[Dict[str, Any]]:
    """Lighthouse scores and lab LCP from extras.lighthouse() / extras.pagespeed()."""
    src = SRC_PSI_LAB if result.get("source") == "pagespeed" else SRC_LIGHTHOUSE
    at = result.get("measured_at")
    out = [measurement(LAB_METRICS[k], v, "score (0-100)", LAB, src, at, device, limitations=LIMIT_LAB)
           for k, v in (result.get("scores") or {}).items() if k in LAB_METRICS and v is not None]
    if result.get("lcp_ms") is not None:
        out.append(measurement("LCP", round(result["lcp_ms"]), "ms", LAB, src, at, device, limitations=LIMIT_LAB))
    return out


FIELD_UNITS = {"main content (LCP)": ("LCP", "ms", 1), "response to taps (INP)": ("INP", "ms", 1),
               "layout shift (CLS)": ("CLS", "score", 100)}


def field(result: Dict[str, Any], device: str = "mobile") -> List[Dict[str, Any]]:
    """CrUX p75 values PageSpeed Insights returned (page or, when the page has too little traffic, the whole site)."""
    out = []
    for name, v in (result.get("field") or {}).items():
        if v.get("p75") is None or name not in FIELD_UNITS:
            continue
        metric, unit, div = FIELD_UNITS[name]
        out.append(measurement(metric, v["p75"] / div if div != 1 else v["p75"], unit, FIELD, SRC_PSI_FIELD,
                               result.get("measured_at"), device, scope=result.get("field_scope"), percentile=75,
                               limitations=LIMIT_PSI_FIELD))
    return out


VISIT_UNITS = {"LCP": "ms", "CLS": "score", "INP": "ms", "FCP": "ms", "TTFB": "ms"}


def visit(vitals: Dict[str, Any], device: Optional[str], measured_at: Optional[str] = None,
          metrics: Iterable[str] = ("LCP", "CLS", "INP")) -> List[Dict[str, Any]]:
    """Web-vitals of one QC browser visit."""
    return [measurement(k, vitals[k], VISIT_UNITS[k], REAL_BROWSER, SRC_VISIT, measured_at, device, sample=1,
                        limitations=LIMIT_INP_VISIT if k == "INP" else LIMIT_VISIT)
            for k in metrics if vitals.get(k) is not None]


def response_time(detail: str, ms: Optional[float] = None, measured_at: Optional[str] = None) -> List[Dict[str, Any]]:
    """Server response time of one crawler request (V5 SLOW_RESPONSE detail such as '4120 ms')."""
    if ms is None:
        m = re.search(r"(\d+(?:\.\d+)?)\s*ms", detail or "") or re.search(r"(\d+(?:\.\d+)?)\s*s\b", detail or "")
        if not m:
            return []
        ms = float(m.group(1)) * (1 if "ms" in m.group(0) else 1000)
    return [measurement("server response time", round(ms), "ms", CRAWLER_ESTIMATE, SRC_CRAWLER, measured_at, sample=1,
                        limitations=LIMIT_RESPONSE)]


def transfer(metric: str, n_bytes: Optional[int], source: str = SRC_CRAWLER) -> List[Dict[str, Any]]:
    return [] if n_bytes is None else [measurement(metric, int(n_bytes), "bytes", CRAWLER_ESTIMATE, source,
                                                   limitations=LIMIT_BYTES)]


def co2(grams: Optional[float]) -> List[Dict[str, Any]]:
    return [] if grams is None else [measurement("CO2 per page view", grams, "g", CRAWLER_ESTIMATE, SRC_CO2,
                                                 limitations=LIMIT_CO2)]


_SIZE = re.compile(r"(\d+(?:\.\d+)?)\s*(KB|MB|kB|B)\b")


def bytes_from_text(text: str) -> Optional[int]:
    """'1.2 MB' / '640 KB' in a V5 detail -> bytes; None when the text has no size."""
    m = _SIZE.search(text or "")
    if not m:
        return None
    return int(float(m.group(1)) * {"B": 1, "KB": 1024, "kB": 1024, "MB": 1024 * 1024}[m.group(2)])
