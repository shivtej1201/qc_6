import { useEffect, useState } from "react";
import { CrawlDiagram } from "./CrawlDiagram";
import { api, type Compare, type CompareMeasure, type ComparePages, type InvPage, type SegmentRule, type Site, type TreeNode } from "../api";
import { go } from "../main";
import { useViewMotion } from "../motion";
import { DownloadMenu, ErrorBox, Icon, Sev, count, day, useLoad, useToast } from "../ui";
import { SpotCheckButton } from "./SpotCheck";
import { DataTable, EmptyState, FilterBar, PageHeader, Pager, SegmentedControl, Skeleton, type Column, type FilterDef, type SortState } from "../components/ui";

/* All pages of a check, filterable, with what changed since the check before; and two checks side by side. */

const FILTERS: { key: string; label: string; options: [string, string][] }[] = [
  { key: "change", label: "Since the last check", options: [["", "Any"], ["new", "New pages"], ["gone", "Pages gone"], ["status", "Status changed"]] },
  { key: "status", label: "Answer", options: [["", "Any"], ["2xx", "Fine (2xx)"], ["3xx", "Redirect (3xx)"], ["4xx", "Not found / refused (4xx)"], ["5xx", "Server error (5xx)"], ["none", "No answer"]] },
  { key: "indexability", label: "Indexability", options: [["", "Any"], ["indexable", "Indexable"], ["non_indexable", "Non-indexable"], ["unknown", "Unknown"], ["not_recorded", "Not recorded (older checks)"]] },
  { key: "crawlability", label: "Crawlability", options: [["", "Any"], ["crawled", "Crawled"], ["robots_blocked", "Blocked by robots.txt"], ["fetch_failed", "Fetch failed"], ["pending", "Not fetched yet"], ["not_recorded", "Not recorded (older checks)"]] },
  { key: "crawl_depth_max", label: "Crawl depth", options: [["", "Any"], ["0", "0 (seeds only)"], ["1", "Up to 1"], ["2", "Up to 2"], ["3", "Up to 3"], ["5", "Up to 5"], ["10", "Up to 10"]] },
  { key: "source", label: "Found via", options: [["", "Any"], ["homepage", "Home page"], ["sitemap", "Sitemap"], ["link", "Internal link"], ["supplied", "Supplied URL"]] },
  { key: "canonical", label: "Canonical", options: [["", "Any"], ["self", "Points to itself"], ["other", "Points elsewhere"], ["missing", "Missing"]] },
  { key: "fixes", label: "Open fixes", options: [["", "Any"], ["yes", "Has open fixes"], ["no", "None"]] },
];
const CHANGE: Record<string, string> = { new: "New", gone: "Gone", status: "Status changed" };
const PAGE_SORTS: [string, string][] = [["url", "Page"], ["status", "Answer"], ["type", "Page type"], ["indexability", "Indexability"],
  ["crawlability", "Crawlability"], ["crawl_depth", "Crawl depth"], ["source", "Found via"], ["depth", "Clicks from home"],
  ["authority", "Link strength"], ["fixes", "Open fixes"], ["co2", "CO₂ per view"], ["ref_domains", "Linking domains"]];
const SOURCE: Record<string, string> = { homepage: "Home page", sitemap: "Sitemap", link: "Internal link", supplied: "Supplied URL" };
/* Crawlability is separate from indexability: robots.txt stops crawling, not indexing. */
const CRAWL: Record<string, [string, string]> = { crawled: ["Crawled", "good"], robots_blocked: ["Blocked by robots.txt", "warn"],
  fetch_failed: ["Fetch failed", "bad"], pending: ["Not fetched yet", ""] };
function Crawlability({ p }: { p: InvPage }) {
  if (p.change === "gone" || !p.crawlability) return <span className="faint">—</span>;
  const [label, cls] = CRAWL[p.crawlability] || [p.crawlability, ""];
  return <span><span className={`pill ${cls}`}>{label}</span>
    {p.redirect_hops ? <span className="sub">{p.redirect_hops} redirect{p.redirect_hops > 1 ? "s" : ""}</span> : null}</span>;
}
/* The one indexability result (qc6/indexability.py): same labels as the report and the URL inspector. */
const REASON: Record<string, string> = {
  INDEXABLE: "Indexable", NOINDEX_META: "noindex in meta robots", NOINDEX_HEADER: "noindex in X-Robots-Tag", ROBOTS_BLOCKED: "Blocked by robots.txt",
  NON_200_STATUS: "Status other than 200", REDIRECT: "Redirects", CANONICALIZED: "Canonical points elsewhere",
  CANONICAL_INVALID: "Canonical invalid (ignored)", CRAWL_FAILED: "Could not be fetched", UNKNOWN: "Not inspected" };
