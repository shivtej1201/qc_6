"""Browser-level image check (Image validation): what a real browser did with each <img> of a visited page, and how
that compares with the crawler's verdict on an image address. Uses the existing visit stage (Chromium, SSRF route guard,
host budget, scroll so lazy images load): no new browser, service or request. Evidence only: the crawler's finding,
its rule and its fix are unchanged; the browser's view is added to the finding's evidence.

Per element (IMAGES_JS, after the visit scrolled the page and waited briefly for pending loads):
  rendered  complete, naturalWidth > 0 (decoded and drawn)
  failed    complete, naturalWidth == 0 with a source (load or decode error in the browser)
  pending   not complete (lazy image never requested, or still loading)
  no_source no current source at all

Against a crawler finding about image address X on that page (cross_check):
  rendered     an element referencing X shows X itself, decoded: the browser renders it (crawler verdict contradicted)
  failed       an element referencing X failed in the browser too (crawler verdict confirmed by the browser)
  replaced     the only element referencing X (in its src, data-src, or the src the HTML gave before a script changed
               it) shows a DIFFERENT address, decoded (a template fallback / placeholder / responsive source replaced
               X): verdict TEMPLATE_MISMATCH. Reported only on this evidence: one element,
               it rendered, its current source differs from X
  pending      the element referencing X never loaded (lazy, off-screen): nothing is known
  not_on_page  no element of the rendered page references X (removed by script, or X comes from CSS / srcset only)
"""
import urllib.parse
from typing import Any, Dict, List, Optional

MAX_IMAGES = 100                     # elements kept per visit (bounded evidence)
WAIT_MS = 2500                       # longest wait for images still loading after the scroll

# Before the page's own scripts run: when a script replaces an image's src (an onerror fallback, a placeholder swap),
# the address the HTML gave is kept in data-qc-first-src, so the browser's view can still be matched with the crawler's
# finding about that address. Nothing else on the page changes.
FIRST_SRC_JS = """(() => { try {
  const keep = (img) => { try { if (!img.hasAttribute('data-qc-first-src') && img.getAttribute('src'))
                                   img.setAttribute('data-qc-first-src', img.getAttribute('src')); } catch (e) {} };
  const d = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src');
  if (d && d.set) Object.defineProperty(HTMLImageElement.prototype, 'src', { configurable: true, enumerable: d.enumerable,
      get() { return d.get.call(this); }, set(v) { keep(this); d.set.call(this, v); } });
  const sa = Element.prototype.setAttribute;
  Element.prototype.setAttribute = function (n, v) {
    if (this instanceof HTMLImageElement && String(n).toLowerCase() === 'src') keep(this);
    return sa.call(this, n, v); };
} catch (e) {} })();"""

