import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import type { Site } from "../../api";

/* B7: screens that had no tests of their own, with the API mocked: the Danger zone (Clear all data), the site login
   form, and the crawl queue. Each test drives the screen as a person would and checks what it sends and shows. */
const go = vi.fn();
vi.mock("../../main", () => ({ go: (...a: unknown[]) => go(...a) }));
vi.mock("../../motion", () => ({ useViewMotion: () => ({ current: null }), countTo: () => {}, flash: () => {}, slideIn: () => {} }));

const calls: Record<string, unknown[][]> = {};
const note = (k: string, ...a: unknown[]) => { (calls[k] ||= []).push(a); };
let queueCounts = { TOTAL: 3, QUEUED: 0, COMPLETED: 2, FAILED: 1, EXCLUDED: 0 };
let runStatus = "completed";
type RunRow = { id: number; kind: string; status: string };
let runsList: RunRow[] = [{ id: 11, kind: "coverage", status: "completed" }, { id: 10, kind: "visit", status: "completed" }];
let loginFails = false;

vi.mock("../../api", async (orig) => {
  const real = await orig<typeof import("../../api")>();
  return {
    ...real,
    api: {
      ...real.api,
      clearAllData: async (word: string) => { note("clearAllData", word); return {}; },
      patchSite: async (id: number, body: { login?: Record<string, unknown> & { clear?: boolean } }) => { note("patchSite", id, body); return { settings: { login: body.login?.clear ? undefined : { ...body.login, password: undefined, has_password: true } } }; },
      loginTest: async (id: number) => { note("loginTest", id); if (loginFails) throw { title: "Signing in didn't work", detail: "The page still shows the form." }; return { cookies: 2 }; },
      runs: async () => ({ runs: runsList }),
      queue: async (run: number, state: string, q: string, offset: number, limit: number) => {
        note("queue", run, state, q, offset, limit);
        return { run_status: runStatus, counts: queueCounts, total: 3, rows: [
          { id: 1, url: "https://shop.example.test/a", state: "COMPLETED", status: 200, attempts: 1, ms: 120, done_at: "2027-01-02T10:00:00Z", sources: ["Sitemap: /sitemap.xml"], error: "" },
          { id: 2, url: "https://shop.example.test/b", state: "COMPLETED", status: 200, attempts: 1, ms: 95, done_at: "2027-01-02T10:00:01Z", sources: ["Sitemap: /sitemap.xml", "Link"], error: "" },
          { id: 3, url: "https://shop.example.test/c", state: "FAILED", status: 503, attempts: 3, ms: 30000, done_at: "2027-01-02T10:00:40Z", sources: ["Link"], error: "Timed out" },
        ] };
      },
      retryFailed: async (run: number) => { note("retryFailed", run); return { urls: 1, list_id: 44 }; },
    },
  };
});

const { ClearAllData } = await import("../ClearAllData");
const { SiteLoginPanel } = await import("../SiteLogin");
const { QueueView } = await import("../Queue");
const { ToastProvider } = await import("../../ui");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const wrap = (n: ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ToastProvider>{n}</ToastProvider></QueryClientProvider>);
const site = (settings: Record<string, unknown> = {}) => ({ id: 3, name: "Shop", base_url: "https://shop.example.test/", primary_host: "shop.example.test", settings }) as unknown as Site;

beforeEach(() => {
  for (const k of Object.keys(calls)) delete calls[k];
  queueCounts = { TOTAL: 3, QUEUED: 0, COMPLETED: 2, FAILED: 1, EXCLUDED: 0 };
  runStatus = "completed";
  runsList = [{ id: 11, kind: "coverage", status: "completed" }, { id: 10, kind: "visit", status: "completed" }];
  loginFails = false;
  go.mockClear();
});
afterEach(cleanup);

describe("Danger zone: Clear all data", () => {
  it("asks first and sends nothing until DELETE is typed", async () => {
    const reload = vi.fn();
    Object.defineProperty(window, "location", { configurable: true, value: { ...window.location, hash: "", reload } });
    localStorage.setItem("qc6-site", "3"); localStorage.setItem("qc6-theme", "dark"); localStorage.setItem("other", "x");
    const u = userEvent.setup();
    wrap(<ClearAllData />);
    expect(screen.getByRole("heading", { name: "Danger zone" })).toBeTruthy();
    await u.click(screen.getByRole("button", { name: "Clear all data…" }));
    const dialog = screen.getByRole("alertdialog");
    const confirm = within(dialog).getByRole("button", { name: "Clear all data" }) as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);
    await u.click(confirm);
    expect(calls.clearAllData).toBeUndefined();
    await u.type(within(dialog).getByRole("textbox"), "DELETE");
    expect(confirm.disabled).toBe(false);
    await u.click(confirm);
    await waitFor(() => expect(reload).toHaveBeenCalled());
    expect(calls.clearAllData).toEqual([["DELETE"]]);
    expect(localStorage.getItem("qc6-site")).toBeNull();                 // QC's own saved data goes
    expect(localStorage.getItem("qc6-theme")).toBe("dark");              // the theme and other sites' data stay
    expect(localStorage.getItem("other")).toBe("x");
    expect(window.location.hash).toBe("#/start");
  });
});

