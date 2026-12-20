import { StrictMode, useEffect, useMemo, useRef, useState } from "react";
import { QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider, createHashRouter, useLocation, useRouteError } from "react-router-dom";
import { createRoot } from "react-dom/client";
import "./styles/tokens.css";               // first: the design tokens (revamp R1)
import "./styles/tailwind.css";
import "./styles/app.css";
import "./styles/components.css";           // the design-system components (src/components/ui)
import "./styles/responsive.css";            // last: the responsive foundation (UI-F) wins
import { api, type Site } from "./api";
import { queryClient } from "./query";
import { useApp } from "./store";
import { WAKE_TEXT, useScreenAwake } from "./wakeLock";
import { Confirm, ErrorBox, Icon, ToastProvider, useLoad } from "./ui";
import { Palette, type Screen } from "./palette";
import { InsightsView } from "./views/Insights";
import { SeoReportView } from "./views/SeoReport";
import { GrowthView } from "./views/Growth";
import { TodayView } from "./views/Today";
import { PagesView } from "./views/Pages";
import { LiveView } from "./views/Live";
import { FixesView } from "./views/Fixes";
import { TicketsView } from "./views/Tickets";
import { DataView } from "./views/Data";
import { MailView } from "./views/Mail";
import { ConnectionsView } from "./views/Connections";
import { SettingsView } from "./views/Settings";
import { SchedulesView } from "./views/Schedules";
import { CustomSearchView } from "./views/CustomSearch";
import { LogsView } from "./views/Logs";
import { QueueView } from "./views/Queue";
import { PageView } from "./views/Page";
import { JourneysView } from "./views/Journeys";
import { LinksView } from "./views/Links";
import { AccountView, ResetPassword, SignIn, VerifySignup } from "./views/Account";
import { StartView } from "./views/Start";
import { SitesView } from "./views/Sites";
import { SiteView } from "./views/Site";
import { DesignSystemView } from "./views/DesignSystem";
import { Breadcrumbs, type Crumb } from "./components/ui";

export type Route = { view: string; params: URLSearchParams };
/* Routing runs on React Router's hash router: addresses stay #/view?params, so links people
   saved and the href="#/..." links across the screens keep working. */
function routeOf(pathname: string, search: string): Route {
  const view = pathname.replace(/^\/+/, "").split("/")[0];
  return { view: view || "start", params: new URLSearchParams(search) };
}
function useRoute(): Route {
  const loc = useLocation();
  return useMemo(() => routeOf(loc.pathname, loc.search), [loc.pathname, loc.search]);
}
export function go(view: string, params: Record<string, string | number> = {}) {
  const q = new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v)])).toString();
  void router.navigate(`/${view}${q ? "?" + q : ""}`);
}

/* Navigation (revamp R1): the product areas from the revamp brief, built from the screens that exist today. Every
   address (#/view) is unchanged, so saved links keep working; nothing is hidden behind "More tools" any more. Later
   phases add SEO Intelligence (R4) and Reports (R6) to these groups. WP-3: Sites, first, lists every site. */
const NAV_GROUPS: { label: string; items: [string, string, string, string][] }[] = [
  { label: "Overview", items: [["sites", "desktop", "Sites", "sites projects websites domains add site manage delete history switch"],
    ["today", "today", "Command Center", "home dashboard command center health score today needs"],
    ["insights", "up", "Health & trends", "insights trends charts score explain dimensions"]] },
  { label: "Crawl", items: [["start", "play", "New check", "start crawl sitemap upload sheet url jobs results ticket"],
    ["live", "live", "Live crawl", "check running progress live run pause resume"],
    ["queue", "layers", "Crawl queue", "queue jobs status queued running completed failed retry progress"],
    ["schedules", "calendar", "Schedules", "schedule repeat daily weekly every hours alert email recurring automatic"]] },
  { label: "Analyze", items: [["fixes", "fix", "Problems", "issues problems fixes inbox"],
    ["pages", "page", "All pages", "all pages inventory urls compare page explorer"],
    ["seo", "page", "SEO report", "seo report elements canonical hreflang mobile pdf excel workbook history compare"],
    ["links", "link", "Links & images", "broken redirects images anchors link intelligence"],
    ["journeys", "journey", "Journeys", "flows paths"],
    ["logs", "database", "Log files", "server access logs googlebot bingbot crawl budget bots apache nginx iis"],
    ["growth", "growth", "Search growth", "growth opportunities search console queries gsc url report"]] },
  { label: "Act & share", items: [["tickets", "page", "Tickets", "ticket raise ops jira template internal"],
    ["email", "mail", "Email summary", "smtp mail email summary report send settings"]] },
  { label: "Tools", items: [["data", "database", "Data explorer", "sql query database explore table url_results debug"],
    ["custom", "search", "Custom search", "custom search find text regex contains extraction phone number tag"]] },
  { label: "Settings", items: [["connections", "link", "Connections", "integrations ai openai gemini anthropic ollama pagespeed lighthouse looker data studio feed sheets cli command line mcp api"],
    ["settings", "settings", "Settings", "settings options configuration config preferences speed rate search console brand terms sync days server environment"]] },
];
const NAV = NAV_GROUPS.flatMap((g) => g.items);
const SCREEN_VIEWS: Record<string, true> = Object.fromEntries([...NAV.map((n) => n[0]), "page", "design", "site"].map((v) => [v, true]));
const SCREENS: Screen[] = [...NAV.map(([view, icon, label, words]) => ({ view, icon, label, words })),
  { view: "design", icon: "settings", label: "Design system", words: "design system components tokens colours typography status ui kit" }];
