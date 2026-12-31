"""Values inside a component (Website Intelligence WI-9): not only whether a finance, EMI or price block is on the
page, but what it says (the EMI amount, the tenure, the interest rate, the price, the down payment...) and whether
those values hold together.

Where a value is read
  * In the server HTML and in the page after scripts, from the component's own element. If the definition names a
    plan selector (an EMI table), it is read in each matching row: one plan per row, up to MAX_PLANS.
  * A field can name a CSS selector inside the component, an attribute, a regular expression with one group, and an
    allowlisted field of the component's API (qc6.wi.redact). If it names none of these, the value is read from the
    component's text with the generic labelled patterns below (AUTO), e.g. "EMI ₹4,167/month", "12 months",
    "10.5% p.a.", "No cost EMI". Finance and EMI components without a field list get every known field this way.
  * Read values are kept short and redacted. A value that is not on the page is left out. It is never filled in,
    and no EMI option is ever invented.

What is checked (checks())
  * sources_agree    each value is the same in every source that shows it (server HTML, page after scripts, API)
  * emi_arithmetic   EMI = what the price (less the down payment, or the loan amount), the tenure and the rate shown
                     give, by the reducing-balance or the flat-rate method, within a tolerance (default 1 %, at
                     least 1 unit). A rate of 0 (or "no cost") means price / tenure. The expected EMI is calculated
                     for this check from values the page showed, and it is labelled as calculated. Without a rate
                     the EMI is not checked, except that it can't be the whole price or more.
  * price_matches    a price shown in the component is the page's price (the agreed amount of its price blocks)
  * tenure_offered   a tenure shown is one of the plans the component's API returned
  * required         a field the definition marks required was read
Every result is ok, mismatch or not_checked (the inputs were not all on the page). not_checked is never ok.
"""
from __future__ import annotations

import math
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from qc6.wi import redact

MAX_FIELDS = 12
MAX_PLANS = 12
RAW_CHARS = 80
SCOPE_CHARS = 2000
DEFAULT_TOLERANCE = Decimal("1")          # percent
KINDS = ("amount", "months", "percent", "number", "text")
# name -> (kind, label)
KNOWN: Dict[str, Tuple[str, str]] = {
    "price": ("amount", "Price"),
    "emi_amount": ("amount", "EMI amount"),
    "tenure_months": ("months", "Tenure (months)"),
    "interest_rate": ("percent", "Interest rate (% a year)"),
    "down_payment": ("amount", "Down payment"),
    "loan_amount": ("amount", "Loan amount"),
    "processing_fee": ("amount", "Processing fee"),
}
AUTO_TYPES = ("finance", "emi")
AUTO_FIELDS = ("emi_amount", "tenure_months", "interest_rate", "price", "down_payment", "loan_amount", "processing_fee")
VIEWS = ("ssr", "hydrated", "api")
VIEW_LABEL = {"ssr": "Server HTML", "hydrated": "Page after scripts", "api": "Page API"}
_NAME = re.compile(r"^[a-z][a-z0-9_]{1,39}$")


class FieldError(ValueError):
    pass


# ---- reading numbers --------------------------------------------------------------------------------------------
_CUR = r"(?:₹|rs\.?|inr|\$|usd|€|eur|£|gbp)"
# an amount: 1,299 / 1,00,000 / 12 999 (non-breaking spaces only: a plain space separates two numbers) / 4167.50
_NUM = r"\d{1,3}(?:[,\u00a0\u202f]\d{2,3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?"
_AMT = rf"(?:{_CUR}\s*)?(?:{_NUM})"
_AMOUNT_RE = re.compile(rf"(?<![\w.])({_NUM})(?![\d])", re.I)
_GAP = r"[^\d₹$€£%]{0,30}?"                     # words between a label and its amount ("EMI starts at ₹")
_ZERO_RATE = re.compile(r"\b(?:no[\s-]?cost|zero[\s-]?cost|interest[\s-]?free|zero\s+interest)\b", re.I)


def _dec(s: str) -> Optional[Decimal]:
    try:
        return Decimal(re.sub(r"[,\u00a0\u202f]", "", s))
    except InvalidOperation:
        return None


def amount(text: Any) -> Optional[Decimal]:
    """The first amount in a text or number ("₹4,167/month" -> 4167). None without one."""
    if text is None or isinstance(text, bool):
        return None
    if isinstance(text, (int, float, Decimal)):
        d = _dec(str(text))
        return d if d is not None and d >= 0 else None
    m = _AMOUNT_RE.search(str(text))
    return _dec(m.group(1)) if m else None


