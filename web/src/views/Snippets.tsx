import { useEffect, useState } from "react";
import { api, type JsSnippet, type Site } from "../api";
import { DataTable, EmptyState, Skeleton, StatusBadge, type Column } from "../components/ui";
import { Icon, count, useLoad, useToast } from "../ui";

type JsRow = Awaited<ReturnType<typeof api.customJs>>["rows"][number];

/* Custom JavaScript: snippets run in a real browser on the pages a full check opens, or on every HTML page of a
   check. A value is kept per page; a flag turns into a problem; an action (click, scroll, accept a banner) runs first
   so the other snippets see the page after it. */

const EXAMPLES: JsSnippet[] = [
  { name: "Data layer events", code: "return (window.dataLayer || []).map(e => e.event).filter(Boolean)", mode: "value" },
  { name: "Images without alt", code: "return [...document.images].filter(i => !i.alt).length", mode: "value" },
  { name: "No H1 after JavaScript", code: "return !document.querySelector('h1')", mode: "flag" },
];
const ACTION_EXAMPLE: JsSnippet = { name: "Load more", mode: "action",
  code: "document.querySelector('.load-more')?.click();\nawait new Promise(r => setTimeout(r, 1000));" };
const MAX = 10;

function show(v: { value?: unknown; error?: string; done?: boolean } | undefined) {
  if (!v) return <span className="faint">—</span>;
  if (v.done) return <span className="faint">Done</span>;
  if (v.error) return <span className="pill warn" title={v.error}>Error: {v.error.slice(0, 60)}</span>;
  const x = v.value;
  return <>{x === null || x === undefined ? "—" : typeof x === "string" ? x.slice(0, 200) : JSON.stringify(x).slice(0, 200)}</>;
}

