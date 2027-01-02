"""SEO / GEO / AEO ruleset backlog: what QC's real-browser visit (qc6.workers.visit) sees of a page's loading, on the
pages it already visits (D2: a sample per template). Nothing is fetched beyond what the page itself loads. New rules,
not scored (D4), template scope, source "visit", judged like the other visit rules: per template, a problem counts when
it shows on at least half of that template's successful visits (of the device it applies to).

Read right after the page settles, before any scrolling or consent click (PAGE_FACTS_JS), and from the page's own
requests and console during the visit:

  IMAGES_EAGER_BELOW_FOLD       EAGER_MIN or more images well below the first screen (more than two screens down)
                                that the browser fetched before anyone scrolled, without loading="lazy" (IMG-010)
  MOBILE_HORIZONTAL_OVERFLOW    on the phone visit the page is wider than the screen, so it scrolls sideways
                                (MOB-002); the widest element is named
  MOBILE_STRUCTURED_DATA_MISSING  structured data types in the page's server HTML that the rendered phone page doesn't
                                have (MOB-010)
  THIRD_PARTY_SCRIPTS_MANY      THIRD_PARTY_MIN or more script files from other sites' hosts (PERF-015, in part:
                                their cost isn't measured)
  STATIC_FILE_REQUESTED_TWICE   the same script, stylesheet, image or font address requested more than once during one
                                visit (PERF-020)
  PRELOAD_UNUSED                a <link rel="preload"> the browser reports as not used within a few seconds of the
                                load (PERF-019; Chromium's own console warning)

A visit stored without these facts (collection failed) doesn't judge them: their fixes on that page are held.
"""
from __future__ import annotations

import re
import urllib.parse
from collections import Counter, defaultdict
from typing import Any, Callable, Dict, List, Optional, Tuple

RULES = ("IMAGES_EAGER_BELOW_FOLD", "MOBILE_HORIZONTAL_OVERFLOW", "MOBILE_STRUCTURED_DATA_MISSING",
         "THIRD_PARTY_SCRIPTS_MANY", "STATIC_FILE_REQUESTED_TWICE", "PRELOAD_UNUSED")
MOBILE_ONLY = ("MOBILE_HORIZONTAL_OVERFLOW", "MOBILE_STRUCTURED_DATA_MISSING")
KEY = "page_perf"                      # inside render_diff (the visits table has no column for it)
EAGER_MIN = 3
THIRD_PARTY_MIN = 20
OVERFLOW_PX = 2
STATIC_TYPES = ("script", "stylesheet", "image", "font")
MAX_LIST = 200
EXAMPLES = 5
_PRELOAD = re.compile(r"The resource (\S+) was preloaded using link preload but not used", re.I)

PAGE_FACTS_JS = """(maxList) => {
  // the layout viewport: on a phone innerWidth grows to fit content wider than the screen, clientWidth doesn't
  const de = document.documentElement;
  const vh = de.clientHeight || window.innerHeight, vw = de.clientWidth || window.innerWidth;
  const below = [];                                  // drawn images more than two screens down, not lazy
  for (const i of Array.from(document.images)) {
    const r = i.getBoundingClientRect();
    const src = i.currentSrc || i.src || '';
    if (r.width > 0 && r.height > 0 && r.top + window.scrollY > 2 * vh && (i.loading || '').toLowerCase() !== 'lazy'
        && /^https?:/.test(src)) { below.push(src); if (below.length >= maxList) break; }
  }
  const sw = Math.max(de.scrollWidth, document.body ? document.body.scrollWidth : 0);
  let widest = null;
  if (sw > vw + 2) {
    let best = vw, n = 0;
    for (const e of document.body ? document.body.getElementsByTagName('*') : []) {
      if (++n > 20000) break;
      const r = e.getBoundingClientRect();
      if (r.right > best + 0.5) {
        best = r.right;
        const cls = (typeof e.className === 'string' ? e.className : '').trim().split(/\\s+/).filter(Boolean).slice(0, 2);
        widest = {element: e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + cls.map(c => '.' + c).join(''),
                  right: Math.round(r.right)};
      }
    }
  }
  const types = [];
  const add = (t) => { for (const x of (Array.isArray(t) ? t : [t])) if (typeof x === 'string' && !types.includes(x)) types.push(x); };
  const walk = (o, d) => { if (!o || typeof o !== 'object' || d > 8 || types.length >= 200) return;
    if (Array.isArray(o)) { o.forEach(x => walk(x, d + 1)); return; }
    if (o['@type']) add(o['@type']);
    for (const k in o) if (o[k] && typeof o[k] === 'object') walk(o[k], d + 1); };   // nested types too
  for (const s of document.querySelectorAll('script[type="application/ld+json"]')) {
    try { walk(JSON.parse(s.textContent || ''), 0); } catch (e) {}
  }
  return {below: below, viewport_width: vw, scroll_width: sw, widest: widest, jsonld_types: types.slice(0, 200)};
}"""