function Indexability({ p }: { p: InvPage }) {
  if (p.change === "gone") return <>—</>;
  if (!p.indexability) {   // checks made before the unified result was stored
    return p.noindex ? <span className="pill warn">Not indexed</span> : p.canonical === "other" ? <span className="pill warn">Canonical elsewhere</span>
      : <span className="faint">Not recorded</span>;
  }
  const label = REASON[p.indexability_reason || ""] || p.indexability_reason || "";
  const cls = p.indexability === "indexable" ? "good" : p.indexability === "non_indexable" ? "warn" : "";
  const word = p.indexability === "indexable" ? "Indexable" : p.indexability === "non_indexable" ? "Non-indexable" : "Unknown";
  return <span title={label}><span className={`pill ${cls}`}>{word}</span>
    {p.indexability_reason && p.indexability_reason !== "INDEXABLE" && <span className="sub">{label}</span>}</span>;
}

type PagesTab = "pages" | "structure" | "segments" | "compare";
const TABS: { value: PagesTab; label: string }[] = [
  { value: "pages", label: "Pages" }, { value: "structure", label: "Structure" }, { value: "segments", label: "Segments" }, { value: "compare", label: "Compare checks" }];

export function PagesView({ site, params }: { site: Site; params: URLSearchParams }) {
  const pick = (t: string | null): PagesTab => (t === "compare" || t === "segments" || t === "structure" ? t : "pages");
  const [tab, setTab] = useState<PagesTab>(pick(params.get("tab")));
  useEffect(() => { setTab(pick(params.get("tab"))); }, [params.toString()]);
  const ref = useViewMotion<HTMLDivElement>([tab]);
  return (
    <div className="view wide" ref={ref}>
      <PageHeader title="All pages" lede="Every page QC checked, what changed since the check before, and any two checks side by side."
        actions={<><SpotCheckButton site={site} /><SegmentedControl label="Show" value={tab} options={TABS} onChange={setTab} /></>} />
      {tab === "pages" ? <Explorer key={params.toString()} site={site} segment={params.get("segment") || ""} topic={params.get("topic") || ""}
          find={params.get("q") || ""} />
        : tab === "structure" ? <StructureView site={site} />
        : tab === "segments" ? <Segments site={site} /> : <CompareChecks site={site} />}
    </div>
  );
}

const pageCell = (p: InvPage) => <><span className="mono">{path(p.url)}</span>{p.title && <span className="sub">{p.title}</span>}</>;
const SORTABLE = () => 0;    // server sorts: the value is never read, it only marks the column sortable

function pageColumns(hasBl: boolean): Column<InvPage>[] {
  const cols: Column<InvPage>[] = [
    { key: "url", header: "Page", className: "title", bare: true, sortValue: SORTABLE, cell: pageCell },
    { key: "status", header: "Answer", numeric: true, sortValue: SORTABLE, cell: (p) => p.http_status ?? (p.change === "gone" ? "—" : "no answer") },
    { key: "type", header: "Page type", sortValue: SORTABLE, cell: (p) => <>{p.template_name ? <span className="chip">{p.template_name}</span> : <span className="faint">—</span>}
      {p.segment && <span className="chip seg-chip">{p.segment}</span>}
      {p.topic && <span className="chip seg-chip" title="Topic of the page's text">{p.topic}</span>}</> },
    { key: "indexability", header: "Indexability", sortValue: SORTABLE, cell: (p) => <Indexability p={p} /> },
    { key: "crawlability", header: "Crawlability", sortValue: SORTABLE, cell: (p) => <Crawlability p={p} /> },
    { key: "crawl_depth", header: "Crawl depth", numeric: true, sortValue: SORTABLE, cell: (p) => p.crawl_depth ?? "—" },
    { key: "source", header: "Found via", className: "nowrap", sortValue: SORTABLE, cell: (p) => p.discovery_source
      ? <span title={p.discovered_from ? `Found on ${p.discovered_from}` : undefined}>{SOURCE[p.discovery_source] || p.discovery_source}</span> : <span className="faint">—</span> },
    { key: "depth", header: "Clicks from home", numeric: true, sortValue: SORTABLE, cell: (p) => p.depth ?? "—" },
    { key: "authority", header: "Link strength", numeric: true, sortValue: SORTABLE, cell: (p) => (p.authority != null ? p.authority.toFixed(1) : "—") },
    { key: "fixes", header: "Open fixes", numeric: true, sortValue: SORTABLE, cell: (p) => p.open_fixes ?? "—" },
    { key: "co2", header: "CO₂ per view", numeric: true, sortValue: SORTABLE, cell: (p) => (p.co2_g != null
      ? <span title={`Rating ${p.co2_rating} (Sustainable Web Design model)`}>{p.co2_g.toFixed(2)} g
        <span className={`chip co2-${(p.co2_rating || "").replace("+", "p")}`}>{p.co2_rating}</span></span> : "—") },
  ];
  if (hasBl) cols.push({ key: "ref_domains", header: "Linking domains", numeric: true, sortValue: SORTABLE,
    cell: (p) => <span title={p.backlinks ? `${count(p.backlinks.backlinks)} backlinks · ${p.backlinks.provider}` : ""}>{p.ref_domains != null ? count(p.ref_domains) : "—"}</span> });
  cols.push({ key: "change", header: "Change", cell: (p) => (p.change
    ? <span className={`pill ${p.change === "gone" ? "bad" : "new"}`}>{CHANGE[p.change]}{p.change === "status" ? ` ${p.previous_status ?? "?"} → ${p.http_status ?? "?"}` : ""}</span> : null) });
  return cols;
}

