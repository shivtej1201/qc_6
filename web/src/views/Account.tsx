import { useEffect, useState } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import type { z } from "zod";
import { signUpSchema, allErrors, codeSchema, firstError, passwordChangeSchema, passwordOnlySchema, resetSchema, signInSchema, twoFactorCodeSchema } from "../lib/forms";
import { api } from "../api";
import { useViewMotion } from "../motion";
import { ErrorBox, useLoad, useToast } from "../ui";

/* QC's own sign-in (QC6_AUTH=local): the sign-in screen, and "Your account" (password, two-factor, sign out). */

const problem = (x: any) => (x.detail ? `${x.title}. ${x.detail}` : x.title || x.message);

export function SignIn({ onDone, signupDomains = [] }: { onDone: () => void; signupDomains?: string[] }) {
  const [creating, setCreating] = useState(false);
  if (creating) return <SignUp domains={signupDomains} onBack={() => setCreating(false)} />;
  return <SignInForm onDone={onDone} onCreate={signupDomains.length ? () => setCreating(true) : undefined} />;
}

function SignInForm({ onDone, onCreate }: { onDone: () => void; onCreate?: () => void }) {
  const [step, setStep] = useState<"password" | "code">("password");
  const [err, setErr] = useState<string | null>(null);
  const [sent, setSent] = useState<string | null>(null);
  const creds = useForm<z.infer<typeof signInSchema>>({ resolver: zodResolver(signInSchema), defaultValues: { email: "", password: "" } });
  const second = useForm<z.infer<typeof codeSchema>>({ resolver: zodResolver(codeSchema), defaultValues: { code: "" } });
  useEffect(() => { if (step === "code") second.setFocus("code"); }, [step, second]);
  const busy = creds.formState.isSubmitting || second.formState.isSubmitting;
  const fieldErr = step === "password" ? firstError(creds.formState.errors) : firstError(second.formState.errors);

  const onPassword = creds.handleSubmit(async ({ email, password }) => {
    setErr(null);
    try {
      const r = await api.login(email, password);
      creds.setValue("password", "");
      if (r.two_factor) setStep("code"); else onDone();
    } catch (x: any) { setErr(problem(x)); }
  });
  const onCode = second.handleSubmit(async ({ code }) => {
    setErr(null);
    try {
      const r = await api.secondFactor(code);
      if (r.recovery_codes_left != null) window.alert(`You used a recovery code. ${r.recovery_codes_left} left; make new ones under Your account if that's low.`);
      onDone();
    } catch (x: any) {
      setErr(problem(x));
      if (x.status === 401 && /Sign in again/.test(x.title)) setStep("password");
    }
  });
  return (
    <main className="signin" id="main">
      <form className="panel grid" onSubmit={step === "password" ? onPassword : onCode} aria-labelledby="si-h" style={{ gap: 14 }}>
        <div className="logo"><div className="logo-mark">QC</div><div><b>QC V6</b><span>Site quality</span></div></div>
        <h1 id="si-h" style={{ fontSize: 24 }}>{step === "password" ? "Sign in" : "Two-factor code"}</h1>
        {step === "password" ? (
          <>
            <label className="grid" style={{ gap: 4 }}>E-mail
              <input className="input" type="email" autoComplete="username" required autoFocus
                aria-invalid={!!creds.formState.errors.email || undefined} {...creds.register("email")} /></label>
            <label className="grid" style={{ gap: 4 }}>Password
              <input className="input" type="password" autoComplete="current-password" required
                aria-invalid={!!creds.formState.errors.password || undefined} {...creds.register("password")} /></label>
          </>
        ) : (
          <label className="grid" style={{ gap: 4 }}>The 6-digit code from your authenticator app, or a recovery code
            <input className="input" inputMode="numeric" autoComplete="one-time-code" required
              aria-invalid={!!second.formState.errors.code || undefined} {...second.register("code")} /></label>
        )}
        {(err || fieldErr) && <div className="error-box" role="alert">{err || fieldErr}</div>}
        <button className="btn primary" type="submit" disabled={busy}>{busy ? "Checking…" : step === "password" ? "Sign in" : "Continue"}</button>
        {step === "password" && <button type="button" className="btn quiet small" style={{ justifySelf: "start", padding: 0 }}
          onClick={async () => {
            const email = creds.getValues("email").trim();
            if (!email) { setErr("Type your e-mail first, then choose Forgot your password."); return; }
            try { const r = await api.forgot(email); setErr(null); setSent(r.mail ? "If that address has an account, a link to choose a new password is on its way (valid 30 minutes)."
              : "E-mail isn't set up on this QC. Ask whoever runs it to reset your password."); }
            catch (x: any) { setErr(problem(x)); }
          }}>Forgot your password?</button>}
        {sent && <p role="status" style={{ margin: 0, fontSize: 14 }}>{sent}</p>}
        {step === "password" && onCreate && <p style={{ margin: 0, fontSize: 14 }}>New here?{" "}
          <button type="button" className="btn quiet small" style={{ padding: 0, minHeight: 0 }} onClick={onCreate}>Create an account</button></p>}
        <p className="faint" style={{ fontSize: 13, margin: 0 }}>Lost your phone? Whoever runs QC can turn two-factor off with
          <span className="mono"> python -m qc6.admin reset-2fa</span>.</p>
      </form>
    </main>
  );
}