IMAGES_JS = """async (args) => {
  const [maxImages, waitMs] = args;
  const imgs = Array.from(document.querySelectorAll('img'));
  const pending = imgs.filter(i => !i.complete);
  if (pending.length) {
    await Promise.race([
      Promise.all(pending.map(i => new Promise(r => { i.addEventListener('load', r, {once: true});
                                                       i.addEventListener('error', r, {once: true}); }))),
      new Promise(r => setTimeout(r, waitMs))]);
  }
  const cut = (s) => (s || '').slice(0, 300);
  const num = (v) => { const n = Number(String(v || '').trim()); return isFinite(n) && n > 0 ? n : 0; };
  const px = (v) => parseFloat(v) || 0;
  const dpr = window.devicePixelRatio || 1;
  return imgs.slice(0, maxImages).map(i => {
    const b = i.getBoundingClientRect();
    const cs = getComputedStyle(i);
    const vis = (typeof i.checkVisibility === 'function')
      ? i.checkVisibility({ opacityProperty: true, visibilityProperty: true })
      : (cs.display !== 'none' && cs.visibility !== 'hidden' && cs.opacity !== '0');
    const area = i.closest('header, nav, footer, aside, dialog, [role=banner], [role=navigation], [role=contentinfo], [role=dialog]');
    return { src: cut(i.getAttribute('src')), first_src: cut(i.getAttribute('data-qc-first-src')), data_src: cut(i.getAttribute('data-src') || i.getAttribute('data-lazy-src')),
             srcset: !!(i.getAttribute('srcset') || (i.parentElement && i.parentElement.tagName === 'PICTURE')),
             current: cut(i.currentSrc), complete: i.complete, w: i.naturalWidth, h: i.naturalHeight,
             rw: Math.round(b.width), rh: Math.round(b.height), loading: i.getAttribute('loading') || '',
             // rendered-size checks (qc6.image_rendered): the layout box without transforms, less border and padding
             v: 2, fit: cs.objectFit || 'fill', pos: (cs.objectPosition || '').slice(0, 40),
             cw: Math.max(0, i.offsetWidth - px(cs.borderLeftWidth) - px(cs.borderRightWidth) - px(cs.paddingLeft) - px(cs.paddingRight)),
             ch: Math.max(0, i.offsetHeight - px(cs.borderTopWidth) - px(cs.borderBottomWidth) - px(cs.paddingTop) - px(cs.paddingBottom)),
             vis: !!vis && b.width > 0 && b.height > 0, aw: num(i.getAttribute('width')), ah: num(i.getAttribute('height')),
             pic: !!(i.parentElement && i.parentElement.tagName === 'PICTURE'), dpr: dpr,
             x: Math.round(b.left + window.scrollX), y: Math.round(b.top + window.scrollY),
             area: area ? (area.getAttribute('role') || area.tagName.toLowerCase()) : '', alt: cut(i.getAttribute('alt')).slice(0, 120) };
  });
}"""


def state(el: Dict[str, Any]) -> str:
    if not el.get("current") and not (el.get("src") or el.get("data_src") or el.get("srcset")):
        return "no_source"
    if not el.get("current") or not el.get("complete"):     # a lazy image the browser never requested has no current
        return "pending"
    return "rendered" if int(el.get("w") or 0) > 0 else "failed"


def _norm(u: str, base: str) -> str:
    if not u or u.startswith("data:"):
        return ""
    p = urllib.parse.urlsplit(urllib.parse.urljoin(base, u.strip()))
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path or "/", p.query, ""))


def cross_check(target: str, page_url: str, elements: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The browser's view of image address `target` on `page_url` (see the module text for the statuses)."""
    t = _norm(target, page_url)
    refs = [e for e in elements or [] if t and t in (_norm(e.get("src") or "", page_url), _norm(e.get("first_src") or "", page_url),
                                                     _norm(e.get("data_src") or "", page_url), _norm(e.get("current") or "", page_url))]
    if not refs:
        return {"status": "not_on_page"}
    states = [state(e) for e in refs]
    shown_target = [e for e, s in zip(refs, states) if s == "rendered" and _norm(e.get("current") or "", page_url) == t]
    pick: Optional[Dict[str, Any]] = None
    if shown_target:
        status, pick = "rendered", shown_target[0]
    elif "failed" in states:
        status, pick = "failed", refs[states.index("failed")]
    elif len(refs) == 1 and states[0] == "rendered":
        status, pick = "replaced", refs[0]          # rendered, but not X (else it would be shown_target)
    elif all(s in ("pending", "no_source") for s in states):
        status, pick = "pending", refs[0]
    else:
        status, pick = "ambiguous", refs[0]          # several elements, mixed results: no verdict
    out = {"status": status, "elements": len(refs), "current_src": (pick or {}).get("current") or None,
           "natural": [pick.get("w"), pick.get("h")] if pick else None,
           "rendered_size": [pick.get("rw"), pick.get("rh")] if pick else None,
           "lazy": bool(pick and (pick.get("loading") == "lazy" or pick.get("data_src"))),
           "responsive": bool(pick and pick.get("srcset"))}
    if status == "replaced":
        out["verdict"] = "TEMPLATE_MISMATCH"
    elif status == "rendered":
        out["verdict"] = "RENDERS_IN_BROWSER"
    elif status == "failed":
        out["verdict"] = "BROKEN_IN_BROWSER"
    return out


def summary(elements: List[Dict[str, Any]]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for e in elements or []:
        out[state(e)] = out.get(state(e), 0) + 1
    return out
