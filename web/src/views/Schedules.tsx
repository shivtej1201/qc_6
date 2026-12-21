import { useState } from "react";
import { go } from "../main";
import { api, type Schedule, type ScheduleForm, type Schedules, type Site } from "../api";
import { useViewMotion } from "../motion";
import { Confirm, ErrorBox, Icon, ago, count, useLoad, useToast } from "../ui";
import { Drawer, EmptyState, PageHeader, StatusBadge, type Tone } from "../components/ui";

/* Scheduled checks: repeat a sitemap (read again each time, so new pages come in) or a fixed list of pages on a
   timetable, and e-mail the summary and / or an alert when something got worse since the previous check. */

const DAYS = ["mondays", "tuesdays", "wednesdays", "thursdays", "fridays", "saturdays", "sundays"];
type Freq = "daily" | "weekdays" | "weekends" | "weekly" | "hours";
const FREQ_TEXT: Record<Freq, string> = { daily: "Every day", weekdays: "Monday to Friday", weekends: "Saturday and Sunday",
  weekly: "Once a week", hours: "Every few hours" };
const EMAIL_TEXT: Record<Schedule["email"], string> = { every: "Summary after every check", alerts: "Only when something got worse",
  off: "No e-mail" };
const STATUS: Record<string, [string, Tone]> = {
  reading: ["Reading the sitemap", "run"], waiting: ["Waiting for the site", "warn"], started: ["Checking", "run"],
  completed: ["All good", "pass"], alerted: ["Something got worse", "fail"], failed: ["Didn't work", "fail"] };

function browserZone() {
  try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Kolkata"; } catch { return "Asia/Kolkata"; }
}

type Draft = { source: "sitemap" | "list"; sitemap_url: string; list_id: string; fixed_pages: boolean; label: string;
  freq: Freq; day: string; time: string; hours: number; timezone: string; preset: string; email: Schedule["email"];
  recipients: string; score_drop: number; broken_up: number; new_problems: boolean; failed: boolean };

const NEW: Draft = { source: "sitemap", sitemap_url: "", list_id: "", fixed_pages: false, label: "", freq: "daily", day: "mondays",
  time: "06:30", hours: 6, timezone: browserZone(), preset: "", email: "alerts", recipients: "", score_drop: 5, broken_up: 10,
  new_problems: true, failed: true };

function toText(d: Draft) {
  if (d.freq === "hours") return `every ${d.hours} hours`;
  return `${d.freq === "weekly" ? d.day : d.freq} ${d.time}`;
}

function fromSchedule(s: Schedule): Draft {
  const t = s.schedule.split(" ");
  const base = { ...NEW, label: s.label, timezone: s.timezone, preset: s.preset || "", email: s.email,
    recipients: s.recipients.join(", "), score_drop: s.alerts.score_drop, broken_up: s.alerts.broken_up,
    new_problems: s.alerts.new_problems, failed: s.alerts.failed };
  if (t[0] === "every") return { ...base, freq: "hours", hours: Number(t[1]) * (t[2]?.startsWith("minute") ? 1 / 60 : 1) };
  if (DAYS.includes(t[0])) return { ...base, freq: "weekly", day: t[0], time: t[1] };
  return { ...base, freq: t[0] as Freq, time: t[1] };
}

