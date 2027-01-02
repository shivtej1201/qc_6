"""SEO-1b: extraction of a page's SEO elements as evidence (qc6.seo_extract), stored per check in qc_seo_elements and
shown on the page's SEO cards. Extraction decides nothing: findings, fixes, verification and the score are the same
with it, without it, and when it fails."""
import asyncio
import hashlib
import json
import os
import random
import sqlite3

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import seo_extract as X  # noqa: E402
from qc6 import seo_status as S  # noqa: E402

URL = "https://www.example.com/shop/item"


def ex(html, url=URL):
    return X.extract(html, url)


def page(head="", body=""):
    return f"<!doctype html><html lang='en'><head>{head}</head><body>{body}</body></html>"


# ------------------------------------------------------------------ title / description
def test_missing_empty_and_present_title_are_different():
    assert ex(page())["title"] == {"present": False, "count": 0, "empty": False, "text": ""}
    assert ex(page("<title>  </title>"))["title"] == {"present": True, "count": 1, "empty": True, "text": ""}
    t = ex(page("<title> Red\n  shoes </title><title>Second</title>"))["title"]
    assert t == {"present": True, "count": 2, "empty": False, "text": "Red shoes"}          # first kept, both counted


def test_title_inside_svg_is_not_the_page_title():
    t = ex(page("", "<svg><title>icon</title></svg>"))["title"]
    assert not t["present"] and t["count"] == 0


def test_missing_empty_and_duplicate_description():
    assert ex(page())["description"]["present"] is False
    d = ex(page('<meta name="description" content="  ">'))["description"]
    assert d["present"] and d["empty"] and d["count"] == 1
    d = ex(page('<meta name="description" content="One"><meta name="Description" content="Two">'))["description"]
    assert d == {"present": True, "count": 2, "empty": False, "text": "One"}


# ------------------------------------------------------------------ robots
def test_meta_robots_keeps_name_directives_and_location():
    r = ex(page('<meta name="robots" content="NoIndex, follow, max-snippet:20, noindex"><meta name="googlebot" content="nofollow">',
                '<p>x</p><meta name="robots" content="noarchive">'))["robots_meta"]
    assert r == [{"name": "robots", "directives": ["noindex", "follow", "max-snippet:20"], "where": "head"},
                 {"name": "googlebot", "directives": ["nofollow"], "where": "head"},
                 {"name": "robots", "directives": ["noarchive"], "where": "body"}]


def test_x_robots_header_is_parsed_apart_from_meta():
    assert X.parse_x_robots("noindex, nofollow") == [{"bot": "all", "directives": ["noindex", "nofollow"]}]
    assert X.parse_x_robots("googlebot: noindex\nmax-snippet: 20") == [
        {"bot": "googlebot", "directives": ["noindex"]}, {"bot": "all", "directives": ["max-snippet:20"]}]
    assert X.parse_x_robots("custom-limit: 10") == [{"bot": "all", "directives": ["custom-limit:10"]}]   # a value, not a crawler
    assert X.parse_x_robots("") == [] and X.parse_x_robots(None) == []
    view = S.elements_view(URL, {"elements": None, "facts": {"x_robots_tag": "noindex"}})
    assert view["status"] == "not_extracted" and view["x_robots_header"] == [{"bot": "all", "directives": ["noindex"]}]


# ------------------------------------------------------------------ canonical
def test_every_canonical_is_kept_in_order_with_where_it_was_found():
    c = ex(page('<link rel="canonical" href="/a"><link rel="canonical" href="https://other.example/b">',
                '<p>x</p><link rel="Canonical" href="">'))["canonicals"]
    assert [x["href"] for x in c] == ["/a", "https://other.example/b", ""]
    assert c[0]["resolved"] == "https://www.example.com/a" and c[0]["host"] == "www.example.com" and c[0]["where"] == "head"
    assert c[1]["host"] == "other.example"
    assert c[2]["where"] == "body" and c[2]["resolved"] is None                              # empty href: shown, not dropped
    assert all(isinstance(x["line"], int) for x in c)


def test_mobile_alternate_is_not_a_canonical():
    e = ex(page('<link rel="canonical" href="https://www.example.com/p">'
                '<link rel="alternate" media="only screen and (max-width: 640px)" href="https://m.example.com/p">'))
    assert len(e["canonicals"]) == 1 and e["hreflang"] == []


