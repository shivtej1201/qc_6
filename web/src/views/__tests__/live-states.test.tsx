import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";

/* E2E D-01 (Live): a Live address for a check that isn't there (#/live?run=999999), or a failure loading the checks,
   keeps the screen's page heading (one h1), as the loading and empty states already do. */
vi.mock("../../main", () => ({ go: vi.fn() }));
vi.mock("../../motion", () => ({ useViewMotion: () => ({ current: null }), countTo: () => {}, flash: () => {}, slideIn: () => {} }));

let runResult: () => Promise<unknown> = async () => ({});
let runsResult: () => Promise<unknown> = async () => ({ runs: [] });
vi.mock("../../api", async (orig) => {
  const real = await orig<typeof import("../../api")>();
  return { ...real, api: { ...real.api, runs: () => runsResult(), run: () => runResult() } };
});

const { LiveView } = await import("../Live");
const { ApiError } = await import("../../api");
const { ToastProvider } = await import("../../ui");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const site = { id: 3, name: "good-site.test", base_url: "http://good-site.test", primary_host: "good-site.test", settings: {} };
const wrap = (n: ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ToastProvider>{n}</ToastProvider></QueryClientProvider>);

afterEach(cleanup);

describe("Live screen states", () => {
  it("a check that isn't there keeps the page heading", async () => {
    runsResult = async () => ({ runs: [] });
    runResult = async () => { throw new ApiError(404, "Not found", "Run not found"); };
    wrap(<LiveView site={site as never} params={new URLSearchParams("run=999999")} />);
    expect(await screen.findByText(/Run not found/)).toBeTruthy();
    expect(screen.getAllByRole("heading", { level: 1 }).map((h) => h.textContent)).toEqual(["Live crawl"]);
  });

  it("an error loading the checks keeps the page heading", async () => {
    runsResult = async () => { throw new ApiError(500, "Something went wrong", "The server had a problem"); };
    wrap(<LiveView site={site as never} params={new URLSearchParams("")} />);
    expect(await screen.findByText(/The server had a problem|Something went wrong/)).toBeTruthy();
    expect(screen.getAllByRole("heading", { level: 1 }).map((h) => h.textContent)).toEqual(["Live crawl"]);
  });
});
