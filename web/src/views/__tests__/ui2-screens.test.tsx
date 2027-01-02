import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";

/* UI-2 screens with the API mocked: Health & trends (one row per area, three costliest fixes, "+N more"), the SEO report
   (one Download menu, same addresses; a stacked bar per element with a legend), Live's durations. */
vi.mock("../../main", () => ({ go: vi.fn() }));
vi.mock("../../motion", () => ({ useViewMotion: () => ({ current: null }), countTo: () => {}, flash: () => {}, slideIn: () => {} }));

const top = (n: number, dim: string) => Array.from({ length: n }, (_, i) => ({ fix_id: 100 + i, rule: "R", title: `${dim} fix ${i + 1}`,
  severity: "high", pages_affected: 10 - i, points: 5 - i, counts: { count_method: "measured", pages_found: 10 - i, pages_checked: null } }));
const dim = (score: number, weight: number, n: number, other = 0) => ({ score, weight, fixes: n + other, points_lost: 100 - score, capped: false,
  top: top(n, String(score)), other: { fixes: other, points: other ? 1.5 : 0 } });

const insights = {
  runs_considered: 2, headlines: [],
  score: { basis: "2 checks", points: [{ run_id: 1, at: "2026-12-01T00:00:00Z", score: 70, formula: "qcv6-health-2.0", dimensions: {} },
    { run_id: 2, at: "2026-12-08T00:00:00Z", score: 72, formula: "qcv6-health-2.0", dimensions: {} }],
    dimension_change: {},
    explain: { pages_total: 40, dimensions: { security: dim(90, 0.1, 1), links: dim(70, 0.25, 0), technical: dim(64, 0.35, 5, 4), content: dim(88, 0.2, 2), performance: dim(50, 0.1, 3) } } },
  fix_flow: { basis: "b", runs: [] }, backlog: { by_severity: [], unowned: 0, basis: "b" },
  time_to_verify: { count: 0, median_days: {}, median_hours: {}, basis: "b" },
  visits: { total: 0, by_status: {}, reasons: [], basis: "b" }, page_types: { basis: "b", items: [] }, vitals: { basis: "b", items: [] },
  crawl: { basis: "b", status_mix: {}, pages_by_run: [] }, owners: { basis: "b", items: [] }, journeys: { basis: "b", items: [] },
  regressions: { basis: "b", items: [] },
};
const counts = (f: number, w: number, nt: number, p: number, na: number) => ({ FAIL: f, WARNING: w, NOT_TESTED: nt, PASS: p, NOT_APPLICABLE: na });
const summary = {
  check: { id: 7, status: "completed", finished_at: "2026-12-08T00:00:00Z", score: 72, spot: false, record: { whole: true } },
  coverage: { recorded: true, pages: 40, pages_with_answer: 40, pages_extracted: 38 }, issue_count: 0, top_issues: [],
  categories: [{ key: "title", label: "Title", counts: counts(4, 6, 0, 30, 0) }, { key: "images", label: "Images", counts: counts(0, 0, 2, 20, 18) }],
};

vi.mock("../../api", async (orig) => {
  const real = await orig<typeof import("../../api")>();
  return {
    ...real,
    api: {
      ...real.api,
      insights: async () => insights,
      seoHistory: async () => ({ checks: [{ check: { id: 7, status: "completed", finished_at: "2026-12-08T00:00:00Z" } }] }),
      seoSummary: async () => summary,
    },
  };
});

const { InsightsView } = await import("../Insights");
const { SeoReportView } = await import("../SeoReport");
const { duration, timeLeft } = await import("../Live");
const { ToastProvider } = await import("../../ui");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const wrap = (n: ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ToastProvider>{n}</ToastProvider></QueryClientProvider>);
const site = { id: 1, name: "Shop", base_url: "https://shop.example", primary_host: "shop.example", settings: {} } as any;

afterEach(cleanup);