def months(text: Any) -> Optional[int]:
    """A tenure in months: "12 months", "24 EMIs", "x 12", "2 years" (24), or a bare number. 1-360, else None."""
    if text is None or isinstance(text, bool):
        return None
    t = str(text)
    y = re.search(r"(\d{1,2})\s*(?:years?|yrs?)\b", t, re.I)
    if y and not re.search(r"\d\s*(?:months?|mths?|mos?|emis?)\b", t, re.I):
        n = int(y.group(1)) * 12
    else:
        m = re.search(r"(\d{1,3})", t)
        if not m:
            return None
        n = int(m.group(1))
    return n if 1 <= n <= 360 else None


def percent(text: Any) -> Optional[Decimal]:
    """A yearly rate: "10.5% p.a." -> 10.5, "No cost EMI" / "0% interest" -> 0. 0-100, else None."""
    if text is None or isinstance(text, bool):
        return None
    t = str(text)
    if _ZERO_RATE.search(t):
        return Decimal("0")
    m = re.search(r"(\d{1,2}(?:\.\d{1,3})?)\s*%", t) or re.fullmatch(r"\s*(\d{1,2}(?:\.\d{1,3})?)\s*", t)
    if not m:
        return None
    d = _dec(m.group(1))
    return d if d is not None and 0 <= d <= 100 else None


def number(text: Any) -> Optional[Decimal]:
    m = re.search(r"-?\d+(?:\.\d+)?", str(text or ""))
    return _dec(m.group(0)) if m else None


PARSE = {"amount": amount, "months": months, "percent": percent, "number": number}

# ---- the generic labelled patterns (AUTO) -------------------------------------------------------------------------
# Each is (regex, group): what a page usually prints next to the value. Tried in order; the first match wins.
AUTO: Dict[str, List[Tuple[re.Pattern, int]]] = {
    "emi_amount": [
        (re.compile(rf"({_AMT})\s*[x×]\s*\d{{1,3}}\b", re.I), 1),                                  # ₹4,167 x 12
        (re.compile(rf"\b\d{{1,3}}\s*(?:emis?|instal(?:l)?ments?)\s+of\s+({_AMT})", re.I), 1),       # 6 EMIs of ₹7,750
        (re.compile(rf"\bemi\b{_GAP}({_AMT})", re.I), 1),                                           # EMI from ₹999
        (re.compile(rf"\b(?:monthly\s+)?instal(?:l)?ments?\b{_GAP}({_AMT})", re.I), 1),
        (re.compile(rf"({_AMT})\s*(?:/\s*(?:mo|month|mth)\b|per\s+month\b|a\s+month\b|p\.\s?m\.|monthly\b)", re.I), 1),
    ],
    "tenure_months": [
        (re.compile(rf"{_AMT}\s*[x×]\s*(\d{{1,3}})\b", re.I), 1),                                   # ₹4,167 x 12
        (re.compile(r"(?<![\d/.,])(\d{1,3})\s*(?:months?|mths?|mos?)\b(?!\s*(?:warranty|guarantee|old|free))", re.I), 1),
        (re.compile(r"(?<![\d/.,])(\d{1,3})\s*emis\b", re.I), 1),
        (re.compile(r"\b(?:tenure|for|over)\s*(?:of\s*)?(\d{1,2}\s*(?:years?|yrs?))\b(?!\s*(?:warranty|guarantee))", re.I), 1),
    ],
    "interest_rate": [
        (re.compile(r"(\d{1,2}(?:\.\d{1,3})?\s*%)\s*(?:p\.?\s?a\.?|per\s+annum|a\s+year|interest|roi|apr|rate)", re.I), 1),
        (re.compile(r"\b(?:interest(?:\s+rate)?|roi|apr|rate\s+of\s+interest)\s*(?:of|:|@|at|is)?\s*(\d{1,2}(?:\.\d{1,3})?\s*%)", re.I), 1),
        (_ZERO_RATE, 0),
    ],
    "price": [(re.compile(rf"\b(?:price|mrp|product\s+value|on\s+(?:a\s+)?purchase\s+of)\b{_GAP}({_AMT})", re.I), 1)],
    "down_payment": [(re.compile(rf"\b(?:down[\s-]?payment|advance\s+payment)\b{_GAP}({_AMT})", re.I), 1),
                     (re.compile(rf"({_AMT})\s*down\b", re.I), 1)],
    "loan_amount": [(re.compile(rf"\b(?:loan\s+amount|loan\s+of|finance\s+amount|amount\s+financed)\b{_GAP}({_AMT})", re.I), 1)],
    "processing_fee": [(re.compile(rf"\bprocessing\s+fees?\b{_GAP}({_AMT})", re.I), 1)],
}


