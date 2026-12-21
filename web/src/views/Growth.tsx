import { useEffect, useState } from "react";
import { api, type Opportunity, type ReviewStatus, type Site } from "../api";
import { go } from "../main";
import { DataTable, EmptyState, PageHeader, Pager, Panel, SegmentedControl, Skeleton, Tabs, type Column } from "../components/ui";
import { useViewMotion } from "../motion";
import { ErrorBox, ago, count, useLoad, useToast } from "../ui";
import { GscOverview } from "./GscOverview";
import { GscQueries } from "./GscQueries";
import { GscUrls } from "./GscUrls";

/* Growth: pages worth working on first (opportunity score) and what Search Console says about queries. */

export function GrowthView({ site, params }: { site: Site; params: URLSearchParams }) {
  const want = params.get("tab");
  const pick = (w: string | null) => (w && ["overview", "search", "queries", "urls"].includes(w) ? w : "opps");
  const [tab, setTab] = useState(pick(want));
  useEffect(() => { setTab(pick(want)); }, [want]);          // a link to another tab while Growth is open
  const ref = useViewMotion<HTMLDivElement>([tab]);
  return (
    <div className="view" ref={ref}>
      <PageHeader title="Search growth"
        lede="Which pages are worth working on first, and why, and what Search Console says about every URL. Uses the latest check, plus Search Console and GA4 when they're connected." />
      <Tabs label="Search growth" value={tab} onChange={setTab} tabs={[
        { id: "opps", label: "Opportunities" }, { id: "overview", label: "Overview" }, { id: "search", label: "Search queries" },
        { id: "queries", label: "All queries" }, { id: "urls", label: "All URLs" }]}>
        {tab === "opps" ? <Opps site={site} /> : tab === "search" ? <Search site={site} />
          : tab === "overview" ? <GscOverview site={site} onSetup={() => setTab("search")} onQueries={() => setTab("queries")} />
          : tab === "queries" ? <GscQueries site={site} onSetup={() => setTab("search")} /> : <GscUrls site={site} onSetup={() => setTab("search")} />}
      </Tabs>
    </div>
  );
}

