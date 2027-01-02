"""More SEO / GEO / AEO ruleset checks on one page's server HTML (the backlog of
docs/implementation/SEO_GEO_AEO_GAP_ANALYSIS.md, section 6). Run by qc6.answer_checks.scan, in the same scan record:
nothing is fetched, no address is requested. New rules, so not scored (D4).

Structured data (JSON-LD blocks whose @context is schema.org)
  SCHEMA_TYPE_UNKNOWN             an @type that isn't a schema.org type (SCMA-003); extension types (a full address
                                  outside schema.org, or a prefix such as gs1:) are left alone
  SCHEMA_PROPERTY_UNKNOWN         a property name that isn't in the schema.org vocabulary (SCMA-004), e.g. a typo or
                                  the wrong case; names with a prefix or a full address are left alone
  SCHEMA_IMAGE_URL_INVALID        an image, logo or thumbnailUrl value that can't be fetched as an image: empty, a
                                  data: or other non-web address, or an unfilled template value (SCMA-014). The
                                  addresses are not requested.
  LOCAL_BUSINESS_ADDRESS_MISSING  a LocalBusiness (or a kind of one) with no address, or a PostalAddress without
                                  streetAddress or addressLocality (LOC-002)
  VIDEO_THUMBNAIL_MISSING         a VideoObject with no thumbnailUrl (MEDIA-003)
  VIDEO_SCHEMA_INCOMPLETE         a VideoObject without name or uploadDate, the other two fields search engines need
                                  for a video result (MEDIA-004)
Security
  SECRET_IN_PAGE                  a credential in the page's HTML (SEC-008): a cloud access key, a private key block,
                                  a live payment secret key, a source-hosting or chat token, a chat webhook address, a
                                  database address with a password. Only its kind and line are reported, never the
                                  value. Keys that are meant to be public (browser map keys, publishable keys) are not
                                  reported.
Trust
  PRIVACY_LINK_MISSING            a form that asks for personal details (e-mail, phone, password, name or address
                                  fields) on a page with no link to a privacy policy (TRST-004)

The commerce, local business, video and audio checks are in qc6.ruleset_schema_checks, called from scan() with the
same structured data; the trust, accessibility, security and content checks are in qc6.ruleset_trust_checks.
"""
from __future__ import annotations

import difflib
import json
import re
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from qc6 import schemaorg_vocab as V

RULES = ("SCHEMA_TYPE_UNKNOWN", "SCHEMA_PROPERTY_UNKNOWN", "SCHEMA_IMAGE_URL_INVALID", "LOCAL_BUSINESS_ADDRESS_MISSING",
         "VIDEO_THUMBNAIL_MISSING", "VIDEO_SCHEMA_INCOMPLETE", "SECRET_IN_PAGE", "PRIVACY_LINK_MISSING")
# the page fact that makes each rule applicable (see qc6.answer_checks.APPLIES)
APPLIES = {"SCHEMA_TYPE_UNKNOWN": "schema_org", "SCHEMA_PROPERTY_UNKNOWN": "schema_org",
           "SCHEMA_IMAGE_URL_INVALID": "schema_images", "LOCAL_BUSINESS_ADDRESS_MISSING": "local_business",
           "VIDEO_THUMBNAIL_MISSING": "video", "VIDEO_SCHEMA_INCOMPLETE": "video", "SECRET_IN_PAGE": "html",
           "PRIVACY_LINK_MISSING": "personal_form"}
MAX_LISTED = 10
IMAGE_PROPS = ("image", "logo", "thumbnailUrl")
ADDRESS_NEEDS = ("streetAddress", "addressLocality")
# the start of the words, in a link's address or text, that name a privacy policy (English and the common European
# words: privacy, privacidad, privacidade, Datenschutz, confidentialité, riservatezza ...), lower case
PRIVACY_STEMS = ("privac", "datenschutz", "confidentialit", "riservatezza", "privatlivs", "integritetspolicy", "gdpr",
                 "dsgvo")

_LD = re.compile(r"<script[^>]+type\s*=\s*[\"']application/ld\+json[\"'][^>]*>(.*?)</script\s*>", re.S | re.I)
_FORM = re.compile(r"<form\b([^>]*)>(.*?)</form\s*>", re.I | re.S)
_INPUT = re.compile(r"<(input|select|textarea)\b([^>]*)>", re.I)
_TAG = re.compile(r"<[^>]+>")
_ATTR = re.compile(r"""([\w:-]+)\s*(?:=\s*(?:"([^"]*)"|'([^']*)'|([^\s>"']+)))?""")
_PERSONAL_NAME = re.compile(r"e-?mail|phone|mobile|(?:^|[_\-\[])tel(?:$|[_\-\]])|first_?name|last_?name|full_?name|"
                            r"surname|(?:^|[_\-\[])name(?:$|[_\-\]])|address|postcode|zip_?code|pincode|password|"
                            r"date_?of_?birth|dob", re.I)
