import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";

/* Phase 3.5 Report Centre panel with the API mocked: one row per report the check can give, each with its state
   (not built / waiting / building / ready with size and build time / failed with the reason), Build, Rebuild and Try
   again, the kept copy's download while a rebuild waits, and earlier builds. The package is never listed here. */
vi.mock("../../main", () => ({ go: vi.fn() }));
vi.mock("../../motion", () => ({ useViewMotion: () => ({ current: null }), countTo: () => {}, flash: () => {}, slideIn: () => {} }));

const built: { run: number; kind?: string }[] = [];
const job = (id: number, kind: string, status: string, extra: Record<string, unknown> = {}) => ({
  id, run_id: 7, kind, label: kind, file_name: `qc-${kind}.xlsx`, status, size_bytes: status === "ready" || status === "replaced" ? 2_621_440 : null,
  files: 1, rows: {}, seconds: status === "ready" ? 4.2 : null, error: null, downloads: 0, created_at: "2026-12-20T10:00:00Z",
  finished_at: status === "queued" ? null : "2026-12-20T10:01:00Z", download: status === "ready" ? `/api/v2/reports/${id}/download` : null, ...extra });
let reports: unknown[] = [];

vi.mock("../../api", async (orig) => {
  const real = await orig<typeof import("../../api")>();
  return {
    ...real,
    api: {
      ...real.api,
      runReports: async () => ({ reports }),
      buildReport: async (run: number, kind?: string) => { built.push({ run, kind }); return { building: true, id: 99, kind }; },
    },
  };
});

const { ReportCentre } = await import("../Reports");
const { ToastProvider } = await import("../../ui");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const wrap = (n: ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ToastProvider>{n}</ToastProvider></QueryClientProvider>);
const check = (can: { summary: boolean; page_reports: boolean; package: boolean; content?: boolean }) => ({
  id: 7, kind: "full", status: "completed", spot: null, pages: 90, score: 81, created_at: null, finished_at: null, can,
  package: null, package_pending: null }) as any;

afterEach(() => { cleanup(); built.length = 0; reports = []; });

describe("Report Centre", () => {
  it("shows every report's state, size and build time, and never the package", async () => {
    reports = [
      job(1, "package", "ready", { file_name: "QC-report.zip" }),
      job(12, "management", "ready"),
      job(11, "management", "replaced"),
      job(13, "full_audit", "building"),
      job(14, "one_sheet", "failed", { error: "No space left on device" }),
      job(15, "non_domain", "queued"),
      job(10, "seo_workbook", "ready"),
      job(16, "seo_workbook", "queued"),
    ];
    wrap(<ReportCentre c={check({ summary: true, page_reports: true, package: true })} toast={() => {}} />);
    const panel = await screen.findByRole("region", { name: "Report Centre" });
    await within(panel).findByText("Management report (Excel)");
    const row = (kind: string) => panel.querySelector(`li[data-kind="${kind}"]`) as HTMLElement;
    expect([...panel.querySelectorAll(":scope li[data-kind]")].map((e) => e.getAttribute("data-kind")))
      .toEqual(["management", "full_audit", "one_sheet", "non_domain", "seo_workbook", "seo_data", "summary_pdf"]);
    expect(panel.textContent).not.toContain("QC-report.zip");

    expect(within(row("management")).getByText("Ready")).toBeTruthy();
    expect(row("management").textContent).toContain("2.5 MB · built in 4.2 s");
    expect(within(row("management")).getByRole("link", { name: "Download the kept Management report (Excel)" }).getAttribute("href"))
      .toBe("/api/v2/reports/12/download");
    expect(within(row("management")).getByText("Earlier builds (1)")).toBeTruthy();

    expect(within(row("full_audit")).getAllByText("Building").length).toBeGreaterThan(0);
    expect((within(row("full_audit")).getByRole("button", { name: /Building Full audit workbook/ }) as HTMLButtonElement).disabled).toBe(true);

    expect(within(row("one_sheet")).getByRole("alert").textContent).toBe("No space left on device");
    expect(within(row("one_sheet")).getByRole("button", { name: "Try again: Excel, one sheet in the background" })).toBeTruthy();

    expect(within(row("non_domain")).getByText("Waiting")).toBeTruthy();
    // a rebuild that waits keeps the earlier copy downloadable
    expect(row("seo_workbook").textContent).toContain("the earlier copy stays downloadable");
    expect(within(row("seo_workbook")).getByRole("link", { name: "Download the kept SEO workbook (Excel)" })).toBeTruthy();

    expect(row("summary_pdf").textContent).toContain("Not built yet");
  });

  it("builds a report in the background when asked", async () => {
    wrap(<ReportCentre c={check({ summary: true, page_reports: true, package: true })} toast={() => {}} />);
    const btn = await screen.findByRole("button", { name: "Build Summary for people (PDF) in the background" });
    await userEvent.click(btn);
    expect(built).toEqual([{ run: 7, kind: "summary_pdf" }]);
  });

  it("lists the content quality report for a check with a content analysis, and builds it in the background", async () => {
    reports = [job(21, "content_quality", "failed", { error: "This check has no content analysis." })];
    wrap(<ReportCentre c={check({ summary: false, page_reports: false, package: true, content: true })} toast={() => {}} />);
    const panel = await screen.findByRole("region", { name: "Report Centre" });
    await within(panel).findByText("Content quality report (Excel)");
    expect([...panel.querySelectorAll(":scope li[data-kind]")].map((e) => e.getAttribute("data-kind"))).toEqual(["content_quality"]);
    const row = panel.querySelector('li[data-kind="content_quality"]') as HTMLElement;
    expect(within(row).getByRole("alert").textContent).toBe("This check has no content analysis.");
    await userEvent.click(within(row).getByRole("button", { name: "Try again: Content quality report (Excel) in the background" }));
    expect(built).toEqual([{ run: 7, kind: "content_quality" }]);
    cleanup();
    const { container } = wrap(<ReportCentre c={check({ summary: false, page_reports: true, package: true, content: false })} toast={() => {}} />);
    await within(await screen.findByRole("region", { name: "Report Centre" })).findByText("SEO workbook (Excel)");
    expect(container.querySelector('li[data-kind="content_quality"]')).toBeNull();
  });

  it("offers only what the check can give", async () => {
    wrap(<ReportCentre c={check({ summary: false, page_reports: true, package: true })} toast={() => {}} />);
    const panel = await screen.findByRole("region", { name: "Report Centre" });
    await within(panel).findByText("SEO workbook (Excel)");
    expect(panel.querySelector('li[data-kind="summary_pdf"]')).toBeNull();
    cleanup();
    const { container } = wrap(<ReportCentre c={check({ summary: false, page_reports: false, package: true })} toast={() => {}} />);
    expect(container.querySelector(".rep-centre")).toBeNull();
  });
});
