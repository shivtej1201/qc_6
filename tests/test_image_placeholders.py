"""Visual image QC, part 2: placeholder images (qc6.image_placeholders, table image_placeholders).

* match: confirmed entries by exact bytes, exact address or near-identical pixels within the entry's threshold;
  disabled entries and other statuses match nothing.
* clusters: the banded search finds exactly the pairs a brute-force comparison finds.
* findings: a confirmed entry -> IMG_DEFAULT_PLACEHOLDER confirmed; a placeholder word in the file name / alt text or a
  flat content image -> needs review; the same picture on many pages of one template -> IMG_REPEATED_PLACEHOLDER, always
  needs review, plus a registry suggestion. Logos, header / footer images, small images, site-wide assets, template
  decoration and pictures a person marked as intended are never reported.
* save_suggestions never confirms anything and never changes a person's decision.
* API: list / add / edit / delete, editors only, one site's list invisible to another workspace.
"""
import asyncio
import os
import random

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import image_placeholders as IP  # noqa: E402

H = {"X-QC-Requested-With": "qc6"}
PH = "a5a5a5a5a5a5a5a5"            # the placeholder picture's dHash
SHA = "ab" * 32


def facts(dhash=PH, sha=SHA, w=400, h=400, flat=False, state="OK"):
    return {"state": state, "dhash": dhash, "sha256": sha, "width": w, "height": h, "flat": flat, "format": "JPEG"}


def row(page, image, f, alt="", sources=("img.src",), location="Main content"):
    return {"page": page, "image": image, "sources": list(sources), "alt_present": 1 if alt else 0, "alt": alt,
            "facts": f, "status": 200, "location": location}


def flip(h, bits):
    v = int(h, 16)
    for b in bits:
        v ^= 1 << b
    return f"{v:016x}"


def entry(status="confirmed", **kw):
    return {"id": kw.pop("id", 1), "status": status, "enabled": kw.pop("enabled", True), "threshold": kw.pop("threshold", 4),
            "label": kw.pop("label", "No photo"), "category": "no_image", **kw}


# ------------------------------------------------------------------ matching and clustering
def test_match_by_bytes_address_and_near_pixels():
    f = facts()
    assert IP.match("https://s.test/x.jpg", f, [entry(sha256=SHA)])[1:] == ("sha256", 0)
    assert IP.match("https://s.test/x.jpg", facts(sha="cd" * 32), [entry(image_url="https://s.test/x.jpg")])[1:] == ("url", 0)
    # an entry with a fingerprint: its address no longer decides (a real photo uploaded over the placeholder's address)
    assert IP.match("https://s.test/x.jpg", facts(dhash="3c3c3c3c3c3c3c3c", sha="cd" * 32),
                    [entry(image_url="https://s.test/x.jpg", sha256=SHA, dhash=PH)]) is None
    assert IP.match("u", facts(dhash=flip(PH, [1, 9, 30]), sha=None), [entry(dhash=PH)])[1:] == ("dhash", 3)
    assert IP.match("u", facts(dhash=flip(PH, [1, 9, 30, 40, 50]), sha=None), [entry(dhash=PH)]) is None   # 5 > 4
    assert IP.match("u", f, [entry(sha256=SHA, enabled=False)]) is None
    assert IP.match("u", f, [entry("suggested", sha256=SHA)]) is None                   # suggestions never match
    assert IP.match("u", f, [entry("not_placeholder", sha256=SHA)], ("not_placeholder",))[1] == "sha256"
    near = [entry(id=1, dhash=flip(PH, [1, 2, 3])), entry(id=2, dhash=flip(PH, [1]))]
    assert IP.match("u", facts(sha=None), near)[0]["id"] == 2                          # the nearest wins


