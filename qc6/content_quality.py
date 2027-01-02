"""Content quality: the text of each page, block by block, and what is wrong with it (spelling, grammar, punctuation,
language, repetition, readability).

Made in the crawl's parse step from the same server HTML (one crawl, one extraction): `BlockParser` is an
HTMLParser that can share the page's single tokenization (engine/qcv5/crawler/html_tee.py). `scan()` turns its blocks
into one record per page, written to the check's own `content.db` as the page is parsed (`ContentStore`), so nothing
grows in memory with the size of the check. Reports read it back (qc6.content_report).

Accuracy over volume. Every finding has a confidence, a detection method and a reason:
  95-100 high confidence, 80-94 likely, 60-79 manual review, below 60 not listed (counted as suppressed).
The bands are site settings (settings.content_quality.bands). Nothing here is scored, and nothing is ever changed
on the site; a person reviews and approves each correction (qc6.content_report, content_reviews).

What is checked, and how (deterministic, no paid service, no network):
  spelling     a curated list of common misspellings (the brief's examples included), with URLs, e-mail
               addresses, phone numbers, SKUs and other codes, acronyms and CamelCase names masked out, and the site's
               own allowlist (brand, product, person, legal, medical, financial, technical ... terms). A general
               dictionary is optional: settings.content_quality.dictionary = "pyspellchecker" uses that package if it
               is installed; its findings are manual-review only (a word missing from a dictionary is not an error).
  grammar      patterns precise enough to state: repeated words, a / an, "could of", pronoun and verb agreement,
               "our company provide", double comparatives, "your welcome".
  punctuation  space before punctuation, a missing space after it, repeated punctuation, unmatched brackets and
               quotes. Optional style notes (all-capitals text, "!!", a heading ending in a full stop) are kept apart
               as "style", never as errors. Repeated spaces are not checked: browsers collapse them, so readers never
               see them.
  language     per block and per page, from the script (Latin, Devanagari) and marker words: English, Hindi,
               Marathi, mixed (not an error in itself), other (unsupported: nothing is checked). The page's language is
               compared with its declared lang. English spelling conventions (Indian, British, American) are all
               accepted; a site using two conventions for the same word is told, as style.
               Spelling and grammar are checked for English only; Hindi and Marathi text is measured (words,
               sentences) and its language confirmed, but not spell-checked (no dictionary is bundled).
  repetition   the same sentence twice on a page; each main-content block's fingerprint (exact duplicates across
               pages) and the page's text simhash (near duplicates), grouped by the reports.
  readability  English only: Flesch reading ease, sentence length, very long sentences, one word dominating the
               text (an observation, kept apart from errors).
"""
from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import sqlite3
import threading
import unicodedata
import zlib
from html.parser import HTMLParser
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

VERSION = 1
METHOD_LIST = f"QC curated misspellings v{VERSION}"

MAX_BLOCKS = 1500          # blocks checked per page
TEXT_BUDGET = 40_000       # characters of block text kept per page (raw + normalised); counts and findings go on
MAX_ISSUES = 400           # findings kept per page (the rest counted)
JSONLD_TEXT_PROPS = ("name", "headline", "description", "text", "alternateName", "caption", "abstract")

BANDS = {"high": 95, "likely": 80, "review": 60}       # at or above; below "review": not listed
LANGS = {"en": "English", "hi": "Hindi", "mr": "Marathi", "mixed": "Mixed", "deva": "Devanagari (Hindi or Marathi)",
         "other": "Other (not supported)", "und": "Not enough text"}
SUPPORTED = ("en", "hi", "mr")

CATEGORIES = ("spelling", "grammar", "punctuation", "style", "language", "duplicate", "quality")

# ------------------------------------------------------------------------------------------------ dictionaries
# Common English misspellings -> correction. Only words that are wrong in every English convention (Indian, British,
# American): "colour", "organise", "centre" are never here. An underscore in a correction is a space.
MISSPELLINGS: Dict[str, str] = {w.split(":")[0]: w.split(":")[1].replace("_", " ") for w in """
abberation:aberration abscence:absence absense:absence acadamy:academy accademic:academic accomodate:accommodate
accomodation:accommodation accross:across acheive:achieve acheived:achieved acheivement:achievement acknowlege:acknowledge
acquaintence:acquaintance adress:address adresses:addresses adressed:addressed agressive:aggressive alot:a_lot
allready:already alltogether:altogether amature:amateur anually:annually apparant:apparent appearence:appearance
arguement:argument assesment:assessment asthetic:aesthetic athelete:athlete attendence:attendance availabe:available
availible:available awfull:awful basicly:basically beacuse:because becuase:because becasue:because begining:beginning
beleive:believe beleived:believed belive:believe benificial:beneficial bizzare:bizarre buisness:business
bussiness:business busness:business calender:calendar carreer:career catagory:category catagories:categories
cemetary:cemetery certian:certain collegue:colleague collegues:colleagues comming:coming commision:commission
commited:committed commitee:committee committment:commitment compleet:complete completly:completely compony:company
comapny:company compnay:company concious:conscious consciencious:conscientious contraversy:controversy
convinient:convenient curiousity:curiosity custmer:customer custmers:customers costumer:customer decieve:deceive
definately:definitely definatly:definitely definitly:definitely delivary:delivery dependant:dependent desicion:decision
developement:development diffrent:different dilema:dilemma disapear:disappear disapoint:disappoint dissapoint:disappoint
dissappear:disappear eficient:efficient embarass:embarrass embarassed:embarrassed enviroment:environment
enviromental:environmental equiptment:equipment excercise:exercise exellent:excellent excelent:excellent existance:existence
expereince:experience experiance:experience explaination:explanation familar:familiar febuary:February finaly:finally
flourescent:fluorescent foriegn:foreign fourty:forty freind:friend freinds:friends fullfil:fulfil garantee:guarantee
gaurantee:guarantee guarentee:guarantee goverment:government govermental:governmental grammer:grammar greatful:grateful
guidence:guidance happend:happened harrass:harass heighth:height heirarchy:hierarchy hygeine:hygiene hypocracy:hypocrisy
idenity:identity immediatly:immediately imediately:immediately incidently:incidentally independant:independent
infomation:information informtion:information intrest:interest intresting:interesting knowlege:knowledge liason:liaison
libary:library lisence:licence maintainance:maintenance maintanance:maintenance maintenence:maintenance managment:management
millenium:millennium miniture:miniature mischievious:mischievous mispell:misspell neccessary:necessary necessery:necessary
neccesary:necessary nieghbour:neighbour noticable:noticeable occassion:occasion occassionally:occasionally occured:occurred
occurence:occurrence occurrance:occurrence ocurred:occurred offical:official oppurtunity:opportunity oportunity:opportunity
orignal:original paralell:parallel parliment:parliament particulary:particularly payed:paid percieve:perceive
performence:performance permanant:permanent perseverence:perseverance persue:pursue posession:possession possesion:possession
potatos:potatoes preceed:precede prefered:preferred presance:presence privelege:privilege priviledge:privilege
proffesional:professional profesional:professional programe:programme pronounciation:pronunciation propoganda:propaganda
publically:publicly quater:quarter questionaire:questionnaire recieve:receive recieved:received reciept:receipt
recomend:recommend recomended:recommended reccomend:recommend reccommend:recommend refered:referred referance:reference
relevent:relevant religous:religious remeber:remember repetative:repetitive resistence:resistance responsability:responsibility
resturant:restaurant rythm:rhythm saftey:safety sieze:seize secratary:secretary seperate:separate seperately:separately
servise:service servises:services sevice:service sevices:services similiar:similar sincerly:sincerely speach:speech
succesful:successful sucessful:successful successfull:successful sucess:success supercede:supersede suprise:surprise
suprised:surprised tecnology:technology technolgy:technology temperture:temperature tendancy:tendency therefor:therefore
threshhold:threshold tommorow:tomorrow tomorow:tomorrow tounge:tongue truely:truly twelth:twelfth tyrany:tyranny
underate:underrate untill:until unfortunatly:unfortunately unneccessary:unnecessary vaccuum:vacuum vegtable:vegetable
vehical:vehicle visable:visible wierd:weird wellcome:welcome wether:whether wich:which withold:withhold writting:writing
teh:the hte:the adn:and taht:that thier:their recieving:receiving acess:access adminstration:administration
anouncement:announcement aplication:application appoinment:appointment asociation:association attachement:attachment
benifit:benefit benifits:benefits cancelation:cancellation certificat:certificate clinet:client comission:commission
comunication:communication confirmaton:confirmation consultent:consultant deposite:deposit discription:description
eligiblity:eligibility enquiery:enquiry finacial:financial garanty:guaranty helpfull:helpful insurence:insurance
intrest:interest investmant:investment lenght:length messege:message oppertunity:opportunity payement:payment
prefrence:preference proccess:process procces:process purchace:purchase recievable:receivable registeration:registration
reimbursment:reimbursement requirment:requirement responce:response schedual:schedule statment:statement strenght:strength
submited:submitted suport:support tution:tuition usefull:useful verfication:verification warrenty:warranty
""".split()}