_PERSONAL_TYPE = {"email", "tel", "password"}
_PERSONAL_AUTOCOMPLETE = re.compile(r"\b(?:email|tel|tel-national|name|given-name|family-name|street-address|"
                                    r"address-line\d|postal-code|bday|new-password|current-password|cc-number)\b", re.I)
_UNFILLED = re.compile(r"\{\{.*?\}\}|\$\{.*?\}|<%.*?%>|\[\[.*?\]\]|%%\w+%%")

# credentials by format: (kind as reported, pattern). Each format is specific enough that a match is a credential,
# not a guess; formats that are public by design are not here.
_PLACEHOLDER_PASSWORD = re.compile(r"^(?:password|passwd|pass|pwd|secret|changeme|example|x+|\*+|\.+|<[^>]*>|"
                                   r"\$\{[^}]*\}|\{\{[^}]*\}\}|%[^%]*%|:\w+)$", re.I)
# (kind as reported, markers one of which a match contains, pattern): the pattern runs only when a marker is in the
# page, so a page with none costs a few substring searches (a marker is a string, or a pattern with a literal start)
SECRETS: Tuple[Tuple[str, Tuple[str, ...], "re.Pattern[str]"], ...] = (
    ("cloud access key ID", ("AKIA", "ASIA"), re.compile(r"(?<![A-Z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Z0-9])")),
    ("private key block", ("PRIVATE KEY",), re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED |PGP )?PRIVATE KEY(?: BLOCK)?-----")),
    ("live payment secret key", ("_live_",), re.compile(r"(?<![A-Za-z0-9_])(?:sk|rk)_live_[0-9A-Za-z]{20,}")),
    ("source-hosting access token", (re.compile(r"gh[pousr]_|github_pat_"),), re.compile(r"(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})")),
    ("chat app token", ("xox",), re.compile(r"(?<![A-Za-z0-9])xox[abprs]-[A-Za-z0-9-]{10,}")),
    ("chat webhook address", ("hooks.slack.com",), re.compile(r"https://hooks\.slack\.com/services/T[A-Z0-9]+/B[A-Z0-9]+/[A-Za-z0-9]+")),
    ("OAuth client secret", ("GOCSPX-",), re.compile(r"(?<![A-Za-z0-9])GOCSPX-[A-Za-z0-9_-]{28}")),
)
_DB_SCHEMES = ("postgres", "mysql", "mariadb", "mongodb", "redis", "amqp", "mssql", "sqlserver")
_DB_URL = re.compile(r"(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis|rediss|amqps?|mssql|sqlserver)://"
                     r"([^\s:@/'\"<>]+):([^\s@/'\"<>]+)@[^\s/'\"<>]+")


def _attrs(tag: str) -> Dict[str, str]:
    import html as htmlmod
    inner = re.sub(r"^<\s*[\w:-]+", "", tag).rstrip(">/")
    return {m.group(1).lower(): htmlmod.unescape(m.group(2) or m.group(3) or m.group(4) or "")
            for m in _ATTR.finditer(inner)}


def _text(fragment: str) -> str:
    import html as htmlmod
    return " ".join(htmlmod.unescape(_TAG.sub(" ", fragment or "")).split())


# ------------------------------------------------------------------ structured data
def blocks(raw_html: str) -> List[Any]:
    """The page's parsed JSON-LD blocks (a block that isn't valid JSON is skipped: SCHEMA_JSON_INVALID reports it)."""
    out = []
    for m in _LD.finditer(raw_html):
        body = m.group(1).strip()
        if not body:
            continue
        try:
            out.append(json.loads(body))
        except ValueError:
            continue
    return out


def _is_schema_org(ctx: Any) -> bool:
    if isinstance(ctx, str):
        return "schema.org" in ctx.lower()
    if isinstance(ctx, list):
        return any(_is_schema_org(c) for c in ctx)
    if isinstance(ctx, dict):
        return "schema.org" in str(ctx.get("@vocab") or "").lower()
    return False


