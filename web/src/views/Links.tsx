import { useEffect, useState } from "react";
import { api, type Anchors, type Site } from "../api";
import { go } from "../main";
import { useViewMotion } from "../motion";
import { ErrorBox, count, useLoad } from "../ui";
import { ImageQcPanel } from "./ImageQc";
import { DataTable, HttpStatus, NoCheckYet, PageHeader, Pager, SegmentedControl, Skeleton, StatusBadge, type Column } from "../components/ui";

type Row = { source_page_url: string; url: string; final_url?: string | null; anchor_text?: string | null; alt_present?: boolean | number;
  alt_text?: string | null; http_status?: number | null };
type Summary = { rows: number; unique_urls: number; broken: number; redirects: number };

/* The filters the API has (qc6/facts.py). A count is shown only where the API returns one (all, broken, redirects);
   "Other sites", "Nofollow" and "No description" have no count endpoint, so they show none rather than a guess. */
const FILTERS: Record<"links" | "images", { value: string; label: string; count?: (s: Summary) => number }[]> = {
  links: [{ value: "", label: "All", count: (s) => s.rows }, { value: "broken", label: "Broken", count: (s) => s.broken },
    { value: "redirect", label: "Redirects", count: (s) => s.redirects }, { value: "external", label: "Other sites" }, { value: "nofollow", label: "Nofollow" }],
  images: [{ value: "", label: "All", count: (s) => s.rows }, { value: "broken", label: "Broken", count: (s) => s.broken },
    { value: "missing_alt", label: "No description (alt)" }, { value: "external", label: "Other sites" }],
};
const PAGE = 100;

function columns(dataset: "links" | "images"): Column<Row>[] {
  return [
    { key: "page", header: "On page", className: "mono wrap-anywhere max-w-[280px]", cell: (r) => <a href={`#/page?url=${encodeURIComponent(r.source_page_url)}`}>{path(r.source_page_url)}</a> },
    { key: "url", header: dataset === "links" ? "Links to" : "Image", className: "mono wrap-anywhere max-w-[340px]",
      cell: (r) => <>{r.url}{r.final_url && r.final_url !== r.url ? <span className="sub">→ {r.final_url}</span> : null}</> },
    { key: "text", header: dataset === "links" ? "Text" : "Description (alt)", className: "wrap-anywhere max-w-[220px]",
      cell: (r) => (dataset === "links" ? r.anchor_text || <span className="faint">no text</span>
        : r.alt_present ? r.alt_text || <span className="faint">empty</span> : <StatusBadge tone="warn" label="Missing" />) },
    { key: "status", header: "Status", cell: (r) => <HttpStatus code={r.http_status} /> },
  ];
}

export function LinksView({ site, params }: { site: Site; params: URLSearchParams }) {
  const runs = useLoad(() => api.runs(site.id), [site.id], "runs");
  const dataset = params.get("d") === "images" ? "images" : "links";
  const anchorsTab = params.get("d") === "anchors";
  const [filter, setFilter] = useState(params.get("f") || "");
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const run = runs.data?.runs.find((r) => r.status === "completed" && (r.kind === "full" || r.kind === "coverage"));
  const data = useLoad(() => (run && !anchorsTab ? api.facts(run.id, dataset, { filter, q: query, offset, limit: PAGE, sort: "page" }) : Promise.resolve(null)),
    [run?.id, dataset, filter, query, offset, anchorsTab]);
  const ref = useViewMotion<HTMLDivElement>([dataset, anchorsTab]);
  useEffect(() => { const t = window.setTimeout(() => { setQuery(q.trim()); setOffset(0); }, 300); return () => window.clearTimeout(t); }, [q]);
  useEffect(() => { setOffset(0); }, [filter, dataset]);
  const title = dataset === "links" ? "Links" : "Images";
  if (runs.error) return <div className="view"><PageHeader title={title} /><ErrorBox text={runs.error} onRetry={runs.reload} /></div>;
  if (!runs.data) return <div className="view"><PageHeader title={title} /><Skeleton lines={6} label={`Loading ${title.toLowerCase()}…`} /></div>;
  if (!run) return <NoCheckYet title={title} text="This appears after the first complete check of this site." />;
  const s = data.data?.summary;
  const tabs = dataset === "links" && (
    <SegmentedControl label="Show" value={anchorsTab ? "anchors" : "links"} onChange={(v) => go("links", { d: v })}
      options={[{ value: "links", label: "Every link" }, { value: "anchors", label: "Anchor text" }]} />);
  return (
    <div className="view" ref={ref}>
      <PageHeader title={title} actions={tabs || undefined}
        lede={<>Every {dataset === "links" ? "link" : "image"} on every page from check #{run.id}, the last complete check
          {s && !anchorsTab ? <> — <b>{count(s.rows)}</b> placements of <b>{count(s.unique_urls)}</b> different addresses, <b>{count(s.broken)}</b> broken.</> : "."}</>} />
      {dataset === "images" && <ImageQcPanel site={site} />}
      {anchorsTab ? <AnchorReport runId={run.id} /> : <>
        <div className="toolbar" data-reveal>
          <SegmentedControl label="Filter" value={filter} onChange={setFilter}
            options={FILTERS[dataset].map((f) => ({ value: f.value, label: f.label, count: f.count && s ? count(f.count(s)) : undefined }))} />
          <label className="sr-only" htmlFor="links-q">Search addresses</label>
          <input id="links-q" className="search" type="search" placeholder="Search page or target address" value={q} onChange={(e) => setQ(e.target.value)} />
          <a className="btn" href={api.factsCsvUrl(run.id, dataset, filter)} download>Download CSV</a>
        </div>
        <DataTable<Row> caption={dataset === "links" ? "Links found in the check" : "Images found in the check"} columns={columns(dataset)}
          rows={data.data?.rows ?? null} rowKey={(r) => `${r.source_page_url} ${r.url} ${data.data?.rows.indexOf(r)}`}
          loading={data.loading} error={data.error} onRetry={data.reload}
          empty={{ title: "Nothing matches", body: filter || query ? "Try another filter or search." : undefined }}
          footer={data.data && data.data.total > PAGE ? <Pager offset={offset} limit={PAGE} count={data.data.rows.length} total={data.data.total} onPage={setOffset} /> : null} />
      </>}
    </div>
  );
}