export function AccountView() {
  const acc = useLoad(() => api.account(), []);
  const ref = useViewMotion<HTMLDivElement>([!!acc.data]);
  const toast = useToast();
  const pw = useForm<z.infer<typeof passwordChangeSchema>>({ resolver: zodResolver(passwordChangeSchema), mode: "onChange", defaultValues: { current: "", next: "" } });
  const tf = useForm<{ code: string }>({ resolver: zodResolver(twoFactorCodeSchema), mode: "onChange", defaultValues: { code: "" } });
  const off = useForm<z.infer<typeof passwordOnlySchema>>({ resolver: zodResolver(passwordOnlySchema), mode: "onChange", defaultValues: { password: "" } });
  const [setup, setSetup] = useState<{ secret: string; uri: string } | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const run = async (f: () => Promise<void>) => { setErr(null); try { await f(); } catch (x: any) { setErr(problem(x)); } };
  if (acc.error) return <ErrorBox text={acc.error} onRetry={acc.reload} />;
  if (!acc.data) return <p className="faint">Loading…</p>;
  return (
    <div className="view" ref={ref} style={{ maxWidth: 760 }}>
      <div className="head"><div><h1>Your account</h1><p className="lede">Signed in as {acc.data.email}.</p></div>
        <button className="btn" onClick={() => run(async () => { await api.logout(); window.location.hash = "/today"; window.location.reload(); })}>Sign out</button></div>
      {err && <div className="error-box" role="alert" style={{ marginBottom: 14 }}>{err}</div>}
      <section className="panel grid" data-reveal>
        <h2>Password</h2>
        <form className="grid" style={{ gap: 10 }} onSubmit={pw.handleSubmit((v) => run(async () => {
          await api.changePassword(v.current, v.next); pw.reset(); toast("Password changed. Your other sessions were signed out."); }))}>
          <label className="grid" style={{ gap: 4 }}>Current password<input className="input" type="password" autoComplete="current-password"
            {...pw.register("current")} /></label>
          <label className="grid" style={{ gap: 4 }}>New password <span className="faint" style={{ fontSize: 13 }}>at least 10 characters; a short sentence works well</span>
            <input className="input" type="password" autoComplete="new-password" {...pw.register("next")} /></label>
          <div><button className="btn primary" type="submit" disabled={!pw.formState.isValid}>Change password</button></div>
        </form>
      </section>
      <section className="panel grid" data-reveal style={{ marginTop: 16 }}>
        <h2>Two-factor sign-in</h2>
        {codes ? (
          <>
            <p style={{ margin: 0 }}><b>Two-factor is on.</b> Save these recovery codes somewhere safe. Each works once if you lose your phone. They won't be shown again.</p>
            <pre className="ai-ev" style={{ fontSize: 14 }}>{codes.join("\n")}</pre>
            <div><button className="btn" onClick={() => { setCodes(null); acc.reload(); }}>I've saved them</button></div>
          </>
        ) : acc.data.two_factor ? (
          <>
            <p style={{ margin: 0 }}>On. Signing in asks for a code from your authenticator app. {acc.data.recovery_codes_left} recovery codes left.</p>
            <form className="row" onSubmit={off.handleSubmit((v) => run(async () => { await api.twoFactorDisable(v.password); off.reset(); toast("Two-factor is off."); acc.reload(); }))}>
              <label className="sr-only" htmlFor="off-pw">Your password</label>
              <input id="off-pw" className="input" type="password" placeholder="Your password" autoComplete="current-password" {...off.register("password")} />
              <button className="btn" type="submit" disabled={!off.formState.isValid}>Turn off</button>
            </form>
          </>
        ) : setup ? (
          <>
            <ol className="steps">
              <li>Open an authenticator app (Google Authenticator, Microsoft Authenticator, Aegis, 1Password…).</li>
              <li>Add an account with this key: <b className="mono" style={{ wordBreak: "break-all" }}>{setup.secret.replace(/(.{4})/g, "$1 ").trim()}</b>
                {" "}(on a phone you can <a href={setup.uri}>open it in the app</a>).</li>
              <li>Type the 6-digit code it shows:</li>
            </ol>
            <form className="row" onSubmit={tf.handleSubmit((v) => run(async () => { const r = await api.twoFactorEnable(setup.secret, v.code); setCodes(r.recovery_codes); setSetup(null); tf.reset(); }))}>
              <label className="sr-only" htmlFor="tf-code">Code</label>
              <input id="tf-code" className="input" inputMode="numeric" autoComplete="one-time-code" placeholder="123456" {...tf.register("code")} />
              <button className="btn primary" type="submit" disabled={!tf.formState.isValid}>Turn on</button>
              <button className="btn quiet" type="button" onClick={() => setSetup(null)}>Cancel</button>
            </form>
          </>
        ) : (
          <>
            <p style={{ margin: 0 }}>Off. With it on, signing in also needs a code from your phone, so a stolen password isn't enough.</p>
            <div><button className="btn primary" onClick={() => run(async () => setSetup(await api.twoFactorSetup()))}>Set up two-factor</button></div>
          </>
        )}
      </section>
    </div>
  );
}


