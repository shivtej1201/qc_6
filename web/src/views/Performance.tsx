import { useState } from "react";
import { api, type Insights, type Site } from "../api";
import { useViewMotion } from "../motion";
import { ErrorBox, EvidenceBadge, count, day, useLoad } from "../ui";
import { DataTable, EmptyState, PageHeader, Panel, SegmentedControl, Skeleton, type Column } from "../components/ui";
import { Visits, Vitals } from "./Insights";

/* Performance (UI-3, new): what QC measures about speed, from data it already keeps (GET /sites/{id}/insights):
   speed and stability by page type and device from QC's own browser visits, how those visits went, and how many pages
   each check fetched and how long it took. It is not performance monitoring: there are no real-user numbers unless a
   page's own screen shows field data, no server resource use and no per-page history over time, and the screen says so. */

const RANGES: [string, string][] = [["6", "Last 6 checks"], ["12", "Last 12"], ["30", "Last 30"]];
type CrawlRow = Insights["crawl"]["pages_by_run"][number];

const CRAWL_COLS: Column<CrawlRow>[] = [
  { key: "run", header: "Check", className: "nowrap", sortValue: (r) => r.run_id, cell: (r) => <a href={`#/live?run=${r.run_id}`}>#{r.run_id}</a> },
  { key: "at", header: "Date", sortValue: (r) => r.at, cell: (r) => day(r.at) },
  { key: "pages", header: "Pages", numeric: true, sortValue: (r) => r.pages, cell: (r) => (r.pages == null ? "—" : count(r.pages)) },
  { key: "minutes", header: "Minutes", numeric: true, sortValue: (r) => r.minutes, cell: (r) => (r.minutes == null ? "—" : count(r.minutes)) },
  { key: "rate", header: "Pages a minute", numeric: true, sortValue: (r) => rate(r),
    cell: (r) => { const v = rate(r); return v == null ? <span className="faint">—</span> : v.toFixed(v < 10 ? 1 : 0); } },
];
/** Pages divided by minutes, only when both were recorded and the check took at least a minute. */
function rate(r: CrawlRow): number | null {
  return r.pages != null && r.minutes != null && r.minutes >= 1 ? r.pages / r.minutes : null;
}

export function PerformanceView({ site }: { site: Site; params: URLSearchParams }) {
  const [runs, setRuns] = useState("12");
  const d = useLoad(() => api.insights(site.id, Number(runs)), [site.id, runs]);
  const ref = useViewMotion<HTMLDivElement>([!!d.data]);
  const x = d.data;
  return (
    <div className="view" ref={ref}>
      <PageHeader title="Performance"
        lede={`How fast ${site.primary_host}'s pages loaded in QC's own browser visits, and how long each check took.`}
        actions={<SegmentedControl label="How many checks" value={runs} onChange={setRuns} options={RANGES.map(([value, label]) => ({ value, label }))} />} />
      {d.error ? <ErrorBox text={d.error} onRetry={d.reload} />
        : !x ? <Skeleton lines={8} label="Loading performance…" />
        : x.runs_considered === 0 ? (
          <EmptyState title="No check has finished yet" action={<a className="btn primary" href="#/start">Start a check</a>}>
            Speed figures appear after the first check that visits pages in a real browser.</EmptyState>
        ) : <>
          <p className="panel notice" role="note">
            These figures come from QC's own browser visits to a sample of pages per page type: a real browser, but not real users.
            QC doesn't record server resource use or each page's speed over time, so neither is shown here.
            For one page's own figures, open it from <a href="#/pages">All pages</a>.
          </p>
          <Panel title="Speed and stability by page type" className="mt-4!">
            {x.vitals.evidence_type && <p className="basis mt-0!"><EvidenceBadge type={x.vitals.evidence_type} /> {x.vitals.evidence_source}</p>}
            <Vitals items={x.vitals.items} />
            <p className="basis">Based on {x.vitals.basis}.</p>
          </Panel>
          <div className="grid g-2 mt-4!">
            <Panel title="Browser visits, latest check">
              <Visits v={x.visits} />
            </Panel>
            <Panel title="Pages and time per check">
              <DataTable<CrawlRow> caption="Pages and minutes per check" flat columns={CRAWL_COLS} rows={[...x.crawl.pages_by_run].reverse()}
                rowKey={(r) => r.run_id} empty={{ title: "No finished checks in this range" }} />
              <p className="basis">Based on {x.crawl.basis}. Pages a minute is pages divided by minutes, shown for checks that took a minute or more.</p>
            </Panel>
          </div>
        </>}
    </div>
  );
}
