"""SEO / GEO / AEO ruleset backlog: commerce, local business and media checks on one page's server HTML (the structured
data, and the page's own <video>, <audio> and video embeds). Run by qc6.ruleset_page_checks.scan in the same scan
record; nothing is fetched. New rules, so not scored (D4).

Commerce (an Offer of a Product, or an AggregateOffer)
  OFFER_SHIPPING_MISSING          a priced offer with no shippingDetails, on a page whose organisation doesn't give a
                                  shipping service either (hasShippingService) (ECO-016)
  OFFER_RETURN_POLICY_MISSING     a priced offer with no hasMerchantReturnPolicy, on or off the offer's organisation
                                  on the page (ECO-017)
  MERCHANT_POLICY_INCOMPLETE      a MerchantReturnPolicy without applicableCountry or a valid returnPolicyCategory (or
                                  a finite return window without merchantReturnDays); an OfferShippingDetails without
                                  shippingDestination, or without shippingRate when it ships (ECO-028)
Local business (LocalBusiness or any kind of one)
  LOCAL_BUSINESS_PHONE_MISSING    no telephone, on the business or its contactPoint (LOC-003)
  LOCAL_BUSINESS_HOURS_MISSING    neither openingHours nor openingHoursSpecification (LOC-004)
  OPENING_HOURS_INVALID           openingHours text not in the "Mo-Fr 09:00-17:00" form; an openingHoursSpecification
                                  with a day that isn't a day, or opens / closes that aren't a time of day (LOC-013)
Structured data
  SCHEMA_DUPLICATE_CONFLICT       the same entity described twice with different values: the same @id, or two
                                  products with the same sku, disagreeing on name, price, url, sku or telephone
                                  (SCMA-017). Repeating an identical block is harmless and isn't reported.
Video and audio
  VIDEO_NOT_MARKED_UP             a video on the page (a <video> with controls, or an embed from a video host) and no
                                  VideoObject in its structured data or microdata (MEDIA-001). Background videos
                                  (autoplay, muted, no controls) are decoration and don't count.
  VIDEO_DESCRIPTION_MISSING       a VideoObject with no description (MEDIA-002)
  VIDEO_DURATION_INVALID          a VideoObject duration that isn't an ISO 8601 duration (PT1M30S), or is zero
                                  (MEDIA-005). A missing duration is allowed.
  VIDEO_CONTENT_URL_MISSING       a VideoObject with neither contentUrl nor embedUrl, so the video itself can't be
                                  found from the markup (MEDIA-008)
  AUDIO_METADATA_MISSING          an <audio> with controls and no AudioObject (or PodcastEpisode / MusicRecording) in
                                  the structured data, or an AudioObject with no name (MEDIA-011)
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Tuple

from qc6 import ruleset_page_checks as RP
from qc6 import schemaorg_vocab as V

RULES = ("OFFER_SHIPPING_MISSING", "OFFER_RETURN_POLICY_MISSING", "MERCHANT_POLICY_INCOMPLETE",
         "LOCAL_BUSINESS_PHONE_MISSING", "LOCAL_BUSINESS_HOURS_MISSING", "OPENING_HOURS_INVALID",
         "SCHEMA_DUPLICATE_CONFLICT", "VIDEO_NOT_MARKED_UP", "VIDEO_DESCRIPTION_MISSING", "VIDEO_DURATION_INVALID",
         "VIDEO_CONTENT_URL_MISSING", "AUDIO_METADATA_MISSING")
APPLIES = {"OFFER_SHIPPING_MISSING": "priced_offers", "OFFER_RETURN_POLICY_MISSING": "priced_offers",
           "MERCHANT_POLICY_INCOMPLETE": "merchant_policies", "LOCAL_BUSINESS_PHONE_MISSING": "local_business",
           "LOCAL_BUSINESS_HOURS_MISSING": "local_business", "OPENING_HOURS_INVALID": "opening_hours",
           "SCHEMA_DUPLICATE_CONFLICT": "schema_entities", "VIDEO_NOT_MARKED_UP": "page_video",
           "VIDEO_DESCRIPTION_MISSING": "video", "VIDEO_DURATION_INVALID": "video_duration",
           "VIDEO_CONTENT_URL_MISSING": "video", "AUDIO_METADATA_MISSING": "audio"}
ORG_TYPES = {"Organization", "Corporation", "OnlineStore", "OnlineBusiness", "Store"} | set(V.LOCAL_BUSINESS_TYPES)
RETURN_CATEGORIES = {"MerchantReturnFiniteReturnWindow", "MerchantReturnNotPermitted", "MerchantReturnUnlimitedWindow",
                     "MerchantReturnUnspecified"}
DAYS = {"Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday", "PublicHolidays"}
COMPARED = ("name", "sku", "url", "telephone", "price")
# a video embedded from a video host (the player address in an <iframe>)
VIDEO_HOSTS = re.compile(r"""<iframe\b[^>]*\bsrc\s*=\s*["']?(?:https?:)?//(?:www\.)?(?:youtube(?:-nocookie)?\.com/embed/|"""
                         r"""player\.vimeo\.com/video/|(?:www\.)?dailymotion\.com/embed/|fast\.wistia\.(?:net|com)/embed/|"""
                         r"""players\.brightcove\.net/|cdn\.jwplayer\.com/players/|(?:www\.)?loom\.com/embed/)""", re.I)
