import { beforeEach, describe, expect, it, vi } from "vitest";

/* UI-1: the collapsed side menu is remembered across reloads under qc6-rail. */
beforeEach(() => { localStorage.clear(); vi.resetModules(); });

describe("rail collapse", () => {
  it("starts full, persists the choice, and a fresh load reads it back", async () => {
    let { useApp } = await import("../store");
    expect(useApp.getState().compact).toBe(false);
    useApp.getState().setCompact(true);
    expect(useApp.getState().compact).toBe(true);
    expect(localStorage.getItem("qc6-rail")).toBe("compact");
    vi.resetModules();
    ({ useApp } = await import("../store"));
    expect(useApp.getState().compact).toBe(true);
    useApp.getState().setCompact(false);
    expect(localStorage.getItem("qc6-rail")).toBe("full");
    vi.resetModules();
    ({ useApp } = await import("../store"));
    expect(useApp.getState().compact).toBe(false);
  });
  it("an unknown stored value means full width", async () => {
    localStorage.setItem("qc6-rail", "weird");
    const { useApp } = await import("../store");
    expect(useApp.getState().compact).toBe(false);
  });
});