describe("Site login", () => {
  it("saves the form, then can test it; the password is never shown again", async () => {
    const u = userEvent.setup();
    const s = site();
    const { rerender } = wrap(<SiteLoginPanel site={s} />);
    expect((screen.getByRole("button", { name: "Test sign-in" }) as HTMLButtonElement).disabled).toBe(true);   // nothing saved yet
    await u.type(screen.getByLabelText("Login page"), "https://shop.example.test/login");
    await u.type(screen.getByLabelText("User name or email"), "tester@example.test");
    await u.type(screen.getByLabelText("Password"), "s3cret-test");
    await u.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.patchSite).toHaveLength(1));
    expect(calls.patchSite[0][0]).toBe(3);
    expect((calls.patchSite[0][1] as { login: unknown }).login).toMatchObject({ url: "https://shop.example.test/login", username: "tester@example.test", password: "s3cret-test" });
    expect((screen.getByLabelText("Password") as HTMLInputElement).value).toBe("");
    rerender(<QueryClientProvider client={new QueryClient()}><ToastProvider><SiteLoginPanel site={s} /></ToastProvider></QueryClientProvider>);
    expect((screen.getByLabelText("Password") as HTMLInputElement).placeholder).toBe("Saved. Type to change it");
    await u.click(screen.getByRole("button", { name: "Test sign-in" }));
    expect(await screen.findByText("Signed in. The site set 2 cookies.")).toBeTruthy();
  });

  it("shows why signing in failed", async () => {
    loginFails = true;
    const u = userEvent.setup();
    wrap(<SiteLoginPanel site={site({ login: { url: "https://shop.example.test/login", username: "t", has_password: true } })} />);
    await u.click(screen.getByRole("button", { name: "Test sign-in" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Signing in didn't work");
    expect(alert.textContent).toContain("The page still shows the form.");
  });

  it("the extra CSS boxes stay hidden until asked for", async () => {
    const u = userEvent.setup();
    wrap(<SiteLoginPanel site={site()} />);
    expect(screen.queryByLabelText("Password box (CSS)")).toBeNull();
    await u.click(screen.getByRole("button", { name: "If the form isn't found…" }));
    expect(screen.getByLabelText("Password box (CSS)")).toBeTruthy();
  });
});

describe("Crawl queue", () => {
  it("shows the newest crawl check with its counts and pages, not the visit", async () => {
    wrap(<QueueView site={site()} params={new URLSearchParams()} />);
    expect(await screen.findByText("https://shop.example.test/c")).toBeTruthy();
    expect(calls.queue[0]).toEqual([11, "all", "", 0, 100]);
    const counts = screen.getByText("Failed / blocked / timed out").closest("div")!;
    expect(counts.textContent).toContain("1");
    expect(counts.className).toContain("bad");
    expect(screen.getByRole("progressbar", { name: "Pages done" }).getAttribute("aria-valuenow")).toBe("3");
    expect(screen.getByText("Timed out")).toBeTruthy();
    expect(screen.getByText("Sitemap: /sitemap.xml +1")).toBeTruthy();                  // a page found two ways
  });

  it("failed pages can be queued again as a new list", async () => {
    const u = userEvent.setup();
    wrap(<QueueView site={site()} params={new URLSearchParams()} />);
    await u.click(await screen.findByRole("button", { name: /Retry the 1 failed pages/ }));
    await waitFor(() => expect(go).toHaveBeenCalledWith("start", { job: 44 }));
    expect(calls.retryFailed).toEqual([[11]]);
  });

  it("no retry while the check still runs", async () => {
    runStatus = "running";
    wrap(<QueueView site={site()} params={new URLSearchParams()} />);
    await screen.findByText("https://shop.example.test/c");
    expect(screen.queryByRole("button", { name: /Retry the/ })).toBeNull();
  });

  it("a filter asks the API for that state only", async () => {
    const u = userEvent.setup();
    wrap(<QueueView site={site()} params={new URLSearchParams()} />);
    await screen.findByText("https://shop.example.test/c");
    await u.click(within(screen.getByRole("group", { name: "State" })).getByRole("button", { name: /Failed/ }));
    await waitFor(() => expect(calls.queue.some((c) => c[1] === "failed")).toBe(true));
  });

  it("a site with no crawl check says so", async () => {
    runsList = [{ id: 10, kind: "visit", status: "completed" }];
    wrap(<QueueView site={site()} params={new URLSearchParams()} />);
    expect(await screen.findByText(/Crawl queue/)).toBeTruthy();
    expect(calls.queue).toBeUndefined();
  });
});
