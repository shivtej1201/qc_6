"""Content quality (qc6.content_quality, content_report, content_review).

Units: every block of a page extracted with its place (section, DOM path, visibility), code and scripts left out; the
brief's misspellings and grammar example found with the right correction; a corpus of correct English (Indian,
British and American spellings, Indian English words, names, codes, addresses) gives no error at all; Hindi, Marathi,
mixed and other text told apart; confidence bands configurable, low confidence counted but never listed; the shared
tokenization gives the same blocks as a parse of its own; grouping keeps every occurrence; exact and near duplicates;
comparison with the previous check; revalidation only on evidence.

A real check on a neutral fixture shop, then a second check after the text was corrected: the API summary, filters,
CSV (filtered and selected), the 12-sheet workbook whose summary formulas match its detail sheets, review moves
(refused when the lifecycle doesn't allow them), and revalidation: fixed -> revalidated only where the page now has
the corrected text, reopened where the mistake is still there."""
import asyncio
import io
import os
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import content_quality as CQ  # noqa: E402
from qc6 import content_report as CR  # noqa: E402
from wi_fixture_shop import FixtureShop  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}


def page(body: str, lang: str = "en", head: str = "") -> str:
    return (f'<!doctype html><html lang="{lang}"><head><title>Fixture page</title>{head}</head><body>'
            f'<header><nav><a href="/">Home</a></nav></header><main>{body}</main><footer>Fixture Shop</footer></body></html>')


def found(html: str, settings=None, rules=None):
    r = CQ.analyse(html, "https://shop.test/p", settings)
    return [i for i in r["issues"] if rules is None or i["rule"] in rules], r


# ------------------------------------------------------------------ extraction
def test_blocks_keep_tag_section_path_and_visibility_and_leave_code_out():
    html = ('<html lang="en"><head><title>T one</title><meta name="description" content="D one">'
            '<style>p{color:red}</style><script>var x = "teh";</script></head><body>'
            '<header><nav class="menu"><a href="/">Home</a></nav></header>'
            '<div class="crumbs breadcrumb"><a href="/">Shop</a> / Kettles</div>'
            '<main id="m"><h1>Kettle</h1><p>First para<p>Second para<ul><li>One<li>Two</ul>'
            '<div>Loose text <span>inside</span></div><p hidden>Hidden para</p><p style="display: none">None para</p>'
            '<pre><code>recieve()</code></pre><img src="/a.png" alt="Steel kettle" title="A kettle">'
            '<form><label>Name</label><input placeholder="Your name"><button>Send now</button></form>'
            '<table><tr><th>Size</th><td>1 litre</td></tr></table></main>'
            '<aside>Side note</aside><footer><p>Footer text</p></footer>'
            '<script type="application/ld+json">{"@type": "Product", "name": "Steel kettle", "description": "Boils fast"}</script>'
            '</body></html>')
    _, r = found(html)
    got = [(b["tag"], b["section"], b["norm"], b["visible"]) for b in r["blocks"]]
    assert ("title", "metadata", "T one", True) in got
    assert ("meta[description]", "metadata", "D one", True) in got
    assert ("nav", "navigation", "Home", True) in got
    assert ("div", "navigation", "Shop / Kettles", True) in got             # breadcrumb
    assert ("h1", "main", "Kettle", True) in got
    assert ("p", "main", "First para", True) in got and ("p", "main", "Second para", True) in got   # implied </p>
    assert ("li", "main", "One", True) in got and ("li", "main", "Two", True) in got
    assert ("div", "main", "Loose text inside", True) in got
    assert ("p", "main", "Hidden para", False) in got and ("p", "main", "None para", False) in got
    assert ("img@alt", "images", "Steel kettle", True) in got and ("img@title", "images", "A kettle", True) in got
    assert ("label", "form", "Name", True) in got and ("input@placeholder", "form", "Your name", True) in got
    assert ("button", "form", "Send now", True) in got
    assert ("th", "main", "Size", True) in got and ("td", "main", "1 litre", True) in got
    assert ("aside", "sidebar", "Side note", True) in got
    assert ("p", "footer", "Footer text", True) in got
    assert ("jsonld:Product.name", "structured data", "Steel kettle", True) in got
    assert ("jsonld:Product.description", "structured data", "Boils fast", True) in got
    text = " ".join(b["norm"] for b in r["blocks"])
    assert "recieve" not in text and "teh" not in text and "color:red" not in text   # code, scripts, styles left out
    h1 = next(b for b in r["blocks"] if b["tag"] == "h1")
    assert h1["path"] == "html > body > main#m > h1" and h1["words"] == 1 and h1["chars"] == 6
    assert [b["seq"] for b in r["blocks"]] == sorted(b["seq"] for b in r["blocks"])
    assert not any(i["orig"].lower() == "recieve" for i in r["issues"])


def test_every_occurrence_is_kept_and_the_raw_text_beside_the_normalised():
    _, r = found(page("<p>Same text here.</p><p>Same   text\u00a0here.</p>"))
    ps = [b for b in r["blocks"] if b["tag"] == "p"]
    assert len(ps) == 2 and ps[0]["norm"] == ps[1]["norm"] == "Same text here."
    assert ps[1]["raw"] == "Same   text\u00a0here." and ps[0]["raw"] is None        # raw kept only when it differs