export function SnippetsPanel({ site, onSaved }: { site: Site; onSaved?: () => void }) {
  const toast = useToast();
  const saved: JsSnippet[] = (site.settings?.custom_js as JsSnippet[]) || [];
  const [rules, setRules] = useState<JsSnippet[]>(saved);
  const savedScope = (site.settings?.custom_js_scope as string) || "visits";
  const savedMax = Number(site.settings?.js_max_pages) || 10000;
  const [scope, setScope] = useState(savedScope);
  const [maxPages, setMaxPages] = useState(savedMax);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<{ title: string; detail: string } | null>(null);
  const res = useLoad(() => api.customJs(site.id), [site.id]);
  useEffect(() => {
    setRules((site.settings?.custom_js as JsSnippet[]) || []);
    setScope((site.settings?.custom_js_scope as string) || "visits");
    setMaxPages(Number(site.settings?.js_max_pages) || 10000);
  }, [site.id]);
  const set = (i: number, patch: Partial<JsSnippet>) => setRules(rules.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const changed = JSON.stringify(rules) !== JSON.stringify(saved) || scope !== savedScope || maxPages !== savedMax;
  const save = async () => {
    setBusy(true); setErr(null);
    try {
      const out = await api.patchSite(site.id, { custom_js: rules, custom_js_scope: scope, js_max_pages: maxPages });
      site.settings = out.settings;
      toast(!rules.length ? "Saved. No snippets." : scope === "all"
        ? "Saved. The next check opens every page in a browser and runs these."
        : "Saved. The next full check runs these on every page it opens.");
      onSaved?.();
    } catch (e: any) { setErr({ title: e.title || "Not saved", detail: e.detail || e.message }); } finally { setBusy(false); }
  };
  const d = res.data;
  return (<>
    <form className="panel mail-form" onSubmit={(e) => { e.preventDefault(); save(); }} aria-label="JavaScript snippets">
      <p className="faint mt-0!">Runs in a real browser after the page loads. Write the body of a function and
        <code> return</code> the answer; each snippet gets 5 seconds. With <b>Flag as a problem</b>, a true answer (or a non-empty list)
        is listed under Problems. <b>Act on the page first</b> runs before the others, for a click, a scroll or closing a banner; it
        needs no answer.</p>
      <div className="mail-grid">
        <label>Run on
          <select value={scope} onChange={(e) => setScope(e.target.value)}>
            <option value="visits">Pages a full check opens</option>
            <option value="all">Every page of every check</option></select></label>
        {scope === "all" && <label>At most this many pages
          <input type="number" min={1} max={1000000} value={maxPages} onChange={(e) => setMaxPages(Math.max(1, Number(e.target.value) || 1))} /></label>}
      </div>
      {scope === "all" && <p className="faint">Every page opens in a browser, at the site's crawl speed. That's slower than reading the HTML:
        about an hour per 10,000 pages with 4 browser tabs.</p>}
      {rules.length === 0 && <p className="faint">No snippets yet. Add one, or start from examples.</p>}
      {rules.map((r, i) => (
        <fieldset key={i} className="cs-rule">
          <legend>Snippet {i + 1}</legend>
          <div className="mail-grid">
            <label>Name<input value={r.name} maxLength={40} required placeholder="e.g. Cart button" onChange={(e) => set(i, { name: e.target.value })} /></label>
            <label>Answer
              <select aria-label="Answer" value={r.mode} onChange={(e) => set(i, { mode: e.target.value as JsSnippet["mode"] })}>
                <option value="value">Keep the value</option><option value="flag">Flag as a problem</option>
                <option value="action">Act on the page first</option></select></label>
            <label className="wide">JavaScript
              <textarea className="mono js-code" value={r.code} maxLength={20000} required rows={4} spellCheck={false}
                placeholder="return document.querySelectorAll('.price').length" onChange={(e) => set(i, { code: e.target.value })} /></label>
          </div>
          <button type="button" className="btn small quiet" onClick={() => setRules(rules.filter((_, j) => j !== i))} aria-label={`Remove snippet ${r.name || i + 1}`}>Remove</button>
        </fieldset>
      ))}
      {err && <div className="error-box" role="alert"><b>{err.title}</b><p>{err.detail}</p></div>}
      <div className="row">
        <button type="button" className="btn" disabled={rules.length >= MAX} onClick={() => setRules([...rules, { name: "", code: "", mode: "value" }])}>
          <Icon name="search" />Add a snippet</button>
        {rules.length === 0 && <button type="button" className="btn quiet" onClick={() => setRules([ACTION_EXAMPLE, ...EXAMPLES])}>Start from examples</button>}
        <button className="btn primary" disabled={busy || !changed}>{busy ? "Saving…" : "Save"}</button>
      </div>
    </form>
    <section className="panel mt-4.5!" aria-label="JavaScript results">
      <div className="panel-head"><h2>Results{d?.run_id ? ` · check ${d.run_id}` : ""}</h2>
        {d?.run_id && <a className="btn small" href={api.customJsCsv(site.id)} download><Icon name="layers" />Download CSV</a>}</div>
      {!d ? <Skeleton lines={4} label="Loading snippet results…" /> : !d.run_id
        ? <EmptyState title="No results yet">Save snippets, then run a check (a full check, or any check when they run on every page).</EmptyState> : <>
        <p className="faint text-[13px]!">{d.names.map((n) => `${n}: ${count(d.flagged[n] || 0)} flagged, ${count(d.errors[n] || 0)} errors`).join(" · ")}
          {" "}· {count(d.total)} pages</p>
        <DataTable<JsRow> caption="Snippet answers per page" flat wrapClassName="rt" rows={d.rows} rowKey={(r) => r.url + r.device}
          empty={{ title: "No pages answered yet" }}
          columns={[{ key: "url", header: "Page", className: "insp-url", bare: true, cell: (r) => r.url },
            { key: "device", header: "Device", cell: (r) => r.device },
            ...d.names.map((n): Column<JsRow> => ({ key: `v-${n}`, header: n, className: "ex-cell", cell: (r) => (
              <>{show(r.values[n])}{r.values[n]?.flag ? <> <StatusBadge tone="fail" label="Flagged" /></> : null}</>) }))]} />
      </>}
    </section>
  </>);
}
