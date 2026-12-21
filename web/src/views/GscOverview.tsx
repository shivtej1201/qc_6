import { useState } from "react";
import { api, type DimRow, type Mover, type SearchOverview, type Site } from "../api";
import { DataTable, EmptyState, Panel, SegmentedControl, Skeleton } from "../components/ui";
import { ErrorBox, ago, count, useLoad, useToast } from "../ui";

/* Growth > Overview: Search Console for the synced period next to the period before it. Totals, the trend day by day,
   devices, countries, search types, branded queries, position bands, biggest movers and the sitemaps Google knows. */

type Metric = "clicks" | "impressions" | "ctr" | "position";
const METRICS: [Metric, string][] = [["clicks", "Clicks"], ["impressions", "Impressions"], ["ctr", "CTR"], ["position", "Position"]];
const COUNTRY: Record<string, string> = { ind: "India", usa: "United States", gbr: "United Kingdom", can: "Canada", aus: "Australia",
  are: "United Arab Emirates", sgp: "Singapore", deu: "Germany", fra: "France", npl: "Nepal", bgd: "Bangladesh", pak: "Pakistan",
  lka: "Sri Lanka", sau: "Saudi Arabia", nld: "Netherlands", jpn: "Japan", zaf: "South Africa", nga: "Nigeria", phl: "Philippines" };
const DEVICE: Record<string, string> = { MOBILE: "Mobile", DESKTOP: "Desktop", TABLET: "Tablet" };
const TYPE: Record<string, string> = { web: "Web", image: "Image", video: "Video", news: "News" };

