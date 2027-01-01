import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";

/* WI-6: the Components screen shows each component's status counts, the separate component score (or says nothing was
   decided), price consistency and the finance flags, and saves YAML definitions through the API. */
vi.mock("../../main", () => ({ go: vi.fn() }));
vi.mock("../../motion", () => ({ useViewMotion: () => ({ current: null }), countTo: () => {}, flash: () => {}, slideIn: () => {} }));

const zero = { PRESENT: 0, NOT_PRESENT: 0, BROKEN: 0, DATA_MISMATCH: 0, NOT_VERIFIED: 0, NOT_APPLICABLE: 0, UNKNOWN: 0,
  FIXED_PENDING_RETEST: 0, VERIFIED_FIXED: 0 };
let score: number | null = 75;
const saved: string[] = [];
let phone: Record<string, number> | null = null;
const patches: Record<string, unknown>[] = [];
let refuse = false;
vi.mock("../../api", async (orig) => {
  const real = await orig<typeof import("../../api")>();
  return { ...real, api: { ...real.api,
    wiStatus: async () => ({ run_id: 9, score: { version: "wi-1.0", score, areas_without_evidence: [] }, components: [
      { key: "price_block", label: "price_block", type: "price", expectation: "required", priority: "P1", owner_team: null, defined: true,
        pages: 4, sampled: 4, client_only: 0, hidden: 0, counts: { ...zero, PRESENT: 3, DATA_MISMATCH: 1 }, phone }] }),
    wiPricing: async () => ({ run_id: 9, total_mismatches: 1, sources: { ssr: "Server HTML", jsonld: "Structured data (Offer)" },
      components: { price_block: { consistent: 2, mismatch: 1, not_compared: 1 } },
      mismatches: [{ component: "price_block", url: "https://shop.test/p/2", amounts: { ssr: "1002", jsonld: "1200" }, compared: 2 }] }),
    wiFinance: async () => ({ run_id: 9, components: [{ component: "finance_offer", auto_lead: { YES: 1, NO: 1, UNKNOWN: 1 },
      unknown_why: { "The configured signal was not observed on this page": 1 }, pages_with_plans: 1 }] }),
    wiData: async () => ({ run_id: 9, total_pages: 1, labels: { emi_amount: "EMI amount", tenure_months: "Tenure (months)" },
      sources: { ssr: "Server HTML", hydrated: "Page after scripts" },
      components: [{ component: "finance_offer", pages: 4, auto: true, pages_with_mismatch: 1, pages_missing_values: 0,
        values_read: { emi_amount: 4, tenure_months: 3 }, checks: { emi_arithmetic: { ok: 2, mismatch: 1, not_checked: 1 } } }],
      pages: [{ component: "finance_offer", url: "https://shop.test/p/3", status: "DATA_MISMATCH", auto: true,
        summary: "EMI 3000 × 12 months, at 0%", plans: [], missing: [],
        problems: ["EMI 3000 doesn't fit price 30000, 12 months, 0% a year: calculated 2500 (no interest)"] }] }),
    wiComponentsText: async () => "[]\n",
    saveWiComponents: async (_sid: number, text: string) => { saved.push(text); return { components: [{}] }; },
    patchSite: async (_sid: number, b: Record<string, unknown>) => {
      if (refuse) throw new real.ApiError(403, "Not allowed", "Only editors can change site settings.");
      patches.push(b); return {};
    },
  } };
});

const { ComponentsView } = await import("../Components");
const { ToastProvider } = await import("../../ui");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const site = { id: 3, name: "shop.test", base_url: "https://shop.test", primary_host: "shop.test", settings: {} };
const wrap = (n: ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ToastProvider>{n}</ToastProvider></QueryClientProvider>);

afterEach(cleanup);

