"""Image (dimensions, responsive), pagination and robots.txt checks, and the score weights."""
from qc6 import page_checks as pc
from qc6 import robots_check as rc
from qc6.domain import rules as R


IMGS = """<html><head><base href="https://s.test/"></head><body>
<img src="/a.jpg" width="800" height="600">
<img src="/b.jpg">
<img src="/c.jpg" width="1200" height="800" srcset="/c-480.jpg 480w, /c.jpg 1200w">
<picture><source srcset="/d.webp" type="image/webp"><img src="/d.jpg" width="900" height="500"></picture>
<img src="/icon.svg"><img src="/px.gif" width="1" height="1"><img src="data:image/png;base64,xx">
<img src="/e.jpg" style="aspect-ratio: 4/3; width: 100%">
<img src="/f.jpg" width="40" height="40">
<script>var x = '<img src="/inscript.jpg">';</script>
</body></html>"""


def test_image_scan_and_findings():
    r = pc.scan(IMGS, "https://s.test/p/1")
    assert r["imgs"] == 5                                    # a, b, c, d, e (icons, pixels, data:, svg, scripts out)
    assert r["no_dims"] == ["https://s.test/b.jpg"]          # e is sized by CSS aspect-ratio
    assert [u for u, _ in r["not_responsive"]] == ["https://s.test/a.jpg", "https://s.test/b.jpg", "https://s.test/e.jpg"]
    sizes = {"https://s.test/b.jpg": 250_000, "https://s.test/e.jpg": 20_000}
    f = {rule: fields for rule, _, fields in pc.image_findings("https://s.test/p/1", r, sizes.get)}
    assert set(f) == {"IMAGE_DIMENSIONS_MISSING", "IMAGE_NOT_RESPONSIVE"}
    # a.jpg: declared 800 px, size unknown -> large; b.jpg: 244 KB -> large; e.jpg: no width, 20 KB -> fine
    assert f["IMAGE_NOT_RESPONSIVE"]["examples"] == ["https://s.test/a.jpg", "https://s.test/b.jpg"]
    assert pc.image_findings("u", pc.scan('<img src="/x.jpg" width="10" height="10">', "https://s.test/"), {}.get) == []


def _page(u, prev="", nxt="", can="", noindex=False):
    links = "".join(f'<link rel="{k}" href="{v}">' for k, v in (("prev", prev), ("next", nxt), ("canonical", can)) if v)
    meta = '<meta name="robots" content="noindex,follow">' if noindex else ""
    return pc.scan(f"<html><head>{links}{meta}</head><body></body></html>", u)


def test_pagination_series():
    base = "https://s.test/phones"
    scans = {
        base: _page(base, nxt=base + "?page=2", can=base),
        base + "?page=2": _page(base + "?page=2", prev=base, nxt=base + "?page=3", can=base),         # canonical -> page 1
        base + "?page=3": _page(base + "?page=3", prev=base + "?page=1", nxt=base + "?page=3",       # prev wrong, next = self
                                can=base + "?page=3", noindex=True),
        "https://s.test/laptops/page/2/": _page("https://s.test/laptops/page/2/", can="https://s.test/laptops/"),
        "https://s.test/tv?page=2": _page("https://s.test/tv?page=2", can="https://s.test/tv?page=2"),  # fine
    }
    assert pc.page_number(base + "?page=3") == 3 and pc.page_number("https://s.test/laptops/page/2/") == 2
    assert pc.first_page(base + "?page=3&sort=new") == base + "?sort=new"
    got = {(u, rule) for u, rule, _, _ in pc.pagination_findings(scans, {u: 200 for u in scans})}
    assert got == {
        (base + "?page=2", "PAGINATION_CANONICAL_TO_FIRST"),
        ("https://s.test/laptops/page/2/", "PAGINATION_CANONICAL_TO_FIRST"),
        (base + "?page=3", "PAGINATION_NOINDEX"),
        (base + "?page=3", "PAGINATION_REL_INVALID"),                # next = itself (its prev ?page=1 isn't crawled: no claim)
        (base + "?page=2", "PAGINATION_REL_NOT_RECIPROCAL"),         # page 2 next = 3, but 3's prev is ?page=1
    }
    # non-2xx pages say nothing
    assert pc.pagination_findings(scans, {u: 404 for u in scans}) == []


ROBOTS = """# test
Disallow: /early
User-agent: *
Disallow: /assets/js/
Allow: /assets/js/public/
Crawl-delay: soon
Noindx: /x
Sitemap: /sitemap.xml
just some text
"""


def _raw(text, status=200, **kw):
    return {"url": "https://s.test/robots.txt", "status": status, "text": text, "bytes": len(text.encode()), "error": "", **kw}


def test_robots_lint():
    out = {rule: (subject, fields) for rule, subject, fields in
           rc.lint(_raw(ROBOTS), ["https://s.test/assets/js/app.js", "https://s.test/assets/js/public/ok.js",
                                  "https://s.test/assets/css/site.css"])}
    assert set(out) == {"ROBOTS_TXT_SYNTAX", "ROBOTS_TXT_SITEMAP", "ROBOTS_TXT_BLOCKS_ASSETS"}
    lines = out["ROBOTS_TXT_SYNTAX"][1]["lines"]
    assert any("before any User-agent" in x for x in lines) and any("Crawl-delay" in x for x in lines)
    assert any("Noindx" in x for x in lines) and any("no ':'" in x for x in lines)
    assert out["ROBOTS_TXT_SITEMAP"][0] == "/sitemap.xml"
    assert out["ROBOTS_TXT_BLOCKS_ASSETS"][1]["examples"] == ["https://s.test/assets/js/app.js"]


def test_robots_site_block_size_and_status():
    blocked = {r for r, _, _ in rc.lint(_raw("User-agent: *\nDisallow: /\nSitemap: https://s.test/sm.xml\n"))}
    assert blocked == {"ROBOTS_TXT_BLOCKS_SITE"}
    ok = rc.lint(_raw("User-agent: *\nDisallow: /cart\nSitemap: https://s.test/sm.xml\n"))
    assert ok == []
    assert {r for r, _, _ in rc.lint(_raw("User-agent: *\nDisallow:\n", bytes=600 * 1024))} == {"ROBOTS_TXT_TOO_BIG", "ROBOTS_TXT_SITEMAP"}
    assert rc.lint(_raw("", status=404)) == []                         # no robots.txt: everything allowed
    assert [r for r, _, _ in rc.lint(_raw("", status=503))] == ["ROBOTS_TXT_UNAVAILABLE"]
    assert [r for r, _, _ in rc.lint({"url": "https://s.test/robots.txt", "status": None, "error": "ConnectTimeout"})] \
        == ["ROBOTS_TXT_UNAVAILABLE"]


def test_new_rules_have_clean_copy():
    for code in ("IMAGE_DIMENSIONS_MISSING", "IMAGE_NOT_RESPONSIVE", "PAGINATION_CANONICAL_TO_FIRST", "PAGINATION_NOINDEX",
                 "PAGINATION_REL_NOT_RECIPROCAL", "PAGINATION_REL_INVALID", "ROBOTS_TXT_UNAVAILABLE", "ROBOTS_TXT_SYNTAX",
                 "ROBOTS_TXT_TOO_BIG", "ROBOTS_TXT_BLOCKS_SITE", "ROBOTS_TXT_BLOCKS_ASSETS", "ROBOTS_TXT_SITEMAP",
                 "SCHEMA_RECOMMENDED_MISSING"):
        assert code in R.RULES
    assert R.lint_copy() == []