# ---- definitions ------------------------------------------------------------------------------------------------
def _css_ok(sel: str) -> Optional[str]:
    from cssselect import GenericTranslator, SelectorError
    try:
        GenericTranslator().css_to_xpath(sel)
        return None
    except SelectorError as e:
        return str(e)


def validate(raw: Any, key: str, ctype: str, api_fields: List[str]) -> Optional[Dict[str, Any]]:
    """A component's "data" setting, cleaned. Finance and EMI components without one get AUTO for every known field.
    Raises FieldError in plain words."""
    if raw is None:
        return auto_spec() if ctype in AUTO_TYPES else None
    if not isinstance(raw, dict):
        raise FieldError(f"{key}: data lists the fields to read (and optionally a plan selector).")
    plan = str(raw.get("plan_selector") or "").strip()[:300] or None
    if plan:
        err = _css_ok(plan)
        if err:
            raise FieldError(f"{key}: the plan selector '{plan[:80]}' doesn't work ({err}).")
    tol = raw.get("tolerance_percent", DEFAULT_TOLERANCE)
    try:
        tol = Decimal(str(tol))
    except InvalidOperation:
        raise FieldError(f"{key}: the tolerance is a percentage between 0 and 10.")
    if not Decimal("0") <= tol <= Decimal("10"):
        raise FieldError(f"{key}: the tolerance is a percentage between 0 and 10.")
    fields_raw = raw.get("fields")
    if fields_raw is None or raw.get("auto") is True:   # auto: the known fields from the text (as exported)
        if ctype not in AUTO_TYPES:
            raise FieldError(f"{key}: list the fields to read in this component.")
        return {**auto_spec(), "plan_selector": plan, "tolerance_percent": str(tol)}
    if not isinstance(fields_raw, list) or not fields_raw or len(fields_raw) > MAX_FIELDS:
        raise FieldError(f"{key}: give 1 to {MAX_FIELDS} fields.")
    out, names = [], set()
    for f in fields_raw:
        if isinstance(f, str):
            f = {"name": f}
        if not isinstance(f, dict):
            raise FieldError(f"{key}: each field has a name (for example emi_amount).")
        name = str(f.get("name") or "").strip()
        if not _NAME.match(name):
            raise FieldError(f"{key}: the field name '{name[:40]}' is 2-40 lower-case letters, digits or _.")
        if name in names:
            raise FieldError(f"{key}: the field {name} is listed twice.")
        names.add(name)
        kind = str(f.get("kind") or (KNOWN[name][0] if name in KNOWN else "text"))
        if kind not in KINDS:
            raise FieldError(f"{key}: {name}: the kind is one of {', '.join(KINDS)}.")
        if name in KNOWN and kind != KNOWN[name][0]:
            raise FieldError(f"{key}: {name} is always read as {KNOWN[name][0]}.")
        d: Dict[str, Any] = {"name": name, "kind": kind, "required": bool(f.get("required", False))}
        sel = str(f.get("selector") or "").strip()[:300] or None
        if sel:
            err = _css_ok(sel)
            if err:
                raise FieldError(f"{key}: {name}: the selector '{sel[:80]}' doesn't work ({err}).")
            d["selector"] = sel
        attr = str(f.get("attribute") or "").strip()[:80] or None
        if attr:
            if not re.fullmatch(r"[A-Za-z_:][-A-Za-z0-9_:.]*", attr):
                raise FieldError(f"{key}: {name}: '{attr[:40]}' is not an attribute name.")
            d["attribute"] = attr
        pat = str(f.get("pattern") or "").strip()[:200] or None
        if pat:
            try:
                rx = re.compile(pat, re.I)
            except re.error as e:
                raise FieldError(f"{key}: {name}: the pattern doesn't work ({e}).")
            if rx.groups > 1:
                raise FieldError(f"{key}: {name}: the pattern has at most one group (the value).")
            d["pattern"] = pat
        af = str(f.get("api_field") or "").strip() or None
        if af:
            if af not in api_fields:
                raise FieldError(f"{key}: {name}: the API field '{af[:80]}' must be one of the API fields kept.")
            d["api_field"] = af
        if not (sel or attr or pat) and name not in AUTO and not af:
            raise FieldError(f"{key}: {name}: say where the value is (selector, attribute, pattern or API field); "
                             f"only {', '.join(AUTO)} are found in the text by themselves.")
        out.append(d)
    return {"plan_selector": plan, "fields": out, "auto": False, "tolerance_percent": str(tol)}