def schema_org_roots(raw_html: str) -> List[Any]:
    """The JSON-LD roots in the schema.org vocabulary: a block's own @context, or its @graph items' (a context set on
    the block applies to everything in it)."""
    out: List[Any] = []
    for b in blocks(raw_html):
        items = b if isinstance(b, list) else [b]
        for it in items:
            if isinstance(it, dict) and _is_schema_org(it.get("@context")):
                out.append(it)
    return out


def _local_name(t: str) -> Optional[str]:
    """A schema.org type or property written in full ("https://schema.org/Product", "schema:Product") -> "Product";
    one from another vocabulary (another address, a prefix such as gs1:) -> None (not checked)."""
    t = t.strip()
    low = t.lower()
    for pre in ("https://schema.org/", "http://schema.org/", "schema:"):
        if low.startswith(pre):
            return t[len(pre):]
    if ":" in t or "/" in t:
        return None
    return t


def walk(obj: Any, path: str = "", depth: int = 0) -> Iterator[Tuple[str, Dict[str, Any]]]:
    """(path, node) for every JSON object inside a root, the root first."""
    if depth > 12:
        return
    if isinstance(obj, dict):
        yield path, obj
        for k, v in obj.items():
            if isinstance(v, (dict, list)) and k not in ("@context",):
                yield from walk(v, f"{path}.{k}" if path else k, depth + 1)
    elif isinstance(obj, list):
        for i, v in enumerate(obj[:500]):
            yield from walk(v, f"{path}[{i}]", depth + 1)


def types_of(node: Dict[str, Any]) -> List[str]:
    t = node.get("@type")
    return [str(x) for x in (t if isinstance(t, list) else [t]) if isinstance(x, str) and x.strip()]


def _suggest(name: str, vocab) -> str:
    low = {v.lower(): v for v in vocab}
    if name.lower() in low:
        return low[name.lower()]
    close = difflib.get_close_matches(name, vocab, n=1, cutoff=0.85)
    return close[0] if close else ""


def unknown_types(roots: List[Any]) -> List[Tuple[str, str]]:
    """[(type as written, suggestion or "")], each type once."""
    seen, out = set(), []
    for root in roots:
        for _p, node in walk(root):
            for t in types_of(node):
                name = _local_name(t)
                if name is None or name in V.TYPES or t in seen:
                    continue
                seen.add(t)
                out.append((t, _suggest(name, V.TYPES)))
    return out


def unknown_properties(roots: List[Any]) -> List[Tuple[str, str, str]]:
    """[(property as written, type it is on, suggestion or "")], each property name once."""
    seen, out = set(), []
    for root in roots:
        for _p, node in walk(root):
            kind = (types_of(node) or ["(no type)"])[0]
            for k in node:
                if not isinstance(k, str) or k.startswith("@") or k in seen:
                    continue
                name = _local_name(k)
                if name is None or name in V.PROPERTIES:
                    continue
                seen.add(k)
                out.append((k, kind, _suggest(name, V.PROPERTIES)))
    return out


def _image_values(v: Any) -> Iterator[Any]:
    """The address values of an image property: a string, a list, or an ImageObject's url / contentUrl."""
    for x in (v if isinstance(v, list) else [v])[:50]:
        if isinstance(x, dict):
            got = [x.get(k) for k in ("url", "contentUrl") if k in x]
            if got:
                for g in got:
                    yield g
            elif "@id" not in x:
                yield ""                              # an ImageObject with no address at all
        else:
            yield x


def image_url_problem(v: Any) -> Optional[str]:
    """Why an image address can't be fetched, or None. Relative addresses resolve against the page and are fine."""
    if v is None:
        return None
    if not isinstance(v, str):
        return f"is {type(v).__name__}, not an address"
    s = v.strip()
    if not s:
        return "is empty"
    if _UNFILLED.search(s):
        return f"{s[:80]!r} is an unfilled template value"
    m = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*):", s)
    if m and m.group(1).lower() not in ("http", "https"):
        return f"is a {m.group(1).lower()}: address, which search engines don't fetch as an image"
    return None


def bad_images(roots: List[Any]) -> Tuple[int, List[str]]:
    """(how many image values the structured data has, [why each bad one is bad])."""
    n, out, seen = 0, [], set()
    for root in roots:
        for path, node in walk(root):
            kind = (types_of(node) or ["(no type)"])[0]
            for prop in IMAGE_PROPS:
                if prop not in node:
                    continue
                for val in _image_values(node[prop]):
                    n += 1
                    why = image_url_problem(val)
                    key = (kind, prop, why)
                    if why and key not in seen:
                        seen.add(key)
                        out.append(f"{kind}.{prop} {why}")
    return n, out