def test_near_pairs_match_brute_force_and_clusters_do_not_chain():
    rnd = random.Random(5)
    base = [f"{rnd.getrandbits(64):016x}" for _ in range(40)]
    flatish = [f"{rnd.getrandbits(10):016x}" for _ in range(300)]          # many similar hashes: split, not quadratic
    hs = sorted(set(base + [flip(h, rnd.sample(range(64), rnd.randint(1, 3))) for h in base[:20]] + flatish))
    nb = IP.near_pairs(hs)
    for a in hs:
        assert set(nb.get(a, ())) == {b for b in hs if b != a and IP.hamming(a, b) <= 3}, a
    a, b, c = PH, flip(PH, [1, 2, 3]), flip(PH, [1, 2, 3, 4, 5, 6])           # a~b, b~c, a and c 6 bits apart
    got = IP.clusters({a: 5, b: 1, c: 5})
    assert got[a] == a and got[b] == a and got[c] == c                          # c is not pulled in through b
    for h, centre in IP.clusters({h: 1 for h in hs}).items():
        assert IP.hamming(h, centre) <= 3


# ------------------------------------------------------------------ findings
def _tpl(pages, t=1):
    return {p: t for p in pages}


def _rules(found):
    return {(r, u, e["qc_verdict"]) for _p, r, u, _f, e in found}


def test_confirmed_registry_entry_is_a_confirmed_default_placeholder():
    found, sug = IP.findings([row("https://s.test/p/1", "https://s.test/img/none.jpg", facts(), alt="Pan 1")],
                             [entry(sha256=SHA)], {"https://s.test/p/1": 1})
    assert _rules(found) == {("IMG_DEFAULT_PLACEHOLDER", "https://s.test/img/none.jpg", "confirmed")}
    ev = found[0][4]
    assert ev["match"] == "sha256" and ev["confidence"] == 1.0 and ev["registry_label"] == "No photo" and sug == []


def test_plain_pictures_match_only_by_exact_bytes():
    """A plain grey box confirmed as a placeholder must not match every other plain image by its (near-empty) dHash."""
    plain, white = facts(dhash="0" * 16, sha="11" * 32), facts(dhash="0" * 16, sha="22" * 32)
    reg = [entry(dhash="0" * 16, sha256="11" * 32)]
    assert IP.match("u", plain, reg)[1] == "sha256"
    assert IP.match("u", white, reg) is None
    assert not IP.detailed("0" * 16) and not IP.detailed("f" * 16) and IP.detailed(PH)


def test_repeated_plain_picture_is_grouped_by_its_bytes():
    pages = [f"https://s.test/p/{i}" for i in range(12)]
    rows = [row(p, f"https://s.test/img/{i}.png", facts(dhash="0" * 16, sha=("11" if i < 6 else f"{i:02x}") * 32, flat=True),
                alt=f"Item {i}") for i, p in enumerate(pages)]
    found, sug = IP.findings(rows, [], _tpl(pages))
    rep = [f for f in found if f[1] == "IMG_REPEATED_PLACEHOLDER"]
    assert {f[0] for f in rep} == set(pages[:6]) and [s_["picture_key"] for s_ in sug] == ["sha256:" + "11" * 32]


def test_the_image_itself_can_suggest_a_placeholder():
    rows = [row("https://s.test/p/1", "https://s.test/img/no-image-available.png", facts(dhash="1" * 16)),
            row("https://s.test/p/2", "https://s.test/img/x.png", facts(dhash="2" * 16), alt="Image coming soon"),
            row("https://s.test/p/3", "https://s.test/img/grey.png", facts(dhash="3" * 16, flat=True)),
            row("https://s.test/p/4", "https://s.test/img/grey.png", facts(dhash="3" * 16, flat=True), location="Header"),
            row("https://s.test/p/5", "https://s.test/img/swatch.png", facts(dhash="4" * 16, flat=True, w=32, h=32)),
            row("https://s.test/p/6", "https://s.test/img/photo.jpg", facts(dhash="5" * 16))]
    found, _ = IP.findings(rows, [], {})
    got = {(p, e["qc_verdict"], tuple(e["signals"])) for p, _r, _u, _f, e in found}
    assert got == {("https://s.test/p/1", "needs_review", ("file name",)),
                   ("https://s.test/p/2", "needs_review", ("alt text",)),
                   ("https://s.test/p/3", "needs_review", ("one flat colour",))}


