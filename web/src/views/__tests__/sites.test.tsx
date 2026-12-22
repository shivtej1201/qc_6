import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";

/* WP-3: the Sites screen with the API mocked. main.tsx starts the app when imported, so `go` is mocked; the page
   animation is not needed here. */
const go = vi.fn();
vi.mock("../../main", () => ({ go: (...a: unknown[]) => go(...a) }));
vi.mock("../../motion", () => ({ useViewMotion: () => ({ current: null }) }));

const calls: string[] = [];
let role = "owner";
let createResult: () => Promise<unknown> = async () => ({ id: 9, primary_host: "new.example" });
vi.mock("../../api", async (orig) => {
  const real = await orig<typeof import("../../api")>();
  return {
    ...real,
    api: {
      ...real.api,
      me: async () => ({ member: { id: 1, name: "A", email: "a@x", role }, workspace: { id: 1, name: "W" } }),
      sites: async (q = "", sort = "name") => {
        calls.push(`sites:${q}:${sort}`);
        const all = [
          { id: 1, name: "Main shop", base_url: "https://www.shop.example", primary_host: "www.shop.example", settings: {}, score: 81.6,
            open_fixes: 12, next_check_at: "2026-12-21T01:00:00Z",
            last_run: { id: 5, kind: "coverage", status: "completed", progress: {}, summary: {}, created_at: "2026-12-20T00:00:00Z", finished_at: "2026-12-20T01:00:00Z" } },
          { id: 2, name: "blog.example", base_url: "https://blog.example", primary_host: "blog.example", settings: {}, score: null, open_fixes: 0,
            next_check_at: null, last_run: null },
        ];
        return { sites: q ? all.filter((s) => s.primary_host.includes(q)) : all };
      },
      siteDuplicates: async () => { calls.push("duplicates"); return { groups: [{ host: "old.example", sites: [
        { id: 3, name: "old.example", primary_host: "old.example", base_url: "https://old.example", created_at: "" },
        { id: 4, name: "www.old.example", primary_host: "www.old.example", base_url: "https://www.old.example", created_at: "" }] }] }; },
      createSite: (b: unknown) => { calls.push(`create:${JSON.stringify(b)}`); return createResult(); },
    },
  };
});

const { SitesView } = await import("../Sites");
const { ApiError, api } = await import("../../api");
const { ToastProvider } = await import("../../ui");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const wrap = (n: ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ToastProvider>{n}</ToastProvider></QueryClientProvider>);

beforeEach(() => { calls.length = 0; go.mockReset(); role = "owner"; });
afterEach(cleanup);

describe("Sites list", () => {
  it("shows every site with its last check, health, open problems and next check", async () => {
    wrap(<SitesView onChanged={() => {}} />);
    const shop = await screen.findByRole("link", { name: /www\.shop\.example/ });
    expect(shop.getAttribute("href")).toBe("#/site?id=1");
    const table = within(screen.getByRole("table"));                     // UI-2: the filter's options use the same words
    expect(table.getByText("Main shop")).toBeTruthy();
    expect(table.getByText("Completed")).toBeTruthy();
    expect(table.getByText("82")).toBeTruthy();                          // health rounded, never invented
    expect(table.getByText("12")).toBeTruthy();
    expect(table.getByText("No check yet")).toBeTruthy();
    expect(table.getByTitle("No completed check yet")).toBeTruthy();     // no score: a dash with the reason, not 0
    expect(screen.getByText("2 sites")).toBeTruthy();
  });
  it("filters by the last check here in the browser, and sorts by health", async () => {
    wrap(<SitesView onChanged={() => {}} />);
    await screen.findByRole("link", { name: /www\.shop\.example/ });
    await userEvent.selectOptions(screen.getByLabelText("Last check"), "none");
    expect(screen.queryByRole("link", { name: /www\.shop\.example/ })).toBeNull();
    expect(screen.getByRole("link", { name: /blog\.example/ })).toBeTruthy();
    expect(screen.getByText("1 of 2 sites")).toBeTruthy();
    expect(calls.filter((c) => c.startsWith("sites:"))).toEqual(["sites::name"]);   // no extra request
    await userEvent.selectOptions(screen.getByLabelText("Last check"), "");
    await userEvent.click(screen.getByRole("button", { name: /Health/ }));
    const order = () => screen.getAllByRole("link", { name: /example/ }).map((a) => a.textContent);
    expect(order()[0]).toMatch(/shop/);                                            // 82 first, the unscored site last
    await userEvent.click(screen.getByRole("button", { name: /Health/ }));
    expect(order()[0]).toMatch(/shop/);                                            // missing scores stay last either way
  });
  it("owners see twin pairs from before WP-3, never merged", async () => {
    wrap(<SitesView onChanged={() => {}} />);
    expect(await screen.findByText(/set up twice/)).toBeTruthy();
    expect(screen.getByText(/old\.example and www\.old\.example/)).toBeTruthy();
    expect(calls).toContain("duplicates");
  });
  it("viewers get no add form and no twin listing", async () => {
    role = "viewer";
    wrap(<SitesView onChanged={() => {}} />);
    await screen.findByRole("link", { name: /www\.shop\.example/ });
    await waitFor(() => expect(screen.queryByRole("button", { name: "Add site" })).toBeNull());
    expect(calls).not.toContain("duplicates");
    expect(screen.queryByText(/set up twice/)).toBeNull();
  });
  it("search and sort go to the server", async () => {
    const u = userEvent.setup();
    wrap(<SitesView onChanged={() => {}} />);
    await screen.findByRole("link", { name: /www\.shop\.example/ });
    await u.selectOptions(screen.getByLabelText("Sort by"), "last_check");
    await waitFor(() => expect(calls).toContain("sites::last_check"));
    await u.type(screen.getByLabelText("Find a site"), "blog");
    await waitFor(() => expect(calls).toContain("sites:blog:last_check"));
    await waitFor(() => expect(screen.queryByRole("link", { name: /www\.shop\.example/ })).toBeNull());
  });
});

