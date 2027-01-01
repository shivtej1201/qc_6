"""Per-site component definitions (Website Intelligence), stored in the site's settings under "components".

A definition says what to look for and where it belongs; it never contains sample values or findings. Selectors are
CSS, validated the way custom extraction validates them (qc6.extraction). Example (YAML):

    components:
      - key: price_block
        label: Price block
        type: price
        selectors: [".price-box", "[data-role=price]"]
        expected_on: {page_types: [PDP], url_patterns: ["^/p/"]}
        expectation: required          # required | optional | forbidden
        priority: P1                   # P0 | P1 | P2 | P3 | hygiene (default P2)
        owner_team: Frontend
      - key: finance_widget
        type: finance
        selectors: ["[data-component=finance]"]
        finance:
          auto_lead_signal: {kind: attribute, name: data-auto-lead, yes_values: ["true"], no_values: ["false"]}
        api: {url_pattern: "/api/finance/", fields: ["data.plans[].months", "data.plans[].amount"]}
        data:                          # WI-9: the values inside it (finance / EMI: read from the text when omitted)
          plan_selector: ".emi-row"    # optional: an EMI table, one plan per row
          fields:
            - {name: emi_amount, selector: ".emi", required: true, api_field: "data.plans[].amount"}
            - {name: tenure_months, selector: ".months", api_field: "data.plans[].months"}
            - {name: interest_rate}    # found in the text ("10.5% p.a.", "No cost EMI")

Rules kept here, from the brief: a missing component is not P0 by default (P2); the auto-lead flag is YES / NO only
from its configured signal, UNKNOWN otherwise, never from EMI visibility; API fields are an allowlist and pass the
redaction in qc6.wi.redact.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from qc6.wi import fields as WFD
from qc6.wi.redact import PathError, validate_paths
from qc6.wi.status import EXPECTATIONS

MAX_COMPONENTS = 100
MAX_SELECTORS = 5
MAX_PATTERNS = 20
PRIORITIES = ("P0", "P1", "P2", "P3", "hygiene")
DEFAULT_PRIORITY = "P2"
SIGNAL_KINDS = ("attribute", "api_field", "datalayer_key")
_KEY = re.compile(r"^[a-z][a-z0-9_]{1,59}$")

# built-in component types: what each is, and the checks later phases run on it (WI-2 .. WI-5)
TYPES: Dict[str, Dict[str, Any]] = {
    "header": {"label": "Header", "checks": ["presence", "visible"]},
    "navigation": {"label": "Navigation / mega menu", "checks": ["presence", "links_crawlable", "opens"]},
    "breadcrumb": {"label": "Breadcrumb", "checks": ["presence", "links_crawlable"]},
    "gallery": {"label": "Product gallery", "checks": ["presence", "images_load", "alt_text", "lazy_src"]},
    "title": {"label": "Product title", "checks": ["presence", "matches_structured_data"]},
    "rating": {"label": "Rating / reviews badge", "checks": ["presence", "value_in_ssr", "structured_data_rating"]},
    "price": {"label": "Price block", "checks": ["presence", "value_in_ssr", "consistent_across_views"]},
    "emi": {"label": "EMI / instalment block", "checks": ["presence", "value_in_ssr", "consistent_across_views"]},
    "finance": {"label": "Finance / loan offer component", "checks": ["presence", "plans_listed", "auto_lead_flag",
                                                                        "api_response"]},
    "store_locator": {"label": "Store / dealer locator", "checks": ["presence", "api_response", "found_state"]},
    "cta": {"label": "Call to action button", "checks": ["presence", "visible", "clickable", "accessible_name"]},
    "modal": {"label": "Modal / popup", "checks": ["opens", "closes", "focus_trap"]},
    "accordion": {"label": "Accordion / FAQ", "checks": ["presence", "content_in_ssr", "opens", "faq_structured_data"]},
    "variant_selector": {"label": "Variant selector", "checks": ["presence", "links_crawlable", "updates_values"]},
    "read_more": {"label": "Read more / expand", "checks": ["presence", "content_in_ssr", "expands"]},
    "link_block": {"label": "Link block", "checks": ["presence", "links_crawlable", "grouped_by_heading"]},
    "form": {"label": "Form", "checks": ["presence", "labels", "validation_message"]},
    "badge": {"label": "Badge / trust mark", "checks": ["presence", "visible"]},
    "analytics_tag": {"label": "Analytics / tag manager", "checks": ["presence", "events"]},
    "custom": {"label": "Other component", "checks": ["presence"]},
}


class ComponentError(ValueError):
    pass


def _css_ok(sel: str) -> Optional[str]:
    from cssselect import GenericTranslator, SelectorError
    try:
        GenericTranslator().css_to_xpath(sel)
        return None
    except SelectorError as e:
        return str(e)


def _patterns(v: Any, what: str, key: str) -> List[str]:
    if v is None:
        return []
    if not isinstance(v, list) or len(v) > MAX_PATTERNS:
        raise ComponentError(f"{key}: give up to {MAX_PATTERNS} {what}.")
    out = []
    for p in v:
        p = str(p or "").strip()[:200]
        if not p:
            continue
        if what == "address patterns":
            try:
                re.compile(p)
            except re.error as e:
                raise ComponentError(f"{key}: the address pattern '{p[:60]}' doesn't work ({e}).")
        out.append(p)
    return out


def _signal(v: Any, key: str) -> Optional[Dict[str, Any]]:
    if v in (None, {}):
        return None
    if not isinstance(v, dict):
        raise ComponentError(f"{key}: the auto-lead signal needs a kind and a name.")
    kind, name = str(v.get("kind") or ""), str(v.get("name") or "").strip()[:200]
    if kind not in SIGNAL_KINDS:
        raise ComponentError(f"{key}: the auto-lead signal kind is attribute, api_field or datalayer_key.")
    if not name:
        raise ComponentError(f"{key}: name the attribute, API field or dataLayer key that says yes or no.")
    if kind == "api_field":
        try:
            validate_paths([name])
        except PathError as e:
            raise ComponentError(f"{key}: {e}")
    yes = [str(x)[:50] for x in (v.get("yes_values") or ["true", "yes", "1"])][:10]
    no = [str(x)[:50] for x in (v.get("no_values") or ["false", "no", "0"])][:10]
    if {y.lower() for y in yes} & {n.lower() for n in no}:
        raise ComponentError(f"{key}: a value can't mean both yes and no.")
    return {"kind": kind, "name": name, "yes_values": yes, "no_values": no}


INTERACTION_STATES = ("visible", "hidden", "text_changed", "expanded")


def _interaction(v: Any, key: str) -> Dict[str, Any]:
    """What to click (the component itself, or a selector inside the page) and what should happen. Only a click;
    QC never types, submits a form or follows a link to another page (checked in the page before clicking)."""
    if not isinstance(v, dict):
        raise ComponentError(f"{key}: an interaction says what to click and what should happen.")
    click = str(v.get("click") or "").strip()[:300] or None
    if click:
        err = _css_ok(click)
        if err:
            raise ComponentError(f"{key}: the click selector '{click[:80]}' doesn't work ({err}).")
    exp = v.get("expect") or {}
    if not isinstance(exp, dict) or str(exp.get("state") or "") not in INTERACTION_STATES:
        raise ComponentError(f"{key}: the expected result's state is one of {', '.join(INTERACTION_STATES)}.")
    target = str(exp.get("selector") or "").strip()[:300] or None
    if exp["state"] in ("visible", "hidden", "expanded") and not target:
        raise ComponentError(f"{key}: say which element should be {exp['state']} after the click.")
    if target:
        err = _css_ok(target)
        if err:
            raise ComponentError(f"{key}: the expected element selector '{target[:80]}' doesn't work ({err}).")
    return {"click": click, "expect": {"state": exp["state"], "selector": target}}


def validate_one(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise ComponentError("Each component needs a key, a type and at least one selector.")
    key = str(raw.get("key") or "").strip()
    if not _KEY.match(key):
        raise ComponentError(f"'{key[:60]}': a key is 2-60 lower-case letters, digits or _ and starts with a letter.")
    ctype = str(raw.get("type") or "custom")
    if ctype not in TYPES:
        raise ComponentError(f"{key}: unknown type '{ctype[:40]}' (one of {', '.join(TYPES)}).")
    sels = raw.get("selectors")
    if isinstance(sels, str):
        sels = [sels]
    if not isinstance(sels, list) or not sels or len(sels) > MAX_SELECTORS:
        raise ComponentError(f"{key}: give 1 to {MAX_SELECTORS} CSS selectors.")
    clean_sels = []
    for s in sels:
        s = str(s or "").strip()[:300]
        err = _css_ok(s) if s else "empty"
        if err:
            raise ComponentError(f"{key}: the CSS selector '{s[:80]}' doesn't work ({err}).")
        clean_sels.append(s)
    exp = raw.get("expected_on") or {}
    if not isinstance(exp, dict):
        raise ComponentError(f"{key}: expected_on lists page_types and/or url_patterns.")
    expectation = str(raw.get("expectation") or "optional")
    if expectation not in EXPECTATIONS:
        raise ComponentError(f"{key}: expectation is required, optional or forbidden.")
    priority = str(raw.get("priority") or DEFAULT_PRIORITY)
    if priority not in PRIORITIES:
        raise ComponentError(f"{key}: priority is one of {', '.join(PRIORITIES)}.")
    out: Dict[str, Any] = {
        "key": key, "label": " ".join(str(raw.get("label") or TYPES[ctype]["label"]).split())[:80], "type": ctype,
        "selectors": clean_sels,
        "expected_on": {"page_types": _patterns(exp.get("page_types"), "page types", key),
                        "url_patterns": _patterns(exp.get("url_patterns"), "address patterns", key)},
        "expectation": expectation, "priority": priority,
        "owner_team": " ".join(str(raw.get("owner_team") or "").split())[:60] or None,
        "enabled": bool(raw.get("enabled", True)),
    }
    fin = raw.get("finance")
    if fin is not None:
        if ctype != "finance":
            raise ComponentError(f"{key}: finance settings belong to a component of type finance.")
        if not isinstance(fin, dict):
            raise ComponentError(f"{key}: finance settings are a list of named settings.")
        out["finance"] = {"auto_lead_signal": _signal(fin.get("auto_lead_signal"), key),
                          "plans_field": str(fin.get("plans_field") or "").strip() or None}
    api = raw.get("api")
    if api is not None:
        if not isinstance(api, dict) or not str(api.get("url_pattern") or "").strip():
            raise ComponentError(f"{key}: an API setting needs the address pattern of the call to watch.")
        pat = str(api["url_pattern"]).strip()[:200]
        try:
            re.compile(pat)
        except re.error as e:
            raise ComponentError(f"{key}: the API address pattern doesn't work ({e}).")
        try:
            fields = validate_paths(api.get("fields"))
        except PathError as e:
            raise ComponentError(f"{key}: {e}")
        vf = str(api.get("value_field") or "").strip() or None
        if vf and vf not in fields:
            raise ComponentError(f"{key}: the value field '{vf[:80]}' must be one of the API fields kept.")
        out["api"] = {"url_pattern": pat, "fields": fields, **({"value_field": vf} if vf else {})}
    inter = raw.get("interaction")
    if inter is not None:
        out["interaction"] = _interaction(inter, key)
    res = raw.get("results_field")
    if res is not None:
        if ctype != "store_locator":
            raise ComponentError(f"{key}: a results field belongs to a component of type store_locator.")
        if str(res) not in ((out.get("api") or {}).get("fields") or []):
            raise ComponentError(f"{key}: the results field must be one of the API fields kept.")
        out["results_field"] = str(res)
    fin_out = out.get("finance")
    if fin_out:
        kept = (out.get("api") or {}).get("fields") or []
        if fin_out["plans_field"] and fin_out["plans_field"] not in kept:
            raise ComponentError(f"{key}: the plans field must be one of the API fields kept.")
        sig = fin_out["auto_lead_signal"]
        if sig and sig["kind"] == "api_field" and sig["name"] not in kept:
            raise ComponentError(f"{key}: an auto-lead signal read from the API must be one of the API fields kept.")
        if not fin_out["plans_field"]:
            fin_out.pop("plans_field")
    try:                                                # WI-9: the values to read inside the component
        data = WFD.validate(raw.get("data"), key, ctype, (out.get("api") or {}).get("fields") or [])
    except WFD.FieldError as e:
        raise ComponentError(str(e))
    if data:
        out["data"] = data
    return out


def validate(raw: Any) -> List[Dict[str, Any]]:
    """Clean a site's component list; raises ComponentError in plain words."""
    if isinstance(raw, dict) and "components" in raw:
        raw = raw["components"]
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ComponentError("Components must be a list.")
    if len(raw) > MAX_COMPONENTS:
        raise ComponentError(f"Up to {MAX_COMPONENTS} components a site.")
    out = [validate_one(r) for r in raw]
    keys = [c["key"] for c in out]
    dup = sorted({k for k in keys if keys.count(k) > 1})
    if dup:
        raise ComponentError(f"Give each component its own key ({', '.join(dup)} is used twice).")
    return out