export function GscOverview({ site, onSetup, onQueries }: { site: Site; onSetup: () => void; onQueries: () => void }) {
  const d = useLoad(() => api.searchOverview(site.id), [site.id]);
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  if (d.error) return <ErrorBox text={d.error} onRetry={d.reload} />;
  const x = d.data;
  if (!x) return <Skeleton lines={6} label="Loading the Search Console overview…" />;
  const sync = async () => {
    setBusy(true);
    try {
      const r = await api.searchSync(site.id);
      toast(`Synced ${r.days} days: ${count(r.rows)} query rows.${r.detail ? "" : ` The detail couldn't be fetched: ${r.detail_error}`}`);
      d.reload();
    } catch (e: any) { toast(e.detail || e.title || e.message); } finally { setBusy(false); }
  };
  if (!x.config.ready) return (
    <EmptyState title="Search Console isn't connected yet" action={<button className="btn" onClick={onSetup}>Connect Search Console</button>}>
      Connect it to see clicks, impressions and positions next to the period before.</EmptyState>
  );
  const s = x.last_sync;
  const head = (
    <div className="row justify-between! mb-3.5! flex-wrap! gap-2.5!" data-reveal>
      <span className="dim">
        {x.period ? <>{x.period.start} to {x.period.end} ({x.period.days} days){x.period.prev_start ? <> against {x.period.prev_start} to {x.period.prev_end}</> : null}. </> : null}
        {s?.synced_at ? `Synced ${ago(s.synced_at)}.` : "Not synced yet."}
        {s?.error && <> <b className="text-critical!">Last sync failed: {s.error}</b></>}
        {x.detail_error && <> <b className="text-critical!">The detail couldn't be fetched: {x.detail_error}</b></>}
      </span>
      <button className="btn primary" disabled={busy} onClick={sync}>{busy ? "Syncing…" : "Sync now"}</button>
    </div>
  );
  if (!x.period || !x.totals || !x.detail) return (
    <>{head}<EmptyState title={x.period ? "No day-by-day totals yet" : "Not synced yet"}>
      {x.period ? "This sync has no day-by-day totals yet. Press Sync now to fetch the detail." : "Press Sync now to fetch Search Console data."}</EmptyState></>
  );
  const t = x.totals;
  return (
    <>
      {head}
      <div className="kpis gsc-kpis" data-reveal>
        <Tile label="Clicks" value={count(t.cur.clicks)} sub={pctText(t.change?.clicks, true)} />
        <Tile label="Impressions" value={count(t.cur.impressions)} sub={pctText(t.change?.impressions, true)} />
        <Tile label="CTR" value={t.cur.ctr == null ? "–" : `${(t.cur.ctr * 100).toFixed(2)}%`}
          sub={t.change?.ctr == null ? { text: "No earlier period" } : pointText(t.change.ctr * 100, "pts", true)} />
        <Tile label="Average position" value={t.cur.position == null ? "–" : t.cur.position.toFixed(1)}
          sub={t.change?.position == null ? { text: "No earlier period" } : pointText(t.change.position, "", false)} />
        {x.churn && <Tile label="Queries" value={count(x.churn.queries)} sub={{ text: `${count(x.churn.new)} new, ${count(x.churn.lost)} gone` }} />}
      </div>
      <Trend x={x} />
      <div className="grid g-2 gap-4! mt-4!">
        <DimTable title="Devices" rows={x.devices || []} names={DEVICE} />
        <DimTable title="Search type" rows={x.types || []} names={TYPE} />
        <DimTable title="Countries" rows={x.countries || []} names={COUNTRY} note="The top 15 by clicks." />
        <Panel title="Queries by position">
          <DataTable caption="Queries by position" flat rows={x.bands || []} rowKey={(b) => b.band} empty={{ title: "No data for this period" }} columns={[
            { key: "band", header: "Average position", cell: (b) => b.band },
            { key: "q", header: "Queries", numeric: true, cell: (b) => count(b.cur?.queries || 0) },
            { key: "before", header: "Before", numeric: true, cell: (b) => count(b.prev?.queries || 0) },
            { key: "clicks", header: "Clicks", numeric: true, cell: (b) => count(b.cur?.clicks || 0) }]} />
          <p className="basis">Each query counted once, at its average position over the period.</p>
        </Panel>
      </div>
      <Brand x={x} />
      <div className="grid g-2 gap-4! mt-4!">
        <Movers title="Queries gaining clicks" rows={x.movers?.queries_up || []} />
        <Movers title="Queries losing clicks" rows={x.movers?.queries_down || []} />
        <Movers title="Pages gaining clicks" rows={x.movers?.pages_up || []} page />
        <Movers title="Pages losing clicks" rows={x.movers?.pages_down || []} page />
      </div>
      <div className="row mt-2.5!"><button className="btn" onClick={onQueries}>See every query</button></div>
      <Sitemaps x={x} />
      <p className="basis">{x.basis}</p>
    </>
  );
}

function Tile({ label, value, sub }: { label: string; value: string; sub: { text: string; tone?: "up" | "down" } }) {
  return (
    <div className="kpi">
      <span className="kpi-label">{label}</span>
      <span className="kpi-value"><b className="num">{value}</b></span>
      <span className={`kpi-sub ${sub.tone || ""}`}>{sub.text}</span>
    </div>
  );
}

function pctText(p: number | null | undefined, higherIsBetter: boolean): { text: string; tone?: "up" | "down" } {
  if (p == null) return { text: "No earlier period to compare" };
  if (p === 0) return { text: "Same as before" };
  const good = (p > 0) === higherIsBetter;
  return { text: `${p > 0 ? "▲ +" : "▼ "}${p.toFixed(1)}% vs before`, tone: good ? "up" : "down" };
}

function pointText(v: number, unit: string, higherIsBetter: boolean): { text: string; tone?: "up" | "down" } {
  if (Math.abs(v) < 0.005) return { text: "Same as before" };
  const good = (v > 0) === higherIsBetter;
  return { text: `${v > 0 ? "▲ +" : "▼ "}${v.toFixed(unit ? 2 : 1)}${unit ? ` ${unit}` : ""} vs before${higherIsBetter ? "" : good ? " (better)" : " (worse)"}`,
    tone: good ? "up" : "down" };
}

/* One metric at a time (one axis): this period as a solid line, the period before as a dashed grey line, day by day. */
const W = 720, H = 220, PAD = { l: 46, r: 14, t: 14, b: 26 };
function Trend({ x }: { x: SearchOverview }) {
  const [metric, setMetric] = useState<Metric>("clicks");
  const [hover, setHover] = useState<number | null>(null);
  const cur = x.days || [], prev = x.prev_days || [];
  if (cur.length < 2) return null;
  const val = (r: { clicks: number; impressions: number; ctr: number; position: number }) =>
    metric === "ctr" ? r.ctr * 100 : (r as any)[metric] as number;
  const all = [...cur, ...prev].map(val);
  const n = Math.max(cur.length, prev.length);
  const iw = W - PAD.l - PAD.r, ih = H - PAD.t - PAD.b;
  const invert = metric === "position";
  let lo = invert ? Math.floor(Math.min(...all)) : 0;
  let hi = Math.max(...all);
  hi = hi <= lo ? lo + 1 : hi * (invert ? 1.02 : 1.08);
  if (invert) lo = Math.max(1, lo);
  const X = (i: number) => PAD.l + (n > 1 ? (i / (n - 1)) * iw : 0);
  const Y = (v: number) => invert ? PAD.t + ((v - lo) / (hi - lo)) * ih : PAD.t + ih - ((v - lo) / (hi - lo)) * ih;
  const line = (rows: typeof cur) => rows.map((r, i) => `${i ? "L" : "M"}${X(i).toFixed(1)} ${Y(val(r)).toFixed(1)}`).join(" ");
  const fmt = (v: number) => metric === "ctr" ? `${v.toFixed(2)}%` : metric === "position" ? v.toFixed(1) : count(Math.round(v));
  const ticks = [lo, lo + (hi - lo) / 2, hi];
  const h = hover;
  const move = (e: React.MouseEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - box.left) / box.width) * W;
    setHover(Math.max(0, Math.min(n - 1, Math.round(((px - PAD.l) / iw) * (n - 1)))));
  };
  const label = METRICS.find((m) => m[0] === metric)![1];
  return (
    <Panel title={`${label} day by day`} labelledBy="gsc-trend"
      actions={<SegmentedControl<Metric> label="Measure" value={metric} onChange={setMetric} options={METRICS.map(([value, label]) => ({ value, label }))} />}>
      <div className="legend"><span><svg width="18" height="4" aria-hidden="true"><line x1="0" x2="18" y1="2" y2="2" stroke="var(--viz-done)" strokeWidth="2" /></svg>This period</span>
        {prev.length > 0 && <span><svg width="18" height="4" aria-hidden="true"><line x1="0" x2="18" y1="2" y2="2" stroke="var(--ink-3)" strokeWidth="2" strokeDasharray="4 3" /></svg>The period before</span>}
        {invert && <span className="faint">Higher on the chart is better (position 1 at the top)</span>}</div>
      <div className="viz" onMouseLeave={() => setHover(null)}>
        <svg viewBox={`0 0 ${W} ${H}`} role="img" onMouseMove={move}
          aria-label={`${label} per day from ${cur[0].day} to ${cur[cur.length - 1].day}`}>
          {ticks.map((tv, i) => <g key={i}><line x1={PAD.l} x2={W - PAD.r} y1={Y(tv)} y2={Y(tv)} className="grid-line" />
            <text x={PAD.l - 6} y={Y(tv) + 4} textAnchor="end" className="axis">{fmt(tv)}</text></g>)}
          <text x={PAD.l} y={H - 6} className="axis">{cur[0].day}</text>
          <text x={W - PAD.r} y={H - 6} textAnchor="end" className="axis">{cur[cur.length - 1].day}</text>
          {prev.length > 1 && <path d={line(prev)} fill="none" stroke="var(--ink-3)" strokeWidth="2" strokeDasharray="4 3" strokeLinejoin="round" />}
          <path d={line(cur)} fill="none" stroke="var(--viz-done)" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
          {h != null && <line x1={X(h)} x2={X(h)} y1={PAD.t} y2={PAD.t + ih} className="crosshair" />}
          {h != null && cur[h] && <circle cx={X(h)} cy={Y(val(cur[h]))} r={4.5} fill="var(--viz-done)" stroke="var(--surface)" strokeWidth="2" />}
        </svg>
        {h != null && (
          <div className="viz-tip" role="status" style={{ left: `clamp(110px, ${(X(h) / W) * 100}%, calc(100% - 110px))`, top: "18%" }}>
            {cur[h] && <div><b>{cur[h].day}</b>: {fmt(val(cur[h]))}</div>}
            {prev[h] && <div className="faint">{prev[h].day}: {fmt(val(prev[h]))}</div>}
          </div>
        )}
      </div>
      <details className="gsc-table-view"><summary>Show as a table</summary>
        <DataTable caption={`${label} per day`} flat rows={cur} rowKey={(r) => r.day} columns={[
          { key: "day", header: "Day", cell: (r) => r.day },
          { key: "clicks", header: "Clicks", numeric: true, cell: (r) => count(r.clicks) },
          { key: "impr", header: "Impressions", numeric: true, cell: (r) => count(r.impressions) },
          { key: "ctr", header: "CTR", numeric: true, cell: (r) => `${(r.ctr * 100).toFixed(2)}%` },
          { key: "pos", header: "Position", numeric: true, cell: (r) => r.position.toFixed(1) }]} />
      </details>
    </Panel>
  );
}