def _product_site(n_same=6, n_own=4, alts=True):
    """Template 1: n_same product pages showing one picture (at per-product addresses), n_own with their own photo;
    a header logo on every page."""
    rows, pages = [], []
    for i in range(n_same + n_own):
        p = f"https://s.test/p/{i}"
        pages.append(p)
        same = i < n_same
        rows.append(row(p, f"https://s.test/img/{i}.jpg",
                        facts(dhash=PH if same else f"{(i * 0x9E3779B97F4A7C15) & (2**64 - 1):016x}", sha=SHA if same else None),
                        alt=f"Product {i}" if alts else ""))
        rows.append(row(p, "https://s.test/logo.png", facts(dhash="f0f0f0f0f0f0f0f0", sha="cd" * 32), alt="Shop",
                        location="Header"))
    return rows, pages


def test_repeated_picture_is_needs_review_and_suggested():
    rows, pages = _product_site()
    found, sug = IP.findings(rows, [], _tpl(pages))
    rep = [f for f in found if f[1] == "IMG_REPEATED_PLACEHOLDER"]
    assert len(rep) == 6 and {e["qc_verdict"] for *_x, e in rep} == {"needs_review"}
    assert {u for _p, _r, u, _f, _e in rep} == {rep[0][2]}                    # one fix: the cluster's main address
    assert rep[0][4]["cluster_url_count"] == 6 and rep[0][4]["confidence"] == 0.7   # six different alt texts
    assert sug == [{"picture_key": "dhash:" + PH, "dhash": PH, "sha256": SHA, "example_url": rep[0][2], "width": 400, "height": 400, "pages": 6}]
    assert not [f for f in found if "logo" in f[2]]                           # header logo on every page: nothing


def test_near_identical_copies_are_one_picture():
    rows, pages = _product_site()
    for k, r in enumerate(rows):
        if r["facts"]["dhash"] == PH and k % 4 == 0:
            r["facts"] = dict(r["facts"], dhash=flip(PH, [k % 64]), sha256=None)   # recompressed copies
    found, sug = IP.findings(rows, [], _tpl(pages))
    assert len([f for f in found if f[1] == "IMG_REPEATED_PLACEHOLDER"]) == 6 and len(sug) == 1


@pytest.mark.parametrize("case", ["few_pages", "site_wide", "decoration", "intended", "small", "logo_name", "confirmed"])
def test_repeated_picture_exclusions(case):
    rows, pages = _product_site()
    tpl = _tpl(pages)
    registry = []
    if case == "few_pages":
        rows, pages = _product_site(n_same=4)
        tpl = _tpl(pages)
    elif case == "site_wide":                                                 # the same picture on 3 templates
        tpl = {p: (i % 3) + 1 for i, p in enumerate(pages)}
    elif case == "decoration":                                                # on every page of a 12-page template
        rows, pages = _product_site(n_same=12, n_own=0)
        tpl = _tpl(pages)
    elif case == "intended":
        registry = [entry("not_placeholder", dhash=PH)]
    elif case == "small":
        for r in rows:
            r["facts"] = dict(r["facts"], width=48, height=48)
    elif case == "logo_name":
        for r in rows:
            r["image"] = r["image"].replace("/img/", "/img/brand-logo-")
    elif case == "confirmed":
        registry = [entry(dhash=PH)]
    found, sug = IP.findings(rows, registry, tpl)
    assert not [f for f in found if f[1] == "IMG_REPEATED_PLACEHOLDER"] and sug == []
    if case == "confirmed":                                                   # reported once, as the confirmed default
        assert {(r, e["qc_verdict"]) for _p, r, _u, _f, e in found} == {("IMG_DEFAULT_PLACEHOLDER", "confirmed")}


