import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";

/* UI-1 reference screens with the API mocked: Problems (pages of 50, the 100 cap said out loud, owners named) and
   the Command Center (the five score areas read from the stored breakdown, the trend only with two checks). */
vi.mock("../../main", () => ({ go: vi.fn() }));
vi.mock("../../motion", () => ({ useViewMotion: () => ({ current: null }), countTo: () => {}, flash: () => {}, slideIn: () => {} }));

let total = 130;                           // problems the server has for the view
let returned = 100;                        // rows the list endpoint gives back (it caps at 100)
let insights: any = null;
let flow: any[] = [];

const fix = (i: number) => ({ id: i, rule: "R", severity: "high", dimension: "technical", scope: "page", title: `Problem ${i}`,
  status: "open", pages_affected: 2, regressed: false, owner_name: i === 1 ? "Asha Rao" : null, source: "crawl",
  texts: { title: "t", why: `why ${i}`, fix: "f", verify: "v" }, updated_at: "", seo_status: i === 1 ? "FAIL" : null });

vi.mock("../../api", async (orig) => {
  const real = await orig<typeof import("../../api")>();
  return {
    ...real,
    api: {
      ...real.api,
      fixes: async (_sid: number, _view: string, q: string) => ({
        fixes: Array.from({ length: q ? 3 : returned }, (_, i) => fix(i + 1)),
        counts: { needs: total, verify: 0, verified: 0, all: total }, categories: [], seo_states: ["FAIL", "PASS"] }),
      members: async () => ({ members: [] }),
      today: async () => ({ greeting: "Hello, Asha", lede: "Two things need you.", cards: [], score: 81.6, trend: [], checked: "Every page.",
        last_run: null, fixes: { open: 3, waiting: 1, verified: 2 }, site: { id: 1 },
        kpis: { open_by_severity: { critical: 0, high: 1, medium: 0, low: 0 }, pages: 40, visited: 0, journeys: { total: 0, passed: 0 }, score_change: null },
        flow }),
      insights: async () => insights,
      opportunities: async () => ({ pages: [], buckets: [] }),
    },
  };
});

const { FixesView } = await import("../Fixes");
const { TodayView } = await import("../Today");
const { ToastProvider } = await import("../../ui");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const wrap = (n: ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ToastProvider>{n}</ToastProvider></QueryClientProvider>);
const site = { id: 1, name: "Shop", base_url: "https://shop.example", primary_host: "shop.example", settings: {} } as any;

beforeEach(() => { total = 130; returned = 100; insights = null; flow = []; });
afterEach(cleanup);

