import { Fragment, useEffect, useState } from "react";
import { api, type SearchUrlRow, type SearchUrlShow, type SearchUrlSort, type Site } from "../api";
import { ErrorBox, ago, count, useLoad } from "../ui";

/* Growth > All URLs: the Search Console detail for every URL. Each page of the latest check and each page Search
   Console knows, with clicks, impressions, CTR, position, how many queries and the top one; open a row for its queries. */

const SHOW: [SearchUrlShow, string][] = [["all", "All URLs"], ["search", "In search"], ["no_search", "Crawled, no search data"],
  ["not_crawled", "Not in the check"], ["not_ok", "In search, not 200"]];
const STEP = 50;

export function GscUrls({ site, onSetup }: { site: Site; onSetup: () => void }) {
  const [show, setShow] = useState<SearchUrlShow>("all");
  const [typed, setTyped] = useState("");
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<[SearchUrlSort, boolean]>(["clicks", true]);
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => { const t = window.setTimeout(() => { setQ(typed.trim()); setOffset(0); }, 300); return () => window.clearTimeout(t); }, [typed]);
  const p = { show, q, sort: sort[0], dir: (sort[1] ? "desc" : "asc") as "asc" | "desc" };
  const d = useLoad(() => api.searchUrls(site.id, { ...p, offset }), [site.id, show, q, sort[0], sort[1], offset]);
  if (d.error) return <ErrorBox text={d.error} onRetry={d.reload} />;
  const x = d.data;
  if (!x) return <p className="faint">Loading…</p>;
  const s = x.last_sync;
  const total = x.counts[show];
  const head = (key: SearchUrlSort, label: string, num = true) => (
    <th className={num ? "num" : ""} aria-sort={sort[0] === key ? (sort[1] ? "descending" : "ascending") : "none"}>
      <button className="th-sort" onClick={() => { setSort([key, sort[0] === key ? !sort[1] : key !== "url" && key !== "position"]); setOffset(0); }}>
        {label}{sort[0] === key ? (sort[1] ? " ↓" : " ↑") : ""}</button>
    </th>
  );
  return (
    <>
      {!x.config.ready && (
        <div className="panel" data-reveal style={{ marginBottom: 16 }}>
          <p style={{ margin: 0 }}>Search Console isn't connected, so every URL below shows no search data yet. </p>
          <button className="btn" style={{ marginTop: 10 }} onClick={onSetup}>Connect Search Console</button>
        </div>
      )}
      <div className="row gsc-sum" style={{ justifyContent: "space-between", marginBottom: 14, flexWrap: "wrap", gap: 10 }} data-reveal>
        <span className="dim">
          {s && s.end_date ? `Search Console: ${s.start_date} to ${s.end_date}, synced ${ago(s.synced_at)}.` : "Search Console: not synced yet."}{" "}
          {x.run_id ? `Pages from check ${x.run_id}${x.run_at ? `, ${ago(x.run_at)}` : ""}.` : "No finished check yet."}{" "}
          <b>{count(x.counts.clicks)}</b> clicks, <b>{count(x.counts.impressions)}</b> impressions.
        </span>
        <a className="btn" href={api.searchUrlsCsv(site.id, p)} download>Download CSV</a>
      </div>
      <div className="row" style={{ flexWrap: "wrap", gap: 10, marginBottom: 12 }} data-reveal>
        <div className="seg" role="group" aria-label="Show">
          {SHOW.map(([k, l]) => (
            <button key={k} aria-pressed={show === k} onClick={() => { setShow(k); setOffset(0); setOpen(null); }}>{l} · {count(x.counts[k])}</button>
          ))}
        </div>
        <label className="grid" style={{ gap: 4 }}><span className="sr-only">Find a URL</span>
          <input className="search" type="search" placeholder="Address or title" value={typed} onChange={(e) => setTyped(e.target.value)} /></label>
      </div>
      <div className="table-wrap" tabIndex={0} role="region" aria-label="Search Console by URL" data-reveal>
        <table className="gsc-urls">
          <thead><tr>{head("url", "URL", false)}{head("status", "Status")}{head("clicks", "Clicks")}{head("impressions", "Impressions")}
            {head("ctr", "CTR")}{head("position", "Position")}{head("queries", "Queries")}<th>Top query</th></tr></thead>
          <tbody>
            {x.rows.length === 0 && <tr><td colSpan={8} className="empty">No URL matches.</td></tr>}
            {x.rows.map((r) => (
              <Fragment key={r.url}>
                <tr>
                  <td className="title">
                    {r.queries > 0
                      ? <button className="link-btn" aria-expanded={open === r.url} onClick={() => setOpen(open === r.url ? null : r.url)}>
                          <span className="mono">{path(r.url)}</span><span className="sr-only">: show its queries</span></button>
                      : <span className="mono">{path(r.url)}</span>}
                    <span className="sub">{r.title || (r.crawled ? "No title" : "Not in the check")}
                      {r.noindex ? " · noindex" : ""} · <a href={`#/page?url=${encodeURIComponent(r.url)}`}>Page detail</a></span>
                  </td>
                  <td className="num">{statusText(r)}</td>
                  <td className="num">{count(r.clicks)}</td>
                  <td className="num">{count(r.impressions)}</td>
                  <td className="num">{r.ctr == null ? "–" : `${(r.ctr * 100).toFixed(1)}%`}</td>
                  <td className="num">{r.position == null ? "–" : r.position.toFixed(1)}</td>
                  <td className="num">{count(r.queries)}</td>
                  <td>{r.top_query || <span className="faint">–</span>}</td>
                </tr>
                {open === r.url && <tr className="gsc-detail"><td colSpan={8}><UrlQueries site={site} url={r.url} /></td></tr>}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
      <div className="row" style={{ justifyContent: "space-between", marginTop: 12, flexWrap: "wrap", gap: 10 }}>
        <span className="basis" style={{ margin: 0 }}>{x.basis}</span>
        {total > STEP && <span className="row">
          <button className="btn" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - STEP))}>Previous</button>
          <span className="dim">{count(offset + 1)}–{count(Math.min(offset + STEP, total))} of {count(total)}</span>
          <button className="btn" disabled={offset + STEP >= total} onClick={() => setOffset(offset + STEP)}>Next</button></span>}
      </div>
    </>
  );
}