def _one_address_site(alt):
    """Template 1, ten product pages, each with its own photo; six of them also show one picture from ONE address."""
    rows, pages = _product_site(n_same=0, n_own=10)
    for i, p in enumerate(pages[:6]):
        rows.append(row(p, "https://s.test/banner/sale.jpg", facts(dhash=PH, sha=SHA), alt=alt(i)))
    return rows, pages


def test_shared_banner_from_one_address_is_not_a_repeated_placeholder():
    """Owner decision: one picture served from a single address on every page that uses it, with one description,
    is a shared banner, not a placeholder: nothing reported, nothing suggested."""
    for alt in (lambda i: "Summer sale", lambda i: ""):
        rows, pages = _one_address_site(alt)
        found, sug = IP.findings(rows, [], _tpl(pages))
        assert not [f for f in found if f[1] == "IMG_REPEATED_PLACEHOLDER"] and sug == []


def test_one_address_picture_naming_different_products_is_still_reported():
    """The classic placeholder: /img/no-photo.jpg on many product pages, each alt text naming its own product."""
    rows, pages = _one_address_site(lambda i: f"Product {i}")
    found, sug = IP.findings(rows, [], _tpl(pages))
    rep = [f for f in found if f[1] == "IMG_REPEATED_PLACEHOLDER"]
    assert len(rep) == 6 and {e["confidence"] for *_x, e in rep} == {0.7} and len(sug) == 1
    assert rep[0][4]["cluster_url_count"] == 1
    rows, pages = _one_address_site(lambda i: ("Pan", "Pot")[i % 2])            # two descriptions: still a banner
    assert not [f for f in IP.findings(rows, [], _tpl(pages))[0] if f[1] == "IMG_REPEATED_PLACEHOLDER"]


def test_per_product_addresses_with_one_alt_are_still_reported():
    """The narrowing needs one address: the same picture at each product's own address stays a finding, whatever
    the alt texts say (here the same alt everywhere, as a default template writes it)."""
    rows, pages = _product_site(alts=False)
    rep = [f for f in IP.findings(rows, [], _tpl(pages))[0] if f[1] == "IMG_REPEATED_PLACEHOLDER"]
    assert len(rep) == 6 and rep[0][4]["cluster_url_count"] == 6


def test_same_alt_everywhere_gives_lower_confidence():
    rows, pages = _product_site(alts=False)
    found, _ = IP.findings(rows, [], _tpl(pages))
    assert {e["confidence"] for _p, r, _u, _f, e in found if r == "IMG_REPEATED_PLACEHOLDER"} == {0.55}


def test_not_decoded_images_raise_nothing_and_are_not_conclusive():
    rows = [row("https://s.test/p/1", "https://s.test/img/no-image.jpg", facts(state="TOO_LARGE")),
            row("https://s.test/p/2", "https://s.test/img/none.jpg", None)]
    found, sug = IP.findings(rows, [entry(image_url="https://s.test/img/none.jpg")], {})
    assert found == [] and sug == []
    assert IP.conclusive_images(rows) == {r: set() for r in IP.RULES}


def test_clean_validates_api_fields():
    assert IP.clean({"image_url": "https://s.test/a.jpg", "label": " No photo ", "threshold": 3}) == \
        {"image_url": "https://s.test/a.jpg", "label": "No photo", "threshold": 3}
    for bad in ({"label": "x"}, {"image_url": "file:///etc/passwd"}, {"sha256": "xyz"}, {"dhash": "12"},
                {"dhash": PH, "threshold": 11}, {"dhash": PH, "category": "weird"}, {"dhash": PH, "status": "done"},
                {"dhash": PH, "site_id": 3}):
        with pytest.raises(IP.RegistryError):
            IP.clean(bad)
    assert IP.clean({"enabled": False}, partial=True) == {"enabled": False}


