import { useEffect, useState } from "react";
import { api, type InternalTicket, type InternalTickets, type Site } from "../api";
import { useViewMotion } from "../motion";
import { Icon, Sev, count, day, useLoad, useToast } from "../ui";
import { DataTable, Drawer, PageHeader, SegmentedControl, StatusBadge, type Column, type Tone } from "../components/ui";

/* Tickets: one ticket per issue type (all redirecting links, all broken links, each kind of page problem), written from
   the site's ticket template. Every affected URL is in the ticket's attachment (Excel). Mark it raised with the number
   the Ops tool gave it; QC closes it when a check finds none of its addresses failing. */

const VIEWS: [string, string][] = [["to_raise", "To raise"], ["raised", "Raised"], ["closed", "Closed"], ["all", "All"]];
const STATE_TEXT: Record<InternalTicket["state"], string> = { to_raise: "To raise", raised: "Raised", closed: "Closed" };

async function copyText(text: string, what: string, toast: (m: string) => void) {
  try { await navigator.clipboard.writeText(text); toast(`${what} copied.`); }
  catch { toast("Couldn't copy: select the text and press Ctrl+C."); }
}

const STATE_TONE: Record<InternalTicket["state"], Tone> = { to_raise: "warn", raised: "info", closed: "pass" };

const COLS: Column<InternalTicket>[] = [
  { key: "id", header: "Ticket", className: "mono nowrap", sortValue: (t) => t.ticket_id, cell: (t) => t.ticket_id },
  { key: "sev", header: "Severity", sortValue: (t) => SEV_RANK[t.severity] ?? 9, cell: (t) => <Sev s={t.severity} /> },
  { key: "issue", header: "Issue", className: "title", bare: true, cell: (t) => <>{t.template_name || t.component ? t.issue.split(" · ")[0] : t.issue}
    <span className="sub">{t.component ? `${t.component} · ${t.template_name} · ` : ""}{t.affected}</span></> },
  { key: "type", header: "Type", cell: (t) => <span className="faint">{t.type}</span> },
  { key: "state", header: "State", cell: (t) => <StatusBadge tone={STATE_TONE[t.state]} label={`${STATE_TEXT[t.state]}${t.raised_ref ? `: ${t.raised_ref}` : ""}`} /> },
];
const SEV_RANK: Record<string, number> = { critical: 0, high: 1, medium: 2, low: 3 };

export function TicketsView({ site, params }: { site: Site; params: URLSearchParams }) {
  const [view, setView] = useState(() => (VIEWS.some(([k]) => k === params.get("view")) ? params.get("view")! : "to_raise"));
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [openId, setOpenId] = useState<number | null>(() => Number(params.get("t")) || null);
  const [editing, setEditing] = useState(false);
  const [grouping, setGrouping] = useState(false);
  const toast = useToast();
  const list = useLoad(() => api.internalTickets(site.id, view, query), [site.id, view, query]);
  const ref = useViewMotion<HTMLDivElement>([]);
  useEffect(() => { const t = window.setTimeout(() => setQuery(q.trim()), 300); return () => window.clearTimeout(t); }, [q]);
  const d = list.data;
  const open = d?.tickets.find((t) => t.id === openId) || null;
  const group = async (g: "template_component" | "issue_type") => {
    setGrouping(true);
    try { await api.setTicketGrouping(site.id, g); list.reload(); }
    catch (e: any) { toast(e.detail || e.title || e.message); }
    finally { setGrouping(false); }
  };

  return (
    <div className="view" ref={ref}>
      <PageHeader title="Tickets"
        lede={<>One ticket per template, page component and issue, for example "links that redirect · Header · site-wide"
          or "missing price · Product schema · PDP", with every affected page and URL in its attachment.
          Copy the ticket into the Ops team's tool, attach the sheet, then mark it raised with the number it got.
          QC closes it when a check finds the issue fixed.</>}
        actions={<>
          <a className="btn" href={`/api/v2/sites/${site.id}/internal-tickets.csv?view=${view}`} download><Icon name="page" />Download as sheet</a>
          <button type="button" className="btn" aria-expanded={editing} onClick={() => setEditing(!editing)}><Icon name="settings" />Ticket template</button>
        </>} />

      {editing && d && <TemplateEditor siteId={site.id} data={d} onSaved={() => { list.reload(); }} onClose={() => setEditing(false)} />}

      <div className="toolbar" data-reveal>
        <SegmentedControl label="Show" value={view} onChange={(v) => { setView(v); setOpenId(null); }}
          options={VIEWS.map(([k, label]) => ({ value: k, label, count: d ? count(d.counts[k] || 0) : null }))} />
        {d && <SegmentedControl label="Group tickets by" value={d.grouping === "issue_type" ? "issue_type" : "template_component"}
          onChange={(g) => { if (!grouping) group(g); }}
          options={[{ value: "template_component", label: "Template + component" }, { value: "issue_type", label: "One per issue" }]} />}
        <label className="sr-only" htmlFor="ticket-q">Find a ticket</label>
        <input id="ticket-q" className="search" type="search" placeholder="Find a ticket: QC-0042, a word, an Ops number" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>

      <DataTable<InternalTicket> caption="Tickets" columns={COLS} rows={d?.tickets ?? null} rowKey={(t) => t.id}
        loading={list.loading} error={list.error} onRetry={list.reload} onRowClick={(t) => setOpenId(t.id)}
        rowProps={(t) => ({ tabIndex: 0, "aria-current": t.id === openId ? "true" : undefined, onKeyDown: (e) => { if (e.key === "Enter") setOpenId(t.id); } })}
        empty={{ title: view === "to_raise" ? "Nothing waiting to be raised" : "No tickets here", body: query ? "Try another search." : undefined }} />

      <Drawer title={open ? `${open.ticket_id} · ${open.issue}` : "Ticket"} open={!!open} onClose={() => setOpenId(null)} wide>
        {open && <TicketBody siteId={site.id} t={open} onChanged={list.reload} />}
      </Drawer>
    </div>
  );
}