const INLINE = ["status", "indexability"];
const LIMIT = 100;

function Explorer({ site, segment, topic, find }: { site: Site; segment: string; topic: string; find: string }) {
  const [f, setF] = useState<Record<string, string>>(() => Object.fromEntries(Object.entries({ segment, topic, q: find }).filter(([, v]) => v)));
  const segRules: SegmentRule[] = (site.settings?.segments as SegmentRule[]) || [];
  const [q, setQ] = useState(find);
  const [offset, setOffset] = useState(0);
  const [sort, setSort] = useState<SortState>({ key: "url", desc: false });
  const tpl = useLoad(() => api.templates(site.id), [site.id]);
  useEffect(() => { const t = window.setTimeout(() => { setF((x) => ({ ...x, q: q.trim() })); setOffset(0); }, 300); return () => window.clearTimeout(t); }, [q]);
  const params: Record<string, string> = Object.fromEntries(Object.entries({ ...f, sort: sort.key, desc: String(sort.desc), offset: String(offset), limit: String(LIMIT) })
    .filter(([, v]) => v !== "" && v != null));
  const d = useLoad(() => api.inventory(site.id, params), [site.id, JSON.stringify(params)]);
  const set = (k: string, v: string) => { setF((x) => ({ ...x, [k]: v })); setOffset(0); };
  const x = d.data;
  const open = (p: InvPage) => go("page", { url: p.url });
  // The filters are the same as before; only where they sit changed: the most used ones inline, the rest under "More filters".
  const byKey = Object.fromEntries(FILTERS.map((fl) => [fl.key, fl]));
  const pageType: FilterDef = { key: "template", label: "Page type", options: [["", "Any"], ...(tpl.data?.templates || []).map((t) => [String(t.id), t.name] as [string, string])] };
  const more: FilterDef[] = [
    ...FILTERS.filter((fl) => !INLINE.includes(fl.key)),
    ...(segRules.length > 0 ? [{ key: "segment", label: "Segment", options: [["", "Any"], ...segRules.map((r) => [r.name, r.name] as [string, string]), ["none", "In no segment"]] } as FilterDef] : []),
    { key: "run", label: "Check", options: [["", "Latest"], ...(x?.checks || []).map((c) => [String(c.id),
      `#${c.id} · ${day(c.finished_at)}${c.imported ? " · from V5" : ""}${c.spot ? ` · spot check: ${c.spot}` : ""}`] as [string, string])] },
  ];
  const chips = f.topic ? [{ key: "topic", text: `Topic: ${f.topic}`, onRemove: () => set("topic", "") }] : [];
  const hasBl = !!x?.pages.some((p) => p.ref_domains != null) || sort.key === "ref_domains";
  const csvParams = Object.fromEntries(Object.entries({ ...f, run: x ? String(x.run_id) : "" }).filter(([, v]) => v));
  const filtered = Object.entries(f).some(([, v]) => v);
  const clear = () => { setF({}); setQ(""); setOffset(0); };
  return (
    <>
      {x && x.previous_run_id && (
        <div className="row mb-3.5!" data-reveal>
          {(["new", "gone", "status"] as const).map((k) => {
            const n = k === "status" ? x.changes.status_changed : x.changes[k];
            return n != null && <button key={k} type="button" className={`btn ${f.change === k ? "primary" : ""}`} aria-pressed={f.change === k}
              onClick={() => set("change", f.change === k ? "" : k)}>
              <b className="num">{count(n)}</b> {k === "new" ? "new pages" : k === "gone" ? "pages gone" : "changed status"}</button>;
          })}
          <span className="faint text-[13px]!">since check #{x.previous_run_id}</span>
        </div>
      )}
      <FilterBar id="page-filters" label="Filter pages" values={f} onChange={set} onClear={clear} chips={chips}
        search={{ label: "Find", placeholder: "Address or title", value: q, onChange: setQ }}
        inline={[byKey.status, byKey.indexability, pageType]} more={more} />
      <div className="row justify-between! mt-1! mx-0! mb-2.5!">
        <span className="dim" aria-live="polite">{!x ? "Loading…" : f.change === "gone" ? `${count(x.total)} page${x.total === 1 ? "" : "s"} in check #${x.previous_run_id} but not in check #${x.run_id}`
          : `${count(x.total)} page${x.total === 1 ? "" : "s"} in check #${x.run_id}`}</span>
        <span className="row"><a className="btn quiet" href={api.inventoryCsv(site.id, csvParams)} download>This list as CSV</a>
          {x && <a className="btn quiet" href={api.sitemapUrl(site.id, x.run_id)} download title="Pages that answered 200, are indexable and canonical to themselves">XML sitemap</a>}
          {x && <DownloadMenu siteId={site.id} run={x.run_id} />}</span>
      </div>
      <div className="rt-sort"><label htmlFor="pages-sort">Sort by</label>
        <select id="pages-sort" className="input" value={`${sort.key}:${sort.desc ? "d" : "a"}`}
          onChange={(e) => { const [k, dir] = e.target.value.split(":"); setSort({ key: k, desc: dir === "d" }); setOffset(0); }}>
          {PAGE_SORTS.filter(([k]) => k !== "ref_domains" || hasBl).flatMap(([k, label]) => [
            <option key={`${k}:a`} value={`${k}:a`}>{label} ↑</option>, <option key={`${k}:d`} value={`${k}:d`}>{label} ↓</option>])}
        </select></div>
      <DataTable caption="Pages" wrapClassName="rt" columns={pageColumns(hasBl)} rows={x?.pages ?? null} rowKey={(p) => p.url}
        loading={d.loading} error={d.error} onRetry={d.reload}
        sort={sort} onSort={(s) => { setSort(s); setOffset(0); }} onRowClick={open}
        rowProps={(p) => ({ tabIndex: 0, onKeyDown: (e) => { if (e.key === "Enter") open(p); } })}
        empty={{ title: filtered ? "No pages match these filters" : "No pages in this check",
          body: filtered ? "Change or clear the filters to see more." : undefined,
          action: filtered ? <button type="button" className="btn" onClick={clear}>Clear all filters</button> : undefined }}
        footer={x && x.total > LIMIT ? <Pager offset={offset} limit={LIMIT} count={x.pages.length} total={x.total} onPage={setOffset} /> : null} />
    </>
  );
}

