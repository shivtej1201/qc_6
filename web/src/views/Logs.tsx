import React, { useEffect, useRef, useState } from "react";
import { api, type LogAnalysis, type LogRow, type Site } from "../api";
import { DataTable, EmptyState, HttpStatus, PageHeader, Pager, Panel, Skeleton, Tabs, type Column } from "../components/ui";
import { useViewMotion } from "../motion";
import { Confirm, Icon, count, day, ErrorBox, useLoad, useToast } from "../ui";

/* Log file analysis: upload the web server's access logs (plain, .gz or .zip; Apache/Nginx combined or IIS W3C) and see
   which pages search and AI bots asked for, what they got back, and how that compares with the latest check: bot
   requests to addresses the check never found, and checked pages Googlebot never asked for. */

const VIEWS: [string, string][] = [["all", "All bot requests"], ["not_in_check", "Not in the check"], ["not_crawled", "Googlebot never asked for"],
  ["errors", "Errors (4xx/5xx)"], ["redirects", "Redirects (3xx)"]];
const PAGE = 100;

function statusPill(s: number | null) {
  if (s === null || s === undefined) return <span className="faint">—</span>;
  return <HttpStatus code={s} />;
}

const COUNT_COLS = (first: string, cell: (k: string) => React.ReactNode): Column<[string, number]>[] => [
  { key: "k", header: first, cell: ([k]) => cell(k) },
  { key: "n", header: "Requests", numeric: true, cell: ([, n]) => count(n) },
];

function statusTotals(by: Record<string, Record<string, number>>): [string, number][] {
  const t: Record<string, number> = {};
  for (const m of Object.values(by || {})) for (const [st, n] of Object.entries(m)) t[st] = (t[st] || 0) + n;
  return Object.entries(t).sort((x, y) => y[1] - x[1]);
}

function Days({ a }: { a: LogAnalysis }) {
  const days = Object.entries(a.summary.by_day || {}).map(([d, b]) => [d, Object.values(b).reduce((x, y) => x + y, 0)] as [string, number]);
  if (!days.length) return null;
  const max = Math.max(...days.map((d) => d[1]), 1);
  return (
    <figure className="log-days" aria-label="Bot requests per day">
      <div className="log-bars">{days.map(([d, n]) => <span key={d} title={`${d}: ${count(n)} requests`} style={{ height: `${Math.max(4, (n / max) * 100)}%` }} />)}</div>
      <figcaption className="faint">{days[0][0]} to {days[days.length - 1][0]} · busiest day {count(max)} requests</figcaption>
    </figure>
  );
}

