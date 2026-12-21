import { useEffect, useState } from "react";
import { api, getFile, type ReportCheck, type Site } from "../api";
import { go } from "../main";
import { useViewMotion } from "../motion";
import { Icon, ago, count, useLoad, useToast } from "../ui";
import { EmptyState, ErrorBox, PageHeader, Pager, Panel, RunStatusBadge, Skeleton } from "../components/ui";
import { ReportPackage } from "./Start";

/* Reports (UI-4, from PR #72 U-Reports): every report of every check of the site in one place. Pick a check from the
   history (newest first, ten at a time); see what it can give: the summary for people (preview, PDF), the stored
   complete report and the Excel and data files. It reads GET /api/v2/sites/{id}/reports (read-only) and downloads from
   the existing report, export and package endpoints; nothing is generated here. Files the server makes on request
   show "Preparing… N s" and can't be asked for twice at once. */

const KIND: Record<string, string> = { full: "Full check", coverage: "Page check", visit: "Real-browser visits", journey: "Journeys" };
const LIVE = ["running", "queued", "pausing", "cancelling"];
const PAGE = 10;

function mb(n: number | null | undefined) { return n == null ? "" : n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`; }
function pages(n: number) { return `${count(n)} ${n === 1 ? "page" : "pages"}`; }
function what(c: ReportCheck) { return c.spot ? `Spot check · ${c.spot}` : KIND[c.kind] || c.kind; }
function when(iso: string | null) {
  if (!iso) return "";
  return new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}
function packageText(x: ReportCheck) {
  return x.package_pending ? "Complete report: building…"
    : x.package?.status === "ready" ? `Complete report: ${mb(x.package.size_bytes)}`
    : x.package?.status === "failed" ? "Complete report: failed"
    : LIVE.includes(x.status) ? "Reports when it finishes" : "Complete report: not built";
}

/* A download the server builds on request: one at a time, with a visible "Preparing… 12 s". */
function MadeOnRequest({ url, label, text = "Download" }: { url: string; label: string; text?: string }) {
  const toast = useToast();
  const [since, setSince] = useState<number | null>(null);
  const [secs, setSecs] = useState(0);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (since == null) return;
    const t = window.setInterval(() => setSecs(Math.round((Date.now() - since) / 1000)), 1000);
    return () => window.clearInterval(t);
  }, [since]);
  const get = async () => {
    setErr(null); setSecs(0); setSince(Date.now());
    try {
      const { blob, name } = await getFile(url);
      const href = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = href; a.download = name; document.body.appendChild(a); a.click(); a.remove();
      window.setTimeout(() => URL.revokeObjectURL(href), 10000);
      toast(`Downloaded ${name}`);
    } catch (e: any) { setErr(e.detail || e.title || e.message); }
    finally { setSince(null); }
  };
  return (
    <span className="rep-get">
      <button type="button" className="btn small" onClick={get} disabled={since != null} aria-label={`Download ${label}`}>
        {since != null ? <><span className="spinner" aria-hidden="true" />Preparing… {secs} s</> : <><Icon name="page" />{text}</>}
      </button>
      <span className="sr-only" role="status">{since != null ? `Preparing ${label}` : ""}</span>
      {err && <span className="rep-err" role="alert">{err}</span>}
    </span>
  );
}

function Files({ site, c }: { site: Site; c: ReportCheck }) {
  const q = `?run=${c.id}`;
  const made: [string, string, string][] = [
    [`/api/v2/sites/${site.id}/export.report.xlsx${q}`, "Management report (Excel)", "Dashboard with charts, pivot summary, non-200 links, tickets: small, ready to present"],
    [`/api/v2/sites/${site.id}/export.workbook.xlsx${q}`, "Full audit workbook (Excel)", "Executive summary, sitemap progress, business / language / page type, status, issues, broken, redirect, external URLs, QC problems"],
    [`/api/v2/sites/${site.id}/export.xlsx${q}`, "Excel, one sheet", "Summary, problems, every page row"],
    [`/api/v2/runs/${c.id}/non-domain.xlsx`, "Non-domain URL audit (Excel)", "URLs on other hosts: QA / UAT / dev / staging, other subdomains, external, with template and component"],
    [`/api/v2/sites/${site.id}/export.zip${q}`, "Excel, one sheet as CSV (ZIP)", "The same rows as plain text, compressed: smallest"],
  ];
  const streamed: [string, string, string][] = [
    [`/api/v2/sites/${site.id}/export.csv${q}`, "CSV", "Summary, problems, every page row as plain text; starts at once"],
    [`/api/v2/sites/${site.id}/runs/${c.id}/crawl-file`, "Crawl file (.qccrawl)", "The whole check in one file, to keep or open again in QC (All pages › Structure)"],
  ];
  return (
    <Panel title="Excel and data files" actions={<span className="faint">made when you ask: large checks take up to half a minute</span>}>
      <ul className="rep-list" role="list">
        {made.map(([u, l, d]) => (
          <li key={u}><div><b>{l}</b><span className="faint">{d}</span></div><MadeOnRequest url={u} label={l} /></li>))}
        {streamed.map(([u, l, d]) => (
          <li key={u}><div><b>{l}</b><span className="faint">{d}</span></div>
            <a className="btn small" href={u} download aria-label={`Download ${l}`}><Icon name="page" />Download</a></li>))}
      </ul>
    </Panel>
  );
}

function Detail({ site, c, toast }: { site: Site; c: ReportCheck; toast: (m: string) => void }) {
  const live = LIVE.includes(c.status);
  return (
    <div className="rep-detail" aria-live="polite">
      <div className="panel rep-head">
        <h2>Check {c.id} <span className="faint">· {what(c)}</span></h2>
        <p className="rep-meta"><RunStatusBadge status={c.status} />
          <span className="dim">{c.finished_at ? `${when(c.finished_at)} (${ago(c.finished_at)})` : c.created_at ? `started ${ago(c.created_at)}` : ""}
            {c.pages != null && <> · {pages(c.pages)}</>}{c.score != null && <> · health score {Math.round(c.score)}</>}</span></p>
      </div>
      {live ? (
        <EmptyState title="This check is still running" action={<button type="button" className="btn" onClick={() => go("live", { run: c.id })}>Open Live run</button>}>
          Its reports are made when it finishes.</EmptyState>
      ) : (<>
        <Panel title="Summary for people" actions={<span className="faint">score, what changed, top problems</span>}>
          {c.can.summary ? (
            <div className="row flex-wrap!">
              <a className="btn" href={`/api/v2/sites/${site.id}/report.html?run=${c.id}`} target="_blank" rel="noopener noreferrer">
                <Icon name="search" />Preview<span className="sr-only"> (opens in a new tab)</span></a>
              <MadeOnRequest url={`/api/v2/sites/${site.id}/report.pdf?run=${c.id}`} label="PDF summary" text="Download PDF" />
            </div>
          ) : <p className="faint">{c.spot ? "Spot checks have no summary of their own; their pages are in the files below." : "Made for completed checks only."}</p>}
        </Panel>
        {c.can.package && <ReportPackage key={c.id} runId={c.id} toast={toast} />}
        {c.can.page_reports ? <Files site={site} c={c} />
          : <p className="panel faint">This check has no page list, so there are no Excel or data files for it.</p>}
      </>)}
    </div>
  );
}

export function ReportsView({ site, params }: { site: Site; params: URLSearchParams }) {
  const toast = useToast();
  const [nonce, setNonce] = useState(0);
  const data = useLoad(() => api.siteReports(site.id), [site.id, nonce]);
  const checks = data.data?.checks || [];
  const sel = Number(params.get("run")) || null;     // the address says which check: links and Back work
  const c = checks.find((x) => x.id === sel) || checks.find((x) => x.can.page_reports || x.can.summary) || checks[0];
  const ref = useViewMotion<HTMLDivElement>([!!data.data]);
  const anyLive = checks.some((x) => LIVE.includes(x.status) || x.package_pending);
  useEffect(() => {                                     // a check or a package still on its way: look again now and then
    if (!anyLive) return;
    const t = window.setTimeout(() => setNonce((n) => n + 1), 5000);
    return () => window.clearTimeout(t);
  }, [anyLive, nonce]);
  // ten checks at a time; the page holding the chosen check unless the reader has paged away from it
  const at = c ? checks.indexOf(c) : 0;
  const [offset, setOffset] = useState<number | null>(null);
  useEffect(() => { setOffset(null); }, [c?.id]);
  const start = offset ?? Math.floor(Math.max(0, at) / PAGE) * PAGE;
  const shown = checks.slice(start, start + PAGE);

  const header = <PageHeader title="Reports"
    lede="Every report of every check in one place: the summary for people, the complete report and the Excel and data files." />;
  if (data.error) return <div className="view">{header}<ErrorBox text={data.error} onRetry={data.reload} /></div>;
  return (
    <div className="view wide" ref={ref}>
      {header}
      {!data.data ? <Skeleton lines={6} label="Loading reports…" /> : !checks.length ? (
        <EmptyState title="No checks yet" action={<button type="button" className="btn primary" onClick={() => go("start")}>Start a check</button>}>
          Reports appear here when the first check finishes.</EmptyState>
      ) : (
        <div className="rep-layout">
          <Panel title="Checks" className="rep-history" actions={<span className="faint">the last {checks.length}, newest first</span>}>
            <ul role="list">
              {shown.map((x) => (
                <li key={x.id}>
                  <button type="button" className="rep-check" aria-current={x.id === c?.id ? "true" : undefined} onClick={() => go("reports", { run: x.id })}>
                    <b>Check {x.id}</b>
                    <span>{what(x)}</span>
                    <span className="faint"><RunStatusBadge status={x.status} /> {ago(x.finished_at || x.created_at)}{x.pages != null ? ` · ${pages(x.pages)}` : ""}</span>
                    <span className="faint rep-pkg">{packageText(x)}</span>
                  </button>
                </li>))}
            </ul>
            {checks.length > PAGE && <Pager offset={start} limit={PAGE} count={shown.length} total={checks.length} onPage={setOffset} />}
          </Panel>
          {c && <Detail site={site} c={c} toast={toast} />}
        </div>
      )}
    </div>
  );
}
