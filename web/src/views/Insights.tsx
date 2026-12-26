import { useState, type ReactNode } from "react";
import { api, type Insights, type Site } from "../api";
import { go } from "../main";
import { useViewMotion } from "../motion";
import { CHECK_DELETED, DownloadMenu, ErrorBox, NOT_RECORDED, Sev, count, day, unrecordedLabel, useLoad, EvidenceBadge } from "../ui";
import { DataTable, EmptyState, HealthMeter, PageHeader, SegmentedControl, Skeleton, TrendPending, type Column } from "../components/ui";
import { cn } from "../lib/utils";

/* Insights (dashboard). Charts follow the data-viz method: one axis, thin marks, legend + direct labels, hover
   tooltip, a table view for every chart, ratings shown as words (never colour alone). Series colours come from
   --viz-new / --viz-done, validated for both themes. */

const RANGES: [number, string][] = [[6, "Last 6 checks"], [12, "Last 12"], [30, "Last 30"]];
/** The scoring formula's areas in its own order (qcv6-health-2.0: Technical 35, Links 25, Content 20, Performance 10, Security 10). */
export const DIM_ORDER = ["technical", "links", "content", "performance", "security"];
export const DIM_NAMES: Record<string, string> = { technical: "Technical", links: "Links", content: "Content", experience: "Experience",
  performance: "Performance", security: "Security" };
const RATING: Record<string, [string, string]> = { good: ["good", "Good"], "needs work": ["warn", "Needs work"], poor: ["bad", "Poor"] };

export function InsightsView({ site }: { site: Site; params: URLSearchParams }) {
  const [runs, setRuns] = useState(12);
  const d = useLoad(() => api.insights(site.id, runs), [site.id, runs]);
  const ref = useViewMotion<HTMLDivElement>([!!d.data]);
  const x = d.data;
  return (
    <div className="view" ref={ref}>
      <PageHeader title="Health & trends"
        lede={`How ${site.primary_host} and the team are trending, from the checks QC has run. Every number says what it's based on.`}
        actions={<><DownloadMenu siteId={site.id} />
          <SegmentedControl label="How many checks" value={String(runs)} onChange={(v) => setRuns(Number(v))}
            options={RANGES.map(([n, label]) => ({ value: String(n), label }))} /></>} />
      {d.error ? <ErrorBox text={d.error} onRetry={d.reload} />
        : !x ? <Skeleton lines={8} label="Loading health and trends…" />
        : x.runs_considered === 0 ? (
          <EmptyState title="No check has finished yet" action={<a className="btn primary" href="#/start">Start a check</a>}>
            Health and trends appear after the first check.</EmptyState>
        ) : <Body x={x} />}
    </div>
  );
}