function UrlQueries({ site, url }: { site: Site; url: string }) {
  const d = useLoad(() => api.searchUrl(site.id, url), [site.id, url]);
  if (d.error) return <ErrorBox text={d.error} onRetry={d.reload} />;
  const x = d.data;
  if (!x) return <p className="faint">Loading…</p>;
  const clicks = x.days.map((v) => v.clicks);
  return (
    <div className="gsc-one">
      {x.days.length > 1 && <DayBars days={x.days} />}
      <p className="dim" style={{ margin: "0 0 8px" }}>
        {x.total_queries > x.queries.length ? `The top ${x.queries.length} of ${count(x.total_queries)} queries` : `${count(x.total_queries)} ${x.total_queries === 1 ? "query" : "queries"}`}
        {clicks.length ? `, ${count(clicks.reduce((a, b) => a + b, 0))} clicks over ${clicks.length} days` : ""}.</p>
      <table>
        <thead><tr><th>Query</th><th className="num">Clicks</th><th className="num">Impressions</th><th className="num">CTR</th><th className="num">Position</th></tr></thead>
        <tbody>{x.queries.map((q) => (
          <tr key={q.query}><td>{q.query}</td><td className="num">{count(q.clicks)}</td><td className="num">{count(q.impressions)}</td>
            <td className="num">{(q.ctr * 100).toFixed(1)}%</td><td className="num">{q.position.toFixed(1)}</td></tr>))}</tbody>
      </table>
    </div>
  );
}

/* Clicks day by day: one bar a day, the tallest day full height. */
function DayBars({ days }: { days: { day: string; clicks: number }[] }) {
  const max = Math.max(1, ...days.map((d) => d.clicks));
  const w = 300 / days.length;
  return (
    <svg className="gsc-bars" viewBox="0 0 300 48" preserveAspectRatio="none" role="img"
      aria-label={`Clicks per day from ${days[0].day} to ${days[days.length - 1].day}, most ${count(max)} in a day`}>
      {days.map((d, i) => { const h = Math.max(1, (d.clicks / max) * 46);
        return <rect key={d.day} x={i * w + w * 0.15} y={48 - h} width={w * 0.7} height={h} fill="var(--measure)" />; })}
    </svg>
  );
}

function statusText(r: SearchUrlRow) {
  if (!r.crawled) return <span className="faint">–</span>;
  if (r.http_status == null) return <span className="faint">no answer</span>;
  return r.http_status === 200 ? "200" : <b style={{ color: "var(--critical)" }}>{r.http_status}</b>;
}

function path(u: string) {
  try { const x = new URL(u); return x.pathname + x.search; } catch { return u; }
}
