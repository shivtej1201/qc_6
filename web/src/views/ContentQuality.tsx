import { useState } from "react";
import { api, type ContentIssue, type ContentSummary } from "../api";
import { ErrorBox, count, useLoad } from "../ui";
import { DataTable, FilterBar, Pager, Skeleton, useToast, type Column } from "../components/ui";

/* Content quality of a check (qc6.content_quality): spelling, grammar, punctuation, style, language and duplicate
   findings, every occurrence, each with its confidence and a suggested correction. Nothing on the website is changed:
   a person reviews each finding (approve, reject, false positive, fixed) and a later check revalidates a fix only when
   the page now has the corrected text. Style notes are suggestions, never errors. */

const SEV: Record<string, string> = { high: "High", medium: "Medium", low: "Low", info: "Informational" };
const BAND: Record<string, string> = { high: "High confidence", likely: "Likely", review: "Manual review" };
const PAGE = 50;

function Bars({ label, items }: { label: string; items: [string, number][] }) {
  const max = Math.max(1, ...items.map(([, n]) => n));
  return (
    <figure className="m-0">
      <figcaption className="section-label">{label}</figcaption>
      {items.length === 0 ? <p className="faint">None.</p> : (
        <div className="hbars" role="list">
          {items.map(([k, n]) => (
            <div key={k} className="hbar" role="listitem" title={`${k}: ${count(n)}`}>
              <span>{k}</span>
              <span className="meter-bar cq-bar"><i style={{ width: `${(100 * n) / max}%` }} /></span>
              <b>{count(n)}</b>
            </div>))}
        </div>)}
    </figure>
  );
}