function Body({ x }: { x: Insights }) {
  return (
    <>
      {x.headlines.length > 0 && (
        <div className="panel headlines" data-reveal>
          <p className="section-label">In short</p>
          <ul>{x.headlines.map((h) => <li key={h}>{h}</li>)}</ul>
        </div>
      )}
      <div className="grid g-2 mt-4">
        <Card title="Health over time" basis={x.score.basis}
          table={<SimpleTable head={["Check", "Date", "Score"]} rows={x.score.points.map((p) => [`#${p.run_id}`, day(p.at), Math.round(p.score)])} />}>
          <ScoreLine points={x.score.points} />
          {Object.values(x.score.dimension_change || {}).some((v) => v !== 0) && (
            <div className="dim-change"><span className="faint text-[12px]">Change since the first check:</span>
              {Object.entries(x.score.dimension_change!).filter(([, v]) => v !== 0).map(([k, v]) => (
                <span key={k} className="chip">{DIM_NAMES[k] || k} <b className={v > 0 ? "up" : v < 0 ? "down" : ""}>{v > 0 ? "+" : ""}{v}</b></span>
              ))}
            </div>
          )}
        </Card>
        <Card title="Fixes: new, confirmed, back again" basis={x.fix_flow.basis}
          table={<SimpleTable head={["Check", "Date", "New", "Confirmed fixed", "Back again"]}
            rows={x.fix_flow.runs.map((r) => [`#${r.run_id}`, day(r.at), r.new, r.verified, r.regressed])} />}>
          <FlowBars runs={x.fix_flow.runs} />
        </Card>
      </div>
      {x.score.points.length > 0 && <ScoreWhy x={x} />}
      <div className="grid g-3 mt-4">
        <div className="panel" data-reveal>
          <p className="section-label">Open now, by severity</p>
          <SeverityBars items={x.backlog.by_severity} />
          <p className="basis">{x.backlog.unowned ? `${count(x.backlog.unowned)} with no owner. ` : ""}{x.backlog.basis}</p>
        </div>
        <div className="panel" data-reveal>
          <p className="section-label">Time to confirm a fix</p>
          {x.time_to_verify.count ? (
            <>
              <div className="hero num">{span(x.time_to_verify.median_hours?.all ?? x.time_to_verify.median_days.all * 24)}</div>
              <p className="dim mt-1 mx-0 mb-2.5">median, from first found to confirmed by a check</p>
              <div className="facts">
                {(["critical", "high", "medium", "low"] as const).filter((s) => x.time_to_verify.median_days[s] != null).map((s) => (
                  <div className="fact" key={s}><b className="num">{span(x.time_to_verify.median_hours?.[s] ?? x.time_to_verify.median_days[s] * 24, true)}</b><span><Sev s={s} /></span></div>
                ))}
              </div>
            </>
          ) : <p className="empty py-4 px-0">Nothing confirmed yet. Mark a fix as fixed and the next check confirms it.</p>}
          <p className="basis">{x.time_to_verify.basis}</p>
        </div>
        <div className="panel" data-reveal>
          <p className="section-label">Real-browser visits, latest check</p>
          <Visits v={x.visits} />
        </div>
      </div>
      <Card title="Page types" basis={x.page_types.basis} className="mt-4">
        <PageTypes items={x.page_types.items} />
      </Card>
      <Card title="Speed and stability by page type" basis={x.vitals.basis} className="mt-4">
        {x.vitals.evidence_type && <p className="basis mt-0"><EvidenceBadge type={x.vitals.evidence_type} /> {x.vitals.evidence_source}</p>}
        <Vitals items={x.vitals.items} />
      </Card>
      <div className="grid g-2 mt-4">
        <Card title="What the pages answered" basis={x.crawl.basis}>
          <StatusMix mix={x.crawl.status_mix} />
          {x.crawl.pages_by_run.length > 1 && (
            <SimpleTable head={["Check", "Date", "Pages", "Minutes"]}
              rows={x.crawl.pages_by_run.slice(-6).reverse().map((r) => [`#${r.run_id}`, day(r.at), count(r.pages), r.minutes ?? "—"])} />
          )}
        </Card>
        <Card title="Who's looking after what" basis={x.owners.basis}>
          {x.owners.items.length ? (
            <SimpleTable head={["Owner", "Open", "Waiting", "Confirmed (30 d)"]}
              rows={x.owners.items.map((o) => [o.name, o.open, o.waiting, o.verified_30d])} />
          ) : <p className="empty">Nobody owns a fix yet. Give fixes an owner from the Fixes page.</p>}
        </Card>
      </div>
      <div className="grid g-2 mt-4">
        <Card title="Journeys" basis={x.journeys.basis}>
          {x.journeys.items.length ? (
            <SimpleTable head={["Journey", "Passed", "Typical time"]}
              rows={x.journeys.items.map((j) => [j.name, j.runs ? `${j.passed} of ${j.runs}` : "Not run yet", j.median_s != null ? `${j.median_s} s` : "—"])} />
          ) : <p className="empty">No journeys yet.</p>}
        </Card>
        <Card title="Came back after being fixed" basis={x.regressions.basis}>
          {x.regressions.items.length ? (
            <ul className="found">{x.regressions.items.map((r) => (
              <li key={r.id} className="regr"><Sev s={r.severity} /><a href={`#/fixes?fix=${r.id}`} className="text-inherit">{r.title}</a>
                <span className="faint num">{day(r.at)}</span></li>
            ))}</ul>
          ) : <p className="empty">Nothing has come back. Good.</p>}
        </Card>
      </div>
    </>
  );
}

