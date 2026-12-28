import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

/* Automatic pause and resume on connection loss (qc6.connectivity): what the screens show while QC's database
   connection is lost, while reconnecting and once it is back. The status comes from GET /api/v2/system/connection
   (real responses are covered by tests/test_connection_recovery.py); here its shapes drive the UI. */
vi.mock("../main", () => ({ go: vi.fn() }));
vi.mock("../motion", () => ({ useViewMotion: () => ({ current: null }), fadeText: () => {}, countTo: () => {}, flash: () => {}, slideIn: () => {} }));

const runRow = { id: 5, kind: "coverage", status: "running", progress: { stage: "coverage", pages_done: 9, pages_total: 30, pages_pending: 21 },
  summary: {}, options: {}, started_at: "2026-12-27T09:00:00Z", finished_at: null, error: null, created_at: "2026-12-27T09:00:00Z" };
vi.mock("../api", async (orig) => {
  const real = await orig<typeof import("../api")>();
  return { ...real, api: { ...real.api,
    runs: vi.fn(async () => ({ runs: [runRow] })),
    run: vi.fn(async () => ({ run: runRow, recent_visits: [], found: [] })),
    timeline: vi.fn(async () => ({ events: [], minutes: [] })),
  } };
});

const conn = await import("../connection");
const { ConnectionBanner } = await import("../components/ConnectionBanner");
const { LiveView } = await import("../views/Live");

const PAUSED: import("../connection").ConnectionStatus = {
  database: "unavailable", checked_at: "2026-12-27T09:05:00Z", details_shown: true,
  operations: [{ state: "RECONNECTING", connection: "postgresql", operation: { kind: "check", id: 5, name: "Check 5" },
    reason: "ConnectionDoesNotExistError while saving progress", paused_at: "2026-12-27T09:04:00Z",
    checkpoint: { pages_done: 24, pages_total: 30, stage: "coverage" }, attempts: 4, next_attempt_at: "2026-12-27T09:05:10Z",
    window_exceeded: false, updated_at: "2026-12-27T09:05:00Z" }],
};
const OK: import("../connection").ConnectionStatus = { database: "ok", checked_at: "2026-12-27T09:06:00Z", details_shown: true, operations: [] };

let opened = 0;
class FakeES { constructor() { opened += 1; } addEventListener() {} close() {} onerror = null; }
beforeEach(() => {
  vi.stubGlobal("EventSource", FakeES);
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(OK), { status: 200, headers: { "content-type": "application/json" } })));
  conn.useConnection.setState({ phase: "ok", status: null, since: null, troubleCount: 0, restoredCount: 0 });
  opened = 0;
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });

describe("connection store", () => {
  it("backoff: 30 s when all is well; with trouble 2, 4, 8, 16, then never more than 30 s", () => {
    expect(conn.nextDelay(0)).toBe(30_000);
    expect(conn.nextDelay(1, () => 1)).toBe(2_000);
    expect(conn.nextDelay(1, () => 0)).toBe(1_000);
    expect(conn.nextDelay(4, () => 1)).toBe(16_000);
    for (const n of [5, 9, 50, 500]) expect(conn.nextDelay(n, () => 1)).toBe(30_000);
  });
  it("lost -> restored -> ok; a paused worker alone (database fine for the web app) still counts as lost", () => {
    const s = conn.useConnection.getState();
    s.report(PAUSED);
    expect(conn.useConnection.getState().phase).toBe("lost");
    s.report(OK);
    expect(conn.useConnection.getState().phase).toBe("restored");
    conn.useConnection.getState().settle();
    expect(conn.useConnection.getState().phase).toBe("ok");
    s.report({ ...PAUSED, database: "ok" });
    expect(conn.useConnection.getState().phase).toBe("lost");
    s.report(null, true);
    expect(conn.useConnection.getState().phase).toBe("server");
  });
  it("only a 503 DATABASE_UNAVAILABLE or no answer at all counts; other errors don't", () => {
    conn.noteRequestFailure(500, "INTERNAL_ERROR");
    conn.noteRequestFailure(503, "SOMETHING_ELSE");
    conn.noteRequestFailure(404);
    expect(conn.useConnection.getState().phase).toBe("ok");
    conn.noteRequestFailure(503, "DATABASE_UNAVAILABLE");
    expect(conn.useConnection.getState().phase).toBe("lost");
  });
  it("pausedCheck finds the check by id", () => {
    expect(conn.pausedCheck(PAUSED, 5)?.state).toBe("RECONNECTING");
    expect(conn.pausedCheck(PAUSED, 6)).toBeNull();
  });
});