/* The page an e-mailed reset link opens (#/reset?token=...). */
export function ResetPassword({ token }: { token: string }) {
  const f = useForm<z.infer<typeof resetSchema>>({ resolver: zodResolver(resetSchema), mode: "onChange", defaultValues: { password: "" } });
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  return (
    <main className="signin" id="main">
      <form className="panel grid" style={{ gap: 14 }} aria-labelledby="rp-h" onSubmit={f.handleSubmit(async (v) => {
        try { await api.resetPassword(token, v.password); setDone(true); }
        catch (x: any) { setErr(problem(x)); }
      })}>
        <div className="logo"><div className="logo-mark">QC</div><div><b>QC V6</b><span>Site quality</span></div></div>
        <h1 id="rp-h" style={{ fontSize: 24 }}>Choose a new password</h1>
        {done ? (<>
          <p role="status" style={{ margin: 0 }}>Done. Every place you were signed in has been signed out.</p>
          <a className="btn primary" href="#/start" onClick={() => window.setTimeout(() => window.location.reload(), 0)}>Sign in</a>
        </>) : (<>
          <label className="grid" style={{ gap: 4 }}>New password <span className="faint" style={{ fontSize: 13 }}>at least 10 characters</span>
            <input className="input" type="password" autoComplete="new-password" autoFocus {...f.register("password")} /></label>
          {err && <div className="error-box" role="alert">{err}</div>}
          <button className="btn primary" type="submit" disabled={!f.formState.isValid}>Save the new password</button>
        </>)}
      </form>
    </main>
  );
}

/* Self sign-up (on when QC6_SIGNUP_DOMAINS is set and mail works): a work address and a password; the account is made
   when the e-mailed link is opened. The answer is the same whether or not the address already has an account. */
