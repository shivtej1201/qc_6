import { useEffect, useState } from "react";
import { api, type SeoCompare, type SeoCounts, type SeoState, type SeoSummary, type Site } from "../api";
import { useViewMotion } from "../motion";
import { ErrorBox, Icon, Sev, count, day, useLoad } from "../ui";
import { EmptyState, MenuButton, PageHeader, Skeleton } from "../components/ui";
import { NotScored, SEO_STATE_LABEL, SeoChip } from "./PageSeo";

/* SEO-1d: the SEO report of a finished check. Every figure is the page screen's per-page states, counted over the
   check's pages; nothing is estimated, and missing evidence reads Not tested. Downloads: executive and technical PDF,
   SEO workbook. History lists the site's finished checks; two of them can be compared rule by rule. */

const STATES: SeoState[] = ["FAIL", "WARNING", "NOT_TESTED", "PASS", "NOT_APPLICABLE"];
/* Each element's pages as one stacked bar, states in the fixed order (colours from the state tokens, styles/components.css
   .seo-s-*). The bar is a picture of the numbers beside it; the numbers are the content, and the legend names the colours. */
function Bar({ c, label }: { c: SeoCounts; label: string }) {
  const total = STATES.reduce((a, s) => a + (c[s] || 0), 0) || 1;
  return (
    <span className="seo-bar" aria-hidden="true">
      {STATES.filter((s) => c[s]).map((s) => <i key={s} className={`seo-s-${s}`} style={{ width: `${(c[s] * 100) / total}%` }}
        title={`${label} · ${SEO_STATE_LABEL[s]}: ${count(c[s])} page${c[s] === 1 ? "" : "s"}`} />)}
    </span>
  );
}

function Legend() {
  return (
    <ul className="seo-legend plain" aria-label="Bar colours">
      {STATES.map((s) => <li key={s}><i className={`sw seo-s-${s}`} aria-hidden="true" />{SEO_STATE_LABEL[s]}</li>)}
    </ul>
  );
}

const files = (id: number): [string, string, string][] => [
  [`/api/v2/runs/${id}/seo/report.pdf`, "SEO report (PDF)", "for people: elements, top problems, what to do first"],
  [`/api/v2/runs/${id}/seo/report.pdf?audience=technical`, "Technical SEO report (PDF)", "also every rule, canonical, mobile and hreflang patterns, example pages"],
  [`/api/v2/runs/${id}/seo/report.xlsx`, "SEO workbook (Excel)", "every rule, every problem, every page's 12 elements, the relationship records"],
];

/* The three downloads of the check, in one menu (same addresses as before). */
function Downloads({ id }: { id: number }) {
  return (
    <MenuButton label={`Download the SEO report of check #${id}`} text={<><Icon name="page" />Download</>} className="seo-download">
      {() => (
        <ul className="seo-files" role="list">
          {files(id).map(([u, l, d]) => <li key={u}><a href={u} download><b>{l}</b><span className="faint">{d}</span></a></li>)}
        </ul>
      )}
    </MenuButton>
  );
}

function Counts({ c }: { c: SeoCounts }) {
  return <>{STATES.map((s) => <td key={s} className="num" data-label={SEO_STATE_LABEL[s]}>{count(c[s] || 0)}</td>)}</>;
}

