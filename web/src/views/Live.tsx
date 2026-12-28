import { useEffect, useRef, useState } from "react";
import { api, type Run, type Site } from "../api";
import { go } from "../main";
import { fadeText, useViewMotion } from "../motion";
import { runKind, Confirm, ErrorBox, Icon, Sev, ago, count, useLoad, useToast } from "../ui";
import { DataTable, EmptyState, PageHeader, RunStatusBadge, Skeleton, StatusBadge, type Column } from "../components/ui";
import { STATE_TEXT, pausedCheck, useConnection } from "../connection";

const STEP_TEXT: Record<string, string> = {
  open: "Loading the page", settled: "Page settled", consent: "Answered the cookie banner", read: "Reading", scrolled: "Scrolling down",
  measured: "Measuring", done: "Done, moving on",
};

export function duration(sec: number): string {
  const s = Math.round(sec);
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60), h = Math.floor(m / 60);
  return h ? `${h} h ${m % 60} min` : `${m} min ${s % 60} s`;
}

/** Seconds left at the average speed so far (pages a minute), or null when there is no honest estimate: not running,
 *  not fetching pages, a spider crawl (its total grows), no speed yet, or nothing left. */
export function timeLeft(live: boolean, stage: string | undefined, spider: boolean | undefined, perMinute: number | null,
                         done: number, total: number): number | null {
  if (!live || stage !== "coverage" || spider !== false || !perMinute || !(total > done)) return null;
  return (total - done) / perMinute * 60;
}

type Lane = { url: string; device: string; status: string; steps: string[] };