class Recorder:
    """The page's own answered requests and console warnings during one visit (attached with page.on). A request
    QC's route guard blocked, or one that failed, isn't counted ('requestfinished' only). A file the page references
    twice but the browser serves from its memory cache is one request (checked in Chromium), so a file counted twice
    was downloaded twice."""

    def __init__(self):
        self.requests: Counter = Counter()
        self.scripts: set = set()
        self.preload_unused: List[str] = []
        self.settled_images: Optional[set] = None

    def on_finished(self, req) -> None:
        try:
            if req.method == "GET" and req.resource_type in STATIC_TYPES and req.url.startswith("http"):
                if len(self.requests) < 5000 or req.url in self.requests:
                    self.requests[req.url] += 1
                if req.resource_type == "script" and len(self.scripts) < 2000:
                    self.scripts.add(req.url)
        except Exception:                              # noqa: BLE001  evidence only
            pass

    def settle(self) -> None:
        """Images answered by the time the page settled, before any scrolling."""
        self.settled_images = set(self.requests)

    def on_console(self, msg) -> None:
        try:
            if msg.type == "warning" and len(self.preload_unused) < EXAMPLES * 4:
                m = _PRELOAD.search(msg.text or "")
                if m and m.group(1) not in self.preload_unused:
                    self.preload_unused.append(m.group(1)[:500])
        except Exception:                              # noqa: BLE001
            pass

    def facts(self, early: Optional[Dict[str, Any]], server_types: Any = None,
              is_own: Optional[Callable[[str], bool]] = None) -> Optional[Dict[str, Any]]:
        """The stored facts of the visit, compact (a few hundred bytes to a few KB): the early page facts, the
        requests and warnings, and the structured data types of the page's server HTML (from the crawl)."""
        if not isinstance(early, dict):
            return None
        twice = sorted(((u, n) for u, n in self.requests.items() if n > 1), key=lambda x: -x[1])[:EXAMPLES * 2]
        settled = self.settled_images or set()
        eager = [str(u)[:300] for u in early.get("below") or [] if u in settled]
        own = is_own or (lambda h: False)
        third = {u for u in self.scripts if _host(u) and not own(_host(u))}
        hosts = Counter(_host(u) for u in third)
        return {"eager_below": eager[:EXAMPLES * 2], "eager_count": len(eager),
                "viewport_width": early.get("viewport_width"), "scroll_width": early.get("scroll_width"),
                "widest": early.get("widest"), "jsonld_types": [str(t)[:60] for t in early.get("jsonld_types") or []],
                "third_party_scripts": len(third), "third_party_hosts": [h for h, _n in hosts.most_common(10)],
                "requested_twice": [[u[:300], n] for u, n in twice], "preload_unused": self.preload_unused[:EXAMPLES * 2],
                "server_types": sorted(_types(server_types))[:50]}


def _host(u: str) -> str:
    return (urllib.parse.urlsplit(u).hostname or "").lower()


def _types(raw: Any) -> set:
    """The crawl's schema_types ("Product,Offer | error: ...") as a set of @type values."""
    if isinstance(raw, str):
        return {t.strip() for t in raw.split("| error:", 1)[0].split(",") if t.strip()}
    if isinstance(raw, (list, tuple)):
        return {str(t).strip() for t in raw if str(t).strip()}
    return set()