def auto_spec() -> Dict[str, Any]:
    return {"plan_selector": None, "auto": True, "tolerance_percent": str(DEFAULT_TOLERANCE),
            "fields": [{"name": n, "kind": KNOWN[n][0], "required": False} for n in AUTO_FIELDS]}


def label(name: str) -> str:
    return KNOWN[name][1] if name in KNOWN else name.replace("_", " ").capitalize()


# ---- reading a value from what the page gave -------------------------------------------------------------------
def _clip(t: str) -> str:
    t = " ".join(str(t).split())
    return redact.redact(t[:RAW_CHARS] + ("…" if len(t) > RAW_CHARS else ""))


def read(field: Dict[str, Any], raw: Any) -> Optional[Dict[str, Any]]:
    """One field from the raw text (or attribute value) of its element: {"raw": the part that was read, "value": the
    number as text} or None when nothing was read. AUTO patterns only when the field names no selector, attribute or
    pattern (they search the component's whole text)."""
    if raw is None:
        return None
    text = " ".join(str(raw).split())[:SCOPE_CHARS]
    if not text or redact.sensitive_text(text[:200]) and field["kind"] == "text":
        return None
    snippet: Optional[str] = None
    if field.get("pattern"):
        m = re.search(field["pattern"], text, re.I)
        if m:
            snippet = m.group(1) if m.re.groups else m.group(0)
    elif not field.get("selector") and not field.get("attribute") and field["name"] in AUTO:
        for rx, g in AUTO[field["name"]]:
            m = rx.search(text)
            if m:
                snippet = m.group(g)
                break
    else:
        snippet = text
    if snippet is None or not snippet.strip():
        return None
    if field["kind"] == "text":
        return {"raw": _clip(snippet), "value": _clip(snippet)}
    v = PARSE[field["kind"]](snippet)
    if v is None:
        return None
    return {"raw": _clip(snippet), "value": str(v)}


def read_plans(spec: Dict[str, Any], plans: Any) -> List[Dict[str, Dict[str, Any]]]:
    """plans: one {field name: raw text} per plan, as the page gave it (server HTML or browser). The fields read in
    each, compact; plans in which nothing was read are kept as {} so plan numbers line up across views."""
    out: List[Dict[str, Dict[str, Any]]] = []
    for p in (plans if isinstance(plans, list) else [])[:MAX_PLANS]:
        p = p if isinstance(p, dict) else {}
        got: Dict[str, Dict[str, Any]] = {}
        for f in spec["fields"]:
            if f.get("selector") is None and f.get("attribute") is None and f.get("pattern") is None \
                    and f["name"] not in AUTO:
                continue                              # an API-only field
            v = read(f, p.get(f["name"]))
            if v:
                got[f["name"]] = v
        out.append(got)
    while out and not out[-1]:
        out.pop()
    return out


def raw_targets(spec: Dict[str, Any]) -> List[Dict[str, Any]]:
    """What the page needs to send back per field (selector, attribute): the same for the server HTML and the
    browser."""
    return [{"name": f["name"], "selector": f.get("selector"), "attribute": f.get("attribute")} for f in spec["fields"]]


# ---- comparing and checking ----------------------------------------------------------------------------------------
def _norm(kind: str, v: str) -> Any:
    if kind == "months":
        return int(v)
    if kind == "text":
        return v.strip().lower()
    return Decimal(v).quantize(Decimal("0.01"))


def _api_value(fields: Optional[Dict[str, Any]], path: Optional[str], i: int) -> Any:
    if not path or not isinstance(fields, dict) or path not in fields:
        return None
    v = fields[path]
    if isinstance(v, list):
        return v[i] if i < len(v) else None
    return v if i == 0 else None


def _fmt(d: Decimal) -> str:
    q = d.quantize(Decimal("0.01"))
    return str(int(q)) if q == q.to_integral() else f"{q:f}"


def expected_emi(principal: Decimal, n: int, rate: Decimal) -> Dict[str, Decimal]:
    """The EMI by both common methods (calculated for the check, never shown as a page value)."""
    if rate == 0:
        e = principal / n
        return {"no_interest": e}
    i = float(rate) / 1200.0
    p = float(principal)
    reducing = p * i * math.pow(1 + i, n) / (math.pow(1 + i, n) - 1)
    flat = p * (1 + float(rate) / 100.0 * n / 12.0) / n
    return {"reducing_balance": Decimal(str(round(reducing, 2))), "flat_rate": Decimal(str(round(flat, 2)))}