# Words that look odd to a generic checker but are standard (Indian English vocabulary, common Indian words in
# English text): never flagged, whatever the dictionary.
BUILTIN_ALLOW = frozenset("""
lakh lakhs crore crores prepone preponed prepones rupee rupees paise aadhaar aadhar pan gst gstin upi emi emis
neft rtgs imps ifsc kyc nbfc nri nris sebi rbi irdai ipo sip sips demat tehsil taluka taluk panchayat mandi kirana
dhaba ji sahib shri smt namaste diwali holi navratri ganesh ganpati pooja puja mehendi mehndi saree sari kurta dhoti
chai masala paneer roti chapati biryani tiffin ayurveda ayurvedic yoga crorepati lakhpati
""".split())

# English spelling conventions: (Indian / British, American). Both are correct; a site using both is told (style).
VARIANTS: Tuple[Tuple[str, str], ...] = tuple(tuple(p.split("/")) for p in """
colour/color colours/colors favour/favor favourite/favorite honour/honor labour/labor neighbour/neighbor
behaviour/behavior flavour/flavor humour/humor rumour/rumor organise/organize organised/organized organisation/organization
organisations/organizations realise/realize realised/realized recognise/recognize recognised/recognized
prioritise/prioritize optimise/optimize optimised/optimized customise/customize customised/customized
authorise/authorize authorised/authorized finalise/finalize utilise/utilize analyse/analyze analysed/analyzed
centre/center centres/centers metre/meter litre/liter theatre/theater fibre/fiber cheque/check catalogue/catalog
dialogue/dialog programme/program travelled/traveled travelling/traveling cancelled/canceled cancelling/canceling
jewellery/jewelry defence/defense licence/license offence/offense enrolment/enrollment fulfil/fulfill
""".split())
_VARIANT_OF = {w: i for i, pair in enumerate(VARIANTS) for w in pair}
_LISTED = frozenset(MISSPELLINGS) | frozenset(_VARIANT_OF)     # the words the built-in spelling check acts on

EN_STOP = frozenset("""
the and of to a in is for on with that this you your our are we it as be at by or from an will can more all
not have has was were their they he she his her its which who what when where how about into than then them also
any each other some such only new may but if so do does did been being would should could one two get make
""".split())

# a / an: words whose sound breaks the letter rule
AN_BEFORE_CONSONANT_LETTER = frozenset("hour hours hourly honest honestly honour honours honor honorary heir heirs "
                                       "herb herbs".split())
A_BEFORE_VOWEL_LETTER = frozenset("""
one once unique unit units united universe universal university unicorn uniform uniformly union unions unisex useful
useless user users usual usually utility utilities usage use used euro euros european ewe ubiquitous unanimous
uranium urinal uterus usable utensil utopia eulogy euphoria""".split())

_MR_MARKERS = frozenset("आहे आहेत आणि नाही मध्ये आम्ही तुम्ही साठी आपण झाले करा होता होती होते च्या ची चा चे आपले आमचे "
                        "केले असे तसेच येथे".split())
_HI_MARKERS = frozenset("है हैं और नहीं में हम आप के की का लिए था थी थे करें यह वह को से पर भी हमारे आपके गया".split())

# ------------------------------------------------------------------------------------------------ the HTML side
BLOCK_TAGS = frozenset("h1 h2 h3 h4 h5 h6 p li td th dt dd blockquote figcaption caption label button summary "
                       "legend option title".split())
CONTAINER_TAGS = BLOCK_TAGS | frozenset("div section article main header footer nav aside body form ul ol dl table "
                                        "tr thead tbody tfoot figure details fieldset address".split())
SKIP_TAGS = frozenset("script style noscript template svg math code pre textarea iframe object canvas select".split())
VOID_TAGS = frozenset("area base br col embed hr img input link meta param source track wbr keygen".split())
SECTION_TAGS = {"header": "header", "nav": "navigation", "footer": "footer", "aside": "sidebar", "main": "main",
                "form": "form"}
ROLE_SECTION = {"banner": "header", "navigation": "navigation", "contentinfo": "footer", "complementary": "sidebar",
                "main": "main", "search": "form"}
_IMPLIED_CLOSE = {"p": BLOCK_TAGS | frozenset("div section article ul ol table form header footer nav aside main "
                                              "figure blockquote".split()),
                  "li": frozenset({"li"}), "dt": frozenset({"dt", "dd"}), "dd": frozenset({"dt", "dd"}),
                  "td": frozenset({"td", "th", "tr"}), "th": frozenset({"td", "th", "tr"}), "tr": frozenset({"tr"}),
                  "option": frozenset({"option"})}


def _hidden(attrs: Dict[str, Optional[str]]) -> bool:
    if "hidden" in attrs or (attrs.get("aria-hidden") or "").lower() == "true":
        return True
    st = (attrs.get("style") or "").replace(" ", "").lower()
    return "display:none" in st or "visibility:hidden" in st