export function SeoReportView({ site, params }: { site: Site; params: URLSearchParams }) {
  const hist = useLoad(() => api.seoHistory(site.id), [site.id]);
  const checks = hist.data?.checks || [];
  const [run, setRun] = useState<number | null>(Number(params.get("run")) || null);
  useEffect(() => { if (!run && checks.length) setRun(checks[0].check.id); }, [checks.length, run]); // eslint-disable-line react-hooks/exhaustive-deps
  const summ = useLoad(() => (run ? api.seoSummary(run) : Promise.resolve(null)), [run]);
  const ref = useViewMotion<HTMLDivElement>([!!summ.data]);
  return (
    <div className="view seo-report" ref={ref}>
      <PageHeader title="SEO report"
        lede={`The 12 SEO elements across every page of a finished check of ${site.primary_host}, counted from the same evidence the page screen shows.`}
        actions={checks.length > 0 && <>
          <label className="row flex! flex-row! items-center! gap-2!">
            <span className="faint">Check</span>
            <select className="input" value={run ?? ""} onChange={(e) => setRun(Number(e.target.value))} aria-label="Check to report on">
              {checks.map((c) => <option key={c.check.id} value={c.check.id}>#{c.check.id} · {day(c.check.finished_at || c.check.created_at || "")} · {c.check.status}</option>)}
            </select>
          </label>
          {summ.data && <Downloads id={summ.data.check.id} />}
        </>} />
      {hist.error ? <ErrorBox text={hist.error} onRetry={hist.reload} />
        : !hist.data ? <Skeleton lines={6} label="Loading checks…" />
        : checks.length === 0 ? (
          <EmptyState title="No check has finished yet" action={<a className="btn primary" href="#/start">Start a check</a>}>
            The SEO report appears when the first check ends.</EmptyState>
        ) : summ.error ? <ErrorBox text={summ.error} onRetry={summ.reload} /> : !summ.data ? <Skeleton lines={8} label="Counting every page…" /> : (
        <>
          <Report s={summ.data} />
          <History site={site} checks={checks.map((c) => c.check.id)} current={summ.data.check.id} />
        </>
      )}
    </div>
  );
}

function Report({ s }: { s: SeoSummary }) {
  const ch = s.check;
  return (
    <>
      {ch.status !== "completed" && <p className="panel notice" role="note">Check #{ch.id} {ch.status === "failed" ? "failed" : "was cancelled"} before it finished: pages it didn't answer for read Not tested.</p>}
      {!s.coverage.recorded && <p className="panel notice" role="note">This check has no SEO record, so rules without a finding read Not tested, never Pass.</p>}
      {(ch.spot || ch.record?.spot || (ch.record && !ch.record.whole)) && <p className="panel notice" role="note">A partial check: site-wide rules read Not tested.</p>}
      <div className="panel mt-4!">
          <p className="section-label">Check #{ch.id}</p>
          <dl className="kv seo-check-kv">
            <dt>Finished</dt><dd>{ch.finished_at ? day(ch.finished_at) : "—"}</dd>
            <dt>Pages</dt><dd>{count(s.coverage.pages)} ({count(s.coverage.pages_with_answer)} with a conclusive answer)</dd>
            <dt>HTML pages extracted</dt><dd>{count(s.coverage.pages_extracted)}</dd>
            <dt>SEO problems</dt><dd>{count(s.issue_count)}</dd>
            <dt>Health score</dt><dd>{ch.score != null ? Math.round(ch.score) : "—"}</dd>
          </dl>
      </div>
      <div className="panel mt-4!">
        <div className="panel-head"><p className="section-label m-0!">Pages in each state, by element</p><Legend /></div>
        <div className="table-wrap" tabIndex={0} role="region" aria-label="Pages in each state, by element">
          <table className="seo-dist seo-cards">
            <thead><tr><th scope="col">Element</th><th scope="col" className="seo-bar-cell"><span className="sr-only">Spread</span></th>
              {STATES.map((st) => <th key={st} scope="col" className="num">{SEO_STATE_LABEL[st]}</th>)}</tr></thead>
            <tbody>{s.categories.map((c) => (
              <tr key={c.key}><th scope="row">{c.label}</th><td className="seo-bar-cell"><Bar c={c.counts} label={c.label} /></td><Counts c={c.counts} /></tr>))}
            </tbody>
          </table>
        </div>
        <p className="faint text-[13px]!">An element takes its worst rule's state on each page, as on the page screen.</p>
      </div>
      <div className="panel mt-4!">
        <p className="section-label">Top SEO problems</p>
        {s.top_issues.length === 0 ? <p className="faint">No SEO problem was found in this check.</p> : (
          <ul className="seo-top" role="list">{s.top_issues.map((t) => (
            <li key={t.fix_id}><Sev s={t.severity} /> <a href={`#/fixes?fix=${t.fix_id}`}><b>{t.title}</b></a>{!t.scored && <> <NotScored /></>}
              <span className="faint"> · {count(t.pages)} page{t.pages === 1 ? "" : "s"} · <span className="mono">{t.rule}</span></span>
              {t.recommendation && <p className="sub">{t.recommendation}</p>}</li>))}
          </ul>
        )}
        {s.issue_count > s.top_issues.length && <p className="faint text-[13px]!">{count(s.issue_count - s.top_issues.length)} more in the SEO workbook.</p>}
      </div>
    </>
  );
}

function History({ site, checks, current }: { site: Site; checks: number[]; current: number }) {
  const [other, setOther] = useState<number | null>(checks.find((c) => c !== current) ?? null);
  const [cmp, setCmp] = useState<SeoCompare | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    setCmp(null); setErr(null);
    if (other && other !== current) api.seoCompare(site.id, other, current).then(setCmp, (e) => setErr(String(e?.message || e)));
  }, [site.id, other, current]);
  if (checks.length < 2) return <div className="panel faint mt-4!">A comparison appears after the second finished check.</div>;
  const changed = (cmp?.rules || []).filter((r) => r.change);
  return (
    <div className="panel mt-4!">
      <div className="row justify-between! flex-wrap! gap-2!">
        <p className="section-label m-0!">Compare with an earlier or later check</p>
        <select value={other ?? ""} onChange={(e) => setOther(Number(e.target.value))} aria-label="Check to compare with">
          {checks.filter((c) => c !== current).map((c) => <option key={c} value={c}>#{c}</option>)}
        </select>
      </div>
      {err ? <p className="err">{err}</p> : !cmp ? <p className="faint">Comparing…</p> : (
        <>
          <div className="table-wrap" tabIndex={0} role="region" aria-label="Comparison by element">
            <table className="seo-dist seo-cards">
              <thead><tr><th scope="col">Element</th>{STATES.map((st) => <th key={st} scope="col" className="num"><SeoChip s={st} /></th>)}</tr></thead>
              <tbody>{cmp.categories.map((c) => (
                <tr key={c.key}><th scope="row">{c.label}</th>
                  {STATES.map((st) => <td key={st} className="num" data-label={SEO_STATE_LABEL[st]}>{c.a ? count(c.a[st]) : "—"} → {count(c.b[st])}</td>)}</tr>))}
              </tbody>
            </table>
          </div>
          <p className="faint text-[13px]!">Check #{cmp.a.id} → #{cmp.b.id}. A rule the older check didn't judge reads Not tested there, never Pass.</p>
          {changed.length > 0 && (
            <ul className="seo-top" role="list" aria-label="Rules whose problem pages changed">{changed.slice(0, 15).map((r) => (
              <li key={r.rule}><span className="mono">{r.rule}</span>{!r.scored && <> <NotScored /></>} <span className="faint">
                {count(r.problem_pages_a ?? 0)} → {count(r.problem_pages_b)} problem pages</span> <b className={r.change! > 0 ? "down" : "up"}>{r.change! > 0 ? "+" : ""}{r.change}</b></li>))}
            </ul>
          )}
        </>
      )}
    </div>
  );
}
