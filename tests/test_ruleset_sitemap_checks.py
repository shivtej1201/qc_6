"""The ruleset backlog's sitemap extension checks (qc6.ruleset_sitemap_checks): image, video and news entries and
hreflang alternates in the sitemap files a whole-site check read (DISC-015, DISC-016, DISC-017, MEDIA-009, INTL-015),
and image sitemaps on sites with many images (IMG-015). The sitemap reader checks each entry (qcv5
sitemap_extractor.ext_entry); the sitemaps.org format findings (SITEMAP_FORMAT_INVALID) are unchanged.

New rules: never scored. Judged like the sitemap file rules: only by a whole-site check that read the sitemap."""
import os

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import ruleset_sitemap_checks as X  # noqa: E402
from qc6 import seo_status as S  # noqa: E402
from qc6.domain import rule_checkers as RC  # noqa: E402
from qc6.domain.rules import RULES  # noqa: E402
from qc6.domain.score_scope import scored  # noqa: E402
from qc6.ruleset_refs import REFS  # noqa: E402
from qc6.workers.analysis import CROSS_PAGE_RULES  # noqa: E402
from qcv5.crawler import sitemap_extractor as SE  # noqa: E402
from test_sitemap_audit import SITEMAP_NS, _index  # noqa: E402

NS = (f'xmlns="{SITEMAP_NS}" xmlns:image="{SE.NS_IMAGE}" xmlns:video="{SE.NS_VIDEO}" xmlns:news="{SE.NS_NEWS}" '
      'xmlns:xhtml="http://www.w3.org/1999/xhtml"')


def urlset(*entries):
    return f'<?xml version="1.0"?><urlset {NS}>' + "".join(entries) + "</urlset>"


def url(loc, extra=""):
    return f"<url><loc>{loc}</loc>{extra}</url>"


IMG_OK = "<image:image><image:loc>https://shop.test/i/1.jpg</image:loc></image:image>"
VIDEO_OK = ("<video:video><video:thumbnail_loc>https://shop.test/t.jpg</video:thumbnail_loc><video:title>T</video:title>"
            "<video:description>D</video:description><video:content_loc>https://shop.test/v.mp4</video:content_loc>"
            "</video:video>")
NEWS_OK = ("<news:news><news:publication><news:name>Shop news</news:name><news:language>en</news:language>"
           "</news:publication><news:publication_date>2026-12-01</news:publication_date><news:title>T</news:title>"
           "</news:news>")


def alt(code, href):
    return f'<xhtml:link rel="alternate" hreflang="{code}" href="{href}"/>'


def parse(xml):
    """The reader's extensions record for one urlset, from the real parser."""
    ex = SE.SitemapExtractor.__new__(SE.SitemapExtractor)
    return ex._stream_parse(xml.encode(), "https://shop.test/")["format"]["ext"]


def test_registered_like_every_rule_and_never_scored():
    for r in X.RULES:
        assert r in RULES and RULES[r].scope == "subject" and not scored(r) and r in CROSS_PAGE_RULES, r
        assert REFS[r] and S.RULES_SINCE[r] == 8 <= S.RULES_VERSION, r
    assert {RC.RULE_CHECKER[r] for r in X.ENTRY_RULES.values()} == {"sitemap_extensions"}
    assert RC.RULE_CHECKER["IMAGE_SITEMAP_MISSING"] == "image_sitemap"
    assert dict(REFS["SITEMAP_VIDEO_ENTRY_INVALID"]) == {"DISC-016": "N", "MEDIA-009": "N"}


# ------------------------------------------------------------------ the reader's check of each entry
def test_complete_entries():
    ext = parse(urlset(url("https://shop.test/a", IMG_OK + IMG_OK + VIDEO_OK + NEWS_OK +
                           alt("en", "https://shop.test/a") + alt("de-DE", "https://shop.test/de/a") +
                           alt("x-default", "https://shop.test/a")),
                       url("https://shop.test/b")))
    assert {k: ext[k] for k in SE.EXT_KINDS} == {"image": 1, "video": 1, "news": 1, "hreflang": 1}
    assert all(ext[f"{k}_bad"] == 0 for k in SE.EXT_KINDS)


