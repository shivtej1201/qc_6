import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { MARGIN, cropRect } from "../imageCrop";

/* Image QC: the cropped preview of one image, cut from the visit's existing screenshot (no new file). */
describe("cropRect", () => {
  it("cuts the image and the page around it, in the screenshot's own pixels", () => {
    // desktop, pixel ratio 1: the screenshot is 1366 x 1536 (two screens)
    expect(cropRect([100, 200], [300, 150], "desktop", 1366, 1536)).toEqual({
      ok: true, sx: 100 - MARGIN, sy: 200 - MARGIN, sw: 300 + 2 * MARGIN, sh: 150 + 2 * MARGIN,
      mark: { x: MARGIN, y: MARGIN, w: 300, h: 150 }, partly: false });
  });

  it("scales by the phone's pixel ratio", () => {
    const c = cropRect([10, 400], [200, 100], "mobile", 412 * 3, 915 * 2 * 3);      // a 3x screenshot
    expect(c).toMatchObject({ ok: true, sx: 0, sy: (400 - MARGIN) * 3, mark: { x: 30, y: MARGIN * 3, w: 600, h: 300 } });
  });

  it("clips at the screenshot's edges and says the image goes on", () => {
    const c = cropRect([1300, 1500], [200, 100], "desktop", 1366, 1536);
    expect(c).toMatchObject({ ok: true, sx: 1300 - MARGIN, sy: 1500 - MARGIN, sw: 1366 - 1300 + MARGIN, sh: 1536 - 1500 + MARGIN, partly: true });
  });

  it("says why when it can't cut the image", () => {
    expect(cropRect([10, 2000], [100, 100], "desktop", 1366, 1536)).toEqual({ ok: false,
      why: "The image is further down the page than the screenshot shows (the top 1536 px)." });
    expect(cropRect(null, [100, 100], "desktop", 1366, 1536)).toMatchObject({ ok: false, why: expect.stringMatching(/where the image is/) });
    expect(cropRect([1, 1], [0, 100], "desktop", 1366, 1536)).toMatchObject({ ok: false });
    expect(cropRect([1, 1], [100, 100], "tablet", 1366, 1536)).toMatchObject({ ok: false, why: expect.stringMatching(/which screen/) });
    expect(cropRect([1, 1], [100, 100], "desktop", 0, 0)).toMatchObject({ ok: false, why: "The screenshot could not be read." });
  });
});

vi.mock("../../main", () => ({ go: vi.fn() }));
vi.mock("../../motion", () => ({ useViewMotion: () => ({ current: null }), countTo: () => {}, flash: () => {}, slideIn: () => {} }));
let evidence: Record<string, unknown> = {};
vi.mock("../../api", async (orig) => {
  const real = await orig<typeof import("../../api")>();
  return { ...real, api: { ...real.api,
    imageQc: async () => ({ run_id: 7, rules: [{ rule: "IMG_DISTORTED", images: 1 }],
      totals: { images: 1, confirmed: 1, needs_review: 0, needs_review_undecided: 0 }, items_total: 1, items_shown: 1,
      items: [{ fix_id: 1, rule: "IMG_DISTORTED", image: "https://shop.test/a.jpg", image_key: "url:a", title: "IMG_DISTORTED",
        severity: "medium", status: "open", verdict: "confirmed", confidence: 0.9, pages: 1, findings_confirmed: 1,
        findings_needs_review: 0, example_page: "https://shop.test/p/1", reason: "stretched", evidence, decision: null,
        decision_note: "", decided_at: null }],
      headline: "1 image problem", decisions: [], can_edit: false, notes: null }),
  } };
});

/* jsdom loads no pictures: a stand-in Image that "loads" a 1366 x 1536 screenshot */
class FakeImage {
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  naturalWidth = 1366;
  naturalHeight = 1536;
  set src(_v: string) { setTimeout(() => this.onload?.(), 0); }
}
const { ImageQcPanel } = await import("../ImageQc");
const { ToastProvider } = await import("../../ui");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const site = { id: 3, name: "shop.test", base_url: "https://shop.test", primary_host: "shop.test", settings: {} };
const wrap = (n: ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ToastProvider>{n}</ToastProvider></QueryClientProvider>);
const open = async () => { fireEvent.click(await screen.findByRole("button", { name: "Details" })); };

beforeEach(() => { vi.stubGlobal("Image", FakeImage); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("the drawer's preview", () => {
  it("shows the image cut from the screenshot, outlined", async () => {
    evidence = { screenshot: "visit-1.jpg", device: "desktop", position: [100, 200], box: [300, 150], value: "x" };
    wrap(<ImageQcPanel site={site as never} />);
    await open();
    const c = await screen.findByRole("img", { name: /The image on https:\/\/shop.test\/p\/1, outlined/ });
    expect(c.tagName).toBe("CANVAS");
    expect([c.getAttribute("width"), c.getAttribute("height")]).toEqual([String(300 + 2 * MARGIN), String(150 + 2 * MARGIN)]);
    expect(screen.getByText(/cut from the visit's screenshot of the top of the page/).textContent).toContain("(desktop)");
    expect(screen.getByRole("link", { name: "Whole screenshot" }).getAttribute("href")).toContain("visit-1.jpg");
  });

  it("says when the image is below the screenshot and shows the whole screenshot", async () => {
    evidence = { screenshot: "visit-1.jpg", device: "desktop", position: [100, 4000], box: [300, 150] };
    wrap(<ImageQcPanel site={site as never} />);
    await open();
    expect(await screen.findByText(/further down the page than the screenshot shows \(the top 1536 px\)/)).toBeTruthy();
    expect(screen.getByRole("img", { name: "Screenshot of https://shop.test/p/1" }).tagName).toBe("IMG");
  });

  it("shows the whole screenshot, with no note, for a rule that records no place", async () => {
    evidence = { screenshot: "visit-1.jpg", value: "placeholder" };
    wrap(<ImageQcPanel site={site as never} />);
    await open();
    expect((await screen.findByRole("img", { name: "Screenshot of https://shop.test/p/1" })).tagName).toBe("IMG");
    expect(screen.queryByText(/The whole screenshot/)).toBeNull();
  });
});
