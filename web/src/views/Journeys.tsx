import { useState } from "react";
import { api, type Site } from "../api";
import { DataTable, PageHeader, Panel, Skeleton, StatusBadge, type Column } from "../components/ui";
import { go } from "../main";
import { useViewMotion } from "../motion";
import { Confirm, ErrorBox, ago, useLoad, useToast } from "../ui";

type Journey = Awaited<ReturnType<typeof api.journeys>>["journeys"][number];

const EXAMPLE = `name: Check loan eligibility
device: mobile
steps:
  - open: /personal-loan
    expect:
      - visible: "role=heading[name=/Personal Loan/i]"
  - click: "role=link[name='Check eligibility']"
  - fill:
      "label=Monthly income": "85000"
  - click: "role=button[name='Continue']"
    expect:
      - visible: "text=/eligible/i"
      - no_console_errors: true
  - stop_before: "role=button[name='Submit application']"
`;

export function JourneysView({ site, params }: { site: Site; params: URLSearchParams }) {
  const list = useLoad(() => api.journeys(site.id), [site.id]);
  const runParam = Number(params.get("run")) || 0;
  const firstRun = list.data?.journeys.find((j) => j.recent.length)?.recent.slice(-1)[0]?.id || 0;
  const runId = runParam || firstRun;
  const jr = useLoad(() => (runId ? api.journeyRun(runId) : Promise.resolve(null)), [runId]);
  const ref = useViewMotion<HTMLDivElement>([!!list.data]);
  const [editing, setEditing] = useState(false);
  const [yaml, setYaml] = useState(EXAMPLE);
  const [err, setErr] = useState<string | null>(null);
  const [rec, setRec] = useState("");
  const [recName, setRecName] = useState("");
  const convert = async () => {
    setErr(null);
    try {
      const out = await api.convertRecording(site.id, rec, recName || "Recorded journey", "desktop");
      setYaml(out.yaml);
      toast(out.skipped.length ? `Converted. ${out.skipped.length} line(s) weren't understood and were left out.` : "Converted. Check the steps, then save.");
    } catch (e: any) { setErr(e.detail || e.message); }
  };
  const toast = useToast();
  const [toDelete, setToDelete] = useState<{ id: number; name: string } | null>(null);

  const save = async () => {
    setErr(null);
    try { await api.saveJourney(site.id, yaml); toast("Journey saved. It runs with the next check."); setEditing(false); list.reload(); }
    catch (e: any) { setErr(e.detail || e.message); }
  };

  const js = list.data?.journeys || [];
  const passed = js.filter((j) => j.recent.length && j.recent[j.recent.length - 1].status === "passed").length;
  const lastOf = (j: Journey) => j.recent[j.recent.length - 1];
  const header = (
    <PageHeader title="Journeys"
      lede={<>Paths your customers take, walked at a person's pace with every check.
        {js.length ? <> <b>{passed} of {js.length} passed last time.</b></> : null}</>}
      actions={<button className="btn primary" aria-expanded={editing} onClick={() => setEditing(!editing)}>{editing ? "Close the editor" : "Add a journey"}</button>} />
  );
  if (list.error) return <div className="view">{header}<ErrorBox text={list.error} onRetry={list.reload} /></div>;
  // The journey's name is the one way in by keyboard (a link to its latest run); the row click is a mouse shortcut to the same place.
  const cols: Column<Journey>[] = [
    { key: "name", header: "Journey", className: "title", sortValue: (j) => j.name.toLowerCase(),
      cell: (j) => { const last = lastOf(j); return last ? <a href={`#/journeys?run=${last.id}`} onClick={(e) => e.stopPropagation()}>{j.name}</a> : j.name; } },
    { key: "device", header: "Device", sortValue: (j) => j.device, cell: (j) => (j.device === "mobile" ? "Mobile" : "Desktop") },
    { key: "recent", header: "Recent runs", cell: (j) => (
      <span className="dots" role="img" aria-label={`${j.recent.filter((r) => r.status === "passed").length} passed of ${j.recent.length}`}>
        {j.recent.map((r) => <i key={r.id} className={r.status === "passed" ? "" : "f"} />)}</span>) },
    { key: "last", header: "Last run", cell: (j) => { const last = lastOf(j); return last
      ? <StatusBadge tone={last.status === "passed" ? "pass" : "fail"}
          label={last.status === "passed" ? `Passed · ${(last.duration_ms / 1000).toFixed(0)} s` : `Failed at step ${last.failed_step}`} />
      : <span className="faint">Not run yet</span>; } },
    { key: "act", header: "Actions", cell: (j) => (
      <button className="btn quiet small" aria-label={`Delete journey ${j.name}`}
        onClick={(e) => { e.stopPropagation(); setToDelete({ id: j.id, name: j.name }); }}>Delete</button>) },
  ];
  return (
    <div className="view" ref={ref}>
      {header}
      {editing && (
        <Panel title="New journey" className="mb-4.5!" actions={<span className="faint text-[13px]!">Buttons like Submit or Pay are never pressed; use stop_before.</span>}>
          <details className="mb-3!">
            <summary className="cursor-pointer!">Record it instead of writing it</summary>
            <p className="faint text-[13px]!">Run <span className="mono">npx playwright codegen --target python {site.base_url}</span> on your computer,
              click through the journey, then paste the generated code here.</p>
            <label className="sr-only" htmlFor="rec-name">Journey name</label>
            <input id="rec-name" className="input mb-2! w-full!" placeholder="Journey name" value={recName} onChange={(e) => setRecName(e.target.value)} />
            <label className="sr-only" htmlFor="rec">Recorded code</label>
            <textarea id="rec" className="input min-h-[120px]!" placeholder="page.goto(...)" value={rec} onChange={(e) => setRec(e.target.value)} />
            <div className="row mt-2!"><button className="btn" type="button" disabled={rec.length < 10} onClick={convert}>Turn into steps</button></div>
          </details>
          <label className="sr-only" htmlFor="yaml">Journey steps</label>
          <textarea id="yaml" className="input" value={yaml} onChange={(e) => setYaml(e.target.value)} spellCheck={false} />
          {err && <div className="mt-2.5!"><ErrorBox text={err} /></div>}
          <div className="row mt-2.5!"><button className="btn primary" onClick={save}>Save journey</button></div>
        </Panel>
      )}
      <div className="mb-4.5!" data-reveal>
        <DataTable<Journey> caption="Journeys and their recent runs" wrapClassName="rt" columns={cols} rows={list.data ? js : null} rowKey={(j) => j.id}
          loading={list.loading}
          onRowClick={(j) => { const last = lastOf(j); if (last) go("journeys", { run: last.id }); }}
          rowProps={(j) => ({ "aria-current": lastOf(j) && lastOf(j).id === runId ? "true" : undefined })}
          empty={{ title: "No journeys yet", body: <>Use Add a journey above to check a path like "apply for a loan".</> }} />
      </div>
      {toDelete && (
        <Confirm title={`Delete the journey "${toDelete.name}"?`} confirmText="Delete the journey" onClose={() => setToDelete(null)}
          onConfirm={async () => { const out = await api.deleteJourney(toDelete.id); toast(`Journey deleted with its ${out.runs} run${out.runs === 1 ? "" : "s"}.`);
            setToDelete(null); list.reload(); go("journeys"); }}>
          <p className="m-0!">Its steps, past runs and screenshots are removed, and it won't run with future checks. This can't be undone.</p>
        </Confirm>
      )}
      {runId > 0 && jr.loading && !jr.data && <Skeleton lines={3} label="Loading the journey run…" />}
      {jr.error && <ErrorBox text={jr.error} onRetry={jr.reload} />}
      {jr.data && (
        <Panel title={`${jr.data.journey_run.name} · ${ago(jr.data.journey_run.started_at)} · ${jr.data.journey_run.device}`}
          actions={<StatusBadge tone={jr.data.journey_run.status === "passed" ? "pass" : "fail"} label={jr.data.journey_run.status === "passed" ? "Passed" : "Failed"} />}>
          <div className="film">
            {jr.data.steps.map((s) => (
              <div className={`frame ${s.status}`} key={s.idx}>
                {s.screenshot ? <img src={api.objectUrl(s.screenshot)} alt={`After step ${s.idx}: ${s.label}`} loading="lazy" /> : <div className="ph" />}
                <b>{s.idx} {s.label}</b>
                <span className={s.status === "failed" ? "text-[color:var(--critical)]!" : "faint"}>
                  {s.status === "passed" ? `${(s.duration_ms / 1000).toFixed(1)} s` : s.status === "failed" ? "Didn't work" : "Not reached"}</span>
              </div>
            ))}
          </div>
          {jr.data.journey_run.failure_text && (
            <div className="failure"><h3>Step {jr.data.journey_run.failed_step} didn't work</h3><p>{jr.data.journey_run.failure_text}</p></div>
          )}
        </Panel>
      )}
    </div>
  );
}