function Opps({ site }: { site: Site }) {
  const [bucket, setBucket] = useState("");
  const [offset, setOffset] = useState(0);
  const [review, setReview] = useState<"" | ReviewStatus>("open");
  const toast = useToast();
  const d = useLoad(() => api.opportunities(site.id, bucket, 50, offset, review), [site.id, bucket, offset, review]);
  const decide = async (p: Opportunity, st: ReviewStatus) => {
    let note = "";
    if (st === "dismissed") note = window.prompt("Why dismiss it? (optional, kept in the history)") ?? "";
    try { await api.reviewOpportunity(site.id, p.url, st, note, p.score); toast({ accepted: "Accepted: on your list.", done: "Marked done.",
      dismissed: "Dismissed. It stays in the history.", open: "Back to open." }[st]); d.reload(); }
    catch (e: any) { toast(e.detail || e.title || e.message); }
  };
  if (d.error) return <ErrorBox text={d.error} onRetry={d.reload} />;
  const x = d.data;
  if (!x) return <Skeleton lines={6} label="Loading opportunities…" />;
  const missing = [!x.data.search_console && "Search Console", !x.data.ga4 && "GA4"].filter(Boolean);
  const stop = { onClick: (e: React.MouseEvent) => e.stopPropagation() };
  const cols: Column<Opportunity>[] = [
    { key: "score", header: "Score", numeric: true, cell: (p) => (
      <span {...stop}><details className="score-how"><summary><b className="score-cell">{p.score.toFixed(0)}</b><span className="sr-only"> How is this scored?</span></summary>
        <div className="score-pop">
          <b>How {p.score.toFixed(0)} is made</b>
          <ul>{Object.entries(p.parts || {}).filter(([, v]) => v > 0).map(([k, v]) => <li key={k}><span>{x.parts_labels?.[k] || k}</span><b>{v.toFixed(1)}</b></li>)}</ul>
          <p className="faint">{p.multiplier && p.multiplier !== 1 ? `Includes ×${p.multiplier} for this page type. ` : ""}Parts with no data aren't counted; the rest are scaled to 100.</p>
        </div></details></span>) },
    { key: "page", header: "Page", className: "title", bare: true, cell: (p) => (
      <><a className="mono" href={`#/page?url=${encodeURIComponent(p.url)}`} {...stop}>{path(p.url)}</a>{p.template && <span className="sub">{p.template}</span>}</>) },
    { key: "do", header: "What to do", cell: (p) => <span className="chip">{x.buckets.find((b) => b.id === p.bucket)?.label}</span> },
    { key: "why", header: "Why", className: "reasons-cell", cell: (p) => (p.reasons.length ? <ul>{p.reasons.map((r) => <li key={r}>{r}</li>)}</ul> : <span className="faint">Nothing stands out.</span>) },
    { key: "decision", header: "Decision", cell: (p) => (
      <span {...stop}>
        <label className="sr-only" htmlFor={`rv-${p.url}`}>Decision for {path(p.url)}</label>
        <select id={`rv-${p.url}`} className="input small" value={p.review?.status || "open"} onChange={(e) => decide(p, e.target.value as ReviewStatus)}>
          <option value="open">To decide</option><option value="accepted">Accept</option><option value="done">Done</option><option value="dismissed">Dismiss</option>
        </select>
        {p.review && p.review.status !== "open" && <span className="sub">{p.review.by || "Someone"}, {ago(p.review.created_at)}</span>}</span>) },
    ...(x.data.search_console ? [
      { key: "clicks", header: "Clicks", numeric: true, cell: (p: Opportunity) => count(p.clicks) },
      { key: "impr", header: "Impressions", numeric: true, cell: (p: Opportunity) => count(p.impressions) }] : []),
    ...(x.data.ga4 ? [{ key: "visits", header: "Visits", numeric: true, cell: (p: Opportunity) => count(p.sessions) }] : []),
  ];
  return (
    <>
      {missing.length > 0 && (
        <div className="panel mb-4!" data-reveal>
          <p className="m-0!">Ranked on {Math.round(x.confidence * 100)}% of the model: {missing.join(" and ")} {missing.length > 1 ? "aren't" : "isn't"} connected,
            so search demand{x.data.ga4 ? "" : " and visits"} aren't counted yet. </p>
          <GoogleIds site={site} onSaved={() => window.location.reload()} />
        </div>
      )}
      <div className="filters-row mb-3.5!" data-reveal>
        <SegmentedControl<ReviewStatus | "all"> label="Decision" value={review || "all"}
          onChange={(k) => { setReview(k === "all" ? "" : k); setOffset(0); }}
          options={([["open", "To decide"], ["accepted", "Accepted"], ["done", "Done"], ["dismissed", "Dismissed"], ["all", "All"]] as [ReviewStatus | "all", string][]).map(([k, l]) => ({
            value: k, label: l, count: k !== "all" && x.review_counts ? count(x.review_counts[k] || 0) : undefined }))} />
        <label className="grid gap-1!">What to do
          <select className="input" value={bucket} onChange={(e) => { setBucket(e.target.value); setOffset(0); }}>
            <option value="">All</option>
            {x.buckets.filter((b) => b.pages > 0 || b.id === bucket).map((b) => <option key={b.id} value={b.id}>{b.label} ({count(b.pages)})</option>)}
          </select></label>
      </div>
      <div data-reveal>
        <DataTable<Opportunity> caption="Opportunities" wrapClassName="rt" columns={cols} rows={x.pages} rowKey={(p) => p.url}
          onRowClick={(p) => go("page", { url: p.url })} loading={d.loading}
          empty={{ title: "No pages in this group", body: "Pick another decision or kind of work above." }}
          footer={x.total > 50 ? <Pager offset={offset} limit={50} count={x.pages.length} total={x.total} onPage={setOffset} /> : undefined} />
      </div>
      <p className="basis mt-3!">{x.basis}</p>
    </>
  );
}