def test_canonical_cap_is_flagged():
    e = ex(page("".join(f'<link rel="canonical" href="/c{i}">' for i in range(X.CAPS["canonicals"] + 3))))
    assert len(e["canonicals"]) == X.CAPS["canonicals"] and "canonicals" in e["truncated"]


# ------------------------------------------------------------------ headings
def test_headings_keep_order_level_empties_and_alt_text():
    h = ex(page("", "<h2>Intro</h2><h1>Main</h1><h4>  </h4><h3><img src=a.png alt='Logo text'></h3><h6>Deep</h6>"))["headings"]
    assert [(x["level"], x["text"], x["empty"], x["from_alt"], x["pos"]) for x in h] == [
        (2, "Intro", False, False, 1), (1, "Main", False, False, 2), (4, "", True, False, 3),
        (3, "Logo text", False, True, 4), (6, "Deep", False, False, 5)]
    counts = X.summary_counts({"headings": h})
    assert counts == {"h1": 1, "h2": 1, "h3": 1, "h4": 1, "h5": 0, "h6": 1, "empty": 1}


def test_heading_cap_and_unclosed_heading():
    e = ex(page("", "<h2>x</h2>" * (X.CAPS["headings"] + 1)))
    assert len(e["headings"]) == X.CAPS["headings"] and "headings" in e["truncated"]
    assert ex(page("", "<h1>never closed"))["headings"][0]["text"] == "never closed"


# ------------------------------------------------------------------ images
def test_missing_alt_is_not_decorative_alt():
    a = ex(page("", "<img src=a.png><img src=b.png alt=''><img src=c.png alt='IMG_1234'><img src=d.png alt='A red shoe'>"))["images_alt"]
    assert (a["images"], a["missing"], a["empty"], a["filename_like"]) == (4, 1, 1, 1)
    assert a["examples"] == [{"src": "a.png", "alt": None}, {"src": "c.png", "alt": "IMG_1234"}]


@pytest.mark.parametrize("alt, want", [("IMG_1234", True), ("hero-banner-2.jpg", True), ("dsc0042", True),
                                       ("product-photo-3", True), ("A red shoe", False), ("hero-banner", False), ("", False)])
def test_filename_like(alt, want):
    assert X.filename_like(alt) is want


# ------------------------------------------------------------------ hreflang
def test_hreflang_with_media_and_x_default():
    h = ex(page('<link rel="alternate" hreflang="de" href="/de/item"><link rel="alternate" hreflang="x-default" href="/">'
                '<link rel="alternate" hreflang="en" media="handheld" href="https://m.example.com/en">'))["hreflang"]
    assert [(x["lang"], x["resolved"], x["media"]) for x in h] == [
        ("de", "https://www.example.com/de/item", None), ("x-default", "https://www.example.com/", None),
        ("en", "https://m.example.com/en", "handheld")]


# ------------------------------------------------------------------ structured data
def test_jsonld_microdata_and_rdfa_are_reported_separately():
    ld = {"@context": "https://schema.org", "@graph": [{"@type": "Product", "@id": "#p", "name": "Shoe",
                                                         "offers": {"@type": "Offer", "price": "9"}},
                                                        {"@type": ["Organization", "Brand"], "name": "Co"}]}
    html = page(f'<script type="application/ld+json">{json.dumps(ld)}</script><script type="application/ld+json">{{bad</script>'
                '<meta property="og:title" content="x">',
                '<div itemscope itemtype="https://schema.org/Product"><span itemprop="name">S</span></div>'
                '<div vocab="https://schema.org/" typeof="Person"><span property="name">P</span></div>')
    s = ex(html)["structured"]
    assert [(n["types"], n["id"]) for n in s["jsonld"]] == [(["Product"], "#p"), (["Offer"], None), (["Organization", "Brand"], None)]
    assert s["jsonld"][0]["props"] == ["name", "offers"]
    assert (s["jsonld_blocks"], s["jsonld_invalid"]) == (2, 1)
    assert s["microdata"][0]["itemtype"] == "https://schema.org/Product" and s["microdata_props"] == ["name"]
    assert s["rdfa"][0]["typeof"] == "Person" and s["rdfa_props"] == ["name"]               # og: meta is not RDFa content


