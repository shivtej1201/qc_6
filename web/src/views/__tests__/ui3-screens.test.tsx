import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";

/* UI-3 screens with the API mocked: Links (filter counts only where the API gives them, HTTP status as a badge, server
   paging), Problems' one status badge, Tickets in a table with the ticket in a drawer, and the new Performance screen
   (existing data only, and it says what it doesn't measure). */
const go = vi.fn();
vi.mock("../../main", () => ({ go: (...a: unknown[]) => go(...a) }));
vi.mock("../../motion", () => ({ useViewMotion: () => ({ current: null }), countTo: () => {}, flash: () => {}, slideIn: () => {} }));

const factCalls: Record<string, unknown>[] = [];
const ticket = (id: number, state: string) => ({ id, ticket_id: `QC-00${id}`, severity: "high", issue: `Broken links · Header · site-wide ${id}`,
  template_name: "Header", component: "Nav", affected: "3 pages", type: "Links", state, raised_ref: state === "raised" ? "OPS-9" : null,
  priority: "P2", regressed: false, raised_at: null, title: `Fix broken links ${id}`, text: `Body ${id}`, attachment: `QC-00${id}.xlsx` });

vi.mock("../../api", async (orig) => {
  const real = await orig<typeof import("../../api")>();
  return {
    ...real,
    api: {
      ...real.api,
      runs: async () => ({ runs: [{ id: 4, kind: "full", status: "completed" }] }),
      facts: async (_run: number, _d: string, p: Record<string, unknown>) => {
        factCalls.push(p);
        return { total: 250, summary: { rows: 250, unique_urls: 90, broken: 7, redirects: 12 },
          rows: [{ source_page_url: "https://shop.example/a", url: "https://shop.example/gone", http_status: 404, anchor_text: "Old" },
                 { source_page_url: "https://shop.example/b", url: "https://shop.example/moved", http_status: 301, anchor_text: "" },
                 { source_page_url: "https://shop.example/c", url: "https://x.example/", http_status: null, anchor_text: "X" }] };
      },
      internalTickets: async () => ({ tickets: [ticket(1, "to_raise"), ticket(2, "raised")], counts: { to_raise: 1, raised: 1, closed: 0, all: 2 },
        grouping: "template_component", template: { title: "", body: "", is_default: true }, placeholders: [] }),
      insights: async () => ({ runs_considered: 2,
        vitals: { basis: "visits in check #4", evidence_type: "REAL_BROWSER", evidence_source: "QC browser visit",
          items: [{ template_id: 1, name: "Product pages", device: "mobile", visits: 2, lcp: 1800, cls: 0.02, inp: null, ttfb: 300,
            rating: { lcp: "good", cls: "good", inp: null, ttfb: "good" } }] },
        visits: { total: 3, by_status: { ok: 3 }, reasons: [], basis: "3 visits" },
        crawl: { basis: "finished checks", status_mix: {}, pages_by_run: [{ run_id: 2, at: "2026-11-24T00:00:00Z", pages: null, minutes: null },
          { run_id: 3, at: "2026-12-01T00:00:00Z", pages: 400, minutes: 0 },
          { run_id: 4, at: "2026-12-08T00:00:00Z", pages: 420, minutes: 20 }] } }),
    },
  };
});

const { LinksView } = await import("../Links");
const { FixStatusBadge } = await import("../Fixes");
const { TicketsView } = await import("../Tickets");
const { PerformanceView } = await import("../Performance");
const { HttpStatus } = await import("../../components/ui");
const { ToastProvider } = await import("../../ui");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const wrap = (n: ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ToastProvider>{n}</ToastProvider></QueryClientProvider>);
const site = { id: 1, name: "Shop", base_url: "https://shop.example", primary_host: "shop.example", settings: {} } as any;

afterEach(() => { cleanup(); factCalls.length = 0; });

describe("HttpStatus", () => {
  it("names the answer in words and shape, never colour alone", () => {
    const { container } = render(<><HttpStatus code={200} /><HttpStatus code={301} /><HttpStatus code={404} /><HttpStatus code={null} /></>);
    expect([...container.querySelectorAll(".status")].map((e) => [e.textContent, e.getAttribute("data-tone")]))
      .toEqual([["200", "pass"], ["301", "warn"], ["404", "fail"], ["No answer", "nt"]]);
  });
});

