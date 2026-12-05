import { useEffect, useState } from "react";
import { api, type ExtractResults, type ExtractRule, type Site } from "../api";
import { Icon, count, useLoad, useToast } from "../ui";

/* Custom extraction: CSS selector, XPath or regex rules; every page of the next crawl gets their values. Try a rule on
   one page first; the results of the last check are listed here and download as CSV. */

const KINDS: Record<ExtractRule["kind"], string> = { css: "CSS selector", xpath: "XPath", regex: "Regular expression" };
const VALUES: Record<ExtractRule["value"], string> = { text: "Text", html: "HTML", attr: "Attribute", count: "How many" };
const HINT: Record<ExtractRule["kind"], string> = { css: ".price, h1, meta[property='og:title']",
  xpath: "//meta[@name='author']/@content", regex: "GTM-[A-Z0-9]+ (a (group) is kept on its own)" };
const EXAMPLES: ExtractRule[] = [
  { name: "Price", kind: "css", expr: ".price", value: "text" },
  { name: "Author", kind: "xpath", expr: "//meta[@name='author']/@content", value: "text" },
  { name: "Breadcrumb", kind: "css", expr: "nav.breadcrumb a", value: "text" },
  { name: "GTM container", kind: "regex", expr: "GTM-[A-Z0-9]+", value: "text" },
];
const MAX = 20;

