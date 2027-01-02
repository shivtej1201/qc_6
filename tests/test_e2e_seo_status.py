"""SEO-1a/1b in the browser: the Page screen's SEO cards (with what was found on the page) and the Problems screen's SEO element and SEO status filters, at
phone, tablet and desktop widths, light and dark, with axe."""
import asyncio
import os

import pytest

from qc6 import answer_checks
from test_e2e_responsive import METRICS_JS
from test_e2e_ui import WEB_DIST, _axe, app_url  # noqa: F401  (shared seeded app fixture)

RULESET_RULES = set(answer_checks.RULES) | {"SEARCH_ENGINE_BLOCKED", "AI_CRAWLER_BLOCKED"}

pytestmark = pytest.mark.skipif(not os.path.isdir(WEB_DIST), reason="web app not built (cd web && npm run build)")
WIDTHS = (320, 390, 768, 1024, 1366)
STATES = {"FAIL", "WARNING", "PASS", "NOT_TESTED", "NOT_APPLICABLE"}
# The Page screen's other panels are covered by test_e2e_ui / test_e2e_responsive (its pre-existing "Fixes on this page"
# links are smaller than 24px): the size guard here measures the SEO panel only.
SEO_METRICS_JS = METRICS_JS.replace("'main *'", "'.seo-panel *'").replace(
    "document.querySelectorAll('button, a[href], input, select, [role=button], [role=tab]')",
    "document.querySelectorAll('.seo-panel :is(button, a[href], input, select, summary, [role=button])')")
assert SEO_METRICS_JS != METRICS_JS


def _console(errors):
    def on(m):
        if m.type == "error" and "fonts.googleapis.com" not in m.text and "connect-src" not in m.text:
            errors.append(m.text)
    return on


async def _open_page(page, app_url):  # noqa: F811
    await page.goto(f"{app_url}/#/page")
    await page.locator("tr.click").first.click()
    await page.wait_for_selector(".seo-card")
    await _open_all(page)


async def _open_all(page):  # noqa: F811
    """UI-2: the 12 elements are an accordion (problems open); open every row so each card's content is on screen."""
    btn = page.get_by_role("button", name="Open all")
    if await btn.count():
        await btn.click()
    await page.wait_for_timeout(400)


