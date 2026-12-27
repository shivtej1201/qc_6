import { useEffect, useState } from "react";
import { api, type Site, type SitemapFileRow, type SitemapInventory, type SitemapValidation } from "../api";
import { useViewMotion } from "../motion";
import { ErrorBox, ago, count, useLoad } from "../ui";
import { DataTable, Drawer, EmptyState, PageHeader, Pager, SegmentedControl, Skeleton, StatusBadge, type Column, type Tone } from "../components/ui";

/* Sitemap files: every sitemap file a whole-site check read, one row per file: type, HTTP answer, download, addresses,
   size, response time, redirects, attempts, validation and its sitemap findings (qc6.sitemap_inventory, read from the
   record the check saved). A row opens the file's details. */

const PAGE = 200;
const SHOW: [string, string][] = [["all", "All"], ["problems", "With problems"], ["ok", "Read"], ["unread", "No clear answer"]];

export const DOWNLOAD: Record<string, [Tone, string, string]> = {
  ok: ["pass", "Read", "The file was downloaded and read."],
  not_found: ["fail", "Not found", "The site answered that the file doesn't exist (404 or 410)."],
  invalid: ["fail", "Not a sitemap", "The file was downloaded but isn't readable sitemap XML."],
  too_large: ["fail", "Too large", "Over the 50 MB limit: QC stopped downloading."],
  server_error: ["warn", "Server error", "The site answered with a server error (5xx), also after retries."],
  blocked: ["warn", "Refused", "The site refused QC (403) or asked it to slow down (429)."],
  unreachable: ["warn", "No answer", "Timed out, the connection failed, or the name or certificate didn't check out."],
  rejected: ["na", "Not fetched", "The address failed the safety check (private address, other scheme or unknown host)."],
  failed: ["warn", "Other answer", "The site answered with another HTTP status."],
};
export const VALIDATION: Record<SitemapValidation, [Tone, string]> = {
  valid: ["pass", "Valid"], issues: ["warn", "Format notes"], invalid: ["fail", "Invalid"], too_large: ["fail", "Too large"],
  not_found: ["fail", "Missing"], unread: ["nt", "Not judged"],
};
const RULE: Record<string, string> = {
  SITEMAP_UNAVAILABLE: "Could not be fetched", SITEMAP_TOO_LARGE: "Over the size limit",
  SITEMAP_DUPLICATE_URLS: "Lists addresses again", SITEMAP_FORMAT_INVALID: "Doesn't follow the format",
};
const STATE_TEXT: Record<SitemapInventory["state"], [string, string]> = {
  none: ["No sitemap files yet", "Sitemap files appear after a whole-site check (Check the site now, or a schedule) reads the site's sitemaps."],
  not_read: ["This check didn't read the sitemaps", "Spot checks, URL lists and checks stopped before discovery don't read sitemap files. Pick another check."],
  reading: ["The check is reading the sitemaps", "The files appear here when the check has read them."],
  no_record: ["The file list of this check isn't available", "The check's summary is shown above; its per-file record is missing (it was deleted, or the check was made by an older version)."],
  ok: ["", ""],
};

