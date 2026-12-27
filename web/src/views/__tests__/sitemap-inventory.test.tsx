import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";

/* Sitemap files screen with the API mocked: the table (download and validation as words, findings, attempts), filters
   sent to the server, the file drawer (attempt log, findings linked to their fix), and the states: loading, no check,
   a check that didn't read the sitemaps, a missing record, an error with a retry. */
vi.mock("../../main", () => ({ go: vi.fn() }));
vi.mock("../../motion", () => ({ useViewMotion: () => ({ current: null }), countTo: () => {}, flash: () => {}, slideIn: () => {} }));

const B = "https://shop.example";
const row = (over: Record<string, unknown>) => ({ url: `${B}/sitemap.xml`, parent: "", kind: "urlset", depth: 0, outcome: "ok",
  validation: "valid", http_status: 200, classification: "VALID", urls: 120, size_bytes: 20480, duplicates: 0, response_time_ms: 41.2,
  content_type: "application/xml", redirects: 0, final_url: null, attempts: 1, attempt_log: [], format_issues: [], error: "", findings: [], ...over });
const CHECK = { id: 7, kind: "full", status: "completed", created_at: "2026-12-20T10:00:00Z", finished_at: "2026-12-20T10:05:00Z" };
const FULL = {
  checks: [CHECK], run: { ...CHECK, spot: false }, state: "ok",
  summary: { complete: "PARTIAL", files: 3, indexes: 1, outcomes: { ok: 1, not_found: 1, server_error: 1 }, urls_listed: 120, cut: false },
  counts: { all: 3, problems: 2, ok: 1, unread: 1 }, total: 3, offset: 0, limit: 200,
  files: [
    row({ kind: "index", urls: 2 }),
    row({ url: `${B}/sm-gone.xml`, parent: `${B}/sitemap.xml`, depth: 1, outcome: "not_found", validation: "not_found", http_status: 404,
      urls: 0, size_bytes: 9, findings: [{ rule: "SITEMAP_UNAVAILABLE", value: "HTTP 404: the sitemap address doesn't exist", fix_id: 31, fix_status: "open" }] }),
    row({ url: `${B}/sm-busy.xml`, parent: `${B}/sitemap.xml`, depth: 1, outcome: "server_error", validation: "unread", http_status: 503,
      urls: 0, size_bytes: 0, attempts: 3, error: "HTTP 503",
      attempt_log: [{ attempt: 1, http_status: 503, ms: 12, result: "retried", reason: "HTTP 503", wait_s: 0.6 },
                    { attempt: 2, http_status: 503, ms: 11, result: "retried", reason: "HTTP 503", wait_s: 1.1 },
                    { attempt: 3, http_status: 503, ms: 10, result: "final", reason: "HTTP 503; no retry left (3 attempts at most)", wait_s: 0 }] }),
  ],
};
let answer: () => Promise<unknown> = async () => FULL;
const calls: unknown[][] = [];
vi.mock("../../api", async (orig) => {
  const real = await orig<typeof import("../../api")>();
  return { ...real, api: { ...real.api, sitemapFiles: (...a: unknown[]) => { calls.push(a); return answer(); } } };
});

const { SitemapsView, bytes, lastmodText } = await import("../Sitemaps");
const { ToastProvider } = await import("../../ui");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const wrap = (n: ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ToastProvider>{n}</ToastProvider></QueryClientProvider>);
const site = { id: 1, name: "Shop", base_url: B, primary_host: "shop.example", settings: {} } as any;
const view = (q = "") => wrap(<SitemapsView site={site} params={new URLSearchParams(q)} />);

afterEach(() => { cleanup(); calls.length = 0; answer = async () => FULL; });

