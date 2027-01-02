"""SEO / GEO / AEO ruleset backlog: the site's organisation compared across its pages. New rules, so not scored (D4).

Each page's scan (qc6.answer_checks.scan, entities=...) keeps a short record of every organisation its structured
data describes (entities()); after a whole-site check the records are compared (compare()), the way
OG_IMAGE_SHARED compares og:images. Nothing is fetched.

An organisation is the same one on two pages when it has the same @id, or, without an @id, the same name. Stores of
a chain with their own names or @ids are different organisations and are never compared with each other.

  CONTACT_DETAILS_INCONSISTENT   the same organisation with a different telephone, e-mail or address on some pages
                                 (LOC-006, TRST-019; GEO-005 in part)
  BRAND_DETAILS_INCONSISTENT     the same organisation (by @id) with a different name, or the same organisation with
                                 a different logo, web address or description on some pages (GEO-018)
  ENTITY_ID_UNSTABLE             the same organisation (by name) under different @ids on different pages: a relative
                                 @id ("#org") makes one per page (SCMA-010)

Which value is right isn't known: the pages that differ from most pages are reported, with both values. When no value
is given by more pages than every other, every page that gives one is reported.
"""
from __future__ import annotations

import re
import sys
import urllib.parse
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from qc6 import schemaorg_vocab
from qc6.ruleset_page_checks import _local_name, types_of, walk

RULES = ("CONTACT_DETAILS_INCONSISTENT", "BRAND_DETAILS_INCONSISTENT", "ENTITY_ID_UNSTABLE")
MAX_PER_PAGE = 5                  # organisations kept from one page
FIELD_CHARS = 200                 # each value kept (the description: its first 200 characters, compared as words)
# one page's record: (type, @id, name, telephone, e-mail, address, logo, url, description); "" = not given
FIELDS = ("type", "id", "name", "telephone", "email", "address", "logo", "url", "description")
CONTACT_FIELDS = ("telephone", "email", "address")
BRAND_FIELDS = ("logo", "url", "description")
_SPACE = re.compile(r"\s+")
_WORDS = re.compile(r"[^\w]+", re.U)


def _one(v: Any) -> Any:
    return v[0] if isinstance(v, list) and v else v


def _text(v: Any) -> str:
    v = _one(v)
    if isinstance(v, dict):
        v = v.get("url") or v.get("@id") or v.get("name") or ""
        v = _one(v)
    return _SPACE.sub(" ", v).strip()[:FIELD_CHARS] if isinstance(v, str) else ""


def _address(v: Any) -> str:
    v = _one(v)
    if isinstance(v, str):
        return _SPACE.sub(" ", v).strip()[:FIELD_CHARS]
    if isinstance(v, dict):
        parts = [_text(v.get(k)) for k in ("streetAddress", "addressLocality", "postalCode", "addressRegion",
                                           "addressCountry")]
        return ", ".join(p for p in parts if p)[:FIELD_CHARS]
    return ""


def _telephone(node: Dict[str, Any]) -> str:
    tel = _text(node.get("telephone"))
    if not tel:
        cp = _one(node.get("contactPoint"))
        if isinstance(cp, dict):
            tel = _text(cp.get("telephone"))
    return tel


def _abs(v: str, page_url: str) -> str:
    if not v:
        return ""
    try:
        return urllib.parse.urljoin(page_url, v) if page_url else v
    except ValueError:
        return v


def entities(roots: Sequence[Any], page_url: str = "") -> List[Tuple[str, ...]]:
    """One page's record: every Organization (or a type below it: LocalBusiness, OnlineStore ...) in its structured
    data that has an @id or a name, as a tuple of FIELDS. Values are interned: the same footer organisation on every
    page of a site is held once."""
    out: List[Tuple[str, ...]] = []
    seen = set()
    for root in roots:
        for _p, node in walk(root):
            kinds = [k for k in ((_local_name(t) or "") for t in types_of(node)) if k in schemaorg_vocab.ORGANIZATION_TYPES]
            if not kinds:
                continue
            ident = node.get("@id")
            rec = (kinds[0], _abs(ident.strip(), page_url)[:FIELD_CHARS] if isinstance(ident, str) else "",
                   _text(node.get("name")), _telephone(node), _text(node.get("email")), _address(node.get("address")),
                   _abs(_text(node.get("logo")), page_url), _abs(_text(node.get("url")), page_url),
                   _text(node.get("description")))
            if not (rec[1] or rec[2]) or rec in seen:
                continue
            seen.add(rec)
            out.append(tuple(sys.intern(x) for x in rec))
            if len(out) >= MAX_PER_PAGE:
                return out
    return out