function span(hours: number, short = false): ReactNode {
  if (hours < 1) return short ? "< 1 h" : <>&lt; 1<span> hour</span></>;
  if (hours < 48) { const h = Math.round(hours); return short ? `${h} h` : <>{h}<span> hour{h === 1 ? "" : "s"}</span></>; }
  const d = Math.round(hours / 24);
  return short ? `${d} d` : <>{d}<span> days</span></>;
}

/* Why the latest score is what it is: stored with the snapshot, from the same inputs as the score itself. One row per
   area in the fixed order: its weight, its score (number, with a 0–100 bar), the points it lost, and its three costliest open
   fixes; "+N more" lists the rest that were stored. Every number is the stored one: nothing is recomputed here. */
const SHOWN = 3;

function ScoreWhy({ x }: { x: Insights }) {
  const ex = x.score.explain, last = x.score.points[x.score.points.length - 1];
  const keys = ex ? [...DIM_ORDER.filter((k) => ex.dimensions[k]), ...Object.keys(ex.dimensions).filter((k) => !DIM_ORDER.includes(k))] : [];
  return (
    <section className="panel mt-4" data-reveal aria-labelledby="score-why">
      <div className="panel-head"><h2 id="score-why">What the score is made of</h2></div>
      {!ex || !keys.length ? (
        <p className="empty">The breakdown wasn't stored for check #{last.run_id} (made before QC kept it). The next check will have it.</p>
      ) : (
        <ul className="plain score-dims" aria-label="Health score by area and the fixes that cost the most points">
          {keys.map((k) => <DimRow key={k} name={DIM_NAMES[k] || k} d={ex.dimensions[k]} pagesTotal={ex.pages_total} />)}
        </ul>
      )}
      <p className="basis">Based on check #{last.run_id}, formula {last.formula}. Each area starts at 100 and loses 100 × severity weight × share of pages for every open fix in it; the health score is the weighted mean of the areas.</p>
    </section>
  );
}

type Dim = NonNullable<Insights["score"]["explain"]>["dimensions"][string];

function DimRow({ name, d, pagesTotal }: { name: string; d: Dim; pagesTotal: number }) {
  const [all, setAll] = useState(false);
  const listed = all ? d.top : d.top.slice(0, SHOWN);
  const more = Math.max(0, d.top.length - SHOWN) + d.other.fixes;
  return (
    <li className="score-dim">
      <div className="score-dim-head">
        <h3>{name}</h3>
        <span className="faint" title="This area's share of the health score">{Math.round(d.weight * 100)}% of the score</span>
        <HealthMeter score={d.score} className="score-dim-meter" />
        <span className="score-dim-lost">{d.fixes ? <>−<span className="num">{d.points_lost.toFixed(1)}</span> points{d.capped ? " (floored at 0)" : ""}</> : <span className="faint">no points lost</span>}</span>
      </div>
      {d.fixes === 0 ? <p className="faint m-0">Nothing open counts here.</p> : (
        <>
          <ol className="plain score-fixes" aria-label={`${name}: costliest open fixes`}>
            {listed.map((t, i) => <li key={t.fix_id ?? i}><Sev s={t.severity} /> {t.fix_id ? <a href={`#/fixes?fix=${t.fix_id}`} className="text-inherit">{t.title || t.rule}</a> : (t.title || t.rule)} <span className="faint">
              {count(t.pages_affected)} of {count(pagesTotal)} pages{t.fix_id ? ` (${t.counts ? (t.counts.count_method === "projected"
                ? `projected from ${count(t.counts.pages_found)}${t.counts.pages_checked !== null ? ` of ${count(t.counts.pages_checked)} checked` : ""}`
                : "measured") : unrecordedLabel(t.counts_status)})` : ""}, −{t.points.toFixed(1)}</span></li>)}
            {all && d.other.fixes > 0 && <li className="faint">{count(d.other.fixes)} more not listed, −{d.other.points.toFixed(1)} together</li>}
          </ol>
          {more > 0 && <button type="button" className="btn small quiet" aria-expanded={all} onClick={() => setAll(!all)}>{all ? "Show fewer" : `+${count(more)} more`}</button>}
        </>
      )}
    </li>
  );
}

