import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";

/* E2E D-01: the site page's not-found and error states have a page heading (one h1), like every other screen. */
vi.mock("../../main", () => ({ go: vi.fn() }));
vi.mock("../../motion", () => ({ useViewMotion: () => ({ current: null }) }));

let siteResult: () => Promise<unknown> = async () => { throw new Error("Not found"); };
vi.mock("../../api", async (orig) => {
  const real = await orig<typeof import("../../api")>();
  return { ...real, api: { ...real.api, site: () => siteResult() } };
});

const { SiteView } = await import("../Site");
const { ApiError } = await import("../../api");
const { ToastProvider } = await import("../../ui");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const wrap = (n: ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ToastProvider>{n}</ToastProvider></QueryClientProvider>);

afterEach(cleanup);

describe("site page states", () => {
  it("a site that isn't there has one page heading", async () => {
    siteResult = async () => { throw new ApiError(404, "Not found", "Site not found"); };
    wrap(<SiteView params={new URLSearchParams("id=999999")} onChanged={() => {}} />);
    expect(await screen.findByText("This site isn't here any more")).toBeTruthy();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });

  it("an address with no usable site id has one page heading", async () => {
    wrap(<SiteView params={new URLSearchParams("id=abc")} onChanged={() => {}} />);
    expect(await screen.findByText("This site isn't here any more")).toBeTruthy();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });

  it("an error loading the site has one page heading", async () => {
    siteResult = async () => { throw new ApiError(500, "Something went wrong", "The server had a problem"); };
    wrap(<SiteView params={new URLSearchParams("id=7")} onChanged={() => {}} />);
    expect(await screen.findByRole("button", { name: /try again|retry/i })).toBeTruthy();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });
});