describe("ConnectionBanner", () => {
  it("shows nothing while all is well", () => {
    const { container } = render(<ConnectionBanner />);
    expect(container.querySelector(".conn-banner")).toBeNull();
  });
  it("lost: names the operation, id, reason, checkpoint, attempts, and that it resumes by itself; no Resume button", () => {
    act(() => conn.useConnection.getState().report(PAUSED));
    render(<ConnectionBanner />);
    const banner = screen.getByRole("status", { name: "Connection status" });
    expect(banner.textContent).toMatch(/lost its connection to the database/);
    expect(banner.textContent).toMatch(/resumes automatically/);
    expect(banner.textContent).toMatch(/Check 5/);
    expect(banner.textContent).toMatch(/check id 5/);
    expect(banner.textContent).toMatch(/24 of 30 pages saved, 6 to go/);
    expect(banner.textContent).toMatch(/reconnection attempt 4/);
    expect(banner.textContent).toMatch(/ConnectionDoesNotExistError/);
    expect(banner.textContent).toMatch(/Reconnecting/);
    expect(screen.queryByRole("button", { name: /resume/i })).toBeNull();
    expect(banner.textContent).not.toMatch(/postgresql:\/\//);
  });
  it("past the recovery window: still paused, says so plainly, never 'failed'", () => {
    act(() => conn.useConnection.getState().report({ ...PAUSED, operations: [{ ...PAUSED.operations[0], window_exceeded: true }] }));
    render(<ConnectionBanner />);
    const t = screen.getByRole("status").textContent || "";
    expect(t).toMatch(/away for a long time/);
    expect(t).toMatch(/Nothing is marked failed/);
  });
  it("restored: says it is resuming automatically, refreshes the screen once, then goes away", () => {
    vi.useFakeTimers();
    const onRestored = vi.fn();
    act(() => conn.useConnection.getState().report(PAUSED));
    render(<ConnectionBanner onRestored={onRestored} />);
    act(() => conn.useConnection.getState().report(OK));
    expect(screen.getByRole("status").textContent).toMatch(/resuming automatically/);
    expect(onRestored).toHaveBeenCalledTimes(1);
    act(() => { vi.advanceTimersByTime(6500); });
    expect(screen.queryByRole("status", { name: "Connection status" })).toBeNull();
  });
});

describe("Live screen", () => {
  const site = { id: 1, primary_host: "good-site.test" } as unknown as import("../api").Site;
  const mount = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <LiveView site={site} params={new URLSearchParams("run=5")} /></QueryClientProvider>);

  it("a check paused for a lost connection is never shown as running, and has no Pause or Resume button", async () => {
    act(() => conn.useConnection.getState().report(PAUSED));
    mount();
    expect(await screen.findByText(/24 pages are saved; the check resumes automatically/)).toBeTruthy();
    // the figures come from the worker's checkpoint (24), not the progress last stored before the loss (9)
    const figures = screen.getByLabelText("Progress");
    expect(figures.textContent).toMatch(/Pages24/);
    expect(figures.textContent).toMatch(/Time so far/);
    expect(screen.getAllByText("Reconnecting").length).toBeGreaterThan(0);
    expect(screen.queryByText("Running")).toBeNull();
    expect(screen.queryByRole("button", { name: /^Pause$/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Resume/ })).toBeNull();
    expect(screen.queryByText(/pages checked\.$/)).toBeNull();
  });
  it("with the connection fine the same check shows as running with its Pause button", async () => {
    mount();
    expect(await screen.findByText("9 of 30 pages checked.")).toBeTruthy();
    expect(screen.getByRole("button", { name: /Pause/ })).toBeTruthy();
  });
  it("after an outage the live stream is opened again (the one before ended with the database connection)", async () => {
    mount();
    expect(await screen.findByText("9 of 30 pages checked.")).toBeTruthy();
    const before = opened;
    expect(before).toBeGreaterThan(0);
    act(() => conn.useConnection.getState().report(PAUSED));
    act(() => conn.useConnection.getState().report(OK));
    expect(conn.useConnection.getState().restoredCount).toBe(1);
    await waitFor(() => expect(opened).toBeGreaterThan(before));
  });
  it("a check that finished while the live stream was silent shows as finished after one refresh", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { api } = await import("../api");
    const run = vi.mocked(api.run);
    const runs = vi.mocked(api.runs);
    const usual = run.getMockImplementation();
    const usualRuns = runs.getMockImplementation();
    try {
      mount();
      expect(await screen.findByText("9 of 30 pages checked.")).toBeTruthy();
      const done = { ...runRow, status: "completed", finished_at: "2026-12-27T09:10:00Z",
                     progress: { ...runRow.progress, pages_done: 30, pages_pending: 0 } };
      run.mockImplementation(async () => ({ run: done, recent_visits: [], found: [] }) as never);
      runs.mockImplementation(async () => ({ runs: [done] }) as never);
      await act(async () => { vi.advanceTimersByTime(50); });          // let the effects run: stream open, refresh set
      expect(opened).toBeGreaterThan(0);
      await act(async () => { vi.advanceTimersByTime(8500); });          // one refresh; the stream says nothing
      expect((await screen.findAllByText("Completed")).length).toBeGreaterThan(0);
      expect(screen.queryByText("Running")).toBeNull();
    } finally {
      if (usual) run.mockImplementation(usual);
      if (usualRuns) runs.mockImplementation(usualRuns);
    }
  });
});