export function LiveView({ site, params }: { site: Site; params: URLSearchParams }) {
  const runs = useLoad(() => api.runs(site.id), [site.id], "runs");
  const runId = Number(params.get("run")) || runs.data?.runs[0]?.id || 0;
  const detail = useLoad(() => (runId ? api.run(runId) : Promise.resolve(null)), [runId]);
  const [run, setRun] = useState<Run | null>(null);
  const [lanes, setLanes] = useState<Lane[]>([]);
  const [found, setFound] = useState<{ id: number; title: string; severity: any; pages: number }[]>([]);
  const ref = useViewMotion<HTMLDivElement>([!!detail.data]);
  const lede = useRef<HTMLParagraphElement>(null);
  const toast = useToast();

  useEffect(() => {
    if (!detail.data) return;
    setRun(detail.data.run);
    setFound(detail.data.found);
    setLanes(detail.data.recent_visits.slice(0, 8).map((v: any) => ({ url: v.page_url, device: v.device, status: v.status,
      steps: (v.timeline || []).map((s: any) => s.step) })));
  }, [detail.data]);

  // The live stream ends when the database connection behind it is lost; it is opened again once the connection is
  // back (restoredCount), and the 8-second refresh below keeps the check's state right whatever the stream does.
  const restoredCount = useConnection((c) => c.restoredCount);
  useEffect(() => {
    if (!run || !["queued", "running", "pausing", "cancelling"].includes(run.status)) return;
    const es = new EventSource(`/api/v2/stream?run=${run.id}`);
    let lane = 0;
    const onProgress = (e: MessageEvent) => {
      const d = JSON.parse(e.data);
      setRun((r) => (r ? { ...r, status: "running", progress: { ...r.progress, ...d } } : r));
      fadeText(lede.current);
    };
    es.addEventListener("progress", onProgress);
    es.addEventListener("visit", (e: MessageEvent) => {
      const d = JSON.parse(e.data);
      onProgress(e);
      setLanes((ls) => {
        const next = [...ls];
        next[(d.lane ?? lane++) % 8] = { url: d.url, device: d.device, status: d.status, steps: d.steps || [] };
        return next;
      });
    });
    es.addEventListener("journey", (e: MessageEvent) => {
      const d = JSON.parse(e.data);
      toast(`Journey "${d.name}" ${d.status === "passed" ? "passed" : `failed at step ${d.failed_step}`}.`);
    });
    let refresh = 0;
    const finish = () => { es.close(); window.clearInterval(refresh); detail.reload(); runs.reload(); };
    refresh = window.setInterval(() => {
      api.run(run.id).then((d) => {
        setFound(d.found);
        if (!["queued", "running", "pausing", "cancelling"].includes(d.run.status)) finish();   // ended, stream or not
        else setRun((r) => (r ? { ...r, status: d.run.status, progress: { ...r.progress, ...d.run.progress } } : r));
      }).catch(() => {});
    }, 8000);
    es.addEventListener("completed", finish);
    es.addEventListener("failed", finish);
    es.addEventListener("paused", finish);
    return () => { es.close(); window.clearInterval(refresh); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [run?.id, run?.status === "running" || run?.status === "queued", restoredCount]);

  const [toDelete, setToDelete] = useState<Run | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const connStatus = useConnection((c) => c.status);
  const connPhase = useConnection((c) => c.phase);
  const ticking = !!run && ["queued", "running", "pausing", "cancelling"].includes(run.status);
  useEffect(() => { if (!ticking) return; const t = window.setInterval(() => setNow(Date.now()), 1000); return () => window.clearInterval(t); }, [ticking]);
  // During a connection outage keep showing what was loaded (with the paused state below) rather than the error.
  const outage = connPhase === "lost" || connPhase === "server";
  if ((runs.error || detail.error) && !(outage && runs.data && run)) return <div className="view"><PageHeader title="Live crawl" />
    <ErrorBox text={(runs.error || detail.error)!} onRetry={detail.reload} /></div>;
  if (!runs.data || (runId && !run)) return <div className="view"><PageHeader title="Live crawl" /><Skeleton lines={5} label="Loading the check…" /></div>;
  if (!runId || !run) return (
    <div className="view"><PageHeader title="Live crawl" />
      <EmptyState title="No check yet" action={<a className="btn primary" href="#/start"><Icon name="play" />Start a check</a>}>
        A check of {site.primary_host} shows here while it runs: pages done, visitors, and what it finds.</EmptyState></div>
  );

  // Paused because the database connection was lost: the stored status may still say "running" (it can't be written
  // while the database is away), so the worker's status board decides what this screen shows. It resumes by itself.
  const lost = connPhase === "lost" ? pausedCheck(connStatus, run.id) : null;
  // While paused, the stored progress is as last saved before the loss; the worker's checkpoint is newer and is shown.
  const cp = lost?.checkpoint;
  const p = cp && cp.pages_done != null
    ? { ...(run.progress || {}), pages_done: cp.pages_done, pages_total: cp.pages_total ?? run.progress?.pages_total,
        pages_fetched: cp.pages_done, pages_pending: cp.pages_pending ?? run.progress?.pages_pending,
        pages_failed: cp.pages_failed ?? run.progress?.pages_failed }
    : run.progress || {};
  const pagesDone = p.pages_done ?? run.summary?.pages ?? 0, pagesTotal = p.pages_total ?? run.summary?.pages ?? 0;
  const visitsDone = p.visits_done ?? run.summary?.visited ?? 0, visitsTotal = p.visits_total ?? run.summary?.visits_planned ?? 0;
  const live = !lost && ["queued", "running", "pausing", "cancelling"].includes(run.status);
  const control = async (what: "pause" | "resume" | "cancel" | "retry") => {
    try {
      if (what === "pause") { await api.pauseRun(run.id); toast("Pausing. Visitors finish the page they're on; nothing already checked is lost."); }
      if (what === "resume") { await api.resumeRun(run.id); toast("Resuming where it stopped."); }
      if (what === "cancel") { const r = await api.cancelRun(run.id); toast(r.status === "cancelling" ? "Stopping: the pages in hand finish, then it's cancelled." : "Check cancelled."); }
      if (what === "retry") { await api.retryRun(run.id); toast("Back in the queue. It carries on from where it stopped."); }
      detail.reload(); runs.reload();
    } catch (e: any) { toast(e.detail || e.title || e.message); }
  };
  // elapsed and speed from the check's own times and page count (nothing estimated): running for = now - started
  const startMs = run.started_at ? Date.parse(run.started_at) : null;
  const endMs = live || lost ? now : run.finished_at ? Date.parse(run.finished_at) : null;
  const elapsed = startMs != null && endMs != null && endMs >= startMs ? (endMs - startMs) / 1000 : null;
  const rate = elapsed && elapsed >= 30 && pagesDone ? pagesDone / (elapsed / 60) : null;
  // PERF-1G: time left, an estimate from the average speed so far, only while the pages of a fixed list are being
  // fetched (a spider crawl keeps finding pages, so its total is not final), after 30 s. Labelled as an estimate.
  const left = timeLeft(live, p.stage, p.spider, rate, pagesDone, pagesTotal);
  const frac = p.stage === "visits" ? (visitsTotal ? visitsDone / visitsTotal : 0) : (pagesTotal ? pagesDone / pagesTotal : 0);
  const sentence = lost
    ? `${STATE_TEXT[lost.state]}. ${count(lost.checkpoint?.pages_done ?? pagesDone)} pages are saved; the check resumes automatically from there when the database answers again.`
    : live
    ? (p.stage === "visits" ? `Visitors have checked ${count(visitsDone)} of ${count(visitsTotal)} sample pages in a real browser.`
      : `${count(pagesDone)} of ${count(pagesTotal)} pages checked.`)
    : run.status === "paused" ? "Paused. Resume to carry on where it stopped." : run.status === "completed" ? `Finished ${ago(run.finished_at)}. ${count(run.summary?.pages)} pages checked${run.summary?.visited ? `, ${count(run.summary.visited)} visited in a real browser` : ""}.`
      : run.status === "failed" ? `This check stopped: ${run.error}` : `This check was ${run.status}.`;
  const imported = run.options?.imported_from === "QC V5";
  const pastCols: Column<Run>[] = [
    { key: "id", header: "Check", numeric: true, className: "nowrap", cell: (r) => `#${r.id}` },
    { key: "what", header: "What", className: "nowrap", cell: (r) => r.spot ? <><span className="spot-tag">spot</span> {r.spot.label}</> : runKind(r) },
    { key: "status", header: "Status", cell: (r) => {
      const l = connPhase === "lost" ? pausedCheck(connStatus, r.id) : null;
      return l ? <StatusBadge tone="warn" label={STATE_TEXT[l.state]} /> : <RunStatusBadge status={r.status} />; } },
    { key: "finished", header: "Finished", className: "nowrap", cell: (r) => (r.finished_at ? ago(r.finished_at) : "—") },
    { key: "pages", header: "Pages", numeric: true, cell: (r) => count(r.summary?.pages) },
    { key: "act", header: "Actions", className: "nowrap", cell: (r) => <>
      <button className="btn quiet small" onClick={() => go("live", { run: r.id })} aria-label={`Open check ${r.id}`}>Open</button>
      {!["running", "pausing", "cancelling"].includes(r.status) &&
        <button className="btn quiet small" onClick={() => setToDelete(r)} aria-label={`Delete check ${r.id}`}>Delete</button>}</> },
  ];
  const spot = run.spot || run.options?.spot;

  return (
    <div className="view" ref={ref}>
      <div className="head">
        <div>
          <h1>Live crawl</h1>
          <p className="live-of"><b>{live ? "Checking" : "Check"} #{run.id}</b> · {site.primary_host} · {runKind(run)} {lost ? <StatusBadge tone="warn" label={STATE_TEXT[lost.state]} /> : <RunStatusBadge status={run.status} />}</p>
          <p className="lede" ref={lede} aria-live="polite">{sentence}</p>
        </div>
        <div className="head-actions">
          {!lost && run.status === "running" && <button className="btn" onClick={() => control("pause")}><Icon name="pause" />Pause</button>}
          {run.status === "paused" && <button className="btn primary" onClick={() => control("resume")}><Icon name="play" />Resume</button>}
          {!lost && ["paused", "queued", "running", "pausing"].includes(run.status) && <button className="btn quiet" onClick={() => setCancelling(true)}>Cancel…</button>}
          {run.status === "failed" && <button className="btn primary" onClick={() => control("retry")}><Icon name="play" />Retry from where it stopped</button>}
        </div>
      </div>
      <dl className="live-figures" aria-label="Progress">
        <div><dt>Pages</dt><dd className="num">{count(pagesDone)}{pagesTotal ? <small> of {count(pagesTotal)}</small> : null}</dd></div>
        {visitsTotal > 0 && <div><dt>Real-browser visits</dt><dd className="num">{count(visitsDone)}<small> of {count(visitsTotal)}</small></dd></div>}
        <div><dt>{lost ? "Time so far" : live ? "Running for" : "Took"}</dt><dd className="num">{elapsed == null ? "—" : duration(elapsed)}</dd></div>
        {left != null && <div><dt>Time left (estimate)</dt><dd className="num">about {duration(left)}</dd></div>}
        <div><dt>Average speed</dt><dd className="num">{rate == null ? "—" : <>{rate < 10 ? rate.toFixed(1) : count(Math.round(rate))}<small> pages a minute</small></>}</dd></div>
      </dl>
      {!lost && run.progress?.connection?.outages > 0 && (
        <p className="faint text-[13px] mt-0 mx-0 mb-3">This check paused {run.progress.connection.outages === 1 ? "once" : `${run.progress.connection.outages} times`} because
          the database connection was lost, and resumed by itself{run.progress.connection.outages === 1 ? "" : " each time"} from its last saved step.</p>
      )}
      {run.status === "failed" && <div className="error-box" role="alert"><b>Why it stopped</b><p>{run.error || "The check didn't say why."}</p></div>}
      {cancelling && <Confirm title={`Cancel check #${run.id}?`} confirmText="Cancel the check" onClose={() => setCancelling(false)}
        onConfirm={async () => { setCancelling(false); await control("cancel"); }}>
        <p className="m-0">Pages already checked are kept with their problems. The rest isn't checked, and a cancelled check can't be resumed.</p>
      </Confirm>}
      {spot && <p className="pill new mb-3.5 whitespace-normal">Spot check: {spot.label}{spot.file ? ` (from ${spot.file})` : ""}.
        Its results are its own; the site's health score and fixes list aren't changed by it.</p>}
      {imported && <p className="pill new mb-3.5 whitespace-normal">Imported from QC V5 ({run.options?.v5_name || run.options?.v5_job}).
        V5 kept no page HTML, so page types come from URL patterns; there were no real-browser visits.</p>}
      {live && <div className="progress-line" aria-hidden="true"><i style={{ width: `${(frac * 100).toFixed(1)}%` }} /></div>}
      <p className="faint text-[13px] mt-0 mx-0 mb-5">
        Stage: {lost ? `paused: connection lost (${lost.checkpoint?.stage || p.stage || "in progress"})` : run.status === "paused" ? `paused after ${(p.stages_done || []).length ? (p.stages_done || []).join(", ") : "part of the page check"}` : p.stage === "visits" ? "real-visitor checks" : p.stage === "coverage" ? "every page and link" : p.stage === "analysing" ? "working out problems and scores" : live ? "starting" : "finished"} ·
        Each visitor reads one page at a time and pauses like a person.
      </p>
      {p.urls_discovered != null && (
        <div className="kpis crawl-kpis" data-reveal aria-label="Crawl progress">
          {([["URLs discovered", p.urls_discovered], ["Pages fetched", p.pages_fetched], ["Pages audited", p.pages_audited],
             ["Pending", p.pages_pending], ["Blocked by robots.txt", p.pages_blocked], ["Fetch failed", p.pages_failed],
             ["HTTP errors", p.pages_http_error],
             [p.spider ? (live ? "Current depth" : "Deepest depth") : "Crawl depth", live ? (p.current_depth ?? p.deepest_depth) : p.deepest_depth]] as [string, number | undefined][])
            .map(([label, v]) => (
              <div className="kpi" key={label}><span className="kpi-label">{label}</span>
                <span className="kpi-value"><b className="num">{v == null ? "—" : count(v)}</b></span></div>
            ))}
        </div>
      )}
      <div className="grid g-main">
        <div className="panel" data-reveal>
          <div className="panel-head"><h2>Visitors</h2><span className="faint text-[13px]">{live ? "right now" : "last pages visited"}</span></div>
          {lanes.length === 0 ? <p className="empty">Visitors start after the pages are listed.</p> : (
            <div className="lanes">
              {lanes.filter(Boolean).map((l, i) => (
                <div className="lane" key={i}>
                  <Icon name={l.device === "mobile" ? "mobile" : "desktop"} />
                  <span className="path" title={l.url}>{safePath(l.url)}</span>
                  <span className="act">{l.status === "challenged" ? "Stopped: bot check" : l.status === "failed" ? "Couldn't load" :
                    STEP_TEXT[l.steps[l.steps.length - 1]] || "Loading"}</span>
                </div>
              ))}
            </div>
          )}
        </div>
        <div className="panel" data-reveal>
          <div className="panel-head"><h2>Found in this check</h2><span className="faint text-[13px]">grouped into fixes</span></div>
          {found.length === 0 ? <p className="empty">Nothing yet.</p> : (
            <ul className="found">
              {found.map((f) => (
                <li key={f.id}><Sev s={f.severity} /><a href={`#/fixes?fix=${f.id}`} className="text-inherit">{f.title}</a></li>
              ))}
            </ul>
          )}
        </div>
      </div>
      <Timeline runId={run.id} live={live} />
      <div className="panel mt-4" data-reveal>
        <div className="panel-head"><h2>Past checks</h2><span className="faint text-[13px]">the last 50</span></div>
        <DataTable caption="Past checks" flat columns={pastCols} rows={runs.data?.runs || []} rowKey={(r) => r.id}
          rowProps={(r) => ({ "aria-current": r.id === run.id ? "true" : undefined })} empty={{ title: "No checks yet" }} />
      </div>
      {toDelete && (
        <Confirm title={`Delete check #${toDelete.id}?`} confirmText="Delete the check" onClose={() => setToDelete(null)}
          onConfirm={async () => {
            const out = await api.deleteRun(toDelete.id);
            toast(`Check #${toDelete.id} deleted: ${count(out.pages)} pages` + (out.fixes_removed ? `, ${out.fixes_removed} fixes only it had found` : "") + ".");
            setToDelete(null); runs.reload(); go("live");
          }}>
          <p className="m-0">Its pages, findings, visits, screenshots and report files are removed. Fixes that no other check found go too,
            unless someone commented on them or opened a ticket. This can't be undone; the audit log keeps a note of it.</p>
        </Confirm>
      )}
    </div>
  );
}

function safePath(u: string) {
  try { const x = new URL(u); return x.pathname + x.search; } catch { return u; }
}


/* What happened to this check and how fast it went, minute by minute (refreshes while it runs). */
function Timeline({ runId, live }: { runId: number; live: boolean }) {
  const t = useLoad(() => api.timeline(runId), [runId]);
  useEffect(() => {
    if (!live) return;
    const i = window.setInterval(t.reload, 5000);
    return () => window.clearInterval(i);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [live, runId]);
  if (!t.data || (t.data.events.length === 0 && t.data.minutes.length === 0)) return null;
  const mins = t.data.minutes.slice(-30);
  const peak = Math.max(1, ...mins.map((m) => m.pages));
  return (
    <div className="grid g-2 mt-4">
      <div className="panel" data-reveal>
        <div className="panel-head"><h2>Timeline</h2><span className="faint text-[13px]">newest first</span></div>
        <ol className="run-timeline" tabIndex={0} aria-label="Timeline of this check">
          {t.data.events.slice(0, 30).map((e, i) => (
            <li key={i} className={`ev-${e.kind}`}><time dateTime={e.created_at}>{new Date(e.created_at).toLocaleTimeString()}</time><span>{e.message}</span></li>
          ))}
        </ol>
      </div>
      <div className="panel" data-reveal>
        <div className="panel-head"><h2>Pages per minute</h2><span className="faint text-[13px]">last {mins.length} min</span></div>
        {mins.length === 0 ? <p className="empty">Figures appear after the first minute of crawling.</p> : (<>
          <div className="minute-bars" role="img" aria-label={`Pages per minute, latest ${mins[mins.length - 1].pages}`}>
            {mins.map((m) => <i key={m.minute} style={{ height: `${Math.max(4, (m.pages / peak) * 100)}%` }} className={m.errors ? "err" : ""}
              title={`${new Date(m.minute).toLocaleTimeString()}: ${m.pages} pages, ${m.errors} errors, ${m.avg_ms ?? "–"} ms`} />)}
          </div>
          <details className="sample"><summary>As a table</summary>
            <DataTable caption="Pages per minute" flat rows={[...mins].reverse()} rowKey={(m) => m.minute} columns={[
              { key: "minute", header: "Minute", cell: (m) => new Date(m.minute).toLocaleTimeString() },
              { key: "pages", header: "Pages", numeric: true, cell: (m) => count(m.pages) },
              { key: "errors", header: "Errors", numeric: true, cell: (m) => count(m.errors) },
              { key: "ms", header: "Avg. response", numeric: true, cell: (m) => (m.avg_ms == null ? "–" : `${m.avg_ms} ms`) }]} /></details>
        </>)}
      </div>
    </div>
  );
}
