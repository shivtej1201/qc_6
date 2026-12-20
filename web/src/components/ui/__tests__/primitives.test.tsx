import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { Breadcrumbs, Button, DataTable, Drawer, EmptyState, Field, Pager, SeoStatusBadge, Skeleton, Stat, StatusBadge, Tabs, type Column } from "..";

afterEach(cleanup);

describe("Button", () => {
  it("is a real button that defaults to type=button", () => {
    render(<Button>Save</Button>);
    expect(screen.getByRole("button", { name: "Save" }).getAttribute("type")).toBe("button");
  });
  it("busy disables it, tells assistive tech, and keeps the label unless busyText is given", () => {
    const onClick = vi.fn();
    const { rerender } = render(<Button busy onClick={onClick}>Export</Button>);
    const b = screen.getByRole("button", { name: "Export" });
    expect(b.hasAttribute("disabled")).toBe(true);
    expect(b.getAttribute("aria-busy")).toBe("true");
    fireEvent.click(b);
    expect(onClick).not.toHaveBeenCalled();
    rerender(<Button busy busyText="Preparing…">Export</Button>);
    expect(screen.getByRole("button", { name: "Preparing…" })).toBeTruthy();
  });
  it("maps variants to the existing .btn classes", () => {
    render(<Button variant="primary" size="small">Go</Button>);
    expect(screen.getByRole("button").className.split(" ").sort()).toEqual(["btn", "primary", "small"]);
  });
});

describe("StatusBadge", () => {
  it("every SEO state is a word, never colour alone, and Not tested is never called a pass", () => {
    const states = ["PASS", "WARNING", "FAIL", "NOT_APPLICABLE", "NOT_TESTED"] as const;
    const words = states.map((s) => { const { container, unmount } = render(<SeoStatusBadge status={s} />); const t = container.textContent; unmount(); return t; });
    expect(words.map((w) => w!.split(":")[0])).toEqual(["Pass", "Warning", "Fail", "Not applicable", "Not tested"]);
    expect(words[4]).toMatch(/never a pass/);
  });
  it("a reason is read after the label and shown on hover", () => {
    const { container } = render(<StatusBadge tone="nt" label="Not tested" reason="the page didn't answer" />);
    const el = container.querySelector(".status")!;
    expect(el.getAttribute("title")).toBe("the page didn't answer");
    expect(el.textContent).toBe("Not tested: the page didn't answer");
    expect(el.getAttribute("data-tone")).toBe("nt");
  });
});

describe("Stat", () => {
  it("a missing value is a dash with the reason, never 0", () => {
    render(<Stat label="Field LCP" value={null} missing="no field data" />);
    const v = document.querySelector(".stat-value")!;
    expect(v.textContent).toBe("—not available: no field data");
    expect(v.textContent).not.toContain("0");
  });
  it("zero is shown as 0", () => {
    render(<Stat label="Failed" value={0} />);
    expect(document.querySelector(".stat-value")!.textContent).toBe("0");
  });
});

type R = { id: number; name: string; n: number | null };
const ROWS: R[] = [{ id: 1, name: "b", n: 2 }, { id: 2, name: "a", n: null }, { id: 3, name: "c", n: 1 }];
const COLS: Column<R>[] = [
  { key: "name", header: "Name", cell: (r) => r.name, sortValue: (r) => r.name },
  { key: "n", header: "Count", numeric: true, cell: (r) => (r.n ?? "—"), sortValue: (r) => r.n },
  { key: "x", header: "Plain", cell: () => "x" },
];
const names = () => screen.getAllByRole("row").slice(1).map((r) => within(r).getAllByRole("cell")[0].textContent);

describe("DataTable", () => {
  it("sorts small data on the client with aria-sort, and keeps missing values last both ways", async () => {
    render(<DataTable caption="Things" columns={COLS} rows={ROWS} rowKey={(r) => r.id} />);
    const count = screen.getByRole("columnheader", { name: /Count/ });
    expect(count.getAttribute("aria-sort")).toBe("none");
    expect(screen.getByRole("columnheader", { name: "Plain" }).hasAttribute("aria-sort")).toBe(false);
    await userEvent.click(within(count).getByRole("button"));
    expect(count.getAttribute("aria-sort")).toBe("ascending");
    expect(names()).toEqual(["c", "b", "a"]);
    await userEvent.click(within(count).getByRole("button"));
    expect(count.getAttribute("aria-sort")).toBe("descending");
    expect(names()).toEqual(["b", "c", "a"]);
  });
  it("hands sorting to the server when onSort is given, and doesn't reorder the rows itself", async () => {
    const onSort = vi.fn();
    render(<DataTable caption="Things" columns={COLS} rows={ROWS} rowKey={(r) => r.id} sort={{ key: "name", desc: false }} onSort={onSort} />);
    await userEvent.click(within(screen.getByRole("columnheader", { name: /Name/ })).getByRole("button"));
    expect(onSort).toHaveBeenCalledWith({ key: "name", desc: true });
    expect(names()).toEqual(["b", "a", "c"]);
  });
  it("labels every cell with its column for the phone card layout", () => {
    render(<DataTable caption="Things" columns={COLS} rows={ROWS} rowKey={(r) => r.id} />);
    const cells = within(screen.getAllByRole("row")[1]).getAllByRole("cell");
    expect(cells.map((c) => c.getAttribute("data-label"))).toEqual(["Name", "Count", "Plain"]);
  });
  it("shows loading, error and empty states instead of a blank table", () => {
    const { rerender } = render(<DataTable caption="Things" columns={COLS} rows={null} loading rowKey={(r) => r.id} />);
    expect(screen.getByRole("status").textContent).toContain("Loading things");
    rerender(<DataTable caption="Things" columns={COLS} rows={null} error="It broke" rowKey={(r) => r.id} />);
    expect(screen.getByText("It broke")).toBeTruthy();
    rerender(<DataTable caption="Things" columns={COLS} rows={[]} empty={{ title: "No things yet" }} rowKey={(r) => r.id} />);
    expect(screen.getByText("No things yet")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });
});

describe("Pager", () => {
  it("disables Previous on the first page and Next on the last", () => {
    const onPage = vi.fn();
    const { rerender } = render(<Pager offset={0} limit={50} count={50} total={120} onPage={onPage} />);
    expect(screen.getByRole("button", { name: "Previous" }).hasAttribute("disabled")).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(onPage).toHaveBeenCalledWith(50);
    rerender(<Pager offset={100} limit={50} count={20} total={120} onPage={onPage} />);
    expect(screen.getByRole("button", { name: "Next" }).hasAttribute("disabled")).toBe(true);
    expect(screen.getByText("101–120 of 120")).toBeTruthy();
  });
});

function DrawerHarness() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button onClick={() => setOpen(true)}>Open</button>
      <Drawer title="Details" open={open} onClose={() => setOpen(false)}><button>First</button><input aria-label="Last" /></Drawer>
    </>
  );
}