# ------------------------------------------------------------------ registry in PostgreSQL and the API
def _pool(dsn):
    import asyncpg
    from qc6.db.pool import _init
    return asyncpg.create_pool(dsn, min_size=1, max_size=3, init=_init)


@pytest.fixture(scope="module")
def env(migrated):
    import asyncpg
    from qc6 import services

    async def seed():
        c = await asyncpg.connect(migrated)
        await c.execute("TRUNCATE workspaces CASCADE")
        await c.close()
        pool = await _pool(migrated)
        ws = await services.create_workspace(pool, "Shop", "owner@ph.test", "Owner")
        sid = await services.create_site(pool, ws["workspace_id"], "Shop", "https://shop.test", {})
        await services.add_member(pool, ws["workspace_id"], "viewer@ph.test", "Vee", "viewer")
        await services.create_workspace(pool, "Other", "owner@other-ph.test", "Oth")
        rid = await pool.fetchval("INSERT INTO runs (site_id, kind, status) VALUES ($1, 'coverage', 'completed') RETURNING id", sid)
        await pool.close()
        return sid, rid
    sid, rid = asyncio.run(seed())
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    with TestClient(app) as c:
        yield c, migrated, sid, rid


def test_suggestions_never_confirm_and_never_override_a_decision(env):
    _c, dsn, sid, rid = env

    async def go():
        pool = await _pool(dsn)
        try:
            await pool.execute("DELETE FROM image_placeholders WHERE site_id = $1", sid)
            s = [{"picture_key": "dhash:" + PH, "dhash": PH, "sha256": SHA, "example_url": "https://shop.test/img/1.jpg",
                  "width": 400, "height": 400, "pages": 6},
                 {"picture_key": "sha256:" + "cd" * 32, "dhash": "0" * 16, "sha256": "cd" * 32,
                  "example_url": "https://shop.test/img/b.jpg", "width": 80, "height": 80, "pages": 5}]
            await IP.save_suggestions(pool, sid, rid, s)
            await IP.save_suggestions(pool, sid, rid, s)                       # a second check: refreshed, not doubled
            reg = await IP.load_registry(pool, sid)
            assert [(e["status"], e["source"], e["pages_seen"]) for e in reg] == [("suggested", "suggested", 6),
                                                                                 ("suggested", "suggested", 5)]
            assert all(e["image_url"] is None and e["example_url"] for e in reg)   # an example is never a match key
            await pool.execute("UPDATE image_placeholders SET status = 'not_placeholder' WHERE site_id = $1 AND dhash = $2", sid, PH)
            await IP.save_suggestions(pool, sid, rid, [dict(s[1], picture_key="sha256:" + "ef" * 32, sha256="ef" * 32)])
            assert len(await IP.load_registry(pool, sid)) == 3          # another plain picture: its own suggestion
            await IP.save_suggestions(pool, sid, rid, [dict(s[0], pages=9)])
            e = next(x for x in await IP.load_registry(pool, sid) if x["dhash"] == PH)
            assert e["status"] == "not_placeholder" and e["pages_seen"] == 9
        finally:
            await pool.close()
    asyncio.run(go())