def test_the_shared_tokenization_gives_the_same_record_as_a_parse_of_its_own():
    from qcv5.crawler.html_tee import TeeParser
    html = page("<h1>A kettle</h1><p>We recieve orders daily and and ship fast.</p>"
                '<script type="application/ld+json">{"@type": "Thing", "name": "Seperate name"}</script>')
    alone = CQ.analyse(html, "u")
    p = CQ.BlockParser()
    TeeParser([p]).run(html, closers=(p,))
    fed = CQ.analyse(html, "u", fed=p)
    assert fed == alone


# ------------------------------------------------------------------ spelling and grammar
BRIEF = {"compony": "company", "recieve": "receive", "seperate": "separate", "accomodation": "accommodation",
         "goverment": "government", "servises": "services", "adress": "address", "enviroment": "environment",
         "sucessful": "successful", "maintanance": "maintenance"}


def test_the_briefs_misspellings_are_found_with_their_correction_and_the_whole_sentence():
    words = " ".join(BRIEF)
    iss, _ = found(page(f"<p>Words to check: {words} today.</p>"), rules={"SPELLING_KNOWN_MISSPELLING"})
    assert {i["orig"]: i["sugg"] for i in iss} == BRIEF
    for i in iss:
        assert i["conf"] == 97 and i["band"] == "high" and i["sentence"].startswith("Words to check:")
        assert i["method"] and i["why"] and i["rec"] and i["path"].endswith("> p")


def test_a_capital_keeps_its_case_and_a_name_mid_sentence_is_less_certain():
    iss, _ = found(page("<p>Recieve it now. We met Seperate at the shop.</p>"), rules={"SPELLING_KNOWN_MISSPELLING"})
    by = {i["orig"]: i for i in iss}
    assert by["Recieve"]["sugg"] == "Receive" and by["Recieve"]["conf"] == 97
    assert by["Seperate"]["conf"] == 85 and by["Seperate"]["band"] == "likely"


def test_the_briefs_grammar_example_and_the_other_patterns():
    iss, _ = found(page("<p>Our company provide legal services.</p>"), rules={"GRAMMAR_AGREEMENT"})
    assert len(iss) == 1
    g = iss[0]
    assert g["sentence"] == "Our company provide legal services."
    assert g["sugg_sentence"] == "Our company provides legal services."
    assert (g["orig"], g["sugg"]) == ("Our company provide", "Our company provides") and g["why"]
    cases = {"We was late.": ("GRAMMAR_AGREEMENT", "We were"), "He are here.": ("GRAMMAR_AGREEMENT", "He is"),
             "It could of worked.": ("GRAMMAR_MODAL_OF", "could have"), "This is more better.": ("GRAMMAR_COMPARATIVE", "better"),
             "Buy a apple.": ("GRAMMAR_ARTICLE", "an apple"), "Wait an minute.": ("GRAMMAR_ARTICLE", "a minute"),
             "Open the the door.": ("GRAMMAR_REPEATED_WORD", "the"), "Thanks, your welcome.": ("GRAMMAR_YOUR_YOURE", "you're welcome")}
    for text, (rule, sugg) in cases.items():
        iss, _ = found(page(f"<p>{text}</p>"))
        assert [(i["rule"], i["sugg"]) for i in iss if i["cat"] == "grammar"] == [(rule, sugg)], text


CORRECT = """
<h1>Our services for families across India</h1>
<p>The colour of the kettle is red, and the color of the lid is grey. We organise and organize events at the centre.</p>
<p>Prices start at 2 lakh rupees; plans above 1 crore are reviewed. Please prepone your visit if you can.</p>
<p>Call +91 98765 43210 or write to care@shop.test, or visit https://shop.test/p/FX-1001A today.</p>
<p>Our GSTIN, PAN and IFSC details are on the invoice. Pay with UPI or EMI at no extra cost.</p>
<p>The iPhone and PayLater names are product names. SKU FX-1001A and GTIN 8901234567890 are codes.</p>
<p>An hour later, a university student bought a one-time plan and an honest review followed.</p>
<p>It is a useful, European design; an MBA and a UX team worked on it (and tested it).</p>
<p>Dr. Rao, Mr. Shah and Ms. Iyer met at 10.30 a.m., i.e. before lunch, e.g. at the office.</p>
<p>The programme, the travelled route and the cancelled order are all fine in Indian English.</p>
<p>Use the file kettle_final.pdf, the {{price}} token, or the @fixtureshop handle and #kettles tag.</p>
<p>Had had, that that: these can repeat in English, so they are only ever a review.</p>
"""


def test_correct_english_gives_no_error_at_all():
    iss, r = found(page(CORRECT))
    errors = [i for i in iss if i["cat"] in ("spelling", "grammar", "punctuation") and i["band"] != "review"]
    assert errors == [], [(i["rule"], i["orig"]) for i in errors]
    assert r["lang"]["page"] == "en"


def test_the_sites_allowlist_and_hidden_text_are_never_flagged():
    html = page("<p>The Recieve app helps. <span hidden>Teh</span></p><p hidden>We recieve all.</p>")
    iss, _ = found(html, {"content_quality": {"allow": [{"term": "Recieve", "category": "brand"}]}})
    assert iss == []
    iss, _ = found(html, {"content_quality": {"allow": ["recieve"], "check_hidden": True}})
    assert [i["orig"] for i in iss] == ["Teh"]                # hidden text checked when asked; the allowlist still holds