def test_page_seo_cards(app_url):  # noqa: F811
    from playwright.async_api import async_playwright
    shots = os.environ.get("QC6_SHOTS")

    async def go():
        out, errors = {}, []
        async with async_playwright() as p:
            b = await p.chromium.launch()
            for w in WIDTHS:
                for scheme in ("light", "dark") if w in (390, 1366) else ("light",):
                    ctx = await b.new_context(viewport={"width": w, "height": 844 if w < 800 else 900}, has_touch=w < 800,
                                              color_scheme=scheme)
                    page = await ctx.new_page()
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.on("console", _console(errors))
                    await _open_page(page, app_url)
                    cards = await page.evaluate("""() => [...document.querySelectorAll('.seo-card')].map(c => ({
                        key: c.dataset.key, state: c.dataset.state, chip: c.querySelector('h3 + .seo-chip, .seo-chip')?.dataset.state,
                        expected: !!c.querySelector('p'), rules: c.querySelectorAll('li[data-rule]').length }))""")
                    await page.locator(".seo-card details.seo-rules summary").first.click()
                    await page.wait_for_timeout(200)
                    m = await page.evaluate(SEO_METRICS_JS)
                    recs = await page.locator(".seo-card .seo-recs li").count()
                    found = await page.evaluate("""() => [...document.querySelectorAll('.seo-card')].filter(c =>
                        c.dataset.state === 'FAIL' || c.dataset.state === 'WARNING').map(c => !!c.querySelector('.seo-recs li'))""")
                    outcomes = await page.locator(".seo-card details li[data-rule] .sub").count()
                    evidence = await page.evaluate("""() => [...document.querySelectorAll('.seo-card .seo-evidence')].map(e => ({
                        key: e.dataset.ev, card: e.closest('.seo-card').dataset.key, text: e.innerText.trim().length }))""")
                    out[(w, scheme)] = {"cards": cards, "metrics": m, "axe": await _axe(page),
                                        "select": await page.locator("#seo-h ~ * select, .seo-panel select").count(),
                                        "recs": recs, "found": found, "outcomes": outcomes, "evidence": evidence}
                    if shots and scheme == "light":
                        await page.locator(".seo-panel").screenshot(path=os.path.join(shots, f"seo-page-{w}.png"))
                    if shots and w == 1366 and scheme == "dark":
                        await page.locator(".seo-panel").screenshot(path=os.path.join(shots, "seo-page-1366-dark.png"))
                    await ctx.close()
            await b.close()
        return out, errors

    out, errors = asyncio.run(go())
    assert not errors, errors
    for k, r in out.items():
        cards = r["cards"]
        assert len(cards) == 12, (k, cards)
        assert all(c["state"] in STATES and c["chip"] == c["state"] and c["expected"] and c["rules"] > 0 for c in cards), (k, cards)
        assert r["metrics"]["overflow"] <= 0 and not r["metrics"]["tinyN"] and not r["metrics"]["smallN"], (k, r["metrics"])
        assert r["axe"] == [], (k, r["axe"])
        assert r["select"] == 1, k                                   # the check picker
        assert r["found"] and all(r["found"]), (k, r["found"])     # every card with problems says what to do
        assert r["outcomes"] > 0, k                                  # each rule says what happened to it
        ev = {e["key"] for e in r["evidence"]}                       # SEO-1b: what was found on the page, per card
        assert {"title", "description", "indexing", "canonical", "url", "headings", "schema"} <= ev, (k, r["evidence"])
        assert all(e["key"] == e["card"] and e["text"] > 0 for e in r["evidence"]), (k, r["evidence"])
    states = {c["state"] for c in out[(1366, "light")]["cards"]}
    assert "PASS" in states and states & {"FAIL", "WARNING"}, states   # a real check: some pass, some problems


def test_problems_filter_by_seo_element(app_url):  # noqa: F811
    from playwright.async_api import async_playwright
    shots = os.environ.get("QC6_SHOTS")

    async def go():
        out, errors = {}, []
        async with async_playwright() as p:
            b = await p.chromium.launch()
            for w in (390, 1366):
                ctx = await b.new_context(viewport={"width": w, "height": 844 if w < 800 else 900}, has_touch=w < 800)
                page = await ctx.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                await page.goto(f"{app_url}/#/fixes?view=all")
                await page.wait_for_selector("#fix-cat option:nth-child(2)", state="attached")
                opts = await page.locator("#fix-cat option").all_inner_texts()
                label = await page.evaluate("document.querySelector('label[for=fix-cat]')?.textContent")
                rows_all = await page.locator(".table-wrap tbody tr").count()
                counts = {}
                for key in ("title", "schema"):
                    await page.select_option("#fix-cat", key)
                    await page.wait_for_timeout(700)
                    counts[key] = await page.locator(".table-wrap tbody tr:not(:has(td.empty))").count()
                await page.goto(f"{app_url}/#/fixes?view=all&category=title")      # the card's link lands filtered
                await page.wait_for_selector("#fix-cat option:nth-child(2)", state="attached")
                await page.wait_for_timeout(500)
                linked = await page.locator("#fix-cat").input_value()
                m = await page.evaluate(METRICS_JS)
                out[w] = {"opts": opts, "label": label, "all": rows_all, "counts": counts, "linked": linked, "metrics": m,
                          "axe": await _axe(page)}
                if shots:
                    await page.screenshot(path=os.path.join(shots, f"seo-problems-{w}.png"))
                await ctx.close()
            await b.close()
        return out, errors

    out, errors = asyncio.run(go())
    assert not errors, errors
    for w, r in out.items():
        assert len(r["opts"]) == 13 and r["opts"][0] == "Every SEO element", r["opts"]
        assert r["label"] == "SEO element", r
        assert r["all"] > 0 and 0 < r["counts"]["title"] <= r["all"], r
        assert r["linked"] == "title", r
        assert r["metrics"]["overflow"] <= 0 and not r["metrics"]["tinyN"] and not r["metrics"]["smallN"], (w, r["metrics"])
        assert r["axe"] == [], (w, r["axe"])