describe("Components screen", () => {
  it("shows statuses, the separate score, prices and finance flags", async () => {
    score = 75;
    wrap(<ComponentsView site={site as never} />);
    expect(await screen.findByText("75 / 100")).toBeTruthy();
    expect(screen.getByText(/separate from the SEO score/)).toBeTruthy();
    expect(await screen.findByText(/2 consistent, 1 mismatched, 1 not compared/)).toBeTruthy();
    expect(screen.getByText("Server HTML: 1002 · Structured data (Offer): 1200")).toBeTruthy();
    expect(await screen.findByText(/auto-lead yes 1, no 1, unknown 1/)).toBeTruthy();
  });

  it("shows the values read inside components and the checks on them (WI-9)", async () => {
    score = 75;
    wrap(<ComponentsView site={site as never} />);
    expect(await screen.findByText("Values inside components")).toBeTruthy();
    expect(screen.getByText(/EMI amount on 4, Tenure \(months\) on 3/)).toBeTruthy();
    expect(screen.getByText("1 with values that don't agree")).toBeTruthy();
    expect(screen.getByText(/EMI fits price, tenure and rate: 2 passed, 1 mismatched, 1 not checked/)).toBeTruthy();
    expect(screen.getByText("EMI 3000 × 12 months, at 0%")).toBeTruthy();
    expect(screen.getByText(/calculated 2500 \(no interest\)/)).toBeTruthy();
  });

  it("says when nothing was decided instead of showing a score", async () => {
    score = null;
    wrap(<ComponentsView site={site as never} />);
    expect(await screen.findByText(/not scored yet/)).toBeTruthy();
  });

  it("shows the phone column only when the check read pages on a phone (WI-8)", async () => {
    score = 75;
    phone = null;
    wrap(<ComponentsView site={site as never} />);
    await screen.findByText("75 / 100");
    expect(screen.queryByRole("columnheader", { name: /On a phone/ })).toBeNull();
    cleanup();
    phone = { NOT_PRESENT: 2, NOT_VERIFIED: 1, PRESENT: 1 };
    wrap(<ComponentsView site={site as never} />);
    expect(await screen.findByRole("columnheader", { name: /On a phone/ })).toBeTruthy();
    expect(screen.getByText("2 with a problem")).toBeTruthy();
    expect(screen.getByText(/1 not verified/)).toBeTruthy();
    expect(screen.getByText(/of 4/)).toBeTruthy();
    phone = null;
  });

  it("turns the phone view and screenshots on at once, and puts a box back when not saved (WI-8)", async () => {
    refuse = false;
    wrap(<ComponentsView site={{ ...site, settings: { wi_screenshots: true } } as never} />);
    const ph = await screen.findByLabelText(/phone screen/) as HTMLInputElement;
    const sh = screen.getByLabelText(/Keep screenshots/) as HTMLInputElement;
    expect(ph.checked).toBe(false);
    expect(sh.checked).toBe(true);
    fireEvent.click(ph);
    expect(ph.checked).toBe(true);                         // follows the click before the server answers
    expect(await screen.findByText(/Phone view on from the next check/)).toBeTruthy();
    expect(patches[patches.length - 1]).toEqual({ wi_phone: true });
    refuse = true;
    fireEvent.click(sh);
    expect(await screen.findByText("Only editors can change site settings.")).toBeTruthy();
    expect(sh.checked).toBe(true);                         // not saved: back as it was
    refuse = false;
  });

  it("opens the editor with an example when nothing is defined, and saves the text", async () => {
    wrap(<ComponentsView site={site as never} />);
    fireEvent.click(await screen.findByRole("button", { name: "Edit definitions" }));
    const box = await screen.findByLabelText("Component definitions") as HTMLTextAreaElement;
    expect(box.value).toContain("key: price_block");
    fireEvent.change(box, { target: { value: "- key: gallery\n  type: gallery\n  selectors: ['.g']\n" } });
    fireEvent.click(screen.getByRole("button", { name: "Save definitions" }));
    expect(await screen.findByText(/1 component definition saved/)).toBeTruthy();
    expect(saved[saved.length - 1]).toContain("key: gallery");
  });
});