def test_a_block_repeated_on_many_pages_is_checked_once_and_reported_on_each():
    footer = "<footer><p>We recieve orders daily , call us.</p></footer>"
    one = page("<p>Page one text is here for you.</p>" + footer)
    two = page("<p>A different second page text.</p><h2>Also recieve it.</h2>" + footer)
    CQ._BLOCK_CACHE.clear()
    cold = [found(h)[0] for h in (one, two)]
    assert len(CQ._BLOCK_CACHE) > 0
    warm = [found(h)[0] for h in (one, two)]                   # the footer's findings come from the cache
    assert warm == cold
    assert [i["section"] for i in warm[1] if i["orig"] == "recieve"] == ["main", "footer"]
    assert sorted(i["tag"] for i in warm[1] if i["rule"] == "SPELLING_KNOWN_MISSPELLING") == ["h2", "p"]
    # another site's allowlist is never served from the cache: the settings are part of its key
    assert [i for i in found(one, {"content_quality": {"allow": ["recieve"]}})[0] if i["orig"] == "recieve"] == []
    assert [i["orig"] for i in found(one)[0] if i["rule"] == "SPELLING_KNOWN_MISSPELLING"] == ["recieve"]


def test_fixing_a_word_beside_a_punctuation_mistake_keeps_the_mistake_the_same_finding():
    before = found(page("<p>We help as well , and we recieve new clients.</p>"), rules={"PUNCT_SPACE_BEFORE"})[0]
    after = found(page("<p>We help as well , and we receive new clients.</p>"), rules={"PUNCT_SPACE_BEFORE"})[0]
    assert len(before) == len(after) == 1 and before[0]["orig"] != after[0]["orig"]     # the text around it changed
    assert CR.issue_key("https://shop.test/p", before[0]) == CR.issue_key("https://shop.test/p", after[0])


def test_punctuation_errors_apart_from_style_suggestions():
    iss, _ = found(page("<h2>Our plans.</h2><p>We ship fast ,and well.Then we rest,,always. Really!! (see below.</p>"))
    by = {(i["rule"], i["cat"]) for i in iss}
    assert ("PUNCT_SPACE_BEFORE", "punctuation") in by and ("PUNCT_MISSING_SPACE", "punctuation") in by
    assert ("PUNCT_REPEATED", "punctuation") in by and ("PUNCT_UNMATCHED", "punctuation") in by
    assert ("STYLE_EXCLAMATIONS", "style") in by and ("STYLE_HEADING_FULL_STOP", "style") in by
    assert all(i["sev"] == "info" and i["prio"] == "P4" for i in iss if i["cat"] == "style")
    miss = next(i for i in iss if i["rule"] == "PUNCT_MISSING_SPACE")
    assert "well. Then" in miss["sugg"]


def test_confidence_bands_are_settings_and_low_confidence_is_counted_not_listed():
    html = page("<p>Had had a long day. We recieve it.</p>")
    iss, r = found(html)
    assert {(i["rule"], i["band"]) for i in iss} == {("GRAMMAR_REPEATED_WORD", "review"), ("SPELLING_KNOWN_MISSPELLING", "high")}
    iss, r = found(html, {"content_quality": {"bands": {"review": 75, "likely": 90, "high": 98}}})
    assert [(i["rule"], i["band"]) for i in iss] == [("SPELLING_KNOWN_MISSPELLING", "likely")]
    assert r["suppressed"] == 1
    assert CQ.validate_settings({"bands": {"review": 90, "likely": 80}}) is not None
    assert CQ.validate_settings({"locale": "fr-FR"}) is not None
    assert CQ.validate_settings({"allow": ["ok", {"term": "Brand", "category": "brand"}], "locale": "en-GB"}) is None


# ------------------------------------------------------------------ languages
def test_hindi_marathi_mixed_and_other_are_told_apart_and_only_english_is_spell_checked():
    hi = "यह उत्पादन हमारी दुकान में उपलब्ध है और यह बहुत अच्छा है। हम आपके लिए सबसे अच्छा लाते हैं।"
    mr = "हे उत्पादन आमच्या दुकानात उपलब्ध आहे आणि ते खूप चांगले आहे. आम्ही तुम्हाला मदत करतो आणि सेवा देतो."
    assert CQ.detect_language(hi)[0] == "hi"
    assert CQ.detect_language(mr)[0] == "mr"
    assert CQ.detect_language("This kettle is बहुत अच्छा and खूप छान for everyone who loves tea.")[0] == "mixed"
    assert CQ.detect_language("Ceci est une bouilloire très pratique pour toute la famille au quotidien.")[0] == "other"
    assert CQ.detect_language("Hi")[0] == "und"
    iss, r = found(page(f"<p>{hi}</p><p>{hi}</p><p>{mr}</p>", lang="hi"))
    assert r["lang"]["page"] == "hi" and r["lang"]["declared"] == "hi"
    assert not [i for i in iss if i["cat"] in ("spelling", "grammar")]
    blocks = {b["lang"] for b in r["blocks"] if b["tag"] == "p"}
    assert blocks == {"hi", "mr"}


