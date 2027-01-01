"""Observing a site's components (Website Intelligence WI-2), in the four views of qc6.wi.status:

  ssr        every crawled HTML page, from the HTML the crawl already holds (SsrObserver, no extra request)
  dom        in the browser, right after the document is parsed (domcontentloaded)
  hydrated   in the browser, after load and a bounded wait for the network to go quiet (the page's scripts settled)
  visible    in the browser: a matched element has a size, is not display:none / visibility:hidden / opacity 0

The browser views run on a sample (owner decision D2: a few pages per page type, plus the site's own list of
addresses); see qc6.workers.wi_stage. Values kept are short and redacted (qc6.wi.redact); a selector that matches
nothing on a page is "not found", and a view that was not observed stays None, which never counts as found.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from qc6.wi import components as WC, fields as WFD, redact, status as ST

TEXT_CHARS = 160
HTML_LIMIT = 3_000_000


def enabled(site_settings: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The site's enabled component definitions (already validated when saved; validated again, a stored definition
    that no longer passes is skipped rather than stopping the check)."""
    out = []
    for c in (site_settings or {}).get("components") or []:
        try:
            d = WC.validate_one(c)
        except WC.ComponentError:
            continue
        if d["enabled"]:
            out.append(d)
    return out


def _short(text: str) -> str:
    t = " ".join(str(text or "").split())
    t = t[:TEXT_CHARS] + ("…" if len(t) > TEXT_CHARS else "")
    return redact.redact(t)


_SAFE_VALUE = re.compile(r"^[A-Za-z0-9_\-:./]{2,80}$")


def _needs(tree: Any, out: List[str]) -> None:
    """Literal words a match needs in the raw HTML (class names, ids, attribute names and simple values), from the
    positive part of the selector only (never inside :not(), :has() or :is())."""
    name = type(tree).__name__
    if name == "Class":
        out.append(tree.class_name)
    elif name == "Hash":
        out.append(tree.id)
    elif name == "Attrib":
        out.append(tree.attrib)
        v = getattr(tree.value, "value", None) if tree.value is not None else None
        if tree.operator in ("=", "~=", "*=", "^=", "$=", "|=") and isinstance(v, str) and _SAFE_VALUE.match(v):
            out.append(v)
    elif name == "CombinedSelector":
        _needs(tree.selector, out)
        _needs(tree.subselector, out)
        return
    sub = getattr(tree, "selector", None)
    if sub is not None and name != "Element":
        _needs(sub, out)


def required_words(selector: str) -> List[List[str]]:
    """One list of required words per alternative of a selector group ("a.x, b.y"); an alternative with no
    literal words (e.g. "main > h1") gives [], which always runs."""
    from cssselect import parse
    alts = []
    for sel in parse(selector):
        words: List[str] = []
        _needs(sel.parsed_tree, words)
        alts.append(sorted({w.lower() for w in words if w}))
    return alts


_PLAIN_CLASS = re.compile(r"^\.(-?[_a-zA-Z][_a-zA-Z0-9-]*)$")


def _compile(sel: str, tr: Any, etree: Any):
    """A plain ".name" selector becomes ("class", name), answered from a per-page class index built in one pass
    (same elements, same document order as the translated XPath, whose normalize-space() scan per selector is the
    slow part); anything else is cssselect's XPath."""
    m = _PLAIN_CLASS.match(sel)
    return ("class", m.group(1)) if m else etree.XPath(tr.css_to_xpath(sel))


def _class_index(doc: Any) -> Dict[str, List[Any]]:
    idx: Dict[str, List[Any]] = {}
    for e in doc.iter():
        c = e.get("class") if isinstance(e.tag, str) else None
        if c:
            for tok in dict.fromkeys(c.split()):
                idx.setdefault(tok, []).append(e)
    return idx