const GROUP_OF: Record<string, string> = Object.fromEntries(NAV_GROUPS.flatMap((g) => g.items.map(([v]) => [v, g.label])));
const TABS: [string, string, string][] = [["start", "play", "Check"], ["fixes", "fix", "Problems"], ["tickets", "page", "Tickets"]];
const TITLES: Record<string, string> = { ...Object.fromEntries(NAV.map((n) => [n[0], n[2]])), page: "Page", site: "Site", account: "Your account", design: "Design system" };

/* Where you are: site, product area, screen. A page detail sits under Pages. */
function crumbsFor(view: string, site?: Site): Crumb[] {
  const out: Crumb[] = [];
  if (view === "sites") return [{ label: "Sites" }];
  if (view === "site") return [{ label: "Sites", href: "#/sites" }, { label: site?.primary_host || "Site" }];
  if (site && view !== "account") out.push({ label: site.primary_host, href: `#/site?id=${site.id}` });
  if (view === "page") return [...out, { label: "Analyze" }, { label: "All pages", href: "#/pages" }, { label: "Page" }];
  if (view === "design") return [...out, { label: "Settings" }, { label: "Design system" }];
  const v = view in SCREEN_VIEWS || view === "account" ? view : "start";
  if (GROUP_OF[v]) out.push({ label: GROUP_OF[v] });
  out.push({ label: TITLES[v] || "New check" });
  return out;
}

const THEMES: [("system" | "light" | "dark"), string][] = [["system", "System"], ["light", "Light"], ["dark", "Dark"]];
function ThemePicker() {
  const { theme, setTheme } = useApp();
  const cur = theme || "system";
  return (
    <div className="theme-pick" role="radiogroup" aria-label="Colour theme">
      {THEMES.map(([v, l]) => (
        <button key={v} type="button" role="radio" aria-checked={cur === v} onClick={() => setTheme(v === "system" ? null : v)}>{l}</button>
      ))}
    </div>
  );
}