@pytest.mark.parametrize("extra,kind,why", [
    ("<image:image><image:title>x</image:title></image:image>", "image", "without an http(s) <image:loc>"),
    ("<image:image><image:loc>ftp://shop.test/1.jpg</image:loc></image:image>", "image", "<image:loc>"),
    ("<video:video><video:title>T</video:title><video:content_loc>https://shop.test/v.mp4</video:content_loc>"
     "</video:video>", "video", "without <video:thumbnail_loc>, <video:description>"),
    ("<video:video><video:thumbnail_loc>https://shop.test/t.jpg</video:thumbnail_loc><video:title>T</video:title>"
     "<video:description>D</video:description></video:video>", "video", "<video:content_loc> or <video:player_loc>"),
    ("<news:news><news:publication><news:name>N</news:name></news:publication>"
     "<news:publication_date>yesterday</news:publication_date><news:title>T</news:title></news:news>", "news",
     "without <news:language>, a W3C <news:publication_date>"),
    (alt("english", "https://shop.test/a"), "hreflang", "hreflang 'english' isn't a language code"),
    (alt("en", "https://shop.test/a") + alt("en", "https://shop.test/other"), "hreflang", "given two addresses"),
    (alt("de", "https://shop.test/de/a"), "hreflang", "its own address isn't among"),
])
def test_broken_entries(extra, kind, why):
    ext = parse(urlset(url("https://shop.test/a", extra)))
    assert ext[kind] == 1 and ext[f"{kind}_bad"] == 1
    assert ext["examples"][kind][0].startswith("https://shop.test/a: ") and why in ext["examples"][kind][0]


def test_examples_are_bounded_and_format_issues_unchanged():
    xml = urlset(*[url(f"https://shop.test/{i}", "<image:image/>") for i in range(12)])
    ext = parse(xml)
    assert ext["image_bad"] == 12 and len(ext["examples"]["image"]) == SE.EXT_EXAMPLES
    fmt = {"namespace": SITEMAP_NS, "ext": ext}
    assert SE.format_issues(fmt, "urlset", 12) == []            # extensions never become format issues


# ------------------------------------------------------------------ findings and what is judged
def rec(*files, cut=False):
    return {"files": list(files), "cut": cut}


def f(name, outcome="ok", ext=None, urls=2):
    return {"url": f"https://shop.test/{name}", "outcome": outcome, "urls": urls, "ext": ext}


BAD = {**{k: 0 for k in SE.EXT_KINDS}, **{f"{k}_bad": 0 for k in SE.EXT_KINDS}, "image": 4, "image_bad": 1,
       "examples": {"image": ["https://shop.test/a: an <image:image> without an http(s) <image:loc>"]}}
GOOD = {**{k: 0 for k in SE.EXT_KINDS}, **{f"{k}_bad": 0 for k in SE.EXT_KINDS}, "image": 3, "examples": {}}


def test_findings_per_file_and_extension():
    got = X.findings(rec(f("sm-a.xml", ext=BAD), f("sm-b.xml", ext=GOOD), f("sm-c.xml", "blocked", ext=BAD)))
    assert [(r, u.rsplit("/", 1)[-1]) for r, u, _v, _e in got] == [("SITEMAP_IMAGE_ENTRY_INVALID", "sm-a.xml")]
    assert got[0][2].startswith("1 of 4 image entries are incomplete or invalid: https://shop.test/a")


def test_judged_like_the_sitemap_file_rules():
    assert X.judged(None) == {r: set() for r in X.ENTRY_RULES.values()}
    assert X.judged(rec(f("sm-a.xml", ext=GOOD))) == {}                                  # whole tree, all read
    partial = X.judged(rec(f("sm-a.xml", ext=GOOD), f("sm-b.xml", "blocked")))
    assert partial["SITEMAP_IMAGE_ENTRY_INVALID"] == {"https://shop.test/sm-a.xml"}
    older = X.judged(rec(f("sm-a.xml", ext=GOOD), f("sm-b.xml", ext=None)))              # read before the record
    assert older["SITEMAP_NEWS_ENTRY_INVALID"] == {"https://shop.test/sm-a.xml"}


