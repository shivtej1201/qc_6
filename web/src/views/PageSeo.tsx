import { Fragment, useEffect, useState } from "react";
import { api, type LangVerdict, type MobileVerdict, type PageSeo, type RelSide, type RelVerdict, type SeoCard, type SeoElements, type SeoRelations, type SeoState, type Site } from "../api";
import { ErrorBox, Sev, day, useLoad } from "../ui";
import { Skeleton } from "../components/ui";

/* SEO-1a: one status per SEO element of this page in one check. Every state comes from the check's own findings and the
   record of what its checkers judged (qc6/seo_status.py); nothing here is guessed from the absence of a finding. */
export const SEO_STATE_LABEL: Record<SeoState, string> = {
  FAIL: "Fail", WARNING: "Warning", NOT_TESTED: "Not tested", PASS: "Pass", NOT_APPLICABLE: "Not applicable",
};
export const SEO_STATE_HELP: Record<SeoState, string> = {
  FAIL: "A critical or high problem was found",
  WARNING: "A medium or low problem was found",
  NOT_TESTED: "The check couldn't judge it (page didn't answer, checker didn't run or failed, or the answer was incomplete)",
  PASS: "The checker ran on this page and found nothing",
  NOT_APPLICABLE: "Nothing to judge on this page (e.g. no images, page removed, not HTML)",
};
const PILL: Record<SeoState, string> = { FAIL: "bad", WARNING: "warn", NOT_TESTED: "", PASS: "good", NOT_APPLICABLE: "" };
const OUTCOME: Record<string, string> = {
  evaluated: "evaluated", unverified: "evaluated, couldn't verify", skipped: "not run", error: "checker failed",
  incomplete: "incomplete", not_applicable: "not applicable", not_recorded: "not recorded",
};

export function SeoChip({ s }: { s: SeoState }) {
  return <span className={`pill seo-chip ${PILL[s]}`} data-state={s} title={SEO_STATE_HELP[s]}>{SEO_STATE_LABEL[s]}</span>;
}

/* SEO-1c: new rules are shown but not counted in the health score (qc6/domain/score_scope.py). */
export function NotScored() {
  return <span className="pill not-scored" title="Shown for review; not counted in the health score">Not scored</span>;
}

function show(v: unknown): string {
  if (v === null || v === undefined || v === "") return "—";
  return String(v);
}

const CAP_NOTE = (el: SeoElements, ...keys: string[]) =>
  keys.some((k) => el.data?.truncated.includes(k)) ? <p className="seo-ev-note">List cut short: the page has more than QC keeps.</p> : null;