class BlockParser(HTMLParser):
    """The page's text blocks, in order, with where each one is. Works alone (feed / close) or fed by the shared
    tokenization (html_tee.TeeParser): convert_charrefs=True, like every parser there."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: List[Dict[str, Any]] = []
        self.html_lang = ""
        self.jsonld: List[str] = []
        self._stack: List[Dict[str, Any]] = []      # open elements: tag, id, cls, idx, section, hidden, buf
        self._skip = 0
        self._ld: Optional[List[str]] = None
        self._title: Optional[List[str]] = None
        self._children: List[Dict[str, int]] = [{}]
        self._seq = 0

    # -- structure
    def _path(self) -> str:
        parts = []
        for e in self._stack:
            s = e["tag"]
            if e["id"]:
                s += "#" + e["id"][:40]
            elif e["cls"]:
                s += "." + e["cls"][:40]
            if e["idx"] > 1:
                s += f":nth-of-type({e['idx']})"
            parts.append(s)
        return " > ".join(parts)[-400:]

    def _section(self) -> str:
        for e in reversed(self._stack):
            if e["section"]:
                return e["section"]
        return "main"

    def _is_hidden(self) -> bool:
        return any(e["hidden"] for e in self._stack)

    def _owner(self) -> Optional[Dict[str, Any]]:
        for e in reversed(self._stack):
            if e["own"]:
                return e
        return None

    def _flush(self, e: Dict[str, Any]) -> None:
        if e["buf"]:
            raw = "".join(e["buf"])
            e["buf"] = []
            if raw.strip():
                self._add(e["tag"], raw, e, self._section_of(e), self._hidden_at(e))

    def _section_of(self, e: Dict[str, Any]) -> str:
        i = self._stack.index(e) if e in self._stack else len(self._stack) - 1
        for x in reversed(self._stack[:i + 1]):
            if x["section"]:
                return x["section"]
        return "main"

    def _hidden_at(self, e: Dict[str, Any]) -> bool:
        i = self._stack.index(e) if e in self._stack else len(self._stack) - 1
        return any(x["hidden"] for x in self._stack[:i + 1])

    def _add(self, tag: str, raw: str, e: Optional[Dict[str, Any]], section: str, hidden: bool, path: str = "") -> None:
        if len(self.blocks) >= MAX_BLOCKS:
            return
        self._seq += 1
        self.blocks.append({"seq": self._seq, "tag": tag, "id": (e or {}).get("id", "") if e else "",
                            "cls": (e or {}).get("cls", "") if e else "", "path": path or self._path(),
                            "section": section, "raw": raw, "visible": not hidden})

    def _pop_to(self, i: int) -> None:
        while len(self._stack) > i:
            self._flush(self._stack[-1])              # while it is still open: its own path, section and hidden flag
            self._stack.pop()
            self._children.pop()

    # -- events
    def handle_starttag(self, tag, attrs):
        a = {k: v for k, v in attrs}
        if self._skip:
            if tag in SKIP_TAGS and tag not in VOID_TAGS:
                self._skip += 1
            return
        if tag == "html":
            self.html_lang = (a.get("lang") or "").strip()[:20]
        if tag == "script":
            if (a.get("type") or "").lower().strip() == "application/ld+json":
                self._ld = []
            self._skip += 1
            return
        if tag in SKIP_TAGS:
            self._skip += 1
            return
        if tag == "title" and not self._title and not self.blocks_have("title"):
            self._title = []
            return
        if tag == "meta":
            name = (a.get("name") or a.get("property") or "").lower()
            if name in ("description", "og:title", "og:description", "twitter:title", "twitter:description"):
                c = a.get("content") or ""
                if c.strip():
                    self._add(f"meta[{name}]", c, None, "metadata", False, path=f"head > meta[{name}]")
            return
        if tag in VOID_TAGS:
            if tag == "img":
                for att in ("alt", "title"):
                    v = a.get(att)
                    if v and v.strip():
                        self._add(f"img@{att}", v, None, "images", self._is_hidden(), path=self._path() + " > img")
            elif tag == "input" and (a.get("type") or "text").lower() not in ("hidden", "submit", "button"):
                v = a.get("placeholder")
                if v and v.strip():
                    self._add("input@placeholder", v, None, "form", self._is_hidden(), path=self._path() + " > input")
            elif tag == "input" and (a.get("type") or "").lower() in ("submit", "button") and (a.get("value") or "").strip():
                self._add("input@value", a["value"], None, "form", self._is_hidden(), path=self._path() + " > input")
            return
        # implied closes: <p> ... <div>, <li> ... <li>
        for i in range(len(self._stack) - 1, -1, -1):
            open_tag = self._stack[i]["tag"]
            if open_tag in _IMPLIED_CLOSE and tag in _IMPLIED_CLOSE[open_tag]:
                self._pop_to(i)
                break
            if open_tag in ("ul", "ol", "table", "dl", "div", "section", "article", "body"):
                break
        hidden = _hidden(a)
        own_text = tag in CONTAINER_TAGS or (hidden and not self._is_hidden())   # hidden <span> text: a block of its own
        if own_text:                                 # text before a nested block is its own block
            own = self._owner()
            if own is not None:
                self._flush(own)
        sib = self._children[-1]
        sib[tag] = sib.get(tag, 0) + 1
        cls = (a.get("class") or "").split()
        section = SECTION_TAGS.get(tag, "") or ROLE_SECTION.get((a.get("role") or "").lower(), "")
        if not section and any("breadcrumb" in c.lower() for c in cls):
            section = "navigation"
        self._stack.append({"tag": tag, "id": (a.get("id") or "").strip(), "cls": cls[0] if cls else "",
                            "idx": sib[tag], "section": section, "hidden": hidden, "buf": [], "own": own_text})
        self._children.append({})
        if tag in ("button", "a") and (a.get("aria-label") or "").strip():
            self._stack[-1]["aria"] = a["aria-label"]

    def blocks_have(self, tag: str) -> bool:
        return any(b["tag"] == tag for b in self.blocks)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self._skip:
            if tag in SKIP_TAGS:
                self._skip -= 1
                if tag == "script" and self._ld is not None:
                    self.jsonld.append("".join(self._ld)[:50_000])
                    self._ld = None
            return
        if tag == "title" and self._title is not None:
            t = "".join(self._title)
            self._title = None
            if t.strip():
                self._add("title", t, None, "metadata", False, path="head > title")
            return
        for i in range(len(self._stack) - 1, -1, -1):
            if self._stack[i]["tag"] == tag:
                e = self._stack[i]
                if e.get("aria") and not "".join(e["buf"]).strip():
                    self._add(f"{tag}@aria-label", e["aria"], e, self._section_of(e), self._hidden_at(e))
                self._pop_to(i)
                return

    def handle_data(self, data):
        if self._skip:
            if self._ld is not None:
                self._ld.append(data)
            return
        if self._title is not None:
            self._title.append(data)
            return
        own = self._owner()
        if own is not None:
            own["buf"].append(data)

    def close(self):
        super().close()
        self.finish()

    def finish(self) -> None:
        """Flush what is still open and read the JSON-LD text (once). Fed by the shared tokenization, the caller calls
        this after the tee has closed; alone, close() does."""
        if getattr(self, "_finished", False):
            return
        self._finished = True
        self._pop_to(0)
        for raw in self.jsonld:
            self._jsonld_blocks(raw)

    def _jsonld_blocks(self, raw: str) -> None:
        try:
            data = json.loads(raw)
        except ValueError:
            return
        out: List[Tuple[str, str]] = []

        def walk(o: Any, typ: str, depth: int) -> None:
            if depth > 6 or len(out) > 60:
                return
            if isinstance(o, list):
                for x in o:
                    walk(x, typ, depth + 1)
            elif isinstance(o, dict):
                t = o.get("@type")
                t = (t[0] if isinstance(t, list) and t else t) if t else typ
                for k, v in o.items():
                    if k in JSONLD_TEXT_PROPS and isinstance(v, str) and v.strip() and not v.startswith("http"):
                        out.append((f"{t or 'Thing'}.{k}", v))
                    elif isinstance(v, (dict, list)):
                        walk(v, str(t or ""), depth + 1)
        walk(data, "", 0)
        for where, text in out:
            self._add(f"jsonld:{where}", text, None, "structured data", False, path=f"script[type=application/ld+json] {where}")


# ------------------------------------------------------------------------------------------------ text helpers
_WS = re.compile(r"\s+")
_ZW = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff\u00ad"), None)


def normalise(raw: str) -> str:
    """NFC, no zero-width characters, spaces collapsed: what a reader sees (the raw text is kept beside it)."""
    return _WS.sub(" ", unicodedata.normalize("NFC", raw).translate(_ZW).replace("\u00a0", " ")).strip()


# (pattern, characters one of which a match must contain): a pattern is skipped when the text has none of them (a
# mask only ever removes characters, so a pattern that can't match the text can't match it after the earlier masks)
_MASKS = [(re.compile(p, re.I), need) for p, need in (
    (r"https?://\S+", ("://",)), (r"\bwww\.\S+", (".",)), (r"[\w.+-]+@[\w-]+\.[\w.-]+", ("@",)),    # URLs, e-mail
    (r"\b[\w-]+\.(?:com|in|org|net|co|io|gov|edu|info|biz|uk|us|ai|app|dev|shop|store)\b(?:/\S*)?", (".",)),   # domains
    (r"(?:\+?\d[\d\s().-]{7,}\d)", None),                                       # phone numbers (needs a digit)
    (r"[@#][\w-]+", ("@", "#")),                                                # handles, hashtags
    (r"\b\w*\d\w*\b", None),                                                     # SKUs, codes, numbers (a digit)
    (r"\b\w+_\w+\b", ("_",)), (r"\b\w+\.(?:jpe?g|png|gif|webp|svg|pdf|docx?|xlsx?|csv|zip|html?|php|js|css)\b", (".",)),
    (r"\{\{.*?\}\}|\$\{.*?\}|<[^>]+>", ("{", "<")),                                 # template tokens, stray tags
)]
_DIGIT = re.compile(r"\d")


MASK = "\x00"


def mask(text: str) -> str:
    """Identifiers, addresses and codes blanked out with NUL characters (same length, so positions still match the
    text): never spell- or grammar-checked, and never read as a word, a space or punctuation ("Shop 2026." is not a
    space before a full stop; "the 42 the" is not a repeated word)."""
    digit = _DIGIT.search(text) is not None
    for rx, need in _MASKS:
        if (digit if need is None else any(c in text for c in need)):
            text = rx.sub(lambda m: MASK * len(m.group(0)), text)
    return text


_WORD = re.compile(r"[A-Za-z\u00c0-\u024f]+(?:'[A-Za-z]+)?")
_DEVA_WORD = re.compile(r"[\u0900-\u097f]+")
_SENT_SPLIT = re.compile(r"(?<=[.!?\u0964\u0965])\s+")


def sentences(text: str) -> List[str]:
    return [s for s in _SENT_SPLIT.split(text) if s.strip()]


def sentence_at(text: str, pos: int) -> str:
    start = 0
    for m in _SENT_SPLIT.finditer(text):
        if m.start() >= pos:
            return text[start:m.start()].strip()[:600]
        start = m.end()
    return text[start:].strip()[:600]


def context(text: str, start: int, end: int, pad: int = 25) -> str:
    """The text around [start, end), widened to whole words (at most `pad` characters each side)."""
    s = max(0, start - pad)
    while s > 0 and s < start and not text[s - 1].isspace():
        s += 1
    e = min(len(text), end + pad)
    while e < len(text) and e > end and not text[e].isspace():
        e -= 1
    return text[s:e].strip()


_ASCII_LETTER = re.compile(r"[A-Za-z]")
_NON_ASCII = re.compile(r"[^\x00-\x7f]")


def detect_language(text: str) -> Tuple[str, float]:
    """(language, confidence 0-1) of a piece of text from its script and marker words."""
    latin = len(_ASCII_LETTER.findall(text))        # ASCII letters at C speed; the loop reads the other characters
    deva = other = 0
    for ch in (() if text.isascii() else _NON_ASCII.findall(text)):
        o = ord(ch)
        if 0x0900 <= o <= 0x097F:                    # letters and vowel signs (isalpha() is False for the signs)
            if not (0x0964 <= o <= 0x096F):          # not the danda or a Devanagari digit
                deva += 1
            continue
        if not ch.isalpha():
            continue
        if o < 0x250:
            latin += 1
        else:
            other += 1
    total = latin + deva + other
    if total < 3:
        return "und", 0.0
    if deva / total >= 0.15 and latin / total >= 0.15 and min(deva, latin) >= 8:
        return "mixed", round(min(0.99, 0.5 + min(deva, latin) / total), 2)
    if deva / total >= 0.8:
        words = _DEVA_WORD.findall(text)
        mr = sum(1 for w in words if w in _MR_MARKERS)
        hi = sum(1 for w in words if w in _HI_MARKERS)
        if mr == hi:
            return "deva", 0.5
        best, n = ("mr", mr) if mr > hi else ("hi", hi)
        return best, round(min(0.99, 0.6 + 0.4 * (n - min(mr, hi)) / max(1, mr + hi)), 2)
    if latin / total >= 0.8:
        words = [w.lower() for w in _WORD.findall(text)]
        if len(words) < 6:
            return "en", 0.6
        share = sum(1 for w in words if w in EN_STOP) / len(words)
        if share >= 0.12:
            return "en", round(min(0.99, 0.6 + share), 2)
        return ("other", 0.5) if share < 0.04 else ("en", 0.6)
    return "other", round(other / total, 2)


@functools.lru_cache(maxsize=65536)
def _syllables(word: str) -> int:
    w = word.lower()
    groups = re.findall(r"[aeiouy]+", w)
    n = len(groups)
    if w.endswith("e") and not w.endswith(("le", "ee")) and n > 1:
        n -= 1
    return max(1, n)


def flesch(words: List[str], n_sentences: int) -> Optional[float]:
    if len(words) < 30 or n_sentences == 0:
        return None
    syl = sum(_syllables(w) for w in words)
    return round(206.835 - 1.015 * (len(words) / n_sentences) - 84.6 * (syl / len(words)), 1)


def simhash(words: Sequence[str]) -> Optional[int]:
    """64-bit simhash of word 3-shingles (near-duplicate pages); None under 30 words."""
    if len(words) < 30:
        return None
    n = len(words) - 2
    bits = "".join(format(int.from_bytes(hashlib.blake2b(" ".join(words[i:i + 3]).encode(), digest_size=8).digest(), "big"),
                          "064b") for i in range(n))
    # bit b of the result (b = 0 is the lowest) is set when more than half of the shingles have it; in the 64-character
    # binary strings, bit b is character 63 - b, so each column is counted with one slice
    return sum(1 << (63 - c) for c in range(64) if 2 * bits[c::64].count("1") > n)


def fingerprint(text: str) -> str:
    return hashlib.blake2b(normalise(text).lower().encode(), digest_size=10).hexdigest()


# ------------------------------------------------------------------------------------------------ configuration
def config(settings: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The site's content-quality settings, checked: locale, allowlist (terms, optionally with a category), bands,
    optional dictionary, whether hidden text is checked, whether it is on at all."""
    raw = dict((settings or {}).get("content_quality") or {})
    allow: Dict[str, str] = {}
    for x in raw.get("allow") or []:
        if isinstance(x, str) and x.strip():
            allow[x.strip().lower()] = "custom"
        elif isinstance(x, dict) and str(x.get("term") or "").strip():
            allow[str(x["term"]).strip().lower()] = str(x.get("category") or "custom")[:40]
    bands = dict(BANDS)
    for k in BANDS:
        try:
            if k in (raw.get("bands") or {}):
                bands[k] = max(0, min(100, int(raw["bands"][k])))
        except (TypeError, ValueError):
            pass
    locale = str(raw.get("locale") or "en-IN")
    return {"enabled": raw.get("enabled", True) is not False, "locale": locale if locale in ("en-IN", "en-GB", "en-US") else "en-IN",
            "allow": allow, "bands": bands, "dictionary": str(raw.get("dictionary") or "builtin"),
            "check_hidden": bool(raw.get("check_hidden", False))}