function change(cur: number, prev: number | null) {
  if (prev == null) return <span className="faint">new</span>;
  const d = cur - prev;
  if (d === 0) return <span className="faint">0</span>;
  return <b className={d > 0 ? "gsc-up" : "gsc-down"}>{d > 0 ? "+" : ""}{count(d)}</b>;
}

function DimTable({ title, rows, names, note }: { title: string; rows: DimRow[]; names: Record<string, string>; note?: string }) {
  const total = rows.reduce((a, r) => a + r.clicks, 0) || 1;
  return (
    <Panel title={title}>
      <DataTable<DimRow> caption={title} flat rows={rows} rowKey={(r) => r.key} empty={{ title: "No data for this period" }} columns={[
        { key: "k", header: title === "Countries" ? "Country" : title === "Devices" ? "Device" : "Type", cell: (r) => names[r.key] || r.key.toUpperCase() },
        { key: "clicks", header: "Clicks", numeric: true, cell: (r) => <>{count(r.clicks)}<span className="sub">{count(r.impressions)} impr.</span></> },
        { key: "chg", header: "Change", numeric: true, cell: (r) => change(r.clicks, r.prev_clicks) },
        // the bar's width is the share itself (data, not decoration), set through the DOM style property, which the CSP allows
        { key: "share", header: "Share", numeric: true, className: "nowrap", cell: (r) => (
          <><span className="gsc-share" aria-hidden="true"><i style={{ width: `${(r.clicks / total) * 100}%` }} /></span>{Math.round((r.clicks / total) * 100)}%</>) },
        { key: "pos", header: "Position", numeric: true, cell: (r) => (r.position == null ? "–" : r.position.toFixed(1)) }]} />
      {note && <p className="basis">{note}</p>}
    </Panel>
  );
}

