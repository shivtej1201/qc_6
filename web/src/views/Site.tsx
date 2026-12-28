import { useEffect, useState } from "react";
import { api, type Run, type Site } from "../api";
import { go } from "../main";
import { useViewMotion } from "../motion";
import { useApp } from "../store";
import { Confirm, ErrorBox, Icon, ago, count, useLoad, useToast } from "../ui";
import { DataTable, EmptyState, PageHeader, Panel, RunStatusBadge, Skeleton, Stat, Tabs, type Column } from "../components/ui";
import { SiteSettings } from "./Settings";

/* WP-3: one site's page. Overview (health, last check, open problems, next scheduled check), History (its checks),
   Settings (the same site settings as Settings, same save) and Danger zone (delete: owners, type the address).
   Opening a site makes it the site the other screens show. */

const TABS = [{ id: "overview", label: "Overview" }, { id: "history", label: "History" }, { id: "settings", label: "Settings" },
  { id: "danger", label: "Danger zone" }];

export function SiteView({ params, onChanged }: { params: URLSearchParams; onChanged: () => void }) {
  const id = Number(params.get("id")) || 0;
  const tab = TABS.some((t) => t.id === params.get("tab")) ? params.get("tab")! : "overview";
  const site = useLoad(() => (id ? api.site(id) : Promise.reject(new Error("no site"))), [id]);
  const { siteId, pickSite } = useApp();
  const ref = useViewMotion<HTMLDivElement>([!!site.data]);     // not on a tab change: hiding the view mid-fade drops the keyboard focus
  useEffect(() => { if (site.data && site.data.id !== siteId) { pickSite(site.data.id); onChanged(); } }, [site.data, siteId, pickSite, onChanged]);

  if (!id || (site.error && /not found|no site/i.test(site.error)))
    return (
      <div className="view"><PageHeader title="Site" />
        <EmptyState title="This site isn't here any more" action={<a className="btn primary" href="#/sites">All sites</a>}>
          It may have been deleted, or the link is from another workspace.</EmptyState></div>
    );
  if (site.error) return <div className="view"><PageHeader title="Site" /><ErrorBox text={site.error} onRetry={site.reload} /></div>;
  if (!site.data) return <div className="view"><Skeleton lines={4} label="Loading the site…" /></div>;
  const s = site.data;
  const sitemap = String(s.settings?.sitemap || `${s.base_url}/sitemap.xml`);
  return (
    <div className="view site-page" ref={ref}>
      <PageHeader title={s.primary_host} lede={<>{s.name !== s.primary_host && <>{s.name} · </>}<a href={s.base_url} target="_blank" rel="noreferrer noopener">{s.base_url}</a></>}
        actions={<button className="btn primary" onClick={() => go("start", { sitemap })}><Icon name="play" />Start a check</button>} />
      <Tabs label={`${s.primary_host} sections`} tabs={TABS} value={tab} onChange={(t) => go("site", { id, tab: t })}>
        {tab === "overview" && <Overview site={s} />}
        {tab === "history" && <History site={s} />}
        {tab === "settings" && <SiteSettings site={s} onSaved={() => { site.reload(); onChanged(); }} />}
        {tab === "danger" && <Danger site={s} onDeleted={onChanged} />}
      </Tabs>
    </div>
  );
}

function Overview({ site }: { site: Site }) {
  const summary = useLoad(() => api.sites(site.primary_host), [site.id]);
  const row = summary.data?.sites.find((x) => x.id === site.id);
  const last = row?.last_run;
  return (
    <div className="grid gap-4">
      <div className="stats site-kpis">
        <Stat label="Health score" value={row?.score == null ? null : Math.round(row.score)} missing="No completed check yet" href="#/insights" />
        <Stat label="Open problems" value={row ? row.open_fixes ?? 0 : null} missing="Loading" href="#/fixes" />
        <Stat label="Last check" value={last ? ago(last.finished_at || last.created_at) : null} missing="No check yet" href="#/live" />
        <Stat label="Next scheduled check" value={row?.next_check_at ? new Date(row.next_check_at).toLocaleString() : null} missing="None scheduled" href="#/schedules" />
      </div>
      {summary.error && <ErrorBox text={summary.error} onRetry={summary.reload} />}
      <Panel title="This site">
        <dl className="site-facts">
          <dt>Address</dt><dd className="mono">{site.base_url}</dd>
          <dt>Sitemap</dt><dd className="mono">{site.settings?.sitemap || "Found from robots.txt at each check"}</dd>
          <dt>Crawl speed</dt><dd>{site.settings?.rate_rps ? `${site.settings.rate_rps} requests a second` : "Standard"}</dd>
          <dt>Last check</dt><dd>{last ? <><RunStatusBadge status={last.status} /> {ago(last.finished_at || last.created_at)}</> : "No check yet"}</dd>
        </dl>
        <div className="row gap-2 flex-wrap mt-3">
          <a className="btn" href="#/today">Command Center</a>
          <a className="btn quiet" href="#/fixes">Problems</a>
          <a className="btn quiet" href="#/schedules">Schedules</a>
        </div>
      </Panel>
    </div>
  );
}

