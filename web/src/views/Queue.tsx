import { useEffect, useState } from "react";
import { api, type RunQueue, type Site } from "../api";
import { go } from "../main";
import { useViewMotion } from "../motion";
import { ErrorBox, Icon, count, useLoad, useToast } from "../ui";
import { DataTable, NoCheckYet, PageHeader, Pager, SegmentedControl, Skeleton, StatusBadge, type Column, type Tone } from "../components/ui";

type Row = RunQueue["rows"][number];
const STATE_TONE: Record<string, Tone> = { COMPLETED: "pass", QUEUED: "nt", FAILED: "fail", EXCLUDED: "na" };

/* The crawl queue of a check: every page with its state (queued, completed, failed), attempts, HTTP status, time
   taken, when it finished, the error and where it came from. Live while the check runs; failed pages can be
   queued again as a new list. */

const STATES: [string, string][] = [["all", "All"], ["queued", "Queued"], ["completed", "Completed"], ["failed", "Failed"]];
const PAGE = 100;

export function QueueView({ site, params }: { site: Site; params: URLSearchParams }) {
  const toast = useToast();
  const runs = useLoad(() => api.runs(site.id), [site.id], "runs");
  const usable = (runs.data?.runs || []).filter((r) => r.kind === "coverage" || r.kind === "full");
  const [runId, setRunId] = useState<number | null>(Number(params.get("run")) || null);
  const run = usable.find((r) => r.id === runId) || usable[0];
  const [state, setState] = useState("all");
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [tick, setTick] = useState(0);
  const data = useLoad(() => (run ? api.queue(run.id, state, query, offset, PAGE) : Promise.resolve(null)), [run?.id, state, query, offset, tick]);
  const ref = useViewMotion<HTMLDivElement>([]);
  useEffect(() => { const t = window.setTimeout(() => { setQuery(q.trim()); setOffset(0); }, 300); return () => window.clearTimeout(t); }, [q]);
  const live = !!data.data && ["running", "queued", "pausing", "cancelling"].includes(data.data.run_status);
  useEffect(() => { if (!live) return; const t = window.setInterval(() => setTick((n) => n + 1), 3000); return () => window.clearInterval(t); }, [live]);

  if (runs.error) return <ErrorBox text={runs.error} onRetry={runs.reload} />;
  if (runs.data && !run) return <NoCheckYet title="Crawl queue" />;
  const d = data.data;
  const c = d?.counts;
  const done = c ? c.COMPLETED + c.FAILED + c.EXCLUDED : 0;
  const retry = async () => {
    if (!run) return;
    try { const r = await api.retryFailed(run.id); toast(`${count(r.urls)} failed pages are in a new list.`); go("start", { job: r.list_id }); }
    catch (e: any) { toast(e.detail || e.title || e.message); }
  };
  const cols: Column<Row>[] = [
    { key: "id", header: "#", numeric: true, className: "faint", cell: (r) => r.id },
    { key: "url", header: "Page", className: "mono", cell: (r) => <span title={r.url}>{r.url}</span> },
    { key: "state", header: "State", cell: (r) => <StatusBadge tone={STATE_TONE[r.state] || "info"} label={r.state.charAt(0) + r.state.slice(1).toLowerCase().replace("_", " ")} /> },
    { key: "status", header: "HTTP", numeric: true, cell: (r) => r.status ?? "" },
    { key: "tries", header: "Tries", numeric: true, cell: (r) => r.attempts || "" },
    { key: "ms", header: "Time", numeric: true, cell: (r) => (r.ms != null && r.state !== "QUEUED" ? `${count(r.ms)} ms` : "") },
    { key: "done", header: "Finished", className: "faint", cell: (r) => (r.done_at ? new Date(r.done_at).toLocaleTimeString() : "") },
    { key: "src", header: "Source", cell: (r) => <span title={r.sources.join(" | ")}>{r.sources[0] || ""}{r.sources.length > 1 ? ` +${r.sources.length - 1}` : ""}</span> },
    { key: "err", header: "Error", cell: (r) => <span title={r.error}>{r.error}</span> },
  ];
  const stateCount = (k: string) => (!c ? null : count(k === "all" ? c.TOTAL : (c as Record<string, number>)[k.toUpperCase()] ?? 0));
  return (
    <div className="view" ref={ref}>
      <PageHeader title="Crawl queue"
        lede="Every page of a check: queued, completed or failed, with attempts, status, time taken and the error. Sitemap, sheet and typed pages all go through this one queue."
        actions={<>
          <label className="sr-only" htmlFor="q-run">Check</label>
          <select id="q-run" className="input" value={run?.id || ""} onChange={(e) => { setRunId(Number(e.target.value)); setOffset(0); }}>
            {usable.map((r) => <option key={r.id} value={r.id}>Check {r.id} · {r.status}</option>)}
          </select>
        </>} />
      {data.error ? <ErrorBox text={data.error} onRetry={data.reload} /> : !d ? <Skeleton lines={6} label="Loading the queue…" /> : (<>
        <dl className="pipe-grid" data-reveal>
          <div><dt>Total</dt><dd>{count(c!.TOTAL)}</dd></div>
          <div><dt>Queued</dt><dd>{count(c!.QUEUED)}</dd></div>
          <div><dt>Completed</dt><dd>{count(c!.COMPLETED)}</dd></div>
          <div className={c!.FAILED ? "bad" : ""}><dt>Failed / blocked / timed out</dt><dd>{count(c!.FAILED)}</dd></div>
        </dl>
        <div className="progress-line my-2.5! mx-0!" role="progressbar" aria-label="Pages done" aria-valuemin={0} aria-valuemax={c!.TOTAL} aria-valuenow={done}
         ><i style={{ width: `${c!.TOTAL ? (100 * done / c!.TOTAL).toFixed(1) : 0}%` }} /></div>
        <div className="toolbar" data-reveal>
          <SegmentedControl label="State" value={state} onChange={(k) => { setState(k); setOffset(0); }}
            options={STATES.map(([k, l]) => ({ value: k, label: l, count: stateCount(k) }))} />
          <label className="sr-only" htmlFor="q-search">Find a page</label>
          <input id="q-search" className="search" type="search" placeholder="Find a page" value={q} onChange={(e) => setQ(e.target.value)} />
          {c!.FAILED > 0 && !live && <button className="btn" onClick={retry}><Icon name="play" />Retry the {count(c!.FAILED)} failed pages</button>}
        </div>
        <DataTable caption="Queue" columns={cols} rows={d.rows} rowKey={(r) => r.id} className="explore-table-dt"
          empty={{ title: query ? `No page in this list matches "${query}"` : "Nothing here", body: state !== "all" ? "Try another state." : undefined }}
          footer={<Pager offset={offset} limit={PAGE} count={d.rows.length} total={d.total} onPage={setOffset} />} />
      </>)}
    </div>
  );
}
