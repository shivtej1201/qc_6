import { useEffect, useRef, useState } from "react";
import { api, type Insights, type Run, type Site, type TodayCard } from "../api";
import { go } from "../main";
import { countTo, useViewMotion } from "../motion";
import { ErrorBox, Icon, Spark, ago, copyText, count, runKind, useLoad, useToast } from "../ui";
import { DIM_NAMES, DIM_ORDER, FlowBars } from "./Insights";
import { PageHeader, RunStatusBadge } from "../components/ui";
import { SpotCheckButton } from "./SpotCheck";

const CARD_ICON: Record<string, [string, boolean]> = {
  regressed: ["up", true], journey: ["journey", true], access: ["shield", false], unassigned: ["fix", false],
};

export function TodayView({ site }: { site: Site; params: URLSearchParams }) {
  const t = useLoad(() => api.today(site.id), [site.id]);
  const ref = useViewMotion<HTMLDivElement>([!!t.data]);
  const toast = useToast();
  const [starting, setStarting] = useState(false);

  if (t.error) return <ErrorBox text={t.error} onRetry={t.reload} />;
  if (!t.data) return <p className="faint">Loading…</p>;
  const d = t.data;
  const running = d.last_run && ["queued", "running", "pausing", "paused", "cancelling"].includes(d.last_run.status);
  const changedTpl: any[] = d.last_run?.summary?.templates_changed || [];
  const change = d.kpis.score_change == null ? null : Math.round(d.kpis.score_change);

  const act = async (c: TodayCard) => {
    if (c.kind === "journey") go("journeys", { run: c.journey_run_id ?? "" });
    else if (c.kind === "access") {
      const a = await api.access(site.id).catch(() => null);
      const ok = a && (await copyText(a.rules.akamai));
      toast(ok ? "Rule copied. Send it to your CDN team." : a ? `Ask your CDN team to allow requests with the header ${a.header}: ${a.token}` : "Couldn't load the allow rule.");
    } else if (c.fix_id) go("fixes", { fix: c.fix_id });
  };
  const start = async () => {
    setStarting(true);
    try {
      const r = await api.startRun(site.id, "full");
      toast("Check started. You can watch it live.");
      go("live", { run: r.run_id });
    } catch (e: any) { toast(e.detail || e.message); setStarting(false); }
  };

  return (
    <div className="view" ref={ref}>
      <PageHeader title="Command Center" lede={`${d.greeting}. ${d.lede}`}
        actions={running ? <button className="btn primary" onClick={() => go("live", { run: d.last_run!.id })}><Icon name="live" />{d.last_run!.status === "paused" ? "Resume the check" : "Watch the check"}</button>
          : <><SpotCheckButton site={site} /><button className="btn primary" disabled={starting} onClick={start}><Icon name="play" />Check the site now</button></>} />
      <div className="kpi-strip" data-reveal>
        <div className="kpi kpi-main">
          <span className="kpi-label">Site health</span>
          <span className="kpi-value"><b className="num">{d.score == null ? "—" : d.score.toFixed(0)}</b><small>/ 100</small></span>
          <span className={`kpi-sub ${change != null && change < 0 ? "down" : change ? "up" : ""}`}>{change == null ? "no earlier check to compare"
            : change === 0 ? "same as the check before" : `${change > 0 ? "up" : "down"} ${Math.abs(change)} since the check before`}</span>
          <Dimensions site={site} />
        </div>
        <Kpi label="Open fixes" value={d.fixes.open} sub={d.kpis.open_by_severity.critical + d.kpis.open_by_severity.high > 0
          ? `${d.kpis.open_by_severity.critical} critical, ${d.kpis.open_by_severity.high} high` : "none critical or high"}
          tone={d.kpis.open_by_severity.critical ? "down" : undefined} onClick={() => go("fixes")} />
        <Kpi label="Pages checked" value={d.kpis.pages} sub={d.kpis.visited ? `${count(d.kpis.visited)} visited in a real browser` : "in the last check"} onClick={() => go("pages")} />
        <Kpi label="Journeys passing" value={d.kpis.journeys.total ? d.kpis.journeys.passed : null}
          suffix={d.kpis.journeys.total ? ` of ${d.kpis.journeys.total}` : ""} sub={d.kpis.journeys.total ? "last run of each" : "none set up yet"}
          tone={d.kpis.journeys.passed < d.kpis.journeys.total ? "down" : undefined} onClick={() => go("journeys")} />
        <Kpi label="Confirmed fixed" value={d.fixes.verified} sub={`${count(d.fixes.waiting)} waiting for the next check`} onClick={() => go("fixes", { view: "verified" })} />
      </div>
      <div className="grid g-main">
        <div className="grid">
          <div className="panel" data-reveal>
            <p className="section-label">Needs you</p>
            {d.cards.length === 0 && changedTpl.length === 0 && (
              <div className="all-clear"><Icon name="fix" /><div><h3>All clear</h3><p>Nothing needs you right now. We'll keep checking.</p></div></div>
            )}
            {changedTpl.slice(0, 2).map((t) => (
              <div className="need" key={`v${t.template_id}`}>
                <div className="icon"><Icon name="page" /></div>
                <div><h3>{t.template} look different since the last check</h3>
                  <p>{Math.round(t.changed * 100)}% of the page changed on the {t.pages_compared} pages compared. If that wasn't a planned release, have a look.</p></div>
                <button className="btn" onClick={() => go("fixes")}>See fixes</button>
              </div>
            ))}
            {d.cards.map((c, i) => {
              const [icon, alert] = CARD_ICON[c.kind] || ["fix", false];
              return (
                <div className="need" key={i}>
                  <div className={`icon ${alert ? "alert" : ""}`}><Icon name={icon} /></div>
                  <div><h3>{c.title}</h3><p>{c.text}</p></div>
                  <button className={`btn ${i === 0 ? "primary" : ""}`} onClick={() => act(c)}>{c.action}</button>
                </div>
              );
            })}
          </div>
          <div className="panel" data-reveal>
            <div className="panel-head"><h2>Fixes over the last checks</h2>
              <button className="btn quiet small" onClick={() => go("insights")}>Health &amp; trends</button></div>
            {d.flow.length >= 2 ? <FlowBars runs={d.flow} /> : <p className="empty">The trend appears after the next check.</p>}
          </div>
        </div>
        <div className="grid">
          <LatestCheck run={d.last_run} />
          <TopOpportunities site={site} />
          <div className="panel" data-reveal>
            <p className="section-label">What we checked</p>
            <p className="m-0!">{d.checked}</p>
          </div>
        </div>
      </div>
    </div>
  );
}