def test_problems_filter_by_seo_status(app_url):  # noqa: F811
    """The SEO status filter alone and with the element filter; rows show their status; an empty result says why."""
    from playwright.async_api import async_playwright

    async def go():
        out, errors = {}, []
        async with async_playwright() as p:
            b = await p.chromium.launch()
            for w in (390, 1366):
                ctx = await b.new_context(viewport={"width": w, "height": 844 if w < 800 else 900}, has_touch=w < 800)
                page = await ctx.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("console", _console(errors))
                await page.goto(f"{app_url}/#/fixes?view=all")
                await page.wait_for_selector("#fix-cat option:nth-child(2)", state="attached")
                await page.wait_for_timeout(500)
                opts = await page.locator("#fix-seo option").all_inner_texts()
                label = await page.evaluate("document.querySelector('label[for=fix-seo]')?.textContent")
                rows = {}
                for st in ("FAIL", "WARNING", "NOT_TESTED", "PASS", "NOT_APPLICABLE"):
                    await page.select_option("#fix-seo", st)
                    await page.wait_for_timeout(700)
                    chips = await page.locator(".table-wrap tbody tr .seo-chip").evaluate_all("els => els.map(e => e.dataset.state)")
                    empty = await page.locator("main .empty-state .empty-title").all_inner_texts()   # UI-3: the list's empty state
                    rows[st] = {"chips": chips, "empty": empty,
                                "count": await page.locator(".table-wrap tbody tr:not(:has(td.empty))").count()}
                await page.select_option("#fix-seo", "FAIL")
                await page.select_option("#fix-cat", "schema")
                await page.wait_for_timeout(700)
                both = await page.locator(".table-wrap tbody tr .seo-chip").evaluate_all("els => els.map(e => e.dataset.state)")
                both_empty = await page.locator("main .empty-state .empty-title").all_inner_texts()   # UI-3: the list's empty state
                m = await page.evaluate(METRICS_JS)
                axe = await _axe(page)
                await page.locator("text=Clear filters").click()
                await page.wait_for_timeout(700)
                cleared = (await page.locator("#fix-seo").input_value(), await page.locator("#fix-cat").input_value())
                await page.goto(f"{app_url}/#/fixes?view=all&seo_status=FAIL")
                await page.wait_for_timeout(900)
                linked = await page.locator("#fix-seo").input_value()
                out[w] = {"opts": opts, "label": label, "rows": rows, "both": both, "both_empty": both_empty, "metrics": m,
                          "axe": axe, "cleared": cleared, "linked": linked}
                await ctx.close()
            await b.close()
        return out, errors

    out, errors = asyncio.run(go())
    assert not errors, errors
    for w, r in out.items():
        assert r["opts"] == ["Every SEO status", "Fail", "Warning", "Not tested", "Pass", "Not applicable"], r["opts"]
        assert r["label"] == "SEO status"
        assert sum(x["count"] for x in r["rows"].values()) > 0, r["rows"]
        for st, x in r["rows"].items():
            assert x["chips"] == [st] * x["count"], (w, st, x)                 # only problems with that status
            assert (x["count"] == 0) == bool(x["empty"]), (w, st, x)
            if x["empty"]:
                assert "match" in x["empty"][0], x                               # a clear empty state
        assert set(r["both"]) <= {"FAIL"} and (r["both"] or r["both_empty"]), r
        assert r["cleared"] == ("", "") and r["linked"] == "FAIL", r
        assert r["metrics"]["overflow"] <= 0 and not r["metrics"]["tinyN"] and not r["metrics"]["smallN"], (w, r["metrics"])
        assert r["axe"] == [], (w, r["axe"])