export function LogsView({ site }: { site: Site; params: URLSearchParams }) {
  const toast = useToast();
  const list = useLoad(() => api.logs(site.id), [site.id]);
  const [aid, setAid] = useState<number | null>(null);
  const [a, setA] = useState<LogAnalysis | null>(null);
  const [view, setView] = useState("all");
  const [bot, setBot] = useState("");
  const [offset, setOffset] = useState(0);
  const [rows, setRows] = useState<{ total: number; rows: LogRow[] } | null>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [verify, setVerify] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<{ title: string; detail: string } | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const ref = useViewMotion<HTMLDivElement>([]);

  useEffect(() => { if (aid === null && list.data?.analyses.length) setAid(list.data.analyses[0].id); }, [list.data]);
  useEffect(() => { setA(null); if (aid !== null) api.log(site.id, aid).then(setA).catch((e) => setErr({ title: "Couldn't load", detail: e.detail || e.message })); }, [aid]);
  useEffect(() => {
    setRows(null);
    if (aid !== null) api.logUrls(site.id, aid, view, view === "not_crawled" ? "" : bot, offset, PAGE).then(setRows).catch(() => setRows({ total: 0, rows: [] }));
  }, [aid, view, bot, offset]);

  const upload = async () => {
    if (!files.length) return;
    setBusy(true); setErr(null);
    try {
      const r = await api.uploadLogs(site.id, files, verify);
      toast(`Read ${count(r.summary.lines)} lines: ${count(r.summary.bot_requests)} bot requests.`);
      setFiles([]); if (input.current) input.current.value = "";
      list.reload(); setAid(r.id); setView("all"); setBot(""); setOffset(0);
    } catch (e: any) { setErr({ title: e.title || "Not read", detail: e.detail || e.message }); } finally { setBusy(false); }
  };
  const [asking, setAsking] = useState(false);
  const remove = async () => {
    if (aid === null) return;
    await api.deleteLog(site.id, aid); setAsking(false); setAid(null); setA(null); list.reload(); toast("Deleted.");
  };

  const s = a?.summary;
  const c = a?.compare;
  const urlCols: Column<LogRow>[] = [
    { key: "url", header: "Address", className: "insp-url", bare: true, cell: (r) => r.url },
    ...(view !== "not_crawled" ? [
      { key: "bot", header: "Bot", cell: (r: LogRow) => r.bot },
      { key: "hits", header: "Requests", numeric: true, cell: (r: LogRow) => count(r.hits) },
      { key: "last", header: "Last asked", cell: (r: LogRow) => (r.last_at ? day(r.last_at) : "—") },
      { key: "got", header: "Bot got", cell: (r: LogRow) => statusPill(r.last_status) },
    ] : []),
    { key: "chk", header: "In the check", cell: (r) => (r.check_status === null ? <span className="faint">Not found</span> : statusPill(r.check_status)) },
  ];
  return (
    <div className="view view-stack" ref={ref}>
      <PageHeader title="Log files" lede={<>What Googlebot, Bingbot and AI crawlers really asked {site.primary_host} for, read from your server's access logs,
          next to what the latest check found.</>} />

      <form className="panel mail-form" data-reveal aria-labelledby="lg-up" onSubmit={(e) => { e.preventDefault(); upload(); }}>
        <h2 id="lg-up" className="section-label">Upload access logs</h2>
        <p className="faint mt-0!">Apache or Nginx (combined format) or IIS (W3C) logs, as plain files, .gz or a .zip of them, up to
          the upload limit. Only bot requests are kept: addresses, the bot's name, status codes and times. Visitors' requests and IP addresses are
          not stored.</p>
        <div className="mail-grid">
          <label className="wide">Log files
            <input ref={input} type="file" multiple accept=".log,.txt,.gz,.zip,text/plain" onChange={(e) => setFiles(Array.from(e.target.files || []))} /></label>
          <label className="check"><input type="checkbox" checked={verify} onChange={(e) => setVerify(e.target.checked)} />
            Check that bots are real (looks up each address's DNS name; drops fake Googlebots)</label>
        </div>
        {err && <div className="error-box" role="alert"><b>{err.title}</b><p>{err.detail}</p></div>}
        <div className="row"><button className="btn primary" disabled={busy || !files.length}><Icon name="layers" />{busy ? "Reading…" : "Read the logs"}</button></div>
      </form>

      {list.error ? <ErrorBox text={list.error} onRetry={list.reload} /> : list.data && list.data.analyses.length > 1 && (
        <div className="panel" data-reveal><label>Earlier uploads{" "}
          <select value={aid ?? ""} onChange={(e) => { setAid(Number(e.target.value)); setOffset(0); }}>
            {list.data.analyses.map((x) => <option key={x.id} value={x.id}>{day(x.created_at)} · {x.file_names.join(", ").slice(0, 60)} · {count(x.summary.bot_requests)} requests</option>)}
          </select></label></div>)}

      {list.loading && !list.data && <Skeleton lines={3} label="Loading earlier uploads…" />}
      {list.data && !list.data.analyses.length && (
        <EmptyState title="No logs read yet">Upload an access log above to see which pages bots asked for.</EmptyState>)}
      {aid !== null && !a && !err && <Skeleton lines={4} label="Loading the log analysis…" />}

      {a && s && <>
        <Panel labelledBy="lg-sum" title={s.first_day ? `${s.first_day} to ${s.last_day}` : "Summary"}
          actions={<button type="button" className="btn small quiet" onClick={() => setAsking(true)}>Delete</button>}>
          <div className="log-kpis">
            <div><b>{count(s.bot_requests)}</b><span>bot requests</span></div>
            {c?.run_id ? <>
              <div><b>{count(c.not_in_check ?? 0)}</b><span>addresses not in check {c.run_id}</span></div>
              <div><b>{count(c.not_crawled ?? 0)}</b><span>of {count(c.check_pages ?? 0)} good pages Googlebot never asked for</span></div>
            </> : <div><b>—</b><span>no check to compare with yet</span></div>}
            <div><b>{count(c?.errors ?? 0)}</b><span>addresses answered with an error</span></div>
          </div>
          {s.verified && <p className="faint">Bots checked by DNS; {count(s.unverified_dropped)} requests from fake bots were dropped.</p>}
          {s.files_skipped > 0 && <p className="warn-note">{s.files_skipped} lines or files couldn't be read and were skipped.</p>}
          <Days a={a} />
          <div className="log-split">
            <DataTable<[string, number]> caption="Requests per bot" columns={COUNT_COLS("Bot", (k) => k)} rowKey={([k]) => k}
              rows={Object.entries(s.bots).sort((x, y) => y[1] - x[1])} empty={{ title: "No bot requests" }} />
            <DataTable<[string, number]> caption="Status codes bots got" columns={COUNT_COLS("Status", (k) => statusPill(Number(k)))} rowKey={([k]) => k}
              rows={statusTotals(s.statuses)} empty={{ title: "No status codes" }} />
          </div>
        </Panel>

        <Panel labelledBy="lg-urls" title="Addresses"
          actions={<a className="btn small" href={api.logCsvUrl(site.id, a.id, view, view === "not_crawled" ? "" : bot)} download><Icon name="layers" />Download CSV</a>}>
          <Tabs label="Which addresses" tabs={VIEWS.map(([id, label]) => ({ id, label }))} value={view} onChange={(v) => { setView(v); setOffset(0); }}>
            {view !== "not_crawled" && <div className="filters"><label>Bot{" "}
              <select value={bot} onChange={(e) => { setBot(e.target.value); setOffset(0); }}>
                <option value="">All bots</option>{Object.keys(s.bots).map((b) => <option key={b} value={b}>{b}</option>)}</select></label></div>}
            <DataTable<LogRow> caption="Addresses from the logs" wrapClassName="rt" columns={urlCols} rows={rows ? rows.rows : null} loading={!rows}
              rowKey={(r) => r.url + (r.bot || "")} empty={{ title: "Nothing here", body: "No addresses match this view." }}
              footer={rows && rows.total > PAGE ? <Pager offset={offset} limit={PAGE} count={rows.rows.length} total={rows.total} onPage={setOffset} /> : undefined} />
          </Tabs>
        </Panel>
      </>}
      {asking && (
        <Confirm title="Delete this log analysis?" confirmText="Delete the analysis" onClose={() => setAsking(false)} onConfirm={remove}>
          <p className="m-0!">The bot requests read from these files are removed. Your log files themselves are not touched.</p>
        </Confirm>
      )}
    </div>
  );
}