function TicketBody({ siteId, t, onChanged }: { siteId: number; t: InternalTicket; onChanged: () => void }) {
  const toast = useToast();
  const [refText, setRefText] = useState(t.raised_ref || "");
  const [busy, setBusy] = useState(false);
  useEffect(() => setRefText(t.raised_ref || ""), [t.id, t.raised_ref]);
  const save = async (value: string) => {
    setBusy(true);
    try { await api.markRaised(siteId, t.id, value); toast(value ? `${t.ticket_id} marked raised as ${value}.` : `${t.ticket_id} is back in To raise.`); onChanged(); }
    catch (e: any) { toast(e.detail || e.title || e.message); }
    finally { setBusy(false); }
  };
  const panel = `tk-${t.id}`;
  return (
    <div className="ticket-body ticket" id={panel}>
      <p className="m-0!"><Sev s={t.severity} /> <StatusBadge tone={STATE_TONE[t.state]} label={`${STATE_TEXT[t.state]}${t.raised_ref ? `: ${t.raised_ref}` : ""}`} /></p>
      <p className="faint m-0!">{t.priority} · {t.type} · {t.affected}
        {t.regressed ? " · came back after a fix" : ""}{t.raised_at ? ` · raised ${day(t.raised_at)}` : ""}</p>
      <label className="ticket-label" htmlFor={`${panel}-title`}>Title</label>
      <div className="ticket-title"><input id={`${panel}-title`} readOnly value={t.title} onFocus={(e) => e.target.select()} />
        <button type="button" className="btn" onClick={() => copyText(t.title, "Title", toast)}>Copy title</button></div>
      <label className="ticket-label" htmlFor={`${panel}-text`}>Ticket</label>
      <textarea id={`${panel}-text`} readOnly rows={16} value={t.text} onFocus={(e) => e.target.select()} />
      <div className="row flex-wrap!">
        <button type="button" className="btn primary" onClick={() => copyText(`${t.title}\n\n${t.text}`, "Ticket", toast)}><Icon name="page" />Copy the whole ticket</button>
        <a className="btn" href={`/api/v2/sites/${siteId}/internal-tickets/${t.id}/attachment.xlsx`} download={t.attachment}>
          <Icon name="page" />Download attachment (Excel)</a>
      </div>
      {t.state !== "closed" && (
        <form className="raise-form" onSubmit={(e) => { e.preventDefault(); save(refText.trim()); }}>
          <label htmlFor={`${panel}-ref`}>Ops ticket number</label>
          <input id={`${panel}-ref`} value={refText} maxLength={120} placeholder="e.g. OPS-1234" onChange={(e) => setRefText(e.target.value)} />
          <button className="btn" disabled={busy || !refText.trim() || refText.trim() === (t.raised_ref || "")}>Mark raised</button>
          {t.raised_ref && <button type="button" className="btn quiet" disabled={busy} onClick={() => { setRefText(""); save(""); }}>Not raised</button>}
        </form>
      )}
    </div>
  );
}

function TemplateEditor({ siteId, data, onSaved, onClose }: { siteId: number; data: InternalTickets; onSaved: () => void; onClose: () => void }) {
  const toast = useToast();
  const [title, setTitle] = useState(data.template.title);
  const [body, setBody] = useState(data.template.body);
  const [busy, setBusy] = useState(false);
  const save = async (t: string, b: string, msg: string) => {
    setBusy(true);
    try { const r = await api.saveTicketTemplate(siteId, t, b); setTitle(r.title); setBody(r.body); toast(msg); onSaved(); }
    catch (e: any) { toast(e.detail || e.title || e.message); }
    finally { setBusy(false); }
  };
  return (
    <section className="panel ticket template-editor mb-4!" aria-labelledby="tpl-h">
      <div className="panel-head"><h2 id="tpl-h">Ticket template</h2>
        <span className="faint">{data.template.is_default ? "QC's template" : "Your template"} · used for every ticket of this site</span></div>
      <label className="ticket-label" htmlFor="tpl-title">Title</label>
      <input id="tpl-title" value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} />
      <label className="ticket-label" htmlFor="tpl-body">Ticket text</label>
      <textarea id="tpl-body" rows={18} value={body} onChange={(e) => setBody(e.target.value)} />
      <details className="placeholders"><summary>What you can put in {"{braces}"}</summary>
        <dl>{data.placeholders.map((p) => <div key={p.name}><dt className="mono">{`{${p.name}}`}</dt><dd>{p.means}</dd></div>)}</dl>
      </details>
      <div className="row flex-wrap!">
        <button className="btn primary" disabled={busy} onClick={() => save(title, body, "Template saved. Every ticket now uses it.")}>Save template</button>
        {!data.template.is_default && <button className="btn" disabled={busy} onClick={() => save("", "", "Back to QC's template.")}>Use QC's template</button>}
        <button className="btn quiet" onClick={onClose}>Close</button>
      </div>
    </section>
  );
}