def test_jsonld_cap_is_flagged():
    ld = [{"@type": "Thing", "name": str(i)} for i in range(X.CAPS["jsonld"] + 2)]
    e = ex(page(f'<script type="application/ld+json">{json.dumps(ld)}</script>'))
    assert len(e["structured"]["jsonld"]) == X.CAPS["jsonld"] and "jsonld" in e["truncated"]


# ------------------------------------------------------------------ url / robustness
def test_url_parts():
    u = X.url_parts("https://www.example.com/a/b%20c/?q=1&q=&x=y#frag")
    assert (u["host"], u["segments"], u["depth"], u["trailing_slash"], u["fragment"], u["percent_encoded"]) == (
        "www.example.com", ["a", "b%20c"], 2, True, True, True)
    assert u["query"] == [{"name": "q", "value": "1"}, {"name": "q", "value": ""}, {"name": "x", "value": "y"}]
    assert X.url_parts("https://例え.jp/パス")["non_ascii"] is True


def test_oversize_html_is_flagged():
    e = ex(page("<title>t</title>") + " " * (X.LIMIT_BYTES + 10))
    assert "html" in e["truncated"] and e["title"]["text"] == "t"


def test_random_input_never_raises_and_is_json():
    rnd = random.Random(7)
    parts = ["<title>", "</title>", "<h1>", "</h2>", "<img alt", "<link rel=canonical href='", "<svg>", "</svg>", "<script type=application/ld+json>",
             "</script>", "{", "\"@type\":", "<meta name=robots content=", "itemscope", "&amp;", "<", ">", "'", '"', "\x00", "é"]
    for _ in range(300):
        html = "".join(rnd.choice(parts) for _ in range(rnd.randint(0, 60)))
        json.dumps(ex(html, rnd.choice([URL, "", "not a url", "http://[::1"])))


# ------------------------------------------------------------------ storage (the worker's step)
def _own_db(tmp_path, monkeypatch, run_id=1):
    from qc6.settings import settings
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    d = tmp_path / "runs" / str(run_id)
    d.mkdir(parents=True, exist_ok=True)
    return str(d / "coverage.db")


def test_store_writes_json_and_null_where_extraction_failed(tmp_path, monkeypatch):
    from qc6.workers import coverage
    db = _own_db(tmp_path, monkeypatch)
    el = ex(page("<title>A</title>"))
    coverage._store_seo_elements(1, db, "job", {URL: {"el": el}, URL + "/2": {"el_error": True}, URL + "/3": {"images": 1}})
    rows = dict(sqlite3.connect(db).execute("SELECT page_url, data FROM qc_seo_elements").fetchall())
    assert set(rows) == {URL, URL + "/2"} and json.loads(rows[URL]) == el and rows[URL + "/2"] is None
    assert S._read_local(db, URL)["elements"] == el
    assert S._read_local(db, URL + "/2")["elements"] == "failed"
    assert S._read_local(db, URL + "/3")["elements"] is None


def test_store_never_writes_into_another_database(tmp_path, monkeypatch):
    """The V5 importer passes its source database: it stays byte-for-byte the same."""
    from qc6.workers import coverage
    _own_db(tmp_path, monkeypatch)
    other = tmp_path / "v5" / "coverage.db"
    other.parent.mkdir()
    c = sqlite3.connect(other)
    c.execute("CREATE TABLE on_page_seo_pages (source_page_url TEXT)")
    c.commit()
    c.close()
    digest = hashlib.sha256(other.read_bytes()).hexdigest()
    coverage._store_seo_elements(1, str(other), "job", {URL: {"el": ex(page())}})
    assert hashlib.sha256(other.read_bytes()).hexdigest() == digest


def test_repeated_processing_keeps_one_row_per_page(tmp_path, monkeypatch):
    """The step runs again on a resumed check (and on any re-import): one row per page, the latest value wins."""
    from qc6.workers import coverage
    db = _own_db(tmp_path, monkeypatch)
    a, b = ex(page("<title>A</title>")), ex(page("<title>B</title>"))
    coverage._store_seo_elements(1, db, "job", {URL: {"el": a}, URL + "/2": {"el": a}})
    coverage._store_seo_elements(1, db, "job", {URL: {"el": b}, URL + "/2": {"el": a}})
    coverage._store_seo_elements(1, db, "job", {URL + "/2": {"el_error": True}})
    rows = sqlite3.connect(db).execute("SELECT page_url, data FROM qc_seo_elements ORDER BY page_url").fetchall()
    assert [(u, json.loads(d) if d else None) for u, d in rows] == [(URL, b), (URL + "/2", None)]