def validate_settings(value: Any) -> Optional[str]:
    """Why a content_quality settings value can't be saved, or None."""
    if not isinstance(value, dict):
        return "content_quality must be an object"
    if "locale" in value and value["locale"] not in ("en-IN", "en-GB", "en-US"):
        return "content_quality.locale must be en-IN, en-GB or en-US"
    allow = value.get("allow", [])
    if not isinstance(allow, list) or len(allow) > 5000:
        return "content_quality.allow must be a list of at most 5,000 terms"
    for x in allow:
        term = x if isinstance(x, str) else (x.get("term") if isinstance(x, dict) else None)
        if not isinstance(term, str) or not term.strip() or len(term) > 100:
            return "each allowlist term must be text of 1 to 100 characters"
    b = value.get("bands", {})
    if not isinstance(b, dict) or any(k not in BANDS for k in b):
        return "content_quality.bands may set high, likely and review"
    try:
        vals = {k: int(b.get(k, BANDS[k])) for k in BANDS}
    except (TypeError, ValueError):
        return "content_quality.bands must be numbers"
    if not (0 <= vals["review"] <= vals["likely"] <= vals["high"] <= 100):
        return "content_quality.bands must be 0 <= review <= likely <= high <= 100"
    if value.get("dictionary", "builtin") not in ("builtin", "pyspellchecker"):
        return "content_quality.dictionary must be builtin or pyspellchecker"
    return None


def band(conf: int, bands: Dict[str, int]) -> str:
    if conf >= bands["high"]:
        return "high"
    if conf >= bands["likely"]:
        return "likely"
    if conf >= bands["review"]:
        return "review"
    return "suppressed"


_SPELLER: Dict[str, Any] = {}


def _speller():
    if "s" not in _SPELLER:
        try:
            from spellchecker import SpellChecker    # optional (pyspellchecker); never required
            _SPELLER["s"] = SpellChecker()
        except Exception:                            # noqa: BLE001
            _SPELLER["s"] = None
    return _SPELLER["s"]