_VIDEO = re.compile(r"<video\b([^>]*)>", re.I)
_AUDIO = re.compile(r"<audio\b([^>]*)>", re.I)
_MICRO_VIDEO = re.compile(r"""itemtype\s*=\s*["']?https?://schema\.org/VideoObject""", re.I)
_DURATION = re.compile(r"^P(?!$)(?:\d+Y)?(?:\d+M)?(?:\d+W)?(?:\d+D)?(?:T(?=\d)(?:\d+H)?(?:\d+M)?(?:\d+(?:\.\d+)?S)?)?$")
_D = r"(?:Mo|Tu|We|Th|Fr|Sa|Su)"
_HOURS_TEXT = re.compile(rf"^{_D}(?:\s*[-,]\s*{_D})*(?:\s+(?:[01]?\d|2[0-3]):[0-5]\d\s*-\s*(?:[01]?\d|2[0-4]):[0-5]\d)?$")
_TIME = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?:Z|[+-]\d{2}:?\d{2})?$|^24:00(?::00)?$")


def _attr_names(attrs: str) -> set:
    return {m.group(1).lower() for m in re.finditer(r"([\w-]+)(?=\s|=|$|/)", attrs)}


def _name(n: Dict[str, Any], default: str) -> str:
    v = n.get("name")
    return f"{(_types(n) or [default])[0]} {v[:60]!r}" if isinstance(v, str) and v.strip() else (_types(n) or [default])[0]


def _types(n: Dict[str, Any]) -> List[str]:
    return [x for x in (RP._local_name(t) for t in RP.types_of(n)) if x]


def _of(roots: List[Any], accept) -> List[Dict[str, Any]]:
    return [node for root in roots for _p, node in RP.walk(root) if set(_types(node)) & accept]


_filled = RP._filled


def _list(v: Any) -> List[Any]:
    return v if isinstance(v, list) else [v] if v is not None else []


def _enum(v: Any) -> str:
    return str(v).strip().rsplit("/", 1)[-1] if isinstance(v, str) else ""


# ------------------------------------------------------------------ commerce
def priced_offers(roots: List[Any]) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """[(product, offer)] for the products' offers that give a price (an offer with no price isn't a listing)."""
    out = []
    for p in _of(roots, V.PRODUCT_TYPES):
        for o in _list(p.get("offers")):
            if isinstance(o, dict) and (_filled(o.get("price")) or _filled(o.get("lowPrice"))
                                        or _filled(o.get("priceSpecification"))):
                out.append((p, o))
    return out


def offer_problems(roots: List[Any]) -> Tuple[int, List[str], List[str]]:
    """(priced offers, [offers with no shipping details], [offers with no return policy]). An organisation on the page
    that gives a shipping service / return policy answers for all its offers."""
    offers = priced_offers(roots)
    orgs = _of(roots, ORG_TYPES)
    org_ships = any(_filled(o.get("hasShippingService")) or _filled(o.get("shippingDetails")) for o in orgs)
    org_returns = any(_filled(o.get("hasMerchantReturnPolicy")) for o in orgs)
    ship, ret = [], []
    for p, o in offers:
        who = _name(p, "Product")
        if not org_ships and not _filled(o.get("shippingDetails")):
            ship.append(f"{who}: its offer has no shippingDetails")
        if not org_returns and not _filled(o.get("hasMerchantReturnPolicy")):
            ret.append(f"{who}: its offer has no hasMerchantReturnPolicy")
    return len(offers), ship, ret