def test_elements_are_held_as_one_compact_string_and_stored_as_they_are(tmp_path, monkeypatch):
    """Issue #77: during the check a page's elements are one compact JSON string (not a dict), and qc_seo_elements
    gets that string unchanged: the same meaning as before, in fewer bytes."""
    from qc6.workers import coverage
    db = _own_db(tmp_path, monkeypatch)
    el = ex(page("<title>A – ü</title><meta name=description content='d'>", "<h1>H</h1>"))
    held = coverage._compact_el(el)
    assert isinstance(held, str) and json.loads(held) == el and len(held) < len(json.dumps(el))
    assert coverage._compact_el(None) is None
    coverage._store_seo_elements(1, db, "job", {URL: {"el": held}, URL + "/2": {"el_error": True}})
    rows = dict(sqlite3.connect(db).execute("SELECT page_url, data FROM qc_seo_elements").fetchall())
    assert rows[URL] == held and rows[URL + "/2"] is None
    assert S._read_local(db, URL)["elements"] == el


def test_elements_view_reads_strings_and_dicts_from_older_checkpoints():
    """The relationship step reads the elements through a view that decodes one page at a time. A page record
    restored from a checkpoint written before issue #77 holds a dict, and reads the same."""
    from qc6.workers import coverage
    a, b = ex(page("<title>A</title>")), ex(page("<title>B</title>"), URL + "/b")
    scans = {URL: {"el": coverage._compact_el(a)}, URL + "/b": {"el": b}, URL + "/f": {"el_error": True},
             URL + "/i": {"images": 1}, URL + "/n": None}
    v = coverage._Elements(scans)
    assert v.get(URL) == a and v[URL + "/b"] == b and v.get(URL + "/f") is None and v.get("x", 1) == 1
    assert URL in v and URL + "/b" in v and URL + "/f" not in v and URL + "/i" not in v and URL + "/n" not in v
    assert 5 not in v and sorted(v) == [URL, URL + "/b"] and len(v) == 2 and bool(v)
    with pytest.raises(KeyError):
        v[URL + "/f"]
    assert not coverage._Elements({}) and not coverage._Elements(None)
    assert coverage.el_of(coverage._compact_el(a)) == a and coverage.el_of(b) is b and coverage.el_of(None) is None


def test_relationship_results_are_the_same_through_the_view():
    """seo_relations.analyse gives the same result from the compact records as from dicts (all its relation kinds:
    canonical target, hreflang return, mobile pair, shared canonical)."""
    from qc6 import seo_relations as R
    from qc6.linkgraph import text_simhash
    from qc6.workers import coverage
    h = "https://www.example.com"
    shoe = "Leather running shoe with a cushioned sole and a breathable upper for long road runs. " * 4
    loan = "A personal loan with a fixed rate, paid back in monthly amounts over one to five years. " * 4
    pages = {
        f"{h}/shoe": ("Leather running shoe", shoe, f"{h}/loan", f'<link rel="alternate" hreflang="de" href="{h}/de/shoe">'),
        f"{h}/loan": ("Personal loan", loan, None, ""),
        f"{h}/de/shoe": ("Laufschuh", shoe, f"{h}/de/shoe", ""),
        f"{h}/shoe?c=red": ("Leather running shoe – red", shoe, f"{h}/shoe", ""),
        f"{h}/a": ("A", loan, f"{h}/loan", ""), f"{h}/b": ("B", loan, f"{h}/loan", ""),
        "https://m.example.com/shoe": ("Shoe", shoe, f"{h}/shoe", ""),
    }
    rows, els, fps, tpl = [], {}, {}, {}
    for u, (title, text, can, extra) in pages.items():
        can_tag = f'<link rel="canonical" href="{can}">' if can else ""
        doc = f"<html><head><title>{title}</title>{can_tag}{extra}</head><body><h1>{title}</h1><p>{text}</p></body></html>"
        rows.append({"url": u, "final_url": u, "http_status": 200, "canonical_url": can or "", "noindex": False})
        els[u] = X.extract(doc, u)
        fps[u] = text_simhash(f"<html><body><p>{text}</p></body></html>")
        tpl[u] = 1
    want = R.analyse(rows, els, fps, tpl)
    got = R.analyse(rows, coverage._Elements({u: {"el": coverage._compact_el(e)} for u, e in els.items()}), fps, tpl)
    assert want["problems"] and want["relations"]          # the fixture does produce both
    assert json.dumps(got, sort_keys=True, default=str) == json.dumps(want, sort_keys=True, default=str)


