import { useState } from "react";
import { api, ApiError, type Site, type WiComponentStatus, type WiData, type WiStatusCode } from "../api";
import { DataTable, PageHeader, Panel, StatusBadge, type Column, type Tone } from "../components/ui";
import { useViewMotion } from "../motion";
import { ErrorBox, useLoad, useToast } from "../ui";

/* Website Intelligence (WI-6): the site's component definitions and what the latest check found for each. The WI
   score is separate from the SEO score; nothing here changes it. */
const STATUS: { key: WiStatusCode; label: string; tone: Tone }[] = [
  { key: "PRESENT", label: "Present", tone: "pass" },
  { key: "BROKEN", label: "Broken", tone: "fail" },
  { key: "NOT_PRESENT", label: "Missing", tone: "fail" },
  { key: "DATA_MISMATCH", label: "Data mismatch", tone: "warn" },
  { key: "NOT_VERIFIED", label: "Not verified", tone: "nt" },
  { key: "UNKNOWN", label: "Unknown", tone: "nt" },
];

const EXAMPLE = `# One entry per component. Selectors are CSS; nothing here is sent to the site.
- key: price_block
  type: price
  selectors: [".price"]
  expectation: required
  expected_on: {url_patterns: ["^/product/"]}
# A finance or EMI block: its price, EMI amount, tenure and rate are read from its text by themselves,
# and checked (the EMI fits the price, tenure and rate; its price is the page's price).
- key: finance_offer
  type: finance
  selectors: [".finance"]
# To pin a value to an element, or read an EMI table one row at a time:
#  data:
#    plan_selector: ".emi-row"
#    fields:
#      - {name: emi_amount, selector: ".emi", required: true}
#      - {name: tenure_months, selector: ".months", required: true}
#      - {name: interest_rate}
`;

/** The server's plain-language reason (ApiError detail, else its title), or the error's message. */
const why = (e: unknown) => (e instanceof ApiError ? e.detail || e.title : e instanceof Error ? e.message : String(e));

const CHECK_LABEL: Record<string, string> = {
  emi_arithmetic: "EMI fits price, tenure and rate", price_matches: "Price matches the page", tenure_offered: "Tenure offered by the API",
};

/** WI-9: per component, which values were read on how many pages and how the checks came out. */
function valuesLine(c: WiData["components"][number], labels: Record<string, string>) {
  const read = Object.entries(c.values_read).sort((a, b) => b[1] - a[1])
    .map(([k, n]) => `${labels[k] || k.replace(/_/g, " ")} on ${n.toLocaleString()}`).join(", ");
  const checks = Object.entries(c.checks).map(([k, v]) =>
    `${CHECK_LABEL[k] || k}: ${v.ok.toLocaleString()} passed, ${v.mismatch.toLocaleString()} mismatched, ${v.not_checked.toLocaleString()} not checked`);
  return { read, checks };
}

const PHONE_BAD: WiStatusCode[] = ["BROKEN", "NOT_PRESENT", "DATA_MISMATCH"];
const phoneProblems = (c: WiComponentStatus) => PHONE_BAD.reduce((n, k) => n + (c.phone?.[k] || 0), 0);
function phoneCell(c: WiComponentStatus) {
  if (!c.phone) return <span className="faint">–</span>;
  const read = Object.values(c.phone).reduce((n, v) => n + (v || 0), 0);
  const bad = phoneProblems(c);
  const nv = (c.phone.NOT_VERIFIED || 0) + (c.phone.UNKNOWN || 0);
  return <>{bad ? <StatusBadge tone="fail" label={`${bad.toLocaleString()} with a problem`} /> : <span>{read - nv > 0 ? "No problem" : ""}</span>}
    {nv > 0 && <span className="faint"> {nv.toLocaleString()} not verified</span>}
    <span className="faint"> of {read.toLocaleString()}</span></>;
}

