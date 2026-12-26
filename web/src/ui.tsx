import { createContext, useCallback, useContext, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { keyPart } from "./query";
import { getFile, type CountsStatus, type Fix, type FixCounts, type FixStatus, type Severity } from "./api";

// ------------------------------------------------------------------ formatting (design spec §2)
export function count(n: number | null | undefined, system: "in" | "intl" = "in"): string {
  if (n === null || n === undefined || Number.isNaN(n)) return "—";
  return Math.round(n).toLocaleString(system === "in" ? "en-IN" : "en-US");
}
// ------------------------------------------------------------------ Phase 3.4: how a fix's pages were counted
export const NOT_RECORDED = "Count method not recorded";
export const CHECK_DELETED = "Count method unavailable (check deleted)";
/** The label for a number without a record: counted before 3.4, or its check was deleted (Phase 3.4.1). */
export function unrecordedLabel(status?: CountsStatus | null): string {
  return status === "check_deleted" ? CHECK_DELETED : NOT_RECORDED;
}
const pl = (n: number, w = "page") => `${w}${n === 1 ? "" : "s"}`;
/** Full wording (D3): "Found on 3 of 4 pages checked · counted as 5,000 pages (all pages of the Product template)".
 * c null/undefined = counted before 3.4: the legacy number, labelled. */
export function countText(c: FixCounts | null | undefined, legacy: number, status?: CountsStatus | null): string {
  if (!c) return `${count(legacy)} ${pl(legacy)} · ${unrecordedLabel(status)}`;
  const of = c.pages_checked !== null && c.pages_found <= c.pages_checked
    ? ` of ${count(c.pages_checked)} ${pl(c.pages_checked)} checked` : ` ${pl(c.pages_found)}`;
  let out = `Found on ${count(c.pages_found)}${of}`;
  if (c.count_method === "projected") {
    out += ` · counted as ${count(c.pages_counted)} pages (all pages of the ${c.projection?.template_name || "matching"} template)`;
  } else if (c.pages_counted !== c.pages_found) {
    out += ` · counted as ${count(c.pages_counted)} ${pl(c.pages_counted)}`;
  }
  if (c.examples_stored < c.pages_found) out += ` · ${count(c.examples_stored)} example ${pl(c.examples_stored)} listed`;
  return out;
}
/** Table form: "5,000 · projected from 3 of 4" / "1,240 · measured" / "1,240 · Count method not recorded". */
export function countShort(c: FixCounts | null | undefined, legacy: number, status?: CountsStatus | null): string {
  if (!c) return `${count(legacy)} · ${unrecordedLabel(status)}`;
  if (c.count_method === "projected") {
    return `${count(c.pages_counted)} · projected from ${count(c.pages_found)}${c.pages_checked !== null ? ` of ${count(c.pages_checked)}` : ""}`;
  }
  return `${count(c.pages_counted)} · measured`;
}
/** The method word shown under a number (never colour alone). */
export function countMethod(c: FixCounts | null | undefined, status?: CountsStatus | null): string {
  return !c ? unrecordedLabel(status) : c.count_method;
}

/* What kind of check a run is, in words (the same words everywhere a run is listed). */
export const RUN_KIND: Record<string, string> = { full: "Full check", coverage: "Page check", visit: "Real-browser visits", journey: "Journeys" };
export function runKind(r: { kind: string; spot?: { label: string } | null; options?: Record<string, any> }): string {
  if (r.spot) return `Spot check: ${r.spot.label}`;
  if (r.options?.imported_from) return "Imported from V5";
  return RUN_KIND[r.kind] || r.kind;
}

export function ago(iso?: string | null): string {
  if (!iso) return "";
  const t = new Date(iso).getTime();
  const s = Math.round((Date.now() - t) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short" }) + ", " +
    new Date(iso).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" });
}
export function day(iso: string): string {
  return new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short" });
}
export const STATUS_TEXT: Record<FixStatus, string> = {
  open: "Open", in_progress: "In progress", fixed_pending_check: "Fixed — waiting for check", verified: "Verified", wont_fix: "Won't fix", superseded: "Replaced by more specific issues",
};
export function statusPill(f: Pick<Fix, "status" | "regressed">) {
  if (f.regressed && f.status === "open") return <span className="pill new">Regressed</span>;
  const cls = f.status === "verified" ? "good" : f.status === "in_progress" ? "warn" : f.status === "fixed_pending_check" ? "good" : "";
  return <span className={`pill ${cls}`}>{STATUS_TEXT[f.status]}</span>;
}
// what kind of measurement a number is (qc6/evidence.py); the text carries the meaning, never the colour alone
export type EvidenceType = "FIELD" | "LAB" | "REAL_BROWSER" | "CRAWLER_ESTIMATE";
export const EVIDENCE: Record<EvidenceType, [string, string]> = {
  FIELD: ["Field data", "Real Chrome users (CrUX), 75th percentile"],
  LAB: ["Lab test", "One simulated page load (Lighthouse), not real users"],
  REAL_BROWSER: ["Real browser", "QC's own browser visit: a real browser, but not real users"],
  CRAWLER_ESTIMATE: ["Crawler estimate", "From the crawler: not a browser load and not a Core Web Vital"],
};
export function EvidenceBadge({ type }: { type: string }) {
  const [label, hint] = EVIDENCE[type as EvidenceType] || [type, ""];
  return <span className={`pill ev${type === "CRAWLER_ESTIMATE" ? " estimate" : ""}`} title={hint} data-evidence={type}>{label}</span>;
}
export function Sev({ s }: { s: Severity }) {
  return <span className={`sev ${s}`}>{s[0].toUpperCase() + s.slice(1)}</span>;
}
export function Avatar({ name }: { name?: string | null }) {
  if (!name) return <span className="avatar none" title="Unassigned">?</span>;
  return <span className="avatar" title={name}>{name.split(/\s+/).map((p) => p[0]).slice(0, 2).join("").toUpperCase()}</span>;
}

// ------------------------------------------------------------------ icons (Lucide-style strokes)
const PATHS: Record<string, string> = {
  today: "M4 12a8 8 0 1 0 16 0 8 8 0 0 0-16 0zM12 7v5l3 2",
  live: "M3 12h4l2-6 4 12 2-6h6",
  fix: "M9 11l3 3 8-8M20 12v6a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h9",
  page: "M7 3h7l5 5v13H7zM14 3v5h5",
  journey: "M5 19a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM19 9a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM7 17h6a3 3 0 0 0 0-6h-2a3 3 0 0 1 0-6h6",
  plug: "M9 2v5M15 2v5M6 7h12v4a6 6 0 0 1-12 0zM12 17v5",
  shield: "M12 3l8 3v6c0 4.5-3.4 8-8 9-4.6-1-8-4.5-8-9V6z",
  desktop: "M3 5h18v11H3zM8 20h8M12 16v4",
  mobile: "M8 3h8v18H8zM11 18h2",
  up: "M4 17l6-6 4 4 6-8",
  growth: "M3 17l6-6 4 4 8-8M15 7h6v6",
  search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM20 20l-4-4",
  menu: "M4 7h16M4 12h16M4 17h16",
  close: "M6 6l12 12M18 6L6 18",
  more: "M5 12h.01M12 12h.01M19 12h.01",
  link: "M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1",
  play: "M7 5l12 7-12 7z",
  layers: "M12 3l9 5-9 5-9-5zM3 13l9 5 9-5",
  settings: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z",
  pause: "M9 6v12M15 6v12",
  database: "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3",
  mail: "M3 6h18v12H3zM3 7l9 6 9-6",
  calendar: "M4 6h16v14H4zM4 10h16M8 3v5M16 3v5M8 14h3v3H8z",
  pulse: "M3 12h4l2.5-6 5 12 2.5-6H21",
  gauge: "M4 18a8 8 0 1 1 16 0M12 18l4-6M12 18h.01",
  history: "M3 12a9 9 0 1 0 2.6-6.4M3 4v4h4M12 7v5l3 2",
  report: "M6 3h9l4 4v14H6zM15 3v4h4M9 12h7M9 16h7",
  swatch: "M4 4h6v16H4zM10 9l5-5 5 5-10 10M10 20h10v-6",
  image: "M4 5h16v14H4zM4 16l5-5 4 4 3-3 4 4M15 9h.01",
  sun: "M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM12 1v2M12 21v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M1 12h2M21 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4",
  user: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21a8 8 0 0 1 16 0",
  "panel-close": "M4 4h16v16H4zM9 4v16M16 10l-2 2 2 2",
  "panel-open": "M4 4h16v16H4zM9 4v16M14 10l2 2-2 2",
  chevron: "M6 9l6 6 6-6",
};
export function Icon({ name }: { name: string }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d={PATHS[name] || ""} fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

// ------------------------------------------------------------------ toast
const ToastCtx = createContext<(msg: string) => void>(() => {});
export const useToast = () => useContext(ToastCtx);
export function ToastProvider({ children }: { children: ReactNode }) {
  const [msg, setMsg] = useState<string | null>(null);
  const timer = useRef<number>();
  const show = useCallback((m: string) => {
    setMsg(m);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setMsg(null), 3200);
  }, []);
  return (
    <ToastCtx.Provider value={show}>
      {children}
      {/* the live region stays in the page so screen readers announce each new message (revamp R1) */}
      <div className="toast-region" role="status" aria-live="polite">{msg && <div className="toast">{msg}</div>}</div>
    </ToastCtx.Provider>
  );
}

// ------------------------------------------------------------------ data hook
// Every screen loads through this hook, which runs on TanStack Query: requests for the same
// thing are shared, a screen you come back to shows what it had while it refreshes, and
// `reload` refetches. The key is the call site (its position in the tree and the loader's
// source) plus the dependencies, so two different screens never share an answer by accident.
/* Loads data through React Query. Without `share`, each component keeps its own cache entry (keyed by where it is),
   as before. With `share` (a name for the request, e.g. "runs"), every component asking for the same name and deps
   uses one cache entry: one request, the same data everywhere (UI-1). Only share requests whose result depends on
   nothing but the deps. */
export function useLoad<T>(fn: () => Promise<T>, deps: unknown[], share?: string): { data: T | null; error: string | null; reload: () => void; loading: boolean } {
  const where = useId();
  const q = useQuery<T, { detail?: string; message?: string }>({
    queryKey: share ? ["api", share, ...deps.map(keyPart)] : ["load", where, fn.toString(), ...deps.map(keyPart)],
    queryFn: fn,
    placeholderData: keepPreviousData,
  });
  const e = q.error;
  return {
    data: q.data ?? null,
    error: q.isError && e ? (e.detail || e.message || String(e)) : null,
    loading: q.isFetching,
    reload: () => { void q.refetch(); },
  };
}

export function ErrorBox({ text, onRetry }: { text: string; onRetry?: () => void }) {
  return (
    <div className="error-box" role="alert">
      <p className="m-0">{text}</p>
      {onRetry && <button type="button" className="btn mt-2.5" onClick={onRetry}>Try again</button>}
    </div>
  );
}

export async function copyText(text: string): Promise<boolean> {
  try { await navigator.clipboard.writeText(text); return true; } catch { return false; }
}

export function Spark({ values }: { values: number[] }) {
  if (values.length < 2) return null;
  const min = Math.min(...values) - 2, max = Math.max(...values) + 2;
  const pts = values.map((v, i) => [(i / (values.length - 1)) * 300, 52 - ((v - min) / Math.max(1, max - min)) * 46]);
  const d = pts.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`).join(" ");
  const last = pts[pts.length - 1];
  return (
    <svg className="spark" viewBox="0 0 300 56" preserveAspectRatio="none" role="img"
      aria-label={`Health score trend from ${Math.round(values[0])} to ${Math.round(values[values.length - 1])}`}>
      <path d={`${d} L300 56 L0 56 Z`} fill="var(--signal-soft)" />
      <path d={d} fill="none" stroke="var(--signal)" strokeWidth="2" vectorEffect="non-scaling-stroke" />
      <circle cx={last[0]} cy={last[1]} r="3.5" fill="var(--signal)" />
    </svg>
  );
}


/* Report downloads in one menu: PDF summary, Excel (one sheet), CSV, ZIP (the CSV, compressed). */
/* A drop-down opened near the left of a narrow screen would hang off it: move it back inside, 12 px from the edges. */
export function fitToScreen(el: HTMLElement, gap = 12) {
  el.style.left = ""; el.style.right = "";
  const w = document.documentElement.clientWidth;
  let r = el.getBoundingClientRect();
  if (r.left < gap) { el.style.right = "auto"; el.style.left = "0px"; r = el.getBoundingClientRect(); }
  if (r.right > w - gap) el.style.left = `${parseFloat(el.style.left || "0") - (r.right - (w - gap))}px`;
  r = el.getBoundingClientRect();
  if (r.left < gap) el.style.left = `${parseFloat(el.style.left || "0") + (gap - r.left)}px`;
}

/* A file the server makes while you wait (Excel, PDF): fetched with the app's headers, one at a time, with the seconds
   so far, then saved under the server's file name; a failure is kept as words. Shared by the Reports screen and the
   "Download report" menu (Phase 5, F2), so both behave the same. */
export function useMadeOnRequest() {
  const toast = useToast();
  const [url, setUrl] = useState<string | null>(null);
  const [since, setSince] = useState<number | null>(null);
  const [secs, setSecs] = useState(0);
  const [err, setErr] = useState<{ url: string; text: string } | null>(null);
  useEffect(() => {
    if (since == null) return;
    const t = window.setInterval(() => setSecs(Math.round((Date.now() - since) / 1000)), 1000);
    return () => window.clearInterval(t);
  }, [since]);
  const get = async (u: string) => {
    if (since != null) return;                          // one at a time
    setErr(null); setSecs(0); setUrl(u); setSince(Date.now());
    try {
      const { blob, name } = await getFile(u);
      const href = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = href; a.download = name; document.body.appendChild(a); a.click(); a.remove();
      window.setTimeout(() => URL.revokeObjectURL(href), 10000);
      toast(`Downloaded ${name}`);
    } catch (e: any) { setErr({ url: u, text: e.detail || e.title || e.message }); }
    finally { setSince(null); setUrl(null); }
  };
  return { get, busy: since != null, url, secs, err };
}

/* Files streamed or already stored start at once and stay plain links; the rest are made while you wait. */
const AT_ONCE = /\/export\.csv|\/report\.zip|\/crawl-file/;

export function DownloadMenu({ siteId, run }: { siteId: number; run?: number | null }) {
  const q = run ? `?run=${run}` : "";
  const items: [string, string, string][] = [
    [`/api/v2/sites/${siteId}/export.report.xlsx${q}`, "Management report (Excel)", "Dashboard with charts, pivot summary, non-200 links, tickets: small, ready to present"],
    [`/api/v2/sites/${siteId}/export.workbook.xlsx${q}`, "Full audit workbook (Excel)", "Executive summary, sitemap progress, business / language / page type, status, issues, broken, redirect, external URLs, QC problems"],
    [`/api/v2/sites/${siteId}/report.pdf${q}`, "PDF summary", run ? "this check, for people" : "one page for people"],
    [`/api/v2/sites/${siteId}/export.xlsx${q}`, "Excel, one sheet", "summary, problems, every page row: small"],
    [`/api/v2/sites/${siteId}/export.csv${q}`, "CSV", "the same, as plain text"],
    [`/api/v2/sites/${siteId}/export.zip${q}`, "ZIP", "the CSV compressed: smallest"],
    ...(run ? [[`/api/v2/runs/${run}/seo/report.pdf`, "SEO report (PDF)", "the 12 SEO elements over every page, top problems, what to do first"] as [string, string, string]] : []),
    ...(run ? [[`/api/v2/runs/${run}/seo/report.xlsx`, "SEO workbook (Excel)", "every SEO rule, problem and page, canonical / mobile / hreflang records"] as [string, string, string]] : []),
    ...(run ? [[`/api/v2/runs/${run}/non-domain.xlsx`, "Non-domain URL audit (Excel)", "URLs on other hosts: QA / UAT / dev / staging, other subdomains, external, with template and component"] as [string, string, string]] : []),
    ...(run ? [[`/api/v2/runs/${run}/report.zip`, "Complete report (ZIP)", "summary Excel files and every link, unique URL, image, SEO fact and issue as CSV"] as [string, string, string]] : []),
    ...(run ? [[`/api/v2/sites/${siteId}/runs/${run}/crawl-file`, "Crawl file (.qccrawl)", "the whole check in one file, to keep or open again in QC (All pages › Structure)"] as [string, string, string]] : []),
  ];
  const list = useRef<HTMLUListElement>(null);
  const made = useMadeOnRequest();
  return (
    <details className="menu" onToggle={(e) => (e.currentTarget as HTMLDetailsElement).open && list.current && fitToScreen(list.current)}>
      <summary className="btn"><Icon name="page" />Download report</summary>
      <ul role="list" ref={list}>
        {items.map(([u, l, d]) => AT_ONCE.test(u) ? (
          <li key={u}><a href={u} download><b>{l}</b><span>{d}</span></a></li>
        ) : (
          <li key={u}>
            <button type="button" className="menu-file" onClick={() => made.get(u)} disabled={made.busy} aria-label={`Download ${l}`}>
              <b>{l}</b><span>{made.url === u ? <><span className="spinner" aria-hidden="true" />Preparing… {made.secs} s</> : d}</span>
            </button>
            {made.err?.url === u && <span className="menu-err" role="alert">{made.err.text}</span>}
          </li>
        ))}
        <li className="sr-only" role="status">{made.busy ? "Preparing the file" : ""}</li>
        <li><a href={`#/reports${run ? `?run=${run}` : ""}`}><b>All reports</b><span>every report of every check, with previews and history</span></a></li>
      </ul>
    </details>
  );
}


/* A modal "are you sure": what will go, a red confirm button, Esc / Cancel to back out. Focus stays inside. */
export function Confirm({ title, children, confirmText, onConfirm, onClose, typeToConfirm }: {
  title: string; children: ReactNode; confirmText: string; onConfirm: () => Promise<void> | void; onClose: () => void; typeToConfirm?: string }) {
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    box.current?.querySelector<HTMLElement>(typeToConfirm ? "input" : "button.quiet")?.focus();
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      if (e.key === "Tab" && box.current) {
        const els = [...box.current.querySelectorAll<HTMLElement>("button, input")].filter((x) => !x.hasAttribute("disabled"));
        const first = els[0], last = els[els.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    };
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("keydown", key); prev?.focus?.(); };
  }, []);
  const ok = !typeToConfirm || typed.trim() === typeToConfirm;
  return (
    <>
      <div className="palette-back" onClick={onClose} />
      <div className="dialog" role="alertdialog" aria-modal="true" aria-labelledby="confirm-title" aria-describedby="confirm-body" ref={box}>
        <h2 id="confirm-title">{title}</h2>
        <div id="confirm-body" className="dim mt-2 mx-0 mb-3.5">{children}</div>
        {typeToConfirm && (
          <label className="grid gap-1 mb-3.5"><span>Type <b>{typeToConfirm}</b> to confirm</span>
            <input className="input" value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" /></label>
        )}
        {err && <div className="error-box mb-3">{err}</div>}
        <div className="row">
          <button className="btn danger" disabled={!ok || busy} onClick={async () => {
            setBusy(true); setErr(null);
            try { await onConfirm(); } catch (e: any) { setErr(e.detail || e.title || e.message); setBusy(false); }
          }}>{busy ? "Deleting…" : confirmText}</button>
          <button className="btn quiet" onClick={onClose}>Cancel</button>
        </div>
      </div>
    </>
  );
}
