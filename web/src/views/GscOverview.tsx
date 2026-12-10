import { useState } from "react";
import { api, type DimRow, type Mover, type SearchOverview, type Site } from "../api";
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
  if (!x) return <p className="faint">Loading…</p>;
  const sync = async () => {
    setBusy(true);
    try {
      const r = await api.searchSync(site.id);
      toast(`Synced ${r.days} days: ${count(r.rows)} query rows.${r.detail ? "" : ` The detail couldn't be fetched: ${r.detail_error}`}`);
      d.reload();
    } catch (e: any) { toast(e.detail || e.title || e.message); } finally { setBusy(false); }
  };
  if (!x.config.ready) return (
    <div className="panel" data-reveal>
      <p style={{ marginTop: 0 }}>Search Console isn't connected yet.</p>
      <button className="btn" onClick={onSetup}>Connect Search Console</button>
    </div>
  );
  const s = x.last_sync;
  const head = (
    <div className="row" style={{ justifyContent: "space-between", marginBottom: 14, flexWrap: "wrap", gap: 10 }} data-reveal>
      <span className="dim">
        {x.period ? <>{x.period.start} to {x.period.end} ({x.period.days} days){x.period.prev_start ? <> against {x.period.prev_start} to {x.period.prev_end}</> : null}. </> : null}
        {s?.synced_at ? `Synced ${ago(s.synced_at)}.` : "Not synced yet."}
        {s?.error && <> <b style={{ color: "var(--critical)" }}>Last sync failed: {s.error}</b></>}
        {x.detail_error && <> <b style={{ color: "var(--critical)" }}>The detail couldn't be fetched: {x.detail_error}</b></>}
      </span>
      <button className="btn primary" disabled={busy} onClick={sync}>{busy ? "Syncing…" : "Sync now"}</button>
    </div>
  );
  if (!x.period || !x.totals || !x.detail) return (
    <>{head}<div className="panel" data-reveal><p className="empty" style={{ padding: 12 }}>
      {x.period ? "This sync has no day-by-day totals yet. Press Sync now to fetch the detail." : "Press Sync now to fetch Search Console data."}</p></div></>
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
      <div className="grid g-2" style={{ gap: 16, marginTop: 16 }}>
        <DimTable title="Devices" rows={x.devices || []} names={DEVICE} />
        <DimTable title="Search type" rows={x.types || []} names={TYPE} />
        <DimTable title="Countries" rows={x.countries || []} names={COUNTRY} note="The top 15 by clicks." />
        <div className="panel" data-reveal>
          <div className="panel-head"><h2>Queries by position</h2></div>
          <div className="table-wrap flat" tabIndex={0} role="region" aria-label="Queries by position">
            <table><thead><tr><th>Average position</th><th className="num">Queries</th><th className="num">Before</th><th className="num">Clicks</th></tr></thead>
              <tbody>{(x.bands || []).map((b) => <tr key={b.band}><td>{b.band}</td><td className="num">{count(b.cur?.queries || 0)}</td>
                <td className="num">{count(b.prev?.queries || 0)}</td><td className="num">{count(b.cur?.clicks || 0)}</td></tr>)}</tbody></table>
          </div>
          <p className="basis">Each query counted once, at its average position over the period.</p>
        </div>
      </div>
      <Brand x={x} />
      <div className="grid g-2" style={{ gap: 16, marginTop: 16 }}>
        <Movers title="Queries gaining clicks" rows={x.movers?.queries_up || []} />
        <Movers title="Queries losing clicks" rows={x.movers?.queries_down || []} />
        <Movers title="Pages gaining clicks" rows={x.movers?.pages_up || []} page />
        <Movers title="Pages losing clicks" rows={x.movers?.pages_down || []} page />
      </div>
      <div className="row" style={{ marginTop: 10 }}><button className="btn" onClick={onQueries}>See every query</button></div>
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
    <div className="panel" data-reveal>
      <div className="panel-head"><h2>{label} day by day</h2>
        <div className="seg" role="group" aria-label="Measure">
          {METRICS.map(([k, l]) => <button key={k} aria-pressed={metric === k} onClick={() => setMetric(k)}>{l}</button>)}
        </div></div>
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
        <div className="table-wrap flat" tabIndex={0} role="region" aria-label={`${label} per day`}>
          <table><thead><tr><th>Day</th><th className="num">Clicks</th><th className="num">Impressions</th><th className="num">CTR</th><th className="num">Position</th></tr></thead>
            <tbody>{cur.map((r) => <tr key={r.day}><td>{r.day}</td><td className="num">{count(r.clicks)}</td><td className="num">{count(r.impressions)}</td>
              <td className="num">{(r.ctr * 100).toFixed(2)}%</td><td className="num">{r.position.toFixed(1)}</td></tr>)}</tbody></table>
        </div></details>
    </div>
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
    <div className="panel" data-reveal>
      <div className="panel-head"><h2>{title}</h2></div>
      {rows.length === 0 ? <p className="empty">No data for this period.</p> : (
        <div className="table-wrap flat" tabIndex={0} role="region" aria-label={title}>
          <table><thead><tr><th>{title === "Countries" ? "Country" : title === "Devices" ? "Device" : "Type"}</th><th className="num">Clicks</th>
            <th className="num">Change</th><th className="num">Share</th><th className="num">Position</th></tr></thead>
            <tbody>{rows.map((r) => <tr key={r.key}><td>{names[r.key] || r.key.toUpperCase()}</td>
              <td className="num">{count(r.clicks)}<span className="sub">{count(r.impressions)} impr.</span></td>
              <td className="num">{change(r.clicks, r.prev_clicks)}</td>
              <td className="num nowrap"><span className="gsc-share" aria-hidden="true"><i style={{ width: `${(r.clicks / total) * 100}%` }} /></span>{Math.round((r.clicks / total) * 100)}%</td>
              <td className="num">{r.position == null ? "–" : r.position.toFixed(1)}</td></tr>)}</tbody></table>
        </div>)}
      {note && <p className="basis">{note}</p>}
    </div>
  );
}

function Brand({ x }: { x: SearchOverview }) {
  if (!x.brand_terms?.length) return (
    <p className="basis">Add brand terms in Settings to split branded and other queries.</p>
  );
  const b = x.brand || {} as any;
  const row = (k: "branded" | "other", label: string) => {
    const c = b.cur?.[k] || { clicks: 0, impressions: 0, queries: 0 }, p = b.prev?.[k];
    return <tr key={k}><td>{label}</td><td className="num">{count(c.clicks)}</td><td className="num">{change(c.clicks, p ? p.clicks : null)}</td>
      <td className="num">{count(c.impressions)}</td><td className="num">{count(c.queries)}</td></tr>;
  };
  return (
    <div className="panel" data-reveal style={{ marginTop: 16 }}>
      <div className="panel-head"><h2>Branded and other queries</h2><span className="faint" style={{ fontSize: 13 }}>Brand terms: {x.brand_terms.join(", ")}</span></div>
      <div className="table-wrap flat" tabIndex={0} role="region" aria-label="Branded and other queries">
        <table><thead><tr><th>Queries</th><th className="num">Clicks</th><th className="num">Change</th><th className="num">Impressions</th><th className="num">Queries</th></tr></thead>
          <tbody>{row("branded", "Branded")}{row("other", "Other (non-branded)")}</tbody></table>
      </div>
    </div>
  );
}

function Movers({ title, rows, page }: { title: string; rows: Mover[]; page?: boolean }) {
  return (
    <div className="panel" data-reveal>
      <div className="panel-head"><h2>{title}</h2></div>
      {rows.length === 0 ? <p className="empty">None.</p> : (
        <div className="table-wrap flat" tabIndex={0} role="region" aria-label={title}>
          <table><thead><tr><th>{page ? "Page" : "Query"}</th><th className="num">Clicks</th><th className="num">Change</th><th className="num">Position</th></tr></thead>
            <tbody>{rows.map((r) => <tr key={r.key}>
              <td className="title">{page ? <a className="mono" href={`#/page?url=${encodeURIComponent(r.key)}`}>{path(r.key)}</a> : r.key}</td>
              <td className="num">{count(r.clicks)}<span className="sub">was {count(r.prev_clicks)}</span></td>
              <td className="num">{change(r.clicks, r.prev_clicks)}</td>
              <td className="num">{r.position == null ? "–" : r.position.toFixed(1)}{r.prev_position != null
                ? <span className="sub">was {r.prev_position.toFixed(1)}</span> : null}</td></tr>)}</tbody></table>
        </div>)}
    </div>
  );
}

function Sitemaps({ x }: { x: SearchOverview }) {
  const rows = x.sitemaps || [];
  return (
    <div className="panel" data-reveal style={{ marginTop: 16 }}>
      <div className="panel-head"><h2>Sitemaps in Search Console</h2></div>
      {rows.length === 0 ? <p className="empty">No sitemap submitted in Search Console (or the service account can't see them).</p> : (
        <div className="table-wrap flat" tabIndex={0} role="region" aria-label="Sitemaps in Search Console">
          <table><thead><tr><th>Sitemap</th><th className="num">URLs submitted</th><th className="num">Errors</th><th className="num">Warnings</th>
            <th>Last read by Google</th><th>Submitted</th></tr></thead>
            <tbody>{rows.map((r) => <tr key={r.path}>
              <td className="title"><span className="mono">{path(r.path)}</span>{(r.is_index || r.is_pending) &&
                <span className="sub">{[r.is_index && "sitemap index", r.is_pending && "waiting for Google"].filter(Boolean).join(" · ")}</span>}</td>
              <td className="num">{r.submitted == null ? "–" : count(r.submitted)}</td>
              <td className="num">{r.errors ? <b style={{ color: "var(--critical)" }}>{count(r.errors)}</b> : "0"}</td>
              <td className="num">{r.warnings ? <b style={{ color: "var(--medium)" }}>{count(r.warnings)}</b> : "0"}</td>
              <td>{r.last_downloaded ? ago(r.last_downloaded) : "Not yet"}</td><td>{r.last_submitted ? ago(r.last_submitted) : "–"}</td></tr>)}</tbody></table>
        </div>)}
      <p className="basis">Google no longer reports how many sitemap URLs are indexed; use Growth › All URLs and Ask Google for that.</p>
    </div>
  );
}

function path(u: string) {
  try { const x = new URL(u); return x.pathname + x.search; } catch { return u; }
}
