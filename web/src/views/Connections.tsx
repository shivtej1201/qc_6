import { useState } from "react";
import { api, type Site } from "../api";
import { useViewMotion } from "../motion";
import { copyText, ErrorBox, useLoad, useToast } from "../ui";
import { DataTable, PageHeader, Panel, SectionNav, Skeleton, StatusBadge, type Column } from "../components/ui";
import { SiteLoginPanel } from "./SiteLogin";

/* Connections: the AI service, the optional page checks (PageSpeed / Lighthouse, Nu HTML checker, LanguageTool),
   the Looker Studio / Sheets data feed, and how to drive QC from the command line or an AI assistant (MCP). Services
   are switched on in the QC machine's settings, so this screen shows their state and how to turn them on. */

const BACKLINKS: [string, string, string][] = [
  ["moz", "Moz (Page / Domain Authority)", "QC6_MOZ_ACCESS_ID=<access id>  QC6_MOZ_SECRET_KEY=<secret key>"],
  ["majestic", "Majestic (Trust Flow)", "QC6_MAJESTIC_API_KEY=<API key>"],
  ["ahrefs", "Ahrefs", "QC6_AHREFS_API_KEY=<API v3 key>"],
];

const CHECKS: [string, string, string][] = [
  ["psi", "PageSpeed Insights", "QC6_PSI_API_KEY=<your Google API key>   (or QC6_PSI=1 for the keyless quota)"],
  ["lighthouse", "Lighthouse on this machine", "QC6_LIGHTHOUSE_CMD=lighthouse"],
  ["nu", "Nu HTML checker", "QC6_NU_URL=http://localhost:8888/"],
  ["languagetool", "Spelling & grammar (LanguageTool)", "QC6_LANGUAGETOOL_URL=http://localhost:8010/v2/check"],
];

const SECTIONS: [string, string][] = [["c-ai", "AI service"], ["c-checks", "Extra page checks"], ["c-login", "Pages behind a login form"],
  ["c-bl", "Backlink numbers"], ["c-feed", "Looker Studio / Sheets feed"], ["c-cli", "Command line and AI assistants"]];

type Service = { key: string; name: string; how: string; state: "In use" | "On" | "Off" };
const SERVICE_COLS = (what: string): Column<Service>[] => [
  { key: "name", header: what, cell: (r) => r.name },
  { key: "state", header: "State", cell: (r) => <StatusBadge tone={r.state === "Off" ? "na" : "pass"} label={r.state} /> },
  { key: "how", header: "To turn it on, set", cell: (r) => <code className="wrap">{r.how}</code> },
];

function Code({ text }: { text: string }) {
  const toast = useToast();
  return (
    <div className="conn-code">
      <code>{text}</code>
      <button type="button" className="btn" onClick={async () => toast((await copyText(text)) ? "Copied." : "Couldn't copy. Select the text instead.")}
        aria-label={`Copy: ${text.slice(0, 40)}`}>Copy</button>
    </div>
  );
}