# ------------------------------------------------------------------------------------------------ the checks
RULES: Dict[str, Dict[str, Any]] = {
    "SPELLING_KNOWN_MISSPELLING": {"cat": "spelling", "what": "A word on QC's list of common misspellings",
                                   "method": "curated list (wrong in Indian, British and American English)",
                                   "conf": "97 in running text; 85 for a capitalised word inside a sentence (it may be a name)",
                                   "langs": "English", "fix": "Correct the spelling."},
    "SPELLING_UNKNOWN_WORD": {"cat": "spelling", "what": "A word the optional dictionary (pyspellchecker) doesn't know",
                              "method": "pyspellchecker, only when settings.content_quality.dictionary = pyspellchecker",
                              "conf": "70: manual review (a word missing from a dictionary is not an error)",
                              "langs": "English", "fix": "Check the word; add it to the site's allowlist if it is right."},
    "SPELLING_CONVENTION_MIXED": {"cat": "style", "what": "The site uses two spelling conventions for the same word "
                                  "(e.g. colour and color)", "method": "variant pairs, across the whole check",
                                  "conf": "70: a choice, not an error", "langs": "English",
                                  "fix": "Pick one convention (Indian and British English use -our / -ise)."},
    "GRAMMAR_REPEATED_WORD": {"cat": "grammar", "what": "The same word twice in a row", "method": "pattern",
                              "conf": "95 (70 for words that can repeat: that that, had had)", "langs": "English",
                              "fix": "Remove the repeated word."},
    "GRAMMAR_ARTICLE": {"cat": "grammar", "what": "a / an before the wrong sound", "method": "pattern with sound exceptions",
                        "conf": "90", "langs": "English", "fix": "Use 'an' before a vowel sound and 'a' before a consonant sound."},
    "GRAMMAR_MODAL_OF": {"cat": "grammar", "what": "could of / should of / would of", "method": "pattern", "conf": "95",
                         "langs": "English", "fix": "Write 'could have', 'should have', 'would have'."},
    "GRAMMAR_AGREEMENT": {"cat": "grammar", "what": "Subject and verb don't agree (we was, he are, our company provide)",
                          "method": "pattern", "conf": "85-92", "langs": "English", "fix": "Make the verb agree with its subject."},
    "GRAMMAR_COMPARATIVE": {"cat": "grammar", "what": "A double comparative (more better)", "method": "pattern",
                            "conf": "92", "langs": "English", "fix": "Drop 'more' / 'most'."},
    "GRAMMAR_YOUR_YOURE": {"cat": "grammar", "what": "your welcome", "method": "pattern", "conf": "85",
                           "langs": "English", "fix": "Write 'you're welcome'."},
    "PUNCT_SPACE_BEFORE": {"cat": "punctuation", "what": "A space before , ; : ! ? or a full stop", "method": "pattern",
                           "conf": "88", "langs": "English, Hindi, Marathi", "fix": "Remove the space before the mark."},
    "PUNCT_MISSING_SPACE": {"cat": "punctuation", "what": "No space after a comma or a full stop between words",
                            "method": "pattern (numbers, addresses, abbreviations excluded)", "conf": "80-85",
                            "langs": "English", "fix": "Add a space after the mark."},
    "PUNCT_REPEATED": {"cat": "punctuation", "what": "The same punctuation mark twice (,, ;; ..)", "method": "pattern",
                       "conf": "90", "langs": "all", "fix": "Keep one mark (or use a three-dot ellipsis)."},
    "PUNCT_UNMATCHED": {"cat": "punctuation", "what": "A bracket or quotation mark that is opened and not closed",
                        "method": "count per block", "conf": "75: manual review", "langs": "all",
                        "fix": "Close the bracket or quotation mark."},
    "STYLE_EXCLAMATIONS": {"cat": "style", "what": "!! or ?? (emphasis)", "method": "pattern", "conf": "70: a choice",
                           "langs": "all", "fix": "Optional: one mark reads calmer."},
    "STYLE_ALL_CAPS": {"cat": "style", "what": "A sentence typed in capitals", "method": "letters of a block of 5+ words",
                       "conf": "65: a choice", "langs": "English", "fix": "Optional: sentence case is easier to read; "
                       "use CSS for capitals in buttons and labels."},
    "STYLE_HEADING_FULL_STOP": {"cat": "style", "what": "A heading ending in a full stop", "method": "pattern",
                                "conf": "62: a choice", "langs": "English", "fix": "Optional: headings usually have no full stop."},
    "LANGUAGE_MISMATCH": {"cat": "language", "what": "The page's language differs from its declared lang",
                          "method": "script and marker words vs <html lang>", "conf": "the detection's confidence",
                          "langs": "English, Hindi, Marathi", "fix": "Set lang to the page's language, or check the text."},
    "LANGUAGE_UNCERTAIN": {"cat": "language", "what": "Devanagari text that could be Hindi or Marathi",
                           "method": "marker words tied", "conf": "60: manual review", "langs": "Hindi, Marathi",
                           "fix": "Confirm the language; set lang on the element if it differs from the page."},
    "DUPLICATE_SENTENCE": {"cat": "duplicate", "what": "The same sentence twice in the page's main content",
                           "method": "normalised sentence, 6+ words", "conf": "90", "langs": "all",
                           "fix": "Remove the repeat, or vary it."},
    "QUALITY_LONG_SENTENCE": {"cat": "quality", "what": "A sentence of more than 40 words",
                              "method": "word count", "conf": "70: an observation", "langs": "English",
                              "fix": "Optional: split it; long sentences are harder to read on a phone."},
    "QUALITY_TERM_DOMINATES": {"cat": "quality", "what": "One word is over 5 % of the main text (possible keyword stuffing)",
                               "method": "word frequency, 200+ words", "conf": "65: an observation", "langs": "English",
                               "fix": "Optional: use the word naturally; vary the wording."},
}

SEVERITY_ORDER = ("high", "medium", "low", "info")


def _severity(rule: str, section: str, tag: str, bnd: str) -> str:
    cat = RULES[rule]["cat"]
    if cat in ("style", "quality"):
        return "info"
    prominent = tag in ("title", "h1", "meta[description]") or tag.startswith("meta[og")
    if cat == "spelling":
        return "high" if prominent and bnd == "high" else ("medium" if bnd in ("high", "likely") else "low")
    if cat == "grammar":
        return "medium" if bnd in ("high", "likely") else "low"
    if cat == "language":
        return "medium" if rule == "LANGUAGE_MISMATCH" and bnd != "review" else "low"
    return "low"


def _priority(sev: str, bnd: str, cat: str) -> str:
    if cat in ("style", "quality"):
        return "P4"
    if sev == "high":
        return "P1"
    if sev == "medium":
        return "P2"
    return "P3" if bnd != "review" else "P4"


def _case_like(src: str, fix: str) -> str:
    if src.isupper() and len(src) > 1:
        return fix.upper()
    if src[:1].isupper():
        return fix[:1].upper() + fix[1:]
    return fix


_ARTICLE = re.compile(r"\b(a|an|A|An)\s+([A-Za-z][A-Za-z-]*)")
_REPEAT = re.compile(r"\b([A-Za-z]+)\s+\1\b", re.I)
_MAY_REPEAT = frozenset("that had is bye no so very really many blah ha".split())
_MODAL = re.compile(r"\b(could|should|would|must|might)\s+of\b", re.I)
_PRON = [(re.compile(r"\b(we|they|you)\s+(was)\b", re.I), "were", 92),
         (re.compile(r"\b(he|she|it)\s+(are)\b", re.I), "is", 92),
         (re.compile(r"\b(I)\s+(is)\b"), "am", 92),
         (re.compile(r"\b(he|she|it)\s+(don't)\b", re.I), "doesn't", 88),
         (re.compile(r"\b(they|we|I)\s+(has|doesn't)\b"), None, 90)]
_NOUN_SVA = re.compile(r"\b(our|the|this|your|my)\s+(company|firm|team|business|organisation|organization|website|store|"
                       r"shop|agency|brand|office|bank|school|hospital|clinic)\s+(provide|offer|deliver|help|give|make|serve|"
                       r"ensure|have|do|believe|work|understand|specialise|specialize)\b", re.I)
