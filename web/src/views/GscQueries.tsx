import { Fragment, useEffect, useState } from "react";
import { api, type SearchQueryRow, type SearchQueryShow, type SearchQuerySort, type Site } from "../api";
import { ErrorBox, ago, count, useLoad } from "../ui";

/* Growth > All queries: every query Search Console reports for the synced period, with its change against the period
   before, how many pages it shows and the best one; open a row for its pages. */

const SHOW: [SearchQueryShow, string][] = [["all", "All"], ["top3", "Top 3"], ["page1", "Page 1"], ["striking", "Position 4–15"],
  ["page2", "Page 2"], ["rising", "Gaining clicks"], ["falling", "Losing clicks"], ["new", "New"], ["lost", "Gone"],
  ["branded", "Branded"], ["non_branded", "Non-branded"]];
const STEP = 50;

export function GscQueries({ site, onSetup }: { site: Site; onSetup: () => void }) {
  const [show, setShow] = useState<SearchQueryShow>("all");
  const [typed, setTyped] = useState("");
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<[SearchQuerySort, boolean]>(["clicks", true]);
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => { const t = window.setTimeout(() => { setQ(typed.trim()); setOffset(0); }, 300); return () => window.clearTimeout(t); }, [typed]);
  const p = { show, q, sort: sort[0], dir: (sort[1] ? "desc" : "asc") as "asc" | "desc" };
  const d = useLoad(() => api.searchQueries(site.id, { ...p, offset }), [site.id, show, q, sort[0], sort[1], offset]);
  if (d.error) return <ErrorBox text={d.error} onRetry={d.reload} />;
  const x = d.data;
  if (!x) return <p className="faint">Loading…</p>;
  if (!x.config.ready) return (
    <div className="panel" data-reveal>
      <p style={{ marginTop: 0 }}>Search Console isn't connected yet.</p>
      <button className="btn" onClick={onSetup}>Connect Search Console</button>
    </div>
  );
  const s = x.last_sync;
  const total = x.counts[show];
  const shown = SHOW.filter(([k]) => (k !== "branded" && k !== "non_branded") || x.brand_terms.length > 0)
    .filter(([k]) => x.detail || !["rising", "falling", "new", "lost"].includes(k));
  const head = (key: SearchQuerySort, label: string, num = true) => (
    <th className={num ? "num" : ""} aria-sort={sort[0] === key ? (sort[1] ? "descending" : "ascending") : "none"}>
      <button className="th-sort" onClick={() => { setSort([key, sort[0] === key ? !sort[1] : key !== "query" && key !== "position"]); setOffset(0); }}>
        {label}{sort[0] === key ? (sort[1] ? " ↓" : " ↑") : ""}</button>
    </th>
  );
  return (
    <>
      <div className="row gsc-sum" style={{ justifyContent: "space-between", marginBottom: 14, flexWrap: "wrap", gap: 10 }} data-reveal>
        <span className="dim">
          {s && s.end_date ? `Search Console: ${s.start_date} to ${s.end_date}, synced ${ago(s.synced_at)}.` : "Search Console: not synced yet."}{" "}
          <b>{count(x.counts.all)}</b> queries, <b>{count(x.counts.clicks)}</b> clicks.
          {!x.detail && " Sync again to compare with the period before."}
        </span>
        <a className="btn" href={api.searchQueriesCsv(site.id, p)} download>Download CSV</a>
      </div>
      <div className="row" style={{ flexWrap: "wrap", gap: 10, marginBottom: 12 }} data-reveal>
        <div className="seg gsc-show" role="group" aria-label="Show">
          {shown.map(([k, l]) => (
            <button key={k} aria-pressed={show === k} onClick={() => { setShow(k); setOffset(0); setOpen(null); }}>{l} · {count(x.counts[k])}</button>
          ))}
        </div>
        <label className="grid" style={{ gap: 4 }}><span className="sr-only">Find a query</span>
          <input className="search" type="search" placeholder="Words in the query" value={typed} onChange={(e) => setTyped(e.target.value)} /></label>
      </div>
      <div className="table-wrap" tabIndex={0} role="region" aria-label="Search Console queries" data-reveal>
        <table className="gsc-urls">
          <thead><tr>{head("query", "Query", false)}{head("clicks", "Clicks")}{x.detail && head("change", "Change")}{head("impressions", "Impressions")}
            {head("ctr", "CTR")}{head("position", "Position")}{head("pages", "Pages")}<th>Best page</th></tr></thead>
          <tbody>
            {x.rows.length === 0 && <tr><td colSpan={8} className="empty">No query matches.</td></tr>}
            {x.rows.map((r) => (
              <Fragment key={r.query}>
                <tr>
                  <td className="title">
                    {r.pages > 0
                      ? <button className="link-btn" aria-expanded={open === r.query} onClick={() => setOpen(open === r.query ? null : r.query)}>
                          {r.query}<span className="sr-only">: show its pages</span></button>
                      : r.query}
                    {(r.branded || r.new || r.lost) && <span className="sub">{[r.branded && "branded", r.new && "new this period", r.lost && "no impressions this period"].filter(Boolean).join(" · ")}</span>}
                  </td>
                  <td className="num">{count(r.clicks)}</td>
                  {x.detail && <td className="num">{changeText(r)}</td>}
                  <td className="num">{count(r.impressions)}</td>
                  <td className="num">{r.ctr == null ? "–" : `${(r.ctr * 100).toFixed(1)}%`}</td>
                  <td className="num">{r.position == null ? "–" : r.position.toFixed(1)}
                    {r.prev_position != null && r.position != null && <span className="sub">was {r.prev_position.toFixed(1)}</span>}</td>
                  <td className="num">{count(r.pages)}</td>
                  <td>{r.top_page ? <a className="mono" href={`#/page?url=${encodeURIComponent(r.top_page)}`}>{path(r.top_page)}</a> : <span className="faint">–</span>}</td>
                </tr>
                {open === r.query && <tr className="gsc-detail"><td colSpan={8}><QueryPages site={site} query={r.query} /></td></tr>}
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

function changeText(r: SearchQueryRow) {
  if (r.change == null) return <span className="faint">–</span>;
  if (r.prev_clicks == null) return <span className="faint">new</span>;
  if (r.change === 0) return <span className="faint">0</span>;
  return <b className={r.change > 0 ? "gsc-up" : "gsc-down"}>{r.change > 0 ? "+" : ""}{count(r.change)}</b>;
}

function QueryPages({ site, query }: { site: Site; query: string }) {
  const d = useLoad(() => api.searchQuery(site.id, query), [site.id, query]);
  if (d.error) return <ErrorBox text={d.error} onRetry={d.reload} />;
  const x = d.data;
  if (!x) return <p className="faint">Loading…</p>;
  return (
    <div className="gsc-one">
      <p className="dim" style={{ margin: "0 0 8px" }}>{x.pages.length === 1 ? "One page" : `${count(x.pages.length)} pages`} shown for “{query}”.
        {x.pages.filter((p) => p.position <= 20).length > 1 && " More than one ranks in the top 20: pick one to rank and point the others to it."}</p>
      <table>
        <thead><tr><th>Page</th><th className="num">Clicks</th><th className="num">Impressions</th><th className="num">CTR</th><th className="num">Position</th></tr></thead>
        <tbody>{x.pages.map((p) => (
          <tr key={p.page}><td><a className="mono" href={`#/page?url=${encodeURIComponent(p.page)}`}>{path(p.page)}</a></td>
            <td className="num">{count(p.clicks)}</td><td className="num">{count(p.impressions)}</td>
            <td className="num">{(p.ctr * 100).toFixed(1)}%</td><td className="num">{p.position.toFixed(1)}</td></tr>))}</tbody>
      </table>
    </div>
  );
}

function path(u: string) {
  try { const x = new URL(u); return x.pathname + x.search; } catch { return u; }
}