def policy_problems(roots: List[Any]) -> Tuple[int, List[str]]:
    """(merchant return policies + shipping details, [what each is missing])."""
    out = []
    policies = _of(roots, {"MerchantReturnPolicy"})
    shipping = _of(roots, {"OfferShippingDetails"})
    for n in policies:
        miss = []
        if not _filled(n.get("applicableCountry")):
            miss.append("applicableCountry")
        cats = [_enum(c) for c in _list(n.get("returnPolicyCategory"))]
        if not cats:
            miss.append("returnPolicyCategory")
        elif not set(cats) <= RETURN_CATEGORIES:
            miss.append(f"a valid returnPolicyCategory (it is {cats[0]!r})")
        elif "MerchantReturnFiniteReturnWindow" in cats and not _filled(n.get("merchantReturnDays")) and \
                not _filled(n.get("merchantReturnPeriod")):
            miss.append("merchantReturnDays (the return window is finite)")
        if miss:
            out.append(f"MerchantReturnPolicy has no {', '.join(miss)}")
    for n in shipping:
        miss = []
        if not _filled(n.get("shippingDestination")):
            miss.append("shippingDestination")
        no_ship = str(n.get("doesNotShip")).strip().lower() in ("true", "1")
        if not no_ship and not _filled(n.get("shippingRate")):
            miss.append("shippingRate")
        if miss:
            out.append(f"OfferShippingDetails has no {' or '.join(miss)}")
    return len(policies) + len(shipping), out


# ------------------------------------------------------------------ local business
def local_problems(roots: List[Any]) -> Tuple[int, List[str], List[str]]:
    """(local businesses, [with no telephone], [with no opening hours])."""
    nodes = _of(roots, V.LOCAL_BUSINESS_TYPES)
    phone, hours = [], []
    for n in nodes:
        who = _name(n, "LocalBusiness")
        points = [c for c in _list(n.get("contactPoint")) if isinstance(c, dict)]
        if not _filled(n.get("telephone")) and not any(_filled(c.get("telephone")) for c in points):
            phone.append(f"{who} has no telephone")
        if not _filled(n.get("openingHours")) and not _filled(n.get("openingHoursSpecification")):
            hours.append(f"{who} has no openingHours or openingHoursSpecification")
    return len(nodes), phone, hours


def hours_problems(roots: List[Any]) -> Tuple[int, List[str]]:
    """(opening-hours values, [why each bad one is bad]), on any node that gives them."""
    n, out = 0, []
    for root in roots:
        for _p, node in RP.walk(root):
            for text in _list(node.get("openingHours")):
                if not isinstance(text, str):
                    continue
                for part in [t.strip() for t in text.split(";") if t.strip()] or [text]:
                    n += 1
                    if not _HOURS_TEXT.match(part):
                        out.append(f"openingHours {part[:60]!r} isn't in the form \"Mo-Fr 09:00-17:00\"")
            if "OpeningHoursSpecification" in _types(node):
                n += 1
                days = [_enum(d) for d in _list(node.get("dayOfWeek"))]
                bad = [d for d in days if d not in DAYS]
                if bad:
                    out.append(f"openingHoursSpecification dayOfWeek {bad[0]!r} isn't a day")
                for k in ("opens", "closes"):
                    v = node.get(k)
                    if v is not None and not (isinstance(v, str) and _TIME.match(v.strip())):
                        out.append(f"openingHoursSpecification {k} {str(v)[:30]!r} isn't a time of day (hh:mm)")
    return n, out


# ------------------------------------------------------------------ the same entity twice
def _scalar(v: Any) -> str:
    if isinstance(v, (str, int, float)) and not isinstance(v, bool):
        return " ".join(str(v).split()).lower()
    return ""


def _price(n: Dict[str, Any]) -> str:
    for o in _list(n.get("offers")):
        if isinstance(o, dict) and _scalar(o.get("price")):
            return _scalar(o.get("price"))
    return _scalar(n.get("price"))


def conflicts(roots: List[Any]) -> Tuple[int, List[str]]:
    """(entities with an @id or a product sku, [the ones described twice with different values])."""
    groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for root in roots:
        for _p, node in RP.walk(root):
            ident = _scalar(node.get("@id"))
            # a bare reference ({"@id": ...} alone) points at the entity, it doesn't describe it
            if ident and len([k for k in node if k not in ("@id", "@type", "@context")]) > 0:
                groups.setdefault(("@id", ident), []).append(node)
            if set(_types(node)) & V.PRODUCT_TYPES and _scalar(node.get("sku")):
                groups.setdefault(("sku", _scalar(node.get("sku"))), []).append(node)
    out = []
    for (kind, ident), nodes in groups.items():
        if len(nodes) < 2:
            continue
        for prop in COMPARED:
            vals = {(_price(x) if prop == "price" else _scalar(x.get(prop))) for x in nodes}
            vals.discard("")
            if len(vals) > 1:
                shown = sorted(vals)[:2]
                out.append(f"{kind} {ident[:60]!r} is described twice with different {prop}: {shown[0]!r} and "
                           f"{shown[1]!r}")
                break
    return len(groups), out