function Card({ title, basis, table, children, className }: { title: string; basis: string; table?: ReactNode; children: ReactNode; className?: string }) {
  const [asTable, setAsTable] = useState(false);
  return (
    <div className={cn("panel", className)} data-reveal>
      <div className="panel-head">
        <h2>{title}</h2>
        {table && <button type="button" className="btn quiet small" aria-pressed={asTable} onClick={() => setAsTable(!asTable)}>{asTable ? "Show chart" : "Show as table"}</button>}
      </div>
      {asTable && table ? table : children}
      <p className="basis">Based on {basis}.</p>
    </div>
  );
}

function SimpleTable({ head, rows, label }: { head: string[]; rows: (string | number | null)[][]; label?: string }) {
  const cols: Column<(string | number | null)[]>[] = head.map((h, j) => ({ key: String(j), header: h, numeric: j > 0,
    className: j ? "nowrap" : "title nowrap", cell: (r) => (typeof r[j] === "number" ? count(r[j] as number) : r[j] ?? "—") }));
  return <DataTable caption={label || head.join(", ")} flat columns={cols} rows={rows} rowKey={(r) => rows.indexOf(r)} empty={{ title: "Nothing yet" }} />;
}

/* ---------- charts ---------- */
const W = 560, H = 200, PAD = { l: 34, r: 14, t: 14, b: 26 };

function Tip({ at, children }: { at: { x: number; y: number } | null; children: ReactNode }) {
  if (!at) return null;
  return <div className="viz-tip" role="status" style={{ left: `clamp(90px, ${(at.x / W) * 100}%, calc(100% - 90px))`, top: `${(at.y / H) * 100}%` }}>{children}</div>;
}