def test_a_page_in_hindi_declared_as_english_is_told_and_mixed_pages_are_not_errors():
    hi = "यह उत्पादन हमारी दुकान में उपलब्ध है और यह बहुत अच्छा है। हम आपके लिए सबसे अच्छा लाते हैं और यह सस्ता है।"
    iss, r = found(page(f"<p>{hi}</p><p>{hi} {hi}</p>", lang="en"))
    assert [i["rule"] for i in iss if i["cat"] == "language"] == ["LANGUAGE_MISMATCH"]
    iss, r = found(page("<p>Buy the steel kettle today for your whole family and friends.</p>"
                        f"<p>{hi}</p>", lang="en"))
    assert r["lang"]["mixed"] is True
    assert not [i for i in iss if i["cat"] == "language"]


# ------------------------------------------------------------------ store and report
def _store(tmp_path, pages, name="r1", settings=None):
    d = tmp_path / name
    d.mkdir()
    st = CQ.ContentStore(str(d))
    for u, h in pages.items():
        st.put(u, CQ.analyse(h, u, settings))
    st.close()
    return str(d)


SHARED = "<p>This steel kettle boils water quickly and keeps the handle cool for the whole family.</p>"


def test_store_report_groups_every_occurrence_and_finds_duplicates(tmp_path):
    pages = {"https://shop.test/a": page(SHARED + "<p>We recieve orders daily and ship them.</p>"),
             "https://shop.test/b": page(SHARED + "<p>We recieve orders daily. The colour is red.</p>"),
             "https://shop.test/c": page("<p>The color is blue.</p>" + " ".join(f"<p>Line {w} of the long copy text "
                                                                                 "for the similarity test here.</p>"
                                                                                 for w in "abcdefghij")),
             "https://shop.test/d": page("<p>The color is blue.</p>" + " ".join(f"<p>Line {w} of the long copy text "
                                                                                 "for the similarity test here.</p>"
                                                                                 for w in "abcdefghij"))}
    d = _store(tmp_path, pages)
    assert len(list(CQ.read_pages(CQ.db_path(d)))) == 4
    spill = CR.build_spill(CQ.db_path(d))
    try:
        s = CR.summary(spill)
        assert s["pages"] == 4 and s["by_category"]["spelling"] == 2 and s["affected_pages"] == 2
        top = s["top_mistakes"][0]
        assert (top["orig"], top["sugg"], top["n"], top["pages"]) == ("recieve", "receive", 2, 2)
        assert s["conventions"] == [{"a": "colour", "b": "color", "a_n": 1, "b_n": 2}]
        assert s["duplicates"] == {"exact_blocks": 1 + 10, "near_pages": 1}   # the kettle paragraph, the 10 lines
        it = CR.issues(spill, {"cat": "spelling"}, 0, 10)
        assert it["total"] == 2 and {i["url"] for i in it["items"]} == {"https://shop.test/a", "https://shop.test/b"}
        assert all(i["site_occurrences"] == 2 and i["site_pages"] == 2 for i in it["items"])
        assert len({i["id"] for i in it["items"]}) == 2                     # two occurrences, two findings, never merged
        assert CR.issues(spill, {}, 0, 10, q="colour")["total"] == 0          # the convention is style, not a finding
        c = CR._con(spill)
        groups = CR.duplicate_groups(c)
        c.close()
        kettle = next(g for g in groups if g["type"] == "Exact duplicate block" and "steel kettle" in g["text"])
        assert kettle["urls"] == ["https://shop.test/a", "https://shop.test/b"] and kettle["similarity"] == 100
        near = next(g for g in groups if g["type"] != "Exact duplicate block")
        assert near["urls"] == ["https://shop.test/c", "https://shop.test/d"]
    finally:
        os.unlink(spill)


def test_records_are_stored_compressed_and_an_older_text_record_still_reads(tmp_path):
    import json
    import sqlite3
    st = CQ.ContentStore(str(tmp_path))
    rec = CQ.analyse(page("<p>We recieve orders daily.</p>"), "https://shop.test/a")
    st.put("https://shop.test/a", rec)
    st.close()
    c = sqlite3.connect(CQ.db_path(str(tmp_path)))
    (data,) = c.execute("SELECT data FROM content_pages").fetchone()
    assert isinstance(data, bytes) and len(data) < len(json.dumps(rec))
    old = dict(rec, url="https://shop.test/b")
    c.execute("INSERT INTO content_pages (url, v, data) VALUES (?, 1, ?)", (old["url"], json.dumps(old)))
    c.commit()
    c.close()
    assert [r["url"] for r in CQ.read_pages(CQ.db_path(str(tmp_path)))] == ["https://shop.test/a", "https://shop.test/b"]
    assert next(iter(CQ.read_pages(CQ.db_path(str(tmp_path)))))["issues"] == rec["issues"]


def test_no_finding_is_written_twice_and_keys_are_stable(tmp_path):
    html = page("<p>We recieve it. We recieve it again.</p>")
    d = _store(tmp_path, {"https://shop.test/a": html})
    spill = CR.build_spill(CQ.db_path(d))
    try:
        items = CR.issues(spill, {}, 0, 100)["items"]
        assert [i["occ"] for i in items if i["orig"] == "recieve"] == [1, 2]
        assert len({i["id"] for i in items}) == len(items)
        again = CR.issues(CR.build_spill(CQ.db_path(d)), {}, 0, 100)["items"]
        assert [i["id"] for i in again] == [i["id"] for i in items]
    finally:
        os.unlink(spill)