def test_page_seo_evidence_matches_the_api(app_url):  # noqa: F811
    """SEO-1b: what each card shows under "Found on the page" is the stored extraction the API returns; an empty title
    reads as empty (not missing), a capped list says it was cut short, and a check without extraction says so."""
    import json as _json
    from playwright.async_api import async_playwright
    shots = os.environ.get("QC6_SHOTS")

    async def go():
        errors = []
        async with async_playwright() as p:
            b = await p.chromium.launch()
            ctx = await b.new_context(viewport={"width": 1366, "height": 900})
            page = await ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", _console(errors))
            async with page.expect_response(lambda r: "/page/seo" in r.url) as resp:
                await _open_page(page, app_url)
            api = await (await resp.value).json()
            ui = await page.evaluate("""() => {
                const ev = k => document.querySelector(`.seo-evidence[data-ev="${k}"]`);
                return { title: ev('title')?.innerText, outline: ev('headings')?.querySelectorAll('.seo-outline li').length,
                         canon: ev('canonical')?.querySelectorAll('.seo-ev-list li').length,
                         images: [...(ev('images')?.querySelectorAll('dd') || [])].map(d => d.innerText.trim()),
                         schemaNote: ev('schema')?.innerText.includes('not a full structured-data validation'),
                         path: ev('url')?.querySelector('dd')?.innerText.trim() }; }""")

            async def tamper(route, change):
                r = await route.fetch()
                d = await r.json()
                change(d)
                await route.fulfill(response=r, body=_json.dumps(d))

            def empty_and_cut(d):
                el = d["elements"]["data"]
                el["title"] = {"present": True, "count": 1, "empty": True, "text": ""}
                el["canonicals"] = [{"href": f"/c{i}", "resolved": f"https://x.test/c{i}", "host": "x.test", "where": "head", "line": i}
                                    for i in range(20)]
                el["truncated"] = ["canonicals"]
            await page.route("**/page/seo*", lambda route: tamper(route, empty_and_cut))
            await page.reload()
            await page.wait_for_selector(".seo-card")
            await _open_all(page)
            cut = await page.evaluate("""() => ({ title: document.querySelector('.seo-evidence[data-ev="title"]').innerText,
                canon: document.querySelector('.seo-evidence[data-ev="canonical"]').innerText })""")
            if shots:
                await page.locator('.seo-card[data-key="canonical"]').screenshot(path=os.path.join(shots, "seo-evidence-truncated.png"))
            await page.unroute("**/page/seo*")

            def old_check(d):
                d["elements"] = {**d["elements"], "status": "not_extracted", "data": None, "headings": None}
            await page.route("**/page/seo*", lambda route: tamper(route, old_check))
            await page.reload()
            await page.wait_for_selector(".seo-card")
            await _open_all(page)
            old = await page.evaluate("""() => ({ note: document.querySelector('.seo-note')?.innerText || '',
                evidence: [...document.querySelectorAll('.seo-evidence')].map(e => e.dataset.ev) })""")
            await ctx.close()
            await b.close()
        return errors, api, ui, cut, old

    errors, api, ui, cut, old = asyncio.run(go())
    assert not errors, errors
    el = api["elements"]
    assert el["status"] == "extracted"
    d = el["data"]
    assert ui["title"] and (d["title"]["text"] in ui["title"] if d["title"]["text"] else "No title" in ui["title"] or "empty" in ui["title"])
    assert ui["outline"] == max(1, len(d["headings"]))
    assert ui["canon"] == (max(1, len(d["canonicals"])) + (1 if len(d["canonicals"]) > 1 else 0))
    a = d["images_alt"]
    assert ui["images"] == [str(a["images"]), str(a["missing"]), str(a["empty"]), str(a["filename_like"])]
    assert ui["schemaNote"] and ui["path"] == el["url"]["path"]
    assert "A title tag that is empty" in cut["title"]
    assert "List cut short" in cut["canon"] and "20+ canonical declarations" in cut["canon"]
    assert "before QC kept the page's elements" in old["note"] and old["evidence"] == ["url"]   # only the derived address


