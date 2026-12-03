"""HTML inspector: the 11 tabs read the right things from one page, and the fetch stays on the site."""
import asyncio

import pytest

from qc6 import inspector as I

PAGE = """<!doctype html><html lang="en"><head>
<meta charset="utf-8"><title>Phones | Shop</title>
<meta name="description" content="Buy phones online with free delivery and easy returns across India today.">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="index,follow">
<link rel="canonical" href="https://shop.test/phones?page=2">
<link rel="alternate" hreflang="en-in" href="https://shop.test/phones?page=2">
<link rel="alternate" hreflang="hi_IN" href="https://shop.test/hi/phones?page=2">
<link rel="prev" href="/phones"><link rel="next" href="/phones?page=3">
<link rel="stylesheet" href="/s.css"><link rel="stylesheet" href="/print.css" media="print">
<link rel="preconnect" href="https://cdn.test"><link rel="preload" href="/f.woff2">
<script src="/app.js"></script><script src="https://tags.vendor.test/t.js" async></script>
<meta property="og:title" content="Phones"><meta property="og:image" content="/og.jpg">
<script type="application/ld+json">{"@type":"WebSite","name":"Shop","url":"https://shop.test/"}</script>
<script type="application/ld+json">{"@type": "Product", </script>
</head><body>
<h1>Phones</h1><h3>Top picks</h3>
<a href="/p/1">Phone one</a> <a href="https://other.test/x" target="_blank">Elsewhere</a>
<a href="/p/2" rel="nofollow"><img src="/i/2.jpg" alt="Phone two"></a> <a href="javascript:void(0)">More</a> <a href="#top"></a>
<a href="/gone"></a>
<img src="/i/1.jpg" loading="lazy" width="800" height="600"><img src="/i/3.jpg">
<meta name="description" content="second, in body">
</body></html>"""


def test_eleven_tabs_and_their_findings():
    crawl = {"links": {"https://shop.test/gone": {"status": 404, "remark": "Not found"}},
             "images": {"https://shop.test/i/3.jpg": {"status": 200, "bytes": 400_000}}}
    r = I.analyse(PAGE, "https://shop.test/phones?page=2", status=200, headers={"Content-Type": "text/html", "X-Robots-Tag": "noarchive"},
                  primary_host="shop.test", robots_text="User-agent: *\nDisallow: /phones?page=\n", crawl=crawl, ms=420)
    assert set(r) == set(I.TABS) and len(I.TABS) == 11
    h = r["head"]
    assert h["title"] == "Phones | Shop" and h["lang"] == "en" and h["charset"] and h["misplaced"] == 1
    ix = r["indexing"]
    assert ix["canonical_self"] and ix["prev"] == "https://shop.test/phones" and ix["next"] == "https://shop.test/phones?page=3"
    assert ix["robots_txt"]["allowed"] is False and not ix["indexable"] and ix["page_number"] == 2
    assert "noarchive" in ix["directives"]
    assert [x["level"] for x in r["headings"]["items"]] == [1, 3] and r["headings"]["items"][1]["skip"]
    links = {l["url"]: l for l in r["links"]["items"]}
    assert links["https://other.test/x"]["kind"] == "external" and links["https://other.test/x"]["unsafe_new_tab"]
    assert links["https://shop.test/p/2"]["nofollow"] and links["https://shop.test/p/2"]["text"] == "[image: Phone two]"
    assert links["https://shop.test/gone"]["status"] == 404
    assert r["links"]["counts"]["javascript"] == 1 and r["links"]["counts"]["fragment"] == 1
    imgs = [i for i in r["images"]["items"] if i["tag"] == "img"]
    assert [i["alt_missing"] for i in imgs] == [False, True, True]
    assert r["images"]["not_responsive"] == ["https://shop.test/i/1.jpg", "https://shop.test/i/3.jpg"]
    sc = {s["url"]: s for s in r["scripts"]["items"] if s["url"]}
    assert sc["https://shop.test/app.js"]["render_blocking"] and not sc["https://tags.vendor.test/t.js"]["render_blocking"]
    assert r["scripts"]["third_party_hosts"] == ["tags.vendor.test"]
    st = {s["url"]: s for s in r["styles"]["sheets"]}
    assert st["https://shop.test/s.css"]["render_blocking"] and not st["https://shop.test/print.css"]["render_blocking"]
    assert len(r["styles"]["hints"]) == 2
    sd = r["structured_data"]
    assert [b["ok"] for b in sd["blocks"]] == [True, False] and sd["blocks"][0]["types"] == ["WebSite"]
    assert r["social"]["og_missing"] == ["og:type", "og:url"] and r["social"]["preview"]["image"] == "https://shop.test/og.jpg"
    texts = " | ".join(p["text"] for p in r["overview"]["problems"])
    for want in ("robots.txt blocks this page", "description is in <body>", "Invalid hreflang codes: hi_IN",
                 "no x-default", "1 render-blocking script", "answered 4xx / 5xx", "without an alt",
                 "heading level skip", "javascript: link", "with no text"):
        assert want in texts, want
    assert r["overview"]["problems"][0]["severity"] == "critical"
    assert r["overview"]["counts"]["internal"] == 3 and r["overview"]["key_headers"]["x-robots-tag"] == "noarchive"
    assert r["raw"]["html"].startswith("<!doctype html>")


def test_broken_markup_does_not_crash():
    r = I.analyse("<html><head><title>x</title><body><a href='/a'>a<div><img src=", "https://s.test/", primary_host="s.test")
    assert r["head"]["title"] == "x" and r["overview"]["problems"]


def test_fetch_only_on_the_site_and_never_private_addresses():
    site = {"primary_host": "shop.test", "base_url": "https://shop.test/", "access_token": "t", "settings": {}}
    with pytest.raises(ValueError, match="Only pages of this site"):
        asyncio.run(I.fetch(site, "https://elsewhere.test/"))
    local = {"primary_host": "127.0.0.1", "base_url": "http://127.0.0.1/", "access_token": "t", "settings": {}}
    from qc6.settings import settings
    if not settings.allow_private_targets:
        with pytest.raises(ValueError, match="isn't allowed"):
            asyncio.run(I.fetch(local, "http://127.0.0.1/"))
