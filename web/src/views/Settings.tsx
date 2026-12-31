import { useMemo, useState } from "react";
import { ClearAllData } from "./ClearAllData";
import { api, type ServerSetting, type Site } from "../api";
import { useViewMotion } from "../motion";
import { ErrorBox, ago, useLoad, useToast } from "../ui";
import { PageHeader, SectionNav, Skeleton } from "../components/ui";

/* Settings: this site's options (editors) and the server's options (owners of the server's first workspace).
   Server options are saved in QC and win over the QC6_ environment variables; Reset brings the environment value back. */

type Field = { key: string; label: string; help?: string; kind: "text" | "int" | "float" | "bool" | "choice" | "list";
  min?: number; max?: number; step?: number; choices?: [string, string][]; placeholder?: string; def?: string | number | boolean };

const SITE_GROUPS: { title: string; lede: string; fields: Field[] }[] = [
  { title: "Site", lede: "What QC checks.", fields: [
    { key: "name", label: "Name", kind: "text" },
    { key: "sitemap", label: "Sitemap address", kind: "text", placeholder: "https://www.example.com/sitemap.xml", help: "Empty: QC finds it from robots.txt." },
  ] },
  { title: "Discovery", lede: "How QC finds the pages to check: the sitemap (or your list), and with spider mode the links between pages too.", fields: [
    { key: "spider", label: "Follow internal links (spider mode)", kind: "bool", def: false,
      help: "Starts at the home page, adds the sitemap pages, and fetches and checks every page they link to on this site, within the crawl scope and robots.txt. Off: the sitemap or your list only; with no sitemap and no list the check stops and says so (it never switches spider mode on by itself)." },
    { key: "max_depth", label: "Deepest crawl depth", kind: "int", min: 0, max: 100, def: 10,
      help: "Links followed from a starting page (home page, sitemap page or listed page = 0). Pages deeper than this are not fetched." },
    { key: "max_pages", label: "Most pages in one check", kind: "int", min: 1, max: 1000000, def: 300000,
      help: "Starting pages and pages found through links together." },
  ] },
  { title: "Crawl speed and limits", lede: "Faster is only better when the site and its CDN keep up; QC slows down by itself when they don't.", fields: [
    { key: "preset", label: "Speed preset", kind: "choice", def: "target", choices: [["conservative", "Careful (8 a second)"], ["target", "Standard (12 a second)"],
      ["max_tested", "Fast (14 a second)"], ["enterprise_150k", "Large site (16 to 18 a second)"],
      ["pages_1000", "1,000 pages a minute (18 a second)"]],
      help: "Choosing a preset sets the requests a second below." },
    { key: "rate_rps", label: "Requests a second", kind: "float", min: 0.5, max: 200, step: 0.5, def: 12,
      help: "Up to 200 for a site you run, after agreeing it with whoever runs the CDN." },
    { key: "read_timeout", label: "Wait for an answer (seconds)", kind: "float", min: 2, max: 120, step: 1, def: 20 },
    { key: "max_retries", label: "Retries after a network error", kind: "int", min: 0, max: 5, def: 2 },
    { key: "js_max_pages", label: "Most pages opened in a browser for custom JavaScript", kind: "int", min: 1, max: 1000000, def: 10000 },
    { key: "visitors", label: "Real-browser visitors at once", kind: "int", min: 1, max: 20, def: 6 },
    { key: "mobile_share", label: "Share of visits on a phone (0 to 1)", kind: "float", min: 0, max: 1, step: 0.05, def: 0.6 },
    { key: "consent", label: "Cookie banner", kind: "choice", def: "accept", choices: [["accept", "Accept"], ["reject", "Reject"]] },
  ] },
  { title: "Search Console", lede: "How much Search Console data QC fetches and how it reads it.", fields: [
    { key: "gsc_property", label: "Search Console property", kind: "text", placeholder: "sc-domain:example.com" },
    { key: "ga4_property_id", label: "GA4 property id (optional)", kind: "text", placeholder: "123456789" },
    { key: "gsc_days", label: "Days per sync", kind: "choice", def: "28", choices: [["7", "7 days"], ["28", "28 days"], ["90", "3 months"],
      ["180", "6 months"], ["365", "12 months"], ["480", "16 months (all Google keeps)"]],
      help: "Overview and All queries compare these days with the same number of days before." },
    { key: "brand_terms", label: "Brand terms", kind: "list", placeholder: "acme, acme bank",
      help: "Comma-separated. A query containing any of them counts as branded." },
    { key: "auto_inspect", label: "Ask Google about URLs by itself every day", kind: "bool", def: true },
    { key: "auto_inspect_limit", label: "URLs a day for this site", kind: "int", min: 0, max: 2000, def: 0,
      help: "0: the server's setting." },
    { key: "striking_min_impressions", label: "Close to page one: at least this many impressions", kind: "int", min: 1, max: 10000000, def: 2500 },
    { key: "cannibal_min_impressions", label: "Pages competing for a query: at least this many impressions", kind: "int", min: 1, max: 10000000, def: 1000 },
  ] },
];