# ------------------------------------------------------------------ comparing
def _norm_name(v: str) -> str:
    return " ".join(_WORDS.sub(" ", v.lower()).split())


def _norm(field: str, v: str) -> str:
    """What two values must share to be the same: a telephone's last 10 digits, an address's or description's words,
    an address (logo, url) without its scheme, www., query or closing slash."""
    if not v:
        return ""
    if field == "telephone":
        digits = re.sub(r"\D", "", v)
        return digits[-10:]
    if field == "email":
        return v.lower().removeprefix("mailto:").strip()
    if field in ("logo", "url"):
        try:
            p = urllib.parse.urlsplit(v.strip())
        except ValueError:
            return v.strip().lower()
        host = (p.hostname or "").lower().removeprefix("www.")
        return f"{host}{p.path.rstrip('/')}"
    return _norm_name(v)


def _key_of(rec: Sequence[str]) -> str:
    return f"id {rec[1]}" if rec[1] else f"name {_norm_name(rec[2])}"


def _label(recs: Iterable[Sequence[str]]) -> str:
    recs = list(recs)
    names = Counter(r[2] for r in recs if r[2])
    kind = Counter(r[0] for r in recs).most_common(1)[0][0]
    return f"{kind} {names.most_common(1)[0][0]!r}" if names else f"{kind} {recs[0][1]!r}"


def _differing(values: Dict[str, Tuple[str, str]]) -> List[Tuple[str, str, str, int]]:
    """values: page -> (compared value, shown value). [(page, its value, the usual value, pages giving the usual
    value)] for the pages that differ; every page giving a value when no value is given by more pages than the
    others."""
    count = Counter(n for n, _shown in values.values())
    if len(count) < 2:
        return []
    shown = {}
    for n, s in sorted(values.values()):
        shown.setdefault(n, s)
    (top, n_top), (_second, n_second) = count.most_common(2)
    if n_top > n_second:
        return [(u, s, shown[top], n_top) for u, (n, s) in sorted(values.items()) if n != top]
    out = []
    for u, (n, s) in sorted(values.items()):
        other = next(o for o, _c in count.most_common() if o != n)
        out.append((u, s, shown[other], count[other]))
    return out


def compare(pages: Dict[str, Sequence[Sequence[str]]]) -> List[Tuple[str, str, str, str, str]]:
    """pages: page address -> its record (entities()). [(rule, page, subject, value, field)] for the pages that
    differ; subject: the organisation (its name, or its @id), one fix per organisation and rule."""
    by_key: Dict[str, Dict[str, Sequence[str]]] = {}
    by_name: Dict[str, Dict[str, Sequence[str]]] = {}
    for url, recs in pages.items():
        for rec in recs or ():
            if len(rec) != len(FIELDS):
                continue
            by_key.setdefault(_key_of(rec), {}).setdefault(url, rec)
            if rec[2]:
                by_name.setdefault(_norm_name(rec[2]), {}).setdefault(url, rec)
    out: List[Tuple[str, str, str, str, str]] = []
    for key, on_page in sorted(by_key.items()):
        if len(on_page) < 2:
            continue
        subject = _label(on_page.values())
        fields = CONTACT_FIELDS + BRAND_FIELDS + (("name",) if key.startswith("id ") else ())
        for field in fields:
            i = FIELDS.index(field)
            values = {u: (_norm(field, r[i]), r[i]) for u, r in on_page.items() if r[i] and _norm(field, r[i])}
            rule = "CONTACT_DETAILS_INCONSISTENT" if field in CONTACT_FIELDS else "BRAND_DETAILS_INCONSISTENT"
            for u, mine, usual, n in _differing(values):
                out.append((rule, u, subject, f"{subject}: {field} {mine!r} here, {usual!r} on {n} other page(s)", field))
    for _name, on_page in sorted(by_name.items()):
        values = {u: (r[1], r[1]) for u, r in on_page.items() if r[1]}
        if len(values) < 2:
            continue
        subject = _label(on_page.values())
        for u, mine, usual, n in _differing(values):
            out.append(("ENTITY_ID_UNSTABLE", u, subject, f"{subject}: @id {mine!r} here, {usual!r} on {n} other "
                        "page(s)", "@id"))
    return out


def record_of(scan: Optional[Dict[str, Any]]) -> List[Tuple[str, ...]]:
    """A page's record from its scan record (a list of lists once stored as JSON)."""
    recs = (scan or {}).get("ent") if isinstance(scan, dict) else None
    return [tuple(r) for r in recs if isinstance(r, (list, tuple))] if isinstance(recs, list) else []