function ScoreLine({ points }: { points: Insights["score"]["points"] }) {
  const [hover, setHover] = useState<number | null>(null);
  if (points.length < 2) return <TrendPending figure={points.length ? `One check so far: health ${Math.round(points[0].score)}.` : undefined} />;
  const iw = W - PAD.l - PAD.r, ih = H - PAD.t - PAD.b;
  const lo = Math.max(0, Math.floor((Math.min(...points.map((p) => p.score)) - 5) / 10) * 10), hi = 100;
  const X = (i: number) => PAD.l + (i / (points.length - 1)) * iw;
  const Y = (v: number) => PAD.t + ih - ((v - lo) / (hi - lo)) * ih;
  const d = points.map((p, i) => `${i ? "L" : "M"}${X(i).toFixed(1)} ${Y(p.score).toFixed(1)}`).join(" ");
  const ticks = [lo, Math.round((lo + hi) / 2), hi];
  const h = hover != null ? points[hover] : null;
  const last = points[points.length - 1];
  return (
    <div className="viz" onMouseLeave={() => setHover(null)}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Health score from ${Math.round(points[0].score)} to ${Math.round(last.score)} over ${points.length} checks`}>
        {ticks.map((t) => <g key={t}><line x1={PAD.l} x2={W - PAD.r} y1={Y(t)} y2={Y(t)} className="grid-line" />
          <text x={PAD.l - 6} y={Y(t) + 4} textAnchor="end" className="axis">{count(t)}</text></g>)}
        <path d={d} fill="none" stroke="var(--viz-done)" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
        {h && <line x1={X(hover!)} x2={X(hover!)} y1={PAD.t} y2={PAD.t + ih} className="crosshair" />}
        {points.map((p, i) => (
          <circle key={p.run_id} cx={X(i)} cy={Y(p.score)} r={hover === i || i === points.length - 1 ? 4.5 : 0}
            fill="var(--viz-done)" stroke="var(--surface)" strokeWidth="2" />
        ))}
        <text x={X(points.length - 1) - 8} y={Y(last.score) - 10} textAnchor="end" className="label">{Math.round(last.score)}</text>
        <text x={PAD.l} y={H - 6} className="axis">{day(points[0].at)}</text>
        <text x={W - PAD.r} y={H - 6} textAnchor="end" className="axis">{day(last.at)}</text>
        {points.map((p, i) => (
          <rect key={`h${p.run_id}`} x={X(i) - iw / (points.length - 1) / 2} y={PAD.t} width={iw / (points.length - 1)} height={ih}
            fill="transparent" role="img" onMouseEnter={() => setHover(i)} onFocus={() => setHover(i)} tabIndex={0}
            aria-label={`Check ${p.run_id}, ${day(p.at)}: ${Math.round(p.score)}`} />
        ))}
      </svg>
      <Tip at={h ? { x: X(hover!), y: Y(h.score) } : null}>
        {h && <><b>Check #{h.run_id}</b> · {day(h.at)}<br />Health <b className="num">{Math.round(h.score)}</b></>}
      </Tip>
    </div>
  );
}

export function FlowBars({ runs }: { runs: Insights["fix_flow"]["runs"] }) {
  const [hover, setHover] = useState<number | null>(null);
  if (runs.length < 2) return <TrendPending figure={runs.length
    ? `One check so far: ${count(runs[0].new)} new, ${count(runs[0].verified)} confirmed fixed, ${count(runs[0].regressed)} back again.` : undefined} />;
  const iw = W - PAD.l - PAD.r, ih = H - PAD.t - PAD.b;
  const max = Math.max(1, ...runs.map((r) => Math.max(r.new, r.verified, r.regressed)));
  const nice = Math.ceil(max / 5) * 5;
  const slot = iw / runs.length, bw = Math.min(16, (slot - 10) / 3);
  const Y = (v: number) => PAD.t + ih - (v / nice) * ih;
  const bar = (x: number, v: number, cls: string) => {
    const y = Y(v), hgt = PAD.t + ih - y;
    if (v <= 0) return null;
    const r = Math.min(4, hgt);           // 4px rounded data-end, square at the baseline
    return <path className={cls} d={`M${x} ${PAD.t + ih} V${y + r} Q${x} ${y} ${x + r} ${y} H${x + bw - r} Q${x + bw} ${y} ${x + bw} ${y + r} V${PAD.t + ih} Z`} />;
  };
  const h = hover != null ? runs[hover] : null;
  const lastI = runs.length - 1;
  return (
    <div className="viz" onMouseLeave={() => setHover(null)}>
      <div className="legend"><span><i className="sw new" />New</span><span><i className="sw done" />Confirmed fixed</span><span><i className="sw back" />Back again</span></div>
      <svg viewBox={`0 0 ${W} ${H}`} role="img"
        aria-label={`New, confirmed and returning fixes per check. Latest: ${count(runs[lastI].new)} new, ${count(runs[lastI].verified)} confirmed, ${count(runs[lastI].regressed)} back again.`}>
        {[0, nice / 2, nice].map((t) => <g key={t}><line x1={PAD.l} x2={W - PAD.r} y1={Y(t)} y2={Y(t)} className="grid-line" />
          <text x={PAD.l - 6} y={Y(t) + 4} textAnchor="end" className="axis">{count(t)}</text></g>)}
        {runs.map((r, i) => {
          const x0 = PAD.l + i * slot + (slot - (bw * 3 + 4)) / 2;
          return (
            <g key={r.run_id} opacity={hover == null || hover === i ? 1 : 0.45}>
              {bar(x0, r.new, "m-new")}{bar(x0 + bw + 2, r.verified, "m-done")}{bar(x0 + 2 * (bw + 2), r.regressed, "m-back")}
              {(i === lastI || hover === i) && ([[r.new, 0], [r.verified, 1], [r.regressed, 2]] as const).map(([v, k]) => v > 0 &&
                <text key={k} x={x0 + k * (bw + 2) + bw / 2} y={Y(v) - 5} textAnchor="middle" className="label">{count(v)}</text>)}
              <rect x={PAD.l + i * slot} y={PAD.t} width={slot} height={ih} fill="transparent" role="img" tabIndex={0}
                onMouseEnter={() => setHover(i)} onFocus={() => setHover(i)}
                aria-label={`Check ${r.run_id}: ${count(r.new)} new, ${count(r.verified)} confirmed fixed, ${count(r.regressed)} back again`} />
            </g>
          );
        })}
        <line x1={PAD.l} x2={W - PAD.r} y1={PAD.t + ih} y2={PAD.t + ih} className="baseline" />
        <text x={PAD.l} y={H - 6} className="axis">{day(runs[0].at)}</text>
        <text x={W - PAD.r} y={H - 6} textAnchor="end" className="axis">{day(runs[lastI].at)}</text>
      </svg>
      <Tip at={h ? { x: PAD.l + hover! * slot + slot / 2, y: Y(Math.max(h.new, h.verified, h.regressed)) } : null}>
        {h && <><b>Check #{h.run_id}</b> · {day(h.at)}<br /><i className="sw new" />New <b className="num">{count(h.new)}</b><br />
          <i className="sw done" />Confirmed fixed <b className="num">{count(h.verified)}</b><br /><i className="sw back" />Back again <b className="num">{count(h.regressed)}</b></>}
      </Tip>
    </div>
  );
}

function SeverityBars({ items }: { items: Insights["backlog"]["by_severity"] }) {
  const max = Math.max(1, ...items.map((s) => s.open));
  return (
    <div className="hbars">
      {items.map((s) => (
        <div className="hbar" key={s.severity} title={`${count(s.open)} open, ${count(s.pages)} pages counted for the score${s.pages_projected ? ` (${count(s.pages_projected)} projected)` : ""}${s.pages_not_recorded ? ` (${count(s.pages_not_recorded)}: ${NOT_RECORDED})` : ""}${s.pages_check_deleted ? ` (${count(s.pages_check_deleted)}: ${CHECK_DELETED})` : ""}`}>
          <Sev s={s.severity} />
          <div className="track"><i className={`sev-${s.severity}`} style={{ width: `${(s.open / max) * 100}%` }} /></div>
          <b className="num">{count(s.open)}</b>
        </div>
      ))}
    </div>
  );
}

export function Visits({ v }: { v: Insights["visits"] }) {
  const ok = v.by_status.ok || 0, total = v.total || 0;
  if (!total) return <p className="empty py-4 px-0">No visits in the latest check.</p>;
  return (
    <>
      <div className="hero num">{Math.round((ok / total) * 100)}<span>% loaded fine</span></div>
      <div className="facts">
        <div className="fact"><b className="num">{ok}</b><span>loaded fine</span></div>
        <div className="fact"><b className="num">{v.by_status.failed || 0}</b><span>couldn't load</span></div>
        <div className="fact"><b className="num">{v.by_status.challenged || 0}</b><span>stopped by a bot check</span></div>
        <div className="fact"><b className="num">{v.by_status.skipped || 0}</b><span>skipped</span></div>
      </div>
      {v.reasons.length > 0 && <>
        <p className="section-label mt-3.5">Why visits failed</p>
        <ul className="reasons">{v.reasons.map((r) => <li key={r.reason}><span>{r.reason}</span><b className="num">{r.visits}</b></li>)}</ul>
      </>}
      <p className="basis">{v.basis}</p>
    </>
  );
}

type PageTypeRow = Insights["page_types"]["items"][number];
type VitalRow = Insights["vitals"]["items"][number];

function PageTypes({ items }: { items: PageTypeRow[] }) {
  if (!items.length) return <p className="empty">No page types yet.</p>;
  const max = Math.max(1, ...items.map((t) => t.pages));
  const cols: Column<PageTypeRow>[] = [
    { key: "name", header: "Page type", className: "title", sortValue: (t) => t.name, cell: (t) => t.name },
    { key: "pages", header: "Pages", sortValue: (t) => t.pages, cell: (t) => <><span className="inline-bar" aria-hidden="true"><i style={{ width: `${(t.pages / max) * 100}%` }} /></span><span className="num">{count(t.pages)}</span></> },
    { key: "open", header: "Open fixes", numeric: true, sortValue: (t) => t.open_fixes, cell: (t) => t.open_fixes },
    { key: "worst", header: "Worst", cell: (t) => (t.worst ? <Sev s={t.worst} /> : <span className="faint">None</span>) },
    { key: "visited", header: "Visited", numeric: true, sortValue: (t) => t.visited, cell: (t) => t.visited },
    { key: "trouble", header: "Visits with trouble", numeric: true, sortValue: (t) => t.trouble, cell: (t) => t.trouble },
  ];
  return <DataTable caption="Page types" flat columns={cols} rows={items} rowKey={(t) => t.template_id} onRowClick={() => go("fixes")}
    rowProps={() => ({ tabIndex: 0, onKeyDown: (e) => { if (e.key === "Enter") go("fixes"); } })} />;
}

export function Vitals({ items }: { items: VitalRow[] }) {
  if (!items.length) return <p className="empty">No real-browser visits in the latest check.</p>;
  const cell = (v: number | null, rating: string | null | undefined, unit: string) => v == null ? <span className="faint">—</span> : (
    <span className={`pill vital ${rating ? RATING[rating]?.[0] || "" : ""}`}>
      <span className="num">{unit === "" ? v : `${count(v)} ${unit}`}</span>{rating && <>{"\u00a0·\u00a0"}{RATING[rating]?.[1] || rating}</>}</span>
  );
  const cols: Column<VitalRow>[] = [
    { key: "name", header: "Page type", className: "title", cell: (v) => v.name },
    { key: "device", header: "Device", cell: (v) => (v.device === "mobile" ? "Mobile" : "Desktop") },
    { key: "visits", header: "Visits", numeric: true, cell: (v) => v.visits },
    { key: "lcp", header: "Main content shown", cell: (v) => cell(v.lcp, v.rating.lcp, "ms") },
    { key: "cls", header: "Layout shift", cell: (v) => cell(v.cls, v.rating.cls, "") },
    { key: "inp", header: "Reacts to a tap (estimate)", cell: (v) => cell(v.inp, v.rating.inp, "ms") },
    { key: "ttfb", header: "First byte", cell: (v) => cell(v.ttfb, v.rating.ttfb, "ms") },
  ];
  return <>
    <DataTable caption="Speed and stability by page type" flat columns={cols} rows={items} rowKey={(v) => `${v.template_id}-${v.device}`} />
    <p className="faint text-[12px] mb-0">Main content shown: Largest Contentful Paint. Layout shift: Cumulative Layout Shift. Reacts to a tap: Interaction to Next Paint, estimated from one scripted key press. First byte: Time to First Byte.</p>
  </>;
}

const STATUS_ORDER: [string, string, string][] = [["2xx", "Fine (2xx)", "good"], ["3xx", "Redirect (3xx)", "low"], ["4xx", "Not found / refused (4xx)", "high"],
  ["5xx", "Server error (5xx)", "critical"], ["no answer", "No answer", "ink"]];

function StatusMix({ mix }: { mix: Record<string, number> }) {
  const total = Object.values(mix).reduce((a, b) => a + b, 0);
  if (!total) return <p className="empty">No pages in the latest check.</p>;
  const parts = STATUS_ORDER.filter(([k]) => mix[k]);
  return (
    <>
      <div className="stack" role="img" aria-label={parts.map(([k, l]) => `${l}: ${mix[k]}`).join(", ")}>
        {parts.map(([k, l, c]) => <i key={k} className={`st-${c}`} style={{ flexGrow: mix[k] }} title={`${l}: ${count(mix[k])}`} />)}
      </div>
      <ul className="reasons">{parts.map(([k, l, c]) => (
        <li key={k}><span><i className={`sw st-${c}`} />{l}</span><b className="num">{count(mix[k])} <span className="faint">({Math.round((mix[k] / total) * 100)}%)</span></b></li>
      ))}</ul>
    </>
  );
}