def test_shared_og_image_tells_products_apart_from_the_compact_record():
    """OG_IMAGE_SHARED: ten variant addresses of one product (one JSON-LD sku) sharing its picture are one product,
    not ten, when the elements are held as the compact string (and as an older checkpoint's dict)."""
    from qc6 import seo_checks
    from qc6.workers import coverage
    img = "https://www.example.com/img/shoe.jpg"
    el = ex(page('<script type="application/ld+json">{"@type":"Product","sku":"S-1","name":"Shoe"}</script>'))
    urls = [f"{URL}?colour={i}" for i in range(seo_checks.OG_SHARED_MIN)]
    pages = [{"url": u, "http_status": 200} for u in urls]
    products, ogs = {u: {"name": "Shoe"} for u in urls}, {u: img for u in urls}
    for held in (coverage._compact_el(el), el):
        rows = coverage._og_rows(pages, products, ogs, {u: {"el": held, "og": img} for u in urls})
        assert {r["product_key"] for r in rows} == {"id:S-1"}
        assert seo_checks.og_shared(rows) == []
    # without the key, each address would count as its own product and all ten would be flagged
    bare = coverage._og_rows(pages, products, ogs, {u: {"og": img} for u in urls})
    assert len(seo_checks.og_shared(bare)) == len(urls)


def test_extraction_failure_is_not_a_scan_error():
    """el_error never marks the page's checks incomplete (that would hold its fixes)."""
    import inspect
    from qc6.workers import coverage
    src = inspect.getsource(coverage)
    i = src.index('pchk["el_error"] = True')
    assert "scan_errors" not in src[i - 300:i + 40]


def test_elements_view_states():
    assert S.elements_view(URL, {"elements": None, "facts": {}})["status"] == "not_extracted"
    assert S.elements_view(URL, {"elements": "failed", "facts": {}})["status"] == "failed"
    v = S.elements_view(URL, {"elements": ex(page("", "<h1>a</h1><h2></h2>")), "facts": {}})
    assert v["status"] == "extracted" and v["headings"]["h1"] == 1 and v["headings"]["empty"] == 1
    assert v["url"]["path"] == "/shop/item"


# ================================================================== real checks (PostgreSQL)
def _go(pg_pool, fn):
    async def main():
        pool = await pg_pool()
        try:
            return await fn(pool)
        finally:
            await pool.close()
    return asyncio.run(main())


def _db(rid):
    from qc6.settings import settings
    return os.path.join(settings.data_dir, "runs", str(rid), "coverage.db")


def _elements(rid):
    c = sqlite3.connect(_db(rid))
    try:
        return dict(c.execute("SELECT page_url, data FROM qc_seo_elements").fetchall())
    finally:
        c.close()


async def _outcome(pool, rid):
    """What a check concluded: its findings (rule, page, subject) and its score, keyed by path so two sites compare."""
    rows = await pool.fetch("""SELECT f.rule, fd.page_url, fd.subject FROM findings fd JOIN fixes f ON f.id = fd.fix_id
                               WHERE fd.run_id = $1""", rid)
    score = await pool.fetch("SELECT formula, score, dimensions::text AS d FROM score_snapshots WHERE run_id = $1 ORDER BY formula", rid)
    return sorted((r["rule"], r["page_url"], r["subject"]) for r in rows), [tuple(r) for r in score]


async def _check(pool, srv, name, opts):
    from qc6 import services
    from qc6.workers.runner import execute_run
    ws = await services.create_workspace(pool, f"{name} Co", f"x@{name.lower()}.test", "Ed")
    sid = await services.create_site(pool, ws["workspace_id"], name, srv.base, {"rate_rps": 50})
    rid = await services.start_run(pool, sid, "coverage", opts)
    await execute_run(pool, rid)
    assert await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid) == "completed"
    return rid