class SsrObserver:
    """Matches each definition's CSS selectors against a page's server HTML (lxml, as custom extraction does).

    PERF: a selector is evaluated only when every literal word it needs (class names, ids, attribute names) is in
    the page's text, lower-cased; otherwise it cannot match and its XPath (the costly part) is skipped."""

    def __init__(self, comps: List[Dict[str, Any]]):
        from cssselect import HTMLTranslator
        from lxml import etree
        tr = HTMLTranslator()
        self.comps = [(c["key"], [(s, _compile(s, tr, etree), required_words(s)) for s in c["selectors"]])
                      for c in comps]
        self.attrs = {c["key"]: signal_attr(c) for c in comps if signal_attr(c)}
        # WI-9: the values to read inside a found component (plan rows, then each field's element)
        self.data = {}
        for c in comps:
            spec = c.get("data")
            if spec:
                plan = etree.XPath(tr.css_to_xpath(spec["plan_selector"])) if spec.get("plan_selector") else None
                fl = [(f, etree.XPath(tr.css_to_xpath(f["selector"])) if f.get("selector") else None)
                      for f in spec["fields"]]
                self.data[c["key"]] = (spec, plan, fl)

    @staticmethod
    def _may_match(words: List[List[str]], low: str) -> bool:
        return any(all(w in low for w in alt) for alt in words)

    def __bool__(self) -> bool:
        return bool(self.comps)

    def run(self, html: str) -> Dict[str, Dict[str, Any]]:
        if not self.comps or not html:
            return {}
        html = html[:HTML_LIMIT]
        if "\x00" in html[:8000]:                       # binary content served as a page: nothing to match
            return {k: {"found": False, "count": 0} for k, _ in self.comps}
        import lxml.html
        try:
            doc = lxml.html.document_fromstring(html.encode("utf-8", "replace"),
                                                parser=lxml.html.HTMLParser(encoding="utf-8", remove_comments=True))
        except Exception:                               # noqa: BLE001  not HTML at all
            return {k: {"found": False, "count": 0} for k, _ in self.comps}
        out: Dict[str, Dict[str, Any]] = {}
        low = html.lower()
        cls: Optional[Dict[str, List[Any]]] = None
        for key, sels in self.comps:
            hit = None
            for sel, xp, words in sels:
                if not self._may_match(words, low):
                    continue
                if isinstance(xp, tuple):
                    if cls is None:
                        cls = _class_index(doc)
                    res = list(cls.get(xp[1], ()))
                else:
                    try:
                        res = [x for x in xp(doc) if hasattr(x, "tag")]
                    except Exception:                   # noqa: BLE001
                        res = []
                if res:
                    hit = (sel, res)
                    break
            if hit:
                sel, res = hit
                out[key] = {"found": True, "count": len(res), "selector": sel, "text": _short(res[0].text_content())}
                if key in self.attrs:
                    out[key]["attr"] = _signal_value(res[0].get(self.attrs[key]))
                if key in self.data:
                    out[key]["data"] = self._read_data(self.data[key], res[0])
            else:
                out[key] = {"found": False, "count": 0}
        return out


    @staticmethod
    def _read_data(d, el) -> List[Dict[str, Any]]:
        spec, plan, fl = d
        try:
            scopes = [x for x in plan(el) if hasattr(x, "tag")][:WFD.MAX_PLANS] if plan is not None else [el]
        except Exception:                               # noqa: BLE001
            scopes = []
        raws = []
        for s in scopes:
            o: Dict[str, Any] = {}
            for f, xp in fl:
                t = s
                if xp is not None:
                    try:
                        hit = [x for x in xp(s) if hasattr(x, "tag")]
                    except Exception:                   # noqa: BLE001
                        hit = []
                    t = hit[0] if hit else None
                o[f["name"]] = None if t is None else (t.get(f["attribute"]) if f.get("attribute") else element_text(t))
            raws.append(o)
        return WFD.read_plans(spec, raws)


def element_text(el: Any) -> str:
    """An element's text with a space between text nodes (as the browser side reads it), scripts and styles left out:
    "<span>₹4,167</span><span>12 months</span>" is "₹4,167 12 months", not "₹4,16712 months"."""
    parts = el.xpath(".//text()[not(ancestor::script) and not(ancestor::style) and not(ancestor::noscript) "
                     "and not(ancestor::template)]")
    return " ".join(" ".join(parts).split())[:WFD.SCOPE_CHARS]


def signal_attr(c: Dict[str, Any]) -> Optional[str]:
    """The attribute a finance component's auto-lead signal is read from, if that is how it is configured."""
    sig = (c.get("finance") or {}).get("auto_lead_signal")
    return sig["name"] if sig and sig["kind"] == "attribute" else None


def _signal_value(v: Any) -> Optional[str]:
    """A signal's value is compared with the definition's yes / no values only: kept short, None when absent."""
    if v is None:
        return None
    t = " ".join(str(v).split())[:50]
    return None if redact.sensitive_text(t) else t


