import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

/* Phase 5 (F2): the "Download report" menu makes Excel and PDF files the same way as the Reports screen: one at a time,
   "Preparing… N s" while the server works, the failure in words. Streamed or stored files stay plain links. */
let release: (() => void) | null = null;
let fail = false;
const asked: string[] = [];
vi.mock("../../api", async (orig) => {
  const real = await orig<typeof import("../../api")>();
  return {
    ...real,
    getFile: (u: string) => {
      asked.push(u);
      return new Promise((ok, no) => {
        release = () => fail ? no(Object.assign(new Error("x"), { title: "Busy", detail: "Try again in a minute." }))
          : ok({ blob: new Blob(["x"]), name: "file.xlsx" });
      });
    },
  };
});

const { DownloadMenu, ToastProvider } = await import("../../ui");
const wrap = () => render(<ToastProvider><DownloadMenu siteId={3} run={9} /></ToastProvider>);

afterEach(() => { cleanup(); asked.length = 0; release = null; fail = false; });

describe("Download report menu", () => {
  it("makes Excel and PDF files while you wait, one at a time, and keeps streamed files as links", async () => {
    URL.createObjectURL = vi.fn(() => "blob:x");
    URL.revokeObjectURL = vi.fn();
    const { container } = wrap();
    const menu = container.querySelector("details.menu") as HTMLElement;
    expect(within(menu).getByRole("link", { name: /^CSV/ }).getAttribute("href")).toBe("/api/v2/sites/3/export.csv?run=9");
    expect(within(menu).getByRole("link", { name: /Complete report \(ZIP\)/ }).getAttribute("href")).toBe("/api/v2/runs/9/report.zip");
    expect(within(menu).getByRole("link", { name: /Crawl file/ })).toBeTruthy();
    const mgmt = within(menu).getByRole("button", { name: "Download Management report (Excel)" });
    await userEvent.click(mgmt);
    expect(asked).toEqual(["/api/v2/sites/3/export.report.xlsx?run=9"]);
    expect(mgmt.textContent).toContain("Preparing… 0 s");
    for (const b of within(menu).getAllByRole("button")) expect((b as HTMLButtonElement).disabled).toBe(true);
    release!();
    await waitFor(() => expect((mgmt as HTMLButtonElement).disabled).toBe(false));
    expect(mgmt.textContent).not.toContain("Preparing");
    expect(URL.createObjectURL).toHaveBeenCalled();
  });

  it("says why a file couldn't be made, next to it, and lets you try again", async () => {
    fail = true;
    const { container } = wrap();
    const pdf = within(container).getByRole("button", { name: "Download SEO report (PDF)" });
    await userEvent.click(pdf);
    release!();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("Try again in a minute.");
    expect(alert.closest("li")).toBe(pdf.closest("li"));
    expect((pdf as HTMLButtonElement).disabled).toBe(false);
  });
});