function Search({ site }: { site: Site }) {
  const d = useLoad(() => api.searchData(site.id), [site.id]);   // thresholds: the site's Settings
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  if (d.error) return <ErrorBox text={d.error} onRetry={d.reload} />;
  const x = d.data;
  if (!x) return <Skeleton lines={5} label="Loading Search Console data…" />;
  const sync = async () => {
    setBusy(true);
    try { const r = await api.searchSync(site.id); toast(`Synced ${count(r.rows)} query rows${r.ga4_pages ? ` and ${count(r.ga4_pages)} GA4 pages` : ""}.`); d.reload(); }
    catch (e: any) { toast(e.detail || e.title || e.message); } finally { setBusy(false); }
  };
  if (!x.config.ready) return (
    <Panel title="Connect Search Console">
      <ol className="steps">
        <li>In Google Cloud, create a service account and enable the Search Console API (and the Analytics Data API for GA4). It's free.</li>
        <li>In Search Console, add the service account's e-mail as a user of your property (and in GA4 as a viewer).</li>
        <li>On the QC server, set <span className="mono">GOOGLE_SERVICE_ACCOUNT_FILE</span> to the key file. {x.config.service_account
          ? <b>Done.</b> : x.config.service_account_error ? <b>That file can't be used: {x.config.service_account_error}</b> : <b>Not set yet.</b>}</li>
        <li>Enter the property below, for example <span className="mono">sc-domain:{site.primary_host.replace(/^www\./, "")}</span>. {x.config.gsc_property ? <b>Done.</b> : <b>Not set yet.</b>}</li>
      </ol>
      <GoogleIds site={site} onSaved={() => window.location.reload()} />
    </Panel>
  );
  const s = x.last_sync;
  return (
    <>
      <div className="row justify-between! mb-3.5!" data-reveal>
        <span className="dim">{s && s.synced_at ? `${s.start_date} to ${s.end_date}, synced ${ago(s.synced_at)}: ${count(s.gsc_rows)} query rows${s.truncated ? " (the first 200,000)" : ""}.` : "Not synced yet."}
          {s?.error && <> <b className="text-critical!">Last sync failed: {s.error}</b></>}</span>
        <button className="btn primary" disabled={busy} onClick={sync}>{busy ? "Syncing…" : "Sync now"}</button>
      </div>
      <Panel title="Close to page one" className="mb-4!"
        actions={<span className="faint text-[13px]!">Position 4–15, at least {count(x.thresholds.striking_min_impressions)} impressions</span>}>
        <DataTable<Striking> caption="Queries close to page one" flat wrapClassName="rt" rows={x.striking} rowKey={(r) => r.query + r.page}
          empty={{ title: "No query qualifies yet" }} columns={[
            { key: "q", header: "Query", className: "title", bare: true, cell: (r) => r.query },
            { key: "page", header: "Page", cell: (r) => <a className="mono" href={`#/page?url=${encodeURIComponent(r.page)}`}>{path(r.page)}</a> },
            { key: "pos", header: "Position", numeric: true, sortValue: (r) => r.position, cell: (r) => r.position.toFixed(1) },
            { key: "imp", header: "Impressions", numeric: true, sortValue: (r) => r.impressions, cell: (r) => count(r.impressions) },
            { key: "clk", header: "Clicks", numeric: true, sortValue: (r) => r.clicks, cell: (r) => count(r.clicks) },
            { key: "p3", header: "Clicks at position 3", numeric: true, sortValue: (r) => r.clicks_at_position_3, cell: (r) => `about ${count(r.clicks_at_position_3)}` },
          ]} />
        <p className="basis">"Clicks at position 3" uses the usual click-through rate for that position (about 11%): the size of the prize, not a promise.</p>
      </Panel>
      <Panel title="Pages competing for the same query"
        actions={<span className="faint text-[13px]!">Two or more pages in the top 20, at least {count(x.thresholds.cannibal_min_impressions)} impressions</span>}>
        {x.cannibalisation.length === 0 ? <EmptyState title="None found">Each query has one clear page.</EmptyState> : (
          <ul className="cannibal">{x.cannibalisation.map((q) => (
            <li key={q.query}><b>{q.query}</b> <span className="faint">{count(q.impressions)} impressions, {q.pages_top20} pages</span>
              <ul>{q.pages.map((p) => <li key={p.page}><a className="mono" href={`#/page?url=${encodeURIComponent(p.page)}`}>{path(p.page)}</a>
                <span className="num"> position {p.position}, {count(p.clicks)} clicks</span></li>)}</ul></li>))}
          </ul>)}
        <p className="basis">Pick one page to rank for the query, make the others link to it, and change their titles to target something else.</p>
      </Panel>
    </>
  );
}

type Striking = Awaited<ReturnType<typeof api.searchData>>["striking"][number];

function path(u: string) {
  try { const x = new URL(u); return x.pathname + x.search; } catch { return u; }
}


/* The two Google ids Growth needs, right where they're used (also in Settings). */
function GoogleIds({ site, onSaved }: { site: Site; onSaved: () => void }) {
  const st: any = site.settings || {};
  const [gsc, setGsc] = useState<string>(st.gsc_property || "");
  const [ga4, setGa4] = useState<string>(st.ga4_property_id || "");
  const [msg, setMsg] = useState<string | null>(null);
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    try { await api.patchSite(site.id, { gsc_property: gsc.trim(), ga4_property_id: ga4.trim() }); setMsg("Saved."); onSaved(); }
    catch (x: any) { setMsg(x.detail || x.title || x.message); }
  };
  return (
    <form className="row google-ids flex-wrap! mt-2.5!" onSubmit={save}>
      <label className="grid gap-1!">Search Console property
        <input className="input" value={gsc} onChange={(e) => setGsc(e.target.value)} placeholder={`sc-domain:${site.primary_host.replace(/^www\./, "")}`} /></label>
      <label className="grid gap-1!">GA4 property id (optional)
        <input className="input" inputMode="numeric" value={ga4} onChange={(e) => setGa4(e.target.value)} placeholder="123456789" /></label>
      <button className="btn [align-self:end]!" type="submit">Save</button>
      {msg && <span className="faint [align-self:end]!" role="status">{msg}</span>}
    </form>
  );
}
