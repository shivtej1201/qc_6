import { useState } from "react";
import { BriefPanel } from "./PageTools";
import { Inspector } from "./Inspector";
import { PageSeoPanel, SeoChip, usePageSeo } from "./PageSeo";
import { DataTable, PageHeader, Skeleton, Tabs, type Column } from "../components/ui";
import { api, type PageSeo, type SeoCard, type Site } from "../api";
import { go } from "../main";
import { useViewMotion } from "../motion";
import { ErrorBox, Sev, count, day, useLoad, EvidenceBadge } from "../ui";

const BANDS: Record<string, [number, number, (v: number) => string]> = {
  LCP: [2500, 4000, (v) => `${(v / 1000).toFixed(1)} s`], CLS: [0.1, 0.25, (v) => v.toFixed(2)], INP: [200, 500, (v) => `${Math.round(v)} ms`],
};
const LABEL: Record<string, string> = { LCP: "Main content appears", CLS: "Layout shift", INP: "Response to input (estimate)" };

export function PageView({ site, params }: { site: Site; params: URLSearchParams }) {
  const url = params.get("url") || "";
  return url ? <OnePage key={url} site={site} url={url} /> : <PickPage site={site} />;
}

type ListedPage = { url: string; title?: string | null; template_name?: string | null; http_status?: number | null };
const PICK_COLS: Column<ListedPage>[] = [
  { key: "url", header: "Page", className: "title mono", bare: true, cell: (p) => <>{p.url}<span className="sub">{p.title}</span></> },
  { key: "type", header: "Type", cell: (p) => (p.template_name ? <span className="chip">{p.template_name}</span> : "—") },
  { key: "status", header: "Status", numeric: true, cell: (p) => p.http_status ?? "—" },
];

function PickPage({ site }: { site: Site }) {
  const [q, setQ] = useState("");
  const list = useLoad(() => api.pages(site.id, q), [site.id, q]);
  const ref = useViewMotion<HTMLDivElement>([]);
  const open = (p: ListedPage) => go("page", { url: p.url });
  return (
    <div className="view" ref={ref}>
      <PageHeader title="Page" lede="Pick a page to see what the server sent and what a visitor saw." />
      <input className="search w-full! mb-3.5!" type="search" placeholder="Find a page by address" aria-label="Find a page" value={q} onChange={(e) => setQ(e.target.value)} />
      <DataTable caption="Pages" columns={PICK_COLS} rows={list.data?.pages ?? null} rowKey={(p) => p.url} loading={list.loading}
        error={list.error} onRetry={list.reload} onRowClick={open}
        rowProps={(p) => ({ tabIndex: 0, onKeyDown: (e) => { if (e.key === "Enter") open(p); } })}
        empty={{ title: "No pages match", body: q ? "Try another part of the address." : "Run a check first if this site is new." }} />
    </div>
  );
}

type Tab = "inspector" | "visitor" | "brief";

function OnePage({ site, url }: { site: Site; url: string }) {
  const page = useLoad(() => api.page(site.id, url), [site.id, url]);
  const seo = usePageSeo(site, url);
  const [tab, setTab] = useState<Tab>("inspector");
  const ref = useViewMotion<HTMLDivElement>([url, !!page.data]);
  if (page.error) return <div className="view"><PageHeader title="Page" /><ErrorBox text={page.error} onRetry={page.reload} /></div>;
  if (!page.data) return <div className="view"><PageHeader title="Page" /><Skeleton lines={8} label="Loading the page…" /></div>;
  const { page: p, visit: v, fixes } = page.data;
  const diff = v?.render_diff || {};
  const summary = !v ? "No real-visitor check yet: this page wasn't in the sample for its page type."
    : diff.h1_only_after_js ? "The main heading only appears after JavaScript runs."
      : diff.links_only_after_js >= 5 ? `${diff.links_only_after_js} links only appear after JavaScript runs.`
        : "What the server sent and what a visitor saw match.";
  return (
    <div className="view wide" ref={ref}>
      <PageHeader title={p.path} className="page-head"
        lede={<>{p.template_name || "Page"} · {v ? `visited ${new Date(v.started_at).toLocaleString("en-IN")} on ${v.device}` : `HTTP ${p.http_status}`} · <b>{summary}</b></>}
        actions={<button type="button" className="btn" onClick={() => go("page")}>Another page</button>} />
      <div className="page-layout">
        <div className="page-main"><PageSeoPanel d={seo.d} setRun={seo.setRun} /></div>
        <aside className="page-side" aria-label="Page summary">
          <Summary p={p} v={v} fixes={fixes} seo={seo.d.data} />
        </aside>
      </div>
      <Tabs label="More about this page" value={tab} onChange={(t) => setTab(t as Tab)}
        tabs={[{ id: "inspector", label: "HTML inspector" }, { id: "visitor", label: "What a visitor saw" }, { id: "brief", label: "Content brief" }]}>
        {tab === "inspector" ? <Inspector site={site} url={p.url} />
          : tab === "visitor" ? <Visitor p={p} v={v} diff={diff} />
          : <BriefPanel site={site} url={p.url} />}
      </Tabs>
    </div>
  );
}

/* The facts people look for first, all as the API gives them: the answer, page type, the indexing and canonical
   elements' own status and values (from the SEO panel's data, nothing re-judged), the browser visit's speed, the fixes. */
