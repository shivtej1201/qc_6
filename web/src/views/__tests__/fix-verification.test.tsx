import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

/* Confirming a fix: a whole-site fix (sitemap files, links between pages, duplicates) says why a check of its pages
   can't confirm it, and every state comes from the API's verification record (GET /api/v2/fixes/{id}). */
vi.mock("../../main", () => ({ go: vi.fn() }));
vi.mock("../../motion", () => ({ useViewMotion: () => ({ current: null }), countTo: () => {}, flash: () => {}, slideIn: () => {} }));

const { VerificationSection, eventText } = await import("../Fixes");
type V = Parameters<typeof VerificationSection>[0]["v"];
const WHY = "This problem depends on the whole site (its sitemap files, the links between pages or pages that repeat each other).";
const run = (status: string, whole = true) => ({ id: 42, kind: "coverage", status, whole_site: whole, created_at: "2026-12-26T10:00:00Z",
  finished_at: null, error: null, sitemap_complete: null });
const v = (p: Partial<V>): V => ({ scope: "site", why: WHY, state: "not_started", reason: null, run: null, ...p });

afterEach(cleanup);

describe("VerificationSection", () => {
  it("not started: says why a whole-site check is needed, links to no check", () => {
    const { container } = render(<VerificationSection v={v({})} />);
    expect(screen.getByText("Not checked yet")).toBeTruthy();
    expect(screen.getByText(WHY)).toBeTruthy();
    expect(container.querySelector("a")).toBeNull();
    expect(container.querySelector("[data-state]")?.getAttribute("data-state")).toBe("not_started");
  });

  it("running: names the check and links to it", () => {
    render(<VerificationSection v={v({ state: "running", run: run("running") })} />);
    expect(screen.getByText("Check under way")).toBeTruthy();
    const a = screen.getByRole("link", { name: "check 42" });
    expect(a.getAttribute("href")).toBe("#/live?run=42");
    expect(screen.getByText(/\(whole site\)/)).toBeTruthy();
  });

  it("still open and failed: show the server's reason", () => {
    render(<VerificationSection v={v({ state: "still_open", run: run("completed"), reason: "The check found the problem again." })} />);
    expect(screen.getByText("Still open")).toBeTruthy();
    expect(screen.getByText("The check found the problem again.")).toBeTruthy();
    cleanup();
    render(<VerificationSection v={v({ state: "failed", run: run("failed"), reason: "The check failed, so it decided nothing." })} />);
    expect(screen.getByText("Check didn't finish")).toBeTruthy();
    expect(screen.getByText(/decided nothing/)).toBeTruthy();
  });

  it("verified: no whole-site explanation any more", () => {
    render(<VerificationSection v={v({ state: "verified", run: run("completed") })} />);
    expect(screen.getByText("Verified")).toBeTruthy();
    expect(screen.queryByText(WHY)).toBeNull();
  });

  it("a page-level fix: its pages, no whole-site text", () => {
    render(<VerificationSection v={v({ scope: "pages", why: null, state: "running", run: run("running", false) })} />);
    expect(screen.getByText(/\(its pages\)/)).toBeTruthy();
    expect(screen.queryByText(WHY)).toBeNull();
  });
});

describe("History text for a check asked from the fix", () => {
  it("tells a whole-site check, a joined one and a spot check apart", () => {
    expect(eventText({ kind: "recheck", actor: "Ana", run_id: 7, detail: { scope: "site", joined: false } }, []))
      .toBe("Ana started a whole-site check (check 7) to confirm it");
    expect(eventText({ kind: "recheck", actor: "Ana", run_id: 7, detail: { scope: "site", joined: true } }, []))
      .toBe("Ana asked for a whole-site check: joined check 7 already under way");
    expect(eventText({ kind: "recheck", actor: null, run_id: 9, detail: { pages: 3 } }, []))
      .toBe("Checked its 3 pages on their own (check 9)");
  });
});
