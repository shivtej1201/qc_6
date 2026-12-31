import { StrictMode, Suspense, lazy, useEffect, useMemo, useRef, useState, type ComponentType } from "react";
import { QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider, createHashRouter, useLocation, useRouteError } from "react-router";
import { createRoot } from "react-dom/client";
import "./styles/tokens.css";               // first: the design tokens and self-hosted fonts
import "./styles/tailwind.css";             // the app's stylesheets in layer "components", then Tailwind utilities
import { api, type Site } from "./api";
import { queryClient } from "./query";
import { useApp } from "./store";
import { WAKE_TEXT, useScreenAwake } from "./wakeLock";
import { ErrorBox, Icon, ToastProvider, count, useLoad } from "./ui";
import { Palette, type Screen } from "./palette";
import { StartView } from "./views/Start";
import { TodayView } from "./views/Today";
import { Breadcrumbs, MenuButton, SiteSwitcher, Skeleton, type Crumb } from "./components/ui";
import { ConnectionBanner } from "./components/ConnectionBanner";

/* Screens load when first opened (UI-1): the start-up bundle carries the shell, New check (the default screen) and the
   Command Center; everything else is its own chunk. */
const named = <M extends Record<K, ComponentType<any>>, K extends keyof M>(load: () => Promise<M>, name: K) =>
  lazy(() => load().then((m) => ({ default: m[name] })));
const InsightsView = named(() => import("./views/Insights"), "InsightsView");
// QC's own sign-in screens (QC6_AUTH=local) are a chunk of their own too: they carry the form libraries (Phase 1 budget)
const AccountView = named(() => import("./views/Account"), "AccountView");
const SignIn = named(() => import("./views/Account"), "SignIn");
const ResetPassword = named(() => import("./views/Account"), "ResetPassword");
const VerifySignup = named(() => import("./views/Account"), "VerifySignup");
const PerformanceView = named(() => import("./views/Performance"), "PerformanceView");
const ReportsView = named(() => import("./views/Reports"), "ReportsView");
const SeoReportView = named(() => import("./views/SeoReport"), "SeoReportView");
const GrowthView = named(() => import("./views/Growth"), "GrowthView");
const PagesView = named(() => import("./views/Pages"), "PagesView");
const SitemapsView = named(() => import("./views/Sitemaps"), "SitemapsView");
const ComponentsView = named(() => import("./views/Components"), "ComponentsView");
const LiveView = named(() => import("./views/Live"), "LiveView");
const FixesView = named(() => import("./views/Fixes"), "FixesView");
const TicketsView = named(() => import("./views/Tickets"), "TicketsView");
const DataView = named(() => import("./views/Data"), "DataView");
const MailView = named(() => import("./views/Mail"), "MailView");
const ConnectionsView = named(() => import("./views/Connections"), "ConnectionsView");
const SettingsView = named(() => import("./views/Settings"), "SettingsView");
const SchedulesView = named(() => import("./views/Schedules"), "SchedulesView");
const CustomSearchView = named(() => import("./views/CustomSearch"), "CustomSearchView");
const LogsView = named(() => import("./views/Logs"), "LogsView");
const QueueView = named(() => import("./views/Queue"), "QueueView");
const PageView = named(() => import("./views/Page"), "PageView");
const JourneysView = named(() => import("./views/Journeys"), "JourneysView");
const LinksView = named(() => import("./views/Links"), "LinksView");
const SitesView = named(() => import("./views/Sites"), "SitesView");
const SiteView = named(() => import("./views/Site"), "SiteView");
const DesignSystemView = named(() => import("./views/DesignSystem"), "DesignSystemView");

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

/* Navigation (UI-1, DESIGN.md §4): the product areas, built from the screens that exist. Every address (#/view) is
   unchanged; labels and groups are new. Images is its own entry for the Images view of Links (#/links?d=images). */
