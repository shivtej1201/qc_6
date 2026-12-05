import { useMemo, useState, type ReactNode } from "react";
import { api, type Site } from "../api";
import { count } from "../ui";

/* HTML inspector: 11 tabs of what QC reads from one page's HTML (qc6/inspector.py). Uses the HTML a check saved;
   otherwise fetches the page once when asked. Everything is shown as text: nothing from the page runs here. */

const TABS: [string, string][] = [
  ["overview", "Overview"], ["head", "Head & meta"], ["indexing", "Indexing"], ["headings", "Headings"], ["links", "Links"],
  ["images", "Images"], ["scripts", "Scripts"], ["styles", "Styles"], ["structured_data", "Structured data"],
  ["social", "Social"], ["raw", "Raw HTML"],
];
const SEV_ORDER: Record<string, number> = { critical: 0, high: 1, medium: 2, low: 3 };
const LIMIT = 300;

function yes(v: any) { return v ? "yes" : "—"; }
function kb(n?: number | null) { return n == null ? "—" : n === 0 ? "0 KB" : n >= 1024 * 1024 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`; }

function Table({ cols, rows, empty }: { cols: string[]; rows: ReactNode[][]; empty: string }) {
  const [all, setAll] = useState(false);
  if (!rows.length) return <p className="empty">{empty}</p>;
  const shown = all ? rows : rows.slice(0, LIMIT);
  return (
    <>
      <div className="table-wrap insp-table">
        <table>
          <thead><tr>{cols.map((c) => <th key={c}>{c}</th>)}</tr></thead>
          <tbody>{shown.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
        </table>
      </div>
      {rows.length > shown.length && <button className="btn small quiet" onClick={() => setAll(true)}>Show all {count(rows.length)}</button>}
    </>
  );
}

function Url({ u }: { u: string }) { return <span className="mono insp-url">{u || "—"}</span>; }
function St({ s }: { s?: number | null }) {
  if (s == null) return <span className="faint">not checked</span>;
  return <span className={`pill ${s >= 400 ? "bad" : s >= 300 ? "warn" : "good"}`}>{s}</span>;
}

function Problems({ items, tab }: { items: any[]; tab?: string }) {
  const list = (tab ? items.filter((p) => p.tab === tab) : items).slice().sort((a, b) => (SEV_ORDER[a.severity] ?? 9) - (SEV_ORDER[b.severity] ?? 9));
  if (!list.length) return tab ? null : <p className="good-note">Nothing to report on this page.</p>;
  return <ul className="insp-problems">{list.map((p, i) => <li key={i} className={`sev-${p.severity}`}><b>{p.severity}</b> {p.text}</li>)}</ul>;
}

function Raw({ html, headers, truncated, runId, url, saved }: { html: string; headers: Record<string, string>; truncated: boolean; runId: number | null; url: string; saved: boolean }) {
  const [find, setFind] = useState("");
  const lines = useMemo(() => html.split("\n"), [html]);
  const shown = lines.slice(0, 4000);
  const f = find.trim().toLowerCase();
  const hits = f ? shown.reduce((n, l) => n + (l.toLowerCase().includes(f) ? 1 : 0), 0) : 0;
  return (
    <>
      {Object.keys(headers).length > 0 && (
        <details className="insp-headers"><summary>Response headers ({Object.keys(headers).length})</summary>
          <dl className="kv">{Object.entries(headers).map(([k, v]) => <div key={k} style={{ display: "contents" }}><dt className="mono">{k}</dt><dd className="mono">{v}</dd></div>)}</dl>
        </details>
      )}
      <div className="row" style={{ marginBottom: 8, flexWrap: "wrap" }}>
        <label className="sr-only" htmlFor="insp-find">Find in the HTML</label>
        <input id="insp-find" className="search" type="search" placeholder="Find in the HTML (e.g. canonical, robots, ld+json)" value={find} onChange={(e) => setFind(e.target.value)} />
        {f && <span className="faint" role="status">{hits} line{hits === 1 ? "" : "s"}</span>}
        {saved && runId != null && <a className="btn small" href={`/api/v2/runs/${runId}/html?${new URLSearchParams({ url, download: "true" })}`} download>Download</a>}
      </div>
      <ol className="code" tabIndex={0} aria-label="Page HTML">
        {shown.map((l, i) => <li key={i} className={f && l.toLowerCase().includes(f) ? "hit" : ""}>{l || " "}</li>)}
      </ol>
      {(lines.length > shown.length || truncated) && <p className="faint" style={{ fontSize: 13 }}>Showing the first {count(shown.length)} lines{truncated ? " of the first 2 MB" : ` of ${count(lines.length)}`}.</p>}
    </>
  );
}

const WKINDS: [string, string][] = [["image", "Images"], ["js", "JavaScript"], ["css", "CSS"], ["font", "Fonts"], ["html", "HTML"]];

/* Bytes the page makes a visitor download, from the last check (qc6/page_weight.py). */
function Weight({ w }: { w: any }) {
  const total = Math.max(1, w.total || 0);
  return (
    <div className="insp-weight">
      <p className="section-label" style={{ marginTop: 14 }}>Page weight (last check): {kb(w.total)} in {count(w.requests)} {w.requests === 1 ? "file" : "files"}
        {w.unknown ? <span className="faint"> · {count(w.unknown)} of unknown size</span> : null}</p>
      <div className="weight-bar" role="img" aria-label={WKINDS.filter(([k]) => w[k]).map(([k, l]) => `${l} ${kb(w[k])}`).join(", ")}>
        {WKINDS.map(([k]) => w[k] ? <i key={k} className={`wk-${k}`} style={{ width: `${(100 * w[k]) / total}%` }} /> : null)}
      </div>
      <ul className="weight-legend">{WKINDS.filter(([k]) => w[k]).map(([k, l]) => <li key={k}><i className={`wk-${k}`} aria-hidden="true" />{l} <b>{kb(w[k])}</b></li>)}
        {w.third_party ? <li>third-party <b>{kb(w.third_party)}</b></li> : null}</ul>
      {w.heaviest?.length > 0 && <Table cols={["Heaviest files", "Kind", "Size"]} empty=""
        rows={w.heaviest.map((h: any) => [<Url u={h.url} />, h.kind, kb(h.bytes)])} />}
    </div>
  );
}

export function Inspector({ site, url }: { site: Site; url: string }) {
  const [d, setD] = useState<any>(null);
  const [tab, setTab] = useState("overview");
  const [state, setState] = useState<{ loading?: boolean; err?: string; needLive?: boolean }>({});
  const load = async (live: boolean) => {
    setState({ loading: true });
    try { setD(await api.inspect(site.id, url, live)); setState({}); }
    catch (e: any) {
      if (e.status === 409) setState({ needLive: true, err: e.detail });
      else setState({ err: e.detail ? `${e.title}. ${e.detail}` : e.title || e.message });
    }
  };
  const o = d?.overview;
  const byTab: Record<string, number> = o?.by_tab || {};

  const panel = (): ReactNode => {
    if (!d) return null;
    switch (tab) {
      case "overview": return (<>
        <dl className="kv insp-kv">
          <dt>Status</dt><dd><St s={o.status} /> {o.final_url !== o.url && <>→ <Url u={o.final_url} /></>}</dd>
          {o.redirects.length > 0 && (<><dt>Redirects</dt><dd>{o.redirects.map((r: any, i: number) => <div key={i}><St s={r.status} /> <Url u={r.url} /></div>)}</dd></>)}
          <dt>Answer time</dt><dd>{o.ms == null ? "— (saved copy)" : `${Math.round(o.ms)} ms`}</dd>
          <dt>HTML size</dt><dd>{kb(o.bytes)}</dd>
          <dt>Read from</dt><dd>{o.source}</dd>
          <dt>On the page</dt><dd>{count(o.counts.internal)} internal and {count(o.counts.external)} external links, {count(o.counts.images)} images,
            {" "}{count(o.counts.scripts)} scripts ({count(o.counts.third_party_hosts)} third-party hosts), {count(o.counts.stylesheets)} stylesheets,
            {" "}{count(o.counts.jsonld_blocks)} JSON-LD blocks, {count(o.counts.words)} words</dd>
          {Object.entries(o.key_headers).map(([k, v]) => <div key={k} style={{ display: "contents" }}><dt className="mono">{k}</dt><dd className="mono insp-url">{String(v)}</dd></div>)}
        </dl>
        {o.weight && <Weight w={o.weight} />}
        <p className="section-label" style={{ marginTop: 14 }}>Everything found ({o.problems.length})</p>
        <Problems items={o.problems} />
      </>);
      case "head": { const h = d.head; return (<>
        <Problems items={o.problems} tab="head" />
        <dl className="kv insp-kv">
          <dt>Title</dt><dd>{h.title || "—"} <span className="faint">({h.title_length} characters{h.snippet ? `, ${h.snippet.title_px} of ${h.snippet.title_max_px} px` : ""})</span></dd>
          <dt>Description</dt><dd>{h.description || "—"} <span className="faint">({h.description_length} characters{h.snippet ? `, ${h.snippet.description_px} of ${h.snippet.description_max_px} px` : ""})</span></dd>
          <dt>Language</dt><dd>{h.lang || "—"}{h.dir ? ` · ${h.dir}` : ""}</dd>
          <dt>Charset</dt><dd>{yes(h.charset)}</dd><dt>Viewport</dt><dd className="mono">{h.viewport || "—"}</dd>
          {h.base && <><dt>Base</dt><dd><Url u={h.base} /></dd></>}
        </dl>
        {h.snippet && <div className="serp" aria-label="How it may look in Google">
          <p className="section-label">How it may look in Google (estimate)</p>
          <small className="serp-url insp-url">{o.final_url || ""}</small>
          <b className={h.snippet.title_px > h.snippet.title_max_px ? "serp-title cut" : "serp-title"}>{h.snippet.title_shown || "No title"}</b>
          <span className="serp-desc">{h.snippet.description_shown || "No meta description: Google writes one from the page."}</span>
          {(h.snippet.title_px > h.snippet.title_max_px || h.snippet.description_px > h.snippet.description_max_px) &&
            <p className="faint" style={{ fontSize: 13, margin: "6px 0 0" }}>Cut off: {[h.snippet.title_px > h.snippet.title_max_px && "title",
              h.snippet.description_px > h.snippet.description_max_px && "description"].filter(Boolean).join(" and ")} {""}too wide for the result.</p>}
        </div>}
        <Table cols={["Meta", "Kind", "Content", "Where", "Line"]} empty="No meta tags."
          rows={h.metas.map((m: any) => [<span className="mono">{m.name || "—"}</span>, m.kind, <span className="insp-url">{m.content}</span>,
            m.where === "body" ? <span className="pill warn">body</span> : "head", m.line])} />
      </>); }
      case "indexing": { const x = d.indexing; return (<>
        <Problems items={o.problems} tab="indexing" />
        <dl className="kv insp-kv">
          <dt>Indexable</dt><dd><span className={`pill ${x.indexable ? "good" : "bad"}`}>{x.indexable ? "yes" : "no"}</span></dd>
          <dt>Robots directives</dt><dd className="mono">{x.directives.join(", ") || "none (index, follow)"}</dd>
          <dt>X-Robots-Tag</dt><dd className="mono">{x.x_robots_tag || "—"}</dd>
          <dt>Canonical</dt><dd><Url u={x.canonical} /> {x.canonical && <span className={`pill ${x.canonical_self ? "good" : "warn"}`}>{x.canonical_self ? "this page" : "another page"}</span>}
            {x.canonicals > 1 && <span className="pill bad">{x.canonicals} canonicals</span>}</dd>
          <dt>Pagination</dt><dd>{x.page_number ? `page ${x.page_number}` : "—"}{x.prev && <> · prev <Url u={x.prev} /></>}{x.next && <> · next <Url u={x.next} /></>}</dd>
          <dt>robots.txt</dt><dd>{x.robots_txt ? (x.robots_txt.allowed ? "allowed" : <span className="pill bad">blocked: {x.robots_txt.rule}</span>) : "— (read when the page is fetched now)"}</dd>
        </dl>
        <p className="section-label">hreflang ({x.hreflang.length})</p>
        <Table cols={["Language", "URL"]} empty="No hreflang links." rows={x.hreflang.map((h: any) => [<span className="mono">{h.lang}</span>, <Url u={h.href} />])} />
      </>); }
      case "headings": return (<>
        <Problems items={o.problems} tab="headings" />
        {d.headings.items.length === 0 ? <p className="empty">No headings.</p> : (
          <ul className="insp-outline">{d.headings.items.slice(0, 1000).map((h: any, i: number) => (
            <li key={i} style={{ paddingLeft: (h.level - 1) * 16 }}><span className="chip mono">h{h.level}</span> {h.text || <i className="faint">empty</i>}
              {h.skip && <span className="pill warn">skips a level</span>}</li>))}</ul>)}
      </>);
      case "links": { const c = d.links.counts; return (<>
        <Problems items={o.problems} tab="links" />
        <p className="faint">{count(c.internal)} internal · {count(c.external)} external · {count(c.fragment)} on-page (#) · {count(c.javascript)} javascript: · {count(c.mailto)} mail / phone · {count(c.empty)} empty</p>
        <Table cols={["Link", "Text", "Kind", "Rel", "Status (last check)"]} empty="No links."
          rows={d.links.items.map((l: any) => [<Url u={l.url} />, l.text || <i className="faint">no text</i>,
            l.kind, <>{l.rel && <span className="mono">{l.rel}</span>}{l.unsafe_new_tab && <span className="pill warn">new tab, no noopener</span>}</>,
            <><St s={l.status} /> {l.remark && <span className="faint">{l.remark}</span>}</>])} />
      </>); }
      case "images": return (<>
        <Problems items={o.problems} tab="images" />
        <Table cols={["Image", "Alt", "Width × height", "srcset", "Loading", "Size / status"]} empty="No images."
          rows={d.images.items.map((i: any) => [<Url u={i.url || "(srcset only)"} />,
            i.tag === "source" ? <span className="faint">&lt;source&gt;</span> : i.alt_missing ? <span className="pill warn">missing</span> : i.alt || <i className="faint">empty (decorative)</i>,
            i.width || i.height ? `${i.width || "?"} × ${i.height || "?"}` : <span className="faint">not set</span>,
            i.srcset ? "yes" : i.in_picture ? "picture" : "—", i.loading || "—", <>{kb(i.bytes)} <St s={i.status} /></>])} />
      </>);
      case "scripts": return (<>
        <Problems items={o.problems} tab="scripts" />
        {d.scripts.third_party_hosts.length > 0 && <p className="faint">Third-party hosts: {d.scripts.third_party_hosts.join(", ")}</p>}
        <Table cols={["Script", "Where", "Loading", "Size", "Line"]} empty="No scripts."
          rows={d.scripts.items.map((s: any) => [s.inline ? <i className="faint">inline{s.type ? ` (${s.type})` : ""}</i> : <><Url u={s.url} />{s.third_party && <span className="chip">third-party</span>}</>,
            s.where, s.render_blocking ? <span className="pill warn">blocks rendering</span> : [s.async && "async", s.defer && "defer", s.module && "module"].filter(Boolean).join(", ") || "—",
            s.inline ? kb(s.bytes) : "—", s.line])} />
      </>);
      case "styles": return (<>
        <Problems items={o.problems} tab="styles" />
        <Table cols={["Stylesheet", "Media", "Where", "Blocks rendering"]} empty="No stylesheets."
          rows={d.styles.sheets.map((s: any) => [<><Url u={s.url} />{s.third_party && <span className="chip">third-party</span>}</>, s.media || "all", s.where, yes(s.render_blocking)])} />
        <p className="section-label">Inline &lt;style&gt; ({d.styles.inline.length})</p>
        <Table cols={["Where", "Media", "Size", "Line"]} empty="None." rows={d.styles.inline.map((s: any) => [s.where, s.media || "all", kb(s.bytes), s.line])} />
        <p className="section-label">Resource hints ({d.styles.hints.length})</p>
        <Table cols={["Rel", "URL", "As"]} empty="None." rows={d.styles.hints.map((h: any) => [<span className="mono">{h.rel}</span>, <Url u={h.url} />, h.as || "—"])} />
      </>);
      case "structured_data": { const s = d.structured_data; return (<>
        <Problems items={o.problems} tab="structured_data" />
        <p className="faint">Types: {s.types.join(", ") || "none"}{s.microdata.length ? ` · microdata: ${s.microdata.join(", ")}` : ""}
          {s.emi?.status && s.emi.status !== "not_applicable" ? ` · EMI: ${s.emi.status}${s.emi.amount ? ` (${s.emi.amount})` : ""}` : ""}</p>
        {s.blocks.map((b: any, i: number) => (
          <details key={i} className="insp-block" open={i === 0}>
            <summary>JSON-LD block {i + 1} (line {b.line}) {b.ok ? <span className="chip">{b.types.join(", ") || "no @type"}</span> : <span className="pill bad">invalid JSON: {b.error}</span>}</summary>
            <pre className="code-pre">{b.json}</pre>
          </details>))}
        {s.blocks.length === 0 && <p className="empty">No JSON-LD on this page.</p>}
      </>); }
      case "social": { const s = d.social; return (<>
        <Problems items={o.problems} tab="social" />
        <div className="insp-card" aria-label="Share preview">
          {s.preview.image && <div className="insp-card-img mono">{s.preview.image}</div>}
          <small>{s.preview.site}</small><b>{s.preview.title || "—"}</b><span>{s.preview.description}</span>
        </div>
        <Table cols={["Tag", "Content"]} empty="No Open Graph or Twitter / X tags."
          rows={[...Object.entries(s.og), ...Object.entries(s.twitter)].map(([k, v]) => [<span className="mono">{k}</span>, <span className="insp-url">{String(v)}</span>])} />
      </>); }
      case "raw": return <Raw html={d.raw.html} headers={d.raw.headers} truncated={d.raw.truncated} runId={d.run_id} url={url} saved={o.source.startsWith("saved")} />;
    }
    return null;
  };

  return (
    <section className="panel inspector" data-reveal aria-labelledby="insp-h" style={{ marginTop: 16 }}>
      <div className="panel-head">
        <h2 id="insp-h">HTML inspector</h2>
        <div className="row">
          {!d && !state.needLive && <button className="btn small" onClick={() => load(false)} disabled={state.loading}>{state.loading ? "Reading…" : "Inspect"}</button>}
          {(state.needLive || d) && <button className="btn small" onClick={() => load(true)} disabled={state.loading}>{state.loading ? "Fetching…" : d ? "Fetch again now" : "Fetch the page now"}</button>}
        </div>
      </div>
      {!d && !state.err && <p className="empty">Head and meta tags, indexing signals, headings, every link and image with its status from the last check, scripts,
        styles, structured data, social tags and the raw HTML, in one place.</p>}
      {state.err && <p className="empty">{state.err}</p>}
      {d && (<>
        <div className="seg insp-tabs" role="tablist" aria-label="Inspector">
          {TABS.map(([k, label]) => (
            <button key={k} role="tab" id={`it-${k}`} aria-controls="insp-panel" aria-selected={tab === k} onClick={() => setTab(k)}>
              {label}{byTab[k] ? <span className="insp-n">{byTab[k]}</span> : null}</button>))}
        </div>
        <div role="tabpanel" id="insp-panel" aria-labelledby={`it-${tab}`} className="insp-panel">{panel()}</div>
      </>)}
    </section>
  );
}