def test_image_sitemap_missing():
    images = [f"https://cdn.shop.test/{i}.jpg" for i in range(X.IMAGE_HEAVY)]
    none = {**GOOD, "image": 0}
    assert X.image_sitemap_missing(rec(f("sm.xml", ext=none)), images) == \
        (True, f"{X.IMAGE_HEAVY:,} different images on the site's pages, and no sitemap lists any (<image:image>)")
    assert X.image_sitemap_missing(rec(f("sm.xml", ext=GOOD)), images) == (True, None)          # some are listed
    assert X.image_sitemap_missing(rec(f("sm.xml", ext=none)), images[:50]) == (True, None)     # few images
    assert X.image_sitemap_missing(rec(f("sm.xml", ext=none), cut=True), images) == (False, None)
    assert X.image_sitemap_missing(rec(f("sm.xml", ext=None)), images) == (False, None)
    assert X.image_sitemap_missing(None, images) == (False, None)


def test_compact_bounds_the_record():
    got = X.compact({**BAD, "examples": {"image": ["x" * 900] * 9}})
    assert got["image_bad"] == 1 and len(got["examples"]["image"]) == 5 and len(got["examples"]["image"][0]) == 300
    assert X.compact(None) is None and X.compact("bad") is None


# ------------------------------------------------------------------ a real check: found, then verified
def test_real_checks_find_and_verify_the_extension_fixes(pg_pool, tmp_path, monkeypatch):
    from spider_site import SpiderSite
    from test_fix_verification import _go
    from qc6 import services
    from qc6.settings import settings
    from qc6.workers.runner import CLAIM_SQL, execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    with SpiderSite(sitemap=True) as s:
        b = s.base

        def pages_xml(video, hreflang):
            return (200, {"Content-Type": "application/xml"},
                    urlset(url(f"{b}/", video + hreflang), url(f"{b}/b", IMG_OK)))

        broken_video = "<video:video><video:title>T</video:title></video:video>"
        broken_alt = alt("en", f"{b}/en")                             # its own address missing
        s.pages.update({"/sitemap.xml": _index(b, ["/sm-pages.xml"]), "/sm-pages.xml": pages_xml(broken_video, broken_alt)})

        async def body(pool):
            ws = await services.create_workspace(pool, "Example Co", "owner@example.test", "Owner")
            sid = await services.create_site(pool, ws["workspace_id"], "Example", b, {"rate_rps": 50})

            async def check():
                rid = await services.start_run(pool, sid, "coverage", {})
                assert await pool.fetchval(CLAIM_SQL, "w-rsm") == rid
                await execute_run(pool, rid)
                assert await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid) == "completed"
                return rid

            async def fixes():
                rows = await pool.fetch("SELECT rule, subject, status FROM fixes WHERE site_id = $1 "
                                        "AND rule = ANY($2::text[])", sid, list(X.RULES))
                return {(r["rule"], r["subject"].rsplit("/", 1)[-1]): r["status"] for r in rows}

            await check()
            f1 = await fixes()
            assert f1 == {("SITEMAP_VIDEO_ENTRY_INVALID", "sm-pages.xml"): "open",
                          ("SITEMAP_HREFLANG_INVALID", "sm-pages.xml"): "open"}, f1
            others = await pool.fetchval("SELECT count(*) FROM fixes WHERE site_id = $1 AND rule = "
                                         "'SITEMAP_FORMAT_INVALID'", sid)
            assert others == 0                                        # the extensions are not format problems

            s.pages["/sm-pages.xml"] = pages_xml(VIDEO_OK, alt("en", f"{b}/") + alt("de", f"{b}/de"))
            await check()
            f2 = await fixes()
            assert set(f2.values()) == {"verified"}, f2
        _go(pg_pool, body)