def applies(defn: Dict[str, Any], url: str, page_type: Optional[str]) -> bool:
    """Whether a page is one the definition covers: no page types and no patterns means every page."""
    exp = defn.get("expected_on") or {}
    types, pats = exp.get("page_types") or [], exp.get("url_patterns") or []
    if not types and not pats:
        return True
    if page_type and any(str(page_type).upper() == t.upper() for t in types):
        return True
    import urllib.parse
    path = urllib.parse.urlsplit(url).path or "/"
    return any(re.search(p, path) or re.search(p, url) for p in pats)


def auto_lead(signal: Optional[Dict[str, Any]], observed: Any) -> str:
    """YES / NO from the configured signal's observed value; UNKNOWN without a signal, without a value, or with a
    value the definition doesn't name. Never inferred from anything else (EMI visibility included)."""
    if not signal or observed is None:
        return "UNKNOWN"
    v = str(observed).strip().lower()
    if v in {y.lower() for y in signal["yes_values"]}:
        return "YES"
    if v in {n.lower() for n in signal["no_values"]}:
        return "NO"
    return "UNKNOWN"


def _for_export(c: Dict[str, Any]) -> Dict[str, Any]:
    """A definition as a person would write it: the automatic value reading of a finance / EMI component is left
    out when nothing about it was changed (importing it back gives the same definition)."""
    d = c.get("data")
    if d and d.get("auto"):
        rest = {k: v for k, v in c.items() if k != "data"}
        if d.get("plan_selector") is None and str(d.get("tolerance_percent")) == str(WFD.DEFAULT_TOLERANCE):
            return rest
        return {**rest, "data": {"auto": True, "plan_selector": d.get("plan_selector"),
                                 "tolerance_percent": d.get("tolerance_percent")}}
    return c


def export(components: List[Dict[str, Any]], fmt: str = "yaml") -> str:
    data = {"components": [_for_export(c) for c in components]}
    if fmt == "json":
        return json.dumps(data, indent=2, ensure_ascii=False)
    import yaml
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


MAX_IMPORT_BYTES = 256_000


def parse_import(text: str) -> List[Dict[str, Any]]:
    """Components from YAML or JSON text (safe loader only), validated."""
    if len(text.encode("utf-8", "replace")) > MAX_IMPORT_BYTES:
        raise ComponentError(f"The file is over {MAX_IMPORT_BYTES // 1000} kB.")
    import yaml
    try:
        data = yaml.safe_load(text)                    # JSON is YAML too
    except yaml.YAMLError as e:
        raise ComponentError(f"The file isn't valid YAML or JSON ({str(e).splitlines()[0][:120]}).")
    return validate(data)