def checks(spec: Dict[str, Any], views: Dict[str, List[Dict[str, Dict[str, Any]]]], api: Optional[Dict[str, Any]],
           page_price: Optional[Decimal], offered: Optional[List[Any]], found_in: List[str]) -> Dict[str, Any]:
    """Everything WI-9 says about one component on one page.

    views: "ssr" / "hydrated" -> read_plans(); api: the component's API fields (first good call); page_price: the
    agreed amount of the page's price blocks (None when they don't agree or there is none); offered: the tenures
    the finance API returned (plans_field), None when not observed; found_in: the views the component was found in.
    """
    tol = Decimal(str(spec.get("tolerance_percent") or DEFAULT_TOLERANCE))
    kinds = {f["name"]: f["kind"] for f in spec["fields"]}
    n_plans = max([len(v) for v in views.values()] + [0])      # nothing read: no plan (never an empty one)
    if any(f.get("api_field") for f in spec["fields"]) and isinstance(api, dict):
        for f in spec["fields"]:
            v = api.get(f.get("api_field") or "")
            if isinstance(v, list):
                n_plans = max(n_plans, min(len(v), MAX_PLANS))
    plans_out, problems, missing = [], [], []
    decided = False
    for i in range(n_plans):
        fields: Dict[str, Dict[str, Any]] = {}
        for f in spec["fields"]:
            name = f["name"]
            src: Dict[str, str] = {}
            raw: Dict[str, str] = {}
            for view in ("ssr", "hydrated"):
                plan = views.get(view) or []
                got = plan[i].get(name) if i < len(plan) else None
                if got:
                    src[view], raw[view] = got["value"], got["raw"]
            av = _api_value(api, f.get("api_field"), i)
            if av is not None:
                got = read({**f, "selector": "api", "pattern": None}, av) if not isinstance(av, (dict, list)) else None
                if got:
                    src["api"], raw["api"] = got["value"], got["raw"]
            if not src:
                continue
            norm = {k: _norm(f["kind"], v) for k, v in src.items()}
            consistent = (len(set(norm.values())) == 1) if len(norm) >= 2 else None
            value = src.get("hydrated") or src.get("ssr") or src.get("api")
            fields[name] = {"sources": src, "raw": raw, "value": value, "consistent": consistent}
            if consistent is not None:
                decided = True
            if consistent is False:
                problems.append(f"{label(name)}{_plan(i, n_plans)}: " +
                                " vs ".join(f"{VIEW_LABEL[k]} {v}" for k, v in src.items()))
        result_checks = _plan_checks(fields, kinds, page_price, offered, tol)
        for c in result_checks:
            if c["result"] != "not_checked":
                decided = True
            if c["result"] == "mismatch":
                problems.append(f"{c['detail']}{_plan(i, n_plans)}")
        plans_out.append({"fields": fields, "checks": result_checks})
    compared = decided                                 # two sources or a check gave a result: a mismatch is decidable
    if found_in:
        have = {n for p in plans_out for n in p["fields"]}
        for f in spec["fields"]:
            if f["required"] and f["name"] not in have:
                missing.append(f["name"])
        if missing:
            decided = True
    return {"auto": bool(spec.get("auto")), "plans": plans_out, "problems": problems[:20], "missing": missing,
            "decided": decided, "compared": compared}


def _plan(i: int, n: int) -> str:
    return f" (plan {i + 1})" if n > 1 else ""


def _val(fields: Dict[str, Dict[str, Any]], name: str, kind: str) -> Any:
    v = (fields.get(name) or {}).get("value")
    if v is None:
        return None
    return int(v) if kind == "months" else Decimal(v)