describe("Drawer", () => {
  it("is a named modal dialog; focus goes in, wraps with Tab, Escape closes, focus comes back", async () => {
    const user = userEvent.setup();
    render(<DrawerHarness />);
    const opener = screen.getByRole("button", { name: "Open" });
    await user.click(opener);
    const dialog = screen.getByRole("dialog", { name: "Details" });
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(document.activeElement).toBe(within(dialog).getByRole("button", { name: "Close" }));
    await user.tab(); await user.tab();
    expect(document.activeElement).toBe(within(dialog).getByRole("textbox", { name: "Last" }));
    await user.tab();
    expect(document.activeElement).toBe(within(dialog).getByRole("button", { name: "Close" }));   // wrapped
    await user.tab({ shift: true });
    expect(document.activeElement).toBe(within(dialog).getByRole("textbox", { name: "Last" }));   // and back
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(opener);
  });
});

function TabsHarness() {
  const [v, setV] = useState("a");
  return <Tabs label="Views" value={v} onChange={setV} tabs={[{ id: "a", label: "Alpha" }, { id: "b", label: "Beta" }, { id: "c", label: "Gamma" }]}><p>panel {v}</p></Tabs>;
}

describe("Tabs", () => {
  it("one tab stop; arrows, Home and End move and select", async () => {
    const user = userEvent.setup();
    render(<TabsHarness />);
    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((t) => t.getAttribute("tabindex"))).toEqual(["0", "-1", "-1"]);
    tabs[0].focus();
    await user.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Beta" }).getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(screen.getByRole("tab", { name: "Beta" }));
    expect(screen.getByRole("tabpanel").textContent).toBe("panel b");
    await user.keyboard("{End}");
    expect(screen.getByRole("tabpanel").textContent).toBe("panel c");
    await user.keyboard("{ArrowRight}");                    // wraps to the first
    expect(screen.getByRole("tabpanel").textContent).toBe("panel a");
    await user.keyboard("{ArrowLeft}");
    expect(screen.getByRole("tabpanel").textContent).toBe("panel c");
    await user.keyboard("{Home}");
    expect(screen.getByRole("tabpanel").textContent).toBe("panel a");
  });
});

describe("Field", () => {
  it("labels the control and wires hint and error to it", () => {
    render(<Field label="Name" hint="Shown in reports" error="Too long"><input /></Field>);
    const input = screen.getByLabelText("Name");
    expect(input.getAttribute("aria-invalid")).toBe("true");
    const ids = input.getAttribute("aria-describedby")!.split(" ");
    expect(ids.map((id) => document.getElementById(id)!.textContent)).toEqual(["Shown in reports", "Too long"]);
    expect(screen.getByRole("alert").textContent).toBe("Too long");
  });
});

describe("Breadcrumbs, Skeleton and EmptyState", () => {
  it("the last crumb is the current page and isn't a link", () => {
    render(<Breadcrumbs items={[{ label: "site.test", href: "#/today" }, { label: "Analyze" }, { label: "Problems", href: "#/fixes" }]} />);
    const nav = screen.getByRole("navigation", { name: "Breadcrumb" });
    expect(within(nav).getAllByRole("link").map((a) => a.textContent)).toEqual(["site.test"]);
    expect(within(nav).getByText("Problems").getAttribute("aria-current")).toBe("page");
  });
  it("a skeleton announces one loading message and hides its blocks", () => {
    const { container } = render(<Skeleton lines={4} label="Loading pages…" />);
    expect(screen.getByRole("status").textContent).toBe("Loading pages…");
    expect([...container.querySelectorAll(".skeleton-line")].every((e) => e.getAttribute("aria-hidden") === "true")).toBe(true);
  });
  it("an empty state has a title and its action", () => {
    render(<EmptyState title="No checks yet" action={<button>Start a check</button>}>first check</EmptyState>);
    expect(screen.getByText("No checks yet")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Start a check" })).toBeTruthy();
  });
});
