import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

/* Phase 1: charts over checks follow DESIGN.md §5 in the chart itself (fewer than 2 checks: the figure and one
   sentence, no chart), and every number on them goes through the one screen formatter (count, Indian grouping). */
vi.mock("../../main", () => ({ go: vi.fn() }));
vi.mock("../../motion", () => ({ useViewMotion: () => ({ current: null }), countTo: () => {}, flash: () => {}, slideIn: () => {} }));

import { FlowBars } from "../Insights";
import { TREND_PENDING } from "../../components/ui";
import { count } from "../../ui";

afterEach(cleanup);
const run = (id: number, n: number, v = 0, r = 0) => ({ run_id: id, at: `2026-12-0${id}T00:00:00Z`, new: n, verified: v, regressed: r });

describe("fix flow chart", () => {
  it("draws no chart for one check: the figure, formatted, and the sentence", () => {
    const { container } = render(<FlowBars runs={[run(1, 429970, 12, 3)]} />);
    expect(container.querySelector("svg")).toBeNull();
    expect(container.textContent).toBe(`One check so far: 4,29,970 new, 12 confirmed fixed, 3 back again. ${TREND_PENDING}`);
    expect(screen.getByText(TREND_PENDING)).toBeTruthy();
  });
  it("draws no chart and invents no figure with no checks", () => {
    const { container } = render(<FlowBars runs={[]} />);
    expect(container.querySelector("svg")).toBeNull();
    expect(container.textContent).toBe(TREND_PENDING);
  });
  it("draws the chart from two checks on, with formatted axis, labels and names", () => {
    const { container } = render(<FlowBars runs={[run(1, 9000), run(2, 10197, 1500)]} />);
    const svg = container.querySelector("svg")!;
    expect(svg).toBeTruthy();
    const texts = Array.from(svg.querySelectorAll("text")).map((t) => t.textContent);
    expect(texts).toContain("10,197");                  // the latest check's direct label
    expect(texts).toContain("10,200");                  // the top axis tick
    expect(texts.some((t) => /^\d{4,}$/.test(t || ""))).toBe(false);
    expect(svg.getAttribute("aria-label")).toContain("10,197 new, 1,500 confirmed");
  });
});

describe("count", () => {
  it("is the one screen format: Indian grouping, rounded, a dash for nothing", () => {
    expect(count(429970)).toBe("4,29,970");
    expect(count(10197.4)).toBe("10,197");
    expect(count(null)).toBe("—");
    expect(count(Number.NaN)).toBe("—");
  });
});