function History({ site }: { site: Site }) {
  const runs = useLoad(() => api.runs(site.id), [site.id], "runs");
  const cols: Column<Run>[] = [
    { key: "id", header: "Check", cell: (r) => <a href={`#/live?run=${r.id}`}>#{r.id}</a>, sortValue: (r) => r.id },
    { key: "status", header: "Status", cell: (r) => <RunStatusBadge status={r.status} /> },
    { key: "kind", header: "Kind", cell: (r) => r.spot ? `Spot check: ${r.spot.label}` : r.kind },
    { key: "pages", header: "Pages", numeric: true, cell: (r) => r.summary?.pages != null ? count(r.summary.pages) : count(r.progress?.pages_done ?? 0),
      sortValue: (r) => r.summary?.pages ?? r.progress?.pages_done ?? 0 },
    { key: "started", header: "Started", cell: (r) => r.started_at ? new Date(r.started_at).toLocaleString() : <span className="faint">Waiting</span>,
      sortValue: (r) => r.started_at || "" },
    { key: "finished", header: "Finished", cell: (r) => r.finished_at ? ago(r.finished_at) : <span className="faint">–</span> },
    { key: "reports", header: "Reports", cell: (r) => <a href={`#/reports?run=${r.id}`} aria-label={`Reports of check ${r.id}`}>Reports</a> },
  ];
  const finished = (runs.data?.runs ?? []).filter((r) => r.status === "completed").length;
  return (
    <>
      <div className="row flex-wrap justify-between mb-3">
        <p className="faint m-0">Every check of {site.primary_host}, newest first. Open one to see it run, or its reports.</p>
        {finished >= 2 && <a className="btn" href="#/pages?tab=compare"><Icon name="layers" />Compare two checks</a>}
      </div>
      <DataTable caption={`Checks of ${site.primary_host}`} columns={cols} rows={runs.data?.runs ?? null} rowKey={(r) => r.id}
        loading={runs.loading} error={runs.error} onRetry={runs.reload} className="rt"
        empty={{ title: "No checks yet", body: "Start a check to see this site's pages, problems and health score." }} />
      {(runs.data?.runs.length ?? 0) >= 50 && <p className="faint">The 50 most recent checks.</p>}
    </>
  );
}

function Danger({ site, onDeleted }: { site: Site; onDeleted: () => void }) {
  const me = useLoad(() => api.me(), [], "me");
  const [open, setOpen] = useState(false);
  const toast = useToast();
  const owner = me.data?.member.role === "owner";
  return (
    <Panel title="Delete this site" className="danger-zone">
      <p className="mt-0">Removes everything QC stored about {site.primary_host}: every check, page, problem, journey, screenshot and
        report. It can't be undone. A check that is running must be paused or cancelled first.</p>
      {me.data && !owner && <p className="faint">Only owners of this workspace can delete a site.</p>}
      <button className="btn danger" disabled={!owner} onClick={() => setOpen(true)}>Delete {site.primary_host}…</button>
      {open && (
        <Confirm title={`Delete ${site.primary_host}?`} confirmText="Delete the site" typeToConfirm={site.primary_host} onClose={() => setOpen(false)}
          onConfirm={async () => {
            const out = await api.deleteSite(site.id, site.name);
            toast(`${site.primary_host} deleted, with ${out.checks} check${out.checks === 1 ? "" : "s"}.`);
            setOpen(false); onDeleted(); go("sites");
          }}>
          <p className="m-0">Every check, page, problem, journey, screenshot and report of {site.primary_host} goes. This can't be undone.</p>
        </Confirm>
      )}
    </Panel>
  );
}
