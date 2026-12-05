import { useEffect, useState } from "react";
import { go } from "../main";
import { api, type Site } from "../api";
import { useViewMotion } from "../motion";
import { Icon, useToast } from "../ui";
import { ExtractPanel } from "./Extract";
import { SnippetsPanel } from "./Snippets";

/* Custom search: your own checks run on every page of the next crawl. "Contains", "does not contain" or a regular
   expression, on the page's visible text or its HTML. Pages that match show up in Problems as "Custom search '<name>'". */

type Rule = { name: string; mode: "contains" | "not_contains" | "regex" | "not_regex"; value: string; where: "text" | "html" };
const MODES: Record<Rule["mode"], string> = { contains: "Contains", not_contains: "Does not contain", regex: "Matches regex",
  not_regex: "Doesn't match regex" };
const EXAMPLES: Rule[] = [
  { name: "Old phone number", mode: "contains", value: "1800-123-000", where: "text" },
  { name: "Missing analytics tag", mode: "not_contains", value: "googletagmanager.com/gtm.js", where: "html" },
  { name: "Out of stock", mode: "regex", value: "out of stock|sold out", where: "text" },
];
const MAX = 20;

export function CustomSearchView({ site, params, onSaved }: { site: Site; params: URLSearchParams; onSaved?: () => void }) {
  const tab = params.get("tab") === "extract" ? "extract" : params.get("tab") === "js" ? "js" : "search";
  const toast = useToast();
  const saved: Rule[] = (site.settings?.custom_search as Rule[]) || [];
  const [rules, setRules] = useState<Rule[]>(saved);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<{ title: string; detail: string } | null>(null);
  const ref = useViewMotion<HTMLDivElement>([]);
  useEffect(() => { setRules((site.settings?.custom_search as Rule[]) || []); }, [site.id]);

  const set = (i: number, patch: Partial<Rule>) => setRules(rules.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const changed = JSON.stringify(rules) !== JSON.stringify(saved);
  const save = async () => {
    setBusy(true); setErr(null);
    try {
      const out = await api.patchSite(site.id, { custom_search: rules });
      site.settings = out.settings;
      toast(rules.length ? "Saved. The next check runs these searches on every page." : "Saved. No custom searches.");
      onSaved?.();
    } catch (e: any) { setErr({ title: e.title || "Not saved", detail: e.detail || e.message }); }
    finally { setBusy(false); }
  };

  return (
    <div className="view" ref={ref}>
      <div className="head">
        <div>
          <h1>Custom search</h1>
          <p className="lede">Your own checks on every page of the next crawl. <b>Search</b> finds pages that contain (or are missing)
            a phrase, a code snippet or a pattern; they show up in <a href="#/fixes" onClick={(e) => { e.preventDefault(); go("fixes"); }}>Problems</a>.
            {" "}<b>Extract</b> pulls values out of every page with a CSS selector, XPath or regex. <b>JavaScript</b> runs your own
            snippets in a real browser.</p>
        </div>
      </div>
      <div className="seg" role="tablist" aria-label="Custom search" style={{ marginBottom: 14 }}>
        <button role="tab" id="cs-t-search" aria-controls="cs-panel" aria-selected={tab === "search"} onClick={() => go("custom")}>Search</button>
        <button role="tab" id="cs-t-extract" aria-controls="cs-panel" aria-selected={tab === "extract"} onClick={() => go("custom", { tab: "extract" })}>Extract</button>
        <button role="tab" id="cs-t-js" aria-controls="cs-panel" aria-selected={tab === "js"} onClick={() => go("custom", { tab: "js" })}>JavaScript</button>
      </div>
      <div id="cs-panel" role="tabpanel" aria-labelledby={`cs-t-${tab}`}>
      {tab === "extract" ? <ExtractPanel site={site} onSaved={onSaved} /> : tab === "js" ? <SnippetsPanel site={site} onSaved={onSaved} /> : <>

      <form className="panel mail-form" data-reveal onSubmit={(e) => { e.preventDefault(); save(); }} aria-label="Custom searches">
        {rules.length === 0 && <p className="faint">No custom searches yet. Add one, or start from an example.</p>}
        {rules.map((r, i) => (
          <fieldset key={i} className="cs-rule">
            <legend>Search {i + 1}</legend>
            <div className="mail-grid">
              <label>Name<input value={r.name} maxLength={80} required placeholder="e.g. Old phone number" onChange={(e) => set(i, { name: e.target.value })} /></label>
              <label>How
                <select aria-label="How" value={r.mode} onChange={(e) => set(i, { mode: e.target.value as Rule["mode"] })}>
                  {(Object.keys(MODES) as Rule["mode"][]).map((m) => <option key={m} value={m}>{MODES[m]}</option>)}
                </select></label>
              <label>Where
                <select aria-label="Where" value={r.where} onChange={(e) => set(i, { where: e.target.value as Rule["where"] })}>
                  <option value="text">The page's visible text</option>
                  <option value="html">The page's HTML (tags, scripts)</option>
                </select></label>
              <label className="wide">{r.mode.includes("regex") ? "Regular expression (not case sensitive)" : "Text (not case sensitive)"}
                <input value={r.value} maxLength={500} required className={r.mode.includes("regex") ? "mono" : ""} onChange={(e) => set(i, { value: e.target.value })} /></label>
            </div>
            <button type="button" className="btn small quiet" onClick={() => setRules(rules.filter((_, j) => j !== i))} aria-label={`Remove search ${r.name || i + 1}`}>Remove</button>
          </fieldset>
        ))}
        {err && <div className="error-box" role="alert"><b>{err.title}</b><p>{err.detail}</p></div>}
        <div className="row">
          <button type="button" className="btn" disabled={rules.length >= MAX}
            onClick={() => setRules([...rules, { name: "", mode: "contains", value: "", where: "text" }])}><Icon name="search" />Add a search</button>
          {rules.length === 0 && <button type="button" className="btn quiet" onClick={() => setRules(EXAMPLES)}>Start from examples</button>}
          <button className="btn primary" disabled={busy || !changed}>{busy ? "Saving…" : "Save"}</button>
        </div>
        <p className="faint" style={{ fontSize: 13 }}>Up to {MAX} searches for {site.primary_host}. They run on the HTML the crawl already
          fetches, so they add no requests to the site.</p>
      </form>
      </>}
      </div>
    </div>
  );
}
