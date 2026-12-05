import { useEffect, useState } from "react";
import { api, type Site } from "../api";
import { useToast } from "../ui";

/* Crawling behind a login form: QC signs in with a test account before a check and keeps the session cookie for the
   site's own hosts. The password is stored encrypted and never shown again. */

type Login = { url: string; username: string; password: string; user_field: string; password_field: string; submit: string; success_text: string };
const EMPTY: Login = { url: "", username: "", password: "", user_field: "", password_field: "", submit: "", success_text: "" };

export function SiteLoginPanel({ site }: { site: Site }) {
  const toast = useToast();
  const saved = site.settings?.login as (Omit<Login, "password"> & { has_password?: boolean }) | undefined;
  const [f, setF] = useState<Login>({ ...EMPTY, ...(saved || {}), password: "" });
  const [more, setMore] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; title: string; detail?: string } | null>(null);
  useEffect(() => { setF({ ...EMPTY, ...((site.settings?.login as object) || {}), password: "" }); setMsg(null); }, [site.id]);
  const set = (k: keyof Login) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });

  const save = async () => {
    setBusy(true); setMsg(null);
    try {
      const out = await api.patchSite(site.id, { login: f });
      site.settings = out.settings; setF({ ...f, password: "" });
      toast("Saved. Checks sign in first.");
    } catch (e: any) { setMsg({ ok: false, title: e.title || "Not saved", detail: e.detail || e.message }); } finally { setBusy(false); }
  };
  const test = async () => {
    setBusy(true); setMsg(null);
    try { const r = await api.loginTest(site.id); setMsg({ ok: true, title: `Signed in. The site set ${r.cookies} cookie${r.cookies === 1 ? "" : "s"}.` }); }
    catch (e: any) { setMsg({ ok: false, title: e.title || "Signing in didn't work", detail: e.detail || e.message }); } finally { setBusy(false); }
  };
  const remove = async () => {
    if (!window.confirm("Remove the login? Checks then see the site as a visitor who isn't signed in.")) return;
    setBusy(true);
    try { const out = await api.patchSite(site.id, { login: { clear: true } }); site.settings = out.settings; setF(EMPTY); setMsg(null); toast("Login removed."); }
    finally { setBusy(false); }
  };

  return (
    <form className="mail-form" aria-label="Login form" onSubmit={(e) => { e.preventDefault(); save(); }}>
      <p className="faint" style={{ marginTop: 0 }}>Use a test account with read-only rights. QC sends the session only to {site.primary_host},
        and never to addresses that look like signing out.</p>
      <div className="mail-grid">
        <label className="wide">Login page<input type="url" required value={f.url} placeholder={`${site.base_url.replace(/\/$/, "")}/login`} onChange={set("url")} /></label>
        <label>User name or email<input required autoComplete="off" value={f.username} onChange={set("username")} /></label>
        <label>Password<input type="password" autoComplete="new-password" value={f.password} required={!saved?.has_password}
          placeholder={saved?.has_password ? "Saved. Type to change it" : ""} onChange={set("password")} /></label>
      </div>
      <button type="button" className="btn small quiet" aria-expanded={more} onClick={() => setMore(!more)}>{more ? "Fewer options" : "If the form isn't found…"}</button>
      {more && <div className="mail-grid">
        <label>User-name box (CSS)<input value={f.user_field} placeholder="#email" onChange={set("user_field")} /></label>
        <label>Password box (CSS)<input value={f.password_field} placeholder="input[type=password]" onChange={set("password_field")} /></label>
        <label>Button to press (CSS)<input value={f.submit} placeholder="button[type=submit]" onChange={set("submit")} /></label>
        <label>Text shown only when signed in<input value={f.success_text} placeholder="Sign out" onChange={set("success_text")} /></label>
      </div>}
      {msg && <div className={msg.ok ? "ok-note" : "error-box"} role={msg.ok ? "status" : "alert"}><b>{msg.title}</b>{msg.detail && <p>{msg.detail}</p>}</div>}
      <div className="row">
        <button className="btn primary" disabled={busy}>Save</button>
        <button type="button" className="btn" disabled={busy || !saved} onClick={test}>{busy ? "Working…" : "Test sign-in"}</button>
        {saved && <button type="button" className="btn quiet" disabled={busy} onClick={remove}>Remove</button>}
      </div>
    </form>
  );
}