describe("Links", () => {
  it("shows a count only on the filters the API counts, and the status of every row as a badge", async () => {
    wrap(<LinksView site={site} params={new URLSearchParams()} />);
    const filter = await screen.findByRole("group", { name: "Filter" });
    await screen.findByText("/gone", { exact: false });
    const labels = within(filter).getAllByRole("button").map((b) => b.textContent);
    expect(labels).toEqual(["All · 250", "Broken · 7", "Redirects · 12", "Other sites", "Nofollow"]);
    const table = screen.getByRole("region", { name: "Links found in the check" });
    expect([...table.querySelectorAll("tbody .status")].map((e) => e.textContent)).toEqual(["404", "301", "No answer"]);
  });
  it("pages on the server, 100 at a time", async () => {
    wrap(<LinksView site={site} params={new URLSearchParams()} />);
    const pager = await screen.findByRole("navigation", { name: "Pages of results" });
    expect(within(pager).getByText("1–3 of 250")).toBeTruthy();
    await userEvent.click(within(pager).getByRole("button", { name: "Next" }));
    expect(factCalls[factCalls.length - 1]).toMatchObject({ offset: 100, limit: 100 });
  });
  it("Images has its own title and image filters, without the Links / Anchor text switch", async () => {
    wrap(<LinksView site={site} params={new URLSearchParams("d=images")} />);
    expect(await screen.findByRole("heading", { level: 1, name: "Images" })).toBeTruthy();
    const filter = await screen.findByRole("group", { name: "Filter" });
    expect(within(filter).getByRole("button", { name: "No description (alt)" })).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Show" })).toBeNull();
  });
});

describe("Problems status badge", () => {
  it("is one badge: the workflow state, then the SEO status when there is one", () => {
    const { container } = render(<><FixStatusBadge f={{ status: "open", regressed: false, seo_status: "FAIL" }} />
      <FixStatusBadge f={{ status: "open", regressed: true, seo_status: null } as any} />
      <FixStatusBadge f={{ status: "verified", regressed: false, seo_status: null } as any} /></>);
    const b = [...container.querySelectorAll(".fix-status")];
    expect(b.map((e) => [e.textContent, e.getAttribute("data-tone")])).toEqual([["Open·SEO fail", "info"], ["Regressed", "fail"], ["Verified", "pass"]]);
    expect(b[0].querySelector(".seo-chip")?.getAttribute("data-state")).toBe("FAIL");
  });
});

describe("Tickets", () => {
  it("lists tickets in a table and opens one in a drawer with its actions", async () => {
    wrap(<TicketsView site={site} params={new URLSearchParams()} />);
    const table = await screen.findByRole("region", { name: "Tickets" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => within(r).getAllByRole("cell")[0].textContent)).toEqual(["QC-001", "QC-002"]);
    expect(rows[1].textContent).toContain("Raised: OPS-9");
    await userEvent.click(rows[0]);
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("button", { name: "Copy the whole ticket" })).toBeTruthy();
    expect(within(dialog).getByRole("link", { name: "Download attachment (Excel)" }).getAttribute("href")).toBe("/api/v2/sites/1/internal-tickets/1/attachment.xlsx");
    expect(within(dialog).getByRole("button", { name: "Mark raised" }).hasAttribute("disabled")).toBe(true);
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("Performance", () => {
  it("says where the figures come from and what isn't measured", async () => {
    wrap(<PerformanceView site={site} params={new URLSearchParams()} />);
    expect(await screen.findByRole("heading", { level: 1, name: "Performance" })).toBeTruthy();
    const note = await screen.findByRole("note");
    expect(note.textContent).toContain("not real users");
    expect(note.textContent).toContain("doesn't record server resource use or each page's speed over time");
    expect(screen.getByText("Real browser")).toBeTruthy();
  });
  it("lists the stored pages and minutes per check, newest first, and nothing derived from them", async () => {
    wrap(<PerformanceView site={site} params={new URLSearchParams()} />);
    const table = await screen.findByRole("region", { name: "Pages and minutes per check" });
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent?.replace(/[^A-Za-z ]/g, "").trim()))
      .toEqual(["Check", "Date", "Pages", "Minutes"]);                               // sort arrows stripped
    const rows = within(table).getAllByRole("row").slice(1).map((r) => within(r).getAllByRole("cell").map((c) => c.textContent));
    expect(rows[0]).toEqual(["#4", expect.any(String), "420", "20"]);
    expect(rows[1]).toEqual(["#3", expect.any(String), "400", "0"]);              // a stored 0 shows as 0
    expect(rows[2]).toEqual(["#2", expect.any(String), "—", "—"]);                // nothing stored: a dash, not a guess
    expect(screen.queryByText(/a minute/i)).toBeNull();                              // no pages-per-minute rate anywhere
  });
});