_COMPAR = re.compile(r"\b(more|most)\s+(better|worse|easier|cheaper|faster|bigger|smaller|larger|higher|lower|greater|"
                     r"quicker|simpler|safer|stronger|best|worst|easiest|cheapest|fastest|biggest|smallest)\b", re.I)
_YOURWELCOME = re.compile(r"\byour\s+welcome\b", re.I)
_SPACE_BEFORE = re.compile(r"(?<=[A-Za-z\u0900-\u097f)])[ \t]+([,;:!?](?![,;:!?)])|\.(?![.\w]))")
_MISSING_SPACE = [(re.compile(r"(?<=[a-z]{2})([,;])(?=[A-Za-z]{2})"), 85),
                  (re.compile(r"(?<=[a-z]{3})([.!?])(?=[A-Z][a-z]{2})"), 80)]
_REPEATED_PUNCT = re.compile(r"([,;:])\1+|(?<!\.)\.\.(?!\.)")
_EXCL = re.compile(r"[!?]{2,}")
_ABBREV = re.compile(r"\b(?:e\.g|i\.e|etc|vs|mr|mrs|ms|dr|st|no|nos|ltd|pvt|inc|co|jr|sr|u\.s|u\.k)\.", re.I)
_VERB_S = {"have": "has", "do": "does"}


def _vowel_sound(word: str) -> Optional[bool]:
    if (word.isupper() and len(word) > 1) or len(word) == 1:
        return None                                  # an acronym or a letter: read aloud either way, not judged
    w = word.lower()
    if w in AN_BEFORE_CONSONANT_LETTER:
        return True
    if w in A_BEFORE_VOWEL_LETTER or w.startswith(("uni", "use", "eu", "one")):
        return False
    return w[0] in "aeiou"


_ASCII_LOWER = re.compile(r"[a-z]")               # any lowercase ASCII letter: the text is not all capitals


class _Checker:
    def __init__(self, cfg: Dict[str, Any]):
        self.cfg = cfg
        self.allow = cfg["allow"]
        self.bands = cfg["bands"]
        self.issues: List[Dict[str, Any]] = []
        self.suppressed = 0
        self.counts: Dict[str, int] = {}
        self.variants: Dict[int, Dict[str, int]] = {}
        self.occ: Dict[str, int] = {}
        self.dropped = 0

    def variant(self, vi: int, lw: str) -> None:
        d = self.variants.setdefault(vi, {})
        d[lw] = d.get(lw, 0) + 1

    def add(self, rule: str, block: Dict[str, Any], orig: str, sugg: str, conf: int, pos: int = 0, why: str = "",
            sentence: Optional[str] = None, sugg_sentence: Optional[str] = None, anchor: Optional[str] = None) -> None:
        """anchor: what identifies the finding across checks when `orig` is a window of the text around it (the
        mark of a punctuation finding): fixing a word next to it must not make it a new finding."""
        bnd = band(conf, self.bands)
        if bnd == "suppressed":
            self.suppressed += 1
            return
        cat = RULES[rule]["cat"]
        sev = _severity(rule, block["section"], block["tag"], bnd)
        text = block["norm"]
        sent = sentence if sentence is not None else sentence_at(text, pos)
        if sugg_sentence is None and orig and sugg is not None and orig in sent:
            sugg_sentence = sent.replace(orig, sugg, 1)
        key = f"{rule}|{(anchor if anchor is not None else orig).lower()}|{block['section']}"
        self.occ[key] = self.occ.get(key, 0) + 1
        self.counts[cat] = self.counts.get(cat, 0) + 1
        if len(self.issues) >= MAX_ISSUES:
            self.dropped += 1
            return
        self.issues.append({"rule": rule, "cat": cat, "orig": orig[:200], "sugg": (sugg or "")[:200],
                            "sentence": sent, "sugg_sentence": (sugg_sentence or "")[:700], "seq": block["seq"],
                            "tag": block["tag"], "path": block["path"], "section": block["section"],
                            "lang": block.get("lang", ""), "conf": conf, "band": bnd, "sev": sev,
                            "prio": _priority(sev, bnd, cat), "method": RULES[rule]["method"], "why": why or RULES[rule]["what"],
                            "rec": RULES[rule]["fix"], "occ": self.occ[key], "key": key,
                            **({"anchor": anchor[:200]} if anchor is not None else {})})

    # -- English
    def spelling(self, b: Dict[str, Any], masked: str) -> None:
        speller = _speller() if self.cfg["dictionary"] == "pyspellchecker" else None
        if speller is None and _LISTED.isdisjoint(map(str.lower, _WORD.findall(masked))):
            return                                    # no listed misspelling or spelling variant in the block
        for m in _WORD.finditer(masked):
            w = m.group(0)
            lw = w.lower()
            if lw in self.allow or lw in BUILTIN_ALLOW or len(w) < 3:
                continue
            if (w.isupper() and len(w) <= 6) or (any(c.isupper() for c in w[1:]) and not w.isupper()):
                continue                              # acronyms, CamelCase brand and product names
            vi = _VARIANT_OF.get(lw)
            if vi is not None:
                self.variant(vi, lw)
            fix = MISSPELLINGS.get(lw)
            if fix:
                mid_sentence_cap = w[:1].isupper() and m.start() > 0 and masked[:m.start()].rstrip()[-1:] not in ".!?:\"'“("
                self.add("SPELLING_KNOWN_MISSPELLING", b, w, _case_like(w, fix), 85 if mid_sentence_cap else 97, m.start(),
                         why=f"'{w}' is a common misspelling of '{fix}'")
            elif speller is not None and w.islower() and len(w) >= 4 and lw not in _VARIANT_OF:
                if not speller.known([lw]):
                    cand = speller.correction(lw)
                    if cand and cand != lw:
                        self.add("SPELLING_UNKNOWN_WORD", b, w, cand, 70, m.start(),
                                 why=f"'{w}' is not in the dictionary; did you mean '{cand}'?")

    def grammar(self, b: Dict[str, Any], masked: str) -> None:
        for m in _REPEAT.finditer(masked):
            w = m.group(1)
            if w.lower() in self.allow:
                continue
            self.add("GRAMMAR_REPEATED_WORD", b, m.group(0), w, 70 if w.lower() in _MAY_REPEAT else 95, m.start(),
                     why=f"'{w}' is written twice")
        for m in _ARTICLE.finditer(masked):
            art, word = m.group(1), m.group(2)
            if word.lower() in EN_STOP:
                continue                              # "line a of the list": a letter used as a label, not an article
            vs = _vowel_sound(word)
            if vs is None:
                continue
            want = "an" if vs else "a"
            if art.lower() != want:
                fix = _case_like(art, want)
                self.add("GRAMMAR_ARTICLE", b, m.group(0), f"{fix} {word}", 90, m.start(),
                         why=f"'{word}' starts with a {'vowel' if vs else 'consonant'} sound")
        for m in _MODAL.finditer(masked):
            self.add("GRAMMAR_MODAL_OF", b, m.group(0), f"{m.group(1)} have", 95, m.start(), why="'of' instead of 'have'")
        for rx, fix, conf in _PRON:
            for m in rx.finditer(masked):
                verb = m.group(2)
                f = fix or {"has": "have", "doesn't": "don't"}[verb.lower()]
                self.add("GRAMMAR_AGREEMENT", b, m.group(0), f"{m.group(1)} {f}", conf, m.start(),
                         why=f"'{m.group(1)}' takes '{f}'")
        for m in _NOUN_SVA.finditer(masked):
            verb = m.group(3)
            f = _VERB_S.get(verb.lower()) or (verb + ("es" if verb.lower().endswith(("s", "sh", "ch", "x", "z")) else "s"))
            self.add("GRAMMAR_AGREEMENT", b, m.group(0), f"{m.group(1)} {m.group(2)} {f}", 85, m.start(),
                     why=f"'{m.group(2)}' is singular: '{f}'")
        for m in _COMPAR.finditer(masked):
            self.add("GRAMMAR_COMPARATIVE", b, m.group(0), m.group(2), 92, m.start(),
                     why=f"'{m.group(2)}' is already a comparative")
        for m in _YOURWELCOME.finditer(masked):
            self.add("GRAMMAR_YOUR_YOURE", b, m.group(0), _case_like(m.group(0), "you're welcome"), 85, m.start())

    def punctuation(self, b: Dict[str, Any], masked: str, english: bool) -> None:
        for m in _SPACE_BEFORE.finditer(masked):
            ctx = context(b["norm"], m.start(), m.end())
            self.add("PUNCT_SPACE_BEFORE", b, ctx, re.sub(r"[ \t]+([,;:!?.])", r"\1", ctx, count=1), 88, m.start(),
                     why=f"a space before '{m.group(1)}'", anchor=m.group(0))
        if english:
            clean = _ABBREV.sub(lambda x: MASK * len(x.group(0)), masked)
            for rx, conf in _MISSING_SPACE:
                for m in rx.finditer(clean):
                    ctx = context(b["norm"], m.start(), m.end())
                    off = ctx.find(b["norm"][max(0, m.start() - 2):m.end() + 2])
                    fixd = ctx[:off + 2 + len(m.group(1))] + " " + ctx[off + 2 + len(m.group(1)):] if off >= 0 else ""
                    self.add("PUNCT_MISSING_SPACE", b, ctx, fixd, conf, m.start(), why=f"no space after '{m.group(1)}'",
                             anchor=b["norm"][m.start():m.end()])
        for m in _REPEATED_PUNCT.finditer(masked):
            ctx = context(b["norm"], m.start(), m.end())
            self.add("PUNCT_REPEATED", b, ctx, ctx.replace(m.group(0), m.group(0)[0], 1), 90, m.start(),
                     why=f"'{m.group(0)}'", anchor=m.group(0))
        for m in _EXCL.finditer(masked):
            self.add("STYLE_EXCLAMATIONS", b, m.group(0), m.group(0)[0], 70, m.start())
        t = masked
        if len(t) < 3000 and not b["tag"].startswith("jsonld"):
            for o, c, name in (("(", ")", "bracket"), ("[", "]", "square bracket"), ("“", "”", "quotation mark")):
                if t.count(o) != t.count(c):
                    self.add("PUNCT_UNMATCHED", b, b["norm"][:120], "", 75, 0, why=f"{t.count(o)} opening and "
                             f"{t.count(c)} closing {name}s", sentence=b["norm"][:600], anchor=name)
            if t.count('"') % 2:
                self.add("PUNCT_UNMATCHED", b, b["norm"][:120], "", 75, 0, why="an odd number of \" marks",
                         sentence=b["norm"][:600], anchor='"')

    def style(self, b: Dict[str, Any]) -> None:
        text = b["norm"]
        letters = [c for c in text if c.isalpha()] if _ASCII_LOWER.search(text) is None else None
        if letters is not None and len(text.split()) >= 5 and len(letters) >= 25 and all(c.isupper() for c in letters if c.isascii()) \
                and b["section"] not in ("navigation", "header", "footer") and b.get("lang") == "en":
            self.add("STYLE_ALL_CAPS", b, text[:120], text[:1] + text[1:120].lower(), 65, 0, sentence=text[:600])
        if b["tag"] in ("h1", "h2", "h3", "h4", "h5", "h6") and text.endswith(".") and not text.endswith(".."):
            self.add("STYLE_HEADING_FULL_STOP", b, text[-40:], text[-40:-1], 62, len(text) - 1, sentence=text[:600])