def test_registry_api(env):
    c, dsn, sid, rid = env
    base = f"/api/v2/sites/{sid}/image-placeholders"
    asyncio.run(_reset(dsn, sid))
    r = c.post(base, json={"dhash": PH, "label": "No photo", "category": "no_image", "threshold": 3}, headers=H)
    assert r.status_code == 200, r.text
    e = r.json()
    assert (e["status"], e["source"], e["threshold"], e["enabled"]) == ("confirmed", "manual", 3, True)
    assert c.post(base, json={"dhash": PH}, headers=H).status_code == 409
    assert c.post(base, json={"label": "nothing"}, headers=H).status_code == 400
    assert c.post(base, json={"image_url": "ftp://x/y.jpg"}, headers=H).status_code == 400
    r = c.patch(f"{base}/{e['id']}", json={"status": "not_placeholder", "enabled": False}, headers=H)
    assert r.status_code == 200 and (r.json()["status"], r.json()["enabled"]) == ("not_placeholder", False)
    assert c.patch(f"{base}/{e['id']}", json={}, headers=H).status_code == 400
    assert c.patch(f"{base}/999999", json={"label": "x"}, headers=H).status_code == 404
    lst = c.get(base).json()
    assert [x["id"] for x in lst["entries"]] == [e["id"]] and lst["can_edit"] is True and "suggested" in lst["statuses"]
    viewer = {**H, "X-QC-User": "viewer@ph.test"}
    assert c.get(base, headers=viewer).status_code == 200
    assert c.post(base, json={"dhash": "2" * 16}, headers=viewer).status_code == 403
    assert c.delete(f"{base}/{e['id']}", headers=viewer).status_code == 403
    stranger = {**H, "X-QC-User": "owner@other-ph.test"}
    assert c.get(base, headers=stranger).status_code == 404
    assert c.patch(f"{base}/{e['id']}", json={"label": "x"}, headers=stranger).status_code == 404
    assert c.delete(f"{base}/{e['id']}", headers=H).json() == {"deleted": e["id"]}
    assert c.get(base).json()["entries"] == []


def test_adding_by_address_takes_the_fingerprint_from_the_latest_check(env, tmp_path, monkeypatch):
    """Nothing is downloaded: the facts come from the site's latest completed check's crawl database."""
    import json
    import sqlite3
    from qc6.settings import settings
    c, dsn, sid, rid = env
    asyncio.run(_reset(dsn, sid))
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    os.makedirs(tmp_path / "runs" / str(rid))
    db = sqlite3.connect(tmp_path / "runs" / str(rid) / "coverage.db")
    db.execute("CREATE TABLE on_page_image_validation_cache (job_id TEXT, normalized_url TEXT, image_facts TEXT)")
    db.execute("INSERT INTO on_page_image_validation_cache VALUES (?, ?, ?)",
               (f"RUN{rid}", "https://shop.test/img/none.jpg", json.dumps(facts(w=300, h=200))))
    db.commit()
    db.close()
    r = c.post(f"/api/v2/sites/{sid}/image-placeholders", json={"image_url": "https://shop.test/img/none.jpg"}, headers=H)
    assert r.status_code == 200, r.text
    e = r.json()
    assert (e["sha256"], e["dhash"], e["width"], e["height"]) == (SHA, PH, 300, 200)
    r = c.post(f"/api/v2/sites/{sid}/image-placeholders", json={"image_url": "https://shop.test/img/unknown.jpg"}, headers=H)
    assert r.status_code == 200 and r.json()["sha256"] is None and r.json()["image_url"].endswith("unknown.jpg")


async def _reset(dsn, sid):
    pool = await _pool(dsn)
    await pool.execute("DELETE FROM image_placeholders WHERE site_id = $1", sid)
    await pool.close()