export function bytes(n: number | null | undefined): string {
  if (n == null) return "";
  if (n < 1024) return `${count(n)} B`;
  return n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${count(Math.round(n / 1024))} KB`;
}
function originOf(u: string): string {
  try { return new URL(u).origin; } catch { return ""; }
}
function short(url: string, base?: string) {
  return base && url.startsWith(base) ? url.slice(base.length) || "/" : url;
}

export function SitemapsView({ site, params }: { site: Site; params: URLSearchParams }) {
  const [runId, setRunId] = useState<number | null>(Number(params.get("run")) || null);
  const [show, setShow] = useState(SHOW.some(([k]) => k === params.get("show")) ? params.get("show")! : "all");
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState<SitemapFileRow | null>(null);
  const data = useLoad(() => api.sitemapFiles(site.id, runId, show, query, offset, PAGE), [site.id, runId, show, query, offset]);
  const ref = useViewMotion<HTMLDivElement>([]);
  useEffect(() => { const t = window.setTimeout(() => { setQuery(q.trim()); setOffset(0); }, 300); return () => window.clearTimeout(t); }, [q]);
  const d = data.data;
  const reading = d?.state === "reading";
  useEffect(() => { if (!reading) return; const t = window.setInterval(data.reload, 5000); return () => window.clearInterval(t); }, [reading]);
  const base = originOf(site.base_url || `https://${site.primary_host}`);

  const cols: Column<SitemapFileRow>[] = [
    { key: "url", header: "Sitemap file", className: "mono", bare: true,
      cell: (r) => <span title={r.url + (r.parent ? `\nListed in ${r.parent}` : "")}>{"\u00a0".repeat(2 * Math.min(r.depth || 0, 4))}{short(r.url, base)}</span> },
    { key: "kind", header: "Type", cell: (r) => (r.kind === "index" ? "Index" : r.kind === "urlset" ? "Pages" : "") },
    { key: "http", header: "HTTP", numeric: true, className: "whitespace-nowrap", cell: (r) => r.http_status ?? "" },
    { key: "dl", header: "Download", cell: (r) => { const [t, l, why] = DOWNLOAD[r.outcome] || DOWNLOAD.failed; return <StatusBadge tone={t} label={l} reason={why} />; } },
    { key: "urls", header: "Addresses", numeric: true, cell: (r) => (r.outcome === "ok" && r.urls != null ? count(r.urls) : "") },
    { key: "size", header: "Size", numeric: true, className: "whitespace-nowrap", cell: (r) => (r.size_bytes ? bytes(r.size_bytes) : "") },
    { key: "ms", header: "Time", numeric: true, className: "whitespace-nowrap", cell: (r) => (r.response_time_ms != null && r.outcome !== "rejected" ? `${count(Math.round(r.response_time_ms))} ms` : "") },
    { key: "redir", header: "Redirects", numeric: true, cell: (r) => (r.redirects ? <span title={r.final_url ? `Ends at ${r.final_url}` : undefined}>{r.redirects}</span> : "") },
    { key: "tries", header: "Attempts", numeric: true, cell: (r) => (r.attempts && r.attempts > 1 ? r.attempts : r.attempts ?? "") },
    { key: "valid", header: "Validation", cell: (r) => { const [t, l] = VALIDATION[r.validation]; return <StatusBadge tone={t} label={l} />; } },
    { key: "found", header: "Findings", cell: (r) => (r.findings.length ? r.findings.map((f) => RULE[f.rule] || f.rule).join(", ") : "") },
  ];

  const sm = d?.summary;
  const outcomes = sm?.outcomes || {};
  const unclear = Object.entries(outcomes).filter(([k]) => !["ok", "not_found", "invalid", "too_large"].includes(k)).reduce((a, [, n]) => a + n, 0);
  return (
    <div className="view" ref={ref}>
      <PageHeader title="Sitemap files"
        lede="Every sitemap file a whole-site check read: what the site answered, how big it is, how many addresses it lists, and the sitemap problems found in it."
        actions={d && d.checks.length > 0 ? <>
          <label className="sr-only" htmlFor="sm-run">Check</label>
          <select id="sm-run" className="input" value={d.run?.id || ""} onChange={(e) => { setRunId(Number(e.target.value)); setOffset(0); setOpen(null); }}>
            {d.run && !d.checks.some((c) => c.id === d.run!.id) && <option value={d.run.id}>Check {d.run.id} · {d.run.status}</option>}
            {d.checks.map((c) => <option key={c.id} value={c.id}>Check {c.id} · {c.status} · {ago(c.finished_at || c.created_at)}</option>)}
          </select>
        </> : undefined} />
      {data.error ? <ErrorBox text={data.error} onRetry={data.reload} /> : !d ? <Skeleton lines={6} label="Loading the sitemap files…" /> : (<>
        {sm && <dl className="pipe-grid" data-reveal>
          <div><dt>Files</dt><dd>{count(sm.files ?? 0)}</dd></div>
          <div><dt>Indexes</dt><dd>{count(sm.indexes ?? 0)}</dd></div>
          <div><dt>Addresses listed</dt><dd>{count(sm.urls_listed ?? 0)}</dd></div>
          <div className={unclear ? "bad" : ""}><dt>No clear answer</dt><dd>{count(unclear)}</dd></div>
          <div className={sm.complete === "COMPLETE" && !sm.cut ? "" : "bad"}><dt>Tree read</dt><dd>{sm.complete === "COMPLETE" && !sm.cut ? "Whole" : "Partly"}</dd></div>
        </dl>}
        {d.run && <p className="faint mt-1" data-reveal>Check {d.run.id}, {d.run.finished_at ? `finished ${ago(d.run.finished_at)}` : `started ${ago(d.run.created_at)}`}. Every file was checked during this check.
          {sm && (sm.complete !== "COMPLETE" || sm.cut) && " Some files gave no clear answer or a limit was reached, so sitemap fixes of the files not read stay as they are."}</p>}
        {d.state !== "ok" ? <EmptyState title={STATE_TEXT[d.state][0]}>{STATE_TEXT[d.state][1]}</EmptyState> : (<>
          <div className="toolbar" data-reveal>
            <SegmentedControl label="Show" value={show} onChange={(k) => { setShow(k); setOffset(0); }}
              options={SHOW.map(([k, l]) => ({ value: k, label: l, count: d.counts ? count((d.counts as Record<string, number>)[k]) : null }))} />
            <label className="sr-only" htmlFor="sm-search">Find a sitemap file</label>
            <input id="sm-search" className="search" type="search" placeholder="Find a sitemap file" value={q} onChange={(e) => setQ(e.target.value)} />
          </div>
          <DataTable caption="Sitemap files" columns={cols} rows={d.files} rowKey={(r) => r.url} className="explore-table-dt"
            onRowClick={(r) => setOpen(r)}
            empty={{ title: query ? `No sitemap file matches "${query}"` : "No file here", body: show !== "all" ? "Try another filter." : undefined }}
            footer={<Pager offset={offset} limit={PAGE} count={d.files.length} total={d.total} onPage={setOffset} />} />
        </>)}
      </>)}
      <Drawer title="Sitemap file" open={!!open} onClose={() => setOpen(null)} wide>{open && <SitemapFileDetail f={open} />}</Drawer>
    </div>
  );
}

