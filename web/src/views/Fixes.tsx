import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api, type AIDraft, type AIText, type Fix, type FixImpact, type FixStatus, type FixVerification, type Member, type SeoState, type Site } from "../api";
import { NotScored, SEO_STATE_HELP, SEO_STATE_LABEL } from "./PageSeo";
import { go } from "../main";
import { flash, slideIn, useViewMotion } from "../motion";
import { DataTable, PageHeader, Pager, SegmentedControl, type Column, type Tone } from "../components/ui";
import { Avatar, ErrorBox, STATUS_TEXT, Sev, count, countMethod, countShort, countText, day, statusPill, useLoad, useToast, EvidenceBadge } from "../ui";

/* The list endpoint returns at most this many rows (worst first); the screen pages through them 50 at a time. */
export const LIST_CAP = 100;
export const PAGE_SIZE = 50;

const VIEWS: [string, string][] = [["needs", "Needs you"], ["verify", "Waiting for check"], ["verified", "Verified"], ["all", "All"]];

export function FixesView({ site, params }: { site: Site; params: URLSearchParams }) {
  const [view, setView] = useState(() => (VIEWS.some(([k]) => k === params.get("view")) ? params.get("view")! : "needs"));
  const [layout, setLayout] = useState<"list" | "board">(() => (params.get("layout") === "board" ? "board" : "list"));
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const linkedCategory = params.get("category") || "";
  const linkedStatus = params.get("seo_status") || "";
  const [category, setCategory] = useState(linkedCategory);
  const [seoStatus, setSeoStatus] = useState(linkedStatus);
  useEffect(() => { if (linkedCategory) setCategory(linkedCategory); }, [linkedCategory]);
  useEffect(() => { if (linkedStatus) setSeoStatus(linkedStatus); }, [linkedStatus]);
  const list = useLoad(() => api.fixes(site.id, layout === "board" ? "all" : view, query, layout === "board" ? 500 : 100, category, seoStatus),
    [site.id, view, query, layout, category, seoStatus]);
  const filtered = !!(category || seoStatus);
  const members = useLoad(() => api.members(), []);
  const openId = Number(params.get("fix")) || null;
  const ref = useViewMotion<HTMLDivElement>([]);
  const [offset, setOffset] = useState(0);
  useEffect(() => setOffset(0), [site.id, view, query, category, seoStatus]);
  const rows = list.data?.fixes || [];
  const shown = rows.slice(offset, offset + PAGE_SIZE);
  const capped = rows.length >= LIST_CAP;
  useEffect(() => { const t = window.setTimeout(() => setQuery(q.trim()), 300); return () => window.clearTimeout(t); }, [q]);

  return (
    <div className="view" ref={ref}>
      <PageHeader title="Problems" lede="Each row is one thing to fix, however many pages it touches. Worst first." />
      <div className="toolbar" data-reveal>
        <SegmentedControl label="Layout" value={layout} onChange={setLayout}
          options={[{ value: "list", label: "List" }, { value: "board", label: "Board" }]} />
        {layout === "list" && <SegmentedControl label="Show" value={view} onChange={setView}
          options={VIEWS.map(([k, label]) => ({ value: k, label, count: list.data ? count(list.data.counts[k]) : null }))} />}
        <label className="sr-only" htmlFor="fix-q">Find a fix</label>
        <input id="fix-q" className="search" type="search" placeholder="Find a fix or page type" value={q} onChange={(e) => setQ(e.target.value)} />
        <label className="sr-only" htmlFor="fix-cat">SEO element</label>
        <select id="fix-cat" className="input fix-filter" value={category} onChange={(e) => setCategory(e.target.value)}>
          <option value="">Every SEO element</option>
          {(list.data?.categories || []).map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
        </select>
        <label className="sr-only" htmlFor="fix-seo">SEO status</label>
        <select id="fix-seo" className="input fix-filter" value={seoStatus} onChange={(e) => setSeoStatus(e.target.value)}
          title="The problem's status in the latest finished whole-site check">
          <option value="">Every SEO status</option>
          {(list.data?.seo_states || ["FAIL", "WARNING", "NOT_TESTED", "PASS", "NOT_APPLICABLE"]).map((s) =>
            <option key={s} value={s}>{SEO_STATE_LABEL[s as SeoState]}</option>)}
        </select>
        {filtered && <button className="btn quiet" onClick={() => { setCategory(""); setSeoStatus(""); }}>Clear filters</button>}
      </div>
      {seoStatus && list.data && <p className="faint fix-filter-note">SEO status in check #{list.data.seo_check ?? "—"}, the latest finished whole-site check. Problems outside the SEO elements have no SEO status.</p>}
      {layout === "board" ? (list.error ? <ErrorBox text={list.error} onRetry={list.reload} />
        : <Board fixes={list.data?.fixes || null} onMoved={list.reload} />) : list.error ? <ErrorBox text={list.error} onRetry={list.reload} /> : (
        <>
        <DataTable<Fix> caption="Problems" wrapClassName="rt rt-fixes" columns={FIX_COLS} rows={list.data ? shown : null} rowKey={(f) => f.id}
          loading={list.loading} onRowClick={(f) => go("fixes", { fix: f.id })}
          rowProps={(f) => ({ tabIndex: 0, "data-fix": f.id, onKeyDown: (e) => { if (e.key === "Enter") go("fixes", { fix: f.id }); } })}
          empty={{ title: filtered ? `No problems in this list match ${[category && `“${list.data?.categories?.find((c) => c.key === category)?.label || category}”`,
            seoStatus && `“${SEO_STATE_LABEL[seoStatus as SeoState] || seoStatus}”`].filter(Boolean).join(" and ")}`
            : view === "needs" ? "Nothing needs you here" : "Nothing in this list",
            body: filtered ? "Change or clear the filters above to see more." : view === "needs" ? "We'll keep checking." : undefined }} />
          {rows.length > PAGE_SIZE && <Pager offset={offset} limit={PAGE_SIZE} count={shown.length} total={rows.length} onPage={setOffset} />}
          {capped && <p className="faint cap-note" role="note">Showing the worst {count(LIST_CAP)}{list.data && list.data.counts[view] > LIST_CAP && !query && !filtered
            ? ` of ${count(list.data.counts[view])}` : ""}. Search or filter to reach the rest.</p>}
        </>
      )}
      {openId && <FixDrawer tickets={!!site.settings?.tickets?.provider} id={openId} members={members.data?.members || []} onChanged={list.reload} />}
    </div>
  );
}

/* One badge per problem (UI-3): where it is in the fix workflow, and, for problems inside the 12 SEO elements, its SEO
   status in the latest whole-site check after a dot. Two facts, one shape; each is a word, never colour alone. */
const FIX_TONE: Record<FixStatus, Tone> = { open: "info", in_progress: "warn", fixed_pending_check: "run", verified: "pass", wont_fix: "na", superseded: "na" };

export function FixStatusBadge({ f }: { f: Pick<Fix, "status" | "regressed" | "seo_status"> }) {
  const regressed = f.regressed && f.status === "open";
  const tone: Tone = regressed ? "fail" : FIX_TONE[f.status] || "info";
  return (
    <span className={`status status-${tone} fix-status`} data-tone={tone} data-status={f.status}>
      <span className="status-mark" aria-hidden="true" />
      {regressed ? "Regressed" : STATUS_TEXT[f.status]}
      {f.seo_status && <><span aria-hidden="true" className="fix-status-dot">·</span>
        <span className="seo-chip fix-seo" data-state={f.seo_status} title={SEO_STATE_HELP[f.seo_status]}>SEO {SEO_STATE_LABEL[f.seo_status].toLowerCase()}</span></>}
    </span>
  );
}

const FIX_COLS: Column<Fix>[] = [
  { key: "sev", header: "Severity", bare: true, cell: (f) => <Sev s={f.severity} /> },
  { key: "title", header: "What's wrong", className: "title", bare: true, cell: (f) => <>{f.title}{f.scored === false && <> <NotScored /></>}<span className="sub">{f.texts.why}</span></> },
  { key: "type", header: "Page type", cell: (f) => (f.template_name ? <span className="chip">{f.template_name}</span> : <span className="faint">Site-wide</span>) },
  { key: "pages", header: "Pages", numeric: true, tdProps: (f) => ({ "data-count": countMethod(f.counts, f.counts_status) }), cell: (f) => <>{count(f.pages_affected)}
    <span className="sub">{f.counts?.count_method === "projected" ? countShort(f.counts, f.pages_affected).split(" · ")[1] : countMethod(f.counts, f.counts_status)}</span></> },
  { key: "owner", header: "Owner", cell: (f) => <span className="owner"><Avatar name={f.owner_name} /><span className={f.owner_name ? "" : "faint"}>{f.owner_name || "Unassigned"}</span></span> },
  { key: "status", header: "Status", bare: true, cell: (f) => <span className="status-line"><FixStatusBadge f={f} /></span> },
];

function FixDrawer({ id, members, onChanged, tickets }: { id: number; members: Member[]; onChanged: () => void; tickets: boolean }) {
  const d = useLoad(() => api.fix(id), [id]);
  const panel = useRef<HTMLElement>(null);
  const back = useRef<HTMLDivElement>(null);
  const closeBtn = useRef<HTMLButtonElement>(null);
  const toast = useToast();
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const close = () => go("fixes");

  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    // the panel's entrance is the CSS drawer-in animation (components.css); only the backdrop fades in here, so the
    // panel is never moved by two animations at once (P7.1)
    slideIn(null, back.current);
    closeBtn.current?.focus();
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") close(); };
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("keydown", esc); prev?.focus?.(); };
  }, []);

  const change = async (body: Record<string, unknown>, msg: string) => {
    setBusy(true);
    try {
      await api.patchFix(id, body);
      toast(msg);
      d.reload(); onChanged();
      flash(document.querySelector(`tr[data-fix="${id}"]`));
    } catch (e: any) { toast(e.detail || e.message); } finally { setBusy(false); }
  };

  // while the check that will judge this fix is under way, refresh the fix every few seconds, so the panel moves on
  // to verified / still open / failed by itself instead of showing "under way" until it is reopened
  const verifying = d.data?.verification?.state === "running";
  useEffect(() => {
    if (!verifying) return;
    const t = window.setInterval(() => d.reload(), 5000);
    return () => window.clearInterval(t);
  }, [verifying]);

  const f: Fix | undefined = d.data?.fix;
  // P7.1: in the same fixed, clipping layer as the shared Drawer, on document.body. Inside the page, the panel was
  // positioned against the document: its entrance slide widened the page, and scrolling the page moved it away.
  return createPortal(
    <div className="drawer-layer">
      <div className="drawer-back" ref={back} onClick={close} />
      <aside className="drawer fix-drawer" ref={panel} role="dialog" aria-modal="true" aria-labelledby="fix-title">
        <div className="row justify-between items-start flex-nowrap">
          <div>{f && <Sev s={f.severity} />}<h2 id="fix-title" className="mt-1.5">{f ? f.title : "Loading…"}</h2></div>
          <button className="btn quiet" ref={closeBtn} onClick={close} aria-label="Close">Close</button>
        </div>
        {d.error && <ErrorBox text={d.error} onRetry={d.reload} />}
        {f && d.data && (
          <>
            <div className="row mt-3">
              <Avatar name={f.owner_name} />
              <label className="sr-only" htmlFor="owner">Owner</label>
              <select id="owner" className="input flex-[0_1_220px]" value={f.owner_id ?? ""} disabled={busy}
                onChange={(e) => e.target.value ? change({ owner_id: Number(e.target.value) }, `${members.find((m) => m.id === Number(e.target.value))?.name} now owns this fix.`)
                  : change({ unassign: true }, "Nobody owns this fix now.")}>
                <option value="">Unassigned</option>
                {members.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
              </select>
              {statusPill(f)}
            </div>
            <div className="qa">
              <div><h3>What's wrong</h3><p>{f.texts.title}.</p><p className="count-text" data-count={countMethod(f.counts, f.counts_status)}>{countText(f.counts, f.pages_affected, f.counts_status)}</p></div>
              <div><h3>Why it matters</h3><p>{f.texts.why}</p></div>
              <div><h3>How to fix</h3><p>{f.texts.fix}</p></div>
              <div><h3>How we'll know</h3><p>{f.texts.verify}</p></div>
            </div>
            {d.data.verification && f.status !== "superseded" && <VerificationSection v={d.data.verification} />}
            {f.status === "verified" && <ImpactSection fixId={id} />}
            <AISection fixId={id} onChanged={() => d.reload()} />
            {f.status === "superseded" && <p className="muted">This issue was replaced by more specific issues (one per address or a more precise check). Its pages, history and ticket are kept here for reference; work on the issues that replaced it.</p>}
            {f.status !== "superseded" && <div className="row">
              {f.status !== "in_progress" && f.status !== "verified" && <button className="btn" disabled={busy} onClick={() => change({ status: "in_progress" }, "Marked as in progress.")}>Start working</button>}
              {["open", "in_progress"].includes(f.status) && <button className="btn primary" disabled={busy} onClick={() => change({ status: "fixed_pending_check" }, "Marked fixed. The next check will confirm it.")}>I've fixed it</button>}
              {f.status !== "verified" && f.source !== "journey" && (() => {
                const v = d.data!.verification;
                const site = v?.scope === "site";
                const running = v?.state === "running";
                return <button className="btn" disabled={busy || (site && running)} title={site && running ? "A whole-site check that will judge this fix is already under way" : undefined}
                  onClick={async () => {
                    setBusy(true);
                    try {
                      const r = await api.recheckFix(id, site);
                      toast(r.scope === "site"
                        ? (r.joined ? `Check ${r.run_id} of the whole site is already under way. It will judge this fix when it finishes.`
                          : `Started check ${r.run_id} of the whole site. The fix is confirmed only if that check reads every sitemap file and the problem is gone.`)
                        : `Checking ${count(r.pages ?? 0)} page${r.pages === 1 ? "" : "s"} now. It's confirmed when every one is clean.`);
                      go("live", { run: r.run_id });
                    } catch (e: any) {
                      if (e.data?.needs === "site_check") d.reload();               // an older view of this fix: show the whole-site option
                      toast(e.detail || e.title || e.message);
                    } finally { setBusy(false); }
                  }}>{site ? "Check the whole site now" : "Check this fix now"}</button>;
              })()}
              {f.status !== "wont_fix" && f.status !== "verified" && <button className="btn quiet" disabled={busy} onClick={() => change({ status: "wont_fix" }, "Marked as won't fix.")}>Won't fix</button>}
              {(f.status === "wont_fix" || f.status === "verified") && <button className="btn" disabled={busy} onClick={() => change({ status: "open" }, "Reopened.")}>Reopen</button>}
              {f.ticket_url ? <a className="btn quiet" href={f.ticket_url} target="_blank" rel="noopener noreferrer">Open ticket</a>
                : tickets && <button className="btn quiet" disabled={busy} onClick={async () => {
                    setBusy(true);
                    try { const t = await api.createTicket(id); toast(`Ticket ${t.key} created.`); d.reload(); onChanged(); }
                    catch (e: any) { toast(e.detail || e.message); } finally { setBusy(false); }
                  }}>Create ticket</button>}
            </div>}
            {d.data.examples.length > 0 && (
              <>
                <p className="section-label mt-5">What a visitor saw</p>
                <div className="thumbs">
                  {d.data.examples.map((x) => <img key={x.screenshot} className="shot" src={api.objectUrl(x.screenshot)} alt={`Screenshot of ${x.page_url}`} loading="lazy" />)}
                </div>
              </>
            )}
            {(d.data.measurements || []).length > 0 && (
              <>
                <p className="section-label mt-5">Measured</p>
                <ul className="measured" aria-label="Measurements behind this fix">
                  {d.data.measurements!.map((m, i) => (
                    <li key={i}>
                      <EvidenceBadge type={m.type} />{" "}
                      <span>{m.metric}: <b className="num">{typeof m.value === "number" ? count(m.value) : m.value}{m.unit === "ms" ? " ms" : m.unit === "bytes" ? " bytes" : m.unit === "g" ? " g" : ""}</b></span>
                      <span className="faint"> · {m.source}{m.device ? `, ${m.device}` : ""}{m.scope === "site" ? ", whole site" : ""}{m.percentile ? `, p${m.percentile}` : ""}</span>
                      {m.limitations && <span className="faint block text-[12px]">{m.limitations}</span>}
                    </li>))}
                </ul>
              </>
            )}
            <p className="section-label mt-5">Example pages ({count(d.data.pages.length)} listed)</p>
            <ul className="m-0 pl-[18px] text-[13px]">
              {d.data.pages.slice(0, 8).map((u) => <li key={u}><a href={`#/page?url=${encodeURIComponent(u)}`} className="mono">{u}</a>
                {d.data!.page_history?.[u] && <span className="seen-before">{d.data!.page_history[u]}</span>}</li>)}
            </ul>
            <p className="section-label mt-5">History</p>
            <ul className="timeline">
              {d.data.events.map((e, i) => <li key={i}><span className="faint mono">{day(e.created_at)}</span><span>{eventText(e, members)}</span></li>)}
            </ul>
            <form className="row mt-4" onSubmit={(e) => { e.preventDefault(); if (comment.trim()) { change({ comment }, "Comment added."); setComment(""); } }}>
              <label className="sr-only" htmlFor="comment">Comment</label>
              <input id="comment" className="input" placeholder="Add a comment for the team" value={comment} onChange={(e) => setComment(e.target.value)} />
              <button className="btn" type="submit" disabled={busy || !comment.trim()}>Comment</button>
            </form>
          </>
        )}
      </aside>
    </div>,
    document.body,
  );
}

// why a check couldn't judge a page (qc6.workers.analysis.page_outcome / visit_outcomes, extras)
const UNSURE: Record<string, string> = {
  fetch_failed: "no answer, a block page or rate limiting", robots_blocked: "blocked by robots.txt", not_fetched: "not fetched",
  unknown: "status unknown", not_parsed: "page not parsed", redirect_unresolved: "redirect didn't resolve",
  rate_limited: "429 too many requests", access_denied: "401 / 403 access denied", http_5xx: "server error 5xx",
  http_4xx: "client error 4xx", http_1xx: "unexpected status", visit_failed: "browser visit failed",
  visit_challenged: "browser visit challenged", visit_skipped: "browser visit skipped",
  visit_no_response: "browser got no HTTP answer", visit_unknown: "browser visit status unknown",
  fetch_error: "page couldn't be fetched (network error)", journey_failed: "journey step failed",
  page_not_fetched: "page couldn't be fetched", nu_error: "HTML checker failed", languagetool_error: "spelling checker failed",
  lighthouse_error: "Lighthouse / PageSpeed failed", js_page_error: "page didn't load for your JavaScript",
  lcp_evidence_missing: "main image not recorded on a resumed visit",
  still_seen: "problem still seen on a page, under the template threshold",
  site_incomplete: "other pages gave no usable answer, so site-wide problems can't be judged",
  checks_incomplete: "some checks didn't run on this page", tool_incomplete: "the tool returned an incomplete result",
  robots_blocked_pages: "pages blocked by robots.txt couldn't be read, so comparisons across pages can't be judged",
  visits_incomplete: "some visits didn't load, so the access challenge can't be confirmed gone",
};

export function eventText(e: { kind: string; detail: any; actor: string | null; run_id?: number | null }, members: Member[]): string {
  const who = e.actor || "The check";
  switch (e.kind) {
    case "found": return `Found on ${count(e.detail?.pages)} page${e.detail?.pages === 1 ? "" : "s"}`;
    case "assigned": return e.detail?.owner_id ? `${who} gave it to ${members.find((m) => m.id === e.detail.owner_id)?.name || "someone"}` : `${who} unassigned it`;
    case "status": return `${who} moved it to ${String(e.detail?.to || "").replace(/_/g, " ")}`;
    case "regressed": return "Found again after it was verified";
    case "verified": return e.detail?.basis === "page_removed"
      ? "The check confirmed it's gone: the page was removed (404 / 410)"
      : "The check confirmed it's fixed";
    case "unverified": return `Not checked this time: ${count(e.detail?.pages)} page${e.detail?.pages === 1 ? "" : "s"} gave no usable answer (${UNSURE[e.detail?.why] || "unknown"}); status kept`;
    case "comment": return `${who}: ${e.detail?.text}`;
    case "ticket": return `${who} linked a ticket`;
    case "remapped": return `Now reported as a more specific issue (was ${e.detail?.from_rule || "a general check"}${e.detail?.v5_code ? `: ${e.detail.v5_code}` : ""}); history kept`;
    case "superseded": return `Replaced by ${count((e.detail?.successors || []).length)} more specific issue${(e.detail?.successors || []).length === 1 ? "" : "s"}`;
    case "replaces": return `Takes over from issue #${e.detail?.fix} (${e.detail?.rule}, was ${String(e.detail?.status || "").replace(/_/g, " ")})`;
    case "remap_reversed": return "The change to a more specific issue was undone";
    case "recheck": return e.detail?.scope === "site"
      ? (e.detail?.joined ? `${who} asked for a whole-site check: joined check ${e.run_id ?? ""} already under way`.trimEnd()
        : `${who} started a whole-site check${e.run_id ? ` (check ${e.run_id})` : ""} to confirm it`)
      : `${e.actor ? `${e.actor} checked` : "Checked"} its ${count(e.detail?.pages)} page${e.detail?.pages === 1 ? "" : "s"} on their own${e.run_id ? ` (check ${e.run_id})` : ""}`;
    default: return e.kind;
  }
}


const VERIFY_LABEL: Record<FixVerification["state"], string> = {
  not_started: "Not checked yet", running: "Check under way", verified: "Verified", still_open: "Still open", failed: "Check didn't finish",
};

/** Where confirming this fix stands. A whole-site fix says why a check of its pages can't confirm it. */
export function VerificationSection({ v }: { v: FixVerification }) {
  const run = v.run;
  return (
    <section className="verify-box" aria-labelledby="verify-h" data-state={v.state}>
      <p className="section-label mt-5" id="verify-h">Confirming the fix</p>
      <p className="m-0"><b>{VERIFY_LABEL[v.state]}</b>
        {run && <> · <a href={`#/live?run=${run.id}`}>check {run.id}</a>{run.whole_site ? " (whole site)" : " (its pages)"}</>}</p>
      {v.reason && <p className="m-0 mt-1">{v.reason}</p>}
      {v.scope === "site" && v.state !== "verified" && <p className="faint m-0 mt-1">{v.why}</p>}
      {v.scope === "journey" && v.state !== "verified" && <p className="faint m-0 mt-1">Journey problems are checked by running the journey again (Journeys, Run now).</p>}
    </section>
  );
}

function AISection({ fixId, onChanged }: { fixId: number; onChanged: () => void }) {
  const st = useLoad(() => api.aiStatus().catch(() => null), []);
  const list = useLoad(() => api.aiDrafts(fixId), [fixId]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [edit, setEdit] = useState<{ id: number; title: string; description: string } | null>(null);
  const toast = useToast();
  const make = async () => {
    setBusy(true); setErr(null);
    try { await api.aiDraft(fixId); list.reload(); } catch (e: any) { setErr(e.detail || e.message); } finally { setBusy(false); }
  };
  const decide = async (a: AIDraft, status: "approved" | "rejected", final?: Partial<AIText>) => {
    try { await api.aiDecide(a.id, status, final); toast(status === "approved" ? "Approved. It's noted on the fix." : "Rejected."); setEdit(null); list.reload(); onChanged(); }
    catch (e: any) { toast(e.detail || e.message); }
  };
  const drafts = list.data?.suggestions || [];
  return (
    <section className="ai-box" aria-labelledby="ai-h">
      <div className="row justify-between">
        <h3 id="ai-h">Draft with {st.data && !st.data.local ? "AI" : "local AI"}</h3>
        <button className="btn small" disabled={busy || !st.data?.ready} onClick={make}>{busy ? "Writing… (can take a minute)" : drafts.length ? "Another draft" : "Write a draft"}</button>
      </div>
      <p className="faint text-[12.5px] mt-1 mx-0 mb-0">
        {st.data?.ready ? (st.data.local ? `Uses ${st.data.model} on your own machine through Ollama. A draft is only a suggestion: approve, edit or reject it.`
          : `Uses ${st.data.model} from ${st.data.provider_name}: this fix's evidence and some of the page's text go to that service. A draft is only a suggestion: approve, edit or reject it.`)
          : st.data?.help || "Checking the AI model…"}</p>
      {err && <div className="error-box mt-2">{err}</div>}
      {drafts.map((a) => {
        const t = a.final || a.draft;
        const editing = edit?.id === a.id;
        return (
          <div className={`ai-draft ${a.status}`} key={a.id}>
            <div className="row justify-between">
              <span className={`pill ${a.status === "approved" ? "good" : a.status === "rejected" ? "bad" : "new"}`}>
                {a.status === "approved" ? `Approved${a.decided_by_name ? ` by ${a.decided_by_name}` : ""}` : a.status === "rejected" ? "Rejected" : "Draft"}</span>
              <span className="faint text-[12px]">{a.model}</span>
            </div>
            {a.kind === "title_description" && (editing ? (
              <div className="grid gap-1.5 mt-2">
                <label className="grid gap-0.5">Title <span className="faint">{edit!.title.length} characters (30-60)</span>
                  <input className="input" value={edit!.title} onChange={(e) => setEdit({ ...edit!, title: e.target.value })} /></label>
                <label className="grid gap-0.5">Description <span className="faint">{edit!.description.length} characters (70-160)</span>
                  <textarea className="input" rows={3} value={edit!.description} onChange={(e) => setEdit({ ...edit!, description: e.target.value })} /></label>
              </div>
            ) : (
              <dl className="ai-td">
                <dt>Title <span className="faint">{(t.title || "").length} characters</span></dt><dd>{t.title}</dd>
                <dt>Description <span className="faint">{(t.description || "").length} characters</span></dt><dd>{t.description}</dd>
              </dl>
            ))}
            {t.warnings?.length > 0 && <ul className="ai-warn">{t.warnings.map((w) => <li key={w}>{w}</li>)}</ul>}
            {t.steps?.length > 0 && <ol className="ai-steps">{t.steps.map((x, i) => <li key={i}>{x}</li>)}</ol>}
            {t.reason && <p className="dim text-[13px] mt-1.5 mx-0 mb-0">{t.reason}</p>}
            <details className="mt-1.5"><summary className="faint cursor-pointer text-[12.5px]">What the model was given</summary>
              <pre className="ai-ev">{JSON.stringify(a.evidence, null, 2)}</pre></details>
            {a.status === "draft" && (
              <div className="row mt-2">
                {editing ? <button className="btn primary small" onClick={() => decide(a, "approved", { title: edit!.title, description: edit!.description })}>Approve my edit</button>
                  : <button className="btn primary small" onClick={() => decide(a, "approved")}>Approve</button>}
                {a.kind === "title_description" && !editing &&
                  <button className="btn small" onClick={() => setEdit({ id: a.id, title: t.title || "", description: t.description || "" })}>Edit</button>}
                <button className="btn quiet small" onClick={() => decide(a, "rejected")}>Reject</button>
              </div>
            )}
          </div>
        );
      })}
    </section>
  );
}


/* Fix board: one column per status. Drag a card, or use its "Move to" menu (keyboard and screen readers). */
const COLUMNS: [FixStatus, string][] = [["open", "Open"], ["in_progress", "In progress"], ["fixed_pending_check", "Fixed: waiting for a check"],
  ["verified", "Verified"], ["wont_fix", "Won't fix"]];

function Board({ fixes, onMoved }: { fixes: Fix[] | null; onMoved: () => void }) {
  const toast = useToast();
  const [over, setOver] = useState<string | null>(null);
  const move = async (f: Fix, to: FixStatus) => {
    if (f.status === to) return;
    if (to === "verified") { toast("Only a check can verify a fix: use \"Check this fix now\" in the fix."); return; }
    try { await api.patchFix(f.id, { status: to }); toast(`Moved to ${COLUMNS.find((c) => c[0] === to)![1]}.`); onMoved(); }
    catch (e: any) { toast(e.detail || e.title || e.message); }
  };
  if (!fixes) return <p className="faint">Loading…</p>;
  return (
    <div className="board" data-reveal>
      {COLUMNS.map(([st, label]) => {
        const items = fixes.filter((f) => f.status === st);
        return (
          <section key={st} className={`board-col ${over === st ? "over" : ""}`} aria-labelledby={`col-${st}`}
            onDragOver={(e) => { e.preventDefault(); setOver(st); }} onDragLeave={() => setOver(null)}
            onDrop={(e) => { e.preventDefault(); setOver(null); const f = fixes.find((x) => x.id === Number(e.dataTransfer.getData("text/plain"))); if (f) move(f, st); }}>
            <h2 id={`col-${st}`}><span>{label}</span><b>{count(items.length)}</b></h2>
            <ul role="list">
              {items.map((f) => (
                <li key={f.id} className="board-card" draggable onDragStart={(e) => e.dataTransfer.setData("text/plain", String(f.id))}>
                  <Sev s={f.severity} />
                  <a href={`#/fixes?fix=${f.id}&layout=board`} className="board-title">{f.title}</a>
                  <span className="faint">{countShort(f.counts, f.pages_affected, f.counts_status)}{f.owner_name ? ` · ${f.owner_name}` : ""}</span>
                  <label className="sr-only" htmlFor={`mv-${f.id}`}>Move fix {f.id} to</label>
                  <select id={`mv-${f.id}`} className="board-move" value={f.status} onChange={(e) => move(f, e.target.value as FixStatus)}>
                    {COLUMNS.map(([k, l]) => <option key={k} value={k} disabled={k === "verified" && f.status !== "verified"}>{l}</option>)}
                  </select>
                </li>
              ))}
              {items.length === 0 && <li className="empty board-empty">Nothing here</li>}
            </ul>
          </section>
        );
      })}
    </div>
  );
}

/* Before / after Search Console figures for a verified fix (14, 28, 60 days). A signal, not proof. */
function ImpactSection({ fixId }: { fixId: number }) {
  const d = useLoad(() => api.fixImpact(fixId), [fixId]);
  const x: FixImpact | null = d.data;
  const signed = (n: number | null | undefined, suffix = "") => (n == null ? "–" : `${n > 0 ? "+" : ""}${n.toLocaleString("en-IN")}${suffix}`);
  return (
    <section className="impact" aria-labelledby="imp-h">
      <h3 id="imp-h">Impact since the fix was confirmed</h3>
      {!x ? <p className="faint">Loading…</p> : x.state !== "ok" ? <p className="faint">{x.text}</p> : (<>
        <div className="stat-row">
          {x.windows.map((w) => (
            <div key={w.days} className="stat">
              <span className="stat-label">{w.days} days</span>
              {w.ready && w.change ? (<>
                <b className={w.change.clicks >= 0 ? "up" : "down"}>{signed(w.change.clicks_pct, "%")}</b>
                <span className="stat-sub">clicks {w.before.clicks.toLocaleString("en-IN")} → {w.after!.clicks.toLocaleString("en-IN")}</span>
                <span className="stat-sub">impressions {signed(w.change.impressions_pct, "%")} · {w.change.position == null || w.change.position === 0 ? "same average rank"
                  : w.change.position < 0 ? `up ${Math.abs(w.change.position)} places` : `down ${w.change.position} places`}</span>
              </>) : (<><b className="muted">…</b><span className="stat-sub">{w.text}</span></>)}
            </div>
          ))}
        </div>
        <p className="faint text-[12.5px] mt-2 mx-0 mb-0">{x.pages} page{x.pages === 1 ? "" : "s"}. {x.text}</p>
      </>)}
    </section>
  );
}
