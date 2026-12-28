import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";

/* E2E D-04: a Reports address naming a check that isn't one of this site's checks (another site's, or older than the
   list) says so, instead of quietly showing another check as if it were the one asked for. */
vi.mock("../../main", () => ({ go: vi.fn() }));
vi.mock("../../motion", () => ({ useViewMotion: () => ({ current: null }), countTo: () => {}, flash: () => {}, slideIn: () => {} }));

const check = (id: number) => ({ id, kind: "coverage", status: "completed", spot: null, pages: 30, score: 80, created_at: "2026-12-20T10:00:00Z",
  finished_at: "2026-12-20T10:05:00Z", can: { summary: false, page_reports: false, package: false }, package: null, package_pending: null });
vi.mock("../../api", async (orig) => {
  const real = await orig<typeof import("../../api")>();
  return { ...real, api: { ...real.api, siteReports: async () => ({ checks: [check(12), check(11)] }), runReports: async () => ({ reports: [] }) } };
});

const { ReportsView } = await import("../Reports");
const { ToastProvider } = await import("../../ui");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const site = { id: 3, name: "good-site.test", base_url: "http://good-site.test", primary_host: "good-site.test", settings: {} };
const wrap = (n: ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ToastProvider>{n}</ToastProvider></QueryClientProvider>);

afterEach(cleanup);

describe("Reports ?run=", () => {
  it("a check of this site is shown, with no notice", async () => {
    wrap(<ReportsView site={site as never} params={new URLSearchParams("run=11")} />);
    expect(await screen.findByRole("heading", { level: 2, name: /Check 11/ })).toBeTruthy();
    expect(screen.queryByText(/isn't one of this site's checks/)).toBeNull();
  });

  it("a check that isn't this site's is named, and the check shown instead is said to be another one", async () => {
    wrap(<ReportsView site={site as never} params={new URLSearchParams("run=999")} />);
    expect(await screen.findByText(/Check 999 isn't one of this site's checks/)).toBeTruthy();
    expect(screen.getByText(/Showing check 12 instead/)).toBeTruthy();
    expect(screen.getByRole("heading", { level: 2, name: /Check 12/ })).toBeTruthy();
  });

  it("no check in the address: the newest is shown, with no notice", async () => {
    wrap(<ReportsView site={site as never} params={new URLSearchParams("")} />);
    expect(await screen.findByRole("heading", { level: 2, name: /Check 12/ })).toBeTruthy();
    expect(screen.queryByText(/isn't one of this site's checks/)).toBeNull();
  });
});
