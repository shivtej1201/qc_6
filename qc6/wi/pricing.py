"""Prices and finance values (Website Intelligence WI-4): read the amount a page shows, and compare it across the
places the same price lives (server HTML, the page after scripts, JSON-LD Offer, the page's own API).

Nothing is invented or calculated: an amount is only ever read from what the page, its structured data or its API
says. When a source has no readable amount it is left out of the comparison; with fewer than two sources the price
is not compared at all (no evidence is not "consistent"). EMI / instalment values are compared the same way, from
the same kinds of sources. No value shown or stored as the page's is computed. WI-9 (qc6.wi.fields) calculates an
expected EMI from the price, tenure and rate the page showed, only to check the EMI the page shows, and labels it as
calculated.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

SOURCES = ("ssr", "hydrated", "jsonld", "api")
LABEL = {"ssr": "Server HTML", "hydrated": "Page after scripts", "jsonld": "Structured data (Offer)", "api": "Page API"}
# a number with optional thousands separators (1,299 / 1,00,000 / 12 999) and optional decimals
_AMOUNT = re.compile(r"(?<![\w.])(\d{1,3}(?:[,\u00a0\u202f ]\d{2,3})+|\d+)(?:\.(\d{1,2}))?(?![\d])")
_MONEY_HINT = re.compile(r"[₹$€£¥]|\b(?:rs|inr|usd|eur|gbp|mrp|price|emi)\b", re.I)


def parse_amount(value: Any) -> Optional[Decimal]:
    """The first amount in a value: a number as is, or text like "Rs 1,299", "₹ 1,00,000.50", "EMI ₹999/month".
    None when there is no amount, or text that has digits but no money hint and more than one number (ambiguous)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        try:
            d = Decimal(str(value))
        except InvalidOperation:
            return None
        return d if d >= 0 else None
    text = " ".join(str(value).split())
    if not text:
        return None
    nums = list(_AMOUNT.finditer(text))
    if not nums:
        return None
    if len(nums) > 1 and not _MONEY_HINT.search(text):
        return None
    m = nums[0]
    whole = re.sub(r"[,\u00a0\u202f ]", "", m.group(1))
    try:
        return Decimal(whole + ("." + m.group(2) if m.group(2) else ""))
    except InvalidOperation:
        return None


def compare(values: Dict[str, Any]) -> Dict[str, Any]:
    """values: source -> raw value. {"amounts": {source: "1299.00"}, "compared": n, "consistent": bool | None}.
    consistent is None with fewer than two readable sources."""
    amounts = {s: parse_amount(v) for s, v in values.items() if s in SOURCES}
    amounts = {s: a for s, a in amounts.items() if a is not None}
    if len(amounts) < 2:
        return {"amounts": {s: str(a) for s, a in amounts.items()}, "compared": len(amounts), "consistent": None}
    norm = {a.quantize(Decimal("0.01")) for a in amounts.values()}
    return {"amounts": {s: str(a) for s, a in amounts.items()}, "compared": len(amounts), "consistent": len(norm) == 1}


def first_value(fields: Dict[str, Any], path: Optional[str]) -> Any:
    """The value of an allowlisted API field as stored by WI-3 (a list for paths with [], else the value)."""
    if not path or not isinstance(fields, dict) or path not in fields:
        return None
    v = fields[path]
    if isinstance(v, list):
        return v[0] if v else None
    return v


def plans(fields: Dict[str, Any], path: Optional[str]) -> Optional[List[Any]]:
    """The finance plans an API returned for a list field (e.g. data.plans[].months), as returned; None when that
    field wasn't observed. Never filled in."""
    if not path or not isinstance(fields, dict) or path not in fields:
        return None
    v = fields[path]
    return v if isinstance(v, list) else [v]