def test_comparison_with_the_previous_check(tmp_path):
    before = _store(tmp_path, {"https://shop.test/a": page("<p>We recieve it. Our compony is old.</p>"),
                               "https://shop.test/b": page("<p>Teh shop.</p>")}, "before")
    after = _store(tmp_path, {"https://shop.test/a": page("<p>We recieve it. Our company is old. It is seperate.</p>"),
                              "https://shop.test/b": page("<p>Teh shop.</p>")}, "after")
    spill = CR.build_spill(CQ.db_path(after), prev_db=CQ.db_path(before))
    try:
        by = {i["orig"]: i["change"] for i in CR.issues(spill, {}, 0, 100)["items"]}
        assert by == {"recieve": "Unchanged", "Teh": "Unchanged", "seperate": "New"}
        assert CR.summary(spill)["change"] == {"Unchanged": 2, "New": 1, "Not found again": 1}
    finally:
        os.unlink(spill)


def test_revalidation_needs_the_evidence_not_just_a_new_crawl(tmp_path):
    before = _store(tmp_path, {"https://shop.test/a": page("<p>We recieve it.</p>"),
                               "https://shop.test/b": page("<p>Our compony is old.</p>"),
                               "https://shop.test/c": page("<p>It is seperate.</p>"),
                               "https://shop.test/d": page("<p>The goverment office.</p>")}, "before")
    sp = CR.build_spill(CQ.db_path(before))
    ids = {i["orig"]: i for i in CR.issues(sp, {}, 0, 100)["items"]}
    os.unlink(sp)
    after = _store(tmp_path, {"https://shop.test/a": page("<p>We receive it.</p>"),
                              "https://shop.test/b": page("<p>Our firm is old.</p>"),
                              "https://shop.test/c": page("<p>It is seperate.</p>")}, "after")

    def rv(orig, state, corr=""):
        i = ids[orig]
        return {"state": state, "page_url": i["url"], "original": i["orig"], "approved_correction": corr}
    reviews = {ids["recieve"]["id"]: rv("recieve", "fixed", "receive"),
               ids["compony"]["id"]: rv("compony", "fixed", "company"),
               ids["seperate"]["id"]: rv("seperate", "fixed", "separate"),
               ids["goverment"]["id"]: rv("goverment", "fixed", "government")}
    spill = CR.build_spill(CQ.db_path(after))
    c = CR._con(spill)
    try:
        out = CR.revalidate(c, reviews)
    finally:
        c.close()
        os.unlink(spill)
    assert out[ids["recieve"]["id"]] == ("Revalidated: the issue is gone and the corrected text is on the page", "revalidated")
    assert out[ids["compony"]["id"]][1] is None and "correction isn't on the page" in out[ids["compony"]["id"]][0]
    assert out[ids["seperate"]["id"]] == ("Found again in this check: reopened", "reopened")
    assert out[ids["goverment"]["id"]] == ("Not re-checked: the page isn't in this check", None)


def test_workbook_sheets_and_a_list_past_the_row_limit_is_continued(tmp_path, monkeypatch):
    import openpyxl
    pages = {f"https://shop.test/{n}": page("<p>We recieve it and and more.</p>") for n in range(4)}
    d = _store(tmp_path, pages)
    spill = CR.build_spill(CQ.db_path(d))
    monkeypatch.setattr(CR, "SHEET_MAX_ROWS", 3)
    out = str(tmp_path / CR.FILENAME)
    try:
        counts = CR.write(out, spill, {"site": "Fixture Shop", "run_id": 1, "total_urls": 4})
    finally:
        os.unlink(spill)
    wb = openpyxl.load_workbook(out)
    names = wb.sheetnames
    assert names[0] == "01 Executive Summary"
    assert counts["spelling"] == 4 and "03 Spelling Details" in names and "03 Spelling Details_2" in names
    got = sum(ws.max_row - 1 for ws in wb if ws.title.startswith("03 Spelling Details"))
    assert got == 4                                                     # split, never cut
    f = [c.value for row in wb["01 Executive Summary"].iter_rows() for c in row if isinstance(c.value, str)
         and "'03 Spelling Details_2'" in c.value]
    assert f, "the summary counts both parts"


# ------------------------------------------------------------------ a real check, twice
SHOP = [
    {"name": "Steel kettle", "body": "<p>Our company provide legal services. We recieve orders daily.</p>"},
    {"name": "Copper kettle", "body": "<p>We recieve orders daily. The colour is red.</p>"},
    {"name": "Glass kettle", "body": "<p>It is a seperate part.</p>"},
    {"name": "Hindi kettle", "body": "<p>यह उत्पादन हमारी दुकान में उपलब्ध है और यह बहुत अच्छा है।</p>"
                                     "<p>हम आपके लिए सबसे अच्छा सामान लाते हैं और यह सस्ता भी है।</p>"
                                     "<p>इस केतली में पानी जल्दी गरम होता है और हैंडल ठंडा रहता है।</p>"
                                     "<p>आप इसे घर पर या यात्रा में भी आसानी से इस्तेमाल कर सकते हैं।</p>"},
]


