import { useEffect, useState } from "react";
import { ApiError, api, type Site, type SiteSort } from "../api";
import { go } from "../main";
import { useViewMotion } from "../motion";
import { Icon, ago, count, useLoad, useToast } from "../ui";
import { DataTable, Field, PageHeader, PartialNotice, RunStatusBadge, type Column } from "../components/ui";

/* WP-3: every site of the workspace in one place. Add a site, find one, see its last check, health, open problems
   and next scheduled check, and open its page. New check still creates a site by itself from the address you give it,
   with the same rule: www.example.com and example.com are one site. */

const SORTS: [SiteSort, string][] = [["name", "Name"], ["host", "Address"], ["last_check", "Last check"], ["created", "Newest"]];

export function SitesView({ onChanged }: { params?: URLSearchParams; onChanged: () => void }) {
  const [q, setQ] = useState("");
  const [typed, setTyped] = useState("");
  const [sort, setSort] = useState<SiteSort>("name");
  const list = useLoad(() => api.sites(q, sort), [q, sort]);
  const me = useLoad(() => api.me(), [], "me");
  const owner = me.data?.member.role === "owner";
  const editor = owner || me.data?.member.role === "editor";
  const twins = useLoad(() => (owner ? api.siteDuplicates() : Promise.resolve({ groups: [] })), [owner]);
  const ref = useViewMotion<HTMLDivElement>([!!list.data]);
  useEffect(() => { const t = window.setTimeout(() => setQ(typed.trim()), 250); return () => window.clearTimeout(t); }, [typed]);

  const open = (s: Site) => go("site", { id: s.id });
  const cols: Column<Site>[] = [
    { key: "site", header: "Site", className: "title", cell: (s) => (
      <a href={`#/site?id=${s.id}`} className="site-cell"><b>{s.primary_host}</b>{s.name !== s.primary_host && <span className="faint">{s.name}</span>}</a>) },
    { key: "last", header: "Last check", cell: (s) => s.last_run
      ? <span className="row" style={{ gap: 8, flexWrap: "wrap" }}><RunStatusBadge status={s.last_run.status} /><span className="faint">{ago(s.last_run.finished_at || s.last_run.created_at)}</span></span>
      : <span className="faint">No check yet</span> },
    { key: "score", header: "Health", numeric: true, cell: (s) => s.score == null ? <span className="faint" title="No completed check yet">–</span> : count(Math.round(s.score)) },
    { key: "open", header: "Open problems", numeric: true, cell: (s) => count(s.open_fixes ?? 0) },
    { key: "next", header: "Next scheduled check", cell: (s) => s.next_check_at ? new Date(s.next_check_at).toLocaleString() : <span className="faint">None</span> },
  ];

  return (
    <div className="view sites" ref={ref}>
      <PageHeader title="Sites" lede="Every website QC checks for this workspace. Open one to see its checks, change its settings or start a new check." />
      {editor && <AddSite onAdded={(id) => { onChanged(); list.reload(); go("site", { id }); }} />}
      {owner && (twins.data?.groups.length ?? 0) > 0 && (
        <PartialNotice>
          <b>{twins.data!.groups.length === 1 ? "One website is" : `${twins.data!.groups.length} websites are`} set up twice</b> (with and without www.),
          from before QC treated them as one site: {twins.data!.groups.map((g) => g.sites.map((s) => s.primary_host).join(" and ")).join("; ")}.
          Their checks stay separate. QC doesn't merge them by itself; delete the one you don't need from its page.
        </PartialNotice>
      )}
      <section className="panel" data-reveal aria-labelledby="sites-h">
        <div className="panel-head sites-tools">
          <h2 id="sites-h" className="section-label">{list.data ? `${count(list.data.sites.length)} site${list.data.sites.length === 1 ? "" : "s"}` : "All sites"}</h2>
          <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
            <label className="sr-only" htmlFor="sites-q">Find a site</label>
            <input id="sites-q" className="input" type="search" placeholder="Find by address or name" value={typed} onChange={(e) => setTyped(e.target.value)} />
            <label className="sr-only" htmlFor="sites-sort">Sort by</label>
            <select id="sites-sort" className="input" value={sort} onChange={(e) => setSort(e.target.value as SiteSort)}>
              {SORTS.map(([k, l]) => <option key={k} value={k}>Sort: {l}</option>)}
            </select>
          </div>
        </div>
        <DataTable caption="Sites" columns={cols} rows={list.data?.sites ?? null} rowKey={(s) => s.id} loading={list.loading}
          error={list.error} onRetry={list.reload} onRowClick={open} className="rt"
          empty={q ? { title: `No site matches "${q}"`, action: <button className="btn" onClick={() => setTyped("")}>Show all sites</button> }
            : { title: "No sites yet", body: "Add a site above, or start a check from a sitemap: QC sets the site up from its address.",
                action: <a className="btn primary" href="#/start"><Icon name="play" />New check</a> }} />
      </section>
    </div>
  );
}

function AddSite({ onAdded }: { onAdded: (id: number) => void }) {
  const [address, setAddress] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [twin, setTwin] = useState<{ id: number; host: string } | null>(null);
  const toast = useToast();
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setErr(null); setTwin(null);
    const base = address.trim();
    let host = base;
    try { host = new URL(base.includes("://") ? base : `https://${base}`).hostname; } catch { /* the server says what's wrong */ }
    try {
      const s = await api.createSite({ name: name.trim() || host, base_url: base });
      toast(`${s.primary_host} added.`);
      setAddress(""); setName("");
      onAdded(s.id);
    } catch (x: any) {
      if (x instanceof ApiError && x.status === 409 && x.data.existing_site_id) setTwin({ id: x.data.existing_site_id, host: x.data.existing_host });
      else setErr(x.detail || x.title || x.message);
    } finally { setBusy(false); }
  };
  return (
    <form className="panel grid add-site" onSubmit={submit} data-reveal aria-labelledby="add-site-h" noValidate>
      <h2 id="add-site-h" className="section-label">Add a site</h2>
      <div className="add-site-fields">
        <Field label="Address" hint="The home page, for example https://www.example.com. www. and without www. are the same site."
          error={err}>
          <input className="input" type="text" inputMode="url" autoComplete="url" required value={address}
            onChange={(e) => { setAddress(e.target.value); setErr(null); setTwin(null); }} />
        </Field>
        <Field label="Name (optional)" hint="Shown in lists. Empty: the address.">
          <input className="input" type="text" maxLength={120} value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
      </div>
      {twin && (
        <div className="notice" role="alert">
          <b>{twin.host} is already set up.</b> Its checks and settings are there.{" "}
          <a className="btn small" href={`#/site?id=${twin.id}`}>Open {twin.host}</a>
        </div>
      )}
      <div><button className="btn primary" type="submit" disabled={busy || !address.trim()}>{busy ? "Adding…" : "Add site"}</button></div>
    </form>
  );
}