const SECTIONS: [string, string][] = [...SITE_GROUPS.map((g) => [secId(g.title), g.title] as [string, string]), ["sec-server", "Server"], ["dz-title", "Danger zone"]];
function secId(title: string) { return `sec-${title.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`; }

export function SettingsView({ site, onSaved }: { site: Site; params?: URLSearchParams; onSaved: () => void }) {
  const ref = useViewMotion<HTMLDivElement>([]);
  return (
    <div className="view" ref={ref}>
      <PageHeader title="Settings"
        lede={`Options for ${site.name} and for the QC server. Changes apply to the next check or sync; server options within a minute, with no restart.`} />
      <div className="form-layout">
        <SectionNav sections={SECTIONS} />
        <div className="form-col">
          <SiteSettings site={site} onSaved={onSaved} />
          <ServerSettings />
          <ClearAllData />
        </div>
      </div>
    </div>
  );
}

function initial(site: Site, f: Field): string | boolean {
  const v = f.key === "name" ? site.name : site.settings?.[f.key];
  if (f.kind === "bool") return v === undefined || v === null ? Boolean(f.def) : Boolean(v);
  if (f.kind === "list") return Array.isArray(v) ? v.join(", ") : "";
  return v === undefined || v === null ? "" : String(v);
}

/* Also the Settings tab of a site's page (WP-3): one component, the same fields and the same PATCH. */
export function SiteSettings({ site, onSaved }: { site: Site; onSaved: () => void }) {
  const fields = useMemo(() => SITE_GROUPS.flatMap((g) => g.fields), []);
  const start = useMemo(() => Object.fromEntries(fields.map((f) => [f.key, initial(site, f)])), [site, fields]);
  const [vals, setVals] = useState<Record<string, string | boolean>>(start);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const toast = useToast();
  const changed = fields.filter((f) => vals[f.key] !== start[f.key]);
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    const body: Record<string, unknown> = {};
    for (const f of changed) {
      const v = vals[f.key];
      if (f.kind === "bool") body[f.key] = v;
      else if (f.kind === "list") body[f.key] = String(v).split(",").map((s) => s.trim()).filter(Boolean);
      else if (f.kind === "int" || f.kind === "float") {
        if (String(v).trim() === "") continue;
        const n = f.kind === "int" ? parseInt(String(v), 10) : parseFloat(String(v));
        if (Number.isNaN(n)) { setMsg(`${f.label}: enter a number.`); return; }
        body[f.key] = n;
      } else if (f.key === "gsc_days") body[f.key] = parseInt(String(v), 10);
      else body[f.key] = String(v).trim();
    }
    if (!Object.keys(body).length) { setMsg("Nothing changed."); return; }
    setBusy(true); setMsg(null);
    try { await api.patchSite(site.id, body); toast("Site settings saved."); onSaved(); }
    catch (x: any) { setMsg(x.detail || x.title || x.message); } finally { setBusy(false); }
  };
  return (
    <form onSubmit={save} className="settings-form" aria-label="Site settings">
      {SITE_GROUPS.map((g) => (
        <fieldset className="panel settings-group" key={g.title} data-reveal>
          <legend><h2 id={secId(g.title)}>{g.title}</h2></legend>
          <p className="dim settings-lede">{g.lede}</p>
          <div className="settings-grid">
            {g.fields.map((f) => <Input key={f.key} f={f} value={vals[f.key]} onChange={(v) => {
              const next = { ...vals, [f.key]: v };
              if (f.key === "preset") {                  // a preset sets its speed, as the server does
                const rps: Record<string, string> = { conservative: "8", target: "12", max_tested: "14", enterprise_150k: "16", pages_1000: "18" };
                if (rps[String(v)]) next.rate_rps = rps[String(v)];
              }
              setVals(next);
            }} />)}
          </div>
        </fieldset>
      ))}
      <div className={`row settings-save gap-3 flex-wrap ${changed.length ? "dirty" : ""}`}>
        <button className="btn primary" type="submit" disabled={busy || changed.length === 0}>{busy ? "Saving…" : changed.length ? `Save ${changed.length} change${changed.length > 1 ? "s" : ""}` : "No changes"}</button>
        {changed.length > 0 && <button className="btn" type="button" onClick={() => { setVals(start); setMsg(null); }}>Undo changes</button>}
        {msg && <span role="status" className="dim">{msg}</span>}
      </div>
    </form>
  );
}