describe("Add a site", () => {
  it("adds and opens the new site; the name defaults to the host", async () => {
    const u = userEvent.setup();
    const changed = vi.fn();
    wrap(<SitesView onChanged={changed} />);
    await u.type(await screen.findByLabelText("Address"), "https://new.example/path");
    await u.click(screen.getByRole("button", { name: "Add site" }));
    await waitFor(() => expect(go).toHaveBeenCalledWith("site", { id: 9 }));
    expect(calls).toContain(`create:${JSON.stringify({ name: "new.example", base_url: "https://new.example/path" })}`);
    expect(changed).toHaveBeenCalled();
  });
  it("a www twin is answered with the site that exists, and a link to it", async () => {
    createResult = async () => { throw new ApiError(409, "This site is already set up", "www.shop.example is already set up as a site.",
      { existing_site_id: 1, existing_host: "www.shop.example" }); };
    const u = userEvent.setup();
    wrap(<SitesView onChanged={() => {}} />);
    await u.type(await screen.findByLabelText("Address"), "shop.example");
    await u.click(screen.getByRole("button", { name: "Add site" }));
    const open = await screen.findByRole("link", { name: "Open www.shop.example" });
    expect(open.getAttribute("href")).toBe("#/site?id=1");
    expect(screen.getByRole("alert").textContent).toContain("www.shop.example is already set up.");
    expect(go).not.toHaveBeenCalled();
  });
  it("a refused address shows the server's reason on the field", async () => {
    createResult = async () => { throw new ApiError(400, "Check the address", "Enter the site's address, for example https://www.example.com"); };
    const u = userEvent.setup();
    wrap(<SitesView onChanged={() => {}} />);
    const input = await screen.findByLabelText("Address");
    await u.type(input, "ftp://x.example");
    await u.click(screen.getByRole("button", { name: "Add site" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Enter the site's address");
    expect(input.getAttribute("aria-invalid")).toBe("true");
  });
});

describe("api.sites", () => {
  it("keeps the old address when no search or sort is asked for", async () => {
    const real = (await vi.importActual<typeof import("../../api")>("../../api")).api;
    const seen: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string) => { seen.push(url); return new Response('{"sites":[]}', { headers: { "content-type": "application/json" } }); }));
    await real.sites();
    await real.sites("shop", "host");
    await real.sites("", "name");
    vi.unstubAllGlobals();
    expect(seen).toEqual(["/api/v2/sites", "/api/v2/sites?q=shop&sort=host", "/api/v2/sites"]);
    expect(typeof api.siteDuplicates).toBe("function");
  });
});