/* Internal anchor text: generic anchors, links with no text, most used anchors, and pages named the same / differently. */
function AnchorReport({ runId }: { runId: number }) {
  const a = useLoad(() => api.anchors(runId), [runId]);
  if (a.error) return <ErrorBox text={a.error} onRetry={a.reload} />;
  const x: Anchors | null = a.data;
  if (!x) return <Skeleton lines={6} label="Loading anchor text…" />;
  return (
    <div className="grid gap-4" data-reveal>
      <div className="stat-row">
        <div className="stat"><b>{count(x.internal_links)}</b><span className="stat-label">Internal links</span></div>
        <div className="stat"><b className={x.generic_share >= 5 ? "down" : ""}>{x.generic_share}%</b><span className="stat-label">Generic text</span>
          <span className="stat-sub">{count(x.generic_links)} links like "click here"</span></div>
        <div className="stat"><b className={x.empty.links ? "down" : ""}>{count(x.empty.links)}</b><span className="stat-label">No text at all</span>
          <span className="stat-sub">on {count(x.empty.pages)} pages</span></div>
        <div className="stat"><b>{count(x.same_everywhere.length)}</b><span className="stat-label">Always the same text</span>
          <span className="stat-sub">pages with 10+ links</span></div>
      </div>
      <div className="grid g-2">
        <div className="panel">
          <div className="panel-head"><h2>Generic anchor text</h2><span className="faint text-[13px]">says nothing about the target</span></div>
          {x.generic.length === 0 ? <p className="empty">None. Every link says where it goes.</p> : (
            <DataTable caption="Generic anchor text" flat rows={x.generic} rowKey={(g) => g.anchor} columns={[
              { key: "anchor", header: "Text", sortValue: (g) => g.anchor, cell: (g) => `"${g.anchor}"` },
              { key: "links", header: "Links", numeric: true, sortValue: (g) => g.links, cell: (g) => count(g.links) },
              { key: "pages", header: "Pages", numeric: true, sortValue: (g) => g.pages, cell: (g) => count(g.pages) },
              { key: "example", header: "For example", className: "mono max-w-[260px] wrap-anywhere",
                cell: (g) => <><a href={`#/page?url=${encodeURIComponent(g.example_page)}`}>{path(g.example_page)}</a> → {path(g.example_target)}</> }]} />
          )}
        </div>
        <div className="panel">
          <div className="panel-head"><h2>Most used anchor text</h2></div>
          <DataTable caption="Most used anchor text" flat rows={x.top.slice(0, 15)} rowKey={(t) => t.anchor} empty={{ title: "No internal links" }} columns={[
            { key: "anchor", header: "Text", sortValue: (t) => t.anchor, cell: (t) => t.anchor },
            { key: "links", header: "Links", numeric: true, sortValue: (t) => t.links, cell: (t) => count(t.links) },
            { key: "targets", header: "Pages linked", numeric: true, sortValue: (t) => t.targets, cell: (t) => count(t.targets) }]} />
        </div>
      </div>
      {(x.same_everywhere.length > 0 || x.scattered.length > 0) && (
        <div className="grid g-2">
          <div className="panel">
            <div className="panel-head"><h2>Same text every time</h2><span className="faint text-[13px]">95%+ of links: fine for menus, odd for content</span></div>
            {x.same_everywhere.length === 0 ? <p className="empty">None.</p> : <ul className="plain">{x.same_everywhere.slice(0, 12).map((r) =>
              <li key={r.url}><span className="mono">{path(r.url)}</span> <span className="faint">"{r.anchor}", {r.share}% of {count(r.links)} links</span></li>)}</ul>}
          </div>
          <div className="panel">
            <div className="panel-head"><h2>Different text almost every time</h2><span className="faint text-[13px]">no clear name for the page</span></div>
            {x.scattered.length === 0 ? <p className="empty">None.</p> : <ul className="plain">{x.scattered.slice(0, 12).map((r) =>
              <li key={r.url}><span className="mono">{path(r.url)}</span> <span className="faint">{r.variants} different texts across {count(r.links)} links</span></li>)}</ul>}
          </div>
        </div>
      )}
      <p className="basis">{x.basis}</p>
    </div>
  );
}

function path(u: string) { try { const x = new URL(u); return x.pathname + x.search; } catch { return u; } }