class _Recorder(_Checker):
    """Runs the block checks and keeps what they found, to be added to a page's checker (_Checker.add) later: the
    same text block (a menu, a footer, a repeated notice) is checked once per check, not once per page."""

    def __init__(self, cfg: Dict[str, Any]):
        super().__init__(cfg)
        self.rec: List[Tuple[Any, ...]] = []

    def add(self, rule: str, block: Dict[str, Any], orig: str, sugg: str, conf: int, pos: int = 0, why: str = "",
            sentence: Optional[str] = None, sugg_sentence: Optional[str] = None, anchor: Optional[str] = None) -> None:
        self.rec.append((rule, orig, sugg, conf, pos, why, sentence, sugg_sentence, anchor))

    def variant(self, vi: int, lw: str) -> None:
        self.rec.append((None, vi, lw))


BLOCK_CACHE_MAX = 20_000          # blocks kept (text up to BLOCK_CACHE_TEXT characters); cleared when full
BLOCK_CACHE_TEXT = 2_000
_BLOCK_CACHE: Dict[Tuple[Any, ...], Tuple[Any, ...]] = {}
_CFG_SIG: Dict[int, Tuple[Dict[str, Any], int]] = {}


def _cfg_sig(cfg: Dict[str, Any]) -> int:
    """What the block checks depend on in the settings (not the bands: those are applied when a finding is added)."""
    got = _CFG_SIG.get(id(cfg))
    if got is not None and got[0] is cfg:
        return got[1]
    sig = hash((tuple(sorted(cfg["allow"])), cfg["dictionary"], cfg["locale"], bool(cfg["check_hidden"])))
    if len(_CFG_SIG) > 64:
        _CFG_SIG.clear()
    _CFG_SIG[id(cfg)] = (cfg, sig)                   # the entry holds cfg, so its id is not reused while it is here
    return sig


def _block_facts(b: Dict[str, Any], cfg: Dict[str, Any], checked: bool) -> Tuple[Any, ...]:
    """A block's language, words, sentences, fingerprint and the findings of its checks: they depend only on its
    text, tag and section (and the settings), so they are computed once for the same block on many pages."""
    norm = b["norm"]
    lang, lconf = detect_language(norm)
    words = _WORD.findall(norm)
    n = len(words) + len(_DEVA_WORD.findall(norm))
    sents = sentences(norm) if b["section"] not in ("metadata", "images", "structured data") else [norm]
    rec: Tuple[Any, ...] = ()
    if checked:
        r = _Recorder(cfg)
        blk = dict(b, lang=lang)
        if lang == "en" or lang == "mixed":
            masked = mask(norm)
            if lang == "en":
                r.spelling(blk, masked)
                r.grammar(blk, masked)
            r.punctuation(blk, masked, english=lang == "en")
            r.style(blk)
        elif lang in ("hi", "mr", "deva"):
            r.punctuation(blk, mask(norm), english=False)
        rec = tuple(r.rec)
    return lang, lconf, n, tuple(sents), fingerprint(norm), tuple(w.lower() for w in words), rec