export function ExtractPanel({ site, onSaved }: { site: Site; onSaved?: () => void }) {
  const toast = useToast();
  const saved: ExtractRule[] = (site.settings?.custom_extract as ExtractRule[]) || [];
  const [rules, setRules] = useState<ExtractRule[]>(saved);
  const [busy, setBusy] = useState<"" | "save" | "test">("");
  const [err, setErr] = useState<{ title: string; detail: string } | null>(null);
  const [testUrl, setTestUrl] = useState(site.base_url);
  const [test, setTest] = useState<{ url: string; status: number | null; values: Record<string, string[]> } | null>(null);
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const res = useLoad<ExtractResults>(() => api.extractResults(site.id, query, offset), [site.id, query, offset]);
  useEffect(() => { setRules((site.settings?.custom_extract as ExtractRule[]) || []); setTestUrl(site.base_url); }, [site.id]);

  const set = (i: number, patch: Partial<ExtractRule>) => setRules(rules.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const changed = JSON.stringify(rules) !== JSON.stringify(saved);
  const fail = (e: any) => setErr({ title: e.title || "Something went wrong", detail: e.detail || e.message });
  const save = async () => {
    setBusy("save"); setErr(null);
    try {
      const out = await api.patchSite(site.id, { custom_extract: rules });
      site.settings = out.settings;
      toast(rules.length ? "Saved. The next check extracts these values from every page." : "Saved. No extraction.");
      onSaved?.();
    } catch (e: any) { fail(e); } finally { setBusy(""); }
  };
  const tryIt = async () => {
    setBusy("test"); setErr(null); setTest(null);
    try { setTest(await api.extractTest(site.id, testUrl.trim(), rules)); } catch (e: any) { fail(e); } finally { setBusy(""); }
  };
  const d = res.data;
  const names = d ? [...rules.map((r) => r.name).filter((n) => d.names.includes(n)), ...d.names.filter((n) => !rules.some((r) => r.name === n))] : [];

  return (<>
    <form className="panel mail-form" onSubmit={(e) => { e.preventDefault(); save(); }} aria-label="Extraction rules">
      <p className="faint" style={{ marginTop: 0 }}>Pull values out of every page: prices, authors, dates, SKUs, breadcrumbs, tag IDs.
        Each rule keeps up to 10 matches per page.</p>
      {rules.length === 0 && <p className="faint">No extraction rules yet. Add one, or start from examples.</p>}
      {rules.map((r, i) => (
        <fieldset key={i} className="cs-rule">
          <legend>Extract {i + 1}</legend>
          <div className="mail-grid">
            <label>Name<input value={r.name} maxLength={60} required placeholder="e.g. Price" onChange={(e) => set(i, { name: e.target.value })} /></label>
            <label>Using
              <select aria-label="Using" value={r.kind} onChange={(e) => set(i, { kind: e.target.value as ExtractRule["kind"] })}>
                {(Object.keys(KINDS) as ExtractRule["kind"][]).map((k) => <option key={k} value={k}>{KINDS[k]}</option>)}
              </select></label>
            <label>Read
              <select aria-label="Read" value={r.value} onChange={(e) => set(i, { value: e.target.value as ExtractRule["value"] })}>
                {(Object.keys(VALUES) as ExtractRule["value"][]).filter((v) => r.kind !== "regex" || v === "text" || v === "count")
                  .map((v) => <option key={v} value={v}>{VALUES[v]}</option>)}
              </select></label>
            {r.value === "attr" && r.kind !== "regex" && <label>Attribute<input value={r.attr || ""} maxLength={60} required placeholder="href, content, src"
              onChange={(e) => set(i, { attr: e.target.value })} /></label>}
            <label className="wide">{KINDS[r.kind]}
              <input className="mono" value={r.expr} maxLength={500} required placeholder={HINT[r.kind]} onChange={(e) => set(i, { expr: e.target.value })} /></label>
          </div>
          {test && <p className="ex-test" aria-label={`Result for ${r.name}`}>{(test.values[r.name] || []).length
            ? (test.values[r.name] || []).map((v, k) => <code key={k}>{v}</code>) : <span className="faint">Nothing found on that page.</span>}</p>}
          <button type="button" className="btn small quiet" onClick={() => setRules(rules.filter((_, j) => j !== i))} aria-label={`Remove extraction ${r.name || i + 1}`}>Remove</button>
        </fieldset>
      ))}
      {rules.length > 0 && <div className="ex-try">
        <label className="grow">Try on a page<input className="input" type="url" value={testUrl} onChange={(e) => setTestUrl(e.target.value)} /></label>
        <button type="button" className="btn" disabled={!!busy || !testUrl.trim()} onClick={tryIt}>{busy === "test" ? "Fetching…" : "Try"}</button>
      </div>}
      {test && <p className="faint" style={{ fontSize: 13 }}>Tried on {test.url} (status {test.status ?? "—"}).</p>}
      {err && <div className="error-box" role="alert"><b>{err.title}</b><p>{err.detail}</p></div>}
      <div className="row">
        <button type="button" className="btn" disabled={rules.length >= MAX}
          onClick={() => setRules([...rules, { name: "", kind: "css", expr: "", value: "text" }])}><Icon name="search" />Add an extraction</button>
        {rules.length === 0 && <button type="button" className="btn quiet" onClick={() => setRules(EXAMPLES)}>Start from examples</button>}
        <button className="btn primary" disabled={!!busy || !changed}>{busy === "save" ? "Saving…" : "Save"}</button>
      </div>
    </form>

    <section className="panel" aria-label="Extracted data" style={{ marginTop: 18 }}>
      <div className="panel-head"><h2>Extracted data{d?.run_id ? ` · check ${d.run_id}` : ""}</h2>
        {d?.run_id && <a className="btn small" href={api.extractCsvUrl(site.id, d.run_id)} download><Icon name="layers" />Download CSV</a>}</div>
      {!d ? <p className="faint">Loading…</p> : !d.run_id ? <p className="faint">Nothing extracted yet: save rules, then run a check.</p> : <>
        <p className="faint" style={{ fontSize: 13 }}>{names.map((n) => `${n}: ${count(d.filled[n] || 0)} of ${count(d.pages || 0)} pages`).join(" · ")}</p>
        <form className="row" onSubmit={(e) => { e.preventDefault(); setOffset(0); setQuery(q); }} role="search">
          <label className="sr-only" htmlFor="ex-q">Search the extracted data</label>
          <input id="ex-q" className="input grow" type="search" value={q} placeholder="Find a page or a value" onChange={(e) => setQ(e.target.value)} />
          <button className="btn">Find</button>
        </form>
        <div className="table-wrap" tabIndex={0} role="region" aria-label="Extracted values per page" style={{ marginTop: 10 }}>
          <table>
            <thead><tr><th>Page</th>{names.map((n) => <th key={n}>{n}</th>)}</tr></thead>
            <tbody>
              {d.rows.length === 0 && <tr><td colSpan={names.length + 1} className="empty">No pages match.</td></tr>}
              {d.rows.map((r) => <tr key={r.url}><td className="insp-url">{r.url}</td>
                {names.map((n) => <td key={n} className="ex-cell">{(r.values[n] || []).join(" | ")}</td>)}</tr>)}
            </tbody>
          </table>
        </div>
        {d.total > d.rows.length && <div className="row" style={{ marginTop: 10 }}>
          <span className="faint">{count(offset + 1)}–{count(offset + d.rows.length)} of {count(d.total)}</span>
          <button className="btn small" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 100))}>Previous</button>
          <button className="btn small" disabled={offset + d.rows.length >= d.total} onClick={() => setOffset(offset + 100)}>Next</button>
        </div>}
      </>}
    </section>
  </>);
}