def check(pp: Dict[str, Any], device: str) -> Dict[str, Optional[str]]:
    """rule -> value when the visit shows the problem, None when it doesn't (a mobile-only rule on a desktop visit is
    left out: not judged)."""
    out: Dict[str, Optional[str]] = {}
    eager, n_eager = list(pp.get("eager_below") or []), int(pp.get("eager_count") or 0)
    out["IMAGES_EAGER_BELOW_FOLD"] = (f"{n_eager} images more than two screens down loaded before any scrolling, "
                                      f"e.g. {eager[0][:200]}") if n_eager >= EAGER_MIN and eager else None
    n_third, hosts = int(pp.get("third_party_scripts") or 0), list(pp.get("third_party_hosts") or [])
    out["THIRD_PARTY_SCRIPTS_MANY"] = (f"{n_third} script files from other sites' hosts, e.g. {', '.join(hosts[:3])}"
                                       ) if n_third >= THIRD_PARTY_MIN else None
    twice = [x for x in pp.get("requested_twice") or [] if isinstance(x, (list, tuple)) and len(x) == 2]
    out["STATIC_FILE_REQUESTED_TWICE"] = (f"{len(twice)} files requested more than once, e.g. {twice[0][0][:200]} "
                                          f"({twice[0][1]} times)") if twice else None
    pre = list(pp.get("preload_unused") or [])
    out["PRELOAD_UNUSED"] = (f"{len(pre)} preloaded files not used, e.g. {pre[0][:200]}") if pre else None
    if device == "mobile":
        vw, sw = int(pp.get("viewport_width") or 0), int(pp.get("scroll_width") or 0)
        w = pp.get("widest") or {}
        out["MOBILE_HORIZONTAL_OVERFLOW"] = (f"the page is {sw} px wide on a {vw} px screen"
                                             + (f"; widest element {w.get('element')} (to {w.get('right')} px)"
                                                if w.get("element") else "")) if vw and sw > vw + OVERFLOW_PX else None
        missing = sorted(set(pp.get("server_types") or []) - set(pp.get("jsonld_types") or []))
        out["MOBILE_STRUCTURED_DATA_MISSING"] = (f"{', '.join(missing[:5])} in the server HTML, not on the phone"
                                                 ) if missing else None
    return out


def evidence(rule: str, pp: Dict[str, Any]) -> Dict[str, Any]:
    if rule == "IMAGES_EAGER_BELOW_FOLD":
        return {"examples": list(pp.get("eager_below") or [])[:EXAMPLES], "count": pp.get("eager_count")}
    if rule == "MOBILE_HORIZONTAL_OVERFLOW":
        return {"viewport_width": pp.get("viewport_width"), "scroll_width": pp.get("scroll_width"),
                "widest": pp.get("widest")}
    if rule == "MOBILE_STRUCTURED_DATA_MISSING":
        return {"server_types": list(pp.get("server_types") or [])[:20], "phone_types": list(pp.get("jsonld_types") or [])[:20]}
    if rule == "THIRD_PARTY_SCRIPTS_MANY":
        return {"count": pp.get("third_party_scripts"), "hosts": list(pp.get("third_party_hosts") or [])}
    if rule == "STATIC_FILE_REQUESTED_TWICE":
        return {"examples": list(pp.get("requested_twice") or [])[:EXAMPLES]}
    if rule == "PRELOAD_UNUSED":
        return {"examples": list(pp.get("preload_unused") or [])[:EXAMPLES]}
    return {}


def findings(by_tpl: Dict[Optional[int], List[Any]], item) -> Tuple[List[Any], set]:
    """(items, below) for these rules, over the ok visits of each template: `item(rule, visit, tpl, value, ev)` builds
    one finding; below = (rule, subject, url, device) of visits that still show a problem under the template threshold
    or that have no facts (held)."""
    items: List[Any] = []
    below: set = set()
    for tpl, vs in by_tpl.items():
        seen: Dict[str, List[Tuple[Any, str]]] = defaultdict(list)
        judged: Dict[str, int] = Counter()
        for v in vs:
            pp = (v.render_diff or {}).get(KEY)
            if not isinstance(pp, dict):
                below.update((r, "", v.url, v.device) for r in RULES if r not in MOBILE_ONLY or v.device == "mobile")
                continue
            for rule, value in check(pp, v.device).items():
                judged[rule] += 1
                if value:
                    seen[rule].append((v, value))
        for rule in RULES:
            need = max(1, (judged[rule] + 1) // 2)
            hits = seen.get(rule) or []
            if len(hits) >= need:
                for v, value in hits:
                    pp = v.render_diff[KEY]
                    items.append(item(rule, v, tpl, value, {"device": v.device, "screenshot": v.screenshot,
                                                            **evidence(rule, pp)}))
            else:
                below.update((rule, "", v.url, v.device) for v, _ in hits)
    return items, below


def own_host(primary: str) -> Callable[[str], bool]:
    from qc6.site_access import is_site_host
    return lambda h: is_site_host(h, primary)