function Summary({ p, v, fixes, seo }: { p: any; v: any; fixes: any[]; seo: PageSeo | null | undefined }) {
  const card = (k: string): SeoCard | undefined => seo?.categories.find((c) => c.key === k);
  const elem = (k: string, title: string) => {
    const c = card(k);
    return <><dt>{title}</dt><dd>{!c ? <span className="faint">{seo === undefined ? "Loading…" : "—"}</span> : <>
      <SeoChip s={c.state} />
      {c.actual.slice(0, 2).map((a) => <span key={a.label} className="sub">{a.label}: <span className="wrap-anywhere!">{a.value === null || a.value === undefined || a.value === "" ? "—" : String(a.value)}</span></span>)}
      <button type="button" className="linkish sub" onClick={() => openCard(k)} aria-label={`${title}: show the details`}>Show details</button></>}</dd></>;
  };
  return (
    <div className="panel page-summary" data-reveal>
      <p className="section-label">This page</p>
      <dl className="kv page-kv">
        <dt>Answer</dt><dd><span className="num">{p.http_status ?? "no answer"}</span>{p.final_url && p.final_url !== p.url && <span className="sub wrap-anywhere!">→ {p.final_url}</span>}</dd>
        <dt>Page type</dt><dd>{p.template_name ? <span className="chip">{p.template_name}</span> : <span className="faint">—</span>}</dd>
        {elem("indexing", "Indexability")}
        {elem("canonical", "Canonical")}
        <dt>Open fixes</dt><dd className="num">{fixes.length === 0 ? "None" : count(fixes.length)}</dd>
      </dl>
      <p className="section-label mt-3.5!">Experience <EvidenceBadge type="REAL_BROWSER" /></p>
      {!v ? <p className="faint m-0!">No browser visit for this page.</p> : <>
        <p className="faint text-[12px]! mt-0! mx-0! mb-2.5!">From QC's own browser visit{v.device ? ` (${v.device})` : ""}: a real browser, not field data from real users.</p>
        <div className="grid gap-3.5!">
          {Object.entries(BANDS).map(([k, [good, poor, fmt]]) => {
            const val = v.vitals?.[k];
            const pos = val == null ? 0 : Math.min(98, val <= good ? (val / good) * 50 : val <= poor ? 50 + ((val - good) / (poor - good)) * 30 : 80 + Math.min(18, ((val - poor) / poor) * 18));
            return (
              <div className="metric" key={k}>
                <div className="row justify-between!"><span>{LABEL[k]}</span><b className="num">{val == null ? "—" : fmt(val)}</b></div>
                {val != null && <div className="band" aria-hidden="true"><i style={{ left: `${pos}%` }} /></div>}
              </div>
            );
          })}
        </div></>}
      <p className="section-label mt-3.5!">Fixes on this page</p>
      {fixes.length === 0 ? <p className="empty">Nothing to fix here.</p> : (
        <ul className="found">{fixes.map((f: any) => <li key={f.id}><Sev s={f.severity} /><span><a href={`#/fixes?fix=${f.id}`} className="text-inherit!">{f.title}</a>
          {f.first_seen && <span className="seen-before">{f.checks > 1 ? `Found on this page in ${f.checks} checks since ${day(f.first_seen)}` : `First found ${day(f.first_seen)}`}</span>}</span></li>)}</ul>
      )}
    </div>
  );
}

/** Opens one SEO element's row and brings it into view. */
function openCard(k: string) {
  const el = document.querySelector<HTMLDetailsElement>(`.seo-card[data-key="${k}"] details.seo-acc`);
  if (!el) return;
  if (!el.open) el.querySelector("summary")?.click();
  el.scrollIntoView({ block: "start", behavior: "smooth" });
  el.querySelector("summary")?.focus();
}

function Visitor({ p, v, diff }: { p: any; v: any; diff: any }) {
  return (
    <div className="panel" data-reveal>
      <div className="panel-head"><h2>What a visitor saw</h2></div>
      {v?.screenshot ? <img className="shot [aspect-ratio:auto]!" src={api.objectUrl(v.screenshot)} alt={`Screenshot of ${p.url} as a ${v.device} visitor saw it`} />
        : <p className="empty">No screenshot yet.</p>}
      {v && (
        <dl className="kv mt-3.5!">
          <dt>Main heading</dt><dd>{diff.h1_text || "none"} {diff.h1_only_after_js && <span className="pill warn">only after JavaScript</span>}</dd>
          <dt>Links</dt><dd>{count(diff.raw_links)} in the server HTML, {count(diff.rendered_links)} after JavaScript</dd>
          <dt>Images loaded</dt><dd>{count(diff.images_loaded)} of {count(diff.images)}</dd>
          <dt>Cookie banner</dt><dd>{v.consent?.found ? `answered "${v.consent.clicked}"` : "none seen"}</dd>
          <dt>Visitor steps</dt><dd>{(v.timeline || []).map((s: any) => s.step).join(" → ")}</dd>
        </dl>
      )}
      {v && v.a11y?.length > 0 && (
        <>
          <p className="section-label mt-3.5!">Accessibility</p>
          <ul className="a11y-list">
            {v.a11y.slice(0, 6).map((a: any) => <li key={a.id}>{a.help} <span className="faint">({a.impact}, {a.count})</span></li>)}
          </ul>
        </>
      )}
      {v && v.console?.length > 0 && <><p className="section-label mt-3.5!">Browser errors</p><p className="mono m-0! wrap-anywhere!">{v.console[0]}</p></>}
    </div>
  );
}