function when(iso: string | null) {
  if (!iso) return "";
  return new Date(iso).toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

export function SchedulesView(_: { site: Site; params: URLSearchParams }) {
  const toast = useToast();
  const res = useLoad(() => api.schedules(), []);
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const [d, setD] = useState<Draft>(NEW);
  const [busy, setBusy] = useState<string>("");
  const [err, setErr] = useState<{ title: string; detail: string } | null>(null);
  const [del, setDel] = useState<Schedule | null>(null);
  const ref = useViewMotion<HTMLDivElement>([!!res.data]);

  if (res.error) return <ErrorBox text={res.error} onRetry={res.reload} />;
  const data: Schedules | null = res.data;
  if (!data) return <p className="faint">Loading…</p>;
  const set = <K extends keyof Draft>(k: K, v: Draft[K]) => setD({ ...d, [k]: v });
  const open = (s?: Schedule) => { setErr(null); setEditing(s ? s.id : "new"); setD(s ? fromSchedule(s) : { ...NEW, list_id: String(data.lists[0]?.id ?? "") }); };
  const chosen = data.lists.find((l) => String(l.id) === d.list_id);

  const save = async () => {
    setBusy("save"); setErr(null);
    const body: ScheduleForm = { schedule: toText(d), timezone: d.timezone, preset: d.preset || null, email: d.email,
      recipients: d.recipients.split(/[,;\s]+/).map((x) => x.trim()).filter(Boolean),
      alerts: { score_drop: d.score_drop, broken_up: d.broken_up, new_problems: d.new_problems, failed: d.failed } };
    if (d.label.trim()) body.label = d.label.trim();
    try {
      if (editing === "new") {
        if (d.source === "sitemap") body.sitemap_url = d.sitemap_url.trim();
        else { body.list_id = Number(d.list_id); body.fixed_pages = d.fixed_pages; }
        await api.createSchedule(body);
        toast("Schedule saved. The first check runs at the next scheduled time.");
      } else if (editing) {
        await api.updateSchedule(editing, body);
        toast("Schedule saved.");
      }
      setEditing(null); res.reload();
    } catch (e: any) { setErr({ title: e.title || "Something went wrong", detail: e.detail || e.message }); }
    finally { setBusy(""); }
  };
  const act = async (s: Schedule, what: "run" | "toggle") => {
    setBusy(`${what}-${s.id}`);
    try {
      if (what === "run") {
        const r = await api.runSchedule(s.id);
        toast(r.started ? `Check ${r.run_id} started.` : r.note === "busy" ? "Another check of this site is running: this one starts when it finishes."
          : s.source === "sitemap" ? "Reading the sitemap. The check starts as soon as it's read." : r.note || "On its way.");
      } else {
        await api.updateSchedule(s.id, { enabled: !s.enabled });
        toast(s.enabled ? "Paused. No checks until you turn it back on." : "Turned on.");
      }
      res.reload();
    } catch (e: any) { toast(e.detail || e.message); }
    finally { setBusy(""); }
  };

  const form = editing !== null && (
    <form className="mail-form sched-form" onSubmit={(e) => { e.preventDefault(); save(); }} aria-label="Schedule">
      {editing === "new" && (
        <fieldset>
          <legend>What to check</legend>
          <div className="seg" role="radiogroup" aria-label="What to check">
            <label className={d.source === "sitemap" ? "on" : ""}><input type="radio" name="src" checked={d.source === "sitemap"} onChange={() => set("source", "sitemap")} />A sitemap</label>
            <label className={d.source === "list" ? "on" : ""}><input type="radio" name="src" checked={d.source === "list"} disabled={!data.lists.length}
              onChange={() => set("source", "list")} />An earlier list of pages</label>
          </div>
          {d.source === "sitemap" ? (
            <div className="mail-grid">
              <label className="wide">Sitemap address
                <input type="url" required value={d.sitemap_url} placeholder="https://www.example.com/sitemap.xml" onChange={(e) => set("sitemap_url", e.target.value)} />
                <small className="faint">Read again before every check, so new pages are included and removed ones drop out.</small></label>
            </div>
          ) : (
            <div className="mail-grid">
              <label className="wide">List
                <select aria-label="List" value={d.list_id} onChange={(e) => set("list_id", e.target.value)}>
                  {data.lists.map((l) => <option key={l.id} value={l.id}>{l.label} · {l.primary_host} · {count(l.url_count)} page{l.url_count === 1 ? "" : "s"}</option>)}
                </select></label>
              {chosen?.source === "sitemap" && <label className="check wide"><input type="checkbox" checked={d.fixed_pages} onChange={(e) => set("fixed_pages", e.target.checked)} />
                Check these same {count(chosen.url_count)} pages every time (instead of reading the sitemap again)</label>}
            </div>
          )}
        </fieldset>
      )}
      <fieldset>
        <legend>When</legend>
        <div className="mail-grid">
          <label>How often
            <select aria-label="How often" value={d.freq} onChange={(e) => set("freq", e.target.value as Freq)}>
              {(Object.keys(FREQ_TEXT) as Freq[]).map((f) => <option key={f} value={f}>{FREQ_TEXT[f]}</option>)}
            </select></label>
          {d.freq === "weekly" && <label>Day
            <select aria-label="Day" value={d.day} onChange={(e) => set("day", e.target.value)}>
              {DAYS.map((x) => <option key={x} value={x}>{x[0].toUpperCase() + x.slice(1, -1)}</option>)}
            </select></label>}
          {d.freq === "hours" ? <label>Every (hours)
            <input type="number" min={1} max={168} value={d.hours} onChange={(e) => set("hours", Math.max(1, Math.round(Number(e.target.value) || 1)))} /></label>
            : <label>Time<input type="time" required value={d.time} onChange={(e) => set("time", e.target.value)} /></label>}
          {d.freq !== "hours" && <label>Time zone<input value={d.timezone} onChange={(e) => set("timezone", e.target.value.trim())} placeholder="Asia/Kolkata" /></label>}
          <label>Speed
            <select aria-label="Speed" value={d.preset} onChange={(e) => set("preset", e.target.value)}>
              <option value="">Usual for the number of pages</option>
              {data.presets.map((p) => <option key={p.id} value={p.id}>{p.label} ({p.rps} a second)</option>)}
            </select></label>
          <label>Name (optional)<input value={d.label} maxLength={200} onChange={(e) => set("label", e.target.value)} placeholder="e.g. Daily product pages" /></label>
        </div>
        <p className="faint text-[13px]!">Only one check of a site runs at a time: if another is running, this one waits and starts when it finishes.</p>
      </fieldset>
      <fieldset>
        <legend>E-mail</legend>
        <div className="seg" role="radiogroup" aria-label="E-mail">
          {(["alerts", "every", "off"] as const).map((m) => <label key={m} className={d.email === m ? "on" : ""}>
            <input type="radio" name="email" checked={d.email === m} onChange={() => set("email", m)} />{EMAIL_TEXT[m]}</label>)}
        </div>
        {d.email !== "off" && <>
          <div className="mail-grid">
            <label className="wide">Recipients (comma separated; empty: the ones in Email summary)
              <textarea rows={2} value={d.recipients} placeholder="seo-team@example.com, lead@example.com" onChange={(e) => set("recipients", e.target.value)} /></label>
          </div>
          <p className="sched-rules-h">Alert when, since the previous check:</p>
          <div className="sched-rules">
            <div className="sched-rule"><label className="check"><input type="checkbox" checked={d.score_drop > 0} onChange={(e) => set("score_drop", e.target.checked ? 5 : 0)} />
              the health score falls by</label><input type="number" min={1} max={100} aria-label="Points" value={d.score_drop || 5} disabled={!d.score_drop}
                onChange={(e) => set("score_drop", Math.max(1, Math.min(100, Number(e.target.value) || 1)))} /><span>points or more</span></div>
            <label className="check"><input type="checkbox" checked={d.new_problems} onChange={(e) => set("new_problems", e.target.checked)} />
              new critical / high problems appear, or fixed ones come back</label>
            <div className="sched-rule"><label className="check"><input type="checkbox" checked={d.broken_up > 0} onChange={(e) => set("broken_up", e.target.checked ? 10 : 0)} />
              broken pages or links go up by</label><input type="number" min={1} aria-label="Pages or links" value={d.broken_up || 10} disabled={!d.broken_up}
                onChange={(e) => set("broken_up", Math.max(1, Number(e.target.value) || 1))} /><span>or more</span></div>
            <label className="check"><input type="checkbox" checked={d.failed} onChange={(e) => set("failed", e.target.checked)} />
              the check fails or the sitemap can't be read</label>
          </div>
        </>}
      </fieldset>
      {err && <div className="error-box" role="alert"><b>{err.title}</b><p>{err.detail}</p></div>}
      <div className="row">
        <button className="btn primary" disabled={!!busy}>{busy === "save" ? "Saving…" : "Save schedule"}</button>
        <button type="button" className="btn quiet" onClick={() => setEditing(null)}>Cancel</button>
      </div>
    </form>
  );

  return (
    <div className="view" ref={ref}>
      <PageHeader title="Schedules"
        lede="Repeat a check on a timetable and get an e-mail when something got worse: the health score fell, new serious problems appeared, more pages or links broke, or the check didn't work."
        actions={data.can_edit && <button className="btn primary" onClick={() => open()}><Icon name="calendar" />New schedule</button>} />

      {!data.mail.ready && <p className="panel notice" role="status" data-reveal>
        E-mail isn't set up yet, so schedules can run but can't send anything.{" "}
        <a href="#/email" onClick={(e) => { e.preventDefault(); go("email"); }}>Set up e-mail</a></p>}

      <Drawer title={editing === "new" ? "New schedule" : "Change schedule"} open={editing !== null} onClose={() => setEditing(null)} wide>
        {form}
      </Drawer>

      <div className="sched-list" data-reveal>
        {data.schedules.length === 0 && <EmptyState title="No schedules yet" className="empty">
          {data.can_edit ? "Add one to check a sitemap every morning, or your key pages every few hours." : "An owner or editor can add one."}</EmptyState>}
        {data.schedules.map((s) => {
          const [st, tone] = STATUS[s.last_status || ""] || ["Not run yet", "nt" as Tone];
          return (
            <article key={s.id} className={`panel sched${s.enabled ? "" : " off"}`} aria-label={s.label}>
              <div className="sched-top">
                <div className="sched-name">
                  <h2>{s.label}</h2>
                  <span className="faint">{s.host} · {s.source === "sitemap" ? "sitemap, read again each time" : `${count(s.url_count)} fixed page${s.url_count === 1 ? "" : "s"}`}</span>
                </div>
                <StatusBadge tone={tone} label={st} />
              </div>
              <dl className="sched-facts">
                <div><dt>When</dt><dd>{s.when}</dd></div>
                <div><dt>Next</dt><dd>{s.enabled ? (s.reading ? "On its way" : when(s.next_at)) : "Paused"}</dd></div>
                <div><dt>E-mail</dt><dd>{EMAIL_TEXT[s.email]}{s.email !== "off" && s.recipients.length ? ` · ${s.recipients.length} recipient${s.recipients.length === 1 ? "" : "s"}` : ""}</dd></div>
                <div><dt>Last check</dt><dd>{s.last_run ? <a href={`#/live?run=${s.last_run.id}`}>Check {s.last_run.id}</a> : "—"}
                  {s.last_run?.score != null && ` · score ${Math.round(s.last_run.score)}`}{s.last_fired_at && ` · ${ago(s.last_fired_at)}`}</dd></div>
              </dl>
              {s.last_note && <p className={`sched-note${tone === "fail" ? " bad" : ""}`}>{s.last_note}</p>}
              {s.history.length > 0 && <details className="sched-hist">
                <summary>E-mails ({s.history.length})</summary>
                <ul>{s.history.map((h, i) => <li key={i}><span className={`pill ${h.sent ? (h.kind === "summary" ? "good" : "bad") : "warn"}`}>
                  {h.kind === "summary" ? "Summary" : h.kind === "alert" ? "Alert" : "Failed"}</span>
                  <span>{h.sent ? h.subject : `Not sent: ${h.error}`}</span><span className="faint">{ago(h.created_at)}</span></li>)}</ul>
              </details>}
              {data.can_edit && <div className="row sched-actions">
                <button className="btn small" disabled={!!busy || s.reading} onClick={() => act(s, "run")}><Icon name="play" />{busy === `run-${s.id}` ? "Starting…" : "Run now"}</button>
                <button className="btn small quiet" disabled={!!busy} onClick={() => act(s, "toggle")}><Icon name={s.enabled ? "pause" : "play"} />{s.enabled ? "Pause" : "Turn on"}</button>
                <button className="btn small quiet" disabled={!!busy} onClick={() => open(s)}><Icon name="settings" />Change</button>
                <button className="btn small quiet" disabled={!!busy} onClick={() => setDel(s)} aria-label={`Delete schedule ${s.label}`}>Delete</button>
              </div>}
            </article>
          );
        })}
      </div>

      {del && <Confirm title="Delete this schedule?" confirmText="Delete" onClose={() => setDel(null)}
        onConfirm={async () => { await api.deleteSchedule(del.id); setDel(null); toast("Schedule deleted. Its past checks stay in QC."); res.reload(); }}>
        <p>{del.label} ({del.when}). Checks it already ran and their reports are kept.</p>
      </Confirm>}
    </div>
  );
}