/* SEO-1b: what QC found in the page's HTML for this element, each value with where it was found. */
function Evidence({ k, el }: { k: string; el: SeoElements }) {
  const d = el.data;
  const yesno = (b: boolean) => (b ? "yes" : "no");
  let body: JSX.Element | null = null;
  if (k === "url") {
    const u = el.url;
    body = <dl className="kv seo-actual"><dt>Path</dt><dd className="mono">{u.path}</dd><dt>Segments</dt><dd>{u.segments.length ? u.segments.join(" / ") : "none"}</dd>
      <dt>Query</dt><dd>{u.query.length ? u.query.map((q) => `${q.name}=${q.value}`).join(" & ") : "none"}</dd>
      <dt>Trailing slash</dt><dd>{yesno(u.trailing_slash)}</dd><dt>Encoded / non-ASCII</dt><dd>{yesno(u.percent_encoded)} / {yesno(u.non_ascii)}</dd></dl>;
  } else if (!d) {
    return null;
  } else if (k === "title" || k === "description") {
    const t = d[k];
    body = <p className="seo-ev-line">{!t.present ? `No ${k} tag in the HTML` : t.empty ? `A ${k} tag that is empty` : `“${t.text}”`}{t.count > 1 ? ` · ${t.count} ${k} tags` : ""}</p>;
  } else if (k === "indexing") {
    const h = el.x_robots_header || [];
    body = <ul className="seo-ev-list">
      {d.robots_meta.map((m, i) => <li key={`m${i}`}><span className="chip">meta {m.name}</span> {m.directives.join(", ") || "(empty)"}{m.where === "body" ? " · in <body>" : ""}</li>)}
      {h.map((x, i) => <li key={`h${i}`}><span className="chip">X-Robots-Tag{x.bot !== "all" ? ` ${x.bot}` : ""}</span> {x.directives.join(", ")}</li>)}
      {!d.robots_meta.length && !h.length && <li>No robots meta tag and no X-Robots-Tag header</li>}</ul>;
  } else if (k === "canonical") {
    body = <ul className="seo-ev-list">{d.canonicals.length ? d.canonicals.map((c, i) => <li key={i}><span className="mono">{c.href || "(empty href)"}</span>
      <span className="sub">{c.resolved && c.resolved !== c.href ? `→ ${c.resolved} · ` : ""}{c.host ? `${c.host} · ` : ""}in &lt;{c.where}&gt;, line {c.line}</span></li>)
      : <li>No canonical link in the HTML</li>}{d.canonicals.length > 1 && <li><b>{d.canonicals.length}{d.truncated.includes("canonicals") ? "+" : ""} canonical declarations</b></li>}</ul>;
  } else if (k === "headings") {
    body = <ol className="seo-outline">{d.headings.length ? d.headings.map((h) => <li key={h.pos} style={{ paddingLeft: (h.level - 1) * 12 }}>
      <span className="chip">H{h.level}</span> {h.empty ? <i>(empty)</i> : h.text}{h.from_alt ? <span className="sub">text from an image alt</span> : null}</li>)
      : <li>No headings</li>}</ol>;
  } else if (k === "images") {
    const a = d.images_alt;
    body = <><dl className="kv seo-actual"><dt>Images</dt><dd>{a.images}</dd><dt>No alt attribute</dt><dd>{a.missing}</dd>
      <dt>alt="" (decorative)</dt><dd>{a.empty}</dd><dt>File-name-like alt</dt><dd>{a.filename_like}</dd></dl>
      {a.examples.length > 0 && <ul className="seo-ev-list">{a.examples.map((x, i) => <li key={i} className="mono">{x.src}{x.alt ? ` · “${x.alt}”` : " · no alt"}</li>)}</ul>}
      <p className="seo-ev-note">From the page HTML; the image files themselves aren't checked here.</p></>;
  } else if (k === "language") {
    body = <ul className="seo-ev-list">{d.hreflang.length ? d.hreflang.map((h, i) => <li key={i}><span className="chip">{h.lang}</span> <span className="mono">{h.href}</span>
      {h.media ? <span className="sub">media: {h.media}</span> : null}</li>) : <li>No hreflang links in the HTML</li>}</ul>;
  } else if (k === "schema") {
    const st = d.structured;
    body = <><ul className="seo-ev-list">
      {st.jsonld.map((n, i) => <li key={`j${i}`}><span className="chip">JSON-LD</span> {n.types.join(", ")}{n.id ? ` · @id ${n.id}` : ""}
        {n.props.length > 0 && <span className="sub">{n.props.join(", ")}</span>}</li>)}
      {st.jsonld_invalid > 0 && <li><span className="chip">JSON-LD</span> {st.jsonld_invalid} block{st.jsonld_invalid > 1 ? "s" : ""} that can't be read</li>}
      {st.microdata.map((m, i) => <li key={`m${i}`}><span className="chip">Microdata</span> {m.itemtype || "(no itemtype)"}</li>)}
      {st.microdata_props.length > 0 && <li><span className="chip">Microdata</span> properties: {st.microdata_props.join(", ")}</li>}
      {st.rdfa.map((r, i) => <li key={`r${i}`}><span className="chip">RDFa</span> {r.typeof}{r.vocab ? ` · ${r.vocab}` : ""}</li>)}
      {st.rdfa_props.length > 0 && <li><span className="chip">RDFa</span> properties: {st.rdfa_props.join(", ")}</li>}
      {!st.jsonld.length && !st.jsonld_invalid && !st.microdata.length && !st.rdfa.length && <li>No structured data in the HTML</li>}</ul>
      <p className="seo-ev-note">Types and properties found; not a full structured-data validation.</p></>;
  }
  if (!body) return null;
  const caps: Record<string, string[]> = { canonical: ["canonicals"], headings: ["headings"], language: ["hreflang"], indexing: ["robots"],
    schema: ["jsonld", "jsonld_props", "microdata", "rdfa", "props"] };
  return <div className="seo-evidence" data-ev={k}><p className="section-label">Found on the page</p>{body}{CAP_NOTE(el, ...(caps[k] || []))}</div>;
}

/* UI-2: each element is one row of an accordion: name, status and problem count on the row; what was expected, found
   and what to do inside. Elements with problems start open. */
export const opensByDefault = (s: SeoState) => s === "FAIL" || s === "WARNING";

function Card({ c, el, open, onToggle }: { c: SeoCard; el?: SeoElements; open: boolean; onToggle: (open: boolean) => void }) {
  const nt = c.rules.filter((r) => r.state === "NOT_TESTED");
  const why = c.state === "NOT_TESTED" && nt.length ? nt[0].reason_text : "";
  return (
    <li className="seo-card" data-key={c.key} data-state={c.state}>
      <details className="seo-acc" open={open} onToggle={(e) => { const o = (e.currentTarget as HTMLDetailsElement).open; if (o !== open) onToggle(o); }}>
      <summary className="seo-card-head">
        <h3>{c.label}</h3>
        <SeoChip s={c.state} />
        <span className="seo-acc-n faint">{c.finding_count === 0 ? "" : `${c.finding_count} problem${c.finding_count === 1 ? "" : "s"}`}</span>
      </summary>
      <div className="seo-acc-body">
      <p className="seo-expected">{c.expected}</p>
      {c.actual.length > 0 && (
        <dl className="kv seo-actual">{c.actual.map((a) => <Fragment key={a.label}><dt>{a.label}</dt><dd>{show(a.value)}</dd></Fragment>)}</dl>
      )}
      {el && <Evidence k={c.key} el={el} />}
      <p className="seo-findings">
        {c.finding_count === 0 ? "No problems found" : <>{c.finding_count} problem{c.finding_count === 1 ? "" : "s"} found {c.severity && <Sev s={c.severity} />}</>}
      </p>
      {why && <p className="seo-why">{why}</p>}
      {c.recommendations.length > 0 && (
        <div className="seo-recs">
          <p className="section-label">What to do</p>
          <ul>{c.recommendations.map((r) => <li key={r.fix_id}>{r.text}{r.why && <span className="sub">{r.why}</span>}</li>)}</ul>
        </div>
      )}
      <details className="seo-rules">
        <summary>Evidence: {c.rules.length} checks</summary>
        <ul>
          {c.rules.map((r) => (
            <li key={r.rule} data-rule={r.rule} data-state={r.state}>
              <SeoChip s={r.state} /> <span className="mono">{r.rule}</span>{r.scored === false && <> <NotScored /></>}
              <span className="sub">{OUTCOME[r.outcome] || r.outcome}{r.reason_text ? ` · ${r.reason_text}` : ""}</span>
              {r.findings.map((f) => (
                <span className="sub" key={f.fix_id}><a href={`#/fixes?fix=${f.fix_id}`}>{f.title}</a>{f.detail ? ` · ${f.detail}` : ""}</span>
              ))}
            </li>
          ))}
        </ul>
      </details>
      {c.finding_count > 0 && <a className="seo-more" href={`#/fixes?view=all&category=${c.key}`}>All {c.label.toLowerCase()} problems on the site</a>}
      </div>
      </details>
    </li>
  );
}

const VERDICT: Record<RelVerdict, string> = {
  same: "Same content", variant: "Variant of the target", mismatch: "Different page", review: "Unclear: review",
  not_tested: "Target not checked", target_unusable: "Target broken, redirected or noindex", mobile_pair: "Mobile page of the target",
};
const VERDICT_PILL: Record<RelVerdict, string> = { same: "good", variant: "good", mismatch: "bad", review: "warn", not_tested: "", target_unusable: "bad", mobile_pair: "" };

function pct(v: number | null | undefined) {
  return v === null || v === undefined ? "—" : `${Math.round(v * 100)} %`;
}

function Side({ label, s }: { label: string; s: RelSide | { url: string } }) {
  const full = "title" in s;
  return (
    <div className="rel-side">
      <p className="section-label">{label}</p>
      <p className="rel-url"><a className="mono" href={`#/page?url=${encodeURIComponent(s.url)}`}>{s.url}</a></p>
      {full ? (
        <dl className="kv">
          <dt>Status</dt><dd>{show(s.status)}{s.indexable ? "" : " · noindex"}</dd>
          <dt>Title</dt><dd>{show(s.title)}</dd>
          <dt>H1</dt><dd>{show(s.h1)}</dd>
          <dt>Canonical</dt><dd className="mono">{show(s.canonical)}</dd>
          {s.product_id && <><dt>Product id</dt><dd className="mono">{s.product_id}</dd></>}
        </dl>
      ) : <p className="faint">Not fetched with HTML in this check.</p>}
    </div>
  );
}

/* SEO-1c: related pages are explicit relationships only — the canonical this page names, the pages that name this
   page as theirs and (SEO-1c.2) the mobile and language versions it names. Similar-looking addresses are never treated
   as related. */
const MOBILE: Record<MobileVerdict, string> = {
  pair_ok: "Pair confirmed", pair_mismatch: "Pair differs", not_reciprocal: "Canonical doesn't point back", not_tested: "Mobile page not checked",
};
const MOBILE_PILL: Record<MobileVerdict, string> = { pair_ok: "good", pair_mismatch: "warn", not_reciprocal: "warn", not_tested: "" };
const LANG: Record<LangVerdict, string> = { lang_ok: "Language matches", lang_mismatch: "Other language", not_tested: "Not checked" };
const LANG_PILL: Record<LangVerdict, string> = { lang_ok: "good", lang_mismatch: "warn", not_tested: "" };

/* SEO-1c.2: a desktop page and the separate mobile page it names (rel=alternate media), both sides shown. */
function MobilePairs({ rel }: { rel: SeoRelations }) {
  if (!rel.mobile?.length) return null;
  return (
    <div className="rel-mobile">
      {rel.mobile.map((m) => (
        <div className="rel-own" key={m.desktop_url + m.mobile_url} data-verdict={m.verdict} data-kind="mobile">
          <p><strong>Mobile version</strong> <span className={`pill ${MOBILE_PILL[m.verdict]}`} data-verdict={m.verdict}>{MOBILE[m.verdict]}</span></p>
          <p className="sub">{m.explanation}</p>
          <div className="rel-sides"><Side label="Desktop page" s={m.source} /><Side label="Mobile page" s={m.target} /></div>
          <p className="seo-ev-note">Named with media “{m.media}”{m.cross_host ? " · on another host" : ""}.</p>
        </div>
      ))}
    </div>
  );
}

/* SEO-1c.2: each hreflang annotation against the target page's own lang attribute. */
function LangVersions({ rel }: { rel: SeoRelations }) {
  if (!rel.hreflang?.length) return null;
  return (
    <div className="rel-in" data-kind="hreflang">
      <p><strong>{rel.hreflang_count} language version{rel.hreflang_count === 1 ? "" : "s"} named by this page</strong></p>
      <ul>{rel.hreflang.map((h) => (
        <li key={h.target_url + h.lang} data-verdict={h.verdict}>
          <span className={`pill ${LANG_PILL[h.verdict]}`}>{LANG[h.verdict]}</span>{" "}
          <span className="mono">{h.lang}</span> → <a className="mono" href={`#/page?url=${encodeURIComponent(h.target_url)}`}>{h.target_url}</a>
          <span className="sub">Page says lang={h.target_lang || "—"} · {h.explanation}</span>
        </li>))}
      </ul>
      {rel.hreflang_capped && <p className="seo-ev-note">Showing {rel.hreflang.length} of {rel.hreflang_count}: all that don't match or weren't checked first, then up to 10 that match.</p>}
    </div>
  );
}

function RelatedPages({ rel }: { rel: SeoRelations }) {
  const c = rel.canonical;
  const extra = (rel.mobile?.length || 0) + (rel.hreflang?.length || 0);
  if (!c && rel.named_by_count === 0 && !extra) return <p className="empty">This page names itself (or nothing) as canonical, no other page names it, and it names no mobile or language versions.</p>;
  return (
    <div className="rel">
      <MobilePairs rel={rel} />
      <LangVersions rel={rel} />
      {c && (
        <div className="rel-own" data-verdict={c.verdict}>
          <p><strong>Canonical target</strong> <span className={`pill ${VERDICT_PILL[c.verdict]}`} data-verdict={c.verdict}>{VERDICT[c.verdict]}</span></p>
          <p className="sub">{c.explanation}</p>
          <div className="rel-sides"><Side label="This page" s={c.source} /><Side label="Canonical target" s={c.target} /></div>
          {c.verdict !== "not_tested" && c.verdict !== "target_unusable" && (
            <dl className="kv rel-signals">
              <dt>Title alike</dt><dd>{pct(c.title_similarity)}</dd>
              <dt>H1 alike</dt><dd>{pct(c.h1_similarity)}</dd>
              <dt>Text difference</dt><dd>{c.text_distance_bits === null || c.text_distance_bits === undefined ? "—" : `${c.text_distance_bits} of 64 bits`}</dd>
              <dt>Same page type</dt><dd>{c.same_template === null || c.same_template === undefined ? "—" : c.same_template ? "yes" : "no"}</dd>
              {c.url_variant && <><dt>Address</dt><dd>parameter, slash or letter-case variant</dd></>}
              {c.mobile_pair && <><dt>Mobile</dt><dd>the target names this page as its mobile version</dd></>}
            </dl>
          )}
          {c.loop && <p className="sub" data-loop>Canonicals go round: <span className="mono">{[...c.loop, c.loop[0]].join(" → ")}</span></p>}
          {c.group_size && c.group_size > 1 && <p className="sub">{c.group_size} pages name the same canonical.</p>}
          <p className="seo-ev-note">How: {c.method}.</p>
        </div>
      )}
      {rel.named_by_count > 0 && (
        <div className="rel-in">
          <p><strong>{rel.named_by_count} page{rel.named_by_count === 1 ? "" : "s"} name this page as canonical</strong></p>
          <ul>{rel.named_by.map((x) => (
            <li key={x.source_url} data-verdict={x.verdict}>
              <span className={`pill ${VERDICT_PILL[x.verdict]}`}>{VERDICT[x.verdict]}</span>{" "}
              <a className="mono" href={`#/page?url=${encodeURIComponent(x.source_url)}`}>{x.source_url}</a>
              {x.title && <span className="sub">{x.title}</span>}
            </li>))}
          </ul>
          {rel.named_by_capped && <p className="seo-ev-note">Showing {rel.named_by.length} of {rel.named_by_count}; pages with a different page first.</p>}
        </div>
      )}
    </div>
  );
}

export type PageSeoLoad = { data: PageSeo | null | undefined; error: string | null; loading: boolean; reload: () => void };

/** The page's SEO statuses for one check (the latest that has it, or the one picked). Loaded once by the Page screen and
    shared by its summary and the SEO panel. A 404 means no check has the page yet: null, not an error. */
export function usePageSeo(site: Site, url: string) {
  const [run, setRun] = useState<number | null>(null);
  useEffect(() => setRun(null), [url]);
  const d = useLoad<PageSeo | null>(() => api.pageSeo(site.id, url, run).catch((e: any) => {
    if (e?.status === 404) return null;
    throw e;
  }), [site.id, url, run]);
  return { d: d as PageSeoLoad, setRun };
}

export function PageSeoPanel({ d, setRun }: { d: PageSeoLoad; setRun: (run: number) => void }) {
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const runId = d.data?.run_id;
  useEffect(() => setOpen({}), [runId]);
  const cats = d.data?.categories || [];
  const isOpen = (c: SeoCard) => open[c.key] ?? opensByDefault(c.state);
  const allOpen = cats.length > 0 && cats.every(isOpen);
  return (
    <section className="panel seo-panel" aria-labelledby="seo-h" data-reveal>
      <div className="panel-head">
        <h2 id="seo-h">SEO checks</h2>
        <div className="row">
          {cats.length > 0 && <button type="button" className="btn small quiet" aria-expanded={allOpen}
            onClick={() => setOpen(Object.fromEntries(cats.map((c) => [c.key, !allOpen])))}>{allOpen ? "Close all" : "Open all"}</button>}
          {d.data && d.data.checks.length > 0 && (
            <>
              <label className="sr-only" htmlFor="seo-run">Check</label>
              <select id="seo-run" className="input" value={d.data.run_id} onChange={(e) => setRun(Number(e.target.value))}>
                {d.data.checks.map((c) => <option key={c.id} value={c.id}>Check #{c.id}{c.at ? ` · ${day(c.at)}` : ""}{c.spot ? " · spot check" : ""}{c.status !== "completed" ? ` · ${c.status}` : ""}</option>)}
              </select>
            </>
          )}
        </div>
      </div>
      {d.error && <ErrorBox text={d.error} onRetry={d.reload} />}
      {!d.error && d.data === null && !d.loading && <p className="empty">No check has this page yet.</p>}
      {!d.data && d.loading && <Skeleton lines={6} label="Loading SEO checks…" />}
      {d.data && (
        <>
          <p className="seo-totals" aria-label="Elements by status">
            {(["FAIL", "WARNING", "NOT_TESTED", "PASS", "NOT_APPLICABLE"] as SeoState[]).map((s) => (
              <span key={s}><SeoChip s={s} /> {d.data!.totals[s]}</span>
            ))}
          </p>
          {!d.data.recorded && <p className="seo-note">This check was made before QC kept a record of what each checker judged: only its problems are shown, nothing is marked as passed.</p>}
          {d.data.check.spot && <p className="seo-note">A spot check of a few pages: comparisons across the site weren't made.</p>}
          {d.data.check.checker_errors.length > 0 && <p className="seo-note">Some checkers failed in this check ({d.data.check.checker_errors.join(", ")}): what they cover is not tested.</p>}
          {d.data.elements?.status === "not_extracted" && <p className="seo-note">This check was made before QC kept the page's elements (all canonicals, the heading outline, structured data): only the stored facts are shown.</p>}
          {d.data.elements?.status === "failed" && <p className="seo-note">QC couldn't read this page's elements in this check; the checks themselves ran as usual.</p>}
          <ul className="seo-grid acc">{cats.map((c) => <Card key={c.key} c={c} el={d.data!.elements} open={isOpen(c)} onToggle={(o) => setOpen((x) => ({ ...x, [c.key]: o }))} />)}</ul>
          <section className="seo-related" aria-labelledby="rel-h">
            <h3 id="rel-h">Related pages</h3>
            {d.data.relations ? <RelatedPages rel={d.data.relations} />
              : <p className="seo-note">This check was made before QC compared pages with their canonicals: run a new check to see related pages.</p>}
          </section>
        </>
      )}
    </section>
  );
}