def _nodes_of_type(roots: List[Any], accept) -> List[Dict[str, Any]]:
    out = []
    for root in roots:
        for _p, node in walk(root):
            if any((_local_name(t) or "") in accept for t in types_of(node)):
                out.append(node)
    return out


def _filled(v: Any) -> bool:
    if isinstance(v, str):
        return bool(v.strip())
    if isinstance(v, list):
        return any(_filled(x) for x in v)
    if isinstance(v, dict):
        return bool(v)
    return v is not None


def address_problems(roots: List[Any]) -> Tuple[int, List[str]]:
    """(how many LocalBusiness nodes, [what each is missing])."""
    nodes = _nodes_of_type(roots, V.LOCAL_BUSINESS_TYPES)
    out = []
    for n in nodes:
        kind = (types_of(n) or ["LocalBusiness"])[0]
        who = f"{kind} {str(n.get('name'))[:60]!r}" if isinstance(n.get("name"), str) else kind
        addr = n.get("address")
        addr = addr[0] if isinstance(addr, list) and addr else addr
        if not _filled(addr):
            out.append(f"{who} has no address")
        elif isinstance(addr, dict) and not (set(types_of(addr)) - {"PostalAddress"}):
            miss = [k for k in ADDRESS_NEEDS if not _filled(addr.get(k))]
            if miss:
                out.append(f"{who}: the address has no {' or '.join(miss)}")
    return len(nodes), out


def video_problems(roots: List[Any]) -> Tuple[int, List[str], List[str]]:
    """(how many VideoObjects, [videos with no thumbnail], [videos without name / uploadDate])."""
    nodes = _nodes_of_type(roots, {"VideoObject"})
    thumbs, fields = [], []
    for n in nodes:
        who = f"VideoObject {str(n.get('name'))[:60]!r}" if _filled(n.get("name")) else "a VideoObject"
        thumb = n.get("thumbnailUrl") if _filled(n.get("thumbnailUrl")) else None
        if thumb is None and isinstance(n.get("thumbnail"), dict):
            thumb = n["thumbnail"].get("url") or n["thumbnail"].get("contentUrl")
        if not _filled(thumb):
            thumbs.append(f"{who} has no thumbnailUrl")
        miss = [k for k in ("name", "uploadDate") if not _filled(n.get(k))]
        if miss:
            fields.append(f"{who} has no {' or '.join(miss)}")
    return len(nodes), thumbs, fields


# ------------------------------------------------------------------ credentials
def _db_urls(raw_html: str) -> Iterator["re.Match[str]"]:
    """Database addresses with a user and password, found from each "://" (a page's links have few)."""
    i = raw_html.find("://")
    while i >= 0:
        pre = raw_html[max(0, i - 14):i].lower()
        for sc in _DB_SCHEMES:
            j = pre.rfind(sc)
            if j >= 0:
                start = i - len(pre) + j
                if start == 0 or not raw_html[start - 1].isalnum():
                    m = _DB_URL.match(raw_html, start)
                    if m:
                        yield m
                break
        i = raw_html.find("://", i + 3)


def secrets(raw_html: str) -> List[str]:
    """["<kind> on line N"] for each credential in the HTML; never the value."""
    out: List[str] = []
    seen = set()

    def line_of(pos: int) -> int:
        return raw_html.count("\n", 0, pos) + 1

    for kind, markers, rx in SECRETS:
        if not any((mk in raw_html) if isinstance(mk, str) else mk.search(raw_html) for mk in markers):
            continue
        for m in rx.finditer(raw_html):
            key = (kind, m.group(0))
            if key in seen:
                continue
            seen.add(key)
            out.append(f"{kind} on line {line_of(m.start())}")
    for m in _db_urls(raw_html):
        if _PLACEHOLDER_PASSWORD.match(m.group(2)):
            continue
        if ("db", m.group(0)) in seen:
            continue
        seen.add(("db", m.group(0)))
        out.append(f"database address with a password on line {line_of(m.start())}")
    return out