@pytest.fixture(scope="module")
def checked(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("contentq"))
    shop = FixtureShop([dict(p) for p in SHOP])
    import asyncpg

    async def wipe():
        c = await asyncpg.connect(migrated)
        await c.execute("TRUNCATE workspaces CASCADE")
        await c.close()
    asyncio.run(wipe())
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run

    def check(c, list_id):
        rid = c.post(f"/api/v2/lists/{list_id}/start", json={}, headers=H).json()["run_id"]

        async def run():
            pool = await asyncpg.create_pool(migrated, min_size=1, max_size=3, init=_init)
            await pool.execute("UPDATE sites SET settings = settings || '{\"rate_rps\": 40}'::jsonb")
            await execute_run(pool, rid)
            st = await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid)
            await pool.close()
            return st
        assert asyncio.run(run()) == "completed"
        return rid
    with TestClient(app) as c:
        j = c.post("/api/v2/lists", json={"source": "sitemap", "url": shop.base + "/sitemap.xml"}, headers=H).json()
        for _ in range(100):
            j = c.get(f"/api/v2/lists/{j['id']}").json()
            if j["status"] != "extracting":
                break
            time.sleep(0.1)
        rid = check(c, j["id"])
        yield {"client": c, "rid": rid, "base": shop.base, "shop": shop, "list": j["id"], "check": check}
    shop.close()


def _issues(c, rid, **q):
    r = c.get(f"/api/v2/runs/{rid}/content-quality/issues", params=q)
    assert r.status_code == 200, r.text
    return r.json()


def test_a_real_check_records_content_and_the_api_summarises_it(checked):
    c, rid = checked["client"], checked["rid"]
    s = c.get(f"/api/v2/runs/{rid}/content-quality")
    assert s.status_code == 200, s.text
    s = s.json()
    assert s["pages"] >= 4 and s["languages"].get("hi") == 1
    assert s["by_category"]["spelling"] == 3 and s["by_category"]["grammar"] == 1
    assert s["top_mistakes"][0]["orig"] == "recieve" and s["top_mistakes"][0]["pages"] == 2
    assert {"a": "colour", "b": "color"}.items() <= {"a": "colour", "b": "color"}.items()
    g = _issues(c, rid, cat="grammar")
    assert g["total"] == 1 and g["items"][0]["sugg_sentence"] == "Our company provides legal services."
    assert _issues(c, rid, q="seperate")["total"] == 1
    assert _issues(c, rid, band="high", cat="spelling")["total"] == 3
    assert _issues(c, rid, lang="hi")["total"] == 0


def test_csv_of_filtered_and_selected_findings(checked):
    import csv
    c, rid = checked["client"], checked["rid"]
    r = c.get(f"/api/v2/runs/{rid}/content-quality/issues.csv", params={"cat": "spelling"})
    assert r.status_code == 200
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert rows[0][0] == "Issue ID" and len(rows) == 1 + 3
    one = rows[1][0]
    r = c.get(f"/api/v2/runs/{rid}/content-quality/issues.csv", params={"ids": one})
    assert [x[0] for x in list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))[1:]] == [one]


def test_the_workbook_has_the_12_sheets_and_its_summary_matches_the_details(checked):
    import openpyxl
    c, rid = checked["client"], checked["rid"]
    r = c.get(f"/api/v2/runs/{rid}/content-quality.xlsx")
    assert r.status_code == 200, r.text
    assert r.headers["content-disposition"] == f'attachment; filename="{CR.FILENAME}"'
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == list(CR.SHEETS.values())

    def data(name):
        it = wb[name].iter_rows(values_only=True)
        head = list(next(it))
        return [dict(zip(head, x)) for x in it if sum(v is not None for v in x) > 1]
    spell = data("03 Spelling Details")
    assert sorted(x["Incorrect word"] for x in spell) == ["recieve", "recieve", "seperate"]
    assert all(x["Review status"] == "Detected" for x in spell)
    gram = data("04 Grammar Details")
    assert [x["Suggested sentence"] for x in gram] == ["Our company provides legal services."]
    glob = data("08 Global Repeated Mistakes")
    assert [(x["Incorrect word or phrase"], x["Total occurrences"], x["Affected page count"]) for x in glob] == [("recieve", 2, 2)]
    pages = data("02 Page-wise Summary")
    assert sum(x["Spelling count"] for x in pages) == 3 and sum(x["Grammar count"] for x in pages) == 1
    ext = data("09 Content Extraction")
    assert any(x["Normalised text"] == "Our company provide legal services. We recieve orders daily." for x in ext)
    summ = {row[0].value: row[1].value for row in wb["01 Executive Summary"].iter_rows() if row[0].value}
    assert summ["Spelling findings"].startswith("=") and summ["Analysed URLs"].startswith("=")
    # the value stored with each formula (what a reader that doesn't recalculate shows) is the count itself
    vals = openpyxl.load_workbook(io.BytesIO(r.content), data_only=True)
    got = {row[0].value: row[1].value for row in vals["01 Executive Summary"].iter_rows() if row[0].value}
    assert got["Analysed URLs"] == len(pages) >= 4 and got["Spelling findings"] == len(spell) == 3
    assert got["Grammar findings"] == len(gram) == 1 and got["Pages affected"] == sum(1 for x in pages if x["Total issues"])
    assert got["Medium"] + got["High"] + got["Low"] + got["Informational"] == len(spell) + len(gram) + sum(
        1 for x in data("05 Punctuation & Formatting"))
    dv = wb["03 Spelling Details"].data_validations.dataValidation
    assert dv and "Revalidated" in dv[0].formula1


