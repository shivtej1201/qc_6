"""Interactions with a site's components (Website Intelligence WI-5), on the browser sample, for definitions with an
`interaction` setting only (opt-in):

    interaction: {click: ".faq-q", expect: {state: visible, selector: ".faq-a"}}

One click, then a short wait, then the expected result is checked:
    visible       the expected element is shown
    hidden        no expected element is shown (e.g. a modal closed)
    expanded      the expected element says aria-expanded="true" or is an open <details>
    text_changed  the component's text changed (e.g. a variant selector updating the price)

Safety: QC never types, never submits a form and never follows a link to another page. Before the click the
element is checked in the page: a link to another address, or a submit button / input inside a form, is not clicked
(the reason is kept). While interactions run, any navigation of the page's main frame is blocked by the browser
route (qc6.workers.wi_stage), so a script can't take the page elsewhere either. Interactions run after the page's
views and API calls were read, so they don't change what WI-2 to WI-4 observed.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

CLICK_MS = 3_000
SETTLE_MS = 600

SAFE_JS = """(el) => {
  const a = el.closest('a[href]');
  if (a) {
    const h = (a.getAttribute('href') || '').trim().toLowerCase();
    if (!(h === '' || h.startsWith('#') || h.startsWith('javascript:'))) return 'it is a link to another page';
  }
  const form = el.closest('form');
  if (form) {
    const tag = el.tagName;
    const type = (el.getAttribute('type') || (tag === 'BUTTON' ? 'submit' : '')).toLowerCase();
    if ((tag === 'BUTTON' && type === 'submit') || (tag === 'INPUT' && (type === 'submit' || type === 'image')))
      return 'it would submit a form';
  }
  return null;
}"""

STATE_JS = """([selectors, state, target]) => {
  const shown = (el) => {
    const r = el.getBoundingClientRect();
    if (!(r.width > 0 && r.height > 0)) return false;
    for (let e = el; e && e.nodeType === 1; e = e.parentElement) {
      const s = getComputedStyle(e);
      if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity) === 0) return false;
    }
    return true;
  };
  let text = null;
  for (const sel of selectors) {
    let el = null;
    try { el = document.querySelector(sel); } catch (e) {}
    if (el) { text = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 400); break; }
  }
  let targets = [];
  if (target) { try { targets = Array.from(document.querySelectorAll(target)); } catch (e) {} }
  return {text: text, shown: targets.some(shown),
          expanded: targets.some(t => t.getAttribute('aria-expanded') === 'true' || (t.tagName === 'DETAILS' && t.open))};
}"""


async def run(page, comp: Dict[str, Any]) -> Dict[str, Any]:
    """{"ran": bool, "ok": True / False / None, "why": text}. ok None: not run (nothing to click, or not safe)."""
    inter = comp["interaction"]
    exp = inter["expect"]
    sels = [inter["click"]] if inter.get("click") else comp["selectors"]
    loc = None
    for sel in sels:
        try:
            cand = page.locator(sel).first
            if await cand.count():
                loc = cand
                break
        except Exception:                                # noqa: BLE001  a selector the page's engine refuses
            continue
    if loc is None:
        return {"ran": False, "ok": None, "why": "Nothing to click on this page"}
    try:
        unsafe = await loc.evaluate(SAFE_JS)
    except Exception as e:                               # noqa: BLE001
        return {"ran": False, "ok": None, "why": f"Could not inspect the element: {_first(e)}"}
    if unsafe:
        return {"ran": False, "ok": None, "why": f"Not clicked: {unsafe}"}
    args = [comp["selectors"], exp["state"], exp.get("selector")]
    before = await page.evaluate(STATE_JS, args)
    url = page.url.split("#")[0]
    try:
        await loc.click(timeout=CLICK_MS)
    except Exception as e:                               # noqa: BLE001  covered, hidden, detached ...
        return {"ran": True, "ok": False, "why": f"The click didn't work: {_first(e)}"}
    await page.wait_for_timeout(SETTLE_MS)
    if page.url.split("#")[0] != url:
        return {"ran": True, "ok": False, "why": "The click changed the page address"}
    after = await page.evaluate(STATE_JS, args)
    state = exp["state"]
    if state == "visible":
        ok, why = after["shown"], ("Shown after the click" if after["shown"] else "Not shown after the click")
    elif state == "hidden":
        ok, why = not after["shown"], ("Hidden after the click" if not after["shown"] else "Still shown after the click")
    elif state == "expanded":
        ok, why = after["expanded"], ("Expanded after the click" if after["expanded"] else "Not expanded after the click")
    else:
        ok = after["text"] is not None and after["text"] != before["text"]
        why = "The text changed after the click" if ok else "The text did not change after the click"
    return {"ran": True, "ok": bool(ok), "why": why}


def _first(e: Exception) -> str:
    return (str(e).splitlines() or [type(e).__name__])[0][:150]


def failed(result: Optional[Dict[str, Any]]) -> bool:
    return bool(result and result.get("ran") and result.get("ok") is False)