type NavItem = { id: string; view: string; query?: string; siteQuery?: string; local?: true; icon: string; label: string; words: string };
/* siteQuery: the entry is a tab of the current site's own page (#/site?id=<site>&<siteQuery>); local: only with local sign-in. */
const NAV_GROUPS: { label: string; items: NavItem[] }[] = [
  { label: "Overview", items: [
    { id: "today", view: "today", icon: "today", label: "Command Center", words: "home dashboard command center health score today needs" },
    { id: "sites", view: "sites", icon: "desktop", label: "Sites", words: "sites projects websites domains add site manage delete history switch" }] },
  { label: "Crawl", items: [
    { id: "start", view: "start", icon: "play", label: "New check", words: "start crawl sitemap upload sheet url jobs results ticket" },
    { id: "live", view: "live", icon: "live", label: "Live crawl", words: "check running progress live run pause resume" },
    { id: "queue", view: "queue", icon: "layers", label: "Crawl queue", words: "queue jobs status queued running completed failed retry progress" },
    { id: "schedules", view: "schedules", icon: "calendar", label: "Schedules", words: "schedule repeat daily weekly every hours alert email recurring automatic" },
    { id: "history", view: "site", siteQuery: "tab=history", icon: "history", label: "History", words: "history checks past previous runs compare earlier" }] },
  { label: "Intelligence", items: [
    { id: "insights", view: "insights", icon: "up", label: "Health & trends", words: "insights trends charts score explain dimensions seo health performance vitals" },
    { id: "performance", view: "performance", icon: "gauge", label: "Performance", words: "performance speed vitals lcp cls inp ttfb page load time crawl minutes" },
    { id: "seo", view: "seo", icon: "page", label: "SEO report", words: "seo report elements canonical hreflang mobile pdf excel workbook history compare" },
    { id: "pages", view: "pages", icon: "page", label: "All pages", words: "all pages inventory urls compare page explorer crawl explorer" },
    { id: "sitemaps", view: "sitemaps", icon: "layers", label: "Sitemap files", words: "sitemap files sitemaps xml index inventory download http robots lastmod" },
    { id: "components", view: "components", icon: "layers", label: "Components", words: "components website intelligence price emi finance api datalayer interactions store locator widgets" },
    { id: "links", view: "links", icon: "link", label: "Links", words: "links broken redirects anchors link intelligence" },
    { id: "images", view: "links", query: "d=images", icon: "image", label: "Images", words: "images alt text image audit" }] },
  { label: "Work", items: [
    { id: "fixes", view: "fixes", icon: "fix", label: "Problems", words: "issues problems fixes inbox" },
    { id: "tickets", view: "tickets", icon: "page", label: "Tickets", words: "ticket raise ops jira template internal" }] },
  { label: "Reports", items: [
    { id: "reports", view: "reports", icon: "report", label: "Reports", words: "reports download excel pdf zip workbook management package history export summary preview" },
    { id: "email", view: "email", icon: "mail", label: "Email summary", words: "smtp mail email summary report send settings" }] },
  { label: "Data", items: [
    { id: "growth", view: "growth", icon: "growth", label: "Search growth", words: "growth opportunities search console queries gsc url report" },
    { id: "logs", view: "logs", icon: "database", label: "Log files", words: "server access logs googlebot bingbot crawl budget bots apache nginx iis" },
    { id: "journeys", view: "journeys", icon: "journey", label: "Journeys", words: "flows paths" },
    { id: "data", view: "data", icon: "database", label: "Data explorer", words: "sql query database explore table url_results debug" },
    { id: "custom", view: "custom", icon: "search", label: "Custom search", words: "custom search find text regex contains extraction phone number tag" }] },
  { label: "Settings", items: [
    { id: "settings", view: "settings", icon: "settings", label: "Settings", words: "settings options configuration config preferences speed rate search console brand terms sync days server environment danger clear" },
    { id: "connections", view: "connections", icon: "plug", label: "Connections", words: "integrations ai openai gemini anthropic ollama pagespeed lighthouse looker data studio feed sheets cli command line mcp api" },
    { id: "account", view: "account", local: true, icon: "user", label: "Account", words: "account password two-factor 2fa recovery codes sign out profile" },
    { id: "design", view: "design", icon: "swatch", label: "Design system", words: "design system components tokens colours typography status ui kit" }] },
];
const NAV = NAV_GROUPS.flatMap((g) => g.items);
const SCREEN_VIEWS: Record<string, true> = Object.fromEntries([...NAV.filter((n) => !n.local).map((n) => n.view), "page", "site"].map((v) => [v, true]));
/* An entry's address: its own view, or a tab of the current site's page. */
function hrefOf(n: NavItem, site?: Site): string {
  if (n.siteQuery) return site ? `site?id=${site.id}&${n.siteQuery}` : "sites";
  return n.query ? `${n.view}?${n.query}` : n.view;
}
function screensFor(site: Site | undefined, local: boolean): Screen[] {
  return NAV.filter((n) => local || !n.local).map((n) => ({ view: hrefOf(n, site), icon: n.icon, label: n.label, words: n.words }));
}
const GROUP_OF: Record<string, string> = Object.fromEntries(NAV_GROUPS.flatMap((g) => g.items.map((i) => [i.id, g.label])));
const LABEL_OF: Record<string, string> = Object.fromEntries(NAV.map((n) => [n.id, n.label]));
const TABS: [string, string, string][] = [["start", "play", "Check"], ["fixes", "fix", "Problems"], ["tickets", "page", "Tickets"]];
const EXTRA_TITLES: Record<string, string> = { page: "Page", site: "Site", account: "Your account", design: "Design system" };