export function ContentQuality({ run }: { run: number }) {
  const sum = useLoad(() => api.contentQuality(run), [run]);
  if (sum.error) {
    return (
      <section className="panel mt-4" aria-labelledby="cq-h">
        <p className="section-label m-0" id="cq-h">Content quality</p>
        {/no content analysis/i.test(sum.error) ? <p className="faint">This check has no content analysis: checks made before content
          quality was added (or with it turned off in the site's settings) don't have one. The next check will.</p>
          : <ErrorBox text={sum.error} onRetry={sum.reload} />}
      </section>);
  }
  if (!sum.data) return <section className="panel mt-4"><Skeleton lines={4} label="Reading the pages' text…" /></section>;
  return <Loaded run={run} s={sum.data} reload={sum.reload} />;
}

function Loaded({ run, s, reload }: { run: number; s: ContentSummary; reload: () => void }) {
  const toast = useToast();
  const [f, setF] = useState<Record<string, string>>({});
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const params = { ...f, q, offset: String(offset), limit: String(PAGE) };
  const list = useLoad(() => api.contentIssues(run, params), [run, JSON.stringify(params)]);
  const set = (k: string, v: string) => { setF((x) => ({ ...x, [k]: v })); setOffset(0); };
  const cat = (k: string) => s.categories[k] || k;
  const lang = (k: string) => s.languages_label[k] || k;
  const stateLabel = Object.fromEntries(s.states.map((x) => [x.key, x.label]));
  const qs = new URLSearchParams(Object.fromEntries(Object.entries({ ...f, q }).filter(([, v]) => v))).toString();

  const decide = async (state: string) => {
    if (!sel.size) return;
    let approved: string | undefined;
    if (state === "approved" && sel.size === 1) {
      const it = list.data?.items.find((x) => sel.has(x.id));
      approved = window.prompt("Approved correction (the text the page should have):", it?.sugg || "") ?? undefined;
      if (approved === undefined) return;
    }
    setBusy(true);
    try {
      const r = await api.contentReview(run, { ids: [...sel], state, ...(approved !== undefined ? { approved_correction: approved } : {}) });
      toast(`${count(r.changed.length)} moved to ${stateLabel[state] || state}` + (r.refused.length ? `; ${count(r.refused.length)} refused (${r.refused[0].why})` : ""));
      setSel(new Set());
      list.reload();
      reload();
    } catch (e) { toast(String((e as Error).message || e)); } finally { setBusy(false); }
  };
  const revalidate = async () => {
    setBusy(true);
    try {
      const r = await api.contentRevalidate(run);
      toast(`Checked ${count(r.checked)} reviewed findings: ${count(r.revalidated)} revalidated, ${count(r.reopened)} reopened`);
      list.reload();
      reload();
    } catch (e) { toast(String((e as Error).message || e)); } finally { setBusy(false); }
  };

  const columns: Column<ContentIssue>[] = [
    { key: "pick", header: "Select", bare: true, cell: (r) => (
      <input type="checkbox" aria-label={`Select the finding ${r.orig}`} checked={sel.has(r.id)}
        onChange={(e) => setSel((x) => { const n = new Set(x); if (e.target.checked) n.add(r.id); else n.delete(r.id); return n; })} />) },
    { key: "orig", header: "Found", cell: (r) => <><b>{r.orig}</b>{r.sugg && <span className="faint"> → {r.sugg}</span>}
      <div className="faint small">{r.sentence}</div></> },
    { key: "cat", header: "Kind", cell: (r) => <>{cat(r.cat)}<div className="faint small mono">{r.rule}</div></> },
    { key: "where", header: "Where", cell: (r) => <><a href={r.url} target="_blank" rel="noreferrer" className="mono small">{r.url}</a>
      <div className="faint small">{r.tag} · {r.section} · {lang(r.lang)}</div></> },
    { key: "conf", header: "Confidence", numeric: true, cell: (r) => <>{r.conf}<div className="faint small">{BAND[r.band] || r.band}</div></> },
    { key: "sev", header: "Severity", cell: (r) => <>{SEV[r.sev] || r.sev}<div className="faint small">{r.prio}</div></> },
    { key: "site", header: "On the site", numeric: true, cell: (r) => <>{count(r.site_occurrences)}<div className="faint small">{count(r.site_pages)} pages</div></> },
    { key: "state", header: "Review", cell: (r) => <>{stateLabel[r.review.state] || r.review.state}{r.change && <div className="faint small">{r.change}</div>}</> },
  ];
  const opts = (o: Record<string, string>): [string, string][] => [["", "Any"], ...Object.entries(o)];
  return (
    <section className="panel mt-4 content-quality" aria-labelledby="cq-h">
      <div className="panel-head">
        <p className="section-label m-0" id="cq-h">Content quality: spelling, grammar, punctuation, language</p>
        <span className="row flex flex-row gap-2">
          <a className="btn small" href={`/api/v2/runs/${run}/content-quality.xlsx`} download
            title="Made while you wait. For a large check, build it in the background on the Reports screen (Report Centre).">Workbook (Excel, 12 sheets)</a>
          <a className="btn small" href={`/api/v2/runs/${run}/content-quality/issues.csv?${qs}`} download>Filtered (CSV)</a>
          {sel.size > 0 && <a className="btn small" href={`/api/v2/runs/${run}/content-quality/issues.csv?ids=${[...sel].join(",")}`} download>Selected (CSV)</a>}
        </span>
      </div>
      <div className="stat-row">
        <div className="stat"><span className="stat-label">Pages analysed</span><b>{count(s.pages)}</b><span className="stat-sub">{count(s.words)} words in {count(s.blocks)} blocks</span></div>
        <div className="stat"><span className="stat-label">Spelling</span><b>{count(s.by_category.spelling || 0)}</b></div>
        <div className="stat"><span className="stat-label">Grammar</span><b>{count(s.by_category.grammar || 0)}</b></div>
        <div className="stat"><span className="stat-label">Punctuation</span><b>{count(s.by_category.punctuation || 0)}</b><span className="stat-sub">{count(s.by_category.style || 0)} style notes (not errors)</span></div>
        <div className="stat"><span className="stat-label">Duplicates</span><b>{count(s.duplicates.exact_blocks + s.duplicates.near_pages)}</b><span className="stat-sub">{count(s.by_category.duplicate || 0)} repeated on a page</span></div>
        <div className="stat"><span className="stat-label">Pages affected</span><b>{count(s.affected_pages)}</b></div>
        <div className="stat"><span className="stat-label">High confidence</span><b>{count(s.by_confidence.high || 0)}</b><span className="stat-sub">{count(s.by_confidence.review || 0)} need a person · {count(s.suppressed)} below {s.bands.review} not listed</span></div>
      </div>
      <div className="grid g-3 gap-3.5 mt-4">
        <Bars label="Findings by kind" items={Object.entries(s.by_category).map(([k, n]) => [cat(k), n] as [string, number]).sort((a, b) => b[1] - a[1])} />
        <Bars label="By severity" items={["high", "medium", "low", "info"].filter((k) => s.by_severity[k]).map((k) => [SEV[k], s.by_severity[k]] as [string, number])} />
        <Bars label="Pages by language" items={Object.entries(s.languages).map(([k, n]) => [lang(k), n] as [string, number]).sort((a, b) => b[1] - a[1])} />
      </div>
      {s.top_mistakes.length > 0 && <>
        <p className="section-label mt-4">Most repeated mistakes</p>
        <ul className="seo-top" role="list">{s.top_mistakes.slice(0, 5).map((t) => (
          <li key={t.rule + t.orig}><b>{t.orig}</b>{t.sugg && <span className="faint"> → {t.sugg}</span>}
            <span className="faint"> · {count(t.n)} times on {count(t.pages)} pages · {cat(t.cat)}</span>{" "}
            <button type="button" className="btn small ghost" onClick={() => { setQ(t.orig); setOffset(0); }}>Show</button></li>))}
        </ul></>}
      {s.conventions.length > 0 && <p className="faint mt-2">Both spellings are used: {s.conventions.map((c) => `${c.a} (${c.a_n}) / ${c.b} (${c.b_n})`).join(", ")}. Both are correct; pick one.</p>}
      {Object.keys(s.change).length > 0 && <p className="faint">Since the previous check: {Object.entries(s.change).map(([k, n]) => `${count(n)} ${k.toLowerCase()}`).join(" · ")}.</p>}
      <div className="mt-4">
        <FilterBar label="Filter content findings" values={f} onChange={set} onClear={() => { setF({}); setQ(""); setOffset(0); }}
          search={{ label: "Search the text", placeholder: "word, sentence or page", value: q, onChange: (v) => { setQ(v); setOffset(0); } }}
          inline={[{ key: "cat", label: "Kind", options: opts(s.categories) },
            { key: "sev", label: "Severity", options: opts(SEV) },
            { key: "state", label: "Review", options: [["", "Any"], ...s.states.map((x) => [x.key, x.label] as [string, string])] }]}
          more={[{ key: "band", label: "Confidence", options: opts(BAND) },
            { key: "lang", label: "Language", options: opts(s.languages_label) },
            { key: "prio", label: "Priority", options: opts({ P1: "P1", P2: "P2", P3: "P3", P4: "P4" }) },
            { key: "section", label: "Section", options: opts({ main: "Main", navigation: "Navigation", header: "Header", footer: "Footer", sidebar: "Sidebar", form: "Form", metadata: "Metadata", images: "Images", "structured data": "Structured data" }) },
            { key: "change", label: "Since last check", options: opts({ New: "New", Unchanged: "Unchanged", "Suggestion changed": "Suggestion changed" }) }]} />
      </div>
      {s.can_edit && (
        <div className="row flex flex-row flex-wrap gap-2 mt-2" role="group" aria-label="Review the selected findings">
          <span className="faint">{count(sel.size)} selected:</span>
          {[["under_review", "Under review"], ["approved", "Approve"], ["fixed", "Mark fixed"], ["rejected", "Reject"], ["false_positive", "False positive"], ["detected", "Reset"]].map(([k, l]) => (
            <button key={k} type="button" className="btn small" disabled={busy || !sel.size} onClick={() => decide(k)}>{l}</button>))}
          <button type="button" className="btn small ghost" disabled={busy} onClick={revalidate}
            title="Fixed findings become revalidated only where this check found the corrected text">Revalidate with this check</button>
        </div>)}
      <DataTable caption="Content findings" columns={columns} rows={list.data?.items ?? null} rowKey={(r) => r.id}
        loading={!list.data && !list.error} error={list.error} onRetry={list.reload}
        empty={{ title: "No findings match", body: "Change the filters, or the pages' text is clean." }}
        footer={list.data && <Pager offset={offset} limit={PAGE} count={list.data.items.length} total={list.data.total} onPage={setOffset} />} />
    </section>
  );
}