REL = {"canonical": {"target_url": "https://shop.test/loan", "verdict": "mismatch",
                     "source": {"url": "https://shop.test/shoe", "status": 200, "indexable": True, "canonical": "https://shop.test/loan",
                                "title": "Leather running shoe", "h1": "Leather running shoe", "template": 1, "product_id": None},
                     "target": {"url": "https://shop.test/loan", "status": 200, "indexable": True, "canonical": "",
                                "title": "Personal loan in Pune", "h1": "Personal loan", "template": 2, "product_id": None},
                     "title_similarity": 0.0, "h1_similarity": 0.0, "text_distance_bits": 31, "same_template": False,
                     "url_variant": False, "mobile_pair": False, "loop": ["https://shop.test/shoe", "https://shop.test/loan"],
                     "group_size": 12, "explanation": "the title, h1, text of the two pages are clearly different",
                     "method": "stored crawl data of this check (no extra requests)"},
       "named_by": [{"source_url": f"https://shop.test/very/long/path/segment/that/keeps/going/{i}?colour=red&size={i}",
                     "verdict": "mismatch" if i < 2 else "variant", "title": f"Shoe {i}"} for i in range(6)],
       "named_by_count": 80, "named_by_capped": True,
       # SEO-1c.2: a confirmed mobile pair that differs (both sides) and two hreflang targets checked against their lang
       "mobile": [{"desktop_url": "https://shop.test/shoe", "mobile_url": "https://m.shop.test/shoe", "verdict": "pair_mismatch",
                   "source": {"url": "https://shop.test/shoe", "status": 200, "indexable": True, "canonical": "https://shop.test/shoe",
                              "title": "Leather running shoe", "h1": "Leather running shoe", "template": 1, "product_id": "SKU-1"},
                   "target": {"url": "https://m.shop.test/shoe", "status": 200, "indexable": True, "canonical": "https://shop.test/shoe",
                              "title": "Felt hat", "h1": "Felt hat", "template": 3, "product_id": "SKU-9"},
                   "media": "only screen and (max-width: 640px)", "reciprocal": True, "cross_host": True,
                   "differences": ["product id"], "explanation": "the desktop and mobile pages show different products"}],
       "hreflang": [{"target_url": "https://shop.test/fr/shoe", "verdict": "lang_mismatch", "lang": "fr", "target_lang": "en",
                     "target_status": 200, "explanation": "hreflang says fr, the page says en"},
                    {"target_url": "https://shop.test/de/shoe", "verdict": "lang_ok", "lang": "de", "target_lang": "de-DE",
                     "target_status": 200, "explanation": "the languages match"}],
       "hreflang_count": 30, "hreflang_capped": True}