function App({ local }: { local: boolean }) {
  const route = useRoute();
  const sites = useLoad(() => api.sites(), []);
  const { siteId, pickSite, theme, palette, setPalette, menu, setMenu } = useApp();
  const site: Site | undefined = useMemo(() => {
    const list = sites.data?.sites || [];
    return list.find((s) => s.id === siteId) || list[0];
  }, [sites.data, siteId]);
  const [clearing, setClearing] = useState(false);
  const awake = useScreenAwake();
  useEffect(() => {
    if (theme) document.documentElement.dataset.theme = theme;
    else delete document.documentElement.dataset.theme;
  }, [theme]);
  useEffect(() => { document.title = `${TITLES[route.view] || "New check"} · CrawlPulse QC V6`; }, [route.view]);
  useEffect(() => { setMenu(false); }, [route.view, route.params.toString(), setMenu]);
  useEffect(() => {                                       // a modal open: everything behind it is inert
    const phoneMenu = menu && window.matchMedia("(max-width: 900px)").matches;
    const behind = palette ? ["main", ".rail", ".topbar", ".appbar", ".tabbar", ".skip"] : phoneMenu ? ["main", ".topbar", ".appbar", ".tabbar", ".skip"] : [];
    document.querySelectorAll("main, .rail, .topbar, .appbar, .tabbar, .skip").forEach((el) => el.removeAttribute("inert"));
    behind.forEach((sel) => document.querySelector(sel)?.setAttribute("inert", ""));
  }, [palette, menu, route.view]);
  const wasOpen = useRef(false);
  useEffect(() => {                                       // phone menu: focus goes in when it opens, back when it closes
    if (!window.matchMedia("(max-width: 900px)").matches) return;
    if (menu) (document.querySelector(".rail-close") as HTMLElement | null)?.focus();
    else if (wasOpen.current) (document.querySelector('.topbar .icon-btn[aria-controls="rail"]') as HTMLElement | null)?.focus({ preventScroll: true });
    wasOpen.current = menu;
  }, [menu]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const typing = /^(INPUT|TEXTAREA|SELECT)$/.test((e.target as HTMLElement)?.tagName) || (e.target as HTMLElement)?.isContentEditable;
      if ((e.key === "k" || e.key === "K") && (e.ctrlKey || e.metaKey)) { e.preventDefault(); setPalette(true); }
      else if (e.key === "/" && !typing && !palette) { e.preventDefault(); setPalette(true); }
      else if (e.key === "Escape" && menu) setMenu(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [palette, menu, setPalette, setMenu]);

  let body;
  if (sites.error) body = <ErrorBox text={sites.error} onRetry={sites.reload} />;
  else if (!sites.data) body = <p className="faint">Loading…</p>;
  else if (route.view === "account" && local) body = <AccountView />;
  else if (route.view === "sites") body = <SitesView params={route.params} onChanged={sites.reload} />;
  else if (route.view === "site") body = <SiteView params={route.params} onChanged={sites.reload} />;
  else if (route.view === "start" || !site || !(route.view in SCREEN_VIEWS))   // no setup screens: anything else lands on New check
    body = <StartView params={route.params} onSite={(id) => { if (id !== site?.id) { sites.reload(); pickSite(id); } }}
      onSitesChanged={() => sites.reload()} />;
  else {
    const p = { site, params: route.params };
    body = route.view === "design" ? <DesignSystemView /> : {
      today: <TodayView {...p} />, insights: <InsightsView {...p} />, seo: <SeoReportView {...p} />, growth: <GrowthView {...p} />, live: <LiveView {...p} />, fixes: <FixesView {...p} />, pages: <PagesView {...p} />, tickets: <TicketsView {...p} />, page: <PageView {...p} />,
      journeys: <JourneysView {...p} />, links: <LinksView {...p} />, data: <DataView {...p} />, email: <MailView {...p} />, connections: <ConnectionsView {...p} />, settings: <SettingsView {...p} onSaved={sites.reload} />, schedules: <SchedulesView {...p} />, custom: <CustomSearchView {...p} onSaved={sites.reload} />, queue: <QueueView {...p} />, logs: <LogsView {...p} />,
    }[route.view] || <TodayView {...p} />;
  }

  const current = route.view === "page" ? "pages" : route.view === "site" ? "sites" : route.view;
  return (
    <div className={`app ${menu ? "menu-open" : ""}`}>
      <a className="skip" href="#main">Skip to content</a>
      <header className="topbar">
        <button className="icon-btn" aria-label="Open the menu" aria-expanded={menu} aria-controls="rail" onClick={() => setMenu(true)}><Icon name="menu" /></button>
        <div className="topbar-title"><b>{TITLES[route.view] || "New check"}</b>{site && <span>{site.primary_host}{GROUP_OF[route.view] ? ` · ${GROUP_OF[route.view]}` : ""}</span>}</div>
        <button className="icon-btn" aria-label="Quick jump" onClick={() => setPalette(true)}><Icon name="search" /></button>
      </header>
      {menu && <div className="rail-back" onClick={() => setMenu(false)} />}
      <aside className="rail" id="rail" aria-label="Main">
        <div className="logo"><div className="logo-mark">QC</div><div><b>QC V6</b><span>Site quality</span></div>
          <button className="icon-btn rail-close" aria-label="Close the menu" onClick={() => setMenu(false)}><Icon name="close" /></button></div>
        {site && <p className="site-now" title="The site the screens below show: the one you opened last. Pick another under Sites.">Showing <a href={`#/site?id=${site.id}`}><b>{site.primary_host}</b></a></p>}
        <button className="jump" onClick={() => setPalette(true)}><Icon name="search" /><span>Jump to…</span><kbd>Ctrl K</kbd></button>
        <nav aria-label="Sections">
          {NAV_GROUPS.map((g) => {
            const id = `ng-${g.label.replace(/\W/g, "")}`;
            return (
              <div className="nav-group" key={g.label} role="group" aria-labelledby={id}>
                <p className="nav-label" id={id}>{g.label}</p>
                {g.items.map(([v, icon, label]) => (
                  <a key={v} className="nav" href={`#/${v}`} aria-current={current === v ? "page" : undefined}>
                    <Icon name={icon} />{label}
                    {v === "fixes" && site?.open_fixes ? <span className="count" aria-label={`${site.open_fixes} open`}>{site.open_fixes}</span> : null}
                  </a>
                ))}
              </div>
            );
          })}
        </nav>
        <div className="foot">
          {local && <a className="nav" href="#/account" style={{ padding: "4px 0" }} aria-current={current === "account" ? "page" : undefined}>Your account</a>}
          <button className="btn quiet danger-text" onClick={() => setClearing(true)} style={{ justifyContent: "flex-start", padding: 0 }}>
            Clear all data…</button>
          <button className="awake-switch" role="switch" aria-checked={awake.wanted} onClick={awake.toggle}
            disabled={awake.state === "unsupported"} title={WAKE_TEXT[awake.state]}>
            <span className="awake-track" aria-hidden="true"><i /></span>
            <span><b>Keep screen awake</b><small>{WAKE_TEXT[awake.state]}</small></span>
          </button>
          <ThemePicker />
        </div>
      </aside>
      <div className="workspace">
        <header className="appbar">
          <Breadcrumbs items={crumbsFor(route.view, site)} />
          <div className="appbar-actions">
            <button className="btn small quiet" onClick={() => setPalette(true)}><Icon name="search" />Search<kbd>Ctrl K</kbd></button>
          </div>
        </header>
        <main id="main" key={`${route.view}-${site?.id}`} tabIndex={-1}>{body}</main>
      </div>
      <nav className="tabbar" aria-label="Main sections">
        {TABS.map(([v, icon, label]) => (
          <a key={v} href={`#/${v}`} aria-current={current === v ? "page" : undefined}><Icon name={icon} /><span>{label}</span></a>
        ))}
        <button aria-expanded={menu} aria-controls="rail" onClick={() => setMenu(true)}><Icon name="more" /><span>More</span></button>
      </nav>
      {palette && <Palette site={site} screens={SCREENS} onClose={() => setPalette(false)} />}
      {clearing && (
        <Confirm title="Clear all data?" confirmText="Clear all data" typeToConfirm="DELETE" onClose={() => setClearing(false)}
          onConfirm={async () => {
            await api.clearAllData("DELETE");
            try { Object.keys(localStorage).filter((k) => k.startsWith("qc6-") && k !== "qc6-theme").forEach((k) => localStorage.removeItem(k)); } catch { /* storage blocked */ }
            try { sessionStorage.clear(); } catch { /* storage blocked */ }
            try { if ("caches" in window) for (const k of await caches.keys()) await caches.delete(k); } catch { /* no cache storage */ }
            window.location.hash = "#/start";
            window.location.reload();
          }}>
          <p style={{ marginTop: 0 }}>This erases every site, check, URL list, report, problem and ticket from QC's database, the stored
            files (crawl data, Excel reports, screenshots) from this computer, and QC's saved data in this browser.</p>
          <p>Sign-in accounts stay. <b>It can't be undone.</b> A check that is running must be paused or cancelled first.</p>
        </Confirm>
      )}
    </div>
  );
}

/* With QC's own sign-in (QC6_AUTH=local) nothing else loads until you're signed in. */
function Root() {
  const mode = useLoad(() => api.authMode(), []);
  const r = useRoute();
  if (mode.error) return <main id="main" className="signin"><ErrorBox text={mode.error} onRetry={mode.reload} /></main>;
  if (!mode.data) return null;
  const local = mode.data.mode === "local";
  if (local && r.view === "reset" && r.params.get("token")) return <ResetPassword token={r.params.get("token")!} />;
  if (local && r.view === "verify" && r.params.get("token")) return <VerifySignup token={r.params.get("token")!} />;
  if (local && !mode.data.signed_in) return <SignIn onDone={() => window.location.reload()} signupDomains={mode.data.signup ? mode.data.signup_domains || [] : []} />;
  return <App local={local} />;
}

function RouteError() {
  const e = useRouteError() as { message?: string } | null;
  return <main id="main" className="signin"><ErrorBox text={`This screen hit a problem: ${e?.message || String(e)}`} onRetry={() => window.location.reload()} /></main>;
}

const router = createHashRouter([{ path: "*", element: <Root />, errorElement: <RouteError /> }], {
  future: { v7_relativeSplatPath: true, v7_fetcherPersist: true, v7_normalizeFormMethod: true, v7_partialHydration: true, v7_skipActionErrorRevalidation: true },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <ToastProvider><RouterProvider router={router} future={{ v7_startTransition: true }} /></ToastProvider>
    </QueryClientProvider>
  </StrictMode>,
);
