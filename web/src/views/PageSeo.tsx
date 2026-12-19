import { Fragment, useEffect, useState } from "react";
import { api, type PageSeo, type SeoCard, type SeoState, type Site } from "../api";
import { ErrorBox, Sev, day, useLoad } from "../ui";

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

function show(v: unknown): string {
  if (v === null || v === undefined || v === "") return "—";
  return String(v);
}

function Card({ c }: { c: SeoCard }) {
  const nt = c.rules.filter((r) => r.state === "NOT_TESTED");
  const why = c.state === "NOT_TESTED" && nt.length ? nt[0].reason_text : "";
  return (
    <li className="seo-card" data-key={c.key} data-state={c.state}>
      <div className="seo-card-head">
        <h3>{c.label}</h3>
        <SeoChip s={c.state} />
      </div>
      <p className="seo-expected">{c.expected}</p>
      {c.actual.length > 0 && (
        <dl className="kv seo-actual">{c.actual.map((a) => <Fragment key={a.label}><dt>{a.label}</dt><dd>{show(a.value)}</dd></Fragment>)}</dl>
      )}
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
              <SeoChip s={r.state} /> <span className="mono">{r.rule}</span>
              <span className="sub">{OUTCOME[r.outcome] || r.outcome}{r.reason_text ? ` · ${r.reason_text}` : ""}</span>
              {r.findings.map((f) => (
                <span className="sub" key={f.fix_id}><a href={`#/fixes?fix=${f.fix_id}`}>{f.title}</a>{f.detail ? ` · ${f.detail}` : ""}</span>
              ))}
            </li>
          ))}
        </ul>
      </details>
      {c.finding_count > 0 && <a className="seo-more" href={`#/fixes?view=all&category=${c.key}`}>All {c.label.toLowerCase()} problems on the site</a>}
    </li>
  );
}

export function PageSeoPanel({ site, url }: { site: Site; url: string }) {
  const [run, setRun] = useState<number | null>(null);
  useEffect(() => setRun(null), [url]);
  const d = useLoad<PageSeo | null>(() => api.pageSeo(site.id, url, run).catch((e: any) => {
    if (e?.status === 404) return null;
    throw e;
  }), [site.id, url, run]);
  return (
    <section className="panel seo-panel" aria-labelledby="seo-h" data-reveal>
      <div className="panel-head">
        <h2 id="seo-h">SEO checks</h2>
        {d.data && d.data.checks.length > 0 && (
          <>
            <label className="sr-only" htmlFor="seo-run">Check</label>
            <select id="seo-run" className="input" value={d.data.run_id} onChange={(e) => setRun(Number(e.target.value))}>
              {d.data.checks.map((c) => <option key={c.id} value={c.id}>Check #{c.id}{c.at ? ` · ${day(c.at)}` : ""}{c.spot ? " · spot check" : ""}{c.status !== "completed" ? ` · ${c.status}` : ""}</option>)}
            </select>
          </>
        )}
      </div>
      {d.error && <ErrorBox text={d.error} onRetry={d.reload} />}
      {!d.error && d.data === null && !d.loading && <p className="empty">No check has this page yet.</p>}
      {!d.data && d.loading && <p className="faint">Loading…</p>}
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
          <ul className="seo-grid">{d.data.categories.map((c) => <Card key={c.key} c={c} />)}</ul>
        </>
      )}
    </section>
  );
}