def _plan_checks(fields: Dict[str, Dict[str, Any]], kinds: Dict[str, str], page_price: Optional[Decimal],
                 offered: Optional[List[Any]], tol: Decimal) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    emi = _val(fields, "emi_amount", "amount") if "emi_amount" in kinds else None
    n = _val(fields, "tenure_months", "months") if "tenure_months" in kinds else None
    rate = _val(fields, "interest_rate", "percent") if "interest_rate" in kinds else None
    own_price = _val(fields, "price", "amount") if "price" in kinds else None
    down = _val(fields, "down_payment", "amount") if "down_payment" in kinds else None
    loan = _val(fields, "loan_amount", "amount") if "loan_amount" in kinds else None

    if own_price is not None:
        if page_price is None:
            out.append({"check": "price_matches", "result": "not_checked",
                        "detail": "No agreed price block on this page to compare with"})
        elif own_price.quantize(Decimal("0.01")) == page_price.quantize(Decimal("0.01")):
            out.append({"check": "price_matches", "result": "ok", "detail": f"Price {_fmt(own_price)} matches the page"})
        else:
            out.append({"check": "price_matches", "result": "mismatch",
                        "detail": f"Price in the component {_fmt(own_price)} vs the page's price {_fmt(page_price)}"})

    if emi is not None or n is not None:
        price = own_price if own_price is not None else page_price
        principal = loan if loan is not None else (price - (down or 0) if price is not None else None)
        base = "loan amount" if loan is not None else ("price less down payment" if down else "price")
        if emi is None or n is None or principal is None or principal <= 0:
            lacking = [w for w, v in (("EMI", emi), ("tenure", n), ("price or loan amount", principal)) if v is None]
            out.append({"check": "emi_arithmetic", "result": "not_checked",
                        "detail": f"Not shown on the page: {', '.join(lacking) or 'a positive amount financed'}"})
        elif rate is None:
            if n > 1 and emi >= principal:
                out.append({"check": "emi_arithmetic", "result": "mismatch",
                            "detail": f"EMI {_fmt(emi)} is not less than the {base} {_fmt(principal)} over {n} months"})
            else:
                out.append({"check": "emi_arithmetic", "result": "not_checked",
                            "detail": "No interest rate is shown, so the EMI can't be checked"})
        else:
            exp = expected_emi(principal, n, rate)
            allowed = {m: max(Decimal("1"), e * tol / 100) for m, e in exp.items()}
            hit = [m for m, e in exp.items() if abs(emi - e) <= allowed[m]]
            shown = " or ".join(f"{_fmt(e)} ({m.replace('_', ' ')})" for m, e in exp.items())
            what = f"{base} {_fmt(principal)}, {n} months, {_fmt(rate)}% a year"
            if hit:
                out.append({"check": "emi_arithmetic", "result": "ok", "method": hit[0],
                            "expected": _fmt(exp[hit[0]]), "detail": f"EMI {_fmt(emi)} fits {what}"})
            else:
                out.append({"check": "emi_arithmetic", "result": "mismatch",
                            "expected": " / ".join(_fmt(e) for e in exp.values()),
                            "detail": f"EMI {_fmt(emi)} doesn't fit {what}: calculated {shown}"})

    if n is not None and offered is not None:
        nums = sorted({m for m in (months(x) for x in offered) if m is not None})
        if not nums:
            out.append({"check": "tenure_offered", "result": "not_checked",
                        "detail": "The finance API's plans have no tenures in months"})
        elif n in nums:
            out.append({"check": "tenure_offered", "result": "ok", "detail": f"{n} months is a plan the API returned"})
        else:
            out.append({"check": "tenure_offered", "result": "mismatch",
                        "detail": f"The page shows {n} months; the finance API's plans are "
                                  f"{', '.join(str(x) for x in nums)} months"})
    return out


def mismatch(data: Optional[Dict[str, Any]]) -> bool:
    return bool(data and data.get("problems"))


def summary_line(data: Dict[str, Any]) -> str:
    """A short description of a page's values ("EMI 4167 × 12 months at 10.5%, price 50000")."""
    if not data or not data.get("plans"):
        return ""
    f = data["plans"][0]["fields"]
    parts = []
    if "emi_amount" in f:
        parts.append(f"EMI {f['emi_amount']['value']}" + (f" × {f['tenure_months']['value']} months" if "tenure_months" in f else ""))
    elif "tenure_months" in f:
        parts.append(f"{f['tenure_months']['value']} months")
    if "interest_rate" in f:
        parts.append(f"at {f['interest_rate']['value']}%")
    for k in ("price", "down_payment", "loan_amount", "processing_fee"):
        if k in f:
            parts.append(f"{label(k).lower()} {f[k]['value']}")
    for k, v in f.items():
        if k not in KNOWN:
            parts.append(f"{k} {v['value']}")
    more = len(data["plans"]) - 1
    return " ".join(parts[:2]) + (", " + ", ".join(parts[2:]) if len(parts) > 2 else "") + \
        (f" (+{more} more plans)" if more > 0 else "")