describe("Health & trends", () => {
  it("lists the areas in the formula's order with their stored weight, score and points lost", async () => {
    wrap(<InsightsView site={site} params={new URLSearchParams()} />);
    const list = await screen.findByRole("list", { name: "Health score by area and the fixes that cost the most points" });
    const rows = within(list).getAllByRole("heading", { level: 3 }).map((h) => h.textContent);
    expect(rows).toEqual(["Technical", "Links", "Content", "Performance", "Security"]);
    const tech = list.querySelector(".score-dim")!;
    expect(tech.textContent).toContain("35% of the score");
    expect(tech.textContent).toContain("64");
    expect(tech.textContent).toContain("−36.0 points");
    expect(within(list).getAllByRole("listitem").find((li) => li.textContent?.startsWith("Links"))?.textContent).toContain("Nothing open counts here.");
  });
  it("shows the three costliest fixes and opens the rest stored with +N more", async () => {
    wrap(<InsightsView site={site} params={new URLSearchParams()} />);
    const fixes = await screen.findByRole("list", { name: "Technical: costliest open fixes" });
    expect(within(fixes).getAllByRole("listitem")).toHaveLength(3);
    const more = screen.getByRole("button", { name: "+6 more" });            // 2 more listed + 4 not listed
    expect(more.getAttribute("aria-expanded")).toBe("false");
    await userEvent.click(more);
    const items = within(fixes).getAllByRole("listitem").map((li) => li.textContent || "");
    expect(items).toHaveLength(6);
    expect(items[4]).toContain("64 fix 5");
    expect(items[5]).toBe("4 more not listed, −1.5 together");
    expect(screen.getByRole("button", { name: "Show fewer" }).getAttribute("aria-expanded")).toBe("true");
    expect(screen.queryByRole("button", { name: /^\+\d+ more$/ })).toBeNull();      // Performance has exactly 3: no button
  });
});

describe("SEO report", () => {
  it("puts the six downloads in one menu with the same addresses", async () => {
    wrap(<SeoReportView site={site} params={new URLSearchParams()} />);
    const btn = await screen.findByRole("button", { name: "Download" });
    expect(document.querySelectorAll(".seo-files a")).toHaveLength(0);
    await userEvent.click(btn);
    const links = [...document.querySelectorAll(".seo-files a")].map((a) => a.getAttribute("href"));
    expect(links).toEqual(["/api/v2/runs/7/seo/report.pdf", "/api/v2/runs/7/seo/report.pdf?audience=technical", "/api/v2/runs/7/seo/report.xlsx",
      "/api/v2/runs/7/seo/data-workbook.xlsx", "/api/v2/runs/7/seo/data-links.csv", "/api/v2/runs/7/content-quality.xlsx"]);
  });
  it("draws each element as a stacked bar in the fixed state order, with a legend and the numbers beside it", async () => {
    wrap(<SeoReportView site={site} params={new URLSearchParams()} />);
    await screen.findByRole("region", { name: "Pages in each state, by element" });
    expect(within(screen.getByRole("list", { name: "Bar colours" })).getAllByRole("listitem").map((li) => li.textContent))
      .toEqual(["Fail", "Warning", "Not tested", "Pass", "Not applicable"]);
    const title = [...document.querySelectorAll(".seo-dist tbody tr")][0];
    const parts = [...title.querySelectorAll(".seo-bar i")] as HTMLElement[];
    expect(parts.map((i) => i.className)).toEqual(["seo-s-FAIL", "seo-s-WARNING", "seo-s-PASS"]);   // zero states draw nothing
    expect(parts.map((i) => i.style.width)).toEqual(["10%", "15%", "75%"]);
    expect([...title.querySelectorAll("td.num")].map((td) => td.textContent)).toEqual(["4", "6", "0", "30", "0"]);
  });
});

describe("Live", () => {
  it("says durations in words people read", () => {
    expect(duration(42)).toBe("42 s");
    expect(duration(125)).toBe("2 min 5 s");
    expect(duration(3 * 3600 + 7 * 60 + 9)).toBe("3 h 7 min");
  });

  it("estimates the time left only for a running list crawl with a known speed (PERF-1G)", () => {
    expect(timeLeft(true, "coverage", false, 600, 4000, 10000)).toBe(600);      // 6,000 pages at 600 a minute: 10 min
    expect(timeLeft(true, "coverage", true, 600, 4000, 10000)).toBeNull();      // spider: the total keeps growing
    expect(timeLeft(true, "coverage", undefined, 600, 4000, 10000)).toBeNull(); // not said: no estimate
    expect(timeLeft(true, "analysing", false, 600, 10000, 10000)).toBeNull();
    expect(timeLeft(true, "coverage", false, null, 10, 10000)).toBeNull();      // under 30 s: no speed yet
    expect(timeLeft(false, "coverage", false, 600, 4000, 10000)).toBeNull();
    expect(timeLeft(true, "coverage", false, 600, 10000, 10000)).toBeNull();
  });
});