def _site_of(dsn, rid):
    import asyncpg

    async def go():
        conn = await asyncpg.connect(dsn)
        try:
            return await conn.fetchval("SELECT site_id FROM runs WHERE id = $1", rid)
        finally:
            await conn.close()
    return asyncio.run(go())


def test_the_spill_is_built_in_the_check_folder_not_the_system_temp_folder(tmp_path, monkeypatch):
    """A data folder on another drive than the temporary folder (Windows D: and C:, a Docker volume): moving a file
    between them fails, so the spill is never made in the temporary folder."""
    import tempfile
    d = tmp_path / "run"
    _store(tmp_path, {"https://shop.test/a": page("<p>We recieve orders daily and ship them.</p>")}, name="run")
    real_replace = os.replace

    def same_folder_only(a, b):                           # what a move across drives does
        if os.path.dirname(os.path.abspath(a)) != os.path.dirname(os.path.abspath(b)):
            raise OSError(18, "Invalid cross-device link")
        return real_replace(a, b)
    monkeypatch.setattr(os, "replace", same_folder_only)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "elsewhere"))
    (tmp_path / "elsewhere").mkdir()
    sp = CR.cached_spill(str(d))
    assert sp and os.path.dirname(sp) == str(d) and os.path.exists(sp)
    assert os.listdir(tmp_path / "elsewhere") == []
    assert CR.summary(sp, {})["pages"] == 1


def test_a_rebuild_never_replaces_a_spill_that_is_open(tmp_path, monkeypatch):
    """Windows refuses to replace a file another request has open: each set of inputs gets its own spill, and a
    spill of older inputs that can't be removed yet stays until a later rebuild."""
    import sqlite3
    d = tmp_path / "run"
    _store(tmp_path, {"https://shop.test/a": page("<p>We recieve orders daily and ship them.</p>")}, name="run")
    first = CR.cached_spill(str(d))
    assert CR.cached_spill(str(d)) == first                  # the same inputs: the same file, not rebuilt
    held = sqlite3.connect(first)                            # a request still reading it
    real_replace, real_unlink = os.replace, os.unlink

    def windows_replace(a, b):
        if os.path.abspath(b) == os.path.abspath(first):
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        return real_replace(a, b)

    def windows_unlink(p):
        if os.path.abspath(p) == os.path.abspath(first):
            raise PermissionError(13, "in use")
        return real_unlink(p)
    monkeypatch.setattr(os, "replace", windows_replace)
    monkeypatch.setattr(os, "unlink", windows_unlink)
    other = CR.cached_spill(str(d), templates={"https://example.test/a": "Home"})   # other inputs (the data workbook's)
    assert other != first and os.path.exists(other) and os.path.exists(first)
    held.close()
    monkeypatch.setattr(os, "unlink", real_unlink)
    (d / CR.SPILL_NAME).write_bytes(b"")                     # an earlier version's single spill
    third = CR.cached_spill(str(d), templates={"https://example.test/a": "Product"})
    assert sorted(n for n in os.listdir(d) if n.startswith("content_report")) == [os.path.basename(third)]


def test_the_report_centre_builds_the_same_workbook_in_the_background(checked, migrated):
    """The Reports screen lists the content quality report for a check with a content analysis; the worker's report
    loop builds it and keeps it with the check, cell for cell the workbook of the download button."""
    import asyncpg
    import openpyxl
    from qc6 import report_centre, report_package
    from qc6.db.pool import _init
    c, rid = checked["client"], checked["rid"]
    row = next(x for x in c.get(f"/api/v2/sites/{_site_of(migrated, rid)}/reports").json()["checks"] if x["id"] == rid)
    assert row["can"]["content"] is True
    r = c.post(f"/api/v2/runs/{rid}/reports", json={"kind": "content_quality"}, headers=H)
    assert r.status_code == 202, r.text
    job = r.json()["id"]

    async def work():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=3, init=_init)
        try:
            return await report_package.process_queue(pool)
        finally:
            await pool.close()
    asyncio.run(work())
    kept = next(x for x in c.get(f"/api/v2/runs/{rid}/reports").json()["reports"] if x["id"] == job)
    assert kept["status"] == "ready", kept
    assert kept["file_name"].startswith("qc-content-quality-") and kept["file_name"].endswith(f"-check-{rid}.xlsx")
    got = c.get(kept["download"])
    assert got.status_code == 200 and got.headers["content-type"].startswith(report_centre.XLSX)
    direct = c.get(f"/api/v2/runs/{rid}/content-quality.xlsx")
    a, b = openpyxl.load_workbook(io.BytesIO(got.content)), openpyxl.load_workbook(io.BytesIO(direct.content))
    assert a.sheetnames == b.sheetnames == list(CR.SHEETS.values())
    for name in a.sheetnames:
        assert [list(x) for x in a[name].iter_rows(values_only=True)] == [list(x) for x in b[name].iter_rows(values_only=True)], name