/* The five score areas in their fixed order, read from the stored breakdown of the latest check (never recomputed here). */

export function dimensionsOf(x: Insights | null | undefined): { key: string; name: string; score: number; weight: number | null }[] {
  if (!x) return [];
  const ex = x.score.explain?.dimensions, last = x.score.points[x.score.points.length - 1]?.dimensions;
  return DIM_ORDER.flatMap((k) => {
    const score = ex?.[k]?.score ?? last?.[k];
    return score == null ? [] : [{ key: k, name: DIM_NAMES[k] || k, score, weight: ex?.[k]?.weight ?? null }];
  });
}

function Dimensions({ site }: { site: Site }) {
  const x = useLoad(() => api.insights(site.id, 2).catch(() => null), [site.id]);
  const dims = dimensionsOf(x.data);
  if (!dims.length) return null;
  return (
    <ul className="dims plain" aria-label="Health by area">
      {dims.map((m) => (
        <li className="dim-row" key={m.key}>
          <span className="dim-name">{m.name}</span>
          <span><b>{Math.round(m.score)}</b>{m.weight != null && <span className="faint dim-weight" title="This area's share of the health score"> · {Math.round(m.weight * 100)}%</span>}</span>
          <span className="dim-bar" aria-hidden="true"><i style={{ width: `${Math.max(0, Math.min(100, m.score))}%` }} /></span>
        </li>))}
    </ul>
  );
}

function Kpi({ label, value, sub, suffix = "", tone, format = (n: number) => count(Math.round(n)), onClick, spark }: {
  label: string; value: number | null | undefined; sub: string; suffix?: string; tone?: "up" | "down"; format?: (n: number) => string;
  onClick?: () => void; spark?: number[] }) {
  const ref = useRef<HTMLElement>(null);
  useEffect(() => { if (value != null) countTo(ref.current, value, format); }, [value]);
  return (
    <button className="kpi" onClick={onClick}>
      <span className="kpi-label">{label}</span>
      <span className="kpi-value"><b ref={ref} className="num">{value == null ? "—" : format(value)}</b>{suffix && <small>{suffix}</small>}</span>
      <span className={`kpi-sub ${tone || ""}`}>{sub}</span>
      {spark && spark.length > 1 && <span className="kpi-spark"><Spark values={spark} /></span>}
    </button>
  );
}

/* The latest check of this site, from the same payload (today.last_run): what it was, where it stands, how far it got. */
function LatestCheck({ run }: { run: Run | null }) {
  if (!run) return (
    <div className="panel" data-reveal>
      <h2 className="section-label">Latest check</h2>
      <p className="m-0!">No check yet. <a href="#/start">Start one</a> to see this site's pages, problems and health score.</p>
    </div>
  );
  const p = run.progress || {};
  const pages = run.summary?.pages ?? p.pages_done;
  const total = p.pages_total;
  const live = ["queued", "running", "pausing", "paused", "cancelling"].includes(run.status);
  return (
    <div className="panel" data-reveal>
      <div className="panel-head"><h2 className="section-label m-0!">Latest check</h2>
        <a className="btn quiet small" href={`#/live?run=${run.id}`}>{live ? "Watch it" : "Open it"}</a></div>
      <dl className="last-check">
        <div><dt>Check</dt><dd>#{run.id} · {runKind(run)}</dd></div>
        <div><dt>Status</dt><dd><RunStatusBadge status={run.status} /></dd></div>
        <div><dt>{live ? "Started" : "Finished"}</dt><dd>{live ? (run.started_at ? ago(run.started_at) : "Waiting to start") : ago(run.finished_at || run.created_at)}</dd></div>
        <div><dt>Pages</dt><dd className="num">{pages == null ? "—" : live && total ? `${count(pages)} of ${count(total)}` : count(pages)}</dd></div>
        {run.status === "failed" && run.error && <div><dt>Why it stopped</dt><dd>{run.error}</dd></div>}
      </dl>
    </div>
  );
}

function TopOpportunities({ site }: { site: Site }) {
  const o = useLoad(() => api.opportunities(site.id, "", 3).catch(() => null), [site.id]);
  const top = (o.data?.pages || []).filter((p) => p.bucket !== "monitor");
  if (!top.length) return null;
  return (
    <div className="panel" data-reveal>
      <div className="panel-head"><p className="section-label m-0!">Worth doing first</p>
        <button className="btn quiet" onClick={() => go("growth")}>All opportunities</button></div>
      <ul className="opp-list">{top.map((p) => <li key={p.url}><b className="num">{p.score.toFixed(0)}</b>
        <span><a className="mono" href={`#/page?url=${encodeURIComponent(p.url)}`}>{(() => { try { return new URL(p.url).pathname; } catch { return p.url; } })()}</a>
        <span className="faint">{o.data?.buckets.find((b) => b.id === p.bucket)?.label}</span></span></li>)}</ul>
    </div>
  );
}
