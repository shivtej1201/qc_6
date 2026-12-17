import { useEffect, useRef, useState } from "react";
import { api, getFile, type ReportCheck, type Site } from "../api";
import { go } from "../main";
import { useViewMotion } from "../motion";
import { ErrorBox, Icon, ago, count, useLoad, useToast } from "../ui";
import { ReportPackage } from "./Start";

/* Every report of every check in one place: pick a check from the history, see what it can give (the summary for
   people, the stored complete report, the Excel and data files), preview the summary, download. Files the server
   makes on request show "Preparing…" with the seconds so far, and can't be asked for twice at once. */

const KIND: Record<string, string> = { full: "Full check", coverage: "Page check", visit: "Real-browser visits", journey: "Journeys" };
const STATUS: Record<string, string> = { running: "Running", queued: "Waiting to start", pausing: "Pausing…", paused: "Paused",
  cancelling: "Stopping…", completed: "Completed", failed: "Stopped", cancelled: "Cancelled" };
const LIVE = ["running", "queued", "pausing", "cancelling"];

function mb(n: number | null | undefined) { return n == null ? "" : n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`; }
function pages(n: number) { return `${count(n)} ${n === 1 ? "page" : "pages"}`; }
function what(c: ReportCheck) { return c.spot ? `Spot check · ${c.spot}` : KIND[c.kind] || c.kind; }
function when(iso: string | null) {
  if (!iso) return "";
  const d = new Date(iso);
  return d.toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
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
      <button className="btn small" onClick={get} disabled={since != null} aria-label={`Download ${label}`}>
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
    <section className="panel" aria-labelledby="rep-files" data-reveal>
      <div className="panel-head"><h2 id="rep-files">Excel and data files</h2>
        <span className="faint">made when you ask: large checks take up to half a minute</span></div>
      <ul className="rep-list" role="list">
        {made.map(([u, l, d]) => (
          <li key={u}><div><b>{l}</b><span className="faint">{d}</span></div><MadeOnRequest url={u} label={l} /></li>))}
        {streamed.map(([u, l, d]) => (
          <li key={u}><div><b>{l}</b><span className="faint">{d}</span></div>
            <a className="btn small" href={u} download aria-label={`Download ${l}`}><Icon name="page" />Download</a></li>))}
      </ul>
    </section>
  );
}

function Detail({ site, c, toast }: { site: Site; c: ReportCheck; toast: (m: string) => void }) {
  const live = LIVE.includes(c.status);
  return (
    <div className="rep-detail grid" aria-live="polite">
      <div className="panel rep-head" data-reveal>
        <h2>Check {c.id} <span className="faint">· {what(c)}</span></h2>
        <p className="dim">{STATUS[c.status] || c.status}{c.finished_at ? ` ${when(c.finished_at)} (${ago(c.finished_at)})` : c.created_at ? `, started ${ago(c.created_at)}` : ""}
          {c.pages != null && <> · {pages(c.pages)}</>}{c.score != null && <> · health score {Math.round(c.score)}</>}</p>
      </div>
      {live ? (
        <div className="panel" data-reveal>
          <p>This check is still running. Its reports are made when it finishes.</p>
          <button className="btn" onClick={() => go("live", { run: c.id })}>Open Live run</button>
        </div>
      ) : (<>
        <section className="panel" aria-labelledby="rep-people" data-reveal>
          <div className="panel-head"><h2 id="rep-people">Summary for people</h2><span className="faint">score, what changed, top problems</span></div>
          {c.can.summary ? (
            <div className="row" style={{ flexWrap: "wrap" }}>
              <a className="btn" href={`/api/v2/sites/${site.id}/report.html?run=${c.id}`} target="_blank" rel="noopener noreferrer">
                <Icon name="search" />Preview<span className="sr-only"> (opens in a new tab)</span></a>
              <MadeOnRequest url={`/api/v2/sites/${site.id}/report.pdf?run=${c.id}`} label="PDF summary" text="Download PDF" />
            </div>
          ) : <p className="faint">{c.spot ? "Spot checks have no summary of their own; their pages are in the files below." : "Made for completed checks only."}</p>}
        </section>
        {c.can.package && <ReportPackage key={c.id} runId={c.id} toast={toast} />}
        {c.can.page_reports ? <Files site={site} c={c} />
          : <p className="faint panel">This check has no page list, so there are no Excel or data files for it.</p>}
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
  const pick = (id: number) => go("reports", { run: id });
  const list = useRef<HTMLUListElement>(null);
  useEffect(() => {                                     // the chosen check is always in sight in the (scrolling) history,
    const keep = () => {                                // also when the window gets narrower and the list shorter
      const ul = list.current, li = ul?.querySelector<HTMLElement>("[aria-current='true']");
      if (!ul || !li) return;
      if (li.offsetTop < ul.scrollTop || li.offsetTop + li.offsetHeight > ul.scrollTop + ul.clientHeight)
        ul.scrollTop = li.offsetTop - 8;
    };
    keep();
    window.addEventListener("resize", keep);
    return () => window.removeEventListener("resize", keep);
  }, [c?.id, checks.length]);

  if (data.error) return <ErrorBox text={data.error} onRetry={data.reload} />;
  return (
    <div className="view wide" ref={ref}>
      <div className="head">
        <div>
          <h1>Reports</h1>
          <p className="lede">Every report of every check in one place: the summary for people, the complete report and the Excel and data files.</p>
        </div>
      </div>
      {!data.data ? <p className="faint">Loading…</p> : !checks.length ? (
        <div className="panel"><p>No checks yet. Reports appear here when the first check finishes.</p>
          <button className="btn primary" onClick={() => go("start")}>Start a check</button></div>
      ) : (
        <div className="rep-layout">
          <nav className="panel rep-history" aria-labelledby="rep-hist" data-reveal>
            <div className="panel-head"><h2 id="rep-hist">Checks</h2><span className="faint">the last {checks.length}</span></div>
            <ul role="list" ref={list}>
              {checks.map((x) => (
                <li key={x.id}>
                  <button className="rep-check" aria-current={x.id === c?.id ? "true" : undefined} onClick={() => pick(x.id)}>
                    <b>Check {x.id}</b>
                    <span>{what(x)}</span>
                    <span className="faint">{STATUS[x.status] || x.status} · {ago(x.finished_at || x.created_at)}{x.pages != null ? ` · ${pages(x.pages)}` : ""}</span>
                    <span className="faint rep-pkg">{x.package_pending ? "Complete report: building…"
                      : x.package?.status === "ready" ? `Complete report: ${mb(x.package.size_bytes)}`
                      : x.package?.status === "failed" ? "Complete report: failed" : LIVE.includes(x.status) ? "Reports when it finishes" : "Complete report: not built"}</span>
                  </button>
                </li>))}
            </ul>
          </nav>
          {c && <Detail site={site} c={c} toast={toast} />}
        </div>
      )}
    </div>
  );
}