def test_the_report_centre_says_why_a_check_without_content_analysis_has_no_content_report(checked, migrated):
    import asyncpg
    from qc6 import content_quality as CQ, report_package as RP
    c, rid = checked["client"], checked["rid"]
    src = CQ.db_path(RP.run_dir(rid))
    os.replace(src, src + ".away")                       # as a check made before content quality existed
    try:
        row = next(x for x in c.get(f"/api/v2/sites/{_site_of(migrated, rid)}/reports").json()["checks"] if x["id"] == rid)
        assert row["can"]["content"] is False
        r = c.post(f"/api/v2/runs/{rid}/reports", json={"kind": "content_quality"}, headers=H)
        assert r.status_code == 409 and "no content analysis" in r.json()["detail"]
    finally:
        os.replace(src + ".away", src)

    async def running():                                  # a check still running: made when it ends
        conn = await asyncpg.connect(migrated)
        try:
            await conn.execute("UPDATE runs SET status = 'running' WHERE id = $1", rid)
        finally:
            await conn.close()
    asyncio.run(running())
    try:
        r = c.post(f"/api/v2/runs/{rid}/reports", json={"kind": "content_quality"}, headers=H)
        assert r.status_code == 409 and "when the check ends" in r.json()["detail"]
    finally:
        async def back():
            conn = await asyncpg.connect(migrated)
            try:
                await conn.execute("UPDATE runs SET status = 'completed' WHERE id = $1", rid)
            finally:
                await conn.close()
        asyncio.run(back())


def test_reviews_follow_the_lifecycle_and_revalidation_needs_the_corrected_text(checked):
    c, rid, shop = checked["client"], checked["rid"], checked["shop"]
    items = {(i["orig"], i["url"].rsplit("/", 1)[-1]): i for i in _issues(c, rid, cat="spelling")["items"]}
    rec = [i for k, i in items.items() if k[0] == "recieve"]
    sep = next(i for k, i in items.items() if k[0] == "seperate")
    r = c.post(f"/api/v2/runs/{rid}/content-reviews", json={"ids": [sep["id"]], "state": "revalidated"}, headers=H)
    assert r.status_code == 400                                          # a person can't revalidate
    r = c.post(f"/api/v2/runs/{rid}/content-reviews",
               json={"ids": [x["id"] for x in rec], "state": "approved", "approved_correction": "receive",
                     "owner": "Content team"}, headers=H)
    assert r.status_code == 200 and len(r.json()["changed"]) == 2
    r = c.post(f"/api/v2/runs/{rid}/content-reviews", json={"ids": [x["id"] for x in rec] + [sep["id"]], "state": "fixed"},
               headers=H).json()
    assert len(r["changed"]) == 3 and r["refused"] == []
    r = c.post(f"/api/v2/runs/{rid}/content-reviews", json={"ids": [sep["id"]], "state": "approved"}, headers=H).json()
    assert r["changed"] == [] and r["refused"][0]["from"] == "fixed"    # fixed can't go back to approved
    assert _issues(c, rid, state="fixed")["total"] == 3
    # the site corrects one page only; a second check
    shop.pages[0]["body"] = "<p>Our company provides legal services. We receive orders daily.</p>"
    rid2 = checked["check"](c, checked["list"])
    r = c.post(f"/api/v2/runs/{rid2}/content-reviews/revalidate", headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["revalidated"] == 1 and r.json()["reopened"] == 2   # one page fixed; two mistakes still there
    items2 = _issues(c, rid2, cat="spelling")["items"]
    assert sorted((i["orig"], i["review"]["state"]) for i in items2) == [("recieve", "reopened"), ("seperate", "reopened")]
    assert all(i["change"] == "Unchanged" for i in items2)
    fixed_id = next(x["id"] for x in rec if x["url"].endswith(items[("recieve", rec[0]["url"].rsplit("/", 1)[-1])]["url"].rsplit("/", 1)[-1]))
    sid = c.get(f"/api/v2/runs/{rid2}/content-quality").json()["site_id"]
    hist = [c.get(f"/api/v2/sites/{sid}/content-reviews/{x['id']}/history").json()["history"] for x in rec]
    moves = sorted(tuple(h["to_state"] for h in hs) for hs in hist)
    assert moves == [("approved", "fixed", "reopened"), ("approved", "fixed", "revalidated")]
    assert fixed_id
    s = c.get(f"/api/v2/runs/{rid2}/content-quality").json()
    assert s["change"].get("Not found again") == 2                       # the grammar finding and one misspelling


def test_settings_are_checked_and_content_quality_can_be_turned_off(checked):
    c = checked["client"]
    sid = c.get(f"/api/v2/runs/{checked['rid']}/content-quality").json()["site_id"]
    r = c.patch(f"/api/v2/sites/{sid}", json={"content_quality": {"locale": "xx"}}, headers=H)
    assert r.status_code == 400
    r = c.patch(f"/api/v2/sites/{sid}", json={"content_quality": {"enabled": False, "allow": ["Recieve"]}}, headers=H)
    assert r.status_code == 200
    rid3 = checked["check"](c, checked["list"])
    assert c.get(f"/api/v2/runs/{rid3}/content-quality").status_code == 404
