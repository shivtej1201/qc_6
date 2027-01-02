import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

/* Content quality on the SEO report (ContentQuality.tsx), the API mocked: tiles and bars from the summary, every
   finding with its correction and confidence, filters sent to the server, exports for filtered and selected findings,
   review moves sent with the selected ids, and a friendly note for checks made before content quality existed. */
const summary = {
  run_id: 7, site_id: 1, pages: 4, blocks: 40, words: 900, affected_pages: 3, truncated_pages: 0, suppressed: 1, not_listed: 0,
  issues: 5, by_category: { spelling: 3, grammar: 1, style: 1 }, by_severity: { medium: 4, info: 1 },
  by_confidence: { high: 3, likely: 1, review: 1 }, languages: { en: 3, hi: 1 }, change: { New: 1, Unchanged: 4 },
  top_mistakes: [{ rule: "SPELLING_KNOWN_MISSPELLING", cat: "spelling", orig: "recieve", sugg: "receive", n: 2, pages: 2 }],
  most_affected: [], duplicates: { exact_blocks: 1, near_pages: 0 }, conventions: [{ a: "colour", b: "color", a_n: 1, b_n: 2 }],
  reviews: {}, bands: { high: 95, likely: 80, review: 60 }, locale: "en-IN",
  states: [["detected", "Detected"], ["under_review", "Under review"], ["approved", "Approved"], ["fixed", "Fixed"],
    ["revalidated", "Revalidated"], ["rejected", "Rejected"], ["false_positive", "False positive"], ["reopened", "Reopened"]].map(([key, label]) => ({ key, label })),
  categories: { spelling: "Spelling", grammar: "Grammar", punctuation: "Punctuation", style: "Style" },
  languages_label: { en: "English", hi: "Hindi" }, can_edit: true,
};
const issue = (id: string, orig: string, sugg: string, cat = "spelling") => ({
  id, url: "https://shop.example/p/1", rule: cat === "spelling" ? "SPELLING_KNOWN_MISSPELLING" : "GRAMMAR_AGREEMENT", cat, orig, sugg,
  sentence: `We ${orig} orders daily.`, sugg_sentence: `We ${sugg} orders daily.`, tag: "p", path: "html > body > main > p", section: "main",
  lang: "en", conf: 97, band: "high", sev: "medium", prio: "P2", method: "list", why: "a common misspelling", rec: "Correct it.", occ: 1,
  change: "Unchanged", site_occurrences: 2, site_pages: 2, review: { state: "detected" } });
const calls: { issues: Record<string, string>[]; review: unknown[] } = { issues: [], review: [] };

vi.mock("../../api", async (orig) => {
  const real = await orig<typeof import("../../api")>();
  return {
    ...real,
    api: {
      ...real.api,
      contentQuality: async (run: number) => {
        if (run === 9) throw new real.ApiError(404, "No content analysis for this check", "", {});
        return summary;
      },
      contentIssues: async (_run: number, q: Record<string, string>) => {
        calls.issues.push(q);
        const items = [issue("a".repeat(20), "recieve", "receive"), issue("b".repeat(20), "Our company provide", "Our company provides", "grammar")];
        return { total: 2, offset: 0, limit: 50, items: q.cat ? items.filter((i) => i.cat === q.cat) : items };
      },
      contentReview: async (_run: number, body: unknown) => { calls.review.push(body); return { state: "fixed", changed: ["a".repeat(20)], refused: [], not_found: [] }; },
    },
  };
});

const { ContentQuality } = await import("../ContentQuality");
const { ToastProvider } = await import("../../ui");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const wrap = (n: ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ToastProvider>{n}</ToastProvider></QueryClientProvider>);

afterEach(cleanup);

describe("Content quality", () => {
  it("shows the tiles, the bars and every finding with its correction", async () => {
    wrap(<ContentQuality run={7} />);
    const region = await screen.findByRole("region", { name: /Content quality/ });
    expect(within(region).getByText("Pages analysed").parentElement?.textContent).toContain("4");
    expect(within(region).getByText("Findings by kind")).toBeTruthy();
    expect(within(region).getByText(/Both spellings are used: colour \(1\) \/ color \(2\)/)).toBeTruthy();
    const table = await screen.findByRole("table", { name: "Content findings" });
    expect(within(table).getByText("recieve")).toBeTruthy();
    expect(within(table).getByText("→ receive")).toBeTruthy();
    expect(within(table).getByText("We recieve orders daily.")).toBeTruthy();
    const wb = screen.getByRole("link", { name: "Workbook (Excel, 12 sheets)" });
    expect(wb.getAttribute("href")).toBe("/api/v2/runs/7/content-quality.xlsx");
  });

  it("sends the filters to the server and exports the filtered findings", async () => {
    wrap(<ContentQuality run={7} />);
    await screen.findByRole("table", { name: "Content findings" });
    await userEvent.selectOptions(screen.getByLabelText("Kind"), "grammar");
    await waitFor(() => expect(calls.issues[calls.issues.length - 1]?.cat).toBe("grammar"));
    expect(screen.getByRole("link", { name: "Filtered (CSV)" }).getAttribute("href")).toBe("/api/v2/runs/7/content-quality/issues.csv?cat=grammar");
  });

  it("moves the selected findings and offers them as CSV", async () => {
    wrap(<ContentQuality run={7} />);
    await screen.findByRole("table", { name: "Content findings" });
    await userEvent.click(screen.getByLabelText("Select the finding recieve"));
    expect(screen.getByRole("link", { name: "Selected (CSV)" }).getAttribute("href")).toBe(`/api/v2/runs/7/content-quality/issues.csv?ids=${"a".repeat(20)}`);
    await userEvent.click(screen.getByRole("button", { name: "Mark fixed" }));
    await waitFor(() => expect(calls.review[calls.review.length - 1]).toEqual({ ids: ["a".repeat(20)], state: "fixed" }));
  });

  it("explains a check made before content quality existed", async () => {
    wrap(<ContentQuality run={9} />);
    expect(await screen.findByText(/This check has no content analysis/)).toBeTruthy();
  });
});
