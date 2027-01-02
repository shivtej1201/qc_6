"""Image QC's cropped preview in a real browser: the drawer cuts the image out of the visit's screenshot on a canvas and
outlines it. The check's Image QC answer and the screenshot are replaced (page.route) with a known picture: a 1366 x 1536
desktop screenshot at pixel ratio 2 (2732 x 3072), white, with a blue block where the finding says the image is."""
import asyncio
import io
import json
import os

import pytest

from test_e2e_ui import WEB_DIST, app_url  # noqa: F401  (shared seeded app fixture)

pytestmark = pytest.mark.skipif(not os.path.isdir(WEB_DIST), reason="web app not built (cd web && npm run build)")
X, Y, W, H, MARGIN, DPR = 100, 200, 300, 150, 24, 2


def _shot() -> bytes:
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (1366 * DPR, 1536 * DPR), "white")
    ImageDraw.Draw(im).rectangle([X * DPR, Y * DPR, (X + W) * DPR - 1, (Y + H) * DPR - 1], fill=(0, 0, 255))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _answer(position, box):
    ev = {"qc_verdict": "confirmed", "confidence": 0.9, "device": "desktop", "screenshot": "crop-test.png",
          "position": position, "box": box, "value": "stretched"}
    item = {"fix_id": 1, "rule": "IMG_DISTORTED", "image": "https://shop.test/a.jpg", "image_key": "url:a", "title": "IMG_DISTORTED",
            "severity": "medium", "status": "open", "verdict": "confirmed", "confidence": 0.9, "pages": 1, "findings_confirmed": 1,
            "findings_needs_review": 0, "example_page": "https://shop.test/p/1", "reason": "stretched", "evidence": ev,
            "decision": None, "decision_note": "", "decided_at": None}
    return {"run_id": 1, "rules": [{"rule": "IMG_DISTORTED", "images": 1}], "totals": {"images": 1, "confirmed": 1,
            "needs_review": 0, "needs_review_undecided": 0}, "items": [item], "items_total": 1, "items_shown": 1,
            "headline": "1 image problem", "decisions": [], "can_edit": False, "notes": None}


def _fulfil(body: str):
    """A route handler with one parameter (Playwright passes the request too to a handler that takes two)."""
    async def handler(route):
        await route.fulfill(status=200, content_type="application/json", body=body)
    return handler


def test_the_drawer_cuts_the_image_out_of_the_screenshot(app_url):  # noqa: F811
    from playwright.async_api import async_playwright
    png = _shot()

    async def go():
        out = {}
        async with async_playwright() as p:
            b = await p.chromium.launch()
            for name, position in (("inside", [X, Y]), ("below", [X, 4000])):
                ctx = await b.new_context(viewport={"width": 1366, "height": 900})
                page = await ctx.new_page()
                errors = []
                page.on("pageerror", lambda e, errors=errors: errors.append(str(e)))
                answer = _fulfil(json.dumps(_answer(position, [W, H])))
                await page.route("**/api/v2/sites/*/image-qc?*", answer)
                await page.route("**/api/v2/sites/*/image-qc", answer)
                await page.route("**/api/v2/objects/crop-test.png", lambda r: r.fulfill(status=200, content_type="image/png", body=png))
                await page.goto(f"{app_url}/#/links?d=images")
                await page.get_by_role("button", name="Details").click()
                if name == "inside":
                    c = page.locator("canvas.shot-crop")
                    await c.wait_for()
                    await page.wait_for_timeout(300)
                    m, w, h, k = MARGIN * DPR, W * DPR, H * DPR, 12      # k: far enough in to miss the outline
                    probes = {"centre": (m + w // 2, m + h // 2), "margin": (5, 5),
                              "in_left": (m + k, m + h // 2), "out_left": (m - k, m + h // 2),
                              "in_right": (m + w - k, m + h // 2), "out_right": (m + w + k, m + h // 2),
                              "in_top": (m + w // 2, m + k), "out_top": (m + w // 2, m - k),
                              "in_bottom": (m + w // 2, m + h - k), "out_bottom": (m + w // 2, m + h + k),
                              "edge": (m, m + h // 2)}
                    out[name] = await c.evaluate("""(c, probes) => {
                        const g = c.getContext('2d'), px = ([x, y]) => Array.from(g.getImageData(x, y, 1, 1).data.slice(0, 3));
                        return { w: c.width, h: c.height, shown: c.getBoundingClientRect().width > 0,
                                 px: Object.fromEntries(Object.entries(probes).map(([k, v]) => [k, px(v)])) };
                    }""", probes)
                else:
                    await page.get_by_text("further down the page than the screenshot shows").wait_for()
                    out[name] = {"whole": await page.locator("img.shot").count()}
                out[name]["errors"] = errors
                await ctx.close()
            await b.close()
        return out

    out = asyncio.run(go())
    inside = out["inside"]
    assert (inside["w"], inside["h"]) == ((W + 2 * MARGIN) * DPR, (H + 2 * MARGIN) * DPR) and inside["shown"], inside
    px = inside["px"]
    for k in ("centre", "in_left", "in_right", "in_top", "in_bottom"):
        assert px[k] == [0, 0, 255], (k, inside)              # the image itself, from the screenshot
    for k in ("margin", "out_left", "out_right", "out_top", "out_bottom"):
        assert px[k] == [255, 255, 255], (k, inside)          # the page around it
    r, g, bl = px["edge"]
    assert r > 150 and g < 100 and bl < 100, inside            # the outline on the image's edge (the critical colour)
    assert out["below"]["whole"] == 1                          # below the screenshot: the whole screenshot is shown
    assert not inside["errors"] and not out["below"]["errors"], out