def test_real_check_extracts_every_html_page_and_failure_changes_nothing(migrated, pg_pool, tmp_path, monkeypatch):
    from fixture_site import FixtureSite
    from qc6.settings import settings
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    srv = FixtureSite()
    try:
        urls = srv.urls(per_template=3)

        async def body(pool):
            ok = await _check(pool, srv, "Extract", {"urls": urls, "images": False})
            html_pages = {r["url"] for r in await pool.fetch(
                "SELECT url FROM pages WHERE run_id = $1 AND http_status = 200", ok)}
            view = await S.page_status(pool, ok, sorted(html_pages)[0], _db(ok))
            normal = await _outcome(pool, ok)
            monkeypatch.setattr(X, "extract", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
            bad = await _check(pool, srv, "Broken", {"urls": urls, "images": False})
            bad_view = await S.page_status(pool, bad, sorted(html_pages)[0], _db(bad))
            return ok, html_pages, view, normal, bad, bad_view, await _outcome(pool, bad)
        ok, html_pages, view, normal, bad, bad_view, broken = _go(pg_pool, body)
    finally:
        srv.close()
    rows = _elements(ok)
    assert html_pages and html_pages <= set(rows) and all(rows[u] for u in html_pages)
    # issue #77: the page record the parse step saved holds the compact string, exactly what qc_seo_elements got
    c = sqlite3.connect(os.path.join(os.path.dirname(_db(ok)), "page_analysis.db"))
    saved = {u: json.loads(d)["page_checks"].get("el") for u, d in c.execute("SELECT url, data FROM page_analysis")}
    c.close()
    assert html_pages <= set(saved) and all(isinstance(saved[u], str) and saved[u] == rows[u] for u in html_pages)
    assert view["elements"]["status"] == "extracted" and view["elements"]["data"]["v"] == X.VERSION
    assert {"run_id", "url", "recorded", "totals", "categories", "check"} <= set(view)          # SEO-1a shape kept
    assert set(view["check"]) == {"spot", "whole", "images", "checker_errors"}
    assert all({"key", "state", "rules"} <= set(c) for c in view["categories"])
    assert set(_elements(bad).values()) == {None}                        # every page marked failed, none missing
    assert bad_view["elements"]["status"] == "failed"
    assert bad_view["check"].get("checker_errors") in (None, [])         # not a checker error, nothing held
    assert normal == broken and normal[0]                                # same findings and score
    for u in html_pages:                                                 # nothing held: not "checks incomplete"
        assert (S._read_local(_db(bad), u)["record"] or {}).get("outcome") is None, u
        assert S._read_local(_db(bad), u)["record"] is not None


def test_check_made_before_extraction_reads_not_extracted(migrated, pg_pool, tmp_path, monkeypatch):
    from fixture_site import FixtureSite
    from qc6.settings import settings
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    srv = FixtureSite()
    try:
        async def body(pool):
            rid = await _check(pool, srv, "Old", {"urls": srv.urls(per_template=1), "images": False})
            c = sqlite3.connect(_db(rid))
            c.execute("DROP TABLE qc_seo_elements")                       # as in a check from before SEO-1b
            c.commit()
            c.close()
            url = await pool.fetchval("SELECT url FROM pages WHERE run_id = $1 AND http_status = 200 ORDER BY url LIMIT 1", rid)
            return await S.page_status(pool, rid, url, _db(rid))
        v = _go(pg_pool, body)
    finally:
        srv.close()
    assert v["elements"]["status"] == "not_extracted" and v["elements"]["data"] is None
    assert v["categories"]                                                # the cards are shown as before


def test_paused_and_resumed_check_extracts_the_same(migrated, pg_pool, tmp_path, monkeypatch):
    from fixture_site import FixtureSite
    from qc6 import services
    from qc6.settings import settings
    from qc6.workers.runner import execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    srv = FixtureSite()
    try:
        async def body(pool):
            ws = await services.create_workspace(pool, "Pause Co", "p@pause.test", "Pat")
            sid = await services.create_site(pool, ws["workspace_id"], "Pause", srv.base, {"rate_rps": 6})
            urls = srv.urls(per_template=10)
            plain = await services.start_run(pool, sid, "coverage", {"urls": urls, "images": False})
            await execute_run(pool, plain)
            rid = await services.start_run(pool, sid, "coverage", {"urls": urls, "images": False})
            task = asyncio.create_task(execute_run(pool, rid))
            for _ in range(150):
                await asyncio.sleep(0.2)
                prog = await pool.fetchval("SELECT progress FROM runs WHERE id = $1", rid) or {}
                if 3 <= int(prog.get("pages_done", 0)) < 25:
                    break
            await pool.execute("UPDATE runs SET status = 'pausing' WHERE id = $1", rid)
            await asyncio.wait_for(task, 60)
            paused = await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid)
            await pool.execute("UPDATE runs SET status = 'queued' WHERE id = $1", rid)
            await execute_run(pool, rid)
            return plain, rid, paused, await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid)
        plain, rid, paused, done = _go(pg_pool, body)
    finally:
        srv.close()
    assert paused == "paused" and done == "completed"
    a, b = _elements(plain), _elements(rid)
    assert a and a == b