def test_related_pages_and_not_scored_chip(app_url):  # noqa: F811
    """SEO-1c: the Related pages section shows the canonical relationship from the API (both pages' values, the
    verdict, the explanation) and the pages that name this one; new rules carry a "Not scored" chip in the page's
    evidence list and on the Problems screen. At 320 and 1366 px, light and dark, with axe."""
    import json as _json
    from playwright.async_api import async_playwright
    shots = os.environ.get("QC6_SHOTS")

    async def go():
        errors, out = [], {}
        async with async_playwright() as p:
            b = await p.chromium.launch()
            for w, scheme in ((320, "light"), (1366, "light"), (1366, "dark")):
                ctx = await b.new_context(viewport={"width": w, "height": 844 if w < 800 else 900}, has_touch=w < 800, color_scheme=scheme)
                page = await ctx.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("console", _console(errors))
                async with page.expect_response(lambda r: "/page/seo" in r.url) as resp:
                    await _open_page(page, app_url)
                api = await (await resp.value).json()
                real = {"section": await page.locator(".seo-related").count(),
                        "text": await page.locator(".seo-related").inner_text(),
                        "chips": await page.locator(".seo-card li[data-rule]:has(.not-scored)").evaluate_all(
                            "els => els.map(e => e.dataset.rule)"),
                        "new_rules": await page.locator('.seo-card li[data-rule^="CANONICAL_TARGET_MISMATCH"], .seo-card li[data-rule="CANONICAL_LOOP"], .seo-card li[data-rule="CANONICAL_SHARED"]').count()}

                async def tamper(route):
                    r = await route.fetch()
                    d = await r.json()
                    d["relations"] = REL
                    await route.fulfill(response=r, body=_json.dumps(d))
                await page.route("**/page/seo*", tamper)
                await page.reload()
                await page.wait_for_selector(".rel-own")
                await page.wait_for_timeout(300)
                shown = await page.evaluate("""() => ({ verdict: document.querySelector('.rel-own:not([data-kind])').dataset.verdict,
                    text: document.querySelector('.seo-related').innerText,
                    sides: document.querySelectorAll('.rel-own:not([data-kind]) .rel-side').length,
                    incoming: document.querySelectorAll('.rel-in:not([data-kind]) li').length,
                    mobile: [...document.querySelectorAll('.rel-own[data-kind=mobile]')].map(e => ({ verdict: e.dataset.verdict,
                        sides: e.querySelectorAll('.rel-side').length })),
                    langs: [...document.querySelectorAll('.rel-in[data-kind=hreflang] li')].map(e => e.dataset.verdict),
                    links: [...document.querySelectorAll('.rel-in a')].map(a => a.getAttribute('href')) })""")
                m = await page.evaluate(SEO_METRICS_JS)
                ax = await _axe(page)
                if shots:
                    await page.locator(".seo-related").screenshot(path=os.path.join(shots, f"seo-related-{w}-{scheme}.png"))
                await page.unroute("**/page/seo*")

                async def tamper_fixes(route):
                    r = await route.fetch()
                    d = await r.json()
                    if d.get("fixes"):
                        d["fixes"][0]["scored"] = False
                    await route.fulfill(response=r, body=_json.dumps(d))
                async with page.expect_response(lambda r: "/fixes?" in r.url) as fresp:
                    await page.goto(f"{app_url}/#/fixes?view=all")
                fixes = await (await fresp.value).json()
                await page.wait_for_selector(".table-wrap tbody tr")
                plain_chips = await page.locator(".table-wrap .not-scored").count()
                await page.route("**/fixes?*", tamper_fixes)
                await page.reload()
                await page.wait_for_selector(".table-wrap tbody tr .not-scored")
                chip = await page.locator(".table-wrap tbody tr").first.locator(".not-scored").inner_text()
                fm = await page.evaluate(METRICS_JS)
                fax = await _axe(page)
                if shots and scheme == "light":
                    await page.locator(".table-wrap tbody tr").first.screenshot(path=os.path.join(shots, f"not-scored-{w}.png"))
                out[(w, scheme)] = {"api": api, "real": real, "shown": shown, "m": m, "axe": ax, "fixes": fixes,
                                    "plain_chips": plain_chips, "chip": chip, "fm": fm, "fax": fax}
                await ctx.close()
            await b.close()
        return errors, out

    errors, out = asyncio.run(go())
    assert not errors, errors
    for k, r in out.items():
        api, real, shown = r["api"], r["real"], r["shown"]
        assert "relations" in api and real["section"] == 1
        assert real["new_rules"] == 3                                   # the three rules in the canonical card's evidence
        # each rule on the page's cards that is not scored carries the chip, once: the six SEO-1c rules, the two
        # page-level Website Intelligence rules (WI-A) and the seven SEO-view rules of the SEO / GEO / AEO ruleset
        assert sorted(real["chips"]) == sorted(
            ["CANONICAL_TARGET_MISMATCH", "CANONICAL_LOOP", "CANONICAL_SHARED", "MOBILE_ALTERNATE_NOT_RECIPROCAL",
             "MOBILE_PAIR_MISMATCH", "HREFLANG_LANG_MISMATCH", "HEAD_VALUE_UNFILLED", "IMAGE_ALT_IS_FILENAME",
             "QUESTION_HEADING_NO_ANSWER", "FAQ_SCHEMA_NOT_VISIBLE", "ARTICLE_AUTHOR_MISSING", "ARTICLE_DATE_MISSING",
             "SCHEMA_DATE_INVALID", "SCHEMA_SAMEAS_INVALID", "ENTITY_NAME_MISMATCH",
             # the ruleset backlog's structured data rules (qc6.ruleset_page_checks)
             "SCHEMA_TYPE_UNKNOWN", "SCHEMA_PROPERTY_UNKNOWN", "SCHEMA_IMAGE_URL_INVALID",
             "LOCAL_BUSINESS_ADDRESS_MISSING", "VIDEO_THUMBNAIL_MISSING", "VIDEO_SCHEMA_INCOMPLETE",
             # commerce, local, video and audio (qc6.ruleset_schema_checks)
             "OFFER_SHIPPING_MISSING", "OFFER_RETURN_POLICY_MISSING", "MERCHANT_POLICY_INCOMPLETE",
             "LOCAL_BUSINESS_PHONE_MISSING", "LOCAL_BUSINESS_HOURS_MISSING", "OPENING_HOURS_INVALID",
             "SCHEMA_DUPLICATE_CONFLICT", "VIDEO_NOT_MARKED_UP", "VIDEO_DESCRIPTION_MISSING",
             "VIDEO_DURATION_INVALID", "VIDEO_CONTENT_URL_MISSING", "AUDIO_METADATA_MISSING",
             # trust and content (qc6.ruleset_trust_checks)
             "TERM_REPEATED", "IMAGE_FILENAME_UNINFORMATIVE",
             ]), real["chips"]
        rel = api["relations"]
        if rel and not rel["canonical"] and not rel["named_by_count"]:
            assert "names itself (or nothing)" in real["text"]
        assert shown["verdict"] == "mismatch" and shown["sides"] == 2 and shown["incoming"] == 6
        for s in ("Leather running shoe", "Personal loan in Pune", "clearly different", "80 pages name this page",
                  "Showing 6 of 80", "Canonicals go round", "12 pages name the same canonical", "no extra requests"):
            assert s in shown["text"], (k, s)
        assert shown["mobile"] == [{"verdict": "pair_mismatch", "sides": 2}]                      # both sides of the pair
        assert shown["langs"] == ["lang_mismatch", "lang_ok"]
        for s in ("Pair differs", "Felt hat", "SKU-9", "different products", "on another host", "30 language versions",
                  "Other language", "Page says lang=en", "Showing 2 of 30"):
            assert s in shown["text"], (k, s)
        assert all(h.startswith("#/page?url=") for h in shown["links"])
        assert r["m"]["overflow"] <= 0 and not r["m"]["tinyN"] and not r["m"]["smallN"], (k, r["m"])
        assert r["axe"] == [], (k, r["axe"])
        # every problem of the seeded check is scored but the SEO-1c canonical rules and the SEO / GEO / AEO ruleset's
        # rules (unscored by design, D4: e.g. the seeded product page's icon button without a name)
        assert all(f.get("scored") is True for f in r["fixes"]["fixes"]
                   if not f["rule"].startswith("CANONICAL_") and f["rule"] not in RULESET_RULES) and r["fixes"]["fixes"]
        assert r["plain_chips"] == sum(1 for f in r["fixes"]["fixes"] if f.get("scored") is False)
        assert r["chip"] == "Not scored"
        assert r["fm"]["overflow"] <= 0, (k, r["fm"])
        assert r["fax"] == [], (k, r["fax"])