# ------------------------------------------------------------------ privacy
def personal_forms(body: str) -> List[str]:
    """What each form that asks for personal details asks for (the first such field's name or type)."""
    out = []
    for fm in _FORM.finditer(body):
        fa = _attrs("<form" + fm.group(1) + ">")
        if (fa.get("role") or "").lower() == "search":
            continue
        for m in _INPUT.finditer(fm.group(2)):
            a = _attrs(m.group(0))
            typ = (a.get("type") or "text").lower()
            if m.group(1).lower() == "input" and typ in ("hidden", "submit", "button", "reset", "image", "search",
                                                          "checkbox", "radio"):
                continue
            name = a.get("name") or a.get("id") or ""
            if typ in _PERSONAL_TYPE or _PERSONAL_AUTOCOMPLETE.search(a.get("autocomplete") or "") or \
                    _PERSONAL_NAME.search(name):
                out.append(f"a {typ} field" + (f" named {name[:40]!r}" if name else ""))
                break
    return out


def has_privacy_link(body: str) -> bool:
    """A privacy word inside a link: in its address, title, label or text (between <a ...> and </a>). Found from the
    words, so a page costs one search, not a walk over every link."""
    low = body.lower()
    for stem in PRIVACY_STEMS:
        i = low.find(stem)
        while i >= 0:
            opened = max(low.rfind("<a ", 0, i), low.rfind("<a\n", 0, i), low.rfind("<a\t", 0, i), low.rfind("<a>", 0, i))
            if opened >= 0 and low.rfind("</a", 0, i) < opened:
                return True
            i = low.find(stem, i + 1)
    return False


# ------------------------------------------------------------------ the scan
def scan(raw: str, body: str, facts: Dict[str, int], add: Callable[..., None], page_url: str = "",
         visible: str = "", entities: Optional[list] = None) -> None:
    """Add this module's problems for one page through qc6.answer_checks.scan's add(rule, value, examples, subject),
    and its facts (what the page had to check). raw: the page's HTML as fetched (capped); body: from <body>, with
    scripts, styles and comments taken out; visible: the page's text, lower case."""
    roots = schema_org_roots(raw)
    facts["schema_org"] = len(roots)
    if roots:
        for t, hint in unknown_types(roots)[:MAX_LISTED]:
            add("SCHEMA_TYPE_UNKNOWN", f"@type {t!r} is not a schema.org type" + (f" (did you mean {hint}?)" if hint else ""),
                subject=t[:100])
        props = unknown_properties(roots)
        if props:
            listed = [f"{k} on {kind}" + (f" (did you mean {hint}?)" if hint else "") for k, kind, hint in props]
            add("SCHEMA_PROPERTY_UNKNOWN", f"{len(props)} property name(s) not in the schema.org vocabulary: "
                f"{listed[0]}", listed)
    n_img, imgs = bad_images(roots)
    facts["schema_images"] = n_img
    if imgs:
        add("SCHEMA_IMAGE_URL_INVALID", f"{len(imgs)} image address(es) in the structured data can't be fetched: "
            f"{imgs[0]}", imgs)
    n_lb, addr = address_problems(roots)
    facts["local_business"] = n_lb
    if addr:
        add("LOCAL_BUSINESS_ADDRESS_MISSING", addr[0] + (f" (and {len(addr) - 1} more)" if len(addr) > 1 else ""), addr)
    n_v, thumbs, fields = video_problems(roots)
    facts["video"] = n_v
    if thumbs:
        add("VIDEO_THUMBNAIL_MISSING", thumbs[0] + (f" (and {len(thumbs) - 1} more)" if len(thumbs) > 1 else ""), thumbs)
    if fields:
        add("VIDEO_SCHEMA_INCOMPLETE", fields[0] + (f" (and {len(fields) - 1} more)" if len(fields) > 1 else ""), fields)
    facts["html"] = 1
    found = secrets(raw)
    if found:
        add("SECRET_IN_PAGE", f"{len(found)} credential(s) in the page's HTML: {found[0]} (the value isn't shown)", found)
    forms = personal_forms(body)
    facts["personal_form"] = len(forms)
    if forms and not has_privacy_link(body):
        add("PRIVACY_LINK_MISSING", f"A form asks for personal details ({forms[0]}) and the page has no link to a "
            "privacy policy", forms)
    from qc6 import ruleset_schema_checks          # commerce, local business, video and audio (imports this module)
    ruleset_schema_checks.scan(raw, body, roots, facts, add)
    from qc6 import ruleset_trust_checks           # trust, accessibility, security and content (after: reads "priced_offers")
    ruleset_trust_checks.scan(raw, body, page_url, visible, facts, add)
    if entities is not None and roots:               # the organisations, compared across pages after the check
        from qc6 import ruleset_cross_checks
        entities.extend(ruleset_cross_checks.entities(roots, page_url))
