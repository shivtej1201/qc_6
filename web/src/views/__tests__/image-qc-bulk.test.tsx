import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";

/* Image QC bulk review: an editor picks several image problems (or every one shown) and gives them one decision in one
   request; a viewer gets no checkboxes; a new filter clears the pick. */
vi.mock("../../main", () => ({ go: vi.fn() }));
vi.mock("../../motion", () => ({ useViewMotion: () => ({ current: null }), countTo: () => {}, flash: () => {}, slideIn: () => {} }));

const item = (fix_id: number, rule: string, image: string, verdict: "confirmed" | "needs_review") => ({
  fix_id, rule, image, image_key: `url:${image}`, title: rule, severity: "medium", status: "open", verdict, confidence: null,
  pages: 1, findings_confirmed: verdict === "confirmed" ? 1 : 0, findings_needs_review: verdict === "confirmed" ? 0 : 1,
  example_page: "https://shop.test/p/1", reason: "measured", evidence: {}, decision: null, decision_note: "", decided_at: null });
let canEdit = true;
const calls: { ids: number[]; decision: string; note: string }[] = [];
const queries: Record<string, string>[] = [];
vi.mock("../../api", async (orig) => {
  const real = await orig<typeof import("../../api")>();
  return { ...real, api: { ...real.api,
    imageQc: async (_sid: number, q: Record<string, string>) => {
      queries.push(q);
      const items = [item(1, "IMG_EXCESSIVE_CROP", "https://shop.test/a.jpg", "needs_review"),
        item(2, "IMG_DISTORTED", "https://shop.test/b.jpg", "confirmed"), item(3, "IMG_DISTORTED", "https://shop.test/c.jpg", "confirmed")];
      return { run_id: 7, rules: [{ rule: "IMG_DISTORTED", images: 2 }, { rule: "IMG_EXCESSIVE_CROP", images: 1 }],
        totals: { images: 3, confirmed: 2, needs_review: 1, needs_review_undecided: 1 }, items, items_total: 3, items_shown: 3,
        headline: "3 image problems", decisions: [], can_edit: canEdit, notes: null };
    },
    imageReviewMany: async (_sid: number, ids: number[], decision: string, note = "") => {
      calls.push({ ids, decision, note });
      return { decision, images: ids.map((i) => ({ rule: "R", image_key: `k${i}`, fix_ids: [i] })), refused: [],
        fixes_moved: ids.map((i) => ({ fix_id: i, from: "open", to: "wont_fix" })) };
    },
  } };
});

const { ImageQcPanel } = await import("../ImageQc");
const { ToastProvider } = await import("../../ui");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const site = { id: 3, name: "shop.test", base_url: "https://shop.test", primary_host: "shop.test", settings: {} };
const wrap = (n: ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ToastProvider>{n}</ToastProvider></QueryClientProvider>);

afterEach(() => { cleanup(); calls.length = 0; queries.length = 0; canEdit = true; });

describe("Image QC bulk review", () => {
  it("gives the picked problems one decision and a note in one request", async () => {
    wrap(<ImageQcPanel site={site as never} />);
    const bar = await screen.findByRole("group", { name: "Review the selected image problems" });
    const fp = () => Array.from(bar.querySelectorAll("button")).find((b) => b.textContent === "False positive") as HTMLButtonElement;
    expect(fp().disabled).toBe(true);                                     // nothing picked yet
    fireEvent.click(screen.getByLabelText("Select IMG_EXCESSIVE_CROP a.jpg"));
    fireEvent.click(screen.getByLabelText("Select IMG_DISTORTED c.jpg"));
    expect(bar.textContent).toContain("2 selected");
    fireEvent.change(screen.getByLabelText("Note for the selected image problems (optional)"), { target: { value: "by design" } });
    fireEvent.click(fp());
    await waitFor(() => expect(calls).toEqual([{ ids: [1, 3], decision: "false_positive", note: "by design" }]));
    expect(await screen.findByText(/False positive: 2 picture\(s\), 2 fix\(es\) updated\./)).toBeTruthy();
    await waitFor(() => expect(bar.textContent).toContain("0 selected"));
  });

  it("selects every problem shown, and a new filter clears the pick", async () => {
    wrap(<ImageQcPanel site={site as never} />);
    const all = await screen.findByRole("button", { name: "Select all shown" });
    fireEvent.click(all);
    const bar = screen.getByRole("group", { name: "Review the selected image problems" });
    expect(bar.textContent).toContain("3 selected");
    fireEvent.change(screen.getByLabelText("Rule"), { target: { value: "IMG_DISTORTED" } });
    await waitFor(() => expect(queries[queries.length - 1]).toMatchObject({ rule: "IMG_DISTORTED" }));
    expect((await screen.findByRole("group", { name: "Review the selected image problems" })).textContent).toContain("0 selected");
    fireEvent.click(screen.getByRole("button", { name: "Select all shown" }));
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(screen.getByRole("group", { name: "Review the selected image problems" }).textContent).toContain("0 selected");
  });

  it("shows a viewer no checkboxes and no bulk buttons", async () => {
    canEdit = false;
    wrap(<ImageQcPanel site={site as never} />);
    expect(await screen.findByText("3 image problems")).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Review the selected image problems" })).toBeNull();
    expect(screen.queryAllByRole("checkbox")).toHaveLength(0);
  });
});