export function ComponentsView({ site }: { site: Site }) {
  const st = useLoad(() => api.wiStatus(site.id), [site.id]);
  const pr = useLoad(() => api.wiPricing(site.id), [site.id]);
  const fin = useLoad(() => api.wiFinance(site.id), [site.id]);
  const vals = useLoad(() => api.wiData(site.id), [site.id]);
  const ref = useViewMotion<HTMLDivElement>([!!st.data]);
  const toast = useToast();
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [opts, setOpts] = useState({ wi_phone: !!site.settings?.wi_phone, wi_screenshots: !!site.settings?.wi_screenshots });
  const setOpt = async (k: "wi_phone" | "wi_screenshots", v: boolean) => {
    setErr(null);
    setOpts((o) => ({ ...o, [k]: v }));               // the box follows the click at once; put back if not saved
    try {
      await api.patchSite(site.id, { [k]: v });
      toast(`${k === "wi_phone" ? "Phone view" : "Screenshots"} ${v ? "on" : "off"} from the next check.`);
    } catch (e) { setOpts((o) => ({ ...o, [k]: !v })); setErr(why(e)); }
  };

  const open = async () => {
    setErr(null);
    if (editing) { setEditing(false); return; }
    try { const t = await api.wiComponentsText(site.id); setText(t.trim() && t.trim() !== "[]" ? t : EXAMPLE); setEditing(true); }
    catch (e) { setErr(why(e)); }
  };
  const save = async () => {
    setErr(null);
    try {
      const out = await api.saveWiComponents(site.id, text);
      toast(`${out.components.length} component definition${out.components.length === 1 ? "" : "s"} saved. They are checked with the next check.`);
      setEditing(false);
      st.reload();
    } catch (e) { setErr(why(e)); }
  };

  const score = st.data?.score.score;
  const header = (
    <PageHeader title="Components"
      lede={<>What your page parts (prices, finance offers, galleries, forms…) look like in the server HTML and in the browser.
        {st.data?.run_id ? <> Component score <b>{score == null ? "not scored yet (nothing decided)" : `${score} / 100`}</b>, separate from the SEO score.</> : null}</>}
      actions={<button className="btn primary" aria-expanded={editing} onClick={open}>{editing ? "Close the editor" : "Edit definitions"}</button>} />
  );
  if (st.error) return <div className="view">{header}<ErrorBox text={st.error} onRetry={st.reload} /></div>;

  const cols: Column<WiComponentStatus>[] = [
    { key: "key", header: "Component", className: "title", sortValue: (c) => c.key,
      cell: (c) => <>{c.label}{!c.defined && <span className="faint"> (no longer defined)</span>}</> },
    { key: "type", header: "Type", sortValue: (c) => c.type || "", cell: (c) => c.type || "–" },
    { key: "pages", header: "Pages", sortValue: (c) => c.pages, cell: (c) => c.pages.toLocaleString() },
    ...STATUS.map((s): Column<WiComponentStatus> => ({
      key: s.key, header: s.label, sortValue: (c) => c.counts[s.key] || 0,
      cell: (c) => (c.counts[s.key] ? <StatusBadge tone={s.tone} label={c.counts[s.key].toLocaleString()} /> : <span className="faint">0</span>) })),
    { key: "sampled", header: "In browser", sortValue: (c) => c.sampled, cell: (c) => c.sampled.toLocaleString() },
    ...(st.data?.components.some((c) => c.phone) ? [{
      key: "phone", header: "On a phone", sortValue: (c: WiComponentStatus) => phoneProblems(c),
      cell: (c: WiComponentStatus) => phoneCell(c) }] : []),
  ];
  const priceRows = Object.entries(pr.data?.components || {});
  const finRows = fin.data?.components || [];
  return (
    <div className="view" ref={ref}>
      {header}
      {editing && (
        <Panel title="Component definitions (YAML)" className="mb-4.5"
          actions={<span className="faint text-[13px]">Selectors are checked before saving. Auto-lead is only read from a signal you name.</span>}>
          <label className="sr-only" htmlFor="wi-defs">Component definitions</label>
          <textarea id="wi-defs" className="input min-h-[260px]" value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} />
          {err && <div className="mt-2.5"><ErrorBox text={err} /></div>}
          <div className="row mt-2.5"><button className="btn primary" onClick={save}>Save definitions</button></div>
        </Panel>
      )}
      {!editing && err && <div className="mb-4.5"><ErrorBox text={err} /></div>}
      <fieldset className="row mb-4.5 gap-4 text-[13px]" aria-label="Browser evidence">
        <label className="row gap-1.5"><input type="checkbox" checked={opts.wi_phone}
          onChange={(e) => setOpt("wi_phone", e.target.checked)} /> Also read the browser sample on a phone screen</label>
        <label className="row gap-1.5"><input type="checkbox" checked={opts.wi_screenshots}
          onChange={(e) => setOpt("wi_screenshots", e.target.checked)} /> Keep screenshots (up to 500 MB per check)</label>
      </fieldset>
      <div className="mb-4.5" data-reveal>
        <DataTable<WiComponentStatus> caption="Components and their status on the latest check" wrapClassName="rt" columns={cols}
          rows={st.data ? st.data.components : null} rowKey={(c) => c.key} loading={st.loading}
          empty={{ title: "No component results yet", body: <>Use Edit definitions to describe your page parts; the next check reads them.</> }} />
      </div>
      {priceRows.length > 0 && (
        <Panel title="Prices across sources" className="mb-4.5"
          actions={<span className="faint text-[13px]">Server HTML, page after scripts, structured data and the page's API, compared as shown.</span>}>
          <ul className="m-0">
            {priceRows.map(([k, v]) => (
              <li key={k}><b>{k}</b>: {v.consistent.toLocaleString()} consistent, {v.mismatch.toLocaleString()} mismatched, {v.not_compared.toLocaleString()} not compared (fewer than two sources)</li>
            ))}
          </ul>
          {pr.data && pr.data.mismatches.length > 0 && (
            <div className="mt-2.5 overflow-x-auto">
            <table className="w-full"><caption className="sr-only">Pages whose price differs between sources</caption>
              <thead><tr><th>Page</th><th>Component</th><th>Amounts</th></tr></thead>
              <tbody>{pr.data.mismatches.map((m) => (
                <tr key={m.component + m.url}><td className="mono break-all">{m.url}</td><td>{m.component}</td>
                  <td>{Object.entries(m.amounts).map(([s, a]) => `${pr.data?.sources?.[s] || s}: ${a}`).join(" · ")}</td></tr>))}</tbody>
            </table>
            </div>
          )}
        </Panel>
      )}
      {vals.data && vals.data.components.length > 0 && (
        <Panel title="Values inside components" className="mb-4.5"
          actions={<span className="faint text-[13px]">Read from what the page, its API and its scripts show; an expected EMI is calculated only to check.</span>}>
          <ul className="m-0">
            {vals.data.components.map((c) => {
              const { read, checks } = valuesLine(c, vals.data?.labels || {});
              return (
                <li key={c.component} className="mb-1.5"><b>{c.component}</b>: {c.pages.toLocaleString()} page{c.pages === 1 ? "" : "s"} read
                  {c.auto && <span className="faint"> (values found in its text)</span>}
                  {read && <> · {read}</>}
                  {(c.pages_with_mismatch > 0 || c.pages_missing_values > 0) && <> · {c.pages_with_mismatch > 0 &&
                    <StatusBadge tone="warn" label={`${c.pages_with_mismatch.toLocaleString()} with values that don't agree`} />}
                    {c.pages_missing_values > 0 && <> <StatusBadge tone="fail" label={`${c.pages_missing_values.toLocaleString()} missing a required value`} /></>}</>}
                  {checks.length > 0 && <div className="faint text-[13px]">{checks.join(" · ")}</div>}
                </li>
              );
            })}
          </ul>
          {vals.data.pages.length > 0 && (
            <div className="mt-2.5 overflow-x-auto rt">
            <table className="w-full"><caption className="sr-only">Pages whose component values have a problem</caption>
              <thead><tr><th>Page</th><th>Component</th><th>Values</th><th>Problem</th></tr></thead>
              <tbody>{vals.data.pages.map((p) => (
                <tr key={p.component + p.url}><td className="mono break-all title">{p.url}</td><td data-label="Component">{p.component}</td>
                  <td data-label="Values">{p.summary || <span className="faint">none read</span>}</td>
                  <td className="title" data-label="Problem">{[...p.missing.map((m) => `Not shown: ${vals.data?.labels?.[m] || m}`), ...p.problems].join("; ")}</td></tr>))}</tbody>
            </table>
            {vals.data.total_pages > vals.data.pages.length &&
              <p className="faint text-[13px] mt-1.5">Showing {vals.data.pages.length.toLocaleString()} of {vals.data.total_pages.toLocaleString()} pages; the component workbook lists them all.</p>}
            </div>
          )}
        </Panel>
      )}
      {finRows.length > 0 && (
        <Panel title="Finance components" className="mb-4.5"
          actions={<span className="faint text-[13px]">Yes / No only from the signal you configured; never from a visible EMI.</span>}>
          <ul className="m-0">
            {finRows.map((f) => (
              <li key={f.component}><b>{f.component}</b>: auto-lead yes {f.auto_lead.YES}, no {f.auto_lead.NO}, unknown {f.auto_lead.UNKNOWN}
                {Object.keys(f.unknown_why).length > 0 && <span className="faint"> ({Object.entries(f.unknown_why).map(([w, n]) => `${w}: ${n}`).join("; ")})</span>}
                {f.pages_with_plans > 0 && <> · plans returned on {f.pages_with_plans} page{f.pages_with_plans === 1 ? "" : "s"}</>}</li>
            ))}
          </ul>
        </Panel>
      )}
    </div>
  );
}