CHILD = r"""
import asyncio, sys
sys.path[:0] = [{root!r}, {root!r} + "/engine", {root!r} + "/tests"]
from qc6.db.pool import _init
from qc6.workers.runner import execute_run
import asyncpg

async def main():
    pool = await asyncpg.create_pool(sys.argv[1], min_size=1, max_size=4, init=_init)
    await execute_run(pool, int(sys.argv[2]))
asyncio.run(main())
"""


def test_killed_worker_resumes_with_identical_elements(migrated, pg_pool, tmp_path, monkeypatch):
    """Interrupted, not paused: the worker is SIGKILLed mid-crawl (no cleanup), the check is queued again as
    recover_stale does, and its qc_seo_elements equal an uninterrupted check's: no page missing, none twice."""
    import subprocess
    import sys
    import time
    from fixture_site import FixtureSite
    from qc6 import services
    from qc6.settings import settings
    from qc6.workers.runner import execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    srv = FixtureSite()
    try:
        urls = srv.urls(per_template=20)

        async def setup(pool):
            out = []
            for name in ("Whole", "Killed"):
                ws = await services.create_workspace(pool, f"{name} Co", f"k@{name.lower()}.test", name)
                sid = await services.create_site(pool, ws["workspace_id"], name, srv.base, {"rate_rps": 6})
                out.append(await services.start_run(pool, sid, "coverage", {"urls": urls, "images": False}))
            return out
        whole, killed = _go(pg_pool, setup)
        env = {**os.environ, "QC6_DATA_DIR": str(tmp_path), "QC6_DATABASE_URL": migrated}
        p = subprocess.Popen([sys.executable, "-c", CHILD.format(root=root), migrated, str(killed)], cwd=root, env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        db = _db(killed)
        t0 = time.time()
        while time.time() - t0 < 90 and p.poll() is None:
            try:
                c = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1)
                done = c.execute("SELECT COUNT(*) FROM on_page_source_pages WHERE crawl_state = 'COMPLETED'").fetchone()[0]
                pend = c.execute("SELECT COUNT(*) FROM on_page_source_pages WHERE crawl_state = 'PENDING'").fetchone()[0]
                c.close()
                if done >= 12 and pend > 0:
                    break
            except sqlite3.Error:
                pass
            time.sleep(0.05)
        assert p.poll() is None, "the crawl finished before it could be killed"
        p.kill()                # SIGKILL on POSIX, TerminateProcess on Windows: no cleanup (P7.2)
        p.wait()
        c = sqlite3.connect(db)
        assert not c.execute("SELECT 1 FROM sqlite_master WHERE name = 'qc_seo_elements'").fetchone()   # nothing half-written
        c.close()

        async def finish(pool):
            await pool.execute("UPDATE runs SET status = 'queued', worker_id = NULL WHERE id = $1", killed)
            await execute_run(pool, killed)
            await execute_run(pool, whole)
            return {r["id"]: r["status"] for r in await pool.fetch("SELECT id, status FROM runs WHERE id = ANY($1)", [whole, killed])}
        st = _go(pg_pool, finish)
    finally:
        srv.close()
    assert st == {whole: "completed", killed: "completed"}
    a, b = _elements(whole), _elements(killed)
    assert len(a) >= 60 and a == b and all(b.values())
    c = sqlite3.connect(_db(killed))
    assert c.execute("SELECT COUNT(*), COUNT(DISTINCT page_url) FROM qc_seo_elements").fetchone() == (len(b), len(b))
    c.close()