type BrandRow = { k: "branded" | "other"; label: string };
function Brand({ x }: { x: SearchOverview }) {
  if (!x.brand_terms?.length) return (
    <p className="basis">Add brand terms in Settings to split branded and other queries.</p>
  );
  const b = x.brand || {} as any;
  const cur = (k: BrandRow["k"]) => b.cur?.[k] || { clicks: 0, impressions: 0, queries: 0 };
  const prev = (k: BrandRow["k"]) => b.prev?.[k];
  return (
    <Panel title="Branded and other queries" className="mt-4!" actions={<span className="faint text-[13px]!">Brand terms: {x.brand_terms.join(", ")}</span>}>
      <DataTable<BrandRow> caption="Branded and other queries" flat rowKey={(r) => r.k}
        rows={[{ k: "branded", label: "Branded" }, { k: "other", label: "Other (non-branded)" }]} columns={[
          { key: "q", header: "Queries", cell: (r) => r.label },
          { key: "clicks", header: "Clicks", numeric: true, cell: (r) => count(cur(r.k).clicks) },
          { key: "chg", header: "Change", numeric: true, cell: (r) => change(cur(r.k).clicks, prev(r.k) ? prev(r.k).clicks : null) },
          { key: "impr", header: "Impressions", numeric: true, cell: (r) => count(cur(r.k).impressions) },
          { key: "n", header: "Number of queries", numeric: true, cell: (r) => count(cur(r.k).queries) }]} />
    </Panel>
  );
}