# ------------------------------------------------------------------ video and audio
def page_videos(body: str) -> int:
    """Videos a visitor watches: <video> with controls, and players embedded from video hosts."""
    n = len(VIDEO_HOSTS.findall(body))
    for m in _VIDEO.finditer(body):
        attrs = _attr_names(m.group(1))
        if "controls" in attrs or not ({"autoplay", "muted"} <= attrs or "loop" in attrs):
            n += 1
    return n


def video_problems(roots: List[Any]) -> Tuple[int, int, List[str], List[str], List[str]]:
    """(VideoObjects, durations given, [no description], [bad duration], [no contentUrl / embedUrl])."""
    nodes = _of(roots, {"VideoObject"})
    desc, dur, url = [], [], []
    n_dur = 0
    for n in nodes:
        who = f"VideoObject {n['name'][:60]!r}" if isinstance(n.get("name"), str) and n["name"].strip() else "a VideoObject"
        if not _filled(n.get("description")):
            desc.append(f"{who} has no description")
        if n.get("duration") not in (None, ""):
            n_dur += 1
            d = n["duration"]
            if not (isinstance(d, str) and _DURATION.match(d.strip())):
                dur.append(f"{who}: duration {str(d)[:30]!r} isn't an ISO 8601 duration (e.g. PT1M30S)")
            elif not re.search(r"[1-9]", d):
                dur.append(f"{who}: duration {d!r} is zero")
        if not _filled(n.get("contentUrl")) and not _filled(n.get("embedUrl")):
            url.append(f"{who} has neither contentUrl nor embedUrl")
    return len(nodes), n_dur, desc, dur, url


def audio_problems(roots: List[Any], body: str) -> Tuple[int, List[str]]:
    players = sum(1 for m in _AUDIO.finditer(body) if "controls" in _attr_names(m.group(1)))
    nodes = _of(roots, {"AudioObject", "PodcastEpisode", "MusicRecording", "AudioObjectSnapshot"})
    out = []
    if players and not nodes:
        out.append(f"{players} audio player(s) on the page and no AudioObject in the structured data")
    for n in _of(roots, {"AudioObject"}):
        if not _filled(n.get("name")):
            out.append("an AudioObject has no name")
    return players + len(nodes), out


# ------------------------------------------------------------------ the scan
def scan(raw: str, body: str, roots: List[Any], facts: Dict[str, int], add: Callable[..., None]) -> None:
    """Add this module's problems for one page (see qc6.ruleset_page_checks.scan): roots are the page's schema.org
    JSON-LD roots."""
    def listed(rule: str, items: List[str]) -> None:
        if items:
            add(rule, items[0] + (f" (and {len(items) - 1} more)" if len(items) > 1 else ""), items)

    n, ship, ret = offer_problems(roots)
    facts["priced_offers"] = n
    listed("OFFER_SHIPPING_MISSING", ship)
    listed("OFFER_RETURN_POLICY_MISSING", ret)
    n, pol = policy_problems(roots)
    facts["merchant_policies"] = n
    listed("MERCHANT_POLICY_INCOMPLETE", pol)
    n, phone, hours = local_problems(roots)
    facts["local_business"] = max(facts.get("local_business", 0), n)
    listed("LOCAL_BUSINESS_PHONE_MISSING", phone)
    listed("LOCAL_BUSINESS_HOURS_MISSING", hours)
    n, bad_hours = hours_problems(roots)
    facts["opening_hours"] = n
    listed("OPENING_HOURS_INVALID", bad_hours)
    n, dup = conflicts(roots)
    facts["schema_entities"] = n
    listed("SCHEMA_DUPLICATE_CONFLICT", dup)
    videos = page_videos(body)
    n_obj, n_dur, desc, dur, url = video_problems(roots)
    facts["page_video"] = videos
    facts["video"] = max(facts.get("video", 0), n_obj)
    facts["video_duration"] = n_dur
    if videos and not n_obj and not _MICRO_VIDEO.search(raw):
        add("VIDEO_NOT_MARKED_UP", f"{videos} video(s) on the page and no VideoObject in its structured data")
    listed("VIDEO_DESCRIPTION_MISSING", desc)
    listed("VIDEO_DURATION_INVALID", dur)
    listed("VIDEO_CONTENT_URL_MISSING", url)
    n, audio = audio_problems(roots, body)
    facts["audio"] = n
    listed("AUDIO_METADATA_MISSING", audio)