/* The navigation entry a route belongs to (Images is Links with d=images; a page detail sits under All pages). */
function navIdOf(r: Route): string {
  if (r.view === "links" && r.params.get("d") === "images") return "images";
  if (r.view === "page") return "pages";
  if (r.view === "site") return r.params.get("tab") === "history" ? "history" : "sites";
  return r.view in SCREEN_VIEWS || r.view === "account" ? r.view : "start";
}
function titleOf(r: Route): string {
  if (navIdOf(r) === "history") return "History";
  if (r.view in EXTRA_TITLES) return EXTRA_TITLES[r.view];
  return LABEL_OF[navIdOf(r)] || "New check";
}

/* Where you are: site, product area, screen. A page detail sits under All pages. */
function crumbsFor(r: Route, site?: Site): Crumb[] {
  const view = r.view;
  const out: Crumb[] = [];
  if (view === "sites") return [{ label: "Sites" }];
  if (view === "site") return navIdOf(r) === "history" && site
    ? [{ label: "Sites", href: "#/sites" }, { label: site.primary_host, href: `#/site?id=${site.id}` }, { label: "History" }]
    : [{ label: "Sites", href: "#/sites" }, { label: site?.primary_host || "Site" }];
  if (site && view !== "account") out.push({ label: site.primary_host, href: `#/site?id=${site.id}` });
  if (view === "page") return [...out, { label: "Intelligence" }, { label: "All pages", href: "#/pages" }, { label: "Page" }];
  if (view === "design") return [...out, { label: "Settings" }, { label: "Design system" }];
  if (view === "account") return [{ label: "Your account" }];
  const id = navIdOf(r);
  if (GROUP_OF[id]) out.push({ label: GROUP_OF[id] });
  out.push({ label: titleOf(r) });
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

/* Display menu (top bar): colour theme and keep-screen-awake, both remembered as before. The wake lock is owned once
   by the shell (the menu is mounted in both the phone and the wide top bar) and passed in. */
function DisplayMenu({ awake }: { awake: ReturnType<typeof useScreenAwake> }) {
  return (
    <MenuButton label="Display" icon={<Icon name="sun" />}>
      {() => (
        <div className="menu-stack">
          <p className="menu-label">Theme</p>
          <ThemePicker />
          <button className="awake-switch" role="switch" aria-checked={awake.wanted} onClick={awake.toggle}
            disabled={awake.state === "unsupported"} title={WAKE_TEXT[awake.state]}>
            <span className="awake-track" aria-hidden="true"><i /></span>
            <span><b>Keep screen awake</b><small>{WAKE_TEXT[awake.state]}</small></span>
          </button>
        </div>
      )}
    </MenuButton>
  );
}

function AccountMenu() {
  return (
    <MenuButton label="Account" icon={<Icon name="user" />}>
      {(close) => (
        <div className="menu-stack">
          <a className="menu-item" href="#/account" onClick={() => close()}>Your account</a>
          <button type="button" className="menu-item" onClick={async () => { await api.logout(); window.location.hash = "/today"; window.location.reload(); }}>Sign out</button>
        </div>
      )}
    </MenuButton>
  );
}

/* Tooltips for the collapsed side menu: one floating label next to the hovered or focused entry. Fixed-position, so
   the rail's own scrolling never clips it; the entry's text stays in the page as its accessible name. */
function RailTips({ on }: { on: boolean }) {
  const [tip, setTip] = useState<{ text: string; top: number; left: number } | null>(null);
  useEffect(() => {
    if (!on) { setTip(null); return; }
    const rail = document.getElementById("rail");
    if (!rail) return;
    const show = (e: Event) => {
      const el = (e.target as HTMLElement).closest<HTMLElement>("[data-tip]");
      if (!el || !rail.contains(el) || window.innerWidth <= 1200) return;
      const r = el.getBoundingClientRect();
      setTip({ text: el.dataset.tip || "", top: r.top + r.height / 2, left: r.right + 8 });
    };
    const hide = () => setTip(null);
    rail.addEventListener("mouseover", show); rail.addEventListener("focusin", show);
    rail.addEventListener("mouseleave", hide); rail.addEventListener("focusout", hide);
    return () => { rail.removeEventListener("mouseover", show); rail.removeEventListener("focusin", show);
      rail.removeEventListener("mouseleave", hide); rail.removeEventListener("focusout", hide); };
  }, [on]);
  return tip ? <div className="rail-tip" role="presentation" style={{ top: tip.top, left: tip.left }}>{tip.text}</div> : null;
}

function App({ local }: { local: boolean }) {
  const raw = useRoute();
  // the account screen exists only with local sign-in; elsewhere #/account shows New check, so title and crumbs say so too
  const route: Route = raw.view === "account" && !local ? { ...raw, view: "start" } : raw;
  const sites = useLoad(() => api.sites(), []);
  const { siteId, pickSite, theme, palette, setPalette, menu, setMenu, compact, setCompact } = useApp();
  const site: Site | undefined = useMemo(() => {
    const list = sites.data?.sites || [];
    return list.find((s) => s.id === siteId) || list[0];
  }, [sites.data, siteId]);
  useEffect(() => {
    if (theme) document.documentElement.dataset.theme = theme;
    else delete document.documentElement.dataset.theme;
  }, [theme]);
  const awake = useScreenAwake();
  const title = titleOf(route);
  useEffect(() => { document.title = `${title} · CrawlPulse`; }, [title]);
  useEffect(() => { setMenu(false); }, [route.view, route.params.toString(), setMenu]);
  useEffect(() => {                                       // a modal open: everything behind it is inert
    const phoneMenu = menu && window.matchMedia("(max-width: 900px)").matches;
    // .drawer-layer: an open drawer sits on <body>, outside <main> (P7.1), and goes inert behind the quick jump as before
    const behind = palette ? ["main", ".rail", ".topbar", ".appbar", ".tabbar", ".skip", ".drawer-layer"] : phoneMenu ? ["main", ".topbar", ".appbar", ".tabbar", ".skip"] : [];
    document.querySelectorAll("main, .rail, .topbar, .appbar, .tabbar, .skip, .drawer-layer").forEach((el) => el.removeAttribute("inert"));
    behind.forEach((sel) => document.querySelector(sel)?.setAttribute("inert", ""));
  }, [palette, menu, route.view]);
  const wasOpen = useRef(false);
  const focusMainOnClose = useRef(false);                 // a screen was picked in the phone menu (see below)
  useEffect(() => {                                       // phone menu: focus goes in when it opens, back when it closes
    if (!window.matchMedia("(max-width: 900px)").matches) return;
    if (menu) (document.querySelector(".rail-close") as HTMLElement | null)?.focus();
    else if (wasOpen.current && focusMainOnClose.current) document.getElementById("main")?.focus({ preventScroll: true });
    else if (wasOpen.current) (document.querySelector('.topbar .icon-btn[aria-controls="rail"]') as HTMLElement | null)?.focus({ preventScroll: true });
    focusMainOnClose.current = false;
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

  /* Focus after changing screens (WCAG 2.4.3): <main> is re-mounted for every screen, so whatever had the focus inside
     it is gone and the browser's Tab start point would stay where the old screen's content was. Move the focus to the
     new <main> (not on the first load, not while the quick jump dialog owns it, and not for filter or tab changes
     within one screen, which keep the same <main>), so the next Tab starts at the top of the new screen. */
  const screenKey = `${route.view}-${site?.id}`;
  const lastScreen = useRef<string | null>(null);
  const loaded = !!sites.data;
  useEffect(() => {
    if (!loaded) return;                                  // first load: the key changes when the sites arrive
    if (lastScreen.current === null) { lastScreen.current = screenKey; return; }
    if (lastScreen.current === screenKey) return;
    lastScreen.current = screenKey;
    const el = document.getElementById("main");
    if (!el || palette || el.contains(document.activeElement)) return;
    if (el.hasAttribute("inert")) focusMainOnClose.current = true;   // phone menu still open: focus once it closes
    else el.focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }, [screenKey, palette, loaded]);
  const skipToMain = (e: React.MouseEvent) => {           // "#main" would be read as a route by the hash router
    e.preventDefault();
    document.getElementById("main")?.focus();
  };

  const pick = (id: number) => { if (id !== site?.id) pickSite(id); };
  let body;
  if (sites.error) body = <ErrorBox text={sites.error} onRetry={sites.reload} />;
  else if (!sites.data) body = <Skeleton />;
  else if (route.view === "account" && local) body = <AccountView />;
  else if (route.view === "sites") body = <SitesView params={route.params} onChanged={sites.reload} />;
  else if (route.view === "site") body = <SiteView params={route.params} onChanged={sites.reload} />;
  else if (route.view === "start" || !site || !(route.view in SCREEN_VIEWS))   // no setup screens: anything else lands on New check
    body = <StartView params={route.params} onSite={(id) => { if (id !== site?.id) { sites.reload(); pickSite(id); } }}
      onSitesChanged={() => sites.reload()} />;
  else {
    const p = { site, params: route.params };
    body = route.view === "design" ? <DesignSystemView /> : {
      today: <TodayView {...p} />, insights: <InsightsView {...p} />, performance: <PerformanceView {...p} />, reports: <ReportsView {...p} />, seo: <SeoReportView {...p} />, growth: <GrowthView {...p} />, live: <LiveView {...p} />, fixes: <FixesView {...p} />, pages: <PagesView {...p} />, sitemaps: <SitemapsView {...p} />, components: <ComponentsView {...p} />, tickets: <TicketsView {...p} />, page: <PageView {...p} />,
      journeys: <JourneysView {...p} />, links: <LinksView {...p} />, data: <DataView {...p} />, email: <MailView {...p} />, connections: <ConnectionsView {...p} />, settings: <SettingsView {...p} onSaved={sites.reload} />, schedules: <SchedulesView {...p} />, custom: <CustomSearchView {...p} onSaved={sites.reload} />, queue: <QueueView {...p} />, logs: <LogsView {...p} />,
    }[route.view] || <TodayView {...p} />;
  }

  const current = navIdOf(route);
  const group = GROUP_OF[current];
  return (
    <div className={`app ${menu ? "menu-open" : ""} ${compact ? "rail-compact" : ""}`}>
      <a className="skip" href="#main" onClick={skipToMain}>Skip to content</a>
      <header className="topbar">
        <button className="icon-btn" aria-label="Open the menu" aria-expanded={menu} aria-controls="rail" onClick={() => setMenu(true)}><Icon name="menu" /></button>
        <div className="topbar-title"><b>{title}</b>{site && <span>{site.primary_host}{group ? ` · ${group}` : ""}</span>}</div>
        <button className="icon-btn" aria-label="Quick jump" onClick={() => setPalette(true)}><Icon name="search" /></button>
        <DisplayMenu awake={awake} />
        {local && <AccountMenu />}
      </header>
      {menu && <div className="rail-back" onClick={() => setMenu(false)} />}
      <aside className="rail" id="rail" aria-label="Main">
        <div className="logo"><div className="logo-mark"><Icon name="pulse" /></div><div><b>CrawlPulse</b><span>SEO intelligence</span></div>
          <button className="icon-btn rail-close" aria-label="Close the menu" onClick={() => setMenu(false)}><Icon name="close" /></button></div>
        <button className="jump" onClick={() => setPalette(true)}><Icon name="search" /><span>Jump to…</span><kbd>Ctrl K</kbd></button>
        <nav aria-label="Sections">
          {NAV_GROUPS.map((g) => {
            const id = `ng-${g.label.replace(/\W/g, "")}`;
            return (
              <div className="nav-group" key={g.label} role="group" aria-labelledby={id}>
                <p className="nav-label" id={id}>{g.label}</p>
                {g.items.filter((it) => local || !it.local).map((it) => (
                  <a key={it.id} className="nav" href={`#/${hrefOf(it, site)}`} data-tip={it.label}
                    aria-current={current === it.id ? "page" : undefined}>
                    <Icon name={it.icon} /><span className="nav-text">{it.label}</span>
                    {it.id === "fixes" && site?.open_fixes ? <span className="count" aria-label={`${count(site.open_fixes)} open`}>{count(site.open_fixes)}</span> : null}
                  </a>
                ))}
              </div>
            );
          })}
        </nav>
        <div className="foot">
          <button type="button" className="rail-toggle nav" data-tip={compact ? "Expand the menu" : "Collapse the menu"}
            aria-pressed={compact} onClick={() => setCompact(!compact)}>
            <Icon name={compact ? "panel-open" : "panel-close"} /><span className="nav-text">{compact ? "Expand the menu" : "Collapse the menu"}</span>
          </button>
        </div>
      </aside>
      <div className="workspace">
        <header className="appbar">
          {sites.data && <SiteSwitcher sites={sites.data.sites} value={site?.id} onPick={pick} />}
          <Breadcrumbs items={crumbsFor(route, site)} />
          <div className="appbar-actions">
            <button className="btn small quiet" onClick={() => setPalette(true)}><Icon name="search" />Search<kbd>Ctrl K</kbd></button>
            <DisplayMenu awake={awake} />
            {local && <AccountMenu />}
          </div>
        </header>
        <ConnectionBanner onRestored={() => void queryClient.invalidateQueries()} />
        <main id="main" key={screenKey} tabIndex={-1}><Suspense fallback={<Skeleton />}>{body}</Suspense></main>
      </div>
      <nav className="tabbar" aria-label="Main sections">
        {TABS.map(([v, icon, label]) => (
          <a key={v} href={`#/${v}`} aria-current={current === v ? "page" : undefined}><Icon name={icon} /><span>{label}</span></a>
        ))}
        <button aria-expanded={menu} aria-controls="rail" onClick={() => setMenu(true)}><Icon name="more" /><span>More</span></button>
      </nav>
      {palette && <Palette site={site} screens={screensFor(site, local)} onClose={() => setPalette(false)} />}
      <RailTips on={compact} />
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
  if (local && r.view === "reset" && r.params.get("token")) return <Suspense fallback={null}><ResetPassword token={r.params.get("token")!} /></Suspense>;
  if (local && r.view === "verify" && r.params.get("token")) return <Suspense fallback={null}><VerifySignup token={r.params.get("token")!} /></Suspense>;
  if (local && !mode.data.signed_in) return <Suspense fallback={null}><SignIn onDone={() => window.location.reload()} signupDomains={mode.data.signup ? mode.data.signup_domains || [] : []} /></Suspense>;
  return <App local={local} />;
}

function RouteError() {
  const e = useRouteError() as { message?: string } | null;
  return <main id="main" className="signin"><ErrorBox text={`This screen hit a problem: ${e?.message || String(e)}`} onRetry={() => window.location.reload()} /></main>;
}

const router = createHashRouter([{ path: "*", element: <Root />, errorElement: <RouteError /> }]);
// React Router 7: the v7_* future flags QC opted into on 6.x are now the defaults, so none are passed.

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <ToastProvider><RouterProvider router={router} /></ToastProvider>
    </QueryClientProvider>
  </StrictMode>,
);