describe("Sitemap files", () => {
  it("lists every file with its answer, validation, findings and attempts", async () => {
    view();
    const table = await screen.findByRole("table", { name: "Sitemap files" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(3);
    expect(within(rows[0]).getByText("/sitemap.xml")).toBeTruthy();
    expect(within(rows[0]).getByText("Index")).toBeTruthy();
    expect(within(rows[0]).getByText("Valid")).toBeTruthy();
    expect(within(rows[1]).getByText("Not found")).toBeTruthy();
    expect(within(rows[1]).getByText("Could not be fetched")).toBeTruthy();
    expect(within(rows[2]).getByText("Server error")).toBeTruthy();
    expect(within(rows[2]).getByText("Not judged")).toBeTruthy();
    expect(within(rows[2]).getByText("3")).toBeTruthy();                           // attempts
    expect(screen.getByText("Partly")).toBeTruthy();                                // the tree wasn't read whole
    expect(screen.getByText(/so sitemap fixes of the files not read stay as they are/)).toBeTruthy();
    expect(calls[0]).toEqual([1, null, "all", "", 0, 200]);
  });

  it("filters on the server and opens a file with its attempts and the fix it belongs to", async () => {
    view();
    await screen.findByRole("table", { name: "Sitemap files" });
    await userEvent.click(screen.getByRole("button", { name: /With problems/ }));
    expect(calls[calls.length - 1]).toEqual([1, null, "problems", "", 0, 200]);
    await userEvent.click(await screen.findByText("/sm-busy.xml"));
    const dlg = await screen.findByRole("dialog");
    expect(within(dlg).getByText(/asked again after 0.6 s \(HTTP 503\)/)).toBeTruthy();
    expect(within(dlg).getByText(/no retry left \(3 attempts at most\)/)).toBeTruthy();
    expect(within(dlg).getByText(/without a clear answer from the site, QC doesn't judge this file/)).toBeTruthy();
    await userEvent.click(within(dlg).getByRole("button", { name: /close/i }));
    await userEvent.click(screen.getByText("/sm-gone.xml"));
    const link = within(await screen.findByRole("dialog")).getByRole("link", { name: "Could not be fetched" });
    expect(link.getAttribute("href")).toBe("#/fixes?fix=31");
  });

  it("says why there is nothing to list", async () => {
    answer = async () => ({ ...FULL, checks: [], run: null, state: "none", summary: null, counts: null, files: [], total: 0 });
    view();
    expect(await screen.findByText("No sitemap files yet")).toBeTruthy();
    cleanup();
    answer = async () => ({ ...FULL, state: "not_read", summary: null, counts: null, files: [], total: 0 });
    view("run=7");
    expect(await screen.findByText("This check didn't read the sitemaps")).toBeTruthy();
    expect(calls[calls.length - 1][1]).toBe(7);
    cleanup();
    answer = async () => ({ ...FULL, state: "no_record", counts: null, files: [], total: 0 });
    view();
    expect(await screen.findByText("The file list of this check isn't available")).toBeTruthy();
    expect(screen.getByText("Files")).toBeTruthy();                                 // the summary still shows
  });

  it("shows loading, then an error with a retry", async () => {
    let fail = true;
    answer = () => (fail ? Promise.reject(new Error("The server didn't answer")) : Promise.resolve(FULL));
    view();
    expect(screen.getByText("Loading the sitemap files…")).toBeTruthy();
    expect(await screen.findByText(/The server didn't answer/)).toBeTruthy();
    fail = false;
    await userEvent.click(screen.getByRole("button", { name: /try again|retry/i }));
    expect(await screen.findByRole("table", { name: "Sitemap files" })).toBeTruthy();
  });

  it("describes <lastmod> counts without calling them problems", () => {
    expect(lastmodText({ missing: 0, invalid: 0, future: 0 }, 5)).toBe("Every entry has a valid date");
    expect(lastmodText({ missing: 2, invalid: 1, future: 3 }, 9))
      .toBe("2 without one (allowed) · 1 not W3C dates · 3 more than a day in the future (noted, not a problem)");
    expect(lastmodText({ missing: 0, invalid: 0, future: 0 }, 0)).toBe("No entries");
  });

  it("formats sizes", () => {
    expect(bytes(null)).toBe("");
    expect(bytes(512)).toBe("512 B");
    expect(bytes(20480)).toBe("20 KB");
    expect(bytes(3 * 1048576)).toBe("3.0 MB");
  });
});