const MATCH: Record<SegmentRule["match"], string> = { starts: "Path starts with", contains: "Address contains", regex: "Matches regex" };

/* Your own named groups of pages ("Blog" = /blog/...). Every check stores each page's segment; the Pages list filters by
   it and this table sums each segment up. The first matching rule wins. */
type SegRow = { segment: string | null; pages: number; ok: number; redirects: number; errors: number; noindex: number; pages_with_problems: number };
const segNum = (header: string, k: keyof SegRow): Column<SegRow> => ({ key: k, header, numeric: true, sortValue: (r) => r[k] as number, cell: (r) => count(r[k] as number) });
const SEG_COLS: Column<SegRow>[] = [
  { key: "segment", header: "Segment", sortValue: (r) => r.segment ?? "", cell: (r) => r.segment ?? <span className="faint">In no segment</span> },
  segNum("Pages", "pages"), segNum("Fine", "ok"), segNum("Redirects", "redirects"), segNum("Errors", "errors"),
  segNum("Not indexed", "noindex"), segNum("Pages with problems", "pages_with_problems")];

function Segments({ site }: { site: Site }) {
  const toast = useToast();
  const saved: SegmentRule[] = (site.settings?.segments as SegmentRule[]) || [];
  const [rules, setRules] = useState<SegmentRule[]>(saved);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<{ title: string; detail: string } | null>(null);
  const sum = useLoad(() => api.segments(site.id), [site.id]);
  const changed = JSON.stringify(rules) !== JSON.stringify(saved);
  const set = (i: number, patch: Partial<SegmentRule>) => setRules(rules.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const save = async () => {
    setBusy(true); setErr(null);
    try {
      const out = await api.patchSite(site.id, { segments: rules });
      site.settings = out.settings;
      toast(rules.length ? "Saved. The next check puts every page in its segment." : "Saved. No segments.");
      sum.reload();
    } catch (e: any) { setErr({ title: e.title || "Not saved", detail: e.detail || e.message }); } finally { setBusy(false); }
  };
  const d = sum.data;
  return (<>
    <form className="panel mail-form" data-reveal onSubmit={(e) => { e.preventDefault(); save(); }} aria-label="Segments">
      <p className="faint mt-0!">Group pages your way, for example Blog, Products, Help. The first rule a page matches wins.</p>
      {rules.length === 0 && <p className="faint">No segments yet.</p>}
      {rules.map((r, i) => (
        <fieldset key={i} className="cs-rule">
          <legend>Segment {i + 1}</legend>
          <div className="mail-grid">
            <label>Name<input value={r.name} maxLength={40} required placeholder="e.g. Blog" onChange={(e) => set(i, { name: e.target.value })} /></label>
            <label>Rule
              <select aria-label="Rule" value={r.match} onChange={(e) => set(i, { match: e.target.value as SegmentRule["match"] })}>
                {(Object.keys(MATCH) as SegmentRule["match"][]).map((m) => <option key={m} value={m}>{MATCH[m]}</option>)}</select></label>
            <label>Value<input className="mono" value={r.value} maxLength={300} required placeholder={r.match === "regex" ? "/product/\\d+$" : "/blog/"}
              onChange={(e) => set(i, { value: e.target.value })} /></label>
          </div>
          <button type="button" className="btn small quiet" onClick={() => setRules(rules.filter((_, j) => j !== i))} aria-label={`Remove segment ${r.name || i + 1}`}>Remove</button>
        </fieldset>
      ))}
      {err && <div className="error-box" role="alert"><b>{err.title}</b><p>{err.detail}</p></div>}
      <div className="row">
        <button type="button" className="btn" disabled={rules.length >= 30} onClick={() => setRules([...rules, { name: "", match: "starts", value: "" }])}>
          <Icon name="layers" />Add a segment</button>
        <button className="btn primary" disabled={busy || !changed}>{busy ? "Saving…" : "Save"}</button>
      </div>
    </form>
    <section className="panel mt-4.5!" aria-label="Pages per segment" data-reveal>
      <div className="panel-head"><h2>Pages per segment{d?.run_id ? ` · check ${d.run_id}` : ""}</h2></div>
      {!d ? <Skeleton lines={3} label="Loading segment totals…" /> : !d.run_id ? <p className="faint">Segments appear here after the next check.</p> :
        <DataTable caption="Segment totals" flat columns={SEG_COLS} rows={d.segments} rowKey={(r) => r.segment ?? ""}
          onRowClick={(r) => go("pages", { segment: r.segment ?? "none" })}
          rowProps={(r) => ({ tabIndex: 0, onKeyDown: (e) => { if (e.key === "Enter") go("pages", { segment: r.segment ?? "none" }); } })} />}
    </section>
  </>);
}

function CompareChecks({ site }: { site: Site }) {
  const checks = useLoad(() => api.inventory(site.id, { limit: "1" }).then((d) => d.checks), [site.id]);
  const [a, setA] = useState<number | null>(null);
  const [b, setB] = useState<number | null>(null);
  useEffect(() => {
    const c = checks.data || [];
    if (c.length >= 2 && a == null) { setB(c[0].id); setA(c[1].id); }
  }, [checks.data]);
  const cmp = useLoad<Compare | null>(() => (a && b && a !== b ? api.compare(site.id, a, b) : Promise.resolve(null)), [site.id, a, b]);
  if (checks.error) return <ErrorBox text={checks.error} onRetry={checks.reload} />;
  const c = checks.data || [];
  if (checks.data && c.length < 2)
    return <EmptyState title="Compare needs two finished checks" action={<a className="btn" href="#/start">Start a check</a>}>
      Run another check of {site.primary_host} and come back. Every check is listed under History.</EmptyState>;
  const pick = (v: number | null, setter: (n: number) => void, id: string, label: string) => (
    <label htmlFor={id}><span>{label}</span>
      <select id={id} className="input" value={v ?? ""} onChange={(e) => setter(Number(e.target.value))}>
        {c.map((x) => <option key={x.id} value={x.id}>#{x.id} · {day(x.finished_at)} · {count(x.pages)} pages</option>)}</select></label>
  );
  const d = cmp.data;
  return (
    <>
      <div className="filters" data-reveal>{pick(a, setA, "cmp-a", "Before")}{pick(b, setB, "cmp-b", "After")}</div>
      {a === b && <p className="dim">Pick two different checks.</p>}
      {cmp.error && <ErrorBox text={cmp.error} />}
      {d && (
        <>
          <div className="grid g-3 mt-1.5!">
            <div className="panel" data-reveal><p className="section-label">Pages</p>
              <div className="hero num">{count(d.pages.after)}<span> now, {count(d.pages.before)} before</span></div>
              <div className="facts">
                <div className="fact"><b className="num">{count(d.pages.added)}</b><span>new</span></div>
                <div className="fact"><b className="num">{count(d.pages.removed)}</b><span>gone</span></div>
                <div className="fact"><b className="num">{count(d.pages.status_changed)}</b><span>changed status</span></div>
              </div></div>
            <div className="panel" data-reveal><p className="section-label">Fixes in between</p>
              <div className="facts">
                <div className="fact"><b className="num">{d.fixes.new.count}</b><span>new problems</span></div>
                <div className="fact"><b className="num">{d.fixes.confirmed.count}</b><span>confirmed fixed</span></div>
                <div className="fact"><b className="num">{d.fixes.back.count}</b><span>back again</span></div>
              </div></div>
            <div className="panel" data-reveal><p className="section-label">Health</p>
              {d.score ? <><div className="hero num">{d.score.change > 0 ? "+" : ""}{d.score.change}<span> ({Math.round(d.score.before)} → {Math.round(d.score.after)})</span></div>
                <div className="dim-change">{Object.entries(d.score.dimensions).filter(([, v]) => v !== 0).map(([k, v]) =>
                  <span key={k} className="chip">{k} <b className={v > 0 ? "up" : "down"}>{v > 0 ? "+" : ""}{v}</b></span>)}</div></>
                : <p className="dim">No health score for one of these checks.</p>}</div>
          </div>
          <SideBySide d={d} />
          <ChangedPages site={site} d={d} />
          <div className="grid g-2 mt-4!">
            {(["new", "confirmed", "back"] as const).map((k) => d.fixes[k].count > 0 && (
              <div className="panel" data-reveal key={k}>
                <h2 className="mb-2.5!">{k === "new" ? "New problems" : k === "confirmed" ? "Confirmed fixed" : "Came back"}</h2>
                <ul className="found">{d.fixes[k].items.map((it) => <li key={it.id}><Sev s={it.severity} /><a href={`#/fixes?fix=${it.id}`} className="text-inherit!">{it.title}</a></li>)}</ul>
              </div>
            ))}
            <div className="panel" data-reveal>
              <h2 className="mb-2.5!">Page types</h2>
              <DataTable caption="Page types before and after" flat rows={d.page_types} rowKey={(t) => t.name} columns={[
                { key: "name", header: "Page type", className: "title nowrap", sortValue: (t) => t.name, cell: (t) => t.name },
                { key: "before", header: "Before", numeric: true, sortValue: (t) => t.before, cell: (t) => count(t.before) },
                { key: "after", header: "After", numeric: true, sortValue: (t) => t.after, cell: (t) => count(t.after) }]} />
            </div>
          </div>
          <RuleChanges d={d} />
        </>
      )}
    </>
  );
}

function signed(n: number | null, digits = 0) {
  if (n === null) return "—";
  const v = digits ? n.toFixed(digits) : count(n);
  return n > 0 ? `+${v}` : v;
}

function measureCols(d: Compare): Column<CompareMeasure>[] {
  return [
    { key: "label", header: "Measure", className: "title nowrap", cell: (m) => m.label },
    { key: "a", header: `#${d.a.id} · ${day(d.a.finished_at)}`, numeric: true, cell: (m) => count(m.before) },
    { key: "b", header: `#${d.b.id} · ${day(d.b.finished_at)}`, numeric: true, cell: (m) => count(m.after) },
    { key: "change", header: "Change", numeric: true, cell: (m) => {
      const median = m.key === "words" || m.key.endsWith("_ms") || m.key.endsWith("_kb");
      return <><b className={m.good === true ? "up" : m.good === false ? "down" : "muted"}>
        {m.change === 0 ? "same" : signed(m.change, median && m.change !== null && Math.abs(m.change) < 10 ? 1 : 0)}</b>
        {m.good !== null && <span className="sr-only">{m.good ? " (better)" : " (worse)"}</span>}</>;
    } },
  ];
}

function SideBySide({ d }: { d: Compare }) {
  return (
    <div className="panel mt-4!" data-reveal>
      <h2 id="cmp-side" className="mb-1!">Side by side</h2>
      <p className="dim mt-0!">Green went the right way, red the wrong way. “—” means that check didn't measure it (older checks didn't record speed or page weight).</p>
      <DataTable caption="Side by side" flat wrapClassName="cmp-side" columns={measureCols(d)} rows={d.measures} rowKey={(m) => m.key} />
    </div>
  );
}

const ISSUE_KINDS = new Set(["new_issues", "fixed_issues"]);

function ChangedPages({ site, d }: { site: Site; d: Compare }) {
  const first = d.changes.find((c) => c.pages > 0)?.kind ?? "added";
  const [kind, setKind] = useState(first);
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  useEffect(() => { setKind(first); setOffset(0); }, [d.a.id, d.b.id]);
  useEffect(() => { const t = setTimeout(() => { setQuery(q.trim()); setOffset(0); }, 300); return () => clearTimeout(t); }, [q]);
  const list = useLoad<ComparePages>(() => api.comparePages(site.id, d.a.id, d.b.id, kind, query, offset), [site.id, d.a.id, d.b.id, kind, query, offset]);
  const x = list.data;
  const issues = ISSUE_KINDS.has(kind);
  return (
    <div className="panel mt-4!" data-reveal>
      <h2 className="mb-1!">What changed on pages</h2>
      <p className="dim mt-0!">Pages in both checks, by what changed. Pick one to see the pages with the value before and after.</p>
      <div className="cmp-kinds" role="group" aria-label="Change">
        {d.changes.map((c) => (
          <button key={c.kind} className="cmp-kind" aria-pressed={kind === c.kind} disabled={c.pages === 0}
            onClick={() => { setKind(c.kind); setOffset(0); }}>
            <b className="num">{count(c.pages)}</b><span>{c.label}</span>
          </button>
        ))}
      </div>
      <div className="filters mt-3.5!">
        <label htmlFor="cmp-q" className="grow"><span>Find a page</span>
          <input id="cmp-q" className="input" value={q} onChange={(e) => setQ(e.target.value)} placeholder="part of the address" /></label>
        <span className="row self-end!">
          <a className="btn quiet" href={api.compareCsv(site.id, d.a.id, d.b.id, kind, query)} download>These pages as CSV</a></span>
      </div>
      <DataTable caption={`Pages: ${x?.label ?? ""}`} flat wrapClassName="cmp-pages" className="mt-2.5!" rows={x?.pages ?? null} rowKey={(p) => p.url}
        loading={list.loading} error={list.error} onRetry={list.reload} empty={{ title: "No pages" }}
        onRowClick={(p) => go("page", { url: p.url })}
        rowProps={(p) => ({ tabIndex: 0, onKeyDown: (e) => { if (e.key === "Enter") go("page", { url: p.url }); } })}
        columns={[
          { key: "url", header: "Page", className: "title", bare: true, cell: (p) => <span className="mono">{path(p.url)}</span> },
          { key: "before", header: issues ? "Issues before" : "Before", className: "cmp-val", cell: (p) => p.before ?? <span className="faint">—</span> },
          { key: "after", header: issues ? "Issues after" : "After", className: "cmp-val", cell: (p) => p.after ?? <span className="faint">—</span> },
          ...(issues ? [{ key: "detail", header: kind === "new_issues" ? "New" : "Fixed", className: "cmp-val", cell: (p: ComparePages["pages"][number]) => p.detail }] : []),
        ]}
        footer={x && x.total > 100 ? <Pager offset={offset} limit={100} count={x.pages.length} total={x.total} onPage={setOffset} /> : null} />
    </div>
  );
}

function RuleChanges({ d }: { d: Compare }) {
  const [all, setAll] = useState(false);
  if (d.rules.length === 0) return null;
  const rows = all ? d.rules : d.rules.slice(0, 15);
  return (
    <div className="panel mt-4!" data-reveal>
      <h2 id="cmp-rules" className="mb-1!">Issues by type</h2>
      <p className="dim mt-0!">Pages with each issue in each check, biggest change first.</p>
      <DataTable caption="Issues by type" flat rows={rows} rowKey={(r) => r.rule} columns={[
        { key: "rule", header: "Issue", className: "title", cell: (r) => <><Sev s={r.severity} /> {r.label}</> },
        { key: "a", header: `#${d.a.id}`, numeric: true, cell: (r) => count(r.before) },
        { key: "b", header: `#${d.b.id}`, numeric: true, cell: (r) => count(r.after) },
        { key: "change", header: "Change", numeric: true, cell: (r) => <b className={r.change < 0 ? "up" : r.change > 0 ? "down" : "muted"}>{r.change === 0 ? "same" : signed(r.change)}</b> }]} />
      {d.rules.length > 15 && <button className="btn quiet mt-2.5!" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${d.rules.length}`}</button>}
    </div>
  );
}

function path(u: string) {
  try { const x = new URL(u); return x.pathname + x.search; } catch { return u; }
}


/* The site's shape: folders (three levels, with how their pages answered), pages per click depth, the topics found in
   the text; and opening a saved crawl file. */
function StructureView({ site }: { site: Site }) {
  const toast = useToast();
  const d = useLoad(() => api.structure(site.id), [site.id]);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<{ title: string; detail: string } | null>(null);
  const open = async () => {
    if (!file) return;
    setBusy(true); setErr(null);
    try {
      const r = await api.openCrawlFile(file);
      toast(`Opened as check ${r.run_id} of ${r.site}: ${count(r.pages)} pages${r.new_problems ? `, ${count(r.new_problems)} problems QC didn't track yet` : ""}.`);
      setFile(null);
    } catch (e: any) { setErr({ title: e.title || "Not opened", detail: e.detail || e.message }); } finally { setBusy(false); }
  };
  if (d.error) return <ErrorBox text={d.error} onRetry={d.reload} />;
  const x = d.data;
  const maxDepth = Math.max(1, ...(x?.depth || []).map((r) => r.pages));
  return (<>
    {!x ? <p className="faint">Loading…</p> : !x.tree ? <p className="faint panel">The site's structure appears here after the first check.</p> : <>
      <section className="panel" aria-labelledby="st-folders" data-reveal>
        <div className="panel-head"><h2 id="st-folders">Folders · check {x.run_id}</h2>
          <span className="st-legend" aria-hidden="true"><i className="ok" />Fine <i className="redirect" />Redirect <i className="error" />Error</span></div>
        <ul className="st-tree" role="list"><TreeRow node={x.tree} total={x.tree.pages} base={site.base_url.replace(/\/$/, "")} open /></ul>
      </section>
      <CrawlDiagram site={site} />
      <div className="st-grid">
        <section className="panel" aria-labelledby="st-depth" data-reveal>
          <div className="panel-head"><h2 id="st-depth">Clicks from the home page</h2></div>
          <ul className="st-bars" role="list">
            {x.depth.map((r) => (
              <li key={String(r.depth)}>
                <span className="lbl">{r.depth == null ? "Not linked" : r.depth}</span>
                <span className="bar" aria-hidden="true"><i style={{ width: `${(100 * r.pages) / maxDepth}%` }} /></span>
                <span className="num">{count(r.pages)}</span>
              </li>))}
          </ul>
          <p className="faint">Pages more than 3 clicks deep are harder for visitors and search engines to find.</p>
        </section>
        <section className="panel" aria-labelledby="st-topics" data-reveal>
          <div className="panel-head"><h2 id="st-topics">Topics in the text</h2></div>
          {x.topics.length === 0 ? <p className="faint">Not enough text to group pages by topic.</p> :
            <ul className="st-topics" role="list">{x.topics.map((t) => (
              <li key={t.topic}><button type="button" className="linkish" onClick={() => go("pages", { topic: t.topic })}>{t.topic}</button>
                <span className="num">{count(t.pages)} page{t.pages === 1 ? "" : "s"}</span></li>))}</ul>}
          {x.topics.length > 0 && <p className="faint">{x.semantic_method === "embeddings"
            ? "Grouped by meaning, using the embedding service set on the QC machine."
            : x.semantic_method?.startsWith("words (")
              ? `Grouped by the words each page's main text uses most. The embedding service didn't answer, so words were used.`
              : "Grouped by the words each page's main text uses most."}
            {" "}{x.semantic_similar ? `${count(x.semantic_similar)} pages are very alike in meaning` : "Pages very alike in meaning"}
            {x.low_relevance ? ` and ${count(x.low_relevance)} are far from the site's main subject;` : ", and pages far from the site's main subject, are"}
            {" "}listed under <button type="button" className="linkish" onClick={() => go("fixes", {})}>Problems</button>.</p>}
        </section>
      </div>
    </>}
    <section className="panel mt-4.5!" aria-labelledby="st-file" data-reveal>
      <div className="panel-head"><h2 id="st-file">Open a saved crawl</h2></div>
      <p className="faint mt-0!">A .qccrawl file (Download report › Crawl file) becomes a check of its site with its own results;
        the health score doesn't change.</p>
      <div className="row">
        <label className="st-file">Crawl file<input className="input" type="file" accept=".qccrawl,.zip" onChange={(e) => setFile(e.target.files?.[0] || null)} /></label>
        <button type="button" className="btn primary" disabled={!file || busy} onClick={open}>{busy ? "Opening…" : "Open"}</button>
      </div>
      {err && <div className="error-box" role="alert"><b>{err.title}</b><p>{err.detail}</p></div>}
    </section>
  </>);
}

function TreeRow({ node, total, base, open = false }: { node: TreeNode; total: number; base: string; open?: boolean }) {
  const pct = (n: number) => `${node.pages ? (100 * n) / node.pages : 0}%`;
  const line = (
    <span className="st-row">
      <span className="st-name mono">{node.path || node.name}</span>
      <span className="st-mix" aria-hidden="true"><i className="ok" style={{ width: pct(node.ok) }} /><i className="redirect" style={{ width: pct(node.redirects) }} />
        <i className="error" style={{ width: pct(node.errors) }} /></span>
      <span className="num">{count(node.pages)}<span className="faint"> · {total ? Math.round((100 * node.pages) / total) : 0} %</span></span>
      <span className="num st-prob">{node.with_problems ? `${count(node.with_problems)} with problems` : ""}</span>
      <span className="sr-only">{`${count(node.ok)} fine, ${count(node.redirects)} redirects, ${count(node.errors)} errors`}</span>
    </span>
  );
  const show = !node.path || node.path === "/" ? null : node.page
    ? <button type="button" className="btn small quiet" onClick={() => go("page", { url: base + node.path })} aria-label={`Open ${node.path}`}>Open</button>
    : <button type="button" className="btn small quiet" onClick={() => go("pages", { q: node.path! })} aria-label={`Show pages in ${node.path}`}>Pages</button>;
  if (!node.children.length) return <li className="st-leaf">{line}{show}</li>;
  return (
    <li>
      <details open={open}>
        <summary>{line}</summary>
        {show}
        <ul role="list">{node.children.map((c) => <TreeRow key={(c.path || "") + c.name} node={c} total={total} base={base} />)}</ul>
      </details>
    </li>
  );
}
