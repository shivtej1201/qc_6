import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { DataTable, FilterBar, HealthMeter, NoCheckYet, type FilterDef } from "..";

/* UI-2 primitives: FilterBar, HealthMeter, NoCheckYet, and DataTable's row props / phone-card wrapper. */
afterEach(cleanup);

const ANSWER: FilterDef = { key: "status", label: "Answer", options: [["", "Any"], ["2xx", "Fine (2xx)"], ["4xx", "Not found (4xx)"]] };
const SOURCE: FilterDef = { key: "source", label: "Found via", options: [["", "Any"], ["sitemap", "Sitemap"]] };

function Bar({ onClear = () => {}, initial = {} as Record<string, string> }) {
  const [v, setV] = useState<Record<string, string>>(initial);
  const [q, setQ] = useState("");
  return <FilterBar label="Filter pages" values={v} onChange={(k, x) => setV({ ...v, [k]: x })} onClear={() => { setV({}); setQ(""); onClear(); }}
    search={{ label: "Find", value: q, onChange: setQ }} inline={[ANSWER]} more={[SOURCE]} />;
}

describe("FilterBar", () => {
  it("keeps the less used filters under More filters, closed until asked", async () => {
    render(<Bar />);
    expect(screen.getByLabelText("Answer")).toBeTruthy();
    const more = screen.getByRole("button", { name: "More filters" });
    expect(more.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("combobox", { name: "Found via" })).toBeNull();      // hidden: not in the accessibility tree
    await userEvent.click(more);
    expect(more.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("combobox", { name: "Found via" })).toBeTruthy();
  });
  it("opens More filters when one of them is already set, and counts it on the button", () => {
    render(<Bar initial={{ source: "sitemap" }} />);
    const more = screen.getByRole("button", { name: "More filters · 1" });
    expect(more.getAttribute("aria-expanded")).toBe("true");
  });
  it("shows each active filter as a chip that removes it, and Clear all", async () => {
    const cleared = vi.fn();
    render(<Bar onClear={cleared} />);
    expect(screen.queryByRole("group", { name: "Active filters" })).toBeNull();
    await userEvent.selectOptions(screen.getByLabelText("Answer"), "4xx");
    const chips = screen.getByRole("group", { name: "Active filters" });
    const chip = within(chips).getByRole("button", { name: "Remove filter Answer: Not found (4xx)" });
    await userEvent.click(chip);
    expect((screen.getByLabelText("Answer") as HTMLSelectElement).value).toBe("");
    await userEvent.type(screen.getByLabelText("Find"), "blog");
    await userEvent.click(screen.getByRole("button", { name: "Clear all" }));
    expect(cleared).toHaveBeenCalledOnce();
    expect((screen.getByLabelText("Find") as HTMLInputElement).value).toBe("");
  });
});

describe("HealthMeter", () => {
  it("shows the score as a number with a decorative bar, clamped to 0–100", () => {
    const { container } = render(<HealthMeter score={81.6} />);
    expect(container.textContent).toBe("82");
    expect(container.querySelector(".meter-bar")?.getAttribute("aria-hidden")).toBe("true");
    expect((container.querySelector(".meter-bar i") as HTMLElement).style.width).toBe("81.6%");
    cleanup();
    const { container: c2 } = render(<HealthMeter score={130} />);
    expect((c2.querySelector(".meter-bar i") as HTMLElement).style.width).toBe("100%");
  });
  it("never shows a missing score as 0", () => {
    const { container } = render(<HealthMeter score={null} missing="Not checked yet" />);
    expect(container.textContent).toBe("– Not checked yet");
    expect(container.querySelector(".meter-bar")).toBeNull();
  });
});

describe("NoCheckYet", () => {
  it("keeps the screen's own h1 and offers to start a check", () => {
    render(<NoCheckYet title="Crawl queue" />);
    expect(screen.getByRole("heading", { level: 1, name: "Crawl queue" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Start a check" }).getAttribute("href")).toBe("#/start");
  });
});

describe("DataTable UI-2 options", () => {
  type R = { id: number; url: string; n: number };
  const rows: R[] = [{ id: 1, url: "/a", n: 2 }, { id: 2, url: "/b", n: 5 }];
  it("spreads row props, marks the phone-card wrapper and leaves bare cells unlabelled", async () => {
    const opened = vi.fn();
    render(<DataTable<R> caption="Pages" wrapClassName="rt" flat rows={rows} rowKey={(r) => r.id} onRowClick={opened}
      rowProps={(r) => ({ "aria-current": r.id === 2 ? "true" : undefined, tabIndex: 0 })}
      columns={[{ key: "url", header: "Page", bare: true, cell: (r) => r.url }, { key: "n", header: "Fixes", numeric: true, cell: (r) => r.n }]} />);
    const region = screen.getByRole("region", { name: "Pages" });
    expect(region.className).toContain("rt");
    expect(region.className).toContain("flat");
    const body = screen.getAllByRole("row").slice(1);
    expect(body[1].getAttribute("aria-current")).toBe("true");
    expect(body[1].className).toContain("click");
    const [page, fixes] = within(body[0]).getAllByRole("cell");
    expect(page.hasAttribute("data-label")).toBe(false);
    expect(fixes.getAttribute("data-label")).toBe("Fixes");
    await userEvent.click(body[0]);
    expect(opened).toHaveBeenCalledWith(rows[0]);
  });
});