/* <lastmod> counts of a file: evidence only. Missing is allowed by the protocol and a future date is still a date,
   so neither raises a problem; values that aren't W3C dates are a format note. */
export function lastmodText(l: { missing: number; invalid: number; future: number }, entries: number | null): string {
  const parts = [l.missing ? `${count(l.missing)} without one (allowed)` : "", l.invalid ? `${count(l.invalid)} not W3C dates` : "",
    l.future ? `${count(l.future)} more than a day in the future (noted, not a problem)` : ""].filter(Boolean);
  return parts.length ? parts.join(" · ") : entries ? "Every entry has a valid date" : "No entries";
}

export function SitemapFileDetail({ f }: { f: SitemapFileRow }) {
  const [t, l, why] = DOWNLOAD[f.outcome] || DOWNLOAD.failed;
  const [vt, vl] = VALIDATION[f.validation];
  return (
    <div className="sm-file">
      <p className="mono break-all">{f.url}</p>
      <p><StatusBadge tone={t} label={l} /> <StatusBadge tone={vt} label={vl} /></p>
      <p className="faint">{why}</p>
      <dl className="kv">
        {f.parent && <><dt>Listed in</dt><dd className="mono break-all">{f.parent}</dd></>}
        <dt>Type</dt><dd>{f.kind === "index" ? "Sitemap index (lists other sitemaps)" : f.kind === "urlset" ? "Sitemap of pages" : f.outcome === "ok" ? "Not recorded" : "Not known: the file wasn't read"}</dd>
        <dt>HTTP</dt><dd>{f.http_status ?? "No answer"}{f.classification ? ` · ${f.classification}` : ""}</dd>
        {f.content_type && <><dt>Content type</dt><dd className="mono">{f.content_type}</dd></>}
        <dt>Addresses</dt><dd>{f.urls != null ? count(f.urls) : ""}{f.duplicates ? ` (${count(f.duplicates)} listed again)` : ""}</dd>
        <dt>Size</dt><dd>{f.size_bytes ? bytes(f.size_bytes) : "None downloaded"}</dd>
        <dt>Response time</dt><dd>{f.response_time_ms != null ? `${count(Math.round(f.response_time_ms))} ms` : "Not recorded"}</dd>
        <dt>Redirects</dt><dd>{f.redirects ?? "Not recorded"}{f.final_url ? <> · ends at <span className="mono break-all">{f.final_url}</span></> : null}</dd>
        {f.lastmod && f.kind === "urlset" && <><dt>&lt;lastmod&gt;</dt><dd>{lastmodText(f.lastmod, f.urls)}</dd></>}
        {f.error && <><dt>What happened</dt><dd>{f.error}</dd></>}
      </dl>
      {f.attempt_log.length > 0 && <>
        <h3 className="mt-4">Attempts</h3>
        <ol className="sm-attempts">{f.attempt_log.map((a) => (
          <li key={a.attempt}>Attempt {a.attempt}: {a.http_status ? `HTTP ${a.http_status}` : "no answer"}, {count(Math.round(a.ms))} ms ·{" "}
            {a.result === "ok" ? "answered" : a.result === "retried" ? `asked again after ${a.wait_s.toFixed(1)} s (${a.reason})` : `final${a.reason ? ` (${a.reason})` : ""}`}</li>))}
        </ol>
        <p className="faint">QC asks again only after a timeout, a failed connection, 429, 502, 503 or 504, at most 3 times (a timeout twice), one file at a time, and waits as long as the site asks up to 30 seconds.</p>
      </>}
      {f.format_issues.length > 0 && <><h3 className="mt-4">Format notes</h3><ul>{f.format_issues.map((x, i) => <li key={i}>{x}</li>)}</ul></>}
      <h3 className="mt-4">Findings</h3>
      {f.findings.length === 0
        ? <p className="faint">{f.validation === "unread" ? "None: without a clear answer from the site, QC doesn't judge this file." : "No sitemap problem in this file."}</p>
        : <ul>{f.findings.map((x) => <li key={x.rule}>{x.fix_id ? <a href={`#/fixes?fix=${x.fix_id}`}>{RULE[x.rule] || x.rule}</a> : (RULE[x.rule] || x.rule)}: {x.value}</li>)}</ul>}
    </div>
  );
}