function SignUp({ domains, onBack }: { domains: string[]; onBack: () => void }) {
  const schema = signUpSchema(domains);
  const f = useForm<z.infer<typeof schema>>({ resolver: zodResolver(schema), defaultValues: { email: "", password: "", again: "" } });
  const [err, setErr] = useState<string | null>(null);
  const [sentTo, setSentTo] = useState<string | null>(null);
  const fieldErrs = allErrors(f.formState.errors);
  return (
    <main className="signin" id="main">
      <form className="panel grid" style={{ gap: 14 }} aria-labelledby="su-h" noValidate onSubmit={f.handleSubmit(async (v) => {
        setErr(null);
        try { await api.signup(v.email, v.password); setSentTo(v.email.trim().toLowerCase()); }
        catch (x: any) { setErr(problem(x)); }
      })}>
        <div className="logo"><div className="logo-mark">QC</div><div><b>QC V6</b><span>Site quality</span></div></div>
        <h1 id="su-h" style={{ fontSize: 24 }}>Create an account</h1>
        {sentTo ? (<>
          <p role="status" style={{ margin: 0 }}>Check <b>{sentTo}</b>: a link to confirm the address is on its way (valid 24 hours).
            The account is made when you open it; then sign in with the password you chose.</p>
          <button type="button" className="btn" onClick={onBack}>Back to sign in</button>
        </>) : (<>
          <p className="faint" style={{ margin: 0, fontSize: 14 }}>For {domains.map((d) => "@" + d).join(", ")} addresses. New accounts can look at
            everything; whoever runs QC can give more rights.</p>
          <label className="grid" style={{ gap: 4 }}>Work e-mail
            <input className="input" type="email" autoComplete="email" autoFocus aria-invalid={!!f.formState.errors.email || undefined} {...f.register("email")} /></label>
          <label className="grid" style={{ gap: 4 }}>Password <span className="faint" style={{ fontSize: 13 }}>at least 10 characters; a short sentence works well</span>
            <input className="input" type="password" autoComplete="new-password" aria-invalid={!!f.formState.errors.password || undefined} {...f.register("password")} /></label>
          <label className="grid" style={{ gap: 4 }}>The same password again
            <input className="input" type="password" autoComplete="new-password" aria-invalid={!!f.formState.errors.again || undefined} {...f.register("again")} /></label>
          {(err || fieldErrs.length > 0) && <div className="error-box" role="alert">
            {err ? <p style={{ margin: 0 }}>{err}</p> : fieldErrs.map((m) => <p key={m} style={{ margin: 0 }}>{m}</p>)}</div>}
          <button className="btn primary" type="submit" disabled={f.formState.isSubmitting}>{f.formState.isSubmitting ? "Sending…" : "Create account"}</button>
          <button type="button" className="btn quiet small" style={{ justifySelf: "start", padding: 0 }} onClick={onBack}>I already have an account</button>
        </>)}
      </form>
    </main>
  );
}

const verifying = new Map<string, ReturnType<typeof api.verifySignup>>();

/* The page the sign-up e-mail links to (#/verify?token=…): makes the account, then sends you to sign in. */
export function VerifySignup({ token }: { token: string }) {
  const [state, setState] = useState<{ ok: true; email: string } | { ok: false; text: string } | null>(null);
  useEffect(() => {
    let live = true;
    let once = verifying.get(token);                  // each link works once: never send it twice (StrictMode runs effects twice)
    if (!once) { once = api.verifySignup(token); verifying.set(token, once); }
    once.then((r) => { if (live) setState({ ok: true, email: r.email }); })
      .catch((x: any) => { if (live) setState({ ok: false, text: problem(x) }); });
    return () => { live = false; };
  }, [token]);
  return (
    <main className="signin" id="main">
      <section className="panel grid" style={{ gap: 14 }} aria-labelledby="vf-h">
        <div className="logo"><div className="logo-mark">QC</div><div><b>QC V6</b><span>Site quality</span></div></div>
        <h1 id="vf-h" style={{ fontSize: 24 }}>Confirm your account</h1>
        {!state ? <p className="faint" role="status" style={{ margin: 0 }}>Confirming…</p>
          : state.ok ? <p role="status" style={{ margin: 0 }}>Done: the account for <b>{state.email}</b> is ready. Sign in with the password you chose.</p>
          : <div className="error-box" role="alert">{state.text}</div>}
        {state && <a className="btn primary" href="#/start" onClick={() => window.setTimeout(() => window.location.reload(), 0)}>Go to sign in</a>}
      </section>
    </main>
  );
}