describe("Problems", () => {
  const rows = () => screen.getAllByRole("row").filter((r) => r.hasAttribute("data-fix"));

  it("shows 50 rows a page and pages through the 100 the server returned", async () => {
    wrap(<FixesView site={site} params={new URLSearchParams()} />);
    await screen.findByText("Problem 1");
    expect(rows()).toHaveLength(50);
    const pager = screen.getByRole("navigation", { name: "Pages of results" });
    expect(within(pager).getByText("1–50 of 100")).toBeTruthy();
    await userEvent.click(within(pager).getByRole("button", { name: "Next" }));
    expect(rows()).toHaveLength(50);
    expect(screen.getByText("Problem 51")).toBeTruthy();
    expect(screen.queryByText("Problem 1")).toBeNull();
    expect(within(pager).getByRole("button", { name: "Next" }).hasAttribute("disabled")).toBe(true);
  });
  it("says when the list is capped, with the true total", async () => {
    wrap(<FixesView site={site} params={new URLSearchParams()} />);
    expect(await screen.findByText("Showing the worst 100 of 130. Search or filter to reach the rest.")).toBeTruthy();
  });
  it("no pager and no cap note for a short list", async () => {
    returned = 12; total = 12;
    wrap(<FixesView site={site} params={new URLSearchParams()} />);
    await screen.findByText("Problem 12");
    expect(rows()).toHaveLength(12);
    expect(screen.queryByRole("navigation", { name: "Pages of results" })).toBeNull();
    expect(screen.queryByText(/Showing the worst/)).toBeNull();
  });
  it("names the owner or says Unassigned, and shows status and SEO status in one badge", async () => {
    wrap(<FixesView site={site} params={new URLSearchParams()} />);
    const first = (await screen.findByText("Problem 1")).closest("tr")!;
    expect(within(first).getByText("Asha Rao")).toBeTruthy();
    const line = first.querySelector(".status-line")!;
    expect(line.children.length).toBe(1);                   // UI-3: one badge carries both facts
    expect(line.textContent).toMatch(/^Open·SEO fail$/);
    expect(within(screen.getByText("Problem 2").closest("tr")!).getByText("Unassigned")).toBeTruthy();
  });
  it("keeps the List / Board and view buttons as pressed toggles", async () => {
    wrap(<FixesView site={site} params={new URLSearchParams()} />);
    await screen.findByText("Problem 1");
    expect(screen.getByRole("button", { name: "List" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "Board" }).getAttribute("aria-pressed")).toBe("false");
    expect(screen.getByRole("button", { name: "Needs you · 130" }).getAttribute("aria-pressed")).toBe("true");
  });
});

describe("Command Center", () => {
  const dims = (scores: Record<string, number>) => ({ formula: "qcv6-health-2.0", pages_total: 40, dimensions: Object.fromEntries(
    Object.entries(scores).map(([k, v]) => [k, { score: v, weight: ({ technical: 0.35, links: 0.25, content: 0.2, performance: 0.1, security: 0.1 } as any)[k],
      points_lost: 0, capped: false, fixes: 0, top: [], other: { fixes: 0, points: 0 } }])) });

  it("titles the screen Command Center and keeps the greeting in the lede", async () => {
    wrap(<TodayView site={site} params={new URLSearchParams()} />);
    expect(await screen.findByRole("heading", { level: 1, name: "Command Center" })).toBeTruthy();
    expect(screen.getByText("Hello, Asha. Two things need you.")).toBeTruthy();
  });
  it("shows the five areas in the fixed order with their weights, as stored", async () => {
    insights = { score: { points: [], explain: dims({ security: 90, links: 70, technical: 64.4, content: 88, performance: 50 }) } };
    wrap(<TodayView site={site} params={new URLSearchParams()} />);
    const list = await screen.findByRole("list", { name: "Health by area" });
    const items = within(list).getAllByRole("listitem").map((li) => li.textContent);
    expect(items).toEqual(["Technical64 · 35%", "Links70 · 25%", "Content88 · 20%", "Performance50 · 10%", "Security90 · 10%"]);
  });
  it("falls back to the latest check's stored scores, and shows nothing when there are none", async () => {
    insights = { score: { points: [{ run_id: 1, at: "", score: 80, dimensions: { technical: 80, links: 81, content: 82, performance: 83, security: 84 } }], explain: null } };
    wrap(<TodayView site={site} params={new URLSearchParams()} />);
    const list = await screen.findByRole("list", { name: "Health by area" });
    expect(within(list).getAllByRole("listitem")[0].textContent).toBe("Technical80");
    cleanup();
    insights = null;
    wrap(<TodayView site={site} params={new URLSearchParams()} />);
    await screen.findByRole("heading", { level: 1, name: "Command Center" });
    expect(screen.queryByRole("list", { name: "Health by area" })).toBeNull();
  });
  it("draws the fix trend only from two checks on", async () => {
    flow = [{ run_id: 1, at: "2026-12-01T00:00:00Z", new: 3, verified: 0, regressed: 0 }];
    wrap(<TodayView site={site} params={new URLSearchParams()} />);
    expect(await screen.findByText("The trend appears after the next check.")).toBeTruthy();
  });
});
