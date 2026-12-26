import { useEffect, useState } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { api, type MailForm, type MailSettings, type Site } from "../api";
import { allErrors, mailSchema, splitAddresses, type MailInput, type MailValues } from "../lib/forms";
import { useViewMotion } from "../motion";
import { ErrorBox, Icon, useLoad, useToast } from "../ui";
import { PageHeader, Skeleton } from "../components/ui";

/* Email summary: SMTP settings for the workspace and the crawl summary e-mail sent after every check, with the
   Management report attached. The password is encrypted on the server and never comes back to the browser. */

const EMPTY: MailValues = { enabled: false, host: "", port: 587, security: "starttls", username: "", password: "", clearPassword: false,
  sender: "", recipients: "", attach_report: true };
const PORTS: Record<MailForm["security"], number> = { starttls: 587, ssl: 465, none: 25 };

export function MailView({ site }: { site: Site; params: URLSearchParams }) {
  const toast = useToast();
  const cur = useLoad(() => api.mail(), []);
  const runs = useLoad(() => api.runs(site.id), [site.id], "runs");
  const fm = useForm<MailInput, unknown, MailValues>({ resolver: zodResolver(mailSchema), defaultValues: EMPTY });
  const { register, watch, setValue, reset, formState } = fm;
  const f = watch();
  const [busy, setBusy] = useState<"" | "save" | "test" | "send">("");
  const [err, setErr] = useState<{ title: string; detail: string } | null>(null);
  const ref = useViewMotion<HTMLDivElement>([]);
  const d: MailSettings | null = cur.data;

  useEffect(() => {
    if (!d) return;
    reset({ ...EMPTY, enabled: !!d.enabled, host: d.host || "", port: d.port || 587, security: d.security || "starttls",
      username: d.username || "", sender: d.sender || "", recipients: (d.recipients || []).join(", "), attach_report: d.attach_report ?? true });
  }, [d, reset]);

  const header = <PageHeader title="Email summary" lede="When a check finishes, QC e-mails a crawl summary (pages, status codes, DNS / network / timeout failures, duplicates skipped, timings, report and ticket status) with the Management report (Excel) attached." />;
  if (cur.error) return <div className="view">{header}<ErrorBox text={cur.error} onRetry={cur.reload} /></div>;
  if (!d) return <div className="view">{header}<Skeleton lines={6} label="Loading the e-mail settings…" /></div>;
  const last = (runs.data?.runs || []).find((r) => r.status === "completed" && (r.kind === "coverage" || r.kind === "full"));
  const form = (v: MailValues): MailForm => ({ enabled: v.enabled, host: v.host, port: v.port, security: v.security, username: v.username,
    sender: v.sender, attach_report: v.attach_report, recipients: splitAddresses(v.recipients),
    password: v.clearPassword ? "" : v.password ? v.password : null });
  const act = async (what: "save" | "test" | "send") => {
    setBusy(what); setErr(null);
    let v: MailValues | null = null;
    if (what !== "send") {
      if (!(await fm.trigger())) { setBusy(""); return; }
      v = mailSchema.parse(fm.getValues());
    }
    try {
      if (what === "save") { await api.saveMail(form(v!)); toast(f.enabled ? "Saved. The summary goes out after every check." : "Saved. E-mail is off."); cur.reload(); }
      else if (what === "test") { const r = await api.testMail(form(v!)); toast(`Test e-mail sent to ${r.to.join(", ")}.`); }
      else if (last) { const r = await api.sendSummary(last.id); toast(`Summary of check ${last.id} sent to ${r.to} recipient(s). ${r.report_note}.`); cur.reload(); }
    } catch (e: any) { setErr({ title: e.title || "Something went wrong", detail: e.detail || e.message }); }
    finally { setBusy(""); }
  };
  const lr = d.last_result || {};

  return (
    <div className="view" ref={ref}>
      {header}
      <div className="form-layout"><div className="form-col">

      {lr.at && <p className={lr.ok ? "good-note" : "error-box"} role="status" data-reveal>
        Last e-mail: check {lr.run_id}, {new Date(lr.at).toLocaleString()} — {lr.ok ? `sent to ${lr.to} recipient(s)` : `not sent: ${lr.error}`}</p>}

      {!d.can_edit ? (
        <section className="panel" data-reveal>
          <p>E-mail is <b>{d.enabled ? "on" : "off"}</b>{d.enabled && d.attach_report ? ", with the Management report attached" : ""}.
            Only an owner can change the SMTP settings.</p>
        </section>
      ) : (
        <form className="panel mail-form" data-reveal noValidate onSubmit={(e) => { e.preventDefault(); act("save"); }}>
          <label className="switch-row">
            <input type="checkbox" {...register("enabled")} />
            <span><b>Send the summary after every check</b><small>Every check of more than one page: sitemap, sheet or typed pages.</small></span>
          </label>

          <fieldset>
            <legend>SMTP server</legend>
            <div className="mail-grid">
              <label>SMTP host<input placeholder="smtp.example.com" autoComplete="off" aria-invalid={!!formState.errors.host || undefined} {...register("host")} /></label>
              <label>Security
                <select {...register("security", { onChange: (e) => setValue("port", PORTS[e.target.value as MailForm["security"]]) })}>
                  <option value="starttls">STARTTLS (usually port 587)</option>
                  <option value="ssl">SSL/TLS (usually port 465)</option>
                  <option value="none">None (local relay only)</option>
                </select></label>
              <label>Port<input type="number" min={1} max={65535} aria-invalid={!!formState.errors.port || undefined} {...register("port")} /></label>
              <label>Username<input autoComplete="off" placeholder="optional" {...register("username")} /></label>
              <label>Password
                <input type="password" autoComplete="new-password" disabled={f.clearPassword}
                  placeholder={d.password_set ? "saved (leave empty to keep it)" : "optional"} {...register("password")} />
              </label>
              {d.password_set && <label className="check"><input type="checkbox" {...register("clearPassword")} />Remove the saved password</label>}
            </div>
            {!d.secret_key_set && <p className="faint">The server needs QC6_SECRET_KEY set to store a password (it is encrypted with it).</p>}
            {f.security === "none" && <p className="faint">Without TLS the password and e-mail travel unencrypted: use it only for a relay on your own network.</p>}
          </fieldset>

          <fieldset>
            <legend>Who gets it</legend>
            <div className="mail-grid">
              <label>Sender e-mail<input type="email" placeholder="qc@example.com" aria-invalid={!!formState.errors.sender || undefined} {...register("sender")} /></label>
              <label className="wide">Recipients (comma separated, up to 20)
                <textarea rows={2} placeholder="seo-team@example.com, lead@example.com" aria-invalid={!!formState.errors.recipients || undefined} {...register("recipients")} /></label>
            </div>
            <label className="check"><input type="checkbox" {...register("attach_report")} />
              Attach the Management report (Excel; checked to be complete before it's attached, up to {d.max_attach_mb ?? 20} MB)</label>
          </fieldset>

          {allErrors(formState.errors).length > 0 && <div className="error-box" role="alert">
            {allErrors(formState.errors).map((m) => <p key={m} className="m-0">{m}</p>)}</div>}
          {err && <div className="error-box" role="alert"><b>{err.title}</b><p>{err.detail}</p></div>}
          <div className="row flex-wrap">
            <button className="btn primary" disabled={!!busy}>{busy === "save" ? "Saving…" : "Save settings"}</button>
            <button type="button" className="btn" disabled={!!busy || !f.host?.trim() || !f.sender?.trim() || !f.recipients?.trim()} onClick={() => act("test")}>
              <Icon name="mail" />{busy === "test" ? "Sending…" : "Send test e-mail"}</button>
            {last && <button type="button" className="btn quiet" disabled={!!busy || !d.host} onClick={() => act("send")}>
              {busy === "send" ? "Sending…" : `Send the summary of check ${last.id} now`}</button>}
          </div>
        </form>
      )}
      </div></div>
    </div>
  );
}