export function ConnectionsView({ site }: { site: Site; params: URLSearchParams }) {
  const toast = useToast();
  const ai = useLoad(() => api.aiStatus(), []);
  const conn = useLoad(() => api.connections(), []);
  const feed = useLoad(() => api.feed(site.id), [site.id]);
  const [links, setLinks] = useState<Record<string, string> | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [blPages, setBlPages] = useState(100);
  const [blBusy, setBlBusy] = useState(false);
  const [blErr, setBlErr] = useState<string | null>(null);
  const ref = useViewMotion<HTMLDivElement>([]);

  const make = async () => {
    if (feed.data?.enabled && !window.confirm("Replace the feed link? Dashboards using the old link stop updating until you paste the new one.")) return;
    setBusy(true); setErr(null);
    try { const r = await api.makeFeed(site.id); setLinks(r.urls); feed.reload(); toast("Feed link made. Copy it now: it's shown only once."); }
    catch (e: any) { setErr(e.detail || e.message); }
    finally { setBusy(false); }
  };
  const stop = async () => {
    if (!window.confirm("Turn the feed off? Dashboards using it stop updating.")) return;
    setBusy(true); setErr(null);
    try { await api.stopFeed(site.id); setLinks(null); feed.reload(); toast("Feed turned off."); }
    catch (e: any) { setErr(e.detail || e.message); }
    finally { setBusy(false); }
  };

  const getBacklinks = async () => {
    setBlBusy(true); setBlErr(null);
    try { const r = await api.fetchBacklinks(site.id, blPages); toast(`Backlink numbers added to ${r.pages} pages of check ${r.run_id}. See All pages.`); }
    catch (e: any) { setBlErr([e.title, e.detail || e.message].filter(Boolean).join(": ")); }
    finally { setBlBusy(false); }
  };
  const a = ai.data;
  const checks = conn.data?.checks || {};
  return (
    <div className="view" ref={ref}>
      <PageHeader title="Connections" lede="The AI service that drafts fixes, extra page checks, signing in to the site, backlink numbers, a live data feed for Looker Studio or Google Sheets, and running QC from scripts or an AI assistant." />
      <div className="form-layout">
      <SectionNav sections={SECTIONS} />
      <div className="form-col grid gap-4!">

      <Panel title="AI service" labelledBy="c-ai" className="conn">
        {ai.error ? <ErrorBox text={ai.error} onRetry={ai.reload} /> : !a ? <Skeleton lines={2} label="Loading the AI service…" /> : <>
          <p><StatusBadge tone={a.ready ? "pass" : "warn"} label={a.ready ? "Ready" : "Not ready"} />{" "}
            {a.provider_name || "Ollama"}{a.model ? `, model ${a.model}` : ""}{a.local ? " (runs on this machine; nothing leaves it)" : " (problem evidence is sent to this service)"}</p>
          {a.help && <p className="faint">{a.help}</p>}
          <p className="faint">Pick the service in the QC machine's settings: QC6_AI_PROVIDER = ollama, openai, gemini or anthropic,
            QC6_AI_MODEL = the model to use, and the service's key (QC6_OPENAI_API_KEY, QC6_GEMINI_API_KEY or QC6_ANTHROPIC_API_KEY).</p>
        </>}
      </Panel>

      <Panel title="Extra page checks" labelledBy="c-checks" className="conn">
        <DataTable<Service> caption="Extra page checks" flat columns={SERVICE_COLS("Check")} rowKey={(r) => r.key}
          error={conn.error} onRetry={conn.reload}
          rows={conn.data ? CHECKS.map(([k, name, how]) => ({ key: k, name, how, state: checks[k] ? "On" : "Off" })) : null} />
        <p className="faint">PageSpeed Insights adds real-visitor speed (Chrome UX Report) to the lab scores. When Lighthouse runs on this machine, it's used instead.</p>
      </Panel>

      <Panel title="Pages behind a login form" labelledBy="c-login" className="conn">
        <p>To check pages only signed-in people see, QC can sign in to {site.primary_host} before each check.</p>
        <SiteLoginPanel site={site} />
      </Panel>

      <Panel title="Backlink numbers" labelledBy="c-bl" className="conn">
        <p>Linking domains and backlinks per page from one backlink service, added to All pages for the strongest pages of the latest check.
          Each page costs API credits with the service.</p>
        <DataTable<Service> caption="Backlink services" flat columns={SERVICE_COLS("Service")} rowKey={(r) => r.key}
          error={conn.error} onRetry={conn.reload}
          rows={conn.data ? BACKLINKS.map(([k, name, how]) => ({ key: k, name, how,
            state: conn.data?.backlinks?.[k] ? (conn.data?.backlinks_provider === k ? "In use" : "On") : "Off" })) : null} />
        <p className="faint">With more than one key set, QC6_BACKLINKS = moz, majestic or ahrefs picks the one to use.</p>
        {conn.data?.backlinks_provider && <div className="conn-actions">
          <label>Pages<input type="number" min={1} max={5000} value={blPages} className="w-[100px]! ml-2!"
            onChange={(e) => setBlPages(Math.min(5000, Math.max(1, Number(e.target.value) || 1)))} /></label>
          <button type="button" className="btn primary" disabled={blBusy} onClick={getBacklinks}>{blBusy ? "Asking…" : "Get backlink numbers"}</button>
        </div>}
        {blErr && <p className="error-box" role="alert">{blErr}</p>}
      </Panel>

      <Panel title="Looker Studio / Google Sheets feed" labelledBy="c-feed" className="conn">
        <p>Three CSV files for {site.primary_host} behind a secret link, so a dashboard refreshes by itself: every check (the trend),
          the open problems, and pages per segment. They hold addresses, numbers and problem titles, no page text.</p>
        {feed.error ? <ErrorBox text={feed.error} onRetry={feed.reload} /> : feed.data && <>
          <p role="status">{feed.data.enabled
            ? `On. The link ends in …${feed.data.hint}, made ${feed.data.created_at ? new Date(feed.data.created_at).toLocaleDateString() : ""}.`
            : "Off."}</p>
          {links && <div className="conn-links" role="region" aria-label="Feed links (shown once)">
            <p className="warn-note">Copy these now. QC keeps only a fingerprint of the link and can't show it again.</p>
            {Object.entries(links).map(([n, u]) => <div key={n}><strong>{n}.csv</strong><Code text={u} /></div>)}
            <p className="faint">In Google Sheets put <code>=IMPORTDATA("{links.checks}")</code> in cell A1, then add the sheet
              as a Looker Studio data source. Excel: Data › From Web.</p>
            <p className="faint">For Looker Studio directly, with typed dates and numbers, deploy the QC connector from the
              project's <code>looker</code> folder once (its README has the steps) and paste a link into it.</p>
          </div>}
          {err && <p className="error-box" role="alert">{err}</p>}
          <div className="conn-actions">
            <button type="button" className="btn primary" disabled={busy} onClick={make}>{feed.data.enabled ? "Replace the link" : "Make a feed link"}</button>
            {feed.data.enabled && <button type="button" className="btn" disabled={busy} onClick={stop}>Turn the feed off</button>}
          </div>
        </>}
        {!feed.error && !feed.data && <Skeleton lines={2} label="Loading the feed…" />}
      </Panel>

      <Panel title="Command line and AI assistants" labelledBy="c-cli" className="conn">
        <p>On the QC machine, from the project folder (it uses the same database address as QC):</p>
        <Code text={`python -m qc6.cli check --sitemap https://${site.primary_host}/sitemap.xml --wait --fail-on critical`} />
        <Code text={`python -m qc6.cli problems ${site.primary_host} --severity high`} />
        <p className="faint">Also: sites, status, page, problem (status, owner, comment, ticket), export (report ZIP, CSV, XLSX, workbook or
          crawl file) and open (a crawl file). --json prints data for scripts;
          the exit code is 1 when the check fails or finds problems at the --fail-on level.</p>
        <p>For Claude Desktop, Claude Code, Cursor and other MCP clients, add a stdio server with this command:</p>
        <Code text="python -m qc6.mcp_server" />
        <p className="faint">Set its working folder to this project and QC6_DATABASE_URL (and QC6_AS=you@example.com if there's more than one workspace).
          The assistant can list sites, start a check, follow it, read problems and pages, and move a problem along (status, owner,
          comment, ticket) when the member is an editor. It can't delete anything, and only a check can mark a problem verified.</p>
      </Panel>
      </div>
      </div>
    </div>
  );
}