# ------------------------------------------------------------------ a real check through execute_run
def _shop(state):
    """A local shop: /p/1-6 of one template. state['same'] -> products show one picture at their own addresses;
    otherwise each has its own photo. A header logo on every page."""
    import http.server
    import io
    import socketserver
    import threading
    from PIL import Image, ImageDraw

    def enc(im):
        b = io.BytesIO()
        im.save(b, "JPEG", quality=88)
        return b.getvalue()

    def pic(seed):
        im = Image.linear_gradient("L").rotate(seed * 37).resize((400, 400)).convert("RGB")
        d = ImageDraw.Draw(im)
        for i in range(6):
            x, y = (seed * 53 + i * 97) % 400, (seed * 29 + i * 61) % 400
            d.ellipse([x, y, x + 130, y + 130], fill=((seed * 70 + i * 40) % 256, (seed * 30 + i * 80) % 256, (i * 50) % 256))
        return enc(im)
    same, own, logo = pic(99), {n: pic(n) for n in range(1, 7)}, pic(50)

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            p = self.path
            if p.startswith("/p/"):
                n = p[3:]
                body = (f'<html lang="en"><head><title>Chair {n} - shop</title></head><body><header><img src="/img/logo.jpg" '
                        f'alt="Shop" width="400" height="400"></header><main><h1>Chair {n}</h1><img src="/img/c{n}.jpg" '
                        f'alt="Chair {n}" width="400" height="400"></main></body></html>').encode()
                return self._send(200, "text/html", body)
            if p == "/img/logo.jpg":
                return self._send(200, "image/jpeg", logo)
            if p.startswith("/img/c"):
                return self._send(200, "image/jpeg", same if state["same"] else own[int(p[6:-4])])
            return self._send(404, "text/plain", b"no")

        def _send(self, code, ct, body):
            self.send_response(code)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
    srv = S(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


def test_real_check_finds_suggests_and_a_failed_step_judges_nothing(migrated, tmp_path, monkeypatch):
    from qc6 import services
    from qc6.settings import settings
    from qc6.workers.runner import execute_run
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    state = {"same": True}
    srv, base = _shop(state)

    async def go():
        import asyncpg
        c = await asyncpg.connect(migrated)
        await c.execute("TRUNCATE workspaces CASCADE")
        await c.close()
        pool = await _pool(migrated)
        try:
            ws = await services.create_workspace(pool, "Shop", "owner@run-ph.test", "Owner")
            sid = await services.create_site(pool, ws["workspace_id"], "Shop", base, {"rate_rps": 30})
            urls = [f"{base}/p/{n}" for n in range(1, 7)]

            async def check():
                rid = await services.start_run(pool, sid, "coverage", {"urls": urls})
                await execute_run(pool, rid)
                assert await pool.fetchval("SELECT status FROM runs WHERE id = $1", rid) == "completed"
                return rid

            async def placeholder_rows(rid):
                return await pool.fetch("""SELECT f.rule, f.subject, f.status, count(fd.*) AS n,
                                                  min(fd.evidence->>'qc_verdict') AS verdict
                                             FROM fixes f LEFT JOIN findings fd ON fd.fix_id = f.id AND fd.run_id = $2
                                            WHERE f.site_id = $1 AND f.rule LIKE 'IMG_%PLACEHOLDER' GROUP BY f.id""", sid, rid)
            rid = await check()
            got = await placeholder_rows(rid)
            assert [(r["rule"], r["status"], r["n"], r["verdict"]) for r in got] == \
                [("IMG_REPEATED_PLACEHOLDER", "open", 6, "needs_review")]
            assert got[0]["subject"] == f"{base}/img/c1.jpg"
            reg = await IP.load_registry(pool, sid)
            assert [(e["status"], e["pages_seen"], e["image_url"]) for e in reg] == [("suggested", 6, None)]

            async def broken(*a, **k):
                raise RuntimeError("registry unavailable")
            monkeypatch.setattr(IP, "save_suggestions", broken)
            state["same"] = False                      # if this check judged the rule, the fix would be verified
            rid = await check()
            got = await placeholder_rows(rid)
            assert [(r["rule"], r["status"], r["n"]) for r in got] == [("IMG_REPEATED_PLACEHOLDER", "open", 0)]

            monkeypatch.undo()
            monkeypatch.setattr(settings, "data_dir", str(tmp_path))
            rid = await check()                        # the step works again: the pictures differ now -> verified
            got = await placeholder_rows(rid)
            assert [(r["rule"], r["status"], r["n"]) for r in got] == [("IMG_REPEATED_PLACEHOLDER", "verified", 0)]
        finally:
            await pool.close()
    try:
        asyncio.run(go())
    finally:
        srv.shutdown()