# Run in the page with [{key, selectors}]; returns {key: {found, count, visible, selector, text}}. Read-only: it
# never clicks, types or changes the page.
BROWSER_JS = """(comps) => {
  const out = {};
  const txt = (el) => {          // text nodes joined with spaces, scripts and styles left out (as the server side)
    const parts = [];
    const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    let n;
    while ((n = w.nextNode())) {
      let skip = false;
      for (let p = n.parentElement; p && p !== el.parentElement; p = p.parentElement) {
        if (/^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE)$/.test(p.tagName)) { skip = true; break; }
      }
      if (!skip) parts.push(n.nodeValue);
    }
    return parts.join(' ').replace(/\\s+/g, ' ').trim().slice(0, 2000);
  };
  const shown = (el) => {
    const r = el.getBoundingClientRect();
    if (!(r.width > 0 && r.height > 0)) return false;
    for (let e = el; e && e.nodeType === 1; e = e.parentElement) {
      const s = getComputedStyle(e);
      if (s.display === 'none' || s.visibility === 'hidden' || s.visibility === 'collapse' || parseFloat(s.opacity) === 0) return false;
    }
    return true;
  };
  for (const c of comps) {
    let res = null, used = null;
    for (const sel of c.selectors) {
      let found = [];
      try { found = Array.from(document.querySelectorAll(sel)); } catch (e) { found = []; }
      if (found.length) { res = found; used = sel; break; }
    }
    if (!res) { out[c.key] = {found: false, count: 0, visible: false}; continue; }
    const vis = res.find(shown);
    const first = vis || res[0];
    out[c.key] = {found: true, count: res.length, selector: used, visible: !!vis,
                  attr: c.attr ? first.getAttribute(c.attr) : null,
                  text: ((vis || res[0]).innerText || (vis || res[0]).textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 400)};
    if (c.data) {                // WI-9: the raw text (or attribute) of each field, per plan row
      let scopes = [first];
      if (c.data.plan) { try { scopes = Array.from(first.querySelectorAll(c.data.plan)).slice(0, 12); } catch (e) { scopes = []; } }
      out[c.key].data = scopes.map((s) => {
        const o = {};
        for (const f of c.data.fields) {
          let t = s;
          if (f.selector) { try { t = s.matches(f.selector) ? s : s.querySelector(f.selector); } catch (e) { t = null; } }
          o[f.name] = !t ? null : (f.attribute ? t.getAttribute(f.attribute) : txt(t));
        }
        return o;
      });
    }
  }
  return out;
}"""


def browser_args(comps: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{"key": c["key"], "selectors": c["selectors"], "attr": signal_attr(c),
             "data": ({"plan": c["data"].get("plan_selector"), "fields": WFD.raw_targets(c["data"])}
                      if c.get("data") else None)} for c in comps]


def clean_browser(raw: Any, comps: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """The page's answer, trusted no further than its shape: booleans, a count, a short redacted text."""
    out: Dict[str, Dict[str, Any]] = {}
    raw = raw if isinstance(raw, dict) else {}
    for c in comps:
        v = raw.get(c["key"]) if isinstance(raw.get(c["key"]), dict) else {}
        found = bool(v.get("found"))
        d: Dict[str, Any] = {"found": found, "count": int(v.get("count") or 0) if found else 0,
                             "visible": bool(v.get("visible")) if found else False}
        if found:
            if isinstance(v.get("selector"), str) and v["selector"] in c["selectors"]:
                d["selector"] = v["selector"]
            d["text"] = _short(v.get("text") or "")
            if signal_attr(c):
                d["attr"] = _signal_value(v.get("attr"))
            if c.get("data"):
                d["data"] = WFD.read_plans(c["data"], v.get("data"))
        out[c["key"]] = d
    return out


def page_status(defn: Dict[str, Any], url: str, page_type: Optional[str], ssr: Optional[Dict[str, Any]],
                dom: Optional[Dict[str, Any]] = None, hydrated: Optional[Dict[str, Any]] = None,
                mismatch: bool = False, failed: bool = False) -> Dict[str, Any]:
    """One component on one page: views (found True / False, None when not observed) and its status."""
    views: Dict[str, Optional[bool]] = {
        "ssr": None if ssr is None else bool(ssr.get("found")),
        "dom": None if dom is None else bool(dom.get("found")),
        "hydrated": None if hydrated is None else bool(hydrated.get("found")),
        "visible": None if hydrated is None else bool(hydrated.get("visible")),
    }
    applies = WC.applies(defn, url, page_type)
    status = ST.derive(defn["expectation"], applies, views, failed=failed, mismatch=mismatch)
    # found by the browser but not in the server HTML: crawlers that read the HTML don't see it
    client_only = views["ssr"] is False and bool(views["dom"] or views["hydrated"])
    # in the DOM after scripts, but not shown
    hidden = bool(views["hydrated"]) and views["visible"] is False
    return {"views": views, "applies": applies, "status": status, "client_only": client_only, "hidden": hidden}