function Movers({ title, rows, page }: { title: string; rows: Mover[]; page?: boolean }) {
  return (
    <Panel title={title}>
      <DataTable<Mover> caption={title} flat rows={rows} rowKey={(r) => r.key} empty={{ title: "None" }} columns={[
        { key: "k", header: page ? "Page" : "Query", className: "title", cell: (r) => (page ? <a className="mono" href={`#/page?url=${encodeURIComponent(r.key)}`}>{path(r.key)}</a> : r.key) },
        { key: "clicks", header: "Clicks", numeric: true, cell: (r) => <>{count(r.clicks)}<span className="sub">was {count(r.prev_clicks)}</span></> },
        { key: "chg", header: "Change", numeric: true, cell: (r) => change(r.clicks, r.prev_clicks) },
        { key: "pos", header: "Position", numeric: true, cell: (r) => <>{r.position == null ? "–" : r.position.toFixed(1)}{r.prev_position != null
          ? <span className="sub">was {r.prev_position.toFixed(1)}</span> : null}</> }]} />
    </Panel>
  );
}

type Sitemap = NonNullable<SearchOverview["sitemaps"]>[number];
function Sitemaps({ x }: { x: SearchOverview }) {
  return (
    <Panel title="Sitemaps in Search Console" className="mt-4!">
      <DataTable<Sitemap> caption="Sitemaps in Search Console" flat rows={x.sitemaps || []} rowKey={(r) => r.path}
        empty={{ title: "No sitemap found", body: "No sitemap submitted in Search Console (or the service account can't see them)." }} columns={[
          { key: "path", header: "Sitemap", className: "title", cell: (r) => <><span className="mono">{path(r.path)}</span>{(r.is_index || r.is_pending) &&
            <span className="sub">{[r.is_index && "sitemap index", r.is_pending && "waiting for Google"].filter(Boolean).join(" · ")}</span>}</> },
          { key: "sub", header: "URLs submitted", numeric: true, cell: (r) => (r.submitted == null ? "–" : count(r.submitted)) },
          { key: "err", header: "Errors", numeric: true, cell: (r) => (r.errors ? <b className="text-critical!">{count(r.errors)}</b> : "0") },
          { key: "warn", header: "Warnings", numeric: true, cell: (r) => (r.warnings ? <b className="text-[color:var(--medium)]!">{count(r.warnings)}</b> : "0") },
          { key: "read", header: "Last read by Google", cell: (r) => (r.last_downloaded ? ago(r.last_downloaded) : "Not yet") },
          { key: "when", header: "Submitted", cell: (r) => (r.last_submitted ? ago(r.last_submitted) : "–") }]} />
      <p className="basis">Google no longer reports how many sitemap URLs are indexed; use Growth › All URLs and Ask Google for that.</p>
    </Panel>
  );
}

function path(u: string) {
  try { const x = new URL(u); return x.pathname + x.search; } catch { return u; }
}