def scan(parser: BlockParser, url: str, cfg: Dict[str, Any]) -> Dict[str, Any]:
    """The page's content record: blocks (text kept within TEXT_BUDGET), language, figures and findings."""
    ck = _Checker(cfg)
    budget = TEXT_BUDGET
    lang_words: Dict[str, int] = {}
    main_words: List[str] = []
    main_sentences: Dict[str, Tuple[int, Dict[str, Any]]] = {}
    totals = {"blocks": 0, "words": 0, "chars": 0, "sentences": 0, "paragraphs": 0, "hidden_blocks": 0}
    out_blocks: List[Dict[str, Any]] = []
    long_sentences = 0
    sent_lengths: List[int] = []
    truncated = False
    sig = _cfg_sig(cfg)
    for b in parser.blocks:
        b["norm"] = normalise(b["raw"])
        if not b["norm"]:
            continue
        checked = bool(b["visible"] or cfg["check_hidden"])
        ckey = (sig, b["norm"], b["tag"], b["section"], checked)
        facts = _BLOCK_CACHE.get(ckey) if len(b["norm"]) <= BLOCK_CACHE_TEXT else None
        if facts is None:
            facts = _block_facts(b, cfg, checked)
            if len(b["norm"]) <= BLOCK_CACHE_TEXT:
                if len(_BLOCK_CACHE) >= BLOCK_CACHE_MAX:
                    _BLOCK_CACHE.clear()
                _BLOCK_CACHE[ckey] = facts
        lang, lconf, n, sents, fp, lw, rec = facts
        b["lang"], b["lconf"] = lang, lconf
        totals["blocks"] += 1
        totals["words"] += n
        totals["chars"] += len(b["norm"])
        if not b["visible"]:
            totals["hidden_blocks"] += 1
        if b["tag"] == "p":
            totals["paragraphs"] += 1
        lang_words[lang] = lang_words.get(lang, 0) + n
        totals["sentences"] += len(sents)
        keep = {k: b[k] for k in ("seq", "tag", "id", "cls", "path", "section", "visible")}
        keep.update(lang=lang, lconf=lconf, chars=len(b["norm"]), words=n, h=fp)
        if budget > 0:
            raw = b["raw"].strip()
            keep["norm"] = b["norm"][:budget]
            keep["raw"] = raw if raw != b["norm"] and len(raw) <= budget - len(keep["norm"]) else None
            budget -= len(keep["norm"]) + len(keep["raw"] or "")
            if len(keep["norm"]) < len(b["norm"]):
                truncated = True
        else:
            truncated = True
        out_blocks.append(keep)
        if not checked:
            continue
        for r in rec:
            if r[0] is None:
                ck.variant(r[1], r[2])
            else:
                ck.add(r[0], b, *r[1:])
        if b["section"] == "main" and b["tag"] not in ("title",) and not b["tag"].startswith(("meta", "img@", "jsonld")):
            if lang == "en":
                main_words.extend(lw)
            for s in sents:
                sw = s.split()
                if lang == "en":
                    sent_lengths.append(len(sw))
                    if len(sw) > 40:
                        long_sentences += 1
                        if long_sentences <= 5:
                            ck.add("QUALITY_LONG_SENTENCE", b, " ".join(sw[:8]) + " ...", "", 70, b["norm"].find(s),
                                   why=f"{len(sw)} words in one sentence", sentence=s[:600])
                if len(sw) >= 6:
                    k = normalise(s).lower()
                    if k in main_sentences:
                        main_sentences[k] = (main_sentences[k][0] + 1, main_sentences[k][1])
                        if main_sentences[k][0] == 2:
                            ck.add("DUPLICATE_SENTENCE", b, s[:200], "", 90, b["norm"].find(s),
                                   why="this sentence is also earlier on the page", sentence=s[:600])
                    else:
                        main_sentences[k] = (1, b)
    # the page's language vs its declared lang
    measured = {k: v for k, v in lang_words.items() if k not in ("und",)}
    page_lang = max(measured, key=measured.get) if measured else "und"
    share = (measured.get(page_lang, 0) / max(1, sum(measured.values()))) if measured else 0.0
    declared = (parser.html_lang or "").split("-")[0].lower()
    tot = max(1, sum(measured.values()))
    by_script = {"latin": measured.get("en", 0), "deva": sum(measured.get(k, 0) for k in ("hi", "mr", "deva"))}
    mixed = (min(by_script.values()) >= 0.15 * tot) or measured.get("mixed", 0) >= 0.15 * tot
    conf = int(round(100 * share * (0.99 if page_lang in SUPPORTED else 0.6)))
    if declared in SUPPORTED and page_lang in SUPPORTED and page_lang != declared and sum(measured.values()) >= 30 \
            and not mixed:                           # a mixed page is not wrong; its other-language parts are told apart
        top = {"seq": 0, "tag": "html@lang", "path": "html", "section": "metadata", "norm": parser.html_lang, "lang": page_lang}
        ck.add("LANGUAGE_MISMATCH", top, parser.html_lang, page_lang, max(60, conf), 0,
               why=f"lang says {LANGS.get(declared, declared)}; {round(share * 100)} % of the text reads as "
                   f"{LANGS.get(page_lang, page_lang)}", sentence=f'<html lang="{parser.html_lang}">')
    if page_lang == "deva":
        top = {"seq": 0, "tag": "html@lang", "path": "html", "section": "metadata", "norm": "", "lang": "deva"}
        ck.add("LANGUAGE_UNCERTAIN", top, "Devanagari text", "", 60, 0, sentence="")
    # one word dominating the main text
    content = [w for w in main_words if w not in EN_STOP and len(w) > 2]
    top_term, top_share = None, 0.0
    if len(main_words) >= 200 and content:
        freq: Dict[str, int] = {}
        for w in content:
            freq[w] = freq.get(w, 0) + 1
        top_term = max(freq, key=freq.get)
        top_share = freq[top_term] / len(main_words)
        if top_share > 0.05 and freq[top_term] >= 10:
            blk = {"seq": 0, "tag": "main", "path": "main", "section": "main", "norm": "", "lang": "en"}
            ck.add("QUALITY_TERM_DOMINATES", blk, top_term, "", 65, 0,
                   why=f"'{top_term}' is {round(top_share * 100, 1)} % of the main text ({freq[top_term]} times)", sentence="")
    n_sent = len(sent_lengths)
    fl = flesch(main_words, n_sent) if main_words else None
    sim = simhash(main_words) if main_words else None
    return {"v": VERSION, "url": url, "lang": {"page": page_lang, "conf": conf, "declared": parser.html_lang,
                                               "words": lang_words, "mixed": bool(mixed)},
            "stats": dict(totals, main_words=len(main_words), avg_sentence=round(sum(sent_lengths) / n_sent, 1) if n_sent else None,
                          flesch=fl, long_sentences=long_sentences, top_term=top_term, top_share=round(top_share, 4)),
            "blocks": out_blocks, "truncated": truncated, "issues": ck.issues, "counts": ck.counts,
            "suppressed": ck.suppressed, "dropped": ck.dropped, "variants": {VARIANTS[i][0]: d for i, d in ck.variants.items()},
            "sim": None if sim is None else format(sim, "016x")}


def analyse(html: str, url: str, settings: Optional[Dict[str, Any]] = None, fed: Optional[BlockParser] = None,
            cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The page's content record. `fed`: a BlockParser that has already read the page (the shared tokenization);
    `cfg`: config(settings) made once for the whole check."""
    p = fed
    if p is None:
        p = BlockParser()
        p.feed(html)
        p.close()
    else:
        p.finish()
    return scan(p, url, cfg if cfg is not None else config(settings))


# ------------------------------------------------------------------------------------------------ storage
class ContentStore:
    """Each page's content record in the check's own content.db, written as the page is parsed (never held in
    memory for the whole check). WAL; one writer lock; a write that fails never stops the crawl."""

    NAME = "content.db"

    def __init__(self, run_dir: str):
        self.path = os.path.join(run_dir, self.NAME)
        self._lock = threading.Lock()
        self._c = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        self._c.execute("PRAGMA journal_mode=WAL")
        self._c.execute("PRAGMA synchronous=NORMAL")
        init(self._c)
        self.failed = 0

    def put(self, url: str, rec: Dict[str, Any]) -> None:
        try:
            # zlib-compressed JSON: about a sixth of the size (10,000 pages: 129 MB as text), 0.2 ms a page
            data = zlib.compress(json.dumps(rec, ensure_ascii=False).encode("utf-8"), 6)
            with self._lock:
                self._c.execute("INSERT OR REPLACE INTO content_pages (url, v, data) VALUES (?, ?, ?)", (url, VERSION, data))
                self._c.commit()
        except Exception:                            # noqa: BLE001  disk full or similar: the crawl goes on
            self.failed += 1

    def close(self) -> None:
        with self._lock:
            try:
                self._c.close()
            except sqlite3.Error:
                pass


def init(c: sqlite3.Connection) -> None:
    c.execute("CREATE TABLE IF NOT EXISTS content_pages (url TEXT PRIMARY KEY, v INTEGER NOT NULL, data TEXT NOT NULL)")
    c.commit()


def db_path(run_dir: str) -> str:
    return os.path.join(run_dir, ContentStore.NAME)


def read_pages(path: str) -> Iterable[Dict[str, Any]]:
    """Every page's record, in URL order (streamed)."""
    if not os.path.exists(path):
        return
    from qc6.sqlite_ro import ro_uri
    c = sqlite3.connect(ro_uri(path), uri=True, timeout=30)
    try:
        for (data,) in c.execute("SELECT data FROM content_pages ORDER BY url"):
            try:
                yield json.loads(zlib.decompress(data) if isinstance(data, bytes) else data)   # text: an older record
            except (ValueError, zlib.error):
                continue
    finally:
        c.close()
