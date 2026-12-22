import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { MenuButton, SegmentedControl, SiteSwitcher } from "..";

/* UI-1 shell pieces: the display / account menu button, the segmented control and the site switcher. */
afterEach(cleanup);

describe("MenuButton", () => {
  const setup = () => render(
    <div>
      <MenuButton label="Display" text="Display">{(close) => <><button type="button">Light</button><button type="button" onClick={close}>Done</button></>}</MenuButton>
      <p>outside</p>
    </div>);

  it("opens a labelled panel, moves focus into it and reports the state", async () => {
    setup();
    const btn = screen.getByRole("button", { name: "Display" });
    expect(btn.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("group", { name: "Display" })).toBeNull();
    await userEvent.click(btn);
    expect(btn.getAttribute("aria-expanded")).toBe("true");
    const panel = screen.getByRole("group", { name: "Display" });
    expect(btn.getAttribute("aria-controls")).toBe(panel.id);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Light" }));
  });
  it("Escape closes it and gives focus back to the button", async () => {
    setup();
    const btn = screen.getByRole("button", { name: "Display" });
    await userEvent.click(btn);
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("group", { name: "Display" })).toBeNull();
    expect(document.activeElement).toBe(btn);
  });
  it("a click outside closes it; the close callback closes it too", async () => {
    setup();
    await userEvent.click(screen.getByRole("button", { name: "Display" }));
    fireEvent.mouseDown(screen.getByText("outside"));
    expect(screen.queryByRole("group", { name: "Display" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Display" }));
    await userEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("group", { name: "Display" })).toBeNull();
  });
  it("moving to another screen closes it", async () => {
    setup();
    await userEvent.click(screen.getByRole("button", { name: "Display" }));
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    await screen.findByText("outside");
    expect(screen.queryByRole("group", { name: "Display" })).toBeNull();
  });
  it("an icon-only button still has an accessible name", () => {
    render(<MenuButton label="Account" icon={<svg />}>{() => <a href="#/account">Your account</a>}</MenuButton>);
    expect(screen.getByRole("button", { name: "Account" })).toBeTruthy();
  });
});

describe("SegmentedControl", () => {
  function Harness({ onChange = () => {} }: { onChange?: (v: string) => void }) {
    const [v, setV] = useState<"list" | "board" | "map">("list");
    return <SegmentedControl label="Layout" value={v} onChange={(x) => { setV(x); onChange(x); }}
      options={[{ value: "list", label: "List", count: 3 }, { value: "board", label: "Board" }, { value: "map", label: "Map", count: null }]} />;
  }
  it("is a labelled group of toggle buttons with one pressed", () => {
    render(<Harness />);
    expect(screen.getByRole("group", { name: "Layout" })).toBeTruthy();
    // the count is part of the name, as the old "Needs you · 3" buttons were
    expect(screen.getByRole("button", { name: "List · 3" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "Board" }).getAttribute("aria-pressed")).toBe("false");
    expect(screen.getByRole("button", { name: "Map" })).toBeTruthy();       // null count: no dangling separator
  });
  it("click chooses; one tab stop; arrows, Home and End move and choose", async () => {
    const seen: string[] = [];
    render(<Harness onChange={(v) => seen.push(v)} />);
    const [list, board, map] = screen.getAllByRole("button");
    expect([list, board, map].map((b) => b.tabIndex)).toEqual([0, -1, -1]);
    await userEvent.click(board);
    expect(board.getAttribute("aria-pressed")).toBe("true");
    board.focus();
    await userEvent.keyboard("{ArrowRight}");
    expect(document.activeElement).toBe(map);
    expect(map.getAttribute("aria-pressed")).toBe("true");
    await userEvent.keyboard("{ArrowRight}");                                  // wraps
    expect(document.activeElement).toBe(list);
    await userEvent.keyboard("{End}");
    expect(document.activeElement).toBe(map);
    await userEvent.keyboard("{Home}{ArrowLeft}");
    expect(document.activeElement).toBe(map);
    expect(seen).toEqual(["board", "map", "list", "map", "list", "map"]);
  });
});

describe("SiteSwitcher", () => {
  it("renders nothing without sites", () => {
    const { container } = render(<SiteSwitcher sites={[]} onPick={() => {}} />);
    expect(container.innerHTML).toBe("");
  });
  it("is a labelled select listing every site that reports the choice", async () => {
    const onChange = vi.fn();
    render(<SiteSwitcher sites={[{ id: 1, primary_host: "shop.example" }, { id: 2, primary_host: "blog.example" }]} value={1} onPick={onChange} />);
    const sel = screen.getByRole("combobox", { name: "Site" });
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["shop.example", "blog.example"]);
    await userEvent.selectOptions(sel, "2");
    expect(onChange).toHaveBeenCalledWith(2);
  });
});