function Input({ f, value, onChange, disabled }: { f: Field; value: string | boolean; onChange: (v: string | boolean) => void; disabled?: boolean }) {
  const id = `set-${f.key}`;
  const hint = f.help || (f.def !== undefined && f.kind !== "bool" && f.kind !== "choice" ? `Default ${f.def}.` : "");
  if (f.kind === "bool") return (
    <label className="settings-check" htmlFor={id}>
      <input id={id} type="checkbox" checked={Boolean(value)} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <span>{f.label}{hint && <span className="sub">{hint}</span>}</span>
    </label>
  );
  return (
    <label className="grid settings-field gap-1" htmlFor={id}>
      <span>{f.label}</span>
      {f.kind === "choice"
        ? <select id={id} className="input" value={String(value || f.def || "")} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
            {f.choices!.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
        : <input id={id} className="input" value={String(value)} disabled={disabled} placeholder={f.placeholder ?? (f.def !== undefined ? String(f.def) : "")}
            inputMode={f.kind === "int" ? "numeric" : f.kind === "float" ? "decimal" : undefined}
            onChange={(e) => onChange(e.target.value)} />}
      {hint && <span className="faint settings-hint">{hint}</span>}
    </label>
  );
}

function ServerSettings() {
  const d = useLoad(() => api.serverSettings(), []);
  const [vals, setVals] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const toast = useToast();
  if (d.error) return <ErrorBox text={d.error} onRetry={d.reload} />;
  const x = d.data;
  if (!x) return <Skeleton lines={4} label="Loading server settings…" />;
  const groups = Array.from(new Set(x.settings.map((s) => s.group)));
  const val = (s: ServerSetting) => vals[s.key] ?? s.value;
  const changed = x.settings.filter((s) => vals[s.key] !== undefined && vals[s.key] !== s.value);
  const send = async (values: Record<string, string | null>, done: string) => {
    setBusy(true); setMsg(null);
    try { await api.saveServerSettings(values); setVals({}); toast(done); d.reload(); }
    catch (e: any) { setMsg(e.detail || e.title || e.message); } finally { setBusy(false); }
  };
  return (
    <form onSubmit={(e) => { e.preventDefault(); void send(Object.fromEntries(changed.map((s) => [s.key, vals[s.key]])), "Server settings saved."); }}
      className="settings-form" aria-label="Server settings">
      <h2 className="settings-title" id="sec-server" data-reveal>Server</h2>
      <p className="dim" data-reveal>{x.basis}{x.can_edit ? "" : " Only owners of the server's first workspace can change these."}</p>
      {groups.map((g) => (
        <fieldset className="panel settings-group" key={g} data-reveal disabled={!x.can_edit || busy}>
          <legend><h2>{g}</h2></legend>
          <div className="settings-grid">
            {x.settings.filter((s) => s.group === g).map((s) => {
              const f: Field = { key: s.key, label: s.label, kind: s.type === "url" ? "text" : s.type === "bool" ? "bool" : s.type === "choice" ? "choice" : s.type === "int" ? "int" : s.type === "float" ? "float" : "text",
                min: s.min, max: s.max, choices: s.choices?.map((c) => [c, c || "Automatic"] as [string, string]), def: s.default, placeholder: s.default,
                help: [s.help, `${s.env_name}. ${s.source === "app" ? `Set here${s.updated_by ? ` by ${s.updated_by}` : ""}${s.updated_at ? ` ${ago(s.updated_at)}` : ""}.` : s.source === "environment" ? "From the server's environment." : `Default ${s.default || "empty"}.`}`].filter(Boolean).join(" ") };
              const v = val(s);
              return (
                <div key={s.key} className="settings-server-row">
                  <Input f={f} value={s.type === "bool" ? ["1", "true", "yes", "on"].includes(String(v).toLowerCase()) : v}
                    onChange={(nv) => setVals({ ...vals, [s.key]: typeof nv === "boolean" ? (nv ? "true" : "false") : nv })} />
                  {s.source === "app" && x.can_edit && <button type="button" className="btn quiet small" onClick={() => send({ [s.key]: null }, `${s.label}: back to ${s.environment != null ? "the environment value" : "the default"}.`)}>Reset</button>}
                </div>
              );
            })}
          </div>
        </fieldset>
      ))}
      {x.can_edit && (
        <div className={`row settings-save gap-3 flex-wrap ${changed.length ? "dirty" : ""}`}>
          <button className="btn primary" type="submit" disabled={busy || changed.length === 0}>{busy ? "Saving…" : changed.length ? `Save ${changed.length} server change${changed.length > 1 ? "s" : ""}` : "No changes"}</button>
          {changed.length > 0 && <button className="btn" type="button" onClick={() => { setVals({}); setMsg(null); }}>Undo changes</button>}
          {msg && <span role="status" className="dim">{msg}</span>}
        </div>
      )}
    </form>
  );
}
